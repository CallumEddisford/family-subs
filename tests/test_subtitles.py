import pytest

from familysubs.subtitles import (
    Cue,
    SubtitleError,
    compose,
    find_sidecar,
    merge,
    normalize_chinese,
    parse_text,
    sidecars,
)


def test_two_languages_preserve_order_and_timing():
    cues, warnings = merge([Cue(1000, 3000, "你好")], [Cue(1000, 3000, "Hello")])
    assert compose(cues) == "1\n00:00:01,000 --> 00:00:03,000\n你好\nHello\n\n"
    assert warnings == []


def test_repeated_words_in_distinct_cues_are_preserved():
    cues, _ = merge(
        [Cue(0, 4000, "不，不！")],
        [Cue(0, 2000, "No!"), Cue(2000, 4000, "No!")],
    )
    assert cues[0].text == "不，不！\nNo! No!"


@pytest.mark.parametrize("tag", ["en-US", "en-GB", "eng-US"])
def test_regional_language_sidecars_are_recognized(tmp_path, tag):
    video = tmp_path / "Film.mkv"
    source = tmp_path / f"Film.{tag}.srt"
    source.touch()
    assert find_sidecar(video, "en") == source


def test_broken_media_tool_is_not_reported_available_and_checks_are_cached(monkeypatch):
    import subprocess

    from familysubs.subtitles import _tool_available, tool_available

    calls = []

    def broken(command, **kwargs):
        calls.append(command)
        raise subprocess.CalledProcessError(-6, command)

    monkeypatch.setattr("familysubs.subtitles.run_tool", broken)
    _tool_available.cache_clear()
    try:
        assert not tool_available("synthetic-broken-ffmpeg")
        assert not tool_available("synthetic-broken-ffmpeg")
        assert len(calls) == 1
    finally:
        _tool_available.cache_clear()


def test_one_to_many_pairing_uses_time_not_index():
    cues, warnings = merge(
        [Cue(0, 4000, "上半句和下半句")],
        [Cue(0, 2000, "First half"), Cue(2000, 4000, "Second half")],
    )
    assert cues == [Cue(0, 4000, "上半句和下半句\nFirst half Second half")]


def test_wrong_release_is_rejected():
    with pytest.raises(SubtitleError, match="timing overlap"):
        merge([Cue(0, 2000, "你好")], [Cue(3000, 5000, "Hello")])


def test_unmatched_dialogue_is_retained_and_flagged():
    cues, warnings = merge(
        [Cue(0, 9000, "你好"), Cue(10000, 11000, "再見")], [Cue(0, 9000, "Hello")]
    )
    assert cues[-1].text == "再見"
    assert any("only one language" in warning for warning in warnings)


def test_overlapping_same_language_cues_are_not_lost():
    cues, _ = merge([Cue(0, 3000, "甲"), Cue(1000, 4000, "乙")], [Cue(0, 4000, "A B")])
    assert cues == [Cue(0, 4000, "甲 乙\nA B")]


def test_malformed_and_negative_timestamps_rejected():
    for source in ("not an srt", "1\n00:00:03,000 --> 00:00:01,000\nHello\n"):
        with pytest.raises(SubtitleError):
            parse_text(source)


def test_chinese_conversion_and_plain_text():
    cues = parse_text("1\n00:00:01,000 --> 00:00:03,000\n<i>我们回家吧。</i>\n")
    assert normalize_chinese(cues, "zh-Hant", "Taiwan")[0].text == "我們回家吧。"


def test_sidecars_prefer_exact_script_and_exclude_forced_and_outputs(tmp_path):
    video = tmp_path / "Film.mkv"
    for name in (
        "Film.zh.srt",
        "Film.zh-TW.srt",
        "Film.zh-Hant.forced.srt",
        "Film.familysubs-zh-Hant-en.mul.srt",
    ):
        (tmp_path / name).touch()
    assert find_sidecar(video, "zh-Hant").name == "Film.zh-TW.srt"
    assert find_sidecar(video, "en") is None


def test_chinese_wording_prefers_matching_regional_sidecar(tmp_path):
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"test")
    hk = tmp_path / "Film.zh-HK.srt"
    tw = tmp_path / "Film.zh-TW.srt"
    hk.write_text("Hong Kong")
    tw.write_text("Taiwan")
    assert find_sidecar(video, "zh-Hant", "Hong Kong") == hk
    assert find_sidecar(video, "zh-Hant", "Taiwan") == tw
    hk.unlink()
    assert find_sidecar(video, "zh-Hant", "Hong Kong") == tw


def test_moderate_caption_duration_differences_require_review():
    cues, warnings = merge([Cue(0, 10000, "你好")], [Cue(0, 7700, "Hello")])
    assert cues == [Cue(0, 10000, "你好\nHello")]
    assert any("different timings" in warning for warning in warnings)
    with pytest.raises(SubtitleError, match="timing overlap"):
        merge([Cue(0, 10000, "你好")], [Cue(0, 5000, "Hello")])


def test_quarter_second_edges_become_one_bilingual_caption():
    top = [Cue(152760, 153861, "他剛下二樓！")]
    bottom = [Cue(153010, 154111, "He just dropped to the second level!")]
    cues, warnings = merge(top, bottom)
    assert cues == [Cue(152760, 154111, "他剛下二樓！\nHe just dropped to the second level!")]
    assert not any("only one language" in warning for warning in warnings)
    assert not any("half a second" in warning for warning in warnings)
    assert top[0].end == 153861 and bottom[0].start == 153010


def test_smoothing_preserves_real_gaps_and_repeated_utterances():
    top = [Cue(0, 2000, "你好"), Cue(2500, 4500, "你好")]
    bottom = [Cue(250, 2250, "Hello"), Cue(2750, 4750, "Hello")]
    cues, _ = merge(top, bottom)
    assert cues == [Cue(0, 2250, "你好\nHello"), Cue(2500, 4750, "你好\nHello")]


def test_caption_boundary_does_not_flash_old_translation_with_new_sentence():
    cues, _ = merge(
        [Cue(0, 2100, "甲"), Cue(2100, 4000, "乙")],
        [Cue(0, 2000, "First"), Cue(2000, 4000, "Second")],
    )
    assert cues == [Cue(0, 2050, "甲\nFirst"), Cue(2050, 4000, "乙\nSecond")]


def test_unpaired_sound_description_keeps_its_own_caption():
    details = {}
    cues, warnings = merge(
        [Cue(0, 2100, "甲"), Cue(2500, 8000, "乙")],
        [Cue(0, 2000, "First"), Cue(2000, 2400, "[music]"), Cue(2500, 8000, "Second")],
        details=details,
    )
    assert cues[1] == Cue(2050, 2400, "[music]")
    assert all(a.end <= b.start for a, b in zip(cues, cues[1:], strict=False))
    assert warnings == []
    assert any("sound-description" in note for note in details["notes"])


def test_consistent_offset_is_corrected_without_modifying_inputs():
    from familysubs.subtitles import align_track

    reference = [Cue(1000 + i * 4000, 3000 + i * 4000, str(i)) for i in range(120)]
    early = [Cue(c.start - 250, c.end - 250, c.text) for c in reference]
    shifted, offset = align_track(early, reference)
    assert offset == 250
    assert shifted == reference
    assert early[0].start == 750
    late = [Cue(c.start + 250, c.end + 250, c.text) for c in reference]
    assert align_track(late, reference) == (reference, -250)
    details = {}
    cues, warnings = merge(reference, early, reference=0, details=details)
    assert cues[0] == Cue(1000, 3000, "0\n0")
    assert warnings == []
    assert any("bottom language 0.25 seconds later" in note for note in details["notes"])


def test_drift_and_different_edits_are_not_treated_as_constant_offset():
    from familysubs.subtitles import align_track

    reference = [Cue(2000 + i * 4000, 4000 + i * 4000, str(i)) for i in range(120)]
    for offsets in ([i * 10 for i in range(120)], [250] * 80 + [1250] * 40):
        moving = [
            Cue(c.start - d, c.end - d, c.text) for c, d in zip(reference, offsets, strict=True)
        ]
        assert align_track(moving, reference) == (moving, 0)
    assert align_track(reference[:10], reference[:10])[1] == 0
    too_early = [Cue(c.start - 2500, c.end - 2500, c.text) for c in reference[1:]]
    assert align_track(too_early, reference[1:])[1] == 0


def test_long_connected_dialogue_chain_is_rejected():
    top = [Cue(i * 2000, i * 2000 + 4500, "甲") for i in range(12)]
    bottom = [Cue(i * 2000 + 500, i * 2000 + 5000, "A") for i in range(12)]
    with pytest.raises(SubtitleError, match="too many sentences"):
        merge(top, bottom)


def test_excessive_short_captions_are_blocked_before_saving():
    top = [Cue(i * 1000, i * 1000 + 80, "甲") for i in range(20)]
    bottom = [Cue(c.start, c.end, "A") for c in top]
    with pytest.raises(SubtitleError, match="flash past"):
        merge(top, bottom)


@pytest.mark.parametrize("language,expected", [("zh-Hant", "0:45"), ("zh-Hans", "0:44")])
def test_embedded_chinese_script_labels_override_generic_language_tag(
    monkeypatch, language, expected
):
    import json

    from familysubs.subtitles import embedded

    streams = [
        dict(
            index=index,
            codec_type="subtitle",
            codec_name="subrip",
            tags=dict(language="chi", title=title),
        )
        for index, title in [(44, "中文（简体）"), (45, "中文（繁體）")]
    ]
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if command[0] == "ffprobe":
            return json.dumps(dict(streams=streams)).encode()
        return "1\n00:00:01,000 --> 00:00:03,000\n你好\n".encode()

    monkeypatch.setattr("familysubs.subtitles.run_tool", run)
    assert embedded("Film.mkv", language, "ffprobe", "ffmpeg", "Hong Kong")
    assert commands[-1][commands[-1].index("-map") + 1] == expected


def test_long_held_caption_splits_without_losing_dialogue_or_flashing():
    top = [Cue(1000, 11600, "A held translation")]
    bottom = [
        Cue(2500, 3700, "First sentence"),
        Cue(3900, 7400, "Second sentence"),
        Cue(7700, 9800, "Third sentence"),
        Cue(10000, 12000, "Last sentence"),
    ]
    before = [Cue(c.start, c.end, c.text) for c in top + bottom]
    output, _ = merge(top, bottom)
    assert len(output) > 1
    assert all(c.end - c.start >= 500 for c in output)
    assert all(a.end <= b.start for a, b in zip(output, output[1:], strict=False))
    for source in top + bottom:
        # Every original interval retains its exact text, even across new boundaries.
        covered = sum(
            max(0, min(c.end, source.end) - max(c.start, source.start))
            for c in output
            if source.text in c.text.splitlines()
        )
        assert covered == source.end - source.start
    assert top + bottom == before
    assert all(len(c.text.splitlines()) <= 2 for c in output)


def test_long_group_with_unreadable_unique_fragment_is_not_forced_through():
    top = [Cue(1000, 11500, "Long translation")]
    bottom = [
        Cue(1000, 4000, "A"),
        Cue(4100, 4200, "Unique brief sentence"),
        Cue(4300, 8000, "B"),
        Cue(8100, 11500, "C"),
    ]
    with pytest.raises(SubtitleError, match="too many sentences"):
        merge(top, bottom)


def test_two_translations_across_long_group_preserve_all_text():
    top = [Cue(1075, 2475, "First translation"), Cue(2575, 11450, "Second translation")]
    bottom = [Cue(1000, 4550, "A"), Cue(4760, 9000, "B"), Cue(9300, 11675, "C")]
    output, _ = merge(top, bottom)
    assert all(c.end - c.start >= 500 for c in output)
    for source in top + bottom:
        assert (
            sum(
                max(0, min(c.end, source.end) - max(c.start, source.start))
                for c in output
                if source.text in c.text.splitlines()
            )
            == source.end - source.start
        )


def test_sound_captions_do_not_create_false_dialogue_mismatch():
    top = [Cue(i * 8000, i * 8000 + 2000, "你好") for i in range(20)]
    bottom = [Cue(c.start, c.end, "Hello") for c in top] + [
        Cue(i * 8000 + 2500, i * 8000 + 7000, "[music]") for i in range(20)
    ]
    details = {}
    cues, warnings = merge(top, bottom, details=details)
    assert warnings == []
    assert sum(c.text == "[music]" for c in cues) == 20
    assert details["dialogue_overlap"] == [1, 1]
    assert details["missing_dialogue_ratio"] == 0


def test_real_missing_dialogue_remains_a_review_issue():
    top = [Cue(i * 4000, i * 4000 + 2000, "你好") for i in range(18)]
    bottom = [Cue(i * 4000, i * 4000 + 2000, "Hello") for i in range(20)]
    details = {}
    cues, warnings = merge(top, bottom, details=details)
    assert any("only one language" in text for text in warnings)
    assert details["missing_dialogue_ratio"] == 0.1
    assert len(cues) == 20


def test_embedded_recovery_tries_next_text_track(monkeypatch):
    import json

    from familysubs.subtitles import embedded

    commands = []

    def run(command, **kw):
        if command[0] == "ffprobe":
            commands.append("probe")
            return json.dumps(
                {
                    "streams": [
                        {
                            "index": i,
                            "codec_type": "subtitle",
                            "codec_name": "subrip",
                            "tags": {"language": "eng"},
                        }
                        for i in [2, 3]
                    ]
                }
            ).encode()
        index = command[command.index("-map") + 1]
        commands.append(index)
        return f"1\n00:00:01,000 --> 00:00:03,000\n{index}\n".encode()

    monkeypatch.setattr("familysubs.subtitles.run_tool", run)
    cache = {}
    assert embedded("video", "en", "ffprobe", "ffmpeg", cache=cache)[0].text == "0:2"
    assert not embedded("video", "fr", "ffprobe", "ffmpeg", cache=cache)
    result = embedded(
        "video", "en", "ffprobe", "ffmpeg", cache=cache, accept=lambda cues: cues[0].text == "0:3"
    )
    assert commands == ["probe", "0:2", "0:3"]
    assert result[0].text == "0:3"


def test_broken_characters_remain_actionable_even_when_timing_matches():
    details = {}
    _, warnings = merge(
        [Cue(1000, 3000, "你好\ufffd")], [Cue(1000, 3000, "Hello")], details=details
    )
    assert any("unreadable replacement" in warning for warning in warnings)
    assert details["score"] >= 1


def test_lyrics_and_parenthetical_labels_are_retained_without_false_missing_speech():
    top = [Cue(i * 5000, i * 5000 + 2000, "你好") for i in range(20)]
    bottom = [Cue(c.start, c.end, "Hello") for c in top]
    bottom.extend([Cue(2200, 4500, "♪ A song lyric ♪"), Cue(7200, 9500, "(London)")])
    details = {}
    result, warnings = merge(top, bottom, details=details)
    assert warnings == []
    assert details["dialogue_overlap"] == [1, 1]
    assert any(c.text == "♪ A song lyric ♪" for c in result)
    assert any(c.text == "(London)" for c in result)


def test_speech_outside_annotation_or_music_markers_is_still_checked():
    from familysubs.subtitles import has_spoken_dialogue

    assert has_spoken_dialogue("[music] Wait for me!")
    assert has_spoken_dialogue("♪ music ♪ Wait for me!")
    assert has_spoken_dialogue("“這是對白”")
    assert not has_spoken_dialogue("（倫敦）")


@pytest.mark.parametrize(
    "caption",
    [
        "[singer] ♪ A song line ♪",
        "-[both] ♪ A duet ♪ -[piano playing]",
        "-♪ First singer ♪ -♪ Second singer ♪",
        "♪ A lyric continuing into the next cue",
    ],
)
def test_labelled_and_multi_singer_lyrics_do_not_count_as_missing_speech(caption):
    from familysubs.subtitles import has_spoken_dialogue

    assert not has_spoken_dialogue(caption)
    assert has_spoken_dialogue(
        caption + (" ♪" if caption.count("♪") == 1 else "") + " Stop singing!"
    )


def test_webvtt_ignores_styling_comments_and_cue_ids_but_keeps_dialogue():
    text = """WEBVTT - sample

STYLE
::cue { color: white; }

NOTE A comment
More details

scene-1
00:01.250 --> 00:04.500 position:20%
<v Ana><i>Hola</i> &amp; adiós.
Segunda línea.

01:02:03.400 --> 01:02:04.800
再見
"""
    assert parse_text("\ufeff" + text.replace("\n", "\r\n")) == [
        Cue(1250, 4500, "Hola & adiós. Segunda línea."),
        Cue(3723400, 3724800, "再見"),
    ]


@pytest.mark.parametrize(
    "bad",
    [
        "no timestamps",
        "00:00.000 --> 00:01.000\nHi\n00:02.000 --> 00:03.000\nBye",
        "00:90.000 --> 00:91.000\nOops",
    ],
)
def test_invalid_webvtt_does_not_silently_drop_captions(bad):
    with pytest.raises(SubtitleError):
        parse_text("WEBVTT\n\n" + bad)


def test_video_with_common_prefix_does_not_steal_another_videos_subtitles(tmp_path):
    original = tmp_path / "Film.mkv"
    extended = tmp_path / "Film.Extended.mkv"
    original.touch()
    extended.touch()
    (tmp_path / "Subs").mkdir()
    source = tmp_path / "Subs" / "Film.Extended.en.vtt"
    source.touch()
    assert find_sidecar(original, "en") is None
    assert find_sidecar(extended, "en") == source


@pytest.mark.parametrize("suffix", [".srt", ".vtt"])
def test_untagged_subtitles_count_as_inputs_only_for_the_exact_video(tmp_path, suffix):
    from familysubs.engine import fingerprint

    film = tmp_path / "Film.mkv"
    other = tmp_path / "Film.en.mkv"
    film.touch()
    other.touch()
    original = fingerprint(film)
    before = fingerprint(other)
    captions = other.with_suffix(suffix)
    captions.touch()
    assert sidecars(other) == [captions]
    assert fingerprint(other) != before
    assert fingerprint(film) == original
    assert find_sidecar(film, "en") is None
    assert find_sidecar(other, "en") is None


def test_broken_embedded_stream_falls_back_to_next_one(monkeypatch):
    import subprocess

    from familysubs.subtitles import embedded

    def tool(command, **kwargs):
        if command[0] == "probe":
            return b'{"streams":[{"index":1,"codec_type":"subtitle","codec_name":"ass","tags":{"language":"eng"}},{"index":2,"codec_type":"subtitle","codec_name":"subrip","tags":{"language":"eng"}}]}'
        if "0:1" in command:
            raise subprocess.CalledProcessError(1, command)
        return b"1\n00:00:01,000 --> 00:00:03,000\nHello\n"

    monkeypatch.setattr("familysubs.subtitles.run_tool", tool)
    assert embedded("Film.mkv", "en", "probe", "convert") == [Cue(1000, 3000, "Hello")]


def test_dialogue_preserves_comparisons_and_literal_braces_without_subtitle_markup():
    text = r"{\an8}<i>1 < 2 and 4 > 3. Keep {this}.</i>"
    assert (
        parse_text("1\n00:00:01,000 --> 00:00:03,000\n" + text + "\n")[0].text
        == "1 < 2 and 4 > 3. Keep {this}."
    )


def test_embedded_uses_complete_title_for_unlabelled_stream_and_ignores_forced(monkeypatch):
    import json

    from familysubs.subtitles import embedded

    def run(command, **kw):
        if command[0] == "probe":
            stream = {"codec_type": "subtitle", "codec_name": "subrip"}
            return json.dumps(
                {
                    "streams": [
                        None,
                        {
                            **stream,
                            "index": 1,
                            "tags": {"title": "English (forced)", "language": "eng"},
                        },
                        {**stream, "index": 2, "tags": {"language": "und", "title": "English"}},
                    ]
                }
            ).encode()
        assert command[command.index("-map") + 1] == "0:2"
        return b"1\n00:00:01,000 --> 00:00:02,000\nHi!\n"

    monkeypatch.setattr("familysubs.subtitles.run_tool", run)
    assert embedded("Film.mkv", "en", "probe", "convert") == [Cue(1000, 2000, "Hi!")]


@pytest.mark.parametrize("reverse", [False, True])
def test_already_bilingual_download_checked_against_second_language(reverse):
    from familysubs.subtitles import paired_download

    primary = []
    other = []
    for i in range(50):
        lines = (f"Bonjour {i}", f"Hola {i}")
        if reverse:
            lines = lines[::-1]
        primary.append(Cue(i * 2000, i * 2000 + 1700, " ".join(lines), lines))
        other.append(Cue(i * 2000 + 50, i * 2000 + 1750, f"Hola {i}"))
    primary.insert(1, Cue(0, 900, "Extra sign", ("Extra sign",)))
    top, bottom = paired_download(primary, other)
    result, _ = merge(top, bottom)
    assert result[0].text == "Bonjour 0 Extra sign\nHola 0"
    assert result[-1].text == "Bonjour 49\nHola 49"
    unrelated = [Cue(c.start, c.end, "Good morning") for c in other]
    assert paired_download(primary, unrelated) is None
    assert (
        paired_download(primary, [Cue(c.start + 3000, c.end + 3000, c.text) for c in other]) is None
    )


def varied_dialogue():
    from random import Random

    rng = Random(42)
    start = 16000
    cues = []
    for i in range(420):
        start += rng.randrange(2200, 6200)
        cues.append(Cue(start, start + 1600, f"Bonjour {i}"))
    return cues


@pytest.mark.parametrize("delay", [-8600, 8600])
@pytest.mark.parametrize("reference", [0, 1])
def test_multi_second_delay_preserves_fixed_track_and_language_order(delay, reference):
    fixed = varied_dialogue()
    moving = [Cue(c.start + delay, c.end + delay, f"Hello {i}") for i, c in enumerate(fixed)]
    pair = (moving, fixed) if reference else (fixed, moving)
    details = {}
    combined, _ = merge(*pair, reference=reference, details=details)
    assert [(c.start, c.end) for c in combined] == [(c.start, c.end) for c in fixed]
    assert all(c.text.splitlines()[reference] == fixed[i].text for i, c in enumerate(combined))
    assert any("8.6 seconds" in note for note in details["notes"])
    assert moving[0].start == fixed[0].start + delay
    with pytest.raises(SubtitleError, match="do not line up"):
        merge(*pair, reference=reference, shift_ms=0)


def test_correct_smooth_drift_without_changing_reference():
    fixed = varied_dialogue()
    moving = [
        Cue(round(c.start * 1.001) + 700, round(c.end * 1.001) + 700, f"Hello {i}")
        for i, c in enumerate(fixed)
    ]
    details = {}
    combined, _ = merge(moving, fixed, details=details)
    assert any("gradual timing drift" in note for note in details["notes"])
    assert len(combined) == len(fixed)
    assert all(
        abs(a.start - b.start) < 35 and abs(a.end - b.end) < 35
        for a, b in zip(combined, fixed, strict=True)
    )


def test_ambiguous_delay_edit_jump_and_negative_start_are_left_alone():
    from familysubs.subtitles import align_sections

    fixed = varied_dialogue()
    repeated = [Cue(i * 4000, i * 4000 + 1400, "Hi") for i in range(420)]
    for reference, moving in [
        (repeated, [Cue(c.start + 9100, c.end + 9100, "Hello") for c in repeated]),
        (
            fixed,
            [
                Cue(c.start + d, c.end + d, "Hello")
                for c, d in zip(fixed, [2000] * 210 + [4600] * 210, strict=True)
            ],
        ),
        (
            fixed,
            [Cue(0, 1600, "Intro"), *[Cue(c.start + 8500, c.end + 8500, "Hello") for c in fixed]],
        ),
    ]:
        assert align_sections(moving, reference) == (moving, 0, 0)


def test_held_caption_with_many_short_cues_and_unpaired_tail():
    top = [Cue(0, 45000, "A long held credit")]
    bottom = [Cue(i * 2000, i * 2000 + 2000, f"Line {i}") for i in range(12)]
    from familysubs.subtitles import dialogue_groups

    groups = dialogue_groups(top, bottom)
    assert [g.texts[1] for g in groups] == [c.text for c in bottom] + [""]
    assert all(g.texts[0] == top[0].text for g in groups)
    assert groups[-1].end == 45000 and groups[-1].start == 24000


def test_spoken_alignment_is_not_diluted_by_untranslated_sound_descriptions():
    fixed = varied_dialogue()
    moving = [Cue(c.start - 1700, c.end - 1700, "Hello") for c in fixed]
    moving.extend(
        Cue(c.start - 100, c.start + 1200, "[music]")
        for c, n in zip(fixed, fixed[1:], strict=False)
        if n.start - c.start >= 3100
    )
    details = {}
    result, warnings = merge(moving, fixed, details=details)
    assert details["dialogue_overlap"] == [1, 1]
    assert len(result) == len(moving) and not warnings


@pytest.mark.parametrize("swap", [False, True])
def test_one_language_marks_song_lyrics_but_both_tracks_match(swap):
    fixed = varied_dialogue()
    moving = [
        Cue(c.start, c.end, "♪ Canto ♪" if i % 5 < 2 else "Hola") for i, c in enumerate(fixed)
    ]
    output, warnings = merge(*((fixed, moving) if swap else (moving, fixed)))
    assert len(output) == len(fixed)
    assert any("Song lyrics" in warning for warning in warnings)
    assert "♪ Canto ♪" in output[0].text
    for label in ("[music]", "♪♪", "♪ [music] ♪"):
        no_words = [Cue(c.start, c.end, label if "♪" in c.text else c.text) for c in moving]
        with pytest.raises(SubtitleError, match="do not line up"):
            merge(no_words, fixed)


def test_large_video_allows_progress_and_never_repeats_stalled_extraction(monkeypatch):
    import subprocess

    from familysubs.subtitles import embedded

    commands = []

    def tool(command, *, timeout, idle_timeout, stop):
        commands.append(command[0])
        if command[0] == "probe":
            assert timeout == 45 and idle_timeout is None
            return b'{"streams":[{"index":1,"codec_type":"subtitle","codec_name":"subrip","tags":{"language":"eng"}}]}'
        assert timeout == 1800 and idle_timeout == 180
        assert command[command.index("-flush_packets") + 1] == "1"
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr("familysubs.subtitles.run_tool", tool)
    cache = {}
    for _ in range(2):
        with pytest.raises(SubtitleError, match="too long"):
            embedded("video", "en", "probe", "convert", cache=cache)
    assert commands == ["probe", "convert"]


@pytest.mark.parametrize("scenario", ["progress", "idle", "deadline", "shutdown"])
def test_media_tool_deadlines_and_shutdown(monkeypatch, scenario):
    import subprocess
    import threading

    from familysubs import subtitles

    now = 0
    stop = threading.Event()

    class Child:
        def __init__(self, command, stdout, **kwargs):
            self.out = stdout
            self.status = None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            assert self.status is not None

        def poll(self):
            return self.status

        def kill(self):
            self.status = -1

        def wait(self, timeout=None):
            nonlocal now
            if self.status is not None:
                return self.status
            now += 60
            if scenario == "shutdown":
                stop.set()
            if scenario != "idle":
                self.out.write(b"x")
                self.out.flush()
            if now == 300 and scenario == "progress":
                self.status = 0
                return 0
            if now > 360:
                pytest.fail("expected the process to be stopped")
            raise subprocess.TimeoutExpired("tool", timeout)

    monkeypatch.setattr(subtitles.subprocess, "Popen", Child)
    monkeypatch.setattr(subtitles.time, "monotonic", lambda: now)

    def run():
        return subtitles.run_tool(["tool"], timeout=360, idle_timeout=180, stop=stop)

    if scenario == "progress":
        assert run() == b"xxxxx"
    else:
        error = subtitles.ProcessingStopped if scenario == "shutdown" else subprocess.TimeoutExpired
        with pytest.raises(error):
            run()
        assert now == {"idle": 180, "deadline": 360, "shutdown": 60}[scenario]
