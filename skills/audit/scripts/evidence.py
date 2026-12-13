"""Citations and optional maintainer-supplied evidence for a local audit."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path, PurePosixPath


class AuditError(ValueError):
    """Invalid or incomplete audit input."""


MAX_EVIDENCE_BYTES = 1024 * 1024
MAX_EVIDENCE_FILES = 8
MAX_EVIDENCE_ITEMS = 100
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,179}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
ROLES = {"system", "developer", "agent", "tool_description"}
EXPOSURE = {"startup_injected", "opened_during_task", "included_in_request"}
MARKERS = {"**preserve as prose**", "(preserve this policy as prose.)"}
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+\S")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def object_value(value: object, name: str) -> dict:
    if not isinstance(value, dict):
        raise AuditError(f"{name} must be an object.")
    return value


def array_value(value: object, name: str, *, limit: int = MAX_EVIDENCE_ITEMS) -> list:
    if not isinstance(value, list) or len(value) > limit:
        raise AuditError(f"{name} must be an array of at most {limit} entries.")
    return value


def load_json(path: Path, *, limit: int = MAX_EVIDENCE_BYTES) -> dict:
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise AuditError(f"{path.name} must be a regular file.")
        raw = stream.read(limit + 1)
    return decode_json(raw, path.name, limit=limit)


def decode_json(raw: bytes, name: str, *, limit: int) -> dict:
    if len(raw) > limit:
        raise AuditError(f"{name} exceeds its {limit:,}-byte limit.")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as error:
        raise AuditError(f"{name} must be a UTF-8 JSON object.") from error
    return object_value(value, name)


def write_json(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=True, indent=2, allow_nan=False)
        stream.write("\n")


def identifier(value: object, name: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise AuditError(f"{name} must be a short identifier without spaces or query parameters.")
    return value


def protected_spans(content: str) -> list[list[int]]:
    # Marker recognition adapted from MIT-licensed Skill Builder v1.1.3,
    # skills/skill-builder/scripts/instruction_audit.py.
    active = {}
    spans = []
    fence = ""
    comment = False
    level = 0
    lines = content.splitlines()
    for number, line in enumerate(lines, 1):
        if fence:
            delimiter = FENCE.fullmatch(line)
            if delimiter and delimiter[1].startswith(fence) and not delimiter[2].strip():
                fence = ""
            continue
        if comment:
            if "-->" in line:
                comment = False
            continue
        if (delimiter := FENCE.fullmatch(line)) is not None:
            fence = delimiter[1]
        elif "<!--" in line:
            comment = "-->" not in line.split("<!--", 1)[1]
        elif (heading := HEADING.match(line)) is not None:
            level = len(heading[1])
            for rank in range(level, 7):
                spans.extend([start, number - 1] for start in active.pop(rank, []))
        elif not line.startswith("    ") and line.lstrip(" ").rstrip(" \t").casefold() in MARKERS:
            active.setdefault(level, []).append(number)
    spans.extend([start, len(lines)] for markers in active.values() for start in markers)
    return sorted(spans)


def index_sources(inventory: dict, sources: dict[str, str]) -> dict:
    index = {row["path"]: row for row in inventory["files"]}
    return {"project": {
        path: {"sha256": index[path]["sha256"], "lines": len(content.splitlines()),
               "preserved": protected_spans(content) if PurePosixPath(path).suffix.lower() in {".md", ".mdc", ".mdx", ".markdown", ".txt"} else []}
        for path, content in sources.items() if path in index and index[path].get("sha256")
    }, "export": {}}


def locator(value: object, index: dict, name: str) -> dict:
    entry = object_value(value, name)
    origin = entry.get("origin", "project")
    path = entry.get("path")
    if origin not in ("project", "export") or not isinstance(path, str) or path not in index[origin]:
        raise AuditError(f"{name} must cite a text source indexed in the snapshot.")
    start = entry.get("start_line")
    end = entry.get("end_line", start)
    if type(start) is not int or type(end) is not int or not 1 <= start <= end <= index[origin][path]["lines"]:
        raise AuditError(f"{name} has a line range outside {path}.")
    result = {"path": path, "start_line": start, "end_line": end}
    if origin == "export":
        result["origin"] = origin
    return result


def import_evidence(paths: list[Path], index: dict) -> tuple[dict, dict[str, str]]:
    if len(paths) > MAX_EVIDENCE_FILES:
        raise AuditError(f"Supply at most {MAX_EVIDENCE_FILES} evidence files.")
    records = []
    for path in paths:
        record = load_json(path)
        if type(record.get("schema")) is not int or record["schema"] != 1:
            raise AuditError("Supplied evidence requires schema 1.")
        if record.get("scope") != "codebase":
            raise AuditError("Supplied evidence must declare scope 'codebase' for internal coding-agent instructions.")
        records.append(record)

    exports = {}
    contents = {}
    export_entries = [entry for record in records for entry in array_value(record.get("exports", []), "exports")]
    for export in array_value(export_entries, "combined exports"):
        row = object_value(export, "export")
        key = (identifier(row.get("reference"), "reference"), identifier(row.get("revision"), "revision"))
        content = row.get("text")
        if not isinstance(content, str) or not content.strip() or len(content) > 64_000:
            raise AuditError("Export text must contain 1 to 64,000 characters.")
        try:
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        except UnicodeError as error:
            raise AuditError("Export text must contain valid Unicode.") from error
        if key in exports:
            if exports[key]["sha256"] != digest:
                raise AuditError("Two exports give different content for the same reference and revision.")
            continue
        path = f"exports/{len(exports) + 1:03d}.txt"
        contents[path] = content
        index["export"][path] = {"sha256": digest, "lines": len(content.splitlines()), "preserved": protected_spans(content)}
        exports[key] = {"reference": key[0], "revision": key[1], "sha256": digest,
                        "source": {"origin": "export", "path": path, "start_line": 1, "end_line": len(content.splitlines())}}

    requests = [entry for record in records for entry in array_value(record.get("requests", []), "requests")]
    observations = []
    for request in array_value(requests, "combined requests"):
        row = object_value(request, "request")
        request_id = identifier(row.get("id"), "request id")
        for observation in array_value(row.get("instructions"), "request instructions"):
            entry = object_value(observation, "request instruction")
            role = entry.get("role")
            if not isinstance(role, str) or role not in ROLES:
                raise AuditError("Request role must be system, developer, agent, or tool_description.")
            exposure = entry.get("exposure")
            if not isinstance(exposure, str) or exposure not in EXPOSURE:
                raise AuditError("Evidence exposure must be startup_injected, opened_during_task, or included_in_request.")
            has_source = "source" in entry
            if has_source == ("reference" in entry or "revision" in entry):
                raise AuditError("A request instruction needs either a source or an external reference and revision.")
            digest = entry.get("sha256")
            if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
                raise AuditError("A request instruction needs a lowercase SHA-256 digest of its source or export.")
            result = {"request_id": request_id, "role": role, "exposure": exposure, "sha256": digest}
            if has_source:
                source = object_value(entry["source"], "request instruction source")
                if source.get("origin", "project") != "project":
                    raise AuditError("Use the reference and revision to link a request to a supplied export.")
                path = source.get("path")
                if not isinstance(path, str) or path not in index["project"]:
                    raise AuditError(f"A supplied request names a repository source without indexed text: {path!r}.")
                try:
                    result["source"] = locator(source, index, "request instruction source")
                except AuditError:
                    result["source_path"] = path
                    result["reason"] = "The supplied line range is unavailable in this snapshot."
                else:
                    if index["project"][path]["sha256"] != digest:
                        result["reason"] = "The supplied digest differs from the current source digest."
            else:
                key = (identifier(entry.get("reference"), "reference"), identifier(entry.get("revision"), "revision"))
                result.update(reference=key[0], revision=key[1])
                export = exports.get(key)
                if export is None or export["sha256"] != digest:
                    result["reason"] = "No supplied export matches this reference, revision, and digest."
                else:
                    result["source"] = export["source"]
            result["status"] = "unverified" if "reason" in result else "observed_in_supplied_request"
            observations.append(result)
    return {"exports": list(exports.values()), "observations": observations}, contents
