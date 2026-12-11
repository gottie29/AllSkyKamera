#!/usr/bin/env python3
"""Independent AllSkyKamera update runtime."""

import argparse
import json
import sys
import subprocess
import tempfile
import ctypes
import os
import shutil
import hashlib

from pathlib import Path

sys.path.insert(
    0,
    str(Path(__file__).resolve().parent)
)

from updater.state import read_status
from updater.history import read_history
from updater.preflight import inspect
from updater.download import download_release

from updater.coordination import (
    maintenance_required
)

from updater.production import (
    apply_update,
    recover_update,
    manual_rollback
)

from updater.system_adapter import SystemAdapter

VERSION = "0.5.7"

ROOT = Path.home() / "AllSkyKamera"

STATE = (
    Path.home()
    / ".local/state/allskykamera/updater"
)

# Production write activation remains a separate
# acceptance step following end-to-end testing.

WRITE_ENABLED = True
RECOVERY_ENABLED = True


def directory_digest(directory):

    directory = Path(directory)
    digest = hashlib.sha256()

    for path in sorted(directory.rglob("*")):

        if "__pycache__" in path.parts:
            continue

        if path.suffix == ".pyc":
            continue

        if path.is_symlink():
            raise RuntimeError("runtime_symlink")

        if path.is_file():

            digest.update(
                str(path.relative_to(directory)).encode()
                + b"\\0"
            )

            digest.update(
                hashlib.sha256(path.read_bytes()).digest()
            )

    return digest.hexdigest()


def exchange_directories(first, second):

    libc = ctypes.CDLL(None, use_errno=True)

    rename = libc.renameat2

    rename.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint
    ]

    rename.restype = ctypes.c_int

    if rename(
        -100, os.fsencode(first),
        -100, os.fsencode(second),
        2
    ) != 0:

        number = ctypes.get_errno()

        raise OSError(number, os.strerror(number))


def refresh_runtime(root, external):

    from updater.coordination import sync_directory

    root = Path(root)
    external = Path(external)

    runtime = external / "runtime"

    if not runtime.is_dir() or runtime.is_symlink():
        raise RuntimeError("invalid_runtime")

    staged = Path(tempfile.mkdtemp(
        prefix=".runtime-refresh-",
        dir=str(external)
    ))

    exchanged = False

    try:

        shutil.copytree(
            root / "updater",
            staged / "updater",
            ignore=shutil.ignore_patterns(
                "__pycache__", "*.pyc"
            )
        )

        migration = staged / "askutils/utils"
        migration.mkdir(parents=True)

        for name in ("migration.py", "cron_runtime.py"):

            shutil.copy2(
                root / "askutils/utils" / name,
                migration / name
            )

        shutil.copy2(
            root / "updater/runtime_entry.py",
            staged / "update_runtime.py"
        )

        shutil.copy2(
            root / "updater/update_worker.py",
            staged / "update_worker.py"
        )

        for path in staged.rglob("*.py"):

            compile(
                path.read_bytes(),
                str(path),
                "exec"
            )

        if directory_digest(staged) == directory_digest(runtime):
            return "already_current"

        check = subprocess.run(
            [
                "/usr/bin/python3",
                "-I", "-B",
                str(staged / "update_runtime.py"),
                "--status"
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=True
        )

        status = json.loads(check.stdout)

        if not status.get("installation_enabled"):
            raise RuntimeError("new_runtime_disabled")

        if not status.get("recovery_enabled"):
            raise RuntimeError("new_recovery_disabled")

        for folder, dirs, files in os.walk(
            staged, topdown=False
        ):

            for name in files:

                with open(Path(folder) / name, "rb") as stream:
                    os.fsync(stream.fileno())

            sync_directory(folder)

        # The old runtime stays available at the staged path
        # after the atomic exchange.

        exchange_directories(runtime, staged)

        exchanged = True

        sync_directory(external)

        return "updated"

    finally:

        if not exchanged and staged.exists():
            shutil.rmtree(staged)


def refresh_after_transaction(result):

    from updater.coordination import (
        file_lock,
        private_directory,
        maintenance_required
    )

    if result.get("status") not in (
        "committed", "rolled_back"
    ):
        return result

    result["runtime_refresh"] = "failed"
    result["configuration_uploaded"] = False

    try:

        directory = private_directory(STATE)

        with file_lock(
            directory / "update-intent.lock",
            exclusive=True
        ):

            with file_lock(
                directory / "process.lock",
                exclusive=True,
                timeout=60
            ):

                if maintenance_required(directory):
                    raise RuntimeError("maintenance_pending")

                journal = json.loads(
                    (directory / "transaction.json").read_text()
                )

                if journal["status"] != result["status"]:
                    raise RuntimeError("transaction_changed")

                expected = (
                    journal["target_commit"]
                    if result["status"] == "committed"
                    else journal["old_commit"]
                )

                head = subprocess.check_output(
                    ["git", "rev-parse", "HEAD"],
                    cwd=str(ROOT),
                    text=True
                ).strip()

                if head != expected:
                    raise RuntimeError("commit_mismatch")

                subprocess.run(
                    ["git", "diff", "--quiet"],
                    cwd=str(ROOT),
                    check=True
                )

                subprocess.run(
                    ["git", "diff", "--cached", "--quiet"],
                    cwd=str(ROOT),
                    check=True
                )

                if result["status"] == "committed":

                    try:

                        result["runtime_refresh"] = refresh_runtime(
                            ROOT,
                            Path.home()
                            / ".local/lib/allskykamera-updater"
                        )

                    except Exception as exc:

                        result["runtime_refresh_error"] = (
                            type(exc).__name__
                        )

                else:

                    # Keep the working updater during a
                    # library rollback.

                    result["runtime_refresh"] = "retained"

                result = upload_configuration(result)

    except Exception as exc:

        result["runtime_refresh_error"] = type(exc).__name__

    return result


def upload_configuration(result):

    if result.get("status") not in (
        "committed", "rolled_back"
    ):
        return result

    try:

        proc = subprocess.run(
            [
                "/usr/bin/python3",
                "-m",
                "scripts.upload_config_json",
                "--no-jitter"
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=180
        )

        result["configuration_uploaded"] = (
            proc.returncode == 0
        )

    except Exception:

        result["configuration_uploaded"] = False

    return result


def output(result, code=0):

    result = refresh_after_transaction(result)

    print(json.dumps(
        result,
        indent=2,
        ensure_ascii=False
    ))

    return code


def main():

    parser = argparse.ArgumentParser()

    modes = parser.add_mutually_exclusive_group(
        required=True
    )

    for name in (
        "status",
        "history",
        "apply",
        "recover",
        "rollback"
    ):

        modes.add_argument(
            "--" + name,
            action="store_true"
        )

    parser.add_argument(
        "--json", action="store_true"
    )

    parser.add_argument(
        "--limit", type=int, default=20
    )

    args = parser.parse_args()

    if args.status:

        return output({
            "runtime_version": VERSION,
            "installation_enabled": WRITE_ENABLED,
            "recovery_enabled": RECOVERY_ENABLED,
            "maintenance_pending":
                maintenance_required(STATE),
            "update_state": read_status(STATE)
        })

    if args.history:

        return output({
            "runtime_version": VERSION,
            "history": read_history(
                STATE,
                limit=max(0, min(args.limit, 1000))
            )
        })

    if args.apply:

        preflight = inspect(ROOT)

        if not preflight["preflight_passed"]:

            return output({
                "status": "blocked",
                "error": "preflight_failed",
                "blockers": preflight["blockers"]
            }, 3)

    if args.recover:

        if not RECOVERY_ENABLED:

            return output({
                "status": "blocked",
                "error": "recovery_disabled"
            }, 2)

        return output(
            recover_update(
                ROOT,
                STATE,
                SystemAdapter()
            )
        )

    if not WRITE_ENABLED:

        return output({
            "status": "blocked",
            "error": "production_acceptance_required"
        }, 2)

    system = SystemAdapter()

    if args.apply:

        if maintenance_required(STATE):

            return output({
                "status": "blocked",
                "error": "recovery_required"
            }, 3)

        with tempfile.TemporaryDirectory(
            prefix="ask-production-download-"
        ) as directory:

            downloaded = Path(directory) / "download"

            release = download_release(
                ROOT, downloaded
            )

            result = apply_update(
                ROOT,
                STATE,
                downloaded,
                release["commit"],
                system
            )

        return output(
            result,
            0 if result["status"] == "committed" else 3
        )

    if args.rollback:

        result = manual_rollback(
            ROOT, STATE, system
        )

        return output(
            result,
            0 if result["status"] == "rolled_back" else 3
        )

    return output(
        recover_update(
            ROOT, STATE, system
        )
    )


if __name__ == "__main__":

    try:

        raise SystemExit(main())

    except Exception as exc:

        raise SystemExit(output({
            "status": "error",
            "error": type(exc).__name__,
            "maintenance_pending":
                maintenance_required(STATE)
        }, 1))
