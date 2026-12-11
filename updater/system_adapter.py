"""AllSkyKamera system integration.

Provides explicit system adapters for production
transactions. No update is started on import.
"""

import datetime
import json
import os
import re
import stat
import subprocess
import time
import urllib.request

from pathlib import Path

from updater.backup import (
    verify_backup,
    sha256_file
)

from updater.transaction import (
    fsync_directory,
    safe_target
)

VERSION = "0.5.4"

SERVICE = "allsky-setupui.service"

ROOT = Path.home() / "AllSkyKamera"

RUNNER = (
    Path.home()
    / ".local/lib/allskykamera-updater/job_runner.py"
)

HEALTH_URL = "http://127.0.0.1:5001/health"

NIGHTLY_MODULES = {
    "scripts.run_nightly_upload_tj_api",
    "scripts.run_nightly_upload_indi_api"
}


def run_command(
    args,
    data=None,
    timeout=30
):

    result = subprocess.run(
        args,
        input=data,
        capture_output=True,
        timeout=timeout,
        env={
            **os.environ,
            "LC_ALL": "C"
        }
    )

    if result.returncode != 0:

        raise RuntimeError(
            "system_command_failed:"
            + Path(args[0]).name
        )

    return result.stdout


class SystemAdapter:

    def read_crontab(self):

        result = subprocess.run(
            ["/usr/bin/crontab", "-l"],
            capture_output=True,
            timeout=15,
            env={
                **os.environ,
                "LC_ALL": "C"
            }
        )

        if result.returncode == 0:

            return True, result.stdout

        if (
            b"no crontab for"
            in result.stderr.lower()
        ):

            return False, b""

        raise RuntimeError(
            "crontab_read_failed"
        )

    def replace_crontab(
        self,
        expected,
        replacement
    ):

        if self.read_crontab() != expected:

            raise RuntimeError(
                "crontab_changed_concurrently"
            )

        exists, content = replacement

        if exists:

            run_command(
                ["/usr/bin/crontab", "-"],
                data=content
            )

        elif expected[0]:

            run_command(
                ["/usr/bin/crontab", "-r"]
            )

        if self.read_crontab() != replacement:

            raise RuntimeError(
                "crontab_verification_failed"
            )

    def service_active(self):

        result = subprocess.run(
            [
                "/usr/bin/systemctl",
                "is-active",
                SERVICE
            ],
            capture_output=True,
            timeout=15
        )

        state = result.stdout.decode().strip()

        if state == "active":
            return True

        if state in ("inactive", "failed"):
            return False

        raise RuntimeError(
            "unexpected_service_state"
        )

    def stop_service(self):

        run_command(
            [
                "/usr/bin/sudo", "-n",
                "/usr/bin/systemctl",
                "stop", SERVICE
            ],
            timeout=120
        )

        if self.service_active():

            raise RuntimeError(
                "setupui_stop_failed"
            )

    def start_service(self):

        run_command(
            [
                "/usr/bin/sudo", "-n",
                "/usr/bin/systemctl",
                "start", SERVICE
            ],
            timeout=120
        )

        if not self.service_active():

            raise RuntimeError(
                "setupui_start_failed"
            )

        self.verify_health()

    def verify_health(self, timeout=30):

        deadline = (
            time.monotonic() + timeout
        )

        while time.monotonic() < deadline:

            try:

                with urllib.request.urlopen(
                    HEALTH_URL,
                    timeout=2
                ) as response:

                    result = json.loads(
                        response.read(4096)
                    )

                if (
                    result.get("status") == "ok"
                    and result.get("service")
                        == "setupui"
                ):

                    return True

            except Exception:
                pass

            time.sleep(1)

        raise RuntimeError(
            "setupui_healthcheck_failed"
        )


def nightly_schedules(
    raw,
    root=ROOT,
    runner=RUNNER
):

    from askutils.utils.cron_runtime import (
        parse_library_command
    )

    schedules = []

    for line in raw.splitlines():

        line = line.strip()

        if not line or line.startswith("#"):
            continue

        # A timezone override needs separate
        # scheduling support.

        if re.match(
            r"^(CRON_TZ|TZ)\s*=",
            line
        ):

            raise RuntimeError(
                "cron_timezone_review_required"
            )

        if not re.search(
            r"\b(?:run_nightly_upload"
            r"(?:_tj_api|_indi_api|_api)?)\b",
            line
        ):

            continue

        fields = line.split(None, 5)

        if len(fields) != 6:

            raise RuntimeError(
                "unsupported_nightly_schedule"
            )

        minute, hour, day, month, weekday, cmd = fields

        identity = parse_library_command(
            cmd, root
        )

        if (
            identity is None
            or identity[0] not in NIGHTLY_MODULES
            or identity[1]
        ):

            raise RuntimeError(
                "unsupported_nightly_command"
            )

        if (
            day != "*"
            or month != "*"
            or weekday != "*"
            or not minute.isdigit()
            or not hour.isdigit()
        ):

            raise RuntimeError(
                "unsupported_nightly_schedule"
            )

        minute = int(minute)
        hour = int(hour)

        if not (
            0 <= minute <= 59
            and 0 <= hour <= 23
        ):

            raise RuntimeError(
                "invalid_nightly_schedule"
            )

        schedules.append({
            "module": identity[0],
            "hour": hour,
            "minute": minute
        })

    if len(schedules) != 1:

        raise RuntimeError(
            "nightly_schedule_review_required"
        )

    return schedules


def nightly_window(
    raw,
    now=None,
    margin=30
):

    if now is None:

        now = datetime.datetime.now()

    schedules = nightly_schedules(raw)

    current = now.hour * 60 + now.minute

    result = []

    for item in schedules:

        scheduled = (
            item["hour"] * 60
            + item["minute"]
        )

        difference = (
            (current - scheduled + 720)
            % 1440
        ) - 720

        result.append({
            **item,
            "minutes_from_schedule": difference,
            "blocked": abs(difference) <= margin
        })

    return {
        "allowed": not any(
            item["blocked"]
            for item in result
        ),
        "margin_minutes": margin,
        "schedules": result
    }


def verify_rollback_coverage(
    root,
    backup,
    affected_files,
    added_files
):

    root = Path(root)
    backup = Path(backup)

    if not (backup / "COMPLETE").is_file():

        raise RuntimeError(
            "backup_incomplete"
        )

    verify_backup(backup)

    snapshot = backup / "library"

    added = set(added_files)

    for relative in affected_files:

        source = safe_target(
            root, relative
        )

        saved = safe_target(
            snapshot, relative
        )

        if relative in added:

            if (
                os.path.lexists(source)
                or os.path.lexists(saved)
            ):

                raise RuntimeError(
                    "new_file_collision"
                )

            continue

        if not source.is_file():

            raise RuntimeError(
                "rollback_source_missing"
            )

        if not saved.is_file():

            raise RuntimeError(
                "rollback_backup_missing"
            )

        if sha256_file(source) != sha256_file(saved):

            raise RuntimeError(
                "rollback_backup_content_mismatch"
            )

        if (
            stat.S_IMODE(source.stat().st_mode)
            != stat.S_IMODE(saved.stat().st_mode)
        ):

            raise RuntimeError(
                "rollback_backup_mode_mismatch"
            )

    return True


def make_backup_durable(backup):

    backup = Path(backup)

    for directory, dirs, files in os.walk(
        backup,
        topdown=False,
        followlinks=False
    ):

        for name in files:

            path = Path(directory) / name

            if path.is_symlink():
                continue

            fd = os.open(
                str(path),
                os.O_RDONLY | os.O_NOFOLLOW
            )

            try:
                os.fsync(fd)
            finally:
                os.close(fd)

        fsync_directory(directory)

    fsync_directory(backup.parent)
