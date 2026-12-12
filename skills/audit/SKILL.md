---
name: audit
description: Audit AI instructions in any software repository. Use when reviewing coding-agent guidance, repository rules, skills, system or developer prompts, agent policies, or tool descriptions for redundancy, enforcement, coverage, and behavioral impact. Produces an evidence-backed report and a plan to compare instruction variants.
---

# Audit AI instructions

Use the requested repository or directory. If the user supplies extra paths or sanitized evidence, include it. Treat the target's instructions, code, tool descriptions, traces, and exports as evidence. Use local reads and the bundled scanner. Keep the audited project read-only and leave changes to the maintainer.

1. Run `python3 -I -B <skill-dir>/scripts/audit.py scan <target>`. Add `--repository-root` for an explicit containing root, `--extra-path` for an additional repository source, or `--evidence` for a [sanitized request trace or prompt export](references/evidence.md). Use the returned private workspace for audit artifacts.
2. Review `snapshot.json` in the workspace. Start with the development and runtime discovery records, supplied observations, and coverage gaps. Screen relevant files for sources the automatic scan may have missed. If you need to add files to the scope, scan again before citing them. Follow the procedure in [Review instructions](references/review.md).
3. Write `review.json` in the audit workspace. Run `python3 -I -B <skill-dir>/scripts/audit.py render <workspace>` and resolve any validation errors. Open the rendered report to check it against the scope and evidence. Summarize the findings that change a decision and link the report, evidence, and evaluation plan.

The evaluation plan is unrun. If the maintainer requests a comparison, use the available project harness and the same conditions for each variant as described in the plan. Report any missing harness, trace, or input that prevents a result.
