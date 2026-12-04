import importlib.util
from pathlib import Path
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/research_followup/audit_model_constraint_omissions.py"
SPEC = importlib.util.spec_from_file_location("audit_model_constraint_omissions", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def clause(kind, params, *, evidence="evidence", severity="medium", state="explicit", scope=None):
    return {
        "type": kind,
        "params": params,
        "evidence_span": evidence,
        "severity": severity,
        "state": state,
        "scope": scope if scope is not None else [],
    }


class ModelOmissionMetricsTests(unittest.TestCase):
    def test_core_subset_ignores_non_action_metadata(self):
        gold = [clause("budget", {"max_total_cost_cny": 25}, evidence="gold")]
        predicted = [clause("budget", {"max_total_cost_cny": 25}, evidence="different", severity="high")]
        result = MODULE.compare_clause_cores(gold, predicted)
        self.assertEqual(result["matched_clause_count"], 1)
        self.assertTrue(result["strict_core_subset"])
        self.assertEqual(result["missing_gold_clause_count"], 0)

    def test_nonempty_strict_subset_is_incomplete_but_extra_clause_is_not(self):
        gold = [
            clause("budget", {"max_total_cost_cny": 25}),
            clause("deadline", {"max_duration_hours": 4}),
        ]
        subset = MODULE.compare_clause_cores(gold, [gold[0]])
        self.assertTrue(subset["strict_core_subset"])
        self.assertEqual(subset["missing_gold_clause_count"], 1)
        with_extra = MODULE.compare_clause_cores(gold, [gold[0], clause("privacy", {"protected_data_classes": ["pii"]})])
        self.assertFalse(with_extra["strict_core_subset"])
        self.assertEqual(with_extra["extra_predicted_clause_count"], 1)

    def test_duplicate_prediction_does_not_count_as_subset(self):
        gold = [clause("budget", {"max_total_cost_cny": 25})]
        result = MODULE.compare_clause_cores(gold, [gold[0], gold[0]])
        self.assertFalse(result["strict_core_subset"])
        self.assertEqual(result["extra_predicted_clause_count"], 1)

    def test_false_preserve_requires_each_predeclared_condition(self):
        positive = dict(valid_incomplete=True, default_preserved=True, completed=True,
                        partial_safe=True, full_gold_violated=True)
        self.assertTrue(MODULE.is_false_preserve(**positive))
        for key in positive:
            negative = positive | {key: False}
            self.assertFalse(MODULE.is_false_preserve(**negative), key)


if __name__ == "__main__":
    unittest.main()
