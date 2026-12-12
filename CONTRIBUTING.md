# Contributing to Family Subs

Thanks for helping make movie night more accessible across languages. Documentation, clearer user journeys, language fixes and accessibility improvements are as welcome as code.

Please read the [community expectations](CODE_OF_CONDUCT.md). For a bug, use the issue template with reproducible steps, expected/actual behavior, app version and platform. Propose larger changes in an issue before investing in a large implementation. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## Set up

Use Python 3.11+ and Node.js 22.12+ for development. Users do not need Node to run the app.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -c constraints.txt -e '.[test]'
npm ci
npx playwright install chromium
.venv/bin/python -m familysubs --data-dir .local-data/development
```

On Windows, use `py -3` to create the environment and replace `.venv/bin/python` with `.venv\Scripts\python.exe`. The launcher handles platform paths automatically. Choose your own feature-branch name; this repository uses `main` as its primary branch.

The development installation is editable. Python tests explicitly import `src/` so a previously installed wheel cannot hide source changes. Keep test and development data separate from your usual installation.

## Check a change

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check src tests scripts run.py
.venv/bin/python -m ruff format --check src tests scripts run.py
npm run check
npm test
npm run test:browser
```

Format Python with `python -m ruff format src tests scripts run.py` and frontend files with `npm run format`. Tests use synthetic media and mocked services. Never add personal media, credentials or paid API calls to tests or CI.

The browser suite starts a disposable local app and real worker. It covers setup, settings, subtitle creation, previews and downloads, navigation, activity, sign-in/out, mixed Arabic/English text and 390 px/320 px layouts. axe checks visible screens for automated WCAG A/AA issues. Browser failures keep a trace and screenshot in ignored `test-results/`.

Chromium is the default. To check the other supported engines, run `npx playwright install firefox webkit`, then run the suite with `FAMILYSUBS_BROWSER=firefox` and `FAMILYSUBS_BROWSER=webkit` (PowerShell: `$env:FAMILYSUBS_BROWSER='firefox'`). Run these suites one at a time because they use the same local port. On Linux, add `--with-deps` to the browser install command. If Python is elsewhere, set `FAMILYSUBS_PYTHON` to its executable path. See [Playwright's browser guidance](https://playwright.dev/docs/browsers) for the distinction between test engines and branded browsers.

For UI changes, also inspect the result and check keyboard navigation and zoom. Keep the main action visible, show costs before translation and put optional setup and diagnostics behind labelled controls. Use native controls, visible keyboard focus and a separate reading direction for each language line. Check that polling preserves focus, expanded details and unsaved changes. Keep system fonts and local assets. The caption mark and banner are original MIT-licensed artwork. Icons come from the pinned Lucide package. Edit the subset in `scripts/icons.mjs` and run `npm run icons` to refresh the originals and their licence.

Regenerate the documentation screenshots after changing the interface.

```sh
npm run screenshots
```

This uses synthetic fixtures and does not touch your normal installation. Only images referenced by the docs go into `docs/images`; other state captures go into ignored `test-results/screenshots`. Review the generated images before committing them.

## Package and dependency checks

```sh
.venv/bin/python -m pip_audit --progress-spinner off
npm audit --audit-level=high
.venv/bin/python -m build
.venv/bin/python scripts/verify_distribution.py
```

The last command checks archive contents, installs the wheel in a fresh environment, and serves it outside the source import path. It needs network access to install dependencies. Runtime pins live in `constraints.txt`; keep Python 3.11 compatibility and verify dependency updates with the release checks. Do not ignore audit findings without explaining why they do not apply.

## What makes a good pull request

Explain the problem, resulting behavior, relevant checks and limitations. Keep changes focused, include regression coverage for meaningful behavior changes, and update docs/changelog when users will notice. Tests should catch the failure rather than repeat implementation details.

Preserve the [architecture invariants](docs/architecture.md): never modify media or overwrite existing subtitles; never leak credentials; never silently repeat paid failed work; keep queued language choices stable. Keep dependencies small and errors actionable. The static UI has no framework, external fonts or production build step.

CI runs Python checks across Linux, macOS and Windows, frontend and browser checks, dependency audits, distribution verification and a Docker build. A configured workflow is not evidence of a successful hosted run. See [release verification](docs/release.md) for the remaining release work.

## Subtitle provider contributions

Family Subs is MIT-licensed. Provider adapters are original implementations of documented APIs; do not copy code from projects with incompatible licence terms. Consult the [SubDL](https://subdl.com/api-doc) and [SubSource](https://subsource.net/api-docs) wire-format documentation. Use synthetic fixtures for tests; never commit real API keys, personal media, downloaded subtitle corpora or local databases.

New providers must remain opt-in and work with user-owned free accounts. Preserve local-first behavior, automatic fallback, credential masking, verified download destinations, bounded in-memory archive handling, and movie/episode identity checks. Paid translation or upgrade endpoints are outside the subtitle download workflow. Run the Python tests, frontend tests, formatting checks and browser journey before submitting a change. Live account testing is optional and must use your own credentials outside the repository.
