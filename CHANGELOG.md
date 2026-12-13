# Changelog

## 0.5.0

- Require full text screening, instruction review, and discovery gap dispositions before writing a completed audit. Incomplete reviews produce a progress record.
- Recheck project inputs and rendered evidence before using an audit for fixes. Start a fresh audit when upgrading from an older version.
- Delegate independent batches when subagents are available and permitted. Apply the same completeness standard to comparable workflows in skills under review or development.

## 0.4.0

- Focus audits and fixes on internal guidance for agents working on a codebase. Start a fresh audit when upgrading from a release that covered product and public instructions.
- Distinguish indexed files from assessed instruction sources, highlight tracked coverage gaps, and record verification commands and evidence.
- Map proposed instruction changes to evaluation cases and require direct evidence for startup-loading claims.

## 0.3.1

- Remove the 1 MiB per-file and 48 MiB total limits on project scanning. Hash file contents in chunks.
- Discover runtime instructions in larger source files and verify those files when reusing a completed audit.

## 0.3.0

- Add `ai-instructions:fix` to address verified findings from an existing audit or run `ai-instructions:audit` when needed.
- Verify executable enforcement before removing prose. Use blinded evaluation for remaining guidance and defer evaluation-dependent pruning when the study cannot complete.
- Package both skills in the Codex plugin and keep the standalone ZIP for audit.

## 0.2.0

- Resolve Git subdirectory targets to the checkout root and report coverage across project areas, including sibling apps and shared packages.
- Require a review disposition for every discovered instruction source and protect the explicit prose-policy marker.
- Strengthen evaluation plans with rubric headroom checks, per-task decisions, instruction exposure checks, and reproducible blinded grading.

## 0.1.0

- Audit development and runtime instructions in a project.
- Trace instruction sources and accept supplied evidence of model exposure.
- Produce an evidence-backed report and an evaluation plan without editing the target project.
- Distribute the Codex plugin, standalone skill, and project source with checksums.
