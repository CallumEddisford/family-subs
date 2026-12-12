from __future__ import annotations

import hashlib
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import timedelta
from functools import lru_cache
from statistics import median

import srt
from opencc import OpenCC

from .languages import ALIASES, local_match_score, local_tag

MAX_SUBTITLE_BYTES = 8 * 1024 * 1024
VIDEO_EXTENSIONS = {
    ".mkv",
    ".mp4",
    ".m4v",
    ".avi",
    ".mov",
    ".ts",
    ".webm",
    ".m2ts",
    ".mpg",
    ".mpeg",
}
TEXT_EXTENSIONS = {".srt", ".vtt"}


class SubtitleError(Exception):
    pass


class SubtitleContentError(SubtitleError):
    """An individual source is unreadable; another candidate may still be usable."""


class ProcessingStopped(SubtitleError):
    """Stop recovery immediately instead of treating shutdown as a bad candidate."""


@dataclass
class Cue:
    start: int
    end: int
    text: str
    source_lines: tuple[str, ...] = field(default=(), compare=False, repr=False)


def clean_text(text):
    # Keep literal comparisons and brace-delimited dialogue. Strip subtitle
    # tags, inline WebVTT timestamps and ASS styling without crossing openers.
    text = re.sub(r"<(?:/?[A-Za-z][^<>]*|\d[\d:.]*)>|\{\\[^{}]*\}", "", text)
    return " ".join(html.unescape(text).split())


def source_lines(text):
    # A damaged SRT can leave an extra bare timing header inside a caption.
    timing = r"\d{2,}:\d{2}:\d{2}[,.]\d{3}\s+-->\s+\d{2,}:\d{2}:\d{2}[,.]\d{3}"
    return tuple(
        line
        for raw in text.splitlines()
        if (line := clean_text(raw)) and not re.fullmatch(timing, line)
    )


def webvtt_captions(text):
    """Read standalone WebVTT dialogue. Discard positioning, styling and comments."""
    timestamp = r"(?:\d{2,}:)?[0-5]\d:[0-5]\d\.\d{3}"
    timing = re.compile(rf"({timestamp})[ \t]+-->[ \t]+({timestamp})(?:[ \t]+.*)?")

    def instant(stamp):
        if stamp.count(":") == 1:
            stamp = "00:" + stamp
        return srt.srt_timestamp_to_timedelta(stamp.replace(".", ","))

    blocks = iter(re.split(r"\n(?:[ \t]*\n)+", text.replace("\r\n", "\n").replace("\r", "\n")))
    header = next(blocks)
    if "-->" in header or not re.match(r"^WEBVTT(?:[ \t\n]|$)", header):
        raise ValueError("Invalid WebVTT header")
    for block in blocks:
        if not block.strip() or re.match(r"^(?:NOTE|STYLE|REGION)(?:\s|$)", block):
            continue
        lines = block.split("\n")
        index = 0 if "-->" in lines[0] else 1  # Optional cue identifier
        match = timing.fullmatch(lines[index].strip()) if index < len(lines) else None
        if (
            not match
            or index + 1 >= len(lines)
            or any("-->" in line for line in lines[index + 1 :])
        ):
            raise ValueError("Invalid WebVTT cue")
        yield srt.Subtitle(
            None, instant(match[1]), instant(match[2]), "\n".join(lines[index + 1 :])
        )


def parse_text(text: str):
    if len(text.encode("utf-8")) > MAX_SUBTITLE_BYTES:
        raise SubtitleContentError("Subtitle exceeds the 8 MB limit")
    if "\x00" in text:
        raise SubtitleContentError("Choose a text subtitle saved as UTF-8.")
    text = text.lstrip("\ufeff")
    cues = []
    try:
        parsed = webvtt_captions(text) if text.startswith("WEBVTT") else srt.parse(text)
        for index, caption in enumerate(parsed):
            if index >= 20000:
                raise SubtitleContentError("This subtitle file has more than 20,000 captions.")
            lines = source_lines(caption.content)
            if lines:
                cues.append(
                    Cue(
                        round(caption.start.total_seconds() * 1000),
                        round(caption.end.total_seconds() * 1000),
                        " ".join(lines),
                        lines,
                    )
                )
    except SubtitleContentError:
        raise
    except Exception as exc:
        raise SubtitleContentError(
            "This subtitle file could not be read. Try another SRT or WebVTT file."
        ) from exc
    if not cues:
        raise SubtitleContentError("This subtitle file has no captions.")
    if any(c.start < 0 or c.end <= c.start for c in cues):
        raise SubtitleContentError(
            "Some captions have invalid start or end times. Try another subtitle file."
        )
    return sorted(cues, key=lambda c: (c.start, c.end))


def parse_subtitle_bytes(content):
    if len(content) > MAX_SUBTITLE_BYTES:
        raise SubtitleContentError("Subtitle exceeds the 8 MB limit")
    encoding = "utf-16" if content.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        return parse_text(content.decode(encoding))
    except UnicodeDecodeError as exc:
        raise SubtitleContentError(
            "Save this subtitle file as UTF-8 text, then try again."
        ) from exc


def read_sidecar(path):
    try:
        with path.open("rb") as file:
            return parse_subtitle_bytes(file.read(MAX_SUBTITLE_BYTES + 1))
    except OSError as exc:
        raise SubtitleContentError(
            "This subtitle file could not be opened. Check its permissions or try another subtitle."
        ) from exc


def compose(cues):
    return srt.compose(
        [
            srt.Subtitle(
                i + 1, timedelta(milliseconds=c.start), timedelta(milliseconds=c.end), c.text
            )
            for i, c in enumerate(cues)
        ]
    )


def normalize_chinese(cues, lang, style):
    if not lang.startswith("zh-"):
        return cues
    mode = ("s2hk" if style == "Hong Kong" else "s2twp") if lang == "zh-Hant" else "t2s"
    converter = OpenCC(mode)
    return [
        replace(
            c,
            text=converter.convert(c.text),
            source_lines=tuple(converter.convert(line) for line in c.source_lines),
        )
        for c in cues
    ]


def dialogue_words(text):
    """Comparison only: retain speaker/SDH labels and punctuation in displayed text."""
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\[[^\]\n]*\]", " ", text)
    # A compound name can be spaced differently across releases (e.g. WordMark).
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)
    text = text.casefold().replace("’", "'")
    return tuple(re.findall(r"[^\W_]+(?:'[^\W_]+)*", text))


def paired_download(source, reference):
    """Recognise an already bilingual download by matching one line to the other track.

    A filename alone is insufficient. Require many distinct, timed matches on the
    same line, covering both tracks. Keep unpaired captions and simultaneous signs.
    """
    if min(len(source), len(reference)) < 40:
        return None
    rows = [cue for cue in source if len(cue.source_lines) == 2]
    threshold = 0.8 * max(len(source), len(reference))
    if len(rows) < threshold:
        return None
    by_text = {}
    for cue in reference:
        words = dialogue_words(cue.text)
        if words:
            by_text.setdefault(words, []).append(cue.start)
    matches = [set(), set()]
    distinct = [set(), set()]
    for cue in rows:
        for i, line in enumerate(cue.source_lines):
            words = dialogue_words(line)
            starts = by_text.get(words, ())
            pos = bisect_left(starts, cue.start - 1500)
            if pos < len(starts) and starts[pos] <= cue.start + 1500:
                matches[i].add((words, starts[pos]))
                distinct[i].add(words)
    partner = int(len(matches[1]) > len(matches[0]))
    if (
        len(matches[partner]) < threshold
        or len(distinct[partner]) < 30
        or len(matches[1 - partner]) > 0.1 * len(rows)
    ):
        return None
    groups = []
    for cue in source:
        if len(cue.source_lines) == 2:
            primary, secondary = cue.source_lines[1 - partner], cue.source_lines[partner]
        else:
            primary, secondary = cue.text, ""
        if groups and cue.start < groups[-1].end:
            prev = groups[-1]
            if max(prev.end, cue.end) - prev.start > 10000:
                return None
            texts = tuple(
                " ".join(filter(None, pair))
                for pair in zip(prev.texts, (primary, secondary), strict=True)
            )
            if any(len(text) > 168 for text in texts):
                return None
            groups[-1] = BilingualSpan(prev.start, max(prev.end, cue.end), texts)
        else:
            groups.append(BilingualSpan(cue.start, cue.end, (primary, secondary)))
    return tuple([Cue(g.start, g.end, g.texts[i]) for g in groups if g.texts[i]] for i in (0, 1))


def has_spoken_dialogue(text):
    """Distinguish explicit caption annotations from speech without removing either."""
    normalized = unicodedata.normalize("NFKC", text).strip()
    normalized = re.sub(r"\[[^\]\n]*\]", " ", normalized).strip()
    # SDH can label a singer or alternate two singers in one cue. Strip marked
    # lyrics for assessment only; speech outside those markers still counts.
    spoken = re.sub(r"[♪♫♬]+[^♪♫♬]*[♪♫♬]+", " ", normalized)
    # A single opening note also denotes a lyric continuing into the next cue.
    spoken = re.sub(r"^[\s\-–—]*[♪♫♬][^♪♫♬]*$", "", spoken)
    if re.fullmatch(r"\([^()]+\)", spoken.strip()):
        return False
    return bool(dialogue_words(spoken))


def remove_repeated_translation(cues, reference):
    """Remove a separate English translation supplied by overlapping reference cues.

    Ignore annotation/punctuation differences for comparison and permit one sentence
    split across several reference captions. Require every word in the whole English
    run to match, in order. Never strip mixed Chinese/name lines or guess missing text.
    """
    han = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f]")
    reference = sorted(reference, key=lambda cue: (cue.start, cue.end))
    starts = [cue.start for cue in reference]
    ends = []
    for cue in reference:
        ends.append(max(cue.end, ends[-1] if ends else 0))
    words = [dialogue_words(cue.text) for cue in reference]
    result = []
    for cue in cues:
        lines = cue.source_lines
        if len(lines) < 2 or not any(han.search(line) for line in lines):
            result.append(cue)
            continue
        first, last = bisect_right(ends, cue.start), bisect_left(starts, cue.end)
        # Malformed overlapping tracks must not turn comparison into unbounded work.
        if last - first > 256:
            result.append(cue)
            continue
        supplied = []
        for index in range(first, last):
            other = reference[index]
            overlap = min(cue.end, other.end) - max(cue.start, other.start)
            if overlap >= 0.55 * min(cue.end - cue.start, other.end - other.start):
                supplied.extend(words[index])
        haystack = " " + " ".join(supplied) + " "
        removed = set()
        start = 0
        while start < len(lines):
            if han.search(lines[start]) or not re.search(r"[A-Za-z]", lines[start]):
                start += 1
                continue
            end = start + 1
            while (
                end < len(lines)
                and not han.search(lines[end])
                and re.search(r"[A-Za-z]", lines[end])
            ):
                end += 1
            candidate = dialogue_words(" ".join(lines[start:end]))
            if candidate and " " + " ".join(candidate) + " " in haystack:
                removed.update(range(start, end))
            start = end
        kept = tuple(line for index, line in enumerate(lines) if index not in removed)
        result.append(replace(cue, text=" ".join(kept), source_lines=kept) if removed else cue)
    return result


def sidecar_index(folder):
    """Read each directory once. Associate subtitles with the longest matching video stem."""
    stems, subtitles = set(), set()
    for directory in (
        folder,
        *(folder / name for name in ("Subs", "subs", "Subtitles", "subtitles")),
    ):
        if directory.is_symlink() or not directory.is_dir():
            continue
        for path in directory.iterdir():
            suffix = path.suffix.lower()
            if directory == folder and suffix in VIDEO_EXTENSIONS:
                stems.add(path.stem)
            elif (
                suffix in TEXT_EXTENSIONS
                and not path.stem.lower().endswith(".mul")
                and not path.is_symlink()
                and path.is_file()
            ):
                subtitles.add(path)
    index = {}
    for path in sorted(subtitles):
        prefix = path.stem
        # Unlabelled subtitles still affect the video's fingerprint. A dot in the
        # video name must not turn its last word into a tag for a shorter title.
        if prefix in stems:
            index.setdefault(prefix, []).append(path)
            continue
        while "." in prefix:
            prefix = prefix.rsplit(".", 1)[0]
            index.setdefault(prefix, []).append(path)
            if prefix in stems:
                break
    return index


def sidecars(video, cache=None):
    if cache is None:
        cache = {}
    if video.parent not in cache:
        cache[video.parent] = sidecar_index(video.parent)
    return cache[video.parent].get(video.stem, [])


def unlabelled_files(video):
    """Identify a specific edition of each unlabelled track without accepting user paths."""
    files = {}
    for path in sidecars(video):
        if path.stem != video.stem:
            continue
        stat = path.stat()
        identity = (str(path.relative_to(video.parent)), stat.st_size, stat.st_mtime_ns)
        key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
        files[key] = path
    return files


def find_sidecar(video, language, chinese_style="Taiwan"):
    return next(iter(find_sidecars(video, language, chinese_style)), None)


def find_sidecars(video, language, chinese_style="Taiwan"):
    candidates = []
    aliases = ALIASES.get(language, {language})
    # Either Chinese script can be converted locally. Prefer an exact script first.
    fallback = (ALIASES["zh-Hans"] | ALIASES["zh-Hant"]) if language.startswith("zh-") else set()
    for path in sidecars(video):
        tags = {local_tag(t) for t in path.stem[len(video.stem) + 1 :].split(".")}
        if "forced" in tags or "commentary" in tags:
            continue
        matches = [score for tag in tags if (score := local_match_score(language, tag)) is not None]
        if matches or tags & fallback:
            score = min(matches) if matches else 3
            if language == "zh-Hant":
                preferred = (
                    {"zh-hk", "zh-hant-hk"}
                    if chinese_style == "Hong Kong"
                    else {"zh-tw", "zh-hant-tw"}
                )
                score = (
                    0
                    if tags & preferred
                    else 2
                    if tags & {"zh-hk", "zh-tw", "zh-hant-hk", "zh-hant-tw"}
                    else 1
                    if tags & aliases
                    else 3
                )
            candidates.append((score, str(path), path))
    return [path for _, _, path in sorted(candidates)]


def run_tool(command, timeout, max_bytes=MAX_SUBTITLE_BYTES, *, idle_timeout=None, stop=None):
    """Bound tool output and runtime without keeping an unbounded pipe in NAS memory."""
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen(
            command, stdout=output, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL
        ) as process:
            last_progress = time.monotonic()
            deadline = last_progress + timeout
            written = 0
            try:
                while True:
                    if stop is not None and stop.is_set():
                        raise ProcessingStopped(
                            "Family Subs is closing. You can try again after it restarts."
                        )
                    size = os.fstat(output.fileno()).st_size
                    if size > max_bytes:
                        raise SubtitleError("Media tool output exceeds the size limit")
                    now = time.monotonic()
                    if size > written:
                        last_progress, written = now, size
                    remaining = deadline - now
                    if idle_timeout is not None:
                        remaining = min(remaining, last_progress + idle_timeout - now)
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(command, timeout)
                    try:
                        code = process.wait(timeout=min(0.1, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
                if code:
                    raise subprocess.CalledProcessError(code, command)
                output.seek(0)
                result = output.read(max_bytes + 1)
                if len(result) > max_bytes:
                    raise SubtitleError("Media tool output exceeds the size limit")
                return result
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()


def media_tool(command):
    """Respect explicit locations. On macOS try Homebrew when the default tool fails."""
    if sys.platform != "darwin" or command not in ("ffmpeg", "ffprobe"):
        return command
    minute = int(time.monotonic() // 60)
    if not _tool_available(command, minute):
        for prefix in ("/opt/homebrew", "/usr/local"):
            for subdir in ("opt/ffmpeg-full/bin", "bin"):
                candidate = f"{prefix}/{subdir}/{command}"
                if os.path.isfile(candidate) and _tool_available(candidate, minute):
                    return candidate
    return command


def tool_available(command):
    """Check executability, not just PATH presence; cache slow diagnostics for a minute."""
    return _tool_available(media_tool(command), int(time.monotonic() // 60))


@lru_cache(maxsize=16)
def _tool_available(command, minute):
    try:
        return bool(run_tool([command, "-version"], timeout=3, max_bytes=65536))
    except (OSError, subprocess.SubprocessError, SubtitleError):
        return False


def embedded(
    video, language, ffprobe, ffmpeg, chinese_style="Taiwan", cache=None, *, accept=None, stop=None
):
    def read(command, timeout, idle_timeout=None):
        # A retry may revisit the same stream while testing a different partner.
        # The worker owns this cache only until the current video finishes.
        key = tuple(command)
        if cache is not None and key in cache:
            if cache[key] is None:
                raise subprocess.TimeoutExpired(command, timeout)
            return cache[key]
        try:
            output = run_tool(command, timeout=timeout, idle_timeout=idle_timeout, stop=stop)
        except subprocess.TimeoutExpired:
            # Do not spend the same timeout again while considering alternatives.
            if cache is not None:
                cache[key] = None
            raise
        if (
            cache is not None
            and len(output) + sum(len(x) for x in cache.values() if x is not None)
            <= MAX_SUBTITLE_BYTES
        ):
            cache[key] = output
        return output

    try:
        probe = read(
            [
                ffprobe,
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe,crypto",
                "-show_streams",
                "-of",
                "json",
                str(video),
            ],
            timeout=45,
        )
        data = json.loads(probe)
        if not isinstance(data, dict) or not isinstance(data.get("streams", []), list):
            raise ValueError("Invalid stream list")
        streams = data.get("streams", [])
    except ProcessingStopped:
        raise
    except FileNotFoundError:
        return None
    except (OSError, subprocess.SubprocessError, ValueError, SubtitleError) as exc:
        raise SubtitleError(
            "Could not check the video for subtitles. Check the media tools in Advanced settings."
        ) from exc
    chinese = (ALIASES["zh-Hant"] | ALIASES["zh-Hans"]) if language.startswith("zh-") else set()
    candidates = []
    for stream in streams:
        if not isinstance(stream, dict) or type(stream.get("index")) is not int:
            continue
        if stream.get("codec_type") != "subtitle" or stream.get("codec_name") not in {
            "subrip",
            "ass",
            "ssa",
            "mov_text",
            "webvtt",
            "text",
        }:
            continue
        tags = stream.get("tags") or {}
        disposition = stream.get("disposition") or {}
        if not isinstance(tags, dict) or not isinstance(disposition, dict):
            continue
        title = str(tags.get("title") or "").casefold()
        if (
            disposition.get("forced")
            or disposition.get("comment")
            or re.search(r"\b(forced|commentary)\b", title)
        ):
            continue
        lang = local_tag(str(tags.get("language") or ""))
        if lang in ("", "und"):
            lang = local_tag(title)
        matched = local_match_score(language, lang)
        if matched is not None or lang in chinese:
            score = matched if matched is not None else 3
            traditional = lang in ALIASES["zh-Hant"] or any(
                label in title for label in ("traditional", "繁體", "繁体", "正體", "正体")
            )
            simplified = lang == "zh-cn" or any(
                label in title for label in ("simplified", "简体", "簡體")
            )
            if language == "zh-Hans":
                score = 0 if simplified else 3 if traditional else 1
            if language == "zh-Hant":
                hong_kong = (
                    lang in {"zh-hk", "zh-hant-hk"} or "hong kong" in title or "香港" in title
                )
                taiwan = (
                    lang in {"zh-tw", "zh-hant-tw"}
                    or "taiwan" in title
                    or "台灣" in title
                    or "臺灣" in title
                )
                preferred = hong_kong if chinese_style == "Hong Kong" else taiwan
                score = (
                    0
                    if preferred
                    else 2
                    if hong_kong or taiwan
                    else 1
                    if traditional and not simplified
                    else 3
                )
            candidates.append((score, stream["index"]))
    errors = []
    for _, index in sorted(candidates)[:4]:
        try:
            result = read(
                [
                    ffmpeg,
                    "-v",
                    "error",
                    "-nostdin",
                    "-protocol_whitelist",
                    "file,pipe,crypto",
                    "-i",
                    str(video),
                    "-map",
                    f"0:{index}",
                    "-f",
                    "srt",
                    "-flush_packets",
                    "1",
                    "pipe:1",
                ],
                # Large films on a NAS can take several minutes to read. A
                # stream must keep delivering captions to extend its deadline.
                timeout=1800,
                idle_timeout=180,
            )
            cues = parse_text(result.decode("utf-8-sig"))
            if accept is None or accept(cues):
                return cues
        except ProcessingStopped:
            raise
        except SubtitleContentError as exc:
            errors.append(exc)
        except subprocess.TimeoutExpired as exc:
            raise SubtitleError("Reading the subtitles inside this video took too long.") from exc
        except OSError as exc:
            raise SubtitleError("Check the media tools in Advanced settings.") from exc
        except (subprocess.CalledProcessError, UnicodeError, SubtitleError):
            errors.append(
                SubtitleContentError("Could not read a text subtitle track inside this video.")
            )
    if errors:
        raise errors[-1]
    return None


@dataclass
class BilingualSpan:
    start: int
    end: int
    texts: tuple[str, str]


def timing_overlap(top, bottom):
    """Measure union coverage, so overlapping cues cannot inflate the score."""
    events = {}
    for language, cues in enumerate((top, bottom)):
        for cue in cues:
            events.setdefault(cue.start, [0, 0])[language] += 1
            events.setdefault(cue.end, [0, 0])[language] -= 1
    active, total, shared = [0, 0], [0, 0], 0
    previous = 0
    for timestamp in sorted(events):
        duration = timestamp - previous
        for language in (0, 1):
            if active[language]:
                total[language] += duration
        if all(active):
            shared += duration
        for language in (0, 1):
            active[language] += events[timestamp][language]
        previous = timestamp
    return [shared / max(value, 1) for value in total]


def align_track(moving, reference):
    """Correct only a well-supported constant offset; never infer cuts or speed changes.

    Starts and ends vote independently. Require the same offset in three chronological
    sections and improved coverage before moving anything. The reference is unchanged.
    This aligns subtitle tracks to each other, not to the video's audio.
    """
    if min(len(moving), len(reference)) < 80:
        return moving, 0
    votes = [[] for _ in moving]
    for boundary in ("start", "end"):
        targets = sorted(getattr(cue, boundary) for cue in reference)
        for index, cue in enumerate(moving):
            time = getattr(cue, boundary)
            position = bisect_left(targets, time)
            neighbours = targets[max(0, position - 1) : position + 1]
            difference = min((target - time for target in neighbours), key=abs)
            votes[index].append(difference)
    differences = [value for pair in votes for value in pair]
    buckets = Counter(round(value / 20) for value in differences if abs(value) <= 750)
    if not buckets:
        return moving, 0
    peak = buckets.most_common(1)[0][0] * 20
    near = [value for value in differences if abs(value - peak) <= 40]
    if len(near) < 0.8 * len(differences):
        return moving, 0
    offset = round(median(near))
    if not 80 <= abs(offset) <= 750 or min(c.start for c in moving) + offset < 0:
        return moving, 0
    for section in range(3):
        part = votes[len(votes) * section // 3 : len(votes) * (section + 1) // 3]
        values = [value for pair in part for value in pair]
        if sum(abs(value - offset) <= 40 for value in values) < 0.8 * len(values):
            return moving, 0
    shifted = [replace(c, start=c.start + offset, end=c.end + offset) for c in moving]
    before, after = min(timing_overlap(moving, reference)), min(timing_overlap(shifted, reference))
    if after < 0.90 or after - before < 0.02:
        return moving, 0
    return shifted, offset


def section_offsets(moving, reference):
    """Estimate the most frequent start difference in six sections, in milliseconds.

    Nearest-neighbour matching loses the original line after a multi-second delay.
    Instead, count all nearby starts, retaining only a peak distinct from the
    background. Bound work even for a damaged track with many concurrent cues.
    """
    targets = [cue.start for cue in reference]
    for i in range(6):
        part = moving[len(moving) * i // 6 : len(moving) * (i + 1) // 6]
        sample = part[:: max(1, (len(part) + 159) // 160)]
        votes = Counter()
        for cue in sample:
            lo = bisect_left(targets, cue.start - 15000)
            hi = bisect_right(targets, cue.start + 15000)
            if hi - lo <= 64:
                votes.update({round((t - cue.start) / 50) for t in targets[lo:hi]})
        if not votes:
            continue

        weights = {k: sum(votes[t] for t in range(k - 4, k + 5)) for k in votes}
        peak = max(votes, key=lambda k: (weights[k], votes[k], -abs(k)))
        rival = max((weights[k] for k in votes if abs(k - peak) > 20), default=0)
        if weights[peak] < max(len(sample) * 0.33, rival * 1.35):
            continue
        centre = peak * 50
        matches = []
        for cue in sample:
            start = cue.start + centre
            pos = bisect_left(targets, start)
            nearest = min(targets[max(0, pos - 1) : pos + 1], key=lambda t: abs(t - start))
            if abs(nearest - start) <= 280:
                matches.append(nearest - cue.start)
        if len(matches) >= len(sample) * 0.30:
            yield part[len(part) // 2].start, median(matches)


def has_lyrics(text):
    """A music symbol alone is not a lyric."""
    return bool(re.search(r"[♪♫♬]", text) and dialogue_words(text))


def align_sections(moving, reference):
    """Correct a repeated delay or smooth drift only if coverage improves throughout."""
    if min(len(moving), len(reference)) < 240:
        return moving, 0, 0
    if min(timing_overlap(moving, reference)) >= 0.90:
        return moving, 0, 0

    # Compare dialogue alone where possible. In a musical a substantial
    # portion of the dialogue can be sung, sometimes marked on just one track.
    def timing_indices(track):
        spoken, songs = [], []
        for i, cue in enumerate(track):
            if has_spoken_dialogue(cue.text):
                spoken.append(i)
            elif has_lyrics(cue.text):
                songs.append(i)
        return sorted(spoken + songs) if len(songs) >= len(spoken) * 0.1 else spoken

    indices = timing_indices(moving)
    original = [moving[i] for i in indices]
    reference = [reference[i] for i in timing_indices(reference)]
    if min(len(original), len(reference)) < 240:
        return moving, 0, 0
    before = min(timing_overlap(original, reference))
    votes = list(section_offsets(original, reference))
    if len(votes) < 5:
        return moving, 0, 0
    slope = 0.0
    intercept = median(delta for _, delta in votes)
    spread = max(abs(delta - intercept) for _, delta in votes)
    if spread > 250:
        # A change between distinct edits is not gradual playback drift.
        if len(votes) != 6 or votes[-1][0] - votes[0][0] < 120000:
            return moving, 0, 0
        slopes = [
            (y2 - y1) / (x2 - x1)
            for (x1, y1), (x2, y2) in zip(votes, votes[1:], strict=False)
            if x2 > x1
        ]
        if len(slopes) != 5:
            return moving, 0, 0
        if all(v >= 0 for v in slopes) or all(v <= 0 for v in slopes):
            slope = (votes[-1][1] - votes[0][1]) / (votes[-1][0] - votes[0][0])
            intercept = median(y - x * slope for x, y in votes)
            if abs(slope) > 0.002 or any(abs(intercept + slope * x - y) > 110 for x, y in votes):
                return moving, 0, 0
        elif spread > 400:
            return moving, 0, 0
        # With modest local variation, test one common offset. Never splice
        # separate edits together, and require stronger coverage below.

    def corrected(value):
        return value + round(intercept + slope * value)

    if corrected(moving[0].start) < 0 or (not slope and abs(intercept) < 100):
        return moving, 0, 0
    shifted = [replace(c, start=corrected(c.start), end=corrected(c.end)) for c in moving]
    if any(c.end <= c.start for c in shifted):
        return moving, 0, 0
    adjusted = [shifted[i] for i in indices]
    after = min(timing_overlap(adjusted, reference))
    target = 0.85 if spread > 250 and not slope else 0.74
    if after < max(target, before + 0.06):
        return moving, 0, 0
    for i in range(3):
        lo, hi = len(original) * i // 3, len(original) * (i + 1) // 3
        a, b = original[lo:hi], adjusted[lo:hi]
        window = [
            c
            for c in reference
            if c.start >= min(a[0].start, b[0].start) - 15000
            and c.start <= max(a[-1].end, b[-1].end) + 15000
        ]
        if min(timing_overlap(b, window)) < min(timing_overlap(a, window)) + 0.015:
            return moving, 0, 0
    return shifted, shifted[0].start - moving[0].start, shifted[-1].end - moving[-1].end


def split_long_group(group, split):
    """Keep a held caption visible while the other language changes underneath it.

    Only repair small groups with non-overlapping cues within each language. Use
    existing boundaries, never divide or guess words. Sub-half-second fragments
    may join a neighbour only when all their text is already present there.
    """
    if len(group) > 32:
        return None
    tracks = [[cue for index, cue in group if (index < split) == (lang == 0)] for lang in (0, 1)]
    if any(a.end > b.start for track in tracks for a, b in zip(track, track[1:], strict=False)):
        return None
    times = sorted({value for _, cue in group for value in (cue.start, cue.end)})
    spans = []
    for start, end in zip(times, times[1:], strict=False):
        texts = tuple(
            " ".join(c.text for c in track if c.start < end and c.end > start) for track in tracks
        )
        if spans and spans[-1].texts == texts:
            spans[-1].end = end
        else:
            spans.append(BilingualSpan(start, end, texts))
    while True:
        short = next((i for i, span in enumerate(spans) if span.end - span.start < 500), None)
        if short is None:
            break
        span = spans[short]
        for neighbour in (short - 1, short + 1):
            if 0 <= neighbour < len(spans) and all(
                not text or text == other
                for text, other in zip(span.texts, spans[neighbour].texts, strict=True)
            ):
                target = spans[neighbour]
                target.start = min(target.start, span.start)
                target.end = max(target.end, span.end)
                spans.pop(short)
                break
        else:
            return None
    spans = [span for span in spans if any(span.texts)]
    if any(
        span.end - span.start > (10000 if all(span.texts) else 60000)
        or any(len(text) > 168 for text in span.texts)
        for span in spans
    ):
        return None
    return spans or None


def dialogue_groups(top, bottom):
    """Group substantially overlapping dialogue instead of slicing every time boundary.

    Each source cue belongs to one group, including unpaired sound descriptions.
    Long held captions may span several reading windows, without losing source text.
    Bounds still reject ambiguous connected chains and unreadable splits.
    """
    cues = top + bottom
    split = len(top)
    parent = list(range(len(cues)))

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    first = 0
    comparisons = 0
    for index, cue in enumerate(top):
        while first < len(bottom) and bottom[first].end <= cue.start:
            first += 1
        other = first
        while other < len(bottom) and bottom[other].start < cue.end:
            comparisons += 1
            if comparisons > 1_000_000:
                raise SubtitleError("Too many captions overlap. Try another subtitle file.")
            candidate = bottom[other]
            overlap = min(cue.end, candidate.end) - max(cue.start, candidate.start)
            shorter = min(cue.end - cue.start, candidate.end - candidate.start)
            if overlap >= 0.55 * shorter:
                parent[root(index)] = root(split + other)
            other += 1
    groups = {}
    for index, cue in enumerate(cues):
        groups.setdefault(root(index), []).append((index, cue))
    result = []
    for group in groups.values():
        start, end = min(c.start for _, c in group), max(c.end for _, c in group)
        texts = tuple(
            " ".join(c.text for i, c in group if (i < split) == (language == 0))
            for language in (0, 1)
        )
        if len(group) > 8 or (len(group) > 2 and end - start > 10000):
            repaired = split_long_group(group, split)
            if repaired:
                result.extend(repaired)
                continue
            raise SubtitleError(
                "These subtitles combine too many sentences at once. Try subtitles made for this version of the video, or translate one existing subtitle."
            )
        result.append(BilingualSpan(start, end, texts))
    result.sort(key=lambda span: (span.start, span.end))
    # Meet at a shared boundary instead of briefly showing two different sentences.
    # Never discard a contained caption or compress it to an invalid duration.
    for previous, following in zip(result, result[1:], strict=False):
        if previous.end > following.start:
            if previous.end >= following.end:
                raise SubtitleError(
                    "Some captions overlap in a way that cannot be combined clearly. Try another subtitle file."
                )
            boundary = (previous.end + following.start) // 2
            if not previous.start < boundary < following.end:
                raise SubtitleError(
                    "Some captions cannot be given readable timings. Try another subtitle file."
                )
            previous.end = following.start = boundary
    return result


def caption_issues(cue):
    """Give viewers a way to find the specific lines behind a review notice."""
    lines = cue.text.splitlines()
    issues = []
    if "\ufffd" in cue.text:
        issues.append("Unreadable character")
    if len(lines) == 1 and has_spoken_dialogue(cue.text):
        issues.append("One language")
    if cue.end - cue.start < 500 and any(has_spoken_dialogue(line) for line in lines):
        issues.append("Under half a second")
    if any(len(line) > 84 for line in lines):
        issues.append("Long line")
    return issues


def matching_lyrics(top, bottom, spoken_top, spoken_bottom, ratios):
    """Allow a musical with lyrics marked in just one language to go to review."""
    if min(len(spoken_top), len(spoken_bottom)) < 80 or min(ratios) < 0.5 or max(ratios) < 0.85:
        return False

    with_lyrics = [
        [c for c in track if has_spoken_dialogue(c.text) or has_lyrics(c.text)]
        for track in (top, bottom)
    ]
    return min(timing_overlap(*with_lyrics)) >= 0.85


def merge(top, bottom, *, reference=1, details=None, shift_ms=None):
    """Align timing, group dialogue, then check the final reading quality."""
    if reference not in (0, 1):
        raise ValueError("reference must be 0 (top) or 1 (bottom)")
    top = sorted(top, key=lambda c: (c.start, c.end))
    bottom = sorted(bottom, key=lambda c: (c.start, c.end))
    if not top or not bottom:
        raise SubtitleError("Both subtitle languages are needed before they can be combined.")
    moving, fixed = (top, bottom) if reference == 1 else (bottom, top)
    if shift_ms is not None:
        # An explicit correction replaces automatic alignment. Never drop early text.
        if abs(shift_ms) > 600_000:
            raise SubtitleError("Move the subtitles by up to 600 seconds.")
        if moving[0].start + shift_ms < 0:
            raise SubtitleError(
                "That would put a caption before the start of the video. Move it less, or move the other line later."
            )
        offset = end_offset = shift_ms
        shifted = [replace(c, start=c.start + offset, end=c.end + offset) for c in moving]
    else:
        shifted, offset = align_track(moving, fixed)
        if not offset:
            shifted, offset, end_offset = align_sections(moving, fixed)
        else:
            end_offset = offset
    if reference == 1:
        top = shifted
    else:
        bottom = shifted
    original_top, original_bottom = top, bottom
    top = remove_repeated_translation(original_top, original_bottom)
    bottom = remove_repeated_translation(original_bottom, original_top)
    spoken_top = [cue for cue in top if has_spoken_dialogue(cue.text)]
    spoken_bottom = [cue for cue in bottom if has_spoken_dialogue(cue.text)]
    if not spoken_top or not spoken_bottom:
        raise SubtitleError("Both languages need dialogue subtitles, not only sound descriptions.")
    ratios = timing_overlap(spoken_top, spoken_bottom)
    check_lyrics = min(ratios) < 0.70
    if check_lyrics and not matching_lyrics(top, bottom, spoken_top, spoken_bottom, ratios):
        raise SubtitleError(
            f"These subtitles do not line up well enough ({min(ratios):.0%} timing overlap). Try subtitles made for this version of the video, or translate one existing subtitle."
        )
    spans = dialogue_groups(top, bottom)
    result = [Cue(s.start, s.end, "\n".join(t for t in s.texts if t)) for s in spans]
    short = sum(c.end - c.start < 500 for c in result)
    tiny = sum(c.end - c.start < 100 for c in result)
    crowded = sum(any(len(line) > 168 for line in c.text.splitlines()) for c in result)
    if (short >= 5 and short / len(result) > 0.10) or (tiny >= 3 and tiny / len(result) > 0.02):
        raise SubtitleError(
            "Too many captions would flash past too quickly to read. Nothing was saved. Try subtitles made for this version of the video, or translate one existing subtitle."
        )
    if crowded >= 3 and crowded / len(result) > 0.05:
        raise SubtitleError(
            "Too many captions would contain several lines of text at once. Try another subtitle file."
        )
    warnings, notes = [], []
    if end_offset != offset:
        line = "top" if reference == 1 else "bottom"
        notes.append(
            f"Corrected gradual timing drift on the {line} line. The adjustment changes from {offset / 1000:+g} to {end_offset / 1000:+g} seconds."
        )
    elif offset:
        line = "top" if reference == 1 else "bottom"
        direction = "later" if offset > 0 else "earlier"
        notes.append(
            f"Moved the {line} language {abs(offset) / 1000:g} seconds {direction} to match the other line."
        )
    if check_lyrics:
        warnings.append(
            "Song lyrics appear to be labelled differently. Check both lines during songs and spoken scenes."
        )
    elif min(ratios) < 0.85:
        warnings.append(
            "The two subtitle tracks have different timings. Check that both lines follow the dialogue before watching."
        )
    spoken_spans = [span for span in spans if any(has_spoken_dialogue(text) for text in span.texts)]
    visible_time = sum(span.end - span.start for span in spoken_spans)
    unpaired = [span for span in spoken_spans if not all(span.texts)]
    single_time = sum(span.end - span.start for span in unpaired)
    missing_ratio = single_time / max(visible_time, 1)
    gap_warning = None
    if single_time:
        message = f"Dialogue appears in only one language for {missing_ratio:.1%} of subtitle time."
        # A small isolated difference can be a credit, greeting or incidental line.
        # Sustained gaps or many missing lines remain actionable and trigger recovery.
        if missing_ratio > 0.02 or (single_time >= 10000 and len(unpaired) >= 10):
            gap_warning = message
            warnings.append(message)
        else:
            notes.append(message)
    sound_only = sum(not any(has_spoken_dialogue(text) for text in span.texts) for span in spans)
    if sound_only:
        notes.append(
            f"Kept {sound_only} sound-description, song-lyric or parenthetical captions; these are not missing spoken dialogue."
        )
    spoken_short = sum(span.end - span.start < 500 for span in spoken_spans)
    short_ratio = spoken_short / max(len(spoken_spans), 1)
    if spoken_short:
        message = f"{spoken_short} dialogue captions appear for less than half a second."
        (warnings if spoken_short >= 3 and short_ratio > 0.005 else notes).append(message)
    long = sum(any(len(line) > 84 for line in cue.text.splitlines()) for cue in result)
    if long:
        notes.append(f"{long} captions may wrap onto extra lines on your screen.")
    corrupted = sum("\ufffd" in cue.text for cue in result)
    if corrupted:
        warnings.append(f"{corrupted} captions contain unreadable replacement characters.")
    if crowded:
        warnings.append(f"{crowded} captions contain unusually long lines of text.")
    if details is not None:
        # A few isolated omissions in otherwise well-timed embedded tracks
        # still need review, but rarely justify downloading a different cut.
        longest_gap = current_gap = 0
        for span in spoken_spans:
            current_gap = 0 if all(span.texts) else current_gap + span.end - span.start
            longest_gap = max(longest_gap, current_gap)
        details.update(
            notes=notes,
            minor_gaps_only=warnings == [gap_warning]
            and min(ratios) >= 0.90
            and missing_ratio <= 0.05
            and longest_gap <= 10000,
            score=corrupted
            + missing_ratio * 2
            + max(0, 0.85 - min(ratios)) * 3
            + short_ratio * 2
            + crowded / len(result),
            dialogue_overlap=list(ratios),
            missing_dialogue_ratio=missing_ratio,
            short_dialogue=spoken_short,
            crowded=crowded,
        )
    return result, warnings
