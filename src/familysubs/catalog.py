"""Plex catalogue synchronisation and presentation, independent of subtitle jobs."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import threading
import xml.etree.ElementTree as ET
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

import httpx

from .preferences import latest_job_join
from .providers import read_plex_xml
from .subtitles import SubtitleError

POSTER_SLOTS = threading.BoundedSemaphore(3)


def integer(value, default=0):
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def identifier(*parts):
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:24]


def item_id(path):
    # Keep the original file identity so jobs, previews and translation caches survive migration.
    return hashlib.sha256(str(Path(path).resolve()).encode()).hexdigest()[:24]


def plex_snapshot(settings, stop=None):
    """Fetch every page before publishing a snapshot. A failed page never erases the cache."""
    prefix = identifier(settings.plex_url)
    libraries, entities, files = [], {}, []
    try:
        with httpx.Client(
            base_url=settings.plex_url + "/",
            headers={"X-Plex-Token": settings.plex_token},
            timeout=30,
            follow_redirects=False,
            trust_env=False,
        ) as client:

            def get(path, **params):
                if stop is not None and stop.is_set():
                    raise SubtitleError("Library update stopped because Family Subs is closing")
                with client.stream("GET", path, params=params) as response:
                    return read_plex_xml(response)

            def pages(section, kind):
                start = 0
                while True:
                    root = get(
                        f"library/sections/{section}/all",
                        type=kind,
                        includeGuids=1,
                        **{"X-Plex-Container-Start": start, "X-Plex-Container-Size": 200},
                    )
                    rows = [v for v in root if v.tag in ("Video", "Directory")]
                    total = integer(root.get("totalSize"), start + len(rows))
                    if integer(root.get("offset"), start) != start or (not rows and start < total):
                        raise ValueError("Incomplete Plex page")
                    yield from rows
                    start += len(rows)
                    if start >= total:
                        break
                    if start > 100000:
                        raise ValueError("Plex catalogue exceeds supported size")

            for section in get("library/sections").findall("Directory"):
                kind = section.get("type")
                if kind not in ("movie", "show"):
                    continue
                key = section.get("key", "")
                if not key.isdigit():
                    raise ValueError("Invalid Plex library key")
                library_key = identifier(prefix, key)
                libraries.append(
                    dict(
                        key=library_key,
                        title=section.get("title", "Library"),
                        kind=kind,
                        source="plex",
                    )
                )

                def entity(node, entity_kind, key=key, library_key=library_key):
                    rating = node.get("ratingKey", "")
                    if not rating.isdigit():
                        raise ValueError("Invalid Plex item key")
                    entity_key = identifier(prefix, key, rating)
                    ids = {
                        guid.get("id")[7:]
                        for guid in node.findall("Guid")
                        if re.fullmatch(r"imdb://tt[0-9]{5,12}", guid.get("id", ""))
                    }
                    entities[entity_key] = dict(
                        key=entity_key,
                        imdb_id=next(iter(ids)) if len(ids) == 1 else None,
                        library_key=library_key,
                        kind=entity_kind,
                        title=node.get("title", "Untitled"),
                        sort_title=node.get("titleSort") or node.get("title", "Untitled"),
                        year=integer(node.get("year")) or None,
                        summary=node.get("summary", ""),
                        thumb=node.get("thumb", ""),
                        added_at=integer(node.get("addedAt")),
                    )
                    return entity_key

                if kind == "show":
                    for show in pages(key, 2):
                        entity(show, "show")
                for node in pages(key, 1 if kind == "movie" else 4):
                    if kind == "movie":
                        entity_key = entity(node, "movie")
                    else:
                        entity_key = identifier(prefix, key, node.get("grandparentRatingKey", ""))
                        if entity_key not in entities:
                            entities[entity_key] = dict(
                                key=entity_key,
                                library_key=library_key,
                                kind="show",
                                title=node.get("grandparentTitle", "Unknown show"),
                                sort_title=node.get("grandparentTitle", "Unknown show"),
                                year=None,
                                summary="",
                                thumb=node.get("grandparentThumb", ""),
                                added_at=integer(node.get("addedAt")),
                            )
                    entry_key = identifier(prefix, key, node.get("ratingKey", ""))
                    for media in node.findall("Media"):
                        for part in media.findall("Part"):
                            raw_path = part.get("file")
                            if not raw_path:
                                continue
                            files.append(
                                dict(
                                    path=raw_path,
                                    entry_key=entry_key,
                                    rating_key=node.get("ratingKey", ""),
                                    entity_key=entity_key,
                                    title=node.get("title", "Untitled"),
                                    season=integer(node.get("parentIndex"))
                                    if kind == "show"
                                    else None,
                                    episode=integer(node.get("index")) if kind == "show" else None,
                                    resolution=media.get("videoResolution", ""),
                                    duration=integer(part.get("duration") or media.get("duration")),
                                    added_at=integer(node.get("addedAt")),
                                )
                            )
    except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
        raise SubtitleError(
            "Could not update your Plex library. Check that Plex is running. Your previous library view is still available."
        ) from exc
    return libraries, list(entities.values()), files


def save_snapshot(store, libraries, entities, files, connection=None):
    with nullcontext(connection) if connection is not None else store.connect() as db:
        db.execute("DELETE FROM catalog_files")
        db.execute("DELETE FROM catalog_ids")
        db.execute("DELETE FROM plex_entries")
        db.execute("DELETE FROM catalog")
        db.execute("DELETE FROM libraries")
        db.executemany("INSERT INTO libraries VALUES (:key,:title,:kind,:source)", libraries)
        db.executemany(
            "INSERT INTO catalog VALUES (:key,:library_key,:kind,:title,:sort_title,:year,:summary,:thumb,:added_at)",
            entities,
        )
        db.executemany(
            "INSERT INTO catalog_ids VALUES (:key,:imdb_id)",
            [entity for entity in entities if entity.get("imdb_id")],
        )
        db.executemany(
            "INSERT OR IGNORE INTO plex_entries VALUES (:entry_key,:rating_key)",
            [item for item in files if item.get("rating_key")],
        )
        db.executemany(
            "INSERT OR REPLACE INTO catalog_files VALUES (:item_id,:entry_key,:entity_key,:title,:season,:episode,:resolution,:duration,:added_at)",
            files,
        )


def file_rows(store, entity=None):
    join, parameters = latest_job_join(store.settings())
    return store.rows(
        """SELECT i.*,f.entry_key,f.entity_key,f.title AS display_title,f.season,f.episode,
        f.resolution,f.duration,f.added_at,pref.options AS preferences,j.options AS job_options,
        j.id AS job_id,j.state,j.stage,j.progress,j.message,j.output,j.warnings,j.languages
        FROM catalog_files f JOIN items i ON i.id=f.item_id """
        + join
        + (" WHERE f.entity_key=? " if entity else " ")
        + "ORDER BY f.season,f.episode,f.title COLLATE NOCASE,i.path",
        (*parameters, entity) if entity else parameters,
    )


def matches_status(row, status):
    if not row["available"]:
        return status in ("all", "unavailable")
    state = row["state"]
    return (
        status == "all"
        or (status == "ready" and state == "done")
        or (status == "attention" and state in ("failed", "blocked", "review"))
        or (status == "pending" and state in ("queued", "running"))
        or (status == "unprocessed" and state in (None, "cancelled"))
    )


def summarize(entity, rows):
    data = dict(entity)
    files = {r["id"]: r for r in rows}
    available = [r for r in files.values() if r["available"]]
    counts = Counter(r["state"] or "unprocessed" for r in available)
    data.update(
        file_count=len(files),
        available_count=len(available),
        counts=dict(counts),
        episode_count=len({r["entry_key"] for r in rows}) if data["kind"] == "show" else 0,
        season_count=len({r["season"] for r in rows}) if data["kind"] == "show" else 0,
        ready_count=counts["done"],
        added_at=max([data["added_at"]] + [r["added_at"] for r in rows]),
    )
    data["state"] = (
        "unavailable"
        if not available
        else "running"
        if counts["running"]
        else "queued"
        if counts["queued"]
        else "blocked"
        if counts["blocked"] or counts["failed"]
        else "review"
        if counts["review"]
        else "done"
        if counts["done"] == len(available)
        else "partial"
        if counts["done"]
        else "unprocessed"
    )
    data["poster"] = "/api/catalog/" + data["key"] + "/poster" if data.pop("thumb", "") else ""
    return data


def browse(store, library="", q="", kind="all", status="all", sort="title", offset=0, limit=48):
    entities = store.rows("SELECT * FROM catalog")
    by_entity = {}
    for row in file_rows(store):
        by_entity.setdefault(row["entity_key"], []).append(row)
    terms = q.casefold().split()
    matches = []
    for entity in entities:
        if library and entity["library_key"] != library or kind != "all" and entity["kind"] != kind:
            continue
        rows = by_entity.get(entity["key"], [])
        haystack = (
            entity["title"]
            + " "
            + str(entity["year"] or "")
            + " "
            + " ".join(r["display_title"] + " " + Path(r["path"]).name for r in rows)
        ).casefold()
        if not all(term in haystack for term in terms):
            continue
        if (
            status != "all"
            and not any(matches_status(r, status) for r in rows)
            and not (status == "unavailable" and not rows)
        ):
            continue
        matches.append(summarize(entity, rows))
    if sort == "added":
        matches.sort(key=lambda x: (-x["added_at"], x["sort_title"].casefold(), x["key"]))
    elif sort == "year":
        matches.sort(key=lambda x: (-(x["year"] or 0), x["sort_title"].casefold(), x["key"]))
    else:
        matches.sort(key=lambda x: (x["sort_title"].casefold(), x["key"]))
        if sort == "title-desc":
            matches.reverse()
    counts = Counter(e["kind"] for e in entities)
    libs = store.rows(
        "SELECT l.*,COUNT(c.key) AS titles FROM libraries l LEFT JOIN catalog c ON c.library_key=l.key GROUP BY l.key ORDER BY l.title COLLATE NOCASE"
    )
    return dict(
        entries=matches[offset : offset + limit],
        total=len(matches),
        offset=offset,
        limit=limit,
        libraries=libs,
        counts=dict(counts),
        last_sync=store.get("last_catalog_sync"),
        source=store.get("catalog_source", "folders"),
    )


def overview(store, limit=8):
    """Build all home shelves from one set of file records on low-powered hosts."""
    by_entity = {}
    for row in file_rows(store):
        by_entity.setdefault(row["entity_key"], []).append(row)
    shelves = {"recent": [], "ready": [], "attention": []}
    for entity in store.rows("SELECT * FROM catalog"):
        rows = by_entity.get(entity["key"], [])
        entry = summarize(entity, rows)
        shelves["recent"].append(entry)
        for status in ("ready", "attention"):
            if any(matches_status(row, status) for row in rows):
                shelves[status].append(entry)
    for entries in shelves.values():
        entries.sort(key=lambda x: (-x["added_at"], x["sort_title"].casefold(), x["key"]))
        del entries[limit:]
    return shelves


def details(store, key):
    entities = store.rows("SELECT * FROM catalog WHERE key=?", (key,))
    if not entities:
        raise SubtitleError(
            "This title is no longer in your library. Refresh the library to check for changes."
        )
    rows = file_rows(store, key)
    return dict(entry=summarize(entities[0], rows), files=rows)


def poster(store, key, settings):
    rows = store.rows("SELECT thumb FROM catalog WHERE key=?", (key,))
    if not rows or not re.fullmatch(r"/library/metadata/\d+/thumb(?:/\d+)?", rows[0]["thumb"]):
        return None
    cache = store.directory / "posters"
    try:
        cache.mkdir(exist_ok=True, mode=0o700)
    except OSError:
        return None
    cache_key = identifier(settings.plex_url, rows[0]["thumb"])
    for extension, content_type in (
        ("jpg", "image/jpeg"),
        ("png", "image/png"),
        ("webp", "image/webp"),
    ):
        path = cache / (cache_key + "." + extension)
        try:
            if path.is_file():
                return path.read_bytes(), content_type
        except OSError:
            pass
    # Proxy only validated paths from saved Plex metadata. The browser never receives its token.
    try:
        with (
            POSTER_SLOTS,
            httpx.stream(
                "GET",
                settings.plex_url + "/photo/:/transcode",
                params={
                    "url": rows[0]["thumb"],
                    "width": 300,
                    "height": 450,
                    "minSize": 1,
                    "upscale": 0,
                },
                headers={"X-Plex-Token": settings.plex_token},
                timeout=10,
                trust_env=False,
                follow_redirects=False,
            ) as response,
        ):
            response.raise_for_status()
            content_type = response.headers.get("Content-Type", "").split(";")[0]
            if content_type not in ("image/jpeg", "image/png", "image/webp"):
                return None
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > 5 * 1024 * 1024:
                    return None
        extension = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[content_type]
        # Cache thumbnails only; no original-resolution images or server credentials.
        target = cache / (cache_key + "." + extension)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=cache, suffix=".tmp", delete=False) as file:
                temporary = Path(file.name)
                file.write(data)
            os.replace(temporary, target)
            cached = sorted(cache.iterdir(), key=lambda p: p.stat().st_mtime)
            for old in cached[:-500]:
                old.unlink(missing_ok=True)
        except OSError:
            pass
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return bytes(data), content_type
    except httpx.HTTPError:
        return None
