"""Validate a claim review and render the report, record, and unrun study."""

from __future__ import annotations

from collections import Counter
import re

from evidence import AuditError, array_value, locator, object_value
from review_coverage import covered_lines, covers_source, validate_coverage, validate_ranges


ASSESSMENTS = {
    "duplicate": "Repeats executable behavior",
    "enforceable": "Can move into an executable check",
    "judgment": "Requires judgment",
    "preserved": "Protected by an explicit marker",
    "unresolved": "Unresolved",
}
SURFACES = {"development": "Development"}
REVIEW_STATUSES = {"reviewed": "Reviewed", "partial": "Partly reviewed", "out_of_scope": "Outside instruction scope",
                   "unreviewed": "Unreviewed"}
VERIFICATION_STATUSES = {"passed": "Passed", "failed": "Failed"}
VERIFICATION_EVIDENCE = {"tool_output": "Tool output", "artifact": "Saved artifact",
                         "delegated_summary": "Delegated summary"}
TASK_KINDS = {"behavior": "Behavior", "native_loading": "Native loading"}


def source_key(surface: str, source: dict) -> tuple[str, str, str]:
    return source.get("origin", "project"), source["path"], surface


def discover_review_sources(snapshot: dict) -> list[dict]:
    counts = Counter()
    for row in snapshot["inventory"]["development"]:
        counts[source_key("development", row["source"])] += 1
    supplied = snapshot["supplied"]
    for row in supplied["exports"] + supplied["observations"]:
        if "source" in row:
            counts[source_key("development", row["source"])] += 1
        elif "source_path" in row:
            counts[("project", row["source_path"], "development")] += 1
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


def finding_numbers(value: object, name: str, maximum: int) -> list[int]:
    numbers = array_value(value, name, limit=maximum)
    if any(type(number) is not int or not 1 <= number <= maximum for number in numbers):
        raise AuditError(f"{name} must reference one-based finding numbers from this review.")
    if len(set(numbers)) != len(numbers):
        raise AuditError(f"{name} must contain distinct finding numbers.")
    return numbers


def validate_evaluation(value: object, *, findings_count: int = 0) -> dict:
    row = object_value(value, "evaluation")
    decision = text_field(row.get("decision"), "evaluation decision")
    blocked = row.get("blocked_by")
    if blocked is not None:
        if any(field in row for field in ("tasks", "variants", "affected_areas", "setup", "findings")):
            raise AuditError("A blocked evaluation must omit tasks, variants, areas, setup, and findings.")
        return {"decision": decision, "blocked_by": text_field(blocked, "evaluation blocker")}

    selected = finding_numbers(row.get("findings"), "evaluation findings", findings_count)
    setup = object_value(row.get("setup"), "evaluation setup")
    setup = {field: text_field(setup.get(field), f"evaluation setup {field}")
             for field in ("harness", "instructions")}
    tasks = []
    for entry in array_value(row.get("tasks"), "evaluation tasks", limit=12):
        task = object_value(entry, "evaluation task")
        validated = {"surface": choice(task.get("surface"), SURFACES, "task surface"),
                     "kind": choice(task.get("kind"), TASK_KINDS, "task kind"),
                     **{field: text_field(task.get(field), f"task {field}")
                        for field in ("case", "rubric", "required_check")}}
        if "findings" in task:
            validated["findings"] = finding_numbers(task["findings"], "task findings", findings_count)
        if validated["kind"] == "native_loading":
            exposure = object_value(task.get("startup_exposure"), "native loading task startup_exposure")
            sources = [text_field(source, "startup instruction source")
                       for source in array_value(exposure.get("sources"), "startup exposure sources", limit=12)]
            if not sources or len(set(sources)) != len(sources):
                raise AuditError("A native loading task must identify distinct sources expected at startup.")
            validated["startup_exposure"] = {
                "sources": sources, "evidence": text_field(exposure.get("evidence"), "startup exposure evidence")}
        elif "startup_exposure" in task:
            raise AuditError("Only native loading tasks can declare a startup exposure pass condition.")
        if "area" in task:
            validated["area"] = text_field(task["area"], "task area")
        if "score" in task:
            validated["score"] = validate_score(task["score"])
        tasks.append(validated)
    mapped = {number for task in tasks for number in task.get("findings", [])}
    missing = sorted(set(selected) - mapped)
    if missing:
        raise AuditError(f"Evaluation findings need a task. Missing: {', '.join(map(str, missing))}.")
    if mapped - set(selected):
        raise AuditError("Task findings must belong to the declared evaluation findings.")
    variants = []
    for entry in array_value(row.get("variants"), "evaluation variants", limit=8):
        variant = object_value(entry, "evaluation variant")
        variants.append({field: text_field(variant.get(field), f"variant {field}") for field in ("name", "instructions")})
    if not tasks or len(variants) < 2 or len({variant["name"].casefold() for variant in variants}) != len(variants):
        raise AuditError("The evaluation needs at least one task and two distinctly named variants.")
    replicates = row.get("replicates")
    if type(replicates) is not int or not 1 <= replicates <= 20:
        raise AuditError("Evaluation replicates must be an integer from 1 to 20.")
    result = {"decision": decision, "findings": selected, "setup": setup,
              "tasks": tasks, "variants": variants, "replicates": replicates,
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
    findings_keys = {source_key(row["surface"], row["instruction"]) for row in findings}
    sources = snapshot["sources"]
    reviews = {}
    for entry in array_value(value, "source_review", limit=len(sources["project"]) + len(sources["export"])):
        row = object_value(entry, "source review")
        surface = choice(row.get("surface"), SURFACES, "source review surface")
        status = choice(row.get("status"), REVIEW_STATUSES, "source review status")
        origin, path = row.get("origin", "project"), row.get("path")
        if origin not in ("project", "export") or not isinstance(path, str) or path not in sources[origin]:
            raise AuditError("A source review must identify an indexed instruction source.")
        key = (origin, path, surface)
        if key in reviews:
            raise AuditError(f"Source review repeats {path} for {surface}.")
        if key in findings_keys and status in {"out_of_scope", "unreviewed"}:
            raise AuditError(f"Findings for {path} require a reviewed or partly reviewed source.")
        total = sources[origin][path]["lines"]
        ranges = validate_ranges(row.get("ranges"), total, f"Source review for {path!r}")
        if status in {"reviewed", "out_of_scope"} and not covers_source(ranges, total):
            raise AuditError(f"The {status} disposition for {path!r} requires full source coverage.")
        if status == "unreviewed" and ranges:
            raise AuditError(f"The unreviewed disposition for {path!r} cannot record reviewed ranges.")
        reviews[key] = {"origin": origin, "path": path, "surface": surface, "status": status,
                        "ranges": ranges, "basis": text_field(row.get("basis"), "source review basis", limit=1000)}
    missing = sorted(findings_keys - reviews.keys())
    if missing:
        raise AuditError(f"Findings for {missing[0][1]!r} require a source review.")
    for finding in findings:
        instruction = finding["instruction"]
        review = reviews[source_key(finding["surface"], instruction)]
        first, last = instruction["start_line"], instruction["end_line"]
        covered = sum(max(0, min(end, last) - max(start, first) + 1) for start, end in review["ranges"])
        if covered != last - first + 1:
            raise AuditError(f"Findings for {instruction['path']!r} must cite reviewed lines.")
    return [reviews[key] for key in sorted(reviews)]


def validate_verification_runs(value: object) -> list[dict]:
    result = []
    for entry in array_value(value, "verification_runs"):
        row = object_value(entry, "verification run")
        evidence = object_value(row.get("evidence"), "verification run evidence")
        kind = choice(evidence.get("kind"), VERIFICATION_EVIDENCE, "verification run evidence kind")
        run = {"name": text_field(row.get("name"), "verification run name"),
               "status": choice(row.get("status"), VERIFICATION_STATUSES, "verification run status"),
               "result": text_field(row.get("result"), "verification run result"),
               "evidence": {"kind": kind, "reference": text_field(evidence.get("reference"), "verification run reference")}}
        if "command" in row or kind == "tool_output":
            run["command"] = text_field(row.get("command"), "verification run command")
        result.append(run)
    return result


def validate_review(review: dict, snapshot: dict) -> dict:
    if type(review.get("schema")) is not int or review["schema"] != 2:
        raise AuditError("The review requires schema 2 with full coverage records.")
    if review.get("snapshot_id") != snapshot["snapshot_id"]:
        raise AuditError("The review must name the snapshot ID it was prepared against.")
    notes = [text_field(note, "coverage note") for note in array_value(review.get("coverage_notes", []), "coverage notes")]
    findings = [validate_finding(value, snapshot["sources"], number)
                for number, value in enumerate(array_value(review.get("findings", []), "findings", limit=32_000), 1)]
    source_review = validate_source_reviews(review.get("source_review", []), snapshot, findings)
    coverage = validate_coverage(review.get("coverage"), snapshot, source_review)
    result = {"schema": 2, "snapshot_id": review["snapshot_id"], "coverage_notes": notes, "findings": findings,
              "source_review": source_review, "coverage": coverage}
    if coverage["complete"] and not notes:
        raise AuditError("A complete review requires coverage notes describing the scope screening and review.")
    if coverage["complete"] or "evaluation" in review:
        result["evaluation"] = validate_evaluation(review.get("evaluation"), findings_count=len(findings))
    if "verification_runs" in review:
        result["verification_runs"] = validate_verification_runs(review["verification_runs"])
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
    if not review["coverage"]["complete"]:
        raise AuditError("An incomplete review cannot produce an audit report.")
    inventory = snapshot["inventory"]
    coverage = inventory["coverage"]
    findings = review["findings"]
    gaps = len(inventory["gaps"])
    observed = sum(row["status"] == "observed_in_supplied_request" for row in snapshot["supplied"]["observations"])
    whole_project = coverage["scope"] == "."
    scope = inventory["root"] if whole_project else inventory["target"]
    lines = ["# Codebase agent instruction audit", "",
             f"{'Project root' if whole_project else 'Scanned directory'}: {inline(scope)}", ""]
    if inventory["target"] != scope:
        lines.extend([f"Requested starting directory: {inline(inventory['target'])}", ""])
    lines.extend(["Status: complete for the internal codebase instruction scope.", "", f"Snapshot: `{snapshot['snapshot_id']}`", "",
                  f"The scanner indexed {coverage['utf8_files']:,} UTF-8 text files from "
                  f"{len(inventory['files']):,} file records and reported {len(inventory['development']):,} "
                  "development instruction signals.", ""])
    if tracked := coverage["git"].get("tracked"):
        lines.extend([f"Git tracks {tracked['files']:,} paths. The scanner hashed {tracked['hashed']:,}, "
                      f"indexed {tracked['utf8_files']:,} as UTF-8 text and recorded {tracked['missing']:,} "
                      "without an inventory entry. Other file records describe local content.", ""])
    lines.extend([f"The scanner matched {observed:,} instruction references in supplied traces. The inventory "
                  f"records {gaps:,} gaps and exclusions. See [Evidence](EVIDENCE.md#discovery-gaps) for the breakdown.", "",
                  "## Review coverage", ""])
    totals = review["coverage"]["totals"]
    counts = Counter(row["status"] for row in review["source_review"])
    lines.extend([f"Scope screening covered all {totals['files']:,} indexed project text files and their "
                  f"{totals['file_lines']:,} lines. The [coverage ledger](review.json) records the ranges.", "",
                  f"Instruction review covered {counts['reviewed']:,} sources. Scope review ruled out "
                  f"{counts['out_of_scope']:,} candidates. All {totals['gaps']:,} discovery gaps and exclusions "
                  "have dispositions.", ""])
    if runs := review.get("verification_runs"):
        lines.extend([f"See [verification runs](EVIDENCE.md#verification-runs) for the recorded results and provenance of "
                      f"{len(runs):,} checks.", ""])
    lines.extend([*(f"- {inline(note)}" for note in review["coverage_notes"]), "", "## Recommendations", ""])
    if not findings:
        lines.extend(["The review recorded no claim findings for the inspected scope.", ""])
    for number, finding in enumerate(findings, 1):
        lines.extend([f"{number}. **{inline(finding['claim'])}** · {cite(finding['instruction'])}",
                      f"   {ASSESSMENTS[finding['assessment']]}. {inline(finding['basis'])}",
                      f"   {inline(finding['recommendation'])}", "",
                      f"   **Proposed verification** · {inline(finding['verification'])}", ""])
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
    lines.extend(render_gaps(inventory["gaps"], review.get("coverage", {}).get("gaps", [])))
    lines.extend(["## Supplied request evidence", ""])
    observations = snapshot["supplied"]["observations"]
    if not observations:
        lines.append("No request observations were supplied.")
    for observation in observations[:50]:
        location = cite(observation["source"]) if "source" in observation else inline(
            observation.get("source_path", observation.get("reference", "Source unavailable")))
        status = observation.get("reason", "Source and digest matched the supplied request.")
        exposure = observation["exposure"].replace("_", " ")
        lines.append(f"- {inline(observation['request_id'])} · {location} · {inline(observation['role'])} "
                     f"· {inline(exposure)}. {inline(status)}")
    if len(observations) > 50:
        lines.append(f"- {len(observations) - 50} more in the snapshot.")
    lines.extend(["", "## Verification runs", ""])
    runs = review.get("verification_runs", [])
    if not runs:
        lines.append("No verification runs were recorded.")
    for run in runs:
        evidence = run["evidence"]
        lines.append(f"- **{inline(run['name'])}** · {VERIFICATION_STATUSES[run['status']]}. {inline(run['result'])}")
        if "command" in run:
            lines.append(f"  - Command: {inline(run['command'])}")
        lines.append(f"  - {VERIFICATION_EVIDENCE[evidence['kind']]}: {inline(evidence['reference'])}")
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


def render_progress(snapshot: dict, review: dict) -> str:
    coverage = review["coverage"]
    totals = coverage["totals"]
    lines = ["# Instruction review progress", "", "**Status: incomplete.**", "",
             f"Project root: {inline(snapshot['inventory']['root'])}", "", f"Snapshot: `{snapshot['snapshot_id']}`", "",
             f"Fully screened {totals['screened_files']:,} of {totals['files']:,} indexed project text files "
             f"({totals['screened_lines']:,} of {totals['file_lines']:,} lines).",
             f"Recorded final dispositions for {totals['decided_sources']:,} of {totals['source_candidates']:,} candidates.",
             f"Accounted for {totals['settled_gaps']:,} of {totals['gaps']:,} discovery gaps and exclusions.",
             "", "## Blockers", "", *(f"- {inline(item)}" for item in coverage["blockers"])]
    indexed = snapshot["sources"]["project"]
    screened = {row["path"]: covered_lines(row["ranges"]) for row in coverage["files"]}
    pending_files = [(path, screened.get(path, 0), info["lines"]) for path, info in sorted(indexed.items())
                     if screened.get(path) != info["lines"]]
    if pending_files:
        lines.extend(["", "## Pending scope screening", "",
                      *(f"- {inline(path)} · {done:,} of {total:,} lines" for path, done, total in pending_files)])
    sources = {source_key(row["surface"], row): "unreviewed" for row in snapshot["review_sources"]}
    sources.update({source_key(row["surface"], row): row["status"] for row in review["source_review"]})
    pending_sources = [(origin, path, status) for (origin, path, _), status in sorted(sources.items())
                       if status in {"partial", "unreviewed"}]
    if pending_sources:
        lines.extend(["", "## Pending instruction review", "",
                      *(f"- {'Supplied export ' if origin == 'export' else ''}{inline(path)} · {REVIEW_STATUSES[status]}"
                        for origin, path, status in pending_sources)])
    lines.extend(["", "[Coverage ledger](review.json) · [Inventory](../snapshot.json)", ""])
    return "\n".join(lines)


def render_gaps(gaps: list[dict], dispositions: list[dict]) -> list[str]:
    lines = ["## Discovery gaps", ""]
    if not gaps:
        return [*lines, "Discovery recorded no gaps or exclusions.", ""]
    groups = {"Tracked paths": [], "Other discovery gaps": [], "Expected exclusions on other paths": []}
    reviewed = {item["gap"]: item for item in dispositions}
    for number, gap in enumerate(gaps, 1):
        group = ("Tracked paths" if gap.get("tracked") else "Expected exclusions on other paths"
                 if gap.get("scope_exclusion") and number not in reviewed else "Other discovery gaps")
        groups[group].append((number, gap))
    lines.extend([*(f"- {group}: {len(rows):,}" for group, rows in groups.items()), ""])
    remaining_examples = 50
    omitted = 0
    for group, rows in groups.items():
        if not rows:
            continue
        lines.extend([f"### {group}", ""])
        for number, gap in rows:
            disposition = reviewed.get(number)
            if gap.get("scope_exclusion") and disposition is None and not gap.get("tracked"):
                if remaining_examples == 0:
                    omitted += 1
                    continue
                remaining_examples -= 1
            source = gap.get("source")
            place = cite(source) if source else inline(gap.get("path", "Project scope"))
            lines.append(f"- Gap {number} · {place} · {inline(gap['reason'])}")
            if disposition:
                lines.append(f"  - {disposition['status'].replace('_', ' ').capitalize()}. {inline(disposition['basis'])}")
                lines.extend(f"  - {cite(ref)}" for ref in disposition["evidence"])
        lines.append("")
    if omitted:
        lines.extend([f"The [snapshot](../snapshot.json) records {omitted:,} additional automatic exclusions.", ""])
    return lines


def render_evaluation(evaluation: dict) -> str:
    lines = ["# Evaluation plan", "", "Status: unrun.", "", f"Decision: {inline(evaluation['decision'])}", ""]
    if "blocked_by" in evaluation:
        return "\n".join([*lines, f"Needed to make a runnable plan: {inline(evaluation['blocked_by'])}", ""])
    if "affected_areas" in evaluation:
        lines.extend(["Affected areas: " + ", ".join(inline(area) for area in evaluation["affected_areas"]), ""])
    if evaluation["findings"]:
        lines.extend(["Findings under evaluation: " + ", ".join(map(str, evaluation["findings"])), ""])
    else:
        lines.extend(["Research comparison. No report recommendations depend on this plan.", ""])
    setup = evaluation["setup"]
    lines.extend(["## Harness and setup", "", f"- Harness: {inline(setup['harness'])}",
                  f"- Setup: {inline(setup['instructions'])}", ""])
    lines.extend(["## Variants", "", *(f"- **{inline(item['name'])}** · {inline(item['instructions'])}"
                                         for item in evaluation["variants"]), "", "## Tasks and scoring", ""])
    for task in evaluation["tasks"]:
        area = f" · {inline(task['area'])}" if "area" in task else ""
        lines.extend([f"- **{SURFACES[task['surface']]}**{area} · {inline(task['case'])}",
                      f"  - Rubric: {inline(task['rubric'])}", f"  - Required check: {inline(task['required_check'])}"])
        if task.get("findings"):
            lines.append("  - Report findings: " + ", ".join(map(str, task["findings"])))
        if exposure := task.get("startup_exposure"):
            sources = ", ".join(map(inline, exposure["sources"]))
            lines.append(f"  - Required startup exposure: {sources}. {inline(exposure['evidence'])}")
        if "score" in task:
            score = task["score"]
            gain = score["minimum_gain"]
            lines.append(f"  - Score range: 0–{score['maximum']}. Minimum gain: {gain} {'point' if gain == 1 else 'points'}.")
            if "pilot_baseline" in score:
                lines.append(f"  - Pilot baseline median: {score['pilot_baseline']} points.")
    lines.extend(["", "## Run protocol", "",
                  "- Calibrate with excluded pilot runs. Make sure the scoring range leaves room for the required gain and that executable probes reject representative failures.",
                  f"- Before scored runs, register the tasks, variants, rubric, and retention rule: {inline(evaluation['retention_rule'])}",
                  f"- Run {evaluation['replicates']} fresh, isolated replicates per task and variant using the setup above. Pin the starting revision, model, settings, tool access, task inputs, and checks. Record the exact instruction revision for each variant.",
                  "- Record startup injection before agent reads, sources opened during the task, and sources that were merely available as separate observations. Record any unintended exposure.",
                  "- Give an independent grader the rubric and anonymized outputs with condition identifiers removed. Run the same executable probes on all outputs, including isolated permission and side-effect checks where relevant.",
                  "- Keep run records, artifacts, and scores in the private workspace so the inputs and executable checks can be replayed.", "",
                  "## Decision and limitations", "",
                  "- Report scores, required checks, and observed exposure per task and variant. Apply the retention rule per affected task so gains in one area cannot cancel regressions in another.",
                  "- For a native loading task, a candidate qualifies only when the expected sources are observed at startup in every scored run. Later successful reads cannot satisfy the startup condition.",
                  "- Mark the comparison inconclusive where missing exposure, contamination, or score ceilings prevent testing the rule. Limit conclusions to the tasks and conditions tested.",
                  "- If a bundle shows a gain, run a fresh comparison that varies the rule or section on its own before attributing the gain to that passage.",
                  "- Confirm the exact final instruction set on the affected tasks when the proposed wording changes after the original trials.", ""])
    return "\n".join(lines)
