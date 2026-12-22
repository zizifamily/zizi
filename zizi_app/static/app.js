"use strict";

const $ = (id) => document.getElementById(id);
const store = {
  get(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; }
  },
  set(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode: keep going */ }
  },
};

/* ---------- Languages: texts live in /static/i18n/<lang>.json; Slovak is the source and the fallback ---------- */

const i18n = { lang: "sk", texts: {}, fallback: {}, plural: new Intl.PluralRules("sk") };

async function fetchTexts(lang) {
  const res = await fetch(`/static/i18n/${lang}.json`).catch(() => null);
  return res?.ok ? res.json().catch(() => null) : null;
}

// Any language with a file works, so adding one is adding its JSON: no list to keep here.
// ?lang=en in the address wins, for trying a translation.
async function setLanguage(wanted) {
  const asked = new URLSearchParams(location.search).get("lang") || wanted || "sk";
  let lang = String(asked).toLowerCase().split(/[-_]/)[0];
  if (!/^[a-z]{2,3}$/.test(lang)) lang = "sk";
  if (lang === i18n.lang && Object.keys(i18n.texts).length) return;
  if (!Object.keys(i18n.fallback).length) i18n.fallback = (await fetchTexts("sk")) || {};
  const texts = lang === "sk" ? i18n.fallback : await fetchTexts(lang);
  i18n.lang = texts ? lang : "sk";
  i18n.texts = texts || i18n.fallback;
  i18n.plural = new Intl.PluralRules(i18n.lang);
  document.documentElement.lang = i18n.lang;
  translatePage();
}

const hasText = (key) => key in i18n.texts || key in i18n.fallback;

function t(key, vars = {}) {
  const text = i18n.texts[key] ?? i18n.fallback[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (whole, name) => (name in vars ? String(vars[name]) : whole));
}

// Counted text: "photos.count.one" / ".few" / ".other"… as Intl.PluralRules names the forms of the language.
function tp(key, count, vars = {}) {
  const form = `${key}.${i18n.plural.select(count)}`;
  return t(hasText(form) ? form : `${key}.other`, { count, ...vars });
}

// A list kept as one comma-separated text (month and day names).
const tl = (key) => t(key).split(",");

// For toLocaleDateString and friends.
const intlLocale = () => t("locale.intl");

const I18N_ATTRIBUTES = { i18nPlaceholder: "placeholder", i18nTitle: "title", i18nAriaLabel: "aria-label",
  i18nDataPlaceholder: "data-placeholder" };

// The texts written in index.html, marked with data-i18n…; the Slovak there stays if a file is missing.
function translatePage() {
  for (const node of document.querySelectorAll("[data-i18n]")) {
    if (!hasText(node.dataset.i18n)) continue;
    const value = t(node.dataset.i18n);
    // Icons and fields inside stay: only the element's own text changes.
    const text = [...node.childNodes].find((n) => n.nodeType === Node.TEXT_NODE && n.data.trim());
    if (!node.firstElementChild) node.textContent = value;
    else if (text) text.data = text.data.replace(text.data.trim(), () => value);
  }
  for (const [prop, attribute] of Object.entries(I18N_ATTRIBUTES)) {
    const selector = `[data-${prop.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)}]`;
    for (const node of document.querySelectorAll(selector)) {
      if (hasText(node.dataset[prop])) node.setAttribute(attribute, t(node.dataset[prop]));
    }
  }
}

// Functions, so each reads the language active when it is shown.
const TOOL_LABELS = {
  zizi_find: () => t("tool.find"),
  zizi_remember: () => t("tool.remember"),
  zizi_update: () => t("tool.update"),
  zizi_forget: () => t("tool.forget"),
  zizi_weather: () => t("tool.weather"),
  zizi_calendar_add: () => t("tool.calendarAdd"),
  web_search: () => t("tool.webSearch"),
  web_extract: () => t("tool.webExtract"),
};
const state = {
  attachments: [],    // data: URLs of photos waiting for the next message
  sessionId: store.get("zizi.session", null),
  history: [],        // the open conversation, as the Mac keeps it
  chats: [],          // every conversation of this person, newest first
  children: [],       // for a parent: [{name, chats}] of each child, read only
  readonly: null,     // the child's name while a parent reads a child's conversation
  readAloud: store.get("zizi.readAloud", false),
  busy: false,
};

// At home the calls go straight to the Mac by its home name; elsewhere, or when it stops
// answering, to the address the page came from (which may go through the relay).
const local = { home: null, base: "" };

function request(base, path, { json, body, type, signal } = {}) {
  const init = { method: json === undefined && body === undefined ? "GET" : "POST", headers: { "X-Zizi": "1" }, signal };
  if (json !== undefined) {
    init.body = JSON.stringify(json);
    init.headers["Content-Type"] = "application/json";
  } else if (body !== undefined) {
    init.body = body;
    if (type) init.headers["Content-Type"] = type;
  }
  if (base) init.credentials = "include";
  return fetch(base + path, init);
}

async function api(path, options = {}) {
  if (local.base) {
    try {
      return await request(local.base, path, options);
    } catch (err) {
      if (err.name === "AbortError") throw err;
      local.base = "";   // left home: the main address from now on
    }
  }
  return request("", path, options);
}

async function findHome() {
  if (!local.home) return;
  const home = `https://${local.home}`;
  const call = (path, init = {}) => fetch(home + path, { ...init, credentials: "include", signal: AbortSignal.timeout(1500) });
  try {
    let res = await call("/api/local/ping");
    if (res.status === 401) {   // first time at home: carry this device's sign-in over to the home name
      const { ticket } = await (await request("", "/api/local/ticket", { json: {} })).json();
      res = await call("/api/local/adopt", { method: "POST", headers: { "X-Zizi": "1", "Content-Type": "application/json" },
                                             body: JSON.stringify({ ticket }) });
    }
    local.base = res.ok ? home : "";
  } catch {
    local.base = "";
  }
}

async function errorText(res) {
  try { return (await res.json()).error || t("error.http", { status: res.status }); } catch { return t("error.http", { status: res.status }); }
}

function setStatus(text) { $("status").textContent = text || ""; }

// Put the cursor in a field only with a mouse or trackpad: on a phone, focus that does not
// come from a tap opens no keyboard, only the bar with arrows and ✓ above where it would be.
function focusOnComputer(field) {
  if (matchMedia("(pointer: fine)").matches) field.focus();
}

/* ---------- Pairing ---------- */

function guessDeviceName() {
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return "iPhone";
  if (/iPad/.test(ua)) return "iPad";
  if (/Android/.test(ua)) return "Android";
  if (/Mac/.test(ua)) return "Mac";
  if (/Windows/.test(ua)) return "Windows";
  return t("pair.defaultDevice");
}

function showPairing() {
  $("app").hidden = true;
  $("pair").hidden = false;
  $("pair-name").value ||= guessDeviceName();
  focusOnComputer($("pair-code"));
}

/* ---------- First run: the installer's code makes this person the family's first parent ---------- */

function showSetup(setup) {
  $("app").hidden = true;
  $("pair").hidden = true;
  $("setup").hidden = false;
  const code = new URLSearchParams(location.search).get("setup") || "";
  $("setup-code").value = code;
  $("setup-code-label").hidden = Boolean(code);   // opened by the installer: nothing to type
  const browser = i18n.lang in setup.languages ? i18n.lang : "en";
  $("setup-lang").replaceChildren(...Object.entries(setup.languages)
    .map(([c, name]) => new Option(name, c, false, c === browser)));
  $("setup-country").replaceChildren(new Option(t("setup.countryLater"), ""),
    ...setup.countries.map((c) => new Option(c.name, c.code)));
  focusOnComputer($("setup-name"));
}

$("setup-lang").addEventListener("change", () => setLanguage($("setup-lang").value));

$("setup-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("setup-error").textContent = "";
  const res = await api("/api/setup", { json: {
    code: $("setup-code").value, name: $("setup-name").value, lang: $("setup-lang").value,
    country: $("setup-country").value, birth_date: $("setup-born").value || null, device: guessDeviceName() } });
  if (!res.ok) {
    const { key } = await res.json().catch(() => ({}));
    const said = { code: t("setup.error.code"), name: t("setup.error.name"), lang: t("setup.error.lang"),
      born: t("setup.error.born"), done: t("setup.error.done"), wait: t("setup.error.wait") };
    $("setup-error").textContent = said[key] || t("setup.error.unknown");
    if (key === "code") $("setup-code-label").hidden = false;
    return;
  }
  history.replaceState(null, "", "/");
  $("setup").hidden = true;
  const me = await api("/api/me").then((r) => r.json());
  await start(me);
  $("settings").showModal();   // next: the rest of the family
  await loadSettings();
  $("settings-status").textContent = t("setup.next");
});

$("pair-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("pair-error").textContent = "";
  const res = await api("/api/pair", { json: { code: $("pair-code").value, name: $("pair-name").value } });
  if (!res.ok) {
    $("pair-error").textContent = await errorText(res);
    return;
  }
  state.sessionId = null;
  state.history = [];
  saveHistory();
  const me = await api("/api/me").catch(() => null);
  if (me?.ok) await start(await me.json());
});

/* ---------- Chat ---------- */

async function showApp(me) {
  $("pair").hidden = true;
  $("app").hidden = false;
  $("who").textContent = me.room ? t("account.shared", { name: me.name }) : me.name;
  $("avatar").textContent = (me.name || "?").slice(0, 1).toUpperCase();
  $("open-settings").hidden = !(me.role === "parent" && !me.room);
  showVoiceButton(me.conversation);
  $("model-note").textContent = [me.model && t("chat.modelNote", { model: me.model }),
    me.role === "child" && t("chat.parentsCanRead")].filter(Boolean).join(" · ");
  showReadAloud();
  if (!wide()) setSidebar(false);
  await adoptLocalHistory();
  await loadChats();
  // Opening Zizi starts a new conversation; the earlier ones wait in the sidebar.
  startNewChat();
}

// Coming back to Zizi after a while (a phone keeps the page alive in the background) is
// opening her again: a new conversation, unless she is still answering or talking.
const NEW_CHAT_AFTER_MS = 10 * 60 * 1000;
let hiddenSince = 0;
document.addEventListener("visibilitychange", () => {
  if (document.hidden) { hiddenSince = Date.now(); return; }
  const away = hiddenSince && Date.now() - hiddenSince > NEW_CHAT_AFTER_MS;
  hiddenSince = 0;
  if (away && !$("app").hidden && !state.busy && !voice.active && state.history.length) startNewChat();
});

function saveHistory() {
  if (!state.readonly) store.set("zizi.session", state.sessionId);
}

/* ---------- Conversations: kept on the Mac, listed in the sidebar ---------- */

const wide = () => matchMedia("(min-width: 761px)").matches;

function setSidebar(open) {
  const app = $("app");
  if (wide()) {
    app.classList.toggle("side-hidden", !open);
    store.set("zizi.sidebar", open);
  } else {
    app.classList.toggle("side-open", open);
  }
}
$("side-open").addEventListener("click", () => setSidebar(true));
$("side-close").addEventListener("click", () => setSidebar(false));
$("scrim").addEventListener("click", () => setSidebar(false));
if (store.get("zizi.sidebar", true) === false) $("app").classList.add("side-hidden");

// The conversation a device kept in its browser before history moved to the Mac: hand it over once.
async function adoptLocalHistory() {
  const old = store.get("zizi.history", null);
  if (!old) return;
  if (state.sessionId && old.length) {
    await api("/api/chats/adopt", { json: { session_id: state.sessionId, history: old } }).catch(() => null);
  }
  try { localStorage.removeItem("zizi.history"); } catch { /* private mode */ }
}

async function loadChats() {
  const res = await api("/api/chats").catch(() => null);
  if (res?.status === 401) return showPairing();
  if (res?.ok) ({ chats: state.chats, children: state.children = [] } = await res.json());
  renderChats();
}

function dayGroup(iso) {
  const day = new Date(iso);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const days = Math.floor((today - new Date(day.getFullYear(), day.getMonth(), day.getDate())) / 864e5);
  if (days <= 0) return t("date.today");
  if (days === 1) return t("date.yesterday");
  if (days < 7) return t("date.lastWeek");
  if (days < 30) return t("date.lastMonth");
  return day.toLocaleDateString(intlLocale(), { month: "long", year: "numeric" });
}

function chatLink(chat, owner) {
  const link = document.createElement("a");
  link.href = "#";
  link.textContent = chat.title;
  link.title = chat.title;
  link.addEventListener("click", (event) => {
    event.preventDefault();
    openChat(chat.id, owner);
    if (!wide()) setSidebar(false);
  });
  return link;
}

function isCurrent(chat) {
  return chat.id === state.sessionId && !calendar.open && !house.open && !noticesOpen;
}

function renderChildrenChats(list) {
  for (const child of state.children) {
    const h = document.createElement("h2");
    h.textContent = t("chats.ofChild", { name: child.name });
    list.append(h);
    for (const chat of child.chats) {
      const item = document.createElement("div");
      item.className = "chat-item child" + (isCurrent(chat) ? " current" : "");
      item.append(chatLink(chat, child.name));
      list.append(item);
    }
  }
}

function renderChats() {
  const list = $("chat-list");
  list.replaceChildren();
  if (!state.chats.length) {
    const p = document.createElement("p");
    p.className = "chat-empty";
    p.textContent = t("chats.empty");
    list.append(p);
    renderChildrenChats(list);
    return;
  }
  let group = null;
  for (const chat of state.chats) {
    const name = dayGroup(chat.updated);
    if (name !== group) {
      group = name;
      const h = document.createElement("h2");
      h.textContent = name;
      list.append(h);
    }
    const item = document.createElement("div");
    item.className = "chat-item" + (isCurrent(chat) ? " current" : "");
    const link = chatLink(chat, null);
    const hide = document.createElement("button");
    hide.className = "icon-btn";
    hide.title = t("chats.remove");
    hide.setAttribute("aria-label", t("chats.removeNamed", { title: chat.title }));
    hide.innerHTML = '<svg class="icon"><use href="#i-trash"/></svg>';
    hide.addEventListener("click", () => hideChat(chat));
    item.append(link, hide);
    list.append(item);
  }
  renderChildrenChats(list);
}

// A parent reading a child's conversation: no box to write in, a note whose it is.
function setReadonly(owner) {
  state.readonly = owner;
  $("composer").hidden = Boolean(owner);
  $("model-note").hidden = Boolean(owner);
}

async function openChat(id, owner = null) {
  if (state.busy) return;
  showCalendar(false);
  speaker.stop();
  const res = await api(`/api/chats/${encodeURIComponent(id)}`).catch(() => null);
  if (!res?.ok) { setStatus(t("chats.openFailed")); return; }
  const data = await res.json();
  state.sessionId = id;
  state.history = data.messages;
  setReadonly(data.readonly ? owner || t("family.child") : null);
  saveHistory();
  renderHistory();
  renderChats();
}

function startNewChat() {
  showCalendar(false);
  speaker.stop();
  state.sessionId = null;
  state.history = [];
  setReadonly(null);
  saveHistory();
  renderHistory();
  renderChats();
  if (wide()) $("text").focus({ preventScroll: true });
  else setSidebar(false);
}

async function hideChat(chat) {
  if (!confirm(t("chats.removeConfirm", { title: chat.title }))) return;
  const res = await api(`/api/chats/${encodeURIComponent(chat.id)}/hide`, { json: {} }).catch(() => null);
  if (!res?.ok) { setStatus(t("chats.removeFailed")); return; }
  state.chats = state.chats.filter((c) => c.id !== chat.id);
  if (chat.id === state.sessionId) startNewChat();
  else renderChats();
}

function showReadAloud() {
  const button = $("read-aloud");
  button.setAttribute("aria-pressed", String(state.readAloud));
  button.title = t(state.readAloud ? "readAloud.on" : "readAloud.off");
  button.querySelector("use").setAttribute("href", state.readAloud ? "#i-speaker" : "#i-speaker-off");
}

// "/priloha/12" (bare or as a markdown link) in Zizi's answer becomes a download link.
// The model sometimes writes it "/príloha/12"; the link is fixed to the address the app serves.
const DOWNLOAD_RE = /\[([^\]\n]+)\]\((\/pr[ií]loha\/\d+)\)|(\/pr[ií]loha\/\d+)/g;

// "/dom/foto/12" in an answer: a photo from the house guide, shown under the text.
// Their label in any language ("Fotky:", "Photos:", "Фото:") goes with them: one word and a colon.
const HOME_PHOTO_RE = /(?:(?<![\p{L}\p{N}])\p{L}{2,20}\s*:\s*)?\/dom\/foto\/(\d+)[,;]?/giu;

function setText(node, text) {
  const photos = [...text.matchAll(HOME_PHOTO_RE)].map((m) => m[1]);
  // The links' own lines go too: one per photo left a tall empty gap in the bubble.
  if (photos.length) text = text.replace(HOME_PHOTO_RE, "").replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trimEnd();
  const parts = [];
  let last = 0;
  for (const m of text.matchAll(DOWNLOAD_RE)) {
    parts.push(text.slice(last, m.index));
    const a = document.createElement("a");
    a.href = (m[2] || m[3]).replace("príloha", "priloha");
    a.download = "";
    a.textContent = m[1] || t("chat.download");
    parts.push(a);
    last = m.index + m[0].length;
  }
  parts.push(text.slice(last));
  node.replaceChildren(...parts);
  if (photos.length) {
    const strip = document.createElement("div");
    strip.className = "home-photos";
    for (const id of [...new Set(photos)]) {
      const a = document.createElement("a");
      a.href = `/dom/foto/${id}`;
      a.target = "_blank";
      const img = document.createElement("img");
      img.src = a.href;
      img.alt = t("chat.homePhoto");
      img.loading = "lazy";
      a.append(img);
      strip.append(a);
    }
    node.append(strip);
  }
}

function bubble(role, text, images = []) {
  const hello = $("messages").querySelector(".hello");
  if (hello) hello.remove();
  const el = document.createElement("div");
  el.className = `msg ${role}`;
  setText(el, text);
  if (images.length) {
    const strip = document.createElement("div");
    strip.className = "photos";
    for (const src of images) {
      const img = document.createElement("img");
      img.src = src;
      img.alt = t("photos.alt");
      strip.append(img);
    }
    el.prepend(strip);
  }
  $("messages").append(el);
  el.scrollIntoView({ block: "end" });
  return el;
}

function currentChat() {
  return [...state.chats, ...state.children.flatMap((c) => c.chats)].find((c) => c.id === state.sessionId);
}

function renderHistory() {
  const current = currentChat();
  $("chat-title").textContent = current ? current.title : "Zizi";
  $("messages").replaceChildren();
  if (state.readonly) {
    const note = document.createElement("p");
    note.className = "readonly-note";
    note.textContent = t("chats.readonly", { name: state.readonly });
    $("messages").append(note);
  }
  if (!state.history.length && !state.readonly) {
    const hello = document.createElement("div");
    hello.className = "hello";
    hello.append(t("chat.hello"));
    if (pushState.offer()) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "push-card";
      card.append(icon("bell"), Object.assign(document.createElement("span"),
        { textContent: t("push.offer") }));
      card.addEventListener("click", () => pushState.enable());
      hello.append(card);
    }
    $("messages").append(hello);
  }
  for (const m of state.history) bubble(m.role, m.text);
}

async function* serverEvents(res) {
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    let end;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const frame = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      let event = "message";
      let data = "";
      for (const line of frame.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (data) yield [event, JSON.parse(data)];
    }
  }
}

function showSendReady() {
  const ready = !state.busy && Boolean($("text").value.trim() || state.attachments.length);
  $("send").classList.toggle("ready", ready);
}

function setBusy(busy) {
  state.busy = busy;
  const send = $("send");
  send.classList.toggle("stop", busy);
  showSendReady();
  send.title = t(busy ? "composer.stop" : "composer.send");
  send.setAttribute("aria-label", send.title);
  send.querySelector("use").setAttribute("href", busy ? "#i-stop" : "#i-up");
}

async function ask(text, { spoken = false, onText = null, voice = false } = {}) {
  if (state.busy || !text.trim()) return;
  setBusy(true);
  state.abort = new AbortController();
  speaker.stop();
  const speak = spoken || state.readAloud;
  const images = state.attachments;
  clearAttachments();
  bubble("me", text, images);
  // Photos are not kept in the saved history: it lives in browser storage, which is small.
  state.history.push({ role: "me", text: images.length ? `(${tp("photos.count", images.length)}) ${text}` : text });
  const out = bubble("zizi", "");
  const toolLine = document.createElement("span");
  toolLine.className = "tool";
  let answer = "";
  let pending = "";
  setStatus(t("chat.thinking"));
  try {
    const res = await api("/api/chat", { json: { text, session_id: state.sessionId, images, voice },
      signal: state.abort.signal });
    if (res.status === 401) return showPairing();
    if (!res.ok) throw new Error(await errorText(res));
    for await (const [event, data] of serverEvents(res)) {
      if (event === "session") {
        state.sessionId = data;
      } else if (event === "tool" || event === "step") {
        // What Zizi does before the first words: EduPage, Wikipedia, the internet, thinking…
        toolLine.textContent = event === "step" ? data : (TOOL_LABELS[data] || (() => t("tool.working")))();
        if (!answer) out.replaceChildren(toolLine);
      } else if (event === "text") {
        answer += data;
        setText(out, answer);
        onText?.(answer);
        out.scrollIntoView({ block: "end" });
        setStatus("");
        if (speak) {
          pending += data;
          // Speak each finished sentence while the rest is still being written.
          const cut = lastSentenceEnd(pending);
          if (cut > 0) {
            speaker.say(pending.slice(0, cut));
            pending = pending.slice(cut);
          }
        }
      } else if (event === "restricted") {
        // The voice was not this device's parent: Zizi answers as to a child.
        out.before(el("p", { className: "hint", textContent: t("speaker.restrictedTurn") }));
      } else if (event === "timetable") {
        timetableNotice(data);
      } else if (event === "error") {
        throw new Error(data);
      }
    }
    if (speak && pending.trim()) speaker.say(pending);
    if (!answer) out.textContent = t("chat.noAnswer");
    state.history.push({ role: "zizi", text: answer || out.textContent });
    loadChats().then(renderHistoryTitle);
  } catch (err) {
    if (err.name === "AbortError") {
      // Stopped by the person: keep what had arrived (the Mac keeps it in the history too).
      if (!answer) out.textContent = t("chat.stopped");
      loadChats().then(renderHistoryTitle);
    } else if (err instanceof TypeError && state.sessionId) {
      // The connection dropped ("Load failed"); the Mac finishes the answer anyway.
      await recoverAnswer(out, state.sessionId, state.history.length);
    } else {
      out.classList.add("error");
      out.textContent = err.message || t("error.generic");
    }
  } finally {
    saveHistory();
    setStatus("");
    setBusy(false);
  }
}

async function recoverAnswer(out, sessionId, known) {
  out.textContent = t("chat.reconnecting");
  for (let i = 0; i < 40; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 3000));
    if (state.sessionId !== sessionId) return;           // the person moved on
    const res = await api(`/api/chats/${encodeURIComponent(sessionId)}`).catch(() => null);
    if (!res?.ok) continue;
    const { messages } = await res.json();
    const last = messages[messages.length - 1];
    if (messages.length > known && last.role === "zizi") {
      setText(out, last.text);
      state.history.push(last);
      loadChats().then(renderHistoryTitle);
      return;
    }
  }
  out.classList.add("error");
  out.textContent = t("chat.recoverFailed");
}

function lastSentenceEnd(text) {
  const re = /[.!?…:;](?=\s)|\n/g;
  let cut = -1;
  for (let m; (m = re.exec(text));) cut = m.index + 1;
  return cut;
}

// The message box is an editable block, not a textarea (see index.html); .value keeps the rest of the code unchanged.
Object.defineProperty($("text"), "value", {
  get() { return this.innerText.replace(/\n$/, ""); },
  set(text) { this.textContent = text; },
});

$("send").addEventListener("click", () => {
  if (!state.busy) return sendMessage();
  state.abort?.abort();
  speaker.stop();
});

function sendMessage() {
  const text = $("text").value.trim() || (state.attachments.length ? t("chat.photoQuestion") : "");
  if (!text || state.busy) return;
  $("text").value = "";
  autosize();
  showSendReady();
  speaker.unlock();
  ask(text);
}

function autosize() {
  const t = $("text");
  if (!t.innerText.trim()) t.replaceChildren();   // a leftover <br> would hide the placeholder
}
$("text").addEventListener("input", () => {
  const t = $("text");
  if (t.innerText.length > 4000) t.value = t.innerText.slice(0, 4000);
  autosize();
  showSendReady();
});
$("text").addEventListener("keydown", (event) => {
  // Enter sends on a keyboard; on phones the return key keeps inserting new lines.
  if (event.key === "Enter" && !event.shiftKey && !matchMedia("(pointer: coarse)").matches) {
    event.preventDefault();
    sendMessage();
  }
});

function renderHistoryTitle() {
  const current = currentChat();
  $("chat-title").textContent = current ? current.title : "Zizi";
}

$("new-chat").addEventListener("click", startNewChat);
$("side-new").addEventListener("click", startNewChat);

$("read-aloud").addEventListener("click", () => {
  state.readAloud = !state.readAloud;
  store.set("zizi.readAloud", state.readAloud);
  showReadAloud();
  speaker.unlock();
  if (!state.readAloud) speaker.stop();
});

$("menu-logout").addEventListener("click", async () => {
  if (!confirm(t("logout.confirm"))) return;
  await api("/api/logout", { json: {} });
  state.sessionId = null;
  state.history = [];
  saveHistory();
  showPairing();
});

/* ---------- Speaking: one sentence after another, fetched ahead ---------- */

const speaker = {
  ctx: null,
  queue: [],
  playing: null,
  generation: 0,

  unlock() {
    // Browsers only allow sound that a tap started: create and resume the context there.
    this.ctx ||= new AudioContext();
    if (this.ctx.state === "suspended") this.ctx.resume();
  },

  say(text) {
    if (!text.trim()) return;
    this.unlock();
    const generation = this.generation;
    const audio = api("/api/speak", { json: { text } })
      .then((res) => (res.ok ? res.arrayBuffer() : null))
      .then((buf) => (buf && generation === this.generation ? this.ctx.decodeAudioData(buf) : null))
      .catch(() => null);
    this.queue.push(audio);
    if (!this.playing) this.next();
  },

  idle: [],

  // Resolves once everything queued has been spoken (or speaking was stopped).
  whenIdle() {
    if (!this.playing && !this.queue.length) return Promise.resolve();
    return new Promise((resolve) => this.idle.push(resolve));
  },

  wakeIdle() {
    const waiting = this.idle;
    this.idle = [];
    waiting.forEach((resolve) => resolve());
  },

  async next() {
    const item = this.queue.shift();
    if (!item) { this.playing = null; this.wakeIdle(); return; }
    const generation = this.generation;
    this.playing = item;
    const buffer = await item;
    if (generation !== this.generation) return;
    if (!buffer) return this.next();
    const source = this.ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(this.ctx.destination);
    source.onended = () => { if (generation === this.generation) this.next(); };
    this.source = source;
    source.start();
  },

  stop() {
    this.generation += 1;
    this.queue = [];
    this.playing = null;
    try { this.source?.stop(); } catch { /* already finished */ }
    this.wakeIdle();
  },
};

/* ---------- One microphone for the whole visit ---------- */

// Phones (iPhones above all) ask for the microphone again whenever the page opens it anew, so
// the voice turns, dictation and the voice fingerprint share one stream. Between recordings its
// track is switched off (no sound reaches the page); a few quiet minutes or leaving the app
// closes it for good.
const MIC_KEEP_MS = 5 * 60 * 1000;

const mic = {
  stream: null,
  timer: null,
  inUse: 0,

  async open() {
    clearTimeout(this.timer);
    const live = this.stream?.getAudioTracks().some((tr) => tr.readyState === "live");
    if (!live) {
      this.stream = await navigator.mediaDevices.getUserMedia(
        { audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: false } });   // iOS gain pumping garbled speech
    }
    this.stream.getAudioTracks().forEach((tr) => { tr.enabled = true; });
    this.inUse += 1;
    return this.stream;
  },

  release() {
    this.inUse = Math.max(0, this.inUse - 1);
    if (this.inUse || !this.stream) return;
    this.stream.getAudioTracks().forEach((tr) => { tr.enabled = false; });
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.close(), MIC_KEEP_MS);
  },

  close() {
    clearTimeout(this.timer);
    if (this.inUse) return;
    this.stream?.getTracks().forEach((tr) => tr.stop());
    this.stream = null;
  },
};

document.addEventListener("visibilitychange", () => { if (document.hidden) mic.close(); });
window.addEventListener("pagehide", () => mic.close());

/* ---------- Voice conversation, like ChatGPT's: listen, answer aloud, listen again ---------- */

const VAD = {
  frameMs: 50,
  startFrames: 2,        // this much sound above the threshold starts an utterance
  endMs: 1500,           // this much quiet after speech ends it (0.8 s cut a child thinking mid-sentence)
  pendingMs: 6000,       // an unfinished sentence ("Ako sa volá…") waits this long for the rest
  minSpeechMs: 300,
  idleRestartMs: 15000,  // no speech for this long: drop the recording and start a fresh one
  maxMs: 30000,
  bargeFactor: 6,        // speaking over Zizi has to be clearly louder than the room and her echo
  bargeFrames: 6,
};
// Voice mode opened again this soon after the last answer goes on with that conversation, so
// "zajtra nie je piatok" reaches the answer it corrects.
const VOICE_CONTINUE_MS = 10 * 60 * 1000;
// Whisper marks a sentence the speaker broke off with "…"; "počkaj" asks for time too.
const UNFINISHED_RE = /(\.\.\.|…)\s*$|(?:^|[\s.,!?…])(počkaj|moment|momentík|ehm|eee)[.!?…]*\s*$/i;
const WAIT_WORD_RE = /[\s.,]*\b(počkaj|moment|momentík|ehm|eee)\b[.!?…]*\s*$/i;

const voice = {
  active: false,
  muted: false,
  state: "",
  stream: null,
  analyser: null,
  buffer: null,
  threshold: 0.02,
  timer: null,
  pending: "",            // the start of a sentence still waiting for its end

  show(stateName, status, text) {
    this.state = stateName;
    $("voice").dataset.state = this.muted ? "muted" : stateName;
    $("voice-status").textContent = this.muted ? t("voice.muted") : status;
    if (text !== undefined) $("voice-text").textContent = text;
  },

  level() {
    this.analyser.getFloatTimeDomainData(this.buffer);
    let sum = 0;
    for (const v of this.buffer) sum += v * v;
    return Math.sqrt(sum / this.buffer.length);
  },

  async start() {
    if (this.active) return;
    if (!window.isSecureContext || !navigator.mediaDevices) {
      setStatus(t("voice.needsHttps"));
      return;
    }
    speaker.unlock();       // inside the tap: browsers allow sound only from one
    speaker.stop();
    this.active = true;
    this.pending = "";
    const current = state.chats.find((c) => c.id === state.sessionId);
    if (current && Date.now() - Date.parse(current.updated) < VOICE_CONTINUE_MS) showCalendar(false);
    else startNewChat();    // its own conversation: it runs on the fast voice model from the start
    this.muted = false;
    $("voice-mute").setAttribute("aria-pressed", "false");
    $("voice").hidden = false;
    this.show("loading", t("voice.preparing"), "");
    try {
      this.stream = await mic.open();
    } catch {
      this.show("loading", t("voice.noMic"), t("voice.noMicHint"));
      this.active = false;
      return;
    }
    const source = speaker.ctx.createMediaStreamSource(this.stream);
    this.analyser = speaker.ctx.createAnalyser();
    this.analyser.fftSize = 1024;
    this.buffer = new Float32Array(this.analyser.fftSize);
    source.connect(this.analyser);
    // Half a second of the room sets how loud speech has to be.
    const samples = [];
    for (let i = 0; i < 10 && this.active; i += 1) {
      await sleep(VAD.frameMs);
      samples.push(this.level());
    }
    samples.sort((x, y) => x - y);
    const floor = samples[Math.floor(samples.length / 2)] || 0.005;
    this.threshold = Math.min(0.08, Math.max(0.012, floor * 2.5));
    if (this.active) this.listen();
  },

  stop() {
    this.active = false;
    clearInterval(this.timer);
    try { this.media?.state === "recording" && this.media.stop(); } catch { /* already stopped */ }
    if (this.stream) mic.release();
    this.stream = null;
    state.abort?.abort();
    speaker.stop();
    $("voice").hidden = true;
  },

  record() {
    const type = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm"].find((t) => MediaRecorder.isTypeSupported(t));
    const media = new MediaRecorder(this.stream, type ? { mimeType: type } : {});
    const chunks = [];
    media.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    media.done = new Promise((resolve) => { media.onstop = () => resolve(new Blob(chunks, { type: media.mimeType })); });
    media.start();
    this.media = media;
    return media;
  },

  // Record until a finished utterance: speech, then a second of quiet.
  listen() {
    if (!this.active) return;
    if (this.muted) { this.show("muted", ""); return; }
    this.show("listening", t(this.pending ? "voice.listeningMore" : "voice.listening"),
      this.pending ? t("voice.quote", { text: this.pending }) : undefined);
    let media = this.record();
    let begun = performance.now(), loud = 0, speechAt = 0, lastVoice = 0;
    clearInterval(this.timer);
    this.timer = setInterval(() => {
      if (!this.active || this.muted) { clearInterval(this.timer); return; }
      const now = performance.now();
      const rms = this.level();
      $("voice-orb").style.setProperty("--level", String(1 + Math.min(0.5, rms * 6)));
      if (rms > this.threshold) {
        loud += 1;
        lastVoice = now;
        if (!speechAt && loud >= VAD.startFrames) speechAt = now;
      } else {
        loud = 0;
      }
      const finished = speechAt && (now - lastVoice > VAD.endMs || now - speechAt > VAD.maxMs);
      if (finished) {
        clearInterval(this.timer);
        $("voice-orb").style.setProperty("--level", "1");
        media.stop();
        const long = lastVoice - speechAt >= VAD.minSpeechMs;
        media.done.then((blob) => (long ? this.understand(blob) : this.listen()));
      } else if (!speechAt && this.pending && now - begun > VAD.pendingMs) {
        clearInterval(this.timer);   // the rest never came: answer what was said
        media.stop();
        const text = this.pending.replace(WAIT_WORD_RE, "").trim();
        this.pending = "";
        this.answer(text);
      } else if (!speechAt && now - begun > VAD.idleRestartMs) {
        media.stop();            // nobody spoke: start over so the recording stays small
        media = this.record();
        begun = now;
      }
    }, VAD.frameMs);
  },

  async understand(blob) {
    if (!this.active) return;
    this.show("thinking", t("voice.understanding"));
    const res = await api("/api/transcribe", { body: blob, type: blob.type }).catch(() => null);
    if (res?.status === 401) { this.stop(); return showPairing(); }
    const heard = res?.ok ? (await res.json()).text : "";
    if (!this.active) return;
    if (!heard) { this.listen(); return; }
    let text = this.pending ? `${this.pending.replace(WAIT_WORD_RE, "").replace(/(\.\.\.|…)\s*$/, "")} ${heard}` : heard;
    if (UNFINISHED_RE.test(heard)) {
      this.pending = text;          // wait for the rest of the sentence
      this.listen();
      return;
    }
    this.pending = "";
    this.answer(text.replace(/\s+/g, " ").trim());
  },

  async answer(text) {
    if (!this.active || !text) { this.listen(); return; }
    this.show("thinking", t("voice.thinking"), t("voice.quote", { text }));
    const watching = this.watchBargeIn();
    await ask(text, { spoken: true, voice: true, onText: (answer) => {
      if (this.active && this.state !== "speaking") this.show("speaking", t("voice.speaking"));
      $("voice-text").textContent = answer;
    } });
    await speaker.whenIdle();
    watching.stop();
    if (this.active && !watching.interrupted) this.listen();
  },

  // While Zizi talks, speaking clearly over her stops her and listens instead.
  watchBargeIn() {
    const watch = { interrupted: false, timer: null, stop() { clearInterval(this.timer); } };
    let loud = 0;
    watch.timer = setInterval(() => {
      if (!this.active || this.muted || this.state !== "speaking") { loud = 0; return; }
      loud = this.level() > this.threshold * VAD.bargeFactor ? loud + 1 : 0;
      if (loud >= VAD.bargeFrames) {
        watch.interrupted = true;
        watch.stop();
        state.abort?.abort();
        speaker.stop();
        this.listen();
      }
    }, VAD.frameMs);
    return watch;
  },
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/* ---------- Dictation: the default unless the parents turned on the conversation for this member ---------- */

const DICTATE_QUIET_MS = 2500;   // this much quiet after speech ends the dictation
const DICTATE_MAX_MS = 60000;

const dictation = {
  stream: null,
  media: null,
  timer: null,

  set(stateName, status) {
    const b = $("voice-start");
    b.classList.toggle("recording", stateName === "recording");
    b.classList.toggle("busy", stateName === "busy");
    b.setAttribute("aria-pressed", String(stateName === "recording"));
    b.querySelector("use").setAttribute("href", stateName === "recording" ? "#i-stop" : "#i-mic");
    setStatus(status || "");
  },

  async toggle() {
    if (this.media) return this.finish();
    if (!window.isSecureContext || !navigator.mediaDevices) {
      setStatus(t("dictation.needsHttps"));
      return;
    }
    speaker.unlock();
    speaker.stop();
    try {
      this.stream = await mic.open();
    } catch {
      setStatus(t("dictation.noMic"));
      return;
    }
    const type = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm"].find((t) => MediaRecorder.isTypeSupported(t));
    const media = new MediaRecorder(this.stream, type ? { mimeType: type } : {});
    const chunks = [];
    media.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    media.done = new Promise((resolve) => { media.onstop = () => resolve(new Blob(chunks, { type: media.mimeType })); });
    media.start();
    this.media = media;
    this.set("recording", t("dictation.listening"));
    const analyser = speaker.ctx.createAnalyser();
    analyser.fftSize = 1024;
    speaker.ctx.createMediaStreamSource(this.stream).connect(analyser);
    const buf = new Float32Array(analyser.fftSize);
    const level = () => { analyser.getFloatTimeDomainData(buf); let s = 0; for (const v of buf) s += v * v; return Math.sqrt(s / buf.length); };
    const begun = performance.now();
    let floor = 0, frames = 0, spoke = false, lastVoice = begun;
    this.timer = setInterval(() => {
      const now = performance.now(), rms = level();
      if (frames < 10) { floor = Math.max(floor, rms); frames += 1; return; }   // half a second of the room
      if (rms > Math.min(0.08, Math.max(0.012, floor * 2.5))) { spoke = true; lastVoice = now; }
      if ((spoke && now - lastVoice > DICTATE_QUIET_MS) || now - begun > DICTATE_MAX_MS) this.finish();
    }, 50);
  },

  async finish() {
    const media = this.media;
    if (!media) return;
    this.media = null;
    clearInterval(this.timer);
    media.stop();
    const blob = await media.done;
    if (this.stream) mic.release();
    this.stream = null;
    this.set("busy", t("dictation.transcribing"));
    const res = await api("/api/transcribe", { body: blob, type: blob.type }).catch(() => null);
    if (res?.status === 401) { this.set(""); return showPairing(); }
    const heard = res?.ok ? (await res.json()).text : "";
    this.set("", heard ? "" : t("dictation.nothing"));
    if (!heard) return;
    const t = $("text");
    const before = t.value.trim();
    t.value = before ? `${before} ${heard}` : heard;
    autosize();
    showSendReady();
    t.focus({ preventScroll: true });
  },
};

// Spoken conversation or dictation, as the parents set for this member in Nastavenia → Rodina.
function showVoiceButton(conversation) {
  state.conversation = Boolean(conversation);
  const b = $("voice-start");
  const label = t(state.conversation ? "voice.conversation" : "dictation.label");
  b.title = label;
  b.setAttribute("aria-label", label);
  b.querySelector("use").setAttribute("href", state.conversation ? "#i-wave" : "#i-mic");
}

$("voice-start").addEventListener("click", () => {
  if (state.busy) return;
  if (state.conversation) voice.start();
  else dictation.toggle();
});
$("voice-end").addEventListener("click", () => voice.stop());
$("voice-mute").addEventListener("click", () => {
  voice.muted = !voice.muted;
  $("voice-mute").setAttribute("aria-pressed", String(voice.muted));
  $("voice-mute").querySelector("use").setAttribute("href", voice.muted ? "#i-mic-off" : "#i-mic");
  if (voice.muted) {
    clearInterval(voice.timer);
    try { voice.media?.state === "recording" && voice.media.stop(); } catch { /* stopped */ }
    voice.show("muted", "");
  } else if (voice.state === "muted" || voice.state === "listening") {
    voice.listen();
  } else {
    voice.show(voice.state, t(voice.state === "speaking" ? "voice.speaking" : "voice.thinking"));
  }
});

/* ---------- Photos: sent with the next message; timetables among them are saved ---------- */

const MAX_PHOTOS = 6;
// The timetable's school days, as the Mac stores them; shown with the short day names.
const SCHOOL_DAYS = ["pondelok", "utorok", "streda", "stvrtok", "piatok"];
const schoolDay = (day) => tl("date.list.weekdaysShort")[SCHOOL_DAYS.indexOf(day)];
const editing = { found: null };

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

async function shrink(file, maxSide = 1600) {
  // Phone photos are 4–12 MB; text stays readable at this size and the upload is fast.
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
  return new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.readAsDataURL(blob);
  });
}

function renderAttachments() {
  const strip = $("attachments");
  strip.replaceChildren(...state.attachments.map((src, i) => {
    const thumb = document.createElement("div");
    thumb.className = "thumb";
    const img = document.createElement("img");
    img.src = src;
    img.alt = t("photos.altNumbered", { n: i + 1 });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.setAttribute("aria-label", t("photos.removeNumbered", { n: i + 1 }));
    remove.append(icon("close"));
    remove.addEventListener("click", () => { state.attachments.splice(i, 1); renderAttachments(); });
    thumb.append(img, remove);
    return thumb;
  }));
  strip.hidden = !state.attachments.length;
  showSendReady();
}

function clearAttachments() {
  state.attachments = [];
  renderAttachments();
}

$("camera").addEventListener("click", () => {
  $("photo-files").value = "";
  $("photo-files").click();
});

$("photo-files").addEventListener("change", async () => {
  const files = [...$("photo-files").files].slice(0, MAX_PHOTOS - state.attachments.length);
  if ($("photo-files").files.length > files.length) setStatus(t("photos.max", { count: MAX_PHOTOS }));
  for (const file of files) state.attachments.push(await shrink(file));
  renderAttachments();
  if (files.length) {
    setStatus(t("photos.askHint"));
    focusOnComputer($("text"));
  }
});

function timetableNotice(found) {
  // Zizi saved a timetable from a photo (or needs to know whose it is): say so in the chat.
  const el = bubble("zizi", "");
  el.classList.add("notice");
  const label = document.createElement("span");
  label.textContent = found.saved
    ? t("timetable.saved", { name: found.name })
    : t("timetable.whose");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "chip";
  button.textContent = t(found.saved ? "timetable.check" : "timetable.pickChild");
  button.addEventListener("click", () => openTimetable(found));
  el.append(icon("calendar"), label, button);
  state.history.push({ role: "zizi", text: label.textContent });
}

function openTimetable(found) {
  editing.found = found;
  $("timetable-who").replaceChildren(
    ...(found.saved ? [] : [new Option(t("common.choose"), "")]),
    ...found.members.map((m) => new Option(m.name, m.id, false, m.id === found.member)));
  $("timetable-status").textContent = "";
  renderTimetable(found.data);
  $("timetable").showModal();
}

function renderTimetable(data) {
  const days = SCHOOL_DAYS;
  const periods = Math.max(1, ...days.map((d) => (data.days[d] || []).length));
  const table = $("timetable-table");
  table.replaceChildren();
  const head = table.insertRow();
  head.append(document.createElement("th"));
  for (let i = 1; i <= periods; i += 1) {
    const th = document.createElement("th");
    th.textContent = t("timetable.period", { n: i });
    head.append(th);
  }
  for (const day of days) {
    const row = table.insertRow();
    const th = document.createElement("th");
    th.textContent = schoolDay(day);
    row.append(th);
    for (let i = 0; i < periods; i += 1) {
      const input = document.createElement("input");
      input.value = (data.days[day] || [])[i] || "";
      input.dataset.day = day;
      input.dataset.period = String(i);
      input.setAttribute("aria-label", t("timetable.cell", { day: schoolDay(day), n: i + 1 }));
      row.insertCell().append(input);
    }
  }
}

function editedTimetable() {
  const days = Object.fromEntries(SCHOOL_DAYS.map((d) => [d, []]));
  for (const input of $("timetable-table").querySelectorAll("input")) {
    days[input.dataset.day][Number(input.dataset.period)] = input.value.trim();
  }
  for (const d of Object.keys(days)) {
    while (days[d].length && !days[d][days[d].length - 1]) days[d].pop();   // free periods at the end
  }
  return { ...editing.found.data, days };
}

$("timetable-save").addEventListener("click", async () => {
  const member = Number($("timetable-who").value);
  if (!member) { $("timetable-status").textContent = t("timetable.pickOwner"); return; }
  const found = editing.found;
  const res = await api("/api/timetable/save", { json: {
    member, image: found.image, data: editedTimetable(),
    // Moved to another child: the copy saved under the first guess goes away.
    previous_member: found.saved && found.member !== member ? found.member : null } });
  if (!res.ok) { $("timetable-status").textContent = await errorText(res); return; }
  $("timetable").close();
  const name = $("timetable-who").selectedOptions[0]?.textContent;
  Object.assign(found, { saved: true, member, name, data: editedTimetable() });
  setStatus(t("timetable.done", { name }));
});

/* ---------- Pairing another device (parents) ---------- */

$("add-device").addEventListener("click", async () => {
  $("pairing-code").textContent = "";
  $("pairing-note").textContent = "";
  $("pairing-room").checked = false;
  const res = await api("/api/pairing/members");
  if (!res.ok) { setStatus(await errorText(res)); return; }
  const { members } = await res.json();
  $("pairing-who").replaceChildren(...members.map((m) => new Option(m.name, m.id)));
  $("pairing").showModal();
});

$("pairing-make").addEventListener("click", async () => {
  const res = await api("/api/pairing/code",
    { json: { member: Number($("pairing-who").value), room: $("pairing-room").checked } });
  if (!res.ok) { $("pairing-note").textContent = await errorText(res); return; }
  const { code, minutes } = await res.json();
  $("pairing-code").textContent = code;
  $("pairing-note").textContent = tp("pairing.note", minutes);
});

/* ---------- Settings (parents) ---------- */

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

function when(iso) {
  if (!iso) return "–";
  const d = new Date(iso);
  const time = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  return t("date.dayMonthTime", { day: d.getDate(), month: d.getMonth() + 1, time });
}

async function settingsCall(path, json, done) {
  $("settings-status").textContent = t("common.saving");
  const res = await api(path, { json });
  if (!res.ok) { $("settings-status").textContent = await errorText(res); return; }
  $("settings-status").textContent = done || t("common.saved");
  await loadSettings();
}

// The family's language and each member's own: what Zizi speaks, hears and writes.
function languageSelect(options, value, first) {
  return el("select", {},
    ...(first ? [new Option(first, "", false, !value)] : []),
    ...Object.entries(options).map(([code, name]) => new Option(name, code, false, code === value)));
}

async function languageChanged(json) {
  await settingsCall("/api/settings/language", json, t("settings.language.saved"));
  const me = await api("/api/me").then((r) => r.ok && r.json());
  if (me) await setLanguage(me.lang);
}

function renderFamily(members, language) {
  const familyLang = languageSelect(language.options, language.family);
  familyLang.ariaLabel = t("settings.language.family");
  familyLang.addEventListener("change", () => languageChanged({ family: familyLang.value }));
  const familyRow = el("div", { className: "row lang" },
    el("span", { className: "grow", textContent: t("settings.language.family") }), familyLang);
  const newName = el("input", { placeholder: t("settings.family.newName"), ariaLabel: t("settings.family.newName"), maxLength: 40 });
  const newRole = el("select", { ariaLabel: t("settings.family.newRole") },
    new Option(t("family.child"), "child"), new Option(t("family.parent"), "parent"));
  const newBorn = el("input", { type: "date", ariaLabel: t("settings.family.newBorn") });
  const newSave = el("button", { type: "button", className: "chip", textContent: t("settings.family.add") });
  newSave.addEventListener("click", () => settingsCall("/api/settings/member/add",
    { name: newName.value, role: newRole.value, birth_date: newBorn.value || null },
    t("settings.family.added", { name: newName.value.trim() })));
  const addRow = el("details", { className: "member-card add" },
    el("summary", {}, el("span", { className: "who", textContent: `+ ${t("settings.family.addTitle")}` })),
    el("div", { className: "fields" },
      el("label", {}, el("span", { textContent: t("settings.family.newName") }), newName),
      el("label", {}, el("span", { textContent: t("settings.family.newRole") }), newRole),
      el("label", {}, el("span", { textContent: t("settings.family.newBorn") }), newBorn)),
    el("div", { className: "card-actions" }, newSave));
  $("s-family").replaceChildren(familyRow, ...members.map((m) => {
    const nick = el("input", { value: m.display_name || "", placeholder: m.name, ariaLabel: t("settings.family.nick", { name: m.name }) });
    const born = el("input", { type: "date", value: m.birth_date || "", ariaLabel: t("settings.family.born", { name: m.name }) });
    const save = el("button", { type: "button", className: "chip", textContent: t("common.save") });
    save.addEventListener("click", () => settingsCall("/api/settings/member",
      { id: m.id, display_name: nick.value, birth_date: born.value || null }));
    const talk = el("input", { type: "checkbox", checked: Boolean(m.conversation) });
    talk.addEventListener("change", () => settingsCall("/api/settings/member",
      { id: m.id, conversation: talk.checked },
      t(talk.checked ? "settings.family.voiceOn" : "settings.family.dictationOnly", { name: m.name }))
      .then(() => api("/api/me")).then((r) => r.ok && r.json()).then((me) => me && showVoiceButton(me.conversation)));
    const talkRow = el("label", { className: "switch" }, talk,
      el("span", { className: "grow", textContent: t("settings.family.voiceSwitch") }));
    const ownLang = languageSelect(language.options, m.lang || "",
      t("settings.language.likeFamily", { lang: language.options[language.family] }));
    ownLang.ariaLabel = t("settings.language.member", { name: m.name });
    ownLang.addEventListener("change", () => languageChanged({ member_id: m.id, lang: ownLang.value }));
    const add = el("button", { type: "button", className: "chip quiet", textContent: t("settings.family.addContact") });
    const list = el("div", { className: "contacts" }, ...(m.contacts || []).map((c) => contactRow(m, c)));
    add.addEventListener("click", () => {
      list.append(contactRow(m, { kind: m.role === "parent" ? "mobile" : "school", label: "", value: "" }));
      list.lastChild.querySelector("input").focus();
    });
    const field = (text, input) => el("label", {}, el("span", { textContent: text }), input);
    const meta = [m.display_name, m.lang && language.options[m.lang]].filter(Boolean).join(" · ");
    // Folded by default so a big family stays one short list; one that was open stays open after a save.
    const card = el("details", { className: "member-card", open: openMembers.has(m.id) },
      el("summary", {},
        el("span", { className: "who" }, `${m.name} `, el("small", { textContent: m.relation || t(m.role === "parent" ? "family.parent" : "family.child") })),
        el("small", { className: "meta", textContent: meta })),
      el("div", { className: "fields" },
        field(t("settings.family.nickLabel"), nick),
        field(t("settings.family.bornLabel"), born),
        field(t("settings.language.own"), ownLang)),
      talkRow,
      el("div", { className: "card-actions" }, save),
      list, add);
    card.addEventListener("toggle", () => card.open ? openMembers.add(m.id) : openMembers.delete(m.id));
    return card;
  }), addRow);
}
const openMembers = new Set();

const CONTACT_KINDS = ["mobile", "email", "school", "work", "other"];
const contactKind = (kind) => t(`contact.${kind}.kind`);   // keys checked by tests/test_i18n.py
const contactHints = (kind) => [t(`contact.${kind}.labelHint`), t(`contact.${kind}.valueHint`)];

function contactRow(m, c) {
  const kind = el("select", { ariaLabel: t("contact.kindLabel", { name: m.name }) },
    ...CONTACT_KINDS.map((k) => new Option(contactKind(k), k, false, k === c.kind)));
  const label = el("input", { value: c.label || "", ariaLabel: t("contact.label"), className: "contact-label" });
  const value = el("input", { value: c.value || "", ariaLabel: t("contact.value"), className: "contact-value" });
  const hint = () => { [label.placeholder, value.placeholder] = contactHints(kind.value); };
  hint();
  kind.addEventListener("change", hint);
  const save = el("button", { type: "button", className: "chip", textContent: t("common.save") });
  save.addEventListener("click", () => settingsCall("/api/settings/contact",
    { id: c.id || null, member_id: m.id, kind: kind.value, label: label.value, value: value.value }));
  const row = el("div", { className: "row contact" }, kind, label, value, save);
  if (c.id) {
    const remove = el("button", { type: "button", className: "chip quiet", textContent: t("common.remove") });
    remove.addEventListener("click", () => {
      if (confirm(t("contact.removeConfirm", { value: c.value, name: m.name }))) {
        settingsCall("/api/settings/contact/archive", { id: c.id }, t("contact.removed"));
      }
    });
    row.append(remove);
  }
  return row;
}

function renderDevices(devices) {
  $("s-devices").replaceChildren(...devices.map((d) => {
    const out = el("button", { type: "button", className: "chip quiet", textContent: t("devices.logout") });
    out.addEventListener("click", () => {
      if (confirm(t("devices.logoutConfirm", { name: d.name, member: d.member }))) {
        settingsCall("/api/settings/device/revoke", { public_id: d.public_id }, t("devices.loggedOut"));
      }
    });
    return el("div", { className: "row" },
      el("span", { className: "grow" }, `${t(d.assurance === "high" ? "devices.row" : "devices.rowShared", { name: d.name, member: d.member })} `,
        el("small", { textContent: t("devices.lastSeen", { when: when(d.last_seen_at) }) })), out);
  }));
}

// Schools with a login per child (Bakaláři, Librus, …): the same section for each. A platform that
// asks for a second code (SMS, e-mail) gets it once: the field appears, the same login is sent again.
const SCHOOL_SYSTEMS = { bakalari: "Bakaláři", librus: "Librus", webuntis: "WebUntis", kreta: "KRÉTA", ipasen: "iPasen",
  adservio: "Adservio", roble: "Roble", didup: "DidUP", classeviva: "ClasseViva", somtoday: "Somtoday", magister: "Magister", parro: "Parro",
  nzua: "NZ.UA", lopolis: "LoPolis", easistent: "eAsistent" };
const schoolPending = {};

function schoolCodeShown(system, shown) {
  const code = $(`s-${system}-code`);
  if (!code) return;
  code.closest("label").hidden = !shown;
  code.value = "";
  if (shown) code.focus();
  else delete schoolPending[system];
}

function renderSchoolAccounts(system, b, members) {
  $(`s-${system}-state`).textContent = b.accounts.length
    ? t("bakalari.state", { status: b.status || t("edupage.never") }) : t("bakalari.off", { system: SCHOOL_SYSTEMS[system] });
  $(`s-${system}-accounts`).replaceChildren(...b.accounts.map((a) => {
    const remove = el("button", { type: "button", className: "chip quiet", textContent: t("common.remove") });
    remove.addEventListener("click", () => {
      if (confirm(t("bakalari.removeConfirm", { system: SCHOOL_SYSTEMS[system], child: a.child, school: a.school || a.url }))) {
        settingsCall(`/api/settings/school/${system}/remove`, { id: a.id }, t("bakalari.removed"));
      }
    });
    return el("div", { className: "row" },
      el("span", { className: "grow" }, `${a.child} `, el("small", { textContent: [a.school || a.url, a.class, a.username].filter(Boolean).join(" · ") })),
      remove);
  }));
  $(`s-${system}-child`).replaceChildren(...members.filter((m) => m.role === "child")
    .map((m) => new Option(m.display_name || m.name, m.id)));
  $(`s-${system}-pass`).value = "";
  schoolCodeShown(system, false);
}

for (const system of Object.keys(SCHOOL_SYSTEMS)) {
  $(`s-${system}-add`).addEventListener("click", async () => {
    $("settings-status").textContent = t("common.saving");
    const res = await api(`/api/settings/school/${system}`, { json: {
      url: $(`s-${system}-url`)?.value, username: $(`s-${system}-user`).value, password: $(`s-${system}-pass`).value,
      member_id: Number($(`s-${system}-child`).value), code: $(`s-${system}-code`)?.value, pending: schoolPending[system] } });
    if (!res.ok) { $("settings-status").textContent = await errorText(res); return; }
    const data = await res.json();
    if (data.code_needed) {
      schoolCodeShown(system, true);
      schoolPending[system] = data.pending;
      $("settings-status").textContent = t("school.codeNeeded", { system: SCHOOL_SYSTEMS[system], where: data.message ? ` (${data.message})` : "" });
      return;
    }
    $("settings-status").textContent = t("bakalari.added", { system: SCHOOL_SYSTEMS[system] });
    await loadSettings();
  });
  $(`s-${system}-sync`).addEventListener("click", async () => {
    $("settings-status").textContent = t("bakalari.syncing", { system: SCHOOL_SYSTEMS[system] });
    const res = await api(`/api/settings/school/${system}/sync`, { json: {} });
    $("settings-status").textContent = res.ok ? tp("edupage.synced", (await res.json()).new) : await errorText(res);
    await loadSettings();
  });
}

// The family's own country's school systems, EduPage (used in many countries) and any already
// connected stay in sight; the other countries' wait under one "other countries" section.
function placeSchools(country, edupage, accounts) {
  const group = $("s-group-school");
  const more = $("s-school-more");
  const list = $("s-school-more-list");
  let hidden = 0;
  for (const box of group.querySelectorAll("details[data-system]")) {
    const system = box.dataset.system;
    const connected = system === "edupage" ? edupage.password_set : Boolean(accounts[system]?.accounts.length);
    const countries = box.dataset.country.split(" ");
    const own = !country || countries.includes("*") || countries.includes(country) || connected;
    if (own) more.before(box);
    else { list.append(box); hidden += 1; }
  }
  more.hidden = !hidden;
}

function renderEdupage(e) {
  $("s-edupage-disclaimer").textContent = e.disclaimer;
  $("s-edupage-state").textContent = e.password_set
    ? t("edupage.state", { user: e.username, status: e.status || t("edupage.never") })
    : t("edupage.off");
  $("s-edupage-user").value = "";
  $("s-edupage-user").placeholder = e.username || t("edupage.userPlaceholder");
  $("s-edupage-pass").value = "";
  $("s-edupage-links").replaceChildren(...e.links.map((l) =>
    el("div", { className: "row" }, el("span", { className: "grow", textContent: l.child }),
      el("small", { textContent: `${l.school}.edupage.org · ${l.class_name || ""}` }))));
}

function renderKnowledge(k, w) {
  $("s-knowledge").replaceChildren(
    ...wikiRows(w || { chosen: {}, files: {}, downloading: {} }, k),
    el("div", { className: "row" }, el("span", { className: "grow", textContent: t("knowledge.collections") }),
      el("small", { textContent: [tp("knowledge.ready", k.collections.length),
        k.downloading.length && tp("knowledge.downloading", k.downloading.length)].filter(Boolean).join(", ") })),
    el("div", { className: "row" }, el("span", { className: "grow", textContent: t("knowledge.freeSpace") }),
      el("small", { textContent: t("knowledge.gb", { gb: k.free_gb }) })));
}

// Offline Wikipedia in any language Kiwix publishes, as many as the disk holds.
const langName = (code) => {
  try { return new Intl.DisplayNames([i18n.lang], { type: "language" }).of(code) || code; } catch { return code; }
};

const wikiSize = (f) => ({ maxi: t("wiki.maxi"), nopic: t("wiki.nopic"), mini: t("wiki.mini") })[f] || f;

function wikiRows(w) {
  const rows = [el("p", { className: "hint", textContent: t("wiki.hint") })];
  for (const [lang, size] of Object.entries(w.chosen)) {
    const file = w.files[lang];
    const month = file?.match(/\d{4}-\d{2}/)?.[0];
    const sameSize = file && file.includes(`_${size}_`);
    let status = sameSize ? t("wiki.ready", { month }) : t("wiki.waiting");
    if (w.downloading[lang]) status = t("wiki.downloadingGb", { gb: (w.downloading[lang] / 1024 ** 3).toFixed(1) });
    else if (file && !sameSize) status = `${t("wiki.ready", { month })} · ${t("wiki.waiting")}`;
    const remove = make("button", "chip quiet", t("wiki.remove"));
    remove.addEventListener("click", () => {
      if (confirm(t("wiki.removeConfirm", { lang: langName(lang) }))) settingsCall("/api/settings/wiki/remove", { lang });
    });
    rows.push(el("div", { className: "row" },
      el("span", { className: "grow", textContent: `${langName(lang)} (${lang}) · ${wikiSize(size)}` }),
      el("small", { textContent: status }), remove));
  }
  const pick = el("select", { ariaLabel: t("wiki.language") }, new Option(t("wiki.choose"), ""));
  const size = el("select", { ariaLabel: t("wiki.size") });
  const add = make("button", "primary", t("wiki.add"));
  let sizes = {};
  const fillSizes = () => size.replaceChildren(...Object.entries(sizes[pick.value] || {})
    .sort(([a], [b]) => ["maxi", "nopic", "mini"].indexOf(a) - ["maxi", "nopic", "mini"].indexOf(b))
    .map(([flavour, bytes]) => new Option(`${wikiSize(flavour)} · ${bytes.replace(/([KMG])$/, " $1B")}`, flavour)));
  pick.addEventListener("focus", async () => {
    if (pick.options.length > 1) return;
    pick.options[0].text = t("wiki.loading");
    const res = await api("/api/settings/wiki/available");
    if (!res.ok) { pick.options[0].text = t("wiki.choose"); $("settings-status").textContent = await errorText(res); return; }
    sizes = (await res.json()).languages;
    pick.options[0].text = t("wiki.choose");
    pick.append(...Object.keys(sizes).map((code) => [code, langName(code)])
      .sort((a, b) => a[1].localeCompare(b[1], i18n.lang))
      .map(([code, name]) => new Option(`${name} (${code})`, code)));
  }, { once: false });
  pick.addEventListener("change", fillSizes);
  add.addEventListener("click", () => {
    if (pick.value && size.value) settingsCall("/api/settings/wiki", { lang: pick.value, size: size.value }, t("wiki.started"));
  });
  rows.push(el("div", { className: "wiki-add" }, pick, size, add));
  return rows;
}

function renderSystem(s) {
  const names = { hermes: t("system.hermes"), ollama: t("system.ollama"), wikipedia: t("knowledge.wikipedia") };
  $("s-system").replaceChildren(
    el("div", { className: "row" }, el("span", { className: "grow", textContent: t("system.version") }), el("small", { textContent: s.version })),
    ...Object.entries(s.services).map(([key, up]) => el("div", { className: "row" },
      el("span", { className: `dot${up ? " on" : ""}` }), el("span", { className: "grow", textContent: names[key] || key }),
      el("small", { textContent: t(up ? "system.up" : "system.down") }))),
    ...updateRows(s.update));
}

// Updates from GitHub: shown when a newer Zizi is out; a parent decides when to update.
function updateRows(u) {
  if (!u || u.error === "no-source") return [];
  const state = u.behind ? t("update.available", { count: u.behind }) : u.error ? t("update.offline") : t("update.current");
  const check = make("button", "chip quiet", t("update.check"));
  check.addEventListener("click", () => settingsCall("/api/settings/update/check", {}, t("update.checked")));
  const rows = [el("div", { className: "row" }, el("span", { className: "grow", textContent: state }), check)];
  if (u.behind) {
    rows.push(el("ul", { className: "hint" }, ...u.changes.map((c) => el("li", { textContent: c }))));
    const go = make("button", "primary", t("update.apply"));
    go.addEventListener("click", async () => {
      if (!confirm(t("update.confirm"))) return;
      go.disabled = true;
      $("settings-status").textContent = t("update.running");
      const res = await api("/api/settings/update/apply", { json: {} });
      if (!res.ok) { $("settings-status").textContent = await errorText(res); go.disabled = false; return; }
      $("settings-status").textContent = (await res.json()).message;
      setTimeout(() => location.reload(), 20000);
    });
    rows.push(el("div", { className: "sheet-actions left" }, go));
  }
  return rows;
}

// The address the family opens Zizi at, on top of Settings so a parent can read it out or send it.
function renderAddress(a) {
  const url = a.address ? `https://${a.address}` : location.origin;
  const copy = el("button", { type: "button", className: "chip", textContent: t("settings.address.copy") });
  copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(url); $("settings-status").textContent = t("settings.address.copied"); }
    catch { getSelection().selectAllChildren(link); }
  });
  const actions = [copy];
  if (navigator.share) {
    const share = el("button", { type: "button", className: "chip quiet", textContent: t("settings.address.share") });
    share.addEventListener("click", () => navigator.share({ title: "Zizi", url }).catch(() => {}));
    actions.push(share);
  }
  const link = el("a", { href: url, className: "address-url", textContent: url.replace(/^https:\/\//, ""), target: "_blank", rel: "noopener" });
  $("s-address").replaceChildren(
    el("small", { textContent: t("settings.address.title") }), link,
    el("div", { className: "address-actions" }, ...actions),
    el("p", { className: "hint", textContent: t("settings.address.hint") }));
}

function renderAccess(a) {
  const text = !a.zizifamily ? "access.ownDomain" : !a.outside ? "access.off" : a.connected ? "access.on" : "access.relayDown";
  $("s-access").textContent = t(text);
  $("s-access-rows").replaceChildren(
    el("div", { className: "row" }, el("span", { className: "grow", textContent: t("access.address") }),
      el("small", { textContent: a.address || "–" })),
    ...(a.zizifamily ? [el("div", { className: "row" }, el("span", { className: `dot${a.connected ? " on" : ""}` }),
      el("span", { className: "grow", textContent: t("access.relay") }),
      el("small", { textContent: t(a.connected ? "access.connected" : a.outside ? "access.unavailable" : "access.unused") }))] : []));
}

async function holidayRegions(country, chosen) {
  const label = $("s-hol-region-label"), select = $("s-hol-region");
  label.hidden = true;
  select.replaceChildren();
  if (!country) return;
  const res = await api(`/api/settings/holidays/regions?country=${encodeURIComponent(country)}`).catch(() => null);
  const regions = res?.ok ? (await res.json()).regions : [];
  if (!regions.length) return;
  select.replaceChildren(...regions.map((r) => el("option", { value: r.code, textContent: r.name, selected: r.code === chosen })));
  label.hidden = false;
}

async function renderHolidays(h) {
  $("s-hol-state").textContent = h.country
    ? t(h.synced ? "holidays.stateSynced" : "holidays.state",
      { count: h.count, date: h.synced && h.synced.split("-").reverse().join("/") })
    : "";
  const select = $("s-hol-country");
  if (select.options.length < 2) {
    const res = await api("/api/settings/holidays/countries").catch(() => null);
    const countries = res?.ok ? (await res.json()).countries : [];
    select.append(...countries.map((c) => el("option", { value: c.code, textContent: c.name })));
  }
  select.value = h.country;
  await holidayRegions(h.country, h.region);
}

$("s-hol-country").addEventListener("change", () => holidayRegions($("s-hol-country").value, ""));
$("s-hol-save").addEventListener("click", () => {
  const country = $("s-hol-country").value;
  settingsCall("/api/settings/holidays", { country, region: $("s-hol-region-label").hidden ? "" : $("s-hol-region").value },
    t(country ? "holidays.saved" : "holidays.off"));
});

function renderBackup(b) {
  $("s-backup-target").value = b.target;
  $("s-backup-keep").value = b.keep;
  $("s-backup-hour").value = b.hour;
  $("s-backup-disks").replaceChildren(...b.disks.map((d) => el("option", { value: d })));
  const [state, day, time] = (b.last || "").split(" ");
  $("s-backup-state").textContent = !b.target ? t("backup.off")
    : state === "ok" ? t("backup.ok", { date: day.split("-").reverse().join("/"), time, count: b.count })
    : state === "error" ? t("backup.error", { message: b.last.split(" ").slice(3).join(" ") })
    : t("backup.waiting", { hour: b.hour });
}

$("s-backup-save").addEventListener("click", () => settingsCall("/api/settings/backup",
  { target: $("s-backup-target").value, keep: Number($("s-backup-keep").value), hour: Number($("s-backup-hour").value) }));
$("s-backup-now").addEventListener("click", () => settingsCall("/api/settings/backup/now", {}, t("backup.done")));

// Home Assistant: address and token, then the thermostats it knows, each with a room name.
let hassRooms = {};
async function loadHass() {
  const res = await api("/api/settings/hass").catch(() => null);
  if (!res?.ok) return;
  const h = await res.json();
  hassRooms = h.rooms;
  $("s-hass-url").value = h.url;
  $("s-hass-token").placeholder = h.token_set ? t("hass.tokenSaved") : "";
  $("s-hass-rooms").replaceChildren();
  $("s-hass-save").hidden = true;
  const count = Object.keys(h.rooms).length;
  $("s-hass-state").textContent = count ? t("hass.connected", { count, rooms: Object.keys(h.rooms).join(", ") }) : t("hass.off");
}

$("s-hass-find").addEventListener("click", async () => {
  $("s-hass-state").textContent = t("hass.finding");
  const res = await api("/api/settings/hass/discover", { json: { url: $("s-hass-url").value, token: $("s-hass-token").value } });
  if (!res.ok) { $("s-hass-state").textContent = await errorText(res); return; }
  const found = (await res.json()).thermostats;
  const chosen = Object.fromEntries(Object.entries(hassRooms).map(([room, entity]) => [entity, room]));
  $("s-hass-rooms").replaceChildren(...found.map((th) => {
    const use = el("input", { type: "checkbox", checked: !Object.keys(hassRooms).length || th.entity in chosen });
    const room = el("input", { value: chosen[th.entity] || th.name, className: "grow" });
    room.dataset.entity = th.entity;
    use.dataset.entity = th.entity;
    return el("label", { className: "row" }, use, room,
      el("small", { textContent: th.current != null ? `${th.current} °C` : "" }));
  }));
  $("s-hass-state").textContent = found.length ? t("hass.found", { count: found.length }) : t("hass.none");
  $("s-hass-save").hidden = !found.length;
});

$("s-hass-save").addEventListener("click", async () => {
  const rooms = {};
  for (const room of $("s-hass-rooms").querySelectorAll("input[data-entity]:not([type=checkbox])")) {
    const use = $("s-hass-rooms").querySelector(`input[type=checkbox][data-entity="${room.dataset.entity}"]`);
    if (use.checked && room.value.trim()) rooms[room.value.trim()] = room.dataset.entity;
  }
  $("settings-status").textContent = t("common.saving");
  const res = await api("/api/settings/hass", { json: { url: $("s-hass-url").value, token: $("s-hass-token").value, rooms } });
  if (!res.ok) { $("settings-status").textContent = await errorText(res); return; }
  $("s-hass-token").value = "";
  $("settings-status").textContent = t("common.saved");
  await loadHass();
});

async function loadSettings() {
  const res = await api("/api/settings");
  if (!res.ok) { $("settings-status").textContent = await errorText(res); return; }
  const data = await res.json();
  renderFamily(data.members, data.language);
  renderDevices(data.devices);
  renderEdupage(data.edupage);
  for (const [system, state] of Object.entries(data.school_accounts)) renderSchoolAccounts(system, state, data.members);
  placeSchools(data.country, data.edupage, data.school_accounts);
  $("s-home").value = data.home;
  renderAccess(data.access);
  renderAddress(data.access);
  renderHolidays(data.holidays);
  renderBackup(data.backup);
  loadHass();
  $("s-voice").value = data.voice;
  renderVoices(data.voices);
  loadSpeaker();
  renderNotify(data.notify, data.push_devices, data.members);
  $("s-web-from").value = data.web.from_age;
  $("s-web-pages").value = data.web.pages_from_age;
  renderKnowledge(data.knowledge, data.wiki);
  renderSystem(data.system);
}

$("open-settings").addEventListener("click", async () => {
  $("settings-status").textContent = "";
  $("settings").showModal();
  await loadSettings();
});

$("s-edupage-save").addEventListener("click", () => settingsCall("/api/settings/edupage",
  { username: $("s-edupage-user").value, password: $("s-edupage-pass").value },
  t("edupage.saved")));

$("s-edupage-sync").addEventListener("click", async () => {
  $("settings-status").textContent = t("edupage.syncing");
  const res = await api("/api/settings/edupage/sync", { json: {} });
  $("settings-status").textContent = res.ok
    ? tp("edupage.synced", (await res.json()).new) : await errorText(res);
  await loadSettings();
});

$("s-edupage-forget").addEventListener("click", () => {
  if (confirm(t("edupage.forgetConfirm"))) {
    settingsCall("/api/settings/edupage/forget", {}, t("edupage.forgotten"));
  }
});

$("s-home-save").addEventListener("click", () => settingsCall("/api/settings/home", { place: $("s-home").value }));
$("s-voice-save").addEventListener("click", () => {
  const voices = Object.fromEntries([...$("s-voices").querySelectorAll("select")].map((sel) => [sel.dataset.lang, sel.value]));
  settingsCall("/api/settings/voice", { engine: $("s-voice").value, voices });
});

// One Piper voice per language the family speaks; a parent can listen before saving.
function renderVoices(voices) {
  const box = $("s-voices");
  box.replaceChildren(...voices.map((v) => {
    const select = el("select", { ariaLabel: v.name },
      ...v.options.map((o) => {
        const name = o.id.split("-")[1].replace(/_/g, " ");
        const label = `${name[0].toUpperCase()}${name.slice(1)} · ${t(o.gender === "f" ? "voiceSettings.female" : "voiceSettings.male")} · ${o.accent}${o.id.endsWith("-high") ? " · HQ" : ""}`;
        return new Option(label, o.id, false, o.id === v.chosen);
      }));
    select.dataset.lang = v.lang;
    const listen = el("button", { type: "button" }, t("voiceSettings.listen"));
    listen.addEventListener("click", async () => {
      $("settings-status").textContent = t("voiceSettings.preparing");
      const res = await api("/api/settings/voice/preview", { json: { lang: v.lang, voice: select.value } });
      if (!res.ok) { $("settings-status").textContent = await errorText(res); return; }
      $("settings-status").textContent = "";
      new Audio(URL.createObjectURL(await res.blob())).play();
    });
    return el("div", { className: "voice-row" }, el("span", {}, v.name), select, listen);
  }));
}

/* ---------- Speaker check: the parent's voice fingerprint, made from a few read sentences ---------- */

const SPEAKER_SENTENCES = ["speaker.sentMorning", "speaker.sentCalendar", "speaker.sentHeating",
  "speaker.sentSchool", "speaker.sentStory"];
const SPEAKER_ERRORS = { too_short: "speaker.errTooShort", unclear: "speaker.errUnclear", empty: "speaker.errUnclear",
  inconsistent: "speaker.errInconsistent", few: "speaker.errFew", failed: "speaker.errFailed",
  model_missing: "speaker.modelMissing" };
const SPEAKER_VERDICTS = { match: "speaker.match", mismatch: "speaker.mismatch", unclear: "speaker.unclear" };
const SPEAKER_MAX_MS = 12000;

const enrollment = { step: 0, total: 0, stream: null, media: null, timer: null };

async function speakerError(res) {
  try {
    const code = (await res.json()).code;
    return SPEAKER_ERRORS[code] ? t(SPEAKER_ERRORS[code]) : t("speaker.errFailed");
  } catch { return t("speaker.errFailed"); }
}

function renderSpeaker(s) {
  const enrolling = !$("s-speaker-enroll").hidden;
  $("s-speaker-state").textContent = s.downloading ? t("speaker.downloading") : !s.available ? t("speaker.modelMissing")
    : s.enrolled ? t("speaker.on", { count: s.enrolled.samples, date: when(s.enrolled.updated_at) })
    : t("speaker.off");
  const recent = (s.recent || []).map((r) => `${t(SPEAKER_VERDICTS[r.verdict])}${r.score != null ? ` ${r.score.toFixed(2)}` : ""}`);
  $("s-speaker-recent").textContent = s.enrolled && recent.length ? t("speaker.recent", { list: recent.join(" · ") }) : "";
  $("s-speaker-actions").hidden = enrolling;
  $("s-speaker-record").hidden = !s.available;
  $("s-speaker-record").textContent = t(s.enrolled ? "speaker.again" : "speaker.record");
  $("s-speaker-delete").hidden = !s.enrolled;
  $("s-speaker-download").hidden = s.available || s.downloading;
  enrollment.total = s.sentences || SPEAKER_SENTENCES.length;
}

async function loadSpeaker() {
  const res = await api("/api/settings/speaker").catch(() => null);
  if (res?.ok) renderSpeaker(await res.json());
}

function showEnrollStep() {
  $("s-speaker-step").textContent = t("speaker.read", { n: enrollment.step + 1, total: enrollment.total });
  $("s-speaker-sentence").textContent = t(SPEAKER_SENTENCES[enrollment.step % SPEAKER_SENTENCES.length]);
  $("s-speaker-rec").textContent = t("speaker.start");
}

function stopEnrollMic() {
  clearTimeout(enrollment.timer);
  if (enrollment.stream) mic.release();
  enrollment.stream = null;
}

function endEnrollment() {
  try { enrollment.media?.state === "recording" && enrollment.media.stop(); } catch { /* already stopped */ }
  enrollment.media = null;
  stopEnrollMic();
  $("s-speaker-enroll").hidden = true;
  $("s-speaker-actions").hidden = false;
}

$("s-speaker-record").addEventListener("click", () => {
  enrollment.step = 0;
  $("s-speaker-enroll").hidden = false;
  $("s-speaker-actions").hidden = true;
  $("settings-status").textContent = "";
  showEnrollStep();
});

$("s-speaker-cancel").addEventListener("click", () => { endEnrollment(); loadSpeaker(); });

$("s-speaker-rec").addEventListener("click", async () => {
  if (enrollment.media) { enrollment.media.stop(); return; }   // "Done" for this sentence
  if (!window.isSecureContext || !navigator.mediaDevices) { $("settings-status").textContent = t("dictation.needsHttps"); return; }
  try {
    enrollment.stream = await mic.open();   // the same microphone as a voice turn
  } catch {
    $("settings-status").textContent = t("dictation.noMic");
    return;
  }
  const type = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm"].find((ty) => MediaRecorder.isTypeSupported(ty));
  const media = new MediaRecorder(enrollment.stream, type ? { mimeType: type } : {});
  const chunks = [];
  media.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  const done = new Promise((resolve) => { media.onstop = () => resolve(new Blob(chunks, { type: media.mimeType })); });
  media.start();
  enrollment.media = media;
  enrollment.timer = setTimeout(() => media.state === "recording" && media.stop(), SPEAKER_MAX_MS);
  $("s-speaker-rec").textContent = t("speaker.stop");
  $("settings-status").textContent = t("speaker.recording");
  const blob = await done;
  stopEnrollMic();
  if (enrollment.media !== media) return;   // cancelled
  enrollment.media = null;
  $("settings-status").textContent = t("speaker.processing");
  // The recording goes to this Mac only, which keeps its fingerprint and throws the sound away.
  const first = enrollment.step === 0 ? "?first=1" : "";
  const res = await api(`/api/settings/speaker/sample${first}`, { body: blob, type: blob.type }).catch(() => null);
  if (!res?.ok) {
    $("settings-status").textContent = res ? await speakerError(res) : t("speaker.errFailed");
    showEnrollStep();
    return;
  }
  enrollment.step += 1;
  if (enrollment.step < enrollment.total) {
    $("settings-status").textContent = "";
    showEnrollStep();
    return;
  }
  $("settings-status").textContent = t("speaker.saving");
  const saved = await api("/api/settings/speaker/finish", { json: {} }).catch(() => null);
  endEnrollment();
  $("settings-status").textContent = saved?.ok ? t("speaker.saved") : saved ? await speakerError(saved) : t("speaker.errFailed");
  await loadSpeaker();
});

$("s-speaker-download").addEventListener("click", async () => {
  const res = await api("/api/settings/speaker/download", { json: {} });
  if (!res.ok) { $("settings-status").textContent = await errorText(res); return; }
  renderSpeaker(await res.json());
  for (let i = 0; i < 60; i += 1) {   // a minute or two on a home connection
    await sleep(3000);
    const now = await api("/api/settings/speaker").catch(() => null);
    if (!now?.ok) return;
    const st = await now.json();
    renderSpeaker(st);
    if (!st.downloading) return;
  }
});

$("s-speaker-delete").addEventListener("click", async () => {
  if (!confirm(t("speaker.deleteConfirm"))) return;
  const res = await api("/api/settings/speaker/delete", { json: {} });
  $("settings-status").textContent = res.ok ? t("speaker.deleted") : await errorText(res);
  await loadSpeaker();
});

/* ---------- The family's own Claude: changes to Zizi made with Claude Code, applied by a parent ---------- */

async function loadClaude() {
  const box = $("s-claude");
  box.replaceChildren(el("p", { className: "hint", textContent: t("common.loading") }));
  const res = await api("/api/settings/claude");
  if (!res.ok) { box.replaceChildren(el("p", { className: "hint", textContent: await errorText(res) })); return; }
  const c = await res.json();
  const parts = [el("p", { className: "hint", textContent: t("claude.about") })];
  if (!c.installed) {
    parts.push(el("p", { className: "hint", textContent: t("claude.install") }),
      el("a", { href: "https://code.claude.com/docs/en/setup", target: "_blank", rel: "noopener",
        textContent: t("claude.installLink") }));
  } else if (!c.signed_in) {
    parts.push(el("p", { className: "hint", textContent: t("claude.signIn") }),
      el("pre", { className: "cmd", textContent: `cd ${c.folder}\nclaude` }));
  }
  const on = el("input", { type: "checkbox", checked: c.enabled, disabled: !c.installed });
  on.addEventListener("change", async () => {
    const r = await api("/api/settings/claude", { json: { enabled: on.checked } });
    $("settings-status").textContent = r.ok ? t(on.checked ? "claude.onSoon" : "claude.off") : await errorText(r);
  });
  parts.push(el("label", { className: "row switch" }, on, el("span", { className: "grow", textContent: t("claude.switch") })));
  if (c.enabled && c.signed_in) {
    parts.push(el("p", { className: "hint", textContent: t(c.running ? "claude.running" : "claude.starting") }));
  }
  parts.push(el("h3", { textContent: t("claude.changes") }));
  if (!c.changes.length) parts.push(el("p", { className: "hint", textContent: t("claude.noChanges") }));
  for (const change of c.changes) parts.push(claudeChange(change));
  if (c.applied.length) {
    parts.push(el("h3", { textContent: t("share.applied") }));
    for (const change of c.applied) parts.push(appliedChange(change));
  }
  box.replaceChildren(...parts);
}

// An applied change, shared with the community after a check for anything of the family's.
function appliedChange(change) {
  const panel = el("div", { className: "share" });
  const action = change.shared
    ? el("a", { href: change.shared, target: "_blank", rel: "noopener", className: "chip quiet", textContent: t("share.done") })
    : el("button", { type: "button", className: "chip", textContent: t("share.button") });
  if (!change.shared) action.addEventListener("click", () => openShare(change, panel, action));
  return el("div", { className: "member" },
    el("div", { className: "row" }, el("strong", { className: "grow", textContent: change.title }),
      el("small", { textContent: change.date }), action),
    panel);
}

async function openShare(change, panel, button) {
  button.disabled = true;
  panel.replaceChildren(el("p", { className: "hint", textContent: t("share.checking") }));
  const res = await api("/api/settings/claude/share/preview", { json: { commit: change.commit } });
  if (!res.ok) { panel.replaceChildren(el("p", { className: "hint", textContent: await errorText(res) })); button.disabled = false; return; }
  const p = await res.json();
  const title = el("input", { value: p.title });
  const description = el("textarea", { rows: 5, value: p.description });
  const consent = el("input", { type: "checkbox" });
  const send = el("button", { type: "button", className: "primary", textContent: t("share.send"), disabled: true });
  const blocked = p.problems.length > 0 || p.too_big;
  consent.addEventListener("change", () => { send.disabled = blocked || !consent.checked; });
  send.addEventListener("click", async () => {
    send.disabled = true;
    $("settings-status").textContent = t("share.sending");
    const r = await api("/api/settings/claude/share", { json: { commit: change.commit, title: title.value,
      description: description.value, consent: consent.checked } });
    if (!r.ok) { $("settings-status").textContent = await errorText(r); send.disabled = false; return; }
    $("settings-status").textContent = t("share.thanks");
    loadClaude();
  });
  panel.replaceChildren(
    el("p", { className: "hint", textContent: t("share.what") }),
    el("label", { textContent: t("share.title") }, title),
    el("label", { textContent: t("share.description") }, description),
    p.problems.length
      ? el("div", { className: "share-problems" }, el("strong", { textContent: t("share.problems") }),
        el("ul", {}, ...p.problems.map((x) => el("li", { textContent: x }))), el("p", { textContent: t("share.problemsHint") }))
      : el("p", { className: "hint", textContent: p.too_big ? t("share.tooBig") : t("share.clean") }),
    el("details", {}, el("summary", { textContent: t("share.diff") }), el("pre", { className: "cmd share-diff", textContent: p.diff })),
    el("label", { className: "row switch" }, consent, el("span", { className: "grow", textContent: t("share.consent") })),
    el("div", { className: "sheet-actions left" }, send));
}

function claudeChange(change) {
  const apply = el("button", { type: "button", className: "chip", textContent: t("claude.apply"),
    disabled: change.unfinished || !change.commits.length });
  const aside = el("button", { type: "button", className: "chip quiet", textContent: t("claude.setAside") });
  const act = async (action, button) => {
    if (action === "set_aside" && !confirm(t("claude.setAsideConfirm"))) return;
    apply.disabled = aside.disabled = true;
    $("settings-status").textContent = t(action === "apply" ? "claude.testing" : "common.saving");
    const res = await api("/api/settings/claude/change", { json: { branch: change.branch, action } });
    if (!res.ok) {
      $("settings-status").textContent = await errorText(res);
      aside.disabled = false; apply.disabled = change.unfinished;
      return;
    }
    $("settings-status").textContent = (await res.json()).message;
    if (action === "apply") {   // Zizi restarts with the change; come back once it answers again
      $("settings-status").textContent += " " + t("claude.restarting");
      setTimeout(() => location.reload(), 15000);
    } else {
      loadClaude();
    }
  };
  apply.addEventListener("click", () => act("apply", apply));
  aside.addEventListener("click", () => act("set_aside", aside));
  return el("div", { className: "member" },
    el("div", { className: "row" }, el("strong", { className: "grow", textContent: change.branch }), apply, aside),
    change.unfinished ? el("p", { className: "hint", textContent: t("claude.unfinished") }) : null,
    el("ul", {}, ...change.commits.map((line) => el("li", { textContent: line.replace(/^\S+ /, "") }))));
}

$("s-claude-box").addEventListener("toggle", () => { if ($("s-claude-box").open) loadClaude(); });

$("s-web-save").addEventListener("click", () => settingsCall("/api/settings/web",
  { from_age: Number($("s-web-from").value), pages_from_age: Number($("s-web-pages").value) }));


/* ---------- Family calendar ---------- */

// Month names on their own ("december 2026") and in a date ("15. decembra"); Monday first.
const monthName = (m) => tl("date.list.months")[m];
const monthOf = (m) => tl("date.list.monthsOf")[m];

const calendar = {
  open: false,
  view: store.get("zizi.calView", "month"),   // week | month | year
  anchor: new Date(),                           // a day inside the period shown
  data: { events: [], members: [], can_add: false, kinds: {} },
  editing: null,
};

const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const fromIso = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
const weekday = (d) => (d.getDay() + 6) % 7;   // Monday first

// The chat, the calendar or the house guide.
function showView(view) {
  calendar.open = view === "calendar";
  house.open = view === "home";
  noticesOpen = view === "notices";
  document.querySelector(".main").hidden = view !== "chat";
  $("calendar-view").hidden = view !== "calendar";
  $("home-view").hidden = view !== "home";
  $("notices-view").hidden = view !== "notices";
  $("nav-calendar").classList.toggle("current", view === "calendar");
  $("nav-home").classList.toggle("current", view === "home");
  $("nav-notices").classList.toggle("current", view === "notices");
  if (view !== "chat") {
    speaker.stop();
    if (!wide()) setSidebar(false);
  }
  if (view === "calendar") loadCalendar();
  if (view === "home") loadHome();
  if (view === "notices") loadNotices();
  renderChats();
}

function showCalendar(open) { showView(open ? "calendar" : "chat"); }

$("nav-calendar").addEventListener("click", () => showCalendar(true));
$("cal-close").addEventListener("click", () => showCalendar(false));
$("cal-side-open").addEventListener("click", () => setSidebar(true));
$("cal-prev").addEventListener("click", () => move(-1));
$("cal-next").addEventListener("click", () => move(1));
$("cal-today").addEventListener("click", () => { calendar.anchor = new Date(); loadCalendar(); });
$("cal-add").addEventListener("click", () => editEvent(null, iso(new Date())));
for (const button of document.querySelectorAll("#cal-views button")) {
  button.addEventListener("click", () => setView(button.dataset.view));
}

function setView(view, anchor) {
  calendar.view = view;
  if (anchor) calendar.anchor = anchor;
  store.set("zizi.calView", view);
  loadCalendar();
}

function move(step) {
  const a = calendar.anchor;
  if (calendar.view === "week") calendar.anchor = addDays(a, 7 * step);
  else if (calendar.view === "year") calendar.anchor = new Date(a.getFullYear() + step, a.getMonth(), 1);
  else calendar.anchor = new Date(a.getFullYear(), a.getMonth() + step, 1);
  loadCalendar();
}

const monthStart = (d) => new Date(d.getFullYear(), d.getMonth(), 1);
const monthEnd = (d) => new Date(d.getFullYear(), d.getMonth() + 1, 0);

// The days shown: a week Monday to Sunday, a month as whole weeks, or a whole year.
function shownRange() {
  const a = calendar.anchor;
  if (calendar.view === "week") {
    const monday = addDays(a, -weekday(a));
    return [monday, addDays(monday, 6)];
  }
  if (calendar.view === "year") return [new Date(a.getFullYear(), 0, 1), new Date(a.getFullYear(), 11, 31)];
  const first = monthStart(a), end = monthEnd(a);
  return [addDays(first, -weekday(first)), addDays(end, 6 - weekday(end))];
}

const UPCOMING_DAYS = 60;
const isCurrentMonth = () => calendar.view === "month" && iso(monthStart(calendar.anchor)) === iso(monthStart(new Date()));

function periodTitle() {
  const a = calendar.anchor;
  if (calendar.view === "year") return String(a.getFullYear());
  if (calendar.view === "month") return t("cal.monthTitle", { month: monthName(a.getMonth()), year: a.getFullYear() });
  const [mon, sun] = shownRange();
  if (!wide()) {   // phones: short, so it fits beside the buttons
    return mon.getMonth() === sun.getMonth()
      ? t("cal.weekShort.sameMonth", { from: mon.getDate(), to: sun.getDate(), month: sun.getMonth() + 1 })
      : t("cal.weekShort.twoMonths", { from: mon.getDate(), fromMonth: mon.getMonth() + 1, to: sun.getDate(),
        toMonth: sun.getMonth() + 1 });
  }
  return mon.getMonth() === sun.getMonth()
    ? t("cal.weekTitle.sameMonth", { from: mon.getDate(), to: sun.getDate(), month: monthOf(sun.getMonth()),
      year: sun.getFullYear() })
    : t("cal.weekTitle.twoMonths", { from: mon.getDate(), fromMonth: monthOf(mon.getMonth()), to: sun.getDate(),
      toMonth: monthOf(sun.getMonth()), year: sun.getFullYear() });
}

async function loadCalendar() {
  const [first, shownEnd] = shownRange();
  // The current month also lists what is coming in the next weeks, past its end.
  const ahead = addDays(new Date(), UPCOMING_DAYS);
  const last = isCurrentMonth() && ahead > shownEnd ? ahead : shownEnd;
  $("cal-title").textContent = periodTitle();
  for (const button of document.querySelectorAll("#cal-views button")) {
    button.setAttribute("aria-pressed", String(button.dataset.view === calendar.view));
  }
  const res = await api(`/api/calendar?from=${iso(first)}&to=${iso(last)}`).catch(() => null);
  if (res?.status === 401) return showPairing();
  if (!res?.ok) { $("cal-agenda").textContent = t("cal.loadFailed"); return; }
  calendar.data = await res.json();
  $("cal-add").hidden = !calendar.data.can_add;
  renderCalendar();
}

function eventsOn(day) {
  const key = iso(day);
  return calendar.data.events.filter((e) => e.start <= key && key <= e.end);
}

function chip(e) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "ev";
  b.dataset.kind = e.kind;
  b.textContent = (e.start_time ? `${e.start_time} ` : "") + e.title;
  b.title = describeEvent(e);
  b.addEventListener("click", (event) => { event.stopPropagation(); editEvent(e); });
  return b;
}

const make = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

function renderCalendar() {
  const grid = $("cal-grid");
  grid.replaceChildren();
  grid.className = `cal-grid ${calendar.view}`;
  $("cal-body").className = `cal-body ${calendar.view}`;
  if (calendar.view === "year") renderYear(grid);
  else renderDays(grid);
  renderAgenda();
}

function dayCell(d, { other = false, limit = 3, head = false } = {}) {
  const key = iso(d);
  const cell = make("div", "cal-day" + (other ? " other" : "") + (key === iso(new Date()) ? " today" : "")
    + (calendar.data.can_add ? " can-add" : ""));
  const num = make("span", "num", d.getDate());
  if (head) {
    const label = make("span", "day-label", tl("date.list.weekdaysShort")[weekday(d)]);
    const top = make("div", "day-top");
    top.append(label, num);
    cell.append(top);
  } else {
    cell.append(num);
  }
  const list = eventsOn(d);
  for (const e of list.slice(0, limit)) cell.append(chip(e));
  if (list.length > limit) cell.append(make("span", "more", t("cal.more", { count: list.length - limit })));
  if (calendar.data.can_add) cell.addEventListener("click", () => editEvent(null, key));
  return cell;
}

function renderDays(grid) {
  const week = calendar.view === "week";
  if (!week) for (const name of tl("date.list.weekdaysShort")) grid.append(make("div", "cal-head", name));
  const [first, last] = shownRange();
  for (let d = first; d <= last; d = addDays(d, 1)) {
    grid.append(dayCell(d, week ? { limit: 50, head: true }
      : { other: d.getMonth() !== calendar.anchor.getMonth() }));
  }
}

function renderYear(grid) {
  const year = calendar.anchor.getFullYear();
  const busy = new Set();
  for (const e of calendar.data.events) {
    for (let d = fromIso(e.start); iso(d) <= e.end; d = addDays(d, 1)) busy.add(iso(d));
  }
  for (let m = 0; m < 12; m += 1) {
    const box = make("div", "mini");
    const name = make("button", "mini-name", monthName(m));
    name.type = "button";
    name.addEventListener("click", () => setView("month", new Date(year, m, 1)));
    const days = make("div", "mini-days");
    for (const n of tl("date.list.weekdaysInitial")) days.append(make("span", "mini-head", n));
    const first = new Date(year, m, 1);
    for (let i = 0; i < weekday(first); i += 1) days.append(make("span"));
    for (let d = first; d.getMonth() === m; d = addDays(d, 1)) {
      const key = iso(d);
      const day = make("button", "mini-day" + (busy.has(key) ? " busy" : "") + (key === iso(new Date()) ? " today" : ""),
        d.getDate());
      day.type = "button";
      const target = d;
      day.addEventListener("click", () => setView("week", target));
      days.append(day);
    }
    box.append(name, days);
    grid.append(box);
  }
}

function sayDay(d) {
  return t("date.day", { weekday: tl("date.list.weekdays")[weekday(d)], day: d.getDate(), month: monthOf(d.getMonth()) });
}

function describeEvent(e) {
  const start = fromIso(e.start), end = fromIso(e.end);
  let when = e.start === e.end ? sayDay(start) : `${sayDay(start)} – ${sayDay(end)}`;
  if (e.start_time) when += `, ${e.start_time}${e.end_time ? `–${e.end_time}` : ""}`;
  const extra = [];
  if (e.kind !== "birthday" && e.who.length) extra.push(e.who.join(", "));
  if (e.place) extra.push(e.place);
  if (e.kind !== "birthday" && e.recurrence) extra.push(t(e.recurrence === "weekly" ? "cal.recurrence.weekly" : "cal.recurrence.yearly"));
  return [when, ...extra].join(" · ");
}

function agendaItem(e) {
  const item = make("button", "agenda-item" + (e.editable ? "" : " readonly"));
  item.type = "button";
  item.dataset.kind = e.kind;
  const what = make("span", "what");
  what.append(make("strong", "", e.title), make("small", "", describeEvent(e)));
  if (e.notes) what.append(make("small", "", e.notes));
  item.append(make("span", "bar-kind"), what);
  item.addEventListener("click", () => editEvent(e));
  return item;
}

function renderAgenda() {
  const box = $("cal-agenda");
  box.replaceChildren();
  const empty = () => box.append(make("p", "agenda-empty",
    t(calendar.data.can_add ? "cal.emptyCanAdd" : "cal.empty")));
  if (calendar.view === "week") {           // day by day, empty days too (phones show this instead of the grid)
    const [first, last] = shownRange();
    for (let d = first; d <= last; d = addDays(d, 1)) {
      box.append(make("h2", iso(d) === iso(new Date()) ? "today" : "", sayDay(d)));
      const list = eventsOn(d);
      if (list.length) for (const e of list) box.append(agendaItem(e));
      else box.append(make("p", "agenda-none", "—"));
    }
    return;
  }
  if (calendar.view === "year") {           // weekly entries would fill the year: only the rest, month by month
    const list = calendar.data.events.filter((e) => e.recurrence !== "weekly");
    if (!list.length) return empty();
    let month = -1;
    for (const e of list) {
      const m = fromIso(e.start).getMonth();
      if (m !== month) { month = m; box.append(make("h2", "", monthName(m))); }
      box.append(agendaItem(e));
    }
    return;
  }
  const thisMonth = isCurrentMonth();
  const from = thisMonth ? iso(new Date()) : iso(monthStart(calendar.anchor));
  const to = thisMonth ? iso(addDays(new Date(), UPCOMING_DAYS)) : iso(monthEnd(calendar.anchor));
  const list = calendar.data.events.filter((e) => e.end >= from && e.start <= to);
  box.append(make("h2", "", thisMonth ? t("cal.upcoming") : periodTitle()));
  if (!list.length) return empty();
  for (const e of list) box.append(agendaItem(e));
}

function editEvent(e, day) {
  if (e && !e.editable) return;          // birthdays and entries someone else made: read only
  if (!e && !calendar.data.can_add) return;
  calendar.editing = e;
  $("event-heading").textContent = t(e ? "cal.event.edit" : "cal.event.new");
  $("ev-kind").replaceChildren(...Object.entries(calendar.data.kinds).map(([k, v]) => new Option(v, k)));
  $("ev-title").value = e?.title || "";
  $("ev-kind").value = e?.kind || "activity";
  $("ev-recurrence").value = e?.recurrence || "";
  $("ev-start").value = e?.first_start || day;
  $("ev-end").value = e?.first_end || "";
  $("ev-start-time").value = e?.start_time || "";
  $("ev-end-time").value = e?.end_time || "";
  $("ev-until").value = e?.until || "";
  $("ev-place").value = e?.place || "";
  $("ev-notes").value = e?.notes || "";
  $("ev-members").replaceChildren(...calendar.data.members.map((m) => {
    const label = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.value = m.id;
    box.checked = Boolean(e?.members.includes(m.id));
    label.append(box, m.name);
    return label;
  }));
  $("ev-delete").hidden = !e;
  $("ev-series").hidden = !e?.recurrence;
  $("ev-error").textContent = "";
  showUntil();
  $("event-dialog").showModal();
}

function showUntil() { $("ev-until-label").hidden = !$("ev-recurrence").value; }
$("ev-recurrence").addEventListener("change", showUntil);

$("event-form").addEventListener("submit", async (event) => {
  if (event.submitter?.value !== "save") return;
  event.preventDefault();
  const body = {
    id: calendar.editing?.id || null,
    title: $("ev-title").value,
    kind: $("ev-kind").value,
    recurrence: $("ev-recurrence").value || null,
    start_date: $("ev-start").value,
    end_date: $("ev-end").value || null,
    start_time: $("ev-start-time").value || null,
    end_time: $("ev-end-time").value || null,
    until: $("ev-until").value || null,
    members: [...$("ev-members").querySelectorAll("input:checked")].map((i) => Number(i.value)),
    place: $("ev-place").value,
    notes: $("ev-notes").value,
  };
  const res = await api("/api/calendar/save", { json: body }).catch(() => null);
  if (!res?.ok) { $("ev-error").textContent = res ? await errorText(res) : t("error.macDown"); return; }
  $("event-dialog").close();
  loadCalendar();
});

$("ev-delete").addEventListener("click", async () => {
  const e = calendar.editing;
  if (!e || !confirm(t(e.recurrence ? "cal.event.removeSeriesConfirm" : "cal.event.removeConfirm", { title: e.title }))) return;
  const res = await api(`/api/calendar/${e.id}/delete`, { json: {} }).catch(() => null);
  if (!res?.ok) { $("ev-error").textContent = res ? await errorText(res) : t("error.macDown"); return; }
  $("event-dialog").close();
  loadCalendar();
});


/* ---------- Tréner: whatever the parents teach Zizi (the house guide is one ready set) ---------- */

const house = { open: false, data: { items: [], guide: [], topics: [], visibility: {}, can_edit: false },
  editing: null, newPhotos: [], removed: [], guideOpen: false };

$("nav-home").addEventListener("click", () => showView("home"));
$("home-close").addEventListener("click", () => showView("chat"));
document.querySelector(".home-side-open").addEventListener("click", () => setSidebar(true));
$("home-add").addEventListener("click", () => editHomeItem(null));
$("home-search").addEventListener("input", () => renderHome());
$("home-guide-card").addEventListener("click", () => { house.guideOpen = !house.guideOpen; renderGuide(); });

async function loadHome() {
  const res = await api("/api/home").catch(() => null);
  if (res?.status === 401) return showPairing();
  if (!res?.ok) { $("home-list").textContent = t("trainer.loadFailed"); return; }
  house.data = await res.json();
  $("home-add").hidden = !house.data.can_edit;
  renderGuide();
  renderHome();
}

function renderGuide() {
  const steps = house.data.guide;
  const done = steps.filter((g) => g.item_id).length;
  $("home-guide-progress").textContent = t(house.data.can_edit ? "trainer.guide.progressEdit" : "trainer.guide.progress",
    { done, total: steps.length });
  $("home-guide-fill").style.width = `${steps.length ? (100 * done) / steps.length : 0}%`;
  const list = $("home-guide");
  list.hidden = !house.guideOpen;
  list.replaceChildren(...steps.map((g) => {
    const row = make("button", "guide-step" + (g.item_id ? " done" : ""));
    row.type = "button";
    const mark = make("span", "mark");
    mark.append(icon("check"));
    const text = make("span", "");
    text.append(make("strong", "", g.title), make("small", "", g.item_id ? t("trainer.guide.done") : g.hint));
    row.append(mark, text);
    row.addEventListener("click", () => {
      const item = house.data.items.find((i) => i.id === g.item_id);
      if (item) showHomeItem(item);
      else if (house.data.can_edit) editHomeItem(null, g);
    });
    return row;
  }));
}

function renderHome() {
  const box = $("home-list");
  box.replaceChildren();
  const q = $("home-search").value.trim().toLowerCase();
  const items = house.data.items.filter((i) => !q
    || `${i.title} ${i.topic} ${i.notes} ${i.location} ${i.steps}`.toLowerCase().includes(q));
  if (!items.length) {
    box.append(make("p", "agenda-empty", t(q ? "trainer.noMatch" : house.data.can_edit ? "trainer.emptyCanEdit" : "trainer.empty")));
    return;
  }
  for (const name of house.data.topics) {
    const inCat = items.filter((i) => i.topic === name);
    if (!inCat.length) continue;
    box.append(make("h2", "home-cat", name));
    for (const item of inCat) {
      const row = make("button", "home-item");
      row.type = "button";
      if (item.photos.length) {
        const img = make("img");
        img.src = `/dom/foto/${item.photos[0].id}`;
        img.alt = "";
        img.loading = "lazy";
        row.append(img);
      } else {
        const none = make("span", "noimg");
        none.append(icon("image"));
        row.append(none);
      }
      const text = make("span", "what");
      text.append(make("strong", "", item.title), make("small", "", item.notes || item.location || item.steps || ""));
      if (item.visibility === "parents") text.append(make("span", "lock", t("trainer.parentsOnly")));
      row.append(text);
      row.addEventListener("click", () => showHomeItem(item));
      box.append(row);
    }
  }
}

function showHomeItem(item) {
  $("hd-title").textContent = item.title;
  $("hd-photos").replaceChildren(...item.photos.map((p) => {
    const fig = make("figure");
    const img = make("img");
    img.src = `/dom/foto/${p.id}`;
    img.alt = p.caption || item.title;
    fig.append(img);
    if (p.caption) fig.append(make("figcaption", "", p.caption));
    return fig;
  }));
  const fields = [["trainer.detail.notes", item.notes], ["trainer.detail.location", item.location],
    ["trainer.detail.steps", item.steps], ["trainer.detail.topic", item.topic],
    ["trainer.detail.check", item.check_date ? sayDay(fromIso(item.check_date)) : ""],
    ["trainer.detail.visibility", house.data.visibility[item.visibility]]];
  $("hd-fields").replaceChildren(...fields.filter(([, v]) => v).map(([k, v]) => {
    const div = make("div");
    div.append(make("b", "", t(k)), make("p", "", v));
    return div;
  }));
  $("hd-edit").hidden = !house.data.can_edit;
  $("hd-edit").onclick = () => { $("home-detail").close(); editHomeItem(item); };
  $("home-detail").showModal();
}

function editHomeItem(item, step = null) {
  house.editing = item;
  house.newPhotos = [];
  house.removed = [];
  house.step = step;
  $("he-heading").textContent = t(item ? "trainer.edit.edit" : "trainer.edit.new");
  $("he-hint").hidden = !step;
  $("he-hint").textContent = step ? step.hint : "";
  $("he-topics").replaceChildren(...house.data.topics.map((t) => new Option(t)));
  $("he-visibility").replaceChildren(...Object.entries(house.data.visibility).map(([k, v]) => new Option(v, k)));
  $("he-title").value = item?.title || step?.title || "";
  $("he-category").value = item?.topic || step?.category || "";
  $("he-visibility").value = item?.visibility || (step?.key === "medicines" ? "parents" : "family");
  $("he-location").value = item?.location || "";
  $("he-steps").value = item?.steps || "";
  $("he-notes").value = item?.notes || "";
  $("he-check").value = item?.check_date || "";
  $("he-delete").hidden = !item;
  $("he-error").textContent = "";
  renderEditPhotos();
  $("home-edit").showModal();
}

function renderEditPhotos() {
  const kept = (house.editing?.photos || []).filter((p) => !house.removed.includes(p.id));
  const tiles = kept.map((p) => photoTile(`/dom/foto/${p.id}`, p.caption, null, () => {
    house.removed.push(p.id);
    renderEditPhotos();
  }));
  house.newPhotos.forEach((p, i) => tiles.push(photoTile(p.image, p.caption, (v) => { p.caption = v; }, () => {
    house.newPhotos.splice(i, 1);
    renderEditPhotos();
  })));
  $("he-photos").replaceChildren(...tiles);
}

function photoTile(src, caption, onCaption, onRemove) {
  const tile = make("div", "he-photo");
  const img = make("img");
  img.src = src;
  img.alt = "";
  const remove = make("button");
  remove.type = "button";
  remove.setAttribute("aria-label", t("photos.remove"));
  remove.append(icon("close"));
  remove.addEventListener("click", onRemove);
  tile.append(img, remove);
  if (onCaption) {
    const input = make("input");
    input.placeholder = t("photos.caption");
    input.maxLength = 200;
    input.value = caption || "";
    input.addEventListener("input", () => onCaption(input.value));
    tile.append(input);
  } else if (caption) {
    tile.append(make("small", "", caption));
  }
  return tile;
}

$("he-add-photo").addEventListener("click", () => { $("he-files").value = ""; $("he-files").click(); });
$("he-files").addEventListener("change", async () => {
  for (const file of $("he-files").files) house.newPhotos.push({ image: await shrink(file), caption: "" });
  renderEditPhotos();
});

$("home-form").addEventListener("submit", async (event) => {
  if (event.submitter?.value !== "save") return;
  event.preventDefault();
  const body = {
    id: house.editing?.id || null, title: $("he-title").value, category: $("he-category").value,
    visibility: $("he-visibility").value, location: $("he-location").value, steps: $("he-steps").value,
    notes: $("he-notes").value, check_date: $("he-check").value || null,
    guide_key: house.editing?.guide_key || house.step?.key || null,
  };
  $("he-error").textContent = t("common.saving");
  const res = await api("/api/home/save", { json: body }).catch(() => null);
  if (!res?.ok) { $("he-error").textContent = res ? await errorText(res) : t("error.macDown"); return; }
  const { id } = await res.json();
  for (const photoId of house.removed) await api(`/api/home/photo/${photoId}/delete`, { json: {} }).catch(() => null);
  for (const [i, p] of house.newPhotos.entries()) {
    $("he-error").textContent = t("trainer.uploading", { n: i + 1, total: house.newPhotos.length });
    const up = await api(`/api/home/${id}/photo`, { json: p }).catch(() => null);
    if (!up?.ok) { $("he-error").textContent = up ? await errorText(up) : t("trainer.uploadFailed"); return; }
  }
  $("home-edit").close();
  loadHome();
});

$("he-delete").addEventListener("click", async () => {
  const item = house.editing;
  if (!item || !confirm(t("trainer.forgetConfirm", { title: item.title }))) return;
  const res = await api(`/api/home/${item.id}/delete`, { json: {} }).catch(() => null);
  if (!res?.ok) { $("he-error").textContent = res ? await errorText(res) : t("error.macDown"); return; }
  $("home-edit").close();
  loadHome();
});


/* ---------- Notifications on this device (web push) ---------- */

const pushState = {
  supported: () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window,
  // Offer it in the empty chat until it is on or refused.
  offer() {
    return this.supported() && Notification.permission === "default" && !store.get("zizi.pushDismissed", false);
  },

  async current() {
    if (!this.supported()) return null;
    const reg = await navigator.serviceWorker.ready;
    return reg.pushManager.getSubscription();
  },

  async show() {
    const on = Boolean(await this.current().catch(() => null)) && Notification.permission === "granted";
    $("push-toggle").setAttribute("aria-pressed", String(on));
    $("push-toggle").querySelector("use").setAttribute("href", on ? "#i-bell" : "#i-bell-off");
    $("push-toggle").title = t(on ? "push.onTitle" : "push.offTitle");
    return on;
  },

  async enable() {
    if (!this.supported()) {
      const iphone = /iPhone|iPad/.test(navigator.userAgent);
      alert(t(iphone ? "push.iphone" : "push.unsupported"));
      return;
    }
    const permission = await Notification.requestPermission();
    if (permission !== "granted") {
      store.set("zizi.pushDismissed", true);
      setStatus(t("push.denied"));
      return this.show();
    }
    try {
      const { key } = await (await api("/api/push/key")).json();
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: base64Url(key) });
      const res = await api("/api/push/subscribe", { json: { subscription: sub.toJSON() } });
      if (!res.ok) throw new Error(await errorText(res));
      setStatus(t("push.enabled"));
    } catch (err) {
      setStatus(t("push.failed", { error: err.message || err }));
    }
    document.querySelector(".push-card")?.remove();
    return this.show();
  },

  async disable() {
    const sub = await this.current();
    if (sub) {
      await api("/api/push/unsubscribe", { json: { endpoint: sub.endpoint } }).catch(() => null);
      await sub.unsubscribe().catch(() => null);
    }
    setStatus(t("push.disabled"));
    return this.show();
  },
};

function base64Url(text) {
  const raw = atob((text + "=".repeat((4 - (text.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

$("push-toggle").addEventListener("click", async () => {
  if (await pushState.show()) pushState.disable();
  else pushState.enable();
});

// A tapped notification opens /?oznamenie=12: show its full text.
async function openNoticeFromUrl() {
  const id = new URLSearchParams(location.search).get("oznamenie");
  if (!id) return;
  history.replaceState(null, "", "/");
  await openNotice(id);
}

let noticesOpen = false;
$("nav-notices").addEventListener("click", () => showView("notices"));
$("notices-close").addEventListener("click", () => showView("chat"));
document.querySelector(".notices-side-open").addEventListener("click", () => setSidebar(true));

async function loadNotices() {
  const res = await api("/api/notices").catch(() => null);
  if (res?.status === 401) return showPairing();
  const box = $("notices-list");
  if (!res?.ok) { box.textContent = t("notices.loadFailed"); return; }
  const { notices } = await res.json();
  box.replaceChildren();
  if (!notices.length) {
    box.append(make("p", "agenda-empty", t("notices.empty")));
    return;
  }
  let group = null;
  for (const n of notices) {
    const name = dayGroup(n.created);
    if (name !== group) { group = name; box.append(make("h2", "home-cat", name)); }
    const item = make("button", "agenda-item");
    item.type = "button";
    item.dataset.kind = "other";
    const what = make("span", "what");
    const time = new Date(n.created).toLocaleTimeString(intlLocale(), { hour: "2-digit", minute: "2-digit" });
    what.append(make("strong", "", n.title), make("small", "", `${time} · ${n.summary}`));
    item.append(make("span", "bar-kind"), what);
    item.addEventListener("click", () => openNotice(n.id));
    box.append(item);
  }
}

async function openNotice(id) {
  const res = await api(`/api/notices/${encodeURIComponent(id)}`).catch(() => null);
  if (!res?.ok) return;
  const n = await res.json();
  $("notice-title").textContent = n.title;
  $("notice-body").replaceChildren(...noticeBlocks(n.body));
  $("notice-dialog").showModal();
}

// A notice's text: a summary line, "## Name" sections, "Heading:" lines and "• " items.
function noticeBlocks(body) {
  const [summary, ...rest] = body.split("\n\n");
  const out = [make("p", "notice-summary", summary)];
  let list = null;
  for (const line of rest.join("\n\n").split("\n")) {
    if (line.startsWith("• ")) {
      if (!list) { list = make("ul", "notice-list"); out.push(list); }
      list.append(make("li", "", line.slice(2)));
      continue;
    }
    list = null;
    if (!line.trim()) continue;
    if (line.startsWith("## ")) out.push(make("h3", "notice-child", line.slice(3)));
    else if (line.endsWith(":")) out.push(make("h4", "notice-head", line.slice(0, -1)));
    else out.push(make("p", "", line));
  }
  return out;
}

function renderNotify(rules, devices, members) {
  $("s-notify").replaceChildren(...rules.map((r) => {
    const row = make("div", "row");
    const label = make("span", "grow", r.label);
    const time = make("input");
    time.type = "time";
    time.value = r.time;
    time.dataset.rule = r.rule;
    const off = make("button", "chip quiet", t("notify.off"));
    off.type = "button";
    off.addEventListener("click", () => { time.value = ""; });
    row.append(label, time, off);
    return row;
  }));
  const names = members.filter((m) => devices[m.id]).map((m) => `${m.display_name || m.name} (${devices[m.id]})`);
  $("s-notify-devices").textContent = names.length
    ? t("notify.devices", { names: names.join(", ") }) : t("notify.none");
}

$("s-notify-save").addEventListener("click", () => {
  const values = {};
  for (const input of $("s-notify").querySelectorAll("input[data-rule]")) values[input.dataset.rule] = input.value;
  settingsCall("/api/settings/notify", values, t("notify.saved"));
});

/* ---------- Start ---------- */

// Opening the app, or right after pairing: the same start either way.
async function start(me) {
  await setLanguage(me.lang);   // the member's language, set by the parents
  local.home = me.home;
  findHome();
  await showApp(me);
  pushState.show().catch(() => {});
  openNoticeFromUrl();
}

addEventListener("online", findHome);
document.addEventListener("visibilitychange", () => { if (!document.hidden) findHome(); });

(async () => {
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  const res = await api("/api/me");
  if (res.ok) return start(await res.json());
  // Not paired yet, so no member: the browser's language if there is a file for it.
  await setLanguage(navigator.language);
  const setup = await api("/api/setup").then((r) => r.ok && r.json()).catch(() => null);
  if (setup?.needed) return showSetup(setup);
  showPairing();
})();
