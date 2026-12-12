from pathlib import Path

import pytest

from familysubs.matching import ranked_candidates, same_title, search_identity


@pytest.mark.parametrize(
    "title,year,kind,expected",
    [
        ("A Film", 2020, "Movie", True),
        ("A Film", 1990, "Movie", False),
        ("A Different Film", 2020, "Movie", False),
        ("A Film", 2020, "Episode", False),
    ],
)
def test_remakes_and_other_titles_are_rejected(title, year, kind, expected):
    assert (
        same_title(
            {"feature_details": {"title": title, "year": year, "feature_type": kind}},
            {"kind": "movie", "title": "A Film", "year": 2020},
        )
        is expected
    )


def test_unknown_year_and_incomplete_tv_metadata_do_not_trigger_a_title_search():
    assert search_identity({"kind": "movie", "title": "A Film"}) is None
    assert search_identity({"kind": "show", "title": "The Show", "season": 1}) is None


def test_matching_release_is_preferred_and_split_discs_are_excluded():
    metadata = {"kind": "movie", "title": "A Film", "year": 2020}
    feature = {"feature_type": "Movie", "title": "A Film", "year": 2020}

    def candidate(id_, release, files=1, language="en"):
        return {
            "attributes": {
                "release": release,
                "feature_details": feature,
                "language": language,
                "files": [{"file_id": id_ + n} for n in range(files)],
            }
        }

    entries = [
        candidate(1, "A.Film.2020.DVDRip-OTHER"),
        candidate(2, "A.Film.2020.BluRay-GROUP"),
        candidate(3, "A.Film.2020.BluRay-GROUP", files=2),
        candidate(4, "A.Film.2020.Extended.BluRay-GROUP"),
        candidate(5, "A.Film.2020.BluRay-GROUP", language="fr"),
    ]
    ranked = ranked_candidates(entries, Path("A.Film.2020.BluRay-GROUP.mkv"), ["en"], metadata)
    assert [a["files"][0]["file_id"] for a in ranked] == [2, 1]


def test_malformed_search_records_cannot_break_a_usable_match():
    valid = {"attributes": {"language": "en", "moviehash_match": True, "files": [{"file_id": 42}]}}
    invalid = [
        None,
        "bad",
        {"attributes": []},
        {"attributes": {"language": "en", "files": [0]}},
        {"attributes": {"language": "en", "files": {"file_id": 1}}},
    ]
    result = ranked_candidates(invalid + [valid], Path("Film.mkv"), ["en"])
    assert [item["files"][0]["file_id"] for item in result] == [42]
    assert ranked_candidates(None, Path("Film.mkv"), ["en"]) == []
    assert not same_title({"feature_details": "invalid"}, {"kind": "movie"})


@pytest.mark.parametrize("name", ["A Film (2020)", "A.Film.2020", "A_Film_2020_1080p_WEB-DL"])
def test_local_film_with_explicit_release_year_can_find_subtitles(name):
    from familysubs.matching import video_identity

    assert video_identity(Path(f"{name}.mkv")) == {"kind": "movie", "title": "A Film", "year": 2020}


@pytest.mark.parametrize(
    "name", ["A Film", "Film 2020 Part 2", "Film.2020.S01E02E03", "Film.1080p", "2020"]
)
def test_ambiguous_local_film_does_not_trigger_title_search(name):
    from familysubs.matching import video_identity

    assert video_identity(Path(f"{name}.mkv")) is None
