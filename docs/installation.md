# Installation and recovery

## Start from a download

Install [Python](https://www.python.org/downloads/) 3.11 or newer, unzip the project and open a terminal in the folder with `run.py`. Run `python3 run.py` on macOS or Linux, or `py -3 run.py` on Windows. The first launch installs the app in that folder and opens a one-time password setup link. Keep the terminal open. Stop with **Ctrl+C**.

For two existing subtitle files, choose **Combine files** after signing in. Skip the media folder steps unless you want a library.

## Native package

For a managed installation you can create your own environment and install the command directly.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -c constraints.txt .
.venv/bin/familysubs --no-browser
```

Windows uses `.venv\Scripts\python.exe` and `.venv\Scripts\familysubs.exe`. The source launcher handles those paths automatically. Tested runtime versions are recorded in `constraints.txt`. Use the latest patch release of a supported Python version.

Use one service process, not multiple Uvicorn workers. A data-directory lease rejects a second installation process even if it uses a different port. The CLI also checks port availability before changing setup credentials. `--host ::1` supports IPv6 loopback; `--host 0.0.0.0` enables IPv4 LAN access.

## Choose a media folder

In Settings, choose **Browse folders**, open your media folder and select **Use this folder**. This browses the device running Family Subs, not the device displaying the dashboard. Docker users should choose the mounted path, such as `/media`; Windows users can enter a drive or UNC path in Folder location. You can also paste paths directly, one per line, and choose **Check folders**.

New folders must exist, be readable and support safe subtitle saving before settings are saved. Checks create and remove small temporary files, including a hard link; existing media is untouched. An empty folder is allowed. The check covers the selected folder, not every file or subfolder: each job checks its own destination before downloading or translating. Existing offline folders do not prevent changing other settings or removing the folder.

If a drive or share does not support hard links, use compatible storage or change the share configuration before trying again. Family Subs reports this before starting provider work; it does not fall back to a save method that could overwrite a subtitle.

The [Linux service example](../deploy/familysubs.service) uses the installed command. Adjust its paths and user before starting it.

## Data

Family Subs stores settings and history in your user data folder.

- macOS: `~/Library/Application Support/FamilySubs`
- Windows: your user's local application data folder
- Linux: `~/.local/share/FamilySubs`

Override with `--data-dir PATH` or `FAMILYSUBS_DATA_DIR`. The startup output shows the actual location. Keep this directory on a local filesystem that supports SQLite locking; mount media separately. The database contains credentials, sessions, job history and translation caches. Poster thumbnails can be rebuilt.

The service account needs read access to media and write access to the media folders, data directory and temporary directory. Atomic output publication uses hard links in the media folder. Filesystems without hard-link support fail safely rather than risking overwriting an existing file. The Docker example's UID/GID must own or have access to its data volume as well as media.

## Back up

The backup command works while the service is running and creates a consistent SQLite snapshot:

```sh
python3 run.py --data-dir /path/to/data --backup /path/to/backups/familysubs-before-upgrade.sqlite3
```

The destination must not already exist. Treat the backup as sensitive; it includes saved tokens and password hashes. POSIX backup permissions are restricted to its owner. Back up generated SRT files with your media separately.

## Upgrade

1. Back up the database and note the installed version.
2. Stop the service. Shutdown finishes the current network/tool call, then stops before the next processing stage. Allow up to 210 seconds for a slow extraction or provider call. A forced stop can leave a job marked running; startup marks it interrupted for manual review.
3. Replace the application source or install the new wheel into the same virtual environment. Keep the data directory and service account.
4. Run the launcher again, or restart your service. Check the version, library count and Settings. The first sync refreshes metadata.

The source launcher detects changes to the package manifest and runtime constraints. Docker users rebuild and recreate the container while retaining the data volume. `docker compose down -v` deletes that volume and is not an upgrade command.

## Restore or roll back

Stop Family Subs. Keep the current database as a separate backup. Restore the snapshot as `familysubs.sqlite3` in the data directory, remove only the stopped database's stale `-wal` and `-shm` companion files, and restore the service account's ownership. Install the matching application release and restart. Never replace a database while the service is running. If rolling back across a schema change, restore its matching snapshot as well.

A restore can make files created since the backup appear unprocessed. Existing output is still protected from replacement. Move an output aside yourself only when you intentionally want to regenerate it.

## Reset the dashboard password

Stop the service and use its exact data directory:

```sh
python3 run.py --data-dir /path/to/data --reset-password
```

The CLI invalidates sessions and prints a new one-time setup link. Local filesystem access is required; there is no remote reset endpoint.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Titles visible but files unavailable | Media folders, Plex path mappings, share mounts, permissions and file-copy wait time |
| Old library after a failed sync | Check the sync error; the last successful catalogue is intentionally retained |
| FFmpeg is installed but cannot start | Repair the FFmpeg/FFprobe installation or set working executable paths in Advanced settings. The tool status checks actual execution, not just PATH presence. SRT and WebVTT pairing still works. |
| Missing subtitles | SRT or WebVTT language suffix, FFmpeg installation, download provider or translation configuration |
| Output already exists | The file is protected. Preview the previous result or move it aside before retrying |
| Queue not moving | Activity pause state, service status, free disk space and data-directory access |
| Wrong language status after changing settings | Status follows the currently selected pair; Activity retains every pair's history |
| Translation HTTP error | Saved endpoint, model, key and provider quota; response bodies are not exposed because they may contain secrets |
| Port unavailable | Another service is listening; choose another port or stop that process |
| Data directory already in use | Stop the other Family Subs process; do not delete its lock file |

## Docker and NAS

Create a file called `.env` next to [compose.yaml](../compose.yaml) for settings you want to keep. Replace the example folder with your existing media folder on the host.

```dotenv
MEDIA_DIR=/volume1/Movies
FAMILYSUBS_USER=1000:1000
```

Use the user and group that can read your videos and write subtitles. On Linux, `id` shows their numbers. The default image user is `1000:1000`. The data volume must also be writable by this account.

Run `docker compose up -d --build` and then `docker compose logs familysubs`. In the setup link, replace `127.0.0.1` with the NAS hostname or IP. In Settings choose **/media**, the folder as seen inside the container. Compose exposes port 8787 on the host. Use only on a trusted network.

If the data volume needs a different owner, stop the service and run this once, replacing `1000:1000` with the same values used in Compose:

```sh
docker compose run --rm --user root --cap-add CHOWN --cap-add DAC_OVERRIDE --entrypoint sh familysubs -c 'chown -R 1000:1000 /data'
docker compose up -d
```

This changes only the application data volume. Media permissions are managed on the host. The container runs without root, includes FFmpeg/FFprobe, and retains settings and history in its named data volume. Rebuild the image to upgrade; keep the volume.

## When Plex uses different folder paths

If Plex reports `/volume1/Media` and Family Subs sees `/media`, open **Settings → Plex → When Plex uses different folder names**. Enter the two paths, then add `/media` to **Media folders**. Test the connection and save.

Mappings translate folder names; they do not mount a network share or grant access. The same approach works with Plex on another computer and media mounted locally. **Use these folders** applies saved mappings to Plex's folder suggestions.

## First-launch problems

- **Python command not found:** install Python 3.11 or newer. Windows usually provides the `py -3` command.
- **Virtual environment cannot be created on Linux:** install your distribution's `python3-venv` package, then run the launcher again.
- **Dependency installation fails:** check the reported error and network connection, then rerun the same command. The launcher only records a completed installation.
- **Browser does not open:** copy the complete setup link from the terminal. Use `--no-browser` on a server or NAS.
- **Embedded subtitles cannot be read:** install both FFmpeg and FFprobe from your system package manager or [FFmpeg's download page](https://ffmpeg.org/download.html), then restart or set their locations in Advanced settings. Separate SRT files still work.

## Updating an older Python installation

Family Subs now requires Python 3.11 or newer. Python 3.10 [no longer receives upstream security fixes](https://devguide.python.org/versions/). Use a current patch release; Docker users get the image's Python when rebuilding.

For a source installation, stop Family Subs and install the newer Python. If the launcher reports an older `.venv`, rename that folder to `.venv-old`, then run `python3 run.py` (Windows: `py -3 run.py`) with the new Python. The launcher creates a fresh environment. Keep your data directory and media folders; they contain your settings, history and subtitles.
