import pytest

from familysubs.config import Settings
from familysubs.db import Store
from familysubs.engine import Engine, publish
from familysubs.subtitles import SubtitleError


@pytest.fixture
def library(tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    video = media / "Family film.mkv"
    video.write_bytes(b"synthetic video placeholder: no decoding needed for sidecar tests")
    for lang, text in (("en", "Let's watch together."), ("zh-TW", "我們一起看吧。")):
        (media / f"Family film.{lang}.srt").write_text(
            f"1\n00:00:01,000 --> 00:00:03,000\n{text}\n", encoding="utf-8"
        )
    store = Store(tmp_path / "state")
    store.set("settings", Settings(roots=[str(media)], stable_seconds=0).model_dump())
    return Engine(store), video


def run_one(engine):
    engine.scan()
    item = engine.store.rows("SELECT * FROM items")[0]
    engine.enqueue(item["id"])
    job = engine.store.rows(
        "SELECT j.*, i.path FROM jobs j JOIN items i ON j.item_id=i.id ORDER BY j.id DESC"
    )[0]
    engine.process(job)
    return engine.store.rows("SELECT * FROM jobs ORDER BY id DESC")[0]


def test_pipeline_saves_bilingual_file_without_changing_originals(library):
    engine, video = library
    before = {p: p.read_bytes() for p in video.parent.iterdir()}
    job = run_one(engine)
    assert job["state"] == "done", job
    output = video.with_name("Family film.familysubs-zh-Hant-TW-en.mul.srt")
    assert "我們一起看吧。\nLet's watch together." in output.read_text(encoding="utf-8")
    assert all(path.read_bytes() == content for path, content in before.items())
    assert engine.store.rows("SELECT * FROM items")[0]["fingerprint"]


def test_existing_output_is_never_overwritten(library):
    engine, video = library
    output = video.with_name("Family film.familysubs-zh-Hant-TW-en.mul.srt")
    output.write_text("my custom subtitles")
    job = run_one(engine)
    assert job["state"] == "blocked"
    assert output.read_text() == "my custom subtitles"


def test_automatic_attempt_is_not_repeated_on_rescan_or_restart(library):
    engine, video = library
    config = engine.store.settings()
    config.auto_process = True
    engine.store.set("settings", config.model_dump())
    engine.scan()
    assert len(engine.store.rows("SELECT * FROM jobs")) == 1
    with engine.store.connect() as db:
        db.execute("UPDATE jobs SET state='blocked'")
    Engine(Store(engine.store.directory)).scan()
    assert len(engine.store.rows("SELECT * FROM jobs")) == 1
    # A newly supplied subtitle changes the signature and permits a fresh automatic attempt.
    (video.parent / "Family film.en.srt").write_text(
        "1\n00:00:01,000 --> 00:00:03,000\nA changed line\n"
    )
    engine.scan()
    assert len(engine.store.rows("SELECT * FROM jobs")) == 2


def test_removed_root_blocks_queued_job(library):
    engine, _ = library
    engine.scan()
    item = engine.store.rows("SELECT * FROM items")[0]
    engine.enqueue(item["id"])
    job = engine.store.rows("SELECT j.*,i.path FROM jobs j JOIN items i ON i.id=j.item_id")[0]
    engine.store.set("settings", Settings().model_dump())
    engine.process(job)
    assert engine.store.rows("SELECT * FROM jobs")[0]["state"] == "blocked"


def test_publish_refuses_existing_target_and_removes_temp_files(tmp_path):
    output = tmp_path / "test.srt"
    output.write_text("keep")
    with pytest.raises(SubtitleError):
        publish(output, "replace")
    assert output.read_text() == "keep"
    assert list(tmp_path.iterdir()) == [output]


def test_copy_in_progress_is_skipped(library):
    engine, video = library
    config = engine.store.settings()
    config.stable_seconds = 3600
    engine.store.set("settings", config.model_dump())
    engine.scan()
    assert not engine.store.rows("SELECT * FROM items WHERE available=1")
    assert not engine.store.rows("SELECT * FROM jobs")


def test_video_choices_do_not_change_defaults_and_survive_retries(library):
    engine, video = library
    config = engine.store.settings()
    config.chinese_style = "Hong Kong"
    engine.store.set("settings", config.model_dump())
    engine.scan()
    item = engine.store.rows("SELECT id FROM items")[0]["id"]
    engine.enqueue(item, overrides={"chinese_style": "Taiwan"})
    job = engine.store.rows("SELECT j.*,i.path FROM jobs j JOIN items i ON i.id=j.item_id")[0]
    assert engine.store.settings().chinese_style == "Hong Kong"
    engine.process(job)
    first = engine.store.rows("SELECT * FROM jobs")[0]
    assert first["state"] == "done"
    assert "zh-Hant-TW" in first["output"]
    engine.enqueue(item, overrides={"chinese_style": "Hong Kong"})
    second = engine.store.rows(
        "SELECT j.*,i.path FROM jobs j JOIN items i ON i.id=j.item_id ORDER BY j.id DESC"
    )[0]
    engine.process(second)
    assert engine.store.rows("SELECT state FROM jobs ORDER BY id DESC")[0]["state"] == "done"
    assert len(list(video.parent.glob("*.mul.srt"))) == 2
    assert engine.store.settings().chinese_style == "Hong Kong"


def test_queued_language_choice_survives_global_language_change(library):
    engine, _ = library
    engine.scan()
    item = engine.store.rows("SELECT id FROM items")[0]["id"]
    engine.enqueue(item)
    config = engine.store.settings()
    config.top_language = "fr"
    engine.store.set("settings", config.model_dump())
    job = engine.store.rows("SELECT j.*,i.path FROM jobs j JOIN items i ON i.id=j.item_id")[0]
    engine.process(job)
    result = engine.store.rows("SELECT * FROM jobs")[0]
    assert result["state"] == "done"
    assert result["languages"] == "zh-Hant + en"


def test_reset_video_choices_reuses_an_existing_completed_track(library):
    engine, _ = library
    job = run_one(engine)
    item = job["item_id"]
    with engine.store.connect() as db:
        db.execute(
            "INSERT INTO item_preferences VALUES (?,?)",
            (item, '{"chinese_style":"Hong Kong","top_language":"zh-Hant","bottom_language":"en"}'),
        )
    assert engine.enqueue(item, overrides={}) is False
    assert not engine.store.rows("SELECT * FROM item_preferences")
    assert len(engine.store.rows("SELECT * FROM jobs")) == 1


def test_active_video_cannot_change_choices_halfway_through(library):
    engine, _ = library
    engine.scan()
    item = engine.store.rows("SELECT id FROM items")[0]["id"]
    engine.enqueue(item)
    with pytest.raises(SubtitleError, match="already waiting"):
        engine.enqueue(item, overrides={"chinese_style": "Hong Kong"})
    assert not engine.store.rows("SELECT * FROM item_preferences")


@pytest.mark.parametrize("provider", ["opensubtitles", "subdl", "subsource"])
def test_embedded_failure_can_fall_back_to_downloads(tmp_path, monkeypatch, provider):
    from familysubs.subtitles import Cue

    video = tmp_path / "Film.mkv"
    video.write_bytes(b"test")
    store = Store(tmp_path / "state")
    store.set(
        "settings",
        Settings(
            roots=[str(tmp_path)],
            stable_seconds=0,
            **{provider + "_enabled": True, provider + "_key": "test"},
        ).model_dump(),
    )
    engine = Engine(store)

    def unavailable(*args, **kwargs):
        raise SubtitleError("Reading the subtitles inside this video took too long.")

    def downloaded(video, language, settings, **kwargs):
        return [Cue(1000, 3000, "Hello" if language == "en" else "你好")]

    monkeypatch.setattr("familysubs.engine.embedded", unavailable)
    monkeypatch.setattr("familysubs.engine.download_subtitle", downloaded)
    result = run_one(engine)
    assert result["state"] == "done"
    assert "took too long" in result["notes"]
    assert result["output"]
    assert "not against the video's audio" in result["notes"]


def test_unreadable_result_is_blocked_without_creating_output(library):
    from familysubs.subtitles import Cue, compose

    engine, video = library
    for suffix, text in (("en", "Hello"), ("zh-TW", "你好")):
        source = video.with_name(f"Family film.{suffix}.srt")
        source.write_text(
            compose([Cue(i * 1000, i * 1000 + 80, text) for i in range(20)]), encoding="utf-8"
        )
    before = {p: p.read_bytes() for p in video.parent.iterdir()}
    job = run_one(engine)
    assert job["state"] == "blocked"
    assert "timing or readability checks" in job["message"]
    assert not job["output"]
    assert not list(video.parent.glob("*.mul.srt"))
    assert all(path.read_bytes() == content for path, content in before.items())


def test_invalid_sidecar_falls_back_to_embedded_track(library, monkeypatch):
    from familysubs.subtitles import Cue

    engine, video = library
    video.with_suffix(".zh-TW.srt").write_text("damaged subtitle")
    monkeypatch.setattr(
        "familysubs.engine.embedded", lambda *args, **kwargs: [Cue(1000, 3000, "我們一起看吧。")]
    )
    result = run_one(engine)
    assert result["state"] == "done"
    assert "included in video" in result["message"]
    assert "subtitle file could not be read" in result["notes"]
    assert (
        "我們一起看吧。\nLet's watch together." in open(result["output"], encoding="utf-8").read()
    )


def test_download_failure_still_allows_translation(library, monkeypatch):
    from familysubs.subtitles import Cue

    engine, video = library
    video.with_suffix(".zh-TW.srt").unlink()
    config = engine.store.settings()
    config.opensubtitles_enabled = True
    config.opensubtitles_key = "synthetic-key"
    config.translation_enabled = True
    config.translation_model = "synthetic-model"
    engine.store.set("settings", config.model_dump())

    def unavailable(*args, **kwargs):
        raise SubtitleError("OpenSubtitles has reached your daily download limit.")

    monkeypatch.setattr("familysubs.engine.embedded", lambda *args, **kwargs: None)
    monkeypatch.setattr("familysubs.engine.download_subtitle", unavailable)
    monkeypatch.setattr(
        "familysubs.engine.translate", lambda *args: [Cue(1000, 3000, "我們一起看吧。")]
    )
    result = run_one(engine)
    assert result["state"] == "done"
    assert "daily download limit" in result["notes"]
    assert "machine translation" in result["notes"]
    assert result["output"]


def test_deleted_output_becomes_retryable_without_automatic_rebilling(library):
    from pathlib import Path

    engine, _ = library
    result = run_one(engine)
    Path(result["output"]).unlink()
    config = engine.store.settings()
    config.auto_process = True
    engine.store.set("settings", config.model_dump())
    engine.scan()
    jobs = engine.store.rows("SELECT * FROM jobs")
    assert len(jobs) == 1
    assert jobs[0]["state"] == "failed"
    assert jobs[0]["output"] is None
    assert engine.enqueue(result["item_id"])


def test_real_embedded_tracks_round_trip_without_sidecars(tmp_path):
    import subprocess

    from familysubs.subtitles import media_tool, tool_available

    if not tool_available("ffmpeg") or not tool_available("ffprobe"):
        pytest.skip("Working FFmpeg and FFprobe are required for the real embedded-track check")
    media = tmp_path / "media"
    media.mkdir()
    sources = []
    for language, text in (("en", "Let's watch together."), ("zh", "我們一起看吧。")):
        source = tmp_path / f"input.{language}.srt"
        source.write_text(f"1\n00:00:01,000 --> 00:00:03,000\n{text}\n", encoding="utf-8")
        sources.append(source)
    video = media / "Embedded.mkv"
    subprocess.run(
        [
            media_tool("ffmpeg"),
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=32x32:d=4",
            "-i",
            str(sources[0]),
            "-i",
            str(sources[1]),
            "-map",
            "0",
            "-map",
            "1",
            "-map",
            "2",
            "-c:v",
            "ffv1",
            "-c:s",
            "srt",
            "-metadata:s:s:0",
            "language=eng",
            "-metadata:s:s:1",
            "language=chi",
            "-metadata:s:s:1",
            "title=Traditional Chinese (Taiwan)",
            str(video),
        ],
        check=True,
        capture_output=True,
        timeout=15,
    )
    original = video.read_bytes()
    store = Store(tmp_path / "state")
    store.set("settings", Settings(roots=[str(media)], stable_seconds=0).model_dump())
    result = run_one(Engine(store))
    assert result["state"] == "done", result
    assert result["message"].count("included in video") == 2
    assert video.read_bytes() == original


def test_incompatible_local_subtitle_uses_alternative_without_download(library, monkeypatch):
    from familysubs.subtitles import Cue, compose

    engine, video = library
    video.with_suffix(".zh-TW.srt").write_text(compose([Cue(1000, 1080, "壞")]), encoding="utf-8")
    alternative = video.with_suffix(".zh-HK.srt")
    alternative.write_text(compose([Cue(1000, 3000, "我們一起看吧。")]), encoding="utf-8")
    before = {p: p.read_bytes() for p in video.parent.iterdir()}
    monkeypatch.setattr(
        "familysubs.engine.download_subtitle", lambda *a, **kw: pytest.fail("Unnecessary download")
    )
    monkeypatch.setattr(
        "familysubs.engine.translate", lambda *a, **kw: pytest.fail("Unexpected translation")
    )
    result = run_one(engine)
    assert result["state"] == "done", result
    assert "我們一起看吧。" in open(result["output"], encoding="utf8").read()
    assert all(p.read_bytes() == data for p, data in before.items())


def test_recovery_can_replace_both_languages_and_never_enables_translation(library, monkeypatch):
    from familysubs.subtitles import Cue, compose

    engine, video = library
    for suffix, text in [("en", "short"), ("zh-TW", "短")]:
        video.with_suffix("." + suffix + ".srt").write_text(
            compose([Cue(i * 1000, i * 1000 + 80, text) for i in range(20)]), encoding="utf-8"
        )
    config = engine.store.settings()
    config.subdl_enabled = True
    config.subdl_key = "synthetic"
    config.translation_enabled = True
    config.translation_model = "synthetic"
    engine.store.set("settings", config.model_dump())
    calls = []
    monkeypatch.setattr("familysubs.engine.embedded", lambda *a, **kw: None)
    monkeypatch.setattr(
        "familysubs.engine.translate", lambda *a, **kw: pytest.fail("Unexpected paid translation")
    )

    def downloaded(video, lang, settings, *, accept, **kwargs):
        calls.append(lang)
        candidate = [Cue(1000, 3000, "我們一起看吧。" if lang == "zh-Hant" else "Let us watch.")]
        return candidate if accept(candidate) else None

    monkeypatch.setattr("familysubs.engine.download_subtitle", downloaded)
    result = run_one(engine)
    assert result["state"] == "done", result
    assert calls == ["zh-Hant", "en"]
    assert "我們一起看吧。\nLet us watch." in open(result["output"], encoding="utf8").read()
    assert "Traditional Chinese: downloaded" in result["message"]
    assert "English: downloaded" in result["message"]


def test_failed_recovery_keeps_output_absent_and_quota_failure_visible(library, monkeypatch):
    from familysubs.subtitles import Cue, compose

    engine, video = library
    video.with_suffix(".zh-TW.srt").write_text(compose([Cue(1000, 1080, "短")]), encoding="utf-8")
    config = engine.store.settings()
    config.opensubtitles_enabled = True
    config.opensubtitles_key = "synthetic"
    engine.store.set("settings", config.model_dump())
    monkeypatch.setattr("familysubs.engine.embedded", lambda *a, **kw: None)

    def unavailable(*a, **kw):
        raise SubtitleError("daily download limit")

    monkeypatch.setattr("familysubs.engine.download_subtitle", unavailable)
    result = run_one(engine)
    assert result["state"] == "blocked"
    assert "tried the available subtitle alternatives" in result["message"]
    assert "daily download limit" in result["message"]
    assert not list(video.parent.glob("*.mul.srt"))


def test_review_quality_triggers_recovery_before_saving(library, monkeypatch):
    from familysubs.subtitles import Cue, compose

    engine, video = library
    video.with_suffix(".zh-TW.srt").write_text(compose([Cue(1000, 2500, "初始")]), encoding="utf-8")
    video.with_suffix(".zh-HK.srt").write_text(compose([Cue(1000, 3000, "更好")]), encoding="utf-8")
    monkeypatch.setattr("familysubs.engine.embedded", lambda *a, **kw: None)
    job = run_one(engine)
    assert job["state"] == "done", job
    assert job["warnings"] == "[]"
    assert "更好" in open(job["output"], encoding="utf8").read()
    assert "alternative subtitle pairs" in job["notes"]


def test_review_keeps_best_valid_pair_after_alternatives_exhausted(library, monkeypatch):
    from familysubs.subtitles import Cue, compose

    engine, video = library
    video.with_suffix(".zh-TW.srt").write_text(compose([Cue(1000, 2500, "較好")]), encoding="utf-8")
    config = engine.store.settings()
    config.subdl_enabled = True
    config.subdl_key = "synthetic"
    engine.store.set("settings", config.model_dump())
    monkeypatch.setattr("familysubs.engine.embedded", lambda *a, **kw: None)
    calls = []

    def downloaded(video, lang, settings, *, accept, **kw):
        calls.append(lang)
        if lang == "zh-Hant":
            assert not accept([Cue(1000, 2400, "較差")])
        return None

    monkeypatch.setattr("familysubs.engine.download_subtitle", downloaded)
    job = run_one(engine)
    assert calls == ["zh-Hant", "en"]
    assert job["state"] == "review"
    assert "different timings" in job["warnings"] and "alternatives were checked" in job["warnings"]
    assert "較好" in open(job["output"], encoding="utf8").read()
    assert "Chinese: subtitle file" in job["message"]


def test_notes_migration_preserves_existing_review_evidence(tmp_path):
    store = Store(tmp_path)
    with store.connect() as db:
        db.execute(
            "INSERT INTO jobs(item_id,signature,state,warnings,created,updated) VALUES ('x','x','review','[\"Real timing issue\"]',1,1)"
        )
        db.execute("ALTER TABLE jobs DROP COLUMN notes")
    reopened = Store(tmp_path)
    job = reopened.rows("SELECT state,warnings,notes FROM jobs")[0]
    assert job == dict(state="review", warnings='["Real timing issue"]', notes="[]")


def test_invalid_preferred_sidecar_uses_next_local_file_before_provider(library, monkeypatch):
    engine, video = library
    video.with_suffix(".zh-TW.srt").write_text("damaged")
    video.with_suffix(".zh-HK.srt").write_text(
        "1\n00:00:01,000 --> 00:00:03,000\n你好\n", encoding="utf-8"
    )
    monkeypatch.setattr(
        "familysubs.engine.embedded",
        lambda *a, **kw: pytest.fail("Should use available local source"),
    )
    job = run_one(engine)
    assert job["state"] == "done"
    assert job["warnings"] == "[]"
    assert "subtitle file could not be read" in job["notes"]


def test_unreadable_sidecar_falls_back_to_embedded_without_stopping_job(library, monkeypatch):
    from pathlib import Path

    from familysubs.subtitles import Cue

    engine, video = library
    original_read = Path.open

    def unreadable(path, *args, **kwargs):
        if path.name == "Family film.zh-TW.srt":
            raise PermissionError("private filesystem detail")
        return original_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", unreadable)
    monkeypatch.setattr(
        "familysubs.engine.embedded", lambda *a, **kw: [Cue(1000, 3000, "我們一起看吧。")]
    )
    job = run_one(engine)
    assert job["state"] == "done", job
    assert "included in video" in job["message"]
    assert "private filesystem detail" not in job["notes"]
    assert "could not be opened" in job["notes"]


def test_local_recently_added_uses_file_dates_not_alphabetical_order(tmp_path):
    import os

    from familysubs.catalog import overview

    media = tmp_path / "media"
    media.mkdir()
    for name, timestamp in (("A old film", 1000), ("Z new film", 2000)):
        path = media / f"{name}.mkv"
        path.write_bytes(b"synthetic")
        os.utime(path, (timestamp, timestamp))
    store = Store(tmp_path / "state")
    store.set("settings", Settings(roots=[str(media)], stable_seconds=0).model_dump())
    Engine(store).scan()
    assert [row["title"] for row in overview(store)["recent"]] == ["Z new film", "A old film"]


def test_cancelled_video_remains_in_not_created_filter_without_automatic_retry(library):
    from familysubs.catalog import browse

    engine, _ = library
    engine.scan()
    item_id = engine.store.rows("SELECT id FROM items")[0]["id"]
    engine.enqueue(item_id)
    with engine.store.connect() as db:
        db.execute("UPDATE jobs SET state='cancelled'")
    assert browse(engine.store, status="unprocessed")["total"] == 1
    assert not engine.enqueue(item_id, automatic=True)


def test_webvtt_and_utf16_srt_pair_do_not_requeue_when_providers_change(library):
    from pathlib import Path

    engine, video = library
    video.with_suffix(".zh-TW.srt").unlink()
    video.with_suffix(".zh-Hant-TW.vtt").write_text(
        "WEBVTT\n\n00:01.000 --> 00:03.000\n你好。\n", encoding="utf8"
    )
    video.with_suffix(".en.srt").write_text(
        "1\n00:00:01,000 --> 00:00:03,000\nHello.\n", encoding="utf-16"
    )
    job = run_one(engine)
    assert job["state"] == "done", job
    output = Path(job["output"])
    assert "你好。\nHello." in output.read_text(encoding="utf8")
    config = engine.store.settings()
    config.auto_process = True
    config.subdl_key = "example"
    config.subdl_enabled = True
    engine.store.set("settings", config.model_dump())
    engine.scan()
    assert len(engine.store.rows("SELECT * FROM jobs")) == 1
    assert not engine.enqueue(job["item_id"], overrides={})


def test_scan_indexes_a_shared_folder_once(library, monkeypatch):
    from familysubs import subtitles

    engine, video = library
    for index in range(12):
        video.with_name(f"Episode {index}.mkv").touch()
    calls = []
    original = subtitles.sidecar_index

    def index_folder(folder):
        calls.append(folder)
        return original(folder)

    monkeypatch.setattr(subtitles, "sidecar_index", index_folder)
    engine.scan()
    assert calls == [video.parent]
    assert len(engine.store.rows("SELECT * FROM items")) == 13


def test_replaced_video_marks_existing_output_for_review_without_overwriting_it(library):
    from pathlib import Path

    engine, video = library
    job = run_one(engine)
    original = Path(job["output"]).read_bytes()
    video.write_bytes(b"a different version")
    config = engine.store.settings()
    config.auto_process = True
    engine.store.set("settings", config.model_dump())
    engine.scan()
    assert engine.store.rows("SELECT state FROM jobs") == [{"state": "review"}]
    assert Path(job["output"]).read_bytes() == original


def test_assigned_file_is_used_first_and_replacement_cannot_silently_reuse_the_label(
    library, monkeypatch
):
    from pathlib import Path

    from familysubs.subtitles import unlabelled_files

    engine, video = library
    file = video.with_suffix(".srt")
    original = b"1\n00:00:01,000 --> 00:00:03,000\nMy own captions.\n"
    file.write_bytes(original)
    engine.scan()
    item = engine.store.rows("select id from items")[0]["id"]
    key = next(iter(unlabelled_files(video)))
    assert engine.enqueue(item, overrides={"file_languages": {key: "en"}})

    def run_job():
        job = engine.store.rows(
            "SELECT j.*,i.path FROM jobs j JOIN items i ON i.id=j.item_id ORDER BY j.id DESC"
        )[0]
        engine.process(job)
        return engine.store.rows("SELECT * FROM jobs ORDER BY id DESC")[0]

    result = run_job()
    assert result["state"] == "done"
    output = Path(result["output"])
    assert "My own captions." in output.read_text(encoding="utf-8")
    assert file.read_bytes() == original
    output.unlink()
    file.write_bytes(original.replace(b"My own", b"Other"))
    engine.scan()
    assert engine.enqueue(item)
    monkeypatch.setattr(
        "familysubs.engine.embedded", lambda *a, **kw: pytest.fail("Label is stale")
    )
    result = run_job()
    assert result["state"] == "blocked" and "replaced" in result["message"]
    assert not output.exists()


def test_invalid_saved_options_do_not_leave_a_running_job(library):
    engine, _ = library
    engine.scan()
    item = engine.store.rows("select id from items")[0]["id"]
    engine.enqueue(item)
    job = engine.store.rows("select j.*,i.path from jobs j join items i on i.id=j.item_id")[0]
    engine.update(job["id"], state="running")
    job["options"] = '{"top_language":"invalid"}'
    engine.process(job)
    assert engine.store.rows("select state from jobs")[0]["state"] == "blocked"


@pytest.mark.parametrize("order", [("es", "fr"), ("fr", "es")])
def test_each_language_uses_its_own_provider_and_failures(library, monkeypatch, order):
    from familysubs.subtitles import Cue

    engine, video = library
    cfg = engine.store.settings()
    cfg.top_language, cfg.bottom_language = order
    cfg.subdl_enabled = cfg.subsource_enabled = True
    cfg.subdl_key = cfg.subsource_key = "test"
    engine.store.set("settings", cfg.model_dump())
    monkeypatch.setattr("familysubs.engine.embedded", lambda *args, **kw: None)

    def first(video, lang, settings, **kw):
        if lang == "es":
            kw["warnings"].append("Spanish source matched successfully.")
            return [Cue(1000, 3000, "Hola")]
        raise SubtitleError("download refused")

    def second(video, lang, settings, **kw):
        assert lang == "fr"
        return [Cue(1000, 3000, "Bonjour")]

    monkeypatch.setattr("familysubs.subtitle_sources.download_subdl", first)
    monkeypatch.setattr("familysubs.subtitle_sources.download_subsource", lambda *args, **kw: None)
    result = run_one(engine)
    assert result["state"] == "blocked" and "Found Spanish" in result["message"]
    assert (
        "Spanish source matched" not in result["message"]
        and "download refused" in result["message"]
    )
    monkeypatch.setattr("familysubs.subtitle_sources.download_subsource", second)
    result = run_one(engine)
    assert result["state"] == "done"
    lines = {"es": "Hola", "fr": "Bonjour"}
    assert "\n".join(lines[x] for x in order) in open(result["output"], encoding="utf8").read()


@pytest.mark.parametrize("gaps,download", [({10, 20, 30}, False), (set(range(10, 18)), True)])
def test_embedded_tracks_keep_review_but_only_retry_downloads_for_substantial_gaps(
    library, monkeypatch, gaps, download
):
    from familysubs.subtitles import Cue

    engine, video = library
    settings = engine.store.settings()
    settings.subdl_enabled = True
    settings.subdl_key = "synthetic"
    engine.store.set("settings", settings.model_dump())
    monkeypatch.setattr("familysubs.engine.find_sidecars", lambda *args: [])

    def tracks(video, lang, *args, accept=None, stop=None):
        cues = [
            Cue(i * 4000, i * 4000 + 2000, "Hello" if lang == "en" else "你好")
            for i in range(100)
            if lang == "en" or i not in gaps
        ]
        return cues if accept is None or accept(cues) else None

    monkeypatch.setattr("familysubs.engine.embedded", tracks)
    calls = []
    monkeypatch.setattr(
        "familysubs.engine.download_subtitle", lambda video, lang, *args, **kw: calls.append(lang)
    )
    job = run_one(engine)
    assert job["state"] == "review" and "only one language" in job["warnings"]
    assert bool(calls) is download
    assert ("without requesting" in job["notes"]) is not download
