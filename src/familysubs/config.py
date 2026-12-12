from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator

from .languages import canonical_language
from .paths import remote_path

SECRETS = (
    "plex_token",
    "translation_key",
    "opensubtitles_key",
    "opensubtitles_password",
    "subdl_key",
    "subsource_key",
)


class PathMapping(BaseModel):
    plex: str = Field(min_length=1, max_length=4096)
    local: str = Field(min_length=1, max_length=4096)

    @model_validator(mode="after")
    def absolute_paths(self):
        if (
            not remote_path(self.plex).is_absolute()
            or not Path(self.local).expanduser().is_absolute()
        ):
            raise ValueError(
                "Path mappings require an absolute Plex path and an absolute local path"
            )
        return self


class Settings(BaseModel):
    roots: list[str] = Field(default_factory=list, max_length=50)
    top_language: str = "zh-Hant"
    bottom_language: str = "en"
    chinese_style: str = "Taiwan"
    auto_process: bool = False
    paused: bool = False
    scan_interval: int = Field(default=300, ge=30, le=86400)
    stable_seconds: int = Field(default=60, ge=0, le=3600)
    plex_url: str = "http://127.0.0.1:32400"
    plex_token: str = ""
    plex_refresh: bool = True
    path_mappings: list[PathMapping] = Field(default_factory=list, max_length=50)
    translation_enabled: bool = False
    translation_url: str = "https://api.openai.com/v1"
    translation_model: str = ""
    translation_key: str = ""
    translation_batch_size: int = Field(default=30, ge=1, le=80)
    translation_max_cues: int = Field(default=5000, ge=1, le=20000)
    opensubtitles_enabled: bool = False
    opensubtitles_key: str = ""
    opensubtitles_username: str = ""
    opensubtitles_password: str = ""
    subdl_enabled: bool = False
    subdl_key: str = ""
    subsource_enabled: bool = False
    subsource_key: str = ""
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"

    @field_validator("roots")
    @classmethod
    def unique_roots(cls, values):
        roots = []
        for value in values:
            try:
                path = Path(value.strip()).expanduser()
                if not value.strip() or "\0" in value or not path.is_absolute():
                    raise ValueError
                resolved = str(path.resolve())
            except (ValueError, OSError, RuntimeError) as exc:
                raise ValueError(
                    "Media folders must be valid absolute paths on this machine"
                ) from exc
            if resolved not in roots:
                roots.append(resolved)
        return roots

    @field_validator("top_language", "bottom_language")
    @classmethod
    def language(cls, value):
        return canonical_language(value)

    @field_validator("chinese_style")
    @classmethod
    def chinese(cls, value):
        if value not in ("Taiwan", "Hong Kong"):
            raise ValueError("Choose Taiwan or Hong Kong")
        return value

    @field_validator("plex_url", "translation_url")
    @classmethod
    def url(cls, value):
        try:
            u = urlsplit(value)
            port = u.port
        except ValueError as exc:
            raise ValueError("Use a valid HTTP(S) server address and port") from exc
        if (
            u.scheme not in ("http", "https")
            or not u.hostname
            or u.username
            or u.password
            or u.query
            or u.fragment
            or port == 0
            or any(character.isspace() for character in value)
        ):
            raise ValueError(
                "Enter the server address starting with http:// or https://. Leave out login details and anything after ? or #."
            )
        return value.rstrip("/")

    @model_validator(mode="after")
    def validate_pair(self):
        if self.top_language == self.bottom_language:
            raise ValueError("Choose two different languages")
        if self.translation_enabled and not self.translation_model.strip():
            raise ValueError("Enter a translation model before enabling translation")
        if self.opensubtitles_enabled and not self.opensubtitles_key.strip():
            raise ValueError("Enter your OpenSubtitles API key before enabling downloads")
        for provider, label in (("subdl", "SubDL"), ("subsource", "SubSource")):
            if (
                getattr(self, provider + "_enabled")
                and not getattr(self, provider + "_key").strip()
            ):
                raise ValueError(f"Enter your free {label} API key before enabling downloads")
        return self

    def downloads_enabled(self):
        return self.subdl_enabled or self.subsource_enabled or self.opensubtitles_enabled

    def language_pair(self):
        return self.top_language + " + " + self.bottom_language

    def public(self):
        data = self.model_dump()
        for key in SECRETS:
            data[key + "_configured"] = bool(data.pop(key))
        return data

    def recipe(self):
        # Provider keys and scheduling settings never mint new automatic attempts.
        keys = (
            "top_language",
            "bottom_language",
            "chinese_style",
            "translation_enabled",
            "translation_url",
            "translation_model",
            "opensubtitles_enabled",
        )
        payload = {key: getattr(self, key) for key in keys}
        # Preserve pre-provider-upgrade recipes until a new source is actually enabled.
        for key in ("subdl_enabled", "subsource_enabled"):
            if getattr(self, key):
                payload[key] = True
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]
