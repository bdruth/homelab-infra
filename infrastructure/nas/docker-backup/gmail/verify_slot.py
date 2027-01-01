"""Verify the regular Gmail backup slot without starting a job."""
import argparse
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from zoneinfo import ZoneInfo


SEATS = ("gyb", "gyb-personal")
LOCAL = ZoneInfo("America/Chicago")
DOCKER = "/usr/local/bin/docker"
BASE = Path("/volume1/docker/compose/gyb/docker-compose.yml")
OVERRIDE = BASE.with_name("docker-compose.override.yml")
TASK19 = Path("/usr/syno/etc/synoschedule.d/root/19.task")
PROOF = Path("/volume1/@homelab-gyb-197-dec27.4z8xfdhs")
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z")
FINISH = re.compile(r"\[gyb\] backup finished at .+, exit=(\d+)")
SLEEP = re.compile(r"\[gyb\] sleeping (\d+) minutes until next run")


class SlotError(ValueError):
    """Failure with a fixed, safe category."""


@dataclass(frozen=True)
class Window:
    start: datetime
    slot: datetime
    end: datetime

    @property
    def start_deadline(self):
        return self.slot + timedelta(minutes=2)


def window_for(day):
    start = datetime.combine(day, time.min, LOCAL)
    slot = datetime.combine(day, time(2), LOCAL).astimezone(timezone.utc)
    if slot.astimezone(LOCAL).time() != time(2):
        raise SlotError("local_slot_does_not_exist")
    end = datetime.combine(day + timedelta(days=1), time.min, LOCAL)
    return Window(start.astimezone(timezone.utc), slot, end.astimezone(timezone.utc))


def completed_events(lines, window, observed):
    events = []
    for line in lines:
        stamp, _, message = line.partition(" ")
        if STAMP.fullmatch(stamp) is None:
            continue
        when = datetime.fromisoformat(stamp)
        if not window.start <= when < window.end or when > observed:
            continue
        if message.startswith("[gyb] starting backup of "):
            events.append((when, stamp, "start", None))
        elif match := FINISH.fullmatch(message):
            events.append((when, stamp, "finish", int(match[1])))
        elif match := SLEEP.fullmatch(message):
            events.append((when, stamp, "sleep", int(match[1])))
    return sorted(events)


def evaluate(lines, window, observed):
    events = completed_events(lines, window, observed)
    starts = [event for event in events if event[2] == "start"]
    if len(starts) > 1:
        raise SlotError("multiple_backup_starts")
    if not starts:
        if observed < window.start_deadline:
            return {"state": "pending", "reason": "awaiting_regular_start"}
        raise SlotError("regular_start_missing")
    start, started, _, _ = starts[0]
    if not window.slot <= start < window.start_deadline:
        raise SlotError("start_outside_regular_slot")

    finishes = [event for event in events if event[2] == "finish"]
    if len(finishes) > 1 or (finishes and finishes[0][0] < start):
        raise SlotError("finish_cannot_be_matched_to_start")
    if not finishes:
        if observed < window.end:
            return {"state": "pending", "reason": "awaiting_finish", "started": started}
        raise SlotError("backup_finish_missing")
    finish, finished, _, status = finishes[0]
    if status != 0:
        return {"state": "failed", "reason": "backup_exit_nonzero", "exit": status}
    sleeps = [event for event in events if event[2] == "sleep" and event[0] >= finish]
    if len(sleeps) > 1 or (sleeps and sleeps[0][3] < 1320):
        raise SlotError("normal_daily_sleep_not_proved")
    if not sleeps:
        if observed < window.end:
            return {"state": "pending", "reason": "awaiting_daily_sleep", "finished": finished}
        raise SlotError("daily_sleep_missing")
    _, sleep_stamp, _, minutes = sleeps[0]
    return {
        "state": "verified", "started": started, "finished": finished, "exit": status,
        "sleep_started": sleep_stamp, "sleep_minutes": minutes,
    }


def checked_manifest(directory, manifest):
    subprocess.run(
        ["sha256sum", "--quiet", "-c", manifest], cwd=directory,
        check=True, capture_output=True, timeout=12,
    )


def profile(proof_dir, handoff, window):
    checked_manifest(proof_dir, "PREPARED.SHA256SUMS")
    proof = json.loads((proof_dir / "PREPARED.json").read_bytes())
    original = (proof_dir / "original.yml").read_bytes()
    if BASE.read_bytes() != original:
        raise SlotError("incumbent_compose_mismatch")
    if sha256(TASK19.read_bytes()).hexdigest() != proof["original_task19_sha256"]:
        raise SlotError("task19_mismatch")
    images = {seat: proof["old"][seat]["image_id"] for seat in SEATS}
    if handoff is None:
        if OVERRIDE.exists() or OVERRIDE.is_symlink():
            raise SlotError("unexpected_compose_override")
        return "ordinary_incumbent", images, {}, None

    checked_manifest(handoff, "HELD.SHA256SUMS")
    checked_manifest(handoff, "ACTIVATION.SHA256SUMS")
    prepared = json.loads((handoff / "PREPARATION.json").read_bytes())
    if (
        type(prepared["epoch"]) is not int
        or prepared["epoch"] > int(window.slot.timestamp())
        or prepared["original_hash"] != sha256(original).hexdigest()
    ):
        raise SlotError("held_slot_not_applicable")
    statuses = [
        (record, overlay, label) for record, overlay, label in (
            ("ACTIVATED.json", "candidate.yml", "approved_candidate"),
            ("ROLLED-BACK.json", "rollback.yml", "verified_rollback"),
        )
        if (handoff / record).is_file()
    ]
    if len(statuses) != 1:
        raise SlotError("handoff_not_terminal_or_ambiguous")
    record, overlay, label = statuses[0]
    if OVERRIDE.read_bytes() != (handoff / overlay).read_bytes():
        raise SlotError("held_compose_mismatch")
    if label == "approved_candidate":
        images = dict.fromkeys(SEATS, proof["candidate_id"])
    first_slot = prepared["epoch"] == int(window.slot.timestamp())
    generation = {}
    if first_slot:
        receipt = json.loads((handoff / record).read_bytes())
        key = "paired_held_starts" if label == "approved_candidate" else "old_images_held"
        generation = receipt[key]
        if set(generation) != set(SEATS) or any(
            not isinstance(started, str) or STAMP.fullmatch(started) is None
            for started in generation.values()
        ):
            raise SlotError("invalid_verified_handoff_generation")
    scheduler = handoff if prepared.get("per_seat_persistent_state") is True else None
    return label, images, generation, scheduler


def inspect(seat):
    return subprocess.check_output(
        [DOCKER, "inspect", "--format",
         "{{.Id}} {{.State.Status}} {{.State.StartedAt}} {{.RestartCount}} {{.Image}}", seat],
        text=True, stderr=subprocess.PIPE, timeout=10,
    ).split()


def verify_scheduler_mounts(seat, scheduler):
    entrypoint, mounts = json.loads(subprocess.check_output(
        [DOCKER, "inspect", "--format", "[{{json .Config.Entrypoint}},{{json .Mounts}}]", seat],
        text=True, stderr=subprocess.PIPE, timeout=10,
    ))
    expected = {
        "/cutover/scheduled-entrypoint.sh": (str(scheduler / "scheduled-entrypoint.sh"), False),
        "/cutover/claim-regular-slot.sh": (str(scheduler / "claim-regular-slot.sh"), False),
        "/cutover/schedule": (str(scheduler / "state" / seat), True),
    }
    active = {mount["Destination"]: (mount["Source"], mount["RW"])
              for mount in mounts if mount["Destination"] in expected and mount["Type"] == "bind"}
    if entrypoint != ["/bin/bash", "/cutover/scheduled-entrypoint.sh"] or active != expected:
        raise SlotError("persistent_scheduler_mounts_do_not_match_handoff")


def read_seat(seat, image, window, observed, expected_generation=None, *, scheduler=None):
    before = inspect(seat)
    identifier, state, started, restarts, actual_image = before
    if state != "running" or restarts != "0" or actual_image != image:
        raise SlotError("unexpected_container_state")
    if scheduler is not None:
        verify_scheduler_mounts(seat, scheduler)
        if expected_generation and datetime.fromisoformat(started) < datetime.fromisoformat(expected_generation):
            raise SlotError("container_predates_verified_handoff")
    elif expected_generation is not None and started != expected_generation:
        raise SlotError("container_differs_from_verified_handoff")
    if datetime.fromisoformat(started) > window.slot:
        raise SlotError("selected_slot_predates_current_container_generation")
    if observed < window.start:
        return {"state": "pending", "reason": "awaiting_backup_day"}
    result = subprocess.run(
        [DOCKER, "logs", "--timestamps", "--since", window.start.isoformat(),
         "--until", min(window.end, observed).isoformat(), identifier],
        capture_output=True, text=True, check=True, timeout=15,
    )
    if inspect(seat) != before:
        raise SlotError("container_changed_during_observation")
    verdict = evaluate((result.stdout + "\n" + result.stderr).splitlines(), window, observed)
    if scheduler is not None and verdict["state"] == "verified":
        day = window.slot.astimezone(LOCAL).date().isoformat()
        claim = scheduler / "state" / seat / day
        if not claim.is_dir() or claim.is_symlink():
            raise SlotError("persistent_slot_claim_missing")
    return verdict


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, type=date.fromisoformat, help="America/Chicago backup date")
    parser.add_argument("--proof-dir", type=Path, default=PROOF)
    parser.add_argument("--handoff", type=Path, help="exact sealed activation or rollback directory")
    args = parser.parse_args()
    observed = datetime.now(timezone.utc)
    try:
        window = window_for(args.date)
        name, images, generation, scheduler = profile(args.proof_dir, args.handoff, window)
        results = {}
        for seat in SEATS:
            try:
                results[seat] = read_seat(
                    seat, images[seat], window, observed, generation.get(seat), scheduler=scheduler,
                )
            except SlotError as error:
                results[seat] = {"state": "failed", "reason": str(error)}
        states = {result["state"] for result in results.values()}
        state = "failed" if "failed" in states else "pending" if "pending" in states else "verified"
        outcome = {"state": state, "profile": name, "services": results}
    except SlotError as error:
        outcome = {"state": "failed", "reason": str(error)}
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        outcome = {"state": "failed", "reason": type(error).__name__}
    print(json.dumps({"date": args.date.isoformat(), "observed_utc": observed.isoformat(), **outcome}, sort_keys=True))
    return {"verified": 0, "pending": 75, "failed": 1}[outcome["state"]]


if __name__ == "__main__":
    raise SystemExit(main())
