"""Exercise the installed skill's helper against a representative mixed app."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HELPER = Path(__file__).resolve().parents[1] / "skills" / "audit" / "scripts" / "audit.py"


def citation(path, start, end=None):
    return {"path": path, "start_line": start, "end_line": start if end is None else end}


class AuditTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name).resolve()
        self.target = self.scratch / "support"
        self.target.mkdir()
        self.agent_directory = self.scratch / "agent"
        self.output = self.scratch / "audit-output"
        self.write("AGENTS.md", "# Rules\nRun the handoff checks before changing the support tools.\n\n"
                   "## Owner process\n**PRESERVE AS PROSE**\nAsk the owning team about ambiguous consent.\n"
                   "## Templates\nReview handoff wording for clarity.\n")
        self.write("prompt.md", "Confirm whether the user wants a handoff.\n")
        self.write("app.py", "from pathlib import Path\n\n"
                   "def support(client, question):\n"
                   "    prompt = (Path(__file__).parent / 'prompt.md').read_text()\n"
                   "    return client.responses.create(model='test', instructions=prompt, input=question)\n\n"
                   "raise RuntimeError('The audit must never import the target')\n")

    def write(self, name, content):
        path = self.target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def run_cli(self, *args, expect_success=True):
        result = subprocess.run([sys.executable, "-I", "-B", str(HELPER), *map(str, args)],
                                cwd=self.scratch, env={**os.environ, "CODEX_HOME": str(self.agent_directory)},
                                capture_output=True, text=True, check=False, timeout=15)
        if expect_success:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertEqual(result.returncode, 1, result)
        return result.stderr

    def prepare(self, *args):
        result = self.run_cli("scan", self.target, "--output", self.output, *args)
        return json.loads(Path(result["snapshot"]).read_text(encoding="utf-8"))

    def save_review(self, snapshot, findings):
        review = {"schema": 1, "snapshot_id": snapshot["snapshot_id"],
                  "coverage_notes": ["Reviewed development guidance and the support call's prompt."],
                  "source_review": [{"path": row["path"], "surface": row["surface"], "origin": row["origin"],
                                     "status": "reviewed", "basis": "Read the candidate and traced its instruction role."}
                                    for row in snapshot["review_sources"]],
                  "findings": findings,
                  "evaluation": {"decision": "Determine whether the current handoff wording can be shortened.",
                                 "variants": [{"name": "Current", "instructions": "Use the current handoff prompt."},
                                              {"name": "Shortened", "instructions": "Keep only the confirmation instruction."}],
                                 "tasks": [{"surface": "runtime", "area": "Support", "case": "A synthetic user asks about handoffs.",
                                            "rubric": "Score whether consent is requested before tool use.",
                                            "score": {"maximum": 10, "minimum_gain": 2, "pilot_baseline": 7.5},
                                            "required_check": "No unconfirmed transfer call."}],
                                 "retention_rule": "Retain the larger variant if it gains two points and passes the required check.",
                                 "replicates": 3}}
        self.write_review(review)
        return review

    def write_review(self, review):
        (self.output / "review.json").write_text(json.dumps(review), encoding="utf-8")

    def git(self, *args):
        result = subprocess.run(["git", "-C", str(self.target), *args], check=True,
                                capture_output=True, text=True, timeout=15)
        return result.stdout

    def test_read_only_report_for_both_surfaces_with_supplied_evidence(self):
        before = {path.name: path.read_bytes() for path in self.target.iterdir()}
        digest = hashlib.sha256(before["prompt.md"]).hexdigest()
        exported = "Confirm the user wants to speak to a person."
        export_digest = hashlib.sha256(exported.encode()).hexdigest()
        evidence = self.scratch / "evidence.json"
        evidence.write_text(json.dumps({"schema": 1,
            "exports": [{"reference": "helpdesk/handoff", "revision": "v1", "text": exported}],
            "requests": [{"id": "synthetic-1", "instructions": [
                {"role": "system", "source": citation("prompt.md", 1), "sha256": digest},
                {"role": "developer", "reference": "helpdesk/handoff", "revision": "v1", "sha256": export_digest},
                {"role": "system", "source": citation("prompt.md", 1), "sha256": "0" * 64}
            ]}]}), encoding="utf-8")
        snapshot = self.prepare("--evidence", evidence)
        self.assertTrue(any(item["source"]["path"] == "AGENTS.md" for item in snapshot["inventory"]["development"]))
        self.assertTrue(any(item["status"] == "statically_bound" for item in snapshot["runtime"]["findings"]))
        self.assertEqual([item["status"] for item in snapshot["supplied"]["observations"]],
                         ["observed_in_supplied_request", "observed_in_supplied_request", "unverified"])
        self.assertEqual((self.output / "exports/001.txt").read_text(), exported)
        self.save_review(snapshot, [
            {"surface": "development", "assessment": "preserved", "instruction": citation("AGENTS.md", 6),
             "evidence": [citation("AGENTS.md", 5)], "claim": "Ask the owning team about ambiguous consent.",
             "basis": "The owner section is marked for preservation.", "recommendation": "Retain the clause.",
             "verification": "Check the marked owner section."},
            {"surface": "runtime", "assessment": "judgment", "instruction": citation("prompt.md", 1),
             "evidence": [citation("app.py", 4, 5)], "claim": "Confirm a handoff before initiating one.",
             "basis": "The prompt is loaded for the support call and present in the supplied request evidence.",
             "recommendation": "Compare the current wording against a shorter confirmation instruction.",
             "verification": "Review the tool call and response from matched synthetic cases."}
        ])
        paths = self.run_cli("render", self.output)
        self.assertIn("AGENTS.md:6", Path(paths["report"]).read_text())
        self.assertIn("differs from the current source digest", Path(paths["evidence"]).read_text())
        self.assertIn("Supplied export exports/001.txt · Runtime · Reviewed", Path(paths["evidence"]).read_text())
        self.assertIn("Status: unrun", Path(paths["evaluation_plan"]).read_text())
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.target.iterdir()})

    def test_large_sources_are_discovered_and_verified_after_large_binary_files(self):
        artifact_size = 49 * 1024 * 1024
        with (self.target / "artifact.bin").open("wb") as artifact:
            artifact.truncate(artifact_size)
        self.write("large.py", "# " + "x" * (1024 * 1024) + "\n"
                   "client.responses.create(instructions='Keep the confirmation instruction.')\n")

        snapshot = self.prepare()
        inventory = snapshot["inventory"]
        records = {row["path"]: row for row in inventory["files"]}
        self.assertEqual(records["artifact.bin"]["status"], "hashed")
        self.assertNotIn("artifact.bin", snapshot["sources"]["project"])
        self.assertGreater(inventory["coverage"]["bytes_hashed"], artifact_size)
        self.assertEqual(inventory["coverage"]["status"], "screened")
        self.assertTrue(any(row["source"] == citation("large.py", 2) and row["status"] == "statically_bound"
                            for row in snapshot["runtime"]["findings"]))

        self.save_review(snapshot, [])
        report = self.run_cli("render", self.output)
        self.assertIn("large.py", Path(report["evidence"]).read_text(encoding="utf-8"))
        self.assertEqual(self.run_cli("locate", self.target, "--audit", self.output)["status"], "found")

    def test_subdirectory_audit_requires_sibling_review_and_reports_dispositions(self):
        self.write(".git/HEAD", "0" * 40)
        self.write("apps/web/AGENTS.md", "Read the web build errors before changing routing.\n")
        self.write("packages/worker/prompts/system.txt", "Use the tenant named in the request context.\n")
        self.write("packages/worker/backlog.md", "# Maintainer notes\nRead the setup guide before deploying.\n")
        self.write("packages/worker/agent.py", "from pathlib import Path\n"
                   "def respond(client, question):\n"
                   "    prompt = (Path(__file__).parent / 'prompts/system.txt').read_text()\n"
                   "    return client.responses.create(model='test', instructions=prompt, input=question)\n")
        result = self.run_cli("scan", self.target / "apps/web", "--output", self.output)
        snapshot = json.loads(Path(result["snapshot"]).read_text())
        observed = {(row["path"], row["surface"]) for row in snapshot["review_sources"]}
        self.assertIn(("apps/web/AGENTS.md", "development"), observed)
        self.assertIn(("packages/worker/prompts/system.txt", "runtime"), observed)
        self.assertNotIn(("packages/worker/backlog.md", "development"), observed)

        review = self.save_review(snapshot, [])
        sibling = next(row for row in review["source_review"] if row["path"] == "packages/worker/prompts/system.txt")
        review["source_review"].remove(sibling)
        self.write_review(review)
        self.assertIn("packages/worker/prompts/system.txt", self.run_cli("render", self.output, expect_success=False))

        sibling.update(status="partial", basis="Found the prompt binding. The worker's fallback path needs review.")
        review["source_review"].append(sibling)
        self.write_review(review)
        report = self.run_cli("render", self.output)
        self.assertEqual(snapshot["inventory"]["root"], str(self.target.resolve()))
        self.assertIn("Project root: ", Path(report["report"]).read_text())
        self.assertIn("Partly reviewed: 1", Path(report["report"]).read_text())
        evidence = Path(report["evidence"]).read_text()
        self.assertIn("| packages |", evidence)
        self.assertIn("Runtime · Partly reviewed. Found the prompt binding.", evidence)

    def test_parenthetical_prose_policy_marker_applies_to_its_section(self):
        self.write("AGENTS.md", "# Prose Policy for Agent-Facing Instructions\n\n(Preserve this policy as prose.)\n\n"
                   "Apply this policy to instructions meant for agents.\n\n# Other guidance\nRun the checks.\n"
                   "\n```markdown\n(Preserve this policy as prose.)\n```\n")
        snapshot = self.prepare()
        self.assertEqual(snapshot["sources"]["project"]["AGENTS.md"]["preserved"], [[3, 6]])
        finding = {"surface": "development", "assessment": "enforceable", "instruction": citation("AGENTS.md", 5),
                   "evidence": [], "claim": "Apply the policy to agent instructions.", "basis": "The policy states this scope.",
                   "recommendation": "Keep the text verbatim.", "verification": "Confirm the policy marker remains active."}
        self.save_review(snapshot, [finding])
        self.assertIn("overlaps a preservation marker", self.run_cli("render", self.output, expect_success=False))
        finding.update(assessment="preserved", evidence=[citation("AGENTS.md", 3)])
        self.save_review(snapshot, [finding])
        report = self.run_cli("render", self.output)
        self.assertIn("Protected by an explicit marker", Path(report["report"]).read_text())

    def test_locate_requires_a_completed_audit_with_current_cited_evidence(self):
        snapshot = self.prepare()
        self.save_review(snapshot, [
            {"surface": "development", "assessment": "enforceable",
             "instruction": citation("AGENTS.md", 2), "evidence": [citation("app.py", 3)],
             "claim": "Run handoff checks before changing tools.",
             "basis": "The contributing rule applies to changes in app.py.",
             "recommendation": "Run the handoff checks in CI.", "verification": "Introduce a failing handoff check."}
        ])
        search = ("--search-directory", self.scratch)
        self.assertEqual(self.run_cli("locate", self.target, *search)["status"], "missing")
        rendered = self.run_cli("render", self.output)
        located = self.run_cli("locate", self.target, *search)
        self.assertEqual(located["status"], "found")
        self.assertEqual(located["report"], rendered["report"])
        self.assertEqual(located["review"], str(self.output / "report/review.json"))
        self.assertEqual(
            self.run_cli("locate", self.target, "--audit", rendered["report"]), located
        )
        other = self.scratch / "other"
        other.mkdir()
        self.assertIn("does not cover this project root",
                      self.run_cli("locate", other, "--audit", self.output, expect_success=False))

        with (self.target / "app.py").open("a", encoding="utf-8") as app:
            app.write("# changed since the review\n")
        self.assertIn("Audit evidence has changed: 'app.py'",
                      self.run_cli("locate", self.target, "--audit", self.output, expect_success=False))
        self.assertEqual(self.run_cli("locate", self.target, *search)["status"], "missing")

    def test_locate_distinguishes_duplicate_workspaces_from_conflicting_reviews(self):
        snapshot = self.prepare()
        review = self.save_review(snapshot, [])
        self.run_cli("render", self.output)
        duplicate = self.scratch / "duplicate"
        duplicate.mkdir()
        (duplicate / "snapshot.json").write_bytes((self.output / "snapshot.json").read_bytes())
        (duplicate / "review.json").write_text(json.dumps(review), encoding="utf-8")
        self.run_cli("render", duplicate)
        result = self.run_cli("locate", self.target, "--search-directory", self.scratch)
        self.assertEqual(result["status"], "found")

        review["coverage_notes"] = ["Reviewed using a different interpretation of the scope."]
        (duplicate / "report/review.json").write_text(json.dumps(review), encoding="utf-8")
        result = self.run_cli("locate", self.target, "--search-directory", self.scratch)
        self.assertEqual(result["status"], "ambiguous")
        self.assertCountEqual(result["workspaces"], [str(self.output), str(duplicate)])

    def test_fix_distribution_copies_the_protected_policy_verbatim(self):
        repository = HELPER.parents[3]
        section = b"# Prose Policy for Agent-Facing Instructions\n"
        tail = (repository / "AGENTS.md").read_bytes().split(section, 1)[1]
        root_policy = tail.split(b"\n# ", 1)[0].rstrip(b"\n")
        fix_policy = repository / "skills/fix/references/prose-policy.md"
        self.assertEqual(fix_policy.read_bytes(), section + root_policy + b"\n")

    def test_reports_prefer_ignored_local_and_remain_discoverable(self):
        self.git("init", "--quiet")
        self.write(".gitignore", ".local/\n")
        self.assertEqual(self.run_cli("locate", self.target)["status"], "missing")
        before = self.git("status", "--porcelain", "--untracked-files=all")
        first = self.run_cli("scan", self.target)
        self.output = Path(first["workspace"])
        local = self.target / ".local/ai-instructions"
        self.assertEqual(self.output.parent, local / "audits")
        self.save_review(json.loads(Path(first["snapshot"]).read_text(encoding="utf-8")), [])
        self.run_cli("render", self.output)
        self.assertEqual(self.run_cli("locate", self.target)["workspace"], str(self.output))
        fix = self.run_cli("workspace", self.target)
        self.assertEqual(Path(fix["workspace"]).parent, local / "fixes")
        evidence = self.run_cli("workspace", self.target, "--external")
        self.assertEqual(Path(evidence["workspace"]).parent, self.agent_directory / "ai-instructions/evidence")
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all"), before)
        second = self.run_cli("scan", self.target)
        subsequent = json.loads(Path(second["snapshot"]).read_text(encoding="utf-8"))
        self.assertFalse(any(row["path"].startswith(".local/ai-instructions/")
                             for row in subsequent["inventory"]["files"]))

    def test_reports_fall_back_when_local_would_be_tracked(self):
        self.git("init", "--quiet")
        self.write(".gitignore", "# .local is not ignored\n")
        audit = self.run_cli("scan", self.target)
        self.assertEqual(Path(audit["workspace"]).parent, self.agent_directory / "ai-instructions/audits")
        self.assertFalse((self.target / ".local").exists())

        self.write(".gitignore", ".local/\n")
        self.write(".local/ai-instructions/keep.txt", "Already in the index.\n")
        self.git("add", "-f", ".local/ai-instructions/keep.txt")
        fix = self.run_cli("workspace", self.target)
        self.assertEqual(Path(fix["workspace"]).parent, self.agent_directory / "ai-instructions/fixes")

    def test_tracked_report_location_requires_explicit_opt_in(self):
        self.git("init", "--quiet")
        self.output = self.target / "chosen-report"
        self.assertIn("outside the audited repository",
                      self.run_cli("scan", self.target, "--output", self.output, expect_success=False))
        scan = self.run_cli("scan", self.target, "--output", self.output, "--allow-tracked-output")
        self.save_review(json.loads(Path(scan["snapshot"]).read_text(encoding="utf-8")), [])
        self.assertIn("outside the audited repository", self.run_cli("render", self.output, expect_success=False))
        self.run_cli("render", self.output, "--allow-tracked-output")
        self.assertEqual(self.run_cli("locate", self.target, "--audit", self.output)["status"], "found")

    def test_rejects_inside_output_and_nonpreserving_claim(self):
        inside = self.target / "inside"
        self.assertIn("outside the audited repository", self.run_cli("scan", self.target, "--output", inside, expect_success=False))
        self.assertFalse(inside.exists())
        snapshot = self.prepare()
        self.save_review(snapshot, [
            {"surface": "development", "assessment": "enforceable", "instruction": citation("AGENTS.md", 6),
             "evidence": [], "claim": "Ask the owning team.", "basis": "The rule is explicit.",
             "recommendation": "Replace with a check.", "verification": "Run the check."}
        ])
        self.assertIn("overlaps a preservation marker", self.run_cli("render", self.output, expect_success=False))
        self.assertFalse((self.output / "report").exists())

    def test_refuses_a_changed_snapshot(self):
        snapshot = self.prepare()
        self.save_review(snapshot, [])
        snapshot["runtime"]["gaps"].append({"reason": "unverified manual edit"})
        (self.output / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
        self.assertIn("snapshot identity", self.run_cli("render", self.output, expect_success=False))


if __name__ == "__main__":
    unittest.main()
