# Changelog

## 1.0.0 · Unreleased

First public release candidate.

- Find full SubSource tracks for films and episodes, including titles listed under a localised name.
- Correct consistent delays and gradual drift when the timing matches across the video. Flag differences in how lyrics are labelled for review.
- Give large videos on slower drives more time while subtitles are still being read.
- Reuse embedded tracks during retries and avoid extra downloads for short gaps in otherwise closely matched embedded subtitles.
- Retry account-only downloads with the configured SubDL key, use Plex film identifiers to distinguish remakes and report failures separately for each language.
- Recognise downloads that already contain both languages and reuse cached files when a service reaches its limit.
- Combine two SRT or WebVTT files, adjust either track’s timing and download one SRT without connecting a library.
- Assign a language to an unlabelled file without renaming it. Recognise full language names in filenames and embedded subtitle titles.
- Jump to captions that need checking, see them in context and download the complete track.
- Browse local video folders or connect Plex for posters, series, seasons and video versions.
- Search 75 languages and regional choices by name or code, swap the lines and remember a different pair for individual videos.
- Read embedded text tracks through FFmpeg, convert Chinese scripts locally and optionally find missing subtitles through SubDL, SubSource, OpenSubtitles or translation.
- Check timing, coverage and readability, try alternative sources and flag results that need review.
- Keep originals and previous outputs intact. Pause the queue, cancel waiting work and retry individual videos.
- Start from source with Python 3.11 or later, or run in Docker. Back up local settings and history from the command line.
