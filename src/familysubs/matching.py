"""Conservative title identity checks and release preferences for subtitle searches."""

import re
import unicodedata


def episode_numbers(value):
    """Accept one explicit episode, never a range or a multi-episode release."""
    matches = list(
        re.finditer(
            r"(?i)(?<![a-z0-9])(?:s(\d{1,3})e(\d{1,3})|(\d{1,3})x(\d{1,3}))(?!\d)", str(value)
        )
    )
    if len(matches) != 1:
        return None
    match = matches[0]
    if re.match(r"(?i)(?:[ ._-]*e\d|[ ._-]*x\d|[ ._]*-\s*\d)", str(value)[match.end() :]):
        return None
    season, episode = (match[1], match[2]) if match[1] is not None else (match[3], match[4])
    return int(season), int(episode)


def has_episode_marker(value):
    return bool(re.search(r"(?i)(?<![a-z0-9])(?:s\d+e\d+|\d+x\d+)", str(value)))


def video_identity(video, metadata=None):
    """Prefer catalog identity; only infer unambiguous, explicitly numbered filenames."""
    if metadata is not None:
        return metadata
    name = video.stem
    numbers = episode_numbers(name)
    if numbers:
        title = re.split(r"(?i)(?<![a-z0-9])(?:s\d{1,3}e\d{1,3}|\d{1,3}x\d{1,3})", name)[0]
        title = re.sub(r"[._]+", " ", title).strip(" -")
        year_match = re.search(r"\(?((?:19|20)\d{2})\)?$", title)
        year = int(year_match[1]) if year_match else None
        if year_match:
            title = title[: year_match.start()].strip()
        if title:
            return {
                "kind": "show",
                "title": title,
                "year": year,
                "season": numbers[0],
                "episode": numbers[1],
            }
    if not has_episode_marker(name):
        # Only infer a movie from an explicit release year, never a bare title.
        movie = re.fullmatch(
            r"(.+?)[ ._-]+(?:\(((?:19|20)\d{2})\)|((?:19|20)\d{2}))"
            r"(?:[ ._-]+(?:480p|720p|1080p|2160p|4k|blu-?ray|web-?dl|webrip|extended|theatrical|unrated|directors)(?:[ ._-].*)?)?",
            name,
            re.IGNORECASE,
        )
        if movie:
            title = re.sub(r"[._]+", " ", movie[1]).strip(" -")
            if normalized_title(title):
                return {"kind": "movie", "title": title, "year": int(movie[2] or movie[3])}
    return None


def normalized_title(value):
    return "".join(c for c in unicodedata.normalize("NFKC", str(value)).casefold() if c.isalnum())


def same_title(attributes, metadata):
    feature = attributes.get("feature_details") or {}
    if not isinstance(feature, dict):
        return False
    if metadata.get("kind") == "movie":
        return (
            str(feature.get("feature_type", "")).casefold() == "movie"
            and bool(metadata.get("year"))
            and str(feature.get("year")) == str(metadata["year"])
            and normalized_title(feature.get("title", "")) == normalized_title(metadata["title"])
        )
    if metadata.get("kind") == "show" and search_identity(metadata):
        return (
            str(feature.get("feature_type", "")).casefold() == "episode"
            and normalized_title(feature.get("parent_title", ""))
            == normalized_title(metadata["title"])
            and str(feature.get("season_number")) == str(metadata["season"])
            and str(feature.get("episode_number")) == str(metadata["episode"])
        )
    return False


def search_identity(metadata):
    if not metadata or not metadata.get("title"):
        return None
    if metadata.get("kind") == "movie" and metadata.get("year"):
        return {"query": metadata["title"], "year": metadata["year"], "type": "movie"}
    if (
        metadata.get("kind") == "show"
        and type(metadata.get("season")) is int
        and metadata["season"] >= 0
        and type(metadata.get("episode")) is int
        and metadata["episode"] > 0
    ):
        return {
            "query": metadata["title"],
            "type": "episode",
            "season_number": metadata["season"],
            "episode_number": metadata["episode"],
        }
    return None


def release_tokens(value):
    return set(re.findall(r"[a-z0-9]+", str(value).casefold()))


def ranked_candidates(entries, video, languages, metadata=None):
    release = release_tokens(video.stem)
    candidates = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        attributes = entry.get("attributes") or {}
        if not isinstance(attributes, dict):
            continue
        files = attributes.get("files") or []
        language = str(attributes.get("language", "")).casefold()
        exact = attributes.get("moviehash_match") is True
        if (
            language not in languages
            or attributes.get("foreign_parts_only")
            or attributes.get("machine_translated")
            or not isinstance(files, list)
            or len(files) != 1
            or not isinstance(files[0], dict)
            or files[0].get("cd_number", 1) not in (0, 1)
            or type(files[0].get("file_id")) is not int
            or (not exact and (not metadata or not same_title(attributes, metadata)))
        ):
            continue
        tokens = release_tokens(attributes.get("release", ""))
        # Different cuts can have the same title/year. Never silently choose an explicitly different cut.
        cuts = {"extended", "unrated", "directors", "theatrical"}
        if not exact and (tokens & cuts) != (release & cuts):
            continue
        group = video.stem.rsplit("-", 1)[-1].casefold() if "-" in video.stem else ""
        group_match = bool(group and group in tokens)
        score = (
            not exact,
            languages.index(language),
            not group_match,
            -len(tokens & release),
            bool(attributes.get("hearing_impaired")),
            not bool(attributes.get("from_trusted")),
            files[0]["file_id"],
        )
        candidates.append((score, attributes))
    return [attributes for _, attributes in sorted(candidates, key=lambda item: item[0])]
