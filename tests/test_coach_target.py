"""教練目標的測試 (只用暫存資料夾與虛構資料)"""
import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import body_tracker as bs

DAY = "2026-01-02"
COACH = {"kcal": 2000.0, "protein": 120.0, "fat": 60.0, "carbs": 245.0}


def with_coach(**changes):
    return {**bs.DEFAULT_PROFILE, "coach_target": {**COACH, **changes}}


def entry(burn=0.0, **food):
    return {"date": DAY, "time": "12:00", "kcal": 0.0, "protein": 0.0, "fat": 0.0, "carbs": 0.0,
            "burn": burn, "exercise": "", "did_lifting": False, **food}


class CoachCalculationTest(unittest.TestCase):
    def setUp(self):
        self.formula = bs.BodySystem(bs.DEFAULT_PROFILE)

    def judge(self, profile, record, lift_days=2):
        return bs.BodySystem(profile).judge(bs.summarize([record]), lift_days, True)

    def test_without_coach_target_formula_is_unchanged(self):
        # 70kg、體脂 22% 的虛構資料；改版前算出的數字
        for profile in (bs.DEFAULT_PROFILE, {**bs.DEFAULT_PROFILE, "coach_target": None}):
            me = bs.BodySystem(profile)
            for burn, kcal in ((0, 1638.0), (300, 1938.0)):
                target = me.daily_target(burn)
                self.assertAlmostEqual(target["kcal"], kcal)
                self.assertEqual((target["protein"], target["fat"]), (112, 56))
                self.assertAlmostEqual(target["carbs"], (kcal - 112 * 4 - 56 * 9) / 4)
            self.assertEqual(me.coach_notes(500), [])

    def test_exercise_does_not_raise_coach_target(self):
        me = bs.BodySystem(with_coach())
        self.assertEqual(me.daily_target(0), COACH)
        self.assertEqual(me.daily_target(500), COACH)

    def test_balance_still_uses_estimated_burn(self):
        record = entry(burn=200.0, **COACH)
        balance = self.judge(with_coach(), record)[0]
        self.assertAlmostEqual(balance, 2000 - (self.formula.tdee + 200))
        self.assertEqual(balance, self.judge(bs.DEFAULT_PROFILE, record)[0])

    def test_too_little_warning_is_kept(self):
        # 吃滿教練目標，但扣掉運動後能量不夠
        profile = with_coach(kcal=1650.0)
        _, result, warnings = self.judge(profile, entry(burn=300.0, kcal=1650.0, protein=120.0, fat=60.0, carbs=160.0))
        self.assertTrue(result.startswith("吃太少"))
        self.assertTrue(any("請多吃一點" in w for w in warnings))

    def test_reaching_coach_macros_is_not_reported_as_low(self):
        low = {"kcal": 1700.0, "protein": 100.0, "fat": 50.0, "carbs": 130.0}  # 都低於公式的標準
        record = entry(burn=10.0, **low)
        _, result, warnings = self.judge(with_coach(**low), record)
        self.assertNotIn("蛋白質不足", result)
        self.assertEqual(warnings, [])
        _, result, warnings = self.judge(bs.DEFAULT_PROFILE, record)
        self.assertIn("蛋白質不足", result)
        self.assertEqual(len(warnings), 2)

    def test_higher_coach_protein_is_used(self):
        record = entry(kcal=1700.0, protein=115.0, fat=60.0, carbs=175.0)
        self.assertIn("蛋白質不足", self.judge(with_coach(), record)[1])

    def test_safety_notes(self):
        def notes(kcal, burn=0):
            return "\n".join(bs.BodySystem(with_coach(kcal=kcal)).coach_notes(burn))

        self.assertEqual(notes(2000.0), "")
        self.assertIn("扣掉當天運動後", notes(2000.0, 500))
        self.assertNotIn("BMR", notes(2000.0, 500))
        self.assertIn("BMR", notes(1500.0))
        self.assertIn("即使不運動", notes(1500.0))


class CoachMenuTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name in ("PROFILE_FILE", "RECORD_FILE", "WEIGHT_FILE", "CHEAT_FILE", "EXCEL_FILE"):
            patcher = mock.patch.object(bs, name, Path(folder.name) / getattr(bs, name).name)
            patcher.start()
            self.addCleanup(patcher.stop)
        bs.save_json(bs.PROFILE_FILE, bs.DEFAULT_PROFILE)  # 沒有教練目標的舊檔

    def run_main(self, *answers):
        with mock.patch("builtins.input", side_effect=answers) as fake_input, \
             mock.patch("builtins.print") as fake_print:
            bs.main()
        self.assertEqual(fake_input.call_count, len(answers))
        return "\n".join(" ".join(map(str, call[0])) for call in fake_print.call_args_list)

    def saved(self):
        return json.loads(bs.PROFILE_FILE.read_text(encoding="utf-8"))

    def test_set_edit_and_clear(self):
        # 漏填會再問一次；打錯可返回
        self.run_main("10", "", "2000", "12", "-", "120", "60", "245", "1", "0")
        self.assertEqual(self.saved(), with_coach())
        # 只改熱量，其他按 Enter 沿用
        self.run_main("10", "1", "2100", "", "", "", "1", "0")
        self.assertEqual(self.saved(), with_coach(kcal=2100.0))
        # 修改個人資料不會弄丟教練目標
        self.run_main("8", "", "31", "", "", "", "", "", "", "1", "0")
        self.assertEqual(self.saved(), {**with_coach(kcal=2100.0), "age": 31})
        self.run_main("10", "2", "1", "0")
        self.assertEqual(self.saved(), {**bs.DEFAULT_PROFILE, "age": 31})

    def test_cancel_changes_nothing(self):
        self.run_main("10", "-", "0")
        self.assertEqual(self.saved(), bs.DEFAULT_PROFILE)
        bs.save_json(bs.PROFILE_FILE, with_coach())
        for answers in (("3",), ("-",), ("2", "2"), ("1", "-")):
            with self.subTest(answers=answers):
                self.run_main("10", *answers, "0")
                self.assertEqual(self.saved(), with_coach())

    def test_warnings_before_saving(self):
        shown = self.run_main("10", "1500", "120", "40", "245", "1", "0")
        for text in ("BMR", "差超過 10%", "脂肪低於一般建議"):
            self.assertIn(text, shown)
        shown = self.run_main("10", "1", "2000", "120", "60", "245", "1", "0")
        self.assertNotIn("！", shown)

    def test_header_when_target_has_no_deficit(self):
        bs.save_json(bs.PROFILE_FILE, with_coach(kcal=3000.0))
        self.assertIn("無法估算天數", self.run_main("0"))

    def test_summary_and_excel_show_same_remaining(self):
        bs.save_json(bs.PROFILE_FILE, with_coach())
        bs.save_json(bs.RECORD_FILE, [entry(burn=500.0, kcal=1500.0, protein=100.0, fat=50.0, carbs=200.0)])
        shown = self.run_main("4", DAY, "7", "0")
        for text in ("還可吃 500kcal", "還差 20g", "還差 10g", "還可吃 45g", "扣掉當天運動後"):
            self.assertIn(text, shown)
        with zipfile.ZipFile(bs.EXCEL_FILE) as z:
            sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
        cells = dict(re.findall(r'<c r="([J-M]3)" s="\d+"><v>([^<]+)</v>', sheet))
        self.assertEqual({k: float(v) for k, v in cells.items()}, {"J3": 500, "K3": 20, "L3": 10, "M3": 45})


if __name__ == "__main__":
    unittest.main()
