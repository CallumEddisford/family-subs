import json

import pytest

from familysubs.config import Settings
from familysubs.db import Store
from familysubs.providers import translate
from familysubs.subtitles import Cue, SubtitleError


def response(rows, reason="stop"):
    return {
        "choices": [
            {"finish_reason": reason, "message": {"content": json.dumps({"translations": rows})}}
        ]
    }


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"id": 0, "text": "甲"}, {"id": 0, "text": "乙"}],
        [{"id": 0, "text": "甲"}, {"id": 99, "text": "乙"}],
        [{"id": 0, "text": ""}, {"id": 1, "text": "乙"}],
        [{"id": 0, "text": "<b></b>"}, {"id": 1, "text": "乙"}],
    ],
)
def test_invalid_translations_are_not_cached(tmp_path, monkeypatch, rows):
    store = Store(tmp_path)
    monkeypatch.setattr("familysubs.providers.request_json", lambda *a, **kw: response(rows))
    with pytest.raises(SubtitleError):
        translate(
            [Cue(0, 1000, "A"), Cue(1000, 2000, "B")],
            "en",
            "zh-Hant",
            Settings(),
            store,
            lambda *a: None,
        )
    assert not store.rows("SELECT * FROM translations")


def test_completed_batches_are_cached_and_timing_is_preserved(tmp_path, monkeypatch):
    store = Store(tmp_path)
    calls = []

    def provider(*args, **kwargs):
        calls.append(kwargs)
        return response([{"id": 0, "text": "你好"}])

    monkeypatch.setattr("familysubs.providers.request_json", provider)
    cues = [Cue(1234, 4567, "Hello")]
    for _ in range(2):
        result = translate(cues, "en", "zh-Hant", Settings(), store, lambda *a: None)
        assert result == [Cue(1234, 4567, "你好")]
    assert len(calls) == 1
    assert "1234" not in json.dumps(calls[0])  # The model never edits timestamps.


def test_cue_limit_prevents_any_provider_call(tmp_path, monkeypatch):
    def unexpected(*a, **kw):
        pytest.fail("Should not call provider")

    monkeypatch.setattr("familysubs.providers.request_json", unexpected)
    with pytest.raises(SubtitleError, match="translation limit"):
        translate(
            [Cue(0, 1000, "A"), Cue(1000, 2000, "B")],
            "en",
            "zh-Hant",
            Settings(translation_max_cues=1),
            Store(tmp_path),
            lambda *a: None,
        )


def test_plex_refresh_preserves_nas_folder_alias(tmp_path, monkeypatch):
    from contextlib import contextmanager

    import httpx

    from familysubs.providers import refresh_plex

    real = tmp_path / "actual-media"
    real.mkdir()
    alias = tmp_path / "plex-home"
    try:
        alias.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation is unavailable for this account")
    video = real / "Film" / "Film.mkv"
    video.parent.mkdir()
    video.write_bytes(b"test")
    monkeypatch.setattr(
        "familysubs.providers.plex_libraries", lambda _: [{"key": "1", "paths": [str(alias)]}]
    )
    calls = []

    @contextmanager
    def get(method, url, **kwargs):
        calls.append(kwargs)
        yield httpx.Response(200, request=httpx.Request("GET", url))

    monkeypatch.setattr("familysubs.providers.httpx.stream", get)
    assert refresh_plex(video, Settings())
    assert calls[0]["params"]["path"] == str(alias / "Film")


def mock_http(monkeypatch, handler):
    from contextlib import contextmanager

    import httpx

    real_client = httpx.Client
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=transport, **kw))

    @contextmanager
    def stream(method, url, **kwargs):
        with (
            real_client(transport=transport, trust_env=kwargs.pop("trust_env", False)) as client,
            client.stream(method, url, **kwargs) as reply,
        ):
            yield reply

    monkeypatch.setattr(httpx, "stream", stream)


def test_opensubtitles_search_redirect_and_download_flow(tmp_path, monkeypatch):
    import httpx

    from familysubs.providers import download_opensubtitles

    video = tmp_path / "Film.mkv"
    video.write_bytes(b"a" * 150000)
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path == "/api/v1/subtitles":
            assert request.headers["Api-Key"] == "private-key"
            if len(calls) == 1:
                return httpx.Response(
                    301,
                    headers={"Location": "/api/v1/subtitles?languages=en&moviehash=123"},
                    text="<html>Moved</html>",
                )
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "attributes": {
                                "moviehash_match": True,
                                "language": "en",
                                "files": [{"file_id": 42}],
                            }
                        }
                    ]
                },
            )
        if request.url.path == "/api/v1/download":
            assert request.method == "POST"
            assert json.loads(request.content)["file_id"] == 42
            return httpx.Response(200, json={"link": "https://dl.opensubtitles.com/subtitle.srt"})
        assert request.url.host == "dl.opensubtitles.com"
        assert "Api-Key" not in request.headers
        return httpx.Response(200, text="1\n00:00:01,000 --> 00:00:03,000\nHello.\n")

    mock_http(monkeypatch, handler)
    cues = download_opensubtitles(video, "en", Settings(opensubtitles_key="private-key"))
    assert cues == [Cue(1000, 3000, "Hello.")]
    assert len(calls) == 4


@pytest.mark.parametrize(
    "target",
    [
        "https://other.example/secret",
        "http://api.opensubtitles.com/path",
        "https://user:secret@api.opensubtitles.com/path",
    ],
)
def test_api_key_is_not_forwarded_to_untrusted_redirect(monkeypatch, target):
    import httpx

    from familysubs.providers import request_json

    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(301, headers={"Location": target})

    mock_http(monkeypatch, handler)
    with pytest.raises(SubtitleError, match="could not be verified") as error:
        request_json(
            "GET",
            "https://api.opensubtitles.com/api/v1/subtitles",
            service="OpenSubtitles",
            follow_same_origin_redirects=True,
            headers={"Api-Key": "private-key"},
        )
    assert len(calls) == 1
    assert "private-key" not in str(error.value) and "secret" not in str(error.value)


def test_redirect_loop_is_bounded(monkeypatch):
    import httpx

    from familysubs.providers import request_json

    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(301, headers={"Location": "/again"})

    mock_http(monkeypatch, handler)
    with pytest.raises(SubtitleError, match="too many times"):
        request_json(
            "GET", "https://api.opensubtitles.com/start", follow_same_origin_redirects=True
        )
    assert len(calls) == 4


@pytest.mark.parametrize(
    "mode,expected",
    [("invalid", "unreadable reply"), ("timeout", "too long"), ("account", "error 401")],
)
def test_provider_errors_identify_service_without_exposing_response(monkeypatch, mode, expected):
    import httpx

    from familysubs.providers import request_json

    def handler(request):
        if mode == "timeout":
            raise httpx.ReadTimeout("private-key", request=request)
        return httpx.Response(401 if mode == "account" else 200, text="private-key")

    mock_http(monkeypatch, handler)
    with pytest.raises(SubtitleError, match=expected) as error:
        request_json("GET", "https://api.opensubtitles.com/test", service="OpenSubtitles")
    assert "OpenSubtitles" in str(error.value)
    assert "private-key" not in str(error.value)


def test_title_fallback_checks_identity_warns_and_reuses_download(tmp_path, monkeypatch):
    import httpx

    from familysubs.providers import download_opensubtitles

    video = tmp_path / "A.Film.2020.1080p.BluRay-GROUP.mkv"
    video.write_bytes(b"a" * 150000)
    downloads = []

    def candidate(file_id, title):
        return {
            "attributes": {
                "language": "en",
                "release": "A.Film.2020.BluRay-GROUP",
                "feature_details": {"feature_type": "Movie", "title": title, "year": 2020},
                "files": [{"file_id": file_id}],
            }
        }

    def handler(request):
        if request.url.path.endswith("subtitles"):
            if "moviehash" in request.url.params:
                return httpx.Response(200, json={"data": []})
            assert request.url.params["year"] == "2020"
            return httpx.Response(
                200, json={"data": [candidate(10, "A Different Film"), candidate(20, "A Film")]}
            )
        if request.url.path.endswith("download"):
            downloads.append(json.loads(request.content)["file_id"])
            return httpx.Response(200, json={"link": "https://dl.opensubtitles.com/file.srt"})
        return httpx.Response(200, text="1\n00:00:01,000 --> 00:00:03,000\nHello.\n")

    mock_http(monkeypatch, handler)
    store = Store(tmp_path / "data")
    for _ in range(2):
        warnings = []
        result = download_opensubtitles(
            video,
            "en",
            Settings(),
            metadata={"kind": "movie", "title": "A Film", "year": 2020},
            warnings=warnings,
            store=store,
        )
        assert result == [Cue(1000, 3000, "Hello.")]
        assert any("Check their timing" in warning for warning in warnings)
    assert downloads == [20]


@pytest.mark.parametrize("remaining,expected", [(0, "daily download limit"), (None, "error 406")])
def test_quota_error_is_only_reported_with_explicit_signal(monkeypatch, remaining, expected):
    import httpx

    from familysubs.providers import request_json

    mock_http(
        monkeypatch,
        lambda request: httpx.Response(
            406, json={"remaining": remaining, "message": "private-key"}
        ),
    )
    with pytest.raises(SubtitleError, match=expected) as error:
        request_json(
            "POST", "https://api.opensubtitles.com/api/v1/download", service="OpenSubtitles"
        )
    assert "private-key" not in str(error.value)


def test_translation_over_real_http_preserves_timing_and_reuses_batches(tmp_path):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    calls = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == "/v1/chat/completions"
            assert self.headers["Authorization"] == "Bearer synthetic-provider-key"
            calls.append(body)
            cues = json.loads(body["messages"][1]["content"])["cues"]
            payload = response([{"id": cue["id"], "text": "你好。"} for cue in cues])
            data = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        settings = Settings(
            translation_url=f"http://127.0.0.1:{server.server_port}/v1",
            translation_key="synthetic-provider-key",
            translation_model="synthetic-model",
            translation_enabled=True,
            translation_batch_size=1,
        )
        store = Store(tmp_path / "state")
        cues = [Cue(1000, 2000, "Hello."), Cue(3000, 5000, "Welcome.")]
        for _ in range(2):
            result = translate(cues, "en", "zh-Hant", settings, store, lambda *args: None)
            assert [(cue.start, cue.end) for cue in result] == [(1000, 2000), (3000, 5000)]
            assert all(cue.text == "你好。" for cue in result)
        assert len(calls) == 2  # One request per batch; the second run is entirely cached.
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


@pytest.mark.parametrize(
    "body",
    [
        "<html>Not a Plex server</html>",
        '<MediaContainer><Directory type="movie" key="../../private"/></MediaContainer>',
        '<MediaContainer><Directory type="movie" key="1"><Location/></Directory></MediaContainer>',
        "<MediaContainer>" + "x" * 512 + "</MediaContainer>",
    ],
)
def test_plex_test_rejects_malformed_and_oversized_replies(monkeypatch, body):
    import httpx

    from familysubs.providers import plex_libraries

    mock_http(monkeypatch, lambda request: httpx.Response(200, text=body))
    monkeypatch.setattr("familysubs.providers.MAX_SUBTITLE_BYTES", 256)
    with pytest.raises(SubtitleError, match="Could not connect to Plex") as error:
        plex_libraries(Settings(plex_token="synthetic-private-token"))
    assert "synthetic-private-token" not in str(error.value)


def test_plex_page_reader_stops_before_consuming_an_unbounded_stream(monkeypatch):
    import httpx

    from familysubs.providers import read_plex_xml

    consumed = []

    class LargeReply(httpx.SyncByteStream):
        def __iter__(self):
            for number in range(1000):
                consumed.append(number)
                yield b"x" * 65536

    monkeypatch.setattr("familysubs.providers.MAX_SUBTITLE_BYTES", 65536)
    response = httpx.Response(
        200, stream=LargeReply(), request=httpx.Request("GET", "http://plex.test")
    )
    with pytest.raises(ValueError, match="size limit"):
        read_plex_xml(response)
    assert len(consumed) == 2


@pytest.mark.parametrize("lang,tag", [("es", "spa"), ("zh-Hant", "zh"), ("fr", "fr")])
def test_open_subtitles_406_falls_back_to_plex_for_exact_video_and_language(
    tmp_path, monkeypatch, lang, tag
):
    import httpx

    from familysubs.providers import download_subtitle

    video = tmp_path / "Film.2020.mkv"
    video.write_bytes(b"video")
    cfg = Settings(
        plex_url="http://plex.example",
        plex_token="token",
        opensubtitles_enabled=True,
        opensubtitles_key="key",
    )
    calls = []

    def handler(req):
        calls.append(req.url.path)
        if req.url.host == "api.opensubtitles.com":
            assert "X-Plex-Token" not in req.headers
            return httpx.Response(406, json={"remaining": 0})
        assert req.url.host == "plex.example"
        assert req.headers["X-Plex-Token"] == "token"
        if req.url.path == "/library/metadata/123":
            return httpx.Response(
                200,
                text=f"""<MediaContainer><Video><Media>
            <Part file="{tmp_path / "other.mkv"}"><Stream streamType="3" codec="srt" languageCode="{tag}" key="/library/streams/1" providerTitle="Test"/></Part>
            <Part file="{video}">
            <Stream streamType="3" codec="srt" languageCode="{tag}" key="https://elsewhere.example/" providerTitle="Test"/>
            <Stream streamType="3" codec="srt" languageCode="deu" key="/library/streams/2" providerTitle="Test"/>
            <Stream streamType="3" codec="srt" languageCode="{tag}" key="/library/streams/3" providerTitle="Test" forced="1"/>
            <Stream streamType="3" codec="srt" languageCode="{tag}" key="/library/streams/4"/>
            <Stream streamType="3" codec="srt" languageCode="{tag}" key="/library/streams/5" providerTitle="Test"/>
            <Stream streamType="3" codec="srt" languageCode="{tag}" key="/library/streams/6" providerTitle="Test"/>
            </Part></Media></Video></MediaContainer>""",
            )
        if req.url.path == "/library/streams/5":
            return httpx.Response(302, headers={"location": "https://elsewhere.example/sub"})
        assert req.url.path == "/library/streams/6"
        return httpx.Response(200, text="1\n00:00:01,000 --> 00:00:02,000\nHello\n")

    mock_http(monkeypatch, handler)
    notes = []
    result = download_subtitle(
        video,
        lang,
        cfg,
        metadata=dict(kind="movie", title="Film", year=2020, rating_key="123"),
        warnings=notes,
    )
    assert result == [Cue(1000, 2000, "Hello")]
    assert calls == [
        "/api/v1/subtitles",
        "/library/metadata/123",
        "/library/streams/5",
        "/library/streams/6",
    ]
    assert len(notes) == 1 and "saved in Plex" in notes[0]
