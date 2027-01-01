"""Verify the repository tree of an isolated Gitea archive restore."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess


def repository_inventory(manifest):
    rows = manifest.get("rows")
    if not isinstance(rows, list) or not rows:
        raise ValueError("empty database repository inventory")
    expected = {}
    for row in rows:
        key = row.get("path_sha256")
        if (
            not isinstance(key, str)
            or re.fullmatch(r"[a-f0-9]{64}", key) is None
            or row.get("canonical") is not True
            or type(row.get("empty")) is not bool
            or key in expected
        ):
            raise ValueError("invalid database repository inventory")
        expected[key] = row["empty"]
    return expected


def repository_fingerprint(path, require_refs):
    head = path / "HEAD"
    objects = path / "objects"
    if (
        path != path.resolve(strict=True)
        or not path.is_dir()
        or head.is_symlink()
        or not head.is_file()
        or objects.is_symlink()
        or not objects.is_dir()
    ):
        raise ValueError("invalid bare repository layout")
    for marker in ("commondir", "objects/info/alternates", "objects/info/http-alternates"):
        entry = path / marker
        if entry.exists() or entry.is_symlink():
            raise ValueError("repository has shared object storage")

    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_NO_LAZY_FETCH="1",
        GIT_NO_REPLACE_OBJECTS="1",
    )
    command = ["git", "-c", f"safe.directory={path}", "--git-dir", str(path)]
    if subprocess.check_output(
        [*command, "rev-parse", "--is-bare-repository"],
        env=environment, stderr=subprocess.PIPE, timeout=10,
    ).strip() != b"true":
        raise ValueError("expected a bare Git repository")
    refs = subprocess.check_output(
        [*command, "for-each-ref", "--sort=refname", "--format=%(refname)%00%(objectname)%00%(symref)"],
        env=environment,
        stderr=subprocess.PIPE,
        timeout=30,
    )
    if require_refs and not refs:
        raise ValueError("nonempty repository has no refs")
    return {"head": sha256(head.read_bytes()).hexdigest(), "refs": sha256(refs).hexdigest()}


def verify(manifest, root, prior=None):
    expected = repository_inventory(manifest)
    if not root.is_dir() or root.absolute() != root.resolve(strict=True):
        raise ValueError("invalid restored repository root")
    fingerprints = {}
    found = set()
    wikis = 0
    extras = 0
    for path in sorted(root.glob("*/*.git")):
        relative = path.relative_to(root).as_posix()
        key = sha256(relative.encode()).hexdigest()
        if key in expected:
            found.add(key)
            require_refs = not expected[key]
        elif relative.endswith(".wiki.git") and sha256(
            (relative.removesuffix(".wiki.git") + ".git").encode()
        ).hexdigest() in expected:
            wikis += 1
            require_refs = False
        else:
            extras += 1
            continue
        fingerprints[key] = repository_fingerprint(path.absolute(), require_refs)

    missing_nonempty = sum(not empty for key, empty in expected.items() if key not in found)
    missing_empty = len(expected) - len(found) - missing_nonempty
    inventory_digest = sha256(
        json.dumps(expected, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    git_digest = sha256(
        json.dumps(fingerprints, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    matches_prior = prior is None or (
        prior.get("accepted") is True
        and prior.get("database_inventory_sha256") == inventory_digest
        and prior.get("repository_refs_sha256") == git_digest
    )
    return {
        "accepted": missing_nonempty == 0 and extras == 0 and matches_prior,
        "database_repositories": len(expected),
        "archived_bare_repositories": len(found),
        "wiki_repositories": wikis,
        "missing_nonempty": missing_nonempty,
        "missing_empty": missing_empty,
        "additional_bare_repositories": extras,
        "database_inventory_sha256": inventory_digest,
        "repository_refs_sha256": git_digest,
        "matches_prior": matches_prior if prior is not None else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("repositories", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    try:
        previous = json.loads(args.previous.read_text()) if args.previous else None
        outcome = verify(json.loads(args.inventory.read_text()), args.repositories, previous)
    except (AttributeError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        outcome = {"accepted": False, "failure": type(error).__name__}
    print(json.dumps(outcome, sort_keys=True))
    return 0 if outcome["accepted"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
