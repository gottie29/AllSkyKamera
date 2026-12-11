#!/usr/bin/env python3
"""
AllSkyKamera Installation Migration

Standard: ausschliesslich pruefen.

--apply:
    Fehlende Konfigurationsparameter ergaenzen.

Noch keine automatische Crontab-Aenderung.
"""

import argparse
import json
import sys
import os
import fcntl
import tempfile
import subprocess
from pathlib import Path

from askutils.utils.migration import (
    migrate,
    healthness_cron_block,
    merge_healthness_cron,
    get_healthness_settings,
    CONFIG_PATH,
    STATE_DIR,
    BACKUP_DIR
)



def read_crontab():
    env = dict(os.environ)
    env["LC_ALL"] = "C"

    result = subprocess.run(
        ["crontab", "-l"],
        capture_output=True,
        text=True,
        timeout=15,
        env=env
    )

    if result.returncode == 0:
        return result.stdout

    if "no crontab for" in result.stderr.lower():
        return ""

    raise RuntimeError(
        "crontab_read_failed"
    )


def write_crontab(content):
    result = subprocess.run(
        ["crontab", "-"],
        input=content,
        capture_output=True,
        text=True,
        timeout=15
    )

    if result.returncode != 0:
        raise RuntimeError(
            "crontab_write_failed"
        )


def apply_healthness_cron():
    STATE_DIR.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700
    )

    lock = STATE_DIR / ".migration.lock"

    with lock.open("a+b") as guard:
        fcntl.flock(
            guard,
            fcntl.LOCK_EX
        )

        settings = get_healthness_settings(
            CONFIG_PATH.read_text(
                encoding="utf-8"
            )
        )

        original = read_crontab()

        updated = merge_healthness_cron(
            original, settings
        )

        if updated == original:
            return {
                "changed": False,
                "backup": None
            }

        BACKUP_DIR.mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700
        )

        folder = Path(
            tempfile.mkdtemp(
                prefix="cron-migration-",
                dir=str(BACKUP_DIR)
            )
        )

        backup = folder / "crontab.txt"

        fd = os.open(
            backup,
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL,
            0o600
        )

        with os.fdopen(fd, "w") as stream:
            stream.write(original)

        if read_crontab() != original:
            raise RuntimeError(
                "crontab_changed_concurrently"
            )

        write_crontab(updated)

        if read_crontab() != updated:
            raise RuntimeError(
                "crontab_verification_failed"
            )

        return {
            "changed": True,
            "backup": str(backup)
        }


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--apply",
        action="store_true"
    )

    parser.add_argument(
        "--json",
        action="store_true"
    )

    parser.add_argument(
        "--apply-cron",
        action="store_true",
        help="Healthness-Cronjob installieren"
    )

    args = parser.parse_args()

    try:
        result = migrate(
            apply=args.apply or args.apply_cron
        )

        result["cron"] = (
            apply_healthness_cron()
            if args.apply_cron else None
        )

        if args.json:
            print(json.dumps(
                result,
                indent=2,
                ensure_ascii=False
            ))
            return 0

        print(
            "ALLSKYKAMERA MIGRATION v"
            + result["version"]
        )

        print("Modus:", result["mode"])

        for item in result["migrations"]:
            print()
            print(
                item["id"],
                item["name"]
            )

            if item["added_keys"]:
                for key in item["added_keys"]:
                    print("  FEHLT:", key)
            else:
                print(
                    "  OK: Bereits vorhanden"
                )

        print()
        print("=== HEALTHNESS SOLLZUSTAND ===")

        settings = result["healthness"]

        print("Kamera:", settings["camera"])
        print("Aktiviert:", settings["enabled"])
        print(
            "Intervall:",
            settings["interval_min"],
            "Minuten"
        )

        print()
        print(
            "=== GEPLANTER HEALTHNESS CRONJOB ==="
        )

        block = healthness_cron_block(
            settings
        )

        print(
            block or "Deaktiviert"
        )

        if result["cron"] is None:
            print("Cronjob nur angezeigt.")
        else:
            print(
                "Cronjob geaendert:",
                result["cron"]["changed"]
            )

            if result["cron"]["backup"]:
                print(
                    "Cronjob Backup:",
                    result["cron"]["backup"]
                )

        if result["backup"]:
            print(
                "Backup:", result["backup"]
            )

        print(
            "Konfiguration geaendert:"
            if args.apply else
            "Aenderungen erforderlich:",
            result["changed"]
        )

        return 0

    except Exception as exc:
        # Keine Konfigurationsinhalte oder
        # Zugangsdaten in Fehlermeldungen ausgeben.
        print(
            "Migration fehlgeschlagen:",
            type(exc).__name__,
            file=sys.stderr
        )

        return 1


if __name__ == "__main__":
    raise SystemExit(main())
