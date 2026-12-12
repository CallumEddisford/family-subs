import { escapeHtml as esc } from "./ui.js";

const normalize = (value) =>
  String(value)
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replaceAll("_", "-");

export function languageIndex(languages, aliases = {}, names = {}) {
  const nativeNames = new Map(Object.entries(names));
  if (globalThis.Intl?.DisplayNames) {
    try {
      for (const code of Intl.DisplayNames.supportedLocalesOf(
        Object.keys(languages),
        { localeMatcher: "lookup" },
      )) {
        if (!nativeNames.has(code))
          nativeNames.set(
            code,
            new Intl.DisplayNames([code], { type: "language" }).of(code),
          );
      }
    } catch {
      /* English names and ISO aliases remain searchable on older devices. */
    }
  }
  return Object.entries(languages).map(([code, name]) => {
    const native = nativeNames.get(code) || "";
    return {
      code,
      name,
      native: native === name || native === code ? "" : native,
      terms: [code, name, native, ...(aliases[code] || [])]
        .filter(Boolean)
        .map(normalize),
    };
  });
}

export function searchLanguages(index, query, selected = "") {
  const term = normalize(query.trim());
  const words = term.split(/\s+/).filter(Boolean);
  const score = (item) => {
    if (!term)
      return item.code === selected ? 0 : item.code.length === 2 ? 1 : 2;
    if (item.terms.includes(term)) return 0;
    if (item.terms.some((text) => text.startsWith(term))) return 1;
    return 2;
  };
  return index
    .filter((item) =>
      words.every((word) => item.terms.some((text) => text.includes(word))),
    )
    .sort(
      (a, b) =>
        score(a) - score(b) ||
        a.name.localeCompare(b.name) ||
        a.code.localeCompare(b.code),
    );
}

export function downloadAvailability(code, providers, settings) {
  const listed = Object.entries(providers).filter(([, provider]) =>
    provider.languages.includes(code),
  );
  if (!listed.length)
    return "No listed service. Use a local subtitle or translation.";
  const enabled = listed
    .filter(([key]) => settings[key + "_enabled"])
    .map(([, provider]) => provider.label);
  if (enabled.length)
    return enabled.join(" · ") + ". Availability varies by title.";
  return (
    "Off for this language. Available from " +
    listed.map(([, provider]) => provider.label).join(" · ") +
    "."
  );
}

export class LanguagePicker {
  constructor(dialog, getSettings) {
    this.dialog = dialog;
    this.getSettings = getSettings;
    this.input = dialog.querySelector("input");
    this.list = dialog.querySelector('[role="listbox"]');
    this.count = dialog.querySelector("[data-language-count]");
    this.support = dialog.querySelector("[data-language-support]");
    this.more = dialog.querySelector("[data-language-more]");
    this.languages = {};
    this.info = { providers: {}, aliases: {} };
    this.index = [];
    this.input.addEventListener("input", () => this.search());
    this.input.addEventListener("keydown", (event) => {
      if (event.isComposing) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        this.dialog.close();
      } else if (["ArrowDown", "ArrowUp"].includes(event.key)) {
        event.preventDefault();
        this.active = Math.max(
          0,
          Math.min(
            this.matches.length - 1,
            this.active + (event.key === "ArrowDown" ? 1 : -1),
          ),
        );
        if (this.active >= this.limit) {
          this.limit += 40;
          this.render();
        } else this.highlight();
      } else if (event.key === "Enter") {
        event.preventDefault();
        if (this.matches[this.active])
          this.select(this.matches[this.active].code);
      }
    });
    this.list.addEventListener("click", (event) => {
      const option = event.target.closest("[data-language-code]");
      if (option) this.select(option.dataset.languageCode);
    });
    this.more.addEventListener("click", () => {
      this.active = this.limit;
      this.limit += 40;
      this.render();
      this.input.focus();
    });
    dialog
      .querySelector("[data-language-close]")
      .addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => event.stopPropagation());
    dialog.addEventListener("close", () => {
      this.input.setAttribute("aria-expanded", "false");
      this.input.removeAttribute("aria-activedescendant");
      this.trigger?.setAttribute("aria-expanded", "false");
      if (
        this.trigger?.isConnected &&
        !this.trigger.disabled &&
        !document.querySelector("#shell")?.hidden
      )
        this.trigger.focus({ preventScroll: true });
      this.field = null;
    });
    document.addEventListener("click", (event) => {
      const trigger = event.target.closest("[data-language-field]");
      if (trigger && !trigger.disabled)
        this.open(document.getElementById(trigger.dataset.languageField));
    });
    document.addEventListener("keydown", (event) => {
      const trigger = event.target.closest("[data-language-field]");
      if (trigger && !trigger.disabled && event.key === "ArrowDown") {
        event.preventDefault();
        this.open(document.getElementById(trigger.dataset.languageField));
      }
    });
  }

  configure(languages, info = this.info) {
    const signature = JSON.stringify([languages, info]);
    if (signature === this.signature) return;
    this.signature = signature;
    this.languages = languages;
    this.info = info;
    this.index = languageIndex(languages, info.aliases, info.native_names);
  }

  markup(id, name, label, value) {
    return `<div class="language-field"><span id="${id}-label">${esc(label)}</span>
      <input type="hidden" id="${id}" ${name ? `name="${name}"` : ""} value="${esc(value)}">
      <button type="button" class="language-select" aria-labelledby="${id}-label" aria-describedby="${id}-value" aria-haspopup="dialog" aria-controls="language-picker-dialog" aria-expanded="false" data-language-field="${id}">
        <span id="${id}-value" data-language-value>${esc(this.languages[value] || value)}</span><span class="ui-icon icon-chevron-down" aria-hidden="true"></span>
      </button></div>`;
  }

  sync(field) {
    const trigger = document.querySelector(
      `[data-language-field="${field.id}"]`,
    );
    if (!trigger) return;
    trigger.querySelector("[data-language-value]").textContent =
      this.languages[field.value] || field.value;
    trigger.disabled = field.disabled;
  }

  summary(element, codes, settings = this.getSettings()) {
    if (codes[0] === codes[1]) {
      element.innerHTML =
        '<p class="error">Choose two different languages.</p>';
      return;
    }
    const expanded = element.querySelector("details")?.open;
    const translation = settings.translation_enabled
      ? "Uses your chosen model. Language support and quality vary."
      : "Off · optional. Language support depends on your chosen model.";
    element.innerHTML = `<details class="source-guide" ${expanded ? "open" : ""}><summary>Where do subtitles come from?</summary><dl class="language-support">
      <div><dt>Local subtitles</dt><dd>For <code>Film.mkv</code>, add <code>Film.${esc(codes[0])}.srt</code> and <code>Film.${esc(codes[1])}.srt</code> in the same folder. WebVTT files also work. To read tracks inside a video, install FFmpeg and FFprobe.</dd></div>
      <div><dt>Downloads</dt><dd>${[...new Set(codes)].map((code) => `<p><strong>${esc(this.languages[code] || code)}:</strong> ${esc(downloadAvailability(code, this.info.providers, settings))}</p>`).join("")}</dd></div>
      <div><dt>Translation</dt><dd>${esc(translation)}</dd></div></dl></details>`;
  }

  open(field) {
    if (!field || field.disabled) return;
    this.field = field;
    this.trigger = document.querySelector(
      `[data-language-field="${field.id}"]`,
    );
    this.trigger.setAttribute("aria-expanded", "true");
    this.dialog.querySelector("h2").textContent = "Choose a language";
    this.input.value = "";
    this.dialog.showModal();
    this.search();
    this.input.focus();
  }

  search() {
    this.matches = searchLanguages(
      this.index,
      this.input.value,
      this.field?.value,
    );
    this.limit = 40;
    this.active = this.matches.length ? 0 : -1;
    this.render();
    this.list.scrollTop = 0;
  }

  render() {
    this.list.innerHTML = this.matches
      .slice(0, this.limit)
      .map(
        (item, i) =>
          `<button type="button" role="option" tabindex="-1" id="language-result-${i}" data-language-code="${esc(item.code)}" aria-selected="${i === this.active}">
        <span>${esc(item.name)}${item.native ? `<small dir="auto">${esc(item.native)}</small>` : ""}</span><small>${esc(item.code)}</small></button>`,
      )
      .join("");
    const shown = Math.min(this.limit, this.matches.length);
    this.count.textContent = this.matches.length
      ? `${shown} of ${this.matches.length.toLocaleString()} languages`
      : "No languages found. Try another name or a language code.";
    this.more.hidden = shown >= this.matches.length;
    this.highlight();
  }

  highlight() {
    for (const [i, option] of [...this.list.children].entries())
      option.setAttribute("aria-selected", String(i === this.active));
    const option = this.list.children[this.active];
    this.input.setAttribute(
      "aria-expanded",
      String(Boolean(this.matches.length)),
    );
    if (!option) {
      this.input.removeAttribute("aria-activedescendant");
      this.support.replaceChildren();
      return;
    }
    this.input.setAttribute("aria-activedescendant", option.id);
    option.scrollIntoView({ block: "nearest" });
    const code = this.matches[this.active].code;
    this.support.innerHTML = `<p><strong>Local subtitles:</strong> <code>Film.${esc(code)}.srt</code></p>
      <p><strong>Downloads:</strong> ${esc(downloadAvailability(code, this.info.providers, this.getSettings()))}</p>
      <p><strong>Translation:</strong> Check that your service supports this language.</p>`;
  }

  select(code) {
    const field = this.field;
    if (!field?.isConnected || field.disabled) {
      this.dialog.close();
      return;
    }
    const changed = field.value !== code;
    field.value = code;
    this.sync(field);
    this.dialog.close();
    if (changed) {
      field.dispatchEvent(new Event("input", { bubbles: true }));
      field.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }
}
