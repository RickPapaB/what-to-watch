"use strict";
// What to Watch: browse the catalogue, mark titles "seen" / "not interested".
// The lists are shared between everyone who signs in (Supabase table `marks`).

const CFG = window.WTW_CONFIG || {};
const SB = (CFG.supabaseUrl || "").replace(/\/+$/, "");
const KEY = CFG.supabaseAnonKey || "";
const IMG = "https://image.tmdb.org/t/p/w185";
const PAGE = 40;
const SERVICES = [
  ["Netflix", "#e50914"], ["Disney+", "#2b5cff"], ["Apple TV+", "#8e8e93"],
  ["Prime Video", "#00a8e1"], ["HBO Max", "#7b3fe4"], ["YES", "#f39c12"],
];
const SVC_COLOR = Object.fromEntries(SERVICES);
const STATUS_LABEL = { seen: "Seen", not_interested: "Not interested" };

const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const store = {
  get(k, d) { try { const v = localStorage.getItem("wtw:" + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("wtw:" + k, JSON.stringify(v)); } catch {} },
  del(k) { try { localStorage.removeItem("wtw:" + k); } catch {} },
};
const nameOf = email => {
  const n = String(email || "").split("@")[0].split(/[._\-+]/)[0];
  return n ? n[0].toUpperCase() + n.slice(1) : "";
};
const langName = (() => {
  try { const d = new Intl.DisplayNames(["en"], { type: "language" }); return c => { try { return d.of(c); } catch { return c; } }; }
  catch { return c => c; }
})();

// ---------- state ----------
let session = store.get("session", null);      // {access_token, refresh_token, expires_at, email}
let catalog = { series: [], movies: [], kids: [] }, meta = {};
const byId = new Map();
let marks = new Map(Object.entries(store.get("marks", {})));
let queue = store.get("queue", []);             // pending writes: {op:"set"|"del", id, status?, title?}
let lastSync = 0, shown = 0, current = [];
const ui = Object.assign({
  view: "discover", cat: "series", q: "", services: [], genres: [],
  sort: "imdb", min: "0", lang: "", decade: "0", norental: false,
}, store.get("ui", {}));
ui.q = "";
const saveUi = () => store.set("ui", { ...ui, q: "" });

// ---------- Supabase ----------
async function authCall(grant, body) {
  const r = await fetch(`${SB}/auth/v1/token?grant_type=${grant}`, {
    method: "POST", headers: { apikey: KEY, "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(j.error_description || j.msg || j.message || "Sign-in failed"); e.status = r.status; throw e; }
  session = {
    access_token: j.access_token, refresh_token: j.refresh_token,
    expires_at: Date.now() + (j.expires_in || 3600) * 1000, email: j.user?.email || session?.email,
  };
  store.set("session", session);
}

async function token(force) {
  if (!session) throw Object.assign(new Error("signed out"), { status: 401 });
  if (force || Date.now() > session.expires_at - 60000) {
    try { await authCall("refresh_token", { refresh_token: session.refresh_token }); }
    catch (e) { if (e.status === 400 || e.status === 401) signOut("Please sign in again."); throw e; }
  }
  return session.access_token;
}

async function api(path, opts = {}, retried) {
  const r = await fetch(`${SB}/rest/v1/${path}`, {
    ...opts,
    headers: { apikey: KEY, Authorization: `Bearer ${await token()}`, "Content-Type": "application/json", ...(opts.headers || {}) },
  });
  if (r.status === 401 && !retried) { await token(true); return api(path, opts, true); }
  if (!r.ok) throw Object.assign(new Error(`Database error ${r.status}`), { status: r.status });
  return r.status === 204 || opts.method && opts.method !== "GET" ? null : r.json();
}

async function loadMarks() {
  const rows = await api("marks?select=id,status,title,marked_by,updated_at");
  marks = new Map(rows.map(r => [r.id, r]));
  for (const q of queue) applyLocal(q);          // writes not yet sent stay visible
  lastSync = Date.now();
  persistMarks();
}

function applyLocal(q) {
  if (q.op === "del") marks.delete(q.id);
  else marks.set(q.id, { id: q.id, status: q.status, title: q.title, marked_by: q.marked_by, updated_at: q.updated_at });
}
const persistMarks = () => store.set("marks", Object.fromEntries(marks));

let flushing = false;
async function flush() {
  if (flushing || !queue.length || !session) return;
  flushing = true;
  try {
    while (queue.length) {
      const q = queue[0];
      if (q.op === "del") {
        await api(`marks?id=eq.${encodeURIComponent(q.id)}`, { method: "DELETE" });
      } else {
        await api("marks?on_conflict=id", {
          method: "POST", headers: { Prefer: "resolution=merge-duplicates,return=minimal" },
          body: JSON.stringify([{ id: q.id, status: q.status, title: q.title, marked_by: q.marked_by, updated_at: q.updated_at }]),
        });
      }
      queue.shift();
      store.set("queue", queue);
    }
  } catch (e) {
    if (e.status && e.status !== 401 && e.status < 500) {     // rejected for good: drop it, reload the truth
      queue.shift(); store.set("queue", queue);
      toast("Couldn't save that change. Reloading the lists.");
      sync(true);
    }
    // network errors: keep the queue, try again later
  } finally { flushing = false; }
}

async function sync(force) {
  if (!session) return;
  if (!force && Date.now() - lastSync < 20000) return;
  try { await flush(); await loadMarks(); render(); } catch {}
}

function setMark(id, status) {
  const item = byId.get(id);
  const prev = marks.get(id) || null;
  const q = status
    ? { op: "set", id, status, title: item?.title || prev?.title || "", marked_by: nameOf(session.email), updated_at: new Date().toISOString() }
    : { op: "del", id };
  applyLocal(q); persistMarks();
  queue.push(q); store.set("queue", queue);
  flush();
  return prev;
}

// ---------- catalogue ----------
async function loadCatalog() {
  const r = await fetch("data/catalog.json", { cache: "no-cache" });
  const j = await r.json();
  meta = j.meta || {};
  catalog = { series: j.series || [], movies: j.movies || [], kids: j.kids || [] };
  byId.clear();
  for (const cat of Object.keys(catalog)) for (const it of catalog[cat]) { it.cat = cat; byId.set(it.id, it); }
}

function catOfId(id) { return byId.get(id)?.cat || (id.startsWith("tv:") ? "series" : "movies"); }

function filtered() {
  const q = ui.q.trim().toLowerCase();
  if (ui.view !== "discover") {
    return [...marks.values()]
      .filter(m => m.status === ui.view && catOfId(m.id) === ui.cat)
      .filter(m => !q || (m.title || byId.get(m.id)?.title || "").toLowerCase().includes(q))
      .sort((a, b) => (b.updated_at || "").localeCompare(a.updated_at || ""))
      .map(m => byId.get(m.id) || { id: m.id, title: m.title, missing: true });
  }
  const min = +ui.min, dec = +ui.decade, svc = new Set(ui.services), gen = new Set(ui.genres);
  const list = catalog[ui.cat].filter(it => {
    if (marks.has(it.id)) return false;
    if (q && !it.title.toLowerCase().includes(q)) return false;
    if (svc.size && !it.services.some(s => svc.has(s))) return false;
    if (gen.size && !it.genres.some(g => gen.has(g))) return false;
    if (min && (it.imdb || 0) < min) return false;
    if (ui.lang === "other" ? it.language === "en" : ui.lang && it.language !== ui.lang) return false;
    const y = +it.year || 0;
    if (dec > 0 && y < dec) return false;
    if (dec < 0 && (y === 0 || y >= -dec)) return false;
    if (ui.norental && it.rental) return false;
    return true;
  });
  const by = {
    imdb: (a, b) => (b.imdb || 0) - (a.imdb || 0) || (b.meta || 0) - (a.meta || 0) || b.votes - a.votes,
    meta: (a, b) => (b.meta ?? -1) - (a.meta ?? -1) || (b.imdb || 0) - (a.imdb || 0),
    votes: (a, b) => b.votes - a.votes,
    year: (a, b) => (+b.year || 0) - (+a.year || 0) || (b.imdb || 0) - (a.imdb || 0),
  }[ui.sort] || (() => 0);
  return list.sort(by);
}

// ---------- rendering ----------
const fmtVotes = v => v >= 1e6 ? (v / 1e6).toFixed(1).replace(/\.0$/, "") + "M" : v >= 1000 ? Math.round(v / 1000) + "K" : String(v || 0);
const fmtRuntime = m => m ? (m >= 60 ? `${Math.floor(m / 60)}h ${m % 60 ? (m % 60) + "m" : ""}`.trim() : `${m}m`) : "";
const fmtDate = s => { try { return new Date(s).toLocaleDateString("en-GB", { day: "numeric", month: "short" }); } catch { return ""; } };

function card(it) {
  const m = marks.get(it.id);
  if (it.missing) {
    return `<article class="card" data-id="${esc(it.id)}">
      <div class="poster blank">No longer listed</div>
      <div class="info"><div class="title">${esc(it.title)}</div>
      <div class="sub">This title has left the catalogue.</div>${markedLine(m)}${actions(it.id, m)}</div></article>`;
  }
  const years = it.cat === "series" && it.last_air_date && it.last_air_date.slice(0, 4) !== it.year
    ? `${it.year}–${it.last_air_date.slice(0, 4)}` : it.year;
  const metaCls = it.meta >= 75 ? "good" : it.meta >= 60 ? "mid" : "low";
  const sub = [
    it.seasons ? `${it.seasons} season${it.seasons > 1 ? "s" : ""}` : fmtRuntime(it.runtime),
    it.genres.slice(0, 3).join(", "),
    it.language && it.language !== "en" ? langName(it.language) : "",
    it.rated && it.rated !== "N/A" ? it.rated : "",
  ].filter(Boolean).join(" · ");
  const approx = new Set(it.approx_services || []);
  const svcs = it.services.map(s => {
    let label = s;
    if (s === "YES" && it.rental) label = "YES rental";
    if (s === "YES" && it.yes_seasons?.length) label = `YES · S${it.yes_seasons.join(", ")}`;
    return `<span class="svc"${approx.has(s) ? ' title="From the UK catalogue"' : ""}><i style="background:${SVC_COLOR[s] || "#999"}"></i>${esc(label)}${approx.has(s) ? "*" : ""}</span>`;
  }).join("");
  const poster = it.poster
    ? `<img class="poster" loading="lazy" alt="" src="${IMG}${esc(it.poster)}" onerror="this.removeAttribute('src')">`
    : `<div class="poster blank">${esc(it.title)}</div>`;
  const imdbUrl = it.imdb_id ? `https://www.imdb.com/title/${esc(it.imdb_id)}/` : "";
  return `<article class="card" data-id="${esc(it.id)}">
    ${imdbUrl ? `<a href="${imdbUrl}" target="_blank" rel="noopener">${poster}</a>` : poster}
    <div class="info">
      <div class="title">${esc(it.title)} <span class="yr">${esc(years)}</span></div>
      <div class="ratings">
        ${it.imdb ? `<span class="imdb"><b>★</b> ${it.imdb.toFixed(1)} <span class="muted">${fmtVotes(it.votes)}</span></span>` : ""}
        ${it.meta ? `<span class="meta ${metaCls}" title="Metascore">${Math.round(it.meta)}</span>` : ""}
      </div>
      <div class="sub">${esc(sub)}</div>
      <div class="svcs">${svcs}</div>
      ${it.plot ? `<p class="plot">${esc(it.plot)}</p>` : ""}
      ${markedLine(m)}
      ${actions(it.id, m)}
    </div></article>`;
}

function markedLine(m) {
  if (!m) return "";
  return `<div class="marked">${STATUS_LABEL[m.status]}${m.marked_by ? " by " + esc(m.marked_by) : ""}${m.updated_at ? " · " + fmtDate(m.updated_at) : ""}</div>`;
}

const ICON_SEEN = '<svg viewBox="0 0 24 24"><path d="M4 12l5 5L20 6"/></svg>';
const ICON_NI = '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>';
const ICON_BACK = '<svg viewBox="0 0 24 24"><path d="M9 14L4 9l5-5M4 9h11a5 5 0 010 10h-3"/></svg>';
function actions(id, m) {
  const b = (cls, set, icon, label) => `<button class="act ${cls}" data-set="${set}">${icon}${label}</button>`;
  if (!m) return `<div class="actions">${b("seen", "seen", ICON_SEEN, "Seen")}${b("ni", "not_interested", ICON_NI, "Not interested")}</div>`;
  if (m.status === "seen") return `<div class="actions">${b("", "", ICON_BACK, "Not seen")}${b("ni", "not_interested", ICON_NI, "Not interested")}</div>`;
  return `<div class="actions">${b("", "", ICON_BACK, "Interested")}${b("seen", "seen", ICON_SEEN, "Seen")}</div>`;
}

function render() {
  if ($("#app").hidden) return;
  current = filtered();
  shown = 0;
  const titles = { discover: "Discover", seen: "Seen", not_interested: "Not interested" };
  $("#view-title").textContent = titles[ui.view];
  document.querySelectorAll("#cat-tabs button").forEach(b => b.classList.toggle("on", b.dataset.cat === ui.cat));
  document.querySelectorAll(".tabbar button").forEach(b => b.classList.toggle("on", b.dataset.view === ui.view));
  const discover = ui.view === "discover";
  $("#service-chips").hidden = !discover;
  $("#filter-btn").hidden = !discover;
  renderServiceChips();
  const nFilters = ui.genres.length + (ui.min !== "0") + !!ui.lang + (ui.decade !== "0") + ui.norental;
  $("#filter-count").hidden = !nFilters; $("#filter-count").textContent = nFilters;
  let seen = 0, ni = 0;
  for (const m of marks.values()) m.status === "seen" ? seen++ : ni++;
  $("#count-seen").textContent = seen || ""; $("#count-ni").textContent = ni || "";
  const list = $("#list");
  if (!current.length) {
    list.innerHTML = `<div class="empty">${discover
      ? (catalog[ui.cat].length ? "Nothing matches these filters." : "Loading…")
      : `Nothing on this list yet.<br>Tap “${STATUS_LABEL[ui.view]}” on a title in Discover to add it.`}</div>`;
    return;
  }
  list.innerHTML = `<div class="count-line">${current.length} title${current.length === 1 ? "" : "s"}</div>`;
  more();
}

function more() {
  if (shown >= current.length) return;
  const html = current.slice(shown, shown + PAGE).map(card).join("");
  shown += PAGE;
  $("#list").insertAdjacentHTML("beforeend", html);
}

function renderServiceChips() {
  $("#service-chips").innerHTML = SERVICES.map(([s, c]) =>
    `<button class="chip${ui.services.includes(s) ? " on" : ""}" data-svc="${esc(s)}">${esc(s)}</button>`).join("");
}

function renderGenreChips() {
  const count = new Map();
  for (const it of catalog[ui.cat]) for (const g of it.genres) count.set(g, (count.get(g) || 0) + 1);
  const gs = [...count].sort((a, b) => b[1] - a[1]).map(([g]) => g);
  $("#genre-chips").innerHTML = gs.map(g =>
    `<button class="chip${ui.genres.includes(g) ? " on" : ""}" data-genre="${esc(g)}">${esc(g)}</button>`).join("");
}

// ---------- toast ----------
let toastTimer, undoFn;
function toast(text, undo) {
  $("#toast-text").textContent = text;
  $("#toast-undo").hidden = !undo;
  undoFn = undo;
  $("#toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("#toast").hidden = true; undoFn = null; }, 4500);
}

// ---------- screens ----------
function showLogin(note) {
  $("#app").hidden = true; $("#login").hidden = false;
  if (!SB || !KEY) {
    $("#login-note").textContent = "This app isn't connected to its database yet (docs/config.js is empty).";
    $("#login-form").hidden = true;
    return;
  }
  $("#login-note").textContent = note || "Sign in to share your lists.";
}

function signOut(note) {
  session = null; store.del("session"); store.del("marks"); store.del("queue");
  marks = new Map(); queue = [];
  showLogin(note);
}

async function showApp() {
  $("#login").hidden = true; $("#app").hidden = false;
  $("#me-email").textContent = session.email || "";
  render();
  try { await loadCatalog(); } catch { toast("Couldn't load the catalogue. Check your connection."); }
  $("#data-info").textContent = meta.updated
    ? `Ratings updated ${meta.updated}; services checked ${meta.catalogue_refreshed}. ${catalog.series.length} series, ${catalog.movies.length} movies, ${catalog.kids.length} kids titles.`
    : "";
  render();
  sync(true);
}

// ---------- events ----------
$("#login-form").addEventListener("submit", async e => {
  e.preventDefault();
  const btn = e.target.querySelector("button"); btn.disabled = true;
  $("#login-error").hidden = true;
  try {
    await authCall("password", { email: $("#login-email").value.trim(), password: $("#login-pass").value });
    $("#login-pass").value = "";
    showApp();
  } catch (err) {
    $("#login-error").textContent = err.status === 400 ? "Wrong email or password." : (err.message || "Couldn't sign in.");
    $("#login-error").hidden = false;
  } finally { btn.disabled = false; }
});

$("#cat-tabs").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  ui.cat = b.dataset.cat; ui.genres = []; saveUi(); render(); scrollTo(0, 0);
});
document.querySelector(".tabbar").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  ui.view = b.dataset.view; saveUi(); render(); scrollTo(0, 0);
});
let searchTimer;
$("#search").addEventListener("input", e => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { ui.q = e.target.value; render(); }, 150);
});
$("#service-chips").addEventListener("click", e => {
  const b = e.target.closest("[data-svc]"); if (!b) return;
  const s = b.dataset.svc;
  ui.services = ui.services.includes(s) ? ui.services.filter(x => x !== s) : [...ui.services, s];
  saveUi(); render();
});

$("#list").addEventListener("click", e => {
  const cardEl = e.target.closest(".card"); if (!cardEl) return;
  const id = cardEl.dataset.id;
  const btn = e.target.closest("[data-set]");
  if (!btn) {
    const plot = e.target.closest(".plot");
    if (plot) plot.classList.toggle("open");
    return;
  }
  const status = btn.dataset.set || null;
  const title = byId.get(id)?.title || marks.get(id)?.title || "Title";
  const prev = setMark(id, status);
  cardEl.classList.add("leaving");
  setTimeout(render, 220);
  const where = status ? `“${STATUS_LABEL[status]}”` : ui.view === "seen" ? "Discover (not seen)" : "Discover";
  toast(`${title} → ${where}`, () => { setMark(id, prev ? prev.status : null); render(); });
});

$("#toast-undo").addEventListener("click", () => {
  $("#toast").hidden = true;
  if (undoFn) { const f = undoFn; undoFn = null; f(); }
});

const openSheet = id => { $(id).hidden = false; };
const closeSheet = id => { $(id).hidden = true; };
$("#filter-btn").addEventListener("click", () => {
  $("#f-sort").value = ui.sort; $("#f-min").value = ui.min; $("#f-lang").value = ui.lang;
  $("#f-decade").value = ui.decade; $("#f-norental").checked = ui.norental;
  renderGenreChips(); openSheet("#filter-sheet");
});
for (const [sel, key] of [["#f-sort", "sort"], ["#f-min", "min"], ["#f-lang", "lang"], ["#f-decade", "decade"]]) {
  $(sel).addEventListener("change", e => { ui[key] = e.target.value; saveUi(); render(); });
}
$("#f-norental").addEventListener("change", e => { ui.norental = e.target.checked; saveUi(); render(); });
$("#genre-chips").addEventListener("click", e => {
  const b = e.target.closest("[data-genre]"); if (!b) return;
  const g = b.dataset.genre;
  ui.genres = ui.genres.includes(g) ? ui.genres.filter(x => x !== g) : [...ui.genres, g];
  b.classList.toggle("on"); saveUi(); render();
});
$("#filter-reset").addEventListener("click", () => {
  Object.assign(ui, { services: [], genres: [], sort: "imdb", min: "0", lang: "", decade: "0", norental: false });
  saveUi(); render(); closeSheet("#filter-sheet");
});
$("#filter-done").addEventListener("click", () => { closeSheet("#filter-sheet"); scrollTo(0, 0); });
$("#settings-btn").addEventListener("click", () => openSheet("#settings-sheet"));
$("#settings-done").addEventListener("click", () => closeSheet("#settings-sheet"));
$("#sync-btn").addEventListener("click", async () => { await sync(true); toast("Lists are up to date."); });
$("#logout-btn").addEventListener("click", () => { closeSheet("#settings-sheet"); signOut(); });
for (const id of ["#filter-sheet", "#settings-sheet"]) {
  $(id).addEventListener("click", e => { if (e.target === e.currentTarget) closeSheet(id); });
}

new IntersectionObserver(es => { if (es[0].isIntersecting) more(); }, { rootMargin: "800px" }).observe($("#sentinel"));
document.addEventListener("visibilitychange", () => { if (!document.hidden) sync(); });
addEventListener("online", () => sync(true));
setInterval(() => { if (!document.hidden) sync(); }, 60000);

if ("serviceWorker" in navigator && location.protocol === "https:") navigator.serviceWorker.register("sw.js").catch(() => {});

// ---------- start ----------
if (session && SB && KEY) showApp(); else showLogin();
