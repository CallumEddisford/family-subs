"""Per-video language choices and immutable language snapshots on queued attempts."""

import hashlib
import json
import re

from pydantic import ValidationError

from .config import Settings
from .subtitles import SubtitleError

LANGUAGE_FIELDS = ("top_language", "bottom_language", "chinese_style")


def language_options(settings, options=None):
    result = {key: getattr(settings, key) for key in LANGUAGE_FIELDS}
    if options and options.get("file_languages"):
        result["file_languages"] = options["file_languages"]
    return result


def recipe(settings, options):
    # Old signatures must keep deduplicating automatic and bulk jobs.
    files = options.get("file_languages")
    if not files:
        return settings.recipe()
    return (
        settings.recipe()
        + ":"
        + hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()[:16]
    )


def apply_options(settings, options):
    if not isinstance(options, dict) or set(options) - set(LANGUAGE_FIELDS) - {"file_languages"}:
        raise SubtitleError("Choose languages and Chinese wording for this video.")
    try:
        overrides = {k: options[k] for k in LANGUAGE_FIELDS if k in options}
        result = Settings(**{**settings.model_dump(), **overrides})
    except ValidationError as exc:
        raise SubtitleError(
            "Choose two different supported languages and valid Chinese wording."
        ) from exc
    files = options.get("file_languages", {})
    if (
        not isinstance(files, dict)
        or len(files) > 2
        or any(
            not isinstance(key, str)
            or not re.fullmatch("[a-f0-9]{24}", key)
            or code not in (result.top_language, result.bottom_language)
            for key, code in files.items()
        )
        or len(set(files.values())) != len(files)
    ):
        raise SubtitleError("Choose one subtitle file for each language, or leave it unused.")
    return result


def saved_options(store, item_id):
    rows = store.rows("SELECT options FROM item_preferences WHERE item_id=?", (item_id,))
    return json.loads(rows[0]["options"]) if rows else {}


def latest_job_join(settings):
    """Select the latest attempt for each video's effective languages, including region."""
    sql = """LEFT JOIN item_preferences pref ON pref.item_id=i.id
        LEFT JOIN jobs j ON j.id=(SELECT MAX(candidate.id) FROM jobs candidate
            WHERE candidate.item_id=i.id
            AND candidate.languages=COALESCE(json_extract(pref.options,'$.top_language'),?)
                || ' + ' || COALESCE(json_extract(pref.options,'$.bottom_language'),?)
            AND (candidate.languages NOT LIKE '%zh-Hant%'
                OR COALESCE(json_extract(candidate.options,'$.chinese_style'),?)
                   =COALESCE(json_extract(pref.options,'$.chinese_style'),?)))"""
    return sql, (
        settings.top_language,
        settings.bottom_language,
        settings.chinese_style,
        settings.chinese_style,
    )
