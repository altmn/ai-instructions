"""Validate screening records and discovery gap dispositions."""

from __future__ import annotations

from evidence import AuditError, array_value, locator, object_value


def validate_ranges(value: object, line_count: int, name: str) -> list[list[int]]:
    ranges = []
    for pair in array_value(value, f"{name} ranges", limit=line_count):
        if (not isinstance(pair, list) or len(pair) != 2 or any(type(line) is not int for line in pair)
                or not 1 <= pair[0] <= pair[1] <= line_count):
            raise AuditError(f"{name} has an invalid line range. Use inclusive ranges within the source.")
        ranges.append(pair)
    ranges.sort()
    if any(left[1] >= right[0] for left, right in zip(ranges, ranges[1:])):
        raise AuditError(f"{name} has overlapping or repeated line ranges.")
    return ranges


def covered_lines(ranges: list[list[int]]) -> int:
    return sum(end - start + 1 for start, end in ranges)


def covers_source(ranges: list[list[int]], line_count: int) -> bool:
    return covered_lines(ranges) == line_count


def validate_file_screening(value: object, project: dict) -> tuple[list[dict], set[str]]:
    files = {}
    screened = set()
    for entry in array_value(value, "coverage files", limit=len(project)):
        row = object_value(entry, "file screening record")
        path = row.get("path")
        if not isinstance(path, str) or path not in project:
            raise AuditError("A file screening record must identify an indexed project text source.")
        if path in files:
            raise AuditError(f"File screening repeats {path!r}.")
        total = project[path]["lines"]
        ranges = validate_ranges(row.get("ranges"), total, f"File screening for {path!r}")
        files[path] = {"path": path, "ranges": ranges}
        if covers_source(ranges, total):
            screened.add(path)
    return [files[path] for path in sorted(files)], screened


def validate_gap_reviews(value: object, snapshot: dict) -> dict[int, dict]:
    gaps = snapshot["inventory"]["gaps"]
    reviews = {}
    for entry in array_value(value, "coverage gaps", limit=len(gaps)):
        row = object_value(entry, "gap disposition")
        number = row.get("gap")
        if type(number) is not int or not 1 <= number <= len(gaps):
            raise AuditError("A gap disposition must identify a numbered gap from the snapshot.")
        if number in reviews:
            raise AuditError(f"Gap disposition repeats gap {number}.")
        gap = gaps[number - 1]
        status = row.get("status")
        if status not in ("out_of_scope", "blocked", "resolved"):
            raise AuditError(f"Gap {number} requires an out_of_scope, blocked, or resolved status.")
        if gap.get("blocking") and status != "blocked":
            raise AuditError(f"Gap {number} can only be resolved in a new snapshot.")
        basis = row.get("basis")
        if not isinstance(basis, str) or not basis.strip() or len(basis) > 2000 or len(basis.splitlines()) != 1:
            raise AuditError(f"Gap {number} requires a one-line basis of up to 2,000 characters.")
        evidence = [locator(item, snapshot["sources"], f"Gap {number} evidence")
                    for item in array_value(row.get("evidence", []), f"Gap {number} evidence", limit=24)]
        if status != "blocked":
            cited = {ref["path"] for ref in evidence if ref.get("origin", "project") == "project"}
            if not cited:
                raise AuditError(f"Gap {number} requires a project source citation for its disposition.")
            affected = {gap["path"], gap.get("source", {}).get("path"), gap.get("target")}
            if status == "resolved" and not affected.intersection(cited):
                raise AuditError(f"Gap {number} requires evidence from its indexed path or discovery source.")
        reviews[number] = {"gap": number, "status": status, "basis": basis.strip(), "evidence": evidence}
    return reviews


def validate_coverage(value: object, snapshot: dict, source_review: list[dict]) -> dict:
    row = object_value(value, "coverage")
    project = snapshot["sources"]["project"]
    files, screened = validate_file_screening(row.get("files", []), project)
    gap_reviews = validate_gap_reviews(row.get("gaps", []), snapshot)
    discovered = {(row["origin"], row["path"], row["surface"]) for row in snapshot["review_sources"]}
    decided = {(row["origin"], row["path"], row["surface"]) for row in source_review
               if row["status"] in ("reviewed", "out_of_scope")}
    discovered.update((row["origin"], row["path"], row["surface"]) for row in source_review)

    blockers = []
    missing_files = project.keys() - screened
    if missing_files:
        examples = ", ".join(repr(path) for path in sorted(missing_files)[:5])
        blockers.append(f"{len(missing_files):,} project text files lack full screening, including {examples}.")
    pending_sources = discovered - decided
    if pending_sources:
        examples = ", ".join(repr(path) for _, path, _ in sorted(pending_sources)[:5])
        blockers.append(f"{len(pending_sources):,} instruction candidates lack a final disposition, including {examples}.")

    automatic = settled = 0
    gaps = snapshot["inventory"]["gaps"]
    for number, gap in enumerate(gaps, 1):
        disposition = gap_reviews.get(number)
        label = f"Gap {number} at {gap['path']!r}"
        if gap.get("blocking"):
            blockers.append(f"{label} requires a new snapshot. {gap['reason']}")
        elif disposition is None and gap.get("scope_exclusion"):
            automatic += 1
            settled += 1
        elif disposition is None:
            blockers.append(f"{label} lacks a disposition. {gap['reason']}")
        elif disposition["status"] == "blocked":
            blockers.append(f"{label} remains blocked. {disposition['basis']}")
        elif any(ref.get("origin", "project") == "project" and ref["path"] not in screened
                 for ref in disposition["evidence"]):
            blockers.append(f"{label} cites a project source without full screening.")
        else:
            settled += 1

    return {"complete": not blockers, "blockers": blockers, "files": files,
            "gaps": [gap_reviews[number] for number in sorted(gap_reviews)], "totals": {
                "files": len(project), "screened_files": len(screened),
                "file_lines": sum(source["lines"] for source in project.values()),
                "screened_lines": sum(covered_lines(file["ranges"]) for file in files),
                "gaps": len(gaps), "settled_gaps": settled, "automatic_exclusions": automatic,
                "source_candidates": len(discovered), "decided_sources": len(decided),
            }}
