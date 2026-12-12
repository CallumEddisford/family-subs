from __future__ import annotations

import argparse
import os
import secrets
import socket
import sqlite3
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn
from platformdirs import user_data_dir

from . import __version__
from .app import create_app, digest
from .db import Store
from .runtime import InstanceLock


def check_port(host, port):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        # POSIX retains recently closed connections in TIME_WAIT after a restart.
        # Windows instead needs exclusive binding to reject an existing listener.
        if os.name == "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind((host, port))


def main():
    parser = argparse.ArgumentParser(description="Family Subs — two subtitle languages in one file")
    parser.add_argument(
        "--host", default="127.0.0.1", help="Use 0.0.0.0 to allow connections from your LAN"
    )
    parser.add_argument("--version", action="version", version=f"Family Subs {__version__}")
    parser.add_argument("--port", default=8787, type=int)
    parser.add_argument(
        "--data-dir",
        default=os.environ.get("FAMILYSUBS_DATA_DIR", user_data_dir("FamilySubs", appauthor=False)),
    )
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument(
        "--reset-password",
        action="store_true",
        help="Clear login and issue a new setup link (stop the server first)",
    )
    parser.add_argument(
        "--backup",
        metavar="FILE",
        help="Save a consistent SQLite backup and exit; the service may stay running",
    )
    args = parser.parse_args()
    directory = Path(args.data_dir).expanduser().resolve()
    if args.backup:
        if args.reset_password:
            parser.error("Use --backup separately from --reset-password")
        if not (directory / "familysubs.sqlite3").is_file():
            parser.error("No installation database exists in this data directory")
        try:
            result = Store(directory).backup(Path(args.backup))
        except (OSError, sqlite3.Error):
            parser.error(
                "Could not create backup. Choose a writable path that does not already exist."
            )
        print(f"Backup saved: {result}")
        return
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535")
    # Keep one service per port and fail before changing setup credentials.
    try:
        check_port(args.host, args.port)
    except OSError:
        parser.error(f"Port {args.port} is unavailable. Is Family Subs already running?")
    try:
        with InstanceLock(directory):
            serve(args, directory)
    except RuntimeError as exc:
        parser.error(str(exc))
    except (OSError, sqlite3.Error):
        parser.error(
            "Could not open the Family Subs data folder. Check its permissions and available space. "
            "Use --data-dir to choose another folder, or restore a backup if the saved data is damaged."
        )


def serve(args, directory):
    store = Store(directory)
    if args.reset_password:
        with store.connect() as db:
            db.execute("DELETE FROM kv WHERE key='password'")
            db.execute("DELETE FROM sessions")
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(args.host, args.host)
    address = f"[{host}]" if ":" in host else host
    url = f"http://{address}:{args.port}"
    if not store.get("password"):
        token = secrets.token_urlsafe(24)
        store.set("setup_token_hash", digest(token))
        url += "/#setup=" + token
        print("\nSet your dashboard password using this one-time setup link:", flush=True)
    print(url, flush=True)
    if args.host in {"0.0.0.0", "::"}:
        print(
            f"LAN access enabled on port {args.port}. Replace {address} with this machine's hostname or IP in the link.",
            flush=True,
        )
    print(f"Data: {directory}\nPress Ctrl+C to stop.\n", flush=True)
    if not args.no_browser:
        # Open only after the server is listening, also on slower machines.
        def open_when_ready():
            for _ in range(100):
                try:
                    with socket.create_connection((host, args.port), timeout=0.2):
                        pass
                except OSError:
                    time.sleep(0.1)
                else:
                    webbrowser.open(url)
                    return

        threading.Thread(target=open_when_ready, daemon=True).start()
    uvicorn.run(
        create_app(directory, lock_instance=False), host=args.host, port=args.port, access_log=False
    )


if __name__ == "__main__":
    main()
