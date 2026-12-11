"""AllSkyKamera Backup Engine v0.3.0."""

import datetime
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile

from pathlib import Path

VERSION = "0.3.0"

ROOT = Path(__file__).resolve().parents[1]
BACKUP_ROOT = Path.home() / "AllSkyKamera-backups"

REQUIRED_FILES = (
    "version",
    "askutils/config.py",
    "askutils/ASKsecret.py",
)

# Veraenderliche Laufzeitdaten werden bewusst
# nicht Bestandteil eines Software-Rollbacks.

EXCLUDED_ROOT = {
    "tmp",
    "log",
    "logs",
    "meteordetect",
}

EXCLUDED_NAMES = {
    "__pycache__",
    ".pytest_cache",
    "relay_26.state",
}


def sha256_file(path):

    digest = hashlib.sha256()

    with path.open("rb") as stream:
        while True:
            block = stream.read(1024 * 1024)

            if not block:
                break

            digest.update(block)

    return digest.hexdigest()


def inventory(root):

    result = {}

    for directory, dirs, files in os.walk(
        root, followlinks=False
    ):

        base = Path(directory)

        for name in sorted(dirs + files):

            path = base / name
            relative = str(path.relative_to(root))

            info = path.lstat()

            if stat.S_ISLNK(info.st_mode):

                result[relative] = {
                    "type": "symlink",
                    "target": os.readlink(path)
                }

            elif stat.S_ISDIR(info.st_mode):

                result[relative] = {
                    "type": "directory",
                    "mode": stat.S_IMODE(info.st_mode)
                }

            elif stat.S_ISREG(info.st_mode):

                result[relative] = {
                    "type": "file",
                    "mode": stat.S_IMODE(info.st_mode),
                    "size": info.st_size,
                    "sha256": sha256_file(path)
                }

            else:

                raise RuntimeError(
                    "Unsupported filesystem object"
                )

    return result


def copy_ignore(root):

    def ignore(directory, names):

        excluded = set()
        current = Path(directory)

        for name in names:

            if name in EXCLUDED_NAMES:
                excluded.add(name)

            if name.endswith((".pyc", ".pyo", ".log")):
                excluded.add(name)

            if current == root:
                if name in EXCLUDED_ROOT:
                    excluded.add(name)

            if (
                current == root / "tests"
                and name.endswith(".jsonl")
            ):
                excluded.add(name)

        return excluded

    return ignore


def read_crontab():

    env = dict(os.environ)
    env["LC_ALL"] = "C"

    result = subprocess.run(
        ["crontab", "-l"],
        capture_output=True,
        timeout=15,
        env=env
    )

    if result.returncode == 0:
        return True, result.stdout

    if b"no crontab for" in result.stderr.lower():
        return False, b""

    raise RuntimeError("Cannot read crontab")


def write_private(path, data):

    fd = os.open(
        str(path),
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600
    )

    with os.fdopen(fd, "wb") as stream:

        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def create_backup(
    root=ROOT,
    backup_root=BACKUP_ROOT,
    cron_reader=None
):

    if cron_reader is None:
        cron_reader = read_crontab

    root = Path(root).resolve()
    backup_root = Path(backup_root).resolve()

    if (
        root == backup_root
        or root in backup_root.parents
    ):
        raise RuntimeError(
            "Backup must be outside project"
        )

    for relative in REQUIRED_FILES:

        path = root / relative

        if (
            not path.is_file()
            or path.is_symlink()
        ):
            raise RuntimeError(
                "Missing required file: " + relative
            )

    backup_root.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700
    )

    info = backup_root.stat()

    if (
        info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) & 0o077
    ):
        raise RuntimeError(
            "Backup directory is not private"
        )

    folder = Path(tempfile.mkdtemp(
        prefix="software-backup-",
        dir=str(backup_root)
    ))

    snapshot = folder / "library"

    cron_exists, cron = cron_reader()

    before = {
        relative: sha256_file(root / relative)
        for relative in REQUIRED_FILES
    }

    try:

        shutil.copytree(
            root,
            snapshot,
            symlinks=True,
            ignore=copy_ignore(root)
        )

        for relative in REQUIRED_FILES:

            expected = before[relative]

            if (
                sha256_file(snapshot / relative)
                    != expected
                or sha256_file(root / relative)
                    != expected
            ):
                raise RuntimeError(
                    "Configuration changed during backup"
                )

        if cron_reader() != (cron_exists, cron):
            raise RuntimeError(
                "Crontab changed during backup"
            )

        write_private(
            folder / "crontab.txt",
            cron
        )

        files = inventory(snapshot)

        manifest = {
            "schema_version": 1,
            "backup_engine": VERSION,
            "created_at": datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat(),
            "library_version": (
                snapshot / "version"
            ).read_text().strip(),
            "crontab_present": cron_exists,
            "crontab_sha256": hashlib.sha256(
                cron
            ).hexdigest(),
            "files": files
        }

        write_private(
            folder / "manifest.json",
            (
                json.dumps(
                    manifest,
                    indent=2,
                    ensure_ascii=False
                ) + "\n"
            ).encode("utf-8")
        )

        verify_backup(folder)

        write_private(
            folder / "COMPLETE",
            b"OK\n"
        )

    except Exception:

        # Unvollstaendige Sicherung bleibt
        # zur Diagnose erhalten, ohne COMPLETE.
        raise

    return folder


def verify_backup(folder):

    folder = Path(folder)

    manifest = json.loads(
        (folder / "manifest.json").read_text()
    )

    if manifest["schema_version"] != 1:
        raise RuntimeError(
            "Unsupported backup schema"
        )

    snapshot = folder / "library"

    actual = inventory(snapshot)

    if actual != manifest["files"]:
        raise RuntimeError(
            "Backup integrity check failed"
        )

    if sha256_file(
        folder / "crontab.txt"
    ) != manifest["crontab_sha256"]:
        raise RuntimeError(
            "Crontab checksum mismatch"
        )

    return {
        "verified": True,
        "files": sum(
            item["type"] == "file"
            for item in actual.values()
        ),
        "bytes": sum(
            item.get("size", 0)
            for item in actual.values()
        ),
        "library_version":
            manifest["library_version"]
    }


def restore_preview(folder):

    """Wiederherstellung ausschliesslich
    in einem neuen temporaeren Testverzeichnis.
    Keine produktive Wiederherstellung.
    """

    folder = Path(folder)

    if not (folder / "COMPLETE").is_file():
        raise RuntimeError("Incomplete backup")

    verify_backup(folder)

    with tempfile.TemporaryDirectory(
        prefix="ask-restore-test-"
    ) as directory:

        target = Path(directory) / "library"

        shutil.copytree(
            folder / "library",
            target,
            symlinks=True
        )

        expected = inventory(folder / "library")
        actual = inventory(target)

        if expected != actual:
            raise RuntimeError(
                "Restore verification failed"
            )

        return {
            "restored": True,
            "verified": True,
            "files_and_directories": len(actual),
            "production_changed": False
        }
