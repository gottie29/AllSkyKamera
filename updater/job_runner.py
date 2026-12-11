#!/usr/bin/env python3
"""Independent AllSkyKamera job runner v0.5.3."""

import fcntl
import os
import re
import stat
import shlex
import subprocess
import sys

from pathlib import Path

sys.path.insert(
    0,
    str(Path(__file__).resolve().parent)
)

from nightly_queue import (
    MODULES,
    observation_date,
    enqueue,
    drain_one
)

VERSION = "0.5.6"

ROOT = Path.home() / "AllSkyKamera"

STATE = (
    Path.home()
    / ".local/state/allskykamera/updater"
)

MODULE_RE = re.compile(
    r"scripts\.[A-Za-z_][A-Za-z0-9_]*"
)


def acquire_job_lock(directory):

    directory = Path(directory)

    directory.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700
    )

    info = directory.lstat()

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) & 0o077
        or directory.resolve() != directory.absolute()
    ):
        raise RuntimeError(
            "Unsafe updater state directory"
        )

    marker = directory / "maintenance.pending"

    if os.path.lexists(marker):
        return None

    fd = os.open(
        str(directory / "process.lock"),
        os.O_RDWR
        | os.O_CREAT
        | os.O_NOFOLLOW
        | os.O_CLOEXEC,
        0o600
    )

    try:

        info = os.fstat(fd)

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077
        ):
            raise RuntimeError(
                "Invalid process lock"
            )

        try:
            fcntl.flock(
                fd,
                fcntl.LOCK_SH
                | fcntl.LOCK_NB
            )

        except BlockingIOError:
            os.close(fd)
            return None

        # Recheck after acquiring the lock.

        if os.path.lexists(marker):

            os.close(fd)
            return None

        return fd

    except BaseException:

        os.close(fd)
        raise


def validate_arguments(args):

    if (
        len(args) < 2
        or args[0] != "-m"
        or not MODULE_RE.fullmatch(args[1])
    ):
        raise ValueError(
            "Invalid library module"
        )


def active_nightly_module():

    proc = subprocess.run(
        ["/usr/bin/crontab", "-l"],
        capture_output=True,
        text=True,
        timeout=15
    )

    if proc.returncode != 0:
        raise RuntimeError("Crontab unavailable")

    modules = []

    for line in proc.stdout.splitlines():

        line = line.strip()

        if not line or line.startswith("#"):
            continue

        fields = line.split(None, 5)

        if len(fields) != 6:
            continue

        try:
            tokens = shlex.split(fields[5])
        except ValueError:
            continue

        if (
            len(tokens) == 9
            and tokens[:4] == [
                "cd",
                str(ROOT),
                "&&",
                "/usr/bin/python3"
            ]
            and tokens[4:6] == ["-I", "-B"]
            and tokens[6] == str(
                Path(__file__).resolve()
            )
            and tokens[7] == "-m"
            and tokens[8] in MODULES
        ):
            modules.append(tokens[8])

    if len(modules) != 1:

        raise RuntimeError(
            "Nightly interface review required"
        )

    return modules[0]


def drain_nightly():

    if Path.cwd().resolve() != ROOT.resolve():
        raise RuntimeError(
            "Unexpected working directory"
        )

    fd = acquire_job_lock(STATE)

    if fd is None:
        return 0

    try:

        def execute(module, date):

            return subprocess.run(
                [
                    "/usr/bin/python3",
                    "-m", module, date
                ],
                cwd=str(ROOT),
                pass_fds=(fd,)
            ).returncode

        queue = STATE / "nightly_queue"

        if not queue.exists():
            return 0

        if not any(queue.glob("*.json")):
            return 0

        result = drain_one(
            STATE,
            active_nightly_module(),
            execute
        )

        if result not in ("empty", "queue_busy"):

            print(
                "AllSkyKamera Nightly recovery:",
                result
            )

        return (
            1
            if result in (
                "retry_required",
                "interface_review_required"
            )
            else 0
        )

    finally:
        os.close(fd)


def main():

    args = sys.argv[1:]

    try:

        if args == ["--drain-nightly"]:
            return drain_nightly()

        validate_arguments(args)

        if Path.cwd().resolve() != ROOT.resolve():
            raise RuntimeError(
                "Unexpected working directory"
            )

        fd = acquire_job_lock(STATE)

        if fd is None:

            if args[1] in MODULES:

                date = observation_date(args[2:])

                enqueue(
                    STATE,
                    args[1],
                    date
                )

                print(
                    "Nightly deferred:",
                    args[1],
                    date
                )

            return 0

        # Retain the shared lock for the entire
        # lifetime of the Python library process.

        os.set_inheritable(fd, True)

        try:

            os.execv(
                "/usr/bin/python3",
                ["/usr/bin/python3", *args]
            )

        finally:
            os.close(fd)

    except Exception as exc:

        print(
            "AllSkyKamera job runner:",
            type(exc).__name__,
            file=sys.stderr
        )

        return 1


if __name__ == "__main__":
    raise SystemExit(main())
