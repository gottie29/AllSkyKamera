"""Git metadata synchronization for update transactions."""

import re
from updater.download import git


def validate_commit(commit):

    if not re.fullmatch(
        r"[0-9a-f]{40}", commit
    ):
        raise RuntimeError("Invalid commit identifier")


def head(root):

    return git(
        root, "rev-parse", "HEAD"
    ).decode().strip()


def prepare_git(root, downloaded, old, target):

    validate_commit(old)
    validate_commit(target)

    if head(root) != old:
        raise RuntimeError("HEAD changed concurrently")

    branch = git(
        root, "symbolic-ref", "HEAD"
    ).decode().strip()

    if branch != "refs/heads/main":
        raise RuntimeError("Unexpected branch")

    # Import the exact previously inspected commit.
    # Do not pull, merge or modify working files.

    git(
        root,
        "fetch",
        "--no-tags",
        "--no-write-fetch-head",
        str(downloaded),
        target
    )

    git(
        root,
        "merge-base",
        "--is-ancestor",
        old,
        target
    )

    return branch


def synchronize(root, old, target):

    validate_commit(old)
    validate_commit(target)

    if head(root) != old:
        raise RuntimeError("HEAD changed concurrently")

    branch = git(
        root, "symbolic-ref", "HEAD"
    ).decode().strip()

    if branch != "refs/heads/main":
        raise RuntimeError("Unexpected branch")

    # Update index without touching working files.

    git(root, "read-tree", target)

    # Move the branch only if HEAD still matches
    # the previously recorded commit.

    git(
        root,
        "update-ref",
        branch,
        target,
        old
    )


def restore_git(root, old, target):

    validate_commit(old)
    validate_commit(target)

    current = head(root)

    if current not in (old, target):
        raise RuntimeError(
            "Unexpected HEAD during recovery"
        )

    branch = git(
        root, "symbolic-ref", "HEAD"
    ).decode().strip()

    if branch != "refs/heads/main":
        raise RuntimeError(
            "Unexpected recovery branch"
        )

    git(root, "read-tree", old)

    if current != old:

        git(
            root,
            "update-ref",
            branch,
            old,
            current
        )


def verify_git(root, expected):

    if head(root) != expected:
        raise RuntimeError("Git HEAD mismatch")

    status = git(
        root,
        "status",
        "--porcelain",
        "--untracked-files=no"
    )

    if status.strip():
        raise RuntimeError(
            "Tracked working tree mismatch"
        )

    return True
