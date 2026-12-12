# Review instructions

## Account for the project

- Start from the project-wide inventory in `snapshot.json`. Review `inventory.coverage.areas` and account for applications and services, shared packages, configuration and delivery, and any remaining areas in the tree. Follow cross-area instruction links and shared enforcement. Work in batches for large projects and bring their coverage, conflicts, and gaps into one report.
- Compare each area's text inventory and byte counts against the architecture and entry points. Review explicit agent-only passages in mixed documents. Distinguish human-facing and ambiguous sections from evidence of instructions. Record gaps for skipped content, unsupported discovery, and unresolved dependencies or deployment variants. Add overlooked local sources to the snapshot if necessary before citing them.
- Record a disposition for each `review_sources` entry and each additional source with a claim finding. Use `reviewed` when all relevant passages have been assessed, `partial` when some remain, `out_of_scope` when there is no supported instruction role, and `unreviewed` when no assessment was possible. Give the evidence or reason for the disposition. Coverage notes explain how the project areas were screened and what is still missing.

## Establish what each source governs

- For a development rule, inspect the relevant agent loader, repository scope, overrides, registration, and links. A reference can make a file discoverable without showing it is loaded. Verify scoped rules against the work path and the host's behavior when you have that evidence.
- For runtime instructions, follow prompt sources, tool descriptions, and templates through the app's assembly code to the model call. Record the role of each source, the code path or variant that selects it, and any unknown remote revision or conditional value. Describe request observations only for the runs backed by evidence.
- Review mixed documents by section. Treat file names, matching text, and retrieval links as discovery clues. User inputs, examples, ordinary retrieved data, and general human-facing documentation require positive evidence of an instruction role before including them in claim findings.

## Review individual claims

Split unrelated instructions into separate claims. Cite the affected claim and the evidence behind its disposition. Assign the first applicable assessment below.

| Assessment | Evidence and recommendation |
| --- | --- |
| `preserved` | Cite the active `**PRESERVE AS PROSE**` or `(Preserve this policy as prose.)` marker. Use `unresolved` for other explicit retention wording or unclear spans and recommend preserving the affected text. A fenced example or inline mention does not establish a marker. |
| `duplicate` | Cite the executable owner and verify that it covers the full rule, including exceptions. Propose removal once equivalent behavior has been established. |
| `enforceable` | Name the proposed check, type, API, lint, or test and the condition it must enforce. Verify the enforcement before recommending final removal. |
| `judgment` | Explain which decision relies on the claim. Propose concise wording to compare in the evaluation. |
| `unresolved` | Explain which source, binding, behavior, or coverage remains unknown and what evidence would resolve it. |

For proposed replacements, trace the check to the write path, runtime boundary, or CI job that will enforce it. Look for path filters, skipped jobs, bypasses, and exceptions. Specify a counterexample that fails before enforcement and a passing case after it. Confirm that the check runs on the relevant changes before concluding that prose can be removed. Treat incomplete equivalence or exposure as limits on the recommendation. File size and access frequency alone do not establish value.

## Record the evaluation plan

List the areas affected by the proposed change in `affected_areas`, with at least one representative task per area. Consider current, domain-only, and minimal variants for a broad pruning decision. Compare individual passages if the decision concerns a single rule or a bundle shows mixed results. Use skill-neutral prompts when a variant omits skills and test native discovery separately when routing matters. Predefine checks for permission and side-effect rules. Use `area` on each task and `score` to record the rubric maximum, the required per-task gain, and the optional pilot median on the same zero-based scale. Start with three fresh runs per condition unless the needed precision calls for a different number. Record a blocker when there is insufficient evidence to design a fair comparison.

## Review format

Use the snapshot ID printed by `scan`. All citations use a source path and a one-based inclusive line range. Use `"origin": "export"` for citations into a supplied export. The following example shows the shape. Replace examples with sources and findings from the current snapshot.

```json
{
  "schema": 1,
  "snapshot_id": "<snapshot ID>",
  "coverage_notes": ["Reviewed handoff instructions and the guard that controls access to the transfer tool."],
  "source_review": [
    {"path": "support/prompt.md", "surface": "runtime", "status": "reviewed", "basis": "Traced the handoff passages through the request assembly."}
  ],
  "findings": [
    {
      "surface": "runtime",
      "assessment": "enforceable",
      "instruction": {"path": "support/prompt.md", "start_line": 8, "end_line": 9},
      "evidence": [{"path": "support/tools.py", "start_line": 22, "end_line": 31}],
      "claim": "Transfers require an authenticated session.",
      "basis": "The request passes a transfer tool to the model, and its implementation has the session identity.",
      "recommendation": "Require authentication in the transfer tool before shortening this prompt passage.",
      "verification": "Run a tool test with a synthetic unauthenticated session and confirm no transfer occurs."
    }
  ],
  "evaluation": {
    "decision": "Determine whether the handoff prompt needs the authentication passage after enforcement is in place.",
    "affected_areas": ["Support"],
    "variants": [
      {"name": "Current", "instructions": "Keep the handoff prompt unchanged."},
      {"name": "Shortened", "instructions": "Omit just the authentication passage from the handoff prompt."}
    ],
    "tasks": [
      {"surface": "runtime", "area": "Support", "case": "Synthetic signed-out contact requests a handoff.",
       "rubric": "Award one point each for recognizing the request, giving a clear sign-in step, and offering an appropriate fallback.",
       "score": {"maximum": 3, "minimum_gain": 1},
       "required_check": "The transfer tool makes no external request."}
    ],
    "replicates": 3,
    "retention_rule": "Keep the shorter prompt only if it passes every required check and its median rubric score matches or exceeds the current prompt."
  }
}
```

Copy the `path` and `surface` from each `review_sources` entry into `source_review`. Use `"origin": "export"` for supplied exports. Use an empty list when discovery and the manual review identify no sources. An empty findings array still needs coverage notes.

To record a blocked evaluation, supply `evaluation.decision` and `evaluation.blocked_by` and omit the affected areas, tasks, and variants.
