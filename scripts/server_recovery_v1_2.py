#!/usr/bin/env python3
"""
MOND Server Doctor v1.2
Safe Recovery Validator

This module validates encrypted backups and previews recovery.
It does not modify live project or n8n data.
"""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile

from pathlib import Path
from datetime import datetime


ROOT = Path.home() / "mond-ai"
BACKUP_ROOT = Path.home() / "mond-ai-backups"

EXPECTED_FILES = {
    "project.tar.gz.gpg",
    "n8n-runtime.tar.gz.gpg",
    "secrets.env.gpg",
    "manifest.json",
}


def sha256_file(path):
    digest = hashlib.sha256()

    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def verify_checksums(directory):
    checksum_file = directory / "SHA256SUMS"

    if not checksum_file.is_file():
        raise RuntimeError("SHA256SUMS not found")

    expected = {}

    for line in checksum_file.read_text(
        encoding="utf-8"
    ).splitlines():

        if not line.strip():
            continue

        parts = line.split("  ", 1)

        if len(parts) != 2:
            raise RuntimeError("Invalid checksum format")

        digest, filename = parts

        if (
            len(digest) != 64
            or any(c not in "0123456789abcdef"
                   for c in digest.lower())
        ):
            raise RuntimeError("Invalid SHA-256 digest")

        if Path(filename).name != filename:
            raise RuntimeError("Unsafe checksum filename")

        if filename in expected:
            raise RuntimeError("Duplicate checksum entry")

        expected[filename] = digest.lower()

    actual = {
        item.name for item in directory.iterdir()
        if item.is_file() and item.name != "SHA256SUMS"
    }

    if set(expected) != actual:
        raise RuntimeError("Backup file inventory mismatch")

    for filename, digest in expected.items():

        path = directory / filename

        if path.is_symlink() or not path.is_file():
            raise RuntimeError("Unsafe backup file")

        if sha256_file(path) != digest:
            raise RuntimeError(
                f"Checksum mismatch: {filename}"
            )

    return True


def validate_manifest(directory):

    manifest_path = directory / "manifest.json"

    if manifest_path.is_symlink():
        raise RuntimeError("Unsafe manifest")

    manifest = json.loads(
        manifest_path.read_text(encoding="utf-8")
    )

    if manifest.get("product") != "MOND Server Doctor":
        raise RuntimeError("Unknown backup product")

    if manifest.get("version") != "1.2":
        raise RuntimeError("Unsupported backup version")

    if manifest.get("backup_type") != "encrypted_backup_only":
        raise RuntimeError("Unsupported backup type")

    if manifest.get("sqlite_integrity_check") != "ok":
        raise RuntimeError("SQLite backup integrity not confirmed")

    if manifest.get("database") != "SQLite":
        raise RuntimeError("Unsupported database type")

    for key in (
        "project_encryption",
        "runtime_encryption",
        "environment_encryption",
    ):
        if manifest.get(key) != "GPG AES-256":
            raise RuntimeError(f"Invalid encryption metadata: {key}")

    if manifest.get("temporary_storage") != "/dev/shm":
        raise RuntimeError("Unexpected temporary storage")

    if manifest.get("restore_performed") is not False:
        raise RuntimeError("Unexpected restore state")

    created_at = manifest.get("created_at")
    if not isinstance(created_at, str):
        raise RuntimeError("Invalid backup creation time")

    try:
        datetime.fromisoformat(created_at)
    except ValueError:
        raise RuntimeError("Invalid backup creation time")

    return manifest


def decrypt_file(source, destination):

    subprocess.run(
        [
            "gpg",
            "--output", str(destination),
            "--decrypt", str(source),
        ],
        check=True,
    )

    if not destination.is_file() or destination.stat().st_size == 0:
        raise RuntimeError("Decryption output invalid")


def validate_tar(path):

    MAX_MEMBERS = 10000
    MAX_TOTAL_SIZE = 2 * 1024 * 1024 * 1024
    MAX_FILE_SIZE = 1 * 1024 * 1024 * 1024

    with tarfile.open(path, "r:gz") as archive:

        members = archive.getmembers()

        if not members:
            raise RuntimeError("Empty archive")

        if len(members) > MAX_MEMBERS:
            raise RuntimeError("Too many archive entries")

        seen = set()
        total_size = 0
        file_paths = set()
        directory_paths = set()

        for member in members:

            raw_name = member.name

            if not raw_name or "\\" in raw_name or "\x00" in raw_name:
                raise RuntimeError("Invalid archive path")

            if (
                len(raw_name) >= 2
                and raw_name[0].isalpha()
                and raw_name[1] == ":"
            ):
                raise RuntimeError("Windows drive path rejected")

            name = Path(raw_name)

            if name.is_absolute() or ".." in name.parts:
                raise RuntimeError("Unsafe archive path")

            normalized = name.as_posix().rstrip("/")

            if normalized in ("", "."):
                raise RuntimeError("Invalid archive entry name")

            if normalized in seen:
                raise RuntimeError("Duplicate archive path")

            seen.add(normalized)

            if not (member.isfile() or member.isdir()):
                raise RuntimeError("Unsupported archive entry type")

            if member.isfile():

                if member.size < 0 or member.size > MAX_FILE_SIZE:
                    raise RuntimeError("Invalid or oversized archive file")

                total_size += member.size
                file_paths.add(normalized)

            else:
                directory_paths.add(normalized)

            if total_size > MAX_TOTAL_SIZE:
                raise RuntimeError("Archive extraction size limit exceeded")

        for filename in file_paths:

            if filename in directory_paths:
                raise RuntimeError("File and directory path conflict")

            parts = Path(filename).parts

            for index in range(1, len(parts)):
                parent = Path(*parts[:index]).as_posix()

                if parent in file_paths:
                    raise RuntimeError("Archive path hierarchy conflict")

        return [
            member.name for member in members
            if member.isfile()
        ]


def validate_sqlite(path):

    with sqlite3.connect(
        f"file:{path}?mode=ro",
        uri=True,
    ) as database:

        result = database.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0]

    if result != "ok":
        raise RuntimeError("SQLite integrity check failed")

    return result


def validate_backup(backup_dir):

    backup_dir = Path(backup_dir).expanduser()

    if backup_dir.is_symlink():
        raise RuntimeError("Backup directory symlink rejected")

    backup_dir = backup_dir.resolve(strict=True)
    backup_root = BACKUP_ROOT.resolve(strict=True)

    if backup_dir.parent != backup_root:
        raise RuntimeError(
            "Backup must be directly inside backup root"
        )

    if not backup_dir.is_dir():
        raise RuntimeError("Backup directory not found")

    expected_entries = EXPECTED_FILES | {"SHA256SUMS"}
    actual_entries = {item.name for item in backup_dir.iterdir()}

    if actual_entries != expected_entries:
        raise RuntimeError("Unexpected or missing backup files")

    for item in backup_dir.iterdir():
        if item.is_symlink() or not item.is_file():
            raise RuntimeError("Unsafe backup directory entry")

    if not shutil.which("gpg"):
        raise RuntimeError("GPG not installed")

    print("[1/6] Checking backup file integrity...")
    verify_checksums(backup_dir)

    print("[2/6] Checking backup manifest...")
    manifest = validate_manifest(backup_dir)

    print("[3/6] Preparing isolated RAM workspace...")

    shm = Path("/dev/shm")

    if not shm.is_dir() or not os.access(shm, os.W_OK):
        raise RuntimeError("RAM temporary storage unavailable")

    with tempfile.TemporaryDirectory(
        prefix="mond-recovery-check-",
        dir=shm,
    ) as temporary:

        workdir = Path(temporary)

        print("[4/6] Decrypting project archive...")
        project_tar = workdir / "project.tar.gz"

        decrypt_file(
            backup_dir / "project.tar.gz.gpg",
            project_tar,
        )

        project_files = validate_tar(project_tar)

        print("[5/6] Decrypting runtime archive...")
        runtime_tar = workdir / "runtime.tar.gz"

        decrypt_file(
            backup_dir / "n8n-runtime.tar.gz.gpg",
            runtime_tar,
        )

        runtime_files = validate_tar(runtime_tar)

        print("[6/7] Testing environment decryption...")
        environment_file = workdir / "environment.env"

        decrypt_file(
            backup_dir / "secrets.env.gpg",
            environment_file,
        )

        if not environment_file.is_file() or environment_file.stat().st_size == 0:
            raise RuntimeError("Environment backup validation failed")

        environment_file.unlink()

        with tarfile.open(runtime_tar, "r:gz") as archive:

            database_members = [
                member for member in archive.getmembers()
                if member.name == "n8n-runtime/database.sqlite"
                and member.isfile()
            ]

            if len(database_members) != 1:
                raise RuntimeError(
                    "Runtime SQLite database not found"
                )

            database_path = workdir / "database.sqlite"

            with archive.extractfile(
                database_members[0]
            ) as source:

                with database_path.open("wb") as target:
                    shutil.copyfileobj(source, target)

        print("[7/7] Checking SQLite database...")
        validate_sqlite(database_path)

        print("\nBACKUP VALIDATION: PASS")
        print("Manifest version:", manifest["version"])
        print("Project files:", len(project_files))
        print("Runtime files:", len(runtime_files))
        print("SQLite integrity: OK")
        print("Environment archive: ENCRYPTED")
        print("Live data modified: NO")
        print("Recovery performed: NO")

        print("\nRECOVERY PREVIEW")
        print("Project destination:", ROOT)
        print("Runtime destination:", ROOT / "n8n/n8n_data")
        print("Environment destination:", ROOT / "n8n/.env")
        print("Approval required: YES")


def main():

    parser = argparse.ArgumentParser(
        description="MOND Server Doctor v1.2 Recovery Validator"
    )

    parser.add_argument(
        "--validate",
        type=Path,
        required=True,
        metavar="BACKUP_DIR",
        help="Validate encrypted backup and preview recovery",
    )

    args = parser.parse_args()

    try:
        validate_backup(args.validate)
        return 0

    except Exception as error:
        print(
            f"\nRECOVERY VALIDATION FAILED: {error}"
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
