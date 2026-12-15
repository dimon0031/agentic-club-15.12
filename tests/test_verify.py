import json
import tempfile
import unittest
from pathlib import Path

from verify_runs import verify


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.result = {"scenario_id": "example", "repeat": 1, "finished": True, "answer": "Готово",
                       "exit_code": 0, "duration_s": 5, "calls": [{"path": "/finish", "status": 200}]}

    def save(self, name="example.json"):
        (self.folder / name).write_text(json.dumps(self.result), encoding="utf-8")

    def test_complete_pack_without_private_checks(self):
        self.save()
        summary = verify([{"id": "example"}], self.folder, 1)
        self.assertFalse(summary["problems"])
        self.assertIsNone(summary["average_score"])

    def test_missing_repeat_is_reported(self):
        self.save()
        self.assertTrue(verify([{"id": "example"}], self.folder, 2)["problems"])

    def test_duplicate_and_failed_run_are_reported(self):
        self.result.update(timed_out=True, finished=False, duration_s=241)
        self.save()
        self.save("duplicate.json")
        self.assertGreaterEqual(len(verify([{"id": "example"}], self.folder, 1)["problems"]), 4)


if __name__ == "__main__":
    unittest.main()
