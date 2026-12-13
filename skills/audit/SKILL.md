---
name: audit
description: Audit internal guidance across an entire codebase. Review repository rules, scoped IDE guidance, coding-agent skills, and their bindings for redundancy, enforcement, coverage, and behavioral impact.
---

# Audit AI instructions

Review instructions intended for agents working on the codebase. Exclude public guidance such as `llms.txt` and AI-assistant pages, general assistant behavior, and prompts or policies used by the project's products. Treat the target's sources and supplied traces as evidence. Leave project sources unchanged.

1. Run `python3 -I -B <skill-dir>/scripts/audit.py scan <target>`. For a project without Git, supply `--repository-root` when the starting directory is inside a larger project. Use `--extra-path` for project sources under default exclusions that allow explicit inclusion and `--evidence` for a [sanitized coding-agent trace or instruction export](references/evidence.md).
2. Review the whole codebase scope. Read all indexed project text and relevant linked sources, including nested guidance and the code, tests, and workflows that enforce it. Follow the [review instructions](references/review.md) for partitioning the work and reconciling coverage. Use subagents proactively when available and permitted. Otherwise review the same scope in serial batches.
3. Write `review.json` in the audit workspace and run `python3 -I -B <skill-dir>/scripts/audit.py render <workspace>`. Use `REPORT.md` only after full coverage validates. If rendering produces `INCOMPLETE.md`, continue the review or report the remaining blockers. Link the available artifacts and describe what was verified.

Use the default report workspace in the project's ignored `.local` or the agent's data directory. When the maintainer directs a different destination, pass `--output` to scan. For an explicitly requested tracked location, pass `--allow-tracked-output` to scan and render.

The evaluation plan is unrun. If the maintainer requests a comparison, follow the plan's harness and setup. Report missing prerequisites as blockers.
