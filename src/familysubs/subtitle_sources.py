"""Search/download adapters. No paid translation or subscription endpoints.

Wire formats: https://subdl.com/api-doc and https://subsource.net/api-docs.
Archives are inspected in memory; nothing from a provider is extracted to disk.
"""

import io
import re
import time
import zipfile
import zlib
from pathlib import PurePosixPath
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx

from .languages import LANGUAGES, download_codes, provider_language_matches
from .matching import (
    episode_numbers,
    has_episode_marker,
    normalized_title,
    release_tokens,
    search_identity,
)
from .providers import request_json, select_subtitle
from .subtitles import MAX_SUBTITLE_BYTES, SubtitleContentError, SubtitleError, parse_text


def records(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def title_matches(title, year, kind, metadata, imdb_id=None):
    expected_kind = "movie" if metadata["kind"] == "movie" else "tv"
    kind = "tv" if kind in ("tv", "series", "tvseries", "show") else kind
    expected_id = metadata.get("imdb_id")
    both_ids = bool(expected_id and imdb_id)
    return (
        kind == expected_kind
        and (
            imdb_id == expected_id
            if both_ids
            else normalized_title(title) == normalized_title(metadata["title"])
        )
        and (not metadata.get("year") or str(year) == str(metadata["year"]))
    )


def release_score(release, video):
    tokens, wanted = release_tokens(release), release_tokens(video.stem)
    if "commentary" in tokens:
        return None
    # A cinema recording can have missing scenes and a different opening.
    if tokens & {"cam", "camrip", "hdcam"} and not wanted & {"cam", "camrip", "hdcam"}:
        return None
    cuts = {"extended", "unrated", "directors", "theatrical"}
    if tokens & cuts != wanted & cuts:
        return None
    group = video.stem.rsplit("-", 1)[-1].casefold() if "-" in video.stem else ""
    return (not bool(group and group in tokens), -len(tokens & wanted))


def checked_json(url, service, **kwargs):
    data = request_json("GET", url, service=service, timeout=30, **kwargs)
    if (
        service == "SubDL"
        and data.get("status") is False
        and str(data.get("error", "")).lower().replace("'", "") == "cant find movie or tv"
    ):
        return {}
    if data.get("success") is False or data.get("status") is False:
        # Never reflect upstream error text, which can contain API keys.
        raise SubtitleError(
            f"{service} could not complete the search. Check your key and free allowance."
        )
    return data


def download_subdl(
    video, language, settings, *, metadata=None, warnings=None, store=None, accept=None
):
    codes = download_codes("subdl", language)
    if not codes or not search_identity(metadata):
        return None
    # Both Chinese scripts can be converted locally, regardless of line order.
    if language in ("zh-Hans", "zh-Hant"):
        codes += download_codes("subdl", "zh-Hans" if language == "zh-Hant" else "zh-Hant")
    params = {
        "api_key": settings.subdl_key,
        "film_name": metadata["title"],
        "type": "movie" if metadata["kind"] == "movie" else "tv",
        "languages": ",".join(codes),
        "subs_per_page": 30,
        "releases": 1,
        "unpack": 1,
    }
    if metadata.get("year"):
        params["year"] = metadata["year"]
    if metadata["kind"] == "show":
        params.update(season_number=metadata["season"], episode_number=metadata["episode"])
    imdb_id = metadata.get("imdb_id")
    searches = [params]
    if imdb_id and re.fullmatch(r"tt[0-9]{5,12}", imdb_id):
        # A title search may ignore the year and return a remake. Try Plex's ID first.
        by_id = {k: v for k, v in params.items() if k not in ("year", "film_name")}
        searches.insert(0, {**by_id, "imdb_id": imdb_id})
    for search in searches:
        data = checked_json("https://api.subdl.com/api/v1/subtitles", "SubDL", params=search)
        results = records(data.get("results"))
        # Only the first result owns the subtitle list. Never use a different film's tracks.
        if not results or not records(data.get("subtitles")):
            continue
        film = results[0]
        if title_matches(
            film.get("name"), film.get("year"), film.get("type"), metadata, film.get("imdb_id")
        ):
            break
    else:
        return None
    candidates = []
    for sub in records(data.get("subtitles")):
        if (
            sub.get("foreign_parts_only")
            or sub.get("machine_translated")
            or sub.get("ai_translated")
        ):
            continue
        files = records(sub.get("unpack_files"))
        for item in files or [sub]:
            reported_language = str(item.get("language", sub.get("language", ""))).lower()
            if not provider_language_matches("subdl", language, reported_language):
                continue
            release = str(
                item.get("release_name") or sub.get("release_name") or sub.get("name") or ""
            )
            if "forced" in release_tokens(release):
                continue
            if metadata["kind"] == "show":
                if not files and sub.get("full_season"):
                    continue
                if str(item.get("season")) != str(metadata["season"]) or str(
                    item.get("episode")
                ) != str(metadata["episode"]):
                    continue
                numbers = episode_numbers(release)
                if has_episode_marker(release) and numbers != (
                    metadata["season"],
                    metadata["episode"],
                ):
                    continue
                filename = str(item.get("name", ""))
                if has_episode_marker(filename) and episode_numbers(filename) != (
                    metadata["season"],
                    metadata["episode"],
                ):
                    continue
                if item.get("episode_from", metadata["episode"]) != item.get(
                    "episode_end", metadata["episode"]
                ):
                    continue
            if files and str(item.get("format", "")).lower() != "srt":
                continue
            score = release_score(release, video)
            link = item.get("url")
            if score is not None and isinstance(link, str) and link:
                script = reported_language.upper()
                if language.startswith("zh-"):
                    # Some packs report one language code but contain separate Chs/Cht files.
                    name = str(item.get("name", "")).casefold()
                    if re.search(r"(?:cht|zh[_.-]?(?:tw|hant|hk)|big5)\b", name):
                        script = "ZH_BG"
                    elif re.search(r"(?:chs|zh[_.-]?(?:cn|hans)|gb2312)\b", name):
                        script = "ZH"
                candidates.append(((script != codes[0], *score), link))

    def load(link, notes):
        try:
            url = urljoin("https://dl.subdl.com", link)
            parsed = urlsplit(url)
        except ValueError as exc:
            raise SubtitleError("SubDL returned an invalid download address.") from exc
        # Never trust or cache credentials supplied in a search result.
        if (
            parsed.scheme == "https"
            and parsed.netloc == "dl.subdl.com"
            and not parsed.fragment
            and set(parse_qs(parsed.query, keep_blank_values=True)) == {"api_key"}
        ):
            url = parsed._replace(query="").geturl()
        return fetch_subtitle(
            url,
            "SubDL",
            "dl.subdl.com",
            language,
            metadata,
            store,
            notes,
            file_id=urlsplit(url).path,
            subdl_key=settings.subdl_key,
        )

    return select_subtitle(
        [link for _, link in sorted(candidates)], load, accept=accept, warnings=warnings
    )


def download_subsource(
    video, language, settings, *, metadata=None, warnings=None, store=None, accept=None
):
    codes = download_codes("subsource", language)
    if not codes or not search_identity(metadata):
        return None
    api = "https://api.subsource.net/api/v1"
    headers = {"X-API-Key": settings.subsource_key}
    params = {
        "searchType": "text",
        "q": metadata["title"],
        "type": "movie" if metadata["kind"] == "movie" else "series",
    }
    if metadata.get("year"):
        params["year"] = metadata["year"]
    if metadata["kind"] == "show":
        params["season"] = metadata["season"]
    searches = [params]
    imdb_id = metadata.get("imdb_id")
    if imdb_id and re.fullmatch(r"tt[0-9]{5,12}", imdb_id):
        by_id = {k: v for k, v in params.items() if k in ("type", "season")}
        searches.insert(0, {**by_id, "searchType": "imdb", "imdb": imdb_id})
    for search in searches:
        data = checked_json(api + "/movies/search", "SubSource", headers=headers, params=search)
        titles = [
            item
            for item in records(data.get("data"))
            if title_matches(
                item.get("title"),
                item.get("releaseYear"),
                item.get("type"),
                metadata,
                item.get("imdbId"),
            )
            and (metadata["kind"] == "movie" or str(item.get("season")) == str(metadata["season"]))
        ]
        if titles:
            break
    # Search can list the same film twice. Only a distinct ID is ambiguous.
    if not titles or any(type(item.get("movieId")) is not int for item in titles):
        return None
    ids = {item["movieId"] for item in titles}
    if len(ids) != 1:
        return None
    title_id = ids.pop()

    def candidates():
        # Query aliases lazily, so a usable first result avoids extra requests.
        for language_name in codes:
            # SubSource's foreignParts=false filter also hides full releases.
            # Request the language and reject partial tracks from their own flags.
            params = {
                "movieId": title_id,
                "language": language_name,
                "limit": 100,
            }
            data = checked_json(api + "/subtitles", "SubSource", headers=headers, params=params)
            ranked = []
            for sub in records(data.get("data")):
                if (
                    sub.get("movieId") != title_id
                    or sub.get("language") != language_name
                    or sub.get("foreignParts")
                    or sub.get("machineTranslated")
                ):
                    continue
                releases = sub.get("releaseInfo")
                if not isinstance(releases, list) or not all(isinstance(r, str) for r in releases):
                    continue
                if "forced" in release_tokens(
                    " ".join(releases) + " " + str(sub.get("commentary", ""))
                ):
                    continue
                if metadata["kind"] == "show":
                    if any(
                        has_episode_marker(release) and episode_numbers(release) is None
                        for release in releases
                    ):
                        continue
                    numbers = {episode_numbers(release) for release in releases} - {None}
                    if numbers != {(metadata["season"], metadata["episode"])}:
                        continue
                score = release_score(" ".join(releases), video)
                if score is not None and type(sub.get("subtitleId")) is int:
                    ranked.append((score, sub["subtitleId"]))
            yield from (subtitle_id for _, subtitle_id in sorted(ranked))

    def load(subtitle_id, notes):
        return fetch_subtitle(
            f"{api}/subtitles/{subtitle_id}/download",
            "SubSource",
            "api.subsource.net",
            language,
            metadata,
            store,
            notes,
            file_id=str(subtitle_id),
            headers=headers,
        )

    return select_subtitle(
        candidates(),
        load,
        accept=accept,
        warnings=warnings,
    )


def decode_subtitle(content, language):
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ["utf-16"]
    else:
        encodings = ["utf-8-sig"]
        if language == "zh-Hant":
            encodings += ["big5", "gb18030"]
        elif language == "zh-Hans":
            encodings += ["gb18030", "big5"]
        elif language.split("-")[0] in {
            "en",
            "fr",
            "de",
            "es",
            "it",
            "pt",
            "nl",
            "sv",
            "da",
            "fi",
            "no",
        }:
            encodings += ["cp1252"]
    for encoding in encodings:
        try:
            text = content.decode(encoding)
            if "\x00" not in text and parse_text(text):
                return text
        except (UnicodeError, SubtitleError):
            continue
    raise SubtitleContentError("The downloaded file is not a supported text SRT subtitle.")


def archive_text(content, language, metadata):
    if not zipfile.is_zipfile(io.BytesIO(content)):
        return decode_subtitle(content, language)
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > 100 or sum(m.file_size for m in members) > MAX_SUBTITLE_BYTES:
                raise SubtitleContentError("Subtitle archive exceeds the size limit.")
            candidates = []
            for member in members:
                path = PurePosixPath(member.filename.replace("\\", "/"))
                if member.is_dir() or path.suffix.lower() != ".srt":
                    continue
                if path.is_absolute() or ".." in path.parts or member.flag_bits & 1:
                    raise SubtitleContentError(
                        "Subtitle archive contains an unsafe or encrypted file."
                    )
                if "forced" in release_tokens(path.stem):
                    continue
                numbers = episode_numbers(path.stem)
                if metadata["kind"] == "show":
                    # Multiple episode packs require a filename identifying the requested episode.
                    if has_episode_marker(path.stem) and numbers != (
                        metadata["season"],
                        metadata["episode"],
                    ):
                        continue
                candidates.append(member)
            if metadata["kind"] == "show" and len(candidates) > 1:
                candidates = [
                    m
                    for m in candidates
                    if episode_numbers(m.filename) == (metadata["season"], metadata["episode"])
                ]
            if len(candidates) > 1:
                # A normal/SDH pair for the same release is not an ambiguous film pack.
                # Compare the full release identity so a different cut/episode is never guessed.
                tags = {"sdh", language.lower(), LANGUAGES[language].lower()}
                tokens = [
                    (member, release_tokens(PurePosixPath(member.filename).stem))
                    for member in candidates
                ]
                normal = [(member, words) for member, words in tokens if "sdh" not in words]
                if len(normal) == 1 and all(
                    words - tags == normal[0][1] - tags for _, words in tokens
                ):
                    candidates = [normal[0][0]]
            if len(candidates) != 1:
                raise SubtitleContentError(
                    "Subtitle archive does not identify one suitable SRT file."
                )
            with archive.open(candidates[0]) as file:
                raw = file.read(MAX_SUBTITLE_BYTES + 1)
            if len(raw) > MAX_SUBTITLE_BYTES:
                raise SubtitleContentError("Downloaded subtitle exceeds the size limit.")
            return decode_subtitle(raw, language)
    except (
        zipfile.BadZipFile,
        RuntimeError,
        NotImplementedError,
        OSError,
        EOFError,
        zlib.error,
        ValueError,
    ) as exc:
        raise SubtitleContentError("The subtitle archive could not be read.") from exc


def fetch_subtitle(
    url,
    provider,
    host,
    language,
    metadata,
    store,
    warnings,
    *,
    file_id,
    headers=None,
    subdl_key=None,
):
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise SubtitleError(f"{provider} returned an invalid download address.") from exc
    if parsed.scheme != "https" or parsed.netloc != host or parsed.query or parsed.fragment:
        raise SubtitleError(f"{provider} returned a download address that could not be verified.")
    cache_id = f"{file_id}:{language}:{metadata.get('season')}:{metadata.get('episode')}"
    cached = (
        store.rows(
            "SELECT content FROM provider_downloads WHERE provider=? AND file_id=?",
            (provider, cache_id),
        )
        if store
        else []
    )
    if cached:
        text = cached[0]["content"]
    else:
        try:
            attempts = [headers or {}]
            if (
                provider == "SubDL"
                and parsed.netloc == "dl.subdl.com"
                and re.fullmatch(
                    r"/subtitle/[A-Za-z0-9_-]+(?:\.zip|\.srt|/[A-Za-z0-9_-]+)?", parsed.path
                )
                and subdl_key
            ):
                attempts.append({"X-Api-Key": subdl_key})
            for index, auth in enumerate(attempts):
                with httpx.stream(
                    "GET", url, headers=auth, timeout=45, follow_redirects=False, trust_env=False
                ) as response:
                    # Preserve the anonymous allowance. Some files require the user's key.
                    if response.status_code in (401, 403) and index + 1 < len(attempts):
                        continue
                    if response.status_code in (404, 410):
                        raise SubtitleContentError(f"{provider} no longer has that subtitle file.")
                    if response.status_code != 200:
                        raise SubtitleError(
                            f"{provider} download failed (error {response.status_code}). Check your account and download allowance."
                        )
                    content = bytearray()
                    for chunk in response.iter_bytes():
                        content.extend(chunk)
                        if len(content) > MAX_SUBTITLE_BYTES:
                            raise SubtitleContentError(
                                "Downloaded subtitle exceeds the size limit."
                            )
                    break
            text = archive_text(bytes(content), language, metadata)
        except httpx.HTTPError as exc:
            raise SubtitleError(
                f"{provider} download could not be reached. Try again later."
            ) from exc
        if store:
            with store.connect() as db:
                db.execute(
                    "INSERT OR REPLACE INTO provider_downloads VALUES (?,?,?,?)",
                    (provider, cache_id, text, time.time()),
                )
                db.execute(
                    "DELETE FROM provider_downloads WHERE rowid NOT IN (SELECT rowid FROM provider_downloads ORDER BY created DESC LIMIT 500)"
                )
    if warnings is not None:
        warnings.append(
            f"{provider} subtitles were matched by title and release. Check their timing in Plex before watching."
        )
        if language.startswith("zh-"):
            warnings.append(
                "Downloaded Chinese text will be normalized to your chosen script. Check the wording before watching."
            )
    return parse_text(text)
