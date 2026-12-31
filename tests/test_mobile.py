"""手機網頁版的測試：用同樣的虛構資料執行電腦版 (Python) 和手機版 (JavaScript)，結果必須一樣。

需要 Node.js 才能執行 JavaScript；電腦沒有安裝時會略過，GitHub 上一定會執行。
"""
import base64
import contextlib
import io
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import body_tracker as bs
import web_app

ROOT = Path(__file__).resolve().parent.parent
MOBILE = ROOT / "mobile"
NODE = shutil.which("node")
TODAY, TIME = "2026-03-10", "08:30"
NOW = {"today": TODAY, "time": TIME}
FILES = {"profile": "PROFILE_FILE", "records": "RECORD_FILE", "weights": "WEIGHT_FILE", "cheat_days": "CHEAT_FILE"}


class FixedDate(date):
    @classmethod
    def today(cls):
        return cls(2026, 3, 10)


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 3, 10, 8, 30)


def day(offset: int) -> str:
    return (date(2026, 3, 10) + timedelta(days=offset)).isoformat()


def run_node(jobs: dict, **env) -> dict:
    done = subprocess.run([NODE, str(ROOT / "tests" / "mobile_runner.js")], input=json.dumps(jobs).encode("utf-8"),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, env={**os.environ, **env})
    if done.returncode:
        raise AssertionError(done.stderr.decode("utf-8", "replace"))
    return json.loads(done.stdout.decode("utf-8"))


def run_python(scenario: dict) -> dict:
    """用 web_app 執行同一個情境，資料放在暫存資料夾"""
    with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
        root = Path(folder)
        stack.enter_context(mock.patch.object(bs, "EXCEL_FILE", root / "body_records.xlsx"))
        if sys.version_info < (3, 12):  # 舊版的 sum() 不補小數誤差，剛好在進位邊緣時顯示會差 0.1
            stack.enter_context(mock.patch.object(bs, "sum", math.fsum, create=True))
        for module in (bs, web_app):
            stack.enter_context(mock.patch.object(module, "date", FixedDate))
            stack.enter_context(mock.patch.object(module, "datetime", FixedDatetime))
        for key, constant in FILES.items():
            path = root / f"body_{key}.json"
            stack.enter_context(mock.patch.object(bs, constant, path))
            if scenario["data"][key] is not None:
                bs.save_json(path, scenario["data"][key])
        results = []
        for name, data in scenario["steps"]:
            try:
                if name == "state":
                    results.append(web_app.get_state(data["date"]))
                    continue
                if name == "delete":
                    entries = web_app.get_state(data["date"])["day"]["entries"]
                    data = {**data, "entry": entries[data["index"]] if data["index"] < len(entries) else None}
                results.append(web_app.POSTS[f"/api/{name}"](data))
            except web_app.Invalid as err:
                results.append({"error": str(err)})
        empty = {"profile": None, "records": [], "weights": {}, "cheat_days": []}
        return {"results": results,
                "data": {key: bs.load_json(getattr(bs, constant), empty[key]) for key, constant in FILES.items()}}


def base_data(**changes) -> dict:
    return {"profile": dict(bs.DEFAULT_PROFILE), "records": [], "weights": {}, "cheat_days": [], **changes}


def meal(offset: int, kcal, protein, fat, carbs, **extra) -> dict:
    return {"date": day(offset), "time": "12:00", "kcal": kcal, "protein": protein, "fat": fat, "carbs": carbs,
            "burn": 0.0, "exercise": "", "did_lifting": False, **extra}


def random_scenario(rng: random.Random) -> dict:
    """隨機的虛構使用者，涵蓋各種目標、吃多吃少、作弊日與舊格式記錄"""
    profile = {"sex": rng.choice("男女"), "age": rng.choice([16, 25, 40]), "height_cm": rng.choice([150.0, 165.5, 180.0]),
               "weight_kg": rng.choice([42.0, 60.5, 85.0]), "body_fat": rng.choice([12.0, 24.5, 35.0]),
               "target_body_fat": rng.choice([5.0, 15.5, 20.0, 40.0]), "activity": rng.choice([1.2, 1.35, 1.5, 1.42]),
               "deficit": rng.choice([100.0, 300.0, 700.0])}
    direction = rng.choice([None, "lose", "maintain", "gain"])
    if direction:
        profile["goal"] = {"direction": direction, "shape": None, "weight_kg": rng.choice([45.0, 62.3, 90.0]),
                           "body_fat": rng.choice([5.0, 16.0, 26.5])}
        if direction == "gain":
            profile["goal"]["surplus"] = rng.choice([50.0, 230.0, 900.0])
        if rng.random() < 0.3:
            profile["goal"].update(muscle_kind="骨骼肌重", muscle_ratio=0.531)
    if rng.random() < 0.35:
        profile["coach_target"] = {"kcal": rng.choice([900.0, 1700.0, 3200.0]), "protein": 111.5, "fat": 41.0, "carbs": 180.0}
    records = []
    for offset in range(-9, 1):
        for _ in range(rng.randrange(4)):
            protein, fat, carbs = rng.randrange(0, 70), rng.randrange(0, 40) + 0.5, rng.randrange(0, 160)
            entry = meal(offset, protein * 4 + fat * 9 + carbs * 4 + rng.randrange(-40, 40), protein, fat, carbs)
            if rng.random() < 0.15:  # 舊格式：缺欄位或 null
                del entry["kcal"], entry["did_lifting"]
                entry["time"] = None
            records.append(entry)
        if rng.random() < 0.35:
            records.append({"date": day(offset), "burn": rng.uniform(80, 600), "exercise": "腿15下x3組(150kcal)"})
    weights = {day(offset): round(profile["weight_kg"] + rng.uniform(-1.5, 1.5), 1)
               for offset in range(-14, 1) if rng.random() < 0.7}
    cheat_days = sorted(day(offset) for offset in rng.sample(range(-9, 20), rng.randrange(4)))
    steps = [("state", {"date": day(offset)}) for offset in (-8, -3, -1, 0, 1, 5)]
    steps += [("state", {"date": d}) for d in cheat_days]
    direction, metric = rng.choice(["lose", "maintain", "gain"]), rng.choice(["weight", "body_fat", "lean"])
    goal = {"direction": direction, "metric": metric, "kind": rng.choice("123"), "muscle_now": "24.3", "shape": rng.choice("123"),
            "value": {"weight": "58.5", "body_fat": "17.5", "lean": "27.5"}[metric], "weight_kg": "", "body_fat": "", "pace": ""}
    food = {"kcal": rng.choice(["", "320", "0"]), "protein": "12.5", "fat": "7", "carbs": "31.3", "date": day(-rng.randrange(3))}
    steps += [
        ("goal/preview", goal), ("food", food), ("weight", {"weight": "61.4", "date": day(-1)}),
        ("exercise", {"minutes": rng.choice(["", "25", "12.5"]), "cardio": rng.choice("123"), "date": "",
                      "lifting": {part: rng.choice("12") for part in rng.sample("1234", rng.randrange(1, 5))}}),
        ("cheat", {"date": day(rng.randrange(-3, 30)), "marked": True}), ("state", {"date": ""}),
        ("coach", {"kcal": rng.choice(["1200", "2600"]), "protein": "120", "fat": rng.choice(["20", "70"]), "carbs": "245.5"}),
        ("goal", goal), ("state", {"date": day(-1)}), ("coach", {"clear": True}), ("state", {"date": ""}),
        ("profile", {**{key: str(profile[key]) for key in bs.DEFAULT_PROFILE}, "body_fat": "21.5"}),
        ("delete", {"date": day(0), "index": 0}), ("state", {"date": ""}),
    ]
    return {"data": {"profile": profile, "records": records, "weights": weights, "cheat_days": cheat_days},
            "steps": steps, "now": NOW}


def edge_scenarios() -> list:
    """界線與錯誤訊息"""
    good_goal = {"direction": "gain", "metric": "body_fat", "value": "15", "shape": "1"}
    errors = [
        ("food", {}), ("food", {"kcal": "abc"}), ("food", {"kcal": "-1"}), ("food", {"kcal": "100001"}),
        ("food", {"kcal": "500", "date": day(1)}), ("food", {"kcal": "500", "date": "2026-02-30"}),
        ("food", {"kcal": "500", "protein": "3"}), ("exercise", {}), ("exercise", {"minutes": "601"}),
        ("exercise", {"minutes": "10"}), ("exercise", {"lifting": {"9": "1"}}), ("exercise", {"lifting": {"1": "9"}}),
        ("exercise", {"lifting": ["1"]}), ("weight", {}), ("weight", {"weight": "29.9"}), ("weight", {"weight": "250"}),
        ("delete", {"date": "", "index": 7}), ("cheat", {"date": day(91), "marked": True}), ("cheat", {"date": day(90), "marked": True}),
        ("cheat", {"date": day(88), "marked": True}), ("cheat", {"date": day(88), "marked": True}),
        ("cheat", {"date": day(88), "marked": False}), ("profile", {}), ("profile", {**bs.DEFAULT_PROFILE, "activity": "1.3"}),
        ("profile", {**bs.DEFAULT_PROFILE, "sex": "x"}), ("profile", {**bs.DEFAULT_PROFILE, "age": "9"}), ("goal", {}),
        ("goal", {"direction": "constructor"}), ("goal", {**good_goal, "shape": ""}), ("goal", {**good_goal, "value": "61"}),
        ("goal", good_goal), ("goal", {"direction": "lose", "metric": "lean", "kind": "1", "value": "30", "shape": "1"}),
        ("coach", {"kcal": "499"}), ("coach", {"kcal": "2000", "protein": "", "fat": "1", "carbs": "1"}), ("state", {"date": ""}),
    ]
    scenarios = [{"data": base_data(), "steps": errors, "now": NOW},
                 {"data": base_data(profile=None), "steps": [("state", {"date": ""})] + errors, "now": NOW}]
    for direction in (None, "lose", "maintain", "gain"):  # 每 20 kcal 掃過所有判定的界線
        profile = dict(bs.DEFAULT_PROFILE)
        if direction:
            profile["goal"] = {"direction": direction, "shape": None, "weight_kg": 68.0, "body_fat": 18.0, "surplus": 220.0}
        for protein in (40.0, 130.0):
            for kcal in range(1200, 3000, 40):
                records = [meal(offset, float(kcal), protein, 60.0, 150.0) for offset in (-1, 0)]
                records.append(meal(-1, 0.0, 0.0, 0.0, 0.0, burn=200.0, exercise="胸15下x3組(1kcal)", did_lifting=protein > 100))
                records.append(meal(-3, 0.0, 0.0, 0.0, 0.0, burn=200.0, exercise="胸15下x3組(1kcal)", did_lifting=True))
                scenarios.append({"data": base_data(profile=profile, records=records, cheat_days=[day(-1)] if kcal % 80 else []),
                                  "steps": [("state", {"date": day(-1)}), ("state", {"date": ""})], "now": NOW})
    for change in (-2.0, -0.5, -0.1, 0.0, 0.05, 0.1, 0.15, 0.3, 0.5):  # 體重趨勢的界線
        for direction in ("lose", "maintain", "gain"):
            profile = {**bs.DEFAULT_PROFILE, "goal": {"direction": direction, "shape": None, "weight_kg": 71.0, "body_fat": 18.0, "surplus": 200.0}}
            weights = {day(-i): 70.0 + (change if i < 7 else 0) for i in range(14)}
            scenarios.append({"data": base_data(profile=profile, weights=weights), "steps": [("state", {"date": ""})], "now": NOW})
    return scenarios


@unittest.skipUnless(NODE or os.environ.get("CI"), "沒有安裝 Node.js，略過手機版的 JavaScript 測試")
class MobileTest(unittest.TestCase):
    maxDiff = None

    def assertSame(self, ours, theirs, where):
        """數字容許 1e-9 的相對誤差 (各版本 Python 的加總方式不同)，其餘必須完全相同"""
        if isinstance(ours, dict) and isinstance(theirs, dict):
            self.assertEqual(sorted(ours), sorted(theirs), where)
            for key in ours:
                self.assertSame(ours[key], theirs[key], f"{where}.{key}")
        elif isinstance(ours, (list, tuple)) and isinstance(theirs, list):
            self.assertEqual(len(ours), len(theirs), where)
            for i, (a, b) in enumerate(zip(ours, theirs)):
                self.assertSame(a, b, f"{where}[{i}]")
        elif type(ours) in (int, float) and type(theirs) in (int, float):
            self.assertAlmostEqual(ours, theirs, delta=max(1e-9, abs(ours) * 1e-9), msg=where)
        else:
            self.assertEqual(ours, theirs, where)
            self.assertIs(type(ours), type(theirs), where)

    def test_same_as_python(self):
        rng = random.Random(20260310)
        scenarios = edge_scenarios() + [random_scenario(rng) for _ in range(150)]
        for number, (scenario, theirs) in enumerate(zip(scenarios, run_node({"scenarios": scenarios})["scenarios"])):
            ours = run_python(scenario)
            for i, (step, a, b) in enumerate(zip(scenario["steps"], ours["results"], theirs["results"])):
                self.assertSame(a, b, f"情境 {number} 第 {i} 步 {step}")
            for data in (ours["data"], theirs["data"]):  # 電腦版存檔時會順便補齊舊記錄，手機版讀取時才補，讀到的內容相同
                data["records"] = [bs.fill_record(r) for r in data["records"]]
            self.assertSame(ours["data"], theirs["data"], f"情境 {number} 存檔")

    def test_number_format(self):
        rng = random.Random(1)
        values = [0.5, 1.5, 2.5, 0.25, 0.75, 1.25, 0.05, 0.15, 5.0, 15.0, 25.0, 0.0, -0.4, -0.5, -2.5, 99.95, 100000.0, 1e-5, 123456.5]
        values += [rng.uniform(-3000, 3000) for _ in range(500)] + [rng.randrange(-8000, 8000) / 8 for _ in range(500)]
        for x, row in zip(values, run_node({"format": values})["format"]):
            self.assertEqual(row[:3], [f"{x:.0f}", f"{x:.1f}", f"{x:g}"], x)
            self.assertEqual(row[3:], [round(x), round(x, 1), round(x, -1)], x)

    def test_knowledge_is_same(self):
        text = (MOBILE / "knowledge.md").read_text(encoding="utf-8")
        self.assertEqual(text, (ROOT / "docs" / "knowledge.md").read_text(encoding="utf-8"),
                         "改了 docs/knowledge.md 後，請複製一份蓋掉 mobile/knowledge.md")
        self.assertEqual(run_node({"topics": text})["topics"], [list(topic) for topic in bs.load_topics()])

    def test_uses_phone_local_date(self):
        # 台灣 3 月 11 日 00:30，UTC 還在 3 月 10 日
        moment = datetime(2026, 3, 10, 16, 30).replace(tzinfo=timezone.utc).timestamp() * 1000
        self.assertEqual(run_node({"localNow": [moment]}, TZ="Asia/Taipei")["localNow"], [{"today": "2026-03-11", "time": "00:30"}])

    # ---------- 備份與匯入 ----------
    def full_data(self):
        return random_scenario(random.Random(7))["data"]

    def read(self, *cases):
        """每個 case 是 {檔名: 內容 bytes}"""
        encoded = [[[name, base64.b64encode(body).decode()] for name, body in case.items()] for case in cases]
        return run_node({"read": encoded})["read"]

    def test_backup_works_on_computer_and_phone(self):
        data = self.full_data()
        body = base64.b64decode(run_node({"zip": data})["zip"])
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            self.assertIsNone(z.testzip())
            files = {name: json.loads(z.read(name).decode("utf-8")) for name in z.namelist()}
        self.assertEqual(files, {f"body_{key}.json": value for key, value in data.items()})
        # 解壓縮後的檔案給電腦版讀，結果和原本的一樣
        steps = [("state", {"date": day(-1)}), ("state", {"date": ""})]
        unpacked = {key: files[f"body_{key}.json"] for key in FILES}
        self.assertSame(run_python({"data": data, "steps": steps}), json.loads(json.dumps(run_python({"data": unpacked, "steps": steps}))), "電腦")
        self.assertEqual(self.read({"改過名字.zip": body})[0], {"found": data})

    def test_reads_computer_files(self):
        data = self.full_data()
        raw = {key: json.dumps(value, ensure_ascii=False).encode("utf-8") for key, value in data.items()}
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as z:  # 電腦上把整個資料夾壓縮起來
            z.writestr("body-tracker/body_tracker.py", "print()")
            z.writestr("body-tracker/body_records_backup_20260101_000000.json", "[]")
            for key, body in raw.items():
                z.writestr(f"body-tracker/body_{key}.json", body)
        results = self.read(
            {f"body_{key} (1).json": b"\xef\xbb\xbf" + body for key, body in raw.items()},
            {f"{i}.json": body for i, body in enumerate(raw.values())},
            {"folder.zip": packed.getvalue()},
            {"body_weights.json": raw["weights"]},
        )
        for result in results[:3]:
            self.assertEqual(result, {"found": data})
        self.assertEqual(results[3], {"found": {"weights": data["weights"]}})

    def test_rejects_bad_files(self):
        good = json.dumps([meal(0, 1, 1, 1, 1)]).encode()
        body = base64.b64decode(run_node({"zip": self.full_data()})["zip"])
        broken = bytearray(body)
        broken[60] ^= 1
        profile = lambda **changes: {"body_profile.json": json.dumps({**bs.DEFAULT_PROFILE, **changes}).encode()}
        records = lambda **changes: {"body_records.json": json.dumps([{**meal(0, 1, 1, 1, 1), **changes}]).encode()}
        cases = [
            {}, {"a.json": b"{"}, {"a.json": b"[]"}, {"a.png": b"\x89PNG"}, {"a.zip": body[:200]}, {"a.zip": bytes(broken)},
            {"body_records.json": good, "body_records (1).json": good}, {"body_records.json": b"{}"}, {"body_weights.json": b"[]"},
            {"body_weights.json": b'{"2026-02-30": 60}'}, {"body_weights.json": b'{"2026-02-03": "60"}'},
            {"body_cheat_days.json": b'["x"]'}, {"body_records.json": b'[{"kcal": 1}]'}, records(date="2026-1-5"),
            records(kcal="100"), records(burn=-1), records(exercise=3), records(did_lifting="x"), profile(sex="x"),
            profile(body_fat=100), profile(goal={"direction": "toString"}), profile(coach_target={"kcal": 1}),
            profile(goal={"direction": "gain", "weight_kg": 60, "body_fat": 20}),
        ]
        for case, result in zip(cases, self.read(*cases)):
            self.assertIn("沒有匯入", result.get("error", ""), case)

    def test_store(self):
        data = self.full_data()
        out = run_node({"store": {"data": data, "now": NOW, "later": day(9)}})["store"]
        cleared = {"profile": data["profile"], "records": [], "weights": {}, "cheat_days": []}
        self.assertEqual((out["fresh"], out["unsaved"], out["backedUp"]), (None, 9, None))
        self.assertEqual((out["cleared"], out["undone"], out["undoneTwice"]), (cleared, data, cleared))
        self.assertIn("沒有存成功", out["full"])       # 空間不足時不能清掉原本的資料
        self.assertEqual(out["afterFull"], data)
        self.assertIn("讀不出來", out["damaged"])
        self.assertEqual(out["damagedText"], "{壞掉")


class MobileFilesTest(unittest.TestCase):
    """不需要 Node.js 的檢查"""

    def test_offline_list_matches_folder(self):
        listed = re.search(r"const FILES = \[(.*?)\]", (MOBILE / "sw.js").read_text(encoding="utf-8"), re.S).group(1)
        self.assertEqual(set(re.findall(r'"([^"]+)"', listed)) - {"./"}, {p.name for p in MOBILE.iterdir()} - {"sw.js"},
                         "mobile 資料夾和 sw.js 的 FILES 要一致，否則沒有網路時會打不開")

    def test_nothing_external_or_personal(self):
        for path in MOBILE.iterdir():
            self.assertIn(path.suffix, (".html", ".css", ".js", ".md", ".png", ".webmanifest"), path.name)
            if path.suffix in (".html", ".css", ".js", ".webmanifest"):
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"https?://|XMLHttpRequest|sendBeacon|WebSocket", path.name)


if __name__ == "__main__":
    unittest.main()
