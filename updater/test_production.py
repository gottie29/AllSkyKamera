"""Production transaction with isolated system adapter."""

import tempfile

from pathlib import Path
from unittest.mock import patch

from updater.production import (
    apply_update,
    recover_update,
    manual_rollback
)

from updater.coordination import (
    maintenance_required
)

from updater.test_transaction import (
    fixture,
    ORIGINAL_CONFIG,
    OLD_VERSION
)

from updater.git_sync import head, verify_git

from updater.history import read_history

PASSED = 0


def check(value, label):

    global PASSED

    if not value:
        raise RuntimeError(label)

    PASSED += 1
    print("OK:", label)


class FakeSystem:

    def __init__(self, cron):

        self.cron = (True, cron)
        self.active = True
        self.fail_start = False
        self.interrupt_start = False

    def read_crontab(self):
        return self.cron

    def replace_crontab(self, expected, replacement):

        assert self.cron == expected

        self.cron = replacement

    def service_active(self):
        return self.active

    def stop_service(self):
        self.active = False

    def start_service(self):

        if self.interrupt_start:

            self.interrupt_start = False

            raise SystemExit(98)

        if self.fail_start:

            self.fail_start = False

            raise RuntimeError(
                "simulated_setupui_failure"
            )

        self.active = True

    def verify_health(self):

        assert self.active

        return True


def run_case(mode):

    print()
    print("=== TEST:", mode, "===")

    with tempfile.TemporaryDirectory(
        prefix="ask-transaction-test-"
    ) as folder:

        workspace = Path(folder)

        local, remote, target = fixture(
            workspace
        )

        original = head(local)

        initial_cron = (
            workspace / "crontab.txt"
        ).read_bytes()

        system = FakeSystem(initial_cron)

        directory = workspace / "production-state"

        if mode == "setupui_failure":

            system.fail_start = True

        if mode == "interruption":

            system.interrupt_start = True

        try:

            result = apply_update(
                local,
                directory,
                remote,
                target,
                system
            )

        except SystemExit as exc:

            check(
                mode == "interruption"
                and exc.code == 98,
                "Prozessunterbrechung simuliert"
            )

            check(
                maintenance_required(directory),
                "Wartungsmarker erhalten"
            )

            result = recover_update(
                local,
                directory,
                system
            )

        if mode == "manual_rollback":

            check(
                result["status"] == "committed",
                "Update vor manuellem Rollback"
            )

            result = manual_rollback(
                local,
                directory,
                system
            )

        if mode == "changed_config":

            check(
                result["status"] == "committed",
                "Update vor Konfigurationsaenderung"
            )

            config = local / "askutils/config.py"

            config.write_text(
                config.read_text()
                + "\nCUSTOM_VALUE = 123\n"
            )

            result = manual_rollback(
                local,
                directory,
                system
            )

            check(
                result["status"] == "blocked",
                "Rollback nach Nutzeränderung blockiert"
            )

            check(
                "CUSTOM_VALUE = 123"
                in config.read_text(),
                "Neue Nutzereinstellung erhalten"
            )

        elif mode == "success":

            check(
                result["status"] == "committed",
                "Produktive Transaktion erfolgreich"
            )

            check(
                verify_git(local, target),
                "Neue Git-Version konsistent"
            )

            check(
                b"-m scripts.healthness --upload"
                in system.cron[1],
                "System-Crontab migriert"
            )

        else:

            check(
                result["status"] == "rolled_back",
                "Rollback erfolgreich"
            )

            check(
                verify_git(local, original),
                "Alter Git-Stand konsistent"
            )

            check(
                read_version(local) == OLD_VERSION,
                "Alte Version aktiv"
            )

            check(
                system.cron == (
                    True, initial_cron
                ),
                "Original-Crontab wiederhergestellt"
            )

            check(
                (
                    local / "askutils/config.py"
                ).read_text() == ORIGINAL_CONFIG,
                "Originalkonfiguration wiederhergestellt"
            )

        check(
            system.active,
            "SetupUI wieder aktiv"
        )

        check(
            not maintenance_required(directory),
            "Normalbetrieb freigegeben"
        )

        check(
            len(read_history(directory)) >= 1,
            "Historie vorhanden"
        )


def read_version(root):

    return (root / "version").read_text().strip()


def main():

    # Time-window rules have separate system tests.
    # No actual system access in this test suite.

    with patch(
        "updater.production.nightly_window",
        return_value={"allowed": True}
    ):

        for mode in (
            "success",
            "setupui_failure",
            "interruption",
            "manual_rollback",
            "changed_config"
        ):

            run_case(mode)

    print()
    print("BESTANDENE PRODUKTIONSTESTS:", PASSED)

    print("ALLE PRODUKTIONSTESTS BESTANDEN")


if __name__ == "__main__":
    main()
