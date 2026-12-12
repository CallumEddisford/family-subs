# Release checklist

1. Update the version in `pyproject.toml` and `src/familysubs/__init__.py` together with the [changelog](../CHANGELOG.md).
2. Run the [development checks](../CONTRIBUTING.md#check-a-change) and [package checks](../CONTRIBUTING.md#package-and-dependency-checks). Use an empty distribution folder. Verify that the source launcher, offline restart and installed wheel pass.
3. Regenerate screenshots if the interface changed. Inspect them for personal paths, titles and credentials. Check `git status --short` and the release diff, including new files.
4. Run the container check below. Test the intended NAS folder permissions separately.
5. Install from a clean download. Combine two files, connect one video folder and create, preview and play the result. Check keyboard navigation, a narrow viewport and a mixed-direction language pair.
6. Verify the hosted checks on Linux, macOS and Windows, including the three browser engines. Mock services cover request and response handling. Record any separate live Plex or provider checks and their limits.
7. Confirm the public project links, licence notices and [private reporting route](../SECURITY.md). Publish only the verified commit and matching artifacts. Keep the previous release and a matching backup for rollback.

## Container check

Run from the repository root on a Docker host.

```sh
docker build -t familysubs:check .
docker run --rm --network none --mount type=bind,source="$PWD/scripts",target=/checks,readonly --entrypoint python familysubs:check /checks/container_smoke.py
```

The check starts the installed command without root privileges, creates a synthetic video with embedded text, checks the saved bilingual track, then restarts and shuts down the service.
