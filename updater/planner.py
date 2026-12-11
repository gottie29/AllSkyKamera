"""Read-only update planning."""

import os
import subprocess
from pathlib import Path, PurePosixPath

from updater.download import git


PROTECTED_FILES = {
    "askutils/config.py",
    "askutils/ASKsecret.py",
    "askutils/config.py.bak",
    "askutils/ASKsecret.py.bak",
    "askutils/config.old.py",
    "config.json",
    "tj_settings.json",
    "indi_settings.json",
    "publish.sh",
    ".env",
}

PROTECTED_DIRECTORIES = {
    ".git",
    "setupui/data",
    "tmp",
    "log",
    "logs",
    "meteordetect",
}

MAX_SOURCE_BYTES = 16 * 1024 * 1024


def protected(path):

    if path in PROTECTED_FILES:
        return True

    return any(
        path == folder
        or path.startswith(folder + "/")
        for folder in PROTECTED_DIRECTORIES
    )


def valid_path(path):

    parts = PurePosixPath(path).parts

    if (
        not path
        or path.startswith("/")
        or "\\" in path
        or any(ord(char) < 32 for char in path)
        or any(
            part in ("", ".", "..", ".git")
            for part in path.split("/")
        )
    ):
        raise RuntimeError("Unsafe repository path")

    if not parts:
        raise RuntimeError("Empty repository path")


def tree_inventory(repo, commit):

    raw = git(
        repo,
        "ls-tree", "-r", "-z",
        "--full-tree", commit
    )

    result = {}

    for record in raw.split(b"\0"):

        if not record:
            continue

        metadata, raw_path = record.split(
            b"\t", 1
        )

        mode, kind, object_id = (
            metadata.decode("ascii").split()
        )

        path = raw_path.decode("utf-8")

        valid_path(path)

        result[path] = {
            "mode": mode,
            "kind": kind,
            "object": object_id
        }

    return result


def compare_trees(old, new):

    return {
        "added": sorted(
            set(new) - set(old)
        ),
        "removed": sorted(
            set(old) - set(new)
        ),
        "modified": sorted(
            path
            for path in set(old) & set(new)
            if old[path] != new[path]
        ),
        "unchanged": sorted(
            path
            for path in set(old) & set(new)
            if old[path] == new[path]
        )
    }


def local_collision(root, path, is_added):

    root = Path(root)

    target = root / path

    for parent in target.parents:

        if parent == root:
            break

        if (
            parent.is_symlink()
            or (
                parent.exists()
                and not parent.is_dir()
            )
        ):
            return "unsafe_parent"

    if target.is_symlink():
        return "local_symlink"

    if is_added and os.path.lexists(target):
        return "local_file_collision"

    if not is_added:

        if not target.is_file():
            return "tracked_file_missing_or_invalid"

    return None


def syntax_check(repo, entry, path):

    if not path.endswith((".py", ".sh")):
        return

    size = int(
        git(
            repo,
            "cat-file", "-s",
            entry["object"]
        ).decode().strip()
    )

    if size > MAX_SOURCE_BYTES:
        raise RuntimeError("Source file too large")

    content = git(
        repo,
        "cat-file", "blob",
        entry["object"]
    )

    if path.endswith(".py"):

        # Nur kompilieren, nicht importieren.
        compile(content, path, "exec")

    elif path.endswith(".sh"):

        env = dict(os.environ)
        env.pop("BASH_ENV", None)
        env.pop("ENV", None)

        result = subprocess.run(
            [
                "/bin/bash",
                "--noprofile",
                "--norc",
                "-n"
            ],
            input=content,
            capture_output=True,
            timeout=15,
            env=env
        )

        if result.returncode != 0:
            raise RuntimeError("Shell syntax error")


def build_plan(root, downloaded, commit):

    root = Path(root).resolve()
    downloaded = Path(downloaded).resolve()

    local_commit = git(
        root, "rev-parse", "HEAD"
    ).decode().strip()

    old = tree_inventory(
        root, local_commit
    )

    new = tree_inventory(
        downloaded, commit
    )

    changes = compare_trees(old, new)

    blockers = []

    for category in (
        "added", "modified", "removed"
    ):

        for path in changes[category]:

            if protected(path):

                blockers.append({
                    "path": path,
                    "reason": "protected_path"
                })

                continue

            conflict = local_collision(
                root,
                path,
                category == "added"
            )

            if conflict:

                blockers.append({
                    "path": path,
                    "reason": conflict
                })

    checked = 0

    for path, entry in sorted(new.items()):

        # Keine Symlinks oder Git-Submodule
        # als automatisch installierbare Dateien.
        if (
            entry["kind"] != "blob"
            or entry["mode"] not in (
                "100644", "100755"
            )
        ):

            blockers.append({
                "path": path,
                "reason": "unsupported_file_type"
            })

            continue

        if path.endswith((".py", ".sh")):

            try:
                syntax_check(
                    downloaded, entry, path
                )

                checked += 1

            except Exception as exc:

                blockers.append({
                    "path": path,
                    "reason":
                        "syntax_check_failed",
                    "error": type(exc).__name__
                })

    local_changes = git(
        root,
        "status",
        "--porcelain",
        "--untracked-files=no"
    ).decode("utf-8").splitlines()

    if local_changes:

        blockers.append({
            "path": None,
            "reason": "local_tracked_changes"
        })

    return {
        "local_commit": local_commit,
        "target_commit": commit,
        "summary": {
            name: len(paths)
            for name, paths in changes.items()
        },
        "changes": changes,
        "syntax_checked": checked,
        "local_tracked_changes": local_changes,
        "blockers": blockers,
        "plan_valid": not blockers,
        "installation_performed": False
    }
