"""Synthetic protocol fixtures: no accounts, media or live subtitle downloads required."""

import io
import zipfile
from pathlib import Path

import httpx
import pytest
from test_providers import mock_http

from familysubs.config import Settings
from familysubs.db import Store
from familysubs.matching import episode_numbers, same_title, search_identity, video_identity
from familysubs.providers import download_opensubtitles, download_subtitle
from familysubs.subtitle_sources import (
    archive_text,
    download_subdl,
    download_subsource,
    fetch_subtitle,
)
from familysubs.subtitles import Cue, SubtitleError

SRT = "1\n00:00:01,000 --> 00:00:03,000\nHello.\n"
MOVIE = {"kind": "movie", "title": "A Film", "year": 2020}
SHOW = {"kind": "show", "title": "The Show", "year": 2020, "season": 1, "episode": 2}


def zipped(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return output.getvalue()


@pytest.mark.parametrize(
    "name,numbers",
    [
        ("The.Show.S01E02.1080p", (1, 2)),
        ("The.Show.1x02", (1, 2)),
        ("The.Show.S00E02", (0, 2)),
        ("The.Show.S01E02E03", None),
        ("The.Show.S01E02-E03", None),
        ("The.Show.S01E02-03", None),
        ("The.Show.S01E02.S01E03", None),
        ("The.Show.Season.1", None),
    ],
)
def test_episode_identity(name, numbers):
    assert episode_numbers(name) == numbers


def test_local_episode_identity_and_catalog_precedence():
    video = Path("The.Show.2020.S01E02.mkv")
    assert video_identity(video) == SHOW
    assert video_identity(video, MOVIE) == MOVIE
    assert video_identity(Path("The.Show.S01E02E03.mkv")) is None
    assert search_identity(SHOW) == {
        "query": "The Show",
        "type": "episode",
        "season_number": 1,
        "episode_number": 2,
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("parent_title", "Another Show"),
        ("season_number", 2),
        ("episode_number", 3),
        ("feature_type", "Movie"),
    ],
)
def test_opensubtitles_episode_identity_rejects_wrong_results(field, value):
    feature = {
        "parent_title": "The Show",
        "feature_type": "Episode",
        "season_number": 1,
        "episode_number": 2,
    }
    assert same_title({"feature_details": feature}, SHOW)
    feature[field] = value
    assert not same_title({"feature_details": feature}, SHOW)


def test_opensubtitles_searches_tv_without_hash_match(tmp_path, monkeypatch):
    video = tmp_path / "The.Show.2020.S01E02.mkv"
    video.write_bytes(b"small synthetic video")

    def handler(request):
        if request.url.path.endswith("/subtitles"):
            assert request.url.params["season_number"] == "1"
            assert request.url.params["episode_number"] == "2"
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "attributes": {
                                "language": "en",
                                "release": "The.Show.S01E02",
                                "files": [{"file_id": 1}],
                                "feature_details": {
                                    "parent_title": "The Show",
                                    "feature_type": "Episode",
                                    "season_number": 1,
                                    "episode_number": 2,
                                },
                            }
                        }
                    ]
                },
            )
        if request.url.path.endswith("/download"):
            return httpx.Response(200, json={"link": "https://dl.opensubtitles.com/test.srt"})
        return httpx.Response(200, text=SRT)

    mock_http(monkeypatch, handler)
    assert download_opensubtitles(video, "en", Settings()) == [Cue(1000, 3000, "Hello.")]


def subdl_payload(kind="movie"):
    return {
        "status": True,
        "results": [
            {"name": "A Film" if kind == "movie" else "The Show", "year": 2020, "type": kind}
        ],
        "subtitles": [
            {
                "language": "EN",
                "release_name": "A.Film.2020.BluRay-GROUP",
                "url": "/subtitle/123.zip",
            }
        ],
    }


def test_subdl_movie_download_is_anonymous_and_cached(tmp_path, monkeypatch):
    downloads = []

    def handler(request):
        if request.url.host == "api.subdl.com":
            assert request.url.path == "/api/v1/subtitles"
            assert request.url.params["api_key"] == "synthetic-subdl"
            assert request.url.params["languages"] == "EN"
            return httpx.Response(200, json=subdl_payload())
        assert request.url.host == "dl.subdl.com"
        assert not request.url.query
        assert "x-api-key" not in request.headers and "authorization" not in request.headers
        downloads.append(request)
        return httpx.Response(200, content=zipped({"Film.en.srt": SRT}))

    mock_http(monkeypatch, handler)
    store = Store(tmp_path)
    for _ in range(2):
        assert download_subdl(
            Path("A.Film.2020.BluRay-GROUP.mkv"),
            "en",
            Settings(subdl_key="synthetic-subdl"),
            metadata=MOVIE,
            store=store,
        ) == [Cue(1000, 3000, "Hello.")]
    assert len(downloads) == 1


@pytest.mark.parametrize(
    "bad", ["title", "year", "language", "cut", "ai", "foreign", "first_result"]
)
def test_subdl_rejects_bad_matches_before_downloading(monkeypatch, bad):
    payload = subdl_payload()
    if bad == "title":
        payload["results"][0]["name"] = "Another Film"
    if bad == "year":
        payload["results"][0]["year"] = 1990
    if bad == "language":
        payload["subtitles"][0]["language"] = "FR"
    if bad == "cut":
        payload["subtitles"][0]["release_name"] += ".Extended"
    if bad == "ai":
        payload["subtitles"][0]["ai_translated"] = True
    if bad == "foreign":
        payload["subtitles"][0]["foreign_parts_only"] = True
    if bad == "first_result":
        payload["results"].insert(0, {"name": "Another Film", "year": 2020, "type": "movie"})

    def handler(request):
        assert request.url.host == "api.subdl.com"
        return httpx.Response(200, json=payload)

    mock_http(monkeypatch, handler)
    assert download_subdl(Path("A.Film.2020.mkv"), "en", Settings(), metadata=MOVIE) is None


def test_subdl_selects_requested_episode_from_unpacked_season(monkeypatch):
    payload = subdl_payload("tv")
    payload["subtitles"] = [
        {
            "language": "EN",
            "full_season": True,
            "unpack_files": [
                {
                    "language": "EN",
                    "season": 1,
                    "episode": episode,
                    "format": "srt",
                    "name": f"The.Show.S01E0{episode}.srt",
                    "release_name": f"The.Show.S01E0{episode}",
                    "url": f"/subtitle/123/{episode}",
                }
                for episode in (1, 2, 3)
            ],
        }
    ]

    def handler(request):
        if request.url.host == "api.subdl.com":
            assert request.url.params["season_number"] == "1"
            assert request.url.params["episode_number"] == "2"
            return httpx.Response(200, json=payload)
        assert request.url.path == "/subtitle/123/2"
        return httpx.Response(200, text=SRT)

    mock_http(monkeypatch, handler)
    assert download_subdl(Path("The.Show.S01E02.mkv"), "en", Settings(), metadata=SHOW)


@pytest.mark.parametrize("kind", ["movie", "show"])
def test_subsource_search_and_authenticated_zip_download(monkeypatch, kind):
    metadata = MOVIE if kind == "movie" else SHOW
    release = "A.Film.2020" if kind == "movie" else "The.Show.S01E02"

    def handler(request):
        assert request.url.host == "api.subsource.net"
        assert request.headers["X-API-Key"] == "synthetic-subsource"
        assert "api_key" not in request.url.params
        if request.url.path.endswith("/movies/search"):
            assert request.url.params["searchType"] == "text"
            if kind == "show":
                assert request.url.params["season"] == "1"
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {
                            "movieId": 123,
                            "title": metadata["title"],
                            "releaseYear": 2020,
                            "type": "movie" if kind == "movie" else "tvseries",
                            "season": 1,
                        }
                    ],
                },
            )
        if request.url.path.endswith("/subtitles"):
            assert request.url.params["movieId"] == "123"
            assert request.url.params["language"] == "english"
            assert "foreignParts" not in request.url.params
            items = [
                {"subtitleId": 7, "movieId": 123, "language": "english", "releaseInfo": [release]}
            ]
            items.insert(0, {**items[-1], "subtitleId": 4, "foreignParts": True})
            items.insert(0, {**items[-1], "subtitleId": 5, "machineTranslated": True})
            if kind == "show":
                items.insert(0, {**items[0], "subtitleId": 6, "releaseInfo": ["The.Show.S01E03"]})
            return httpx.Response(200, json={"success": True, "data": items})
        assert request.url.path.endswith("/subtitles/7/download")
        return httpx.Response(200, content=zipped({release + ".srt": SRT}))

    mock_http(monkeypatch, handler)
    assert download_subsource(
        Path(release + ".mkv"),
        "en",
        Settings(subsource_key="synthetic-subsource"),
        metadata=metadata,
    )


@pytest.mark.parametrize("second_id,expected", [(123, 1), (124, 0), (None, 0), ("123", 0)])
def test_subsource_accepts_duplicate_rows_only_for_one_valid_id(monkeypatch, second_id, expected):
    searches = []

    def handler(request):
        if request.url.path.endswith("/movies/search"):
            movie = {
                "movieId": 123,
                "title": MOVIE["title"],
                "releaseYear": MOVIE["year"],
                "type": "movie",
            }
            return httpx.Response(200, json={"data": [movie, {**movie, "movieId": second_id}]})
        assert request.url.path.endswith("/subtitles")
        searches.append(request.url.params["movieId"])
        return httpx.Response(200, json={"data": []})

    mock_http(monkeypatch, handler)
    download_subsource(Path("Film.mkv"), "en", Settings(subsource_key="test"), metadata=MOVIE)
    assert searches == ["123"] * expected


@pytest.mark.parametrize("failure", ["empty", "quota", "timeout", "bad_zip", "malformed"])
def test_automatic_fallback_to_next_provider(monkeypatch, failure):
    calls = []

    def handler(request):
        calls.append(request.url.host)
        if request.url.host == "api.subdl.com":
            if failure == "quota":
                return httpx.Response(429, text="synthetic-key")
            if failure == "timeout":
                raise httpx.ReadTimeout("synthetic-key", request=request)
            if failure == "malformed":
                return httpx.Response(200, text="not json")
            return httpx.Response(
                200,
                json=subdl_payload() if failure == "bad_zip" else {"status": True, "results": []},
            )
        if request.url.host == "dl.subdl.com":
            return httpx.Response(200, content=b"not a subtitle")
        if request.url.path.endswith("/movies/search"):
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {"movieId": 123, "title": "A Film", "releaseYear": 2020, "type": "movie"}
                    ],
                },
            )
        if request.url.path.endswith("/subtitles"):
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {
                            "subtitleId": 7,
                            "movieId": 123,
                            "language": "english",
                            "releaseInfo": ["A.Film.2020"],
                        }
                    ],
                },
            )
        return httpx.Response(200, content=zipped({"Film.srt": SRT}))

    mock_http(monkeypatch, handler)
    warnings = []
    settings = Settings(
        subdl_enabled=True,
        subdl_key="synthetic-key",
        subsource_enabled=True,
        subsource_key="synthetic-key",
    )
    assert download_subtitle(Path("Film.mkv"), "en", settings, metadata=MOVIE, warnings=warnings)
    assert calls[0] == "api.subdl.com" and calls[-1] == "api.subsource.net"
    assert "synthetic-key" not in " ".join(warnings)
    assert ("SubDL:" in " ".join(warnings)) == (failure != "empty")


def test_disabled_providers_do_not_make_requests(monkeypatch):
    mock_http(monkeypatch, lambda request: pytest.fail("Disabled provider was called"))
    assert download_subtitle(Path("Film.mkv"), "en", Settings(), metadata=MOVIE) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/sub.srt",
        "http://dl.subdl.com/sub.srt",
        "https://key@dl.subdl.com/sub.srt",
        "https://dl.subdl.com/sub.srt?api_key=private",
    ],
)
def test_download_address_cannot_leak_credentials(monkeypatch, url):
    mock_http(monkeypatch, lambda request: pytest.fail("Untrusted host was called"))
    with pytest.raises(SubtitleError, match="could not be verified"):
        fetch_subtitle(url, "SubDL", "dl.subdl.com", "en", MOVIE, None, None, file_id="123")


def test_download_redirect_does_not_forward_key(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(302, headers={"Location": "https://other.example/sub.srt"})

    mock_http(monkeypatch, handler)
    with pytest.raises(SubtitleError, match="error 302"):
        fetch_subtitle(
            "https://api.subsource.net/api/v1/subtitles/1/download",
            "SubSource",
            "api.subsource.net",
            "en",
            MOVIE,
            None,
            None,
            file_id="1",
            headers={"X-API-Key": "synthetic-key"},
        )
    assert len(calls) == 1


@pytest.mark.parametrize(
    "files",
    [
        {"../escape.srt": SRT},
        {"/absolute.srt": SRT},
        {"a.srt": SRT, "b.srt": SRT},
        {"The.Show.S01E03.srt": SRT},
        {"The.Show.S01E02E03.srt": SRT},
        {"readme.txt": SRT},
    ],
)
def test_unsafe_ambiguous_or_wrong_episode_archives_are_rejected(files):
    with pytest.raises(SubtitleError):
        archive_text(zipped(files), "en", SHOW)


def test_archive_extracts_only_requested_episode():
    content = zipped(
        {"The.Show.S01E01.srt": SRT.replace("Hello.", "Wrong"), "The.Show.S01E02.srt": SRT}
    )
    assert archive_text(content, "en", SHOW) == SRT


def test_zip_bomb_is_bounded():
    with pytest.raises(SubtitleError, match="size limit"):
        archive_text(zipped({"huge.srt": "a" * (8 * 1024 * 1024 + 1)}), "en", MOVIE)


def test_provider_cache_ids_cannot_collide(tmp_path, monkeypatch):
    mock_http(
        monkeypatch,
        lambda request: httpx.Response(
            200, text=SRT if request.url.host == "dl.subdl.com" else SRT.replace("Hello.", "Other.")
        ),
    )
    store = Store(tmp_path)
    first = fetch_subtitle(
        "https://dl.subdl.com/1", "SubDL", "dl.subdl.com", "en", MOVIE, store, None, file_id="1"
    )
    second = fetch_subtitle(
        "https://api.subsource.net/1",
        "SubSource",
        "api.subsource.net",
        "en",
        MOVIE,
        store,
        None,
        file_id="1",
    )
    assert first[0].text == "Hello." and second[0].text == "Other."


def test_all_provider_failures_are_reported_without_keys(monkeypatch):
    mock_http(monkeypatch, lambda request: httpx.Response(429, text="synthetic-private-key"))
    settings = Settings(
        subdl_enabled=True,
        subdl_key="synthetic-private-key",
        subsource_enabled=True,
        subsource_key="synthetic-private-key",
    )
    with pytest.raises(SubtitleError) as error:
        download_subtitle(Path("Film.mkv"), "en", settings, metadata=MOVIE)
    assert "SubDL" in str(error.value) and "SubSource" in str(error.value)
    assert "synthetic-private-key" not in str(error.value)


def test_opensubtitles_remains_optional_last_fallback(tmp_path, monkeypatch):
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"synthetic video")
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        if request.url.host == "api.subdl.com":
            return httpx.Response(200, json={"status": True, "results": []})
        if request.url.host == "api.subsource.net":
            return httpx.Response(200, json={"success": True, "data": []})
        if request.url.path.endswith("/subtitles"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "attributes": {
                                "language": "en",
                                "files": [{"file_id": 42}],
                                "feature_details": {
                                    "title": "A Film",
                                    "year": 2020,
                                    "feature_type": "Movie",
                                },
                            }
                        }
                    ]
                },
            )
        if request.url.path.endswith("/download"):
            return httpx.Response(200, json={"link": "https://dl.opensubtitles.com/subtitle.srt"})
        return httpx.Response(200, text=SRT)

    mock_http(monkeypatch, handler)
    settings = Settings(
        subdl_enabled=True,
        subdl_key="synthetic",
        subsource_enabled=True,
        subsource_key="synthetic",
        opensubtitles_enabled=True,
        opensubtitles_key="synthetic",
    )
    assert download_subtitle(video, "en", settings, metadata=MOVIE)
    assert hosts[:3] == ["api.subdl.com", "api.subsource.net", "api.opensubtitles.com"]


def test_new_disabled_providers_preserve_existing_job_recipes():
    import hashlib
    import json

    settings = Settings()
    old_fields = (
        "top_language",
        "bottom_language",
        "chinese_style",
        "translation_enabled",
        "translation_url",
        "translation_model",
        "opensubtitles_enabled",
    )
    old_recipe = hashlib.sha256(
        json.dumps({key: getattr(settings, key) for key in old_fields}, sort_keys=True).encode()
    ).hexdigest()[:16]
    assert settings.recipe() == old_recipe
    assert Settings(subdl_key="synthetic").recipe() == old_recipe
    assert Settings(subdl_enabled=True, subdl_key="synthetic").recipe() != old_recipe


def test_subdl_rejects_mislabeled_unpacked_episode(monkeypatch):
    payload = subdl_payload("tv")
    payload["subtitles"] = [
        {
            "language": "EN",
            "full_season": True,
            "unpack_files": [
                {
                    "language": "EN",
                    "season": 1,
                    "episode": 2,
                    "format": "srt",
                    "name": "The.Show.S01E03.srt",
                    "url": "/subtitle/123/2",
                }
            ],
        }
    ]

    def handler(request):
        assert request.url.host == "api.subdl.com"
        return httpx.Response(200, json=payload)

    mock_http(monkeypatch, handler)
    assert download_subdl(Path("The.Show.S01E02.mkv"), "en", Settings(), metadata=SHOW) is None


def test_subdl_keyed_search_link_uses_anonymous_download(monkeypatch):
    payload = subdl_payload()
    payload["subtitles"][0]["url"] += "?api_key=private-search-key"

    def handler(request):
        if request.url.host == "api.subdl.com":
            return httpx.Response(200, json=payload)
        assert request.url.host == "dl.subdl.com"
        assert not request.url.query
        assert "x-api-key" not in request.headers
        return httpx.Response(200, text=SRT)

    mock_http(monkeypatch, handler)
    assert download_subdl(Path("A.Film.2020.mkv"), "en", Settings(), metadata=MOVIE)


@pytest.mark.parametrize("provider", ["subdl", "subsource", "opensubtitles"])
def test_incompatible_download_tries_next_ranked_release(monkeypatch, tmp_path, provider):
    video = tmp_path / "A.Film.2020.mkv"
    video.write_bytes(b"synthetic")
    calls = []

    def handler(request):
        path = request.url.path
        if request.url.host == "api.subdl.com":
            payload = subdl_payload()
            payload["subtitles"] = [
                dict(payload["subtitles"][0], url=f"/subtitle/{i}.srt") for i in range(1, 4)
            ]
            return httpx.Response(200, json=payload)
        if path.endswith("/movies/search"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"movieId": 1, "title": "A Film", "releaseYear": 2020, "type": "movie"}
                    ]
                },
            )
        if path.endswith("/subtitles"):
            if provider == "subsource":
                data = [
                    dict(subtitleId=i, movieId=1, language="english", releaseInfo=["A.Film.2020"])
                    for i in range(1, 4)
                ]
            else:
                data = [
                    dict(
                        attributes=dict(
                            language="en",
                            release="A.Film.2020",
                            files=[{"file_id": i}],
                            feature_details=dict(title="A Film", year=2020, feature_type="Movie"),
                        )
                    )
                    for i in range(1, 4)
                ]
            return httpx.Response(200, json={"data": data})
        if path.endswith("/download") and provider == "opensubtitles":
            import json

            number = json.loads(request.content)["file_id"]
            return httpx.Response(200, json={"link": f"https://dl.opensubtitles.com/{number}.srt"})
        number = (
            path.split("/")[-2] if provider == "subsource" else path.split("/")[-1].split(".")[0]
        )
        calls.append(number)
        return httpx.Response(200, text=SRT.replace("Hello.", f"Candidate {number}"))

    mock_http(monkeypatch, handler)
    config = Settings(**{provider + "_enabled": True, provider + "_key": "synthetic"})
    result = download_subtitle(
        video, "en", config, metadata=MOVIE, accept=lambda cues: cues[0].text == "Candidate 2"
    )
    assert result[0].text == "Candidate 2"
    assert calls == ["1", "2"]


def test_recovery_download_limit_deduplication_and_failed_provider_stop():
    from familysubs.providers import select_subtitle

    calls = []

    def load(candidate, notes):
        calls.append(candidate)
        notes.append("rejected source warning")
        return [Cue(1000, 3000, str(candidate))]

    warnings = []
    assert (
        select_subtitle([1, 1, 2, 3, 4, 5], load, accept=lambda cues: False, warnings=warnings)
        is None
    )
    assert calls == [1, 2, 3, 4]
    assert warnings == []

    def unavailable(candidate, notes):
        calls.append(candidate)
        raise SubtitleError("daily download limit")

    calls.clear()
    with pytest.raises(SubtitleError, match="daily download limit"):
        select_subtitle([1, 2, 3], unavailable, accept=lambda cues: False)
    assert calls == [1]


def test_shutdown_during_candidate_validation_does_not_try_more_downloads(monkeypatch):
    from familysubs.subtitles import ProcessingStopped

    calls = []

    def first(*args, **kwargs):
        calls.append("first")
        raise ProcessingStopped("closing")

    monkeypatch.setattr("familysubs.subtitle_sources.download_subdl", first)
    monkeypatch.setattr(
        "familysubs.subtitle_sources.download_subsource",
        lambda *a, **kw: pytest.fail("Continued after shutdown"),
    )
    with pytest.raises(ProcessingStopped):
        download_subtitle(
            Path("A.Film.2020.mkv"),
            "en",
            Settings(
                subdl_enabled=True,
                subdl_key="synthetic",
                subsource_enabled=True,
                subsource_key="synthetic",
            ),
        )
    assert calls == ["first"]


def test_rejected_hash_result_falls_back_to_title_without_downloading_same_file_twice(
    monkeypatch, tmp_path
):
    video = tmp_path / "A.Film.2020.mkv"
    video.write_bytes(b"x" * 150000)
    searches = []
    downloads = []

    def handler(request):
        if request.url.path.endswith("/subtitles"):
            is_hash = "moviehash" in request.url.params
            searches.append(is_hash)
            rows = []
            for number in [1] if is_hash else [1, 2]:
                rows.append(
                    {
                        "attributes": dict(
                            language="en",
                            moviehash_match=is_hash,
                            release="A.Film.2020",
                            files=[{"file_id": number}],
                            feature_details={
                                "title": "A Film",
                                "year": 2020,
                                "feature_type": "Movie",
                            },
                        )
                    }
                )
            return httpx.Response(200, json={"data": rows})
        if request.url.path.endswith("/download"):
            import json

            number = json.loads(request.content)["file_id"]
            downloads.append(number)
            return httpx.Response(200, json={"link": f"https://dl.opensubtitles.com/{number}.srt"})
        return httpx.Response(200, text=SRT.replace("Hello.", request.url.path))

    mock_http(monkeypatch, handler)
    result = download_opensubtitles(
        video, "en", Settings(), metadata=MOVIE, accept=lambda cues: cues[0].text == "/2.srt"
    )
    assert result[0].text == "/2.srt"
    assert searches == [True, False] and downloads == [1, 2]


def test_unreadable_download_tries_next_release_but_does_not_change_quota_handling():
    from familysubs.providers import select_subtitle
    from familysubs.subtitles import SubtitleContentError

    calls = []
    notes = []

    def load(candidate, warnings):
        calls.append(candidate)
        if candidate == 1:
            raise SubtitleContentError("Invalid SRT")
        return [Cue(1000, 3000, "Hello")]

    assert select_subtitle([1, 2, 3], load, warnings=notes) == [Cue(1000, 3000, "Hello")]
    assert calls == [1, 2]
    assert any("unreadable" in note for note in notes)


@pytest.mark.parametrize(
    "normal,sdh,metadata",
    [
        ("Film.2026.WEB-DL-GROUP.srt", "Film.2026.WEB-DL-GROUP.SDH.srt", MOVIE),
        ("Film.2026.AMZN.WEB-en.srt", "Film.2026.AMZN.WEB-sdh.srt", MOVIE),
        ("The.Show.S01E02.WEB.srt", "The.Show.S01E02.WEB (SDH).srt", SHOW),
    ],
)
def test_archive_uses_normal_dialogue_from_same_release_sdh_pair(normal, sdh, metadata):
    content = zipped({sdh: SRT.replace("Hello.", "[Music] Hello."), normal: SRT})
    assert archive_text(content, "en", metadata) == SRT


def test_archive_does_not_guess_between_different_releases_or_language_tracks():
    for files in (
        {"Film.theatrical.srt": SRT, "Film.extended.sdh.srt": SRT},
        {"Film.es.srt": SRT, "Film.en.sdh.srt": SRT},
        {"Film.en.srt": SRT, "Film.other.srt": SRT, "Film.sdh.srt": SRT},
    ):
        with pytest.raises(SubtitleError):
            archive_text(zipped(files), "en", MOVIE)


@pytest.mark.parametrize(
    "language,code", [("en", "EN"), ("fr", "FR"), ("zh-Hant", "ZH"), ("zh-Hans", "ZH_BG")]
)
def test_subdl_retries_refused_download_with_configured_key_only(
    tmp_path, monkeypatch, language, code
):
    payload = subdl_payload()
    payload["results"][0]["imdb_id"] = "tt1234567"
    payload["subtitles"][0].update(language=code, url="/subtitle/group/file?api_key=untrusted")
    requests = []

    def handler(req):
        if req.url.host == "api.subdl.com":
            assert req.url.params["imdb_id"] == "tt1234567"
            assert "film_name" not in req.url.params
            assert code in req.url.params["languages"].split(",")
            return httpx.Response(200, json=payload)
        assert req.url.host == "dl.subdl.com" and not req.url.query
        requests.append(req.headers.get("x-api-key"))
        if len(requests) == 1:
            return httpx.Response(403, json={"error": "download needs key"})
        return httpx.Response(200, text=SRT)

    mock_http(monkeypatch, handler)
    store = Store(tmp_path)
    for _ in range(2):
        assert download_subdl(
            Path("film.mkv"),
            language,
            Settings(subdl_key="configured"),
            metadata=dict(MOVIE, imdb_id="tt1234567"),
            store=store,
        )
    assert requests == [None, "configured"]
    assert (
        store.rows("select file_id from provider_downloads")[0]["file_id"]
        == f"/subtitle/group/file:{language}:None:None"
    )


def test_subdl_refuses_wrong_film_even_when_name_and_year_match(monkeypatch):
    def reply(req):
        assert req.url.host == "api.subdl.com"
        data = subdl_payload()
        data["results"][0]["imdb_id"] = "tt9999999"
        return httpx.Response(200, json=data)

    mock_http(monkeypatch, reply)
    assert not download_subdl(
        Path("film.mkv"), "fr", Settings(), metadata=dict(MOVIE, imdb_id="tt1234567")
    )


def test_subdl_never_sends_download_credentials_to_redirect_or_arbitrary_path(monkeypatch):
    calls = []

    def handler(req):
        calls.append((req.url.host, req.url.path, req.headers.get("x-api-key")))
        if req.headers.get("x-api-key"):
            return httpx.Response(302, headers={"location": "https://elsewhere.example/"})
        return httpx.Response(403)

    mock_http(monkeypatch, handler)
    for path in ("/not-a-subtitle", "/subtitle/pack/file"):
        with pytest.raises(SubtitleError):
            fetch_subtitle(
                "https://dl.subdl.com" + path,
                "SubDL",
                "dl.subdl.com",
                "en",
                MOVIE,
                None,
                [],
                file_id=path,
                subdl_key="key",
            )
    assert calls == [
        ("dl.subdl.com", "/not-a-subtitle", None),
        ("dl.subdl.com", "/subtitle/pack/file", None),
        ("dl.subdl.com", "/subtitle/pack/file", "key"),
    ]


def test_exhausted_service_does_not_block_other_language_or_refuse_its_cache(tmp_path, monkeypatch):
    movie = tmp_path / "A.Film.2020.mkv"
    movie.write_bytes(b"media")
    store = Store(tmp_path / "data")
    cfg = Settings(
        subdl_enabled=True, subdl_key="subdl", opensubtitles_enabled=True, opensubtitles_key="other"
    )
    downloads = []

    def handler(req):
        if req.url.host == "api.subdl.com":
            return httpx.Response(
                200,
                json=subdl_payload() if req.url.params["languages"] == "EN" else {"results": []},
            )
        if req.url.host == "dl.subdl.com":
            return httpx.Response(200, text=SRT)
        if req.url.path.endswith("/subtitles"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "attributes": {
                                "language": "fr",
                                "feature_details": {
                                    "feature_type": "Movie",
                                    "title": "A Film",
                                    "year": 2020,
                                },
                                "files": [{"file_id": i}],
                            }
                        }
                        for i in (1, 2)
                    ]
                },
            )
        downloads.append(1)
        return httpx.Response(406, json={"remaining": 0, "message": "private"})

    mock_http(monkeypatch, handler)
    limits = {}
    for _ in range(2):
        with pytest.raises(SubtitleError, match="daily download limit") as err:
            download_subtitle(movie, "fr", cfg, limits=limits, store=store)
        assert "private" not in str(err.value)
    assert download_subtitle(movie, "en", cfg, limits=limits, store=store)
    with store.connect() as db:
        db.execute("insert into subtitle_downloads values(2,?,1)", (SRT,))
    assert download_subtitle(movie, "fr", cfg, limits=limits, store=store)
    assert len(downloads) == 1


def test_missing_file_advances_to_next_release(monkeypatch):
    payload = subdl_payload()
    payload["subtitles"].append(dict(payload["subtitles"][0], url="/subtitle/456.zip"))

    def handler(req):
        if req.url.host == "api.subdl.com":
            return httpx.Response(200, json=payload)
        return (
            httpx.Response(410)
            if req.url.path.endswith("123.zip")
            else httpx.Response(200, text=SRT)
        )

    mock_http(monkeypatch, handler)
    assert download_subdl(Path("film.mkv"), "en", Settings(), metadata=MOVIE)


def test_subdl_missing_imdb_match_retries_by_title(monkeypatch):
    searches = []

    def handler(req):
        if req.url.host == "dl.subdl.com":
            return httpx.Response(200, text=SRT)
        searches.append(req.url.params)
        if "imdb_id" in req.url.params:
            return httpx.Response(200, json={"status": False, "error": "Can't find movie or tv"})
        return httpx.Response(200, json=subdl_payload())

    mock_http(monkeypatch, handler)
    assert download_subdl(
        Path("A.Film.2020.mkv"), "en", Settings(), metadata={**MOVIE, "imdb_id": "tt1234567"}
    )
    assert (
        len(searches) == 2
        and searches[0]["imdb_id"] == "tt1234567"
        and searches[1]["film_name"] == "A Film"
    )


@pytest.mark.parametrize(
    "alternate,expected",
    [
        ({}, True),
        ({"imdbId": "tt9999999", "title": SHOW["title"]}, False),
        ({"season": 2}, False),
        ({"releaseYear": 2019}, False),
    ],
)
def test_subsource_localised_series_requires_correct_identity_and_season(
    monkeypatch, alternate, expected
):
    seen = []

    def handler(req):
        if req.url.path.endswith("/movies/search"):
            seen.append(req.url.params["searchType"])
            if len(seen) == 1:
                assert req.url.params["imdb"] == "tt1234567" and req.url.params["season"] == "1"
            data = [
                {
                    "movieId": 78,
                    "title": "La série",
                    "releaseYear": 2020,
                    "type": "tvseries",
                    "season": 1,
                    "imdbId": "tt1234567",
                    **alternate,
                }
            ]
            return httpx.Response(200, json={"success": True, "data": data})
        assert expected
        if req.url.path.endswith("/subtitles"):
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {
                            "subtitleId": 7,
                            "movieId": 78,
                            "language": "english",
                            "releaseInfo": ["The.Show.S01E02"],
                        }
                    ],
                },
            )
        assert req.url.path.endswith("/subtitles/7/download")
        return httpx.Response(200, content=zipped({"The.Show.S01E02.srt": SRT}))

    mock_http(monkeypatch, handler)
    result = download_subsource(
        Path("The.Show.S01E02.mkv"), "en", Settings(), metadata={**SHOW, "imdb_id": "tt1234567"}
    )
    assert bool(result) == expected
    assert seen == (["imdb"] if expected else ["imdb", "text"])
