"""網頁介面的測試 (只用暫存資料夾與虛構資料)"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import body_tracker as bs
import web_app

ROOT = Path(__file__).resolve().parent.parent
TODAY = date.today().isoformat()
TOMORROW = (date.today() + timedelta(days=1)).isoformat()


class TempData(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for name, file in (("PROFILE_FILE", "body_profile.json"), ("RECORD_FILE", "body_records.json"),
                           ("WEIGHT_FILE", "body_weights.json"), ("CHEAT_FILE", "body_cheat_days.json"),
                           ("EXCEL_FILE", "body_records.xlsx")):
            patcher = mock.patch.object(bs, name, root / file)
            patcher.start()
            self.addCleanup(patcher.stop)

    def with_profile(self):
        bs.save_json(bs.PROFILE_FILE, bs.DEFAULT_PROFILE)

    def cli(self, function, answers, *args):
        with mock.patch("builtins.input", side_effect=answers), contextlib.redirect_stdout(io.StringIO()):
            return function(*args)


class SameAsMenuTest(TempData):
    def test_exercise_matches_menu(self):
        self.with_profile()
        records = []
        # 30 分慢跑、要重訓、胸和腿、4x12 與 3x15、儲存
        self.cli(bs.add_exercise, ["30", "1", "1", "1,4", "2", "1", "1"],
                 bs.BodySystem(bs.DEFAULT_PROFILE), records, TODAY)
        web_app.post_exercise({"minutes": "30", "cardio": "1", "lifting": {"1": "2", "4": "1"}})
        saved = bs.load_records()[0]
        self.assertEqual({**saved, "time": ""}, {**records[0], "time": ""})

    def test_goal_matches_menu(self):
        self.with_profile()
        # 增肌、目標肌肉量、骨骼肌重 (目前 28、目標 31)、結實均衡、體重體脂用推算值、盈餘 250、儲存
        by_menu = self.cli(bs.edit_goal, ["3", "3", "1", "28", "31", "2", "", "", "250", "1"], bs.DEFAULT_PROFILE)
        bs.save_json(bs.PROFILE_FILE, bs.DEFAULT_PROFILE)
        web_app.post_goal({"direction": "gain", "metric": "lean", "kind": "1", "muscle_now": "28",
                           "value": "31", "shape": "2", "pace": "250"})
        self.assertEqual(bs.load_json(bs.PROFILE_FILE, {}), by_menu)


class ActionTest(TempData):
    def test_writes_need_a_profile(self):
        with self.assertRaises(web_app.Invalid):
            web_app.post_food({"kcal": 100})
        self.assertFalse(bs.RECORD_FILE.exists())

    def test_food_fills_calories_and_delete_checks_the_entry(self):
        self.with_profile()
        web_app.post_food({"protein": "30", "fat": "10", "carbs": "50"})
        day = web_app.get_state("")["day"]
        self.assertEqual(day["total"]["kcal"], 410)
        with self.assertRaises(web_app.Invalid):
            web_app.post_delete({"index": 0, "entry": {**day["entries"][0], "kcal": 1}})
        web_app.post_delete({"index": 0, "entry": day["entries"][0]})
        self.assertEqual(bs.load_records(), [])

    def test_bad_numbers_and_future_dates_are_rejected(self):
        self.with_profile()
        for body in ({"kcal": "abc"}, {"kcal": "nan"}, {"kcal": -1}, {"kcal": 100, "date": TOMORROW}):
            with self.assertRaises(web_app.Invalid):
                web_app.post_food(body)
        self.assertFalse(bs.RECORD_FILE.exists())

    def test_cheat_day_can_be_planned_and_cancelled(self):
        self.with_profile()
        web_app.post_cheat({"date": TOMORROW, "marked": True})
        self.assertTrue(web_app.get_state(TOMORROW)["day"]["cheat"])
        web_app.post_cheat({"date": TOMORROW, "marked": False})
        self.assertEqual(bs.load_cheat_days(), set())

    def test_clear_needs_confirmation(self):
        self.with_profile()
        web_app.post_food({"kcal": 100})
        with self.assertRaises(web_app.Invalid):
            web_app.post_clear({})
        web_app.post_clear({"confirm": True})
        self.assertEqual(bs.load_records(), [])
        self.assertEqual(len(list(bs.RECORD_FILE.parent.glob("body_records_backup_*"))), 1)


    def test_no_date_means_the_day_of_saving(self):
        self.with_profile()
        web_app.post_food({"kcal": 100, "date": ""})

        class NextDay(date):   # 網頁開著過夜
            @classmethod
            def today(cls):
                return date.today() + timedelta(days=1)

        with mock.patch.object(web_app, "date", NextDay), mock.patch.object(bs, "date", NextDay):
            messages = [web_app.post_food({"kcal": 200, "date": ""}),
                        web_app.post_exercise({"minutes": 10, "cardio": "1", "date": ""}),
                        web_app.post_weight({"weight": 60, "date": ""})]
            web_app.post_food({"kcal": 300, "date": TODAY})   # 自己選的日期要維持
        self.assertEqual([r["date"] for r in bs.load_records()], [TODAY, TOMORROW, TOMORROW, TODAY])
        self.assertEqual(bs.load_json(bs.WEIGHT_FILE, {}), {TOMORROW: 60})
        for message in messages:
            self.assertIn(TOMORROW, message["message"])

    def test_last_day_can_be_opened_and_the_next_cannot(self):
        last = web_app.get_state("")["last_day"]
        self.assertEqual(web_app.get_state(last)["day"]["date"], last)
        with self.assertRaises(web_app.Invalid):
            web_app.get_state((date.fromisoformat(last) + timedelta(days=1)).isoformat())

    def clear_with_open_file(self, name):
        """清空時讓某個檔案像在 Windows 被其他程式開著一樣無法改名"""
        self.with_profile()
        web_app.post_food({"kcal": 100})
        web_app.post_weight({"weight": 60})
        web_app.post_export({})
        rename = Path.rename

        def locked(path, target):
            if path.name == name:
                raise PermissionError(name)
            return rename(path, target)

        with mock.patch.object(Path, "rename", locked):
            return web_app.post_clear({"confirm": True})

    def test_clear_with_excel_open_says_records_are_cleared(self):
        result = self.clear_with_open_file("body_records.xlsx")
        self.assertIn("記錄已清空", result["message"])
        self.assertIn("body_records.xlsx", result["notes"][0])
        self.assertEqual(bs.load_records(), [])

    def test_clear_reports_what_is_left(self):
        result = self.clear_with_open_file("body_weights.json")
        self.assertIn("一部分", result["message"])
        self.assertIn("body_weights.json", result["notes"][0])
        self.assertTrue(bs.WEIGHT_FILE.exists())

    def test_clear_that_changes_nothing_is_an_error(self):
        with self.assertRaisesRegex(web_app.Invalid, "沒有變動"):
            self.clear_with_open_file("body_records.json")
        self.assertEqual(len(bs.load_records()), 1)


class LaunchTest(unittest.TestCase):
    """真的執行程式 (在暫存資料夾的副本)"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        with web_app.Server(("127.0.0.1", 0), web_app.Handler) as server:
            self.port = str(server.server_address[1])

    def copy(self, name):
        target = self.root / name
        target.mkdir()
        for file in ("body_tracker.py", "web_app.py", "start_web.bat"):
            shutil.copy(str(ROOT / file), str(target))
        return target

    def command(self, folder):
        return [sys.executable, str(folder / "web_app.py"), "--port", self.port, "--no-browser"]

    def launch_again(self, command):
        done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60,
                              stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONUTF8": "1"})
        return done.returncode, done.stdout.decode("utf-8", "replace")

    def test_second_launch(self):
        first, other = self.copy("first"), self.copy("other")
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
        process = subprocess.Popen(self.command(first), stdout=subprocess.PIPE, env=env)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        self.assertIn(self.port, process.stdout.readline().decode("utf-8"))   # 等它開好

        code, text = self.launch_again(self.command(first))
        self.assertEqual(code, 0, text)
        self.assertIn("已經開著了", text)
        code, text = self.launch_again(self.command(other))   # 資料不同，不能當成同一個
        self.assertEqual(code, 1, text)
        self.assertIn(str(first), text)
        if os.name == "nt":
            code, text = self.launch_again(["cmd", "/c", str(first / "start_web.bat"),
                                            "--port", self.port, "--no-browser"])
            self.assertEqual(code, 0, text)
            self.assertIn("已經開著了", text)


class ServerTest(TempData):
    def setUp(self):
        super().setUp()
        self.server = web_app.Server(("127.0.0.1", 0), web_app.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def status(self, path, data=None, **headers):
        request = urllib.request.Request(self.url + path, data=data,
                                         headers={k.replace("_", "-"): v for k, v in headers.items()})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status
        except urllib.error.HTTPError as err:
            err.close()
            return err.code

    def test_page_and_state(self):
        self.assertEqual(self.status("/"), 200)
        self.assertEqual(self.status("/api/state"), 200)
        self.assertEqual(self.status("/body_profile.json"), 404)

    def test_page_cannot_be_embedded(self):
        for path in ("/", "/api/state"):
            with urllib.request.urlopen(self.url + path) as response:
                self.assertEqual(response.headers["X-Frame-Options"], "DENY")

    def test_other_sites_are_refused(self):
        self.with_profile()
        body = json.dumps({"kcal": 100}).encode()
        self.assertEqual(self.status("/api/state", Host="evil.example"), 403)
        self.assertEqual(self.status("/api/food", body, Content_Type="application/json",
                                     Origin="http://evil.example"), 403)
        self.assertEqual(self.status("/api/food", body, Content_Type="text/plain"), 415)
        self.assertFalse(bs.RECORD_FILE.exists())
        self.assertEqual(self.status("/api/food", body, Content_Type="application/json"), 200)


if __name__ == "__main__":
    unittest.main()
