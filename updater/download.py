"""Controlled GitHub download for AllSkyKamera."""

import os
import subprocess
from pathlib import Path

from updater.release import (
    parse_version,
    fetch_remote_version,
    compare_versions,
    read_local_version
)

REPOSITORY = (
    "https://github.com/gottie29/AllSkyKamera.git"
)

BRANCH = "main"


def git(root, *args, timeout=120):

    env = dict(os.environ)

    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"

    result = subprocess.run(
        [
            "git", "-C", str(root),
            "-c", "core.hooksPath=/dev/null",
            *args
        ],
        capture_output=True,
        timeout=timeout,
        env=env
    )

    if result.returncode != 0:
        raise RuntimeError(
            "Git operation failed: " + args[0]
        )

    return result.stdout


def download_release(root, destination):

    root = Path(root).resolve()
    destination = Path(destination).resolve()

    if (
        destination == root
        or root in destination.parents
    ):
        raise RuntimeError(
            "Download must be outside installation"
        )

    if destination.exists():
        raise RuntimeError(
            "Download destination already exists"
        )

    local_version = read_local_version(root)
    expected_version = fetch_remote_version()

    if compare_versions(
        local_version,
        expected_version
    ) == "local_newer":
        raise RuntimeError("Downgrade rejected")

    git(
        destination.parent,
        "clone",
        "--no-checkout",
        "--single-branch",
        "--no-tags",
        "--branch", BRANCH,
        REPOSITORY,
        str(destination),
        timeout=180
    )

    commit = git(
        destination,
        "rev-parse", "HEAD"
    ).decode().strip()

    version = git(
        destination,
        "show", commit + ":version"
    ).decode("utf-8").strip()

    parse_version(version)

    if version != expected_version:
        raise RuntimeError(
            "Remote version changed during download"
        )

    if compare_versions(
        local_version,
        version
    ) == "local_newer":
        raise RuntimeError("Downgrade rejected")

    return {
        "repository": REPOSITORY,
        "branch": BRANCH,
        "commit": commit,
        "local_version": local_version,
        "remote_version": version,
        "version_verified": True,
        "checkout_performed": False
    }
