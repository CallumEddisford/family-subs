"""Language identities, honest service coverage, and real subtitle creation."""

from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from test_engine import run_one
from test_providers import mock_http

from familysubs.config import Settings
from familysubs.db import Store
from familysubs.engine import Engine
from familysubs.languages import (
    DOWNLOAD_PROVIDERS,
    LANGUAGES,
    canonical_language,
    download_codes,
    local_match_score,
)
from familysubs.providers import download_opensubtitles, download_subtitle, translate
from familysubs.subtitle_sources import download_subdl, download_subsource
from familysubs.subtitles import Cue, SubtitleError, embedded, find_sidecars


def test_practical_catalogue_keeps_familiar_languages_and_valid_service_mappings():
    assert {"cy", "gu", "pa", "ur", "fa", "pt-BR", "fr-CA", "zh-Hant", "nb"} <= LANGUAGES.keys()
    assert not {"la", "grc", "akk", "ang", "tok", "aaa", "und", "mul", "zxx"} & LANGUAGES.keys()
    for code in LANGUAGES:
        assert canonical_language(code) == code
    for provider in DOWNLOAD_PROVIDERS.values():
        assert set(provider["languages"]) <= LANGUAGES.keys()
    # A familiar language can work locally even when no service lists it.
    assert not any(download_codes(provider, "gu") for provider in DOWNLOAD_PROVIDERS)
    assert Settings(top_language="gu").top_language == "gu"


@pytest.mark.parametrize(
    "alias,code",
    [
        ("wel", "cy"),
        ("cym", "cy"),
        ("guj", "gu"),
        ("tl", "fil"),
        ("tgl", "fil"),
        ("fas", "fa"),
        ("per", "fa"),
        ("urd", "ur"),
        ("pob", "pt-BR"),
        ("PT_br", "pt-BR"),
        ("fre-ca", "fr-CA"),
        ("scc-Cyrl", "sr-Cyrl"),
        ("iw", "he"),
        ("zh_TW", "zh-Hant"),
        ("nob", "nb"),
    ],
)
def test_settings_and_file_tags_share_canonical_identities(alias, code):
    assert Settings(top_language=alias).top_language == code
    assert local_match_score(code, alias) == 0


@pytest.mark.parametrize(
    "code", ["und", "mul", "zxx", "mis", "la", "grc", "tok", "aaa", "not-a-language", "../../en"]
)
def test_metadata_and_invalid_codes_are_not_language_choices(code):
    with pytest.raises(ValidationError):
        Settings(top_language=code)


def test_duplicate_language_aliases_cannot_make_a_bilingual_pair():
    with pytest.raises(ValidationError, match="two different"):
        Settings(top_language="eng", bottom_language="en")


def test_all_language_labels_win_over_fallbacks_in_the_same_folder(tmp_path):
    video = tmp_path / "Film.mkv"
    video.touch()
    files = {code: tmp_path / f"Film.{code}.srt" for code in LANGUAGES}
    for path in files.values():
        path.touch()
    for code, path in files.items():
        assert find_sidecars(video, code)[0] == path
    files["no"].unlink()
    assert find_sidecars(video, "no")[0] == files["nb"]


def test_regions_are_preserved_and_generic_choices_prefer_generic_files(tmp_path):
    video = tmp_path / "Film.mkv"
    for code in ("pt", "por-br", "pt_PT", "fra-CA", "fra-FR"):
        (tmp_path / f"Film.{code}.srt").touch()
    assert [p.name for p in find_sidecars(video, "pt-BR")] == ["Film.por-br.srt"]
    assert find_sidecars(video, "pt")[0].name == "Film.pt.srt"
    assert [p.name for p in find_sidecars(video, "fr-CA")] == ["Film.fra-CA.srt"]


@pytest.mark.parametrize(
    "code,tag,text",
    [("cy", "cym", "Helo, bawb."), ("gu", "guj", "નમસ્તે"), ("pa", "pan", "ਸਤਿ ਸ੍ਰੀ ਅਕਾਲ")],
)
def test_new_languages_can_read_embedded_iso_three_letter_tags(monkeypatch, code, tag, text):
    import json

    commands = []

    def tool(command, **kwargs):
        commands.append(command)
        if command[0] == "probe":
            return json.dumps(
                {
                    "streams": [
                        {
                            "index": 4,
                            "codec_type": "subtitle",
                            "codec_name": "subrip",
                            "tags": {"language": tag},
                        }
                    ]
                }
            ).encode()
        return f"1\n00:00:01,000 --> 00:00:03,000\n{text}\n".encode()

    monkeypatch.setattr("familysubs.subtitles.run_tool", tool)
    assert embedded("Film.mkv", code, "probe", "convert") == [Cue(1000, 3000, text)]
    assert commands[1][commands[1].index("-map") + 1] == "0:4"


def test_real_processing_preserves_welsh_and_urdu_without_services(tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    video = media / "Film.mkv"
    video.write_bytes(b"synthetic placeholder")
    for code, text in (
        ("wel", "Gadewch i ni wylio gyda'n gilydd."),
        ("urd", "آئیے ایک ساتھ دیکھتے ہیں۔"),
    ):
        (media / f"Film.{code}.srt").write_text(
            f"1\n00:00:01,000 --> 00:00:04,000\n{text}\n", encoding="utf-8"
        )
    before = {path: path.read_bytes() for path in media.iterdir()}
    store = Store(tmp_path / "state")
    store.set(
        "settings",
        Settings(
            roots=[str(media)], stable_seconds=0, top_language="cy", bottom_language="ur"
        ).model_dump(),
    )
    job = run_one(Engine(store))
    assert job["state"] == "done", job
    text = Path(job["output"]).read_text(encoding="utf-8")
    assert "Gadewch" in text and "آئیے" in text
    assert all(path.read_bytes() == content for path, content in before.items())


def test_unknown_provider_languages_do_not_send_unfiltered_requests(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Unsupported language caused a provider request")

    monkeypatch.setattr("familysubs.subtitle_sources.checked_json", unexpected)
    monkeypatch.setattr("familysubs.providers.request_json", unexpected)
    settings = Settings(
        subdl_enabled=True,
        subdl_key="test",
        subsource_enabled=True,
        subsource_key="test",
        opensubtitles_enabled=True,
        opensubtitles_key="test",
    )
    for download in (download_subdl, download_subsource, download_opensubtitles):
        assert (
            download(
                Path("missing.mkv"), "gu", settings, metadata={"title": "Film", "kind": "movie"}
            )
            is None
        )
    with pytest.raises(SubtitleError, match="No enabled download service lists Gujarati"):
        download_subtitle(Path("missing.mkv"), "gu", settings)


@pytest.mark.parametrize(
    "download,language,wire",
    [
        (download_opensubtitles, "pt", "pt-pt"),
        (download_opensubtitles, "fil", "tl"),
        (download_opensubtitles, "pt-BR", "pt-br"),
        (download_subdl, "pt-BR", "BR_PT"),
        (download_subdl, "fr-CA", "FR_CA"),
        (download_subdl, "sr-Cyrl", "SR_CYRL"),
    ],
)
def test_services_use_their_actual_regional_codes(tmp_path, monkeypatch, download, language, wire):
    video = tmp_path / "Film.2020.mkv"
    video.write_bytes(b"small video")
    requests = []

    def handler(request):
        requests.append(request)
        assert request.url.params["languages"] == wire
        return httpx.Response(200, json={"data": []})

    mock_http(monkeypatch, handler)
    assert (
        download(
            video,
            language,
            Settings(opensubtitles_key="test", subdl_key="test"),
            metadata={"kind": "movie", "title": "Film", "year": 2020},
        )
        is None
    )
    assert requests


def test_persian_subsource_uses_the_provider_slug(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/movies/search"):
            return httpx.Response(
                200,
                json={
                    "data": [{"movieId": 1, "title": "Film", "releaseYear": 2020, "type": "movie"}]
                },
            )
        assert request.url.params["language"] == "farsi_persian"
        return httpx.Response(200, json={"data": []})

    mock_http(monkeypatch, handler)
    assert (
        download_subsource(
            Path("Film.2020.mkv"),
            "fa",
            Settings(subsource_key="test"),
            metadata={"kind": "movie", "title": "Film", "year": 2020},
        )
        is None
    )
    assert len(requests) == 2


def test_translation_uses_the_name_of_a_language_outside_the_original_list(tmp_path, monkeypatch):
    def handler(request):
        import json

        body = json.loads(request.content)
        assert "from English into Welsh" in body["messages"][0]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": '{"translations":[{"id":0,"text":"Helo."}]}'},
                    }
                ]
            },
        )

    mock_http(monkeypatch, handler)
    settings = Settings(top_language="cy", translation_enabled=True, translation_model="example")
    assert translate(
        [Cue(1000, 3000, "Hello.")], "en", "cy", settings, Store(tmp_path), lambda *args: None
    ) == [Cue(1000, 3000, "Helo.")]


@pytest.mark.parametrize(
    "name,code",
    [
        ("English", "en"),
        ("FRANÇAIS", "fr"),
        ("franc\u0327ais", "fr"),
        ("日本語", "ja"),
        ("العربية", "ar"),
        ("繁體中文", "zh-Hant"),
        ("Brazilian Portuguese", "pt-BR"),
    ],
)
def test_full_language_names_on_local_files(tmp_path, name, code):
    video = tmp_path / "Film.mkv"
    video.touch()
    source = tmp_path / f"Film.{name}.srt"
    source.touch()
    assert find_sidecars(video, code) == [source]
    assert not find_sidecars(video, "it")
