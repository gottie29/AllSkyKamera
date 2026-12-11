"""Isolated coordination and independent recovery tests."""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from pathlib import Path

from updater.coordination import (
    BusyError,
    library_process,
    maintenance,
    maintenance_required,
    recovery
)

from updater.transaction import apply_test_update

from updater.test_transaction import (
    fixture,
    ORIGINAL_CONFIG,
    ORIGINAL_CRON,
    OLD_VERSION
)

from updater.git_sync import head

PASSED = 0


def verify(condition, label):

    global PASSED

    if not condition:
        raise RuntimeError(
            "FAILED: " + label
        )

    PASSED += 1

    print("OK:", label)


def reject(action, expected, label):

    try:
        action()

    except BusyError as exc:

        verify(
            str(exc) == expected,
            label
        )

    else:
        raise RuntimeError(
            "Unexpected success: " + label
        )


def attempt_library(directory):

    with library_process(directory):
        pass


def attempt_update(directory):

    with maintenance(
        directory,
        timeout=0.1
    ) as result:

        result["completed"] = True


def basic_tests():

    with tempfile.TemporaryDirectory(
        prefix="ask-coordination-test-"
    ) as directory:

        folder = Path(directory)

        with library_process(folder):

            with library_process(folder):

                verify(
                    True,
                    "Parallele Bibliotheksprozesse"
                )

            reject(
                lambda: attempt_update(folder),
                "coordination_timeout",
                "Update wartet auf laufenden Prozess"
            )

            verify(
                not maintenance_required(folder),
                "Timeout ohne Installation sauber beendet"
            )

        with maintenance(
            folder, timeout=1
        ) as result:

            verify(
                maintenance_required(folder),
                "Wartungsmodus aktiv"
            )

            reject(
                lambda: attempt_library(folder),
                "maintenance_pending",
                "Neue Bibliotheksprozesse blockiert"
            )

            reject(
                lambda: attempt_update(folder),
                "coordination_timeout",
                "Zweites Update blockiert"
            )

            result["completed"] = True

        verify(
            not maintenance_required(folder),
            "Wartungsmodus erfolgreich beendet"
        )

        attempt_library(folder)

        verify(
            True,
            "Bibliotheksbetrieb wieder freigegeben"
        )


def interruption_test():

    with tempfile.TemporaryDirectory(
        prefix="ask-coordination-test-"
    ) as directory:

        folder = Path(directory)

        try:

            with maintenance(
                folder,
                timeout=1
            ):

                raise RuntimeError(
                    "Simulated update failure"
                )

        except RuntimeError as exc:

            assert str(exc) == (
                "Simulated update failure"
            )

        verify(
            maintenance_required(folder),
            "Fehler hinterlaesst Recovery-Marker"
        )

        reject(
            lambda: attempt_library(folder),
            "maintenance_pending",
            "Bibliotheksbetrieb bleibt gesperrt"
        )

        reject(
            lambda: attempt_update(folder),
            "recovery_required",
            "Weiteres Update bis Recovery blockiert"
        )

        with recovery(folder) as result:

            result["completed"] = False

        verify(
            maintenance_required(folder),
            "Fehlgeschlagene Recovery bleibt gesperrt"
        )

        with recovery(folder) as result:

            result["completed"] = True

        verify(
            not maintenance_required(folder),
            "Erfolgreiche Recovery gibt Betrieb frei"
        )


def process_test():

    with tempfile.TemporaryDirectory(
        prefix="ask-coordination-test-"
    ) as directory:

        folder = Path(directory)

        child_code = """
import sys
import time

from pathlib import Path
from updater.coordination import library_process

with library_process(Path(sys.argv[1])):

    print("READY", flush=True)

    time.sleep(30)
"""

        child = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                child_code,
                str(folder)
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True
        )

        try:

            import select

            ready, _, _ = select.select(
                [child.stdout], [], [], 10
            )

            if not ready:
                raise RuntimeError(
                    "Worker startup timeout"
                )

            verify(
                child.stdout.readline().strip()
                    == "READY",
                "Separater Bibliotheksprozess gestartet"
            )

            reject(
                lambda: attempt_update(folder),
                "coordination_timeout",
                "Separater laufender Prozess geschuetzt"
            )

            verify(
                child.poll() is None,
                "Laufender Prozess nicht beendet"
            )

        finally:

            if child.poll() is None:
                child.terminate()

            child.communicate(timeout=10)

        attempt_update(folder)

        verify(
            True,
            "Update nach Prozessende moeglich"
        )


def killed_updater_test():

    with tempfile.TemporaryDirectory(
        prefix="ask-coordination-test-"
    ) as directory:

        folder = Path(directory)

        child_code = """
import sys
import time

from pathlib import Path
from updater.coordination import maintenance

with maintenance(Path(sys.argv[1])):

    print("READY", flush=True)

    time.sleep(30)
"""

        child = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                child_code,
                str(folder)
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True
        )

        try:

            import select

            ready, _, _ = select.select(
                [child.stdout], [], [], 10
            )

            if not ready:
                raise RuntimeError(
                    "Updater startup timeout"
                )

            verify(
                child.stdout.readline().strip()
                    == "READY",
                "Separater Updateprozess gestartet"
            )

            os.kill(
                child.pid,
                signal.SIGKILL
            )

            child.communicate(timeout=10)

            verify(
                child.returncode
                    == -signal.SIGKILL,
                "Harter Prozessabbruch simuliert"
            )

            verify(
                maintenance_required(folder),
                "Recovery-Marker ueberlebt Prozessabbruch"
            )

            reject(
                lambda: attempt_library(folder),
                "maintenance_pending",
                "Bibliothek bleibt nach Abbruch gesperrt"
            )

            with recovery(folder) as result:

                result["completed"] = True

            attempt_library(folder)

            verify(
                True,
                "Sperren nach Recovery freigegeben"
            )

        finally:

            if child.poll() is None:

                child.kill()
                child.communicate(timeout=10)


def independent_recovery_test():

    source = Path(__file__).resolve().parents[1]

    with tempfile.TemporaryDirectory(
        prefix="ask-transaction-test-",
        dir="/tmp"
    ) as directory:

        workspace = Path(directory)

        local, remote, target = fixture(
            workspace
        )

        original_commit = head(local)

        bundle = workspace / "recovery_bundle"

        bundle.mkdir(mode=0o700)

        shutil.copytree(
            source / "updater",
            bundle / "updater",
            ignore=shutil.ignore_patterns(
                "__pycache__", "*.pyc"
            )
        )

        migration = (
            bundle / "askutils/utils"
        )

        migration.mkdir(parents=True)

        shutil.copy2(
            source / "askutils/utils/migration.py",
            migration / "migration.py"
        )

        try:

            apply_test_update(
                local,
                workspace,
                remote,
                target,
                fail_at="git_interruption"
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

        # A damaged application must not be needed
        # by the external recovery bundle.

        (local / "existing.py").write_text(
            "INVALID PYTHON !!!\n"
        )

        (local / "logs/current.log").write_text(
            "Runtime data after interruption"
        )

        process = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(
                    bundle
                    / "updater/recovery_runner.py"
                ),
                "--workspace",
                str(workspace)
            ],
            cwd="/tmp",
            capture_output=True,
            text=True,
            timeout=60
        )

        if process.returncode != 0:

            raise RuntimeError(
                "Independent recovery failed: "
                + process.stderr[-1000:]
            )

        state = json.loads(process.stdout)

        verify(
            state["status"] == "rolled_back",
            "Externes Recovery erfolgreich"
        )

        verify(
            head(local) == original_commit,
            "Urspruenglicher Git-Commit aktiv"
        )

        verify(
            (local / "version").read_text().strip()
                == OLD_VERSION,
            "Urspruengliche Version aktiv"
        )

        verify(
            (local / "existing.py").read_text()
                == "VALUE = 1\n",
            "Beschaedigte Programmdatei repariert"
        )

        verify(
            (local / "askutils/config.py").read_text()
                == ORIGINAL_CONFIG,
            "Konfiguration wiederhergestellt"
        )

        verify(
            (workspace / "crontab.txt").read_text()
                == ORIGINAL_CRON,
            "Test-Crontab wiederhergestellt"
        )

        verify(
            (local / "logs/current.log").read_text()
                == "Runtime data after interruption",
            "Neue Laufzeitdaten erhalten"
        )


def main():

    print("=== TEST: Gemeinsame Sperren ===")
    basic_tests()

    print()
    print("=== TEST: Unterbrechung und Recovery ===")
    interruption_test()

    print()
    print("=== TEST: Separater Bibliotheksprozess ===")
    process_test()

    print()
    print("=== TEST: Harter Prozessabbruch ===")
    killed_updater_test()

    print()
    print("=== TEST: Unabhaengige Wiederherstellung ===")
    independent_recovery_test()

    print()
    print("BESTANDENE KOORDINATIONSTESTS:", PASSED)
    print("ALLE KOORDINATIONSTESTS BESTANDEN")


if __name__ == "__main__":
    main()
