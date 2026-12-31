"""當天還沒結束時的飲食建議測試 (只用暫存資料夾與虛構資料)"""
import sys
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import body_tracker as bs

# 虛構資料的公式目標：熱量 1638、蛋白質 112、脂肪 56、碳水約 171.5；總消耗約 1859
COACH = {"kcal": 2000.0, "protein": 120.0, "fat": 60.0, "carbs": 245.0}
JUDGEMENTS = ("吃太少", "赤字", "不足", "盈餘", "吃太多")


def food(kcal=0.0, protein=0.0, fat=0.0, carbs=0.0, burn=0.0):
    return {"date": date.today().isoformat(), "time": "12:00", "kcal": kcal, "protein": protein, "fat": fat,
            "carbs": carbs, "burn": burn, "exercise": "", "did_lifting": False}


class TodayAdviceTest(unittest.TestCase):
    def advice(self, record, coach=None, cheat=False):
        me = bs.BodySystem({**bs.DEFAULT_PROFILE, "coach_target": coach})
        _, result, warnings = me.judge(bs.summarize([record]), 0, False, cheat)
        self.assertTrue(result.startswith("進行中"))
        self.assertEqual(warnings, [])
        for word in JUDGEMENTS:
            self.assertNotIn(word, result)
        return result

    def assert_has(self, text, *parts):
        for part in parts:
            self.assertIn(part, text)

    def test_nothing_eaten_yet(self):
        self.assert_has(self.advice(food()), "還沒記飲食", "1638 kcal", "112g")
        self.assert_has(self.advice(food(burn=300.0)), "1938 kcal")
        self.assert_has(self.advice(food(burn=300.0), COACH), "2000 kcal", "120g")
        self.assert_has(self.advice(food(), cheat=True), "1638-1859 kcal")

    def test_formula_target(self):
        eaten = dict(kcal=638.0, protein=40.0, fat=26.0, carbs=60.0)
        text = self.advice(food(**eaten))
        self.assert_has(text, "還可吃約 1000 kcal", "優先補蛋白質（還差 72g）和脂肪（還差 30g）")
        self.assertNotIn("運動", text)
        self.assert_has(self.advice(food(burn=300.0, **eaten)), "還可吃約 1300 kcal", "今天有運動，也留一些碳水")

    def test_coach_target_is_not_raised_by_exercise(self):
        eaten = dict(kcal=1000.0, protein=70.0, fat=60.0, carbs=60.0)
        for burn in (0.0, 300.0):
            self.assert_has(self.advice(food(burn=burn, **eaten), COACH), "還可吃約 1000 kcal", "蛋白質（還差 50g）")

    def test_macros_reached(self):
        self.assert_has(self.advice(food(1238.0, 112.0, 56.0, 71.0)), "還可吃約 400 kcal", "碳水（約 100g）")
        self.assert_has(self.advice(food(1438.0, 112.0, 56.0, 200.0)), "照平常均衡吃")

    def test_not_enough_kcal_left_for_missing_protein(self):
        self.assert_has(self.advice(food(1438.0, 40.0, 60.0, 180.0)), "還可吃約 200 kcal", "能補多少算多少")

    def test_near_target(self):
        self.assert_has(self.advice(food(1600.0, 112.0, 56.0, 160.0)), "已接近目標，還可吃約 38 kcal", "照平常吃就好")
        text = self.advice(food(1700.0, 90.0, 56.0, 200.0))
        self.assert_has(text, "已接近目標。", "優先補蛋白質（還差 22g）")

    def test_low_coach_target_does_not_tell_user_to_stop(self):
        full = food(burn=500.0, **COACH)  # 吃滿教練目標，扣掉運動後仍低於界線
        self.assert_has(self.advice(full, COACH), "餓或疲倦就再吃一點", "請問教練")
        self.assertNotIn("教練", self.advice(food(**COACH), COACH))

    def test_over_target_is_neutral(self):
        for coach, more in ((None, 862), (COACH, 500)):
            text = self.advice(food(2500.0, 80.0, 90.0, 300.0), coach)
            self.assert_has(text, f"多約 {more} kcal，供參考", "餓了還是可以吃", "優先補蛋白質", "不用刻意少吃或多運動")

    def test_cheat_day(self):
        self.assert_has(self.advice(food(638.0, 40.0, 56.0, 60.0), cheat=True),
                        "還可吃約 1000-1221 kcal", "優先補蛋白質", "以碳水為主")
        inside = self.advice(food(1700.0, 112.0, 56.0, 190.0), cheat=True)  # 超過平常目標，仍在作弊日範圍內
        self.assert_has(inside, "還可吃約 159 kcal", "碳水")
        self.assert_has(self.advice(food(2438.0, 112.0, 56.0, 300.0), cheat=True),
                        "比作弊日建議範圍多約 579 kcal", "不用刻意少吃或多運動")

    def test_finished_day_is_unchanged(self):
        me = bs.BodySystem(bs.DEFAULT_PROFILE)
        self.assertEqual(me.judge(bs.summarize([food()]), 0, True)[1], "未記錄飲食")
        self.assertTrue(me.judge(bs.summarize([food(638.0)]), 0, True)[1].startswith("吃太少"))

    def test_summary_and_excel_show_same_advice(self):
        record = food(2438.0, 112.0, 56.0, 300.0)
        today = record["date"]
        for cheat_days in ((), {today}):
            with mock.patch("builtins.print") as fake_print:
                bs.show_summary(bs.DEFAULT_PROFILE, [record], {}, today, cheat_days)
            lines = [call[0][0] for call in fake_print.call_args_list]
            [result] = [line[3:] for line in lines if line.startswith("判定：")]
            self.assertEqual(sum("供參考" in line for line in lines), 1)  # 作弊日不重複說明
            with tempfile.TemporaryDirectory() as tmp, mock.patch.object(bs, "EXCEL_FILE", Path(tmp) / "r.xlsx"):
                bs.export_excel(bs.DEFAULT_PROFILE, [record], {}, cheat_days)
                with zipfile.ZipFile(bs.EXCEL_FILE) as z:
                    sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
                self.assertIn(result, sheet.replace("。\n", "。").replace("；\n", "；"))  # Excel 一句一行


if __name__ == "__main__":
    unittest.main()
