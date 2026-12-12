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
        if row.get("tasks") or row.get("variants"):
            raise AuditError("A blocked evaluation must omit tasks and variants until it has the needed inputs.")
        return {"decision": decision, "blocked_by": text_field(blocked, "evaluation blocker")}

    tasks = []
    for entry in array_value(row.get("tasks"), "evaluation tasks", limit=12):
        task = object_value(entry, "evaluation task")
        tasks.append({"surface": choice(task.get("surface"), SURFACES, "task surface"),
                      **{field: text_field(task.get(field), f"task {field}")
                         for field in ("case", "rubric", "required_check")}})
    variants = []
    for entry in array_value(row.get("variants"), "evaluation variants", limit=8):
        variant = object_value(entry, "evaluation variant")
        variants.append({field: text_field(variant.get(field), f"variant {field}") for field in ("name", "instructions")})
    if not tasks or len(variants) < 2 or len({variant["name"].casefold() for variant in variants}) != len(variants):
        raise AuditError("The evaluation needs at least one task and two distinctly named variants.")
    replicates = row.get("replicates")
    if type(replicates) is not int or not 1 <= replicates <= 20:
        raise AuditError("Evaluation replicates must be an integer from 1 to 20.")
    return {"decision": decision, "tasks": tasks, "variants": variants, "replicates": replicates,
            "retention_rule": text_field(row.get("retention_rule"), "evaluation retention rule")}


def validate_review(review: dict, snapshot: dict) -> dict:
    if type(review.get("schema")) is not int or review["schema"] != 1:
        raise AuditError("The review requires schema 1.")
    if review.get("snapshot_id") != snapshot["snapshot_id"]:
        raise AuditError("The review must name the snapshot ID it was prepared against.")
    notes = [text_field(note, "coverage note") for note in array_value(review.get("coverage_notes"), "coverage notes")]
    if not notes:
        raise AuditError("Describe what the audit screened and which claims remain unreviewed in coverage_notes.")
    findings = [validate_finding(value, snapshot["sources"], number)
                for number, value in enumerate(array_value(review.get("findings"), "findings", limit=500), 1)]
    return {"schema": 1, "snapshot_id": review["snapshot_id"], "coverage_notes": notes, "findings": findings,
            "evaluation": validate_evaluation(review.get("evaluation"))}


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
    lines = ["# AI instruction audit", "", f"Scope: {inline(inventory['target'])}", "",
             f"Snapshot: `{snapshot['snapshot_id']}`", "",
             f"The inventory contains {len(inventory['files'])} file records. Discovery identified "
             f"{len(inventory['development'])} development and {len(snapshot['runtime']['findings'])} runtime signals. "
             f"Supplied requests substantiate {observed} observations. The audit recorded {gaps} discovery gaps.", "",
             "## Review coverage", "", *(f"- {inline(note)}" for note in review["coverage_notes"]), "",
             "## Recommendations", ""]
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
             *(f"- {inline(status)}: {count}" for status, count in sorted(statuses.items())), "",
             "## Discovery gaps", ""]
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
    lines.extend(["## Variants", "", *(f"- **{inline(item['name'])}** · {inline(item['instructions'])}"
                                         for item in evaluation["variants"]), "", "## Tasks and scoring", ""])
    for task in evaluation["tasks"]:
        lines.extend([f"- **{SURFACES[task['surface']]}** · {inline(task['case'])}",
                      f"  - Rubric: {inline(task['rubric'])}", f"  - Required check: {inline(task['required_check'])}"])
    lines.extend(["", "## Run protocol", "",
                  f"- Run {evaluation['replicates']} fresh replicates per task and variant in the project's harness.",
                  "- Fix the model, settings, tool access, inputs, and executable checks across variants. Change only the instructions under study.",
                  "- Record instruction exposure and score blinded outputs. For runtime tasks, capture request roles, responses, and tool calls with synthetic inputs.",
                  "- Exercise side-effect and permission rules with isolated tools or test doubles where those rules matter.",
                  f"- Register the retention rule before running: {inline(evaluation['retention_rule'])}", ""])
    return "\n".join(lines)
