"""Offline language catalogue and explicit subtitle-service mappings.

The bundled catalogue covers familiar modern languages and useful regional choices.
Service codes are separate: unknown codes must never become unfiltered searches.
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

DATA = json.loads((Path(__file__).parent / "data/languages.json").read_text(encoding="utf-8"))
LANGUAGES = {code: entry["name"] for code, entry in DATA["languages"].items()}
ALIASES = {code: set(entry["aliases"]) for code, entry in DATA["languages"].items()}
SEARCH_NAMES = {code: entry["search_names"] for code, entry in DATA["languages"].items()}
CANONICAL = {alias: code for code, aliases in ALIASES.items() for alias in aliases}
CANONICAL.update({code.lower(): code for code in LANGUAGES})
LANGUAGES = dict(sorted(LANGUAGES.items(), key=lambda item: item[1].casefold()))
DOWNLOAD_PROVIDERS = DATA["providers"]


def _local_label(value):
    return unicodedata.normalize("NFC", value.strip()).casefold().replace("_", "-")


def _local_names():
    names = {}
    for code, entry in DATA["languages"].items():
        for name in (entry["name"], entry.get("native_name"), *entry["search_names"]):
            if name:
                names.setdefault(_local_label(name), set()).add(code.lower())
    return {name: next(iter(codes)) for name, codes in names.items() if len(codes) == 1}


LOCAL_NAMES = _local_names()


def local_tag(value):
    """Accept complete, unambiguous language names as well as file and stream codes."""
    label = _local_label(value)
    return LOCAL_NAMES.get(label, label)


def canonical_language(value: str) -> str:
    """Use one stable code per choice, including ISO three-letter/legacy aliases."""
    code = CANONICAL.get(value.strip().lower().replace("_", "-"))
    if code is None:
        raise ValueError("Choose a language from the language picker")
    return code


def local_match_score(language: str, tag: str) -> int | None:
    """Match labelled text without silently swapping a requested region or script."""
    tag = tag.casefold().replace("_", "-")
    aliases = ALIASES[language]
    if tag in aliases:
        return 0
    # A general language accepts a regional label; a specific choice needs that label.
    if "-" not in language and tag.split("-", 1)[0] in aliases:
        return 1
    # Accept Bokmål as a fallback without ranking it above a Norwegian-labelled track.
    if language == "no" and tag.split("-", 1)[0] in ALIASES["nb"]:
        return 2
    return None


def download_codes(provider: str, language: str) -> tuple[str, ...]:
    return tuple(DOWNLOAD_PROVIDERS[provider]["languages"].get(language, ()))


def provider_language_matches(provider: str, language: str, reported: str) -> bool:
    def normalized(value):
        return re.sub(r"[\W_]+", "", value.casefold())

    data = DOWNLOAD_PROVIDERS[provider]
    codes = download_codes(provider, language)
    names = [LANGUAGES[language], *SEARCH_NAMES[language], *codes]
    names.extend(data["names"].get(code, "") for code in codes)
    if language.startswith("zh-"):
        names.extend(["chinese_bg_code", "big_5_code"])
        if provider == "subdl":
            names.extend(["ZH", "ZH_BG", "Traditional Chinese", "Simplified Chinese"])
    return bool(reported) and normalized(reported) in {normalized(name) for name in names if name}


def catalogue_details():
    """Compact offline metadata; service coverage never restricts local language choices."""
    return {
        "aliases": {code: sorted(ALIASES[code] | set(SEARCH_NAMES[code])) for code in LANGUAGES},
        "native_names": {
            code: entry["native_name"]
            for code, entry in DATA["languages"].items()
            if entry.get("native_name")
        },
        "providers": {
            key: {"label": data["label"], "languages": list(data["languages"])}
            for key, data in DOWNLOAD_PROVIDERS.items()
        },
        "reviewed": DATA["reviewed"],
    }
