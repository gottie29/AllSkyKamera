#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import subprocess
import urllib.request
from typing import Dict, Any


PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
LOCAL_VERSION_PATH = os.path.join(PROJECT_ROOT, "version")

GITHUB_VERSION_URL = "https://raw.githubusercontent.com/gottie29/AllSkyKamera/main/version"

SETUPUI_SERVICE_NAME = "allsky-setupui.service"


def read_text_file(path: str) -> str:
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def fetch_github_version(url: str = GITHUB_VERSION_URL, timeout: int = 8) -> str:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            content = resp.read().decode("utf-8", errors="replace").strip()
            return content
    except Exception:
        return ""


def normalize_version(value: str) -> str:
    return (value or "").strip()


def parse_version_parts(version: str):
    """
    Macht aus '2026-03-25' oder '1.2.3' eine vergleichbare Struktur.
    Fallback: reiner Stringvergleich, wenn nichts Sinnvolles erkannt wird.
    """
    v = normalize_version(version)

    if not v:
        return ("",)

    if "-" in v:
        parts = v.split("-")
        if all(p.isdigit() for p in parts):
            return tuple(int(p) for p in parts)

    if "." in v:
        parts = v.split(".")
        if all(p.isdigit() for p in parts):
            return tuple(int(p) for p in parts)

    return (v,)


def is_github_newer(local_version: str, github_version: str) -> bool:
    local_v = normalize_version(local_version)
    github_v = normalize_version(github_version)

    if not github_v:
        return False
    if not local_v:
        return True

    try:
        return parse_version_parts(github_v) > parse_version_parts(local_v)
    except Exception:
        return github_v != local_v


def get_version_status() -> Dict[str, Any]:
    local_version = read_text_file(LOCAL_VERSION_PATH)
    github_version = fetch_github_version()

    return {
        "local_version": local_version or "–",
        "github_version": github_version or "–",
        "github_reachable": bool(github_version),
        "update_available": is_github_newer(local_version, github_version),
        "local_version_path": LOCAL_VERSION_PATH,
        "github_version_url": GITHUB_VERSION_URL,
    }


def run_update() -> Dict[str, Any]:
    """Queue an update for the independent local worker."""

    import fcntl
    import json
    from pathlib import Path

    state = (
        Path.home()
        / ".local/state/allskykamera/updater"
    )

    runtime = (
        Path.home()
        / ".local/lib/allskykamera-updater/runtime/update_runtime.py"
    )

    result = {
        "ok": False,
        "steps": [],
        "error": ""
    }

    if not runtime.is_file() or not state.is_dir():

        result["error"] = "Update Runtime not installed."
        return result

    if (state / "maintenance.pending").exists():

        result["error"] = "Recovery required."
        return result

    fd = None

    try:

        fd = os.open(
            str(state / "request.lock"),
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600
        )

        try:

            fcntl.flock(
                fd,
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )

        except BlockingIOError:

            result["error"] = "Update already running."
            return result

        if (state / "maintenance.pending").exists():

            result["error"] = "Recovery required."
            return result

        request = state / "update.request"

        if request.exists():

            result["error"] = "Update already requested."
            return result

        check = subprocess.run(
            [
                "/usr/bin/python3",
                "-m", "updater.engine",
                "--status", "--json"
            ],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=30
        )

        status = json.loads(check.stdout)

        if (
            check.returncode != 0
            or not status["preflight"]["preflight_passed"]
        ):

            result["error"] = (
                "Update blocked by preflight: "
                + ", ".join(
                    status["preflight"]["blockers"]
                )
            )

            return result

        # Do not display the result of an older request.

        (state / "update-result.json").unlink(
            missing_ok=True
        )

        request_fd = os.open(
            str(request),
            os.O_WRONLY | os.O_CREAT
            | os.O_EXCL | os.O_NOFOLLOW,
            0o600
        )

        with os.fdopen(request_fd, "w") as stream:

            stream.write("apply\\n")
            stream.flush()
            os.fsync(stream.fileno())

        result["ok"] = True

        return result

    except Exception as exc:

        result["error"] = type(exc).__name__

        return result

    finally:

        if fd is not None:
            os.close(fd)


def get_update_progress():

    import fcntl
    import json
    from pathlib import Path

    state = (
        Path.home()
        / ".local/state/allskykamera/updater"
    )

    result = {
        "phase": "idle",
        "busy": False,
        "blocked": False,
        "steps": [],
        "error": None,
        "runtime_refresh": None,
        "configuration_uploaded": None,
        "local_version": read_text_file(
            LOCAL_VERSION_PATH
        )
    }

    def read_json(name):

        try:

            path = state / name

            if path.is_symlink():
                return {}

            if path.stat().st_size > 1024 * 1024:
                return {}

            value = json.loads(path.read_text())

            return value if isinstance(value, dict) else {}

        except Exception:

            return {}

    if not state.is_dir():
        return result

    running = False

    fd = None

    try:

        fd = os.open(
            str(state / "request.lock"),
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600
        )

        try:

            fcntl.flock(
                fd,
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )

        except BlockingIOError:

            running = True

    except Exception:

        result["phase"] = "unknown"
        result["blocked"] = True

        return result

    finally:

        if fd is not None:
            os.close(fd)

    journal = read_json("transaction.json")
    outcome = read_json("update-result.json")

    phase = journal.get("status", "")
    pending = (state / "update.request").exists()
    maintenance = (state / "maintenance.pending").exists()

    result["steps"] = journal.get("steps", [])

    if pending:

        result["phase"] = "queued"
        result["busy"] = True
        result["steps"] = []

    elif running:

        result["busy"] = True

        if phase in ("committed", "rolled_back"):

            result["phase"] = (
                "finalizing" if maintenance is False
                else "running"
            )

        else:

            result["phase"] = phase or "running"

    elif maintenance:

        result["phase"] = "recovery"
        result["blocked"] = True

    elif outcome:

        result["error"] = outcome.get("error")
        result["runtime_refresh"] = outcome.get(
            "runtime_refresh"
        )

        result["configuration_uploaded"] = outcome.get(
            "configuration_uploaded"
        )

        if (
            outcome.get("status") == "committed"
            and outcome.get("returncode") == 0
        ):

            result["phase"] = (
                "success"
                if (
                    result["configuration_uploaded"] is True
                    and result["runtime_refresh"] in (
                        "updated", "already_current"
                    )
                )
                else "warning"
            )

        elif outcome.get("status") == "rolled_back":

            result["phase"] = "rolled_back"

        else:

            result["phase"] = "failed"

    elif phase == "committed":

        # Legacy worker: the library transaction is known,
        # but the final runtime/upload result is not recorded.

        result["phase"] = "legacy_completed"

    elif phase == "rolled_back":

        result["phase"] = "rolled_back"

    elif phase and phase != "never_run":

        result["phase"] = "unknown"
        result["blocked"] = True

    return result
