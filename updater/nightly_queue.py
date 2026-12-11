"""Persistent Nightly retry queue for AllSkyKamera."""

import datetime
import fcntl
import json
import os
import re
import stat
import tempfile

from contextlib import contextmanager
from pathlib import Path

VERSION = "0.5.6"

MODULES = {
    "scripts.run_nightly_upload_tj_api": "tj",
    "scripts.run_nightly_upload_indi_api": "indi"
}


def sync_directory(path):

    fd = os.open(
        str(path),
        os.O_RDONLY | os.O_DIRECTORY
    )

    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def validate_date(value):

    if not re.fullmatch(r"[0-9]{8}", value):
        raise ValueError("Invalid Nightly date")

    date = datetime.datetime.strptime(
        value, "%Y%m%d"
    ).date()

    if date.strftime("%Y%m%d") != value:
        raise ValueError("Invalid Nightly date")

    return value


def observation_date(args, today=None):

    if len(args) > 1:
        raise ValueError("Invalid Nightly arguments")

    if args:
        return validate_date(args[0])

    if today is None:
        today = datetime.date.today()

    return (
        today - datetime.timedelta(days=1)
    ).strftime("%Y%m%d")


def queue_directory(directory):

    path = Path(directory) / "nightly_queue"

    path.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700
    )

    info = path.lstat()

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) & 0o077
        or path.resolve() != path.absolute()
    ):

        raise RuntimeError("Unsafe Nightly queue")

    sync_directory(path.parent)

    return path


@contextmanager
def queue_lock(folder, blocking=True):

    fd = os.open(
        str(folder / ".queue.lock"),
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
            raise RuntimeError("Unsafe queue lock")

        flags = fcntl.LOCK_EX

        if not blocking:
            flags |= fcntl.LOCK_NB

        fcntl.flock(fd, flags)

        yield

    finally:
        os.close(fd)


def atomic_json(path, value):

    fd, temporary = tempfile.mkstemp(
        prefix=".nightly-",
        dir=str(path.parent)
    )

    try:

        with os.fdopen(fd, "w") as stream:

            json.dump(
                value,
                stream,
                indent=2
            )

            stream.write("\n")
            stream.flush()

            os.fsync(stream.fileno())

        os.replace(temporary, path)

        sync_directory(path.parent)

    finally:

        if os.path.exists(temporary):
            os.unlink(temporary)


def record_name(module, date):

    if module not in MODULES:
        raise ValueError("Unsupported Nightly module")

    validate_date(date)

    return (
        date + "-" + MODULES[module] + ".json"
    )


def enqueue(directory, module, date):

    name = record_name(module, date)

    folder = queue_directory(directory)

    with queue_lock(folder):

        target = folder / name

        if os.path.lexists(target):

            read_record(target)

            return False

        atomic_json(target, {
            "schema_version": 1,
            "module": module,
            "observation_date": date,
            "created_at": datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat(),
            "attempts": 0,
            "last_attempt": None,
            "last_returncode": None
        })

        return True


def read_record(path):

    info = path.lstat()

    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) & 0o077
        or info.st_size > 16384
    ):
        raise RuntimeError("Invalid queue record")

    record = json.loads(path.read_text())

    if record.get("schema_version") != 1:
        raise RuntimeError("Invalid queue schema")

    expected = record_name(
        record["module"],
        record["observation_date"]
    )

    if path.name != expected:
        raise RuntimeError("Queue record mismatch")

    return record


def drain_one(directory, active_module, execute):

    folder = queue_directory(directory)

    try:

        with queue_lock(folder, blocking=False):

            records = sorted(
                folder.glob("*.json")
            )

            if not records:
                return "empty"

            for path in records:

                record = read_record(path)

                # Do not execute TJ uploads on an
                # installation changed to INDI, or vice versa.

                if record["module"] != active_module:
                    continue

                record["attempts"] += 1

                record["last_attempt"] = (
                    datetime.datetime.now(
                        datetime.timezone.utc
                    ).isoformat()
                )

                atomic_json(path, record)

                rc = execute(
                    record["module"],
                    record["observation_date"]
                )

                record["last_returncode"] = rc

                if rc == 0:

                    path.unlink()

                    sync_directory(folder)

                    return "uploaded"

                atomic_json(path, record)

                return "retry_required"

            return "interface_review_required"

    except BlockingIOError:

        return "queue_busy"
