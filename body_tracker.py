"""每日飲食 / 運動 / 體重記錄，以及減脂、維持、增肌的目標計算"""
import json
import re
import traceback
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional
from xml.sax.saxutils import escape

BASE_DIR = Path(__file__).resolve().parent
PROFILE_FILE = BASE_DIR / "body_profile.json"  # 個人資料
RECORD_FILE = BASE_DIR / "body_records.json"   # 飲食 / 運動記錄
WEIGHT_FILE = BASE_DIR / "body_weights.json"   # 體重記錄 {日期: 公斤}
CHEAT_FILE = BASE_DIR / "body_cheat_days.json"  # 作弊日 [日期, ...]，沒有這個檔案就是沒有作弊日
EXCEL_FILE = BASE_DIR / "body_records.xlsx"    # 匯出的 Excel
KNOWLEDGE_FILE = BASE_DIR / "docs" / "knowledge.md"     # 身體知識 (每個 ## 是一個主題)

# 範例預設值 (第一次執行時輸入自己的資料，存到 body_profile.json)
DEFAULT_PROFILE = {
    "sex": "男", "age": 30, "height_cm": 170.0, "weight_kg": 70.0,
    "body_fat": 22.0, "target_body_fat": 18.0,   # 百分比
    "activity": 1.2,                             # 只算日常活動，運動另外加
    "deficit": 300.0,                            # 目標每日熱量赤字 (kcal)
}
# 個人資料另可有選填的 "coach_target": {kcal, protein, fat, carbs}，沒有就用公式計算
# 以及選填的 "goal" (目標設定)，沒有就照原本的方式計算減脂:
#   {direction, shape, weight_kg, body_fat, surplus, muscle_kind, muscle_ratio}

# 營養項目: (欄位, 名稱, 單位)
NUTRIENTS = (("kcal", "熱量", "kcal"), ("protein", "蛋白質", "g"), ("fat", "脂肪", "g"), ("carbs", "碳水", "g"))

# 有氧強度 (MET)
CARDIO = {"1": ("慢跑", 7.0), "2": ("快走", 4.3), "3": ("衝刺", 11.0)}
# 重訓部位強度 (MET)
LIFTING = {"1": ("胸", 4.5), "2": ("背", 5.0), "3": ("臀", 5.0), "4": ("腿", 6.0)}
# 組數選項: (組數, 每組次數)
SCHEMES = {"1": (3, 15), "2": (4, 12)}
MOVEMENTS_PER_PART = 4    # 假設每個部位做 4 個動作
SEC_PER_REP, REST_SEC = 4, 90

PROTEIN_PER_KG, FAT_PER_KG = 1.6, 0.8
MIN_ENERGY_AVAILABILITY = 30   # (攝取 - 運動消耗) / 除脂體重，低於此值對身體不利
EXTREME_DEFICIT = 600          # 單日赤字超過此值視為過大
BALANCE_MARGIN = 100           # 估算誤差內視為持平
MIN_LIFT_DAYS = 2              # 7 天內建議的重訓天數
CHEAT_GAP_DAYS = 7             # 兩個作弊日建議至少相隔幾天 (依據見 docs/knowledge.md)
CHEAT_NOTICE_DAYS = 7          # 幾天內有預定的作弊日時，今天的摘要會提示
CHEAT_AHEAD_DAYS = 90          # 作弊日最多可以提前幾天安排，避免年份打錯

# 目標設定 (依據見 docs/knowledge.md「增肌與體態目標」)
LOSE, MAINTAIN, GAIN = "lose", "maintain", "gain"
DIRECTIONS = {LOSE: "減脂", MAINTAIN: "維持", GAIN: "增肌"}
# 體態類型: 名稱, {性別: (體脂率 %, 除脂體重 kg / 身高 m 平方)}。體脂率參考 ACE 分級，其餘為推算
SHAPES = {
    "1": ("線條清楚", {"男": (12, 18), "女": (20, 15)}),
    "2": ("結實均衡", {"男": (16, 19), "女": (23, 16)}),
    "3": ("力量厚實", {"男": (20, 19.5), "女": (27, 17)}),
}
SURPLUS_SHARE, MAX_SURPLUS_SHARE = 0.10, 0.20  # 增肌的熱量盈餘占總消耗：預設值、建議上限
GAIN_RATE = (0.25, 0.5)        # 增肌時每週增加體重的百分比
FIRST_LEAN_GAIN = 1.5          # 訓練研究中除脂體重平均約增加的公斤數，當作第一階段
SKELETAL_RATIO = {"男": 0.48, "女": 0.45}      # 骨骼肌重 / 除脂體重 (MRI 與 DXA)，各機器不同
MUSCLE_KINDS = {"1": "骨骼肌重", "2": "肌肉量", "3": "除脂體重"}


class BodySystem:
    """依個人資料與某一天的體重做計算"""

    def __init__(self, profile: dict, weight: Optional[float] = None):
        self.weight = weight or profile["weight_kg"]
        self.lean_mass = self.weight * (1 - profile["body_fat"] / 100)
        self.bmr = 370 + 21.6 * self.lean_mass              # Katch-McArdle (用體脂算)
        self.tdee = self.bmr * profile["activity"]          # 不含運動
        self.coach = profile.get("coach_target")            # 教練目標，沒設定是 None
        self.goal = profile.get("goal")                     # 目標設定，沒設定是 None (照原本的減脂計算)
        self.direction = self.goal["direction"] if self.goal else LOSE
        # 每日赤字；維持是 0，增肌是負數 (盈餘)
        planned = {LOSE: profile["deficit"], MAINTAIN: 0, GAIN: -(self.goal or {}).get("surplus", 0)}
        self.deficit = self.tdee - self.coach["kcal"] if self.coach else planned[self.direction]
        self.bmi = self.weight / (profile["height_cm"] / 100) ** 2
        self.target_protein_g = round(self.weight * PROTEIN_PER_KG)
        self.min_fat_g = round(self.weight * FAT_PER_KG)
        self.low_carbs_g = 2 * self.weight                  # 運動日碳水低於此值會提醒
        if self.coach:  # 判定跟著教練目標，吃到教練的量就不算不足
            self.target_protein_g = self.coach["protein"]
            self.min_fat_g = min(self.min_fat_g, self.coach["fat"])
            self.low_carbs_g = min(self.low_carbs_g, self.coach["carbs"])
        # 假設除脂體重不變，推算目標體重
        self.target_weight = self.lean_mass / (1 - profile["target_body_fat"] / 100)
        self.fat_to_lose = max(self.weight - self.target_weight, 0)
        if self.goal:
            self.target_weight = self.goal["weight_kg"]
            target_fat = self.target_weight * self.goal["body_fat"] / 100
            self.fat_to_lose = max(self.weight - self.lean_mass - target_fat, 0)
        # 教練目標不低於總消耗時沒有赤字，無法估算天數
        self.days_needed = self.fat_to_lose * 7700 / self.deficit if self.deficit > 0 else None

    def burn(self, met: float, minutes: float) -> float:
        # 扣掉 1 MET 的休息消耗 (TDEE 已經算過)，避免重複計算
        return (met - 1) * 3.5 * self.weight / 200 * minutes

    def daily_target(self, exercise_burn: float) -> dict:
        if self.coach:  # 教練可能已把運動算進去，不自動加上運動消耗
            return {key: self.coach[key] for key, _, _ in NUTRIENTS}
        # 熱量目標 = 總消耗 - 赤字 (增肌是加上盈餘)，但不低於基礎代謝，也不低於能量可用性下限
        kcal = max(self.tdee + exercise_burn - self.deficit, self.bmr,
                   MIN_ENERGY_AVAILABILITY * self.lean_mass + exercise_burn)
        protein, fat = self.target_protein_g, self.min_fat_g
        carbs = max((kcal - protein * 4 - fat * 9) / 4, 0)
        return {"kcal": kcal, "protein": protein, "fat": fat, "carbs": carbs}

    def cheat_range(self, exercise_burn: float) -> dict:
        """作弊日的建議範圍 {項目: (下限, 上限)}：從平常的目標到當天總消耗 (不增不減)，
        多出來的熱量給碳水，蛋白質和脂肪照平常的目標。
        維持和增肌平常就吃到總消耗以上，不再加量，所以上下限相同"""
        target = self.daily_target(exercise_burn)
        low = max(target["kcal"], MIN_ENERGY_AVAILABILITY * self.lean_mass + exercise_burn)  # 不低於吃太少的界線
        high = max(self.tdee + exercise_burn, low)
        carbs = tuple(target["carbs"] + (kcal - target["kcal"]) / 4 for kcal in (low, high))
        return {"kcal": (low, high), "carbs": carbs, "protein": target["protein"], "fat": target["fat"]}

    def coach_notes(self, exercise_burn: float) -> list:
        """教練目標的熱量偏低，或和增肌方向不同時的提醒"""
        if not self.coach:
            return []
        kcal, notes = self.coach["kcal"], []
        if kcal < self.bmr:
            notes.append(f"教練目標 {kcal:.0f} kcal 低於你的基礎代謝 (BMR) {self.bmr:.0f} kcal，"
                         "請和教練確認；若頭暈、很疲倦或月經不規律，請諮詢醫師或營養師")
        floor = MIN_ENERGY_AVAILABILITY * self.lean_mass + exercise_burn
        if kcal < floor:
            when = "扣掉當天運動後，" if exercise_burn else "即使不運動，"
            notes.append(f"{when}吃滿教練目標仍低於「吃太少」的界線 (當天約需 {floor:.0f} kcal)，"
                         "請問教練是否要多吃")
        elif self.direction == GAIN and kcal < self.tdee + exercise_burn:
            notes.append(f"吃滿教練目標仍低於當天總消耗 (約 {self.tdee + exercise_burn:.0f} kcal)，"
                         "和增肌方向不同，請和教練確認")
        return notes

    def advise(self, total: dict, cheat: bool = False) -> str:
        """當天還沒結束時的飲食建議。只說目前的情況，不評斷吃太少或太多，也不建議用少吃或多運動補償"""
        target = self.daily_target(total["burn"])
        low = high = target["kcal"]
        carbs_goal = target["carbs"]
        if cheat:
            advice = self.cheat_range(total["burn"])
            (low, high), (_, carbs_goal) = advice["kcal"], advice["carbs"]
        goal = "作弊日建議範圍" if cheat else "目標"
        kcal_left = round(high - total["kcal"])
        until_low = round(low - total["kcal"])
        protein, fat = (max(round(target[key] - total[key]), 0) for key in ("protein", "fat"))

        amount = f"{until_low}-{kcal_left}" if 0 < until_low < kcal_left else f"{max(kcal_left, 0)}"
        if not total["kcal"]:
            verb = "增肌目標" if self.direction == GAIN else "可吃"
            return f"還沒記飲食。今天{verb}約 {amount} kcal，每餐先安排蛋白質（全天目標 {target['protein']:.0f}g）"

        short = [f"{name}（還差 {left}g）" for name, left in (("蛋白質", protein), ("脂肪", fat)) if left]
        if kcal_left < -BALANCE_MARGIN:
            food = f"，優先補{'和'.join(short)}" if short else ""
            return (f"目前比{goal}多約 {-kcal_left} kcal，供參考。餓了還是可以吃{food}；"
                    "不用刻意少吃或多運動來補償")
        if kcal_left <= BALANCE_MARGIN:
            left = f"，還可吃約 {kcal_left} kcal" if kcal_left > 0 else ""
            text = f"目前熱量已接近{'作弊日建議上限' if cheat else goal}{left}。"
            if high < MIN_ENERGY_AVAILABILITY * self.lean_mass + total["burn"] - 0.5:  # 只有教練目標會偏低
                text += "但這個目標扣掉運動後偏低，餓或疲倦就再吃一點，並請問教練。"
            return text + (f"若還會再吃，優先補{'和'.join(short)}" if short else "蛋白質和脂肪已達標，照平常吃就好")

        text = f"目前{'離增肌目標還差' if self.direction == GAIN else '還可吃'}約 {amount} kcal。"
        # 碳水額度不超過剩下的熱量 (先扣掉要補的蛋白質和脂肪)
        carbs = round(min(carbs_goal - total["carbs"], (kcal_left - protein * 4 - fat * 9) / 4))
        if short:
            text += f"接下來優先補{'和'.join(short)}"
            if protein * 4 + fat * 9 > kcal_left:
                text += "；剩下的熱量不夠全部補滿，能補多少算多少"
        else:
            text += "蛋白質和脂肪已達標，" + (f"接下來可以選碳水（約 {carbs}g）" if carbs > 0 else "接下來照平常均衡吃就好")
        if short and carbs > 0:
            if total["burn"] and total["carbs"] < self.low_carbs_g:
                text += f"；今天有運動，也留一些碳水（最多約 {carbs}g）"
            elif cheat:
                text += f"；其餘以碳水為主（最多約 {carbs}g）"
        return text

    def judge(self, total: dict, lift_days: int, finished: bool, cheat: bool = False) -> tuple:
        """回傳 (能量平衡, 判定, 提醒清單)。finished=False 代表這一天還沒結束，
        判定改為依目前的記錄給建議。
        cheat=True (作弊日) 只是不判定吃太多，吃太少等提醒照常"""
        balance = total["kcal"] - (self.tdee + total["burn"])
        if not finished:
            return balance, f"進行中，{self.advise(total, cheat)}", []
        if not total["kcal"]:
            return balance, "未記錄飲食", []

        warnings = []
        availability = (total["kcal"] - total["burn"]) / self.lean_mass
        enough_protein = total["protein"] >= self.target_protein_g
        missing = []
        if not enough_protein:
            missing.append("蛋白質不足")
        if lift_days < MIN_LIFT_DAYS:
            missing.append(f"7天內重訓少於{MIN_LIFT_DAYS}天")

        if availability < MIN_ENERGY_AVAILABILITY:
            result = "吃太少（扣掉運動後，能量不夠身體運作）"
            warnings.append("若不是漏記，請多吃一點；長期如此會影響荷爾蒙、骨骼與恢復（知識庫：吃太少的風險）")
        elif balance < -EXTREME_DEFICIT:
            result = "赤字過大（容易掉肌肉、疲勞）"
        elif self.direction == GAIN:
            result = self.judge_gain(total, balance, missing, cheat)
        elif self.direction == MAINTAIN:
            result = self.judge_maintain(balance, missing, cheat)
        elif balance < -BALANCE_MARGIN:
            result = ("減脂條件良好（有赤字、蛋白質與重訓到位）" if not missing
                      else f"有赤字，但保肌條件不足：{'、'.join(missing)}")
        elif balance <= BALANCE_MARGIN:
            result = "熱量約略持平"
        elif cheat:
            result = "熱量盈餘，不判定為吃太多"
        else:
            result = ("熱量盈餘（有利增肌，但減脂會停下來）" if not missing
                      else f"熱量盈餘，且{'、'.join(missing)}")

        if total["fat"] < self.min_fat_g:
            warnings.append("脂肪偏低，長期可能影響荷爾蒙與脂溶性維生素吸收")
        if total["burn"] and total["carbs"] < self.low_carbs_g:
            warnings.append("運動日碳水偏低，訓練表現與肝醣恢復可能較差")
        return balance, result, warnings

    def judge_gain(self, total: dict, balance: float, missing: list, cheat: bool) -> str:
        expenditure = self.tdee + total["burn"]
        planned = self.daily_target(total["burn"])["kcal"] - expenditure  # 目標盈餘
        short = f"；另外{'、'.join(missing)}" if missing else ""
        if balance < -BALANCE_MARGIN:
            return f"熱量低於總消耗，增肌會比較慢，可以多吃一點{short}"
        if balance <= max(min(planned - BALANCE_MARGIN, BALANCE_MARGIN), 0):
            return f"熱量約略持平，離增肌的盈餘還差一點{short}"
        if balance > max(expenditure * MAX_SURPLUS_SHARE, planned) + BALANCE_MARGIN:
            return ("熱量盈餘，不判定為吃太多" if cheat
                    else f"有熱量盈餘，比建議範圍多，供參考；長期如此可能多增加脂肪{short}")
        return (f"有熱量盈餘，但增肌條件不足：{'、'.join(missing)}" if missing
                else "增肌條件良好（有盈餘、蛋白質與重訓到位）")

    @staticmethod
    def judge_maintain(balance: float, missing: list, cheat: bool) -> str:
        short = f"；另外{'、'.join(missing)}" if missing else ""
        if abs(balance) <= BALANCE_MARGIN:
            return f"熱量約略持平，符合維持目標{short}"
        if balance > 0 and cheat:
            return "熱量盈餘，不判定為吃太多"
        side = "高" if balance > 0 else "低"
        return f"熱量比維持量{side}；單日沒關係，看 7 日平均體重再決定要不要調整{short}"


# ---------- 輸入工具 ----------
BACK = ("-", "－")  # 任何輸入欄位打這個符號，就回到上一步


class Back(Exception):
    """使用者要求返回上一步"""


def read(prompt: str) -> str:
    ans = input(prompt).strip()
    if ans in BACK:
        raise Back
    return ans


def wizard(next_step) -> list:
    """依序提問並可返回上一步。next_step(已回答清單) 回傳下一題的函式，問完回傳 None。
    在第一題返回時，Back 會往外丟給呼叫者。"""
    answers = []
    while True:
        step = next_step(answers)
        if step is None:
            return answers
        try:
            answers.append(step())
        except Back:
            if not answers:
                raise
            answers.pop()


def ask_number(prompt: str, low: float = 0, high: float = 100000, default: float = 0.0,
               hint: str = "沒有直接按 Enter") -> float:
    while True:
        ans = read(f"{prompt} ({hint}): ")
        if not ans:
            return default
        try:
            value = float(ans)
            if low <= value <= high:
                return value
        except ValueError:
            pass
        print(f"  請輸入 {low:g} 到 {high:g} 之間的數字")


def ask_choice(prompt: str, options: dict, default: str = None) -> str:
    text = "  ".join(f"{k}.{v}" for k, v in options.items())
    hint = f" (Enter={options[default]})" if default else ""
    while True:
        ans = read(f"{prompt} [{text}]{hint}: ")
        if not ans and default:
            return default
        if ans in options:
            return ans
        print("  請輸入選項編號")


def ask_yes_no(prompt: str) -> bool:
    return ask_choice(prompt, {"1": "是", "2": "否"}) == "1"


def confirm_save() -> bool:
    """最後確認；選 2 回到上一題修改"""
    if ask_choice("確定儲存？", {"1": "儲存", "2": "返回上一步"}) == "2":
        raise Back
    return True


def ask_date(ahead: int = 0, planned=()) -> str:
    """選日期。ahead 是最多可選到幾天後 (0 代表不能選未來)；planned 裡的日期一律可選"""
    today = date.today()
    shortcuts = {"": 0, "1": -1}
    if ahead:
        shortcuts["2"] = 1
    hint = "，2=明天" if ahead else ""
    while True:
        ans = read(f"哪一天？ (Enter=今天，1=昨天{hint}，或輸入 年-月-日): ")
        if ans in shortcuts:
            return (today + timedelta(days=shortcuts[ans])).isoformat()
        try:
            day = datetime.strptime(ans, "%Y-%m-%d").date()
        except ValueError:
            print("  日期格式為 年-月-日")
            continue
        if (day - today).days <= ahead or day.isoformat() in planned:
            return day.isoformat()
        if ahead:
            print(f"  最多只能提前安排 {ahead} 天 (到 {today + timedelta(days=ahead)})，請檢查年份")
        else:
            print("  不能選未來的日期；要提前安排作弊日請用選單 11")


# ---------- 檔案 ----------
def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))  # 容許記事本加上的 BOM
    except ValueError as err:
        raise ValueError(f"{path.name} 格式損毀，請修正或改名後再執行 (原檔未被更動)") from err


def fill_record(record: dict) -> dict:
    """補上舊記錄缺少 (或為 null) 的欄位；原有的值與其他欄位都保留"""
    known = {k: v for k, v in record.items() if v is not None}
    r = {**record, "time": "未知", "protein": 0.0, "fat": 0.0, "carbs": 0.0,
         "burn": 0.0, "exercise": "", **known}
    if "kcal" not in known:  # 和記飲食相同，用 4/4/9 換算
        r["kcal"] = r["protein"] * 4 + r["carbs"] * 4 + r["fat"] * 9
    if "did_lifting" not in known:  # 重訓的運動內容一定有「15下x3組」這類文字
        r["did_lifting"] = bool(re.search(r"\d+下x\d+組", r["exercise"]))
    return r


def load_records() -> list:
    """讀取飲食 / 運動記錄。只在記憶體補欄位，不會因為讀取而改寫檔案"""
    records = load_json(RECORD_FILE, [])
    for i, r in enumerate(records, 1):
        if not r.get("date"):  # 日期無法推測，不能亂補
            raise ValueError(f"{RECORD_FILE.name} 第 {i} 筆缺少日期 date，請補上後再執行 (原檔未被更動)")
    return [fill_record(r) for r in records]


def load_cheat_days() -> set:
    return set(load_json(CHEAT_FILE, []))


def save_json(path: Path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def backup_and_clear():
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    for path in (RECORD_FILE, WEIGHT_FILE, CHEAT_FILE, EXCEL_FILE):
        if path.exists():
            backup = path.with_name(f"{path.stem}_backup_{stamp}{path.suffix}")
            number = 2
            while backup.exists():  # 電腦時鐘不夠細時檔名可能相同，加編號避免蓋掉舊備份
                backup = path.with_name(f"{path.stem}_backup_{stamp}_{number}{path.suffix}")
                number += 1
            path.rename(backup)
            print(f"舊記錄已備份為 {backup.name}")


# ---------- 個人資料 ----------
def edit_profile(old: dict, first: bool = False) -> dict:
    """修改個人資料。first=True (第一次使用) 時接著要設定目標，所以先不存檔"""
    has_goal = first or bool(old.get("goal"))  # 目標體脂和赤字改由目標設定處理
    print("\n--- 個人資料 (Enter 沿用目前的值，- 返回上一步) ---")
    if old.get("coach_target"):
        print("目前使用教練目標，這裡的每日熱量赤字不會影響目標；要改教練目標請用選單 10")
    sexes = {"1": "男", "2": "女"}
    activities = {"1": 1.2, "2": 1.35, "3": 1.5}

    def number(label, key, low, high):
        return key, lambda: ask_number(label, low, high, old[key], f"{old[key]:g}")

    def ask_sex():
        current = next(k for k, v in sexes.items() if v == old["sex"])
        return sexes[ask_choice("性別", sexes, current)]

    def ask_activity():
        labels = {"1": "久坐", "2": "常走動或站立", "3": "體力勞動"}
        current = next((k for k, v in activities.items() if v == old["activity"]), None)
        if current is None:  # 保留手動改過的係數
            labels["4"], activities["4"], current = f"維持 {old['activity']:g}", old["activity"], "4"
        return activities[ask_choice("日常活動量 (不含運動)", labels, current)]

    steps = [
        ("sex", ask_sex),
        number("年齡", "age", 10, 100),
        number("身高 cm", "height_cm", 120, 230),
        number("體重 kg", "weight_kg", 30, 250),
        number("目前體脂率 %", "body_fat", 5, 60),
        number("目標體脂率 %", "target_body_fat", 5, 60),
        ("activity", ask_activity),
        number("每日熱量赤字 kcal (建議 200-500)", "deficit", 50, 750),
        (None, confirm_save),
    ]
    if has_goal:
        steps = [step for step in steps if step[0] not in ("target_body_fat", "deficit")]
    if first:
        steps.pop()  # 設定完目標才一起確認儲存
    answers = wizard(lambda done: steps[len(done)][1] if len(done) < len(steps) else None)
    p = {**old, **{key: value for (key, _), value in zip(steps, answers) if key}}

    if first:  # 提醒由目標設定一起顯示
        return p
    if has_goal:
        for note in goal_notes(p, p["goal"], p["weight_kg"]):
            print(f"！{note}")
        if any(p[key] != old[key] for key in ("sex", "height_cm", "weight_kg", "body_fat")):
            print("目標數字不會自動跟著改；需要的話，請用選單 12 重新設定")
        save_json(PROFILE_FILE, p)
        return p
    if p["age"] < 18:
        print("！未滿 18 歲仍在發育，不建議自行減脂，請先詢問醫師或營養師")
    if p["weight_kg"] / (p["height_cm"] / 100) ** 2 < 18.5:
        print("！BMI 低於 18.5 (過輕)，不建議再減重")
    if p["target_body_fat"] < (18 if p["sex"] == "女" else 8):
        print("！目標體脂偏低，可能影響健康，建議調高")
    if p["target_body_fat"] >= p["body_fat"]:
        print("！目標體脂沒有低於目前體脂，目前的熱量目標是為減脂設計的；要維持或增肌請用選單 12")
    save_json(PROFILE_FILE, p)
    return p


# ---------- 目標設定 ----------
def estimate_goal(profile: dict, weight: float, direction: str, metric: str, value: float,
                  shape: Optional[str] = None) -> tuple:
    """由一個目標 (weight / body_fat / lean) 推算其餘數值，回傳 (目標體重, 目標體脂率, 說明)"""
    lean_now = weight * (1 - profile["body_fat"] / 100)
    if metric == "body_fat":
        if direction == LOSE:
            return lean_now / (1 - value / 100), value, "假設減脂時除脂體重維持不變"
        if direction == MAINTAIN:
            return weight, value, "假設體重維持不變，只改變體脂率"
        wanted = SHAPES[shape][1][profile["sex"]][1] * (profile["height_cm"] / 100) ** 2
        if wanted < lean_now + FIRST_LEAN_GAIN:
            return ((lean_now + FIRST_LEAN_GAIN) / (1 - value / 100), value,
                    f"你的除脂體重已達到或接近這個體態的參考值，先以增加 {FIRST_LEAN_GAIN:g}kg 當第一階段")
        return wanted / (1 - value / 100), value, "除脂體重依體態類型和身高推算"
    body_fat = SHAPES[shape][1][profile["sex"]][0]
    target = value if metric == "weight" else value / (1 - body_fat / 100)
    return target, body_fat, "體脂率依體態類型推算"


def goal_notes(profile: dict, goal: dict, weight: float) -> list:
    """目標不合理或可能影響健康時的提醒"""
    notes, direction, woman = [], goal["direction"], profile["sex"] == "女"
    height2 = (profile["height_cm"] / 100) ** 2
    target, body_fat = goal["weight_kg"], goal["body_fat"]
    lean_now, lean = weight * (1 - profile["body_fat"] / 100), target * (1 - body_fat / 100)
    fat_now, fat = weight - lean_now, target - lean
    tdee = BodySystem(profile, weight).tdee

    if profile["age"] < 18:
        notes.append("未滿 18 歲仍在發育，不建議自行設定體重或體脂目標，請先詢問醫師或營養師")
    if direction == LOSE and weight / height2 < 18.5:
        notes.append("目前 BMI 低於 18.5 (過輕)，不建議再減重")
    if target / height2 < 18.5:
        notes.append(f"目標體重的 BMI 約 {target / height2:.1f}，低於 18.5 (過輕)，建議調高到 {18.5 * height2:.1f}kg 以上")
    elif target / height2 >= 24:
        notes.append(f"目標體重的 BMI 約 {target / height2:.1f}，高於一般成人建議的 24；"
                     "BMI 不分肌肉和脂肪，請搭配體脂率和腰圍一起看")
    if body_fat < (14 if woman else 6):
        notes.append("目標體脂過低，可能危害健康，請調高，並先和醫師或營養師討論")
    elif body_fat < (18 if woman else 8):
        notes.append("目標體脂偏低，可能影響健康，建議調高")
    elif body_fat >= (32 if woman else 25):
        notes.append("目標體脂偏高，建議調低，或先和醫師或營養師討論")

    if direction == GAIN and target <= weight:
        notes.append("目標體重沒有高於目前體重，和增肌方向不同，請確認方向或數字")
    if direction == LOSE and fat >= fat_now:
        notes.append("這個目標不需要減少脂肪，和減脂方向不同，請確認方向或數字")
    if lean < lean_now - 1:
        notes.append(f"這個目標會少掉約 {lean_now - lean:.1f}kg 除脂體重 (包含肌肉)；"
                     f"若要保留，體脂 {body_fat:g}% 時體重約 {lean_now / (1 - body_fat / 100):.1f}kg")
    elif lean > lean_now + FIRST_LEAN_GAIN + 0.05:
        notes.append(f"這個目標要增加約 {lean - lean_now:.1f}kg 除脂體重；訓練研究平均約增加 {FIRST_LEAN_GAIN:g}kg，"
                     "可能需要很久，建議分階段")
        if direction == LOSE:
            notes.append("熱量赤字會影響肌肉增加，建議先減脂再增肌，或分開設定目標")
    if direction == GAIN and fat < fat_now - 1:
        notes.append(f"這個目標同時要減少約 {fat_now - fat:.1f}kg 脂肪，有熱量盈餘時不容易做到；"
                     "可以先減脂再增肌，或調高目標體脂")

    if direction == GAIN and goal["surplus"] > tdee * MAX_SURPLUS_SHARE:
        notes.append(f"盈餘超過總消耗的 {MAX_SURPLUS_SHARE:.0%} (約 {tdee * MAX_SURPLUS_SHARE:.0f} kcal)，"
                     "多出來的較可能變成脂肪，建議調低")
    if direction == LOSE:
        if profile["deficit"] > 500:
            notes.append("每日赤字超過 500 kcal，較容易影響肌肉，建議調低")
        if profile["deficit"] * 7 / 7700 > weight * 0.01:
            notes.append("推算每週減重超過體重的 1%，速度過快，建議調低赤字")
    return notes


def describe_goal(profile: dict) -> str:
    goal = profile["goal"]
    lean = goal["weight_kg"] * (1 - goal["body_fat"] / 100)
    text = f"體重 {goal['weight_kg']:.1f}kg / 體脂 {goal['body_fat']:.1f}% / 除脂體重約 {lean:.1f}kg"
    if goal.get("muscle_ratio"):
        return text + f" / {goal['muscle_kind']}約 {lean * goal['muscle_ratio']:.1f}kg (依你的報告比例估計)"
    return text + f" / 骨骼肌重約 {lean * SKELETAL_RATIO[profile['sex']]:.1f}kg (粗估，和各機器的數字可能差很多)"


def edit_goal(old: dict, weight: Optional[float] = None) -> dict:
    """設定目標方向與目標數字，回傳新的個人資料"""
    weight = weight or old["weight_kg"]
    me = BodySystem({**old, "goal": None, "coach_target": None}, weight)
    print("\n--- 目標設定 (- 返回上一步) ---")
    if old.get("goal"):
        print(f"目前：{DIRECTIONS[old['goal']['direction']]}，{describe_goal(old)}")
    print(f"目前體重 {weight:g}kg，體脂 {old['body_fat']:g}%，除脂體重約 {me.lean_mass:.1f}kg")
    if old.get("coach_target"):
        print("目前使用教練目標：每日飲食目標仍以教練數字為準，這裡的方向用於判定、趨勢和預估時間")
    metrics = {"1": "weight", "2": "body_fat", "3": "lean"}
    default_surplus = max(round(me.tdee * SURPLUS_SHARE, -1), 50)

    def ask_metric():
        print("只要填一個目標，其他由程式推算")
        return metrics[ask_choice("要填哪一個？", {"1": "目標體重", "2": "目標體脂率", "3": "目標肌肉量"})]

    def ask_kind():
        print("報告上的三種數字不同：\n"
              "  骨骼肌重：附在骨頭上、可以自己控制的肌肉，InBody 等報告常見\n"
              "  肌肉量：通常還包含內臟和水分，但不含骨頭的礦物質，各品牌定義可能不同，比骨骼肌重大\n"
              "  除脂體重：體重扣掉脂肪，還包含骨頭、內臟和水分，數字最大")
        return ask_choice("你的目標是哪一種？", MUSCLE_KINDS)

    def ask_shape():
        print("體態類型 (體脂率是參考值，沒有好壞之分)：")
        for name, by_sex in SHAPES.values():
            print(f"  {name}：體脂約 {by_sex[old['sex']][0]}%")
        return ask_choice("想要的體態類型", {key: name for key, (name, _) in SHAPES.items()})

    def required(prompt, low, high, hint="必填"):
        while True:
            value = ask_number(prompt, low, high, None, hint)
            if value is not None:
                return value
            print("  這一題需要填數字，要換別的目標請輸入 - 返回")

    def ask_value(a):
        if a["metric"] == "weight":
            return required("目標體重 kg", 30, 250)
        if a["metric"] == "body_fat":
            return required("目標體脂率 %", 5, 60)
        return required(f"目標{MUSCLE_KINDS[a['kind']]} kg", 5, 150)

    def estimate(a):
        ratio = a["muscle_now"] / me.lean_mass if "muscle_now" in a else 1
        value = a["value"] / ratio if a["metric"] == "lean" else a["value"]
        return estimate_goal(old, weight, a["direction"], a["metric"], value, a.get("shape"))

    def ask_weight(a):
        target, body_fat, reason = estimate(a)
        print(f"推算結果 (估計值，{reason})：體重 {target:.1f}kg / 體脂 {body_fat:.1f}% / "
              f"除脂體重 {target * (1 - body_fat / 100):.1f}kg")
        print("可以直接按 Enter 採用，或輸入想改的數字；除脂體重會跟著重算")
        return ask_number("目標體重 kg", 30, 250, target, f"{target:.1f}")

    def ask_body_fat(a):
        body_fat = estimate(a)[1]
        return ask_number("目標體脂率 %", 5, 60, body_fat, f"{body_fat:.1f}")

    def ask_pace(a):
        if a["direction"] == LOSE:
            return ask_number("每日熱量赤字 kcal (建議 200-500)", 50, 750, old["deficit"], f"{old['deficit']:g}")
        saved = (old.get("goal") or {}).get("surplus") or default_surplus
        return ask_number(f"每日熱量盈餘 kcal (建議約 {me.tdee * 0.05:.0f}-{me.tdee * MAX_SURPLUS_SHARE:.0f}，"
                          "有多年訓練經驗的人取低一點)", 50, 1000, saved, f"{saved:g}")

    def build(a):
        goal = {"direction": a["direction"], "shape": a.get("shape"),
                "weight_kg": a["weight"], "body_fat": a["body_fat"]}
        if "muscle_now" in a:
            goal.update(muscle_kind=MUSCLE_KINDS[a["kind"]], muscle_ratio=a["muscle_now"] / me.lean_mass)
        if a["direction"] == GAIN:
            goal["surplus"] = a["pace"]
        # 體脂目標和赤字也寫回原本的欄位，舊版程式仍讀得懂
        profile = {**old, "goal": goal, "target_body_fat": a["body_fat"]}
        if a["direction"] == LOSE:
            profile["deficit"] = a["pace"]
        return profile

    def confirm(a):
        profile = build(a)
        print(f"\n{DIRECTIONS[a['direction']]}目標：{describe_goal(profile)}")
        by_formula = BodySystem({**profile, "coach_target": None}, weight)
        print(f"每日目標 (不運動時)：{format_target(by_formula.daily_target(0))}"
              f"{'，供參考，仍以教練數字為準' if old.get('coach_target') else ''}")
        for note in goal_notes(profile, profile["goal"], weight):
            print(f"！{note}")
        return confirm_save()

    def questions(a):
        """依目前的回答列出所有題目 (欄位, 提問函式)"""
        names = {str(i): key for i, key in enumerate(DIRECTIONS, 1)}
        labels = {number: DIRECTIONS[key] for number, key in names.items()}
        steps = [("direction", lambda: names[ask_choice("目標方向", labels)]), ("metric", ask_metric)]
        if a.get("metric") == "lean":
            steps.append(("kind", ask_kind))
            if a.get("kind") in ("1", "2"):
                name = MUSCLE_KINDS[a["kind"]]
                steps.append(("muscle_now", lambda: required(f"目前的{name} kg (同一台機器的報告，用來換算)",
                                                             5, round(me.lean_mass, 1))))
        steps.append(("value", lambda: ask_value(a)))
        if a.get("metric") != "body_fat" or a.get("direction") == GAIN:  # 其他情況用不到體態類型
            steps.append(("shape", ask_shape))
        steps += [("weight", lambda: ask_weight(a)), ("body_fat", lambda: ask_body_fat(a))]
        if a.get("direction") != MAINTAIN:
            steps.append(("pace", lambda: ask_pace(a)))
        return steps + [("save", lambda: confirm(a))]

    def named(done):
        a = {}
        for value in done:  # 後面有哪些題目由前面的回答決定，所以逐題對應
            a[questions(a)[len(a)][0]] = value
        return a

    def next_step(done):
        a = named(done)
        steps = questions(a)
        return steps[len(done)][1] if len(done) < len(steps) else None

    profile = build(named(wizard(next_step)))
    save_json(PROFILE_FILE, profile)
    print("已儲存目標設定")
    return profile


# ---------- 教練目標 ----------
def format_target(target: dict) -> str:
    return " / ".join(f"{label} {target[key]:.0f}{unit}" for key, label, unit in NUTRIENTS)


def edit_coach_target(old: dict, weight: Optional[float] = None) -> dict:
    """輸入、修改或清除教練目標，回傳新的個人資料"""
    print("\n--- 教練目標 (- 返回上一步) ---")
    current = old.get("coach_target") or {}
    formula = {k: v for k, v in old.items() if k != "coach_target"}
    if current:
        print(f"目前：{format_target(current)}")
        action = ask_choice("要做什麼？", {"1": "修改", "2": "清除，改回公式計算", "3": "返回"})
        if action == "3":
            raise Back
        if action == "2":
            if not ask_yes_no("確定清除教練目標？"):
                raise Back
            save_json(PROFILE_FILE, formula)
            print("已清除，改回公式計算")
            return formula
    else:
        print("填入教練給的每日數字，之後會取代公式算出的目標")

    def ask(key, label, unit):
        low, high = (500, 10000) if key == "kcal" else (0, 1500)
        hint = f"{current[key]:g}" if current else "必填"
        while True:
            value = ask_number(f"每日{label} {unit}", low, high, current.get(key), hint)
            if value is not None:
                return value
            print("  四個數字都要填；教練沒給的項目請先問教練")

    def build(done):
        return {**old, "coach_target": {key: value for (key, _, _), value in zip(NUTRIENTS, done)}}

    def confirm(done):
        me = BodySystem(build(done), weight)
        by_formula = BodySystem(formula, weight)
        coach = me.coach
        print(f"教練目標：{format_target(coach)}")
        print(f"公式估算 (不運動時，供參考)：{format_target(by_formula.daily_target(0))}")
        from_macros = coach["protein"] * 4 + coach["fat"] * 9 + coach["carbs"] * 4
        if abs(from_macros - coach["kcal"]) > coach["kcal"] * 0.1:
            print(f"！三大營養素換算約 {from_macros:.0f} kcal，和熱量目標差超過 10%，請檢查有沒有打錯")
        if coach["fat"] < by_formula.min_fat_g:
            print(f"！脂肪低於一般建議的 {by_formula.min_fat_g}g，請和教練確認")
        for note in me.coach_notes(0):
            print(f"！{note}")
        return confirm_save()

    def next_step(done):
        if len(done) < len(NUTRIENTS):
            return lambda: ask(*NUTRIENTS[len(done)])
        return (lambda: confirm(done)) if len(done) == len(NUTRIENTS) else None

    profile = build(wizard(next_step))
    save_json(PROFILE_FILE, profile)
    print("已儲存教練目標")
    return profile


def load_profile() -> dict:
    if PROFILE_FILE.exists():
        return {**DEFAULT_PROFILE, **load_json(PROFILE_FILE, {})}
    print("第一次使用，請先確認個人資料")
    draft = DEFAULT_PROFILE
    while True:
        try:
            draft = edit_profile(draft, first=True)  # 返回時保留已填的資料
            return edit_goal(draft)
        except Back:
            print("  第一次使用需要先完成個人資料和目標，請重新輸入")


# ---------- 統計 ----------
def summarize(entries: list) -> dict:
    total = {k: sum(e[k] for e in entries) for k in ("kcal", "protein", "fat", "carbs", "burn")}
    total["did_lifting"] = any(e["did_lifting"] for e in entries)
    total["exercise"] = "、".join(e["exercise"] for e in entries if e["exercise"])
    return total


def group_by_date(records: list) -> dict:
    grouped = {}
    for r in records:
        grouped.setdefault(r["date"], []).append(r)
    return grouped


def weight_on(weights: dict, day: str):
    """該日或之前最近一次量的體重，沒有則回傳 None"""
    past = [d for d in weights if d <= day]
    return weights[max(past)] if past else None


def days_back(day: str, n: int) -> str:
    return (date.fromisoformat(day) - timedelta(days=n)).isoformat()


def days_until(day: str) -> int:
    """從今天到該日還有幾天，過去的日期是負數"""
    return (date.fromisoformat(day) - date.today()).days


def day_label(day: str) -> str:
    """未來日期的說法，例如「明天 (2026-01-02)」"""
    days = days_until(day)
    name = {1: "明天", 2: "後天"}.get(days, f"{days} 天後")
    return f"{name} ({day})"


def lift_days(records: list, day: str) -> int:
    """含當天在內的 7 天裡，有重訓的天數"""
    start = days_back(day, 6)
    return len({r["date"] for r in records if r["did_lifting"] and start <= r["date"] <= day})


def weight_trend(weights: dict, today: str, direction: str = LOSE) -> str:
    """比較最近 7 天與前 7 天的平均體重，避免被單日水分變化誤導"""
    def average(newest, oldest):
        values = [w for d, w in weights.items() if days_back(today, oldest) <= d <= days_back(today, newest)]
        return sum(values) / len(values) if len(values) >= 3 else None

    now, before = average(0, 6), average(7, 13)
    if now is None or before is None:
        return "體重趨勢：資料不足 (前後兩週各量 3 次以上才能比較)"
    change = now - before
    rate = change / before * 100
    slow, fast = GAIN_RATE
    if direction == GAIN and rate <= fast:
        if rate < -0.1:
            note = "下降中；增肌時體重通常會慢慢上升，先檢查漏記，再考慮多吃一點"
        elif rate <= 0.1:
            note = "大致持平；若連續 2-4 週如此，可以把盈餘調高一點"
        elif rate < slow:
            note = "緩慢上升，可以繼續觀察"
        else:
            note = f"上升速度符合增肌參考值 (每週 {slow:g}-{fast:g}%)"
    elif direction == GAIN:
        note = "上升較快，可能多增加水分或脂肪；若連續 2-4 週如此，可以把盈餘調低一點"
    elif direction == MAINTAIN and rate >= -1:
        if abs(rate) <= slow:
            note = "大致維持，符合目標"
        else:
            note = f"{'上升' if rate > 0 else '下降'}中；可能是水分變化，若連續 2-4 週如此，再微調吃的量"
    elif rate < -1:
        note = "下降太快，可能掉到肌肉或水分，考慮多吃一點"
    elif rate < -0.1:
        note = "下降速度合理"
    elif rate <= 0.1:
        note = "大致持平；若連續 2-4 週如此，檢查漏記或把活動係數調低一點"
    else:
        note = "上升中；先檢查漏記，女性也要考慮生理期水分"
    return f"體重趨勢：7日平均 {now:.1f}kg，比前一週 {change:+.1f}kg ({rate:+.1f}%)，{note}"


# ---------- 記錄功能 ----------
def entry_time(day: str) -> str:
    return datetime.now().strftime("%H:%M") if day == date.today().isoformat() else "補記"


def add_food(me: BodySystem, records: list, day: str):
    print("\n--- 本次攝取 (只填這次吃的量) ---")
    labels = ("熱量 kcal", "蛋白質 g", "脂肪 g", "碳水 g")

    def next_step(done):
        if len(done) < len(labels):
            return lambda: ask_number(labels[len(done)])
        return confirm_save if len(done) == len(labels) else None

    kcal, protein, fat, carbs = wizard(next_step)[:4]
    if kcal == 0:  # 沒填熱量就用 4/4/9 換算
        kcal = protein * 4 + carbs * 4 + fat * 9
    if not kcal:
        print("沒有輸入任何數值，未記錄")
        return
    records.append({"date": day, "time": entry_time(day), "kcal": kcal, "protein": protein,
                    "fat": fat, "carbs": carbs, "burn": 0.0, "exercise": "", "did_lifting": False})
    save_json(RECORD_FILE, records)
    per_meal = me.weight * 0.3
    if kcal >= 300 and protein < per_meal:
        print(f"小提醒：正餐的蛋白質抓 {per_meal:.0f}g 以上，分散到三四餐較有利肌肉合成")


def ask_parts() -> list:
    names = "  ".join(f"{k}.{v[0]}" for k, v in LIFTING.items())
    while True:
        raw = read(f"重訓部位 [{names}] (可多選，如 3,4): ")
        parts = list(dict.fromkeys(raw.replace("，", ",").replace(",", " ").split()))
        if parts and all(p in LIFTING for p in parts):
            return parts
        print("  請輸入選項編號")


def add_exercise(me: BodySystem, records: list, day: str):
    cardio = {k: v[0] for k, v in CARDIO.items()}
    schemes = {k: f"{reps}下x{sets}組" for k, (sets, reps) in SCHEMES.items()}

    def next_step(done):
        # 依目前的回答決定下一題：分鐘 → (類型) → 是否重訓 → (部位 → 各部位組數) → 確認
        if not done:
            return lambda: ask_number("有氧分鐘數", high=600)
        i = 1
        if done[0] > 0:
            if len(done) == i:
                return lambda: ask_choice("有氧類型", cardio)
            i += 1
        if len(done) == i:
            return lambda: ask_yes_no("是否重訓？")
        lifting, i = done[i], i + 1
        if lifting:
            if len(done) == i:
                return ask_parts
            parts, i = done[i], i + 1
            if len(done) < i + len(parts):
                name = LIFTING[parts[len(done) - i]][0]
                return lambda: ask_choice(f"{name}的組數", schemes)
            i += len(parts)
        if len(done) == i and (done[0] > 0 or lifting):
            return confirm_save
        return None

    answers = wizard(next_step)
    burn, details, did_lifting = 0.0, [], False
    minutes = answers.pop(0)
    if minutes > 0:
        name, met = CARDIO[answers.pop(0)]
        kcal = me.burn(met, minutes)
        burn += kcal
        details.append(f"{name}{minutes:g}分({kcal:.0f}kcal)")

    if answers.pop(0):
        parts = answers.pop(0)
        for part, scheme in zip(parts, answers):
            name, met = LIFTING[part]
            sets, reps = SCHEMES[scheme]
            minutes = MOVEMENTS_PER_PART * sets * (reps * SEC_PER_REP + REST_SEC) / 60
            kcal = me.burn(met, minutes)
            burn += kcal
            did_lifting = True
            details.append(f"{name}{reps}下x{sets}組({kcal:.0f}kcal)")

    if not details:
        print("沒有輸入任何運動，未記錄")
        return
    records.append({"date": day, "time": entry_time(day), "kcal": 0.0, "protein": 0.0, "fat": 0.0,
                    "carbs": 0.0, "burn": burn, "exercise": "、".join(details), "did_lifting": did_lifting})
    save_json(RECORD_FILE, records)
    print(f"已記錄，約多消耗 {burn:.0f} kcal")


def add_weight(weights: dict, day: str):
    print("建議固定在早上起床、如廁後、進食前量")
    value = ask_number("體重 kg", 30, 250)
    if value:
        weights[day] = value
        save_json(WEIGHT_FILE, weights)
        print("已記錄 (同一天重複輸入會覆蓋)")


def toggle_cheat_day(cheat_days: set, day: str):
    """標記或取消作弊日"""
    marked = day in cheat_days
    name = day_label(day) if days_until(day) > 0 else day
    if not ask_yes_no(f"{name} 已是作弊日，要取消嗎？" if marked else f"把 {name} 標記為作弊日？"):
        print("未變更")
        return
    changed = cheat_days ^ {day}
    save_json(CHEAT_FILE, sorted(changed))
    cheat_days ^= {day}  # 存檔成功才更新記憶體
    if marked:
        print("已取消作弊日")
        return
    print("已標記為作弊日")
    near = [d for d in cheat_days if d != day and days_back(day, CHEAT_GAP_DAYS) < d < days_back(day, -CHEAT_GAP_DAYS)]
    if near:
        print(f"參考：{'、'.join(sorted(near))} 也是作弊日，一般建議相隔 {CHEAT_GAP_DAYS} 天以上")
    print("若曾有飲食失調，或常常吃到停不下來，先不要安排作弊日，請找醫師或營養師討論")


def delete_entries(records: list, day: str):
    """列出指定日期的記錄，讓使用者刪掉輸入錯的那幾筆 (其他日期不受影響)"""
    while True:
        todays = [r for r in records if r["date"] == day]
        if not todays:
            print(f"{day} 沒有飲食或運動記錄")
            return
        print(f"\n{day} 已記錄：")
        for i, r in enumerate(todays, 1):
            print(f"  {i}. {r['time']} 熱量{r['kcal']:g} 蛋白質{r['protein']:g} "
                  f"脂肪{r['fat']:g} 碳水{r['carbs']:g} {r['exercise']}")
        options = {str(i): r for i, r in enumerate(todays, 1)}
        ans = input("輸入要刪除的編號，沒有直接按 Enter: ").strip()
        if not ans or ans in BACK:
            return
        if ans not in options:
            print("  請輸入清單上的編號")
        else:
            try:
                sure = ask_yes_no(f"確定刪除第 {ans} 筆？")
            except Back:
                continue
            if sure:
                records[:] = [r for r in records if r is not options[ans]]
                save_json(RECORD_FILE, records)
                print("  已刪除")


def print_cheat_range(me: BodySystem, burn: float, label: str = "作弊日建議範圍"):
    advice = me.cheat_range(burn)
    (low, high), (carbs_low, carbs_high) = advice["kcal"], advice["carbs"]
    kcal_text, carbs_text = f"{low:.0f}-{high:.0f}", f"{carbs_low:.0f}-{carbs_high:.0f}"
    if me.goal and me.direction != LOSE and high - low < 1:
        print(f"{DIRECTIONS[me.direction]}時平常就吃到總消耗左右或以上，不需要再加量，照平常的目標即可")
        kcal_text, carbs_text = f"約 {low:.0f}", f"約 {carbs_low:.0f}"
    print(f"{label}：熱量 {kcal_text} kcal，蛋白質 {advice['protein']:.0f}g 以上，"
          f"脂肪約 {advice['fat']:.0f}g，碳水 {carbs_text}g (知識庫：作弊日怎麼吃)")


def show_cheat_plan(profile: dict, records: list, weights: dict, day: str, cheat_days):
    """預定的作弊日還沒到，沒有記錄可以摘要，改為顯示預估範圍和今天的建議"""
    print(f"\n===== 預定作弊日：{day_label(day)} =====")
    print_cheat_range(BodySystem(profile, weight_on(weights, day)), 0, "預估建議範圍")
    print("這是用目前的體重、當天不運動來預估；到了當天，會依實際的體重和運動記錄更新")
    print("在那之前照平常的目標吃就好，不用預先少吃或多運動")
    today = date.today().isoformat()
    total = summarize([r for r in records if r["date"] == today])
    me = BodySystem(profile, weight_on(weights, today))
    print(f"今天的建議：{me.advise(total, today in cheat_days)}")


def show_summary(profile: dict, records: list, weights: dict, day: str, cheat_days=()):
    me = BodySystem(profile, weight_on(weights, day))
    total = summarize([r for r in records if r["date"] == day])
    target = me.daily_target(total["burn"])
    finished = day < date.today().isoformat()
    lifted = lift_days(records, day)
    cheat = day in cheat_days
    balance, result, warnings = me.judge(total, lifted, finished, cheat)

    print(f"\n===== {day} 累計{' (作弊日)' if cheat else ''} =====")
    if cheat:
        print("作弊日：照常記錄，不判定吃太多。其他天照原本的目標，不用刻意少吃或多運動來補償")
        print_cheat_range(me, total["burn"])
        high = me.cheat_range(total["burn"])["kcal"][1]
        if finished and total["kcal"] > high + BALANCE_MARGIN:  # 當天還沒結束時由判定說明
            print(f"比建議範圍多 {total['kcal'] - high:.0f} kcal，供參考；接下來照平常的目標吃就好")
    coming = [d for d in cheat_days if 0 < days_until(d) <= CHEAT_NOTICE_DAYS]
    if coming and days_until(day) == 0:
        usual = "" if cheat else "今天照平常的目標吃，"
        print(f"預定：{day_label(min(coming))} 是作弊日。{usual}不用預先少吃或多運動")
    if me.goal:
        print(f"目標方向：{DIRECTIONS[me.direction]}")
    print(f"運動：{total['exercise'] or '無'}")
    print(f"運動消耗 {total['burn']:.0f} kcal，總消耗 {me.tdee + total['burn']:.0f} kcal")
    if me.coach:
        print("目標來源：教練目標 (運動日不自動增加)")
    for key, label, unit in NUTRIENTS:
        left = target[key] - total[key]
        status = f"還可吃 {left:.0f}{unit}" if left >= 0 else f"已超過 {-left:.0f}{unit}"
        if me.direction == GAIN and left > 0:
            status = f"還差 {left:.0f}{unit}"
        if (cheat or me.direction == GAIN) and left < 0:
            status = f"比目標多 {-left:.0f}{unit}"
        if key in ("protein", "fat"):  # 這兩項是下限，超過不算問題
            status = f"還差 {left:.0f}{unit}" if left > 0 else "已達標"
        print(f"{label}：已攝取 {total[key]:.0f} / 目標 {target[key]:.0f}{unit} → {status}")
    print(f"7 天內重訓 {lifted} 天 (建議至少 {MIN_LIFT_DAYS} 天)")
    if finished:
        print(f"能量平衡：{balance:+.0f} kcal (估算值，誤差約 ±10% 以上)")
    print(f"判定：{result}")
    for warning in warnings + me.coach_notes(total["burn"]):
        print(f"提醒：{warning}")
    print(weight_trend(weights, day, me.direction))


def load_topics() -> list:
    """回傳 [(標題, 內文)]"""
    if not KNOWLEDGE_FILE.exists():
        return []
    blocks = KNOWLEDGE_FILE.read_text(encoding="utf-8-sig").split("\n## ")[1:]
    return [tuple(part.strip() for part in (block + "\n").split("\n", 1)) for block in blocks]


def show_knowledge():
    topics = load_topics()
    if not topics:
        print(f"找不到 {KNOWLEDGE_FILE.name}，請確認它在程式旁的 docs 資料夾裡")
        return
    while True:
        print("\n--- 身體知識 ---")
        for i, (title, _) in enumerate(topics, 1):
            print(f"  {i}. {title}")
        ans = input("看哪一個？ (Enter 返回): ").strip()
        if not ans or ans in BACK:
            return
        if ans.isdigit() and 1 <= int(ans) <= len(topics):
            title, body = topics[int(ans) - 1]
            print(f"\n【{title}】\n{body.replace('**', '')}")
        else:
            print("  請輸入清單上的編號")


# ---------- Excel (只用內建模組) ----------
# 版面設定：每個分頁的大分類標題 (名稱, 佔幾欄, 顏色)
GROUPS = {
    "每日總結": [("日期", 3, "gray"), ("攝取", 4, "blue"), ("運動與熱量", 2, "green"),
                ("剩餘額度", 4, "gold"), ("備註", 2, "gray")],
    "明細": [("時間", 2, "gray"), ("攝取", 4, "blue"), ("運動", 2, "green")],
}
COLORS = {"gray": ("595959", "EDEDED"), "blue": ("2F5597", "D9E2F3"),
          "green": ("548235", "E2EFDA"), "gold": ("BF8F00", "FFF2CC")}  # (大分類, 欄位標題)
LEFT_COLUMNS = ("運動內容", "結果")                 # 這些欄靠左對齊
# 儲存格樣式編號 (對應 styles_xml 的 cellXfs)
CENTER, LEFT_WRAP, DATE, DECIMAL, INTEGER, FIRST_HEADER = 1, 2, 3, 4, 5, 6
CHEAT_LABEL = "作弊日"                             # 作弊日的「結果」欄以此開頭


def styles_xml() -> str:
    def font(size, color, bold=False):
        return f'<font>{"<b/>" if bold else ""}<sz val="{size}"/><color rgb="FF{color}"/><name val="新細明體"/></font>'

    def fill(color):
        return f'<fill><patternFill patternType="solid"><fgColor rgb="FF{color}"/></patternFill></fill>'

    def xf(num=0, font_id=0, fill_id=0, border=1, align="center"):
        return (f'<xf numFmtId="{num}" fontId="{font_id}" fillId="{fill_id}" borderId="{border}" xfId="0" '
                'applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1">'
                f'<alignment horizontal="{align}" vertical="center" wrapText="1"/></xf>')

    fills = ['<fill><patternFill patternType="none"/></fill>', '<fill><patternFill patternType="gray125"/></fill>']
    xfs = [xf(border=0), xf(), xf(align="left"), xf(164), xf(165), xf(1)]
    for dark, light in COLORS.values():
        xfs += [xf(font_id=2, fill_id=len(fills)), xf(font_id=1, fill_id=len(fills) + 1)]
        fills += [fill(dark), fill(light)]

    side = '<color rgb="FFBFBFBF"/>'
    thin = "".join(f'<{s} style="thin">{side}</{s}>' for s in ("left", "right", "top", "bottom"))
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<numFmts count="2"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/>'
            '<numFmt numFmtId="165" formatCode="#,##0.0"/></numFmts>'
            f'<fonts count="3">{font(12, "000000")}{font(12, "000000", True)}{font(13, "FFFFFF", True)}</fonts>'
            f'<fills count="{len(fills)}">{"".join(fills)}</fills>'
            f'<borders count="2"><border/><border>{thin}</border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(xfs)}">{"".join(xfs)}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
            '<dxfs count="1"><dxf><font><b/><color rgb="FF9C0006"/></font>'
            '<fill><patternFill><bgColor rgb="FFFFC7CE"/></patternFill></fill></dxf></dxfs>'
            '</styleSheet>')


def sheet_xml(name: str, rows: list, mark_over: bool = True) -> str:
    heads = rows[0]
    letters = [chr(ord("A") + i) for i in range(len(heads))]

    def cell(ref, value, style):
        if isinstance(value, (int, float)):
            return f'<c r="{ref}" s="{style}"><v>{value}</v></c>'
        return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>'

    def row(number, cells, height):
        return f'<row r="{number}" ht="{height}" customHeight="1">{"".join(cells)}</row>'

    # 第 1 列大分類、第 2 列欄位標題
    top, sub, merges, col = [], [], [], 0
    for title, span, color in GROUPS[name]:
        style = FIRST_HEADER + 2 * list(COLORS).index(color)
        for i in range(col, col + span):
            top.append(cell(f"{letters[i]}1", title if i == col else "", style))
            sub.append(cell(f"{letters[i]}2", heads[i], style + 1))
        merges.append(f"{letters[col]}1:{letters[col + span - 1]}1")
        col += span
    body = [row(1, top, 24), row(2, sub, 30)]

    # 欄寬依最長的內容決定，列高依行數決定，避免文字被擋住
    def text_width(text):
        # 中文與全形字算兩格寬
        return max(sum(2 if ord(ch) > 0x2E7F else 1 for ch in line) for line in text.split("\n"))

    widths = [text_width(head) for head in heads]
    for number, values in enumerate(rows[1:], 3):
        cells, line_count = [], 1
        for i, (letter, head, value) in enumerate(zip(letters, heads, values)):
            shown = str(value)
            if head in LEFT_COLUMNS:
                style = LEFT_WRAP
                value = shown = shown.replace("、", "\n")  # 一個運動項目一行
                line_count = max(line_count, shown.count("\n") + 1)
            elif head == "日期":
                style, value = DATE, (date.fromisoformat(value) - date(1899, 12, 30)).days
            elif head == "第幾天":
                style = INTEGER
            elif isinstance(value, (int, float)):
                style, shown = DECIMAL, f"{value:,.1f}"
            else:
                style = CENTER
            widths[i] = max(widths[i], text_width(shown))
            cells.append(cell(f"{letter}{number}", value, style))
        body.append(row(number, cells, 20 * line_count + 6))

    cols = "".join(f'<col min="{i}" max="{i}" customWidth="1" width="{round(w * 1.15) + 4}"/>'
                   for i, w in enumerate(widths, 1))

    # 剩餘額度變成負數 (超標) 時標紅；作弊日保留數字但不標紅；維持和增肌整份都不標 (mark_over=False)
    remaining = [letter for letter, h in zip(letters, heads) if h.startswith("剩餘")]
    highlight = ""
    if remaining and mark_over:
        result = letters[heads.index("結果")]
        highlight = (f'<conditionalFormatting sqref="{remaining[0]}3:{remaining[-1]}{len(rows) + 1}">'
                     '<cfRule type="expression" dxfId="0" priority="1">'
                     f'<formula>AND({remaining[0]}3&lt;0,LEFT(${result}3,{len(CHEAT_LABEL)})&lt;&gt;'
                     f'"{CHEAT_LABEL}")</formula></cfRule></conditionalFormatting>')

    merge_xml = "".join(f'<mergeCell ref="{m}"/>' for m in merges)
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetViews><sheetView workbookViewId="0">'
            '<pane xSplit="2" ySplit="2" topLeftCell="C3" activePane="bottomRight" state="frozen"/>'
            '</sheetView></sheetViews>'
            '<sheetFormatPr defaultRowHeight="15"/>'
            f'<cols>{cols}</cols><sheetData>{"".join(body)}</sheetData>'
            f'<mergeCells count="{len(merges)}">{merge_xml}</mergeCells>'
            f"{highlight}</worksheet>")


def write_xlsx(path: Path, sheets: dict, mark_over: bool = True):
    ns = "http://schemas.openxmlformats.org"
    head = '<?xml version="1.0" encoding="UTF-8"?>'
    ids = range(1, len(sheets) + 1)
    files = {
        "[Content_Types].xml": head
        + f'<Types xmlns="{ns}/package/2006/content-types">'
        + '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        + '<Default Extension="xml" ContentType="application/xml"/>'
        + '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in ids)
        + '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        + "</Types>",
        "_rels/.rels": head
        + f'<Relationships xmlns="{ns}/package/2006/relationships">'
        + f'<Relationship Id="rId1" Type="{ns}/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        + "</Relationships>",
        "xl/workbook.xml": head
        + f'<workbook xmlns="{ns}/spreadsheetml/2006/main" xmlns:r="{ns}/officeDocument/2006/relationships"><sheets>'
        + "".join(f'<sheet name="{escape(n)}" sheetId="{i}" r:id="rId{i}"/>' for i, n in zip(ids, sheets))
        + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": head
        + f'<Relationships xmlns="{ns}/package/2006/relationships">'
        + "".join(f'<Relationship Id="rId{i}" Type="{ns}/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in ids)
        + f'<Relationship Id="rIdStyles" Type="{ns}/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        + "</Relationships>",
        "xl/styles.xml": styles_xml(),
    }
    for i, (name, rows) in zip(ids, sheets.items()):
        files[f"xl/worksheets/sheet{i}.xml"] = sheet_xml(name, rows, mark_over)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            z.writestr(name, content)


def export_excel(profile: dict, records: list, weights: dict, cheat_days=()):
    daily = [["第幾天", "日期", "體重kg", "攝取kcal", "蛋白質g", "脂肪g", "碳水g", "運動消耗kcal",
              "能量平衡kcal", "剩餘kcal", "剩餘蛋白質g", "剩餘脂肪g", "剩餘碳水g", "運動內容", "結果"]]
    by_date = group_by_date(records)
    days = sorted(set(by_date) | set(weights) | set(cheat_days))
    first = date.fromisoformat(days[0])
    for day in days:
        if days_until(day) > 0 and day not in by_date and day not in weights:  # 預定的作弊日，還沒有數字
            row = [(date.fromisoformat(day) - first).days + 1, day] + [""] * (len(daily[0]) - 3)
            daily.append(row + [f"{CHEAT_LABEL}：預定，日期還沒到"])
            continue
        me = BodySystem(profile, weight_on(weights, day))
        total = summarize(by_date.get(day, []))
        target = me.daily_target(total["burn"])
        cheat = day in cheat_days
        finished = day < date.today().isoformat()
        balance, result, _ = me.judge(total, lift_days(records, day), finished, cheat)
        if not finished:  # 建議較長，一句一行，避免欄位太寬
            result = re.sub(r"([。；])(?=.)", r"\1\n", result)
        if cheat:
            result = f"{CHEAT_LABEL}：{result}"
        daily.append(
            [(date.fromisoformat(day) - first).days + 1, day, weights.get(day, "")]
            + [round(total[k], 1) for k in ("kcal", "protein", "fat", "carbs", "burn")]
            + [round(balance, 1) if total["kcal"] else ""]
            + [round(target[k] - total[k], 1) for k in ("kcal", "protein", "fat", "carbs")]
            + [total["exercise"], result])

    detail = [["日期", "時間", "攝取kcal", "蛋白質g", "脂肪g", "碳水g", "運動消耗kcal", "運動內容"]]
    for r in sorted(records, key=lambda r: r["date"]):
        detail.append([r["date"], r["time"]]
                      + [round(r[k], 1) for k in ("kcal", "protein", "fat", "carbs", "burn")]
                      + [r["exercise"]])
    write_xlsx(EXCEL_FILE, {"每日總結": daily, "明細": detail},
               BodySystem(profile).direction == LOSE)


# ---------- 主程式 ----------
MENU = {"1": "記飲食", "2": "記運動", "3": "記體重", "4": "看某天摘要", "5": "刪除錯誤記錄",
        "6": "身體知識", "7": "匯出 Excel", "8": "修改個人資料", "9": "清空記錄", "10": "教練目標",
        "11": "作弊日", "12": "目標設定", "0": "離開"}


def goal_progress(me: BodySystem) -> str:
    """目標設定的進度與預估時間"""
    gap = me.target_weight - me.weight
    if me.direction == GAIN:
        if gap <= 0:
            return "已達到目標體重，可以用選單 12 改成維持或設定下一階段"
        if me.deficit >= 0:
            return f"需增加 {gap:.1f}kg，教練目標不高於不含運動的總消耗，無法估算時間"
        slow, fast = (gap / (me.weight * rate / 100) for rate in GAIN_RATE)
        return (f"需增加 {gap:.1f}kg，以每週增加體重的 {GAIN_RATE[0]:g}-{GAIN_RATE[1]:g}% 計算，"
                f"約 {fast:.0f}-{slow:.0f} 週 (粗估；肌肉增加通常更慢)")
    if me.direction == MAINTAIN:
        return f"和目標體重相差 {gap:+.1f}kg；維持方向不估算時間，看 7 日平均體重即可"
    if me.fat_to_lose < 0.1:
        return "脂肪量已達到目標，可以用選單 12 改成維持或增肌"
    if me.days_needed is None:
        return f"需減脂 {me.fat_to_lose:.1f}kg，教練目標不低於不含運動的總消耗，無法估算天數"
    how = "照教練目標、不計運動" if me.coach else "至少"
    return f"需減脂 {me.fat_to_lose:.1f}kg，{how}約 {me.days_needed:.0f} 天 (粗估，實際通常更久)"


def show_header(profile: dict, weights: dict):
    me = BodySystem(profile, weight_on(weights, date.today().isoformat()))
    print(f"\n=== 身體記錄系統 ({profile['age']:g}歲{profile['sex']}性 {profile['height_cm']:g}cm "
          f"{me.weight:g}kg 體脂{profile['body_fat']:g}% BMI {me.bmi:.1f}) ===")
    print(f"BMR {me.bmr:.0f} / 不含運動總消耗 {me.tdee:.0f} kcal")
    if me.coach:
        print(f"教練目標：{format_target(me.coach)}")
    if me.goal:
        print(f"目標方向：{DIRECTIONS[me.direction]}，{describe_goal(profile)}")
        print(goal_progress(me))
    elif me.fat_to_lose:
        if me.days_needed is None:
            days = "教練目標不低於不含運動的總消耗，無法估算天數"
        elif me.coach:
            days = f"照教練目標、不計運動約 {me.days_needed:.0f} 天 (粗估)"
        else:
            days = f"至少約 {me.days_needed:.0f} 天 (實際通常更久)"
        print(f"目標體脂 {profile['target_body_fat']:g}%：約 {me.target_weight:.1f}kg，"
              f"需減脂 {me.fat_to_lose:.1f}kg，{days}")


def run_dated(choice: str, profile: dict, records: list, weights: dict, cheat_days: set):
    """需要選日期的功能。在第一題返回會回到日期，日期再返回則回主選單。"""
    print("(任何欄位輸入 - 可返回上一步)")
    while True:
        try:
            if choice == "11":
                day = ask_date(CHEAT_AHEAD_DAYS, cheat_days)
            else:
                day = ask_date(planned=cheat_days if choice == "4" else ())
        except Back:
            return
        me = BodySystem(profile, weight_on(weights, day))
        try:
            if choice == "1":
                add_food(me, records, day)
            elif choice == "2":
                add_exercise(me, records, day)
            elif choice == "3":
                add_weight(weights, day)
            elif choice == "5":
                delete_entries(records, day)
            elif choice == "11":
                toggle_cheat_day(cheat_days, day)
        except Back:
            continue
        if days_until(day) <= 0:
            show_summary(profile, records, weights, day, cheat_days)
        elif day in cheat_days:
            show_cheat_plan(profile, records, weights, day, cheat_days)
        return


def main():
    profile = load_profile()
    records = load_records()
    weights = load_json(WEIGHT_FILE, {})
    cheat_days = load_cheat_days()
    show_header(profile, weights)
    today = date.today().isoformat()
    if any(r["date"] < today for r in records):
        show_summary(profile, records, weights, max(r["date"] for r in records if r["date"] < today), cheat_days)

    while True:
        print("\n" + "  ".join(f"{k}.{v}" for k, v in MENU.items()))
        choice = input("請選擇: ").strip()
        if choice == "0":
            return
        if choice in ("1", "2", "3", "4", "5", "11"):
            run_dated(choice, profile, records, weights, cheat_days)
        elif choice == "6":
            show_knowledge()
        elif choice == "7":
            if not records and not weights and not cheat_days:
                print("還沒有任何記錄")
                continue
            try:
                export_excel(profile, records, weights, cheat_days)
                print(f"已寫入 {EXCEL_FILE}")
            except PermissionError:
                print("寫入失敗：請先關閉 Excel 檔案再匯出一次")
        elif choice == "8":
            try:
                profile = edit_profile(profile)
                show_header(profile, weights)
            except Back:
                print("  未修改個人資料")
        elif choice == "10":
            try:
                profile = edit_coach_target(profile, weight_on(weights, today))
                show_header(profile, weights)
            except Back:
                print("  未修改教練目標")
        elif choice == "12":
            try:
                profile = edit_goal(profile, weight_on(weights, today))
                show_header(profile, weights)
            except Back:
                print("  未修改目標設定")
        elif choice == "9":
            print("舊記錄會改名備份。")
            if input("確定清空？ [1.清空  2.取消]: ").strip() == "1":
                try:
                    backup_and_clear()
                finally:  # 即使中途失敗，記憶體也要和檔案一致
                    records = load_records()
                    weights = load_json(WEIGHT_FILE, {})
                    cheat_days = load_cheat_days()
        else:
            print("  請輸入選項編號")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\n已中止")
    except Exception:
        traceback.print_exc()  # 印出錯誤，避免雙擊執行時視窗直接消失
    finally:
        try:
            input("\n按 Enter 關閉視窗...")
        except (KeyboardInterrupt, EOFError):
            pass
