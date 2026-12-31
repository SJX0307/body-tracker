/* 手機網頁版的計算與記錄規則，沒有畫面。
 *
 * 內容對應 body_tracker.py (計算) 和 web_app.py (檢查輸入、存檔)，結果必須完全一樣。
 * 改規則時兩邊都要改；tests/test_mobile.py 會用同樣的虛構資料比對兩邊。
 *
 * 資料 data 的四個部分就是電腦版的四個檔案：
 *   { profile, records, weights, cheat_days }，profile 是 null 代表還沒填個人資料
 */
"use strict";
const Core = (() => {
  const DEFAULT_PROFILE = {
    sex: "男", age: 30, height_cm: 170, weight_kg: 70, body_fat: 22, target_body_fat: 18, activity: 1.2, deficit: 300,
  };
  const NUTRIENTS = [["kcal", "熱量", "kcal"], ["protein", "蛋白質", "g"], ["fat", "脂肪", "g"], ["carbs", "碳水", "g"]];
  const CARDIO = { 1: ["慢跑", 7.0], 2: ["快走", 4.3], 3: ["衝刺", 11.0] };
  const LIFTING = { 1: ["胸", 4.5], 2: ["背", 5.0], 3: ["臀", 5.0], 4: ["腿", 6.0] };
  const SCHEMES = { 1: [3, 15], 2: [4, 12] };   // 組數, 每組次數
  const MOVEMENTS_PER_PART = 4, SEC_PER_REP = 4, REST_SEC = 90;
  const PROTEIN_PER_KG = 1.6, FAT_PER_KG = 0.8;
  const MIN_ENERGY_AVAILABILITY = 30, EXTREME_DEFICIT = 600, BALANCE_MARGIN = 100, MIN_LIFT_DAYS = 2;
  const CHEAT_GAP_DAYS = 7, CHEAT_NOTICE_DAYS = 7, CHEAT_AHEAD_DAYS = 90;
  const LOSE = "lose", MAINTAIN = "maintain", GAIN = "gain";
  const DIRECTIONS = { lose: "減脂", maintain: "維持", gain: "增肌" };
  const SHAPES = {
    1: ["線條清楚", { 男: [12, 18], 女: [20, 15] }],
    2: ["結實均衡", { 男: [16, 19], 女: [23, 16] }],
    3: ["力量厚實", { 男: [20, 19.5], 女: [27, 17] }],
  };
  const SURPLUS_SHARE = 0.10, MAX_SURPLUS_SHARE = 0.20, GAIN_RATE = [0.25, 0.5], FIRST_LEAN_GAIN = 1.5;
  const SKELETAL_RATIO = { 男: 0.48, 女: 0.45 };
  const MUSCLE_KINDS = { 1: "骨骼肌重", 2: "肌肉量", 3: "除脂體重" };
  const ACTIVITIES = [1.2, 1.35, 1.5];

  /** 使用者填的資料有問題，訊息直接顯示在畫面上 */
  class Invalid extends Error {}

  const has = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
  /** 會補回小數誤差的加總，和 Python 3.12 以後的 sum() 相同 */
  function sum(values) {
    let total = 0, lost = 0;
    for (const x of values) {
      const next = total + x;
      lost += Math.abs(total) >= Math.abs(x) ? (total - next) + x : (x - next) + total;
      total = next;
    }
    return total + lost;
  }
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);

  // ---------- 數字格式：和 Python 相同，剛好一半時取偶數 ----------
  /** 等同 Python 的 f"{x:.{digits}f}" */
  function fixed(x, digits = 0) {
    const size = Math.abs(x);
    let text = size.toFixed(digits);
    const scaled = size * 2 ** (digits + 1);
    if (scaled < 2 ** 52 && scaled % 2 === 1) {   // 剛好在正中間，toFixed 一律進位，Python 取偶數
      const low = Math.floor(size * 10 ** digits);
      text = ((low % 2 ? low + 1 : low) / 10 ** digits).toFixed(digits);
    }
    return (x < 0 || Object.is(x, -0) ? "-" : "") + text;
  }
  const signed = (x, digits) => (x < 0 || Object.is(x, -0) ? "" : "+") + fixed(x, digits);
  const round = (x, digits = 0) => Number(fixed(x, digits)) + 0;   // + 0 把 -0 變成 0
  /** 等同 Python 的 round(x, -1) */
  function roundTens(x) {
    const tens = Math.floor(x / 10), rest = x - tens * 10;
    return (rest > 5 || (rest === 5 && tens % 2) ? tens + 1 : tens) * 10;
  }
  /** 等同 Python 的 f"{x:g}" */
  function general(x) {
    if (!x) return "0";
    const [digits, power] = x.toExponential(5).split("e");
    const exponent = Number(power);
    if (exponent >= -4 && exponent < 6) {
      const text = fixed(x, 5 - exponent);
      return text.includes(".") ? text.replace(/\.?0+$/, "") : text;
    }
    return `${digits.replace(/\.?0+$/, "")}e${exponent < 0 ? "-" : "+"}${String(Math.abs(exponent)).padStart(2, "0")}`;
  }

  // ---------- 日期：一律用「年-月-日」文字，用 UTC 加減，不受時區和日光節約影響 ----------
  const DAY_MS = 86400000;
  const dayNumber = (day) => Date.parse(day + "T00:00:00Z") / DAY_MS;
  const addDays = (day, n) => new Date((dayNumber(day) + n) * DAY_MS).toISOString().slice(0, 10);
  function isDate(text) {
    if (typeof text !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(text) || text < "0001") return false;
    const number = dayNumber(text);
    return Number.isFinite(number) && addDays(text, 0) === text;   // 擋掉 2 月 30 日
  }
  /** 手機當地時間的現在：{ today: "2026-01-05", time: "08:30" } */
  function localNow(now = new Date()) {
    const two = (n) => String(n).padStart(2, "0");
    return {
      today: `${String(now.getFullYear()).padStart(4, "0")}-${two(now.getMonth() + 1)}-${two(now.getDate())}`,
      time: `${two(now.getHours())}:${two(now.getMinutes())}`,
    };
  }
  const daysUntil = (day, today) => dayNumber(day) - dayNumber(today);
  function dayLabel(day, today) {
    const days = daysUntil(day, today);
    return `${{ 1: "明天", 2: "後天" }[days] || `${days} 天後`} (${day})`;
  }

  // ---------- 計算 (對應 body_tracker.BodySystem) ----------
  class BodySystem {
    constructor(profile, weight) {
      this.weight = weight || profile.weight_kg;
      this.leanMass = this.weight * (1 - profile.body_fat / 100);
      this.bmr = 370 + 21.6 * this.leanMass;
      this.tdee = this.bmr * profile.activity;
      this.coach = profile.coach_target || null;
      this.goal = profile.goal || null;
      this.direction = this.goal ? this.goal.direction : LOSE;
      const planned = { lose: profile.deficit, maintain: 0, gain: -((this.goal || {}).surplus || 0) };
      this.deficit = this.coach ? this.tdee - this.coach.kcal : planned[this.direction];
      this.bmi = this.weight / (profile.height_cm / 100) ** 2;
      this.targetProtein = round(this.weight * PROTEIN_PER_KG);
      this.minFat = round(this.weight * FAT_PER_KG);
      this.lowCarbs = 2 * this.weight;
      if (this.coach) {
        this.targetProtein = this.coach.protein;
        this.minFat = Math.min(this.minFat, this.coach.fat);
        this.lowCarbs = Math.min(this.lowCarbs, this.coach.carbs);
      }
      this.targetWeight = this.leanMass / (1 - profile.target_body_fat / 100);
      this.fatToLose = Math.max(this.weight - this.targetWeight, 0);
      if (this.goal) {
        this.targetWeight = this.goal.weight_kg;
        const targetFat = this.targetWeight * this.goal.body_fat / 100;
        this.fatToLose = Math.max(this.weight - this.leanMass - targetFat, 0);
      }
      this.daysNeeded = this.deficit > 0 ? this.fatToLose * 7700 / this.deficit : null;
    }

    burn(met, minutes) {
      return (met - 1) * 3.5 * this.weight / 200 * minutes;
    }

    dailyTarget(burn) {
      if (this.coach) return Object.fromEntries(NUTRIENTS.map(([key]) => [key, this.coach[key]]));
      const kcal = Math.max(this.tdee + burn - this.deficit, this.bmr, MIN_ENERGY_AVAILABILITY * this.leanMass + burn);
      const protein = this.targetProtein, fat = this.minFat;
      return { kcal, protein, fat, carbs: Math.max((kcal - protein * 4 - fat * 9) / 4, 0) };
    }

    cheatRange(burn) {
      const target = this.dailyTarget(burn);
      const low = Math.max(target.kcal, MIN_ENERGY_AVAILABILITY * this.leanMass + burn);
      const high = Math.max(this.tdee + burn, low);
      const carbs = [low, high].map((kcal) => target.carbs + (kcal - target.kcal) / 4);
      return { kcal: [low, high], carbs, protein: target.protein, fat: target.fat };
    }

    coachNotes(burn) {
      if (!this.coach) return [];
      const kcal = this.coach.kcal, notes = [];
      if (kcal < this.bmr) {
        notes.push(`教練目標 ${fixed(kcal)} kcal 低於你的基礎代謝 (BMR) ${fixed(this.bmr)} kcal，` +
          "請和教練確認；若頭暈、很疲倦或月經不規律，請諮詢醫師或營養師");
      }
      const floor = MIN_ENERGY_AVAILABILITY * this.leanMass + burn;
      if (kcal < floor) {
        notes.push(`${burn ? "扣掉當天運動後，" : "即使不運動，"}吃滿教練目標仍低於「吃太少」的界線 (當天約需 ${fixed(floor)} kcal)，` +
          "請問教練是否要多吃");
      } else if (this.direction === GAIN && kcal < this.tdee + burn) {
        notes.push(`吃滿教練目標仍低於當天總消耗 (約 ${fixed(this.tdee + burn)} kcal)，和增肌方向不同，請和教練確認`);
      }
      return notes;
    }

    advise(total, cheat = false) {
      const target = this.dailyTarget(total.burn);
      let low = target.kcal, high = target.kcal, carbsGoal = target.carbs;
      if (cheat) {
        const range = this.cheatRange(total.burn);
        [low, high] = range.kcal;
        carbsGoal = range.carbs[1];
      }
      const goal = cheat ? "作弊日建議範圍" : "目標";
      const left = round(high - total.kcal), untilLow = round(low - total.kcal);
      const protein = Math.max(round(target.protein - total.protein), 0);
      const fat = Math.max(round(target.fat - total.fat), 0);
      const amount = untilLow > 0 && untilLow < left ? `${untilLow}-${left}` : `${Math.max(left, 0)}`;
      if (!total.kcal) {
        return `還沒記飲食。今天${this.direction === GAIN ? "增肌目標" : "可吃"}約 ${amount} kcal，` +
          `每餐先安排蛋白質（全天目標 ${fixed(target.protein)}g）`;
      }
      const short = [["蛋白質", protein], ["脂肪", fat]].filter(([, n]) => n).map(([name, n]) => `${name}（還差 ${n}g）`);
      if (left < -BALANCE_MARGIN) {
        return `目前比${goal}多約 ${-left} kcal，供參考。餓了還是可以吃${short.length ? `，優先補${short.join("和")}` : ""}；` +
          "不用刻意少吃或多運動來補償";
      }
      if (left <= BALANCE_MARGIN) {
        let text = `目前熱量已接近${cheat ? "作弊日建議上限" : goal}${left > 0 ? `，還可吃約 ${left} kcal` : ""}。`;
        if (high < MIN_ENERGY_AVAILABILITY * this.leanMass + total.burn - 0.5) {
          text += "但這個目標扣掉運動後偏低，餓或疲倦就再吃一點，並請問教練。";
        }
        return text + (short.length ? `若還會再吃，優先補${short.join("和")}` : "蛋白質和脂肪已達標，照平常吃就好");
      }
      let text = `目前${this.direction === GAIN ? "離增肌目標還差" : "還可吃"}約 ${amount} kcal。`;
      const carbs = round(Math.min(carbsGoal - total.carbs, (left - protein * 4 - fat * 9) / 4));
      if (short.length) {
        text += `接下來優先補${short.join("和")}`;
        if (protein * 4 + fat * 9 > left) text += "；剩下的熱量不夠全部補滿，能補多少算多少";
      } else {
        text += "蛋白質和脂肪已達標，" + (carbs > 0 ? `接下來可以選碳水（約 ${carbs}g）` : "接下來照平常均衡吃就好");
      }
      if (short.length && carbs > 0) {
        if (total.burn && total.carbs < this.lowCarbs) text += `；今天有運動，也留一些碳水（最多約 ${carbs}g）`;
        else if (cheat) text += `；其餘以碳水為主（最多約 ${carbs}g）`;
      }
      return text;
    }

    /** 回傳 [能量平衡, 判定, 提醒清單] */
    judge(total, lifted, finished, cheat = false) {
      const balance = total.kcal - (this.tdee + total.burn);
      if (!finished) return [balance, `進行中，${this.advise(total, cheat)}`, []];
      if (!total.kcal) return [balance, "未記錄飲食", []];
      const warnings = [], missing = [];
      const availability = (total.kcal - total.burn) / this.leanMass;
      if (total.protein < this.targetProtein) missing.push("蛋白質不足");
      if (lifted < MIN_LIFT_DAYS) missing.push(`7天內重訓少於${MIN_LIFT_DAYS}天`);
      const list = missing.join("、");
      let result;
      if (availability < MIN_ENERGY_AVAILABILITY) {
        result = "吃太少（扣掉運動後，能量不夠身體運作）";
        warnings.push("若不是漏記，請多吃一點；長期如此會影響荷爾蒙、骨骼與恢復（知識庫：吃太少的風險）");
      } else if (balance < -EXTREME_DEFICIT) {
        result = "赤字過大（容易掉肌肉、疲勞）";
      } else if (this.direction === GAIN) {
        result = this.judgeGain(total, balance, list, cheat);
      } else if (this.direction === MAINTAIN) {
        result = this.judgeMaintain(balance, list, cheat);
      } else if (balance < -BALANCE_MARGIN) {
        result = list ? `有赤字，但保肌條件不足：${list}` : "減脂條件良好（有赤字、蛋白質與重訓到位）";
      } else if (balance <= BALANCE_MARGIN) {
        result = "熱量約略持平";
      } else if (cheat) {
        result = "熱量盈餘，不判定為吃太多";
      } else {
        result = list ? `熱量盈餘，且${list}` : "熱量盈餘（有利增肌，但減脂會停下來）";
      }
      if (total.fat < this.minFat) warnings.push("脂肪偏低，長期可能影響荷爾蒙與脂溶性維生素吸收");
      if (total.burn && total.carbs < this.lowCarbs) warnings.push("運動日碳水偏低，訓練表現與肝醣恢復可能較差");
      return [balance, result, warnings];
    }

    judgeGain(total, balance, list, cheat) {
      const expenditure = this.tdee + total.burn;
      const planned = this.dailyTarget(total.burn).kcal - expenditure;
      const short = list ? `；另外${list}` : "";
      if (balance < -BALANCE_MARGIN) return `熱量低於總消耗，增肌會比較慢，可以多吃一點${short}`;
      if (balance <= Math.max(Math.min(planned - BALANCE_MARGIN, BALANCE_MARGIN), 0)) {
        return `熱量約略持平，離增肌的盈餘還差一點${short}`;
      }
      if (balance > Math.max(expenditure * MAX_SURPLUS_SHARE, planned) + BALANCE_MARGIN) {
        return cheat ? "熱量盈餘，不判定為吃太多" : `有熱量盈餘，比建議範圍多，供參考；長期如此可能多增加脂肪${short}`;
      }
      return list ? `有熱量盈餘，但增肌條件不足：${list}` : "增肌條件良好（有盈餘、蛋白質與重訓到位）";
    }

    judgeMaintain(balance, list, cheat) {
      const short = list ? `；另外${list}` : "";
      if (Math.abs(balance) <= BALANCE_MARGIN) return `熱量約略持平，符合維持目標${short}`;
      if (balance > 0 && cheat) return "熱量盈餘，不判定為吃太多";
      return `熱量比維持量${balance > 0 ? "高" : "低"}；單日沒關係，看 7 日平均體重再決定要不要調整${short}`;
    }
  }

  // ---------- 記錄的讀取與統計 ----------
  /** 補上舊記錄缺少 (或為 null) 的欄位，只在記憶體補，不改原本的資料 */
  function fillRecord(record) {
    const known = Object.fromEntries(Object.entries(record).filter(([, value]) => value !== null));
    const r = { ...record, time: "未知", protein: 0, fat: 0, carbs: 0, burn: 0, exercise: "", ...known };
    if (!has(known, "kcal")) r.kcal = r.protein * 4 + r.carbs * 4 + r.fat * 9;
    if (!has(known, "did_lifting")) r.did_lifting = /\d+下x\d+組/.test(r.exercise);
    return r;
  }

  function summarize(entries) {
    const total = {};
    for (const key of ["kcal", "protein", "fat", "carbs", "burn"]) total[key] = sum(entries.map((e) => e[key]));
    total.did_lifting = entries.some((e) => e.did_lifting);
    total.exercise = entries.map((e) => e.exercise).filter(Boolean).join("、");
    return total;
  }

  function weightOn(weights, day) {
    const past = Object.keys(weights).filter((d) => d <= day).sort();
    return past.length ? weights[past[past.length - 1]] : null;
  }

  function liftDays(records, day) {
    const start = addDays(day, -6);
    return new Set(records.filter((r) => r.did_lifting && start <= r.date && r.date <= day).map((r) => r.date)).size;
  }

  function weightTrend(weights, today, direction = LOSE) {
    const average = (newest, oldest) => {
      const from = addDays(today, -oldest), to = addDays(today, -newest);
      const values = Object.entries(weights).filter(([d]) => from <= d && d <= to).map(([, w]) => w);
      return values.length >= 3 ? sum(values) / values.length : null;
    };
    const now = average(0, 6), before = average(7, 13);
    if (now === null || before === null) return "體重趨勢：資料不足 (前後兩週各量 3 次以上才能比較)";
    const change = now - before, rate = change / before * 100;
    const [slow, fast] = GAIN_RATE;
    let note;
    if (direction === GAIN && rate <= fast) {
      if (rate < -0.1) note = "下降中；增肌時體重通常會慢慢上升，先檢查漏記，再考慮多吃一點";
      else if (rate <= 0.1) note = "大致持平；若連續 2-4 週如此，可以把盈餘調高一點";
      else if (rate < slow) note = "緩慢上升，可以繼續觀察";
      else note = `上升速度符合增肌參考值 (每週 ${general(slow)}-${general(fast)}%)`;
    } else if (direction === GAIN) {
      note = "上升較快，可能多增加水分或脂肪；若連續 2-4 週如此，可以把盈餘調低一點";
    } else if (direction === MAINTAIN && rate >= -1) {
      note = Math.abs(rate) <= slow ? "大致維持，符合目標"
        : `${rate > 0 ? "上升" : "下降"}中；可能是水分變化，若連續 2-4 週如此，再微調吃的量`;
    } else if (rate < -1) note = "下降太快，可能掉到肌肉或水分，考慮多吃一點";
    else if (rate < -0.1) note = "下降速度合理";
    else if (rate <= 0.1) note = "大致持平；若連續 2-4 週如此，檢查漏記或把活動係數調低一點";
    else note = "上升中；先檢查漏記，女性也要考慮生理期水分";
    return `體重趨勢：7日平均 ${fixed(now, 1)}kg，比前一週 ${signed(change, 1)}kg (${signed(rate, 1)}%)，${note}`;
  }

  // ---------- 目標設定 ----------
  function estimateGoal(profile, weight, direction, metric, value, shape) {
    const leanNow = weight * (1 - profile.body_fat / 100);
    if (metric === "body_fat") {
      if (direction === LOSE) return [leanNow / (1 - value / 100), value, "假設減脂時除脂體重維持不變"];
      if (direction === MAINTAIN) return [weight, value, "假設體重維持不變，只改變體脂率"];
      const wanted = SHAPES[shape][1][profile.sex][1] * (profile.height_cm / 100) ** 2;
      if (wanted < leanNow + FIRST_LEAN_GAIN) {
        return [(leanNow + FIRST_LEAN_GAIN) / (1 - value / 100), value,
          `你的除脂體重已達到或接近這個體態的參考值，先以增加 ${general(FIRST_LEAN_GAIN)}kg 當第一階段`];
      }
      return [wanted / (1 - value / 100), value, "除脂體重依體態類型和身高推算"];
    }
    const bodyFat = SHAPES[shape][1][profile.sex][0];
    return [metric === "weight" ? value : value / (1 - bodyFat / 100), bodyFat, "體脂率依體態類型推算"];
  }

  function goalNotes(profile, goal, weight) {
    const notes = [], direction = goal.direction, woman = profile.sex === "女";
    const height2 = (profile.height_cm / 100) ** 2;
    const target = goal.weight_kg, bodyFat = goal.body_fat;
    const leanNow = weight * (1 - profile.body_fat / 100), lean = target * (1 - bodyFat / 100);
    const fatNow = weight - leanNow, fat = target - lean;
    const tdee = new BodySystem(profile, weight).tdee;

    if (profile.age < 18) notes.push("未滿 18 歲仍在發育，不建議自行設定體重或體脂目標，請先詢問醫師或營養師");
    if (direction === LOSE && weight / height2 < 18.5) notes.push("目前 BMI 低於 18.5 (過輕)，不建議再減重");
    if (target / height2 < 18.5) {
      notes.push(`目標體重的 BMI 約 ${fixed(target / height2, 1)}，低於 18.5 (過輕)，建議調高到 ${fixed(18.5 * height2, 1)}kg 以上`);
    } else if (target / height2 >= 24) {
      notes.push(`目標體重的 BMI 約 ${fixed(target / height2, 1)}，高於一般成人建議的 24；` +
        "BMI 不分肌肉和脂肪，請搭配體脂率和腰圍一起看");
    }
    if (bodyFat < (woman ? 14 : 6)) notes.push("目標體脂過低，可能危害健康，請調高，並先和醫師或營養師討論");
    else if (bodyFat < (woman ? 18 : 8)) notes.push("目標體脂偏低，可能影響健康，建議調高");
    else if (bodyFat >= (woman ? 32 : 25)) notes.push("目標體脂偏高，建議調低，或先和醫師或營養師討論");

    if (direction === GAIN && target <= weight) notes.push("目標體重沒有高於目前體重，和增肌方向不同，請確認方向或數字");
    if (direction === LOSE && fat >= fatNow) notes.push("這個目標不需要減少脂肪，和減脂方向不同，請確認方向或數字");
    if (lean < leanNow - 1) {
      notes.push(`這個目標會少掉約 ${fixed(leanNow - lean, 1)}kg 除脂體重 (包含肌肉)；` +
        `若要保留，體脂 ${general(bodyFat)}% 時體重約 ${fixed(leanNow / (1 - bodyFat / 100), 1)}kg`);
    } else if (lean > leanNow + FIRST_LEAN_GAIN + 0.05) {
      notes.push(`這個目標要增加約 ${fixed(lean - leanNow, 1)}kg 除脂體重；訓練研究平均約增加 ${general(FIRST_LEAN_GAIN)}kg，` +
        "可能需要很久，建議分階段");
      if (direction === LOSE) notes.push("熱量赤字會影響肌肉增加，建議先減脂再增肌，或分開設定目標");
    }
    if (direction === GAIN && fat < fatNow - 1) {
      notes.push(`這個目標同時要減少約 ${fixed(fatNow - fat, 1)}kg 脂肪，有熱量盈餘時不容易做到；` +
        "可以先減脂再增肌，或調高目標體脂");
    }
    if (direction === GAIN && (goal.surplus || 0) > tdee * MAX_SURPLUS_SHARE) {
      notes.push(`盈餘超過總消耗的 20% (約 ${fixed(tdee * MAX_SURPLUS_SHARE)} kcal)，多出來的較可能變成脂肪，建議調低`);
    }
    if (direction === LOSE) {
      if (profile.deficit > 500) notes.push("每日赤字超過 500 kcal，較容易影響肌肉，建議調低");
      if (profile.deficit * 7 / 7700 > weight * 0.01) notes.push("推算每週減重超過體重的 1%，速度過快，建議調低赤字");
    }
    return notes;
  }

  function describeGoal(profile) {
    const goal = profile.goal, lean = goal.weight_kg * (1 - goal.body_fat / 100);
    const text = `體重 ${fixed(goal.weight_kg, 1)}kg / 體脂 ${fixed(goal.body_fat, 1)}% / 除脂體重約 ${fixed(lean, 1)}kg`;
    if (goal.muscle_ratio) {
      return `${text} / ${goal.muscle_kind}約 ${fixed(lean * goal.muscle_ratio, 1)}kg (依你的報告比例估計)`;
    }
    return `${text} / 骨骼肌重約 ${fixed(lean * SKELETAL_RATIO[profile.sex], 1)}kg (粗估，和各機器的數字可能差很多)`;
  }

  const formatTarget = (target) => NUTRIENTS.map(([key, label, unit]) => `${label} ${fixed(target[key])}${unit}`).join(" / ");

  function goalProgress(me) {
    const gap = me.targetWeight - me.weight;
    if (me.direction === GAIN) {
      if (gap <= 0) return "已達到目標體重，可以到「目標」分頁改成維持或設定下一階段";
      if (me.deficit >= 0) return `需增加 ${fixed(gap, 1)}kg，教練目標不高於不含運動的總消耗，無法估算時間`;
      const [slow, fast] = GAIN_RATE.map((rate) => gap / (me.weight * rate / 100));
      return `需增加 ${fixed(gap, 1)}kg，以每週增加體重的 ${general(GAIN_RATE[0])}-${general(GAIN_RATE[1])}% 計算，` +
        `約 ${fixed(fast)}-${fixed(slow)} 週 (粗估；肌肉增加通常更慢)`;
    }
    if (me.direction === MAINTAIN) return `和目標體重相差 ${signed(gap, 1)}kg；維持方向不估算時間，看 7 日平均體重即可`;
    if (me.fatToLose < 0.1) return "脂肪量已達到目標，可以到「目標」分頁改成維持或增肌";
    if (me.daysNeeded === null) return `需減脂 ${fixed(me.fatToLose, 1)}kg，教練目標不低於不含運動的總消耗，無法估算天數`;
    return `需減脂 ${fixed(me.fatToLose, 1)}kg，${me.coach ? "照教練目標、不計運動" : "至少"}約 ${fixed(me.daysNeeded)} 天 (粗估，實際通常更久)`;
  }

  // ---------- 說明文字 (對應 show_header、show_summary、show_cheat_plan) ----------
  function headerText(profile, weights, today) {
    const me = new BodySystem(profile, weightOn(weights, today));
    const lines = [
      `=== 身體記錄系統 (${general(profile.age)}歲${profile.sex}性 ${general(profile.height_cm)}cm ` +
      `${general(me.weight)}kg 體脂${general(profile.body_fat)}% BMI ${fixed(me.bmi, 1)}) ===`,
      `BMR ${fixed(me.bmr)} / 不含運動總消耗 ${fixed(me.tdee)} kcal`,
    ];
    if (me.coach) lines.push(`教練目標：${formatTarget(me.coach)}`);
    if (me.goal) {
      lines.push(`目標方向：${DIRECTIONS[me.direction]}，${describeGoal(profile)}`, goalProgress(me));
    } else if (me.fatToLose) {
      let days = `至少約 ${fixed(me.daysNeeded)} 天 (實際通常更久)`;
      if (me.daysNeeded === null) days = "教練目標不低於不含運動的總消耗，無法估算天數";
      else if (me.coach) days = `照教練目標、不計運動約 ${fixed(me.daysNeeded)} 天 (粗估)`;
      lines.push(`目標體脂 ${general(profile.target_body_fat)}%：約 ${fixed(me.targetWeight, 1)}kg，` +
        `需減脂 ${fixed(me.fatToLose, 1)}kg，${days}`);
    }
    return lines.join("\n");
  }

  function cheatRangeLines(me, burn, label = "作弊日建議範圍") {
    const range = me.cheatRange(burn), lines = [];
    const [low, high] = range.kcal, [carbsLow, carbsHigh] = range.carbs;
    let kcalText = `${fixed(low)}-${fixed(high)}`, carbsText = `${fixed(carbsLow)}-${fixed(carbsHigh)}`;
    if (me.goal && me.direction !== LOSE && high - low < 1) {
      lines.push(`${DIRECTIONS[me.direction]}時平常就吃到總消耗左右或以上，不需要再加量，照平常的目標即可`);
      kcalText = `約 ${fixed(low)}`;
      carbsText = `約 ${fixed(carbsLow)}`;
    }
    lines.push(`${label}：熱量 ${kcalText} kcal，蛋白質 ${fixed(range.protein)}g 以上，` +
      `脂肪約 ${fixed(range.fat)}g，碳水 ${carbsText}g (知識庫：作弊日怎麼吃)`);
    return lines;
  }

  function cheatPlanText(profile, records, weights, day, cheatDays, today) {
    const total = summarize(records.filter((r) => r.date === today));
    const me = new BodySystem(profile, weightOn(weights, today));
    return [
      `===== 預定作弊日：${dayLabel(day, today)} =====`,
      ...cheatRangeLines(new BodySystem(profile, weightOn(weights, day)), 0, "預估建議範圍"),
      "這是用目前的體重、當天不運動來預估；到了當天，會依實際的體重和運動記錄更新",
      "在那之前照平常的目標吃就好，不用預先少吃或多運動",
      `今天的建議：${me.advise(total, cheatDays.includes(today))}`,
    ].join("\n");
  }

  function summaryText(profile, records, weights, day, cheatDays, today) {
    const me = new BodySystem(profile, weightOn(weights, day));
    const total = summarize(records.filter((r) => r.date === day));
    const target = me.dailyTarget(total.burn);
    const finished = day < today, lifted = liftDays(records, day), cheat = cheatDays.includes(day);
    const [balance, result, warnings] = me.judge(total, lifted, finished, cheat);
    const lines = [`===== ${day} 累計${cheat ? " (作弊日)" : ""} =====`];
    if (cheat) {
      lines.push("作弊日：照常記錄，不判定吃太多。其他天照原本的目標，不用刻意少吃或多運動來補償", ...cheatRangeLines(me, total.burn));
      const high = me.cheatRange(total.burn).kcal[1];
      if (finished && total.kcal > high + BALANCE_MARGIN) {
        lines.push(`比建議範圍多 ${fixed(total.kcal - high)} kcal，供參考；接下來照平常的目標吃就好`);
      }
    }
    const coming = cheatDays.filter((d) => daysUntil(d, today) > 0 && daysUntil(d, today) <= CHEAT_NOTICE_DAYS).sort();
    if (coming.length && day === today) {
      lines.push(`預定：${dayLabel(coming[0], today)} 是作弊日。${cheat ? "" : "今天照平常的目標吃，"}不用預先少吃或多運動`);
    }
    if (me.goal) lines.push(`目標方向：${DIRECTIONS[me.direction]}`);
    lines.push(`運動：${total.exercise || "無"}`,
      `運動消耗 ${fixed(total.burn)} kcal，總消耗 ${fixed(me.tdee + total.burn)} kcal`);
    if (me.coach) lines.push("目標來源：教練目標 (運動日不自動增加)");
    for (const [key, label, unit] of NUTRIENTS) {
      const left = target[key] - total[key];
      let status = left >= 0 ? `還可吃 ${fixed(left)}${unit}` : `已超過 ${fixed(-left)}${unit}`;
      if (me.direction === GAIN && left > 0) status = `還差 ${fixed(left)}${unit}`;
      if ((cheat || me.direction === GAIN) && left < 0) status = `比目標多 ${fixed(-left)}${unit}`;
      if (key === "protein" || key === "fat") status = left > 0 ? `還差 ${fixed(left)}${unit}` : "已達標";
      lines.push(`${label}：已攝取 ${fixed(total[key])} / 目標 ${fixed(target[key])}${unit} → ${status}`);
    }
    lines.push(`7 天內重訓 ${lifted} 天 (建議至少 ${MIN_LIFT_DAYS} 天)`);
    if (finished) lines.push(`能量平衡：${signed(balance, 0)} kcal (估算值，誤差約 ±10% 以上)`);
    lines.push(`判定：${result}`, ...[...warnings, ...me.coachNotes(total.burn)].map((w) => `提醒：${w}`),
      weightTrend(weights, day, me.direction));
    return lines.join("\n");
  }

  // ---------- 檢查輸入 ----------
  function number(input, key, label, low, high, fallback) {
    let value = input[key];
    if (value === undefined || value === null || value === "") {
      if (fallback === undefined) throw new Invalid(`請填${label}`);
      return fallback;
    }
    if (typeof value === "string" && /^\s*[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?\s*$/i.test(value)) value = Number(value);
    if (typeof value !== "number") throw new Invalid(`${label}要填數字`);
    if (!Number.isFinite(value) || value < low || value > high) {
      throw new Invalid(`${label}請輸入 ${general(low)} 到 ${general(high)} 之間的數字`);
    }
    return value;
  }

  function choice(input, key, label, options) {
    const value = input[key];
    if (typeof value !== "string" || !(Array.isArray(options) ? options.includes(value) : has(options, value))) {
      throw new Invalid(`請選擇${label}`);
    }
    return value;
  }

  function readDate(value, now, ahead = 0, planned = []) {
    if (!value) return now.today;
    if (!isDate(value)) throw new Invalid("日期格式為 年-月-日");
    if (daysUntil(value, now.today) > ahead && !planned.includes(value)) {
      throw new Invalid(ahead ? `最多只能提前安排 ${ahead} 天，請檢查年份` : "不能選未來的日期");
    }
    return value;
  }

  const emptyData = () => ({ profile: null, records: [], weights: {}, cheat_days: [] });
  const currentProfile = (data) => ({ ...DEFAULT_PROFILE, ...(data.profile || {}) });
  function requireProfile(data) {
    if (!data.profile) throw new Invalid("請先到「個人資料」分頁填好並儲存");
    return currentProfile(data);
  }
  const entryTime = (day, now) => (day === now.today ? now.time : "補記");

  // ---------- 畫面要顯示的內容 ----------
  function getState(data, date, now) {
    const profile = currentProfile(data), weights = data.weights, cheatDays = [...data.cheat_days].sort();
    const records = data.records.map(fillRecord);
    const day = readDate(date, now, CHEAT_AHEAD_DAYS, cheatDays);
    const names = (table) => Object.fromEntries(Object.entries(table).map(([key, [name]]) => [key, name]));
    return {
      today: now.today,
      last_day: [addDays(now.today, CHEAT_AHEAD_DAYS), ...cheatDays].sort().pop(),
      has_profile: Boolean(data.profile),
      profile,
      header: headerText(profile, weights, now.today),
      day: daySummary(profile, records, weights, day, cheatDays, now.today),
      cheat_days: cheatDays,
      options: {
        cardio: names(CARDIO), lifting: names(LIFTING), shapes: names(SHAPES), muscle_kinds: MUSCLE_KINDS,
        schemes: Object.fromEntries(Object.entries(SCHEMES).map(([key, [sets, reps]]) => [key, `${reps}下x${sets}組`])),
      },
    };
  }

  function daySummary(profile, records, weights, day, cheatDays, today) {
    const me = new BodySystem(profile, weightOn(weights, day));
    const entries = records.filter((r) => r.date === day);
    const result = {
      date: day, entries, weight: has(weights, day) ? weights[day] : null,
      cheat: cheatDays.includes(day), future: daysUntil(day, today) > 0,
    };
    if (result.future) {
      result.text = result.cheat ? cheatPlanText(profile, records, weights, day, cheatDays, today) : "這一天還沒到。";
      return result;
    }
    const total = summarize(entries), lifted = liftDays(records, day);
    const [, verdict, warnings] = me.judge(total, lifted, day < today, result.cheat);
    return {
      ...result, total, target: me.dailyTarget(total.burn), verdict,
      warnings: [...warnings, ...me.coachNotes(total.burn)], lift_days: lifted, expenditure: me.tdee + total.burn,
      text: summaryText(profile, records, weights, day, cheatDays, today),
    };
  }

  // ---------- 動作 (對應 web_app.py 的 post_*) ----------
  // 每個動作回傳 { data: 新的資料, message, notes... }，不直接改傳入的 data；沒有 data 代表不用存檔
  function food(data, input, now) {
    const profile = requireProfile(data), day = readDate(input.date, now);
    const [amount, protein, fat, carbs] = NUTRIENTS.map(([key, label]) => number(input, key, label, 0, 100000, 0));
    const kcal = amount || protein * 4 + carbs * 4 + fat * 9;
    if (!kcal) throw new Invalid("沒有輸入任何數值，未記錄");
    const record = { date: day, time: entryTime(day, now), kcal, protein, fat, carbs, burn: 0, exercise: "", did_lifting: false };
    const perMeal = new BodySystem(profile, weightOn(data.weights, day)).weight * 0.3;
    let message = `已記錄到 ${day}`;
    if (kcal >= 300 && protein < perMeal) {
      message += `。小提醒：正餐的蛋白質抓 ${fixed(perMeal)}g 以上，分散到三四餐較有利肌肉合成`;
    }
    return { data: { ...data, records: [...data.records, record] }, message };
  }

  function exercise(data, input, now) {
    const profile = requireProfile(data), day = readDate(input.date, now);
    const me = new BodySystem(profile, weightOn(data.weights, day));
    const details = [];
    let burn = 0, lifted = false;
    const cardioMinutes = number(input, "minutes", "有氧分鐘數", 0, 600, 0);
    if (cardioMinutes > 0) {
      const [name, met] = CARDIO[choice(input, "cardio", "有氧類型", CARDIO)];
      const kcal = me.burn(met, cardioMinutes);
      burn += kcal;
      details.push(`${name}${general(cardioMinutes)}分(${fixed(kcal)}kcal)`);
    }
    const lifting = input.lifting || {};   // {部位編號: 組數編號}
    if (!isObject(lifting) || Object.keys(lifting).some((part) => !has(LIFTING, part))) throw new Invalid("請選擇重訓部位");
    for (const part of Object.keys(lifting).sort()) {
      const [name, met] = LIFTING[part];
      const [sets, reps] = SCHEMES[choice(lifting, part, `${name}的組數`, SCHEMES)];
      const kcal = me.burn(met, MOVEMENTS_PER_PART * sets * (reps * SEC_PER_REP + REST_SEC) / 60);
      burn += kcal;
      lifted = true;
      details.push(`${name}${reps}下x${sets}組(${fixed(kcal)}kcal)`);
    }
    if (!details.length) throw new Invalid("沒有輸入任何運動，未記錄");
    const record = {
      date: day, time: entryTime(day, now), kcal: 0, protein: 0, fat: 0, carbs: 0,
      burn, exercise: details.join("、"), did_lifting: lifted,
    };
    return { data: { ...data, records: [...data.records, record] }, message: `已記錄到 ${day}，約多消耗 ${fixed(burn)} kcal` };
  }

  function weight(data, input, now) {
    requireProfile(data);
    const day = readDate(input.date, now), value = number(input, "weight", "體重", 30, 250);
    return { data: { ...data, weights: { ...data.weights, [day]: value } }, message: `已記錄到 ${day} (同一天重複輸入會覆蓋)` };
  }

  /** 刪掉某一天的第 index 筆；entry 是畫面上看到的內容，對不上就不刪 */
  function remove(data, input, now) {
    const day = readDate(input.date, now);
    const todays = data.records.filter((r) => r.date === day);
    const { index } = input;
    if (!Number.isInteger(index) || index < 0 || index >= todays.length ||
        JSON.stringify(fillRecord(todays[index])) !== JSON.stringify(input.entry)) {
      throw new Invalid("記錄已經變動，請重新整理後再刪一次");
    }
    return { data: { ...data, records: data.records.filter((r) => r !== todays[index]) }, message: "已刪除" };
  }

  function cheat(data, input, now) {
    requireProfile(data);
    const day = readDate(input.date, now, CHEAT_AHEAD_DAYS, data.cheat_days);
    const marked = input.marked === true;
    if (marked === data.cheat_days.includes(day)) return { message: "未變更" };
    const changed = (marked ? [...data.cheat_days, day] : data.cheat_days.filter((d) => d !== day)).sort();
    const result = { data: { ...data, cheat_days: changed } };
    if (!marked) return { ...result, message: "已取消作弊日" };
    const near = changed.filter((d) => d !== day && Math.abs(daysUntil(d, day)) < CHEAT_GAP_DAYS);
    const hint = near.length ? `。參考：${near.join("、")} 也是作弊日，一般建議相隔 ${CHEAT_GAP_DAYS} 天以上` : "";
    return {
      ...result,
      message: `已標記為作弊日${hint}。若曾有飲食失調，或常常吃到停不下來，先不要安排作弊日，請找醫師或營養師討論`,
    };
  }

  function saveProfile(data, input) {
    const old = currentProfile(data), p = { ...old };
    p.sex = choice(input, "sex", "性別", ["男", "女"]);
    p.age = number(input, "age", "年齡", 10, 100);
    p.height_cm = number(input, "height_cm", "身高", 120, 230);
    p.weight_kg = number(input, "weight_kg", "體重", 30, 250);
    p.body_fat = number(input, "body_fat", "目前體脂率", 5, 60);
    p.activity = number(input, "activity", "日常活動量", 1, 3);
    if (![...ACTIVITIES, old.activity].includes(p.activity)) throw new Invalid("請選擇日常活動量");
    let notes = [];
    if (old.goal) {
      notes = goalNotes(p, p.goal, p.weight_kg);
    } else {
      p.target_body_fat = number(input, "target_body_fat", "目標體脂率", 5, 60);
      p.deficit = number(input, "deficit", "每日熱量赤字", 50, 750);
      if (p.age < 18) notes.push("未滿 18 歲仍在發育，不建議自行減脂，請先詢問醫師或營養師");
      if (p.weight_kg / (p.height_cm / 100) ** 2 < 18.5) notes.push("BMI 低於 18.5 (過輕)，不建議再減重");
      if (p.target_body_fat < (p.sex === "女" ? 18 : 8)) notes.push("目標體脂偏低，可能影響健康，建議調高");
      if (p.target_body_fat >= p.body_fat) {
        notes.push("目標體脂沒有低於目前體脂，目前的熱量目標是為減脂設計的；要維持或增肌請到「目標」分頁");
      }
    }
    return { data: { ...data, profile: p }, message: "已儲存個人資料", notes };
  }

  /** 沒填的數字用推算值，回傳 [新的個人資料, 預覽] */
  function buildGoal(data, input, now) {
    const old = requireProfile(data);
    const current = weightOn(data.weights, now.today) || old.weight_kg;
    const me = new BodySystem({ ...old, goal: null, coach_target: null }, current);
    const direction = choice(input, "direction", "目標方向", DIRECTIONS);
    const metric = choice(input, "metric", "要填哪一個目標", ["weight", "body_fat", "lean"]);
    let kind = null, muscleNow = null, value;
    if (metric === "lean") {
      kind = choice(input, "kind", "肌肉量的種類", MUSCLE_KINDS);
      if (kind !== "3") muscleNow = number(input, "muscle_now", `目前的${MUSCLE_KINDS[kind]}`, 5, round(me.leanMass, 1));
      value = number(input, "value", `目標${MUSCLE_KINDS[kind]}`, 5, 150);
    } else if (metric === "weight") {
      value = number(input, "value", "目標體重", 30, 250);
    } else {
      value = number(input, "value", "目標體脂率", 5, 60);
    }
    const shape = metric !== "body_fat" || direction === GAIN ? choice(input, "shape", "體態類型", SHAPES) : null;
    const ratio = muscleNow ? muscleNow / me.leanMass : 1;
    const estimated = estimateGoal(old, current, direction, metric, metric === "lean" ? value / ratio : value, shape);
    const target = number(input, "weight_kg", "目標體重", 30, 250, estimated[0]);
    const bodyFat = number(input, "body_fat", "目標體脂率", 5, 60, estimated[1]);

    const goal = { direction, shape, weight_kg: target, body_fat: bodyFat };
    if (muscleNow) Object.assign(goal, { muscle_kind: MUSCLE_KINDS[kind], muscle_ratio: ratio });
    const profile = { ...old, goal, target_body_fat: bodyFat };
    let pace = null;
    if (direction === LOSE) {
      pace = profile.deficit = number(input, "pace", "每日熱量赤字", 50, 750, old.deficit);
    } else if (direction === GAIN) {
      const saved = (old.goal || {}).surplus || Math.max(roundTens(me.tdee * SURPLUS_SHARE), 50);
      pace = goal.surplus = number(input, "pace", "每日熱量盈餘", 50, 1000, saved);
    }
    const byFormula = new BodySystem({ ...profile, coach_target: null }, current);
    return [profile, {
      reason: estimated[2], weight_kg: round(target, 1), body_fat: round(bodyFat, 1), pace,
      description: `${DIRECTIONS[direction]}目標：${describeGoal(profile)}`,
      daily: `每日目標 (不運動時)：${formatTarget(byFormula.dailyTarget(0))}` +
        (old.coach_target ? "，供參考，仍以教練數字為準" : ""),
      notes: goalNotes(profile, goal, current),
    }];
  }
  const goalPreview = (data, input, now) => ({ preview: buildGoal(data, input, now)[1] });
  function goal(data, input, now) {
    const [profile, preview] = buildGoal(data, input, now);
    return { data: { ...data, profile }, message: "已儲存目標設定", notes: preview.notes };
  }

  function coach(data, input, now) {
    const { coach_target: _, ...formula } = requireProfile(data);
    if (input.clear === true) return { data: { ...data, profile: formula }, message: "已清除，改回公式計算" };
    const target = Object.fromEntries(NUTRIENTS.map(([key, label]) =>
      [key, number(input, key, `每日${label}`, key === "kcal" ? 500 : 0, key === "kcal" ? 10000 : 1500)]));
    const profile = { ...formula, coach_target: target }, current = weightOn(data.weights, now.today);
    const byFormula = new BodySystem(formula, current), notes = [];
    const fromMacros = target.protein * 4 + target.fat * 9 + target.carbs * 4;
    if (Math.abs(fromMacros - target.kcal) > target.kcal * 0.1) {
      notes.push(`三大營養素換算約 ${fixed(fromMacros)} kcal，和熱量目標差超過 10%，請檢查有沒有打錯`);
    }
    if (target.fat < byFormula.minFat) notes.push(`脂肪低於一般建議的 ${byFormula.minFat}g，請和教練確認`);
    notes.push(...new BodySystem(profile, current).coachNotes(0));
    return { data: { ...data, profile }, message: "已儲存教練目標", notes };
  }

  function clear(data, input) {
    if (input.confirm !== true) throw new Invalid("未確認，沒有清空");
    if (!data.records.length && !Object.keys(data.weights).length && !data.cheat_days.length) {
      return { message: "沒有可清空的記錄" };
    }
    return { data: { ...emptyData(), profile: data.profile }, message: "記錄已清空，個人資料保留" };
  }

  const ACTIONS = {
    food, exercise, weight, delete: remove, cheat, profile: saveProfile, "goal/preview": goalPreview, goal, coach, clear,
  };

  /** docs/knowledge.md 的每個 ## 是一個主題 */
  function parseTopics(text) {
    return text.replace(/^\uFEFF/, "").replace(/\r\n/g, "\n").split("\n## ").slice(1).map((block) => {
      const end = `${block}\n`.indexOf("\n");
      return [block.slice(0, end).trim(), block.slice(end).trim()];
    });
  }

  return {
    Invalid, ACTIONS, DEFAULT_PROFILE, SHAPES, DIRECTIONS, MUSCLE_KINDS, emptyData, getState, localNow, addDays, daysUntil,
    isDate, isObject, has, parseTopics, fixed, general, round, roundTens,
  };
})();
if (typeof module !== "undefined") module.exports = Core;
