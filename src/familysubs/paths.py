"""Translate Plex paths at the boundary; all processing uses local filesystem paths."""

from pathlib import Path, PurePosixPath, PureWindowsPath


def remote_path(value):
    return (
        PureWindowsPath(value)
        if "\\" in value or (len(value) > 1 and value[1] == ":")
        else PurePosixPath(value)
    )


def local_media_path(value, mappings):
    source = remote_path(value)
    # The most specific mapping wins. Path components prevent /media matching /media2.
    for mapping in sorted(mappings, key=lambda m: len(remote_path(m.plex).parts), reverse=True):
        base = remote_path(mapping.plex)
        if type(source) is not type(base):
            continue
        try:
            relative = source.relative_to(base)
        except ValueError:
            continue
        if ".." in relative.parts:
            raise ValueError("Plex returned a path containing parent traversal")
        return Path(mapping.local).expanduser().joinpath(*relative.parts).resolve()
    # A Windows path has no native meaning on POSIX (and vice versa).
    if not Path(value).is_absolute():
        return None
    return Path(value).expanduser().resolve()


def plex_media_path(value, mappings):
    local = Path(value).resolve()
    for mapping in sorted(mappings, key=lambda m: len(Path(m.local).parts), reverse=True):
        try:
            relative = local.relative_to(Path(mapping.local).expanduser().resolve())
        except ValueError:
            continue
        return str(remote_path(mapping.plex).joinpath(*relative.parts))
    return str(local)
