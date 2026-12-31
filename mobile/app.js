/* 手機網頁版的畫面。計算在 core.js，存檔在 store.js，備份與匯入在 transfer.js */
"use strict";
const $ = (id) => document.getElementById(id);
const TABS = { today: "記錄", profile: "個人資料", goal: "目標", coach: "教練", knowledge: "知識", data: "備份" };
const REMIND_DAYS = 7;
let store = null;
let state = null;
let selected = "";      // 空字串代表今天，過了半夜會自動換成新的一天
let importing = null;   // 檢查過、等使用者確認的匯入內容

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function say(text, isError) {
  const box = $("message");
  box.textContent = text;
  box.className = "card" + (isError ? " error" : "");
  box.hidden = false;
  box.scrollIntoView({ block: "nearest" });
}

/* 執行一個動作，把錯誤顯示出來；成功回傳 true */
function attempt(work) {
  try {
    work();
    return true;
  } catch (err) {
    if (!(err instanceof Core.Invalid)) console.error(err);
    say(err instanceof Core.Invalid ? err.message : `程式發生錯誤：${err.message}`, true);
    return false;
  }
}

/* 存檔後顯示訊息並更新畫面；失敗時保留欄位內容 */
function send(name, input, form) {
  return attempt(() => {
    const result = store.act(name, input, Core.localNow());
    if (document.activeElement) document.activeElement.blur();   // 收起鍵盤，才看得到結果
    if (form) form.reset();
    load();
    say([result.message, ...(result.notes || []).map((n) => "！" + n)].join("\n"));
  });
}

const fields = (form) => Object.fromEntries(new FormData(form).entries());

/* 記到畫面上的日期；沒有特別選日期就用按下去當時的今天 */
function record(name, form, extra) {
  if (!restoreDate()) send(name, { ...fields(form), ...extra, date: selected }, form);
}

function fill(select, options) {
  const value = select.value;
  select.replaceChildren(...Object.entries(options).map(([key, name]) => new Option(name, key)));
  if (value in options) select.value = value;
}

function show(tab) {
  document.querySelectorAll("section[data-tab]").forEach((s) => { s.hidden = s.dataset.tab !== tab; });
  document.querySelectorAll("#tabs button").forEach((b) => {
    if (b.dataset.tab === tab) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  $("message").hidden = true;
  window.scrollTo(0, 0);
}

function showForm(name) {
  document.querySelectorAll("#kinds button").forEach((b) => {
    b.setAttribute("aria-pressed", b.dataset.form === name);
    $(b.dataset.form).hidden = b.dataset.form !== name;
  });
}

function meter(label, got, goal, unit, isFloor) {
  const left = Math.round(goal - got);
  let status = left >= 0 ? `還可吃 ${left}${unit}` : `比目標多 ${-left}${unit}`;
  if (isFloor) status = left > 0 ? `還差 ${left}${unit}` : "已達標";
  const box = el("div", undefined, "meter"), top = el("div"), bar = el("div", undefined, "bar"), inner = el("i");
  top.append(el("span", `${label} ${Math.round(got)} / ${Math.round(goal)}${unit}`), el("span", status, "muted"));
  inner.style.width = `${goal > 0 ? Math.min(100, (got / goal) * 100) : 0}%`;
  bar.append(inner);
  box.append(top, bar);
  return box;
}

function renderDay() {
  const day = state.day;
  // 沒有改變就不要重設，否則會打斷正在選的日期
  if ($("date").max !== state.last_day) $("date").max = state.last_day;
  if ($("date").value !== day.date) $("date").value = day.date;
  $("cheat").checked = day.cheat;
  $("logForms").hidden = day.future || !state.has_profile;
  const meters = [];
  if (!day.future) {
    for (const [key, label, unit] of [["kcal", "熱量", "kcal"], ["protein", "蛋白質", "g"], ["fat", "脂肪", "g"], ["carbs", "碳水", "g"]]) {
      meters.push(meter(label, day.total[key], day.target[key], unit, key === "protein" || key === "fat"));
    }
    meters.push(el("p", `運動消耗 ${Math.round(day.total.burn)} kcal，總消耗 ${Math.round(day.expenditure)} kcal；7 天內重訓 ${day.lift_days} 天` +
      (day.weight ? `；當天體重 ${day.weight} kg` : ""), "muted"));
  }
  $("meters").replaceChildren(...meters);
  $("verdict").textContent = day.future ? "" : "判定：" + day.verdict;
  $("warnings").replaceChildren(...(day.warnings || []).map((w) => el("li", w)));
  $("detail").textContent = day.text.replace(/^=+ (.*) =+$/m, "$1");
  $("detailsBox").open = day.future || day.cheat;

  const items = day.entries.map((r, index) => {
    const what = r.exercise || `熱量 ${Math.round(r.kcal)} / 蛋白質 ${Core.general(r.protein)} / 脂肪 ${Core.general(r.fat)} / 碳水 ${Core.general(r.carbs)}`;
    const item = el("li"), button = el("button", "刪除", "danger");
    button.type = "button";
    button.onclick = () => {
      if (confirm(`確定刪除這筆？\n${r.time} ${what}`)) send("delete", { date: day.date, index, entry: r });
    };
    item.append(el("span", `${r.time}　${what}`), button);
    return item;
  });
  $("entries").replaceChildren(...(items.length ? items : [el("li", "沒有飲食或運動記錄")]));
}

function renderForms() {
  const p = state.profile, form = $("profile");
  const activities = { "1.2": "久坐", "1.35": "常走動或站立", "1.5": "體力勞動" };
  if (!(String(p.activity) in activities)) activities[String(p.activity)] = `維持 ${p.activity}`;
  fill($("activity"), activities);
  for (const name of ["sex", "age", "height_cm", "weight_kg", "body_fat", "activity", "target_body_fat", "deficit"]) {
    // 還沒填過就留空，避免把範例數字當成自己的
    form.elements[name].value = state.has_profile || form.elements[name].tagName === "SELECT" ? String(p[name]) : "";
  }
  if (!state.has_profile) {
    form.elements.target_body_fat.value = String(p.target_body_fat);
    form.elements.deficit.value = String(p.deficit);
  }
  document.querySelectorAll(".noGoal").forEach((node) => { node.hidden = Boolean(p.goal); });
  const coach = p.coach_target || {};
  for (const name of ["kcal", "protein", "fat", "carbs"]) $("coach").elements[name].value = coach[name] ?? "";
  $("clearCoach").hidden = !p.coach_target;

  fill($("cardio"), state.options.cardio);
  if (!$("lifting").children.length) {
    $("lifting").append(...Object.entries(state.options.lifting).map(([part, name]) => {
      const label = el("label", name), select = el("select");
      select.dataset.part = part;
      fill(select, state.options.schemes);
      select.prepend(new Option("沒練", "", true, true));   // 要排第一個且為預設，清空表單才會回到沒練
      label.append(select);
      return label;
    }));
  }
  fill($("kind"), state.options.muscle_kinds);
  fill($("shape"), state.options.shapes);
  goalFields();
}

/* 是不是 iPhone / iPad 的瀏覽器，而且不是從主畫面圖示開的 */
const inIosBrowser = () => navigator.standalone === false && navigator.maxTouchPoints > 0;

function renderNotices() {
  const days = store.daysUnsaved(state.today);
  $("install").hidden = !inIosBrowser();
  $("installMove").hidden = !state.has_profile;
  $("remind").hidden = days === null || days < REMIND_DAYS;
  $("remindText").textContent = `已經 ${days} 天沒有備份了。記錄只存在這支手機，請匯出一份備份。`;
  $("backupState").textContent = days === null ? "目前沒有需要備份的變動。"
    : `有變動還沒備份${days ? `，已經 ${days} 天` : ""}。`;
  $("undoBox").hidden = !store.canUndo();
}

/* 讀取成功才換日期，所以 selected 和畫面永遠一致。dayOnly 不重填表單，保留正在輸入的內容 */
function load(date = selected, dayOnly = false) {
  state = Core.getState(store.read(), date, Core.localNow());
  selected = date === state.today ? "" : date;
  $("header").textContent = state.has_profile ? state.header.replace(/^=== .*?\((.*)\) ===/, "$1").trim() : "請先填個人資料";
  renderDay();
  if (!dayOnly) renderForms();
  renderNotices();
}

function go(date) {
  $("message").hidden = true;
  if (!attempt(() => load(date, true)) && state) $("date").value = state.day.date;   // 退回原本的日期
}

/* 手機把網頁留在背景，過了半夜再打開時換到新的一天。自己選了其他日期就不動 */
function checkNewDay() {
  if (state && Core.localNow().today !== state.today) attempt(() => load(selected, true));
}

/* 日期沒選完整 (iPhone 按了清除) 或超出範圍時先不切換，離開欄位再退回原本的日期 */
function restoreDate() {
  const box = $("date");
  if (!state || box.value === state.day.date) return false;
  say(box.value > box.max ? `最多只能選到 ${box.max}，已退回 ${state.day.date}` : `日期不完整或太早，已退回 ${state.day.date}`, true);
  box.value = state.day.date;
  return true;
}

/* 目標表單：只顯示用得到的欄位 */
function goalFields() {
  const { direction, metric, kind } = $("goal").elements;
  const lean = metric.value === "lean";
  $("kindBox").hidden = !lean;
  $("muscleBox").hidden = !lean || kind.value === "3";
  $("shapeBox").hidden = metric.value === "body_fat" && direction.value !== "gain";
  $("paceBox").hidden = direction.value === "maintain";
  $("paceLabel").textContent = direction.value === "gain" ? "每日盈餘 kcal" : "每日赤字 kcal (建議 200-500)";
}

/* keep=false 代表重新推算，不沿用預覽欄位裡的舊數字 */
function preview(keep) {
  const form = $("goal"), input = fields(form);
  if (!keep) Object.assign(input, { weight_kg: "", body_fat: "", pace: "" });
  attempt(() => {
    const { preview: result } = store.act("goal/preview", input, Core.localNow());
    $("message").hidden = true;
    form.elements.weight_kg.value = result.weight_kg;
    form.elements.body_fat.value = result.body_fat;
    form.elements.pace.value = result.pace ?? "";
    $("reason").textContent = `推算結果 (估計值，${result.reason})，數字可以直接改`;
    $("description").textContent = result.description;
    $("daily").textContent = result.daily;
    $("goalNotes").replaceChildren(...result.notes.map((n) => el("li", n)));
    $("previewBox").hidden = false;
  });
}

async function loadTopics() {
  try {
    const response = await fetch("knowledge.md");
    if (!response.ok) throw new Error(response.status);
    $("topics").replaceChildren(...Core.parseTopics(await response.text()).map(([title, body]) => {
      const box = el("details", undefined, "card");
      box.append(el("summary", title), el("pre", body.replace(/\*\*/g, "")));
      return box;
    }));
  } catch (err) {
    $("topics").replaceChildren(el("p", "身體知識還沒載入，請連上網路後重新開啟一次。", "card"));
  }
}

// ---------- 備份與匯入 ----------
async function exportBackup() {
  let file;
  if (!attempt(() => {
    const { name, bytes } = Backup.exportZip(store.read());
    file = new File([bytes], name, { type: "application/zip" });
  })) return;
  const before = store.storage.getItem(store.DATA);
  let message = "已匯出備份。請確認檔案真的存好了";
  if (navigator.canShare && navigator.canShare({ files: [file] })) {
    try {
      await navigator.share({ files: [file] });   // iPhone 會跳出分享選單，可以選「儲存到檔案」
    } catch (err) {
      say(err.name === "AbortError" ? "沒有完成備份" : `沒有完成備份：${err.message}`, true);
      return;
    }
  } else {
    const link = el("a"), url = URL.createObjectURL(file);
    link.href = url;
    link.download = file.name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    message = `已下載 ${file.name}。請確認檔案真的存好了`;
  }
  attempt(() => {
    if (store.storage.getItem(store.DATA) === before) store.backedUp();   // 分享時若又有變動，仍算沒備份
    renderNotices();
    say(message);
  });
}

function closeImport() {
  importing = null;
  $("importBox").hidden = true;
  $("importFile").value = "";   // 清掉才能再選同一個檔案
}

async function chooseImport(event) {
  const chosen = [...event.target.files];
  importing = null;
  $("importBox").hidden = true;
  if (!chosen.length) return;
  try {
    const files = await Promise.all(chosen.map(async (file) => [file.name, new Uint8Array(await file.arrayBuffer())]));
    const found = await Backup.readFiles(files);
    let data;
    try {
      data = store.read();
    } catch (err) {   // 手機裡的資料壞了，也要能用備份救回來
      data = Core.emptyData();
    }
    const rows = Backup.compare(data, found);
    $("importRows").replaceChildren(...rows.map((row) => {
      const line = el("tr");
      line.append(el("td", row.label), el("td", row.before), el("td", row.after));
      return line;
    }));
    const replaced = rows.filter((row) => row.replaces).map((row) => row.label);
    $("importNote").className = replaced.length ? "warn" : "muted";
    $("importNote").textContent = (replaced.length ? `會整份取代手機裡現在的：${replaced.join("、")}，不會合併。` : "不會蓋掉手機裡現有的記錄。") +
      "表格沒列出的資料不會變動。";
    $("message").hidden = true;
    importing = found;
    $("importBox").hidden = false;
  } catch (err) {
    closeImport();
    say(err instanceof Core.Invalid ? err.message : "讀不到這個檔案，沒有匯入。如果檔案在 iCloud，請先下載到手機再試", true);
  }
}

function confirmImport() {
  if (!importing) return;
  attempt(() => {
    let data;
    try {
      data = store.read();
    } catch (err) {
      data = Core.emptyData();
    }
    store.replace({ ...data, ...importing }, Core.localNow().today);
    closeImport();
    load("");
    say("已匯入。若不對，可以按下方的「還原到清空或匯入之前」");
  });
}

// ---------- 離線使用與更新 ----------
function startOffline() {
  if (!("serviceWorker" in navigator)) return;
  let updating = false;
  navigator.serviceWorker.register("sw.js").then((registration) => {
    const check = () => { $("update").hidden = !(registration.waiting && navigator.serviceWorker.controller); };
    const watch = (worker) => worker && worker.addEventListener("statechange", check);
    watch(registration.installing);
    registration.addEventListener("updatefound", () => watch(registration.installing));
    check();
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") registration.update().catch(() => {});   // 沒有網路就下次再檢查
    });
    $("updateNow").onclick = () => {
      if (!registration.waiting) return;
      updating = true;
      registration.waiting.postMessage("update");
    };
  }).catch((err) => console.warn("離線功能沒有啟用", err));
  navigator.serviceWorker.addEventListener("controllerchange", () => { if (updating) location.reload(); });
}

// ---------- 按鈕 ----------
$("tabs").append(...Object.entries(TABS).map(([key, name]) => {
  const button = el("button", name);
  button.type = "button";
  button.dataset.tab = key;
  button.onclick = () => show(key);
  return button;
}));
document.querySelectorAll("#kinds button").forEach((b) => { b.onclick = () => showForm(b.dataset.form); });
$("message").onclick = () => { $("message").hidden = true; };
$("remindGo").onclick = () => show("data");

$("date").onchange = (e) => { if (e.target.value && e.target.validity.valid) go(e.target.value); };
$("date").onblur = restoreDate;
$("prev").onclick = () => go(Core.addDays(state.day.date, -1));
$("next").onclick = () => go(Core.addDays(state.day.date, 1));
$("goToday").onclick = () => go("");
$("cheat").onchange = (e) => {
  if (!send("cheat", { date: selected, marked: e.target.checked })) e.target.checked = state.day.cheat;
};

for (const name of ["food", "weight"]) {
  $(name).onsubmit = (e) => {
    e.preventDefault();
    record(name, e.target);
  };
}
$("exercise").onsubmit = (e) => {
  e.preventDefault();
  const lifting = {};
  e.target.querySelectorAll("select[data-part]").forEach((s) => { if (s.value) lifting[s.dataset.part] = s.value; });
  record("exercise", e.target, { lifting });
};
$("profile").onsubmit = (e) => { e.preventDefault(); send("profile", fields(e.target)); };
$("coach").onsubmit = (e) => { e.preventDefault(); send("coach", fields(e.target)); };
$("clearCoach").onclick = () => { if (confirm("確定清除教練目標？")) send("coach", { clear: true }); };

$("goal").onsubmit = (e) => { e.preventDefault(); preview(false); };
$("previewBox").onkeydown = (e) => {   // Enter 會觸發「推算」而蓋掉改過的數字，改成用這些數字重算
  if (e.key !== "Enter" || e.target.tagName !== "INPUT") return;
  e.preventDefault();
  preview(true);
};
$("goal").onchange = (e) => {
  goalFields();
  if (!$("previewBox").contains(e.target)) $("previewBox").hidden = true;
};
$("recalc").onclick = () => preview(true);
$("saveGoal").onclick = () => { if (send("goal", fields($("goal")))) $("previewBox").hidden = true; };

$("export").onclick = exportBackup;
$("importFile").onchange = chooseImport;
$("importCancel").onclick = closeImport;
$("importGo").onclick = confirmImport;
$("clear").onclick = () => {
  if (confirm("確定清空飲食、運動、體重和作弊日？建議先匯出備份。")) send("clear", { confirm: true });
};
$("undo").onclick = () => {
  if (!confirm("確定換回最近一次清空或匯入之前的資料？之後記的內容會被換掉，再按一次可以換回來。")) return;
  attempt(() => {
    store.undo(Core.localNow().today);
    load("");
    say("已還原");
  });
};

setInterval(checkNewDay, 30000);
document.addEventListener("visibilitychange", checkNewDay);
window.addEventListener("pageshow", checkNewDay);
window.addEventListener("focus", checkNewDay);
window.addEventListener("storage", () => { if (state) attempt(() => load(selected, true)); });   // 同時開了兩個分頁

show("today");
showForm("food");
if (attempt(() => {
  try {
    store = new Store(window.localStorage);
  } catch (err) {
    throw new Core.Invalid("瀏覽器不讓這個網頁存資料，請關閉無痕模式，或檢查 Safari 是否封鎖所有 Cookie");
  }
  load();
})) {
  if (!state.has_profile) {
    show("profile");
    say("第一次使用：請先填好個人資料並儲存，再到「目標」設定目標。已經有備份的話，請到「備份」匯入。");
  }
  // 請瀏覽器盡量不要自動清掉資料；iPhone 的主畫面版通常會同意，不同意也能照常使用
  if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
}
loadTopics();
startOffline();
