"""Version handling for AllSkyKamera."""

import datetime
import re
import urllib.request

from pathlib import Path

VERSION_URL = (
    "https://raw.githubusercontent.com/"
    "gottie29/AllSkyKamera/main/version"
)

VERSION_RE = re.compile(
    r"v(\d{4})\.(\d{2})\.(\d{2})_(\d{2})"
)


def parse_version(value):

    if not isinstance(value, str):
        raise ValueError("Invalid version type")

    match = VERSION_RE.fullmatch(value.strip())

    if not match:
        raise ValueError("Invalid version format")

    year, month, day, revision = map(
        int, match.groups()
    )

    date = datetime.date(year, month, day)

    return date, revision


def compare_versions(local, remote):

    left = parse_version(local)
    right = parse_version(remote)

    if right > left:
        return "update_available"

    if right < left:
        return "local_newer"

    return "current"


def read_local_version(root):

    value = (
        Path(root) / "version"
    ).read_text(
        encoding="utf-8"
    ).strip()

    parse_version(value)

    return value


def fetch_remote_version(timeout=10):

    request = urllib.request.Request(
        VERSION_URL,
        headers={
            "User-Agent":
                "AllSkyKamera-Updater/0.5.2",
            "Cache-Control": "no-cache"
        }
    )

    with urllib.request.urlopen(
        request, timeout=timeout
    ) as response:

        raw = response.read(257)

    if len(raw) > 256:
        raise ValueError("Version response too large")

    value = raw.decode("utf-8").strip()

    parse_version(value)

    return value


def version_status(root):

    local = read_local_version(root)

    result = {
        "local_version": local,
        "remote_version": None,
        "remote_reachable": False,
        "update_available": False,
        "status": "remote_unavailable",
        "error": None
    }

    try:
        remote = fetch_remote_version()

        status = compare_versions(local, remote)

        result.update({
            "remote_version": remote,
            "remote_reachable": True,
            "update_available":
                status == "update_available",
            "status": status
        })

    except Exception as exc:

        result["error"] = type(exc).__name__

    return result
