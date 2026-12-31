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

    def run_inputs(self, func, *answers):
        with mock.patch("builtins.input", side_effect=answers), \
             mock.patch.object(bs, "save_json"), mock.patch("builtins.print"):
            return func()

    def test_food_back_keeps_other_fields(self):
        records = []
        # 蛋白質打錯 → 返回重填；確認時選 2 → 重填碳水
        self.run_inputs(lambda: bs.add_food(self.me, records, "2026-01-01"),
                        "500", "99", "-", "30", "10", "1", "2", "60", "1")
        r = records[0]
        self.assertEqual((r["kcal"], r["protein"], r["fat"], r["carbs"]), (500, 30, 10, 60))

    def test_exercise_back_changes_branch(self):
        records = []
        self.run_inputs(lambda: bs.add_exercise(self.me, records, "2026-01-01"),
                        "30", "1", "-", "-", "0", "1", "3,4", "1", "-", "2", "1", "1")
        self.assertTrue(records[0]["did_lifting"])
        self.assertIn("臀12下x4組", records[0]["exercise"])
        self.assertNotIn("慢跑", records[0]["exercise"])

    def test_profile_uses_numbers(self):
        p = self.run_inputs(lambda: bs.edit_profile(bs.DEFAULT_PROFILE),
                            "2", "", "", "", "", "", "3", "", "1")
        self.assertEqual((p["sex"], p["activity"], p["age"]), ("女", 1.5, 30))

    def test_back_on_first_question_cancels(self):
        with self.assertRaises(bs.Back):
            self.run_inputs(lambda: bs.add_food(self.me, [], "2026-01-01"), "-")


if __name__ == "__main__":
    unittest.main()
