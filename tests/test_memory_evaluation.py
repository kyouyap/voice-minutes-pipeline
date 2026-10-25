import unittest

try:
    from voice_minutes.memory_evaluation import score_report
except ImportError:
    score_report = None


class MemoryEvaluationTests(unittest.TestCase):
    def report(self, rows, enrollment=("train",)):
        self.assertIsNotNone(score_report)
        return score_report(
            rows, model_id="model-a", enrollment_recordings=list(enrollment)
        )

    def test_recording_leakage_and_missing_unknown_controls_cannot_calibrate(self):
        rows = [
            {
                "recording_id": "train",
                "partition": "tuning",
                "expected": "a",
                "winner": "a",
                "score": 0.9,
                "margin": 0.2,
            }
        ]
        self.assertEqual(self.report(rows)["status"], "insufficient_data")
        self.assertIn("recording_partition_overlap", self.report(rows)["limitations"])
        rows[0]["recording_id"] = "tune"
        self.assertEqual(self.report(rows)["status"], "insufficient_data")

    def test_threshold_is_tuned_separately_and_bad_heldout_results_prevent_activation(
        self,
    ):
        rows = []
        for partition in ("tuning", "evaluation"):
            for i in range(5):
                rows.append(
                    {
                        "recording_id": partition + str(i % 2),
                        "partition": partition,
                        "expected": "a",
                        "winner": "a",
                        "score": 0.92,
                        "margin": 0.22,
                    }
                )
                rows.append(
                    {
                        "recording_id": partition + str(i % 2),
                        "partition": partition,
                        "expected": None,
                        "winner": "a",
                        "score": 0.65,
                        "margin": 0.05,
                    }
                )
        good = self.report(rows)
        self.assertEqual(good["status"], "calibrated")
        self.assertEqual(good["evaluation"]["wrong_names"], 0)
        self.assertEqual(good["evaluation"]["recognition_rate"], 1.0)
        rows[-1].update(score=0.99, margin=0.4)
        bad = self.report(rows)
        self.assertEqual(bad["status"], "failed_evaluation")
        self.assertEqual(bad["evaluation"]["wrong_names"], 1)
