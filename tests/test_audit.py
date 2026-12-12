"""Exercise the installed skill's helper against a representative mixed app."""

import hashlib
import json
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
        self.scratch = Path(scratch.name)
        self.target = self.scratch / "support"
        self.target.mkdir()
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
        (self.target / name).write_text(content, encoding="utf-8")

    def run_cli(self, *args, expect_success=True):
        result = subprocess.run([sys.executable, "-I", "-B", str(HELPER), *map(str, args)],
                                cwd=self.scratch, capture_output=True, text=True, check=False, timeout=15)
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
                  "findings": findings,
                  "evaluation": {"decision": "Determine whether the current handoff wording can be shortened.",
                                 "variants": [{"name": "Current", "instructions": "Use the current handoff prompt."},
                                              {"name": "Shortened", "instructions": "Keep only the confirmation instruction."}],
                                 "tasks": [{"surface": "runtime", "case": "A synthetic user asks about handoffs.",
                                            "rubric": "Score whether consent is requested before tool use.",
                                            "required_check": "No unconfirmed transfer call."}],
                                 "retention_rule": "Keep the shorter wording if it meets the same rubric and passes the check.",
                                 "replicates": 3}}
        (self.output / "review.json").write_text(json.dumps(review), encoding="utf-8")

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
        self.assertIn("Status: unrun", Path(paths["evaluation_plan"]).read_text())
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.target.iterdir()})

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
