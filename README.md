![Family Subs — Watch together. Read in your language.](docs/images/banner.svg)

<p align="center">
  <a href="https://github.com/CallumEddisford/family-subs/actions/workflows/test.yml?query=branch%3Amain+event%3Apush"><img src="https://github.com/CallumEddisford/family-subs/actions/workflows/test.yml/badge.svg?branch=main&amp;event=push" alt="Release checks on main"></a>
  <a href="#quick-start"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.11 or newer"></a>
  <a href="#docker-and-nas"><img src="https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&amp;logoColor=white" alt="Docker Compose"></a>
  <a href="docs/operation.md#choosing-languages"><img src="https://img.shields.io/badge/languages-75-0E766E" alt="75 language choices"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-FFB454" alt="MIT licence"></a>
</p>

**Family Subs puts two languages in one subtitle track.** Choose which language goes on top, preview the dialogue, then select the new track in Plex or any player that supports SRT.

Run it on your computer or NAS. Combine two files for a single film, or connect a library to create subtitles beside your movies and TV episodes. Your videos and original subtitles stay untouched.

**[Download ZIP](https://github.com/CallumEddisford/family-subs/archive/refs/heads/main.zip)** · [Docker and NAS](#docker-and-nas) · [User guide](docs/operation.md) · [Troubleshooting](docs/installation.md#troubleshooting)

## Quick start

1. Install [Python 3.11 or newer](https://www.python.org/downloads/).
2. [Download the source](https://github.com/CallumEddisford/family-subs/archive/refs/heads/main.zip), unzip it and open a terminal in the folder containing `run.py`.
3. Run the command for your computer.

| System | Command |
| --- | --- |
| Windows | `py -3 run.py` |
| macOS or Linux | `python3 run.py` |

The first launch needs internet access to install Family Subs. Your browser opens automatically. **Set a password** when prompted. If the browser stays closed, open the full one-time setup link printed in the terminal.

Keep the terminal open while you use the app. Press **Ctrl+C** to stop, then use the same command to restart. After installation you can combine your own files offline.

### Combine two subtitle files

You only need two SRT or WebVTT files for the same cut of the film. You can mix formats and use any filenames.

1. Choose **Combine files** on Overview or Library.
2. Add one file for each language. Swap their order or use **Adjust timing** if one starts late.
3. Select **Preview subtitles**, check a few scenes and choose **Download SRT**.

Your Family Subs server processes the files in memory. This works without a video, a Plex account or subtitle provider keys.

<details>
<summary>See how to combine files and preview the result</summary>

![Two subtitle files ready to combine](docs/images/combine.png)

![Bilingual preview with separate lines and an SRT download](docs/images/preview.png)

</details>

### Create subtitles for your library

![Family Subs library with movies and a TV series](docs/images/library.png)

1. Choose **Connect your library** and select your usual top and bottom languages. Search the **75 language choices** by name or code.
2. Choose **Browse folders**, open your media folder, select **Use this folder** and save. If you use Plex, you can also [connect it in Settings](docs/installation.md#when-plex-uses-different-folder-paths).
3. Open a title in **Library** and select **Create subtitles**. For a different pair, use **Choose languages** first.
4. Follow progress in **Activity**. Open **Preview** to check the result, then select the new multilingual track in your player.

With English on top and French underneath, the folder might look like this.

```text
Film.mkv
Film.en.srt
Film.fr.vtt
Film.familysubs-en-fr.mul.srt    ← created by Family Subs
```

Have a file named `Film.srt`? Assign its language under **Choose languages** without renaming it. To save a new track, the app needs write access and a folder that [supports hard links](docs/installation.md#choose-a-media-folder).

<details>
<summary>See the language picker and mobile library</summary>

![Search for a language by name or code](docs/images/language-picker.png)

<img src="docs/images/mobile.png" alt="Family Subs library on a phone" width="390">

</details>

## Where subtitles come from

Family Subs looks for each language separately, in this order.

| Source | What you need |
| --- | --- |
| Local files | [Labelled SRT or WebVTT files](docs/operation.md#provide-source-subtitles) beside your video or in a subtitle folder |
| Text tracks inside a video | FFmpeg and FFprobe, both included in Docker |
| Optional downloads | Your own keys for [SubDL, SubSource or OpenSubtitles](docs/operation.md#subtitle-downloads) |

If one service has no match, refuses a download or reaches its limit, Family Subs tries the remaining enabled sources. A connected Plex server can also supply previously downloaded subtitles. Availability varies by language, episode and release.

**Check the timing before watching.** Family Subs can correct a steady delay or gradual drift between tracks. It flags gaps and readability problems for [review](docs/operation.md#when-a-result-needs-review). Play a scene near the beginning and end to check the result against the audio.

Family Subs needs timed text. It cannot transcribe audio or read picture subtitles such as PGS. [Optional translation](docs/operation.md#translation-and-costs) can fill in a missing language from an existing track. It sends subtitle text to the service you configure and may incur charges. Translation and automatic processing are disabled by default.

## Docker and NAS

[Download and unzip the source](https://github.com/CallumEddisford/family-subs/archive/refs/heads/main.zip) on a host with Docker Compose. In the folder containing `compose.yaml`, create a file named `.env` and set `MEDIA_DIR` to an existing media folder on the host.

```dotenv
MEDIA_DIR=/path/to/your/videos
```

```sh
docker compose up -d --build
docker compose logs familysubs
```

Open the setup link from the logs. From another device, replace `127.0.0.1` with the NAS hostname or IP, keeping port `8787` and the rest of the link. Choose **/media** in Family Subs. See [Docker permissions](docs/installation.md#docker-and-nas) and [Plex folder mapping](docs/installation.md#when-plex-uses-different-folder-paths).

**Keep Family Subs on a trusted network.** Local settings and backups can contain unencrypted service credentials. Read [Security and privacy](SECURITY.md) before enabling remote access.

## Project

Family Subs is an independent, self-hosted project. Version 1.0.0 is a release candidate. The [release checks](https://github.com/CallumEddisford/family-subs/actions/workflows/test.yml) cover Windows, macOS, Linux, three browser engines, dependencies, packaging and Docker.

[Updates and backups](docs/installation.md#back-up) · [Changelog](CHANGELOG.md) · [Report a bug or suggest a feature](https://github.com/CallumEddisford/family-subs/issues/new/choose) · [Contributing](CONTRIBUTING.md) · [MIT licence](LICENSE)
