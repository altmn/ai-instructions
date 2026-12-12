"""Prepare a read-only audit and validate an evidence-linked review."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sys
import tempfile

# Isolated mode deliberately omits the script directory from Python's search path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from evidence import AuditError, import_evidence, index_sources, load_json, write_json
from inventory import collect
from report import discover_review_sources, render_evaluation, render_evidence, render_report, validate_review
from runtime_discovery import discover_runtime


SNAPSHOT_LIMIT = 96 * 1024 * 1024
REVIEW_LIMIT = 48 * 1024 * 1024


def snapshot_digest(snapshot: dict) -> str:
    canonical = json.dumps(snapshot, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


@contextmanager
def output_directory(root: Path, output: Path | None, *, prefix: str):
    parent = (output.expanduser().parent if output else Path(tempfile.gettempdir())).resolve(strict=True)
    if parent.is_relative_to(root):
        raise AuditError("Choose an output directory outside the audited repository.")
    if output is None:
        directory = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    else:
        if output.name in ("", ".", ".."):
            raise AuditError("Choose a new output directory name.")
        directory = parent / output.name
        directory.mkdir(mode=0o700)
    try:
        yield directory
    except BaseException:
        # The output directory was created by this invocation. Remove only our files.
        for name in ("snapshot.json", "review.json", "REPORT.md", "EVIDENCE.md", "EVALUATION-PLAN.md"):
            (directory / name).unlink(missing_ok=True)
        exports = directory / "exports"
        if exports.is_dir() and not exports.is_symlink():
            for path in exports.glob("[0-9][0-9][0-9].txt"):
                path.unlink()
            exports.rmdir()
        directory.rmdir()
        raise


def write_text(path: Path, content: str) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def scan(args: argparse.Namespace) -> dict:
    inventory, contents = collect(args.target, extra_paths=args.extra_path, repository_root=args.repository_root)
    sources = index_sources(inventory, contents)
    supplied, exports = import_evidence(args.evidence, sources)
    runtime = discover_runtime(contents)
    snapshot = {"schema": 1, "inventory": inventory, "runtime": runtime, "sources": sources, "supplied": supplied}
    snapshot["review_sources"] = discover_review_sources(snapshot)
    snapshot["snapshot_id"] = snapshot_digest(snapshot)
    root = Path(inventory["root"])
    with output_directory(root, args.output, prefix="ai-instructions-") as output:
        if exports:
            (output / "exports").mkdir(mode=0o700)
        for path, content in exports.items():
            write_text(output / path, content)
        write_json(output / "snapshot.json", snapshot)
        if (output / "snapshot.json").stat().st_size > SNAPSHOT_LIMIT:
            raise AuditError("The snapshot exceeds the supported whole-project size and cannot be validated.")
    return {"workspace": str(output), "snapshot": str(output / "snapshot.json"), "snapshot_id": snapshot["snapshot_id"],
            "files": len(inventory["files"]), "development_signals": len(inventory["development"]),
            "runtime_signals": len(runtime["findings"]), "review_sources": len(snapshot["review_sources"]),
            "discovery_gaps": len(inventory["gaps"]) + len(runtime["gaps"]),
            "supplied_observations": len(supplied["observations"])}


def checked_snapshot(path: Path) -> dict:
    snapshot = load_json(path, limit=SNAPSHOT_LIMIT)
    if type(snapshot.get("schema")) is not int or snapshot["schema"] != 1:
        raise AuditError("Use a schema 1 snapshot produced by scan.")
    identifier = snapshot.pop("snapshot_id", None)
    if identifier != snapshot_digest(snapshot):
        raise AuditError("The snapshot identity does not match its contents. Rescan the target.")
    snapshot["snapshot_id"] = identifier
    return snapshot


def render(args: argparse.Namespace) -> dict:
    workspace = args.workspace.expanduser().resolve(strict=True)
    snapshot = checked_snapshot(workspace / "snapshot.json")
    candidate = args.review or workspace / "review.json"
    review = validate_review(load_json(candidate, limit=REVIEW_LIMIT), snapshot)
    root = Path(snapshot["inventory"]["root"]).resolve()
    with output_directory(root, workspace / "report", prefix="ai-instructions-report-") as output:
        write_text(output / "REPORT.md", render_report(snapshot, review))
        write_text(output / "EVIDENCE.md", render_evidence(snapshot, review))
        write_text(output / "EVALUATION-PLAN.md", render_evaluation(review["evaluation"]))
        write_json(output / "review.json", review)
    return {"report": str(output / "REPORT.md"), "evidence": str(output / "EVIDENCE.md"),
            "evaluation_plan": str(output / "EVALUATION-PLAN.md"), "findings": len(review["findings"])}


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(required=True)
    scanner = commands.add_parser("scan", help="Create a private snapshot from repository files and optional evidence.")
    scanner.add_argument("target", type=Path, help="Project directory or a starting directory in a Git project.")
    scanner.add_argument("--repository-root", type=Path, help="Audit this entire containing root for a project without Git metadata.")
    scanner.add_argument("--extra-path", action="append", type=Path, default=[], help="Additional source path inside the repository.")
    scanner.add_argument("--evidence", action="append", type=Path, default=[], help="A sanitized JSON request trace or prompt export.")
    scanner.add_argument("--output", type=Path, help="New audit directory outside the repository, with an existing parent.")
    scanner.set_defaults(operation=scan)
    renderer = commands.add_parser("render", help="Validate a claim review and create the report and evaluation plan.")
    renderer.add_argument("workspace", type=Path, help="Audit workspace produced by scan.")
    renderer.add_argument("--review", type=Path, help="Review JSON. Defaults to review.json in the audit workspace.")
    renderer.set_defaults(operation=render)
    return cli


def main() -> int:
    args = parser().parse_args()
    try:
        result = args.operation(args)
    except (OSError, ValueError, OverflowError, RecursionError) as error:
        print(f"Audit: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
