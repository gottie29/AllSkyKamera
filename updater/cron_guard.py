"""Preserve schedules while adding library job coordination."""

import re
import shlex

from pathlib import Path


def prepare_crontab(raw, root, runner):

    root = str(Path(root))
    runner = str(Path(runner))

    if not re.fullmatch(
        r"/[A-Za-z0-9_./-]+", runner
    ):
        raise ValueError("Unsupported runner path")

    if not re.fullmatch(
        r"/[A-Za-z0-9_./-]+", root
    ):
        raise ValueError("Unsupported project path")

    prefix = (
        "/usr/bin/python3 -I -B "
        + shlex.quote(runner)
    )

    pattern = re.compile(
        r"^(\s*(?:\S+\s+){5}"
        + r"cd\s+"
        + re.escape(root)
        + r"\s*&&\s*)"
        + r"(?:/usr/bin/python3|python3)"
        + r"(\s+-m\s+scripts\."
        + r"[A-Za-z_][A-Za-z0-9_]*"
        + r"(?:\s+[^;&|<>]*)?)$"
    )

    output = []
    changed = []
    already = []
    review = []

    for line in raw.splitlines(keepends=True):

        body = line.rstrip("\r\n")
        ending = line[len(body):]

        if not body.strip():
            output.append(line)
            continue

        if body.lstrip().startswith("#"):
            output.append(line)
            continue

        if prefix in body:

            already.append(body)
            output.append(line)
            continue

        match = pattern.fullmatch(body)

        if match:

            updated = (
                match.group(1)
                + prefix
                + match.group(2)
                + ending
            )

            output.append(updated)
            changed.append(body)

        else:

            output.append(line)

            if root in body:
                review.append(body)

    return "".join(output), {
        "changed": changed,
        "already_coordinated": already,
        "manual_review": review
    }
