"""提前安排作弊日的測試 (只用暫存資料夾與虛構資料)"""
import json
import sys
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import body_tracker as bs


class FixedDate(date):
    """固定今天，避免結果隨執行日期改變"""
    @classmethod
    def today(cls):
        return cls(2025, 12, 31)


def day_after(days):
    return (date(2025, 12, 31) + timedelta(days=days)).isoformat()


YESTERDAY, TODAY, TOMORROW = day_after(-1), day_after(0), day_after(1)


def entry(day, **changes):
    return {"date": day, "time": "12:00", "kcal": 1500.0, "protein": 90.0, "fat": 50.0, "carbs": 170.0,
            "burn": 0.0, "exercise": "", "did_lifting": False, **changes}


class FutureCheatDayTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        patchers = [mock.patch.object(bs, name, self.dir / getattr(bs, name).name)
                    for name in ("PROFILE_FILE", "RECORD_FILE", "WEIGHT_FILE", "CHEAT_FILE", "EXCEL_FILE")]
        for patcher in patchers + [mock.patch.object(bs, "date", FixedDate)]:
            patcher.start()
            self.addCleanup(patcher.stop)
        bs.save_json(bs.PROFILE_FILE, bs.DEFAULT_PROFILE)

    def run_main(self, *answers):
        with mock.patch("builtins.input", side_effect=answers) as fake_input, \
             mock.patch("builtins.print") as fake_print:
            bs.main()
        self.assertEqual(fake_input.call_count, len(answers))
        return "\n".join(" ".join(map(str, call[0])) for call in fake_print.call_args_list)

    def summary(self, day, cheat_days=()):
        with mock.patch("builtins.print") as fake_print:
            bs.show_summary(bs.DEFAULT_PROFILE, bs.load_records(), {}, day, cheat_days)
        return [call[0][0] for call in fake_print.call_args_list]

    def saved(self):
        return json.loads(bs.CHEAT_FILE.read_text(encoding="utf-8"))

    def excel_rows(self):
        with zipfile.ZipFile(bs.EXCEL_FILE) as z:
            root = ElementTree.fromstring(z.read("xl/worksheets/sheet1.xml"))
        ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        return [["".join(c.itertext()) for c in row] for row in root.iterfind(".//x:row", ns)][2:]

    def test_mark_and_cancel_tomorrow(self):
        shown = self.run_main("11", "2026-1-1", "1", "0")
        self.assertEqual(self.saved(), [TOMORROW])
        me = bs.BodySystem(bs.DEFAULT_PROFILE)
        low, high = me.cheat_range(0)["kcal"]
        self.assertIn(f"預估建議範圍：熱量 {low:.0f}-{high:.0f} kcal", shown)
        self.assertIn("會依實際的體重和運動記錄更新", shown)
        self.assertIn("今天的建議：還沒記飲食", shown)
        self.assertNotIn("未記錄飲食", shown)
        self.run_main("11", "2", "1", "0")  # 2 代表明天，再選一次就取消
        self.assertEqual(self.saved(), [])

    def test_estimate_uses_latest_weight_and_today_records(self):
        bs.save_json(bs.WEIGHT_FILE, {YESTERDAY: 80.0})
        bs.save_json(bs.RECORD_FILE, [entry(TODAY)])
        shown = self.run_main("11", "2", "1", "0")
        me = bs.BodySystem(bs.DEFAULT_PROFILE, 80.0)
        self.assertIn(f"-{me.cheat_range(0)['kcal'][1]:.0f} kcal", shown)
        self.assertIn(f"今天的建議：{me.advise(bs.summarize([entry(TODAY)]))}", shown)

    def test_limit_catches_wrong_year(self):
        limit = day_after(bs.CHEAT_AHEAD_DAYS)
        shown = self.run_main("11", "2027-01-01", day_after(bs.CHEAT_AHEAD_DAYS + 1), limit, "1", "0")
        self.assertEqual(shown.count(f"到 {limit}"), 2)
        self.assertEqual(self.saved(), [limit])

    def test_marked_day_beyond_limit_can_be_cancelled(self):
        bs.save_json(bs.CHEAT_FILE, ["2027-01-01"])
        self.run_main("11", "2027-01-01", "1", "0")
        self.assertEqual(self.saved(), [])

    def test_other_records_cannot_be_in_the_future(self):
        bs.save_json(bs.CHEAT_FILE, [TOMORROW])  # 即使那天已預定作弊日也一樣
        for choice in ("1", "2", "3", "5"):
            self.assertIn("不能選未來的日期", self.run_main(choice, TOMORROW, "2", "-", "0"))
        self.assertFalse(bs.RECORD_FILE.exists() or bs.WEIGHT_FILE.exists())

    def test_view_planned_day_only(self):
        bs.save_json(bs.CHEAT_FILE, [TOMORROW])
        shown = self.run_main("4", day_after(2), TOMORROW, "0")
        self.assertIn("不能選未來的日期", shown)
        self.assertIn(f"預定作弊日：明天 ({TOMORROW})", shown)

    def test_today_gets_only_a_hint(self):
        bs.save_json(bs.RECORD_FILE, [entry(YESTERDAY), entry(TODAY)])
        normal, hinted = self.summary(TODAY), self.summary(TODAY, {day_after(7), day_after(3)})
        [hint] = [line for line in hinted if line not in normal]
        self.assertIn(f"3 天後 ({day_after(3)})", hint)
        self.assertIn("今天照平常的目標吃，不用預先少吃或多運動", hint)
        self.assertEqual([line for line in hinted if line != hint], normal)
        self.assertEqual(self.summary(TODAY, {day_after(8)}), normal)
        self.assertEqual(self.summary(YESTERDAY, {TOMORROW}), self.summary(YESTERDAY))

    def test_hint_when_today_is_also_a_cheat_day(self):
        [hint] = [line for line in self.summary(TODAY, {TODAY, TOMORROW}) if line.startswith("預定")]
        self.assertNotIn("照平常的目標", hint)

    def test_close_days_are_checked_on_both_sides(self):
        bs.save_json(bs.CHEAT_FILE, [YESTERDAY, day_after(11)])
        shown = self.run_main("11", day_after(5), "1", "0")
        self.assertIn(f"{YESTERDAY}、{day_after(11)} 也是作弊日", shown)
        self.assertEqual(len(self.saved()), 3)
        bs.save_json(bs.CHEAT_FILE, [YESTERDAY, day_after(13)])
        self.assertNotIn("也是作弊日", self.run_main("11", day_after(6), "1", "0"))

    def test_planned_day_becomes_normal_cheat_day(self):
        bs.save_json(bs.RECORD_FILE, [entry(TODAY, burn=200.0)])
        shown = "\n".join(self.summary(TODAY, {TODAY}))
        low, high = bs.BodySystem(bs.DEFAULT_PROFILE).cheat_range(200.0)["kcal"]
        self.assertIn(f"作弊日建議範圍：熱量 {low:.0f}-{high:.0f} kcal", shown)

    def test_excel_with_only_planned_day(self):
        bs.save_json(bs.CHEAT_FILE, [TOMORROW])
        self.run_main("7", "0")
        [row] = self.excel_rows()
        self.assertEqual(row[2:], [""] * 12 + ["作弊日：預定，日期還沒到"])

    def test_excel_other_rows_unchanged(self):
        bs.save_json(bs.RECORD_FILE, [entry(YESTERDAY), entry(TODAY)])
        self.run_main("7", "0")
        before = self.excel_rows()
        bs.save_json(bs.CHEAT_FILE, [TOMORROW])
        self.run_main("7", "0")
        after = self.excel_rows()
        self.assertEqual(after[:-1], before)
        self.assertEqual(after[-1][0], "3")


if __name__ == "__main__":
    unittest.main()
