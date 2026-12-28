#!/usr/bin/env python3
"""Fingerprint DSM Hyper Backup definitions without exporting credentials or commands."""

import argparse
import configparser
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess


CONFIG = Path("/var/packages/HyperBackup/etc/synobackup.conf")
SCHEDULES = Path("/usr/syno/etc/synoschedule.d/root")
FIELDS = ("id", "state", "type")


def digest(content):
    return hashlib.sha256(content).hexdigest()


def fingerprint(options):
    return digest(json.dumps(options, sort_keys=True).encode())


def identifier(value):
    if not re.fullmatch(r"0|[1-9][0-9]*", value):
        raise ValueError("Invalid native identifier")
    return int(value)


def definitions(content):
    config = configparser.RawConfigParser()
    config.read_string(content.decode())
    groups = {"task": {}, "repo": {}}
    for section in config.sections():
        group, _, raw_id = section.partition("_")
        if group in groups:
            groups[group][identifier(raw_id)] = dict(config[section])
    if not groups["task"] or not groups["repo"]:
        raise ValueError("Hyper Backup has no complete task and repository inventory")

    tasks = {}
    schedules = set()
    for number, task in groups["task"].items():
        repository = identifier(task["repo_id"].strip('"'))
        if repository not in groups["repo"]:
            raise ValueError("Hyper Backup task references an absent repository")
        backup = identifier(task.get("sched_id", "0").strip('"'))
        integrity = identifier(task.get("incheck_sched_id", "0").strip('"'))
        schedules.update((backup, integrity))
        tasks[number] = {"repository": repository, "backup_schedule": backup or None,
                         "integrity_schedule": integrity or None, "sha256": fingerprint(task)}
    repositories = {number: fingerprint(options) for number, options in groups["repo"].items()}
    return tasks, repositories, schedules - {0}


def scheduler_readback(number):
    return subprocess.check_output(
        ("/usr/syno/bin/synoschedtask", "--get", f"id={number}"),
        text=True, stderr=subprocess.PIPE, timeout=8,
    )


def schedule_fields(text, pattern):
    pairs = re.findall(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
    fields = {key.lower(): value.lower() for key, value in pairs}
    if len(pairs) != len(FIELDS) or set(fields) != set(FIELDS):
        raise ValueError("Missing or duplicate native schedule fields")
    return fields


def inspect_schedule(number, content, native):
    disk = schedule_fields(content.decode(), r'^[ \t]*(id|state|type)[ \t]*=[ \t]*"?([\w-]+)"?[ \t]*$')
    header = re.split(r"^[ \t]*(?:CmdArgv|Command):", native, maxsplit=1, flags=re.MULTILINE)[0]
    active = schedule_fields(header, r"^[ \t]*(id|state|type):[ \t]*\[([\w-]+)\][ \t]*$")
    if identifier(disk["id"]) != number or disk != active:
        raise ValueError("Native schedule readback differs from the definition")
    return {"state": disk["state"], "type": disk["type"], "sha256": digest(content)}


def capture(configuration, schedule_root, extra_schedules):
    config_content = configuration.read_bytes()
    tasks, repositories, native_schedules = definitions(config_content)
    schedule_paths = {number: schedule_root / f"{number}.task"
                      for number in sorted(native_schedules.union(extra_schedules))}
    contents = {number: path.read_bytes() for number, path in schedule_paths.items()}
    schedules = {number: inspect_schedule(number, contents[number], scheduler_readback(number))
                 for number in schedule_paths}
    if (configuration.read_bytes() != config_content or
            any(path.read_bytes() != contents[number] for number, path in schedule_paths.items())):
        raise ValueError("Backup definitions changed during capture")
    return {"tasks": tasks, "repositories": repositories, "schedules": schedules}


def package_version():
    version = subprocess.check_output(
        ("/usr/syno/bin/synopkg", "version", "HyperBackup"),
        text=True, stderr=subprocess.PIPE, timeout=8,
    ).strip()
    if not re.fullmatch(r"[0-9.]+-[0-9]+", version):
        raise ValueError("Unexpected Hyper Backup version format")
    return version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extra-schedule", type=identifier, action="append", default=[],
                        help="include a separately maintained DSM scheduler task")
    args = parser.parse_args()
    if 0 in args.extra_schedule:
        parser.error("scheduler IDs must be positive")
    try:
        version = package_version()
        report = capture(CONFIG, SCHEDULES, args.extra_schedule)
        if package_version() != version:
            raise ValueError("Hyper Backup version changed during capture")
    except (OSError, ValueError, configparser.Error, KeyError, subprocess.SubprocessError) as error:
        print(json.dumps({"state": "unavailable", "reason": type(error).__name__}, sort_keys=True))
        return 2
    print(json.dumps({"observed_utc": datetime.now(timezone.utc).isoformat(),
                      "package_version": version, "definitions": report}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
