"""Release regressions: installations, mapped libraries and safe queue behavior."""

import concurrent.futures
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from familysubs import catalog
from familysubs.config import PathMapping, Settings
from familysubs.db import Store
from familysubs.engine import Engine
from familysubs.paths import local_media_path, plex_media_path
from familysubs.runtime import InstanceLock


def test_instance_lease_blocks_a_second_process_and_releases(tmp_path):
    code = "from familysubs.runtime import InstanceLock; import sys; InstanceLock(sys.argv[1]).__enter__()"
    environment = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}

    def attempt():
        return subprocess.run(
            [sys.executable, "-c", code, str(tmp_path)], env=environment, capture_output=True
        )

    with InstanceLock(tmp_path):
        assert attempt().returncode != 0
    assert attempt().returncode == 0


def test_paths_use_longest_component_match_and_round_trip(tmp_path):
    mappings = [
        PathMapping(plex="/volume/media", local=str(tmp_path / "all")),
        PathMapping(plex="/volume/media/TV", local=str(tmp_path / "tv")),
    ]
    assert local_media_path("/volume/media/TV/Show/E1.mkv", mappings) == tmp_path / "tv/Show/E1.mkv"
    assert plex_media_path(tmp_path / "tv/Show/E1.mkv", mappings) == "/volume/media/TV/Show/E1.mkv"
    assert local_media_path("/volume/media2/a.mkv", mappings) != tmp_path / "all/a.mkv"
    with pytest.raises(ValueError):
        local_media_path("/volume/media/../private.txt", mappings)


def test_windows_plex_paths_map_on_any_host(tmp_path):
    mappings = [PathMapping(plex=r"D:\Media", local=str(tmp_path))]
    assert local_media_path(r"d:\media\Show\Ep.mkv", mappings) == tmp_path / "Show/Ep.mkv"
    assert plex_media_path(tmp_path / "Show/Ep.mkv", mappings) == r"D:\Media\Show\Ep.mkv"


def test_roots_are_normalized_deduplicated_and_absolute(tmp_path):
    assert Settings(roots=[str(tmp_path), str(tmp_path / ".")]).roots == [str(tmp_path)]
    with pytest.raises(ValidationError):
        Settings(roots=["relative/path"])
    with pytest.raises(ValidationError):
        Settings(path_mappings=[{"plex": "relative", "local": str(tmp_path)}])


def test_missing_mount_preserves_previous_catalogue(tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    (media / "Film.mkv").write_bytes(b"test")
    store = Store(tmp_path / "state")
    store.set("settings", Settings(roots=[str(media)], stable_seconds=0).model_dump())
    engine = Engine(store)
    engine.scan()
    media.rename(tmp_path / "unmounted")
    engine.scan()
    assert catalog.browse(store)["total"] == 1
    assert engine.scan_errors


def test_parallel_enqueue_creates_only_one_job(tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    (media / "Film.mkv").write_bytes(b"test")
    store = Store(tmp_path / "state")
    store.set("settings", Settings(roots=[str(media)], stable_seconds=0).model_dump())
    engine = Engine(store)
    engine.scan()
    item = store.rows("SELECT id FROM items")[0]["id"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: engine.enqueue(item), range(12)))
    assert sum(results) == 1
    assert len(store.rows("SELECT * FROM jobs")) == 1


def test_catalogue_status_follows_selected_language_pair(tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    (media / "Film.mkv").write_bytes(b"test")
    store = Store(tmp_path / "state")
    settings = Settings(roots=[str(media)], stable_seconds=0)
    store.set("settings", settings.model_dump())
    engine = Engine(store)
    engine.scan()
    engine.enqueue(store.rows("SELECT id FROM items")[0]["id"])
    with store.connect() as db:
        db.execute("UPDATE jobs SET state='done'")
    assert catalog.browse(store)["entries"][0]["state"] == "done"
    settings.top_language = "fr"
    store.set("settings", settings.model_dump())
    assert catalog.browse(store)["entries"][0]["state"] == "unprocessed"
    settings.top_language = "zh-Hant"
    store.set("settings", settings.model_dump())
    assert catalog.browse(store)["entries"][0]["state"] == "done"


def test_catalogue_publish_rolls_back_files_when_metadata_fails(tmp_path, monkeypatch):
    media = tmp_path / "media"
    media.mkdir()
    (media / "Film.mkv").write_bytes(b"test")
    store = Store(tmp_path / "state")
    store.set("settings", Settings(roots=[str(media)], stable_seconds=0).model_dump())
    engine = Engine(store)
    engine.scan()
    before = store.rows("SELECT * FROM items")
    (media / "New.mkv").write_bytes(b"new")

    def broken(*args, **kwargs):
        raise RuntimeError("Failed metadata transaction")

    monkeypatch.setattr("familysubs.engine.save_snapshot", broken)
    with pytest.raises(RuntimeError):
        engine.scan()
    assert store.rows("SELECT * FROM items") == before
    assert catalog.browse(store)["total"] == 1


def test_backup_is_consistent_private_and_never_overwrites(tmp_path):
    store = Store(tmp_path / "state")
    store.set("example", {"value": 7})
    backup = store.backup(tmp_path / "backup.sqlite3")
    import sqlite3

    with sqlite3.connect(backup) as db:
        assert (
            db.execute("SELECT value FROM kv WHERE key='example'").fetchone()[0] == '{"value": 7}'
        )
    if os.name != "nt":
        assert backup.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        store.backup(backup)


def test_external_tool_output_is_bounded():
    from familysubs.subtitles import SubtitleError, run_tool

    with pytest.raises(SubtitleError, match="size limit"):
        run_tool([sys.executable, "-c", 'print("x" * 2048)'], timeout=5, max_bytes=1024)


def test_external_tool_timeout_stops_process():
    from familysubs.subtitles import run_tool

    with pytest.raises(subprocess.TimeoutExpired):
        run_tool([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.1)


def test_release_version_and_documented_language_count_match_the_app():
    import tomllib

    from familysubs import __version__
    from familysubs.languages import LANGUAGES

    root = Path(__file__).resolve().parents[1]
    metadata = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    assert metadata["project"]["version"] == __version__
    assert f"## {__version__}" in (root / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"{len(LANGUAGES)} language choices" in (root / "README.md").read_text(encoding="utf-8")


def test_public_documentation_links_and_image_inventory():
    """Catch broken local help links and obsolete shipped screenshots."""
    import re
    from urllib.parse import unquote, urlsplit

    root = Path(__file__).resolve().parents[1]
    images = set()
    documents = [*root.glob("*.md"), *root.joinpath("docs").rglob("*.md")]
    for document in documents:
        text = document.read_text(encoding="utf-8")
        links = re.findall(r"\]\(([^\s)]+)(?:\s+[^)]*)?\)", text)
        links += re.findall(r'(?:href|src)="([^"]+)"', text)
        for link in links:
            parsed = urlsplit(link)
            if parsed.scheme or not parsed.path:
                continue
            target = (document.parent / unquote(parsed.path)).resolve()
            assert target.is_relative_to(root), f"Private path in {document.name}: {link}"
            assert target.exists(), f"Broken link in {document.name}: {link}"
            if target.parent == root / "docs/images":
                images.add(target)
    assert images == set(root.joinpath("docs/images").iterdir()), (
        "Remove unreferenced documentation images"
    )


def test_browser_fixture_refuses_to_delete_existing_files(tmp_path):
    sentinel = tmp_path / "keep.txt"
    sentinel.write_text("existing user data", encoding="utf-8")
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(root / "tests/browser/server.py")],
        env={**os.environ, "PYTHONPATH": str(root / "src"), "FAMILYSUBS_TEST_ROOT": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0
    assert "existing files were left untouched" in result.stderr
    assert sentinel.read_text(encoding="utf-8") == "existing user data"
    assert list(tmp_path.iterdir()) == [sentinel]


def test_source_launcher_rejects_an_unsupported_python_before_installing(monkeypatch):
    import importlib.util

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("launcher", root / "run.py")
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    with monkeypatch.context() as context:
        context.setattr(launcher.sys, "version_info", (3, 10, 22))
        with pytest.raises(SystemExit, match="Python 3.11 or newer"):
            launcher.main()


def test_source_launcher_explains_how_to_replace_an_old_environment(tmp_path, monkeypatch):
    import importlib.util

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("launcher", root / "run.py")
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    monkeypatch.setattr(launcher, "__file__", str(tmp_path / "run.py"))
    executable = tmp_path / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    executable.parent.mkdir(parents=True)
    executable.touch()
    monkeypatch.setattr(
        launcher.subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args, 1)
    )
    with pytest.raises(SystemExit, match="rename the .venv folder"):
        launcher.main()
    assert executable.exists()
