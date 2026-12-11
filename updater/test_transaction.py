"""Isolated AllSkyKamera update tests."""

import json
import subprocess
import tempfile

from pathlib import Path

from updater.transaction import (
    apply_test_update,
    restore_transaction,
    update_lock,
    validate_sandbox,
    LIVE_ROOT
)

OLD_VERSION = "v2026.11.02_01"
NEW_VERSION = "v2026.12.11_01"

ORIGINAL_CONFIG = (
    "KAMERA_ID = 'ASK001'\n"
    "INDI = 0\n"
    "CUSTOM_SENSOR_OFFSET = 2.75\n"
)

ORIGINAL_CRON = (
    "# Individual user job\n"
    "0 16 * * * /bin/true\n"
)

PASSED = 0


def verify(condition, message):

    global PASSED

    if not condition:

        raise RuntimeError(
            "TEST FAILED: " + message
        )

    PASSED += 1

    print("OK:", message)


def command(root, *args):

    return subprocess.check_output(
        [
            "git", "-C", str(root),
            "-c", "core.hooksPath=/dev/null",
            *args
        ],
        stderr=subprocess.DEVNULL
    ).decode().strip()


def commit(root, message):

    command(root, "add", "-A")

    command(
        root,
        "-c", "user.name=Updater Test",
        "-c", "user.email=test@example.invalid",
        "commit", "-m", message
    )

    return command(
        root, "rev-parse", "HEAD"
    )


def fixture(workspace):

    (workspace / ".test-only").touch()

    local = workspace / "local"
    remote = workspace / "remote"

    local.mkdir()

    command(
        local, "init", "-b", "main"
    )

    (local / "version").write_text(
        OLD_VERSION + "\n"
    )

    (local / "existing.py").write_text(
        "VALUE = 1\n"
    )

    (local / "obsolete.py").write_text(
        "VALUE = 0\n"
    )

    (local / ".gitignore").write_text(
        "askutils/config.py\n"
        "askutils/ASKsecret.py\n"
        "logs/\n"
        "setupui/data/\n"
    )

    commit(local, "Initial test version")

    command(
        workspace,
        "clone",
        str(local),
        str(remote)
    )

    (remote / "version").write_text(
        NEW_VERSION + "\n"
    )

    (remote / "existing.py").write_text(
        "VALUE = 2\n"
    )

    (remote / "obsolete.py").unlink()

    (remote / "newmodule").mkdir()

    (remote / "newmodule/new.py").write_text(
        "VALUE = 3\n"
    )

    target = commit(
        remote, "New test version"
    )

    (local / "askutils").mkdir()

    (local / "askutils/config.py").write_text(
        ORIGINAL_CONFIG
    )

    (local / "askutils/ASKsecret.py").write_text(
        "API_KEY = 'TEST_ONLY'\n"
    )

    (local / "setupui/data").mkdir(
        parents=True
    )

    (local / "setupui/data/ui_config.json").write_text(
        '{"username":"test"}'
    )

    (local / "logs").mkdir()

    (local / "logs/current.log").write_text(
        "Runtime data"
    )

    (local / "my_custom_script.py").write_text(
        "CUSTOM = True\n"
    )

    (workspace / "crontab.txt").write_text(
        ORIGINAL_CRON
    )

    return local, remote, target


def check_local_data(local):

    verify(
        (local / "askutils/ASKsecret.py").read_text()
        == "API_KEY = 'TEST_ONLY'\n",
        "API-Key unveraendert"
    )

    verify(
        (local / "setupui/data/ui_config.json").read_text()
        == '{"username":"test"}',
        "SetupUI Konfiguration unveraendert"
    )

    verify(
        (local / "my_custom_script.py").read_text()
        == "CUSTOM = True\n",
        "Lokale Zusatzdatei unveraendert"
    )

    verify(
        (local / "logs/current.log").is_file(),
        "Laufzeitdaten erhalten"
    )


def check_rollback(local, workspace, state):

    verify(
        state["status"] == "rolled_back",
        "Rollback abgeschlossen"
    )

    verify(
        (local / "version").read_text().strip()
        == OLD_VERSION,
        "Alte Version wiederhergestellt"
    )

    verify(
        (local / "existing.py").read_text()
        == "VALUE = 1\n",
        "Alte Programmdatei wiederhergestellt"
    )

    verify(
        (local / "obsolete.py").is_file(),
        "Entfernte Programmdatei wiederhergestellt"
    )

    verify(
        not (local / "newmodule/new.py").exists(),
        "Neue Programmdatei zurueckgenommen"
    )

    verify(
        (local / "askutils/config.py").read_text()
        == ORIGINAL_CONFIG,
        "Originalkonfiguration wiederhergestellt"
    )

    verify(
        (workspace / "crontab.txt").read_text()
        == ORIGINAL_CRON,
        "Originalcronjobs wiederhergestellt"
    )

    check_local_data(local)


def run_case(name, fail_at=None):

    print()
    print("=== TEST:", name, "===")

    with tempfile.TemporaryDirectory(
        prefix="ask-transaction-test-",
        dir="/tmp"
    ) as directory:

        workspace = Path(directory)

        local, remote, target = fixture(
            workspace
        )

        if fail_at == "interruption":

            try:

                apply_test_update(
                    local, workspace,
                    remote, target,
                    fail_at=fail_at
                )

            except SystemExit as exc:

                verify(
                    exc.code == 99,
                    "Unterbrechung simuliert"
                )

            else:
                raise RuntimeError(
                    "Interruption not simulated"
                )

            journal = json.loads(
                (workspace / "transaction.json").read_text()
            )

            verify(
                journal["status"] == "installing",
                "Offene Transaktion erkannt"
            )

            try:

                apply_test_update(
                    local, workspace,
                    remote, target
                )

            except RuntimeError as exc:

                verify(
                    str(exc)
                    == "unfinished_transaction",
                    "Weiteres Update blockiert"
                )

            else:
                raise RuntimeError(
                    "Unfinished update not blocked"
                )

            # New runtime data must survive recovery.
            (local / "logs/current.log").write_text(
                "New runtime data"
            )

            state = restore_transaction(
                local, workspace
            )

            check_rollback(
                local, workspace, state
            )

            verify(
                (local / "logs/current.log").read_text()
                == "New runtime data",
                "Neue Laufzeitdaten nicht zurueckgesetzt"
            )

            return

        state = apply_test_update(
            local, workspace,
            remote, target,
            fail_at=fail_at
        )

        if fail_at:

            check_rollback(
                local, workspace, state
            )

            return

        verify(
            state["status"] == "committed",
            "Update erfolgreich"
        )

        verify(
            (local / "version").read_text().strip()
            == NEW_VERSION,
            "Neue Version bestaetigt"
        )

        verify(
            (local / "existing.py").read_text()
            == "VALUE = 2\n",
            "Programmdatei aktualisiert"
        )

        verify(
            (local / "newmodule/new.py").is_file(),
            "Neue Programmdatei installiert"
        )

        verify(
            not (local / "obsolete.py").exists(),
            "Veraltete Programmdatei entfernt"
        )

        config = (
            local / "askutils/config.py"
        ).read_text()

        verify(
            "CUSTOM_SENSOR_OFFSET = 2.75"
            in config,
            "Individuelle Kalibrierung erhalten"
        )

        verify(
            "HEALTHNESS_ENABLED = True"
            in config,
            "Healthness automatisch aktiviert"
        )

        verify(
            "HEALTHNESS_LOG_INTERVAL_MIN = 60"
            in config,
            "Healthness Intervall ergaenzt"
        )

        cron = (
            workspace / "crontab.txt"
        ).read_text()

        verify(
            ORIGINAL_CRON in cron,
            "Individueller Cronjob erhalten"
        )

        verify(
            cron.count(
                "-m scripts.healthness --upload"
            ) == 1,
            "Genau ein Healthness Cronjob"
        )

        verify(
            "17 * * * *" in cron,
            "Kameraspezifischer Zeitplan korrekt"
        )

        check_local_data(local)


def main():

    run_case("Normales Update")

    run_case(
        "Installationsfehler",
        "installation"
    )

    run_case(
        "Migrationsfehler",
        "migration"
    )

    run_case(
        "Fehler bei Abschlusspruefung",
        "verification"
    )

    run_case(
        "Unterbrochenes Update",
        "interruption"
    )

    print()
    print("=== TEST: Parallele Updates ===")

    with tempfile.TemporaryDirectory(
        prefix="ask-transaction-test-",
        dir="/tmp"
    ) as directory:

        workspace = Path(directory)

        local, remote, target = fixture(
            workspace
        )

        with update_lock(workspace):

            try:

                apply_test_update(
                    local, workspace,
                    remote, target
                )

            except RuntimeError as exc:

                verify(
                    str(exc)
                    == "update_already_running",
                    "Paralleles Update blockiert"
                )

            else:
                raise RuntimeError(
                    "Parallel update accepted"
                )

    print()
    print("=== TEST: Produktivsperre ===")

    try:

        validate_sandbox(
            LIVE_ROOT,
            LIVE_ROOT.parent
        )

    except RuntimeError:

        verify(
            True,
            "Produktive Bibliothek geschuetzt"
        )

    else:
        raise RuntimeError(
            "Live installation accepted"
        )

    print()
    print("BESTANDENE TESTS:", PASSED)
    print("ALLE TRANSAKTIONSTESTS BESTANDEN")


if __name__ == "__main__":
    main()
