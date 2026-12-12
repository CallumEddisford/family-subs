from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path

from .catalog import identifier, item_id, plex_snapshot, save_snapshot
from .languages import LANGUAGES
from .paths import local_media_path
from .preferences import apply_options, language_options, recipe
from .providers import download_subtitle, refresh_plex, translate
from .subtitles import (
    VIDEO_EXTENSIONS,
    ProcessingStopped,
    SubtitleError,
    compose,
    embedded,
    find_sidecars,
    media_tool,
    merge,
    normalize_chinese,
    paired_download,
    read_sidecar,
    sidecars,
    unlabelled_files,
)

log = logging.getLogger("familysubs")


def fingerprint(path, cache=None):
    stat = path.stat()
    parts = [stat.st_size, stat.st_mtime_ns]
    for subtitle in sidecars(path, cache):
        s = subtitle.stat()
        parts.append((str(subtitle), s.st_size, s.st_mtime_ns))
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def allowed(path, roots):
    resolved = path.resolve()
    for root in roots:
        try:
            resolved.relative_to(Path(root).expanduser().resolve())
            return True
        except ValueError:
            pass
    return False


def selected_subtitles(video, options, roots):
    assignments = options.get("file_languages", {})
    if not assignments:
        return {}
    try:
        files = unlabelled_files(video) if not video.is_symlink() and allowed(video, roots) else {}
        return {code: files[key] for key, code in assignments.items()}
    except (OSError, KeyError) as exc:
        raise SubtitleError(
            "A subtitle file was replaced or removed. Open Choose languages to check the files for this video."
        ) from exc


def output_path(video, settings):
    def tag(language):
        if language == "zh-Hant":
            return language + ("-HK" if settings.chinese_style == "Hong Kong" else "-TW")
        return language

    return video.with_name(
        f"{video.stem}.familysubs-{tag(settings.top_language)}-{tag(settings.bottom_language)}.mul.srt"
    )


def publish(path, content):
    """Atomic visibility and no replacement, even if another program creates the target."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".familysubs-",
            suffix=".tmp",
            delete=False,
        ) as file:
            temporary = Path(file.name)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        temporary.chmod(0o644)
        os.link(temporary, path)
    except FileExistsError as exc:
        raise SubtitleError("An output file already exists. It was left untouched.") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def check_output_folder(folder):
    """Exercise the actual publication method before spending provider quota."""
    # Reserve a unique name, then close it before linking (also works on Windows).
    descriptor, name = tempfile.mkstemp(dir=folder, prefix=".familysubs-check-", suffix=".tmp")
    os.close(descriptor)
    probe = Path(name)
    target = probe.with_suffix(".link")
    linked = False
    try:
        publish(target, "Family Subs storage check\n")
        linked = True
    finally:
        if linked:
            target.unlink(missing_ok=True)
        probe.unlink(missing_ok=True)


def file_error_message(error, saving):
    # Platforms expose different subsets of the optional filesystem error codes.
    name = errno.errorcode.get(error.errno)
    if name in {"ENOTSUP", "EOPNOTSUPP", "ENOSYS"}:
        return "This drive cannot save subtitles safely. Choose a folder on a drive that supports hard links, or use Combine files to download a copy."
    if error.errno in {errno.EACCES, errno.EPERM}:
        if saving:
            return (
                "Family Subs can read this video, but cannot save subtitles in its folder. "
                "Give the account running Family Subs permission to create files in that folder, then try again."
            )
        return "Family Subs cannot open this video or one of its subtitle files. Check that its account can read the video folder and its files, then try again."
    # Windows can report EDQUOT under a different name in errno.errorcode.
    if error.errno == errno.ENOSPC or (hasattr(errno, "EDQUOT") and error.errno == errno.EDQUOT):
        return "There is not enough space available to Family Subs. Free some space or check its storage limit, then try again."
    if error.errno == errno.EROFS:
        return "This folder is on storage that currently allows reading only. Enable writing to the media folder, then try again."
    if error.errno == errno.ENOENT:
        return "A video, subtitle file or folder is no longer available. Check that the drive is connected, refresh the library, then try again."
    if saving:
        return "The storage could not finish saving the subtitles. Check the drive connection and the Family Subs logs, then try again."
    return "A file could not be accessed while preparing the subtitles. Check the drive connection and the Family Subs logs, then try again."


class Engine:
    def __init__(self, store):
        self.store = store
        self.stop = threading.Event()
        self.scan_requested = threading.Event()
        self.scan_lock = threading.Lock()
        self.scanning = False
        self.copy_check = None
        self.scan_errors = []
        self.threads = []

    def start(self):
        with self.store.connect() as db:
            db.execute(
                "UPDATE jobs SET state='failed',stage='Interrupted',message='Family Subs restarted before this video finished. Choose Try again to continue.' WHERE state='running'"
            )
        for function in (self.watch_loop, self.work_loop):
            thread = threading.Thread(target=function, daemon=True)
            thread.start()
            self.threads.append(thread)

    def close(self):
        self.stop.set()
        self.scan_requested.set()
        for thread in self.threads:
            thread.join()  # Keep the installation lease until every worker has stopped.

    def folder_snapshot(self, settings, errors):
        libraries, entities, files = [], [], []
        seen = set()
        for raw_root in settings.roots:
            root = Path(raw_root).expanduser().resolve()
            library_key = identifier("folder", str(root))
            libraries.append(
                dict(key=library_key, title=root.name, kind="folder", source="folders")
            )
            if not root.is_dir():
                errors.append(f"Folder is unavailable: {raw_root}")
                continue

            def onerror(error):
                errors.append(f"Cannot read folder: {error.filename}")

            for directory, folders, names in os.walk(root, followlinks=False, onerror=onerror):
                folders[:] = [d for d in folders if not d.startswith((".", "@"))]
                if self.stop.is_set():
                    return libraries, entities, files
                for name in names:
                    path = Path(directory) / name
                    if (
                        name.startswith((".", "@"))
                        or path.suffix.lower() not in VIDEO_EXTENSIONS
                        or path.is_symlink()
                        or str(path) in seen
                    ):
                        continue
                    seen.add(str(path))
                    key = identifier("file", str(path))
                    title = path.stem.replace(".", " ").replace("_", " ")
                    try:
                        added_at = path.stat().st_mtime
                    except OSError:
                        errors.append(f"Could not read: {path.name}")
                        continue
                    entities.append(
                        dict(
                            key=key,
                            library_key=library_key,
                            kind="movie",
                            title=title,
                            sort_title=title,
                            year=None,
                            summary="",
                            thumb="",
                            added_at=added_at,
                        )
                    )
                    files.append(
                        dict(
                            path=str(path),
                            entity_key=key,
                            entry_key=key,
                            title=title,
                            season=None,
                            episode=None,
                            resolution="",
                            duration=0,
                            added_at=added_at,
                        )
                    )
        return libraries, entities, files

    def scan(self):
        if not self.scan_lock.acquire(blocking=False):
            return
        self.scanning = True
        errors = []
        try:
            settings = self.store.settings()
            if settings.plex_token:
                # Use Plex as the source of truth: exclude incidental videos it hasn't catalogued.
                libraries, entities, sources = plex_snapshot(settings, stop=self.stop)
            else:
                libraries, entities, sources = self.folder_snapshot(settings, errors)
            seen, metadata, records = set(), [], {}
            subtitle_folders = {}
            self.copy_check = None
            for source in sources:
                if self.stop.is_set():
                    return
                mapped = (
                    local_media_path(source["path"], settings.path_mappings)
                    if settings.plex_token
                    else Path(source["path"])
                )
                path = mapped if mapped is not None else Path(source["path"])
                id_ = item_id(path)
                data = dict(source)
                data.pop("path")
                data["item_id"] = id_
                metadata.append(data)
                if id_ in records:
                    continue
                available, fp, size, modified = 0, "", 0, 0
                try:
                    if mapped is not None and allowed(path, settings.roots) and path.is_file():
                        stat = path.stat()
                        size, modified = stat.st_size, stat.st_mtime
                        if time.time() - modified >= settings.stable_seconds:
                            fp = fingerprint(path, subtitle_folders)
                            available = 1
                            seen.add(id_)
                        else:
                            # Revisit recent files as soon as the copy delay expires.
                            due = modified + settings.stable_seconds
                            self.copy_check = min(due, self.copy_check or due)
                except OSError:
                    errors.append(f"Could not read: {path.name}")
                records[id_] = (id_, str(path), path.stem, fp, size, modified, available)
            if errors and not settings.plex_token:
                raise SubtitleError(
                    "Some media folders could not be read. The previous catalogue has been kept. "
                    + errors[0]
                )
            if self.stop.is_set():
                return
            with self.store.settings_lock:
                current = self.store.settings()
                if (current.roots, current.plex_url, current.plex_token, current.path_mappings) != (
                    settings.roots,
                    settings.plex_url,
                    settings.plex_token,
                    settings.path_mappings,
                ):
                    return  # A settings save requests another scan; never publish a stale connection.
                with self.store.connect() as db:
                    db.executemany(
                        """INSERT INTO items(id,path,title,fingerprint,size,modified,available) VALUES (?,?,?,?,?,?,?)
                        ON CONFLICT(id) DO UPDATE SET fingerprint=CASE WHEN excluded.available=1 THEN excluded.fingerprint ELSE items.fingerprint END,
                        size=excluded.size,modified=excluded.modified,available=excluded.available""",
                        records.values(),
                    )
                    for row in db.execute("SELECT id FROM items").fetchall():
                        if row["id"] not in seen:
                            db.execute("UPDATE items SET available=0 WHERE id=?", (row["id"],))
                    save_snapshot(self.store, libraries, entities, metadata, connection=db)
                    for key, value in (
                        ("last_scan", time.time()),
                        ("last_catalog_sync", time.time()),
                        ("catalog_source", "plex" if settings.plex_token else "folders"),
                    ):
                        db.execute(
                            "INSERT OR REPLACE INTO kv VALUES (?,?)", (key, json.dumps(value))
                        )
            # A removed output must not remain labelled ready forever. Only inspect
            # reachable media; a disconnected share must not rewrite job history.
            for job in self.store.rows(
                "SELECT j.id,j.output,j.signature,j.state,i.fingerprint FROM jobs j JOIN items i ON i.id=j.item_id "
                "WHERE i.available=1 AND j.state IN ('done','review') AND j.output IS NOT NULL"
            ):
                try:
                    output = Path(job["output"])
                    if output.is_symlink() or (
                        allowed(output, settings.roots) and not output.is_file()
                    ):
                        self.update(
                            job["id"],
                            state="failed",
                            stage="Subtitle file missing",
                            output=None,
                            message="The saved subtitle file is no longer available. Check your media mount, or choose Try again to recreate it.",
                        )
                    elif (
                        job["state"] == "done"
                        and job["signature"].partition(":")[0] != job["fingerprint"]
                    ):
                        self.update(
                            job["id"],
                            state="review",
                            warnings=json.dumps(
                                [
                                    "The video or its source subtitles have changed. Check that the saved subtitles still match the dialogue."
                                ]
                            ),
                        )
                except OSError:
                    pass  # Do not invalidate completed work on a transient filesystem error.
            if settings.auto_process and current.auto_process:
                for id_ in sorted(seen):
                    if self.stop.is_set() or self.scan_requested.is_set():
                        break
                    self.enqueue(id_, automatic=True)
        except SubtitleError as exc:
            errors.append(str(exc))
        finally:
            self.scan_errors = errors[:20]
            self.scanning = False
            self.scan_lock.release()

    def enqueue(self, item_id, automatic=False, overrides=None, *, remember=True):
        defaults = self.store.settings()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            item = db.execute(
                "SELECT * FROM items WHERE id=? AND available=1", (item_id,)
            ).fetchone()
            if not item:
                raise SubtitleError(
                    "This video cannot be opened. Check your media folders and refresh the library."
                )
            if db.execute(
                "SELECT 1 FROM jobs WHERE item_id=? AND state IN ('queued','running')", (item_id,)
            ).fetchone():
                if overrides is not None:
                    raise SubtitleError(
                        "This video is already waiting or being processed. Wait for it to finish before changing its languages."
                    )
                return False
            row = db.execute(
                "SELECT options FROM item_preferences WHERE item_id=?", (item_id,)
            ).fetchone()
            options = (
                overrides if overrides is not None else json.loads(row["options"]) if row else {}
            )
            settings = apply_options(defaults, options)
            if overrides is not None:
                selected_subtitles(Path(item["path"]), options, settings.roots)
            signature = item["fingerprint"] + ":" + recipe(settings, options)
            if (
                automatic
                and db.execute(
                    "SELECT 1 FROM jobs WHERE item_id=? AND signature=?", (item_id, signature)
                ).fetchone()
            ):
                return False
            if overrides is not None and remember:
                if overrides:
                    db.execute(
                        "INSERT OR REPLACE INTO item_preferences VALUES (?,?)",
                        (item_id, json.dumps(language_options(settings, options))),
                    )
                else:
                    db.execute("DELETE FROM item_preferences WHERE item_id=?", (item_id,))
            completed = db.execute(
                "SELECT output FROM jobs WHERE item_id=? AND output=? AND state IN ('done','review') ORDER BY id DESC LIMIT 1",
                (item_id, str(output_path(Path(item["path"]), settings))),
            ).fetchone()
            if completed and completed["output"] and Path(completed["output"]).is_file():
                return False
            now = time.time()
            db.execute(
                "INSERT INTO jobs(item_id,signature,languages,options,created,updated) VALUES (?,?,?,?,?,?)",
                (
                    item_id,
                    signature,
                    settings.language_pair(),
                    json.dumps(language_options(settings, options)),
                    now,
                    now,
                ),
            )
        return True

    def watch_loop(self):
        while not self.stop.is_set():
            try:
                self.scan()
            except Exception:
                self.scan_errors = ["Library scan failed. Check folder permissions and rescan."]
                log.error("Library scan failed")
            delay = self.store.settings().scan_interval
            if self.copy_check is not None:
                delay = min(delay, max(1, self.copy_check - time.time()))
            self.scan_requested.wait(delay)
            self.scan_requested.clear()

    def work_loop(self):
        while not self.stop.wait(0.5):
            try:
                if self.store.settings().paused:
                    continue
                with self.store.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    job = db.execute(
                        "SELECT j.*,i.path FROM jobs j JOIN items i ON i.id=j.item_id WHERE state='queued' ORDER BY j.id LIMIT 1"
                    ).fetchone()
                    if job:
                        db.execute(
                            "UPDATE jobs SET state='running',stage='Starting',updated=? WHERE id=?",
                            (time.time(), job["id"]),
                        )
                if job:
                    self.process(dict(job))
            except Exception:
                log.error(
                    "Worker could not update the queue. Check data directory access and disk space."
                )
                self.stop.wait(5)

    def update(self, job_id, **fields):
        fields["updated"] = time.time()
        with self.store.connect() as db:
            db.execute(
                "UPDATE jobs SET " + ",".join(f"{key}=?" for key in fields) + " WHERE id=?",
                (*fields.values(), job_id),
            )

    def process(self, job):
        video = Path(job["path"])
        current_stage = "Opening video"

        def progress(stage, percent):
            nonlocal current_stage
            current_stage = stage
            if self.stop.is_set():
                raise ProcessingStopped(
                    "Family Subs is closing. You can try again after it restarts."
                )
            self.update(job["id"], stage=stage, progress=percent)

        try:
            options = json.loads(job.get("options") or "{}")
            settings = apply_options(self.store.settings(), options)
            if video.is_symlink() or not allowed(video, settings.roots) or not video.is_file():
                raise SubtitleError(
                    "This video cannot be opened from your media folders. Check your library settings."
                )
            initial = fingerprint(video)
            if job["signature"] != initial + ":" + recipe(settings, options):
                raise SubtitleError(
                    "The video, subtitles or language settings have changed. Refresh your library and try again."
                )
            if time.time() - video.stat().st_mtime < settings.stable_seconds:
                raise SubtitleError(
                    "This video is still being copied. Wait for it to finish, then try again."
                )

            output = output_path(video, settings)
            if output.is_symlink() or output.exists():
                raise SubtitleError(
                    "Subtitles for these languages already exist. They have been kept safe. Move that subtitle file elsewhere if you want to create a new one."
                )
            progress("Checking folder access", 2)
            check_output_folder(output.parent)
            tracks = {}
            track_origins = {}
            source_warnings = []
            selected_files = selected_subtitles(video, options, settings.roots)
            metadata_rows = self.store.rows(
                "SELECT DISTINCT c.title,c.year,c.kind,f.season,f.episode,ids.imdb_id,pe.rating_key FROM catalog_files f "
                "JOIN catalog c ON c.key=f.entity_key JOIN libraries l ON l.key=c.library_key "
                "LEFT JOIN catalog_ids ids ON ids.entity_key=c.key "
                "LEFT JOIN plex_entries pe ON pe.entry_key=f.entry_key "
                "WHERE f.item_id=? AND l.source='plex'",
                (job["item_id"],),
            )
            metadata = metadata_rows[0] if len(metadata_rows) == 1 else None
            source_errors = {}
            download_limits = {}
            media_cache = {}
            for index, lang in enumerate((settings.top_language, settings.bottom_language)):
                start_notes = len(source_warnings)
                progress(f"Looking for {LANGUAGES[lang]} subtitles", 5 + index * 15)
                cues = None
                origin = "subtitle file"
                sources = find_sidecars(video, lang, settings.chinese_style)
                if lang in selected_files:
                    sources.insert(0, selected_files[lang])
                for source in sources[:4]:
                    try:
                        cues = read_sidecar(source)
                        if "machine" in source.stem[len(video.stem) + 1 :].casefold().split("."):
                            origin = "machine-translated subtitle file"
                        break
                    except SubtitleError as exc:
                        source_warnings.append(f"{LANGUAGES[lang]} subtitle file: {exc}")
                if not cues:
                    try:
                        cues = embedded(
                            video,
                            lang,
                            media_tool(settings.ffprobe_path),
                            media_tool(settings.ffmpeg_path),
                            settings.chinese_style,
                            media_cache,
                            stop=self.stop,
                        )
                    except ProcessingStopped:
                        raise
                    except SubtitleError as exc:
                        source_warnings.append(f"{LANGUAGES[lang]} embedded track: {exc}")
                    origin = "included in video"
                if not cues and settings.downloads_enabled():
                    progress(f"Finding {LANGUAGES[lang]} subtitles", 10 + index * 15)
                    try:
                        cues = download_subtitle(
                            video,
                            lang,
                            settings,
                            metadata=metadata,
                            warnings=source_warnings,
                            store=self.store,
                            limits=download_limits,
                        )
                    except SubtitleError as exc:
                        source_warnings.append(f"{LANGUAGES[lang]} download: {exc}")
                    origin = "downloaded"
                if cues:
                    tracks[lang] = normalize_chinese(cues, lang, settings.chinese_style)
                    track_origins[lang] = origin
                else:
                    source_errors[lang] = source_warnings[start_notes:]
            if len(tracks) == 1 and settings.translation_enabled:
                source_lang = next(iter(tracks))
                target_lang = next(
                    lang
                    for lang in (settings.top_language, settings.bottom_language)
                    if lang not in tracks
                )
                tracks[target_lang] = normalize_chinese(
                    translate(
                        tracks[source_lang],
                        source_lang,
                        target_lang,
                        settings,
                        self.store,
                        progress,
                    ),
                    target_lang,
                    settings.chinese_style,
                )
                track_origins[target_lang] = "translated"
            if len(tracks) < 2:
                missing = [
                    lang
                    for lang in (settings.top_language, settings.bottom_language)
                    if lang not in tracks
                ]
                missing_names = ", ".join(LANGUAGES[language] for language in missing)
                examples = " and ".join(f"{video.stem}.{code}.srt" for code in missing)
                guidance = (
                    f"Place {examples} beside your video, then refresh the library and try again."
                )
                if not selected_files and unlabelled_files(video):
                    guidance = (
                        "A subtitle file has no language label. Open Choose languages to tell Family Subs which language it uses. "
                        + guidance
                    )
                if not settings.downloads_enabled():
                    guidance += " You can also turn on subtitle downloads in Settings."
                if len(tracks) == 1:
                    guidance += " Translation can create the missing language from the other track."
                detail = " ".join(
                    dict.fromkeys(note for lang in missing for note in source_errors[lang])
                )
                found = " ".join(f"Found {LANGUAGES[lang]} subtitles." for lang in tracks)
                raise SubtitleError(
                    " ".join(
                        filter(
                            None,
                            [f"Could not find {missing_names} subtitles.", found, detail, guidance],
                        )
                    )
                )
            progress("Checking subtitle timing", 90)

            def combine(selected, selected_origins):
                if selected[settings.top_language] == selected[settings.bottom_language]:
                    raise SubtitleError(
                        "Both tracks have identical captions. Choose two different subtitle files."
                    )
                # Prefer the timing supplied with the video over a downloaded release.
                reference = (
                    0
                    if selected_origins.get(settings.top_language) == "included in video"
                    and selected_origins.get(settings.bottom_language) != "included in video"
                    else 1
                )
                details = {}
                pair = [selected[settings.top_language], selected[settings.bottom_language]]
                if all(origin == "downloaded" for origin in selected_origins.values()):
                    for index in (0, 1):
                        split = paired_download(pair[index], pair[1 - index])
                        if split:
                            pair[index], pair[1 - index] = split
                            break
                cues, warnings = merge(
                    *pair,
                    reference=reference,
                    details=details,
                )
                if pair[0] is not selected[settings.top_language]:
                    details["matched_pair"] = True
                    details["notes"].append(
                        "One download already contained both languages. The matching dialogue was kept once."
                    )
                return cues, warnings, details

            initial_result, first_error = None, None
            try:
                initial_result = combine(tracks, track_origins)
            except SubtitleError as exc:
                first_error = exc
            # A verified pre-paired download has the original line-by-line timing.
            # Retain review notices without spending more of both services' quotas.
            if initial_result is None or (
                initial_result[1] and not initial_result[2].get("matched_pair")
            ):
                initial_result = self.recover_subtitles(
                    video,
                    settings,
                    metadata,
                    tracks,
                    track_origins,
                    combine,
                    progress,
                    source_warnings,
                    first_error,
                    baseline=initial_result,
                    download_limits=download_limits,
                    media_cache=media_cache,
                )
            cues, warnings, assessment = initial_result
            origins = [f"{LANGUAGES[lang]}: {origin}" for lang, origin in track_origins.items()]
            notes = list(dict.fromkeys(source_warnings + assessment.get("notes", [])))
            if (
                "downloaded" in track_origins.values()
                and "included in video" not in track_origins.values()
            ):
                notes.append(
                    "The languages have been checked against each other, but not against the video's audio. Play a scene near the beginning and another near the end to check that the subtitles follow the dialogue."
                )
            if any("translated" in o for o in origins):
                notes.append(
                    "These subtitles include a machine translation. Check the dialogue and names before watching."
                )
            current = apply_options(self.store.settings(), options)
            if (
                fingerprint(video) != initial
                or current.recipe() != settings.recipe()
                or not allowed(video, current.roots)
            ):
                raise SubtitleError(
                    "Your files or settings changed while subtitles were being created. Nothing was saved. Please try again."
                )
            progress("Saving bilingual subtitles", 95)
            content = compose(cues)
            if len(content.encode("utf-8")) > 8 * 1024 * 1024:
                raise SubtitleError("Combined subtitle exceeds the 8 MB output limit")
            publish(output, content)
            self.update(job["id"], output=str(output))
            if settings.plex_token and settings.plex_refresh:
                try:
                    if not refresh_plex(video, settings):
                        warnings.append(
                            "Your subtitles are saved. Refresh the library in Plex so it can find them."
                        )
                except SubtitleError as exc:
                    warnings.append(str(exc))
            self.update(
                job["id"],
                state="review" if warnings else "done",
                stage="Ready",
                progress=100,
                message=f"{len(cues)} captions saved · " + " · ".join(origins),
                warnings=json.dumps(list(dict.fromkeys(warnings))),
                notes=json.dumps(list(dict.fromkeys(notes))),
            )
        except SubtitleError as exc:
            self.update(job["id"], state="blocked", stage="Needs attention", message=str(exc))
        except OSError as exc:
            log.warning(
                "Job %s: file operation failed during %s (errno=%s, type=%s)",
                job["id"],
                current_stage,
                exc.errno,
                type(exc).__name__,
            )
            self.update(
                job["id"],
                state="failed",
                stage="File error",
                message=file_error_message(
                    exc, current_stage in {"Checking folder access", "Saving bilingual subtitles"}
                ),
            )
        except Exception:
            log.error("Job %s failed unexpectedly", job["id"])
            self.update(
                job["id"],
                state="failed",
                stage="Failed",
                message="Something went wrong while creating subtitles. Check your settings and try again.",
            )

    def recover_subtitles(
        self,
        video,
        settings,
        metadata,
        tracks,
        origins,
        combine,
        progress,
        source_warnings,
        first_error,
        baseline=None,
        download_limits=None,
        media_cache=None,
    ):
        """Validate alternatives against each other before publishing any output.

        Keep rejected candidates: a replacement in the other language may match
        one of them. Deduplicate content and bound pair attempts as well as downloads.
        Translation is never enabled or invoked as a side effect of a timing failure.
        """
        languages = (settings.top_language, settings.bottom_language)
        pools = {lang: [(tracks[lang], origins.get(lang, "translated"))] for lang in languages}
        seen = {lang: set() for lang in languages}
        result = baseline
        best_tracks, best_origins = dict(tracks), dict(origins)
        anchored = "included in video" in origins.values()
        attempts = 0

        def rank(value):
            return (bool(value[1]), value[2].get("score", len(value[1])))

        def finish():
            tracks.update(best_tracks)
            origins.update(best_origins)
            if attempts:
                result[2].setdefault("notes", []).append(
                    f"Checked {attempts} alternative subtitle pairs before choosing this result."
                )
            if result[1]:
                result[1].append(
                    "Available alternatives were checked; the remaining issues could not be corrected automatically."
                )
            return result

        def identity(cues):
            return hashlib.sha256(compose(cues).encode("utf-8")).digest()

        for lang in languages:
            seen[lang].add(identity(tracks[lang]))

        def consider(lang, candidate, origin):
            nonlocal result, attempts, best_tracks, best_origins
            if result is not None and not result[1]:
                return True
            if self.stop.is_set():
                raise ProcessingStopped(
                    "Family Subs is closing. You can try again after it restarts."
                )
            if not candidate or attempts >= 128:
                return False
            candidate = normalize_chinese(candidate, lang, settings.chinese_style)
            key = identity(candidate)
            if key in seen[lang]:
                return False
            seen[lang].add(key)
            other = next(value for value in languages if value != lang)
            pools[lang].append((candidate, origin))
            for counterpart, counterpart_origin in pools[other]:
                if attempts >= 128:
                    break
                selected = {lang: candidate, other: counterpart}
                selected_origins = {lang: origin, other: counterpart_origin}
                if anchored and "included in video" not in selected_origins.values():
                    continue
                attempts += 1
                try:
                    combined = combine(selected, selected_origins)
                except SubtitleError:
                    continue
                if result is None or rank(combined) < rank(result):
                    result = combined
                    best_tracks, best_origins = selected, selected_origins
                if not combined[1]:
                    return True
            return False

        # Free local alternatives precede any network requests.
        for lang in languages:
            progress(f"Checking alternative {LANGUAGES[lang]} subtitles", 90)
            for source in find_sidecars(video, lang, settings.chinese_style)[:4]:
                try:
                    if consider(lang, read_sidecar(source), "subtitle file"):
                        return finish()
                except ProcessingStopped:
                    raise
                except SubtitleError as exc:
                    source_warnings.append(f"{LANGUAGES[lang]} subtitle file: {exc}")
            try:
                embedded(
                    video,
                    lang,
                    media_tool(settings.ffprobe_path),
                    media_tool(settings.ffmpeg_path),
                    settings.chinese_style,
                    media_cache,
                    stop=self.stop,
                    accept=lambda candidate, lang=lang: consider(
                        lang, candidate, "included in video"
                    ),
                )
                if result is not None and not result[1]:
                    return finish()
            except ProcessingStopped:
                raise
            except SubtitleError as exc:
                source_warnings.append(f"{LANGUAGES[lang]} embedded track: {exc}")

        if (
            result is not None
            and result[2].get("minor_gaps_only")
            and all(origin == "included in video" for origin in best_origins.values())
        ):
            result[2]["notes"].append(
                "Both languages are in the video and their timing matches closely. Kept these tracks without requesting more downloads."
            )
            return finish()
        if settings.downloads_enabled():
            # Retain an embedded reference first; replace the external track first.
            for lang in sorted(
                languages, key=lambda value: origins.get(value) == "included in video"
            ):
                progress(f"Trying compatible {LANGUAGES[lang]} downloads", 90)
                try:
                    download_subtitle(
                        video,
                        lang,
                        settings,
                        metadata=metadata,
                        warnings=source_warnings,
                        store=self.store,
                        limits=download_limits,
                        accept=lambda candidate, lang=lang: consider(lang, candidate, "downloaded"),
                    )
                except ProcessingStopped:
                    raise
                except SubtitleError as exc:
                    source_warnings.append(f"{LANGUAGES[lang]} download: {exc}")
                if result is not None and not result[1]:
                    return finish()
        progress("Finishing subtitle checks", 90)
        if result is not None:
            return finish()
        detail = " ".join(dict.fromkeys(source_warnings))
        if first_error:
            detail = str(first_error) + " " + detail
        raise SubtitleError(
            "We tried the available subtitle alternatives but could not find a compatible pair for this video. "
            "Nothing was saved. You can try again when more subtitles are available. "
            "The available tracks failed timing or readability checks."
            + (" " + detail if detail else "")
        ) from first_error
