"""Run inside the built image: real CLI, HTTP setup, embedded subtitles and restart."""

from __future__ import annotations

import hashlib
import http.cookiejar
import json
import os
import re
import signal
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


def main():
    assert os.geteuid() != 0, "The image must run without root privileges"
    with tempfile.TemporaryDirectory(dir="/data", prefix="beta-check-") as directory:
        root = Path(directory)
        media = root / "media"
        media.mkdir()
        sources = []
        for language, text in (("en", "Let's watch together."), ("zh", "我們一起看吧。")):
            source = root / f"input.{language}.srt"
            source.write_text(f"1\n00:00:01,000 --> 00:00:03,000\n{text}\n", encoding="utf-8")
            sources.append(source)
        video = media / "Embedded.mkv"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=32x32:d=4",
                "-i",
                str(sources[0]),
                "-i",
                str(sources[1]),
                "-map",
                "0",
                "-map",
                "1",
                "-map",
                "2",
                "-c:v",
                "ffv1",
                "-c:s",
                "srt",
                "-metadata:s:s:0",
                "language=eng",
                "-metadata:s:s:1",
                "language=chi",
                "-metadata:s:s:1",
                "title=Traditional Chinese (Taiwan)",
                str(video),
            ],
            check=True,
            timeout=30,
            capture_output=True,
        )
        original = hashlib.sha256(video.read_bytes()).digest()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )

        def request(path, body=None, method=None):
            req = urllib.request.Request(
                base + path,
                data=json.dumps(body).encode() if body is not None else None,
                headers={"Content-Type": "application/json", "X-FamilySubs": "1"},
                method=method,
            )
            with opener.open(req, timeout=5) as response:
                return json.load(response)

        def until(check):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                try:
                    result = check()
                    if result:
                        return result
                except (urllib.error.URLError, ConnectionError):
                    pass
                time.sleep(0.1)
            raise AssertionError("Container check timed out")

        command = [
            "familysubs",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--data-dir",
            str(root / "state"),
            "--no-browser",
        ]
        for attempt in range(2):
            with (root / "server.log").open("w+") as log:
                process = subprocess.Popen(command, stdout=log, stderr=log)
                try:
                    until(lambda: request("/api/status"))
                    if attempt == 0:
                        log.seek(0)
                        match = re.search(r"#setup=([\w-]+)", log.read())
                        assert match, "CLI did not issue a setup link"
                        request(
                            "/api/setup",
                            {
                                "password": "synthetic-container-password",
                                "setup_token": match[1],
                            },
                        )
                        result = request("/api/folders/check", {"path": str(media)})
                        assert result["ok"]
                        request(
                            "/api/settings", {"roots": [str(media)], "stable_seconds": 0}, "PUT"
                        )
                        items = until(lambda: request("/api/items")["items"])
                        request(f"/api/items/{items[0]['id']}/queue", {})
                        job = until(
                            lambda: next(
                                (
                                    row
                                    for row in request("/api/jobs")["jobs"]
                                    if row["state"] in {"done", "review", "failed", "blocked"}
                                ),
                                None,
                            )
                        )
                        assert job["state"] in {"done", "review"}, job["message"]
                        preview = request(f"/api/jobs/{job['id']}/preview")
                        assert "Let's watch together." in preview["cues"][0]["text"]
                        assert "我們一起看吧。" in preview["cues"][0]["text"]
                        assert hashlib.sha256(video.read_bytes()).digest() == original
                        assert not list(media.glob(".familysubs-*"))
                    else:
                        assert request("/api/status")["configured"]
                        assert request("/api/settings")["settings"]["roots"] == [str(media)]
                        assert request("/api/jobs")["jobs"][0]["output"]
                finally:
                    process.send_signal(signal.SIGINT)
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                        raise AssertionError("Container service did not stop gracefully") from None
                assert process.returncode == 0, "Container service exited unsuccessfully"
    print(
        "Container passed: non-root setup, folder storage, embedded extraction, bilingual output, restart and graceful shutdown."
    )


if __name__ == "__main__":
    main()
