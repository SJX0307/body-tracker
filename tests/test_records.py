"""清空備份、體重趨勢與刪除記錄的測試 (只用暫存資料夾與虛構資料)"""
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import body_tracker as bs

DAY, OTHER_DAY = "2026-01-02", "2026-01-01"


def entry(day, kcal):
    return {"date": day, "time": "12:00", "kcal": kcal, "protein": 30.0, "fat": 10.0,
            "carbs": 60.0, "burn": 0.0, "exercise": "", "did_lifting": False}


class TempFilesTest(unittest.TestCase):
    """把所有資料檔路徑換到暫存資料夾，避免碰到真實記錄"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        for name in ("PROFILE_FILE", "RECORD_FILE", "WEIGHT_FILE", "CHEAT_FILE", "EXCEL_FILE"):
            patcher = mock.patch.object(bs, name, self.dir / getattr(bs, name).name)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_inputs(self, func, *answers):
        """依序輸入 answers，全部用完才算通過；回傳畫面上印出的文字"""
        with mock.patch("builtins.input", side_effect=answers) as fake_input, \
             mock.patch("builtins.print") as fake_print:
            func()
        self.assertEqual(fake_input.call_count, len(answers))
        return "\n".join(" ".join(map(str, call[0])) for call in fake_print.call_args_list)

    def read_json(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def backups(self, pattern="*_backup_*"):
        return sorted(self.dir.glob(pattern))


class BackupAndClearTest(TempFilesTest):
    def setUp(self):
        super().setUp()
        self.records = [entry(OTHER_DAY, 500.0)]
        self.weights = {OTHER_DAY: 60.0}
        bs.save_json(bs.PROFILE_FILE, bs.DEFAULT_PROFILE)
        bs.save_json(bs.RECORD_FILE, self.records)
        bs.save_json(bs.WEIGHT_FILE, self.weights)
        bs.EXCEL_FILE.write_bytes(b"fake excel")

    def assert_backed_up(self):
        [records] = self.backups("body_records_backup_*.json")
        [weights] = self.backups("body_weights_backup_*.json")
        [excel] = self.backups("body_records_backup_*.xlsx")
        self.assertEqual(self.read_json(records), self.records)
        self.assertEqual(self.read_json(weights), self.weights)
        self.assertEqual(excel.read_bytes(), b"fake excel")

    def test_files_are_renamed_with_content_intact(self):
        self.run_inputs(bs.backup_and_clear)
        for path in (bs.RECORD_FILE, bs.WEIGHT_FILE, bs.EXCEL_FILE):
            self.assertFalse(path.exists(), path.name)
        self.assert_backed_up()

    def test_profile_is_kept(self):
        self.run_inputs(bs.backup_and_clear)
        self.assertEqual(self.read_json(bs.PROFILE_FILE), bs.DEFAULT_PROFILE)
        self.assertEqual(self.backups("body_profile_backup_*"), [])

    def test_missing_files_are_skipped(self):
        bs.WEIGHT_FILE.unlink()
        bs.EXCEL_FILE.unlink()
        self.run_inputs(bs.backup_and_clear)
        self.assertEqual(len(self.backups()), 1)
        self.run_inputs(bs.backup_and_clear)  # 已經沒有檔案可清空
        self.assertEqual(len(self.backups()), 1)

    def test_second_clear_keeps_first_backup(self):
        self.run_inputs(bs.backup_and_clear)
        bs.save_json(bs.RECORD_FILE, [entry(DAY, 700.0)])
        self.run_inputs(bs.backup_and_clear)
        kcals = {self.read_json(p)[0]["kcal"] for p in self.backups("body_records_backup_*.json")}
        self.assertEqual(kcals, {500.0, 700.0})

    def test_clears_at_same_instant_keep_every_backup(self):
        # Windows 的時鐘較粗，連續清空可能拿到完全相同的時間
        with mock.patch.object(bs, "datetime") as fake_datetime:
            fake_datetime.now.return_value = datetime(2026, 1, 2, 12, 0, 0)
            for kcal in (500.0, 600.0, 700.0):
                bs.save_json(bs.RECORD_FILE, [entry(DAY, kcal)])
                self.run_inputs(bs.backup_and_clear)
        kcals = [self.read_json(p)[0]["kcal"] for p in self.backups("body_records_backup_*.json")]
        self.assertEqual(sorted(kcals), [500.0, 600.0, 700.0])

    def test_menu_clear_does_not_bring_old_data_back(self):
        # 清空後立刻記一筆體重，新檔案只能有新資料
        self.run_inputs(bs.main, "9", "1", "3", DAY, "55", "0")
        self.assertEqual(self.read_json(bs.WEIGHT_FILE), {DAY: 55.0})
        self.assertFalse(bs.RECORD_FILE.exists())
        self.assert_backed_up()

    def test_menu_cancel_changes_nothing(self):
        for answer in ("2", ""):
            with self.subTest(answer=answer):
                self.run_inputs(bs.main, "9", answer, "0")
                self.assertEqual(self.read_json(bs.RECORD_FILE), self.records)
                self.assertEqual(self.read_json(bs.WEIGHT_FILE), self.weights)
                self.assertEqual(self.backups(), [])


class WeightTrendTest(unittest.TestCase):
    TODAY = "2026-01-14"  # 最近 7 天是 01-08 ~ 01-14，前 7 天是 01-01 ~ 01-07

    def trend(self, now, before=100.0):
        weights = {f"2026-01-{d:02}": before for d in (1, 4, 7)}
        weights.update({f"2026-01-{d:02}": now for d in (8, 11, 14)})
        return bs.weight_trend(weights, self.TODAY)

    def test_note_for_each_rate(self):
        for now, note in ((98.5, "下降太快"), (99.0, "下降速度合理"), (99.5, "下降速度合理"),
                          (99.95, "大致持平"), (100.0, "大致持平"), (100.05, "大致持平"),
                          (100.5, "上升中")):
            with self.subTest(now=now):
                self.assertIn(note, self.trend(now))

    def test_shows_average_and_change(self):
        weights = {"2026-01-01": 61.0, "2026-01-04": 60.0, "2026-01-07": 59.0,
                   "2026-01-08": 60.7, "2026-01-11": 59.7, "2026-01-14": 58.7}
        self.assertIn("7日平均 59.7kg，比前一週 -0.3kg (-0.5%)", bs.weight_trend(weights, self.TODAY))

    def test_needs_three_weights_in_each_week(self):
        full = {f"2026-01-{d:02}": 60.0 for d in (1, 4, 7, 8, 11, 14)}
        self.assertNotIn("資料不足", bs.weight_trend(full, self.TODAY))
        self.assertIn("資料不足", bs.weight_trend({}, self.TODAY))
        for missing in ("2026-01-01", "2026-01-14"):
            with self.subTest(missing=missing):
                weights = {d: w for d, w in full.items() if d != missing}
                self.assertIn("資料不足", bs.weight_trend(weights, self.TODAY))

    def test_ignores_days_outside_two_weeks(self):
        weights = {f"2026-01-{d:02}": 60.0 for d in (1, 4, 7, 8, 11, 14)}
        expected = bs.weight_trend(weights, self.TODAY)
        weights.update({"2025-12-31": 200.0, "2026-01-15": 200.0})
        self.assertEqual(bs.weight_trend(weights, self.TODAY), expected)


class DeleteEntriesTest(TempFilesTest):
    def setUp(self):
        super().setUp()
        self.records = [entry(OTHER_DAY, 100.0), entry(DAY, 200.0), entry(DAY, 300.0)]
        bs.save_json(bs.RECORD_FILE, self.records)

    def delete(self, *answers, day=DAY):
        return self.run_inputs(lambda: bs.delete_entries(self.records, day), *answers)

    def assert_left(self, *kcals):
        self.assertEqual([r["kcal"] for r in self.records], list(kcals))
        self.assertEqual(self.read_json(bs.RECORD_FILE), self.records)  # 檔案與記憶體一致

    def test_deletes_only_chosen_entry(self):
        self.delete("1", "1", "")
        self.assert_left(100.0, 300.0)

    def test_numbers_are_updated_after_each_delete(self):
        # 刪掉第 1 筆後，原本的第 2 筆變成第 1 筆；當天刪光就自動結束
        self.delete("1", "1", "1", "1")
        self.assert_left(100.0)

    def test_identical_entries_are_deleted_one_at_a_time(self):
        self.records.append(entry(DAY, 300.0))
        self.delete("2", "1", "")
        self.assert_left(100.0, 200.0, 300.0)

    def test_nothing_deleted_without_confirmation(self):
        for answers in (("",), ("-",), ("1", "2", ""), ("1", "-", ""), ("3", "0", "abc", "")):
            with self.subTest(answers=answers):
                self.delete(*answers)
                self.assert_left(100.0, 200.0, 300.0)

    def test_day_without_entries(self):
        self.assertIn("沒有飲食或運動記錄", self.delete(day="2026-01-03"))
        self.assert_left(100.0, 200.0, 300.0)


if __name__ == "__main__":
    unittest.main()
