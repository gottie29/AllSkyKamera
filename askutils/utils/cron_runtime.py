"""Shared AllSkyKamera cron command generation."""

import os
import re
import shlex
import stat

from pathlib import Path

VERSION = "0.5.3c"

DEFAULT_RUNNER = (
    Path.home()
    / ".local/lib/allskykamera-updater/job_runner.py"
)

MODULE_PATTERN = re.compile(
    r"scripts\.[A-Za-z_][A-Za-z0-9_]*"
)

BLOCK_PATTERN = re.compile(
    r"# (BEGIN|END) ALLSKY "
    r"([A-Z0-9_ -]+) AUTOCRON"
)


def runner_available(runner=DEFAULT_RUNNER):

    runner = Path(runner)

    if not os.path.lexists(runner):
        return False

    info = runner.lstat()

    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) & 0o022
        or runner.resolve() != runner.absolute()
    ):

        raise RuntimeError(
            "Unsafe AllSkyKamera job runner"
        )

    return True


def module_command(
    project_root,
    module,
    args=(),
    runner=DEFAULT_RUNNER
):

    if not MODULE_PATTERN.fullmatch(module):

        raise ValueError(
            "Invalid AllSkyKamera module"
        )

    root = Path(project_root).absolute()

    runner = Path(runner).absolute()

    tokens = ["/usr/bin/python3"]

    if runner_available(runner):

        tokens.extend([
            "-I", "-B", str(runner)
        ])

    tokens.extend([
        "-m", module, *args
    ])

    for token in [str(root), *tokens]:

        if any(
            character in token
            for character in ("\n", "\r", "\x00", "%")
        ):

            raise ValueError(
                "Unsupported cron command argument"
            )

    return (
        "cd "
        + shlex.quote(str(root))
        + " && "
        + " ".join(
            shlex.quote(token)
            for token in tokens
        )
    )


def parse_library_command(command, project_root):

    try:

        tokens = shlex.split(command)

    except ValueError:
        return None

    if len(tokens) < 6:
        return None

    if tokens[0] != "cd":
        return None

    if tokens[1] != str(project_root):
        return None

    if tokens[2] != "&&":
        return None

    if tokens[3] not in (
        "python3", "/usr/bin/python3"
    ):
        return None

    tail = tokens[4:]

    if tail[:1] == ["-m"]:

        pass

    elif (
        len(tail) >= 5
        and tail[:2] == ["-I", "-B"]
        and tail[2] == str(DEFAULT_RUNNER)
        and tail[3] == "-m"
    ):

        tail = tail[3:]

    else:

        return None

    if len(tail) < 2:
        return None

    if not MODULE_PATTERN.fullmatch(tail[1]):
        return None

    args = tail[2:]

    if any(
        any(char in arg for char in ";&|<>`$%\\")
        for arg in args
    ):

        return None

    return tail[1], tuple(args)


def cron_identity(line, project_root):

    body = line.strip()

    if body.startswith("#"):

        body = body[1:].lstrip()

    fields = body.split(None, 5)

    if len(fields) != 6:

        return None

    if not all(
        re.fullmatch(r"[0-9*,/\-]+", value)
        for value in fields[:5]
    ):

        return None

    return parse_library_command(
        fields[5],
        project_root
    )


def normalize_command(
    command,
    project_root,
    runner=DEFAULT_RUNNER
):

    identity = parse_library_command(
        command, project_root
    )

    if identity is None:

        raise RuntimeError(
            "Unsupported managed cron command"
        )

    module, args = identity

    return module_command(
        project_root,
        module,
        args,
        runner
    )


def reconcile_legacy_jobs(
    raw,
    jobs,
    project_root,
    runner=DEFAULT_RUNNER
):

    desired = {}

    for job in jobs:

        schedule = job.get(
            "schedule", ""
        ).strip()

        command = job.get(
            "command", ""
        ).strip()

        comment = str(
            job.get("comment", "Job")
        )

        fields = schedule.split()

        if (
            len(fields) != 5
            or not all(
                re.fullmatch(
                    r"[0-9*,/\-]+", value
                )
                for value in fields
            )
            or "\n" in comment
            or "\r" in comment
        ):

            raise RuntimeError(
                "Invalid managed cron definition"
            )

        identity = parse_library_command(
            command, project_root
        )

        if identity is None:

            raise RuntimeError(
                "Unsupported managed cron command"
            )

        if identity in desired:

            raise RuntimeError(
                "Duplicate managed cron definition"
            )

        desired[identity] = (
            comment,
            schedule,
            normalize_command(
                command,
                project_root,
                runner
            )
        )

    protected_modules = set()

    lines = raw.splitlines(
        keepends=True
    )

    block = None
    block_names = set()
    protected_lines = set()

    for index, line in enumerate(lines):

        marker = BLOCK_PATTERN.fullmatch(
            line.strip()
        )

        if marker:

            direction, name = marker.groups()

            if direction == "BEGIN":

                if (
                    block is not None
                    or name in block_names
                ):

                    raise RuntimeError(
                        "Invalid managed cron block"
                    )

                block = name
                block_names.add(name)

            else:

                if block != name:

                    raise RuntimeError(
                        "Unexpected cron block end"
                    )

                block = None

            protected_lines.add(index)
            continue

        if block is not None:

            protected_lines.add(index)

            identity = cron_identity(
                line, project_root
            )

            if identity:

                protected_modules.add(
                    identity[0]
                )

    if block is not None:

        raise RuntimeError(
            "Unclosed managed cron block"
        )

    # SetupUI blocks are authoritative, also
    # for sensors or features not present because
    # they were deliberately disabled.

    if "BASE" in block_names:

        protected_modules.update({
            "scripts.raspi_status",
            "scripts.run_image_upload_tj_api",
            "scripts.run_image_upload_indi_api",
            "scripts.upload_config_json",
            "scripts.run_nightly_upload_tj_api",
            "scripts.run_nightly_upload_indi_api",
            "scripts.run_tj_settings_upload",
            "scripts.run_indi_settings_upload"
        })

    if "SENSOR" in block_names:

        protected_modules.update(
            "scripts." + sensor + "_logger"
            for sensor in (
                "bme280", "ds18b20",
                "tsl2591", "mlx90614",
                "dht11", "dht22",
                "htu21", "sht3x"
            )
        )

    if "OPTIONS" in block_names:

        protected_modules.update({
            "scripts.kpindex_logger",
            "scripts.run_meteor_detection_api"
        })

    if "HEALTHNESS" in block_names:

        protected_modules.add(
            "scripts.healthness"
        )

    # Preserve manually configured and disabled
    # jobs rather than adding duplicate entries.

    existing_modules = set()

    for index, line in enumerate(lines):

        if index in protected_lines:
            continue

        identity = cron_identity(
            line, project_root
        )

        if identity:

            existing_modules.add(
                identity[0]
            )

    additions = []

    for identity, entry in desired.items():

        module = identity[0]

        if (
            module in protected_modules
            or module in existing_modules
        ):

            continue

        comment, schedule, command = entry

        additions.extend([
            "# AUTOCRON: " + comment + "\n",
            schedule + " " + command + "\n"
        ])

    # Existing lines remain byte-for-byte unchanged.
    # This operation only supplements missing jobs.

    if not additions:

        return raw

    separator = (
        ""
        if not raw or raw.endswith("\n")
        else "\n"
    )

    return (
        raw
        + separator
        + "\n"
        + "".join(additions)
    )
