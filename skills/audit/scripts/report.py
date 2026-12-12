"""Validate a claim review and render the report, record, and unrun study."""

from __future__ import annotations

from collections import Counter
import re

from evidence import AuditError, array_value, locator, object_value


ASSESSMENTS = {
    "duplicate": "Repeats executable behavior",
    "enforceable": "Can move into an executable check",
    "judgment": "Requires judgment",
    "preserved": "Protected by an explicit marker",
    "unresolved": "Unresolved",
}
SURFACES = {"development": "Development", "runtime": "Runtime"}
REVIEW_STATUSES = {"reviewed": "Reviewed", "partial": "Partly reviewed", "out_of_scope": "Outside instruction scope",
                   "unreviewed": "Unreviewed"}


def source_key(surface: str, source: dict) -> tuple[str, str, str]:
    return source.get("origin", "project"), source["path"], surface


def discover_review_sources(snapshot: dict) -> list[dict]:
    counts = Counter()
    for row in snapshot["inventory"]["development"]:
        counts[source_key("development", row["source"])] += 1
    for row in snapshot["runtime"]["findings"] + snapshot["runtime"]["gaps"]:
        if row["kind"] not in {"scan_limit", "unsupported_source"}:
            counts[source_key("runtime", row["source"])] += 1
    supplied = snapshot["supplied"]
    for row in supplied["exports"] + supplied["observations"]:
        if "source" in row:
            counts[source_key("runtime", row["source"])] += 1
    return [{"origin": origin, "path": path, "surface": surface, "signals": signals}
            for (origin, path, surface), signals in sorted(counts.items())]


def text_field(value: object, name: str, *, limit: int = 2000) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or len(value.splitlines()) != 1:
        raise AuditError(f"{name} must contain one nonempty line of up to {limit:,} characters.")
    return value.strip()


def choice(value: object, choices: dict, name: str) -> str:
    if not isinstance(value, str) or value not in choices:
        raise AuditError(f"{name} must be one of {', '.join(choices)}.")
    return value


def validate_finding(value: object, sources: dict, number: int) -> dict:
    row = object_value(value, f"finding {number}")
    surface = choice(row.get("surface"), SURFACES, "finding surface")
    assessment = choice(row.get("assessment"), ASSESSMENTS, "finding assessment")
    instruction = locator(row.get("instruction"), sources, f"finding {number} instruction")
    if surface == "development" and instruction.get("origin") == "export":
        raise AuditError(f"Finding {number} must classify a supplied prompt export as runtime.")
    refs = [locator(item, sources, f"finding {number} evidence")
            for item in array_value(row.get("evidence", []), "finding evidence", limit=24)]
    origin = instruction.get("origin", "project")
    path = instruction["path"]
    spans = sources[origin][path]["preserved"]
    affected = {start for start, end in spans if start <= instruction["end_line"] and end >= instruction["start_line"]}
    if affected and assessment not in ("preserved", "unresolved"):
        raise AuditError(f"Finding {number} overlaps a preservation marker's span.")
    if assessment == "preserved" and not any(
        ref.get("origin", "project") == origin and ref["path"] == path
        and any(ref["start_line"] <= start <= ref["end_line"] for start in affected) for ref in refs
    ):
        raise AuditError(f"Finding {number} must cite the active preservation marker.")
    if assessment == "duplicate" and not any(ref != instruction for ref in refs):
        raise AuditError(f"Finding {number} must cite separate evidence for the existing executable behavior.")
    return {"surface": surface, "assessment": assessment, "instruction": instruction, "evidence": refs,
            **{field: text_field(row.get(field), f"finding {number} {field}")
               for field in ("claim", "basis", "recommendation", "verification")}}


def validate_evaluation(value: object) -> dict:
    row = object_value(value, "evaluation")
    decision = text_field(row.get("decision"), "evaluation decision")
    blocked = row.get("blocked_by")
    if blocked is not None:
        if row.get("tasks") or row.get("variants") or row.get("affected_areas"):
            raise AuditError("A blocked evaluation must omit tasks, variants, and affected areas until it has the needed inputs.")
        return {"decision": decision, "blocked_by": text_field(blocked, "evaluation blocker")}

    tasks = []
    for entry in array_value(row.get("tasks"), "evaluation tasks", limit=12):
        task = object_value(entry, "evaluation task")
        validated = {"surface": choice(task.get("surface"), SURFACES, "task surface"),
                     **{field: text_field(task.get(field), f"task {field}")
                        for field in ("case", "rubric", "required_check")}}
        if "area" in task:
            validated["area"] = text_field(task["area"], "task area")
        if "score" in task:
            validated["score"] = validate_score(task["score"])
        tasks.append(validated)
    variants = []
    for entry in array_value(row.get("variants"), "evaluation variants", limit=8):
        variant = object_value(entry, "evaluation variant")
        variants.append({field: text_field(variant.get(field), f"variant {field}") for field in ("name", "instructions")})
    if not tasks or len(variants) < 2 or len({variant["name"].casefold() for variant in variants}) != len(variants):
        raise AuditError("The evaluation needs at least one task and two distinctly named variants.")
    replicates = row.get("replicates")
    if type(replicates) is not int or not 1 <= replicates <= 20:
        raise AuditError("Evaluation replicates must be an integer from 1 to 20.")
    result = {"decision": decision, "tasks": tasks, "variants": variants, "replicates": replicates,
              "retention_rule": text_field(row.get("retention_rule"), "evaluation retention rule")}
    if "affected_areas" in row:
        areas = [text_field(area, "affected area") for area in array_value(row["affected_areas"], "affected areas", limit=12)]
        keys = {area.casefold() for area in areas}
        if not areas or len(keys) != len(areas):
            raise AuditError("Affected areas must contain at least one distinct area name.")
        tested_areas = {task.get("area", "").casefold() for task in tasks}
        if missing := [area for area in areas if area.casefold() not in tested_areas]:
            raise AuditError(f"Provide at least one evaluation task for each affected area. Missing: {', '.join(missing)}.")
        result["affected_areas"] = areas
    return result


def validate_score(value: object) -> dict:
    row = object_value(value, "task score")
    maximum = row.get("maximum")
    gain = row.get("minimum_gain")
    if type(maximum) is not int or maximum < 1:
        raise AuditError("Task score maximum must be a positive integer.")
    if type(gain) is not int or not 0 <= gain <= maximum:
        raise AuditError("Task score minimum gain must be an integer from zero to the maximum.")
    score = {"maximum": maximum, "minimum_gain": gain}
    if "pilot_baseline" in row:
        baseline = row["pilot_baseline"]
        if type(baseline) not in (int, float) or not 0 <= baseline <= maximum:
            raise AuditError("Task score pilot baseline must be a number from zero to the maximum.")
        if baseline > maximum - gain:
            raise AuditError("The task's pilot baseline leaves too little scoring headroom for the required gain.")
        score["pilot_baseline"] = baseline
    return score


def validate_source_reviews(value: object, snapshot: dict, findings: list[dict]) -> list[dict]:
    required = {source_key(row["surface"], row) for row in snapshot.get("review_sources", [])}
    findings_keys = {source_key(row["surface"], row["instruction"]) for row in findings}
    sources = snapshot["sources"]
    reviews = {}
    for entry in array_value(value, "source_review", limit=2 * len(sources["project"]) + len(sources["export"])):
        row = object_value(entry, "source review")
        surface = choice(row.get("surface"), SURFACES, "source review surface")
        status = choice(row.get("status"), REVIEW_STATUSES, "source review status")
        origin, path = row.get("origin", "project"), row.get("path")
        if (origin not in ("project", "export") or not isinstance(path, str) or path not in sources[origin]
                or (origin == "export" and surface != "runtime")):
            raise AuditError("A source review must identify an indexed instruction source on the appropriate surface.")
        key = (origin, path, surface)
        if key in reviews:
            raise AuditError(f"Source review repeats {path} for {surface}.")
        if key in findings_keys and status in {"out_of_scope", "unreviewed"}:
            raise AuditError(f"Findings for {path} require a reviewed or partly reviewed source.")
        reviews[key] = {"origin": origin, "path": path, "surface": surface, "status": status,
                        "basis": text_field(row.get("basis"), "source review basis", limit=1000)}
    missing = sorted((required | findings_keys) - reviews.keys())
    if missing:
        examples = ", ".join(f"{path} ({surface})" for _, path, surface in missing[:5])
        raise AuditError(f"source_review must account for {len(missing)} more instruction sources, including {examples}.")
    return [reviews[key] for key in sorted(reviews)]


def validate_review(review: dict, snapshot: dict) -> dict:
    if type(review.get("schema")) is not int or review["schema"] != 1:
        raise AuditError("The review requires schema 1.")
    if review.get("snapshot_id") != snapshot["snapshot_id"]:
        raise AuditError("The review must name the snapshot ID it was prepared against.")
    notes = [text_field(note, "coverage note") for note in array_value(review.get("coverage_notes"), "coverage notes")]
    if not notes:
        raise AuditError("Describe what the audit screened and which claims remain unreviewed in coverage_notes.")
    findings = [validate_finding(value, snapshot["sources"], number)
                for number, value in enumerate(array_value(review.get("findings"), "findings", limit=32_000), 1)]
    result = {"schema": 1, "snapshot_id": review["snapshot_id"], "coverage_notes": notes, "findings": findings,
              "evaluation": validate_evaluation(review.get("evaluation"))}
    if "review_sources" in snapshot or "source_review" in review:
        result["source_review"] = validate_source_reviews(review.get("source_review"), snapshot, findings)
    return result


def inline(value: object) -> str:
    return re.sub(r"([\\`*_{}\[\]<>|!~&])", r"\\\1", " ".join(str(value).splitlines()))


def cite(source: dict) -> str:
    start = source["start_line"]
    end = source["end_line"]
    prefix = "Supplied export " if source.get("origin") == "export" else ""
    lines = str(start) if start == end else f"{start}–{end}"
    return f"{prefix}{inline(source['path'])}:{lines}"


def render_report(snapshot: dict, review: dict) -> str:
    inventory = snapshot["inventory"]
    findings = review["findings"]
    gaps = len(inventory["gaps"]) + len(snapshot["runtime"]["gaps"])
    observed = sum(row["status"] == "observed_in_supplied_request" for row in snapshot["supplied"]["observations"])
    whole_project = inventory["coverage"]["scope"] == "."
    scope = inventory["root"] if whole_project else inventory["target"]
    lines = ["# AI instruction audit", "", f"{'Project root' if whole_project else 'Scanned directory'}: {inline(scope)}", ""]
    if inventory["target"] != scope:
        lines.extend([f"Requested starting directory: {inline(inventory['target'])}", ""])
    lines.extend([
             f"Snapshot: `{snapshot['snapshot_id']}`", "",
             f"The inventory contains {len(inventory['files'])} file records. Discovery identified "
             f"{len(inventory['development'])} development and {len(snapshot['runtime']['findings'])} runtime signals. "
             f"Supplied requests substantiate {observed} observations. The audit recorded {gaps} discovery gaps.", "",
             "## Review coverage", ""])
    if "source_review" in review:
        counts = Counter(row["status"] for row in review["source_review"])
        lines.extend([" | ".join(f"{label}: {counts[key]}" for key, label in REVIEW_STATUSES.items()), ""])
        if counts["partial"] or counts["unreviewed"]:
            lines.extend(["The claim review is incomplete. See [Evidence](EVIDENCE.md) for source dispositions.", ""])
    if inventory["coverage"]["status"] == "partial" or snapshot["runtime"]["gaps"]:
        lines.extend(["Discovery has unresolved coverage gaps. See [Evidence](EVIDENCE.md) for affected paths.", ""])
    lines.extend([*(f"- {inline(note)}" for note in review["coverage_notes"]), "", "## Recommendations", ""])
    if not findings:
        lines.extend(["The review recorded no claim findings for the inspected scope.", ""])
    for number, finding in enumerate(findings, 1):
        lines.extend([f"{number}. **{inline(finding['claim'])}** · {cite(finding['instruction'])}",
                      f"   {ASSESSMENTS[finding['assessment']]}. {inline(finding['basis'])}",
                      f"   {inline(finding['recommendation'])} Verify with {inline(finding['verification'])}", ""])
    lines.extend(["[Evidence](EVIDENCE.md) · [Evaluation plan](EVALUATION-PLAN.md)", ""])
    return "\n".join(lines)


def render_evidence(snapshot: dict, review: dict) -> str:
    inventory = snapshot["inventory"]
    statuses = Counter(row["status"] for row in inventory["files"])
    lines = ["# Audit evidence", "", "The machine-readable [snapshot](../snapshot.json) contains byte counts and file digests, "
             "discovery sources, coverage limits, and supplied evidence metadata.", "", "## Inventory", "",
             *(f"- {inline(status)}: {count}" for status, count in sorted(statuses.items())), ""]
    areas = inventory["coverage"].get("areas", [])
    if areas:
        lines.extend(["### Project areas", "", "| Area | File records | Text files | Bytes hashed | Gaps |",
                      "| --- | ---: | ---: | ---: | ---: |"])
        for area in areas:
            name = "Root files" if area["path"] == "." else inline(area["path"])
            lines.append(f"| {name} | {area['files']} | {area['utf8_files']} | {area['bytes_hashed']:,} | {area['gaps']} |")
        lines.append("")
    lines.extend(["## Discovery gaps", ""])
    gaps = inventory["gaps"] + snapshot["runtime"]["gaps"]
    for gap in gaps[:50]:
        source = gap.get("source")
        place = cite(source) if source else inline(gap.get("path", "Project scope"))
        lines.append(f"- {place} · {inline(gap['reason'])}")
    if len(gaps) > 50:
        lines.append(f"- {len(gaps) - 50} more in the snapshot.")
    if not gaps:
        lines.append("The discovery tools recorded no gaps in the scanned scope.")
    lines.extend(["", "## Supplied request evidence", ""])
    observations = snapshot["supplied"]["observations"]
    if not observations:
        lines.append("No request observations were supplied.")
    for observation in observations[:50]:
        location = cite(observation["source"]) if "source" in observation else inline(observation.get("reference", "Source unavailable"))
        status = observation.get("reason", "Source and digest matched the supplied request.")
        lines.append(f"- {inline(observation['request_id'])} · {location} · {inline(observation['role'])}. {inline(status)}")
    if len(observations) > 50:
        lines.append(f"- {len(observations) - 50} more in the snapshot.")
    if source_reviews := review.get("source_review"):
        files = {item["path"]: item["bytes"] for item in inventory["files"]}
        lines.extend(["", "## Instruction source review", ""])
        for row in source_reviews:
            if row["origin"] == "export":
                source = f"Supplied export {inline(row['path'])}"
            else:
                source = f"{inline(row['path'])} ({files[row['path']]:,} bytes)"
            lines.append(f"- {source} · {SURFACES[row['surface']]} · {REVIEW_STATUSES[row['status']]}. {inline(row['basis'])}")
    lines.extend(["", "## Claim evidence", ""])
    for number, finding in enumerate(review["findings"], 1):
        lines.append(f"{number}. {SURFACES[finding['surface']]} · {cite(finding['instruction'])} · {inline(finding['basis'])}")
        lines.extend(f"   - {cite(ref)}" for ref in finding["evidence"])
    lines.append("")
    return "\n".join(lines)


def render_evaluation(evaluation: dict) -> str:
    lines = ["# Evaluation plan", "", "Status: unrun.", "", f"Decision: {inline(evaluation['decision'])}", ""]
    if "blocked_by" in evaluation:
        return "\n".join([*lines, f"Needed to make a runnable plan: {inline(evaluation['blocked_by'])}", ""])
    if "affected_areas" in evaluation:
        lines.extend(["Affected areas: " + ", ".join(inline(area) for area in evaluation["affected_areas"]), ""])
    lines.extend(["## Variants", "", *(f"- **{inline(item['name'])}** · {inline(item['instructions'])}"
                                         for item in evaluation["variants"]), "", "## Tasks and scoring", ""])
    for task in evaluation["tasks"]:
        area = f" · {inline(task['area'])}" if "area" in task else ""
        lines.extend([f"- **{SURFACES[task['surface']]}**{area} · {inline(task['case'])}",
                      f"  - Rubric: {inline(task['rubric'])}", f"  - Required check: {inline(task['required_check'])}"])
        if "score" in task:
            score = task["score"]
            lines.append(f"  - Score range: 0–{score['maximum']}. Minimum gain: {score['minimum_gain']} points.")
            if "pilot_baseline" in score:
                lines.append(f"  - Pilot baseline median: {score['pilot_baseline']} points.")
    lines.extend(["", "## Run protocol", "",
                  "- Calibrate with excluded pilot runs. Make sure the scoring range leaves room for the required gain and that executable probes reject representative failures.",
                  f"- Before scored runs, register the tasks, variants, rubric, and retention rule: {inline(evaluation['retention_rule'])}",
                  f"- Run {evaluation['replicates']} fresh, isolated replicates per task and variant in the project's harness. Pin the starting revision, model, settings, tool access, task inputs, and checks. Record the exact instruction revision for each variant.",
                  "- Check transcripts or sanitized requests for instructions injected, opened, or sent. Record sources that were merely available and any unintended exposure. Capture responses and tool calls for runtime tasks using synthetic inputs.",
                  "- Give an independent grader the rubric and anonymized outputs with condition identifiers removed. Run the same executable probes on all outputs, including isolated permission and side-effect checks where relevant.",
                  "- Keep run records, artifacts, and scores in the private workspace so the inputs and executable checks can be replayed.", "",
                  "## Decision and limitations", "",
                  "- Report scores, required checks, and observed exposure per task and variant. Apply the retention rule per affected task so gains in one area cannot cancel regressions in another.",
                  "- Mark the comparison inconclusive where missing exposure, contamination, or score ceilings prevent testing the rule. Limit conclusions to the tasks and conditions tested.",
                  "- If a bundle shows a gain, run a fresh comparison that varies the rule or section on its own before attributing the gain to that passage.",
                  "- Confirm the exact final instruction set on the affected tasks when the proposed wording changes after the original trials.", ""])
    return "\n".join(lines)
