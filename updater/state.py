"""Shared update state for CLI, Healthness and SetupUI."""

import datetime
import json

from pathlib import Path

STATE_ROOT = (
    Path.home() / ".local/state/allskykamera/updater"
)

FINAL_STATES = {
    "committed",
    "rolled_back"
}


def utc_now():

    return datetime.datetime.now(
        datetime.timezone.utc
    ).isoformat()


def public_status(state):

    status = state.get(
        "status", "unknown"
    )

    return {
        "schema_version": 1,
        "status": status,
        "previous_version": state.get("old_version"),
        "target_version": state.get("new_version"),
        "target_commit": state.get("target_commit"),
        "started_at": state.get("started_at"),
        "updated_at": state.get("updated_at"),
        "recovery_required": (
            status not in FINAL_STATES
            and status != "never_run"
        ),
        "steps": state.get("steps", []),
        "error": (
            state.get("error_code")
            or (
                "update_failed"
                if state.get("error")
                else None
            )
        )
    }


def read_status(directory=STATE_ROOT):

    path = Path(directory) / "transaction.json"

    if not path.exists():

        return public_status({
            "status": "never_run"
        })

    if path.is_symlink() or not path.is_file():

        return public_status({
            "status": "invalid_state",
            "error_code": "invalid_state_file"
        })

    try:

        with path.open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)

        if len(raw) > 1024 * 1024:
            raise ValueError("State file too large")

        state = json.loads(raw)

        if not isinstance(state, dict):
            raise ValueError("Invalid state")

        return public_status(state)

    except Exception:

        return public_status({
            "status": "invalid_state",
            "error_code": "state_read_failed"
        })
