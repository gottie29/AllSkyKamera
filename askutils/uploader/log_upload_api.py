"""Kleiner, unabhängiger HTTPS-Versand abgeschlossener Nightly-JSONL-Logs.

Aufruf aus raspi_status; keine Änderung bestehender Statuswerte.
"""
import fcntl
import datetime
import time
import tempfile
import re
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import requests
from askutils.ASKsecret import API_URL, API_KEY
from askutils import config

PENDING = Path.home() / 'AllSkyKamera/logs/nightly/pending'
MAX_FILES = 1
MAX_BYTES = 256 * 1024


def upload_pending_logs():
    if not PENDING.is_dir():
        return
    if not API_KEY:
        print('log_upload: API_KEY fehlt', flush=True)
        return
    try:
        lock = PENDING / '.log_upload.lock'
        with lock.open('a+b') as guard:
            try:
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            _upload_locked()
    except Exception as exc:
        print('log_upload: Transport nicht moeglich: '+type(exc).__name__, flush=True)



def _post_report(url, path, report_type="nightly"):
    data = {"filename": path.name}

    if report_type != "nightly":
        data["type"] = report_type

    content_type = (
        "application/json"
        if report_type == "healthness"
        else "application/x-ndjson"
    )

    with path.open("rb") as fh:
        return requests.post(
            url,
            headers={"X-API-Key": API_KEY},
            data=data,
            files={
                "file": (
                    path.name,
                    fh,
                    content_type
                )
            },
            timeout=(10, 20),
            verify=True
        )


def _confirmed(response, camera, filename,
               size, checksum, report_type):
    try:
        result = response.json()
    except ValueError:
        return False

    if not isinstance(result, dict):
        return False

    return (
        response.status_code == 200
        and result.get("ok") is True
        and result.get("camera") == camera
        and result.get("filename") == filename
        and result.get("size") == size
        and result.get("sha256") == checksum
        and (
            report_type == "nightly"
            or result.get("type") == report_type
        )
    )


def _upload_locked():
    parts = urlsplit(API_URL)
    if parts.scheme != 'https' or not parts.netloc:
        print('log_upload: HTTPS API_URL fehlt', flush=True)
        return
    url = f'{parts.scheme}://{parts.netloc}/api/v1/log_upload.php'
    camera = str(getattr(config, 'KAMERA_ID', ''))
    logs = sorted(PENDING.glob('*.jsonl'), key=lambda p:p.stat().st_mtime)[:MAX_FILES]
    for path in logs:
        if not path.name.startswith(camera + '_'):
            print('log_upload: Kamera-ID passt nicht: '+path.name, flush=True)
            continue
        try:
            size = path.stat().st_size
            if not (0 < size <= MAX_BYTES):
                print('log_upload: ungueltige Groesse: '+path.name, flush=True)
                continue
            # JSONL lokal prüfen, erst dann übertragen.
            with path.open('r',encoding='utf-8') as stream:
                for line in stream:
                    if not isinstance(json.loads(line),dict):
                        raise ValueError('JSONL object erwartet')
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            response = _post_report(
                url, path, "nightly"
            )
            if _confirmed(
                response, camera, path.name,
                size, checksum, "nightly"
            ):
                # Log nie löschen, wenn Inhalt zwischen Lesen und Antwort wechselte.
                if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == checksum:
                    path.unlink()
                    print('log_upload: bestaetigt und lokal geloescht: '+path.name,flush=True)
            else:
                print('log_upload: Serverbestaetigung fehlt: '+path.name+' HTTP='+str(response.status_code),flush=True)
                break
        except (OSError, requests.RequestException, ValueError) as exc:
            print('log_upload: fehlgeschlagen: '+path.name+' '+type(exc).__name__,flush=True)
            break


# ============================================================
# AllSkyKamera Healthness Upload v0.3.0
# Gleicher API-Endpunkt wie Nightly Diagnostics.
# ============================================================

HEALTHNESS_PENDING = (
    Path(__file__).resolve().parents[2]
    / "tmp" / "healthness" / "pending"
)

HEALTHNESS_MAX_BYTES = 32768
HEALTHNESS_MAX_PENDING = 168
HEALTHNESS_MAX_AGE = 7 * 86400
HEALTHNESS_RETRY_INTERVAL = 75


def _healthness_url():
    parts = urlsplit(API_URL)

    if (
        parts.scheme != "https"
        or not parts.netloc
    ):
        raise ValueError("https_api_required")

    return (
        f"{parts.scheme}://{parts.netloc}"
        "/api/v1/log_upload.php"
    )



def _healthness_pending_files():
    return sorted(
        path
        for path in HEALTHNESS_PENDING.glob("*.json")
        if path.is_file() and not path.is_symlink()
    )


def _prune_healthness(now=None):
    """
    Entfernt ausschliesslich eindeutig zu alte,
    eigene Healthness-Berichte.
    """
    if now is None:
        now = time.time()

    camera = str(
        getattr(config, "KAMERA_ID", "")
    )

    if not re.fullmatch(r"ASK\d{3}", camera):
        raise ValueError("invalid_camera_id")

    pattern = (
        re.escape(camera)
        + r"_(\d{8}T\d{6})\.json"
    )

    pending = []

    for path in _healthness_pending_files():
        match = re.fullmatch(
            pattern, path.name
        )

        if not match:
            continue

        try:
            checked = datetime.datetime.strptime(
                match.group(1),
                "%Y%m%dT%H%M%S"
            ).replace(
                tzinfo=datetime.timezone.utc
            ).timestamp()

        except ValueError:
            continue

        if (
            now - checked
            >= HEALTHNESS_MAX_AGE - 120
        ):
            path.unlink()

            print(
                "Healthness: Abgelaufener Bericht entfernt:",
                path.name
            )

        else:
            pending.append(path)

    return pending


def _healthness_retry_allowed():
    path = (
        HEALTHNESS_PENDING / ".last_attempt"
    )

    try:
        last = float(path.read_text().strip())
    except (OSError, ValueError):
        return True

    elapsed = time.time() - last

    # Uhrzeitkorrekturen sollen die Queue
    # nicht dauerhaft blockieren.
    return (
        elapsed < 0
        or elapsed >= HEALTHNESS_RETRY_INTERVAL
    )


def _mark_healthness_attempt():
    path = (
        HEALTHNESS_PENDING / ".last_attempt"
    )

    fd, tmp = tempfile.mkstemp(
        prefix=".attempt-",
        dir=str(HEALTHNESS_PENDING)
    )

    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(str(time.time()))
            stream.flush()

        os.replace(tmp, path)

    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _queue_healthness(report):
    camera = str(
        getattr(config, "KAMERA_ID", "")
    )

    if not re.fullmatch(r"ASK\d{3}", camera):
        raise ValueError("invalid_camera_id")

    if report.get("camera") != camera:
        raise ValueError("camera_id_mismatch")

    checked = datetime.datetime.fromisoformat(
        report["checked_at"].replace(
            "Z", "+00:00"
        )
    )

    if checked.tzinfo is None:
        raise ValueError("missing_timezone")

    checked = checked.astimezone(
        datetime.timezone.utc
    )

    filename = (
        camera + "_"
        + checked.strftime("%Y%m%dT%H%M%S")
        + ".json"
    )

    content = json.dumps(
        report,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False
    ).encode("utf-8")

    if not 0 < len(content) <= HEALTHNESS_MAX_BYTES:
        raise ValueError("invalid_report_size")

    target = HEALTHNESS_PENDING / filename

    if target.exists():
        if target.read_bytes() != content:
            raise ValueError("report_filename_conflict")
        return target

    pending = _prune_healthness()

    if len(pending) >= HEALTHNESS_MAX_PENDING:
        # Der aktuelle Gesundheitszustand hat Vorrang.
        # Bei vollem Rueckstau den aeltesten Bericht
        # kontrolliert entfernen.
        oldest = pending[0]
        oldest.unlink()

        print(
            "Healthness: Queue voll, alter Bericht entfernt:",
            oldest.name
        )

    fd, tmp = tempfile.mkstemp(
        prefix=".healthness-",
        dir=str(HEALTHNESS_PENDING)
    )

    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())

        os.replace(tmp, target)

    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

    return target


def _send_healthness(path):
    camera = str(
        getattr(config, "KAMERA_ID", "")
    )

    if not API_KEY:
        print("Healthness: API-Key fehlt")
        return False

    if (
        not path.is_file()
        or path.is_symlink()
        or not re.fullmatch(
            re.escape(camera)
            + r"_\d{8}T\d{6}\.json",
            path.name
        )
    ):
        print("Healthness: ungueltige Datei")
        return False

    size = path.stat().st_size

    if not 0 < size <= HEALTHNESS_MAX_BYTES:
        print("Healthness: ungueltige Dateigroesse")
        return False

    checksum = hashlib.sha256(
        path.read_bytes()
    ).hexdigest()

    response = _post_report(
        _healthness_url(),
        path,
        "healthness"
    )

    print(
        "Healthness HTTP:",
        response.status_code
    )

    if not _confirmed(
        response, camera,
        path.name, size,
        checksum, "healthness"
    ):
        try:
            result = response.json()
            code = result.get(
                "error", "unconfirmed"
            )

            if (
                not isinstance(code, str)
                or not re.fullmatch(
                    r"[a-zA-Z0-9_]{1,100}", code
                )
            ):
                code = "unconfirmed"

        except (ValueError, AttributeError):
            code = "invalid_response"

        print("Healthness Fehler:", code)
        print("Bericht bleibt lokal gespeichert")
        return False

    if hashlib.sha256(
        path.read_bytes()
    ).hexdigest() != checksum:
        print("Healthness: Datei wurde veraendert")
        return False

    print("OK: Kamera-ID bestaetigt")
    print("OK: Dateiname bestaetigt")
    print("OK: Dateigroesse bestaetigt")
    print("OK: SHA256 bestaetigt")
    print("Datei:", path.name)
    print("Bytes:", size)
    print("SHA256:", checksum)

    path.unlink()

    print("OK: Bestaetigten Bericht lokal entfernt")
    return True


def upload_healthness(report=None):
    """
    report: neuer Gesundheitsbericht.
    None: aeltesten ausstehenden Bericht erneut senden.

    Pro Aufruf maximal eine HTTPS-Uebertragung.
    Nightly-Queue bleibt unabhaengig.
    """
    try:
        HEALTHNESS_PENDING.mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700
        )

        lock = HEALTHNESS_PENDING / ".upload.lock"

        with lock.open("a+b") as guard:
            try:
                fcntl.flock(
                    guard,
                    fcntl.LOCK_EX | fcntl.LOCK_NB
                )
            except BlockingIOError:
                print(
                    "Healthness: Upload bereits aktiv"
                )
                return False

            pending = _prune_healthness()

            if report is not None:
                path = _queue_healthness(report)

                print(
                    "OK: Gesundheitsbericht gespeichert"
                )

            else:
                if not pending:
                    return True

                path = pending[0]

            if not _healthness_retry_allowed():
                print(
                    "Healthness: Retry-Abstand noch nicht erreicht"
                )
                return False

            _mark_healthness_attempt()

            return _send_healthness(path)

    except Exception as exc:
        # Keine Secrets oder vollstaendigen
        # HTTP-Antworten ausgeben.
        print(
            "Healthness Upload fehlgeschlagen:",
            type(exc).__name__
        )
        return False



def retry_pending_healthness():
    """
    Aufruf aus dem bestehenden raspi_status-Cronjob.

    Kein HTTP-Request bei leerer Warteschlange.
    Keine automatische Uebertragung bei deaktiviertem
    Healthness.
    """
    if not getattr(
        config, "HEALTHNESS_ENABLED", False
    ):
        return True

    if not HEALTHNESS_PENDING.is_dir():
        return True

    if not _healthness_pending_files():
        return True

    if not _healthness_retry_allowed():
        return True

    return upload_healthness()
