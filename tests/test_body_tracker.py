import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import body_tracker as bs


def entry(day, lifting=False):
    return {"date": day, "time": "12:00", "kcal": 500.0, "protein": 30.0, "fat": 10.0,
            "carbs": 60.0, "burn": 0.0, "exercise": "", "did_lifting": lifting}


class BodySystemTest(unittest.TestCase):
    def setUp(self):
        self.me = bs.BodySystem(bs.DEFAULT_PROFILE)

    def test_target_never_below_bmr(self):
        self.assertGreaterEqual(self.me.daily_target(0)["kcal"], self.me.bmr)

    def test_unfinished_day_is_not_judged(self):
        total = bs.summarize([entry("2026-01-01")])
        self.assertTrue(self.me.judge(total, 0, False)[1].startswith("進行中"))

    def test_lift_days_window(self):
        records = [entry(d, True) for d in ("2026-01-01", "2026-01-07", "2026-01-07")]
        self.assertEqual(bs.lift_days(records, "2026-01-07"), 2)
        self.assertEqual(bs.lift_days(records, "2026-01-08"), 1)

    def test_export_creates_valid_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "r.xlsx"
            with mock.patch.object(bs, "EXCEL_FILE", out):
                bs.export_excel(bs.DEFAULT_PROFILE, [entry("2026-01-01")], {"2026-01-02": 55.0})
            with zipfile.ZipFile(out) as z:
                self.assertIsNone(z.testzip())

    def test_corrupt_json_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "bad.json"):
                bs.load_json(bad, [])


if __name__ == "__main__":
    unittest.main()
