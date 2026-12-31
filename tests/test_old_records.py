"""舊記錄缺少欄位時仍能使用 (全部是虛構資料)"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import body_tracker as bs


class OldRecordsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.files = {"PROFILE_FILE": folder / "body_profile.json", "RECORD_FILE": folder / "body_records.json",
                      "WEIGHT_FILE": folder / "body_weights.json",
                      "CHEAT_FILE": folder / "body_cheat_days.json", "EXCEL_FILE": folder / "body_records.xlsx"}
        for name, path in self.files.items():
            patcher = mock.patch.object(bs, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, records):
        text = json.dumps(records, ensure_ascii=False)
        bs.RECORD_FILE.write_text(text, encoding="utf-8")
        return text

    def test_missing_fields_get_defaults(self):
        self.write([{"date": "2026-01-01"}])
        self.assertEqual(bs.load_records(), [
            {"date": "2026-01-01", "time": "未知", "kcal": 0.0, "protein": 0.0, "fat": 0.0,
             "carbs": 0.0, "burn": 0.0, "exercise": "", "did_lifting": False}])

    def test_existing_values_and_unknown_fields_are_kept(self):
        old = {"date": "2026-01-01", "time": "08:00", "kcal": 0, "protein": 20, "fat": 5, "carbs": 30,
               "burn": 0, "exercise": "胸15下x3組(100kcal)", "did_lifting": False, "note": "虛構備註"}
        self.write([old])
        self.assertEqual(bs.load_records(), [old])

    def test_null_is_treated_as_missing(self):
        self.write([{"date": "2026-01-01", "protein": None, "did_lifting": None, "note": None}])
        r = bs.load_records()[0]
        self.assertEqual((r["protein"], r["did_lifting"]), (0.0, False))
        self.assertIn("note", r)

    def test_missing_kcal_is_calculated(self):
        self.write([{"date": "2026-01-01", "protein": 10, "fat": 10, "carbs": 10}])
        self.assertEqual(bs.load_records()[0]["kcal"], 170)

    def test_missing_did_lifting_uses_exercise_text(self):
        self.write([{"date": "2026-01-01", "exercise": "慢跑30分(200kcal)、臀12下x4組(150kcal)"},
                    {"date": "2026-01-02", "exercise": "慢跑30分(200kcal)"}])
        self.assertEqual([r["did_lifting"] for r in bs.load_records()], [True, False])

    def test_missing_date_is_reported_and_file_untouched(self):
        text = self.write([{"date": "2026-01-01"}, {"kcal": 300}])
        with self.assertRaisesRegex(ValueError, "第 2 筆缺少日期"):
            bs.load_records()
        self.assertEqual(bs.RECORD_FILE.read_text(encoding="utf-8"), text)

    def run_main(self, *answers):
        with mock.patch("builtins.input", side_effect=answers), mock.patch("builtins.print"):
            bs.main()

    def test_whole_program_with_old_records(self):
        bs.PROFILE_FILE.write_text("{}", encoding="utf-8")
        old = [{"date": "2026-01-01", "kcal": 500, "note": "虛構備註"},
               {"date": "2026-01-02", "burn": 100, "exercise": "快走30分(100kcal)"}]
        text = self.write(old)
        # 看摘要、匯出、離開：只讀取，不改寫舊檔
        self.run_main("4", "2026-01-01", "7", "0")
        self.assertTrue(bs.EXCEL_FILE.exists())
        self.assertEqual(bs.RECORD_FILE.read_text(encoding="utf-8"), text)
        # 新增一筆飲食後，舊資料仍完整
        self.run_main("1", "2026-01-03", "400", "20", "10", "50", "1", "0")
        saved = json.loads(bs.RECORD_FILE.read_text(encoding="utf-8"))
        self.assertEqual(len(saved), 3)
        for before, after in zip(old, saved):
            self.assertEqual({**after, **before}, after)
        # 刪除清單也能列出缺欄位的舊記錄
        self.write(old)
        self.run_main("5", "2026-01-01", "1", "1", "0")
        self.assertEqual([r["date"] for r in json.loads(bs.RECORD_FILE.read_text(encoding="utf-8"))],
                         ["2026-01-02"])


if __name__ == "__main__":
    unittest.main()
