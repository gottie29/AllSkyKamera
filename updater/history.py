"""Persistent update history without private configuration data."""

import json
import re
import uuid

from pathlib import Path

from updater.state import public_status, utc_now
from updater.transaction import atomic_write
from updater.coordination import private_directory


def new_transaction_id():

    return uuid.uuid4().hex


def store_result(directory, transaction_id, state):

    if not re.fullmatch(
        r"[0-9a-f]{32}", transaction_id
    ):
        raise ValueError("Invalid transaction ID")

    if state.get("status") not in (
        "committed", "rolled_back", "blocked"
    ):
        raise RuntimeError("Transaction not finalized")

    directory = private_directory(
        Path(directory) / "history"
    )

    target = directory / (
        transaction_id + ".json"
    )

    record = public_status(state)

    if state["status"] == "blocked":
        record["recovery_required"] = False

    record["transaction_id"] = transaction_id

    record["recorded_at"] = utc_now()

    if target.exists():

        existing = json.loads(
            target.read_text()
        )

        comparable = dict(record)
        comparable.pop("recorded_at")

        existing_copy = dict(existing)
        existing_copy.pop("recorded_at", None)

        if existing_copy != comparable:
            raise RuntimeError(
                "History record conflict"
            )

        return existing

    atomic_write(
        target,
        (
            json.dumps(
                record,
                indent=2,
                ensure_ascii=False
            ) + "\n"
        ).encode()
    )

    return record


def read_history(directory, limit=20):

    directory = Path(directory) / "history"

    if not directory.exists():
        return []

    records = []

    for path in directory.glob("*.json"):

        if path.is_symlink():
            continue

        if not path.is_file():
            continue

        if path.stat().st_size > 65536:
            continue

        record = json.loads(
            path.read_text()
        )

        records.append(record)

    records.sort(
        key=lambda item: item["recorded_at"],
        reverse=True
    )

    return records[:max(0, limit)]
