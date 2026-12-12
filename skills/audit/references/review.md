# Review instructions

## Account for the project

- Use `inventory.coverage.areas` in `snapshot.json` to check the places where codebase guidance or enforcement can live. Follow links across areas and record relevant skipped paths, unavailable loaders, and unresolved scope. Add overlooked sources to the snapshot before citing them.
- Record a disposition for each `review_sources` entry and each additional source with a claim finding. Use `reviewed` after assessing all relevant passages, `partial` when some remain, `out_of_scope` when no internal coding-agent instruction role is established, and `unreviewed` when assessment was unavailable. Give the evidence or reason for the disposition. Cite disposition totals for assessed sources and inventory totals for file indexing.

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

Use the snapshot ID printed by `scan`. All citations use a source path and a one-based inclusive line range. Use `"origin": "export"` for citations into a supplied export. The following example shows the shape. Replace examples with sources and findings from the current snapshot.

```json
{
  "schema": 1,
  "snapshot_id": "<snapshot ID>",
  "coverage_notes": ["Reviewed the repository's coding-agent entry points and the tests that check their presence."],
  "source_review": [
    {"path": "CLAUDE.md", "surface": "development", "status": "reviewed", "basis": "Checked the guidance reference and followed it to AGENTS.md."},
    {"path": "AGENTS.md", "surface": "development", "status": "reviewed", "basis": "Assessed the package test instructions."}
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
