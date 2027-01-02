"""Compare private local Gitea asset trees through restore rehearsal phases."""

import argparse
import configparser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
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


def inventory(path):
    digest = hashlib.sha256()
    files = size = directories = 0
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
            digest.update(json.dumps([
                "file", item.relative_to(path).as_posix(), metadata.st_size, content_digest,
            ]).encode())
            files += 1
            size += metadata.st_size
    return {"files": files, "bytes": size, "directories": directories, "sha256": digest.hexdigest()}


def assess(root):
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise AssetError("unsupported_archive_entry")
    stores = {}
    for name, relative in read_layout(root).items():
        directory = checked_path(root, relative, stat.S_ISDIR)
        stores[name] = inventory(directory)
    return stores


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    try:
        stores = assess(args.data)
        if args.previous:
            previous = json.loads(args.previous.read_text())
            if previous.get("accepted") is not True or set(previous.get("stores", {})) != STORES.keys():
                raise AssetError("invalid_baseline_receipt")
            differences = [store for store in stores if stores[store] != previous["stores"][store]]
            if differences:
                print(json.dumps({"accepted": False, "changed_stores": differences}, sort_keys=True))
                return 1
        receipt = {"accepted": True, "stores": stores, "compared_to_previous": args.previous is not None}
    except AssetError as error:
        receipt = {"accepted": False, "error": str(error)}
    except (OSError, ValueError, TypeError, AttributeError, configparser.Error) as error:
        receipt = {"accepted": False, "error": type(error).__name__}
    print(json.dumps(receipt, sort_keys=True))
    return 0 if receipt["accepted"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
