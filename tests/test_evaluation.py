from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "audit" / "scripts"))
from evidence import AuditError
from report import render_evaluation, validate_evaluation


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.task = {"surface": "development", "case": "Maintain the search query builder.",
                     "rubric": "Award one point for each expected search result in the fixture.",
                     "required_check": "Existing search tests pass."}
        self.evaluation = {"decision": "Decide whether to retain the search query guide.", "tasks": [self.task],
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

    def test_accepts_feasible_threshold_without_pilot_and_legacy_plan_fields(self):
        rendered = render_evaluation(validate_evaluation(self.evaluation))
        self.assertIn("3 fresh, isolated replicates", rendered)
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


if __name__ == "__main__":
    unittest.main()
