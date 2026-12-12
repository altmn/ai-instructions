# AI Instructions

`ai-instructions:audit` reviews development guidance and the instructions a shipped AI feature gives its models. `ai-instructions:fix` addresses the findings, verifies replacement enforcement, and uses blinded evaluation to decide which remaining instructions to keep.

## Install

In [Releases](https://github.com/altmn/ai-instructions/releases), choose the Codex plugin ZIP for both skills or the standalone ZIP for `audit` on an Agent Skills host. After extracting the plugin archive, run these commands with the path of the extracted `ai-instructions` directory.

```sh
codex plugin marketplace add /path/to/ai-instructions
codex plugin add ai-instructions@ai-instructions-dev
```

## Audit a project

Open the project in Codex and invoke `$ai-instructions:audit`.

> $ai-instructions:audit Review development rules and runtime prompts across this project. Pay particular attention to handoffs and tool permissions in the support app.

The audit covers the entire project, including sibling apps, shared packages, and nested rules. Starting in a Git subdirectory resolves to the checkout root. For a project without Git, start at the project root or supply `--repository-root`.

Audit leaves project sources unchanged. It creates a private workspace with a report, project-area inventory, review status for discovered sources, coverage gaps, recommendations, and an unrun evaluation plan. By default, it uses the project's ignored `.local` directory when available and the agent's data directory otherwise. The helpers require Python 3.10 or later.

## Apply fixes

> $ai-instructions:fix Address the audit findings and verify any checks that replace prose.

Fix looks for a completed audit for the target checkout and checks it against the current files. You can also give it an explicit audit workspace path. If automatic discovery finds no usable match, fix runs the full audit first.

Fix tests replacement enforcement before removing prose and preserves protected passages and human-facing documentation. It uses blinded trials to decide whether the remaining agent guidance earns retention. If the trials cannot complete, fix applies independently verified changes and reports which pruning decisions are deferred. Fix uses the same default report locations as audit. Blinded evaluation transcripts and run records stay in durable storage outside the project.

## What counts as evidence

| Surface | What the audit looks for |
| --- | --- |
| Development | Repository and scoped agent rules, IDE configuration, skill entry points, registrations, and the paths they govern |
| Runtime | Prompt sources and assembly, message roles, tool descriptions, model calls, and supplied request observations |

Automatic discovery finds candidates in source, configuration, and templates. The review distinguishes a source file from code that binds it and evidence that an agent or model received it in a particular run. Framework-specific loaders, hosted registries, and generated variants can leave gaps. The inventory records skipped areas such as nested independent Git checkouts and generated output directories. Supply extra project source paths, a sanitized request trace, or a prompt export when available. [Evidence format](skills/audit/references/evidence.md)

## Run the helpers locally

```sh
python3 -I -B skills/audit/scripts/audit.py scan /path/to/project --output /path/to/new-audit
python3 -I -B skills/audit/scripts/audit.py render /path/to/new-audit
```

The first command collects a snapshot. Prepare `review.json` using the claim review format before running the second command. Omit `--output` to use the default workspace location. If you want a report in a tracked location, specify the destination and add `--allow-tracked-output` to both commands. [Claim review format](skills/audit/references/review.md)

## Develop

Run `python3 -I -B -m unittest discover -s tests -v` for local checks. [Release workflow](docs/releasing.md)

The audit adapts the instruction review workflow from [Skill Builder 1.1.3](https://github.com/altmn/skill-builder/tree/v1.1.3). [MIT License](LICENSE.md)
