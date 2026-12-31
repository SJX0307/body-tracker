/* 備份與匯入，沒有畫面。
 *
 * 備份是一個 ZIP，裡面就是電腦版使用的 body_*.json，解壓縮後可以直接放進電腦版資料夾。
 * 匯入可以選這種 ZIP，或直接選電腦版的 body_*.json (可多選)。
 */
"use strict";
const Backup = (() => {
  const C = typeof Core !== "undefined" ? Core : require("./core.js");
  const { Invalid, isObject, isDate, has } = C;
  const FILES = {
    profile: ["body_profile.json", "個人資料與目標"],
    records: ["body_records.json", "飲食與運動"],
    weights: ["body_weights.json", "體重"],
    cheat_days: ["body_cheat_days.json", "作弊日"],
  };
  const MAX_SIZE = 20 * 1024 * 1024;

  // ---------- ZIP (不壓縮) ----------
  const CRC_TABLE = Array.from({ length: 256 }, (_, n) => {
    for (let i = 0; i < 8; i++) n = n & 1 ? (n >>> 1) ^ 0xEDB88320 : n >>> 1;
    return n >>> 0;
  });
  function crc32(bytes) {
    let crc = 0xFFFFFFFF;
    for (const byte of bytes) crc = CRC_TABLE[(crc ^ byte) & 255] ^ (crc >>> 8);
    return (crc ^ 0xFFFFFFFF) >>> 0;
  }

  /** files: [[檔名, 文字]]，回傳 Uint8Array */
  function writeZip(files, now = new Date()) {
    const encoder = new TextEncoder();
    const time = (now.getHours() << 11) | (now.getMinutes() << 5) | (now.getSeconds() >> 1);
    const day = ((now.getFullYear() - 1980) << 9) | ((now.getMonth() + 1) << 5) | now.getDate();
    const parts = [], directory = [];
    let offset = 0;
    const header = (size, fields) => {
      const view = new DataView(new ArrayBuffer(size));
      for (const [at, value, wide] of fields) wide ? view.setUint32(at, value, true) : view.setUint16(at, value, true);
      return new Uint8Array(view.buffer);
    };
    for (const [filename, text] of files) {
      const name = encoder.encode(filename), body = encoder.encode(text), crc = crc32(body);
      // 兩種標頭共用的欄位；0x800 代表檔名是 UTF-8
      const common = (at) => [[at, 20], [at + 2, 0x800], [at + 6, time], [at + 8, day], [at + 10, crc, true],
        [at + 14, body.length, true], [at + 18, body.length, true], [at + 22, name.length]];
      parts.push(header(30, [[0, 0x04034B50, true], ...common(4)]), name, body);
      directory.push(header(46, [[0, 0x02014B50, true], [4, 20], ...common(6), [42, offset, true]]), name);
      offset += 30 + name.length + body.length;
    }
    const size = directory.reduce((n, part) => n + part.length, 0);
    const end = header(22, [[0, 0x06054B50, true], [8, files.length], [10, files.length], [12, size, true], [16, offset, true]]);
    const all = [...parts, ...directory, end];
    const result = new Uint8Array(all.reduce((n, part) => n + part.length, 0));
    let at = 0;
    for (const part of all) {
      result.set(part, at);
      at += part.length;
    }
    return result;
  }

  async function inflate(bytes) {
    if (typeof DecompressionStream === "undefined") throw new Invalid("這支手機無法解壓縮這個 ZIP，請改選裡面的 body_*.json");
    const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
    const reader = stream.getReader(), chunks = [];
    let size = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > MAX_SIZE) throw new Invalid("檔案太大");
      chunks.push(value);
    }
    return new Uint8Array(await new Blob(chunks).arrayBuffer());
  }

  /** 回傳 [[檔名, Uint8Array]]，只取 body_*.json，略過電腦版清空時留下的 _backup_ 舊檔 */
  async function readZip(bytes) {
    const damaged = () => new Invalid("這個 ZIP 檔案不完整或已損毀，沒有匯入");
    try {
      const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
      let end = bytes.length - 22;
      while (end >= 0 && view.getUint32(end, true) !== 0x06054B50) end--;
      if (end < 0) throw damaged();
      let at = view.getUint32(end + 16, true);
      const files = [];
      for (let left = view.getUint16(end + 10, true); left > 0; left--) {
        if (view.getUint32(at, true) !== 0x02014B50) throw damaged();
        const method = view.getUint16(at + 10, true), crc = view.getUint32(at + 16, true);
        const size = view.getUint32(at + 20, true), nameLength = view.getUint16(at + 28, true);
        const start = view.getUint32(at + 42, true);
        const name = new TextDecoder().decode(bytes.subarray(at + 46, at + 46 + nameLength)).split(/[\\/]/).pop();
        at += 46 + nameLength + view.getUint16(at + 30, true) + view.getUint16(at + 32, true);
        if (!/^body_.*\.json$/i.test(name) || name.includes("_backup_")) continue;
        const from = start + 30 + view.getUint16(start + 26, true) + view.getUint16(start + 28, true);
        let body = bytes.subarray(from, from + size);
        if (method === 8) body = await inflate(body);
        else if (method !== 0) throw damaged();
        if (crc32(body) !== crc) throw damaged();
        files.push([name, body]);
      }
      return files;
    } catch (err) {
      throw err instanceof Invalid ? err : damaged();
    }
  }

  // ---------- 匯出 ----------
  /** 沒有個人資料時不放 body_profile.json；其他三個即使是空的也放，還原時才會一模一樣 */
  function exportFiles(data) {
    return Object.entries(FILES).filter(([key]) => data[key] !== null)
      .map(([key, [name]]) => [name, JSON.stringify(data[key], null, 2)]);
  }
  /** 檔名有 backup，.gitignore 會略過，不會誤傳到 GitHub */
  function exportZip(data, now = new Date()) {
    const { today, time } = C.localNow(now);
    const stamp = `${today.replace(/-/g, "")}_${time.replace(":", "")}`;
    return { name: `body_tracker_backup_${stamp}.zip`, bytes: writeZip(exportFiles(data), now) };
  }

  // ---------- 檢查匯入的內容 ----------
  function check(ok, message) {
    if (!ok) throw new Invalid(`${message}，沒有匯入，原本的資料沒有變動`);
  }
  const between = (value, low, high) => typeof value === "number" && Number.isFinite(value) && value >= low && value <= high;

  const CHECKS = {
    profile(value, name) {
      check(isObject(value), `${name} 的格式不對`);
      const p = { ...C.DEFAULT_PROFILE, ...value };
      check(p.sex === "男" || p.sex === "女", `${name} 的性別不對`);
      for (const [key, label, low, high] of [["age", "年齡", 1, 150], ["height_cm", "身高", 50, 300], ["weight_kg", "體重", 1, 1000],
        ["body_fat", "體脂率", 0, 95], ["target_body_fat", "目標體脂率", 0, 95], ["activity", "活動量", 0.5, 5], ["deficit", "熱量赤字", -10000, 10000]]) {
        check(between(p[key], low, high), `${name} 的${label}不對`);
      }
      if (p.goal) {
        const g = p.goal;
        check(isObject(g) && typeof g.direction === "string" && has(C.DIRECTIONS, g.direction) &&
          between(g.weight_kg, 1, 1000) && between(g.body_fat, 0, 95) &&
          (g.direction !== "gain" || between(g.surplus, 0, 10000)) &&
          (!g.muscle_ratio || (between(g.muscle_ratio, 0, 10) && typeof g.muscle_kind === "string")), `${name} 的目標設定不對`);
      }
      if (p.coach_target) {
        check(isObject(p.coach_target) && ["kcal", "protein", "fat", "carbs"].every((key) => between(p.coach_target[key], 0, 100000)),
          `${name} 的教練目標不對`);
      }
    },
    records(value, name) {
      check(Array.isArray(value), `${name} 的格式不對`);
      value.forEach((r, i) => {
        const where = `${name} 第 ${i + 1} 筆`;
        check(isObject(r), `${where}的格式不對`);
        check(Boolean(r.date), `${where}缺少日期`);
        check(isDate(r.date), `${where}的日期不對`);
        for (const key of ["kcal", "protein", "fat", "carbs", "burn"]) {
          check(r[key] === undefined || r[key] === null || between(r[key], 0, 1e7), `${where}的 ${key} 不是正確的數字`);
        }
        for (const key of ["time", "exercise"]) {
          check(r[key] === undefined || r[key] === null || typeof r[key] === "string", `${where}的 ${key} 不是文字`);
        }
        check([undefined, null, true, false].includes(r.did_lifting), `${where}的 did_lifting 不對`);
      });
    },
    weights(value, name) {
      check(isObject(value), `${name} 的格式不對`);
      for (const [day, kg] of Object.entries(value)) {
        check(isDate(day) && between(kg, 1, 1000), `${name} 裡「${day}」這一筆不對`);
      }
    },
    cheat_days(value, name) {
      check(Array.isArray(value) && value.every(isDate), `${name} 裡有不對的日期`);
    },
  };

  /** 先看檔名，檔名被改過就看內容；空的內容分不出來 */
  function kindOf(name, value) {
    const byName = Object.keys(FILES).find((key) => name.toLowerCase().includes(FILES[key][0].replace(".json", "")));
    if (byName) return byName;
    if (Array.isArray(value) && value.length) {
      if (value.every((item) => typeof item === "string")) return "cheat_days";
      if (value.every((item) => isObject(item) && "date" in item)) return "records";
    } else if (isObject(value)) {
      if ("height_cm" in value) return "profile";
      if (Object.keys(value).length && Object.keys(value).every(isDate)) return "weights";
    }
    return null;
  }

  /** files: [[檔名, Uint8Array]]。全部檢查通過才回傳 { profile?, records?, weights?, cheat_days? } */
  async function readFiles(files) {
    check(files.length > 0, "沒有選到檔案");
    check(files.reduce((n, [, bytes]) => n + bytes.length, 0) <= MAX_SIZE, "檔案太大");
    const unpacked = [];
    for (const [name, bytes] of files) {
      if (bytes[0] === 0x50 && bytes[1] === 0x4B) {
        const inside = await readZip(bytes);
        check(inside.length > 0, `${name} 裡面沒有 body_*.json`);
        unpacked.push(...inside);
      } else {
        unpacked.push([name, bytes]);
      }
    }
    const found = {};
    for (const [name, bytes] of unpacked) {
      let value;
      try {
        value = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));   // 會自動略過記事本加上的 BOM
      } catch (err) {
        check(false, `${name} 不是正確的 JSON 檔案`);
      }
      const kind = kindOf(name, value);
      check(kind !== null, `認不出 ${name} 是哪一種記錄`);
      check(!has(found, kind), `選到兩個以上的「${FILES[kind][1]}」檔案，每種請只選一個`);
      CHECKS[kind](value, name);
      found[kind] = kind === "cheat_days" ? [...new Set(value)].sort() : value;
    }
    return found;
  }

  /** 確認訊息用：每種資料有多少 */
  function describe(kind, value) {
    if (kind === "profile") return value ? "有" : "沒有";
    if (kind === "weights") value = Object.keys(value);
    if (!value.length) return "沒有";
    const days = value.map((item) => (kind === "records" ? item.date : item)).sort();
    const range = days[0] === days[days.length - 1] ? days[0] : `${days[0]} 到 ${days[days.length - 1]}`;
    return `${value.length} ${kind === "records" ? "筆" : "天"} (${range})`;
  }
  /** 匯入前的比較：[{ label, before, after, replaces }]，檔案裡沒有的種類不會變動 */
  function compare(data, found) {
    return Object.keys(FILES).filter((kind) => has(found, kind)).map((kind) => {
      const before = describe(kind, data[kind]);
      return {
        label: FILES[kind][1], before, after: describe(kind, found[kind]),
        replaces: before !== "沒有" && JSON.stringify(data[kind]) !== JSON.stringify(found[kind]),
      };
    });
  }

  return { FILES, writeZip, readZip, exportFiles, exportZip, readFiles, compare };
})();
if (typeof module !== "undefined") module.exports = Backup;
