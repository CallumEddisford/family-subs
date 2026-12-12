"use strict";
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
import {
  escapeHtml as esc,
  timeAgo,
  RequestGate,
  friendlyMessage,
  parseRoute,
  routeHash,
  mappedFolder,
} from "./ui.js";
import { setupCombine } from "./combine.js";
import { LanguagePicker } from "./language-picker.js";
const requests = new RequestGate();
let activityPage = 0,
  activityStatus = "all",
  renderSignature = "",
  navigationRevision = 0;

let view = "overview",
  settings = {},
  languages = {},
  dashboard = {},
  configured = false,
  dirty = false,
  savingSettings = false;
let search = "",
  page = 0,
  previewJob = null,
  combined = null,
  previewTotal = 0,
  previewOffset = 0,
  toastTimer,
  refreshing = false;
let setupToken = new URLSearchParams(location.hash.slice(1)).get("setup") || "";
if (setupToken) history.replaceState(null, "", location.pathname);
let catalogLibrarySignature = "";
let libraryKey = "",
  libraryKind = "all",
  libraryStatus = "all",
  librarySort = "title",
  selectedTitle = null,
  selectedSeason = null,
  titleData = null;
const labels = {
  unavailable: "Unavailable",
  partial: "Partly ready",
  unprocessed: "Not created",
  done: "Ready",
  review: "Check subtitles",
  queued: "Queued",
  running: "Creating subtitles",
  blocked: "Needs attention",
  failed: "Failed",
  cancelled: "Cancelled",
};
const languagePicker = new LanguagePicker(
  $("#language-picker-dialog"),
  languageSourceSettings,
);
function languageSourceSettings() {
  const form = $("#settings-form");
  const current = { ...settings };
  if (form) {
    for (const key of [
      "subdl_enabled",
      "subsource_enabled",
      "opensubtitles_enabled",
      "translation_enabled",
    ])
      current[key] = form.elements[key].checked;
  }
  return current;
}

async function api(path, method = "GET", body, format = "json") {
  let response;
  try {
    response = await fetch("/api" + path, {
      method,
      signal: AbortSignal.timeout(150000),
      headers: {
        "Content-Type": body instanceof Blob ? body.type : "application/json",
        "X-FamilySubs": "1",
      },
      body: body instanceof Blob ? body : JSON.stringify(body),
    });
  } catch {
    throw Error(
      "Could not connect to Family Subs. Check your connection and try again.",
    );
  }
  let data;
  try {
    if (response.ok && format === "blob") return await response.blob();
    data = await response.json();
  } catch {
    throw Error("Something went wrong. Please try again.");
  }
  if (!response.ok) {
    if (response.status === 401 && path !== "/login") await showAuth();
    const error = Error(
      typeof data.detail === "string"
        ? data.detail
        : "Check the form and try again.",
    );
    error.status = response.status;
    throw error;
  }
  return data;
}
function toast(text) {
  $("#toast").textContent = text;
  $("#toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("#toast").hidden = true), 6000);
}
function lang(code) {
  return languages[code] || code;
}
function badge(state) {
  return `<span class="badge ${esc(state || "")}">${state === "done" ? icon("check") : state === "running" ? icon("refresh-cw") : ""}${esc(labels[state] || "Not created")}</span>`;
}

function readable(title) {
  return title.replace(/[._]/g, " ");
}
function icon(name) {
  return `<span class="ui-icon control-icon icon-${name}" aria-hidden="true"></span>`;
}
function combineButton() {
  return `<button class="secondary small" data-action="combine">${icon("captions")}Combine files</button>`;
}
function refreshButton() {
  return `<button class="secondary refresh-button" data-action="scan" aria-label="Refresh library" title="Refresh library" ${dashboard.scanning ? "disabled" : ""}>${icon("refresh-cw")}</button>`;
}
function empty(title, text, button = "") {
  return `<div class="empty"><div class="empty-icon">${icon("library")}</div><h3>${esc(title)}</h3><p>${esc(text)}</p>${button}</div>`;
}

async function showAuth(status) {
  status ??= await api("/status");
  configured = status.configured;
  requests.next();
  navigationRevision++;
  if (dirty)
    toast(
      "Please sign in again. Re-enter any unsaved settings after signing in.",
    );
  dirty = false;
  settings = {};
  languages = {};
  dashboard = {};
  $("#content").replaceChildren();
  refreshing = false;
  renderSignature = "";
  $("#shell").hidden = true;
  $("#auth").hidden = false;
  for (const dialog of $$("dialog")) dialog.close();
  $("#password").value = "";
  $("#setup-token").value = "";
  $("#auth-error").textContent = "";
  $("#auth-title").textContent = configured
    ? "Welcome back"
    : "Set up Family Subs";
  $("#auth-description").textContent = configured
    ? ""
    : "Use this password to sign in on this device or your home network.";
  $("#auth-submit").textContent = configured ? "Sign in" : "Set password";
  $("#password").minLength = configured ? 1 : 10;
  $("#password").autocomplete = configured
    ? "current-password"
    : "new-password";
  $("#setup-token-label").hidden = configured || !!setupToken;
  $("#password-hint").textContent = configured
    ? ""
    : "Choose at least 10 characters. A passphrase works well.";
  $(".auth-recovery").hidden = !configured;
  ($("#setup-token-label").hidden ? $("#password") : $("#setup-token")).focus();
}
$("#auth-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("#auth-error").textContent = "";
  $("#auth-submit").disabled = true;
  try {
    await api(configured ? "/login" : "/setup", "POST", {
      password: $("#password").value,
      setup_token: setupToken || $("#setup-token").value,
    });
    $("#password").value = "";
    $("#setup-token").value = "";
    setupToken = "";
    await boot();
  } catch (error) {
    if (!configured && error.status === 403) {
      setupToken = "";
      $("#setup-token-label").hidden = false;
      $("#setup-token").focus();
    }
    $("#auth-error").textContent = error.message;
  } finally {
    $("#auth-submit").disabled = false;
  }
});
async function boot() {
  const status = await api("/status");
  $("#app-version").textContent = `Family Subs ${status.version}`;
  $("#startup").hidden = true;
  if (!status.authenticated) {
    await showAuth(status);
    return;
  }
  const config = await api("/settings");
  settings = config.settings;
  languages = config.languages;
  languagePicker.configure(languages, config.language_info);
  $("#auth").hidden = true;
  $("#shell").hidden = false;
  const route = parseRoute(location.hash);
  await navigate(route.view, { ...route, replace: true });
}
async function navigate(
  next,
  { title = null, season = null, replace = false, fromHistory = false } = {},
) {
  if (savingSettings) {
    if (fromHistory)
      history.replaceState(
        null,
        "",
        routeHash(view, selectedTitle, selectedSeason),
      );
    toast("Settings are being saved. Please wait.");
    return;
  }
  if (view === "settings" && dirty) {
    if (fromHistory)
      history.replaceState(
        null,
        "",
        routeHash(view, selectedTitle, selectedSeason),
      );
    toast("Save your settings before leaving, or use Discard changes.");
    return;
  }
  selectedTitle = next === "library" ? title : null;
  selectedSeason = next === "library" ? season : null;
  const navigation = ++navigationRevision;
  requests.next();
  refreshing = false;
  renderSignature = "";
  view = next;
  const hash = routeHash(view, selectedTitle, selectedSeason);
  if (!fromHistory && (replace || location.hash !== hash))
    history[replace ? "replaceState" : "pushState"](null, "", hash);
  document.title = `${view[0].toUpperCase() + view.slice(1)} · Family Subs`;
  $("#content").innerHTML =
    '<div id="view-loading" class="view-loading" role="status">Loading…</div>';
  $$(".nav-item").forEach((n) => {
    n.classList.toggle("active", n.dataset.view === view);
    n.setAttribute("aria-current", n.dataset.view === view ? "page" : "false");
  });
  if (view === "settings") {
    let config;
    try {
      config = await api("/settings");
    } catch (error) {
      if (navigation === navigationRevision) {
        $("#content").innerHTML = empty(
          "Could not load settings",
          error.message,
          '<button class="primary" data-action="retry-view">Try again</button>',
        );
        toast(error.message);
      }
      return;
    }
    if (navigation !== navigationRevision) return;
    settings = config.settings;
    languages = config.languages;
    languagePicker.configure(languages, config.language_info);
    renderSettings();
    await refresh(true);
  } else await refresh(true);
  if (navigation === navigationRevision) {
    const content = $("#content");
    // Settings are usable before the status request finishes. Do not steal
    // focus or scroll away if someone has already started using the form.
    if (
      !content.contains(document.activeElement) ||
      document.activeElement === content
    ) {
      content.focus({ preventScroll: true });
      window.scrollTo(0, 0);
    }
  }
}
$(".skip-link").addEventListener("click", (event) => {
  event.preventDefault();
  const target = $("#shell").hidden ? $("#password") : $("#content");
  target.focus();
  target.scrollIntoView({ block: "start" });
});
window.addEventListener("hashchange", () => {
  if ($("#shell").hidden) return;
  const route = parseRoute(location.hash);
  navigate(route.view, { ...route, fromHistory: true }).catch((error) =>
    toast(error.message),
  );
});
$$(".nav-item").forEach((button) =>
  button.addEventListener("click", () =>
    navigate(button.dataset.view).catch((e) => toast(e.message)),
  ),
);
async function signOut() {
  if (savingSettings) {
    toast("Settings are being saved. Please wait.");
    return;
  }
  if (dirty) {
    toast("Save or discard your settings before signing out.");
    return;
  }
  try {
    await api("/logout", "POST");
    dirty = false;
    await showAuth();
  } catch (e) {
    toast(e.message);
  }
}
$("#logout").addEventListener("click", signOut);
$("#mobile-logout").addEventListener("click", signOut);

function rememberView() {
  const content = $("#content");
  const active = content.contains(document.activeElement)
    ? document.activeElement
    : null;
  const attributes = [
    "id",
    "data-action",
    "data-id",
    "data-season",
    "data-key",
    "data-focus-key",
    "aria-label",
  ];
  const selector = active
    ? attributes
        .filter((key) => active.hasAttribute(key))
        .map((key) => `[${key}="${CSS.escape(active.getAttribute(key))}"]`)
        .join("")
    : "";
  const expanded = $$("details[data-state-key][open]", content).map(
    (node) => node.dataset.stateKey,
  );
  const scroll = window.scrollY;
  return () => {
    for (const key of expanded) {
      const detail = $(`details[data-state-key="${CSS.escape(key)}"]`, content);
      if (detail) detail.open = true;
    }
    if (active && !active.isConnected && selector)
      $(selector, content)?.focus({ preventScroll: true });
    window.scrollTo({ top: scroll, behavior: "instant" });
  };
}

async function refresh(force = false) {
  if ($("#shell").hidden || (refreshing && !force)) return;
  const revision = requests.next();
  const currentView = view,
    currentTitle = selectedTitle,
    params = catalogParams();
  refreshing = true;
  try {
    const nextDashboard = await api("/dashboard");
    if (!requests.current(revision)) return;
    dashboard = nextDashboard;
    $("#nav-count").hidden = !dashboard.roots_count;
    $("#nav-count").textContent =
      (dashboard.catalog_counts?.movie || 0) +
      (dashboard.catalog_counts?.show || 0);
    const status = !dashboard.worker_healthy
      ? "Please restart Family Subs"
      : "";
    $("#worker-status").textContent = status;
    $("#worker-status").hidden = !status;
    $$('[data-action="scan"]').forEach((button) => {
      button.disabled = dashboard.scanning;
    });
    if ($("#tool-status"))
      $("#tool-status").textContent =
        dashboard.ffmpeg && dashboard.ffprobe
          ? "Ready to read subtitles included in your videos."
          : "Install or repair FFmpeg and FFprobe to read subtitles included in videos. Separate SRT files still work. This check updates within a minute.";
    let data;
    if (currentView === "overview") data = await api("/home");
    if (currentView === "library")
      data = await api(
        currentTitle ? "/catalog/" + currentTitle : "/catalog?" + params,
      );
    if (currentView === "activity")
      data = await api(
        `/jobs?state=${activityStatus}&offset=${activityPage * 50}&limit=50`,
      );
    if (!requests.current(revision)) return;
    const signature = JSON.stringify([
      currentView,
      currentTitle,
      selectedSeason,
      data,
      dashboard,
    ]);
    if (!force && signature === renderSignature) return;
    // Keep controls and expanded notes stable while background progress updates.
    if (
      !force &&
      $("#content").contains(document.activeElement) &&
      document.activeElement.matches("select")
    )
      return;
    const restoreView = rememberView();
    renderSignature = signature;
    if (currentView === "overview") renderOverview(data);
    if (currentView === "library") {
      if (currentTitle) {
        titleData = data;
        renderTitle(data);
      } else {
        if (
          libraryKey &&
          !data.libraries.some((lib) => lib.key === libraryKey)
        ) {
          libraryKey = "";
          page = 0;
          return refresh(true);
        }
        if (page > 0 && data.offset >= data.total) {
          page = 0;
          return refresh(true);
        }
        if (
          !$("#library-grid") ||
          catalogLibrarySignature !==
            JSON.stringify([data.libraries, libraryKey])
        )
          renderLibrary(data);
        else {
          $("#library-grid").innerHTML = catalogCards(data);
          $("#library-total").textContent = librarySummary(data);
          $("#catalog-sync-note").innerHTML = syncNote(data);
        }
      }
    }
    if (currentView === "activity") {
      if (activityPage > 0 && data.offset >= data.total) {
        activityPage = 0;
        return refresh(true);
      }
      renderActivity(data);
    }
    restoreView();
  } catch (error) {
    if (!requests.current(revision)) return;
    if (!error.status)
      $("#worker-status").textContent = "Connection lost · trying again";
    if (!error.status) $("#worker-status").hidden = false;
    if (force) {
      toast(
        error.message ||
          "Could not reach the service. Check the connection and try again.",
      );
      if ($("#view-loading"))
        $("#content").innerHTML = `<div id="view-error">${empty(
          "Could not load this page",
          error.message,
          '<button class="primary" data-action="retry-view">Try again</button>',
        )}</div>`;
    }
    if ($("#view-error")) $("#worker-status").hidden = true;
  } finally {
    if (requests.current(revision)) refreshing = false;
  }
}
function homeSection(title, entries, status, sort = "added") {
  if (!entries.length) return "";
  return `<section class="home-section" aria-label="${esc(title)}"><div class="section-title"><div><h2>${title}</h2></div><button class="secondary small" data-action="home-library" data-status="${status}" data-sort="${sort}">View all</button></div>${catalogGrid(entries, "home-posters")}</section>`;
}
function renderOverview(data) {
  const counts = dashboard.counts;
  const ready = counts.done || 0,
    waiting =
      dashboard.pending_count ?? (counts.queued || 0) + (counts.running || 0),
    attention =
      (counts.blocked || 0) + (counts.failed || 0) + (counts.review || 0);
  $("#content").innerHTML = `
    <div class="heading-row"><div><h1>${dashboard.roots_count ? "Overview" : "Welcome to Family Subs"}</h1></div>${dashboard.roots_count ? `<div class="page-actions">${combineButton()}${refreshButton()}</div>` : ""}</div>
    ${
      !dashboard.roots_count
        ? `<section class="welcome-card">
      <div><h2>Two languages.<br>One subtitle file.</h2>
      <p>Connect a media folder to save bilingual subtitles beside your videos. Already have both subtitle files? Combine them here without adding a folder.</p>
      <div class="inline-actions"><button class="primary" data-action="settings">Connect your library</button>${combineButton()}</div></div>
      <div class="caption-example" aria-label="Example in Traditional Chinese and English">
        <div class="caption-lines"><span lang="zh-Hant">今晚我們一起看電影吧。</span><span>Let's watch a film together tonight.</span></div>
        <button data-action="demo">See a subtitle example ${icon("arrow-right")}</button>
      </div></section>`
        : ""
    }
    <div class="home-languages" ${!dashboard.roots_count ? "hidden" : ""}><span><strong>${esc(describeLanguages(dashboard))}</strong></span><button class="secondary small" data-action="settings">Change languages</button></div>
    ${dashboard.roots_count && !dashboard.total && !dashboard.scanning && !dashboard.scan_errors.length ? '<div class="notice">No available videos yet. Check your media folders and wait for files to finish copying. <button class="secondary small" data-action="settings">Check folders</button></div>' : ""}
    <div class="home-stats" ${!dashboard.roots_count ? "hidden" : ""}>${[
      [
        (dashboard.catalog_counts?.movie || 0) +
          (dashboard.catalog_counts?.show || 0),
        "Films & shows",
        "all",
      ],
      [ready, "Videos ready", "ready"],
      [waiting, "In progress", "pending"],
      [attention, "Needs attention", "attention"],
    ]
      .map(
        ([count, label, status]) =>
          `<button class="home-stat" data-action="${status === "pending" ? "activity" : "home-library"}" data-status="${status}" data-sort="added"><strong>${count}</strong><span>${label}</span></button>`,
      )
      .join("")}</div>
    ${dashboard.scan_errors.length ? `<div class="notice warning">${dashboard.scan_errors.map(esc).join("<br>")}</div>` : ""}
    ${dashboard.roots_count ? homeSection("Recently added", data.recent, "all") + homeSection("Ready to watch", data.ready, "ready") + homeSection("Needs attention", data.attention, "attention") : ""}`;
}

function catalogParams() {
  return new URLSearchParams({
    library: libraryKey,
    q: search,
    kind: libraryKind,
    status: libraryStatus,
    sort: librarySort,
    offset: String(page * 48),
    limit: "48",
  }).toString();
}
function librarySummary(data) {
  const films = data.counts.movie || 0,
    shows = data.counts.show || 0,
    libraries = data.libraries.length;
  return [
    films && `${films} ${films === 1 ? "film" : "films"}`,
    shows && `${shows} TV ${shows === 1 ? "show" : "shows"}`,
    libraries > 1 && `${libraries} libraries`,
  ]
    .filter(Boolean)
    .join(" · ");
}
function poster(entry, className = "poster") {
  const tone =
    [...entry.title].reduce(
      (sum, char) => (sum * 31 + char.codePointAt(0)) % 7,
      0,
    ) % 5;
  return `<div class="${className}${entry.title.split(/\s+/).some((word) => word.length > 9) ? " poster-long" : ""}"><div class="poster-fallback tone-${tone}" aria-hidden="true"><span class="poster-lettering" dir="auto">${esc(entry.title)}</span></div>${entry.poster ? `<img src="${esc(entry.poster)}" alt="" loading="lazy" decoding="async">` : ""}</div>`;
}
document.addEventListener(
  "error",
  (event) => {
    if (
      event.target instanceof HTMLImageElement &&
      event.target.closest(".poster, .detail-poster, .activity-poster")
    )
      event.target.hidden = true;
  },
  true,
);
function catalogGrid(entries, className = "poster-grid") {
  return `<div class="${className}">${entries.map((entry) => `<article class="catalog-card"><button class="poster-button" data-action="open-title" data-id="${entry.key}" aria-label="Open ${esc(entry.title)}">${poster(entry)}<span class="poster-kind">${entry.kind === "show" ? "TV SERIES" : entry.year || "FILM"}</span></button><div class="catalog-card-info"><button class="title-link" data-action="open-title" data-id="${entry.key}" title="${esc(entry.title)}">${esc(entry.title)}</button><div class="catalog-card-sub">${entry.kind === "show" ? `${entry.season_count} season${entry.season_count === 1 ? "" : "s"} · ${entry.episode_count} episode${entry.episode_count === 1 ? "" : "s"}` : `${entry.year || "Local video"}${entry.file_count > 1 ? " · " + entry.file_count + " files" : ""}`}</div><div class="catalog-card-status">${badge(entry.state)}${entry.kind === "show" ? `<small>${entry.ready_count}/${entry.file_count} videos ready</small>` : ""}</div></div></article>`).join("")}</div>`;
}
function catalogCards(data) {
  if (!data.entries.length)
    return empty(
      "Nothing here yet",
      search || libraryStatus !== "all" || libraryKind !== "all"
        ? "Try another search or subtitle status."
        : data.source === "plex"
          ? "Refresh the library to find your films and TV shows."
          : "Add a media folder in Settings, then refresh the library.",
      search || libraryStatus !== "all" || libraryKind !== "all"
        ? '<button class="secondary" data-action="clear-filters">Clear search & filters</button>'
        : '<button class="primary" data-action="settings">Check library settings</button>',
    );
  return `${catalogGrid(data.entries)}<div class="catalog-pagination" ${data.total <= data.limit ? "hidden" : ""}><span>${data.offset + 1}–${Math.min(data.offset + data.limit, data.total)} of ${data.total} titles</span><div><button class="secondary small" data-action="prev" ${page === 0 ? "disabled" : ""}>Previous</button><button class="secondary small" data-action="next" ${(page + 1) * 48 >= data.total ? "disabled" : ""}>Next</button></div></div>`;
}
function renderLibrary(data) {
  catalogLibrarySignature = JSON.stringify([data.libraries, libraryKey]);
  $("#content").innerHTML =
    `<div class="heading-row"><div><h1>Library</h1><p id="library-total">${librarySummary(data)}</p></div><div class="page-actions">${combineButton()}${refreshButton()}</div></div>
  <div class="library-tabs" role="group" aria-label="Media libraries" ${data.libraries.length < 2 && !libraryKey ? "hidden" : ""}><button class="library-tab ${!libraryKey ? "selected" : ""}" aria-pressed="${!libraryKey}" data-action="select-library" data-key="">All libraries <span>${(data.counts.movie || 0) + (data.counts.show || 0)}</span></button>${data.libraries.map((lib) => `<button class="library-tab ${libraryKey === lib.key ? "selected" : ""}" aria-pressed="${libraryKey === lib.key}" data-action="select-library" data-key="${lib.key}">${esc(lib.title)} <span>${lib.titles}</span></button>`).join("")}</div>
  <div class="catalog-toolbar"><label class="search-wrap"><span>${icon("search")}</span><input id="search" type="search" aria-label="Search films, shows and episodes" placeholder="Search films, shows or episode titles…" value="${esc(search)}"></label><label class="compact-select">Type<select id="library-kind"><option value="all">All titles</option><option value="movie" ${libraryKind === "movie" ? "selected" : ""}>Films</option><option value="show" ${libraryKind === "show" ? "selected" : ""}>TV shows</option></select></label><label class="compact-select">Subtitles<select id="library-status">${[
    ["all", "Any status"],
    ["unprocessed", "Not created"],
    ["ready", "Ready to watch"],
    ["attention", "Needs attention"],
    ["pending", "Queued / processing"],
    ["unavailable", "Videos unavailable"],
  ]
    .map(
      ([key, title]) =>
        `<option value="${key}" ${key === libraryStatus ? "selected" : ""}>${title}</option>`,
    )
    .join(
      "",
    )}</select></label><label class="compact-select">Sort<select id="library-sort">${[
    ["title", "Title A–Z"],
    ["title-desc", "Title Z–A"],
    ["added", "Recently added"],
    ["year", "Newest release"],
  ]
    .map(
      ([key, title]) =>
        `<option value="${key}" ${key === librarySort ? "selected" : ""}>${title}</option>`,
    )
    .join("")}</select></label></div>
  <div id="catalog-sync-note" class="catalog-sync-note">${syncNote(data)}</div><div id="library-grid">${catalogCards(data)}</div>`;
  let timer;
  $("#search").addEventListener("input", (event) => {
    search = event.target.value;
    page = 0;
    clearTimeout(timer);
    requests.next();
    timer = setTimeout(() => refresh(true), 250);
  });
  $("#library-kind").addEventListener("change", (event) => {
    libraryKind = event.target.value;
    page = 0;
    refresh(true);
  });
  $("#library-status").addEventListener("change", (event) => {
    libraryStatus = event.target.value;
    page = 0;
    refresh(true);
  });
  $("#library-sort").addEventListener("change", (event) => {
    librarySort = event.target.value;
    page = 0;
    refresh(true);
  });
}
function syncNote(data) {
  if (dashboard.scan_errors.length)
    return `<span class="error">${dashboard.scan_errors.map(esc).join(" · ")}</span>`;
  return `${dashboard.scanning ? "Updating your library…" : `Last updated ${timeAgo(data.last_sync)}`} `;
}
function videoVersion(file) {
  const format = file.resolution
    ? file.resolution === "4k"
      ? "4K"
      : file.resolution + "p"
    : file.path.split(".").pop().toUpperCase();
  const size =
    file.size >= 1024 ** 3
      ? (file.size / 1024 ** 3).toFixed(2) + " GB"
      : file.size < 1024 ** 2
        ? "Under 1 MB"
        : Math.round(file.size / 1024 ** 2) + " MB";
  const length = file.duration
    ? Math.round(file.duration / 60000) + " min · "
    : "";
  return `<span class="version-label">${esc(format)}</span><small class="file-meta">${length}${size}</small>`;
}
function videoDetails(file) {
  return `<details class="file-details" data-state-key="file-${file.id}">
    <summary data-focus-key="file-${file.id}">File details</summary>
    <small class="file-path" dir="auto">${esc(file.path)}</small></details>`;
}
function videoMessage(file) {
  if (!file.available) return "";
  if (file.state === "running")
    return `<div class="job-detail" role="status">${esc(file.stage)} · ${file.progress}%</div>`;
  if (file.message && ["failed", "blocked"].includes(file.state))
    return `<div class="job-detail">${esc(friendlyMessage(file.message, languages))}</div>`;
  return "";
}
function videoActions(file) {
  if (!file.available)
    return '<button class="secondary small" data-action="settings">Check folders</button>';
  if (["queued", "running"].includes(file.state))
    return '<button class="secondary small" data-action="activity">View progress</button>';
  const primary = file.output
    ? `<button class="action-button" data-action="preview" data-id="${file.job_id}">Preview</button>`
    : `<button class="action-button" data-action="queue" data-id="${file.id}">${file.state ? "Try again" : "Create subtitles"}</button>`;
  return primary + languageButton(file.id);
}
function videoLanguages(file) {
  return esc(
    describeLanguages(
      file.preferences ? JSON.parse(file.preferences) : dashboard,
    ),
  );
}
function singleVideo(file) {
  const help = file.output
    ? "Saved beside your video. Select the subtitle track in your player."
    : dashboard.translation_enabled
      ? "Your translation service may charge for missing subtitles."
      : "";
  return `<section class="video-panel">
    <div><div class="video-pair"><h2>${videoLanguages(file)}</h2>${badge(file.available ? file.state : "unavailable")}</div>
    ${videoMessage(file)}
    ${file.available && help ? `<p>${help}</p>` : ""}
    </div>
    <div class="episode-actions row-actions">${videoActions(file)}</div>
    <div class="video-source">${videoVersion(file)}${videoDetails(file)}</div>
    </section>`;
}
function episodeRows(files) {
  const rows = files.map(
    (file) => `<tr>
    <td>${file.episode === null ? "" : `<span class="episode-number">E${String(file.episode).padStart(2, "0")}</span>`}
      <span class="episode-name" dir="auto">${esc(file.display_title)}</span>
      ${videoDetails(file)}${videoMessage(file)}</td>
    <td class="episode-version">${videoVersion(file)}</td>
    <td class="episode-status">${badge(file.available ? file.state : "unavailable")}
      <small class="video-language-note">${videoLanguages(file)}</small></td>
    <td class="episode-actions"><div class="row-actions">${videoActions(file)}</div></td>
  </tr>`,
  );
  return `<div class="table-scroll"><table class="episode-table"><thead><tr><th>Video</th><th>Version</th><th>Subtitles</th><th><span class="sr-only">Actions</span></th></tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}
function renderTitle(data) {
  const entry = data.entry;
  document.title = `${entry.title} · Family Subs`;
  const seasons = [...new Set(data.files.map((f) => f.season))].sort(
    (a, b) => a - b,
  );
  if (selectedSeason === null || !seasons.includes(selectedSeason))
    selectedSeason = seasons[0] ?? null;
  const files =
    entry.kind === "show"
      ? data.files.filter((f) => f.season === selectedSeason)
      : data.files;
  const single = entry.kind === "movie" && files.length === 1;
  $("#content").innerHTML =
    `<button class="secondary small back-library" data-action="back-library">${icon("arrow-left")}Back to library</button><section class="title-detail"><div>${poster(entry, "detail-poster")}</div><div><span class="title-kind">${entry.kind === "show" ? "TV series" : "Film"}${entry.year ? " · " + entry.year : ""}</span><h1 dir="auto">${esc(entry.title)}</h1><p class="title-summary">${esc(entry.summary || "")}</p><div class="detail-facts" ${entry.kind === "movie" && entry.file_count === 1 ? "hidden" : ""}>${entry.kind === "show" ? `${entry.season_count} season${entry.season_count === 1 ? "" : "s"} · ${entry.episode_count} episode${entry.episode_count === 1 ? "" : "s"} · ` : ""}${entry.kind === "show" ? "" : `${entry.file_count} ${entry.file_count === 1 ? "version" : "versions"} · `}${entry.ready_count} ready</div><div class="inline-actions">${entry.file_count > 1 && entry.available_count > entry.ready_count ? `<button class="primary" data-action="queue-title" data-id="${entry.key}" ${!entry.available_count ? "disabled" : ""}>Create missing subtitles</button>` : ""}${entry.file_count > 1 ? badge(entry.state) : ""}</div>${entry.file_count > 1 && entry.available_count > entry.ready_count ? `<p class="bulk-help">Skips videos already tried with these files and settings.${dashboard.translation_enabled ? " Your translation service may charge per video." : ""}</p>` : ""}</div></section>
  ${!entry.available_count ? '<div class="notice warning">These videos cannot be opened yet. They may still be copying, or the media folder may be disconnected. Check your library settings and refresh.</div>' : ""}
  ${
    single
      ? singleVideo(files[0])
      : `${entry.kind === "show" ? `<div class="season-tabs" role="group" aria-label="Seasons">${seasons.map((season) => `<button class="library-tab ${selectedSeason === season ? "selected" : ""}" aria-pressed="${selectedSeason === season}" data-action="season" data-season="${season}">${season === 0 ? "Specials" : "Season " + season} <span>${new Set(data.files.filter((f) => f.season === season).map((f) => f.entry_key)).size}</span></button>`).join("")}</div>` : `<div class="section-title"><h2>Video versions</h2></div>`}
  <div class="table-card">${files.length ? episodeRows(files) : empty("Videos unavailable", "Check your media folders in Settings, then refresh the library.")}</div>`
  }`;
}

function languageButton(id) {
  return `<button class="secondary language-button" data-action="choose-languages" data-id="${esc(id)}" aria-label="Choose languages" title="Choose languages">${icon("sliders-horizontal")}</button>`;
}
function reviewNotes(job) {
  const warnings = JSON.parse(job.warnings || "[]");
  const notes = JSON.parse(job.notes || "[]");
  const message = ["blocked", "failed", "running"].includes(job.state)
    ? ""
    : job.message;
  if (!warnings.length && !notes.length && !message) return "";
  return `<details class="job-details" data-state-key="job-${job.id}-details"><summary data-focus-key="job-${job.id}-details">Details</summary><div class="job-details-body">${message ? `<p>${esc(friendlyMessage(message, languages))}</p>` : ""}${warnings.length ? `<ul class="review-warnings">${warnings.map((note) => `<li>${esc(note)}</li>`).join("")}</ul>` : ""}${notes.length ? `<ul>${notes.map((note) => `<li>${esc(note)}</li>`).join("")}</ul>` : ""}</div></details>`;
}
function activityRow(job) {
  const title = job.catalog_key ? job.title : readable(job.title);
  const image = poster({ title, poster: job.poster }, "activity-poster");
  const artwork = job.catalog_key
    ? `<button class="activity-artwork" data-action="open-title" data-id="${esc(job.catalog_key)}" aria-label="Open ${esc(title)}">${image}</button>`
    : `<div class="activity-artwork">${image}</div>`;
  const problem = ["failed", "blocked"].includes(job.state);
  return `<article class="job">${artwork}<div class="job-main"><div class="job-title"><h3>${esc(title)}</h3>${badge(job.state)}</div><div class="job-meta"><span>${esc(describeLanguages(JSON.parse(job.options || "{}"), job.languages))}</span><span>${timeAgo(job.created)}</span></div>${job.state === "running" ? `<div class="job-detail">${esc(friendlyMessage(job.stage, languages))}</div><div class="progress-track"><progress aria-label="Subtitle creation progress" max="100" value="${job.progress}">${job.progress}%</progress></div>` : problem ? `<div class="job-detail">${esc(friendlyMessage(job.message, languages))}</div>` : ""}${reviewNotes(job)}</div><div class="row-actions">${job.output ? `<button class="action-button" data-action="preview" data-id="${job.id}">Preview</button>` : job.state === "queued" ? `<button class="secondary small" data-action="cancel" data-id="${job.id}">Cancel</button>` : ["blocked", "failed", "cancelled"].includes(job.state) ? `<button class="action-button" data-action="retry-job" data-id="${job.id}">Try again</button>${languageButton(job.item_id)}` : ""}</div></article>`;
}

function renderActivity(data) {
  const jobs = data.jobs;
  const hasQueue =
    jobs.some((job) => ["queued", "running"].includes(job.state)) ||
    (dashboard.pending_count ??
      (dashboard.counts.queued || 0) + (dashboard.counts.running || 0)) > 0;
  $("#content").innerHTML =
    `<div class="heading-row"><div><h1>Activity</h1></div><button class="secondary" data-action="pause" ${!dashboard.paused && !hasQueue ? "hidden" : ""}>${dashboard.paused ? "Resume" : "Pause"}</button></div>${dashboard.paused ? '<div class="notice">Paused. Resume when you’re ready.</div>' : ""}<label class="activity-filter" ${activityStatus === "all" && !data.total ? "hidden" : ""}>Status<select id="activity-status">${[["all", "All activity"], ...Object.entries(labels).filter(([key]) => ["queued", "running", "done", "review", "blocked", "failed", "cancelled"].includes(key))].map(([key, label]) => `<option value="${key}" ${activityStatus === key ? "selected" : ""}>${label}</option>`).join("")}</select></label><div class="job-list">${
      jobs.length
        ? jobs.map(activityRow).join("")
        : empty(
            activityStatus === "all"
              ? "No activity yet"
              : "No matching activity",
            activityStatus === "all"
              ? "Choose a video in Library to get started. Its progress will appear here."
              : "There are no attempts with this status. Choose All activity to see everything.",
            activityStatus === "all"
              ? '<button class="primary" data-action="library">Go to library</button>'
              : '<button class="secondary" data-action="all-activity">Show all activity</button>',
          )
    }</div><div class="catalog-pagination" ${data.total <= 50 ? "hidden" : ""}><span>${data.total ? `${data.offset + 1}–${data.offset + jobs.length} of ${data.total} results` : "No activity yet"}</span><div><button class="secondary small" data-action="activity-prev" ${activityPage === 0 ? "disabled" : ""}>Previous</button><button class="secondary small" data-action="activity-next" ${data.offset + jobs.length >= data.total ? "disabled" : ""}>Next</button></div></div>`;
  $("#activity-status").addEventListener("change", (event) => {
    activityStatus = event.target.value;
    activityPage = 0;
    refresh(true);
  });
}

function input(name, label, help = "", type = "text") {
  const bounds =
    type === "number"
      ? `min="${name === "stable_seconds" ? 0 : name === "scan_interval" ? 30 : 1}" max="${{ stable_seconds: 3600, scan_interval: 86400, translation_batch_size: 80, translation_max_cues: 20000 }[name] || 20000}" step="1"`
      : "";
  const field = `<input ${type === "number" ? "required" : ""} id="field-${name}" name="${name}" type="${type}" value="${esc(settings[name])}" ${bounds} ${help ? `aria-describedby="help-${name}"` : ""}>`;
  return `<div class="field-control"><label for="field-${name}">${label}</label>${type === "number" ? `<div class="number-control">${field}<button type="button" data-step="-1" data-field="${name}" aria-label="Decrease ${esc(label)}">${icon("minus")}</button><button type="button" data-step="1" data-field="${name}" aria-label="Increase ${esc(label)}">${icon("plus")}</button></div>` : field}${help ? `<small class="help" id="help-${name}">${help}</small>` : ""}</div>`;
}
function updateNumberControls() {
  for (const button of $$("button[data-step]")) {
    const field = $(`#field-${button.dataset.field}`);
    const atLimit =
      field.value !== "" &&
      (Number(button.dataset.step) > 0
        ? Number(field.value) >= Number(field.max)
        : Number(field.value) <= Number(field.min));
    button.disabled = field.disabled || atLimit;
  }
}
function secret(name, label) {
  return `<div class="secret-field"><label for="secret-${name}">${label}</label><div class="credential-input"><input id="secret-${name}" name="${name}" type="password" autocomplete="new-password" placeholder="${settings[name + "_configured"] ? "Saved · leave blank to keep" : "Not configured"}"><button type="button" class="quiet" data-reveal="${name}" aria-label="Show ${label}" aria-pressed="false">Show</button></div><div class="secret-tools"><small>${settings[name + "_configured"] ? "Saved" : ""}</small><button type="button" data-clear="${name}" aria-label="Forget ${label}">Forget</button></div></div>`;
}
function updateSecretControls() {
  const form = $("#settings-form");
  if (!form) return;
  const clearing = JSON.parse(form.dataset.clear || "[]");
  for (const button of $$("[data-clear]", form)) {
    const name = button.dataset.clear;
    const saved = settings[name + "_configured"] && !clearing.includes(name);
    const field = $(`[name="${name}"]`, form);
    button.hidden = !saved && !field.value;
    const row = button.closest(".secret-tools");
    $("small", row).textContent = saved
      ? "Saved"
      : clearing.includes(name)
        ? "Removed when you save"
        : "";
    row.hidden = button.hidden && !$("small", row).textContent;
  }
}
function toggle(name, label, help) {
  return `<label class="toggle-line"><span>${label}<small>${help}</small></span><input type="checkbox" name="${name}" ${settings[name] ? "checked" : ""}></label>`;
}
function card(title, content) {
  return `<section class="settings-card"><div class="settings-card-title"><div><h2>${title}</h2></div></div>${content}</section>`;
}
function mappingRow(mapping = { plex: "", local: "" }) {
  return `<div class="mapping-row" data-mapping><label>Folder shown in Plex<input data-plex-path value="${esc(mapping.plex)}" placeholder="/volume1/Media"></label><label>Same folder in Family Subs<input data-local-path value="${esc(mapping.local)}" placeholder="/media"></label><button type="button" class="quiet" data-action="remove-mapping" aria-label="Remove folder match">Remove</button></div>`;
}
function optionalSection(title, description, content, open = false) {
  return `<details class="settings-card optional-settings" ${open ? "open" : ""}><summary><span>${title}</span><small>${description}</small></summary><div class="optional-body">${content}</div></details>`;
}
function swapLanguagesButton(prefix) {
  return `<button type="button" class="icon-button swap-languages" aria-label="Swap languages" title="Swap languages" data-swap-languages="${prefix}">${icon("arrow-left-right")}</button>`;
}

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-swap-languages]");
  if (!button) return;
  const prefix = button.dataset.swapLanguages;
  const top = $("#" + prefix + "-top"),
    bottom = $("#" + prefix + "-bottom");
  [top.value, bottom.value] = [bottom.value, top.value];
  languagePicker.sync(top);
  languagePicker.sync(bottom);
  top.dispatchEvent(new Event("input", { bubbles: true }));
  top.dispatchEvent(new Event("change", { bubbles: true }));
});
function renderSettings() {
  const onboarding = !settings.roots.length;
  dirty = false;
  $("#content").innerHTML = `
    <div class="heading-row"><div><h1>Settings</h1></div></div>
    <form id="settings-form" class="settings-layout">
      ${card(
        "Languages",
        `
        <div class="field-grid language-pair">
          ${languagePicker.markup("settings-top", "top_language", "Top line", settings.top_language)}
          ${swapLanguagesButton("settings")}
          ${languagePicker.markup("settings-bottom", "bottom_language", "Bottom line", settings.bottom_language)}
          <label id="settings-chinese-label">Chinese wording<select name="chinese_style"><option ${settings.chinese_style === "Taiwan" ? "selected" : ""}>Taiwan</option><option ${settings.chinese_style === "Hong Kong" ? "selected" : ""}>Hong Kong</option></select></label>

        </div><div id="settings-language-support"></div>`,
      )}
      ${card(
        "Media folders",
        `
        <div class="inline-actions folder-actions"><button type="button" class="${onboarding ? "primary" : "secondary"} small" data-action="browse-folders">${icon("folder")}Browse folders</button><button type="button" class="secondary small" data-action="check-folders" ${onboarding ? "hidden" : ""}>Check folders</button></div>
        <label>One folder per line<textarea name="roots" rows="2" placeholder="Or paste a folder location here">${esc(settings.roots.join("\n"))}</textarea><small>Choose folders on the device running Family Subs. Subtitles are saved beside each video.</small></label>
        <div id="folder-results" role="status" aria-live="polite"></div>

        ${toggle("auto_process", "Create subtitles automatically", "Create subtitles for new and untried videos. Translation charges apply if enabled.")}
        `,
      )}
      ${optionalSection(
        "Plex",
        settings.plex_token_configured
          ? "Plex token saved"
          : "Libraries and artwork",
        `
        <div class="field-grid">${input("plex_url", "Server URL", "Example: http://plex.local:32400")}${secret("plex_token", "Plex token")}</div>
        ${toggle("plex_refresh", "Refresh Plex after saving subtitles", "Scans the affected folder so Plex can find the new track.")}
        <div class="inline-actions"><button type="button" class="secondary small" data-action="plex-test">Save & test connection</button><span class="connection-result" id="plex-result" role="status"></span></div>
        <div class="plex-libraries" id="plex-libraries"></div>
        <details class="advanced" ${settings.path_mappings.length ? "open" : ""}><summary>When Plex uses different folder names</summary><p class="help">Use this if Plex and Family Subs see the same folder under different names, for example with Docker or a network drive. Enter both names and add the Family Subs folder to Media folders above.</p><div id="path-mappings">${settings.path_mappings.map(mappingRow).join("")}</div><button type="button" class="secondary small" data-action="add-mapping">Match a folder</button></details>
      `,
      )}
      ${optionalSection(
        "Subtitle downloads",
        settings.subdl_enabled ||
          settings.subsource_enabled ||
          settings.opensubtitles_enabled
          ? "Sources enabled"
          : "Find missing subtitles",
        `
        <p class="help">Missing subtitles are downloaded from your enabled sources. Free account limits apply.</p>
        <section class="provider-card">${toggle("subdl_enabled", "Use SubDL", "Your key is used for searches and for downloads that require an account.")}
        ${secret("subdl_key", "SubDL API key")}
        <p class="help"><a href="https://subdl.com/api-doc" target="_blank" rel="noopener noreferrer">Get an API key ${icon("external-link")}</a></p></section>
        <section class="provider-card">${toggle("subsource_enabled", "Use SubSource", "Requires a free account and API key.")}
        ${secret("subsource_key", "SubSource API key")}
        <p class="help"><a href="https://subsource.net/api-docs" target="_blank" rel="noopener noreferrer">Get an API key ${icon("external-link")}</a></p></section>
        <section class="provider-card">${toggle("opensubtitles_enabled", "Use OpenSubtitles", "Add an account to use its download allowance.")}
        <div class="field-grid">${secret("opensubtitles_key", "OpenSubtitles API key")}${input("opensubtitles_username", "Username (optional)")}${secret("opensubtitles_password", "Password (optional)")}</div>
        <p class="help"><a href="https://opensubtitles.tawk.help/article/about-the-api" target="_blank" rel="noopener noreferrer">Get an API key ${icon("external-link")}</a></p></section>
        <p class="help">Text subtitles are required. Picture subtitles and transcription aren’t supported.</p>
      `,
      )}
      ${optionalSection(
        "Translation",
        settings.translation_enabled
          ? "Enabled · " + esc(settings.translation_model)
          : "Translate a missing language",
        `
        ${toggle("translation_enabled", "Use a translation service", "Sends subtitle text to your chosen provider. Video and audio stay here. Your service may charge for this.")}
        <div class="field-grid">${input("translation_url", "Service address", "Use an OpenAI-compatible service address, such as https://api.openai.com/v1.")}${input("translation_model", "Translation model", "Use the model name supplied by your translation service.")}${secret("translation_key", "API key")}${input("translation_max_cues", "Subtitle limit per video", "Maximum number of captions to translate for one video. Set spending limits with your provider.", "number")}</div>
        <div class="inline-actions"><button type="button" class="secondary small" data-action="translation-test">Save & translate a sample</button><span class="connection-result" id="translation-result" role="status"></span></div>
        <p class="help">The sample sends one short sentence and may incur a charge. Completed translations are saved for reuse. Review translated dialogue for accuracy.</p>
      `,
      )}
      ${optionalSection(
        "Advanced",
        "Update frequency and media tools",
        `
        ${toggle("paused", "Pause processing", "The current video finishes. Everything else waits until you resume.")}
        <div class="field-grid">${input("scan_interval", "Check for new videos every (seconds)", "Every 5 minutes by default. Choose 30 to 86,400 seconds.", "number")}${input("stable_seconds", "Wait after a file changes (seconds)", "Allow time for copying to finish. The default is 60 seconds.", "number")}${input("ffmpeg_path", "FFmpeg location", "Usually ffmpeg. Change this only if it is installed in a different location.")}${input("ffprobe_path", "FFprobe location", "Usually ffprobe. Needed to find subtitles included in videos.")}${input("translation_batch_size", "Captions per translation request", "1–80 captions at a time. Leave this unchanged unless your provider needs smaller requests.", "number")}</div>
        <p class="help" id="tool-status">Checking media tools…</p>
      `,
      )}
      <p class="error" id="settings-error" role="alert"></p>
      <div class="settings-actions" hidden><span id="save-state" role="status">All changes saved.</span><div><button type="button" class="quiet" data-action="discard">Discard changes</button><button class="primary" type="submit">${onboarding ? "Save & open library" : "Save settings"}</button></div></div>
    </form>`;
  const form = $("#settings-form");
  form.dataset.clear = "[]";
  form.dataset.dirty = "false";
  updateLanguageSettings();
  form.addEventListener("input", markDirty);
  form.addEventListener("input", updateNumberControls);
  form.addEventListener("input", updateSecretControls);
  updateSecretControls();
  updateNumberControls();
  form.elements.roots.addEventListener("input", () => {
    $("#folder-results").replaceChildren();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector('[type="submit"]');
    button.disabled = true;
    try {
      await saveSettings();
      if (onboarding && settings.roots.length) {
        await navigate("library");
        toast(
          "Library connected. Refreshing your videos—choose one to create subtitles.",
        );
      } else toast("Settings saved.");
    } catch (error) {
      if (!form.isConnected) return;
      $("#settings-error").textContent = error.message;
      const target = error.message.includes("two different")
        ? $("#settings-language-support")
        : $("#settings-error");
      target.scrollIntoView({ block: "center" });
    } finally {
      button.disabled = false;
    }
  });
}
function updateLanguageSettings() {
  const form = $("#settings-form");
  if (!form) return;
  $("#settings-chinese-label").hidden = ![
    form.elements.top_language.value,
    form.elements.bottom_language.value,
  ].includes("zh-Hant");
  languagePicker.summary($("#settings-language-support"), [
    form.elements.top_language.value,
    form.elements.bottom_language.value,
  ]);
}
function markDirty() {
  dirty = true;
  $("#settings-error").textContent = "";
  $("#settings-form").dataset.dirty = "true";
  $('[data-action="check-folders"]').hidden = !folderValues().length;
  updateLanguageSettings();
  $("#save-state").textContent = "Unsaved changes";
  $(".settings-actions").hidden = false;
}

async function saveSettings() {
  const form = $("#settings-form");
  if (!form) return;
  if (!form.reportValidity()) throw Error("Check the highlighted fields.");
  if (
    form.elements.top_language.value === form.elements.bottom_language.value
  ) {
    throw Error("Choose two different languages for the top and bottom lines.");
  }
  const body = {};
  const secretNames = [
    "plex_token",
    "translation_key",
    "opensubtitles_key",
    "opensubtitles_password",
    "subdl_key",
    "subsource_key",
  ];
  for (const field of $$("[name]", form)) {
    const name = field.name;
    if (secretNames.includes(name)) {
      if (field.value) body[name] = field.value;
      continue;
    }
    body[name] =
      field.type === "checkbox"
        ? field.checked
        : field.type === "number"
          ? Number(field.value)
          : field.value;
  }
  body.path_mappings = $$("[data-mapping]", form)
    .map((row) => ({
      plex: $("[data-plex-path]", row).value.trim(),
      local: $("[data-local-path]", row).value.trim(),
    }))
    .filter((row) => row.plex || row.local);
  body.roots = body.roots
    .split("\n")
    .map((x) => x.trim())
    .filter(Boolean);
  body.clear_secrets = JSON.parse(form.dataset.clear);
  for (const key of secretNames)
    if (body[key])
      body.clear_secrets = body.clear_secrets.filter((k) => k !== key);
  if (savingSettings) throw Error("Settings are already being saved.");
  savingSettings = true;
  const controls = $$("input, select, textarea, button", form).map(
    (control) => [control, control.disabled],
  );
  controls.forEach(([control]) => {
    control.disabled = true;
  });
  try {
    const result = await api("/settings", "PUT", body);
    if (!form.isConnected) return false;
    settings = result.settings;
    // Reflect normalized paths immediately so a second save matches what is stored.
    $('[name="roots"]', form).value = settings.roots.join("\n");
    dirty = false;
    form.dataset.dirty = "false";
    $("#save-state").textContent = "All changes saved.";
    $('.settings-actions [type="submit"]', form).textContent = settings.roots
      .length
      ? "Save settings"
      : "Save & open library";
    $(".settings-actions", form).hidden = true;
    $("#settings-error").textContent = "";
    form.dataset.clear = "[]";
    for (const name of secretNames) {
      const field = $(`[name="${name}"]`, form);
      field.value = "";
      field.type = "password";
      const reveal = $(`[data-reveal="${name}"]`, form);
      reveal.textContent = "Show";
      reveal.setAttribute("aria-pressed", "false");
      reveal.setAttribute(
        "aria-label",
        reveal.getAttribute("aria-label").replace(/^Hide /, "Show "),
      );
      field.placeholder = settings[name + "_configured"]
        ? "Saved · leave blank to keep"
        : "Not configured";
      field.closest(".secret-field").querySelector("small").textContent =
        settings[name + "_configured"] ? "Saved" : "";
    }
    const summaries = $$(".optional-settings > summary", form);
    for (const summary of summaries) {
      const name = $("span", summary).textContent;
      if (name === "Subtitle downloads")
        $("small", summary).textContent =
          settings.subdl_enabled ||
          settings.subsource_enabled ||
          settings.opensubtitles_enabled
            ? "Sources enabled"
            : "Find missing subtitles";
      if (name === "Plex")
        $("small", summary).textContent = settings.plex_token_configured
          ? "Plex token saved"
          : "Libraries and artwork";
      if (name === "Translation")
        $("small", summary).textContent = settings.translation_enabled
          ? "Enabled · " + settings.translation_model
          : "Translate a missing language";
    }
    updateSecretControls();
    return true;
  } finally {
    controls.forEach(([control, disabled]) => {
      control.disabled = disabled;
    });
    savingSettings = false;
  }
}

$("#content").addEventListener("click", async (event) => {
  const stepper = event.target.closest("button[data-step]");
  if (stepper) {
    const field = $(`#field-${stepper.dataset.field}`);
    if (stepper.disabled || field.disabled) return;
    field.stepUp(Number(stepper.dataset.step));
    field.dispatchEvent(new Event("input", { bubbles: true }));
    field.dispatchEvent(new Event("change", { bubbles: true }));
    return;
  }
  const reveal = event.target.closest("button[data-reveal]");
  if (reveal) {
    const field = $(`[name="${reveal.dataset.reveal}"]`);
    const visible = field.type === "password";
    field.type = visible ? "text" : "password";
    reveal.textContent = visible ? "Hide" : "Show";
    reveal.setAttribute("aria-pressed", String(visible));
    reveal.setAttribute(
      "aria-label",
      reveal
        .getAttribute("aria-label")
        .replace(/^(Show|Hide) /, visible ? "Hide " : "Show "),
    );
    return;
  }
  const clear = event.target.closest("button[data-clear]");
  if (clear) {
    const form = $("#settings-form"),
      values = JSON.parse(form.dataset.clear);
    values.push(clear.dataset.clear);
    form.dataset.clear = JSON.stringify([...new Set(values)]);
    $(`[name="${clear.dataset.clear}"]`).value = "";
    $(`[name="${clear.dataset.clear}"]`).placeholder =
      "Will be removed when you save";
    markDirty();
    updateSecretControls();
    return;
  }
  const button = event.target.closest("[data-action]");
  if (!button) return;
  const action = button.dataset.action;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  try {
    if (action === "combine") $("#combine-dialog").showModal();
    else if (action === "activity") {
      activityStatus = "all";
      activityPage = 0;
      await navigate("activity");
    } else if (["settings", "library", "overview"].includes(action))
      await navigate(action);
    else if (action === "scan") {
      await api("/scan", "POST");
      toast("Checking your library for changes.");
      await refresh(true);
    } else if (action === "browse-folders") {
      $("#folder-dialog").showModal();
      await loadFolder(folderValues()[0] || "");
    } else if (action === "check-folders") {
      const paths = folderValues();
      if (!paths.length) throw Error("Add a media folder first.");
      const results = $("#folder-results");
      results.textContent = "Checking folders…";
      const lines = [];
      for (const path of paths) {
        try {
          const result = await api("/folders/check", "POST", { path });
          lines.push(
            `<p class="help"><strong>${esc(result.path)}</strong><br>${esc(result.message)}</p>`,
          );
        } catch (error) {
          lines.push(
            `<p class="error"><strong>${esc(path)}</strong><br>${esc(error.message)}</p>`,
          );
        }
      }
      if (
        results.isConnected &&
        JSON.stringify(paths) === JSON.stringify(folderValues())
      )
        results.innerHTML = lines.join("");
    } else if (action === "retry-view")
      await navigate(view, {
        title: selectedTitle,
        season: selectedSeason,
        replace: true,
      });
    else if (action === "clear-filters") {
      search = "";
      libraryStatus = libraryKind = "all";
      page = 0;
      $("#search").value = "";
      $("#library-status").value = "all";
      $("#library-kind").value = "all";
      await refresh(true);
      $("#search").focus({ preventScroll: true });
    } else if (action === "all-activity") {
      activityStatus = "all";
      activityPage = 0;
      await refresh(true);
    } else if (action === "select-library") {
      libraryKey = button.dataset.key;
      libraryKind = "all";
      page = 0;
      selectedTitle = null;
      await refresh(true);
    } else if (action === "open-title") {
      await navigate("library", { title: button.dataset.id });
    } else if (action === "home-library") {
      libraryStatus = button.dataset.status;
      librarySort = button.dataset.sort;
      libraryKey = "";
      libraryKind = "all";
      search = "";
      page = 0;
      await navigate("library");
    } else if (action === "choose-languages") {
      await chooseLanguages(button.dataset.id);
    } else if (action === "retry-job") {
      const result = await api("/jobs/" + button.dataset.id + "/retry", "POST");
      toast(
        result.queued
          ? "Added with the same language choices."
          : "This video is already waiting.",
      );
      await refresh(true);
    } else if (action === "back-library") {
      await navigate("library");
    } else if (action === "season") {
      selectedSeason = Number(button.dataset.season);
      history.replaceState(
        null,
        "",
        routeHash(view, selectedTitle, selectedSeason),
      );
      renderSignature = "";
      renderTitle(titleData);
    } else if (action === "queue-title") {
      const r = await api("/catalog/" + button.dataset.id + "/queue", "POST");
      toast(
        r.queued
          ? `${r.queued} videos queued. Previous attempts were skipped. Follow progress in Activity.`
          : "No new attempts added. Use Try again beside a video to retry it, or open Activity for details.",
      );
      await refresh();
    } else if (action === "queue") {
      const r = await api("/items/" + button.dataset.id + "/queue", "POST");
      toast(
        r.queued
          ? dashboard.paused
            ? "Added to the paused queue. Resume it in Activity to start."
            : "Added. Follow progress in Activity."
          : "This video is already queued or its subtitles are available.",
      );
      await refresh();
    } else if (action === "pause") {
      await api("/settings", "PUT", { paused: !dashboard.paused });
      await refresh();
    } else if (action === "cancel") {
      await api("/jobs/" + button.dataset.id + "/cancel", "POST");
      await refresh();
    } else if (action === "preview") {
      previewJob = button.dataset.id;
      previewOffset = 0;
      await showPreview();
    } else if (action === "demo") {
      previewJob = null;
      previewOffset = 0;
      await showPreview();
    } else if (action === "prev" || action === "next") {
      page = Math.max(0, page + (action === "next" ? 1 : -1));
      await refresh(true);
      $("#library-grid")?.scrollIntoView({ block: "start" });
    } else if (action === "activity-prev" || action === "activity-next") {
      activityPage = Math.max(
        0,
        activityPage + (action === "activity-next" ? 1 : -1),
      );
      await refresh(true);
      window.scrollTo(0, 0);
    } else if (action === "discard") renderSettings();
    else if (action === "add-mapping") {
      $("#path-mappings").insertAdjacentHTML("beforeend", mappingRow());
      markDirty();
    } else if (action === "remove-mapping") {
      button.closest("[data-mapping]").remove();
      markDirty();
    } else if (action === "plex-test") {
      $("#plex-result").textContent = "Saving and connecting…";
      await saveSettings();
      const target = $("#plex-result");
      const result = await api("/plex/test", "POST");
      if (!target?.isConnected) return;
      $("#plex-result").textContent =
        `Connected · ${result.libraries.length} libraries`;
      $("#plex-libraries").innerHTML = result.libraries
        .map(
          (l) =>
            `<div class="plex-library"><div>${esc(l.title)}${l.paths.map((p) => `<small>${esc(p)}</small>`).join("")}</div><button type="button" class="secondary small" data-action="add-folders" data-paths="${esc(JSON.stringify(l.paths))}">Use these folders +</button></div>`,
        )
        .join("");
    } else if (action === "add-folders") {
      const field = $('[name="roots"]');
      field.value = [
        ...new Set([
          ...field.value.split("\n").filter(Boolean),
          ...JSON.parse(button.dataset.paths).map((path) =>
            mappedFolder(
              path,
              $$("[data-mapping]", $("#settings-form")).map((row) => ({
                plex: $("[data-plex-path]", row).value,
                local: $("[data-local-path]", row).value,
              })),
            ),
          ),
        ]),
      ].join("\n");
      markDirty();
      $("#save-state").textContent =
        "Folders added. Save to update your library.";
      toast("Folders added. Check that Family Subs can open them, then save.");
    } else if (action === "translation-test") {
      await saveSettings();
      $("#translation-result").textContent = "Translating the sample…";
      const target = $("#translation-result");
      const result = await api("/translation/test", "POST");
      if (!target?.isConnected) return;
      $("#translation-result").textContent = result.text;
    }
  } catch (error) {
    toast(error.message);
    if (action === "plex-test" && $("#plex-result"))
      $("#plex-result").textContent = error.message;
    if (action === "translation-test" && $("#translation-result"))
      $("#translation-result").textContent = error.message;
    if ($("#settings-error")) $("#settings-error").textContent = error.message;
  } finally {
    button.disabled = action === "scan" && dashboard.scanning;
    button.removeAttribute("aria-busy");
  }
});
function folderValues() {
  return [
    ...new Set(
      $('[name="roots"]')
        .value.split("\n")
        .map((path) => path.trim())
        .filter(Boolean),
    ),
  ];
}
let folderSelection = null;
let folderRevision = 0;
async function loadFolder(path) {
  const revision = ++folderRevision;
  folderSelection = null;
  $("#use-folder").disabled = true;
  $("#folder-up").disabled = true;
  $("#folder-error").textContent = "";
  $("#folder-location").value = path;
  $("#folder-list").replaceChildren();
  $("#folder-note").textContent = "Opening folder…";
  try {
    const result = await api("/folders/browse", "POST", { path });
    if (revision !== folderRevision || !$("#folder-dialog").open) return;
    folderSelection = result;
    $("#folder-location").value = result.path;
    $("#folder-up").disabled = !result.parent;
    $("#use-folder").disabled = false;
    $("#folder-list").innerHTML = result.folders
      .map(
        (folder) =>
          `<button type="button" class="secondary folder-entry" data-folder="${esc(folder.path)}"><span class="folder-name">${esc(folder.name)}</span>${icon("arrow-right")}</button>`,
      )
      .join("");
    $("#folder-note").textContent = result.truncated
      ? "This folder has many entries. Enter a folder location above if yours is not listed."
      : result.folders.length
        ? "Open a subfolder, or use the current folder."
        : "No visible subfolders. You can use the current folder.";
  } catch (error) {
    if (revision !== folderRevision || !$("#folder-dialog").open) return;
    $("#folder-error").textContent = error.message;
    $("#folder-note").textContent =
      "Enter another location above, or open your home folder.";
  }
}
$("#folder-location").addEventListener("input", () => {
  // A newly typed path must never confirm a previous selection or late reply.
  folderRevision++;
  folderSelection = null;
  $("#use-folder").disabled = $("#folder-up").disabled = true;
  $("#folder-list").replaceChildren();
  $("#folder-error").textContent = "";
  $("#folder-note").textContent = "Open this folder to check its location.";
});
$("#folder-location-form").addEventListener("submit", (event) => {
  event.preventDefault();
  loadFolder($("#folder-location").value);
});
$("#folder-list").addEventListener("click", (event) => {
  const button = event.target.closest("[data-folder]");
  if (button) loadFolder(button.dataset.folder);
});
$("#folder-up").addEventListener("click", () => {
  if (folderSelection?.parent) loadFolder(folderSelection.parent);
});
$("#folder-home").addEventListener("click", () => loadFolder(""));
for (const id of ["close-folder", "cancel-folder"]) {
  $("#" + id).addEventListener("click", () => $("#folder-dialog").close());
}
$("#folder-dialog").addEventListener("close", () => {
  folderRevision++;
});
$("#use-folder").addEventListener("click", async () => {
  if (!folderSelection) return;
  const path = folderSelection.path;
  const revision = folderRevision;
  const button = $("#use-folder");
  button.disabled = true;
  button.textContent = "Checking folder…";
  try {
    const result = await api("/folders/check", "POST", { path });
    if (revision !== folderRevision || !$("#folder-dialog").open) return;
    $('[name="roots"]').value = [
      ...new Set([...folderValues(), result.path]),
    ].join("\n");
    markDirty();
    $("#folder-results").textContent = result.message;
    $("#folder-dialog").close();
    toast("Folder checked and added. Save to connect your library.");
  } catch (error) {
    if (revision === folderRevision && $("#folder-dialog").open)
      $("#folder-error").textContent = error.message;
  } finally {
    button.textContent = "Use this folder";
    button.disabled = !folderSelection;
  }
});
setupCombine($("#combine-dialog"), api, async (result) => {
  previewJob = null;
  previewOffset = 0;
  combined = result;
  await showPreview();
});
let previewRevision = 0;
let previewReview = false;
let previousFullPage = 0;
const previewDialog = $("#preview-dialog");
const previewButtons = $$(".preview-pagination button, #preview-review");
previewDialog.addEventListener("close", () => {
  previewRevision++;
  previewButtons.forEach((button) => (button.disabled = false));
  previewReview = false;
  previousFullPage = 0;
  combined = null;
  $("#preview-cues").replaceChildren();
  $("#preview-filename").textContent = "";
  $("#preview-warning").replaceChildren();
});
function combinedPage() {
  const cues = previewReview
    ? combined.cues.filter((cue) => cue.issues?.length)
    : combined.cues;
  return {
    ...combined,
    total: cues.length,
    offset: previewOffset,
    cues: cues.slice(previewOffset, previewOffset + 50),
  };
}
async function showPreview({ paging = false } = {}) {
  $("#preview-error").textContent = "";
  const revision = ++previewRevision;
  const navigation = navigationRevision;
  const result = combined
    ? combinedPage()
    : await api(
        previewJob
          ? `/jobs/${previewJob}/preview?offset=${previewOffset}${previewReview ? "&review=true" : ""}`
          : "/demo",
      );
  // The browser clears dialog.open before it dispatches the close event.
  // A late page response must never reopen a dismissed preview.
  if (
    (paging && !previewDialog.open) ||
    revision !== previewRevision ||
    navigation !== navigationRevision ||
    $("#shell").hidden
  )
    return;
  previewTotal = result.total;
  previewOffset = result.offset;
  $("#preview-title").textContent =
    previewJob || combined ? "Subtitle preview" : "Subtitle example";
  $("#preview-instructions").textContent = combined
    ? "Download the SRT and select it in your video player."
    : previewJob
      ? "Saved beside your video. Select this subtitle track in your player, or download a copy."
      : "An example of two languages in one subtitle track.";
  $("#preview-file").hidden = !previewJob && !combined;
  $("#preview-filename").textContent =
    previewJob || combined ? result.filename : "";
  $("#preview-warning").innerHTML =
    (result.warnings.length
      ? `<div class="notice warning">${result.warnings.map(esc).join("<br>")}</div>`
      : "") +
    ((result.notes || []).length
      ? `<details class="job-details"><summary>Details</summary><ul>${result.notes.map((note) => `<li>${esc(note)}</li>`).join("")}</ul></details>`
      : "");
  const review = $("#preview-review");
  review.hidden = !result.review_count && !previewReview;
  review.textContent = previewReview
    ? `Show all ${result.all_count} captions`
    : `Check ${result.review_count} ${result.review_count === 1 ? "caption" : "captions"}`;
  $("#preview-cues").innerHTML = result.cues
    .map(
      (c) =>
        `<div class="preview-cue" tabindex="-1"><span class="preview-time"><span>${esc(c.start)}</span><span>${esc(c.end)}</span></span><div class="preview-lines">${c.issues?.length ? `<div class="cue-issues">${c.issues.map(esc).join(" · ")}${previewReview ? `<button class="quiet" data-context="${Number(c.index)}" aria-label="Show caption ${Number(c.index) + 1} in context">Show in context</button>` : ""}</div>` : ""}<span class="preview-text">${c.text
          .split("\n")
          .map((line) => `<span dir="auto">${esc(line)}</span>`)
          .join("\n")}</span></div></div>`,
    )
    .join("");
  $("#preview-count").textContent =
    result.total === 0
      ? "No captions to check"
      : result.total === 1
        ? "1 caption"
        : `${result.offset + 1}–${result.offset + result.cues.length} of ${result.total} ${previewReview ? "to check" : "captions"}`;
  $("#preview-more").hidden =
    result.offset + result.cues.length >= result.total;
  $("#preview-previous").hidden = result.offset === 0;
  $("#preview-first").hidden = result.offset <= 50;
  $("#preview-last").hidden = result.offset + 100 >= result.total;
  if (!paging && !previewDialog.open) previewDialog.showModal();
  $("#preview-body").scrollTop = 0;
}
$("#close-preview").addEventListener("click", () => previewDialog.close());
function showPreviewError(error) {
  if (previewDialog.open) {
    $("#preview-error").textContent = error.message;
    $("#preview-body").scrollTop = 0;
  } else {
    toast(error.message);
  }
}
$("#download-subtitles").addEventListener("click", async () => {
  if (!previewJob && !combined) return;
  const button = $("#download-subtitles");
  const filename = $("#preview-filename").textContent;
  $("#preview-error").textContent = "";
  button.disabled = true;
  try {
    const blob = combined
      ? new Blob([combined.content], {
          type: "application/x-subrip;charset=utf-8",
        })
      : await api(`/jobs/${previewJob}/download`, "GET", undefined, "blob");
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (error) {
    showPreviewError(error);
  } finally {
    button.disabled = false;
  }
});
$("#preview-more").addEventListener("click", async () => {
  await changePreviewPage(50);
});
$("#preview-previous").addEventListener("click", () => changePreviewPage(-50));
$("#preview-first").addEventListener("click", () =>
  changePreviewPage(-previewOffset),
);
$("#preview-last").addEventListener("click", () =>
  changePreviewPage(Math.floor((previewTotal - 1) / 50) * 50 - previewOffset),
);
$("#preview-review").addEventListener("click", () => {
  if (!previewReview) previousFullPage = previewOffset;
  changePreviewPage(
    (previewReview ? previousFullPage : 0) - previewOffset,
    !previewReview,
  );
});
$("#preview-cues").addEventListener("click", (event) => {
  const button = event.target.closest("[data-context]");
  if (!button || !previewReview || $("#preview-review").disabled) return;
  const index = Number(button.dataset.context);
  changePreviewPage(Math.floor(index / 50) * 50 - previewOffset, false, index);
});
async function changePreviewPage(delta, review = previewReview, focus = null) {
  const previous = previewOffset;
  const wasReview = previewReview;
  previewReview = review;
  const revision = previewRevision + 1;
  previewOffset = Math.max(0, previewOffset + delta);
  previewButtons.forEach((button) => (button.disabled = true));
  try {
    await showPreview({ paging: true });
    if (revision === previewRevision && previewDialog.open && focus !== null) {
      const target = $("#preview-cues").children[focus - previewOffset];
      target?.focus({ preventScroll: true });
      target?.scrollIntoView({ block: "center" });
    }
  } catch (error) {
    if (revision !== previewRevision || !previewDialog.open) return;
    previewOffset = previous;
    previewReview = wasReview;
    showPreviewError(error);
  } finally {
    if (revision === previewRevision)
      previewButtons.forEach((button) => (button.disabled = false));
  }
}
window.addEventListener("beforeunload", (event) => {
  if (dirty) {
    event.preventDefault();
    event.returnValue = "";
  }
});
setInterval(() => {
  if (!document.hidden) refresh();
}, 5000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh(true);
});
function start() {
  boot().catch(() => {
    $("#startup").hidden = false;
    $("#startup-message").textContent =
      "Could not reach Family Subs. Check that the service is running, then retry.";
  });
}
$("#retry-connection").addEventListener("click", start);
start();

// Brand navigation follows the same unsaved-settings guard as the sidebar.
$("#shell .brand").addEventListener("click", (event) => {
  event.preventDefault();
  navigate("overview").catch((error) => toast(error.message));
});

let languageItem = null,
  languageDefaults = null;
function describeLanguages(options = {}, pair = "") {
  const codes = pair
    ? pair.split(" + ")
    : [options.top_language, options.bottom_language];
  return codes
    .map(
      (code) =>
        lang(code) +
        (code === "zh-Hant" && options.chinese_style
          ? ` (${options.chinese_style})`
          : ""),
    )
    .join(" + ");
}
let languageRevision = 0;
async function chooseLanguages(itemId) {
  const revision = ++languageRevision;
  const navigation = navigationRevision;
  const data = await api("/items/" + itemId + "/languages");
  if (
    revision !== languageRevision ||
    navigation !== navigationRevision ||
    $("#shell").hidden
  )
    return;
  languageItem = itemId;
  languageDefaults = data.defaults;
  $("#video-language-fields").innerHTML =
    languagePicker.markup(
      "video-top",
      "",
      "Top line",
      data.selected.top_language,
    ) +
    swapLanguagesButton("video") +
    languagePicker.markup(
      "video-bottom",
      "",
      "Bottom line",
      data.selected.bottom_language,
    );
  $("#video-chinese").value = data.selected.chinese_style;
  $("#use-default-languages").checked = !data.custom;
  const files = data.files || [];
  $("#video-files").hidden = !files.length;
  $("#file-languages").innerHTML = files
    .map(
      (file) =>
        `<label><span dir="auto">${esc(file.name)}</span><select data-file-id="${esc(file.id)}"></select></label>`,
    )
    .join("");
  $("#language-error").textContent = "";
  updateLanguageChoice();
  const assigned = data.selected.file_languages || {};
  for (const select of $$("#file-languages select")) {
    select.value = assigned[select.dataset.fileId] || "";
  }
  if (
    Object.keys(assigned).some((key) => !files.some((file) => file.id === key))
  ) {
    $("#language-error").textContent =
      "A subtitle file has changed or is missing. Check your choices before continuing.";
  }
  $("#language-dialog").showModal();
}
function updateLanguageChoice() {
  const usual = $("#use-default-languages").checked;
  $("#language-error").textContent = "";
  const top = usual ? languageDefaults.top_language : $("#video-top").value;
  const bottom = usual
    ? languageDefaults.bottom_language
    : $("#video-bottom").value;
  for (const select of $$("#file-languages select")) {
    const previous = select.value;
    const pair = [...new Set([top, bottom])];
    select.replaceChildren(
      new Option("Leave unused", ""),
      ...pair.map((code) => new Option(lang(code), code)),
    );
    if (pair.includes(previous)) select.value = previous;
  }
  for (const id of ["#video-top", "#video-bottom", "#video-chinese"])
    $(id).disabled = usual;
  languagePicker.sync($("#video-top"));
  languagePicker.sync($("#video-bottom"));
  $("#custom-languages").hidden = usual;
  $("#usual-language-pair").hidden = !usual;
  $("#usual-language-pair").textContent = describeLanguages(
    languageDefaults || {},
  );
  $("#video-chinese-label").hidden =
    usual ||
    ![$("#video-top").value, $("#video-bottom").value].includes("zh-Hant");
  languagePicker.summary($("#video-language-support"), [top, bottom]);
}
$("#use-default-languages").addEventListener("change", updateLanguageChoice);
$("#language-form").addEventListener("change", (event) => {
  if (["video-top", "video-bottom"].includes(event.target.id))
    updateLanguageChoice();
});
for (const id of ["#close-languages", "#cancel-languages"])
  $(id).addEventListener("click", () => $("#language-dialog").close());
$("#language-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("#create-with-languages").disabled = true;
  const preferences = $("#use-default-languages").checked
    ? {}
    : {
        top_language: $("#video-top").value,
        bottom_language: $("#video-bottom").value,
        chinese_style: $("#video-chinese").value,
      };
  try {
    const assigned = {};
    for (const select of $$("#file-languages select")) {
      if (!select.value) continue;
      if (Object.values(assigned).includes(select.value))
        throw Error("Choose just one file for each language.");
      assigned[select.dataset.fileId] = select.value;
    }
    if (Object.keys(assigned).length) {
      if ($("#use-default-languages").checked)
        Object.assign(preferences, languageDefaults);
      preferences.file_languages = assigned;
    }
    if (
      preferences.top_language &&
      preferences.top_language === preferences.bottom_language
    )
      throw Error("Choose two different languages.");
    const result = await api("/items/" + languageItem + "/queue", "POST", {
      preferences,
    });
    $("#language-dialog").close();
    toast(
      result.queued
        ? "Added with your chosen languages."
        : "These subtitles are already available.",
    );
    await refresh(true);
  } catch (error) {
    $("#language-error").textContent = error.message;
  } finally {
    $("#create-with-languages").disabled = false;
  }
});
