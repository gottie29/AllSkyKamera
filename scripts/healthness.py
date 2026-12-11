#!/usr/bin/env python3
"""
AllSkyKamera Healthness v0.1.0

Konfigurationsbasierter lokaler Gesundheitscheck.
Keine direkten Sensorzugriffe.
Keine Datenuebertragung.
Keine automatischen Reparaturen.
"""

import argparse
import ast
import datetime
import json
import math
import os
import re
import subprocess
import time
from collections import Counter
from pathlib import Path

import psutil

VERSION = "0.4.1"
ROOT = Path(__file__).resolve().parent.parent
NOW = time.time()
CHECKS = []
CFG = {}

SENSOR_TYPES = {
    "BME280", "DS18B20", "TSL2591",
    "MLX90614", "DHT11", "DHT22",
    "HTU21", "SHT3X"
}


def check(group, component, status, code, **details):
    CHECKS.append({
        "group": group,
        "component": component,
        "status": status,
        "code": code,
        "details": details
    })


def command(*args):
    try:
        p = subprocess.run(
            args, capture_output=True,
            text=True, timeout=5
        )
        if p.returncode == 0:
            return p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def read_config():
    """
    Liest statisch definierte Konfigurationswerte.
    Fuehrt config.py nicht aus, damit keine
    unbeabsichtigten API-Aufrufe stattfinden.
    """
    tree = ast.parse(
        (ROOT / "askutils/config.py").read_text(
            encoding="utf-8"
        )
    )

    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue

        for target in node.targets:
            if not isinstance(target, ast.Name):
                continue

            name = target.id

            allowed = (
                name in {
                    "KAMERA_ID", "CAMERAID", "INDI",
                    "ALLSKY_PATH", "IMAGE_PATH",
                    "IMAGE_BASE_PATH", "CRONTABS",
                    "IMAGE_UPLOAD_SCRIPT",
                    "NIGHTLY_UPLOAD_SCRIPT"
                }
                or name.endswith((
                    "_ENABLED", "_ENABLE",
                    "_LOG_INTERVAL_MIN",
                    "_SENSORS"
                ))
                or any(
                    name == sensor + "_NAME"
                    for sensor in SENSOR_TYPES
                )
            )

            if not allowed:
                continue

            try:
                CFG[name] = ast.literal_eval(node.value)
            except (ValueError, TypeError):
                if isinstance(node.value, ast.Name):
                    CFG[name] = CFG.get(node.value.id)
                else:
                    CFG[name] = None


def normalize_config():
    indi = CFG.get("INDI")

    if type(indi) is int and indi in (0, 1):
        CFG["INDI"] = bool(indi)

    elif isinstance(indi, str):
        value = indi.strip().lower()

        if value in ("0", "false", "tj"):
            CFG["INDI"] = False
        elif value in ("1", "true", "indi"):
            CFG["INDI"] = True

    base = CFG.get("ALLSKY_PATH")

    if isinstance(base, str) and base:
        base = Path(base).expanduser()

        for key in ("IMAGE_BASE_PATH", "IMAGE_PATH"):
            value = CFG.get(key)

            if isinstance(value, str) and value:
                path = Path(value).expanduser()

                if not path.is_absolute():
                    path = base / path

                CFG[key] = str(path)


def severity(value, warning, error):
    if value >= error:
        return "error"
    if value >= warning:
        return "warning"
    return "ok"


def hardware():
    try:
        temp = float(Path(
            "/sys/class/thermal/thermal_zone0/temp"
        ).read_text()) / 1000

        check(
            "hardware", "cpu_temperature",
            severity(temp, 75, 85),
            "cpu_temperature",
            temperature_c=round(temp, 1)
        )
    except (OSError, ValueError):
        check(
            "hardware", "cpu_temperature",
            "unknown", "temperature_unavailable"
        )

    cpu = psutil.cpu_percent(interval=10)
    cores = psutil.cpu_count() or 1
    loads = psutil.getloadavg()

    check(
        "hardware", "cpu_load_average",
        "warning" if loads[2] > cores else "ok",
        "system_load_average",
        cores=cores,
        load_1min=round(loads[0], 2),
        load_5min=round(loads[1], 2),
        load_15min=round(loads[2], 2)
    )

    # Nur informativ, da kurze Momentaufnahme.
    check(
        "hardware", "cpu_load",
        "info", "cpu_snapshot",
        percent=cpu
    )

    mem = psutil.virtual_memory()

    check(
        "hardware", "memory",
        severity(mem.percent, 85, 95),
        "memory_usage",
        percent=mem.percent,
        available_mb=round(mem.available / 1048576)
    )

    raw = command("vcgencmd", "get_throttled")

    if raw:
        try:
            flags = int(raw.split("=")[-1], 16)

            if flags & 0x5:
                state = "error"
            elif flags:
                state = "warning"
            else:
                state = "ok"

            check(
                "hardware", "power",
                state, "firmware_throttling",
                flags=hex(flags),
                undervoltage_now=bool(flags & 1),
                throttled_now=bool(flags & 4),
                undervoltage_since_boot=bool(
                    flags & (1 << 16)
                )
            )
        except ValueError:
            check(
                "hardware", "power",
                "unknown", "invalid_firmware_response"
            )
    else:
        check(
            "hardware", "power",
            "unknown", "firmware_unavailable"
        )


def storage():
    paths = [("root", Path("/"))]

    image_path = (
        CFG.get("IMAGE_BASE_PATH")
        or CFG.get("IMAGE_PATH")
    )

    if isinstance(image_path, str) and image_path:
        path = Path(image_path).expanduser()

        if path.is_absolute():
            paths.append(("camera_images", path))

    for name, path in paths:
        try:
            disk = psutil.disk_usage(str(path))
            fs = os.statvfs(str(path))

            inode_pct = (
                100 * (fs.f_files - fs.f_ffree)
                / fs.f_files
                if fs.f_files else None
            )

            status = severity(disk.percent, 80, 95)

            if inode_pct is not None:
                if inode_pct >= 95:
                    status = "error"
                elif inode_pct >= 80 and status == "ok":
                    status = "warning"

            check(
                "storage", name, status,
                "filesystem_usage",
                used_percent=disk.percent,
                free_gib=round(
                    disk.free / 1073741824, 2
                ),
                inode_percent=(
                    round(inode_pct, 1)
                    if inode_pct is not None else None
                )
            )

        except OSError:
            check(
                "storage", name, "unknown",
                "filesystem_unavailable"
            )


def system():
    sync = command(
        "timedatectl", "show",
        "-p", "NTPSynchronized", "--value"
    )

    check(
        "system", "time_sync",
        {"yes": "ok", "no": "warning"}.get(
            sync, "unknown"
        ),
        "ntp_status",
        synchronized=(sync == "yes") if sync else None
    )

    check(
        "system", "uptime",
        "info", "system_uptime",
        days=round(
            (NOW - psutil.boot_time()) / 86400, 2
        )
    )


def services():
    indi = CFG.get("INDI")

    if indi is True:
        check(
            "system", "camera_backend",
            "info", "indi_allsky"
        )
    elif indi is False:
        check(
            "system", "camera_backend",
            "info", "thomas_jacquin"
        )

    names = {
        "cron.service": True,
        "allsky-setupui.service": False
    }

    if indi is False:
        names["allsky.service"] = True
        names["allskyperiodic.service"] = True
    elif indi is True:
        indi_names = [
            "indi-allsky.service",
            "indi-allsky-capture.service",
            "indi-allsky-web.service",
            "indiserver.service"
        ]

        detected = []

        for service_name in indi_names:
            load = command(
                "systemctl", "--user", "show",
                service_name,
                "-p", "LoadState", "--value"
            )

            scope = "user"

            if load != "loaded":
                load = command(
                    "systemctl", "show",
                    service_name,
                    "-p", "LoadState", "--value"
                )

                scope = "system"

            if load != "loaded":
                continue

            detected.append(service_name)

            args = ["systemctl"]

            if scope == "user":
                args.append("--user")

            args.extend([
                "show", service_name,
                "-p", "ActiveState",
                "-p", "SubState",
                "-p", "NRestarts"
            ])

            raw = command(*args)

            values = {}

            for line in (raw or "").splitlines():
                if "=" in line:
                    key, value = line.split("=", 1)
                    values[key] = value

            state = values.get("ActiveState")

            if state == "active":
                status = "ok"
            elif state is None:
                status = "unknown"
            else:
                status = "warning"

            check(
                "services", service_name,
                status, "indi_service_state",
                scope=scope,
                active_state=state,
                restarts=values.get("NRestarts")
            )

        if not detected:
            check(
                "services", "indi",
                "unknown",
                "indi_services_not_detected"
            )
    else:
        check(
            "services", "camera_backend",
            "unknown", "camera_backend_unresolved"
        )

    for name, required in names.items():
        raw = command(
            "systemctl", "show", name,
            "-p", "LoadState",
            "-p", "ActiveState",
            "-p", "NRestarts"
        )

        values = {}

        for line in (raw or "").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key] = value

        state = values.get("ActiveState")

        if state == "active":
            status = "ok"
        elif not raw:
            status = "unknown"
        elif not required:
            status = "warning"
        else:
            status = "error"

        check(
            "services", name, status,
            "service_state",
            active_state=state,
            restarts=values.get("NRestarts")
        )


def cron_inventory():
    raw = command("crontab", "-l")

    if raw is None:
        check(
            "cron", "crontab", "unknown",
            "crontab_unavailable"
        )
        return None

    jobs = Counter()

    for line in raw.splitlines():
        if line.strip().startswith("#"):
            continue

        match = re.search(
            r"(?:^|\s)-m\s+scripts\.(\w+)",
            line
        )

        if match:
            jobs[match.group(1)] += 1

    duplicates = sorted(
        name for name, count in jobs.items()
        if count > 1
    )

    check(
        "cron", "duplicates",
        "warning" if duplicates else "ok",
        "duplicate_jobs",
        duplicates=duplicates
    )

    return jobs


def required_crons(jobs):
    if jobs is None:
        return

    entries = CFG.get("CRONTABS")

    if not isinstance(entries, list):
        check(
            "cron", "configured_jobs", "unknown",
            "configured_jobs_unresolved"
        )
        return

    entries = list(entries)

    for key in (
        "IMAGE_UPLOAD_SCRIPT",
        "NIGHTLY_UPLOAD_SCRIPT"
    ):
        value = CFG.get(key)

        if isinstance(value, str):
            if not any(
                isinstance(entry, dict)
                and value in str(
                    entry.get("command", "")
                )
                for entry in entries
            ):
                entries.append({"command": value})

    for entry in entries:
        if not isinstance(entry, dict):
            continue

        if entry.get("enabled") is False:
            continue

        match = re.search(
            r"scripts\.(\w+)",
            str(entry.get("command", ""))
        )

        if not match:
            continue

        name = match.group(1)

        check(
            "cron", name,
            "ok" if jobs.get(name) else "error",
            "configured_job_present"
            if jobs.get(name) else
            "configured_job_missing"
        )



def indi_image_candidates(config_values):
    """
    Bildsuche entsprechend der bestehenden
    INDI-Uploadlogik, ohne Uploadmodule zu laden.
    """

    base = config_values.get("ALLSKY_PATH")

    if not isinstance(base, str) or not base:
        return []

    base = Path(base).expanduser()
    folders = []

    for key in ("IMAGE_BASE_PATH", "IMAGE_PATH"):
        value = config_values.get(key)

        if isinstance(value, str) and value:
            folder = Path(value).expanduser()

            if not folder.is_absolute():
                folder = base / folder

            folders.append(folder)

    folders.extend([
        base,
        base / "images"
    ])

    candidates = []

    for folder in folders:
        for name in (
            "latest.jpg",
            "latest.png",
            "image.jpg",
            "image.png"
        ):
            candidate = folder / name

            if candidate not in candidates:
                candidates.append(candidate)

    return candidates


def newest_existing_image(candidates):
    files = []

    for path in candidates:
        try:
            if (
                path.is_file()
                and path.stat().st_size > 0
            ):
                files.append((
                    path.stat().st_mtime,
                    path
                ))
        except OSError:
            continue

    if not files:
        return None

    return max(
        files,
        key=lambda item: item[0]
    )[1]


def indi_capture():
    candidates = indi_image_candidates(CFG)

    image = newest_existing_image(
        candidates
    )

    if image is None:
        check(
            "camera", "live_image",
            "unknown", "indi_live_image_missing"
        )
        return

    try:
        seconds = round(
            time.time() - image.stat().st_mtime
        )

        check(
            "camera", "live_image",
            "warning" if seconds < -60 else "info",
            "capture_file_age",
            age_seconds=seconds,
            backend="indi",
            filename=image.name
        )

    except OSError:
        check(
            "camera", "live_image",
            "unknown", "image_stat_failed"
        )


def camera():
    allsky_path = CFG.get("ALLSKY_PATH")

    if not isinstance(allsky_path, str):
        check(
            "camera", "capture",
            "unknown", "allsky_path_unresolved"
        )
        return

    if CFG.get("INDI") is True:
        indi_capture()
        return

    if CFG.get("INDI") is not False:
        check(
            "camera", "capture",
            "unknown", "camera_backend_unresolved"
        )
        return

    folder = Path(allsky_path).expanduser()

    live_dir = CFG.get("IMAGE_PATH")

    if isinstance(live_dir, str) and live_dir:
        live_dir = Path(live_dir)
    else:
        live_dir = folder / "tmp"

    for name, filename in [
        ("live_image", "image.jpg"),
        ("metadata", "metadata.txt")
    ]:
        path = live_dir / filename

        try:
            seconds = round(
                time.time() - path.stat().st_mtime
            )

            # Noch keine feste Altersgrenze, da
            # Tag-/Nachtaufnahme unterschiedlich sein kann.
            check(
                "camera", name, "info",
                "capture_file_age",
                age_seconds=seconds
            )

        except OSError:
            check(
                "camera", name, "unknown",
                "capture_file_missing"
            )


def valid_range(data, key, low, high):
    try:
        value = float(data[key])
        return math.isfinite(value) and low <= value <= high
    except (KeyError, TypeError, ValueError):
        return False


def plausible(sensor, data):
    if sensor == "BME280":
        rows = data.get("sensors", [])

        return bool(rows) and all(
            isinstance(row, dict)
            and valid_range(row, "temp_c", -40, 85)
            and valid_range(row, "rh", 0, 100)
            and valid_range(
                row, "pressure_hpa", 300, 1100
            )
            for row in rows
        )

    if sensor == "DS18B20":
        return valid_range(data, "temp_c", -35, 75)

    # Fuer weitere Sensorformate wird in v0.2
    # eine spezifische Plausibilitaetspruefung ergaenzt.
    return None



def sensor_state_health(sensor, interval, name, present):
    path = (
        ROOT / "tmp" / "healthness"
        / (sensor.lower() + ".json")
    )

    try:
        state = json.loads(path.read_text())

        if state.get("sensor") != sensor.lower():
            raise ValueError("sensor_mismatch")

        ts = datetime.datetime.fromisoformat(
            state["last_attempt"].replace(
                "Z", "+00:00"
            )
        )

        if ts.tzinfo is None:
            raise ValueError("missing_timezone")

        seconds = round(
            time.time() - ts.timestamp()
        )

        status = state.get("status")
        code = state.get("code")

        if status not in (
            "ok", "warning", "error"
        ):
            raise ValueError("invalid_status")

        if seconds < -60:
            status = "warning"
            code = "measurement_from_future"

        elif interval is None:
            status = "unknown"
            code = "sensor_interval_unresolved"

        elif seconds > 600 * interval:
            status = "error"
            code = "sensor_state_expired"

        elif seconds > 180 * interval:
            status = "warning"
            code = "sensor_state_stale"

        elif present is None and status == "ok":
            status = "unknown"
            code = "cron_not_verified"

        check(
            "sensors", sensor,
            status, code,
            name=name,
            age_seconds=seconds,
            interval_min=interval,
            last_success=state.get(
                "last_success"
            ),
            source=path.name
        )

    except FileNotFoundError:
        check(
            "sensors", sensor,
            "unknown",
            "waiting_for_first_health_state",
            name=name,
            interval_min=interval
        )

    except (
        OSError, ValueError, TypeError,
        KeyError, AttributeError
    ):
        check(
            "sensors", sensor,
            "unknown", "invalid_health_state"
        )


def sensor_health(sensor, jobs):
    enabled = CFG.get(sensor + "_ENABLED")
    sensor_list = CFG.get(sensor + "_SENSORS")

    if isinstance(sensor_list, list):
        enabled = any(
            isinstance(entry, dict)
            and entry.get("enabled") is True
            for entry in sensor_list
        )

    job = sensor.lower() + "_logger"
    present = (
        jobs.get(job, 0) > 0
        if jobs is not None else None
    )

    if enabled is False:
        check(
            "sensors", sensor,
            "warning" if present else "disabled",
            "disabled_but_scheduled"
            if present else "sensor_disabled"
        )
        return

    if enabled is not True:
        check(
            "sensors", sensor, "unknown",
            "sensor_configuration_unresolved"
        )
        return

    if present is False:
        check(
            "sensors", sensor, "error",
            "sensor_cron_missing"
        )
        return

    interval = CFG.get(
        sensor + "_LOG_INTERVAL_MIN"
    )

    if (
        isinstance(interval, bool)
        or not isinstance(interval, (int, float))
        or not math.isfinite(interval)
        or interval <= 0
    ):
        interval = None

    name = CFG.get(sensor + "_NAME")
    if not isinstance(name, str):
        name = sensor

    if sensor in {"TSL2591", "MLX90614"}:
        sensor_state_health(
            sensor, interval, name, present
        )
        return

    env = ROOT / "tmp" / "env"
    paths = [env / (sensor.lower() + ".json")]

    if sensor == "DHT22":
        paths = sorted(env.glob("dht22_*.json"))

    paths = [path for path in paths if path.is_file()]

    if not paths:
        check(
            "sensors", sensor, "unknown",
            "local_measurement_missing",
            interval_min=interval,
            name=name
        )
        return

    for path in paths:
        try:
            data = json.loads(path.read_text())

            if not isinstance(data, dict):
                raise ValueError()

            ts = datetime.datetime.fromisoformat(
                data["ts"].replace("Z", "+00:00")
            )

            if ts.tzinfo is None:
                raise ValueError()

            seconds = round(
                time.time() - ts.timestamp()
            )

            valid = plausible(sensor, data)

            if seconds < -60:
                status = "warning"
                code = "measurement_from_future"

            elif interval and seconds > 600 * interval:
                status = "error"
                code = "measurement_expired"

            elif interval and seconds > 180 * interval:
                status = "warning"
                code = "measurement_stale"

            elif valid is False:
                status = "warning"
                code = "measurement_implausible"

            elif valid is None or interval is None:
                status = "unknown"
                code = "measurement_partially_verified"

            elif present is None:
                status = "unknown"
                code = "cron_not_verified"

            else:
                status = "ok"
                code = "measurement_healthy"

            check(
                "sensors", sensor, status, code,
                name=name,
                age_seconds=seconds,
                interval_min=interval,
                source=path.name
            )

        except (
            OSError, ValueError, TypeError,
            KeyError, AttributeError
        ):
            check(
                "sensors", sensor, "unknown",
                "local_measurement_invalid"
            )


def sensors(jobs):
    discovered = {
        key[:-len("_LOG_INTERVAL_MIN")]
        for key in CFG
        if key.endswith("_LOG_INTERVAL_MIN")
    }

    discovered.discard("KPINDEX")
    discovered.discard("HEALTHNESS")

    for sensor in sorted(SENSOR_TYPES | discovered):
        sensor_health(sensor, jobs)


def optional_functions(jobs):
    mapping = {
        "METEOR_ENABLE": "run_meteor_detection_api",
        "KPINDEX_ENABLED": "kpindex_logger"
    }

    for key, job in mapping.items():
        enabled = CFG.get(key)

        if jobs is None or enabled not in (True, False):
            status = "unknown"
            code = "configuration_unresolved"

        elif enabled and not jobs.get(job):
            status = "warning"
            code = "enabled_but_not_scheduled"

        elif not enabled and jobs.get(job):
            status = "warning"
            code = "disabled_but_scheduled"

        elif enabled:
            status = "ok"
            code = "configuration_matches_schedule"

        else:
            status = "disabled"
            code = "feature_disabled"

        check(
            "features", key, status, code
        )

    if "ANALEMMA_ENABLED" in CFG:
        check(
            "features", "ANALEMMA",
            "info", "configured_feature",
            enabled=CFG["ANALEMMA_ENABLED"]
        )


def main():
    parser = argparse.ArgumentParser()

    mode = parser.add_mutually_exclusive_group()

    mode.add_argument(
        "--json", action="store_true"
    )

    mode.add_argument(
        "--upload", action="store_true"
    )

    mode.add_argument(
        "--retry", action="store_true"
    )

    args = parser.parse_args()

    if args.retry:
        from askutils.uploader.log_upload_api import (
            upload_healthness
        )

        raise SystemExit(
            0 if upload_healthness() else 1
        )

    read_config()
    normalize_config()

    if args.upload and (
        CFG.get("HEALTHNESS_ENABLED") is not True
    ):
        print(
            "Healthness ist nicht aktiviert."
        )
        return

    hardware()
    storage()
    system()
    services()
    camera()

    jobs = cron_inventory()
    required_crons(jobs)
    sensors(jobs)
    optional_functions(jobs)

    summary = dict(Counter(
        item["status"] for item in CHECKS
    ))

    overall = next(
        (
            state for state in
            ("error", "warning", "unknown")
            if summary.get(state)
        ),
        "ok"
    )

    camera_id = CFG.get(
        "KAMERA_ID"
    ) or CFG.get("CAMERAID")

    if not isinstance(camera_id, str):
        camera_id = None

    report = {
        "schema_version": 1,
        "healthness_version": VERSION,
        "camera": camera_id,
        "library_version": (
            ROOT / "version"
        ).read_text().strip(),
        "checked_at": datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat(),
        "overall": overall,
        "summary": summary,
        "checks": CHECKS
    }

    if args.upload:
        from askutils.uploader.log_upload_api import (
            upload_healthness
        )

        print("Healthness v" + VERSION)
        print("Kamera:", camera_id)
        print("Gesamtstatus:", overall.upper())
        print("Pruefungen:", len(CHECKS))

        raise SystemExit(
            0 if upload_healthness(report) else 1
        )

    if args.json:
        print(json.dumps(
            report, indent=2,
            ensure_ascii=False,
            allow_nan=False
        ))
        return

    print("=" * 70)
    print("ALLSKYKAMERA HEALTHNESS v" + VERSION)
    print("Kamera:", camera_id or "Unbekannt")
    print("Bibliothek:", report["library_version"])
    print("Zeit:", report["checked_at"])
    print("=" * 70)

    last_group = None

    for item in CHECKS:
        if item["group"] != last_group:
            last_group = item["group"]
            print("\n--- " + last_group.upper() + " ---")

        print(
            f"[{item['status'].upper():10}] "
            f"{item['component']}: {item['code']}"
        )

        if item["details"]:
            print("  " + json.dumps(
                item["details"],
                ensure_ascii=False
            ))

    print("\n=== ZUSAMMENFASSUNG ===")

    for key, value in sorted(summary.items()):
        print(f"{key:12}: {value}")

    print("\nGesamtstatus:", overall.upper())
    print("Keine Daten uebertragen.")


if __name__ == "__main__":
    main()
