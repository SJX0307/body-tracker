"""目標設定 (減脂 / 維持 / 增肌) 的測試 (只用暫存資料夾與虛構資料)"""
import json
import sys
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import body_tracker as bs

# 虛構資料：男 170cm 70kg 體脂 22% → 除脂體重 54.6kg，不含運動總消耗約 1859 kcal
DAY = "2026-01-02"
COACH = {"kcal": 1700.0, "protein": 120.0, "fat": 60.0, "carbs": 170.0}


def with_goal(direction, weight=75.0, body_fat=22.0, surplus=200.0, **changes):
    goal = {"direction": direction, "shape": "2", "weight_kg": weight, "body_fat": body_fat}
    if direction == bs.GAIN:
        goal["surplus"] = surplus
    return {**bs.DEFAULT_PROFILE, "goal": goal, **changes}


def food(kcal, protein=120.0, fat=60.0, carbs=250.0, burn=0.0, day=DAY):
    return {"date": day, "time": "12:00", "kcal": kcal, "protein": protein, "fat": fat, "carbs": carbs,
            "burn": burn, "exercise": "", "did_lifting": False}


class EstimateTest(unittest.TestCase):
    def estimate(self, *args):
        return bs.estimate_goal(bs.DEFAULT_PROFILE, 70.0, *args)[:2]

    def test_weight_uses_shape_body_fat(self):
        self.assertEqual(self.estimate(bs.GAIN, "weight", 75.0, "2"), (75.0, 16))

    def test_lean_mass_uses_shape_body_fat(self):
        weight, body_fat = self.estimate(bs.GAIN, "lean", 58.8, "2")
        self.assertAlmostEqual(weight, 70.0)
        self.assertEqual(body_fat, 16)

    def test_body_fat_when_losing_keeps_lean_mass(self):
        weight, _ = self.estimate(bs.LOSE, "body_fat", 18.0)
        self.assertAlmostEqual(weight * 0.82, 54.6)

    def test_body_fat_when_maintaining_keeps_weight(self):
        self.assertEqual(self.estimate(bs.MAINTAIN, "body_fat", 18.0), (70.0, 18.0))

    def test_body_fat_when_gaining_uses_height_or_first_stage(self):
        weight, _ = self.estimate(bs.GAIN, "body_fat", 20.0, "3")  # 19.5 * 1.7^2 = 56.4
        self.assertAlmostEqual(weight * 0.8, 19.5 * 1.7 ** 2)
        weight, _ = self.estimate(bs.GAIN, "body_fat", 20.0, "1")  # 參考值低於目前 + 1.5kg
        self.assertAlmostEqual(weight * 0.8, 54.6 + 1.5)


class CalculationTest(unittest.TestCase):
    def judge(self, profile, record, lift_days=2, **options):
        return bs.BodySystem(profile).judge(bs.summarize([record]), lift_days, True, **options)[1]

    def test_daily_target_follows_direction(self):
        tdee = bs.BodySystem(bs.DEFAULT_PROFILE).tdee
        for direction, change in ((bs.LOSE, None), (bs.MAINTAIN, 0), (bs.GAIN, 200)):
            for burn in (0, 300):
                kcal = bs.BodySystem(with_goal(direction)).daily_target(burn)["kcal"]
                if change is None:  # 目標設定選減脂，結果和舊檔相同
                    self.assertEqual(kcal, bs.BodySystem(bs.DEFAULT_PROFILE).daily_target(burn)["kcal"])
                else:
                    self.assertAlmostEqual(kcal, tdee + burn + change)

    def test_gain_judgement(self):
        gain = with_goal(bs.GAIN)
        for kcal, text in ((1700.0, "增肌會比較慢"), (1900.0, "還差一點"), (2059.0, "增肌條件良好"),
                           (2600.0, "供參考")):
            self.assertIn(text, self.judge(gain, food(kcal)))
        self.assertIn("蛋白質不足", self.judge(gain, food(2059.0, protein=50.0)))
        self.assertTrue(self.judge(gain, food(1000.0)).startswith("吃太少"))
        self.assertIn("不判定為吃太多", self.judge(gain, food(2600.0), cheat=True))

    def test_reaching_small_surplus_target_is_good(self):
        self.assertIn("增肌條件良好", self.judge(with_goal(bs.GAIN, surplus=50.0), food(1909.0)))

    def test_maintain_judgement(self):
        maintain = with_goal(bs.MAINTAIN)
        for kcal, text in ((1700.0, "比維持量低"), (1859.0, "符合維持目標"), (2200.0, "比維持量高")):
            self.assertIn(text, self.judge(maintain, food(kcal)))

    def test_coach_target_wins_and_conflict_is_noted(self):
        me = bs.BodySystem(with_goal(bs.GAIN, coach_target=COACH))
        self.assertEqual(me.daily_target(300), COACH)
        self.assertIn("和增肌方向不同", "".join(me.coach_notes(0)))
        self.assertIn("無法估算時間", bs.goal_progress(me))
        self.assertEqual(bs.BodySystem({**bs.DEFAULT_PROFILE, "coach_target": COACH}).coach_notes(0), [])

    def test_progress(self):
        self.assertIn("約 14-29 週", bs.goal_progress(bs.BodySystem(with_goal(bs.GAIN))))
        self.assertIn("已達到目標體重", bs.goal_progress(bs.BodySystem(with_goal(bs.GAIN), 76.0)))
        self.assertIn("需減脂 3.4kg", bs.goal_progress(bs.BodySystem(with_goal(bs.LOSE, 66.6, 18.0))))

    def test_trend(self):
        def trend(rate, *direction):
            weights = {bs.days_back(DAY, i): 70.0 * (1 + rate / 100 if i < 7 else 1) for i in range(14)}
            return bs.weight_trend(weights, DAY, *direction)

        for rate, text in ((-0.5, "下降中"), (0, "調高一點"), (0.2, "緩慢上升"), (0.4, "符合增肌參考值"),
                           (0.9, "上升較快")):
            self.assertIn(text, trend(rate, bs.GAIN))
        self.assertIn("符合目標", trend(0.2, bs.MAINTAIN))
        self.assertIn("下降太快", trend(-1.5, bs.MAINTAIN))
        self.assertIn("下降速度合理", trend(-0.5))
        self.assertIn("先檢查漏記", trend(0.4))  # 沒有目標設定時維持原本的文字

    def test_health_notes(self):
        def notes(goal, **changes):
            profile = {**goal, **changes}
            return "\n".join(bs.goal_notes(profile, profile["goal"], 70.0))

        self.assertEqual(notes(with_goal(bs.LOSE, 66.6, 18.0)), "")
        for text, goal, changes in (
                ("過低", with_goal(bs.GAIN, body_fat=5.0), {}),
                ("過低", with_goal(bs.GAIN, body_fat=13.0), {"sex": "女"}),
                ("過輕", with_goal(bs.LOSE, 50.0, 18.0), {}),
                ("超過體重的 1%", with_goal(bs.LOSE, 66.6, 18.0), {"deficit": 800.0}),
                ("20%", with_goal(bs.GAIN, surplus=600.0), {}),
                ("未滿 18 歲", with_goal(bs.GAIN), {"age": 16}),
                ("沒有高於目前體重", with_goal(bs.GAIN, 68.0), {}),
                ("同時要減少", with_goal(bs.GAIN, 72.0, 12.0), {}),
                ("會少掉約", with_goal(bs.LOSE, 60.0, 16.0), {})):
            with self.subTest(text=text):
                self.assertIn(text, notes(goal, **changes))


class GoalMenuTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name in ("PROFILE_FILE", "RECORD_FILE", "WEIGHT_FILE", "CHEAT_FILE", "EXCEL_FILE"):
            patcher = mock.patch.object(bs, name, Path(folder.name) / getattr(bs, name).name)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_main(self, *answers):
        with mock.patch("builtins.input", side_effect=answers) as fake_input, \
             mock.patch("builtins.print") as fake_print:
            bs.main()
        self.assertEqual(fake_input.call_count, len(answers))
        return "\n".join(" ".join(map(str, call[0])) for call in fake_print.call_args_list)

    def saved(self):
        return json.loads(bs.PROFILE_FILE.read_text(encoding="utf-8"))

    def test_old_profile_is_untouched_until_goal_is_set(self):
        bs.save_json(bs.PROFILE_FILE, bs.DEFAULT_PROFILE)
        shown = self.run_main("12", "3", "-", "-", "0")
        self.assertEqual(self.saved(), bs.DEFAULT_PROFILE)
        self.assertIn("需減脂 3.4kg", shown)
        self.assertNotIn("目標方向：", shown)

    def test_gain_from_weight(self):
        bs.save_json(bs.PROFILE_FILE, bs.DEFAULT_PROFILE)
        # 增肌 → 目標體重 74 → 力量厚實 → 採用推算 → 預設盈餘 → 儲存
        shown = self.run_main("12", "3", "1", "", "74", "3", "", "", "", "1", "0")
        self.assertEqual(self.saved()["goal"], {"direction": "gain", "shape": "3", "weight_kg": 74.0,
                                                "body_fat": 20, "surplus": 190})
        for text in ("除脂體重約 59.2kg", "粗估，和各機器", "約 11-23 週"):
            self.assertIn(text, shown)

    def test_gain_from_skeletal_muscle_uses_same_report(self):
        bs.save_json(bs.PROFILE_FILE, bs.DEFAULT_PROFILE)
        # 目前骨骼肌 30kg、目標 31.5kg → 除脂體重等比例增加 5%；體脂改成 21
        shown = self.run_main("12", "3", "3", "1", "30", "31.5", "3", "", "21", "250", "1", "0")
        goal = self.saved()["goal"]
        self.assertAlmostEqual(goal["weight_kg"], 54.6 * 1.05 / 0.8)
        self.assertEqual((goal["body_fat"], goal["surplus"]), (21, 250))
        self.assertIn("骨骼肌重約 31.1kg (依你的報告比例估計)", shown)

    def test_lose_and_maintain_skip_unused_questions(self):
        bs.save_json(bs.PROFILE_FILE, bs.DEFAULT_PROFILE)
        self.run_main("12", "1", "2", "17", "", "", "350", "1", "0")
        saved = self.saved()
        self.assertEqual((saved["deficit"], saved["target_body_fat"], saved["goal"]["shape"]), (350, 17, None))
        self.run_main("12", "2", "2", "20", "", "", "1", "0")
        self.assertEqual((self.saved()["goal"]["direction"], self.saved()["goal"]["weight_kg"]), ("maintain", 70))

    def test_first_run_asks_goal_before_saving(self):
        basics = ("2", "28", "160", "50", "25", "1")
        # 在目標設定第一題返回 → 個人資料保留，按 Enter 沿用
        shown = self.run_main(*basics, "-", "", "", "", "", "", "",
                              "3", "1", "52", "2", "", "", "", "1", "0")
        saved = self.saved()
        self.assertEqual((saved["sex"], saved["weight_kg"], saved["goal"]["direction"]), ("女", 50, "gain"))
        self.assertIn("目標方向：增肌", shown)

    def test_editing_profile_keeps_goal(self):
        bs.save_json(bs.PROFILE_FILE, with_goal(bs.GAIN))
        shown = self.run_main("8", "", "", "", "72", "", "", "1", "0")
        self.assertEqual(self.saved(), {**with_goal(bs.GAIN), "weight_kg": 72})
        self.assertIn("請用選單 12 重新設定", shown)

    def test_today_summary_and_excel_for_gain(self):
        today = date.today().isoformat()
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        bs.save_json(bs.PROFILE_FILE, with_goal(bs.GAIN))
        bs.save_json(bs.RECORD_FILE, [food(1000.0, 60.0, 30.0, 120.0, day=today), food(2100.0, day=yesterday)])
        bs.save_json(bs.CHEAT_FILE, [yesterday])
        shown = self.run_main("4", "", "7", "0")
        for text in ("離增肌目標還差約 1059 kcal", "還差 1059kcal", "比目標多 41kcal", "不需要再加量", "約 2059 kcal"):
            self.assertIn(text, shown)

        def sheet():
            with zipfile.ZipFile(bs.EXCEL_FILE) as z:
                return z.read("xl/worksheets/sheet1.xml").decode("utf-8")

        self.assertNotIn("conditionalFormatting", sheet())
        bs.save_json(bs.PROFILE_FILE, bs.DEFAULT_PROFILE)
        self.run_main("7", "0")
        self.assertIn("conditionalFormatting", sheet())


if __name__ == "__main__":
    unittest.main()
