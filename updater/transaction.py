"""AllSkyKamera Update Transaction v0.5.0.

Development version.
Installation permitted only in an isolated test environment.
"""

import fcntl
import json
import os
import shutil
import stat
import tempfile

from contextlib import contextmanager
from pathlib import Path

from updater.backup import create_backup, verify_backup
from updater.download import git
from updater.planner import (
    build_plan,
    tree_inventory,
    valid_path,
    protected
)
from updater.release import compare_versions

from updater.git_sync import (
    prepare_git,
    synchronize,
    restore_git,
    verify_git
)

from updater.state import utc_now

from askutils.utils.migration import (
    prepare_config,
    get_healthness_settings,
    merge_healthness_cron
)

VERSION = "0.5.1"

LIVE_ROOT = Path.home() / "AllSkyKamera"

MAX_FILE_BYTES = 16 * 1024 * 1024


def validate_sandbox(root, workspace):

    root = Path(root).resolve()
    workspace = Path(workspace).resolve()

    if (
        root == LIVE_ROOT.resolve()
        or LIVE_ROOT.resolve() in root.parents
        or root in LIVE_ROOT.resolve().parents
    ):
        raise RuntimeError(
            "Live installation prohibited"
        )

    if root.parent != workspace:
        raise RuntimeError(
            "Invalid test installation location"
        )

    if workspace.parent != Path("/tmp").resolve():
        raise RuntimeError(
            "Test workspace must be under /tmp"
        )

    if not workspace.name.startswith(
        "ask-transaction-test-"
    ):
        raise RuntimeError(
            "Invalid test workspace"
        )

    if not (workspace / ".test-only").is_file():
        raise RuntimeError(
            "Test marker missing"
        )

    info = workspace.stat()

    if (
        info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) & 0o077
    ):
        raise RuntimeError(
            "Test workspace not private"
        )

    return root, workspace


def fsync_directory(path):

    fd = os.open(
        str(path),
        os.O_RDONLY | os.O_DIRECTORY
    )

    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write(path, data, mode=0o600):

    path = Path(path)

    if path.is_symlink():
        raise RuntimeError(
            "Symbolic link as write target"
        )

    fd, temporary = tempfile.mkstemp(
        prefix=".ask-update-",
        dir=str(path.parent)
    )

    try:

        with os.fdopen(fd, "wb") as stream:

            stream.write(data)
            stream.flush()

            os.fchmod(
                stream.fileno(), mode
            )

            os.fsync(stream.fileno())

        os.replace(temporary, path)

        fsync_directory(path.parent)

    finally:

        if os.path.exists(temporary):
            os.unlink(temporary)


def write_journal(path, state):

    state["updated_at"] = utc_now()

    atomic_write(
        path,
        (
            json.dumps(
                state,
                indent=2,
                ensure_ascii=False
            ) + "\n"
        ).encode("utf-8")
    )


def safe_target(root, relative):

    valid_path(relative)

    target = root / relative

    for parent in target.parents:

        if parent == root:
            break

        if (
            parent.is_symlink()
            or (
                parent.exists()
                and not parent.is_dir()
            )
        ):
            raise RuntimeError(
                "Invalid parent directory"
            )

    if target.is_symlink():
        raise RuntimeError(
            "Symbolic link as target"
        )

    return target


@contextmanager
def update_lock(workspace):

    lock_path = workspace / ".update.lock"

    fd = os.open(
        str(lock_path),
        os.O_RDWR
        | os.O_CREAT
        | os.O_NOFOLLOW,
        0o600
    )

    try:

        try:
            fcntl.flock(
                fd,
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )

        except BlockingIOError:
            raise RuntimeError(
                "update_already_running"
            )

        yield

    finally:
        os.close(fd)


def restore_transaction(root, workspace):

    root, workspace = validate_sandbox(
        root, workspace
    )

    with update_lock(workspace):

        return restore_locked(
            root, workspace
        )


def restore_locked(root, workspace):

    journal = workspace / "transaction.json"

    if not journal.is_file():
        raise RuntimeError(
            "No transaction available"
        )

    state = json.loads(
        journal.read_text()
    )

    if state["status"] in (
        "committed", "rolled_back"
    ):

        return state

    backup = Path(state["backup"]).resolve()

    backup_root = (
        workspace / "backups"
    ).resolve()

    if backup.parent != backup_root:
        raise RuntimeError(
            "Invalid backup location"
        )

    if not (backup / "COMPLETE").is_file():
        raise RuntimeError(
            "Incomplete backup"
        )

    verify_backup(backup)

    state["status"] = "rolling_back"
    write_journal(journal, state)

    snapshot = backup / "library"

    for relative in reversed(
        state["affected_files"]
    ):

        target = safe_target(
            root, relative
        )

        source = safe_target(
            snapshot, relative
        )

        if source.is_file():

            target.parent.mkdir(
                parents=True,
                exist_ok=True
            )

            atomic_write(
                target,
                source.read_bytes(),
                stat.S_IMODE(
                    source.stat().st_mode
                )
            )

        elif target.is_file():

            target.unlink()
            fsync_directory(target.parent)

        elif target.exists():

            raise RuntimeError(
                "Unexpected rollback target"
            )

    # Only the artificial test crontab is restored.
    atomic_write(
        workspace / "crontab.txt",
        (backup / "crontab.txt").read_bytes()
    )

    for relative in sorted(
        state["new_directories"],
        key=lambda value: value.count("/"),
        reverse=True
    ):

        target = safe_target(
            root, relative
        )

        if target.is_dir():

            try:
                target.rmdir()
            except OSError:
                # Preserve new runtime or local files.
                pass

    restore_git(
        root,
        state["old_commit"],
        state["target_commit"]
    )

    verify_git(
        root, state["old_commit"]
    )

    state["status"] = "rolled_back"
    write_journal(journal, state)

    return state


def apply_test_update(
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

    journal = workspace / "transaction.json"
    cron_path = workspace / "crontab.txt"

    with update_lock(workspace):

        if journal.exists():

            old_state = json.loads(
                journal.read_text()
            )

            if old_state["status"] not in (
                "committed", "rolled_back"
            ):

                raise RuntimeError(
                    "unfinished_transaction"
                )

        plan = build_plan(
            root, downloaded, commit
        )

        if not plan["plan_valid"]:
            raise RuntimeError(
                "invalid_installation_plan"
            )

        old_version = (
            root / "version"
        ).read_text().strip()

        new_version = git(
            downloaded,
            "show",
            commit + ":version"
        ).decode().strip()

        if compare_versions(
            old_version, new_version
        ) != "update_available":

            raise RuntimeError(
                "Target version is not newer"
            )

        old_commit = plan["local_commit"]

        tree = tree_inventory(
            downloaded, commit
        )

        changes = plan["changes"]

        dependency_files = {
            "requirements.txt",
            "install.sh",
            "service_update.sh"
        }

        dependency_review = sorted(
            dependency_files.intersection(
                changes["added"]
                + changes["modified"]
                + changes["removed"]
            )
        )

        affected = sorted(
            set(
                changes["added"]
                + changes["modified"]
                + changes["removed"]
                + ["askutils/config.py"]
            )
        )

        new_dirs = set()

        for relative in affected:

            target = safe_target(
                root, relative
            )

            for parent in target.parents:

                if parent == root:
                    break

                if not parent.exists():

                    new_dirs.add(
                        str(
                            parent.relative_to(root)
                        )
                    )

        # Backup reads only the artificial crontab.
        # No actual system crontab is accessed.
        from unittest.mock import patch

        cron = cron_path.read_bytes()

        with patch(
            "updater.backup.read_crontab",
            return_value=(True, cron)
        ):

            backup = create_backup(
                root,
                workspace / "backups"
            )

        verify_backup(backup)

        state = {
            "schema_version": 1,
            "status": "prepared",
            "backup": str(backup),
            "old_version": old_version,
            "new_version": new_version,
            "old_commit": old_commit,
            "started_at": utc_now(),
            "dependency_review": dependency_review,
            "error_code": None,
            "target_commit": commit,
            "affected_files": affected,
            "new_directories": sorted(new_dirs),
            "steps": ["backup_verified"],
            "error": None
        }

        write_journal(journal, state)

        try:

            state["status"] = "preparing_git"
            write_journal(journal, state)

            prepare_git(
                root,
                downloaded,
                old_commit,
                commit
            )

            state["steps"].append(
                "target_commit_imported"
            )

            state["status"] = "installing"
            write_journal(journal, state)

            for relative in changes["removed"]:

                if relative == "version":
                    raise RuntimeError(
                        "Version file removed"
                    )

                if protected(relative):
                    raise RuntimeError(
                        "Protected file removal"
                    )

                target = safe_target(
                    root, relative
                )

                target.unlink()
                fsync_directory(target.parent)

            installed = 0

            for relative in (
                changes["added"]
                + changes["modified"]
            ):

                if relative == "version":
                    continue

                if protected(relative):
                    raise RuntimeError(
                        "Protected file update"
                    )

                entry = tree[relative]

                size = int(
                    git(
                        downloaded,
                        "cat-file", "-s",
                        entry["object"]
                    ).decode().strip()
                )

                if size > MAX_FILE_BYTES:
                    raise RuntimeError(
                        "File too large"
                    )

                content = git(
                    downloaded,
                    "cat-file", "blob",
                    entry["object"]
                )

                target = safe_target(
                    root, relative
                )

                target.parent.mkdir(
                    parents=True,
                    exist_ok=True
                )

                mode = (
                    0o755
                    if entry["mode"] == "100755"
                    else 0o644
                )

                atomic_write(
                    target, content, mode
                )

                installed += 1

                if installed == 1:

                    if fail_at == "installation":
                        raise RuntimeError(
                            "simulated_installation_error"
                        )

                    if fail_at == "interruption":
                        # Simulate an interrupted process
                        # without normal exception rollback.
                        raise SystemExit(99)

            state["steps"].append(
                "software_installed"
            )

            state["status"] = "migrating"
            write_journal(journal, state)

            config = safe_target(
                root, "askutils/config.py"
            )

            original = config.read_text()

            updated, migrations = (
                prepare_config(original)
            )

            settings = get_healthness_settings(
                updated
            )

            if updated != original:

                atomic_write(
                    config,
                    updated.encode("utf-8"),
                    stat.S_IMODE(
                        config.stat().st_mode
                    )
                )

            if fail_at == "migration":

                raise RuntimeError(
                    "simulated_migration_error"
                )

            merged = merge_healthness_cron(
                cron.decode("utf-8"),
                settings,
                project_root=root
            )

            atomic_write(
                cron_path,
                merged.encode("utf-8")
            )

            state["steps"].append(
                "migration_completed"
            )

            state["status"] = "verifying"
            write_journal(journal, state)

            for relative in (
                changes["added"]
                + changes["modified"]
            ):

                if relative == "version":
                    continue

                target = safe_target(
                    root, relative
                )

                expected = git(
                    downloaded,
                    "cat-file", "blob",
                    tree[relative]["object"]
                )

                if target.read_bytes() != expected:

                    raise RuntimeError(
                        "Installed content mismatch"
                    )

            for relative in changes["removed"]:

                if safe_target(
                    root, relative
                ).exists():

                    raise RuntimeError(
                        "Obsolete file remains"
                    )

            if (
                config.read_text() != updated
                or cron_path.read_text() != merged
            ):
                raise RuntimeError(
                    "Migration verification failed"
                )

            if fail_at == "verification":

                raise RuntimeError(
                    "simulated_verification_error"
                )

            state["steps"].append(
                "verification_completed"
            )

            # Version is updated only after verification.

            atomic_write(
                root / "version",
                git(
                    downloaded,
                    "cat-file", "blob",
                    tree["version"]["object"]
                ),
                0o644
            )

            state["status"] = "git_sync"
            write_journal(journal, state)

            synchronize(
                root,
                old_commit,
                commit
            )

            if fail_at == "git_sync":

                raise RuntimeError(
                    "simulated_git_sync_error"
                )

            if fail_at == "git_interruption":

                raise SystemExit(98)

            verify_git(root, commit)

            state["steps"].append(
                "git_synchronized"
            )

            state["status"] = "committed"

            state["steps"].append(
                "version_confirmed"
            )

            write_journal(
                journal, state
            )

            return state

        except Exception as exc:

            state["error"] = str(exc)
            state["error_code"] = type(exc).__name__
            state["status"] = "failed"

            write_journal(
                journal, state
            )

            return restore_locked(
                root, workspace
            )
