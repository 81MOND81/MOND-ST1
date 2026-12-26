#!/usr/bin/env python3
"""
MOND Server Doctor v1.2
Secure backup module - no restore operation.
"""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote


ROOT = Path.home() / "mond-ai"
BACKUP_ROOT = Path.home() / "mond-ai-backups"
N8N_DATA = ROOT / "n8n/n8n_data"
DB_SOURCE = N8N_DATA / "database.sqlite"
ENV_SOURCE = ROOT / "n8n/.env"


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def backup_sqlite(source_path, destination):
    uri = "file:" + quote(str(source_path), safe="/") + "?mode=ro"

    with sqlite3.connect(uri, uri=True, timeout=30) as source:
        with sqlite3.connect(destination) as target:
            source.backup(target)
            result = target.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0]

    if result != "ok":
        raise RuntimeError("SQLite integrity check failed")

    return result


def create_project_archive(destination):
    include_paths = [
        "api",
        "scripts",
        "diagnostics",
        ".vscode",
        "README.md",
        ".gitignore",
        "n8n/compose.yaml",
        "n8n/compose.yaml.backup",
    ]

    with tarfile.open(destination, "w:gz") as archive:
        for relative in include_paths:
            source = ROOT / relative
            if source.exists():
                archive.add(source, arcname=relative, recursive=True)


def encrypt_file(source, destination):
    subprocess.run(
        [
            "gpg",
            "--symmetric",
            "--cipher-algo", "AES256",
            "--output", str(destination),
            str(source),
        ],
        check=True,
    )

    if not destination.is_file() or destination.stat().st_size == 0:
        raise RuntimeError("GPG output verification failed")

    os.chmod(destination, 0o600)


def create_runtime_archive(workdir, destination):
    runtime = workdir / "n8n-runtime"
    runtime.mkdir(mode=0o700)

    db_copy = runtime / "database.sqlite"
    integrity = backup_sqlite(DB_SOURCE, db_copy)

    config = N8N_DATA / "config"
    if config.is_file():
        shutil.copy2(config, runtime / "config")

    for name in ("nodes", "storage"):
        source = N8N_DATA / name
        if source.is_dir():
            shutil.copytree(source, runtime / name)

    with tarfile.open(destination, "w:gz") as archive:
        archive.add(runtime, arcname="n8n-runtime")

    return integrity


def create_checksums(directory):
    checksum_file = directory / "SHA256SUMS"

    files = sorted(
        path for path in directory.iterdir()
        if path.is_file() and path.name != "SHA256SUMS"
    )

    with checksum_file.open("w", encoding="utf-8") as output:
        for path in files:
            output.write(f"{sha256_file(path)}  {path.name}\n")

    os.chmod(checksum_file, 0o600)


def verify_checksums(directory):
    directory = Path(directory)
    checksum_file = directory / "SHA256SUMS"

    if not checksum_file.is_file():
        raise RuntimeError("SHA256SUMS not found")

    expected = {}

    for line in checksum_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue

        parts = line.split("  ", 1)
        if len(parts) != 2:
            raise RuntimeError("Invalid checksum format")

        digest, filename = parts
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest.lower()):
            raise RuntimeError("Invalid SHA-256 digest")

        if Path(filename).name != filename or filename in ("", ".", ".."):
            raise RuntimeError("Invalid filename in checksum")

        if filename in expected:
            raise RuntimeError("Duplicate filename in checksum")

        expected[filename] = digest.lower()

    actual_files = {
        item.name for item in directory.iterdir()
        if item.is_file() and item.name != "SHA256SUMS"
    }

    missing = sorted(set(expected) - actual_files)
    unexpected = sorted(actual_files - set(expected))
    modified = []

    for filename in sorted(set(expected) & actual_files):
        if sha256_file(directory / filename) != expected[filename]:
            modified.append(filename)

    print("CHECKSUM FILE:", "PASS")
    print("MISSING FILES:", missing if missing else "NONE")
    print("MODIFIED FILES:", modified if modified else "NONE")
    print("UNEXPECTED FILES:", unexpected if unexpected else "NONE")

    success = not missing and not modified and not unexpected
    print("INTEGRITY RESULT:", "PASS" if success else "FAIL")

    return success


def append_backup_history(status, destination, message=""):
    history_file = BACKUP_ROOT / "backup-history.jsonl"

    record = {
        "timestamp": datetime.now().astimezone().isoformat(),
        "status": status,
        "backup_path": str(destination),
        "message": message,
    }

    payload = (
        json.dumps(record, ensure_ascii=False) + "\n"
    ).encode("utf-8")

    fd = os.open(
        str(history_file),
        os.O_WRONLY | os.O_CREAT | os.O_APPEND,
        0o600,
    )
    try:
        os.write(fd, payload)
    finally:
        os.close(fd)

    os.chmod(history_file, 0o600)


def run_backup():
    if not ROOT.is_dir():
        raise RuntimeError("Project directory not found")

    if not BACKUP_ROOT.is_dir():
        raise RuntimeError("Backup directory not found")

    if not ENV_SOURCE.is_file() or not DB_SOURCE.is_file():
        raise RuntimeError("Required n8n files are missing")

    if not shutil.which("gpg"):
        raise RuntimeError("GPG is not installed")

    shm = Path("/dev/shm")
    if not shm.is_dir() or not os.access(shm, os.W_OK):
        raise RuntimeError("Secure RAM temporary storage unavailable")

    timestamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
    destination = BACKUP_ROOT / timestamp

    if destination.exists():
        raise FileExistsError("Backup destination already exists")

    destination.mkdir(mode=0o700)
    os.chmod(destination, 0o700)

    try:
        with tempfile.TemporaryDirectory(
            prefix="mond-v12-",
            dir=shm,
        ) as temp:
            workdir = Path(temp)

            print("[1/6] Creating project archive in RAM...")
            project_archive = workdir / "project.tar.gz"
            create_project_archive(project_archive)

            print("[2/6] Encrypting project archive...")
            encrypt_file(
                project_archive,
                destination / "project.tar.gz.gpg",
            )
            project_archive.unlink()

            print("[3/6] Creating SQLite online backup...")
            runtime_archive = workdir / "n8n-runtime.tar.gz"
            integrity = create_runtime_archive(
                workdir, runtime_archive
            )

            print("[4/6] Encrypting n8n runtime data...")
            encrypt_file(
                runtime_archive,
                destination / "n8n-runtime.tar.gz.gpg",
            )

            print("[5/6] Encrypting n8n environment...")
            encrypt_file(
                ENV_SOURCE,
                destination / "secrets.env.gpg",
            )

        print("[6/6] Creating manifest and checksums...")

        manifest = {
            "product": "MOND Server Doctor",
            "version": "1.2",
            "created_at": datetime.now().astimezone().isoformat(),
            "backup_type": "encrypted_backup_only",
            "database": "SQLite",
            "sqlite_integrity_check": integrity,
            "project_encryption": "GPG AES-256",
            "runtime_encryption": "GPG AES-256",
            "environment_encryption": "GPG AES-256",
            "temporary_storage": "/dev/shm",
            "restore_performed": False,
        }

        (destination / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        create_checksums(destination)

        print("[7/7] Verifying backup integrity...")
        if not verify_checksums(destination):
            raise RuntimeError("Backup SHA-256 verification failed")

        append_backup_history(
            "SUCCESS",
            destination,
            "SHA-256 verification passed",
        )

        print("\nBACKUP COMPLETED")
        print(f"Location: {destination}")
        print("SQLite integrity: OK")
        print("Project archive: ENCRYPTED")
        print("Runtime data: ENCRYPTED")
        print("Environment: ENCRYPTED")
        print("SHA-256: GENERATED")
        print("Restore: NOT PERFORMED")

    except Exception as error:
        try:
            append_backup_history(
                "FAILED",
                destination,
                str(error),
            )
        except Exception as history_error:
            print(
                f"History write failed: {history_error}",
                file=sys.stderr,
            )

        print(
            "\nBACKUP FAILED. Destination retained for inspection.",
            file=sys.stderr,
        )
        raise


def main():
    parser = argparse.ArgumentParser(
        description="MOND Server Doctor v1.2 - Secure Backup"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--backup",
        action="store_true",
        help="Create a new encrypted backup",
    )
    group.add_argument(
        "--verify",
        type=Path,
        metavar="BACKUP_DIR",
        help="Verify SHA-256 checksums in a backup directory",
    )
    args = parser.parse_args()

    if args.verify is not None:
        try:
            return 0 if verify_checksums(args.verify) else 1
        except Exception as error:
            print(f"VERIFY ERROR: {error}", file=sys.stderr)
            return 1

    if not args.backup:
        parser.print_help()
        return 0

    try:
        run_backup()
        return 0
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
