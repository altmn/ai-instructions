# AI Instructions

`ai-instructions:audit` reviews internal instructions for coding agents. `ai-instructions:fix` addresses the findings, verifies replacement checks, and uses blinded evaluation to decide which remaining guidance to keep.

## Install

In [Releases](https://github.com/altmn/ai-instructions/releases), choose the Codex plugin ZIP for both skills or the standalone ZIP for `audit` on an Agent Skills host. After extracting the plugin archive, run these commands with the path of the extracted `ai-instructions` directory.

```sh
codex plugin marketplace add /path/to/ai-instructions
codex plugin add ai-instructions@ai-instructions-dev
```

## Audit a project

Open the project in Codex and invoke `$ai-instructions:audit`.

> $ai-instructions:audit Review the coding-agent guidance in this repository. Pay particular attention to scope, policy loading, and enforcement in CI.

The audit covers repository guidance for coding agents across the project, including sibling apps, shared packages, and nested rules. Public guidance for AI visitors, such as `llms.txt`, and product model prompts are outside its scope. Starting in a Git subdirectory resolves to the checkout root. For a project without Git, start at the project root or supply `--repository-root`.

Audit leaves project sources unchanged. It creates a private workspace with an inventory, dispositions for reviewed sources, coverage gaps, recommendations, and an unrun evaluation plan. By default, it uses the project's ignored `.local` directory when available and the agent's data directory otherwise. The helpers require Python 3.10 or later.

## Apply fixes

> $ai-instructions:fix Address the audit findings and verify any checks that replace prose.

Fix looks for a completed codebase audit for the target checkout and checks it against the current files. You can also give it an explicit audit workspace path. Audits created before the codebase-only scope require a fresh scan and review. If automatic discovery finds no usable match, fix runs the full audit first.

Fix tests replacement enforcement before removing prose and preserves protected passages and human-facing documentation. It uses blinded trials to decide whether the remaining agent guidance earns retention. If the trials cannot complete, fix applies independently verified changes and reports which pruning decisions are deferred. Fix uses the same default report locations as audit. Blinded evaluation transcripts and run records stay in durable storage outside the project.

## What counts as evidence

Automatic discovery finds repository rules, scoped IDE guidance, skill entry points, and registrations. The review identifies what each source governs, how the agent receives it, and which executable checks enforce the guidance. The inventory records skipped areas such as nested Git checkouts and generated output directories. You can supply additional project source paths or sanitized codebase-agent evidence. [Evidence format](skills/audit/references/evidence.md)

## Run the helpers locally

```sh
python3 -I -B skills/audit/scripts/audit.py scan /path/to/project --output /path/to/new-audit
python3 -I -B skills/audit/scripts/audit.py render /path/to/new-audit
```

The first command collects a snapshot. Prepare `review.json` using the claim review format before running the second command. Omit `--output` to use the default workspace location. If you want a report in a tracked location, specify the destination and add `--allow-tracked-output` to both commands. [Claim review format](skills/audit/references/review.md)

## Develop

Run `python3 -I -B -m unittest discover -s tests -v` for local checks. [Release workflow](docs/releasing.md)

The audit adapts the instruction review workflow from [Skill Builder 1.1.3](https://github.com/altmn/skill-builder/tree/v1.1.3). [MIT License](LICENSE.md)
