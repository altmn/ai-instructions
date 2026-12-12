# AI Instructions

`ai-instructions:audit` helps maintainers decide which instructions belong in their agents' context and which can be enforced in code or tests. It reviews both development guidance and the instructions a shipped AI feature gives to its models.

## Use the skill

In [Releases](https://github.com/altmn/ai-instructions/releases), choose the plugin ZIP for Codex or the standalone ZIP for an Agent Skills host. The plugin contains the local marketplace manifest for Codex CLI installation. After extracting the plugin archive, run these commands with the path of the extracted `ai-instructions` directory.

```sh
codex plugin marketplace add /path/to/ai-instructions
codex plugin add ai-instructions@ai-instructions-dev
```

Open the project in Codex and invoke `$ai-instructions:audit`. Try this request in the project.

> $ai-instructions:audit Review development rules and runtime prompts across this project. Pay particular attention to handoffs and tool permissions in the support app.

The audit covers the entire project, including sibling apps, shared packages, and nested rules. Starting in a Git subdirectory resolves to the checkout root. For a project without Git, start at the project root or supply `--repository-root`.

The skill creates a private audit workspace with a concise report, project-area inventory, review status for discovered instruction sources, coverage gaps, recommendations, and an unrun evaluation plan. The maintainers retain control of any edits and can request a comparison using the project's test harness. The helper requires Python 3.10 or later.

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

The first command collects a snapshot. Prepare `review.json` using the [claim review format](skills/audit/references/review.md) before running the second command. Output lives outside the audited repository. Omit `--output` to create a private directory under the operating system's temporary directory.

## Develop

Run `python3 -I -B -m unittest discover -s tests -v` for local checks. [Release workflow](docs/releasing.md)

The audit adapts the instruction review workflow from [Skill Builder 1.1.3](https://github.com/altmn/skill-builder/tree/v1.1.3). [MIT License](LICENSE.md)
