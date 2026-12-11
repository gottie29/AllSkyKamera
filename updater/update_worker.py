"""Execute a locally requested update outside SetupUI."""

import fcntl
import json
import os
import subprocess
import tempfile
import sys

from pathlib import Path

STATE = (
    Path.home()
    / ".local/state/allskykamera/updater"
)

RUNTIME = (
    Path(__file__).resolve().parent
    / "update_runtime.py"
)


def save_result(result):

    fd, temporary = tempfile.mkstemp(
        prefix=".update-result-",
        dir=str(STATE)
    )

    try:

        with os.fdopen(fd, "w") as stream:

            json.dump(result, stream)
            stream.flush()
            os.fsync(stream.fileno())

        os.replace(
            temporary,
            STATE / "update-result.json"
        )

    finally:

        if os.path.exists(temporary):
            os.unlink(temporary)


def main():

    request = STATE / "update.request"

    if not request.is_file():
        return 0

    fd = os.open(
        str(STATE / "request.lock"),
        os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
        0o600
    )

    try:

        try:
            fcntl.flock(
                fd,
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )

        except BlockingIOError:
            return 0

        if not request.is_file():
            return 0

        request.unlink()

        if (STATE / "maintenance.pending").exists():
            print("Update blocked: recovery required")

            save_result({
                "status": "blocked",
                "error": "recovery_required",
                "returncode": 3
            })

            return 3

        print("Starting requested update", flush=True)

        result = subprocess.run(
            [
                "/usr/bin/python3",
                "-I", "-B",
                str(RUNTIME),
                "--apply", "--json"
            ],
            pass_fds=(fd,),
            capture_output=True,
            text=True
        )

        print(result.stdout, end="", flush=True)

        if result.stderr:

            print(
                result.stderr,
                end="",
                file=sys.stderr,
                flush=True
            )

        try:

            outcome = json.loads(result.stdout)

            if not isinstance(outcome, dict):
                raise ValueError("Invalid runtime result")

        except Exception:

            outcome = {
                "status": "error",
                "error": "runtime_result_unavailable"
            }

        outcome["returncode"] = result.returncode

        save_result(outcome)

        return result.returncode

    finally:
        os.close(fd)


if __name__ == "__main__":
    raise SystemExit(main())
