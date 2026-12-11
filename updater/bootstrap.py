"""Install the independent updater from a library checkout."""

import argparse
import os
import re
import shutil
import subprocess
import tempfile

from pathlib import Path

from updater.cron_guard import prepare_crontab
from updater.coordination import private_directory
from updater.system_adapter import nightly_schedules

SOURCE = Path(__file__).resolve().parents[1]
ROOT = Path.home() / "AllSkyKamera"

EXTERNAL = (
    Path.home()
    / ".local/lib/allskykamera-updater"
)

STATE = (
    Path.home()
    / ".local/state/allskykamera/updater"
)

RUNTIME = EXTERNAL / "runtime"
RUNNER = EXTERNAL / "job_runner.py"

BEGIN = "# BEGIN ALLSKY UPDATER AUTOCRON"
END = "# END ALLSKY UPDATER AUTOCRON"


def read_cron():

    return subprocess.check_output(
        ["/usr/bin/crontab", "-l"]
    )


def prepare(raw):

    if raw.count(BEGIN) != raw.count(END):
        raise RuntimeError("Invalid updater cron block")

    if raw.count(BEGIN) > 1:
        raise RuntimeError("Duplicate updater cron block")

    if BEGIN in raw:

        start = raw.index(BEGIN)
        stop = raw.index(END, start) + len(END)

        raw = raw[:start] + raw[stop:].lstrip("\n")

    updated, plan = prepare_crontab(
        raw, ROOT, RUNNER
    )

    # Do not silently leave recognized library
    # module commands without process protection.

    for line in updated.splitlines():

        line = line.strip()

        if not line or line.startswith("#"):
            continue

        if (
            str(ROOT) in line
            and re.search(r"-m\s+scripts\.", line)
            and str(RUNNER) not in line
        ):
            raise RuntimeError(
                "Uncoordinated library cronjob"
            )

    nightly_schedules(updated, ROOT)

    recover = (
        f"test ! -e {STATE}/maintenance.pending || "
        f"/usr/bin/python3 -I -B "
        f"{RUNTIME}/update_runtime.py --recover "
        f">> {STATE}/recovery.log 2>&1"
    )

    drain = (
        f"cd {ROOT} && /usr/bin/python3 -I -B "
        f"{RUNNER} --drain-nightly "
        f">> {STATE}/nightly-retry.log 2>&1"
    )

    worker = (
        f"/usr/bin/python3 -I -B "
        f"{RUNTIME}/update_worker.py "
        f">> {STATE}/update.log 2>&1"
    )

    block = "\n".join([
        BEGIN,
        "@reboot " + recover,
        "*/5 * * * * " + recover,
        "*/15 * * * * " + drain,
        "* * * * * " + worker,
        END,
        ""
    ])

    return (
        updated.rstrip("\n")
        + "\n\n"
        + block
    )


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--apply",
        action="store_true"
    )

    args = parser.parse_args()

    if not ROOT.is_dir():
        raise RuntimeError("Installation missing")

    original = read_cron()

    updated = prepare(
        original.decode("utf-8")
    )

    if not args.apply:

        print(updated)
        print("OK: Bootstrap plan only")

        return 0

    if os.getuid() == 0:
        raise RuntimeError("Run as camera user")

    private_directory(EXTERNAL)
    private_directory(STATE)

    if (STATE / "maintenance.pending").exists():
        raise RuntimeError("Recovery required")

    if (STATE / "transaction.json").exists():
        raise RuntimeError("Existing transaction")

    if RUNTIME.exists():
        raise RuntimeError("Runtime already installed")

    backup_root = Path.home() / "AllSkyKamera-backups"

    backup_root.mkdir(
        mode=0o700,
        exist_ok=True
    )

    backup = Path(tempfile.mkdtemp(
        prefix="updater-bootstrap-",
        dir=str(backup_root)
    ))

    (backup / "crontab.original").write_bytes(
        original
    )

    for name in (
        "job_runner.py",
        "nightly_queue.py"
    ):

        old = EXTERNAL / name

        if old.exists():
            shutil.copy2(old, backup / name)

    temporary = Path(tempfile.mkdtemp(
        prefix=".runtime-",
        dir=str(EXTERNAL)
    ))

    try:

        shutil.copytree(
            SOURCE / "updater",
            temporary / "updater",
            ignore=shutil.ignore_patterns(
                "__pycache__", "*.pyc"
            )
        )

        migration = temporary / "askutils/utils"

        migration.mkdir(parents=True)

        for name in (
            "migration.py",
            "cron_runtime.py"
        ):

            shutil.copy2(
                SOURCE / "askutils/utils" / name,
                migration / name
            )

        shutil.copy2(
            SOURCE / "updater/runtime_entry.py",
            temporary / "update_runtime.py"
        )

        shutil.copy2(
            SOURCE / "updater/update_worker.py",
            temporary / "update_worker.py"
        )

        subprocess.run(
            [
                "/usr/bin/python3",
                "-I", "-B",
                str(temporary / "update_runtime.py"),
                "--status"
            ],
            check=True
        )

        os.rename(temporary, RUNTIME)

        for name in (
            "nightly_queue.py",
            "job_runner.py"
        ):

            source = SOURCE / "updater" / name
            target = EXTERNAL / name
            staged = EXTERNAL / ("." + name + ".new")

            shutil.copyfile(source, staged)

            staged.chmod(0o700)

            os.replace(staged, target)

        if read_cron() != original:
            raise RuntimeError("Crontab changed")

        subprocess.run(
            ["/usr/bin/crontab", "-"],
            input=updated.encode("utf-8"),
            check=True
        )

        if read_cron() != updated.encode("utf-8"):
            raise RuntimeError("Crontab verification failed")

    finally:

        if temporary.exists():
            shutil.rmtree(temporary)

    # Complete the migration of an existing installation.

    subprocess.run(
        [
            "/usr/bin/python3",
            "-m",
            "scripts.migrate_installation",
            "--apply-cron"
        ],
        cwd=str(ROOT),
        check=True
    )

    service = subprocess.run(
        [
            "/usr/bin/systemctl",
            "is-active",
            "allsky-setupui.service"
        ],
        capture_output=True,
        text=True,
        timeout=15
    )

    if service.stdout.strip() == "active":

        subprocess.run(
            [
                "/usr/bin/sudo", "-n",
                "/usr/bin/systemctl",
                "restart",
                "allsky-setupui.service"
            ],
            check=True,
            timeout=120
        )

        from updater.system_adapter import SystemAdapter

        SystemAdapter().verify_health()

        print("OK: SetupUI restarted and verified")

    print("OK: Healthness migration completed")

    try:

        result = subprocess.run(
            [
                "/usr/bin/python3",
                "-m",
                "scripts.upload_config_json",
                "--no-jitter"
            ],
            cwd=str(ROOT),
            timeout=180
        )

        if result.returncode == 0:
            print("OK: Configuration uploaded")
        else:
            print("WARNING: Configuration upload failed")

    except Exception:

        print("WARNING: Configuration upload failed")



    print("OK: Independent updater installed")
    print("Backup:", backup)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
