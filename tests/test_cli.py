import os
import socket
import sqlite3

import pytest

from familysubs.cli import check_port


@pytest.mark.parametrize(
    ("host", "address"),
    [("0.0.0.0", "127.0.0.1"), ("::", "[::1]"), ("::1", "[::1]")],
)
def test_setup_link_uses_the_listening_address_family(tmp_path, monkeypatch, capsys, host, address):
    from familysubs import cli

    monkeypatch.setattr(
        "sys.argv", ["familysubs", "--data-dir", str(tmp_path), "--no-browser", "--host", host]
    )
    monkeypatch.setattr(cli, "check_port", lambda *args: None)
    monkeypatch.setattr(cli.uvicorn, "run", lambda *args, **kwargs: None)
    cli.main()
    message = capsys.readouterr().out
    assert f"http://{address}:8787/#setup=" in message
    assert ("LAN access enabled" in message) == (host in {"0.0.0.0", "::"})


def test_port_probe_rejects_an_active_listener():
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with pytest.raises(OSError):
            check_port("127.0.0.1", listener.getsockname()[1])


@pytest.mark.skipif(os.name == "nt", reason="POSIX TIME_WAIT restart regression")
def test_port_probe_allows_restart_after_recent_connection():
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        with socket.create_connection(("127.0.0.1", port)) as client:
            connection, _ = listener.accept()
            connection.close()
            assert client.recv(1) == b""
    check_port("127.0.0.1", port)


@pytest.mark.parametrize("failure", [PermissionError, sqlite3.OperationalError])
def test_startup_storage_failures_offer_recovery_without_a_traceback(
    tmp_path, monkeypatch, capsys, failure
):
    from familysubs import cli

    monkeypatch.setattr("sys.argv", ["familysubs", "--data-dir", str(tmp_path), "--no-browser"])
    monkeypatch.setattr(cli, "check_port", lambda *args: None)

    def fail(*args, **kwargs):
        raise failure("synthetic storage failure")

    monkeypatch.setattr(cli, "Store", fail)
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "Could not open the Family Subs data folder" in message
    assert "--data-dir" in message
    assert "Traceback" not in message
