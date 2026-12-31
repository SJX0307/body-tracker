/* 給 Python 測試呼叫：從標準輸入讀指令，用手機版的程式執行，把結果印成 JSON */
"use strict";
const path = require("path");
const folder = path.join(__dirname, "..", "mobile");
global.Core = require(path.join(folder, "core.js"));
const Backup = require(path.join(folder, "transfer.js"));
const Store = require(path.join(folder, "store.js"));

class MemoryStorage {
  constructor(limit = Infinity) { this.items = new Map(); this.limit = limit; }
  getItem(key) { return this.items.has(key) ? this.items.get(key) : null; }
  setItem(key, text) {
    if (text.length > this.limit) throw new Error("QuotaExceededError");
    this.items.set(key, String(text));
  }
  removeItem(key) { this.items.delete(key); }
}

const JOBS = {
  /* 每個情境：從 data 開始，依序執行動作，回傳每一步的結果和最後的資料 */
  scenarios: (list) => list.map(({ data, steps, now }) => {
    const store = new Store(new MemoryStorage());
    store.write(data, now.today);
    const results = steps.map(([name, input]) => {
      try {
        if (name === "state") return Core.getState(store.read(), input.date, now);
        if (name === "delete") {
          const { day } = Core.getState(store.read(), input.date, now);
          input = { ...input, entry: day.entries[input.index] };
        }
        return store.act(name, input, now);
      } catch (err) {
        if (!(err instanceof Core.Invalid)) throw err;
        return { error: err.message };
      }
    });
    return { results, data: store.read() };
  }),
  format: (values) => values.map((x) =>
    [Core.fixed(x, 0), Core.fixed(x, 1), Core.general(x), Core.round(x, 0), Core.round(x, 1), Core.roundTens(x)]),
  topics: (text) => Core.parseTopics(text),
  zip: (data) => Buffer.from(Backup.exportZip(data).bytes).toString("base64"),
  /* files: [[檔名, base64]] */
  read: async (list) => Promise.all(list.map(async (files) => {
    try {
      return { found: await Backup.readFiles(files.map(([name, body]) => [name, new Uint8Array(Buffer.from(body, "base64"))])) };
    } catch (err) {
      if (!(err instanceof Core.Invalid)) throw err;
      return { error: err.message };
    }
  })),
  /* 存檔空間、清空與還原、備份提醒 */
  store: ({ data, now, later }) => {
    const storage = new MemoryStorage(), store = new Store(storage), out = {};
    const fails = (work) => { try { work(); return null; } catch (err) { return err instanceof Core.Invalid ? err.message : String(err); } };
    out.fresh = store.daysUnsaved(later);
    store.write(data, now.today);
    out.unsaved = store.daysUnsaved(later);
    store.act("clear", { confirm: true }, now);
    out.cleared = store.read();
    store.undo(now.today);
    out.undone = store.read();
    store.undo(now.today);
    out.undoneTwice = store.read();
    store.undo(now.today);
    store.backedUp();
    out.backedUp = store.daysUnsaved(later);
    storage.limit = 10;
    out.full = fails(() => store.act("clear", { confirm: true }, now));
    out.afterFull = store.read();
    storage.limit = Infinity;
    storage.setItem(store.DATA, "{壞掉");
    out.damaged = fails(() => store.act("weight", { weight: 60 }, now));
    out.damagedText = storage.getItem(store.DATA);
    return out;
  },
  localNow: (list) => list.map((ms) => Core.localNow(new Date(ms))),
};

let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (text) => { input += text; });
process.stdin.on("end", async () => {
  const jobs = JSON.parse(input), out = {};
  for (const [name, value] of Object.entries(jobs)) out[name] = await JOBS[name](value);
  process.stdout.write(JSON.stringify(out));
});
