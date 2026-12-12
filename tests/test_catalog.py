import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from familysubs import catalog
from familysubs.app import create_app, digest
from familysubs.config import Settings
from familysubs.db import Store
from familysubs.engine import Engine
from familysubs.subtitles import SubtitleError


@pytest.fixture
def snapshot(tmp_path):
    libraries = [
        dict(key="movies", title="Films", kind="movie", source="plex"),
        dict(key="tv", title="TV shows", kind="show", source="plex"),
    ]

    def entity(key, lib, kind, title, year, added):
        return dict(
            key=key,
            library_key=lib,
            kind=kind,
            title=title,
            sort_title=title,
            year=year,
            summary="Summary",
            thumb="/library/metadata/1/thumb/2",
            added_at=added,
        )

    entities = [
        entity("film", "movies", "movie", "A Film", 2020, 2),
        entity("show", "tv", "show", "The Show", 2022, 1),
    ]
    files = []
    for name, entry, key, title, season, episode in (
        ("film-1080.mkv", "film", "film", "A Film", None, None),
        ("film-4k.mkv", "film", "film", "A Film", None, None),
        ("ep10.mkv", "episode10", "show", "A hidden voyage", 2, 10),
        ("ep2.mkv", "episode2", "show", "Second", 2, 2),
        ("special.mkv", "special", "show", "Christmas special", 0, 1),
    ):
        path = tmp_path / name
        path.write_bytes(b"test video")
        files.append(
            dict(
                path=str(path),
                entry_key=entry,
                entity_key=key,
                title=title,
                season=season,
                episode=episode,
                resolution="1080",
                duration=1000,
                added_at=3,
            )
        )
    return libraries, entities, files


def synced(tmp_path, snapshot, monkeypatch):
    store = Store(tmp_path / "state")
    store.set(
        "settings",
        Settings(roots=[str(tmp_path)], stable_seconds=0, plex_token="test-token").model_dump(),
    )
    monkeypatch.setattr("familysubs.engine.plex_snapshot", lambda settings, **kwargs: snapshot)
    engine = Engine(store)
    engine.scan()
    return store, engine


def test_grouping_versions_and_numeric_seasons(tmp_path, snapshot, monkeypatch):
    store, _ = synced(tmp_path, snapshot, monkeypatch)
    data = catalog.browse(store)
    assert data["counts"] == {"movie": 1, "show": 1}
    assert data["total"] == 2
    assert data["entries"][0]["file_count"] == 2
    show = catalog.details(store, "show")
    assert [(f["season"], f["episode"]) for f in show["files"]] == [(0, 1), (2, 2), (2, 10)]
    assert show["entry"]["season_count"] == 2
    assert show["entry"]["episode_count"] == 3


def test_search_filters_sort_and_pagination(tmp_path, snapshot, monkeypatch):
    store, engine = synced(tmp_path, snapshot, monkeypatch)
    assert catalog.browse(store, q="HIDDEN voyage")["entries"][0]["title"] == "The Show"
    assert catalog.browse(store, library="movies")["total"] == 1
    assert catalog.browse(store, kind="show")["total"] == 1
    assert catalog.browse(store, q="%_'")["total"] == 0
    assert catalog.browse(store, sort="year", limit=1)["entries"][0]["key"] == "show"
    assert (
        catalog.browse(store, sort="title-desc", offset=1, limit=1)["entries"][0]["key"] == "film"
    )
    first = catalog.details(store, "film")["files"][0]
    engine.enqueue(first["id"])
    assert catalog.browse(store, status="pending")["total"] == 1
    with store.connect() as db:
        db.execute("UPDATE jobs SET state='done'")
    assert catalog.browse(store, status="ready")["entries"][0]["state"] == "partial"


def test_sync_failure_preserves_catalogue_and_jobs(tmp_path, snapshot, monkeypatch):
    store, engine = synced(tmp_path, snapshot, monkeypatch)
    first = catalog.details(store, "film")["files"][0]
    engine.enqueue(first["id"])
    before = store.rows("SELECT * FROM items")

    def fail(_, **kwargs):
        raise SubtitleError("Plex sync failed")

    monkeypatch.setattr("familysubs.engine.plex_snapshot", fail)
    engine.scan()
    assert store.rows("SELECT * FROM items") == before
    assert catalog.browse(store)["total"] == 2
    assert len(store.rows("SELECT * FROM jobs")) == 1
    assert engine.scan_errors == ["Plex sync failed"]


def test_review_results_appear_under_attention_instead_of_ready(tmp_path, snapshot, monkeypatch):
    store, engine = synced(tmp_path, snapshot, monkeypatch)
    engine.enqueue(catalog.details(store, "film")["files"][0]["id"])
    with store.connect() as db:
        db.execute("UPDATE jobs SET state='review'")
    assert catalog.browse(store, status="ready")["total"] == 0
    assert catalog.browse(store, status="attention")["entries"][0]["state"] == "review"
    assert catalog.details(store, "film")["entry"]["ready_count"] == 0
    assert catalog.overview(store)["ready"] == []
    assert len(catalog.overview(store)["attention"]) == 1


def test_migration_keeps_file_ids_and_history_and_hides_nonplex_extras(
    tmp_path, snapshot, monkeypatch
):
    store = Store(tmp_path / "state")
    config = Settings(roots=[str(tmp_path)], stable_seconds=0)
    store.set("settings", config.model_dump())
    (tmp_path / "random-extra.mp4").write_bytes(b"extra")
    engine = Engine(store)
    engine.scan()
    first_id = catalog.item_id(snapshot[2][0]["path"])
    engine.enqueue(first_id)
    config.plex_token = "test-token"
    store.set("settings", config.model_dump())
    monkeypatch.setattr("familysubs.engine.plex_snapshot", lambda settings, **kwargs: snapshot)
    engine.scan()
    assert len(catalog.details(store, "film")["files"]) == 2
    assert store.rows("SELECT * FROM jobs")[0]["item_id"] == first_id
    assert store.rows("SELECT available FROM items WHERE title='random-extra'")[0]["available"] == 0


def test_unavailable_files_are_visible_but_never_queued(tmp_path, snapshot, monkeypatch):
    Path(snapshot[2][0]["path"]).unlink()
    store, engine = synced(tmp_path, snapshot, monkeypatch)
    assert catalog.browse(store, status="unavailable")["total"] == 1
    file = next(f for f in catalog.details(store, "film")["files"] if not f["available"])
    with pytest.raises(SubtitleError):
        engine.enqueue(file["id"])


def test_empty_successful_snapshot_removes_catalogue_but_keeps_history(
    tmp_path, snapshot, monkeypatch
):
    store, engine = synced(tmp_path, snapshot, monkeypatch)
    engine.enqueue(catalog.item_id(snapshot[2][0]["path"]))
    monkeypatch.setattr("familysubs.engine.plex_snapshot", lambda settings, **kwargs: ([], [], []))
    engine.scan()
    assert catalog.browse(store)["total"] == 0
    assert store.rows("SELECT * FROM jobs")


def test_plex_pagination_variants_and_episode_metadata(monkeypatch):
    calls = []
    real_client = httpx.Client

    def handler(request):
        calls.append(request)
        if request.url.path == "/library/sections":
            return httpx.Response(
                200,
                text='<MediaContainer><Directory key="2" title="TV" type="show"/></MediaContainer>',
            )
        if request.url.params["type"] == "2":
            assert request.url.params["includeGuids"] == "1"
            return httpx.Response(
                200,
                text='<MediaContainer size="1" totalSize="1"><Directory ratingKey="8" title="A Show" year="2020"><Guid id="imdb://tt1234567"/><Guid id="tmdb://123"/></Directory></MediaContainer>',
            )
        offset = int(request.url.params["X-Plex-Container-Start"])
        if offset == 0:
            xml = "".join(
                f'<Video ratingKey="{100 + i}" title="Episode {i}" grandparentRatingKey="8" parentIndex="1" index="{i}"><Media videoResolution="1080"><Part file="/media/{i}.mkv"/></Media></Video>'
                for i in range(200)
            )
        else:
            xml = '<Video ratingKey="300" title="Finale" grandparentRatingKey="8" parentIndex="2" index="1"><Media videoResolution="4k"><Part file="/media/finale.mkv"/></Media></Video>'
        return httpx.Response(
            200, text=f'<MediaContainer totalSize="201" offset="{offset}">{xml}</MediaContainer>'
        )

    monkeypatch.setattr(
        catalog.httpx,
        "Client",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    libs, entities, files = catalog.plex_snapshot(Settings(plex_token="private-token"))
    assert len(entities) == 1 and len(files) == 201
    assert entities[0]["imdb_id"] == "tt1234567"
    assert files[-1]["season"] == 2 and files[-1]["title"] == "Finale"
    assert all(r.headers["X-Plex-Token"] == "private-token" for r in calls)
    assert "private-token" not in json.dumps((libs, entities, files))


def test_incomplete_page_fails_instead_of_publishing_partial_catalogue(monkeypatch):
    real_client = httpx.Client

    def handler(request):
        if request.url.path == "/library/sections":
            return httpx.Response(
                200,
                text='<MediaContainer><Directory key="1" title="Films" type="movie"/></MediaContainer>',
            )
        return httpx.Response(200, text='<MediaContainer totalSize="200" size="0"/>')

    monkeypatch.setattr(
        catalog.httpx,
        "Client",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    with pytest.raises(SubtitleError, match="previous library"):
        catalog.plex_snapshot(Settings())


def test_catalogue_api_auth_and_title_scoped_queue(tmp_path, snapshot, monkeypatch):
    store, _ = synced(tmp_path, snapshot, monkeypatch)
    app = create_app(store.directory, start_engine=False)
    store.set("setup_token_hash", digest("setup-code"))
    with TestClient(app) as client:
        assert client.get("/api/catalog").status_code == 401
        client.post(
            "/api/setup",
            headers={"X-FamilySubs": "1"},
            json={"password": "test-password123", "setup_token": "setup-code"},
        )
        assert client.get("/api/catalog?kind=show").json()["total"] == 1
        result = client.post("/api/catalog/film/queue", headers={"X-FamilySubs": "1"}).json()
        assert result["queued"] == 2
        assert (
            client.post("/api/catalog/film/queue", headers={"X-FamilySubs": "1"}).json()["queued"]
            == 0
        )
        assert len(store.rows("SELECT * FROM jobs")) == 2


def test_poster_does_not_fetch_arbitrary_urls(tmp_path, snapshot, monkeypatch):
    store, _ = synced(tmp_path, snapshot, monkeypatch)
    with store.connect() as db:
        db.execute("UPDATE catalog SET thumb='https://example.com/private' WHERE key='film'")

    def unexpected(*a, **kw):
        pytest.fail("Must not send the Plex credential to another host")

    monkeypatch.setattr(catalog.httpx, "stream", unexpected)
    assert catalog.poster(store, "film", store.settings()) is None


def test_custom_video_status_and_overview_collections(tmp_path, snapshot, monkeypatch):
    store, engine = synced(tmp_path, snapshot, monkeypatch)
    item = catalog.item_id(snapshot[2][0]["path"])
    engine.enqueue(item, overrides={"top_language": "fr"})
    with store.connect() as db:
        db.execute("UPDATE jobs SET state='done'")
    assert catalog.browse(store, status="ready")["total"] == 1
    app = create_app(store.directory, start_engine=False)
    store.set("setup_token_hash", digest("setup-code"))
    with TestClient(app) as client:
        client.post(
            "/api/setup",
            headers={"X-FamilySubs": "1"},
            json={"password": "test-password123", "setup_token": "setup-code"},
        )
        home = client.get("/api/home").json()
        assert len(home["recent"]) == 2 and len(home["ready"]) == 1
        assert home["ready"][0]["key"] == "film"
        choices = client.get("/api/items/" + item + "/languages").json()
        assert choices["custom"] and choices["selected"]["top_language"] == "fr"
        assert choices["defaults"]["top_language"] == "zh-Hant"
        assert client.get("/api/dashboard").json()["counts"]["done"] == 1


def test_video_choice_validation_and_retry_keeps_original_languages(
    tmp_path, snapshot, monkeypatch
):
    store, _ = synced(tmp_path, snapshot, monkeypatch)
    item = catalog.item_id(snapshot[2][0]["path"])
    app = create_app(store.directory, start_engine=False)
    store.set("setup_token_hash", digest("setup-code"))
    headers = {"X-FamilySubs": "1"}
    with TestClient(app) as client:
        assert client.get("/api/home").status_code == 401
        client.post(
            "/api/setup",
            headers=headers,
            json={"password": "test-password123", "setup_token": "setup-code"},
        )
        url = "/api/items/" + item + "/queue"
        assert (
            client.post(
                url, headers=headers, json={"preferences": {"roots": ["/other"]}}
            ).status_code
            == 400
        )
        assert not store.rows("SELECT * FROM jobs")
        assert client.post(
            url, headers=headers, json={"preferences": {"chinese_style": "Hong Kong"}}
        ).json()["queued"]
        with store.connect() as db:
            db.execute("UPDATE jobs SET state='blocked'")
        original = store.rows("SELECT * FROM jobs")[0]
        settings = store.settings()
        settings.top_language = "fr"
        store.set("settings", settings.model_dump())
        assert client.post(f"/api/jobs/{original['id']}/retry", headers=headers).json()["queued"]
        retried = store.rows("SELECT * FROM jobs ORDER BY id DESC")[0]
        assert retried["options"] == original["options"]
        assert store.settings().top_language == "fr"
