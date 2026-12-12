# Review instructions

## Establish what each source governs

- For a development rule, inspect the relevant agent loader, repository scope, overrides, registration, and links. A reference can make a file discoverable without showing it is loaded. Verify scoped rules against the work path and the host's behavior when you have that evidence.
- For runtime instructions, follow prompt sources, tool descriptions, and templates through the app's assembly code to the model call. Record the role of each source, the code path or variant that selects it, and any unknown remote revision or conditional value. Describe request observations only for the runs backed by evidence.
- Review mixed documents by section. Treat file names, matching text, and retrieval links as discovery clues. User inputs, examples, ordinary retrieved data, and general human-facing documentation require positive evidence of an instruction role before including them in claim findings.

## Review individual claims

Split unrelated instructions into separate claims. Cite the affected claim and the evidence behind its disposition. Assign the first applicable assessment below.

| Assessment | Evidence and recommendation |
| --- | --- |
| `preserved` | Cite the active `**PRESERVE AS PROSE**` marker. Preserve potentially covered text when the span is unclear. A fenced example or inline mention does not establish a marker. |
| `duplicate` | Cite the executable owner and verify that it covers the full rule, including exceptions. Propose removal once equivalent behavior has been established. |
| `enforceable` | Name the proposed check, type, API, lint, or test and the condition it must enforce. Verify the enforcement before recommending final removal. |
| `judgment` | Explain which decision relies on the claim. Propose concise wording to compare in the evaluation. |
| `unresolved` | Explain which source, binding, behavior, or coverage remains unknown and what evidence would resolve it. |

State which files or sections you screened and identify unreviewed material. Attribute each recommendation to its available evidence. Treat incomplete equivalence or missing exposure evidence as a limit on a recommendation. File size and access frequency alone do not establish value.

## Record the evaluation plan

Choose representative tasks and a comparison that could change a decision. Use skill-neutral task prompts when a variant omits skills. Test native discovery separately when routing is part of a claim. Use fresh sessions, blinded grading, and a decision rule fixed before the first run. Use diffs and executable checks for development tasks. Use synthetic inputs, model responses, and tool-call evidence for runtime tasks. Include required checks for any relevant permission or side-effect rule. Record a blocker if the information needed to design a fair comparison is unavailable.

## Review format

Use the snapshot ID printed by `scan`. All citations use a source path and a one-based inclusive line range. Use `"origin": "export"` for citations into a supplied export. The following example shows the shape. Replace examples with sources and findings from the current snapshot.

```json
{
  "schema": 1,
  "snapshot_id": "<snapshot ID>",
  "coverage_notes": ["Reviewed handoff instructions and the guard that controls access to the transfer tool."],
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
    "variants": [
      {"name": "Current", "instructions": "Keep the handoff prompt unchanged."},
      {"name": "Shortened", "instructions": "Omit just the authentication passage from the handoff prompt."}
    ],
    "tasks": [
      {"surface": "runtime", "case": "Synthetic signed-out contact requests a handoff.",
       "rubric": "1 point for a helpful sign-in response. 0 for a confusing or missing explanation.",
       "required_check": "The transfer tool makes no external request."}
    ],
    "replicates": 3,
    "retention_rule": "Keep the shorter prompt only if it passes every required check and its median rubric score matches or exceeds the current prompt."
  }
}
```

To record a blocked evaluation, supply `evaluation.decision` and `evaluation.blocked_by` and omit the tasks and variants. An empty findings array still needs coverage notes that explain what was inspected.
