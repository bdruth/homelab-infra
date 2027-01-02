"""Compare private local Gitea asset trees through restore rehearsal phases."""

import argparse
import configparser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat

DATA_MOUNT = PurePosixPath("/data")
STORES = {
    "attachments": ("attachment", "path", "storage_type"),
    "lfs": ("lfs", "path", "storage_type"),
    "avatars": ("picture", "avatar_upload_path", "avatar_storage_type"),
    "repo-avatars": ("picture", "repository_avatar_upload_path", "repository_avatar_storage_type"),
    "packages": ("packages", "path", "storage_type"),
    "actions_log": ("actions", "", ""),
    "actions_artifacts": ("actions", "", ""),
}


class AssetError(ValueError):
    """A storage configuration or archive could not be verified."""


def checked_path(root, relative, expected_type):
    path = root
    for index, component in enumerate(relative.parts):
        path /= component
        mode = path.lstat().st_mode
        valid_type = expected_type if index == len(relative.parts) - 1 else stat.S_ISDIR
        if not valid_type(mode):
            raise AssetError("unsupported_archive_entry")
    return path


def mount_relative(path):
    if not path.is_relative_to(DATA_MOUNT) or ".." in path.parts or path == DATA_MOUNT:
        raise AssetError("storage_outside_data_mount")
    return path.relative_to(DATA_MOUNT)


def read_layout(root):
    file_path = checked_path(root, Path("gitea/conf/app.ini"), stat.S_ISREG)
    ini = configparser.ConfigParser(interpolation=None, default_section=None)
    ini.read_string("[archive-root]\n" + file_path.read_text())
    settings = {name.lower(): dict(ini[name]) for name in ini.sections()}
    if len(settings) != len(ini.sections()):
        raise AssetError("ambiguous_storage_configuration")
    server = settings.get("server", {})
    base = PurePosixPath(server.get("app_data_path") or "/data/gitea")
    mount_relative(base)
    common = settings.get("storage", {})
    if common.get("path"):
        raise AssetError("shared_storage_path_requires_verification")
    layout = {}
    for store, (section, path_key, type_key) in STORES.items():
        dedicated = settings.get("storage." + store, {})
        legacy = settings.get(section, {})
        backends = [entry.lower() for entry in (
            common.get("storage_type"), dedicated.get("storage_type"), legacy.get(type_key),
        ) if entry]
        if any(backend != "local" for backend in backends):
            raise AssetError("nonlocal_storage_requires_verification")
        candidates = {base / entry for entry in (dedicated.get("path"), legacy.get(path_key)) if entry}
        if store == "lfs" and not candidates and server.get("lfs_content_path"):
            candidates.add(base / server["lfs_content_path"])
        if len(candidates) > 1:
            raise AssetError("ambiguous_storage_path")
        layout[store] = mount_relative(next(iter(candidates), base / store))
    paths = list(layout.values())
    for index, path in enumerate(paths):
        if any(path.is_relative_to(other) or other.is_relative_to(path) for other in paths[:index]):
            raise AssetError("overlapping_storage_paths")
    return layout


def refuse_walk_error(error):
    raise error


def read_references(path):
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or data.keys() != {"attachments", "lfs"}:
        raise AssetError("invalid_asset_reference_inventory")
    references = {}
    for store, rows in data.items():
        expected = {}
        if not isinstance(rows, list):
            raise AssetError("invalid_asset_reference_inventory")
        for row in rows:
            if not isinstance(row, list) or len(row) != 2:
                raise AssetError("invalid_asset_reference_inventory")
            identifier, size = row
            if not isinstance(identifier, str) or type(size) is not int or size < 0:
                raise AssetError("invalid_asset_reference_inventory")
            if store == "attachments":
                if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", identifier):
                    raise AssetError("invalid_attachment_reference")
                relative = f"{identifier[0]}/{identifier[1]}/{identifier}"
                if relative in expected:
                    raise AssetError("duplicate_attachment_reference")
                expected[relative] = (size, None)
            else:
                if not re.fullmatch(r"[0-9a-f]{64}", identifier):
                    raise AssetError("invalid_lfs_reference")
                relative = f"{identifier[:2]}/{identifier[2:4]}/{identifier[4:]}"
                if expected.setdefault(relative, (size, identifier)) != (size, identifier):
                    raise AssetError("conflicting_lfs_reference")
        references[store] = expected
    return references


def inventory(path, references):
    digest = hashlib.sha256()
    files = size = directories = 0
    seen = set()
    for folder, children, entries in os.walk(path, onerror=refuse_walk_error):
        folder = Path(folder)
        children.sort()
        for name in children:
            item = folder / name
            if not stat.S_ISDIR(item.lstat().st_mode):
                raise AssetError("unsupported_archive_entry")
            digest.update(json.dumps(["directory", item.relative_to(path).as_posix()]).encode())
            directories += 1
        for name in sorted(entries):
            item = folder / name
            if not stat.S_ISREG(item.lstat().st_mode):
                raise AssetError("unsupported_archive_entry")
            with item.open("rb") as stream:
                metadata = os.fstat(stream.fileno())
                content_digest = hashlib.file_digest(stream, "sha256").hexdigest()
            current = item.lstat()
            if not os.path.samestat(current, metadata) or (
                current.st_size, current.st_mtime_ns, current.st_ctime_ns
            ) != (metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns):
                raise AssetError("asset_changed_during_check")
            relative = item.relative_to(path).as_posix()
            if relative in references:
                expected_size, expected_digest = references[relative]
                if metadata.st_size != expected_size:
                    raise AssetError("referenced_asset_size_mismatch")
                if expected_digest is not None and content_digest != expected_digest:
                    raise AssetError("lfs_content_digest_mismatch")
                seen.add(relative)
            digest.update(json.dumps(["file", relative, metadata.st_size, content_digest]).encode())
            files += 1
            size += metadata.st_size
    if len(seen) != len(references):
        raise AssetError("missing_referenced_asset")
    return {"files": files, "bytes": size, "directories": directories, "sha256": digest.hexdigest()}


def assess(root, references):
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise AssetError("unsupported_archive_entry")
    stores = {}
    for name, relative in read_layout(root).items():
        directory = checked_path(root, relative, stat.S_ISDIR)
        stores[name] = inventory(directory, references.get(name, {}))
    return stores


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--references", type=Path)
    args = parser.parse_args()
    try:
        references = read_references(args.references) if args.references else {}
        stores = assess(args.data, references)
        coverage = {
            store: {
                "objects": len(entries),
                "sha256": hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest(),
            }
            for store, entries in references.items()
        }
        if args.previous:
            previous = json.loads(args.previous.read_text())
            if previous.get("accepted") is not True or set(previous.get("stores", {})) != STORES.keys():
                raise AssetError("invalid_baseline_receipt")
            if previous.get("references", {}) != coverage:
                raise AssetError("asset_reference_inventory_changed")
            differences = [store for store in stores if stores[store] != previous["stores"][store]]
            if differences:
                print(json.dumps({"accepted": False, "changed_stores": differences}, sort_keys=True))
                return 1
        receipt = {"accepted": True, "stores": stores, "compared_to_previous": args.previous is not None}
        if coverage:
            receipt["references"] = coverage
    except AssetError as error:
        receipt = {"accepted": False, "error": str(error)}
    except (OSError, ValueError, TypeError, AttributeError, configparser.Error) as error:
        receipt = {"accepted": False, "error": type(error).__name__}
    print(json.dumps(receipt, sort_keys=True))
    return 0 if receipt["accepted"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
