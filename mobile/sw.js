/* 讓網頁沒有網路時也能開。只快取程式檔案，不會碰到記錄。
 * 發布時 .github/workflows/pages.yml 會把 VERSION 換成版本編號，手機才知道有新版。 */
"use strict";
const VERSION = "__VERSION__";
const PREFIX = "body-tracker-";
const CACHE = PREFIX + VERSION;
const FILES = ["./", "index.html", "style.css", "core.js", "transfer.js", "store.js", "app.js", "knowledge.md",
  "manifest.webmanifest", "icon-180.png", "icon-192.png", "icon-512.png"];

self.addEventListener("install", (event) => {
  // cache: "reload" 避免拿到瀏覽器暫存的舊檔，造成新舊版混在一起
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(FILES.map((file) => new Request(file, { cache: "reload" })))));
});

self.addEventListener("activate", (event) => {
  // 同一個網域可能有其他網頁，只刪自己的舊版
  event.waitUntil(caches.keys().then((names) => Promise.all(
    names.filter((name) => name.startsWith(PREFIX) && name !== CACHE).map((name) => caches.delete(name)))));
});

self.addEventListener("message", (event) => {
  if (event.data === "update") self.skipWaiting();
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET" || new URL(event.request.url).origin !== self.location.origin) return;
  event.respondWith(caches.open(CACHE)
    .then((cache) => cache.match(event.request, { ignoreSearch: true }))
    .then((hit) => hit || fetch(event.request)));
});
