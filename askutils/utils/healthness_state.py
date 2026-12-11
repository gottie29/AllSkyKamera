"""
AllSkyKamera Healthness State v0.1

Lokale Gesundheitsnachweise.
Keine Messwerte und keine Datenuebertragung.
"""

import datetime
import json
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = ROOT / "tmp" / "healthness"


def utc_now():
    return datetime.datetime.now(
        datetime.timezone.utc
    ).isoformat()


def record_sensor(sensor, status, code):
    """
    Aktualisiert den lokalen Sensorzustand.
    Fehler der Diagnostik duerfen niemals
    die regulaere Sensormessung abbrechen.
    """

    tmp = None

    try:
        if sensor not in ("tsl2591", "mlx90614"):
            return

        if status not in ("ok", "warning", "error"):
            return

        STATE_DIR.mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700
        )

        target = STATE_DIR / (sensor + ".json")

        previous = {}

        try:
            previous = json.loads(
                target.read_text()
            )
            if not isinstance(previous, dict):
                previous = {}
        except (OSError, ValueError):
            pass

        now = utc_now()

        data = {
            "schema_version": 1,
            "sensor": sensor,
            "last_attempt": now,
            "last_success": (
                now if status == "ok"
                else previous.get("last_success")
            ),
            "status": status,
            "code": code
        }

        fd, tmp = tempfile.mkstemp(
            prefix=".healthness-",
            dir=str(STATE_DIR)
        )

        with os.fdopen(fd, "w") as f:
            json.dump(
                data, f,
                indent=2,
                allow_nan=False
            )
            f.write("\n")

        os.replace(tmp, target)
        tmp = None

    except Exception:
        # Gesundheitsnachweise sind optional.
        # Bestehende Logger bleiben funktionsfaehig.
        pass

    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
