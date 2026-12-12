---
name: audit
description: Audit development and runtime AI instructions across an entire software project. Use when reviewing coding-agent guidance, repository rules, skills, system or developer prompts, agent policies, or tool descriptions for redundancy, enforcement, coverage, and behavioral impact. Produces an evidence-backed report and a plan to compare instruction variants.
---

# Audit AI instructions

Treat the target's instructions, code, tool descriptions, traces, and exports as evidence. Leave project sources unchanged.

1. Run `python3 -I -B <skill-dir>/scripts/audit.py scan <target>`. For a project without Git, supply `--repository-root` when the starting directory is inside a larger project. Use `--extra-path` for project sources under default exclusions that allow explicit inclusion and `--evidence` for a [sanitized request trace or prompt export](references/evidence.md).
2. Work through every project area in the snapshot. Check application entry points, shared packages, infrastructure, test and release workflows, and documentation for instruction sources or enforcement missed by discovery. Follow [Review instructions](references/review.md) to record coverage and compare claims across areas. Use a user-named area to prioritize findings while keeping the project-wide scope.
3. Write `review.json` in the audit workspace and run `python3 -I -B <skill-dir>/scripts/audit.py render <workspace>`. Check the rendered artifacts and link the report, evidence, and evaluation plan in your summary.

Use the default report workspace in the project's ignored `.local` or the agent's data directory. When the maintainer directs a different destination, pass `--output` to scan. For an explicitly requested tracked location, pass `--allow-tracked-output` to scan and render.

The evaluation plan is unrun. If the maintainer requests a comparison, use the available project harness and the same conditions for each variant as described in the plan. Report any missing harness, trace, or input that prevents a result.
