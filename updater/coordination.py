"""Cooperative process coordination for AllSkyKamera."""

import fcntl
import os
import stat
import time

from contextlib import contextmanager
from pathlib import Path

VERSION = "0.5.2"

STATE_ROOT = (
    Path.home() / ".local/state/allskykamera/updater"
)


class BusyError(RuntimeError):
    pass


def private_directory(directory):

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
            "Unsafe coordination directory"
        )

    return directory


def sync_directory(directory):

    fd = os.open(
        str(directory),
        os.O_RDONLY | os.O_DIRECTORY
    )

    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def file_lock(path, exclusive, timeout=0):

    fd = os.open(
        str(path),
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
                "Invalid coordination lock"
            )

        operation = (
            fcntl.LOCK_EX
            if exclusive
            else fcntl.LOCK_SH
        )

        deadline = (
            time.monotonic() + timeout
        )

        while True:

            try:

                fcntl.flock(
                    fd,
                    operation | fcntl.LOCK_NB
                )

                break

            except BlockingIOError:

                if time.monotonic() >= deadline:
                    raise BusyError(
                        "coordination_timeout"
                    )

                time.sleep(0.05)

        yield

    finally:
        os.close(fd)


def maintenance_required(directory):

    marker = Path(directory) / "maintenance.pending"

    return os.path.lexists(marker)


def create_marker(directory):

    marker = directory / "maintenance.pending"

    fd = os.open(
        str(marker),
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | os.O_NOFOLLOW,
        0o600
    )

    with os.fdopen(fd, "wb") as stream:

        stream.write(b"UPDATE_PENDING\n")
        stream.flush()
        os.fsync(stream.fileno())

    sync_directory(directory)


def remove_marker(directory):

    marker = directory / "maintenance.pending"

    marker.unlink()

    sync_directory(directory)


@contextmanager
def library_process(directory=STATE_ROOT):

    directory = private_directory(directory)

    if maintenance_required(directory):
        raise BusyError(
            "maintenance_pending"
        )

    with file_lock(
        directory / "process.lock",
        exclusive=False
    ):

        if maintenance_required(directory):
            raise BusyError(
                "maintenance_pending"
            )

        yield


@contextmanager
def maintenance(
    directory=STATE_ROOT,
    timeout=300
):

    directory = private_directory(directory)

    with file_lock(
        directory / "update-intent.lock",
        exclusive=True
    ):

        if maintenance_required(directory):
            raise BusyError(
                "recovery_required"
            )

        create_marker(directory)

        entered = False

        try:

            with file_lock(
                directory / "process.lock",
                exclusive=True,
                timeout=timeout
            ):

                entered = True

                # The caller must explicitly confirm
                # that the transaction is complete.

                result = {"completed": False}

                yield result

                if result["completed"] is True:
                    remove_marker(directory)

        except BaseException:

            if not entered:

                # No installation has started.
                remove_marker(directory)

            # After entry, retain the marker until
            # successful recovery or confirmation.
            raise


@contextmanager
def recovery(
    directory=STATE_ROOT,
    timeout=300
):

    directory = private_directory(directory)

    with file_lock(
        directory / "update-intent.lock",
        exclusive=True
    ):

        if not maintenance_required(directory):
            raise RuntimeError(
                "no_pending_maintenance"
            )

        with file_lock(
            directory / "process.lock",
            exclusive=True,
            timeout=timeout
        ):

            result = {"completed": False}

            yield result

            if result["completed"] is True:
                remove_marker(directory)
