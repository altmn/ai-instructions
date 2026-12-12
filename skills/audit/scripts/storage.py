"""Allocate private report workspaces without adding tracked project output."""

from __future__ import annotations

from collections.abc import Iterator
import os
from pathlib import Path
import tempfile

from evidence import AuditError
from inventory import PROJECT_REPORTS, existing_directory, git_output, git_root


def agent_store() -> Path:
    agent = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return agent.expanduser().resolve() / "ai-instructions"


def private_project_path(root: Path, relative: Path) -> bool:
    if git_root(root) is None:
        return (relative.is_relative_to(PROJECT_REPORTS)
                and not any((root / name).exists() for name in (".hg", ".svn")))
    path = relative.as_posix()
    ignored = git_output(root, "check-ignore", "--quiet", "--no-index", "--", f"./{path}/")
    return ignored is not None and git_output(root, "ls-files", "-z", "--", f":(literal){path}") == b""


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
