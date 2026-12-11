"""Read-only installation and system checks."""

import ast
import os
import platform
import shutil
import stat
import subprocess
import sys

from pathlib import Path


def git_output(root, *args):

    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"

    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
        env=env
    )

    return result.stdout.strip()


def check_config(root):

    path = root / "askutils/config.py"

    if path.is_symlink() or not path.is_file():
        raise RuntimeError("Invalid config.py")

    tree = ast.parse(
        path.read_text(encoding="utf-8")
    )

    values = {}

    allowed = {
        "KAMERA_ID",
        "INDI",
        "HEALTHNESS_ENABLED",
        "HEALTHNESS_LOG_INTERVAL_MIN"
    }

    for node in tree.body:

        if not isinstance(node, ast.Assign):
            continue

        for target in node.targets:

            if (
                isinstance(target, ast.Name)
                and target.id in allowed
            ):
                try:
                    values[target.id] = (
                        ast.literal_eval(node.value)
                    )
                except (ValueError, TypeError):
                    values[target.id] = None

    indi = values.get("INDI")

    if type(indi) in (bool, int) and indi in (0, 1):
        interface = "INDI" if indi else "TJ"
    else:
        interface = "unknown"

    camera = values.get("KAMERA_ID")

    if not isinstance(camera, str):
        camera = None

    return {
        "camera": camera,
        "interface": interface,
        "healthness_enabled":
            values.get("HEALTHNESS_ENABLED"),
        "healthness_interval":
            values.get("HEALTHNESS_LOG_INTERVAL_MIN")
    }


def inspect(root):

    root = Path(root).resolve()

    blockers = []
    warnings = []

    config = check_config(root)

    secret = root / "askutils/ASKsecret.py"

    secret_valid = (
        secret.is_file()
        and not secret.is_symlink()
        and os.access(secret, os.R_OK)
    )

    if not secret_valid:
        blockers.append("missing_or_invalid_secret")

    elif stat.S_IMODE(secret.stat().st_mode) & 0o077:
        warnings.append("secret_permissions_review")

    branch = git_output(
        root, "branch", "--show-current"
    )

    commit = git_output(
        root, "rev-parse", "HEAD"
    )

    tracked = git_output(
        root, "status", "--porcelain",
        "--untracked-files=no"
    )

    untracked = git_output(
        root, "ls-files", "--others",
        "--exclude-standard"
    )

    if branch != "main":
        blockers.append("unexpected_git_branch")

    if tracked:
        blockers.append("local_tracked_changes")

    if untracked:
        warnings.append("untracked_files_present")

    disk = shutil.disk_usage(root)

    minimum = 512 * 1024 * 1024

    if disk.free < minimum:
        blockers.append("insufficient_disk_space")

    tools = {
        name: bool(shutil.which(name))
        for name in [
            "git", "tar", "flock", "curl",
            "sha256sum", "gpg"
        ]
    }

    for name, available in tools.items():
        if not available:
            blockers.append("missing_tool_" + name)

    if sys.version_info < (3, 8):
        blockers.append("unsupported_python")

    if config["interface"] == "unknown":
        blockers.append("unknown_camera_interface")

    return {
        "project_root": str(root),
        "architecture": platform.machine(),
        "python": platform.python_version(),
        "config": config,
        "secret_present": secret_valid,
        "git": {
            "branch": branch,
            "commit": commit,
            "tracked_changes": (
                tracked.splitlines() if tracked else []
            ),
            "untracked_count": (
                len(untracked.splitlines())
                if untracked else 0
            )
        },
        "disk": {
            "free_bytes": disk.free,
            "minimum_bytes": minimum
        },
        "tools": tools,
        "warnings": warnings,
        "blockers": blockers,
        "preflight_passed": not blockers
    }
