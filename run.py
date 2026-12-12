"""Start a source checkout using an isolated environment on macOS, Windows or Linux."""

import hashlib
import os
import subprocess
import sys
import venv
from pathlib import Path


def main():
    if sys.version_info < (3, 11):
        raise SystemExit(
            "Family Subs needs Python 3.11 or newer. Update Python, then run this command again."
        )
    root = Path(__file__).resolve().parent
    environment = root / ".venv"
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        print("Preparing Family Subs…", flush=True)
        try:
            venv.create(environment, with_pip=True)
        except (subprocess.CalledProcessError, SystemExit) as exc:
            hint = (
                "On Linux, install python3-venv for your Python version. "
                if sys.platform.startswith("linux")
                else ""
            )
            raise SystemExit(
                "Could not prepare Python. "
                + hint
                + "Check that this folder is writable, then run the same command again."
            ) from exc
    compatible = subprocess.run(
        [str(python), "-c", "import sys; sys.exit(sys.version_info < (3, 11))"],
        capture_output=True,
    )
    if compatible.returncode:
        raise SystemExit(
            "The existing .venv uses an older or unavailable Python. Stop Family Subs, rename the "
            ".venv folder, then run this command with Python 3.11 or newer. Your saved settings "
            "and subtitles are stored separately."
        )
    constraints = root / "constraints.txt"
    manifest = hashlib.sha256(
        (root / "pyproject.toml").read_bytes() + constraints.read_bytes()
    ).hexdigest()
    stamp = environment / "familysubs-install-version"
    if not stamp.exists() or stamp.read_text() != manifest:
        print("Installing Family Subs. This may take a few minutes…", flush=True)
        # Recover when an interrupted first launch created Python without pip.
        pip = [str(python), "-m", "pip"]
        if subprocess.run([*pip, "--version"], capture_output=True).returncode:
            subprocess.run([str(python), "-m", "ensurepip", "--upgrade"], check=True)
        subprocess.run(
            [
                *pip,
                "install",
                "--quiet",
                "--disable-pip-version-check",
                "-c",
                str(constraints),
                str(root),
            ],
            check=True,
        )
        stamp.write_text(manifest)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root / "src")
    return subprocess.call([str(python), "-m", "familysubs", *sys.argv[1:]], env=env)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        pass
    except subprocess.CalledProcessError:
        raise SystemExit(
            "Installation failed. Check the error above and your network connection."
        ) from None
    except OSError as error:
        raise SystemExit(f"Could not start Family Subs: {error}") from None
