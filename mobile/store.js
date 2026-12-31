/* 把資料存在這支手機的瀏覽器裡 (localStorage)，不會傳到任何地方。
 *
 * 四種資料放在同一個欄位，一次寫入，不會只存到一半。
 */
"use strict";
class Store {
  constructor(storage) {
    this.storage = storage;
    this.DATA = "body-tracker/data";
    this.UNDO = "body-tracker/undo";       // 清空或匯入前的資料，可以還原一次
    this.UNSAVED = "body-tracker/unsaved"; // 上次備份後，第一次變動的日期
  }

  parse(raw) {
    if (raw === null) return Core.emptyData();
    try {
      const data = JSON.parse(raw);
      if (Core.isObject(data)) return { ...Core.emptyData(), ...data };
    } catch (err) { /* 下面一起處理 */ }
    throw new Core.Invalid("手機裡的資料讀不出來，目前沒有更動它。請到「備份」分頁匯入最近的備份");
  }

  read() {
    return this.parse(this.storage.getItem(this.DATA));
  }

  /** 寫入後再讀一次確認，存不進去就明白說，避免以為已經記好 */
  put(key, text) {
    try {
      this.storage.setItem(key, text);
      if (this.storage.getItem(key) === text) return;
    } catch (err) { /* 空間不足或瀏覽器不允許 */ }
    throw new Core.Invalid("沒有存成功：瀏覽器不讓網頁存資料，可能是空間不足或使用無痕模式。這次的內容沒有記下來");
  }

  write(data, today) {
    this.put(this.DATA, JSON.stringify(data));
    if (!this.storage.getItem(this.UNSAVED)) this.put(this.UNSAVED, today);
  }

  /** 清空或匯入：先留一份原本的內容，留不下來就不繼續 */
  replace(data, today) {
    this.put(this.UNDO, this.storage.getItem(this.DATA) ?? JSON.stringify(Core.emptyData()));
    this.write(data, today);
  }

  canUndo() {
    return this.storage.getItem(this.UNDO) !== null;
  }

  undo(today) {
    if (!this.canUndo()) throw new Core.Invalid("沒有可以還原的資料");
    this.replace(this.parse(this.storage.getItem(this.UNDO)), today);
  }

  act(name, input, now) {
    const { data, ...result } = Core.ACTIONS[name](this.read(), input, now);
    if (data) this[name === "clear" ? "replace" : "write"](data, now.today);
    return result;
  }

  /** 最早的未備份變動已經幾天；都備份過了是 null */
  daysUnsaved(today) {
    const since = this.storage.getItem(this.UNSAVED);
    return Core.isDate(since) ? Math.max(Core.daysUntil(today, since), 0) : null;
  }

  backedUp() {
    this.storage.removeItem(this.UNSAVED);
  }
}
if (typeof module !== "undefined") module.exports = Store;
