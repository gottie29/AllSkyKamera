#!/usr/bin/env python3
"""
manage_crontabs.py

Liest die aktuelle Crontab, entfernt alle alten AUTOCRON-Eintraege
und alle Zeilen, die zu den in config.CRONTABS definierten Jobs gehoeren,
und schreibt dann die aktuelle Liste aus config.CRONTABS wieder hinein.

Die Jobs werden mit Kommentaren der Form

    # AUTOCRON: <Kommentar>
    */5 * * * * cd /pfad/zur/AllSkyKamera && python3 -m scripts.irgendwas

eingetragen.
"""

import subprocess
import tempfile
import os

from askutils import config
from askutils.utils.logger import log, warn


def get_existing_crontab() -> str:
    """Aktuelle Crontab des Benutzers als String zurueckgeben.
    Wenn noch keine Crontab existiert, leere Zeichenkette zurueckgeben.
    """
    try:
        result = subprocess.run(
            ["crontab", "-l"],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
            env={**os.environ, "LC_ALL": "C"},
        )
    except FileNotFoundError:
        raise RuntimeError("crontab_command_missing")

    if result.returncode != 0:

        if "no crontab for" in result.stderr.lower():
            return ""

        raise RuntimeError("crontab_read_failed")

    return result.stdout


def write_new_crontab(new_content: str) -> None:
    """Neue Crontab aus einem String schreiben."""
    with tempfile.NamedTemporaryFile(delete=False, mode="w") as temp:
        temp.write(new_content)
        temp_path = temp.name

    try:
        subprocess.run(
            ["crontab", temp_path],
            check=True,
            timeout=15
        )
    finally:
        try:
            os.unlink(temp_path)
        except OSError:
            pass


def update_crontab() -> None:

    from pathlib import Path

    from askutils.utils.cron_runtime import (
        reconcile_legacy_jobs
    )

    root = Path(__file__).resolve().parents[1]

    original = get_existing_crontab()

    updated = reconcile_legacy_jobs(
        original,
        getattr(config, "CRONTABS", []),
        root
    )

    if updated == original:

        log("Crontab unveraendert.")
        return

    if get_existing_crontab() != original:

        raise RuntimeError(
            "crontab_changed_concurrently"
        )

    write_new_crontab(updated)

    if get_existing_crontab() != updated:

        raise RuntimeError(
            "crontab_verification_failed"
        )

    log("Fehlende Cronjobs ergaenzt.")


if __name__ == "__main__":
    update_crontab()
