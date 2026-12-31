"""作弊日的測試 (只用暫存資料夾與虛構資料)"""
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import body_tracker as bs

BEFORE, DAY, AFTER = "2026-01-01", "2026-01-02", "2026-01-03"


def entry(day, kcal=4000.0, **changes):
    return {"date": day, "time": "12:00", "kcal": kcal, "protein": 120.0, "fat": 100.0, "carbs": 500.0,
            "burn": 0.0, "exercise": "", "did_lifting": False, **changes}


class CheatDayTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        for name in ("PROFILE_FILE", "RECORD_FILE", "WEIGHT_FILE", "CHEAT_FILE", "EXCEL_FILE"):
            patcher = mock.patch.object(bs, name, self.dir / getattr(bs, name).name)
            patcher.start()
            self.addCleanup(patcher.stop)
        bs.save_json(bs.PROFILE_FILE, bs.DEFAULT_PROFILE)
        bs.save_json(bs.RECORD_FILE, [entry(BEFORE), entry(DAY), entry(AFTER)])

    def run_main(self, *answers):
        with mock.patch("builtins.input", side_effect=answers) as fake_input, \
             mock.patch("builtins.print") as fake_print:
            bs.main()
        self.assertEqual(fake_input.call_count, len(answers))
        return "\n".join(" ".join(map(str, call[0])) for call in fake_print.call_args_list)

    def summary(self, day, cheat_days=()):
        with mock.patch("builtins.print") as fake_print:
            bs.show_summary(bs.DEFAULT_PROFILE, bs.load_records(), {}, day, cheat_days)
        return "\n".join(call[0][0] for call in fake_print.call_args_list)

    def saved(self):
        return json.loads(bs.CHEAT_FILE.read_text(encoding="utf-8"))

    def test_mark_and_cancel_from_menu(self):
        records = bs.RECORD_FILE.read_bytes()
        self.run_main("11", DAY, "1", "11", BEFORE, "1", "0")
        self.assertEqual(self.saved(), [BEFORE, DAY])
        self.run_main("11", DAY, "1", "0")  # 重新開啟後仍記得，再選一次就取消
        self.assertEqual(self.saved(), [BEFORE])
        self.assertEqual(bs.RECORD_FILE.read_bytes(), records)

    def test_declining_changes_nothing(self):
        self.run_main("11", DAY, "2", "11", DAY, "-", "-", "0")
        self.assertFalse(bs.CHEAT_FILE.exists())

    def test_no_cheat_file_works_as_before(self):
        shown = self.run_main("4", DAY, "7", "0")
        self.assertIn("已超過", shown)
        self.assertNotIn("(作弊日)", shown)
        self.assertFalse(bs.CHEAT_FILE.exists())

    def test_numbers_are_shown_but_not_judged_as_too_much(self):
        normal, cheat = self.summary(DAY), self.summary(DAY, {DAY})
        self.assertIn("熱量盈餘，且", normal)
        self.assertIn("(作弊日)", cheat)
        self.assertIn("不判定為吃太多", cheat)
        self.assertNotIn("已超過", cheat)
        self.assertIn("比目標多 2362kcal", cheat)
        balance = next(line for line in normal.splitlines() if line.startswith("能量平衡"))
        self.assertIn(balance, cheat)

    def test_other_days_are_unchanged(self):
        for day in (BEFORE, AFTER):
            self.assertEqual(self.summary(day), self.summary(day, {DAY}))

    def test_safety_warnings_are_kept(self):
        me = bs.BodySystem(bs.DEFAULT_PROFILE)
        total = bs.summarize([entry(DAY, 800.0, fat=10.0, carbs=50.0, burn=300.0)])
        self.assertEqual(me.judge(total, 2, True, True), me.judge(total, 2, True))
        self.assertTrue(me.judge(total, 2, True, True)[1].startswith("吃太少"))

    def test_range_goes_from_target_to_total_burn(self):
        coach = {"kcal": 1200.0, "protein": 120.0, "fat": 40.0, "carbs": 90.0}  # 低於吃太少的界線
        high_coach = {"kcal": 3000.0, "protein": 120.0, "fat": 80.0, "carbs": 450.0}  # 高於總消耗
        for burn in (0, 300):
            me = bs.BodySystem(bs.DEFAULT_PROFILE)
            target, advice = me.daily_target(burn), me.cheat_range(burn)
            self.assertEqual(advice["kcal"], (target["kcal"], me.tdee + burn))
            self.assertEqual((advice["protein"], advice["fat"]), (target["protein"], target["fat"]))
            for kcal, carbs in zip(advice["kcal"], advice["carbs"]):
                self.assertAlmostEqual(advice["protein"] * 4 + advice["fat"] * 9 + carbs * 4, kcal)
            low, _ = bs.BodySystem({**bs.DEFAULT_PROFILE, "coach_target": coach}).cheat_range(burn)["kcal"]
            self.assertAlmostEqual(low, 30 * me.lean_mass + burn)
            me = bs.BodySystem({**bs.DEFAULT_PROFILE, "coach_target": high_coach})
            self.assertEqual(me.cheat_range(burn)["kcal"], (3000.0, 3000.0))

    def test_over_range_is_neutral_and_only_shown_when_over(self):
        self.assertIn("比建議範圍多", self.summary(DAY, {DAY}))
        bs.save_json(bs.RECORD_FILE, [entry(DAY, 1800.0)])
        self.assertNotIn("比建議範圍多", self.summary(DAY, {DAY}))

    def test_close_cheat_days_are_noted_but_allowed(self):
        bs.save_json(bs.CHEAT_FILE, ["2026-01-08"])
        self.assertNotIn("也是作弊日", self.run_main("11", "2026-01-15", "1", "11", "2026-01-01", "1", "0"))
        for day in ("2026-01-02", "2026-01-14"):
            self.assertIn("也是作弊日", self.run_main("11", day, "1", "0"))
        self.assertEqual(len(self.saved()), 5)

    def test_excel_marks_only_cheat_days(self):
        empty_day = "2026-01-04"  # 只標記、沒有任何記錄的日子也要出現
        bs.export_excel(bs.DEFAULT_PROFILE, bs.load_records(), {}, {DAY, empty_day})
        with zipfile.ZipFile(bs.EXCEL_FILE) as z:
            root = ElementTree.fromstring(z.read("xl/worksheets/sheet1.xml"))
        ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        cells = {c.get("r"): "".join(c.itertext()) for c in root.iterfind(".//x:c", ns)}
        marked = [cells[f"O{row}"].startswith("作弊日") for row in range(3, 7)]
        self.assertEqual(marked, [False, True, False, True])
        self.assertEqual(cells["J3"], cells["J4"])  # 剩餘熱量的數字不變
        self.assertEqual(root.find(".//x:cfRule/x:formula", ns).text, 'AND(J3<0,LEFT($O3,3)<>"作弊日")')

    def test_clear_backs_up_cheat_days(self):
        bs.save_json(bs.CHEAT_FILE, [DAY])
        self.run_main("9", "1", "11", AFTER, "1", "0")
        [backup] = self.dir.glob("body_cheat_days_backup_*.json")
        self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), [DAY])
        self.assertEqual(self.saved(), [AFTER])


if __name__ == "__main__":
    unittest.main()
