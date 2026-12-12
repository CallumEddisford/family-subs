# User guide

## Combine two files

Choose **Combine files** in Overview or Library. Place one SRT or WebVTT file in each slot. Select **Preview subtitles** and then **Download SRT**. Filenames can be different. The order of the slots determines which language appears first.

![Two selected subtitles ready to preview](images/combine.png)

The files must cover the same dialogue. This shortcut skips translation, script conversion and Activity history. Download before leaving the preview.

If a line is consistently late, open **Adjust timing**. For example, if the top line appears at 12.5 seconds and the same dialogue on the bottom line starts at 11 seconds, choose **Top line earlier** and enter **1.5** seconds. Preview again. If that would move a caption before the start of the video, move the other line later instead.

Leave the seconds blank for automatic timing. Enter zero to keep the original timings. Swapping the two files keeps the adjustment with the file you moved. Replacing a file resets the adjustment. Automatic timing can correct a steady delay or gradual drift when the dialogue matches throughout the film. If the timing jumps after a particular scene, look for subtitles made for the same cut.

Each file can contain up to 20,000 captions and 8 MB of text. The combined SRT is limited to 8 MB. Use UTF-8 or UTF-16 with a byte order mark. WebVTT positioning and styling are discarded.

## Create subtitles for a video

In **Settings**, choose a top and bottom language, add a media folder and save. Open a title in **Library** and choose **Create subtitles** beside a video. Follow its progress in **Activity**, then open **Preview**.

The subtitle file is already saved beside your video. In a long preview, **Last page** jumps to the ending. The preview shows its name; **Download SRT** also saves a copy to your browser's device. In Plex or another player, select the new multilingual track. Family Subs does not choose a track separately for each Plex viewer.

Start with one video. Play a scene near the beginning and another near the end to check that both languages follow the dialogue. Player labels, wrapping and subtitle rendering vary.

## Provide source subtitles

The app looks for local subtitles first, then text tracks included in the video, then enabled download services. If only one chosen language is available, optional translation can create the other.

Give each local SRT or WebVTT file the same base name as the video and add a language code. For example, these three files belong together.

```text
Film.mkv
Film.en.srt
Film.fr.vtt
```

Two- and three-letter language codes work, including alternative codes such as Welsh `cy`, `cym` or `wel`. Regional suffixes such as `en-US`, `pt-BR`, `zh-TW` and `zh-HK` also work. A general language choice can use a regional file; a specific choice such as Portuguese (Brazil) requires a matching regional label. Chinese script conversion is described below. Matching files in `Subs` or `Subtitles` subfolders are supported. Forced and commentary tracks are skipped. A damaged file can fall back to another source. Existing files remain untouched.

Full names such as `Film.English.srt`, `Film.français.srt` and `Film.日本語.vtt` work too. For a file named `Film.srt` or `Film.vtt`, open **Choose languages** beside the video. Under **Files without language labels**, pick the language for each file you want to use first. Select **Leave unused** to skip it. If you replace a file, check the choice again. The original files stay untouched.

Install FFmpeg and FFprobe to read embedded text subtitles. Picture subtitles, including PGS/VobSub, need conversion in another tool. Audio transcription is not included.

## Choosing languages

The picker focuses on familiar modern languages, with useful regional and script choices. Search by English name, a native name, or a two- or three-letter language code. Accents are optional when searching. Use the arrow keys and Enter to select a result; Escape leaves your choice unchanged.

![Searching for Portuguese and Brazilian Portuguese](images/language-picker.png)

Open **Where do subtitles come from?** for filename examples and service availability.

| Source | What works |
| --- | --- |
| Local subtitles | Every listed language works with correctly labelled SRT or WebVTT files and supported text tracks inside videos. You can label a file in the app. |
| Downloads | Only languages listed by the connected service can be requested. The picker shows listed services and whether you have enabled them. Availability varies by title and service; a listing is not a promise that subtitles exist. |
| Translation | Any listed language can be requested, but support and quality depend on the model you choose. Quality can differ between languages and regional varieties. Review the result. |

Service listings are bundled with the app and may lag behind changes at the providers. “No listed service” still allows local subtitles and optional translation.

### Languages for one video

Beside the video's main action, choose **Choose languages**. Turn off **Use my usual languages**, select the top and bottom languages, and create the subtitles. The choice is remembered for that video. Turn the option back on to use your usual settings again.

Traditional Chinese offers Taiwan or Hong Kong wording. Matching regional sources are preferred; local conversion is available when another Chinese script is found. Conversion cannot guarantee natural regional vocabulary or dialect.

Each language pair gets its own file, for example `Film.familysubs-en-fr.mul.srt`. Traditional Chinese filenames include `TW` or `HK`. Existing output is protected. Move an old result aside only if you intentionally want to recreate the same pair.

## Library and progress

Connect Plex in Settings to add its metadata, posters, shows, seasons and versions. Folder scanning works independently; its videos are listed individually. If Plex uses a different folder path, see [folder mapping](installation.md#when-plex-uses-different-folder-paths).

Library filters follow each video's selected languages. **Ready to watch** shows completed results without unresolved warnings. **Needs attention** includes failed attempts and results needing review. Activity retains previous attempts and language pairs.

**Pause** lets the current video finish and stops the next one. **Cancel** removes a waiting attempt. Queued work survives a restart; interrupted work offers **Try again**. Changing the usual languages does not change an already queued video's language choices.

**Create missing subtitles** adds videos that have not been tried with their current files and settings. It skips previous failures and cancellations to avoid repeatedly using provider quotas or paid translation. Retry individual videos explicitly. Automatic processing follows the same rule.

A successful scan detects removed output files and offers a manual retry. It does not silently regenerate them. Search and filters are retained while opening a title and returning; browser Back/Forward and bookmarked title links work.

## Subtitle downloads

Open **Settings → Subtitle downloads**. Create your own account with each service you want to use, enter its key and enable it:

| Service | Account setup |
| --- | --- |
| SubDL | [API key and documentation](https://subdl.com/api-doc) |
| SubSource | [API documentation and account access](https://subsource.net/api-docs) |
| OpenSubtitles | [API key information](https://opensubtitles.tawk.help/article/about-the-api); add your username and password to use your account's allowance |

Family Subs tries the enabled services in that order for each language. If one service has no match, refuses a download or reaches its limit, the search continues with the next available service. If these searches fail and Plex is connected, Family Subs also checks for subtitles previously downloaded in Plex for that video and language. A video may need more than two downloads to find a compatible pair. SubDL downloads use the anonymous allowance first. When SubDL asks for authentication, Family Subs retries with your configured key, which can use your account’s allowance. The app never buys a subscription or upgrades your plan.

When available, SubDL and SubSource use the IMDb identifier from Plex to recognise titles in different languages. Movie searches use Plex metadata or an explicit title and release year, such as `A Film (2020).mkv` or `A.Film.2020.1080p.mkv`. OpenSubtitles can also match a video by its file hash. Local TV names such as `The.Show.S01E02.mkv` can also be searched. Ambiguous multi-episode releases are not guessed. A matching title does not guarantee the same video cut.

Recent downloads are cached. Unavailable services fall through to the next source during the attempt; failed jobs do not retry continually. Archives are checked without extracting files to disk. Unsupported or ambiguous downloads are skipped. Translation remains off unless you enable it separately.

## Translation and costs

Translation is off by default. It requires an existing timed track in one of your chosen languages and a service that supports OpenAI-compatible Chat Completions with JSON responses. Enter the service address, model name and key supplied by your provider. A compatible local model server also works.

The language catalogue does not certify a model's abilities. Check your model's language support before relying on a new language, especially for regional or less widely used languages.

Each click on **Save & translate a sample** sends one short sentence and may incur a charge. Translation sends subtitle dialogue to the configured service; video and audio stay local. Check names, meaning and tone before watching.

The caption limit caps how much text can be translated per video. Your provider sets the price. Completed translation batches are reused, but a lost response may already have been charged. Use your provider's spending controls. The app checks complete caption coverage and preserves timestamps; this cannot prove a translation is accurate.

## When a result needs review

The app checks timing overlap, short flashes, long lines, missing dialogue and unreadable characters. It tries alternative sources when a better match may help. If the video already contains both languages and the only issue is a few short gaps, the app keeps the closely timed tracks and flags those lines for review without spending more downloads. Check songs if only one language labels the lyrics. The timing check compares subtitles to each other. Play a scene near the start and end to check them against the audio.

Open **Details** for source information and **Preview** for review notes. When a caption has just one dialogue line, flashes by, contains an unreadable character or may wrap, the preview offers a **Check** button with a count. Use **Show in context** to see the surrounding lines. **Download SRT** always includes the full track. Warnings about the video as a whole still need a playback check.

For installation, backups, upgrades and password recovery, see [Installation and recovery](installation.md). For data storage and external requests, see [Security and privacy](../SECURITY.md).
