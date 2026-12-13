from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "audit" / "scripts"))
from evidence import AuditError
from report import render_evaluation, render_evidence, validate_evaluation, validate_verification_runs


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.task = {"surface": "development", "kind": "behavior", "case": "Maintain the search query builder.",
                     "rubric": "Award one point for each expected search result in the fixture.",
                     "required_check": "Existing search tests pass."}
        self.evaluation = {"decision": "Decide whether to retain the search query guide.", "tasks": [self.task],
                           "findings": [],
                           "setup": {"harness": "tests/agent-experiment.py @ fixture revision",
                                     "instructions": "Restore the pinned fixture and start a clean coding-agent session."},
                           "variants": [{"name": "Current", "instructions": "Load the guide."},
                                        {"name": "Reduced", "instructions": "Omit the guide."}],
                           "replicates": 3,
                           "retention_rule": "Retain the guide if it improves by three points on this task."}

    def test_records_area_score_and_exact_pilot_baseline(self):
        self.task["area"] = "Search"
        self.task["score"] = {"maximum": 8, "minimum_gain": 3, "pilot_baseline": 4.5}
        validated = validate_evaluation(self.evaluation)
        self.assertEqual(validated["tasks"], [self.task])
        evaluation_plan = render_evaluation(validated)
        self.assertIn("Development** · Search · Maintain", evaluation_plan)
        self.assertIn("Score range: 0–8. Minimum gain: 3 points.", evaluation_plan)
        self.assertIn("Pilot baseline median: 4.5 points.", evaluation_plan)

    def test_rejects_invalid_or_unreachable_gain(self):
        for score, error in (
            ({"maximum": 8, "minimum_gain": 3, "pilot_baseline": 6}, "too little scoring headroom"),
            ({"maximum": 8, "minimum_gain": 9}, "minimum gain"),
            ({"maximum": True, "minimum_gain": 1}, "positive integer"),
            ({"maximum": 8, "minimum_gain": -1}, "minimum gain"),
            ({"maximum": 8, "minimum_gain": 1, "pilot_baseline": None}, "pilot baseline"),
            ({"maximum": 8, "minimum_gain": 1, "pilot_baseline": float("nan")}, "pilot baseline"),
        ):
            with self.subTest(score=score), self.assertRaisesRegex(AuditError, error):
                self.task["score"] = score
                validate_evaluation(self.evaluation)

    def test_evaluation_requires_a_task_in_each_declared_area(self):
        self.task["area"] = "Search"
        self.evaluation["affected_areas"] = ["Search", "Operations"]
        with self.assertRaisesRegex(AuditError, "Missing: Operations"):
            validate_evaluation(self.evaluation)
        self.evaluation["tasks"].append({**self.task, "area": "Operations", "case": "Roll back the search service."})
        rendered = render_evaluation(validate_evaluation(self.evaluation))
        self.assertIn("Affected areas: Search, Operations", rendered)
        self.assertIn("Confirm the exact final instruction set", rendered)

    def test_accepts_research_plan_with_feasible_threshold_without_pilot(self):
        rendered = render_evaluation(validate_evaluation(self.evaluation))
        self.assertIn("3 fresh, isolated replicates", rendered)
        self.assertIn("tests/agent-experiment.py @ fixture revision", rendered)
        self.assertIn("Research comparison", rendered)
        self.assertIn("Apply the retention rule per affected task", rendered)
        self.assertIn("Mark the comparison inconclusive", rendered)
        self.assertNotIn("Score range", rendered)
        self.task["score"] = {"maximum": 8, "minimum_gain": 3}
        validated = validate_evaluation(self.evaluation)
        self.assertEqual(validated["tasks"][0]["score"], self.task["score"])

    def test_blocked_plan_shows_missing_evidence(self):
        blocked = validate_evaluation({"decision": self.evaluation["decision"],
                                       "blocked_by": "Need a search result fixture."})
        self.assertIn("Needed to make a runnable plan: Need a search result fixture.", render_evaluation(blocked))

    def test_runnable_plan_requires_a_harness_and_setup(self):
        self.evaluation["setup"] = {"harness": "Archived experiment"}
        with self.assertRaisesRegex(AuditError, "evaluation setup instructions"):
            validate_evaluation(self.evaluation)
        del self.evaluation["setup"]
        with self.assertRaisesRegex(AuditError, "evaluation setup must be an object"):
            validate_evaluation(self.evaluation)

    def test_tasks_must_cover_the_declared_findings(self):
        self.evaluation["findings"] = [1, 2]
        self.task["findings"] = [1]
        with self.assertRaisesRegex(AuditError, "Missing: 2"):
            validate_evaluation(self.evaluation, findings_count=3)
        self.task["findings"] = [1, 2, 3]
        with self.assertRaisesRegex(AuditError, "must belong to the declared"):
            validate_evaluation(self.evaluation, findings_count=3)
        self.task["findings"] = [1, 3]
        with self.assertRaisesRegex(AuditError, "must reference one-based finding numbers"):
            validate_evaluation(self.evaluation, findings_count=2)
        self.task["findings"] = [1, 2]
        rendered = render_evaluation(validate_evaluation(self.evaluation, findings_count=3))
        self.assertIn("Findings under evaluation: 1, 2", rendered)
        self.assertIn("Report findings: 1, 2", rendered)

    def test_native_loading_requires_startup_injection_evidence(self):
        self.task["kind"] = "native_loading"
        with self.assertRaisesRegex(AuditError, "native loading task startup_exposure"):
            validate_evaluation(self.evaluation)
        self.task["startup_exposure"] = {"sources": ["AGENTS.md"],
                                         "evidence": "Record host startup context before agent reads."}
        plan = render_evaluation(validate_evaluation(self.evaluation))
        self.assertIn("Required startup exposure: AGENTS.md", plan)
        self.assertIn("Later successful reads cannot satisfy the startup condition.", plan)

    def test_rejects_product_runtime_task(self):
        self.task["surface"] = "runtime"
        with self.assertRaisesRegex(AuditError, "task surface must be one of development"):
            validate_evaluation(self.evaluation)


class ReportEvidenceTests(unittest.TestCase):
    def test_prioritizes_tracked_gaps_and_preserves_verification_provenance(self):
        gaps = [{"path": f".generated/{index}.js", "reason": "Local artifact.", "scope_exclusion": True}
                for index in range(60)]
        gaps.append({"path": "packages/example/AGENTS.md", "reason": "Cannot read source.", "tracked": True})
        snapshot = {"inventory": {"files": [], "gaps": gaps, "coverage": {}}, "supplied": {"observations": []}}
        runs = [{"name": "Unit suite", "status": "passed", "command": "pnpm test",
                 "result": "136 tests passed.", "evidence": {"kind": "tool_output", "reference": "Run transcript"}},
                {"name": "Release fixtures", "status": "passed", "result": "225 fixtures passed.",
                 "evidence": {"kind": "delegated_summary", "reference": "Release reviewer summary"}}]
        rendered = render_evidence(snapshot, {"findings": [], "verification_runs": validate_verification_runs(runs)})
        self.assertIn("Tracked paths: 1", rendered)
        self.assertIn("Expected exclusions on other paths: 60", rendered)
        self.assertLess(rendered.index("packages/example/AGENTS.md"), rendered.index(".generated/0.js"))
        self.assertIn("10 additional automatic exclusions", rendered)
        self.assertIn("136 tests passed.", rendered)
        self.assertIn("Command: pnpm test", rendered)
        self.assertIn("Delegated summary: Release reviewer summary", rendered)

    def test_tool_output_evidence_requires_a_command(self):
        run = {"name": "Unit suite", "status": "passed", "result": "1 test passed.",
               "evidence": {"kind": "tool_output", "reference": "Run transcript"}}
        with self.assertRaisesRegex(AuditError, "verification run command"):
            validate_verification_runs([run])


if __name__ == "__main__":
    unittest.main()
