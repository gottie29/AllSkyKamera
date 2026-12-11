#!/usr/bin/env python3
"""Independent AllSkyKamera update runtime."""

import argparse
import json
import sys
import subprocess
import tempfile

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

VERSION = "0.5.6"

ROOT = Path.home() / "AllSkyKamera"

STATE = (
    Path.home()
    / ".local/state/allskykamera/updater"
)

# Production write activation remains a separate
# acceptance step following end-to-end testing.

WRITE_ENABLED = True
RECOVERY_ENABLED = True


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

    result = upload_configuration(result)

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
