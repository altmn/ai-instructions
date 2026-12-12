"""Allocate private report workspaces without adding tracked project output."""

from __future__ import annotations

from collections.abc import Iterator
import os
from pathlib import Path
import subprocess
import tempfile

from evidence import AuditError
from inventory import PROJECT_REPORTS, existing_directory, git_root, linked


def agent_store() -> Path:
    agent = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return agent.expanduser().resolve() / "ai-instructions"


def private_project_path(root: Path, relative: Path) -> bool:
    if git_root(root) is None:
        return (relative.is_relative_to(PROJECT_REPORTS)
                and not any((root / name).exists() for name in (".hg", ".svn")))
    command = ["git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(root)]
    redirects = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX"}
    environment = {key: value for key, value in os.environ.items() if key not in redirects}
    try:
        if linked((root / ".git").lstat()):
            return False
        ignored = subprocess.run(
            [*command, "check-ignore", "--quiet", "--no-index", "--", relative.as_posix() + "/"],
            env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
        )
        if ignored.returncode != 0:
            return False
        tracked = subprocess.run(
            [*command, "ls-files", "-z", "--", relative.as_posix()],
            env=environment, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return tracked.returncode == 0 and not tracked.stdout


def ensure_directory(path: Path) -> Path:
    if not path.exists() and not path.is_symlink():
        parent = ensure_directory(path.parent)
        path = parent / path.name
        path.mkdir(mode=0o700, exist_ok=True)
    return existing_directory(path)


def check_destination(root: Path, destination: Path, *, allow_tracked: bool) -> None:
    if not destination.is_relative_to(root) or allow_tracked:
        return
    relative = destination.relative_to(root)
    if relative != Path(".") and private_project_path(root, relative):
        return
    raise AuditError("Choose an ignored, untracked directory or an output directory outside the audited repository.")


def report_stores(root: Path, kind: str) -> Iterator[Path]:
    if private_project_path(root, PROJECT_REPORTS):
        yield root / PROJECT_REPORTS / kind
    yield agent_store() / kind


def new_workspace(
    root: Path, *, kind: str, output: Path | None = None, allow_tracked: bool = False, external: bool = False,
) -> Path:
    if output is not None:
        parent = output.expanduser().parent.resolve(strict=True)
        if output.name in ("", ".", ".."):
            raise AuditError("Choose a new output directory name.")
        destination = parent / output.name
        check_destination(root, destination, allow_tracked=allow_tracked)
        destination.mkdir(mode=0o700)
        return destination

    stores = (agent_store() / kind,) if external else report_stores(root, kind)
    for store in stores:
        try:
            if external and store.is_relative_to(root):
                raise AuditError("Choose an evidence directory outside the audited repository.")
            check_destination(root, store, allow_tracked=False)
            parent = ensure_directory(store)
            return Path(tempfile.mkdtemp(prefix="ai-instructions-", dir=parent))
        except (OSError, ValueError) as error:
            last_error = error
    raise AuditError(f"Could not create a private report workspace. {last_error}") from last_error
