![Family Subs — Watch together. Read in your language.](docs/images/banner.svg)

Family Subs combines two subtitle tracks into **one bilingual SRT**. Choose which language appears on top, preview the dialogue and watch in Plex or another player that supports SRT.

Run it on your computer or NAS. You can combine two files straight away or connect a media library to save subtitles beside each video. Your videos and original subtitles stay untouched.

## Start here

Install [Python 3.11 or newer](https://www.python.org/downloads/). Download and unzip this repository, then open a terminal in the folder containing `run.py`.

| System | Run this command |
| --- | --- |
| macOS or Linux | `python3 run.py` |
| Windows | `py -3 run.py` |

The first launch installs the app and opens a browser. **Set a password** to protect your library. If the browser stays closed, open the full setup link printed in the terminal.

Keep the terminal open while you use Family Subs. Press **Ctrl+C** to stop. Use the same command to restart. The first installation needs internet access. Pairing your own files works offline after that.

### I have two subtitle files

1. Choose **Combine files** on Overview or Library.
2. Choose an SRT or WebVTT file for each line. Swap their order or use **Adjust timing** if one starts late.
3. Select **Preview subtitles**, check the dialogue, then **Download SRT**. Open the downloaded file in your player.

This works without a video, a connected folder or any service accounts. The files go to your own Family Subs server for this preview. The server keeps no copy.

### I want to subtitle my library

1. Choose **Connect your library**. In Settings, choose the top and bottom languages.
2. Select **Browse folders**, open a media folder and choose **Use this folder**. Save to open Library.
3. Open a video and choose **Create subtitles**. Follow progress in **Activity**.
4. Choose **Preview**. If any lines need a closer look, the **Check** button takes you to them. Select the saved track in your player.

For example, a folder with English and French subtitles would contain

```text
Film.mkv
Film.en.srt
Film.fr.srt
Film.familysubs-en-fr.mul.srt    ← created by Family Subs
```

Have a file called `Film.srt`? Open **Choose languages** beside the video to tell Family Subs which language it contains. You can keep the filename.

![Family Subs library with a completed film and a TV series](docs/images/library.png)

## Finding subtitles

- **Local files** work with all 75 language choices. Search by name or language code. Set defaults or choose a different pair for one video.
- **Tracks inside videos** require FFmpeg and FFprobe. Docker includes both.
- **Downloads** from SubDL, SubSource and OpenSubtitles are optional. Availability and quotas vary by title, language and provider.
- **Translation** can fill in one missing language when a timed track is available. It sends subtitle text to your chosen service, which may charge. Translation and automatic processing start off.

Family Subs needs timed text. It cannot transcribe audio or read picture subtitles such as PGS. Check a scene at the beginning and end of the video for timing and wording. See the [user guide](docs/operation.md) for language labels, translation and troubleshooting.

<details>
<summary>See the subtitle preview and mobile library</summary>

![Bilingual preview with separate lines and an SRT download](docs/images/preview.png)

<img src="docs/images/mobile.png" alt="Family Subs library on a phone" width="390">

The examples use fictional titles and dialogue.

</details>

## Docker and NAS

Set `MEDIA_DIR` to an existing folder and run these commands in a shell on the host.

```sh
export MEDIA_DIR="/path/to/your/videos"
docker compose up -d --build
docker compose logs familysubs
```

Open the setup link from the logs. For a NAS, replace `127.0.0.1` with its hostname or IP. Choose **/media** in the app. See [Docker and NAS setup](docs/installation.md#docker-and-nas) for account permissions and how to keep the setting across restarts.

**Keep Family Subs on a trusted network.** Local settings and backups can contain unencrypted service credentials. Read [security and privacy](SECURITY.md) before enabling remote access.

## Project

[Installation, updates and recovery](docs/installation.md) · [User guide](docs/operation.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [MIT licence](LICENSE)

Family Subs is independent of Plex and subtitle providers. This is the source distribution of the 1.0.0 release candidate.
