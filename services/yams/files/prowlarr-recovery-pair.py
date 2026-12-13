#!/usr/bin/env python3
"""Pair Prowlarr's existing scheduled ZIP with its local Definitions cache."""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import sqlite3
import subprocess
import tarfile
import tempfile
from zipfile import ZipFile


def fingerprint(path):
    metadata = path.stat(follow_symlinks=False)
    return metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns


def capture(source, destination, owner):
    scheduled = source / 'Backups' / 'scheduled'
    originals = [path for path in scheduled.glob('prowlarr_backup_v*.zip')
                 if path.is_file() and not path.is_symlink()]
    original = max(originals, key=lambda path: (fingerprint(path)[-1], path.name), default=None)
    if original is None:
        raise RuntimeError('No native scheduled Prowlarr backup found')
    original_state = fingerprint(original)
    definitions = source / 'Definitions'
    if not definitions.is_dir() or definitions.is_symlink():
        raise RuntimeError('Expected a regular Definitions directory')
    if not destination.is_dir() or destination.is_symlink():
        raise RuntimeError('Expected the private recovery directory')
    metadata = destination.stat()
    if metadata.st_uid or metadata.st_gid or metadata.st_mode & 0o777 != 0o700:
        raise RuntimeError('Expected root-only recovery directory ownership and permissions')

    user_command = ['runuser', '-u', owner, '--']
    with tempfile.TemporaryDirectory(prefix='.prowlarr-recovery.', dir=destination) as directory:
        work = Path(directory)
        native = work / 'prowlarr.zip'
        with native.open('wb') as stream:
            subprocess.run(user_command + ['cat', '--', str(original)], stdout=stream, check=True)
        if fingerprint(original) != original_state:
            raise RuntimeError('Native scheduled backup changed while being copied')
        with ZipFile(native) as archive:
            if archive.testzip() is not None or any(archive.namelist().count(name) != 1
                                                   for name in ('config.xml', 'prowlarr.db')):
                raise RuntimeError('Invalid native scheduled backup')
            database = work / 'prowlarr.db'
            database.write_bytes(archive.read('prowlarr.db'))
        with sqlite3.connect(database.as_uri() + '?mode=ro&immutable=1', uri=True) as db:
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise RuntimeError('Backup SQLite integrity check failed')
            indexers = db.execute('SELECT COUNT(*) FROM Indexers').fetchone()[0]

        companion = work / 'definitions.tar.gz'
        with companion.open('wb') as stream:
            subprocess.run(user_command + ['tar', '-C', str(source), '-czf', '-', 'Definitions'],
                           stdout=stream, check=True)
        with tarfile.open(companion) as archive:
            members = archive.getmembers()
            for member in members:
                path = PurePosixPath(member.name)
                if (not path.parts or path.parts[0] != 'Definitions' or '..' in path.parts
                        or not (member.isdir() or member.isreg())):
                    raise RuntimeError('Unexpected member in Definitions backup')
            count = sum(member.isreg() for member in members)
            if count == 0:
                raise RuntimeError('Empty Definitions backup')
        sources = (native, companion)
        manifest = work / 'manifest.json'
        manifest.write_text(json.dumps({'source_zip': original.name, 'indexers': indexers,
                                        'definition_files': count}, sort_keys=True) + '\n')
        checksums = work / 'SHA256SUMS'
        with checksums.open('w') as stream:
            for path in (*sources, manifest):
                with path.open('rb') as payload:
                    digest = hashlib.file_digest(payload, 'sha256').hexdigest()
                stream.write(f'{digest}  {path.name}\n')
        bundle = work / 'latest.tar'
        with bundle.open('wb') as stream:
            with tarfile.open(fileobj=stream, mode='w') as archive:
                for path in (*sources, manifest, checksums):
                    archive.add(path, arcname=path.name)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(bundle, destination / bundle.name)
        descriptor = os.open(destination, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    print(f'Paired native Prowlarr backup with {count} definition files')


if __name__ == '__main__':
    os.umask(0o077)
    capture(Path('/opt/yams/config/prowlarr'), Path('/var/backups/yams-prowlarr'), 'bruth')
