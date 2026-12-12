"""Run only against the installed package; no source-directory import overrides."""

import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import uvicorn

import familysubs
from familysubs.app import create_app

assert "site-packages" in Path(familysubs.__file__).parts, familysubs.__file__
with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
server = uvicorn.Server(
    uvicorn.Config(
        create_app(sys.argv[1], start_engine=False), host="127.0.0.1", port=port, log_level="error"
    )
)
thread = threading.Thread(target=server.run)
thread.start()
try:
    deadline = time.monotonic() + 10
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("Installed server did not start")
        time.sleep(0.05)
    for path, expected in (
        ("/", b"Family Subs"),
        ("/static/mark.svg", b"<svg"),
        ("/static/icons.css", b"icon-refresh-cw"),
        ("/static/icons/refresh-cw.svg", b"@license lucide-static"),
        ("/static/icons/LICENSE", b"Lucide Icons and Contributors"),
        ("/static/app.js", b"parseRoute"),
        ("/static/combine.js", b"setupCombine"),
        ("/static/language-picker.js", b"LanguagePicker"),
        ("/api/status", b'"authenticated":false'),
    ):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as response:
            assert expected in response.read(), path
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/settings", timeout=5)
    except urllib.error.HTTPError as error:
        assert error.code == 401
    else:
        raise AssertionError("Installed dashboard data was not protected")
finally:
    server.should_exit = True
    thread.join(timeout=10)
    assert not thread.is_alive()
