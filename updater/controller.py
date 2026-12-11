"""AllSkyKamera coordinated update controller.

Development version 0.5.3b.
Sandbox transactions only.
"""

import json

from pathlib import Path

from updater.coordination import (
    maintenance,
    recovery,
    maintenance_required,
    private_directory
)

from updater.transaction import (
    apply_test_update,
    restore_transaction,
    validate_sandbox,
    atomic_write
)

from updater.planner import build_plan

from updater.download import git

from updater.release import compare_versions

from updater.history import (
    new_transaction_id,
    store_result
)

from updater.state import utc_now

from updater.git_sync import verify_git

VERSION = "0.5.3b"

DEPENDENCY_FILES = {
    "requirements.txt",
    "install.sh",
    "service_update.sh",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "Pipfile",
    "Pipfile.lock",
    "poetry.lock"
}


def write_json(path, value):

    atomic_write(
        path,
        (
            json.dumps(
                value,
                indent=2
            ) + "\n"
        ).encode()
    )


def dependency_changes(plan):

    changes = plan["changes"]

    paths = (
        changes["added"]
        + changes["modified"]
        + changes["removed"]
    )

    return sorted(
        path for path in paths
        if (
            path in DEPENDENCY_FILES
            or path.startswith("requirements/")
            or Path(path).name.startswith(
                "requirements"
            )
        )
    )


def read_version(root):

    return (
        root / "version"
    ).read_text().strip()


def expected_version(downloaded, commit):

    return git(
        downloaded,
        "show",
        commit + ":version"
    ).decode().strip()


def verify_final_state(root, state):

    status = state.get("status")

    if status == "committed":

        expected = state["new_version"]
        commit = state["target_commit"]

    elif status == "rolled_back":

        expected = state["old_version"]
        commit = state["old_commit"]

    else:

        raise RuntimeError(
            "Transaction not finalized"
        )

    if read_version(root) != expected:

        raise RuntimeError(
            "Final version mismatch"
        )

    verify_git(root, commit)


def blocked_result(
    workspace,
    old_version,
    new_version,
    commit,
    reason
):

    state = {
        "status": "blocked",
        "old_version": old_version,
        "new_version": new_version,
        "target_commit": commit,
        "started_at": utc_now(),
        "updated_at": utc_now(),
        "steps": ["preflight_blocked"],
        "error_code": reason
    }

    return store_result(
        workspace,
        new_transaction_id(),
        state
    )


def run_update(
    root,
    workspace,
    downloaded,
    commit,
    fail_at=None
):

    root, workspace = validate_sandbox(
        root, workspace
    )

    downloaded = Path(downloaded).resolve()

    if (
        downloaded.parent != workspace
        or downloaded == root
    ):
        raise RuntimeError(
            "Invalid test download location"
        )

    coordination = private_directory(
        workspace / "coordination"
    )

    context_path = (
        workspace / "controller.json"
    )

    journal = workspace / "transaction.json"

    if maintenance_required(coordination):

        raise RuntimeError(
            "recovery_required"
        )

    with maintenance(
        coordination,
        timeout=1
    ) as guard:

        # No files have been modified yet.
        # All planning checks are performed
        # while coordinated jobs are excluded.

        guard["completed"] = True

        old = read_version(root)
        new = expected_version(
            downloaded, commit
        )

        plan = build_plan(
            root, downloaded, commit
        )

        if not plan["plan_valid"]:

            return blocked_result(
                workspace, old, new,
                commit,
                "invalid_installation_plan"
            )

        if compare_versions(old, new) != (
            "update_available"
        ):

            return blocked_result(
                workspace, old, new,
                commit,
                "target_not_newer"
            )

        if dependency_changes(plan):

            return blocked_result(
                workspace, old, new,
                commit,
                "dependency_review_required"
            )

        if journal.exists():

            previous = json.loads(
                journal.read_text()
            )

            if previous.get("status") not in (
                "committed", "rolled_back"
            ):

                guard["completed"] = False

                raise RuntimeError(
                    "unfinished_transaction"
                )

            # Preserve the previous completed journal
            # before starting a new transaction.

            archive = private_directory(
                workspace / "journals"
            )

            atomic_write(
                archive / (
                    new_transaction_id() + ".json"
                ),
                journal.read_bytes()
            )

            journal.unlink()

        transaction_id = new_transaction_id()

        context = {
            "transaction_id": transaction_id,
            "old_version": old,
            "new_version": new,
            "old_commit": plan["local_commit"],
            "target_commit": commit,
            "started_at": utc_now()
        }

        write_json(context_path, context)

        guard["completed"] = False

        state = apply_test_update(
            root,
            workspace,
            downloaded,
            commit,
            fail_at=fail_at
        )

        verify_final_state(root, state)

        record = store_result(
            workspace,
            transaction_id,
            state
        )

        guard["completed"] = True

        return record


def recover_update(root, workspace):

    root, workspace = validate_sandbox(
        root, workspace
    )

    coordination = private_directory(
        workspace / "coordination"
    )

    with recovery(
        coordination,
        timeout=1
    ) as guard:

        context = json.loads(
            (
                workspace / "controller.json"
            ).read_text()
        )

        journal = workspace / "transaction.json"

        if not journal.is_file():

            raise RuntimeError(
                "Recovery journal missing"
            )

        state = json.loads(
            journal.read_text()
        )

        for field in (
            "old_version",
            "new_version",
            "old_commit",
            "target_commit"
        ):

            if state.get(field) != context.get(field):

                raise RuntimeError(
                    "Recovery transaction mismatch"
                )

        if state["status"] not in (
            "committed", "rolled_back"
        ):

            state = restore_transaction(
                root, workspace
            )

        verify_final_state(root, state)

        record = store_result(
            workspace,
            context["transaction_id"],
            state
        )

        guard["completed"] = True

        return record
