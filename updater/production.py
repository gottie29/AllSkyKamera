"""Coordinated production update transaction."""

import base64
import hashlib
import json
import os
import stat

from pathlib import Path

from updater.backup import (
    create_backup,
    verify_backup
)

from updater.coordination import (
    maintenance,
    recovery,
    maintenance_required,
    private_directory
)

from updater.controller import (
    dependency_changes,
    read_version,
    expected_version
)

from updater.download import git

from updater.git_sync import (
    prepare_git,
    synchronize,
    restore_git,
    verify_git
)

from updater.history import (
    new_transaction_id,
    store_result
)

from updater.planner import (
    build_plan,
    tree_inventory,
    protected
)

from updater.release import compare_versions

from updater.state import utc_now

from updater.system_adapter import (
    nightly_window,
    verify_rollback_coverage,
    make_backup_durable
)

from updater.transaction import (
    atomic_write,
    safe_target,
    fsync_directory,
    write_journal
)

from askutils.utils.migration import (
    prepare_config,
    get_healthness_settings,
    merge_healthness_cron
)

VERSION = "0.5.6"

CONFIG = "askutils/config.py"

TERMINAL_STATES = {
    "committed",
    "rolled_back",
    "blocked"
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode_cron(value):

    exists, content = value

    return {
        "exists": exists,
        "content": base64.b64encode(
            content
        ).decode("ascii")
    }


def decode_cron(value):

    return (
        value["exists"],
        base64.b64decode(
            value["content"],
            validate=True
        )
    )


def load_journal(directory):

    path = directory / "transaction.json"

    if not path.exists():
        return None

    if path.is_symlink() or not path.is_file():
        raise RuntimeError("invalid_journal")

    return json.loads(
        path.read_text()
    )


def save(directory, state, status=None):

    if status is not None:
        state["status"] = status

    write_journal(
        directory / "transaction.json",
        state
    )


def finish(directory, state):

    return store_result(
        directory,
        state["transaction_id"],
        state
    )


def checked_backup(directory, state):

    backup = Path(
        state["backup"]
    ).resolve()

    if backup.parent != (
        directory / "backups"
    ).resolve():

        raise RuntimeError("invalid_backup_path")

    if not (backup / "COMPLETE").is_file():
        raise RuntimeError("backup_incomplete")

    verify_backup(backup)

    return backup


def verify_service(adapter):

    if not adapter.service_active():
        adapter.start_service()

    adapter.verify_health()


def ensure_parent(root, path):

    missing = []

    for parent in path.parents:

        if parent == root:
            break

        if not parent.exists():
            missing.append(parent)

    for parent in reversed(missing):

        parent.mkdir()

        fsync_directory(parent.parent)


def rollback_locked(root, directory, adapter, state):

    # Early interruption: no software was changed.

    if state["status"] == "preparing":

        verify_git(root, state["old_commit"])

        if read_version(root) != state["old_version"]:
            raise RuntimeError("early_version_mismatch")

        verify_service(adapter)

        state["steps"].append(
            "early_recovery_completed"
        )

        save(directory, state, "rolled_back")

        return finish(directory, state)

    backup = checked_backup(
        directory, state
    )

    snapshot = backup / "library"

    original_cron = decode_cron(
        state["cron_before"]
    )

    target_cron = decode_cron(
        state["cron_after"]
    )

    current_cron = adapter.read_crontab()

    if current_cron not in (
        original_cron, target_cron
    ):

        raise RuntimeError(
            "external_crontab_change"
        )

    save(directory, state, "rolling_back")

    if adapter.service_active():
        adapter.stop_service()

    # Repeat the check after stopping SetupUI.
    # A concurrent user edit must never be
    # silently overwritten by recovery.

    current_config = safe_target(
        root, CONFIG
    )

    if digest(current_config.read_bytes()) not in (
        state["config_before_sha256"],
        state["config_after_sha256"]
    ):

        raise RuntimeError(
            "external_configuration_change"
        )

    if adapter.read_crontab() not in (
        original_cron,
        target_cron
    ):

        raise RuntimeError(
            "external_crontab_change"
        )

    current_cron = adapter.read_crontab()

    for relative in reversed(
        state["affected_files"]
    ):

        if (
            protected(relative)
            and relative != CONFIG
        ):

            raise RuntimeError(
                "protected_rollback_path"
            )

        destination = safe_target(
            root, relative
        )

        source = safe_target(
            snapshot, relative
        )

        if source.is_file():

            ensure_parent(root, destination)

            atomic_write(
                destination,
                source.read_bytes(),
                stat.S_IMODE(
                    source.stat().st_mode
                )
            )

        elif relative in state["added_files"]:

            if destination.is_file():

                destination.unlink()

                fsync_directory(
                    destination.parent
                )

            elif destination.exists():

                raise RuntimeError(
                    "unexpected_rollback_target"
                )

        else:

            raise RuntimeError(
                "rollback_file_missing"
            )

    if current_cron != original_cron:

        adapter.replace_crontab(
            current_cron,
            original_cron
        )

    restore_git(
        root,
        state["old_commit"],
        state["target_commit"]
    )

    verify_git(
        root, state["old_commit"]
    )

    if read_version(root) != state["old_version"]:
        raise RuntimeError("rollback_version_mismatch")

    if digest(
        (root / CONFIG).read_bytes()
    ) != state["config_before_sha256"]:

        raise RuntimeError(
            "rollback_config_mismatch"
        )

    if adapter.read_crontab() != original_cron:
        raise RuntimeError("rollback_cron_mismatch")

    os.sync()

    verify_service(adapter)

    state["steps"].append(
        "rollback_verified"
    )

    save(directory, state, "rolled_back")

    return finish(directory, state)


def apply_update(
    root,
    directory,
    downloaded,
    commit,
    adapter,
    timeout=300
):

    root = Path(root).resolve()

    directory = private_directory(
        Path(directory).resolve()
    )

    downloaded = Path(downloaded).resolve()

    if root == downloaded or root in downloaded.parents:
        raise RuntimeError("unsafe_download_location")

    with maintenance(
        directory,
        timeout=timeout
    ) as guard:

        previous = load_journal(directory)

        if previous and (
            previous["status"] not in TERMINAL_STATES
        ):

            raise RuntimeError(
                "unfinished_transaction"
            )

        # All checks before stopping SetupUI.

        plan = build_plan(
            root, downloaded, commit
        )

        old_version = read_version(root)

        new_version = expected_version(
            downloaded, commit
        )

        changes = plan["changes"]

        original_cron = adapter.read_crontab()

        reasons = []

        if not plan["plan_valid"]:
            reasons.append("invalid_installation_plan")

        if compare_versions(
            old_version, new_version
        ) != "update_available":

            reasons.append("target_not_newer")

        if dependency_changes(plan):

            reasons.append(
                "dependency_review_required"
            )

        if not original_cron[0]:

            reasons.append("crontab_missing")

        else:

            if not nightly_window(
                original_cron[1].decode("utf-8")
            )["allowed"]:

                reasons.append(
                    "nightly_protection_window"
                )

        if not adapter.service_active():

            reasons.append("setupui_not_active")

        state = {
            "schema_version": 1,
            "transaction_id": new_transaction_id(),
            "old_version": old_version,
            "new_version": new_version,
            "old_commit": plan["local_commit"],
            "target_commit": commit,
            "started_at": utc_now(),
            "updated_at": utc_now(),
            "steps": [],
            "error_code": None
        }

        if reasons:

            state["status"] = "blocked"

            state["error_code"] = reasons[0]

            state["steps"] = ["preflight_blocked"]

            record = finish(directory, state)

            guard["completed"] = True

            return record

        # Preserve the last completed transaction.

        if previous:

            archive = private_directory(
                directory / "journals"
            )

            atomic_write(
                archive / (
                    previous["transaction_id"]
                    + ".json"
                ),
                (
                    directory / "transaction.json"
                ).read_bytes()
            )

        # Durable journal BEFORE stopping the service.

        save(directory, state, "preparing")

        try:

            adapter.stop_service()

            if adapter.read_crontab() != original_cron:

                raise RuntimeError(
                    "crontab_changed_concurrently"
                )

            plan_after_stop = build_plan(
                root, downloaded, commit
            )

            if (
                not plan_after_stop["plan_valid"]
                or plan_after_stop["changes"] != changes
                or plan_after_stop["local_commit"]
                    != state["old_commit"]
            ):

                raise RuntimeError(
                    "installation_plan_changed"
                )

            original_config = (
                root / CONFIG
            ).read_bytes()

            updated_config, migrations = prepare_config(
                original_config.decode("utf-8")
            )

            settings = get_healthness_settings(
                updated_config
            )

            new_cron = merge_healthness_cron(
                original_cron[1].decode("utf-8"),
                settings,
                project_root=root
            ).encode("utf-8")

            target_cron = (True, new_cron)

            affected = sorted(set(
                changes["added"]
                + changes["modified"]
                + changes["removed"]
                + [CONFIG]
            ))

            if "version" not in changes["modified"]:

                raise RuntimeError(
                    "version_file_not_updated"
                )

            for relative in affected:

                if (
                    protected(relative)
                    and relative != CONFIG
                ):

                    raise RuntimeError(
                        "protected_installation_path"
                    )

                safe_target(root, relative)

            backup = create_backup(
                root,
                directory / "backups",
                cron_reader=adapter.read_crontab
            )

            verify_rollback_coverage(
                root,
                backup,
                affected,
                changes["added"]
            )

            make_backup_durable(backup)

            # The backup must represent exactly
            # the previously captured configuration
            # and crontab.

            if digest(
                (backup / "library" / CONFIG).read_bytes()
            ) != digest(original_config):

                raise RuntimeError(
                    "configuration_changed_during_backup"
                )

            if (
                backup / "crontab.txt"
            ).read_bytes() != original_cron[1]:

                raise RuntimeError(
                    "crontab_changed_during_backup"
                )

            if adapter.read_crontab() != original_cron:

                raise RuntimeError(
                    "crontab_changed_after_backup"
                )

            state.update({
                "backup": str(backup),
                "affected_files": affected,
                "added_files": changes["added"],
                "cron_before": encode_cron(
                    original_cron
                ),
                "cron_after": encode_cron(
                    target_cron
                ),
                "config_before_sha256": digest(
                    original_config
                ),
                "config_after_sha256": digest(
                    updated_config.encode("utf-8")
                )
            })

            state["steps"].append(
                "backup_verified"
            )

            save(directory, state, "prepared")

            # From here all changes are recoverable.

            prepare_git(
                root,
                downloaded,
                state["old_commit"],
                commit
            )

            tree = tree_inventory(
                downloaded, commit
            )

            save(directory, state, "installing")

            for relative in changes["removed"]:

                path = safe_target(
                    root, relative
                )

                path.unlink()

                fsync_directory(path.parent)

            for relative in (
                changes["added"]
                + changes["modified"]
            ):

                if relative == "version":
                    continue

                entry = tree[relative]

                size = int(git(
                    downloaded,
                    "cat-file", "-s",
                    entry["object"]
                ).decode().strip())

                if size > 16 * 1024 * 1024:

                    raise RuntimeError(
                        "file_size_limit"
                    )

                content = git(
                    downloaded,
                    "cat-file", "blob",
                    entry["object"]
                )

                target = safe_target(
                    root, relative
                )

                ensure_parent(root, target)

                mode = (
                    0o755
                    if entry["mode"] == "100755"
                    else 0o644
                )

                atomic_write(
                    target, content, mode
                )

            state["steps"].append(
                "software_installed"
            )

            save(directory, state, "migrating")

            config_path = safe_target(
                root, CONFIG
            )

            if config_path.read_bytes() != original_config:

                raise RuntimeError(
                    "configuration_changed"
                )

            atomic_write(
                config_path,
                updated_config.encode("utf-8"),
                stat.S_IMODE(
                    config_path.stat().st_mode
                )
            )

            if original_cron != target_cron:

                adapter.replace_crontab(
                    original_cron,
                    target_cron
                )

            state["steps"].append(
                "migration_completed"
            )

            atomic_write(
                root / "version",
                git(
                    downloaded,
                    "cat-file", "blob",
                    tree["version"]["object"]
                ),
                0o644
            )

            save(directory, state, "git_sync")

            synchronize(
                root,
                state["old_commit"],
                commit
            )

            verify_git(root, commit)

            if adapter.read_crontab() != target_cron:

                raise RuntimeError(
                    "cron_verification_failed"
                )

            if digest(
                config_path.read_bytes()
            ) != state["config_after_sha256"]:

                raise RuntimeError(
                    "config_verification_failed"
                )

            if read_version(root) != new_version:

                raise RuntimeError(
                    "version_verification_failed"
                )

            state["steps"].append(
                "git_synchronized"
            )

            os.sync()

            save(directory, state, "service_check")

            adapter.start_service()

            adapter.verify_health()

            state["steps"].append(
                "setupui_healthcheck_passed"
            )

            save(directory, state, "committed")

            record = finish(directory, state)

            guard["completed"] = True

            return record

        except Exception as exc:

            state["error_code"] = type(exc).__name__

            # Do not revert a fully committed update
            # merely because recording history failed.

            if state["status"] == "committed":
                raise

            save(directory, state)

            record = rollback_locked(
                root,
                directory,
                adapter,
                state
            )

            guard["completed"] = True

            return record


def recover_update(root, directory, adapter):

    root = Path(root).resolve()

    directory = private_directory(
        Path(directory).resolve()
    )

    if not maintenance_required(directory):

        return {
            "status": "nothing_to_recover"
        }

    with recovery(directory) as guard:

        state = load_journal(directory)

        if state is None:

            # No transaction was recorded and no
            # mutating system access was authorized.

            guard["completed"] = True

            return {
                "status": "early_marker_cleared"
            }

        if state["status"] in (
            "committed", "rolled_back"
        ):

            expected = (
                state["target_commit"]
                if state["status"] == "committed"
                else state["old_commit"]
            )

            verify_git(root, expected)

            verify_service(adapter)

            record = finish(directory, state)

        else:

            record = rollback_locked(
                root, directory, adapter, state
            )

        guard["completed"] = True

        return record


def manual_rollback(root, directory, adapter):

    root = Path(root).resolve()

    directory = private_directory(
        Path(directory).resolve()
    )

    with maintenance(directory) as guard:

        state = load_journal(directory)

        if not state or state["status"] != "committed":

            guard["completed"] = True

            return {
                "status": "blocked",
                "error": "no_committed_update"
            }

        try:

            verify_git(
                root, state["target_commit"]
            )

            checked_backup(directory, state)

            if digest(
                (root / CONFIG).read_bytes()
            ) != state["config_after_sha256"]:

                raise RuntimeError(
                    "configuration_changed_since_update"
                )

            if adapter.read_crontab() != decode_cron(
                state["cron_after"]
            ):

                raise RuntimeError(
                    "crontab_changed_since_update"
                )

            if not nightly_window(
                adapter.read_crontab()[1].decode()
            )["allowed"]:

                raise RuntimeError(
                    "nightly_protection_window"
                )

        except Exception:

            guard["completed"] = True

            return {
                "status": "blocked",
                "error": "rollback_preflight_failed"
            }

        archive = private_directory(
            directory / "journals"
        )

        atomic_write(
            archive / (
                state["transaction_id"] + ".json"
            ),
            (
                directory / "transaction.json"
            ).read_bytes()
        )

        state["transaction_id"] = (
            new_transaction_id()
        )

        state["started_at"] = utc_now()

        state["steps"] = ["manual_rollback"]

        state["error_code"] = None

        save(directory, state, "rolling_back")

        record = rollback_locked(
            root, directory, adapter, state
        )

        guard["completed"] = True

        return record
