"""Report storage failures accurately and avoid spending quota before a failed save."""

import errno
import logging

import pytest

from familysubs.config import Settings
from familysubs.db import Store
from familysubs.engine import Engine, check_output_folder, file_error_message


def test_folder_check_leaves_no_files(tmp_path):
    check_output_folder(tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("number", [errno.ENOSYS, errno.EPERM, errno.ENOSPC])
def test_publication_probe_cleans_up_when_linking_fails(tmp_path, monkeypatch, number):
    def unsupported(*args):
        raise OSError(number, "synthetic failure")

    monkeypatch.setattr("familysubs.engine.os.link", unsupported)
    with pytest.raises(OSError) as error:
        check_output_folder(tmp_path)
    assert error.value.errno == number
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "number,saving,expected",
    [
        (errno.EACCES, True, "cannot save subtitles in its folder"),
        (errno.EACCES, False, "cannot open this video"),
        (errno.EPERM, True, "permission to create files"),
        (errno.ENOSPC, True, "not enough space"),
        *([(errno.EDQUOT, True, "storage limit")] if hasattr(errno, "EDQUOT") else []),
        (errno.EROFS, True, "allows reading only"),
        (errno.ENOENT, False, "no longer available"),
        (errno.ENOSYS, True, "hard links"),
        *([(errno.ENOTSUP, True, "hard links")] if hasattr(errno, "ENOTSUP") else []),
        (errno.EIO, True, "could not finish saving"),
        (errno.EIO, False, "could not be accessed"),
    ],
)
def test_file_error_explains_the_actual_problem_without_raw_details(number, saving, expected):
    message = file_error_message(
        OSError(number, "private provider value", "/private/source"), saving
    )
    assert expected in message
    assert "private" not in message


def test_windows_quota_code_is_recognised_despite_its_socket_alias(monkeypatch):
    monkeypatch.setattr(errno, "EDQUOT", 10069, raising=False)
    monkeypatch.setitem(errno.errorcode, 10069, "WSAEDQUOT")
    assert "storage limit" in file_error_message(OSError(10069, ""), True)


def test_unavailable_platform_error_codes_do_not_hide_a_storage_problem(monkeypatch):
    for name in ("ENOTSUP", "EOPNOTSUPP", "EDQUOT"):
        monkeypatch.delattr(errno, name, raising=False)
    assert "not enough space" in file_error_message(OSError(errno.ENOSPC, ""), True)
    assert "no longer available" in file_error_message(OSError(errno.ENOENT, ""), False)
    assert "could not finish saving" in file_error_message(OSError(), True)


@pytest.mark.parametrize("number", [errno.EACCES, errno.ENOSYS])
def test_folder_denied_fails_before_sources_or_providers(tmp_path, monkeypatch, caplog, number):
    media = tmp_path / "media"
    media.mkdir()
    (media / "Film.mkv").write_bytes(b"placeholder")
    store = Store(tmp_path / "state")
    store.set("settings", Settings(roots=[str(media)], stable_seconds=0).model_dump())
    engine = Engine(store)
    engine.scan()
    engine.enqueue(store.rows("SELECT id FROM items")[0]["id"])
    job = store.rows("SELECT j.*,i.path FROM jobs j JOIN items i ON i.id=j.item_id")[0]

    def denied(*args):
        raise OSError(number, "sensitive details")

    def unexpected(*args, **kwargs):
        pytest.fail("Sources must not be read or downloaded without output access")

    monkeypatch.setattr("familysubs.engine.os.link", denied)
    monkeypatch.setattr("familysubs.engine.find_sidecars", unexpected)
    monkeypatch.setattr("familysubs.engine.download_subtitle", unexpected)
    monkeypatch.setattr("familysubs.engine.translate", unexpected)
    with caplog.at_level(logging.WARNING, logger="familysubs"):
        engine.process(job)
    result = store.rows("SELECT * FROM jobs")[0]
    assert result["state"] == "failed"
    assert result["progress"] == 2
    assert (
        "hard links" if number == errno.ENOSYS else "cannot save subtitles in its folder"
    ) in result["message"]
    assert not result["output"]
    assert "Checking folder access" in caplog.text
    assert f"errno={number}" in caplog.text
    assert "sensitive" not in caplog.text
