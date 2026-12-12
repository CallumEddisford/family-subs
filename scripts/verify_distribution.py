"""Inspect release archives and smoke-test an installed wheel outside the checkout."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tarfile
import tempfile
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist-dir", type=Path, default=ROOT / "dist")
    distribution = parser.parse_args().dist_dir.resolve()
    wheels = list(distribution.glob("*.whl"))
    archives = list(distribution.glob("*.tar.gz"))
    if len(wheels) != 1 or len(archives) != 1:
        raise SystemExit(
            "Use a clean distribution folder containing one wheel and one source archive."
        )
    wheel, source = wheels[0], archives[0]
    if "-".join(wheel.name.split("-")[:2]) != source.name.removesuffix(".tar.gz"):
        raise SystemExit("The wheel and source archive must be the same release.")
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        for asset in (
            "index.html",
            "styles.css",
            "components.css",
            "app.js",
            "combine.js",
            "ui.js",
            "language-picker.js",
            "mark.svg",
            "icons.css",
            "icons/LICENSE",
        ):
            if f"familysubs/static/{asset}" not in names:
                raise SystemExit(f"Wheel is missing {asset}")
        for asset in (ROOT / "src/familysubs").rglob("*"):
            if asset.is_file() and (
                asset.suffix in {".py", ".json"}
                or asset.is_relative_to(ROOT / "src/familysubs/static")
            ):
                name = asset.relative_to(ROOT / "src").as_posix()
                if name not in names or archive.read(name) != asset.read_bytes():
                    raise SystemExit(f"Wheel file is missing or differs: {name}")
    with tarfile.open(source) as archive:
        source_names = archive.getnames()
    for name in names + source_names:
        parts = Path(name).parts
        if any(
            part in {".local-data", "node_modules", ".git", "test-results", "playwright-report"}
            or part.startswith((".env", ".venv"))
            for part in parts
        ) or name.lower().endswith(
            (
                ".sqlite3",
                ".mkv",
                ".mp4",
                ".log",
                ".srt",
                ".vtt",
                ".key",
                ".pem",
                ".db",
                ".bak",
                ".pyc",
                ".ds_store",
            )
        ):
            raise SystemExit(f"Private or generated content in distribution: {name}")
    for required in (
        "README.md",
        "LICENSE",
        "CONTRIBUTING.md",
        "SECURITY.md",
        "CODE_OF_CONDUCT.md",
        "docs/images/banner.svg",
        "docs/images/library.png",
        "run.py",
        "constraints.txt",
        "compose.yaml",
        "scripts/verify_distribution.py",
        "tests/browser/journeys.spec.js",
    ):
        if not any(name.endswith("/" + required) for name in source_names):
            raise SystemExit(f"Source archive is missing {required}")
    with tempfile.TemporaryDirectory(prefix="familysubs-wheel-") as directory:
        temp = Path(directory)
        environment = temp / "venv"
        venv.create(environment, with_pip=True)
        python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        env = {
            key: value
            for key, value in os.environ.items()
            if key not in {"PYTHONPATH", "PYTHONHOME"}
        }
        subprocess.run(
            [str(python), "-m", "pip", "install", "--upgrade", "pip"],
            check=True,
            cwd=temp,
            env=env,
        )
        # Exercise the documented first-run command from the actual source archive,
        # including paths with spaces and an offline restart of the same install.
        checkout = temp / "source checkout"
        with tarfile.open(source) as archive:
            archive.extractall(checkout, filter="data")
        project = next(checkout.iterdir())
        subprocess.run(
            [sys.executable, str(project / "run.py"), "--version"],
            check=True,
            cwd=temp,
            env=env,
        )
        restart = subprocess.run(
            [sys.executable, str(project / "run.py"), "--version"],
            check=True,
            cwd=temp,
            env={**env, "PIP_NO_INDEX": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"},
            capture_output=True,
            text=True,
        )
        if not restart.stdout.startswith("Family Subs ") or "Installing" in restart.stdout:
            raise SystemExit("The source launcher attempted to reinstall on its second launch.")
        subprocess.run(
            [str(python), "-m", "pip", "install", "-c", str(ROOT / "constraints.txt"), str(wheel)],
            check=True,
            cwd=temp,
            env=env,
        )
        subprocess.run(
            [str(python), "-m", "familysubs", "--version"], check=True, cwd=temp, env=env
        )
        # Use a real local HTTP server: catches missing static files and installed imports.
        subprocess.run(
            [str(python), str(ROOT / "scripts" / "wheel_smoke.py"), str(temp / "state")],
            check=True,
            cwd=temp,
            env=env,
        )
    print(
        f"Verified {wheel.name} and {source.name}; installed HTTP app, first-run launcher and offline restart passed."
    )


if __name__ == "__main__":
    main()
