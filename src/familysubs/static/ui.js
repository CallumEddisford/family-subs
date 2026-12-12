/** Small, dependency-free helpers shared by the dashboard and its tests. */
export function escapeHtml(value) {
  return String(value ?? "").replace(
    /[&<>"']/g,
    (character) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[character],
  );
}

export function timeAgo(timestamp, now = Date.now()) {
  if (!timestamp) return "Not updated yet";
  const minutes = Math.max(0, Math.floor((now / 1000 - timestamp) / 60));
  if (minutes < 1) return "Just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 1440) return `${Math.floor(minutes / 60)} hr ago`;
  const days = Math.floor(minutes / 1440);
  return days === 1 ? "1 day ago" : `${days} days ago`;
}

/** Invalidate in-flight reads when navigation or filters change. */
export class RequestGate {
  revision = 0;
  next() {
    return ++this.revision;
  }
  current(revision) {
    return revision === this.revision;
  }
}

/** Small hash routes keep bookmarked titles and browser history useful. */
export function parseRoute(hash) {
  const [path, query = ""] = hash.replace(/^#/, "").split("?");
  const [view, title] = path.split("/");
  const season = new URLSearchParams(query).get("season");
  return {
    view: ["overview", "library", "activity", "settings"].includes(view)
      ? view
      : "overview",
    title:
      view === "library" && /^[a-f0-9]{24}$/.test(title || "") ? title : null,
    season: season !== null && /^\d{1,5}$/.test(season) ? Number(season) : null,
  };
}

export function routeHash(view, title = null, season = null) {
  return `#${view}${view === "library" && title ? `/${title}${season !== null ? `?season=${season}` : ""}` : ""}`;
}

/** Translate a Plex folder using the same longest-component rule as the server. */
export function mappedFolder(value, mappings) {
  const normalize = (path) => path.replaceAll("\\", "/").replace(/\/+$/, "");
  const source = normalize(value);
  const windows = /^[a-z]:/i.test(source) || value.startsWith("\\\\");
  const comparable = windows ? source.toLowerCase() : source;
  for (const mapping of [...mappings].sort(
    (a, b) => normalize(b.plex).length - normalize(a.plex).length,
  )) {
    if (!mapping.plex.trim() || !mapping.local.trim()) continue;
    const base = normalize(mapping.plex.trim());
    const key = windows ? base.toLowerCase() : base;
    if (comparable !== key && !comparable.startsWith(key + "/")) continue;
    if (comparable === key) return mapping.local.trim();
    const local = mapping.local.trim().replace(/[\\/]+$/, "");
    const separator = local.includes("\\") ? "\\" : "/";
    return local + source.slice(base.length).replaceAll("/", separator);
  }
  return value;
}

/** Keep older saved activity readable without rewriting the original history. */
export function friendlyMessage(message, languages) {
  const text = String(message || "");
  const legacy = text.match(/^Missing ([\w, -]+)\. Add matching SRT files/);
  if (legacy) {
    const codes = legacy[1].split(",").map((code) => code.trim());
    if (codes.every((code) => languages[code])) {
      return `Could not find ${codes.map((code) => languages[code]).join(" or ")} subtitles. Add a matching subtitle file or turn on subtitle downloads in Settings. Translation can help once one language is available.`;
    }
  }
  return text;
}
