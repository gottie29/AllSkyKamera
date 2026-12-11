"""Execute a locally requested update outside SetupUI."""

import fcntl
import json
import os
import subprocess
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
            return 3

        print("Starting requested update", flush=True)

        result = subprocess.run(
            [
                "/usr/bin/python3",
                "-I", "-B",
                str(RUNTIME),
                "--apply", "--json"
            ],
            pass_fds=(fd,)
        )

        return result.returncode

    finally:
        os.close(fd)


if __name__ == "__main__":
    raise SystemExit(main())
