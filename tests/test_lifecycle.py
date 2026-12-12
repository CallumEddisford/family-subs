"""Exercise the actual CLI and HTTP server across crashes, backup and account recovery."""

import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx


def until(check, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (httpx.TransportError, KeyError):
            pass
        time.sleep(0.05)
    raise AssertionError("Service did not reach the expected state")


def test_real_cli_crash_queue_backup_and_password_recovery(tmp_path):
    state = tmp_path / "state"
    media = tmp_path / "media"
    media.mkdir()
    for name in ("First", "Second"):
        (media / f"{name}.mkv").write_bytes(b"synthetic media with local subtitles")
        for language, text in (("en", "Hello there."), ("zh-TW", "你好。")):
            (media / f"{name}.{language}.srt").write_text(
                f"1\n00:00:01,000 --> 00:00:03,000\n{text}\n", encoding="utf8"
            )
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    command = [sys.executable, "-m", "familysubs", "--data-dir", str(state)]
    client = httpx.Client(
        base_url=f"http://127.0.0.1:{port}",
        headers={"X-FamilySubs": "1"},
        trust_env=False,
        timeout=5,
    )

    @contextmanager
    def server(*extra):
        with (tmp_path / "server.log").open("w+", encoding="utf8") as log:
            process = subprocess.Popen(
                [*command, "--port", str(port), "--no-browser", *extra],
                env=env,
                stdout=log,
                stderr=log,
            )
            try:
                until(lambda: client.get("/api/status").status_code == 200)
                log.seek(0)
                match = re.search(r"#setup=([\w-]+)", log.read())
                yield process, match[1] if match else ""
            finally:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise AssertionError("Service did not stop within 15 seconds") from None

    try:
        with server() as (process, token):
            assert token
            assert (
                client.post(
                    "/api/setup", json={"password": "synthetic-password", "setup_token": token}
                ).status_code
                == 200
            )
            assert (
                client.put(
                    "/api/settings",
                    json={"roots": [str(media)], "stable_seconds": 0, "paused": True},
                ).status_code
                == 200
            )
            items = until(lambda: client.get("/api/items").json()["items"])
            assert len(items) == 2
            for item in items:
                assert client.post(f"/api/items/{item['id']}/queue", json={}).json()["queued"]
            # Persisted in-flight state emulates a process dying between a worker claim and completion.
            with sqlite3.connect(state / "familysubs.sqlite3") as db:
                db.execute("UPDATE jobs SET state='running' WHERE id=1")
            backup = tmp_path / "backup.sqlite3"
            result = subprocess.run(
                [*command, "--backup", str(backup)], env=env, capture_output=True, timeout=20
            )
            assert result.returncode == 0, result.stderr
            with sqlite3.connect(backup) as db:
                assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 2
            result = subprocess.run(
                [*command, "--backup", str(backup)], env=env, capture_output=True, timeout=20
            )
            assert result.returncode != 0
            process.kill()
            process.wait(timeout=5)
        with server() as (_, token):
            assert not token
            assert client.get("/api/status").json()["authenticated"]
            jobs = client.get("/api/jobs").json()["jobs"]
            assert {job["id"]: job["state"] for job in jobs} == {1: "failed", 2: "queued"}
            assert client.post("/api/jobs/1/retry").json()["queued"]
            assert client.put("/api/settings", json={"paused": False}).status_code == 200
            until(
                lambda: (
                    sum(job["state"] == "done" for job in client.get("/api/jobs").json()["jobs"])
                    == 2
                )
            )
            assert len(list(media.glob("*.mul.srt"))) == 2
        with server("--reset-password") as (_, token):
            assert token
            assert client.get("/api/settings").status_code == 401
            assert (
                client.post(
                    "/api/setup", json={"password": "new-synthetic-password", "setup_token": token}
                ).status_code
                == 200
            )
            assert client.get("/api/settings").json()["settings"]["roots"] == [str(media.resolve())]
            assert (
                sum(job["state"] == "done" for job in client.get("/api/jobs").json()["jobs"]) == 2
            )
            assert len(list(media.glob("*.mul.srt"))) == 2
    finally:
        client.close()
