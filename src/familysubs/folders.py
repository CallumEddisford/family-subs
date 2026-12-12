"""Authenticated, server-side folder selection and storage checks."""

from __future__ import annotations

import os
from itertools import islice
from pathlib import Path

from .engine import check_output_folder, file_error_message
from .subtitles import SubtitleError


def folder_path(value):
    try:
        if not value.strip() or "\0" in value:
            raise ValueError
        path = Path(value.strip()).expanduser()
        if not path.is_absolute():
            raise ValueError
        return path.resolve()
    except (ValueError, OSError, RuntimeError) as exc:
        raise SubtitleError(
            "Choose an absolute folder path on the device running Family Subs."
        ) from exc


def folder_message(error):
    if isinstance(error, (FileNotFoundError, NotADirectoryError)):
        return "Folder not found. Check the path and that the drive is connected."
    return file_error_message(error, saving=True)


def browse_folders(value=""):
    path = folder_path(value) if value else Path.home()
    try:
        # Bound directory reads and output; users can enter a path directly in a large folder.
        with os.scandir(path) as entries:
            batch = list(islice(entries, 2001))
        children = []
        for entry in batch[:2000]:
            try:
                if not entry.name.startswith((".", "@")) and entry.is_dir(follow_symlinks=False):
                    children.append({"name": entry.name, "path": entry.path})
            except OSError:
                continue
        return {
            "path": str(path),
            "parent": str(path.parent) if path.parent != path else None,
            "folders": sorted(children, key=lambda entry: entry["name"].casefold()),
            "truncated": len(batch) > 2000,
        }
    except PermissionError as exc:
        raise SubtitleError(
            "Cannot open this folder. Choose a folder this account can read."
        ) from exc
    except OSError as exc:
        raise SubtitleError(folder_message(exc)) from exc


def check_folder(value):
    path = folder_path(value)
    try:
        with os.scandir(path) as entries:
            next(entries, None)
    except PermissionError as exc:
        raise SubtitleError(
            "Cannot read this folder. Give the account running Family Subs read access."
        ) from exc
    except OSError as exc:
        raise SubtitleError(folder_message(exc)) from exc
    try:
        check_output_folder(path)
    except OSError as exc:
        raise SubtitleError(folder_message(exc)) from exc
    return {"path": str(path), "ok": True, "message": "Folder readable · subtitle saving checked"}
