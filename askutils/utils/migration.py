"""
AllSkyKamera Installation Migration v0.1.0

Gemeinsame Grundlage fuer Bibliotheksmigrationen.

- Keine Ausfuehrung von config.py
- Bestehende Einstellungen bleiben erhalten
- Atomare Konfigurationsaenderungen
- Geschuetzte Backups
- Wiederholbar ohne doppelte Eintraege
"""

import ast
import datetime
import fcntl
import json
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path

VERSION = "0.1.0"
ROOT = Path(__file__).resolve().parents[2]

CONFIG_PATH = ROOT / "askutils" / "config.py"

STATE_DIR = ROOT / "tmp" / "migration"
BACKUP_DIR = Path.home() / "AllSkyKamera-backups"

HEALTHNESS_DEFAULTS = {
    "HEALTHNESS_ENABLED": True,
    "HEALTHNESS_LOG_INTERVAL_MIN": 60
}

SUPPORTED_INTERVALS = (
    60, 360, 720, 1440
)

BEGIN = "# BEGIN ALLSKY HEALTHNESS AUTOCRON"
END = "# END ALLSKY HEALTHNESS AUTOCRON"

MIGRATIONS = [
    {
        "id": "M001",
        "name": "Healthness configuration",
        "defaults": HEALTHNESS_DEFAULTS
    }
]


def utc_now():
    return datetime.datetime.now(
        datetime.timezone.utc
    ).isoformat()


def atomic_write(path, content, mode=0o600):
    path = Path(path)

    if path.is_symlink():
        raise RuntimeError(
            "Symlink als Schreibziel nicht erlaubt"
        )

    fd, tmp = tempfile.mkstemp(
        prefix=".migration-",
        dir=str(path.parent)
    )

    try:
        with os.fdopen(
            fd, "w", encoding="utf-8"
        ) as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())

        os.chmod(tmp, mode)
        os.replace(tmp, path)

    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def assigned_names(tree):
    """
    Ermittelt vorhandene Zuweisungen.

    Auch dynamisch gesetzte Werte werden als
    vorhanden erkannt und nicht ueberschrieben.
    """

    names = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Store):
                names.add(node.id)

    return names


def literal_config(content, allowed):
    """
    Liest ausschliesslich freigegebene,
    statisch definierte Konfigurationswerte.
    """

    tree = ast.parse(content)
    result = {}

    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
            value_node = node.value

        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value_node = node.value

        else:
            continue

        for target in targets:
            if not isinstance(target, ast.Name):
                continue

            if target.id not in allowed:
                continue

            try:
                result[target.id] = ast.literal_eval(
                    value_node
                )
            except (
                TypeError, ValueError, SyntaxError
            ):
                result[target.id] = None

    return result


def ensure_defaults(content, defaults, title):
    """
    Ergaenzt ausschliesslich fehlende Variablen.
    Bestehende Inhalte werden nicht umgeschrieben.
    """

    tree = ast.parse(content)
    existing = assigned_names(tree)

    missing = {
        key: value
        for key, value in defaults.items()
        if key not in existing
    }

    if not missing:
        return content, []

    lines = [
        "",
        "# ----------------------------------------",
        "# " + title,
        "# ----------------------------------------"
    ]

    for key, value in missing.items():
        lines.append(
            f"{key} = {value!r}"
        )

    updated = content

    if not updated.endswith("\n"):
        updated += "\n"

    updated += "\n".join(lines) + "\n"

    ast.parse(updated)

    return updated, list(missing)


def prepare_config(content):
    result = content
    applied = []

    for migration in MIGRATIONS:
        result, keys = ensure_defaults(
            result,
            migration["defaults"],
            migration["name"]
        )

        applied.append({
            "id": migration["id"],
            "name": migration["name"],
            "added_keys": keys,
            "changed": bool(keys)
        })

    return result, applied


def get_healthness_settings(content):
    allowed = {
        "HEALTHNESS_ENABLED",
        "HEALTHNESS_LOG_INTERVAL_MIN",
        "KAMERA_ID",
        "CAMERAID"
    }

    values = literal_config(
        content, allowed
    )

    enabled = values.get(
        "HEALTHNESS_ENABLED"
    )

    interval = values.get(
        "HEALTHNESS_LOG_INTERVAL_MIN"
    )

    camera = (
        values.get("KAMERA_ID")
        or values.get("CAMERAID")
    )

    if type(enabled) is not bool:
        raise ValueError(
            "HEALTHNESS_ENABLED nicht eindeutig"
        )

    if (
        type(interval) is not int
        or interval not in SUPPORTED_INTERVALS
    ):
        raise ValueError(
            "Healthness Intervall nicht unterstuetzt"
        )

    if (
        not isinstance(camera, str)
        or not re.fullmatch(
            r"ASK\d{3}", camera
        )
    ):
        raise ValueError(
            "Kamera-ID nicht eindeutig"
        )

    return {
        "enabled": enabled,
        "interval_min": interval,
        "camera": camera
    }


def cron_schedule(camera, interval):
    """
    Verteilt Kameras deterministisch.

    ASK001 startet jeweils zur Minute 17.
    Weitere Kamera-IDs werden verteilt.
    """

    number = int(camera[3:])
    slot = (number * 17) % interval

    minute = slot % 60

    if interval == 60:
        return f"{minute} * * * *"

    hours = interval // 60
    first_hour = slot // 60

    hour_list = ",".join(
        str(hour)
        for hour in range(
            first_hour, 24, hours
        )
    )

    return f"{minute} {hour_list} * * *"


def healthness_cron_block(
    settings, project_root=ROOT
):
    if not settings["enabled"]:
        return ""

    from askutils.utils.cron_runtime import module_command

    schedule = cron_schedule(
        settings["camera"],
        settings["interval_min"]
    )

    lines = [
        BEGIN,
        "# AllSkyKamera Healthness",
        (
            f"{schedule} "
            + module_command(
                project_root,
                "scripts.healthness",
                ("--upload",)
            )
        ),
        END
    ]

    return "\n".join(lines) + "\n"


def merge_healthness_cron(
    raw, settings, project_root=ROOT
):
    """
    Ersetzt ausschliesslich unseren eigenen
    Healthness-Block.

    Andere Cronjobs bleiben unveraendert.
    Fehlerhafte Blockgrenzen fuehren zum Abbruch.
    """

    lines = raw.splitlines(keepends=True)
    kept = []

    inside = False
    blocks = 0

    for line in lines:
        marker = line.strip()

        if marker == BEGIN:
            if inside or blocks:
                raise RuntimeError(
                    "Mehrfacher Healthness-Block"
                )

            inside = True
            blocks += 1
            continue

        if marker == END:
            if not inside:
                raise RuntimeError(
                    "Unerwartetes Blockende"
                )

            inside = False
            continue

        if not inside:
            if (
                marker
                and not marker.startswith("#")
                and re.search(
                    r"-m\s+scripts\.healthness\b",
                    marker
                )
            ):
                raise RuntimeError(
                    "Manueller Healthness-Cronjob "
                    "vorhanden"
                )

            kept.append(line)

    if inside:
        raise RuntimeError(
            "Healthness-Block nicht geschlossen"
        )

    updated = "".join(kept)

    block = healthness_cron_block(
        settings, project_root
    )

    if block:
        if updated and not updated.endswith("\n"):
            updated += "\n"

        updated += block

    return updated


def create_backup(config_path):
    BACKUP_DIR.mkdir(
        mode=0o700,
        parents=True,
        exist_ok=True
    )

    folder = Path(tempfile.mkdtemp(
        prefix="migration-",
        dir=str(BACKUP_DIR)
    ))

    target = folder / "config.py"

    shutil.copyfile(config_path, target)
    os.chmod(target, 0o600)

    return folder


def migrate(apply=False):
    if not CONFIG_PATH.is_file():
        raise FileNotFoundError(
            "config.py fehlt"
        )

    if CONFIG_PATH.is_symlink():
        raise RuntimeError(
            "config.py ist ein Symlink"
        )

    if not apply:
        original = CONFIG_PATH.read_text(
            encoding="utf-8"
        )

        updated, migrations = prepare_config(
            original
        )

        return {
            "version": VERSION,
            "mode": "check",
            "changed": original != updated,
            "migrations": migrations,
            "healthness": get_healthness_settings(
                updated
            ),
            "backup": None
        }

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

        original = CONFIG_PATH.read_text(
            encoding="utf-8"
        )

        updated, migrations = prepare_config(
            original
        )

        settings = get_healthness_settings(
            updated
        )

        backup = None
        changed = original != updated

        if changed:
            backup = create_backup(
                CONFIG_PATH
            )

            mode = stat.S_IMODE(
                CONFIG_PATH.stat().st_mode
            )

            if CONFIG_PATH.read_text(
                encoding="utf-8"
            ) != original:
                raise RuntimeError(
                    "config.py zwischenzeitlich "
                    "veraendert"
                )

            atomic_write(
                CONFIG_PATH, updated, mode
            )

        result = {
            "version": VERSION,
            "mode": "apply",
            "changed": changed,
            "migrations": migrations,
            "healthness": settings,
            "backup": (
                str(backup)
                if backup else None
            ),
            "completed_at": utc_now()
        }

        atomic_write(
            STATE_DIR / "latest.json",
            json.dumps(
                result,
                indent=2,
                ensure_ascii=False
            ) + "\n"
        )

        return result
