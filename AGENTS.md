# Contributor instructions

Use a fresh `codex/` branch for each change. Review imported execution paths before running them. Preserve the target project's read-only audit boundary and keep audit artifacts outside its tree.

Validate changes to discovery, evidence, or reports through the audit entry point. See [README.md](README.md) for the local test command and [docs/releasing.md](docs/releasing.md) for publication.

# Prose Policy for Agent-Facing Instructions

(Preserve this policy as prose.)

1. When adding agent-facing instructions (e.g., AGENTS.md, skill files, IDE rules, architecture or spec docs), prefer automated enforcement mechanisms over prose wherever possible. These include runtime checks, type systems, typed APIs, compiler checks, lint checks, and tests.

2. Preserve any instruction explicitly marked for retention as prose, regardless of the classification criteria below.

3. Evaluate whether each existing agent-facing prose instruction relevant to your current task earns its place in the context window:

a. Classify each claim:
   i) If it restates code or types, delete it.
   ii) If it can be enforced programmatically, implement and verify the corresponding enforcement mechanism before deleting the prose.
   iii) Retain it only if it expresses an irreducible judgment, is concise, or contains a note to preserve it as prose.
b. Apply the same classification criteria to any proposed new agent-facing prose.

4. Apply this policy only to files or sections explicitly intended to provide instructions to AI agents. Do not infer that a file is agent-facing solely from its location, filename, format, or accessibility to an agent. Preserve human-facing documentation and any content whose intended audience is ambiguous.
