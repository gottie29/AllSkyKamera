"""AllSkyKamera central update entry point."""

import argparse
import json
import sys
import subprocess
import tempfile

from pathlib import Path

from updater import __version__
from updater.release import version_status
from updater.preflight import inspect
from updater.state import read_status
from updater.download import download_release
from updater.planner import build_plan

ROOT = Path(__file__).resolve().parents[1]


def installation_enabled():

    runtime = (
        Path.home()
        / ".local/lib/allskykamera-updater/runtime/update_runtime.py"
    )

    if not runtime.is_file():
        return False

    try:

        result = subprocess.run(
            [
                "/usr/bin/python3",
                "-I", "-B",
                str(runtime),
                "--status"
            ],
            capture_output=True,
            text=True,
            timeout=15
        )

        if result.returncode != 0:
            return False

        status = json.loads(result.stdout)

        return status.get(
            "installation_enabled"
        ) is True

    except Exception:

        return False


def main():

    parser = argparse.ArgumentParser(
        description="AllSkyKamera Update Engine"
    )

    modes = parser.add_mutually_exclusive_group()

    modes.add_argument(
        "--check", action="store_true"
    )

    modes.add_argument(
        "--dry-run", action="store_true"
    )

    modes.add_argument(
        "--status", action="store_true"
    )

    modes.add_argument(
        "--plan", action="store_true"
    )

    modes.add_argument(
        "--apply", action="store_true"
    )

    modes.add_argument(
        "--rollback", action="store_true"
    )

    parser.add_argument(
        "--json", action="store_true"
    )

    args = parser.parse_args()

    if args.plan:

        try:

            with tempfile.TemporaryDirectory(
                prefix="ask-update-plan-"
            ) as directory:

                destination = (
                    Path(directory) / "download"
                )

                release = download_release(
                    ROOT, destination
                )

                plan = build_plan(
                    ROOT,
                    destination,
                    release["commit"]
                )

                preflight = inspect(ROOT)

                result = {
                    "engine_version": __version__,
                    "mode": "plan",
                    "release": release,
                    "plan": plan,
                    "preflight": preflight,
                    "installation_enabled": installation_enabled()
                }

                print(json.dumps(
                    result,
                    indent=2,
                    ensure_ascii=False
                ))

                if (
                    not plan["plan_valid"]
                    or not preflight["preflight_passed"]
                ):
                    return 3

                return 0

        except Exception as exc:

            print(
                "Update planning failed:",
                type(exc).__name__,
                file=sys.stderr
            )

            return 1

    if args.apply or args.rollback:

        print(
            "Installation and rollback are disabled "
            "in development version 0.5.2.",
            file=sys.stderr
        )

        return 2

    try:

        result = {
            "engine_version": __version__,
            "installation_enabled": installation_enabled()
        }

        if args.status:

            result["mode"] = "status"
            result["preflight"] = inspect(ROOT)
            result["update_state"] = read_status()

        else:

            result["mode"] = (
                "dry-run" if args.dry_run else "check"
            )

            result["release"] = version_status(ROOT)

            if args.dry_run:
                result["preflight"] = inspect(ROOT)

        if args.json:

            print(json.dumps(
                result,
                indent=2,
                ensure_ascii=False
            ))

        else:

            print(
                "AllSkyKamera Update Engine v"
                + __version__
            )

            print("Mode:", result["mode"])

            release = result.get("release")

            if release:

                print()
                print(
                    "Local version:",
                    release["local_version"]
                )

                print(
                    "Remote version:",
                    release["remote_version"]
                    or "unavailable"
                )

                print(
                    "Version status:",
                    release["status"]
                )

            preflight = result.get("preflight")

            if preflight:

                print()
                print("=== PREFLIGHT ===")

                print(
                    "Camera:",
                    preflight["config"]["camera"]
                )

                print(
                    "Interface:",
                    preflight["config"]["interface"]
                )

                print(
                    "Python:",
                    preflight["python"]
                )

                print(
                    "Free space:",
                    round(
                        preflight["disk"]["free_bytes"]
                        / 1024**3, 2
                    ),
                    "GiB"
                )

                print(
                    "Git branch:",
                    preflight["git"]["branch"]
                )

                for warning in preflight["warnings"]:
                    print("WARNING:", warning)

                for blocker in preflight["blockers"]:
                    print("BLOCKER:", blocker)

                print(
                    "Preflight:",
                    "PASS"
                    if preflight["preflight_passed"]
                    else "BLOCKED"
                )

            print()
            print("No installation performed.")

        if (
            result.get("preflight")
            and not result["preflight"]["preflight_passed"]
        ):
            return 3

        if (
            result.get("release")
            and not result["release"]["remote_reachable"]
        ):
            return 4

        return 0

    except Exception as exc:

        print(
            "Update Engine error:",
            type(exc).__name__,
            file=sys.stderr
        )

        return 1


if __name__ == "__main__":
    raise SystemExit(main())
