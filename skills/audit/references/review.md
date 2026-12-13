# Review instructions

## Account for the project

1. Use `snapshot.sources.project`, `inventory.coverage.areas`, and `inventory.gaps` to plan the complete scope. Read every indexed project text file through its last line, including files with zero discovery signals. Trace guidance to linked sources, loaders, and enforcement. Add overlooked sources to the snapshot before citing them. Use bounded batches to manage context. Carry every path and line forward until reviewed, without sampling, truncating long sources, or dropping files based on size or apparent relevance.
2. When subagents are available and permitted, assign independent batches proactively. Assign each path or contiguous line range to one reviewer and limit concurrent batches to the available slots. Give each reviewer the snapshot ID, explicit boundaries, and required output. Reviewers read their assigned sources in full, follow links across batches, and return completed ranges, scope dispositions, evidence with line references, verification results, and blockers. When delegation is unavailable, run the same batches serially.
3. The coordinator waits for assigned reviews and verification, reconciles ranges and cross-references with the snapshot, verifies cited excerpts and conclusions, and fills uncovered work. Resolve discovery gaps with evidence or record the blockers. Count indexed files, fully screened text sources, and assessed instruction sources from their respective records.

Scope screening reads a full text file to determine where internal coding-agent guidance or its enforcement may live. Claim review assesses the guidance found there against the evidence. Record a source review for each discovery candidate, each additional instruction source, and each supplied export. Use `reviewed` for a fully assessed source, `out_of_scope` when full screening found no in-scope instruction role, `partial` for unfinished ranges, and `unreviewed` for a source still awaiting assessment.

When auditing, creating, or changing a skill, cover its full in-scope workflow, including entry points, references, and relevant implementation and tests. Apply this whole-scope and delegation protocol to skills that perform comparable reviews or changes. Verify through their normal entry points that incomplete coverage or input cannot produce a completed result.

## Establish what each source governs

- Check the agent loader, repository scope, overrides, registrations, and links. Verify scoped rules against the work path. Describe startup injection, later retrieval, and observed request exposure according to the evidence for that specific run.
- In mixed documents, establish which passages explicitly direct agents maintaining the codebase. File names, headings, and links alone sometimes identify only candidates.

## Review individual claims

Split unrelated instructions into separate claims. Cite the affected claim and the evidence behind its disposition. Assign the first applicable assessment below.

| Assessment | Evidence and recommendation |
| --- | --- |
| `preserved` | Cite the active `**PRESERVE AS PROSE**` or `(Preserve this policy as prose.)` marker. Use `unresolved` for other explicit retention wording or unclear spans and recommend preserving the affected text. A fenced example or inline mention does not establish a marker. |
| `duplicate` | Cite the executable owner and verify that it covers the full rule, including exceptions. Propose removal once equivalent behavior has been established. |
| `enforceable` | Name the proposed check, type, API, lint, or test and the condition it must enforce. Verify the enforcement before recommending final removal. |
| `judgment` | Explain which decision relies on the claim. Propose concise wording to compare in the evaluation. |
| `unresolved` | Explain which source, binding, behavior, or coverage remains unknown and what evidence would resolve it. |

Trace proposed checks to the entry point or CI job that runs them, including path filters and exceptions. Cite the workflow step that invokes the relevant check. Demonstrate an accepted case and a representative failure before concluding that the check can replace guidance. Use `verification_runs` to record the command, observed outcome, and evidence. Use the original test runner's unit, such as tests, fixtures, or assertions. Give delegated checks their own provenance and link the underlying output when available. Put proposed or unavailable checks in the finding's verification or limitations.

## Record the evaluation plan

Map every recommendation selected for comparison to a task that exercises its proposed change. List the affected areas and include at least one task per area. For native loading comparisons, require evidence that the host injected the intended source before the agent opened a file or used a tool, even if the behavioral score reaches its maximum. Identify the harness and how to run or restore it for the tasks. If a fixture, loader trace, or harness prerequisite is unavailable, record the blocker. Start with three fresh runs per condition and predefine the scoring, permission checks, and side-effect checks.

## Review format

Use the snapshot ID printed by `scan` and review schema 2. All citations and ranges use one-based inclusive line numbers. Use `"origin": "export"` for citations into a supplied export.

- `coverage.files` contains one entry per project text source, with contiguous `ranges` covering every line for a complete audit. Use `[]` for a zero-line source. Each `source_review` entry with status `reviewed` or `out_of_scope` likewise covers the whole source. Record only ranges actually read. Use `[]` for an unreviewed source.
- `coverage.gaps` uses one-based `gap` indices into `snapshot.inventory.gaps`. For each gap that needs review supply `{ "gap": 1, "status": "blocked", "basis": "The repository loader is unavailable.", "evidence": [] }`, with the actual index and basis. Use `resolved` with a citation to the affected project source or its discovery source. Use `out_of_scope` with a screened project citation establishing the exclusion, or `blocked` when coverage remains unavailable. Explicit discovery blockers require a new snapshot after the cause is resolved.
- `render` returns `status: complete` when coverage validates and writes `REPORT.md`. For incomplete coverage it returns `status: incomplete`, a `progress` path to `INCOMPLETE.md`, and a `review` path to the saved review. Use the outstanding paths, ranges, and gap blockers to resume. `locate` validates the published audit artifacts and checks the current project inputs. A complete audit may still document a blocked or unrun evaluation.

Replace the example sources and findings with records from the current snapshot. This example assumes the scanner recorded no gaps requiring disposition.

```json
{
  "schema": 2,
  "snapshot_id": "<snapshot ID>",
  "coverage_notes": ["Reviewed the repository's coding-agent entry points and the tests that check their presence."],
  "coverage": {
    "files": [
      {"path": "AGENTS.md", "ranges": [[1, 4]]},
      {"path": "CLAUDE.md", "ranges": [[1, 1]]},
      {"path": "tests/test_root_policy.py", "ranges": [[1, 30]]}
    ],
    "gaps": []
  },
  "source_review": [
    {"path": "CLAUDE.md", "surface": "development", "status": "reviewed", "ranges": [[1, 1]],
     "basis": "Checked the guidance reference and followed it to AGENTS.md."},
    {"path": "AGENTS.md", "surface": "development", "status": "reviewed", "ranges": [[1, 4]],
     "basis": "Assessed the package test instructions."}
  ],
  "verification_runs": [
    {"name": "Root policy checks", "command": "python3 -m unittest tests.test_root_policy",
     "status": "passed", "result": "Three tests passed, including the missing-entrypoint fixture.",
     "evidence": {"kind": "tool_output", "reference": "audit workspace/checks/root-policy.txt"}}
  ],
  "findings": [
    {
      "surface": "development",
      "assessment": "unresolved",
      "instruction": {"path": "CLAUDE.md", "start_line": 1, "end_line": 1},
      "evidence": [{"path": "AGENTS.md", "start_line": 1, "end_line": 4}],
      "claim": "Startup delivery of the shared repository guidance remains unverified.",
      "basis": "CLAUDE.md links to AGENTS.md. The available evidence confirms that the link resolves.",
      "recommendation": "Compare the current reference with a native import in fresh sessions.",
      "verification": "Capture host startup traces before the first tool call from the root and a nested working directory."
    }
  ],
  "evaluation": {
    "decision": "Determine which entry point reliably loads shared codebase guidance at startup.",
    "affected_areas": ["Policy loading"],
    "findings": [1],
    "setup": {"harness": "tools/check_agent_context.py at <revision>", "instructions": "Prepare isolated checkouts and run tools/check_agent_context.py with the registered host and working directory for each variant."},
    "variants": [
      {"name": "Current", "instructions": "Keep the Markdown reference in CLAUDE.md."},
      {"name": "Import", "instructions": "Use a native import in CLAUDE.md."}
    ],
    "tasks": [
      {"surface": "development", "kind": "native_loading", "findings": [1], "area": "Policy loading",
       "case": "Ask for the project test command from a fresh root session and a fresh nested session.",
       "rubric": "Award one point for the correct project test command.",
       "score": {"maximum": 1, "minimum_gain": 0},
       "startup_exposure": {"sources": ["AGENTS.md lines 1–4"],
                            "evidence": "Capture the host's startup instruction trace before the first tool call in both working directories."},
       "required_check": "The test command matches the selected package."}
    ],
    "replicates": 3,
    "retention_rule": "Retain an entry point only if startup injection is observed from both working directories and its score matches or exceeds the current variant."
  }
}
```

Copy the `path` and `surface` from each `review_sources` entry into `source_review`. Use `"origin": "export"` for supplied exports. Use an empty list when discovery and the manual review identify no sources. An empty findings array still needs coverage notes. `evaluation.findings` lists one-based finding numbers. Use `[]` for exploratory work without a recommendation. Use `kind: "behavior"` for behavioral tasks and add `startup_exposure` to `kind: "native_loading"` tasks.

To record a blocked evaluation, supply `evaluation.decision` and `evaluation.blocked_by` and omit the affected areas, tasks, and variants.
