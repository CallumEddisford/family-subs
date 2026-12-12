import assert from "node:assert/strict";
import test from "node:test";
import {
  escapeHtml,
  timeAgo,
  RequestGate,
  friendlyMessage,
} from "../../src/familysubs/static/ui.js";

test("external metadata is escaped for text and quoted attributes", () => {
  assert.equal(
    escapeHtml("<img src=\"x\" onerror='evil'>&"),
    "&lt;img src=&quot;x&quot; onerror=&#39;evil&#39;&gt;&amp;",
  );
  assert.equal(escapeHtml(null), "");
});
test("an older response cannot replace a newer navigation or filter request", () => {
  const gate = new RequestGate();
  const old = gate.next(),
    current = gate.next();
  assert.equal(gate.current(old), false);
  assert.equal(gate.current(current), true);
  gate.next();
  assert.equal(gate.current(current), false);
});
test("sync ages handle missing and future timestamps", () => {
  assert.equal(timeAgo(null, 100000), "Not updated yet");
  assert.equal(timeAgo(110, 100000), "Just now");
  assert.equal(timeAgo(1, 86401000), "1 day ago");
  assert.equal(timeAgo(1, 172801000), "2 days ago");
});

test("saved preview-release errors use full language names", () => {
  const message = friendlyMessage(
    "Missing zh-Hant, en. Add matching SRT files, configure downloads.",
    { "zh-Hant": "Traditional Chinese", en: "English" },
  );
  assert.match(message, /Traditional Chinese or English/);
  assert.doesNotMatch(message, /zh-Hant/);
  assert.equal(friendlyMessage("An unrelated error", {}), "An unrelated error");
});

test("bookmarked titles and seasons round trip; unknown routes stay safe", async () => {
  const { parseRoute, routeHash } =
    await import("../../src/familysubs/static/ui.js");
  const key = "a1".repeat(12);
  assert.deepEqual(parseRoute(routeHash("library", key, 0)), {
    view: "library",
    title: key,
    season: 0,
  });
  assert.deepEqual(parseRoute("#settings"), {
    view: "settings",
    title: null,
    season: null,
  });
  assert.deepEqual(parseRoute("#library/<script>?season=-1"), {
    view: "library",
    title: null,
    season: null,
  });
  assert.equal(parseRoute("#unknown").view, "overview");
});

test("Plex folder shortcuts honor mappings and component boundaries", async () => {
  const { mappedFolder } = await import("../../src/familysubs/static/ui.js");
  const mappings = [
    { plex: "/volume/media", local: "/media" },
    { plex: "/volume/media/TV", local: "/tv" },
  ];
  assert.equal(mappedFolder("/volume/media/TV/Show", mappings), "/tv/Show");
  assert.equal(mappedFolder("/volume/media2", mappings), "/volume/media2");
  assert.equal(
    mappedFolder("D:\\Media\\Movies", [{ plex: "d:\\media", local: "/media" }]),
    "/media/Movies",
  );
  assert.equal(
    mappedFolder("/volume/media", [{ plex: "/volume/media", local: "/" }]),
    "/",
  );
});

// Search is local, accent-insensitive and accepts names and ISO aliases.
const { languageIndex, searchLanguages, downloadAvailability } =
  await import("../../src/familysubs/static/language-picker.js");
test("language search finds names, native names, aliases and specific regions", () => {
  const index = languageIndex(
    {
      cy: "Welsh",
      fa: "Persian",
      pt: "Portuguese",
      "pt-BR": "Portuguese (Brazil)",
      mi: "Māori",
    },
    { cy: ["cym", "wel"], fa: ["Farsi"] },
  );
  for (const query of ["Welsh", "cym", "Cymraeg"])
    assert.equal(searchLanguages(index, query)[0].code, "cy");
  assert.equal(searchLanguages(index, "farsi")[0].code, "fa");
  assert.equal(searchLanguages(index, "portuguese brazil")[0].code, "pt-BR");
  assert.equal(searchLanguages(index, "pt_br")[0].code, "pt-BR");
  assert.equal(searchLanguages(index, "maori")[0].code, "mi");
  assert.deepEqual(searchLanguages(index, "does-not-exist"), []);
  assert.equal(searchLanguages(index, "", "fa")[0].code, "fa");
});
test("download availability separates provider coverage from enabled settings", () => {
  const providers = {
    subsource: { label: "SubSource", languages: ["cy", "en"] },
  };
  assert.match(downloadAvailability("cy", providers, {}), /Off.*SubSource/);
  assert.match(
    downloadAvailability("cy", providers, { subsource_enabled: true }),
    /^SubSource.*varies by title/,
  );
  assert.match(
    downloadAvailability("aaa", providers, { subsource_enabled: true }),
    /No listed service/,
  );
});
