"""Controller integration tests."""

import tempfile

from pathlib import Path

from updater.controller import (
    run_update,
    recover_update
)

from updater.coordination import (
    library_process,
    maintenance_required,
    BusyError
)

from updater.history import read_history

from updater.test_transaction import (
    fixture,
    commit,
    ORIGINAL_CONFIG,
    ORIGINAL_CRON,
    OLD_VERSION
)

from updater.git_sync import head

PASSED = 0


def verify(condition, message):

    global PASSED

    if not condition:
        raise RuntimeError(message)

    PASSED += 1

    print("OK:", message)


def successful_update():

    with tempfile.TemporaryDirectory(
        prefix="ask-transaction-test-",
        dir="/tmp"
    ) as directory:

        workspace = Path(directory)

        local, remote, target = fixture(
            workspace
        )

        result = run_update(
            local, workspace,
            remote, target
        )

        verify(
            result["status"] == "committed",
            "Koordiniertes Update erfolgreich"
        )

        verify(
            not maintenance_required(
                workspace / "coordination"
            ),
            "Wartungsmodus beendet"
        )

        verify(
            head(local) == target,
            "Git-Commit korrekt"
        )

        verify(
            len(read_history(workspace)) == 1,
            "Update-Historie gespeichert"
        )

        verify(
            "backup" not in result,
            "Keine privaten Backuppfade"
        )

        with library_process(
            workspace / "coordination"
        ):

            verify(
                True,
                "Bibliotheksbetrieb wieder moeglich"
            )

        (remote / "version").write_text(
            "v2026.12.11_02\n"
        )

        target2 = commit(
            remote,
            "Second controller update"
        )

        result = run_update(
            local, workspace,
            remote, target2
        )

        verify(
            result["status"] == "committed",
            "Zweites koordiniertes Update"
        )

        verify(
            len(read_history(workspace)) == 2,
            "Beide Updates in Historie"
        )


def rollback_test():

    with tempfile.TemporaryDirectory(
        prefix="ask-transaction-test-",
        dir="/tmp"
    ) as directory:

        workspace = Path(directory)

        local, remote, target = fixture(
            workspace
        )

        original = head(local)

        result = run_update(
            local, workspace,
            remote, target,
            fail_at="verification"
        )

        verify(
            result["status"] == "rolled_back",
            "Automatischer Rollback"
        )

        verify(
            head(local) == original,
            "Alter Commit nach Rollback"
        )

        verify(
            not maintenance_required(
                workspace / "coordination"
            ),
            "Normalbetrieb nach Rollback"
        )

        verify(
            len(read_history(workspace)) == 1,
            "Fehlgeschlagenes Update dokumentiert"
        )


def interrupted_update():

    with tempfile.TemporaryDirectory(
        prefix="ask-transaction-test-",
        dir="/tmp"
    ) as directory:

        workspace = Path(directory)

        local, remote, target = fixture(
            workspace
        )

        original = head(local)

        try:

            run_update(
                local, workspace,
                remote, target,
                fail_at="git_interruption"
            )

        except SystemExit as exc:

            verify(
                exc.code == 98,
                "Unterbrechung simuliert"
            )

        else:

            raise RuntimeError(
                "Expected interruption"
            )

        verify(
            maintenance_required(
                workspace / "coordination"
            ),
            "Wartungsmarker bleibt erhalten"
        )

        try:

            with library_process(
                workspace / "coordination"
            ):
                pass

        except BusyError:

            verify(
                True,
                "Neue Bibliotheksjobs blockiert"
            )

        else:
            raise RuntimeError(
                "Unprotected job execution"
            )

        result = recover_update(
            local, workspace
        )

        verify(
            result["status"] == "rolled_back",
            "Koordinierte Recovery erfolgreich"
        )

        verify(
            head(local) == original,
            "Alter Commit wiederhergestellt"
        )

        verify(
            (local / "askutils/config.py").read_text()
                == ORIGINAL_CONFIG,
            "Konfiguration wiederhergestellt"
        )

        verify(
            (workspace / "crontab.txt").read_text()
                == ORIGINAL_CRON,
            "Cronjobs wiederhergestellt"
        )

        verify(
            not maintenance_required(
                workspace / "coordination"
            ),
            "Wartungsmodus nach Recovery beendet"
        )

        verify(
            len(read_history(workspace)) == 1,
            "Recovery in Historie gespeichert"
        )


def dependency_block():

    with tempfile.TemporaryDirectory(
        prefix="ask-transaction-test-",
        dir="/tmp"
    ) as directory:

        workspace = Path(directory)

        local, remote, target = fixture(
            workspace
        )

        original = head(local)

        (remote / "requirements.txt").write_text(
            "example-package==1.0\n"
        )

        target = commit(
            remote,
            "New dependencies"
        )

        result = run_update(
            local, workspace,
            remote, target
        )

        verify(
            result["status"] == "blocked",
            "Paketänderung blockiert Installation"
        )

        verify(
            result["error"]
                == "dependency_review_required",
            "Blockierungsgrund gespeichert"
        )

        verify(
            head(local) == original,
            "Git-Stand unveraendert"
        )

        verify(
            (local / "version").read_text().strip()
                == OLD_VERSION,
            "Bibliotheksversion unveraendert"
        )

        verify(
            not result["recovery_required"],
            "Keine Recovery bei Vorpruefung"
        )

        verify(
            not maintenance_required(
                workspace / "coordination"
            ),
            "Normalbetrieb weiterhin moeglich"
        )


def main():

    print("=== TEST: Koordiniertes Update ===")
    successful_update()

    print()
    print("=== TEST: Koordinierter Rollback ===")
    rollback_test()

    print()
    print("=== TEST: Unterbrechung und Recovery ===")
    interrupted_update()

    print()
    print("=== TEST: Abhaengigkeitsblockierung ===")
    dependency_block()

    print()
    print("BESTANDENE CONTROLLER TESTS:", PASSED)
    print("ALLE CONTROLLER TESTS BESTANDEN")


if __name__ == "__main__":
    main()
