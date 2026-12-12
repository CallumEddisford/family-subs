from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import threading
import time
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from urllib.parse import quote

import srt
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from . import __version__, catalog
from .config import SECRETS, Settings
from .db import Store
from .engine import Engine, allowed
from .folders import browse_folders, check_folder
from .languages import LANGUAGES, catalogue_details
from .preferences import apply_options, language_options, latest_job_join, saved_options
from .providers import plex_libraries, translate
from .runtime import InstanceLock
from .subtitles import (
    MAX_SUBTITLE_BYTES,
    Cue,
    SubtitleError,
    caption_issues,
    compose,
    merge,
    parse_subtitle_bytes,
    tool_available,
    unlabelled_files,
)

STATIC = Path(__file__).parent / "static"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600000).hex()


class Login(BaseModel):
    password: str = Field(min_length=1, max_length=1024)
    setup_token: str = Field(default="", max_length=200)


class QueueRequest(BaseModel):
    preferences: dict | None = None


class FolderRequest(BaseModel):
    path: str = Field(default="", max_length=4096)


def create_app(data_dir, start_engine=True, lock_instance=True):
    store = Store(Path(data_dir))
    engine = Engine(store)

    @asynccontextmanager
    async def lifespan(app):
        with InstanceLock(store.directory) if lock_instance else nullcontext():
            try:
                if start_engine:
                    engine.start()
                yield
            finally:
                engine.close()

    app = FastAPI(
        title="Family Subs",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.store = store
    app.state.engine = engine
    auth_lock = threading.Lock()
    attempts = {}
    combining = asyncio.Lock()

    def authenticated(request):
        token = request.cookies.get("familysubs_session", "")
        return bool(
            token
            and store.rows(
                "SELECT 1 FROM sessions WHERE hash=? AND expires>?", (digest(token), time.time())
            )
        )

    @app.middleware("http")
    async def protect(request, call_next):
        response = None
        if request.url.path.startswith("/api/"):
            if request.method not in ("GET", "HEAD"):
                origin = request.headers.get("origin")
                if request.headers.get("x-familysubs") != "1" or (
                    origin and origin != f"{request.url.scheme}://{request.headers.get('host', '')}"
                ):
                    response = JSONResponse(
                        {"detail": "This action must come from the Family Subs dashboard"},
                        status_code=403,
                    )
            public = {"/api/status", "/api/login", "/api/setup"}
            if response is None and request.url.path not in public and not authenticated(request):
                response = JSONResponse({"detail": "Sign in to continue"}, status_code=401)
        if response is None:
            response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        )
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        elif request.url.path.startswith("/static/"):
            # Asset names are stable between releases. Revalidate on dashboard reload.
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    @app.exception_handler(SubtitleError)
    async def subtitle_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # Do not echo request bodies, passwords or API keys in validation errors.
        return JSONResponse(
            {"detail": "Invalid request. Check the required fields and try again."}, status_code=422
        )

    def issue_session(response, request):
        # Count failed attempts. Frequent successful sign-ins must not lock the owner out.
        attempts.pop(request.client.host if request.client else "unknown", None)
        token = secrets.token_urlsafe(32)
        with store.connect() as db:
            db.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
            db.execute(
                "INSERT INTO sessions VALUES (?,?)", (digest(token), time.time() + 7 * 86400)
            )
        response.set_cookie(
            "familysubs_session",
            token,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
            max_age=7 * 86400,
        )

    def rate_limit(request):
        key = request.client.host if request.client else "unknown"
        now = time.time()
        # Bound memory even when requests arrive from many different clients.
        for old in [ip for ip, values in attempts.items() if not values or now - values[-1] >= 300]:
            del attempts[old]
        if key not in attempts and len(attempts) >= 1024:
            raise HTTPException(429, "Too many sign-in attempts. Try again later.")
        attempts[key] = [t for t in attempts.get(key, []) if now - t < 300]
        if len(attempts[key]) >= 10:
            raise HTTPException(429, "Too many attempts. Try again in five minutes.")
        attempts[key].append(now)

    @app.get("/api/status")
    def status(request: Request):
        return {
            "configured": bool(store.get("password")),
            "authenticated": authenticated(request),
            "version": __version__,
        }

    @app.post("/api/setup")
    def setup(body: Login, request: Request, response: Response):
        with auth_lock:
            rate_limit(request)
            if store.get("password"):
                raise HTTPException(409, "Setup is already complete")
            expected = store.get("setup_token_hash", "")
            if not expected or not hmac.compare_digest(digest(body.setup_token), expected):
                raise HTTPException(403, "Use the setup link printed in the terminal")
            if len(body.password) < 10:
                raise HTTPException(400, "Use a password with at least 10 characters")
            salt = secrets.token_hex(16)
            with store.connect() as db:
                db.execute(
                    "INSERT OR REPLACE INTO kv VALUES ('password', ?)",
                    (json.dumps({"salt": salt, "hash": password_hash(body.password, salt)}),),
                )
                db.execute("DELETE FROM kv WHERE key='setup_token_hash'")
            issue_session(response, request)
        return {"ok": True}

    @app.post("/api/login")
    def login(body: Login, request: Request, response: Response):
        with auth_lock:
            rate_limit(request)
            password = store.get("password")
            if not password or not hmac.compare_digest(
                password_hash(body.password, password["salt"]), password["hash"]
            ):
                raise HTTPException(401, "Incorrect password")
            issue_session(response, request)
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        with store.connect() as db:
            db.execute(
                "DELETE FROM sessions WHERE hash=?",
                (digest(request.cookies.get("familysubs_session", "")),),
            )
        response.delete_cookie("familysubs_session")
        return {"ok": True}

    @app.get("/api/settings")
    def settings():
        return {
            "settings": store.settings().public(),
            "languages": LANGUAGES,
            "language_info": catalogue_details(),
        }

    @app.put("/api/settings")
    def save_settings(body: dict):
        with store.settings_lock:
            return update_settings(body)

    @app.post("/api/folders/browse")
    def folders_browse(body: FolderRequest):
        return browse_folders(body.path)

    @app.post("/api/folders/check")
    def folders_check(body: FolderRequest):
        return check_folder(body.path)

    def update_settings(body):
        current = store.settings().model_dump()
        previous_roots = set(current["roots"])
        clear = body.pop("clear_secrets", [])
        if not isinstance(clear, list) or any(
            not isinstance(k, str) or k not in SECRETS for k in clear
        ):
            raise HTTPException(400, "Unknown secret field")
        unknown = set(body) - set(current)
        if unknown:
            raise HTTPException(400, "Unknown settings field")
        if (
            isinstance(body.get("translation_url"), str)
            and body["translation_url"].rstrip("/") != current["translation_url"]
            and "translation_key" not in body
        ):
            # A saved credential is bound to its provider; do not forward it to a new host.
            current["translation_key"] = ""
        if (
            isinstance(body.get("plex_url"), str)
            and body["plex_url"].rstrip("/") != current["plex_url"]
            and "plex_token" not in body
        ):
            current["plex_token"] = ""
        current.update(body)
        for key in clear:
            current[key] = ""
        try:
            config = Settings(**current)
            if any(not Path(root).expanduser().is_absolute() for root in config.roots):
                raise HTTPException(
                    400,
                    "Library folders must use absolute paths on the machine running Family Subs",
                )
        except ValidationError as exc:
            raise HTTPException(400, settings_error(exc)) from exc
        # Existing mounts may be offline: still allow unrelated changes or removal.
        # Each job independently checks its actual destination before doing any work.
        for root in config.roots:
            if root not in previous_roots:
                try:
                    check_folder(root)
                except SubtitleError as exc:
                    raise HTTPException(400, f"{root}: {exc}") from exc
        store.set("settings", config.model_dump())
        engine.scan_requested.set()
        return {"settings": config.public()}

    @app.get("/api/dashboard")
    def dashboard():
        config = store.settings()
        join, parameters = latest_job_join(config)
        latest = store.rows(
            "SELECT j.state,COUNT(*) AS count FROM items i "
            + join
            + " WHERE i.available=1 AND j.id IS NOT NULL GROUP BY j.state",
            parameters,
        )
        kinds = {
            r["kind"]: r["n"]
            for r in store.rows("SELECT kind,COUNT(*) AS n FROM catalog GROUP BY kind")
        }
        return {
            "counts": {r["state"]: r["count"] for r in latest},
            "pending_count": store.rows(
                "SELECT COUNT(*) AS n FROM jobs WHERE state IN ('queued','running')"
            )[0]["n"],
            "catalog_counts": kinds,
            "total": store.rows("SELECT COUNT(*) AS n FROM items WHERE available=1")[0]["n"],
            "scanning": engine.scanning,
            "scan_errors": engine.scan_errors,
            "last_scan": store.get("last_scan"),
            "paused": config.paused,
            "auto_process": config.auto_process,
            "ffmpeg": tool_available(config.ffmpeg_path),
            "ffprobe": tool_available(config.ffprobe_path),
            "top_language": config.top_language,
            "bottom_language": config.bottom_language,
            "chinese_style": config.chinese_style,
            "roots_count": len(config.roots),
            "worker_healthy": not start_engine or all(t.is_alive() for t in engine.threads),
            "translation_enabled": config.translation_enabled,
        }

    @app.get("/api/home")
    def home():
        return catalog.overview(store)

    @app.get("/api/catalog")
    def browse_catalog(
        library: str = "",
        q: str = "",
        kind: str = "all",
        status: str = "all",
        sort: str = "title",
        offset: int = 0,
        limit: int = 48,
    ):
        return catalog.browse(
            store, library, q[:200], kind, status, sort, max(offset, 0), min(max(limit, 1), 96)
        )

    @app.get("/api/catalog/{key}")
    def catalog_detail(key: str):
        return catalog.details(store, key)

    @app.get("/api/catalog/{key}/poster")
    def catalog_poster(key: str):
        result = catalog.poster(store, key, store.settings())
        if not result:
            raise HTTPException(404, "Poster unavailable")
        return Response(
            result[0], media_type=result[1], headers={"Cache-Control": "private, max-age=86400"}
        )

    @app.post("/api/catalog/{key}/queue")
    def queue_catalog_entry(key: str):
        data = catalog.details(store, key)
        return {
            "queued": sum(
                engine.enqueue(id_, automatic=True)
                for id_ in {r["id"] for r in data["files"] if r["available"]}
            )
        }

    @app.get("/api/items")
    def items(q: str = "", offset: int = 0, limit: int = 50):
        limit = min(max(limit, 1), 200)
        offset = max(offset, 0)
        query = "%" + q[:200] + "%"
        join, parameters = latest_job_join(store.settings())
        rows = store.rows(
            """SELECT i.*,COALESCE((SELECT c.title || CASE WHEN f.season IS NOT NULL THEN ' · ' || f.title ELSE '' END
                FROM catalog_files f JOIN catalog c ON c.key=f.entity_key WHERE f.item_id=i.id LIMIT 1),i.title) AS display_title,
            pref.options AS preferences,j.options AS job_options,j.id AS job_id,j.state,j.stage,j.progress,j.message,j.output,j.warnings,j.languages
            FROM items i """
            + join
            + """ WHERE i.available=1 AND i.title LIKE ? ORDER BY display_title COLLATE NOCASE,i.id LIMIT ? OFFSET ?""",
            (*parameters, query, limit, offset),
        )
        total = store.rows(
            "SELECT COUNT(*) AS n FROM items WHERE available=1 AND title LIKE ?", (query,)
        )[0]["n"]
        return {"items": rows, "total": total}

    @app.get("/api/jobs")
    def jobs(state: str = "all", offset: int = 0, limit: int = 50):
        valid = {"queued", "running", "done", "review", "blocked", "failed", "cancelled"}
        if state != "all" and state not in valid:
            raise HTTPException(400, "Unknown job status")
        where, params = ("WHERE j.state=?", (state,)) if state != "all" else ("", ())
        total = store.rows("SELECT COUNT(*) AS n FROM jobs j " + where, params)[0]["n"]
        limit, offset = min(max(limit, 1), 100), max(offset, 0)
        rows = store.rows(
            """SELECT j.*,COALESCE((SELECT c.title || CASE WHEN f.season IS NOT NULL THEN ' · ' || f.title ELSE '' END
                FROM catalog_files f JOIN catalog c ON c.key=f.entity_key WHERE f.item_id=i.id LIMIT 1),i.title) AS title,
                (SELECT c.key FROM catalog_files f JOIN catalog c ON c.key=f.entity_key
                 WHERE f.item_id=i.id LIMIT 1) AS catalog_key,
                (SELECT CASE WHEN c.thumb != '' THEN '/api/catalog/' || c.key || '/poster' ELSE '' END
                 FROM catalog_files f JOIN catalog c ON c.key=f.entity_key WHERE f.item_id=i.id LIMIT 1) AS poster
            FROM jobs j JOIN items i ON i.id=j.item_id """
            + where
            + """
            ORDER BY CASE state WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, j.id DESC LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        )
        return {"jobs": rows, "total": total, "offset": offset, "limit": limit}

    @app.post("/api/scan")
    def scan():
        engine.scan_requested.set()
        return {"ok": True}

    @app.post("/api/items/{item_id}/queue")
    def enqueue(item_id: str, body: QueueRequest | None = None):
        return {"queued": engine.enqueue(item_id, overrides=body.preferences if body else None)}

    @app.get("/api/items/{item_id}/languages")
    def item_languages(item_id: str):
        rows = store.rows("SELECT path,available FROM items WHERE id=?", (item_id,))
        if not rows:
            raise HTTPException(404, "This video is no longer in your library")
        defaults = store.settings()
        options = saved_options(store, item_id)
        video = Path(rows[0]["path"])
        files = []
        try:
            if rows[0]["available"] and not video.is_symlink() and allowed(video, defaults.roots):
                files = [
                    {"id": key, "name": str(path.relative_to(video.parent))}
                    for key, path in unlabelled_files(video).items()
                ]
        except OSError as exc:
            raise SubtitleError(
                "Could not check the subtitle files. Check the media folder and try again."
            ) from exc
        return {
            "defaults": language_options(defaults),
            "selected": language_options(apply_options(defaults, options), options),
            "files": files,
            "custom": bool(options),
        }

    @app.post("/api/jobs/{job_id}/retry")
    def retry_job(job_id: int):
        rows = store.rows("SELECT item_id,options,state FROM jobs WHERE id=?", (job_id,))
        if not rows:
            raise HTTPException(404, "This attempt is no longer available")
        job = rows[0]
        if job["state"] not in ("blocked", "failed", "cancelled"):
            raise HTTPException(409, "Only unfinished attempts can be tried again")
        options = json.loads(job["options"])
        return {"queued": engine.enqueue(job["item_id"], overrides=options or None, remember=False)}

    @app.post("/api/queue-all")
    def queue_all():
        count = 0
        # Automatic deduplication avoids retrying failed or paid work in bulk.
        for item in store.rows("SELECT id FROM items WHERE available=1"):
            count += engine.enqueue(item["id"], automatic=True)
        return {"queued": count}

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel(job_id: int):
        with store.connect() as db:
            count = db.execute(
                "UPDATE jobs SET state='cancelled',stage='Cancelled',updated=? WHERE id=? AND state='queued'",
                (time.time(), job_id),
            ).rowcount
        if not count:
            raise HTTPException(
                409, "Only queued jobs can be cancelled. Pause prevents the next job from starting."
            )
        return {"ok": True}

    @app.post("/api/plex/test")
    def plex_test():
        return {"libraries": plex_libraries(store.settings())}

    @app.post("/api/translation/test")
    def translation_test():
        config = store.settings()
        if not config.translation_model:
            raise HTTPException(400, "Save a model in Settings first")
        result = translate(
            [Cue(0, 2000, "Let's watch something together.")],
            "en",
            config.top_language if config.top_language != "en" else config.bottom_language,
            config,
            None,  # Always exercise the current credentials, even after a previous test.
            lambda *args: None,
        )
        return {"text": result[0].text}

    def saved_subtitle(job_id):
        rows = store.rows("SELECT output,warnings,notes FROM jobs WHERE id=?", (job_id,))
        if not rows or not rows[0]["output"]:
            raise HTTPException(404, "No subtitle file is available for this video")
        output = Path(rows[0]["output"])
        try:
            if (
                output.is_symlink()
                or not allowed(output, store.settings().roots)
                or not output.is_file()
            ):
                raise HTTPException(404, "Subtitle is unavailable in your configured folders")
            with output.open("rb") as file:
                content = file.read(MAX_SUBTITLE_BYTES + 1)
        except (OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(404, "Subtitle is unavailable in your configured folders") from exc
        if len(content) > MAX_SUBTITLE_BYTES:
            raise HTTPException(400, "Subtitle exceeds the 8 MB limit")
        return rows[0], output.name, content

    @app.get("/api/jobs/{job_id}/download")
    def download(job_id: int):
        _, filename, content = saved_subtitle(job_id)
        return Response(
            content,
            media_type="application/x-subrip; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename)},
        )

    @app.get("/api/jobs/{job_id}/preview")
    def preview(job_id: int, offset: int = 0, review: bool = False):
        job, filename, content = saved_subtitle(job_id)
        try:
            cues = [
                Cue(
                    round(c.start.total_seconds() * 1000),
                    round(c.end.total_seconds() * 1000),
                    c.content,
                )
                for c in srt.parse(content.decode("utf-8-sig"))
            ]
            if not cues:
                raise ValueError("Empty subtitle")
        except Exception as exc:
            raise HTTPException(400, "Could not read the generated subtitle") from exc
        return {
            **preview_page(cues, offset, review),
            "filename": filename,
            "warnings": json.loads(job["warnings"]),
            "notes": json.loads(job["notes"]),
        }

    @app.post("/api/combine")
    async def combine_files(
        request: Request, top_size: int, shift_ms: int | None = None, move_bottom: bool = False
    ):
        # Two raw files in one Blob, separated at the byte count of the top file.
        # No multipart spooling, paths, provider requests or saved job history.
        if not 0 < top_size <= MAX_SUBTITLE_BYTES:
            raise HTTPException(400, "Choose a top subtitle file up to 8 MB.")
        if combining.locked():
            raise HTTPException(429, "Another pair is being combined. Try again in a moment.")
        async with combining:
            data = bytearray()
            async for part in request.stream():
                if len(data) + len(part) > top_size + MAX_SUBTITLE_BYTES:
                    raise HTTPException(413, "Choose a bottom subtitle file up to 8 MB.")
                data.extend(part)
            if len(data) <= top_size:
                raise HTTPException(400, "Choose two subtitle files with dialogue.")
            return await run_in_threadpool(combine_upload, data, top_size, shift_ms, move_bottom)

    @app.get("/api/demo")
    def demo():
        top = [
            Cue(1000, 4000, "今晚我們一起看電影吧。"),
            Cue(4500, 7000, "你想看哪一部？"),
            Cue(7500, 10000, "只要一起看，哪一部都好。"),
        ]
        bottom = [
            Cue(1000, 4000, "Let's watch a film together tonight."),
            Cue(4500, 7000, "Which one would you like to watch?"),
            Cue(7500, 10000, "Anything, as long as we watch it together."),
        ]
        cues, warnings = merge(top, bottom)
        return {
            **preview_page(cues),
            "filename": "Example · Traditional Chinese + English",
            "warnings": warnings,
        }

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def preview_page(cues, offset=0, review=False, *, full=False):
    from datetime import timedelta

    issues = {i: flags for i, c in enumerate(cues) if (flags := caption_issues(c))}
    indices = list(issues) if review else range(len(cues))
    offset = min(max(0, offset), max(0, (len(indices) - 1) // 50 * 50))
    page = []
    for i in indices[offset : None if full else offset + 50]:
        c = cues[i]
        row = {
            "start": srt.timedelta_to_srt_timestamp(timedelta(milliseconds=c.start)),
            "end": srt.timedelta_to_srt_timestamp(timedelta(milliseconds=c.end)),
            "text": c.text,
        }
        if i in issues:
            row.update(issues=issues[i], index=i)
        page.append(row)
    return {
        "total": len(indices),
        "offset": offset,
        "all_count": len(cues),
        "review_count": len(issues),
        "cues": page,
    }


def combine_upload(data, top_size, shift_ms=None, move_bottom=False):
    def parse(label, content):
        try:
            return parse_subtitle_bytes(content)
        except SubtitleError as exc:
            raise SubtitleError(f"{label} file: {exc}") from exc

    top = parse("Top", data[:top_size])
    bottom = parse("Bottom", data[top_size:])
    if [c.text for c in top] == [c.text for c in bottom]:
        raise SubtitleError("Both files have the same captions. Choose a different second file.")
    details = {}
    cues, warnings = merge(
        top, bottom, details=details, shift_ms=shift_ms, reference=0 if move_bottom else 1
    )
    content = compose(cues)
    if len(content.encode("utf-8")) > MAX_SUBTITLE_BYTES:
        raise SubtitleError("Combined subtitles exceed the 8 MB limit.")
    return JSONResponse(
        {
            "content": content,
            "warnings": warnings,
            "notes": details["notes"],
            **preview_page(cues, full=True),
        }
    )


def settings_error(exc):
    """Explain a validation problem without echoing credentials or internal field names."""
    labels = {
        "scan_interval": "Time between library checks",
        "stable_seconds": "Wait after a file changes",
        "translation_batch_size": "Captions per translation request",
        "translation_max_cues": "Subtitle limit per video",
        "plex_url": "Plex server address",
        "translation_url": "Translation service address",
        "roots": "Media folders",
        "path_mappings": "Plex folder matches",
    }
    error = exc.errors(include_input=False)[0]
    label = labels.get(error["loc"][0]) if error["loc"] else None
    if error["type"] == "value_error":
        message = error["msg"].removeprefix("Value error, ")
        return f"{label}: {message}" if label else message
    if label:
        return f"{label}: {error['msg']}"
    return "Check your settings and try again."
