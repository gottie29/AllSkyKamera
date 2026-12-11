"""Isolated integration tests for updater v0.5.1."""

import json
import tempfile

from pathlib import Path

from updater.test_transaction import (
    fixture,
    commit,
    command,
    check_rollback
)

from updater.transaction import (
    apply_test_update,
    restore_transaction
)

from updater.git_sync import (
    head,
    verify_git
)

from updater.state import read_status

PASSED = 0


def verify(condition, label):

    global PASSED

    if not condition:
        raise RuntimeError("FAILED: " + label)

    PASSED += 1

    print("OK:", label)


def successful_updates():

    with tempfile.TemporaryDirectory(
        prefix="ask-transaction-test-",
        dir="/tmp"
    ) as directory:

        workspace = Path(directory)

        local, remote, target = fixture(
            workspace
        )

        verify(
            read_status(workspace)["status"]
                == "never_run",
            "Initialer Updatestatus"
        )

        state = apply_test_update(
            local,
            workspace,
            remote,
            target
        )

        verify(
            state["status"] == "committed",
            "Erstes Update erfolgreich"
        )

        verify(
            head(local) == target,
            "HEAD auf neuem Commit"
        )

        verify(
            verify_git(local, target),
            "Git-Index und Programmdateien konsistent"
        )

        status = read_status(workspace)

        verify(
            status["status"] == "committed",
            "Erfolgsstatus gespeichert"
        )

        verify(
            status["started_at"] is not None
            and status["updated_at"] is not None,
            "Zeitstempel gespeichert"
        )

        verify(
            not status["recovery_required"],
            "Keine Recovery erforderlich"
        )

        verify(
            "git_synchronized" in status["steps"],
            "Git-Synchronisierung dokumentiert"
        )

        verify(
            "backup" not in status,
            "Interne Backuppfade nicht im Status"
        )

        # A second release with a new revision.

        (remote / "version").write_text(
            "v2026.12.11_02\n"
        )

        (remote / "existing.py").write_text(
            "VALUE = 42\n"
        )

        target2 = commit(
            remote,
            "Second test release"
        )

        state = apply_test_update(
            local,
            workspace,
            remote,
            target2
        )

        verify(
            state["status"] == "committed",
            "Zweites Update erfolgreich"
        )

        verify(
            head(local) == target2,
            "Zweiter Commit aktiv"
        )

        verify(
            verify_git(local, target2),
            "Git auch nach zweitem Update konsistent"
        )

        verify(
            (local / "existing.py").read_text()
                == "VALUE = 42\n",
            "Zweite Programmversion installiert"
        )

        config = (
            local / "askutils/config.py"
        ).read_text()

        verify(
            config.count("HEALTHNESS_ENABLED =") == 1,
            "Keine doppelten Konfigurationsparameter"
        )

        verify(
            "CUSTOM_SENSOR_OFFSET = 2.75" in config,
            "Kalibrierung nach zwei Updates erhalten"
        )

        cron = (
            workspace / "crontab.txt"
        ).read_text()

        verify(
            cron.count(
                "-m scripts.healthness --upload"
            ) == 1,
            "Keine doppelten Healthness-Cronjobs"
        )

        verify(
            "0 16 * * * /bin/true" in cron,
            "Individueller Cronjob weiterhin erhalten"
        )

        verify(
            len(list(
                (workspace / "backups").glob(
                    "software-backup-*"
                )
            )) == 2,
            "Eigenes Backup fuer jedes Update"
        )


def rollback_git(failure):

    with tempfile.TemporaryDirectory(
        prefix="ask-transaction-test-",
        dir="/tmp"
    ) as directory:

        workspace = Path(directory)

        local, remote, target = fixture(
            workspace
        )

        original = head(local)

        if failure == "git_interruption":

            try:

                apply_test_update(
                    local,
                    workspace,
                    remote,
                    target,
                    fail_at=failure
                )

            except SystemExit as exc:

                verify(
                    exc.code == 98,
                    "Unterbrechung nach Git-Sync simuliert"
                )

            else:
                raise RuntimeError(
                    "Interruption not simulated"
                )

            verify(
                head(local) == target,
                "Neuer Commit vor Recovery aktiv"
            )

            verify(
                read_status(
                    workspace
                )["recovery_required"],
                "Recovery-Bedarf erkannt"
            )

            state = restore_transaction(
                local,
                workspace
            )

        else:

            state = apply_test_update(
                local,
                workspace,
                remote,
                target,
                fail_at=failure
            )

        check_rollback(
            local, workspace, state
        )

        verify(
            head(local) == original,
            "Alter Commit wiederhergestellt"
        )

        verify(
            verify_git(local, original),
            "Alter Git-Index wiederhergestellt"
        )

        verify(
            read_status(workspace)["status"]
                == "rolled_back",
            "Rollback-Status gespeichert"
        )


def dependency_review():

    with tempfile.TemporaryDirectory(
        prefix="ask-transaction-test-",
        dir="/tmp"
    ) as directory:

        workspace = Path(directory)

        local, remote, target = fixture(
            workspace
        )

        (remote / "requirements.txt").write_text(
            "test-package==1.0\n"
        )

        target = commit(
            remote,
            "Dependency change"
        )

        state = apply_test_update(
            local,
            workspace,
            remote,
            target
        )

        verify(
            "requirements.txt"
                in state["dependency_review"],
            "Neue Paketanforderung erkannt"
        )


def main():

    print("=== TEST: Zwei aufeinanderfolgende Updates ===")

    successful_updates()

    print()
    print("=== TEST: Fehler nach Git-Synchronisierung ===")

    rollback_git("git_sync")

    print()
    print("=== TEST: Unterbrechung nach Git-Synchronisierung ===")

    rollback_git("git_interruption")

    print()
    print("=== TEST: Abhaengigkeitsaenderungen ===")

    dependency_review()

    print()
    print("NEUE INTEGRATIONSPRUEFUNGEN:", PASSED)
    print("ALLE INTEGRATIONSTESTS BESTANDEN")


if __name__ == "__main__":
    main()
