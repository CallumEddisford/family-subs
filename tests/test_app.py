import pytest
from fastapi.testclient import TestClient

from familysubs.app import create_app, digest

HEADERS = {"X-FamilySubs": "1"}


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, start_engine=False)
    app.state.store.set("setup_token_hash", digest("one-time-setup-code"))
    with TestClient(app) as client:
        yield client


def setup(client):
    return client.post(
        "/api/setup",
        headers=HEADERS,
        json={"password": "test-password-123", "setup_token": "one-time-setup-code"},
    )


def test_setup_requires_token_and_auth_protects_data(client):
    assert client.get("/api/settings").status_code == 401
    for endpoint in ("browse", "check"):
        assert (
            client.post(f"/api/folders/{endpoint}", headers=HEADERS, json={"path": "/"}).status_code
            == 401
        )
    assert (
        client.post(
            "/api/setup",
            headers=HEADERS,
            json={"password": "test-password-123", "setup_token": "wrong"},
        ).status_code
        == 403
    )
    assert setup(client).status_code == 200
    assert client.get("/api/settings").status_code == 200
    assert setup(client).status_code == 409
    assert client.cookies.get("familysubs_session")


def test_secrets_never_returned_and_preserved_on_partial_save(client):
    setup(client)
    result = client.put(
        "/api/settings",
        headers=HEADERS,
        json={"translation_key": "private-api-key", "plex_token": "private-plex-token"},
    )
    assert result.status_code == 200
    assert "private-" not in result.text
    client.put("/api/settings", headers=HEADERS, json={"top_language": "ja"})
    assert client.app.state.store.settings().translation_key == "private-api-key"
    assert "private-" not in client.get("/api/settings").text
    client.put("/api/settings", headers=HEADERS, json={"clear_secrets": ["translation_key"]})
    assert not client.app.state.store.settings().translation_key


def test_csrf_and_cross_origin_writes_rejected(client):
    setup(client)
    assert client.post("/api/scan").status_code == 403
    assert (
        client.post("/api/scan", headers={**HEADERS, "Origin": "https://evil.example"}).status_code
        == 403
    )
    assert client.post("/api/scan", headers=HEADERS).status_code == 200


@pytest.mark.parametrize("origin", ["null", "https://testserver", "http://[invalid"])
def test_origin_scheme_and_malformed_origins_are_rejected(client, origin):
    setup(client)
    response = client.post("/api/scan", headers={**HEADERS, "Origin": origin})
    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-frame-options"] == "DENY"


def test_unauthenticated_responses_have_security_and_cache_headers(client):
    response = client.get("/api/settings")
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("url", ["http://localhost:wrong", "http://localhost:0", "http://bad host"])
def test_invalid_provider_addresses_are_rejected_without_server_error(client, url):
    setup(client)
    response = client.put("/api/settings", headers=HEADERS, json={"translation_url": url})
    assert response.status_code == 400


def test_logout_revokes_session(client):
    setup(client)
    cookie = client.cookies.get("familysubs_session")
    assert client.post("/api/logout", headers=HEADERS).status_code == 200
    client.cookies.set("familysubs_session", cookie)
    assert client.get("/api/settings").status_code == 401


def test_folder_browser_lists_only_visible_directories(client, tmp_path):
    setup(client)
    (tmp_path / "Movies & Shows").mkdir()
    (tmp_path / ".private").mkdir()
    (tmp_path / "private-token.txt").write_text("not returned")
    result = client.post("/api/folders/browse", headers=HEADERS, json={"path": str(tmp_path)})
    assert result.status_code == 200
    assert result.json()["folders"] == [
        {"name": "Movies & Shows", "path": str(tmp_path / "Movies & Shows")}
    ]
    assert "private-token" not in result.text
    assert result.json()["parent"] == str(tmp_path.parent)
    assert client.post("/api/folders/check", json={"path": str(tmp_path)}).status_code == 403


@pytest.mark.parametrize("path", ["relative", "\0invalid"])
def test_invalid_folder_paths_do_not_crash_or_save(client, path):
    setup(client)
    for endpoint in ("browse", "check"):
        assert (
            client.post(
                f"/api/folders/{endpoint}", headers=HEADERS, json={"path": path}
            ).status_code
            == 400
        )
    assert client.put("/api/settings", headers=HEADERS, json={"roots": [path]}).status_code == 400


def test_new_folder_is_checked_before_any_settings_are_saved(client, tmp_path):
    setup(client)
    missing = str(tmp_path / "missing")
    response = client.put(
        "/api/settings", headers=HEADERS, json={"roots": [missing], "top_language": "ja"}
    )
    assert response.status_code == 400
    assert "Folder not found" in response.text
    assert client.app.state.store.settings().roots == []
    assert client.app.state.store.settings().top_language == "zh-Hant"
    media = tmp_path / "media"
    media.mkdir()
    assert (
        client.put("/api/settings", headers=HEADERS, json={"roots": [str(media)]}).status_code
        == 200
    )
    assert list(media.iterdir()) == []
    media.rmdir()
    # A disconnected drive must not lock users out of unrelated settings or removal.
    assert (
        client.put(
            "/api/settings", headers=HEADERS, json={"roots": [str(media)], "top_language": "ja"}
        ).status_code
        == 200
    )
    assert (
        client.post("/api/folders/check", headers=HEADERS, json={"path": str(media)}).status_code
        == 400
    )
    assert client.put("/api/settings", headers=HEADERS, json={"roots": []}).status_code == 200


def test_unsupported_storage_cannot_be_added(client, tmp_path, monkeypatch):
    import errno

    setup(client)

    def unsupported(*args):
        raise OSError(errno.ENOSYS, "private implementation details")

    monkeypatch.setattr("familysubs.engine.os.link", unsupported)
    for endpoint, body in (
        ("/api/folders/check", {"path": str(tmp_path)}),
        ("/api/settings", {"roots": [str(tmp_path)]}),
    ):
        response = client.request(
            "PUT" if endpoint.endswith("settings") else "POST", endpoint, headers=HEADERS, json=body
        )
        assert response.status_code == 400
        assert "hard links" in response.text
        assert "private implementation" not in response.text
    assert client.app.state.store.settings().roots == []
    assert not list(tmp_path.glob(".familysubs-*"))


def test_demo_and_assets(client):
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    setup(client)
    demo = client.get("/api/demo").json()
    assert demo["total"] == 3
    assert "\n" in demo["cues"][0]["text"]


def test_invalid_language_pair_rejected_without_secret_echo(client):
    setup(client)
    response = client.put(
        "/api/settings",
        headers=HEADERS,
        json={"top_language": "en", "bottom_language": "en", "translation_key": "secret"},
    )
    assert response.status_code == 400
    assert "secret" not in response.text


def test_changing_provider_does_not_forward_old_key(client):
    setup(client)
    client.put("/api/settings", headers=HEADERS, json={"translation_key": "key-for-provider-one"})
    client.put(
        "/api/settings",
        headers=HEADERS,
        json={"translation_url": "https://second-provider.example/v1"},
    )
    assert not client.app.state.store.settings().translation_key


def test_changing_plex_url_does_not_send_saved_token_to_new_server(client):
    setup(client)
    client.put("/api/settings", headers=HEADERS, json={"plex_token": "old-server-token"})
    result = client.put(
        "/api/settings", headers=HEADERS, json={"plex_url": "http://other-server:32400"}
    )
    assert result.status_code == 200
    assert not client.app.state.store.settings().plex_token


def test_malformed_clear_secret_list_is_rejected(client):
    setup(client)
    result = client.put("/api/settings", headers=HEADERS, json={"clear_secrets": [{}]})
    assert result.status_code == 400


def test_activity_history_can_page_and_filter(client):
    setup(client)
    with client.app.state.store.connect() as db:
        db.execute("INSERT INTO items VALUES ('film','/film.mkv','Film','fp',1,0,1)")
        db.executemany(
            "INSERT INTO jobs(item_id,signature,state,created,updated) VALUES ('film','fp',?,0,0)",
            [("done",)] * 60 + [("queued",)],
        )
    page = client.get("/api/jobs?offset=50&limit=50").json()
    assert page["total"] == 61 and len(page["jobs"]) == 11
    assert page["jobs"][0]["poster"] is None
    with client.app.state.store.connect() as db:
        db.execute(
            "INSERT INTO catalog(key,library_key,kind,title,sort_title,thumb) VALUES ('movie','movies','movie','Film','Film','/private/plex/art')"
        )
        db.execute(
            "INSERT INTO catalog_files(item_id,entry_key,entity_key,title) VALUES ('film','movie','movie','Film')"
        )
    queued = client.get("/api/jobs?state=queued").json()
    assert queued["total"] == 1 and queued["jobs"][0]["state"] == "queued"
    assert queued["jobs"][0]["poster"] == "/api/catalog/movie/poster"
    assert queued["jobs"][0]["catalog_key"] == "movie"
    assert "/private/plex/art" not in str(queued)
    assert client.get("/api/jobs?state=invalid").status_code == 400


def test_login_rate_limit_and_cookie_protection(client):
    setup(client)
    cookie = client.cookies.get("familysubs_session")
    assert cookie
    # A successful setup does not use up one of the ten failed attempts.
    for _ in range(10):
        assert (
            client.post("/api/login", headers=HEADERS, json={"password": "wrong"}).status_code
            == 401
        )
    assert client.post("/api/login", headers=HEADERS, json={"password": "wrong"}).status_code == 429


@pytest.mark.parametrize("provider", ["subdl", "subsource"])
def test_free_provider_keys_are_required_private_and_preserved(client, provider):
    setup(client)
    enabled, key = provider + "_enabled", provider + "_key"
    assert client.put("/api/settings", headers=HEADERS, json={enabled: True}).status_code == 400
    result = client.put(
        "/api/settings", headers=HEADERS, json={enabled: True, key: "synthetic-private-key"}
    )
    assert result.status_code == 200
    assert "synthetic-private-key" not in result.text
    assert result.json()["settings"][key + "_configured"]
    assert (
        client.put("/api/settings", headers=HEADERS, json={"bottom_language": "fr"}).status_code
        == 200
    )
    assert getattr(client.app.state.store.settings(), key) == "synthetic-private-key"
    assert "synthetic-private-key" not in client.get("/api/settings").text
    assert (
        client.put(
            "/api/settings", headers=HEADERS, json={enabled: False, "clear_secrets": [key]}
        ).status_code
        == 200
    )
    assert not getattr(client.app.state.store.settings(), key)


def test_preview_separates_processing_details_from_review_warnings(client, tmp_path):
    import json

    from familysubs.config import Settings

    setup(client)
    store = client.app.state.store
    store.set("settings", Settings(roots=[str(tmp_path)]).model_dump())
    output = tmp_path / "test.mul.srt"
    output.write_text("1\n00:00:01,000 --> 00:00:03,000\n你好\nHello\n", encoding="utf-8")
    with store.connect() as db:
        db.execute(
            "INSERT INTO jobs(item_id,signature,state,output,warnings,notes,created,updated) VALUES ('x','x','done',?,'[]',?,1,1)",
            (str(output), json.dumps(["Used another provider."])),
        )
    result = client.get("/api/jobs/1/preview").json()
    assert result["warnings"] == []
    assert result["notes"] == ["Used another provider."]
    assert result["cues"][0]["text"] == "你好\nHello"


def test_download_returns_original_utf8_file_and_requires_login(client, tmp_path):
    from urllib.parse import quote

    from familysubs.config import Settings

    store = client.app.state.store
    store.set("settings", Settings(roots=[str(tmp_path)]).model_dump())
    output = tmp_path / "一起看.familysubs-zh-Hant-TW-en.mul.srt"
    content = "1\n00:00:01,000 --> 00:00:03,000\n你好\nHello\n".encode()
    output.write_bytes(content)
    with store.connect() as db:
        db.execute(
            "INSERT INTO jobs(item_id,signature,state,output,created,updated) VALUES ('x','x','done',?,1,1)",
            (str(output),),
        )
    assert client.get("/api/jobs/1/download").status_code == 401
    setup(client)
    response = client.get("/api/jobs/1/download")
    assert response.status_code == 200
    assert response.content == content
    assert response.headers["content-type"] == "application/x-subrip; charset=utf-8"
    assert response.headers["content-disposition"] == "attachment; filename*=UTF-8''" + quote(
        output.name
    )
    assert response.headers["cache-control"] == "no-store"
    assert client.get("/api/jobs/1/preview").json()["filename"] == output.name
    client.post("/api/logout", headers=HEADERS)
    assert client.get("/api/jobs/1/download").status_code == 401


@pytest.mark.parametrize("endpoint", ["preview", "download"])
def test_saved_subtitles_are_bounded_and_limited_to_current_media_folders(
    client, tmp_path, endpoint
):
    from familysubs.config import Settings
    from familysubs.subtitles import MAX_SUBTITLE_BYTES

    setup(client)
    store = client.app.state.store
    media = tmp_path / "media"
    media.mkdir()
    store.set("settings", Settings(roots=[str(media)]).model_dump())
    output = tmp_path / "private.srt"
    output.write_text("private data", encoding="utf-8")
    with store.connect() as db:
        db.execute(
            "INSERT INTO jobs(item_id,signature,state,output,created,updated) VALUES ('x','x','done',?,1,1)",
            (str(output),),
        )
    url = f"/api/jobs/1/{endpoint}"
    assert client.get(url).status_code == 404
    output = media / "subtitles.srt"
    with store.connect() as db:
        db.execute("UPDATE jobs SET output=?", (str(output),))
    assert client.get(url).status_code == 404
    output.write_bytes(b"x" * (MAX_SUBTITLE_BYTES + 1))
    assert client.get(url).status_code == 400
    output.unlink()
    # Resolving a symlink must not let a saved job read outside current roots.
    try:
        output.symlink_to(tmp_path / "private.srt")
    except OSError:
        return  # Creating symlinks can require an additional Windows privilege.
    assert client.get(url).status_code == 404


def test_dashboard_retains_queue_count_after_changing_usual_languages(client, tmp_path):
    from familysubs.config import Settings

    setup(client)
    store = client.app.state.store
    (tmp_path / "Film.mkv").write_bytes(b"fixture")
    store.set("settings", Settings(roots=[str(tmp_path)], stable_seconds=0).model_dump())
    client.app.state.engine.scan()
    client.app.state.engine.enqueue(store.rows("SELECT id FROM items")[0]["id"])
    client.put("/api/settings", headers=HEADERS, json={"top_language": "fr"})
    dashboard = client.get("/api/dashboard").json()
    assert dashboard["counts"] == {}
    assert dashboard["pending_count"] == 1


def test_authenticated_catalogue_exposes_capabilities_and_accepts_new_languages(client):
    assert client.get("/api/settings").status_code == 401
    setup(client)
    data = client.get("/api/settings").json()
    assert data["languages"]["cy"] == "Welsh"
    assert "wel" in data["language_info"]["aliases"]["cy"]
    assert "cy" in data["language_info"]["providers"]["subsource"]["languages"]
    result = client.put(
        "/api/settings", headers=HEADERS, json={"top_language": "cym", "bottom_language": "urd"}
    )
    assert result.status_code == 200
    assert result.json()["settings"]["top_language"] == "cy"


def test_combine_two_files_without_a_library_or_saved_job(client, tmp_path):
    top = "WEBVTT\n\nopening\n00:01.000 --> 00:03.000 align:start\nمرحبا\n".encode()
    bottom = "1\n00:00:01,000 --> 00:00:03,000\nHello!\n".encode("utf-16")
    url = f"/api/combine?top_size={len(top)}"
    assert client.post(url, headers=HEADERS, content=top + bottom).status_code == 401
    setup(client)
    before = set(tmp_path.iterdir())
    assert client.post(url, content=top + bottom).status_code == 403
    response = client.post(url, headers=HEADERS, content=top + bottom)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["content"] == "1\n00:00:01,000 --> 00:00:03,000\nمرحبا\nHello!\n\n"
    assert result["cues"] == [
        {"start": "00:00:01,000", "end": "00:00:03,000", "text": "مرحبا\nHello!"}
    ]
    assert not client.app.state.store.rows("SELECT * FROM jobs")
    assert set(tmp_path.iterdir()) == before


def test_combine_rejects_duplicate_damaged_and_oversized_tracks(client, monkeypatch):
    setup(client)
    top = b"1\n00:00:01,000 --> 00:00:03,000\nHello\n"
    url = f"/api/combine?top_size={len(top)}"
    monkeypatch.setattr("familysubs.app.MAX_SUBTITLE_BYTES", len(top))
    assert client.post(url, headers=HEADERS, content=top + top + b"x").status_code == 413
    for content, reason in [
        (top, "two subtitle"),
        (top + top, "same captions"),
        (top + b"x", "Bottom file"),
    ]:
        response = client.post(url, headers=HEADERS, content=content)
        assert response.status_code == 400
        assert reason in response.text
    assert client.post("/api/combine?top_size=-1", headers=HEADERS, content=top).status_code == 400


def test_retry_uses_job_languages_without_changing_current_preferences(client, tmp_path):
    setup(client)
    (tmp_path / "Film.mkv").touch()
    client.put(
        "/api/settings", headers=HEADERS, json={"roots": [str(tmp_path)], "stable_seconds": 0}
    )
    engine = client.app.state.engine
    engine.scan()
    item = engine.store.rows("SELECT id FROM items")[0]["id"]
    engine.enqueue(item)
    client.post("/api/jobs/1/cancel", headers=HEADERS)
    engine.enqueue(item, overrides={"top_language": "fr"})
    client.post("/api/jobs/2/cancel", headers=HEADERS)
    assert client.post("/api/jobs/1/retry", headers=HEADERS).json()["queued"]
    assert (
        engine.store.rows("SELECT languages FROM jobs WHERE id=3")[0]["languages"] == "zh-Hant + en"
    )
    assert client.get(f"/api/items/{item}/languages").json()["selected"]["top_language"] == "fr"


def test_translation_sample_always_tests_current_account(client, monkeypatch):
    from test_providers import response

    setup(client)
    calls = []

    def service(*args, **kwargs):
        calls.append(kwargs["headers"]["Authorization"])
        return response([{"id": 0, "text": "你好"}])

    monkeypatch.setattr("familysubs.providers.request_json", service)
    for key in ("first", "second"):
        assert client.put(
            "/api/settings",
            headers=HEADERS,
            json={"translation_key": key, "translation_model": "example"},
        ).is_success
        assert client.post("/api/translation/test", headers=HEADERS).json() == {"text": "你好"}
    assert calls == ["Bearer first", "Bearer second"]
    assert not client.app.state.store.rows("SELECT * FROM translations")


def test_preview_flags_are_filtered_before_paging_without_changing_the_download(client, tmp_path):
    from familysubs.config import Settings
    from familysubs.subtitles import Cue, compose

    setup(client)
    store = client.app.state.store
    store.set("settings", Settings(roots=[str(tmp_path)]).model_dump())
    output = tmp_path / "captions.mul.srt"
    cues = [Cue(i * 3000, i * 3000 + 2000, "你好\nHello" if i % 2 else "Hello") for i in range(108)]
    cues[1].text = "[music]"
    cues[3].text = "早上好\nGood morning \ufffd"
    cues[5].end = cues[5].start + 250
    cues[7].text = "你好\n" + "long " * 20
    output.write_bytes(compose(cues).encode())
    with store.connect() as db:
        db.execute(
            "INSERT INTO jobs(item_id,signature,state,output,created,updated) VALUES ('x','x','review',?,1,1)",
            (str(output),),
        )
    path = "/api/jobs/1/preview"
    first = client.get(path).json()
    assert first["review_count"] == 57 and first["total"] == 108
    assert "issues" not in first["cues"][1]
    assert first["cues"][3]["issues"] == ["Unreadable character"]
    assert first["cues"][5]["issues"] == ["Under half a second"]
    assert first["cues"][7]["issues"] == ["Long line"]
    flagged = client.get(path + "?review=true&offset=50").json()
    assert flagged["all_count"] == 108 and flagged["total"] == 57
    assert len(flagged["cues"]) == 7 and flagged["cues"][-1]["index"] == 106
    assert client.get(path + "?offset=500").json()["offset"] == 100
    assert client.get("/api/jobs/1/download").content == output.read_bytes()


def test_manual_sync_moves_one_track_and_never_drops_a_caption(client):
    setup(client)
    early = b"1\n00:00:01,000 --> 00:00:03,000\nHello\n"
    late = b"1\n00:00:03,250 --> 00:00:05,250\nBonjour\n"
    url = f"/api/combine?top_size={len(early)}"

    def combine(query):
        return client.post(url + query, headers=HEADERS, content=early + late)

    assert combine("").status_code == 400
    first = combine("&shift_ms=2250").json()
    assert "00:00:03,250 --> 00:00:05,250\nHello\nBonjour" in first["content"]
    second = combine("&shift_ms=-2250&move_bottom=true").json()
    assert "00:00:01,000 --> 00:00:03,000\nHello\nBonjour" in second["content"]
    assert "before the start" in combine("&shift_ms=-1001").text
    assert "600 seconds" in combine("&shift_ms=600001").text
    assert combine("&shift_ms=-600001").status_code == 400
    assert combine("&shift_ms=oops").status_code == 422


def test_only_known_local_files_can_be_assigned_to_selected_languages(client, tmp_path):
    from familysubs.config import Settings

    setup(client)
    store = client.app.state.store
    store.set("settings", Settings(roots=[str(tmp_path)], stable_seconds=0).model_dump())
    video = tmp_path / "Movie.mkv"
    video.touch()
    raw = video.with_suffix(".srt")
    raw.write_text("1\n00:00:01,000 --> 00:00:03,000\nHello\n", encoding="utf-8")
    video.with_suffix(".vtt").touch()
    video.with_suffix(".en.srt").touch()
    client.app.state.engine.scan()
    item = store.rows("SELECT id FROM items")[0]["id"]
    url = f"/api/items/{item}/languages"
    files = client.get(url).json()["files"]
    assert [f["name"] for f in files] == ["Movie.srt", "Movie.vtt"]
    first, second = (x["id"] for x in files)

    def assign(mapping):
        return client.post(
            f"/api/items/{item}/queue",
            headers=HEADERS,
            json={"preferences": {"file_languages": mapping}},
        )

    for values in (
        {"../../x.srt": "en"},
        {"b" * 24: "en"},
        {first: "fr"},
        {first: "en", second: "en"},
        {first: []},
        ["en"],
        None,
    ):
        assert assign(values).status_code == 400
    raw.write_text("replacement", encoding="utf-8")
    assert assign({first: "en"}).status_code == 400
    assert not store.rows("SELECT * FROM jobs")
    assert not store.rows("SELECT * FROM item_preferences")
    client.app.state.engine.scan()
    fresh = client.get(url).json()["files"][0]["id"]
    assert assign({fresh: "en"}).json()["queued"]
    assert client.get(url).json()["selected"]["file_languages"] == {fresh: "en"}
    assert "file_languages" not in client.get("/api/settings").json()["settings"]
