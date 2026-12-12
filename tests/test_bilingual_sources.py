import pytest

from familysubs.subtitles import (
    Cue,
    merge,
    normalize_chinese,
    parse_text,
    remove_repeated_translation,
)


def track(text, start="01,000", end="03,000"):
    return parse_text(f"1\n00:00:{start} --> 00:00:{end}\n{text}\n")


@pytest.mark.parametrize("reverse", [False, True])
def test_bilingual_chinese_source_does_not_repeat_english(reverse):
    chinese = normalize_chinese(track("<i>一张脸……</i>\n<i>A face...</i>"), "zh-Hant", "Hong Kong")
    english = track("A face...")
    output, _ = merge(english, chinese) if reverse else merge(chinese, english)
    assert output[0].text == ("A face...\n一張臉……" if reverse else "一張臉……\nA face...")
    assert chinese[0].text == "一張臉…… A face..."
    assert english[0].text == "A face..."


@pytest.mark.parametrize("english", ["And tell Sinon", "and tell sinon."])
def test_case_and_final_punctuation_do_not_repeat_translation(english):
    output, _ = merge(track("還有，告訴西農，\nAnd tell Sinon"), track(english))
    assert output[0].text == "還有，告訴西農，\n" + english


def test_wrapped_english_translation_is_removed_as_one_unit():
    output, _ = merge(
        track("一個攻破城牆的計謀。\na trick to break\nthe walls."),
        track("a trick to break the walls."),
    )
    assert output[0].text == "一個攻破城牆的計謀。\na trick to break the walls."


@pytest.mark.parametrize("text", ["去 NASA！\nCome home.", "你好 Hello", "你好\nA different line."])
def test_names_inline_words_and_unmatched_english_are_preserved(text):
    source = track(text)
    assert remove_repeated_translation(source, track("Hello"))[0].text == source[0].text


def test_matching_words_from_another_scene_do_not_remove_text():
    source = track("你好\nHello")
    reference = track("Hello", "10,000", "12,000")
    assert remove_repeated_translation(source, reference)[0].text == source[0].text


def test_line_wrapped_monolingual_dialogue_is_not_removed():
    source = track("Please stand by\nfor the test.")
    assert remove_repeated_translation(source, track("for the test."))[0].text == source[0].text


def test_timing_adjustment_keeps_source_line_evidence():
    top = [
        Cue(750 + i * 4000, 2750 + i * 4000, "你好 Hello", ("你好", "Hello")) for i in range(120)
    ]
    bottom = [Cue(1000 + i * 4000, 3000 + i * 4000, "Hello") for i in range(120)]
    output, _ = merge(top, bottom)
    assert all(c.text == "你好\nHello" for c in output)
    assert output[0].start == 1000


def test_stray_timing_header_does_not_become_visible_dialogue():
    source = track(
        "他們要你背負這份恥辱。\nDemanding you share their dishonor.\n00:00:01,000 --> 00:00:25,000\n字幕：一哥"
    )
    output, _ = merge(source, track("Demanding you share their dishonor."))
    assert (
        output[0].text == "他們要你背負這份恥辱。 字幕：一哥\nDemanding you share their dishonor."
    )
    assert track("The clock reads 00:00:01,000.")[0].text == "The clock reads 00:00:01,000."


@pytest.mark.parametrize(
    "source,english",
    [
        ("Ready to leave?", "[Alex] Ready to leave?"),
        ("Ready to leave?", "Ready to leave? [door closes]"),
        ("Wait! Come back.", "- Wait. - Come back!"),
        ("We’re ready.", "[Alex] We're ready!"),
        ("Open the Word Mark app.", "Open the WordMark app."),
    ],
)
def test_full_sentence_dedup_keeps_reference_annotations(source, english):
    chinese = track("我們準備好了。\n" + source)
    output, _ = merge(chinese, track(english))
    assert output[0].text == "我們準備好了。\n" + english
    assert chinese[0].source_lines[-1] == source


def test_one_english_sentence_split_across_reference_captions():
    source = track("我們明天一起回家。\nWe will go home together tomorrow.", end="06,000")
    reference = [Cue(1000, 3000, "[Alex] We will go home"), Cue(3100, 6000, "together tomorrow.")]
    result = remove_repeated_translation(source, reference)
    assert result[0].text == "我們明天一起回家。"
    assert result[0].start == 1000 and result[0].end == 6000


@pytest.mark.parametrize(
    "english", ["We are ready.", "We are not ready yet.", "We were not ready."]
)
def test_partial_or_changed_sentence_is_not_removed(english):
    source = track("我們還沒準備好。\nWe are not ready now.")
    assert remove_repeated_translation(source, track(english)) == source


def test_inline_names_survive_next_to_removed_full_sentence():
    result = remove_repeated_translation(
        track("叫 Alex 打開 WordMark。\nAsk Alex to open Word Mark."),
        track("[Sam] Ask Alex to open WordMark."),
    )
    assert result[0].text == "叫 Alex 打開 WordMark。"


def test_matching_text_does_not_cross_a_barely_overlapping_scene():
    source = track("我們一起回家。\nWe go home.", end="03,000")
    reference = [Cue(2990, 6000, "[Alex] We go home.")]
    assert remove_repeated_translation(source, reference) == source
