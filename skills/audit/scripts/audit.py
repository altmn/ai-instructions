"""Prepare, render, and locate read-only coding-agent instruction audits."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import stat
import sys
import tempfile

# Isolated mode deliberately omits the script directory from Python's search path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from evidence import AuditError, decode_json, import_evidence, index_sources, load_json, write_json
from inventory import (
    collect, excluded, existing_directory, linked, member_chunks, member_info,
    project_directory, read_member,
)
from report import discover_review_sources, render_evaluation, render_evidence, render_report, validate_review
from storage import new_workspace, report_stores


SNAPSHOT_SCHEMA = 2
SNAPSHOT_LIMIT = 96 * 1024 * 1024
REVIEW_LIMIT = 48 * 1024 * 1024


def snapshot_digest(snapshot: dict) -> str:
    canonical = json.dumps(snapshot, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


@contextmanager
def output_directory(root: Path, output: Path | None, *, allow_tracked: bool):
    directory = new_workspace(root, kind="audits", output=output, allow_tracked=allow_tracked)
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
    snapshot = {"schema": SNAPSHOT_SCHEMA, "scope": "codebase", "inventory": inventory,
                "sources": sources, "supplied": supplied}
    snapshot["review_sources"] = discover_review_sources(snapshot)
    snapshot["snapshot_id"] = snapshot_digest(snapshot)
    root = Path(inventory["root"])
    with output_directory(root, args.output, allow_tracked=args.allow_tracked_output) as output:
        if exports:
            (output / "exports").mkdir(mode=0o700)
        for path, content in exports.items():
            write_text(output / path, content)
        write_json(output / "snapshot.json", snapshot)
        if (output / "snapshot.json").stat().st_size > SNAPSHOT_LIMIT:
            raise AuditError("The snapshot exceeds the supported whole-project size and cannot be validated.")
    return {"workspace": str(output), "snapshot": str(output / "snapshot.json"), "snapshot_id": snapshot["snapshot_id"],
            "files": len(inventory["files"]), "development_signals": len(inventory["development"]),
            "review_sources": len(snapshot["review_sources"]), "discovery_gaps": len(inventory["gaps"]),
            "supplied_observations": len(supplied["observations"])}


def checked_snapshot(path: Path) -> dict:
    return validate_snapshot(load_json(path, limit=SNAPSHOT_LIMIT))


def validate_snapshot(snapshot: dict) -> dict:
    if (type(snapshot.get("schema")) is not int or snapshot["schema"] != SNAPSHOT_SCHEMA
            or snapshot.get("scope") != "codebase" or "runtime" in snapshot):
        raise AuditError("Rescan the target with the current audit skill to create a codebase-scope snapshot.")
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
    verify_review_inputs(workspace, root, snapshot, review)
    with output_directory(root, workspace / "report", allow_tracked=args.allow_tracked_output) as output:
        write_text(output / "REPORT.md", render_report(snapshot, review))
        write_text(output / "EVIDENCE.md", render_evidence(snapshot, review))
        write_text(output / "EVALUATION-PLAN.md", render_evaluation(review["evaluation"]))
        write_json(output / "review.json", review)
    return {"report": str(output / "REPORT.md"), "evidence": str(output / "EVIDENCE.md"),
            "evaluation_plan": str(output / "EVALUATION-PLAN.md"), "findings": len(review["findings"])}


def workspace_json(workspace: Path, relative: str, limit: int) -> dict:
    return decode_json(read_member(workspace, Path(relative), limit), relative, limit=limit)


def verify_review_inputs(workspace: Path, root: Path, snapshot: dict, review: dict) -> None:
    references = {(row["origin"], row["path"]) for row in review.get("source_review", [])}
    for row in review["findings"]:
        references.update((ref.get("origin", "project"), ref["path"])
                          for ref in [row["instruction"], *row["evidence"]])
    for origin, name in sorted(references):
        relative = Path(name)
        if relative.anchor or ".." in relative.parts or not relative.parts or excluded(relative, allow_generated=True):
            raise AuditError(f"The audit contains an invalid evidence path: {name!r}.")
        digest = hashlib.sha256()
        try:
            for chunk in member_chunks(root if origin == "project" else workspace, relative):
                digest.update(chunk)
        except (OSError, RuntimeError) as error:
            raise AuditError(f"Audit evidence is unavailable: {name!r}.") from error
        if digest.hexdigest() != snapshot["sources"][origin][name]["sha256"]:
            raise AuditError(f"Audit evidence has changed: {name!r}.")


def completed_audit(candidate: Path, root: Path) -> tuple[dict, tuple[str, str]]:
    if candidate.name == "REPORT.md" and candidate.parent.name == "report":
        candidate = candidate.parent.parent
    workspace = existing_directory(candidate)
    snapshot = validate_snapshot(workspace_json(workspace, "snapshot.json", SNAPSHOT_LIMIT))
    try:
        if snapshot["inventory"]["root"] != str(root) or snapshot["inventory"]["coverage"]["scope"] != ".":
            raise AuditError("The audit does not cover this project root.")
        report = Path("report/REPORT.md")
        info = member_info(workspace, report)
        if linked(info) or not stat.S_ISREG(info.st_mode):
            raise AuditError("The audit report must be a regular file.")
        review_path = "report/review.json"
        review = validate_review(workspace_json(workspace, review_path, REVIEW_LIMIT), snapshot)
        verify_review_inputs(workspace, root, snapshot, review)
    except (KeyError, TypeError) as error:
        raise AuditError("The audit contains invalid snapshot or review fields.") from error
    return {"status": "found", "workspace": str(workspace), "root": str(root), "snapshot_id": snapshot["snapshot_id"],
            "snapshot": str(workspace / "snapshot.json"), "report": str(workspace / report),
            "review": str(workspace / review_path)}, (snapshot["snapshot_id"], snapshot_digest(review))


def locate(args: argparse.Namespace) -> dict:
    _, root, _ = project_directory(args.target, args.repository_root)
    if args.audit is not None:
        result, _ = completed_audit(args.audit, root)
        return result

    # Older releases used the system temporary directory.
    locations = [(directory, "*") for directory in args.search_directory]
    if not locations:
        locations = [(directory, "*") for directory in report_stores(root, "audits")]
        locations.append((Path(tempfile.gettempdir()), "ai-instructions-*"))
    matches = {}
    for directory, pattern in locations:
        for candidate in sorted(directory.expanduser().glob(pattern)):
            try:
                result, identity = completed_audit(candidate, root)
            except (OSError, ValueError, OverflowError, RecursionError, RuntimeError):
                continue
            matches.setdefault(identity, result)
            if len(matches) > 1:
                return {"status": "ambiguous", "root": str(root),
                        "workspaces": [match["workspace"] for match in matches.values()]}
    return next(iter(matches.values()), {"status": "missing", "root": str(root)})


def workspace(args: argparse.Namespace) -> dict:
    _, root, _ = project_directory(args.target, args.repository_root)
    directory = new_workspace(root, kind="evidence" if args.external else "fixes",
                              output=args.output, allow_tracked=args.allow_tracked_output, external=args.external)
    return {"root": str(root), "workspace": str(directory)}


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(required=True)
    scanner = commands.add_parser("scan", help="Create a private snapshot from repository files and optional evidence.")
    scanner.add_argument("target", type=Path, help="Project directory or a starting directory in a Git project.")
    scanner.add_argument("--repository-root", type=Path, help="Audit this entire containing root for a project without Git metadata.")
    scanner.add_argument("--extra-path", action="append", type=Path, default=[], help="Additional source path inside the repository.")
    scanner.add_argument("--evidence", action="append", type=Path, default=[],
                         help="A sanitized JSON trace or export of internal coding-agent instructions.")
    scanner.add_argument("--output", type=Path, help="New audit directory, with an existing parent.")
    scanner.add_argument("--allow-tracked-output", action="store_true",
                         help="Allow a project output path when explicitly requested by the maintainer.")
    scanner.set_defaults(operation=scan)
    renderer = commands.add_parser("render", help="Validate a claim review and create the report and evaluation plan.")
    renderer.add_argument("workspace", type=Path, help="Audit workspace produced by scan.")
    renderer.add_argument("--review", type=Path, help="Review JSON. Defaults to review.json in the audit workspace.")
    renderer.add_argument("--allow-tracked-output", action="store_true",
                          help="Allow a project output path when explicitly requested by the maintainer.")
    renderer.set_defaults(operation=render)
    locator = commands.add_parser("locate", help="Find a completed audit with current evidence for the target.")
    locator.add_argument("target", type=Path, help="Project directory or a starting directory in a Git project.")
    locator.add_argument("--repository-root", type=Path, help="Containing root for a project without Git metadata.")
    source = locator.add_mutually_exclusive_group()
    source.add_argument("--audit", type=Path, help="Explicit audit workspace or its report/REPORT.md.")
    source.add_argument("--search-directory", action="append", type=Path, default=[],
                        help="Search the direct children of these directories instead of the default locations.")
    locator.set_defaults(operation=locate)
    fixer = commands.add_parser("workspace", help="Create a private workspace for fix reports or study evidence.")
    fixer.add_argument("target", type=Path, help="Project directory or a starting directory in a Git project.")
    fixer.add_argument("--repository-root", type=Path, help="Containing root for a project without Git metadata.")
    destination = fixer.add_mutually_exclusive_group()
    destination.add_argument("--output", type=Path, help="New report directory, with an existing parent.")
    destination.add_argument("--external", action="store_true", help="Allocate study evidence outside the project tree.")
    fixer.add_argument("--allow-tracked-output", action="store_true",
                       help="Allow a project output path when explicitly requested by the maintainer.")
    fixer.set_defaults(operation=workspace)
    return cli


def main() -> int:
    args = parser().parse_args()
    try:
        result = args.operation(args)
    except (OSError, ValueError, OverflowError, RuntimeError) as error:
        print(f"Audit: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
