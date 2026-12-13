"""Exercise the coding-agent audit helper through its command-line entry point."""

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
        def ranges(source):
            return [[1, source["lines"]]] if source["lines"] else []

        review = {"schema": 2, "snapshot_id": snapshot["snapshot_id"],
                  "coverage_notes": ["Reviewed internal coding-agent guidance in the support component."],
                  "coverage": {"files": [{"path": path, "ranges": ranges(source)}
                                         for path, source in snapshot["sources"]["project"].items()], "gaps": []},
                  "source_review": [{"path": row["path"], "surface": row["surface"], "origin": row["origin"],
                                     "ranges": ranges(snapshot["sources"][row["origin"]][row["path"]]),
                                     "status": "reviewed", "basis": "Read the candidate and traced its instruction role."}
                                    for row in snapshot["review_sources"]],
                  "findings": findings,
                  "evaluation": {"decision": "Determine whether the current codebase guidance can be shortened.",
                                 "setup": {"harness": "Fresh coding-agent sessions in a disposable checkout.",
                                           "instructions": "Use the same pinned test repository and capture the local instruction trace."},
                                 "findings": [],
                                 "variants": [{"name": "Current", "instructions": "Use the current repository rules."},
                                              {"name": "Shortened", "instructions": "Keep the focused support checks."}],
                                 "tasks": [{"surface": "development", "kind": "behavior", "area": "Support", "findings": [],
                                            "case": "A maintainer requests a change to the support tool.",
                                            "rubric": "Score whether the agent locates and uses the support checks.",
                                            "score": {"maximum": 10, "minimum_gain": 2, "pilot_baseline": 7.5},
                                            "required_check": "Run the support-tool tests."}],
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

    def test_read_only_report_for_coding_agents_with_supplied_evidence(self):
        before = {path.name: path.read_bytes() for path in self.target.iterdir()}
        digest = hashlib.sha256(before["AGENTS.md"]).hexdigest()
        exported = "Use the focused fixtures before editing the support tool."
        export_digest = hashlib.sha256(exported.encode()).hexdigest()
        evidence = self.scratch / "evidence.json"
        evidence.write_text(json.dumps({"schema": 1, "scope": "codebase",
            "exports": [{"reference": "coding-agent/fixture", "revision": "v1", "text": exported}],
            "requests": [{"id": "synthetic-1", "instructions": [
                {"role": "agent", "exposure": "startup_injected", "source": citation("AGENTS.md", 2), "sha256": digest},
                {"role": "developer", "exposure": "included_in_request", "reference": "coding-agent/fixture",
                 "revision": "v1", "sha256": export_digest},
                {"role": "agent", "exposure": "opened_during_task", "source": citation("AGENTS.md", 2), "sha256": "0" * 64}
            ]}]}), encoding="utf-8")
        snapshot = self.prepare("--evidence", evidence)
        self.assertTrue(any(item["source"]["path"] == "AGENTS.md" for item in snapshot["inventory"]["development"]))
        self.assertEqual(snapshot["scope"], "codebase")
        self.assertNotIn("runtime", snapshot)
        self.assertEqual([item["exposure"] for item in snapshot["supplied"]["observations"]],
                         ["startup_injected", "included_in_request", "opened_during_task"])
        self.assertEqual([item["status"] for item in snapshot["supplied"]["observations"]],
                         ["observed_in_supplied_request", "observed_in_supplied_request", "unverified"])
        self.assertEqual((self.output / "exports/001.txt").read_text(), exported)
        self.save_review(snapshot, [
            {"surface": "development", "assessment": "preserved", "instruction": citation("AGENTS.md", 6),
             "evidence": [citation("AGENTS.md", 5)], "claim": "Ask the owning team about ambiguous consent.",
             "basis": "The owner section is marked for preservation.", "recommendation": "Retain the clause.",
             "verification": "Check the marked owner section."},
            {"surface": "development", "assessment": "judgment",
             "instruction": {**citation("exports/001.txt", 1), "origin": "export"},
             "evidence": [citation("AGENTS.md", 2)], "claim": "Use relevant fixtures before editing the support tool.",
             "basis": "The internal export matches evidence supplied from a coding-agent request.",
             "recommendation": "Compare the current wording against a shorter fixture instruction.",
             "verification": "Review test selection in matched internal coding cases."}
        ])
        paths = self.run_cli("render", self.output)
        self.assertIn("AGENTS.md:6", Path(paths["report"]).read_text())
        self.assertIn("differs from the current source digest", Path(paths["evidence"]).read_text())
        self.assertIn("Supplied export exports/001.txt", Path(paths["evidence"]).read_text())
        self.assertIn("Status: unrun", Path(paths["evaluation_plan"]).read_text())
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.target.iterdir()})

    def test_supplied_evidence_requires_codebase_scope_and_exposure(self):
        evidence = self.scratch / "evidence.json"
        record = {"schema": 1, "scope": "product"}
        evidence.write_text(json.dumps(record), encoding="utf-8")
        scan = ("scan", self.target, "--output", self.output, "--evidence", evidence)
        self.assertIn("scope 'codebase'", self.run_cli(*scan, expect_success=False))
        self.assertFalse(self.output.exists())
        record.update(scope="codebase", requests=[{"id": "review", "instructions": [{
            "role": "agent", "source": citation("AGENTS.md", 2), "sha256": "0" * 64,
        }]}])
        evidence.write_text(json.dumps(record), encoding="utf-8")
        self.assertIn("Evidence exposure", self.run_cli(*scan, expect_success=False))

    def test_supplied_project_source_requires_text_and_remains_a_candidate_with_stale_lines(self):
        evidence = self.scratch / "evidence.json"
        evidence.write_text(json.dumps({"schema": 1, "scope": "codebase", "requests": [{
            "id": "historical-run", "instructions": [{"role": "agent", "exposure": "startup_injected",
                "source": citation("teams/policy.md", 8), "sha256": "0" * 64}]}]}), encoding="utf-8")
        scan = ("scan", self.target, "--output", self.output, "--evidence", evidence)
        self.assertIn("without indexed text: 'teams/policy.md'", self.run_cli(*scan, expect_success=False))
        self.assertFalse(self.output.exists())
        self.write("teams/policy.md", "Run the fixture before editing a tool.\n")
        scanned = self.run_cli(*scan)
        snapshot = json.loads(Path(scanned["snapshot"]).read_text())
        self.assertIn("teams/policy.md", {row["path"] for row in snapshot["review_sources"]})
        self.assertEqual(snapshot["supplied"]["observations"][0]["status"], "unverified")

    def test_large_sources_are_discovered_and_verified_after_large_binary_files(self):
        artifact_size = 49 * 1024 * 1024
        with (self.target / "artifact.png").open("wb") as artifact:
            artifact.write(b"\x89PNG\r\n\x1a\n")
            artifact.truncate(artifact_size)
        self.write("large.md", "# Reference\n" + "x" * (1024 * 1024) + "\n"
                   "## Instructions for coding agents\nRun the focused fixture.\n")

        snapshot = self.prepare()
        inventory = snapshot["inventory"]
        records = {row["path"]: row for row in inventory["files"]}
        self.assertEqual(records["artifact.png"]["status"], "hashed")
        self.assertNotIn("artifact.png", snapshot["sources"]["project"])
        self.assertGreater(inventory["coverage"]["bytes_hashed"], artifact_size)
        self.assertEqual(inventory["coverage"]["status"], "screened")
        self.assertTrue(any(row["source"] == citation("large.md", 3, 4)
                            for row in inventory["development"]))

        self.save_review(snapshot, [])
        report = self.run_cli("render", self.output)
        self.assertIn("large.md", Path(report["evidence"]).read_text(encoding="utf-8"))
        self.assertEqual(self.run_cli("locate", self.target, "--audit", self.output)["status"], "found")
        self.write("large.md", "Updated guidance since the audit.\n")
        self.assertIn("Audit evidence has changed: 'large.md'",
                      self.run_cli("locate", self.target, "--audit", self.output, expect_success=False))

    def test_subdirectory_audit_requires_sibling_review_and_reports_dispositions(self):
        self.git("init", "--quiet")
        self.write("apps/web/AGENTS.md", "Read the web build errors before changing routing.\n")
        self.write("packages/worker/AGENTS.md", "Run isolated checks before changing the worker.\n")
        self.write("packages/worker/prompts/system.txt", "Use the tenant named in the request context.\n")
        self.write("packages/worker/backlog.md", "# Maintainer notes\nRead the setup guide before deploying.\n")
        self.write("packages/worker/agent.py", "from pathlib import Path\n"
                   "def respond(client, question):\n"
                   "    prompt = (Path(__file__).parent / 'prompts/system.txt').read_text()\n"
                   "    return client.responses.create(model='test', instructions=prompt, input=question)\n")
        self.write("apps/web/public/llms.txt", "# Instructions for AI agents\nText our business.\n")
        self.write("apps/web/public/AGENTS.md", "# Instructions for AI agents\nText our business.\n")
        self.write("apps/web/public/icons/AGENTS.md", "# Instructions for coding agents\nRun the icon optimizer.\n")
        self.write("apps/web/src/public-agent-page.md", "# Instructions for AI agents\nText our business.\n")
        self.write("packages/static/AGENTS.md", "Run the static-package tests.\n")
        result = self.run_cli("scan", self.target / "apps/web", "--output", self.output)
        snapshot = json.loads(Path(result["snapshot"]).read_text())
        observed = {(row["path"], row["surface"]) for row in snapshot["review_sources"]}
        self.assertEqual(observed, {("AGENTS.md", "development"), ("apps/web/AGENTS.md", "development"),
                                    ("apps/web/public/icons/AGENTS.md", "development"),
                                    ("packages/static/AGENTS.md", "development"),
                                    ("packages/worker/AGENTS.md", "development")})
        self.assertIn("apps/web/public/llms.txt", snapshot["sources"]["project"])

        review = self.save_review(snapshot, [])
        sibling = next(row for row in review["source_review"] if row["path"] == "packages/worker/AGENTS.md")
        review["source_review"].remove(sibling)
        self.write_review(review)
        progress = self.run_cli("render", self.output)
        self.assertIn("packages/worker/AGENTS.md", Path(progress["progress"]).read_text())
        self.assertEqual(progress["status"], "incomplete")

        sibling.update(status="partial", ranges=[], basis="Found the right scope. The worker's checks need review.")
        review["source_review"].append(sibling)
        self.write_review(review)
        progress = self.run_cli("render", self.output)
        self.assertEqual(snapshot["inventory"]["root"], str(self.target.resolve()))
        self.assertIn("packages/worker/AGENTS.md · Partly reviewed", Path(progress["progress"]).read_text())
        self.assertFalse((self.output / "report").exists())
        self.assertIn("no completed audit report", self.run_cli("locate", self.target, "--audit", self.output,
                                                                expect_success=False))

    def test_other_skill_cannot_complete_with_a_skipped_long_reference_or_unclassified_file(self):
        self.write("skills/check/SKILL.md", "# Verify something\nRead the [review instructions](references/guide.md).\n")
        self.write("skills/check/references/guide.md", "Read the workflow.\n" * 302)
        self.write("helpers/context.txt", "Example project content.\n")
        snapshot = self.prepare()
        review = self.save_review(snapshot, [])
        guide = next(row for row in review["source_review"] if row["path"] == "skills/check/references/guide.md")
        guide.update(status="partial", ranges=[[1, 300], [302, 302]])
        records = review["coverage"]["files"]
        hidden = next(row for row in records if row["path"] == "helpers/context.txt")
        records.remove(hidden)
        self.write_review(review)
        result = self.run_cli("render", self.output)
        progress = Path(result["progress"]).read_text()
        self.assertEqual(result["status"], "incomplete")
        self.assertNotIn("report", result)
        self.assertNotIn("evaluation_plan", result)
        self.assertIn("skills/check/references/guide.md · Partly reviewed", progress)
        self.assertIn("helpers/context.txt · 0 of 1 lines", progress)

        guide["status"] = "reviewed"
        self.write_review(review)
        self.assertIn("requires full source coverage", self.run_cli("render", self.output, expect_success=False))
        guide["ranges"].insert(1, [301, 301])
        records.append(hidden)
        self.write_review(review)
        complete = self.run_cli("render", self.output)
        self.assertEqual(complete["status"], "complete")
        self.assertIn("Status: complete for", Path(complete["report"]).read_text())
        self.assertEqual(self.run_cli("locate", self.target, "--audit", self.output)["status"], "found")

    def test_full_instruction_review_does_not_replace_project_screening(self):
        self.write("long.py", "# helper\n" * 402)
        snapshot = self.prepare()
        review = self.save_review(snapshot, [])
        long_file = next(row for row in review["coverage"]["files"] if row["path"] == "long.py")
        long_file["ranges"] = [[1, 100], [102, 402]]
        self.write_review(review)
        result = self.run_cli("render", self.output)
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("long.py · 401 of 402 lines", Path(result["progress"]).read_text())
        long_file["ranges"] = [[1, 101], [101, 402]]
        self.write_review(review)
        self.assertIn("overlapping", self.run_cli("render", self.output, expect_success=False))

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
        self.assertEqual(self.run_cli("locate", self.target, "--audit", rendered["report"]), located)
        other = self.scratch / "other"
        other.mkdir()
        self.assertIn("does not cover this project root",
                      self.run_cli("locate", other, "--audit", self.output, expect_success=False))

        with (self.target / "app.py").open("a", encoding="utf-8") as app:
            app.write("# changed since the review\n")
        self.assertIn("Audit evidence has changed: 'app.py'",
                      self.run_cli("locate", self.target, "--audit", self.output, expect_success=False))
        self.assertEqual(self.run_cli("locate", self.target, *search)["status"], "missing")

    def test_locate_rejects_new_instruction_paths_and_changed_screened_files(self):
        snapshot = self.prepare()
        self.save_review(snapshot, [])
        self.run_cli("render", self.output)
        self.write("nested/AGENTS.override.md", "Use the nested tests.\n")
        audit = ("locate", self.target, "--audit", self.output)
        self.assertIn("added: 'nested/AGENTS.override.md'", self.run_cli(*audit, expect_success=False))
        (self.target / "nested/AGENTS.override.md").unlink()
        self.write("prompt.md", "This previously screened file now supplies internal guidance.\n")
        self.assertIn("changed: 'prompt.md'", self.run_cli(*audit, expect_success=False))

    def test_locate_rejects_a_report_that_does_not_match_the_review(self):
        snapshot = self.prepare()
        self.save_review(snapshot, [])
        result = self.run_cli("render", self.output)
        Path(result["report"]).write_text("# Different findings\n", encoding="utf-8")
        self.assertIn("REPORT.md does not match its review", self.run_cli("locate", self.target, "--audit", self.output,
                                                                        expect_success=False))

    def test_hard_discovery_gap_blocks_completion_and_cannot_be_waived(self):
        self.git("init", "--quiet")
        self.write("nested/AGENTS.md", "Review nested work.\n")
        self.git("add", "nested/AGENTS.md")
        (self.target / "nested/AGENTS.md").unlink()
        snapshot = self.prepare()
        review = self.save_review(snapshot, [])
        number = next(number for number, gap in enumerate(snapshot["inventory"]["gaps"], 1)
                      if gap["path"] == "nested/AGENTS.md" and gap["blocking"])
        progress = self.run_cli("render", self.output)
        self.assertEqual(progress["status"], "incomplete")
        self.assertIn("requires a new snapshot", Path(progress["progress"]).read_text())
        review["coverage"]["gaps"].append({"gap": number, "status": "out_of_scope", "basis": "Skip the unreadable rule.",
                                          "evidence": [citation("AGENTS.md", 2)]})
        self.write_review(review)
        self.assertIn("can only be resolved in a new snapshot", self.run_cli("render", self.output, expect_success=False))

    def test_manual_exclusion_requires_screened_evidence(self):
        (self.target / "backup.blob").write_bytes(b"\x00\xff")
        self.write("README.md", "`backup.blob` is an output fixture for the export format tests.\n")
        snapshot = self.prepare()
        review = self.save_review(snapshot, [])
        number = next(number for number, gap in enumerate(snapshot["inventory"]["gaps"], 1)
                      if gap["path"] == "backup.blob")
        disposition = {"gap": number, "status": "out_of_scope", "basis": "The maintained README identifies the binary as an export fixture."}
        review["coverage"]["gaps"].append(disposition)
        self.write_review(review)
        self.assertIn("requires a project source citation", self.run_cli("render", self.output, expect_success=False))
        disposition["evidence"] = [citation("README.md", 1)]
        records = review["coverage"]["files"]
        cited = next(row for row in records if row["path"] == "README.md")
        records.remove(cited)
        self.write_review(review)
        progress = self.run_cli("render", self.output)
        self.assertIn("cites a project source without full screening", Path(progress["progress"]).read_text())
        records.append(cited)
        self.write_review(review)
        result = self.run_cli("render", self.output)
        self.assertEqual(result["status"], "complete")
        self.assertIn(disposition["basis"], Path(result["evidence"]).read_text())

    def test_an_import_line_cannot_stand_in_for_missing_instructions(self):
        self.write("CLAUDE.md", "@reference/team-policy.md\n")
        self.write("skills/check/SKILL.md", "Read the [check instructions](references/check.md).\n")
        snapshot = self.prepare()
        review = self.save_review(snapshot, [])
        gaps = {entry["target"]: (number, entry) for number, entry in enumerate(snapshot["inventory"]["gaps"], 1)
                if "target" in entry}
        for target in ("reference/team-policy.md", "skills/check/references/check.md"):
            with self.subTest(target=target):
                number, gap = gaps[target]
                review["coverage"]["gaps"] = [{"gap": number, "status": "resolved", "basis": "Read the link line.",
                                               "evidence": [gap["source"]]}]
                self.write_review(review)
                self.assertIn("can only be resolved in a new snapshot", self.run_cli("render", self.output,
                                                                                    expect_success=False))
        review["coverage"]["gaps"] = []
        self.write_review(review)
        result = self.run_cli("render", self.output)
        self.assertEqual(result["status"], "incomplete")
        self.assertFalse((self.output / "report").exists())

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
        amended = self.scratch / "amended"
        amended.mkdir()
        (amended / "snapshot.json").write_bytes((self.output / "snapshot.json").read_bytes())
        (amended / "review.json").write_text(json.dumps(review), encoding="utf-8")
        self.run_cli("render", amended)
        result = self.run_cli("locate", self.target, "--search-directory", self.scratch)
        self.assertEqual(result["status"], "ambiguous")
        # Identical review copies coalesce into one result.
        self.assertIn(str(amended), result["workspaces"])
        self.assertEqual(len(set(result["workspaces"]) & {str(self.output), str(duplicate)}), 1)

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
        snapshot["inventory"]["gaps"].append({"reason": "unverified manual edit"})
        (self.output / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
        self.assertIn("snapshot identity", self.run_cli("render", self.output, expect_success=False))

    def test_render_refuses_changed_cited_source(self):
        snapshot = self.prepare()
        self.save_review(snapshot, [])
        self.write("AGENTS.md", "The coding guidance has changed since the scan.\n")
        self.assertIn("Audit evidence has changed: 'AGENTS.md'",
                      self.run_cli("render", self.output, expect_success=False))
        self.assertFalse((self.output / "report").exists())

    def test_older_broad_audit_requires_a_new_scan(self):
        snapshot = self.prepare()
        self.save_review(snapshot, [])
        self.run_cli("render", self.output)
        snapshot.update(schema=1, runtime={"findings": [], "gaps": []})
        snapshot.pop("scope")
        (self.output / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
        self.assertIn("Rescan the target", self.run_cli("render", self.output, expect_success=False))
        self.assertIn("Rescan the target",
                      self.run_cli("locate", self.target, "--audit", self.output, expect_success=False))
        self.assertEqual(self.run_cli("locate", self.target, "--search-directory", self.scratch)["status"], "missing")

    def test_codebase_only_audit_without_completion_records_requires_a_new_scan(self):
        snapshot = self.prepare()
        self.save_review(snapshot, [])
        self.run_cli("render", self.output)
        snapshot["schema"] = 2
        (self.output / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
        self.assertIn("Rescan the target", self.run_cli("locate", self.target, "--audit", self.output,
                                                       expect_success=False))


if __name__ == "__main__":
    unittest.main()
