#!/usr/bin/env python3
"""Independent recovery entry point.

v0.5.2: sandbox recovery only.
"""

import argparse
import json
import sys

from pathlib import Path

# Import modules from this independent bundle,
# never from the damaged camera installation.

BUNDLE = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(BUNDLE))

from updater.transaction import (
    validate_sandbox,
    restore_transaction
)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--workspace",
        required=True
    )

    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    root = workspace / "local"

    validate_sandbox(root, workspace)

    state = restore_transaction(
        root, workspace
    )

    print(json.dumps({
        "status": state["status"],
        "old_version": state["old_version"],
        "new_version": state["new_version"],
        "production_changed": False
    }, indent=2))

    return (
        0
        if state["status"] == "rolled_back"
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
