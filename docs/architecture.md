# Architecture

Family Subs is a single-process Python service with a small static browser client. FastAPI serves authenticated JSON endpoints and the bundled HTML, CSS and JavaScript. SQLite is the persistence boundary. The frontend has no runtime framework, build step or external CDN.

| Module | Responsibility |
| --- | --- |
| `app.py` | HTTP routes, dashboard authentication, settings and API validation |
| `folders.py` | Authenticated server-side directory browsing and real storage validation |
| `config.py` | Validated settings, public credential masking and job recipe |
| `languages.py`, `data/languages.json` | Language identities, local matching aliases and explicit service mappings |
| `preferences.py` | Per-video language choices, queued snapshots and matching job status |
| `db.py` | SQLite connections, schema and consistent backup |
| `runtime.py`, `cli.py` | Installation lease, startup, shutdown and local account recovery |
| `engine.py` | Catalogue scanning, persistent queue, one worker and safe output publication |
| `catalog.py` | Plex metadata, cached browsing, current language-pair status and thumbnail proxy |
| `paths.py` | Component-aware Plex/local path mapping and reverse mapping for refresh |
| `matching.py` | Film/episode identity checks, conservative movie and TV filename parsing and release ranking |
| `providers.py` | Provider fallback orchestration, translation, OpenSubtitles and Plex refresh requests |
| `subtitle_sources.py` | SubDL/SubSource free APIs, bounded archive handling and provider-specific caches |
| `subtitles.py` | Text extraction, bounded media tools, script conversion and timeline composition |
| `static/app.js`, `static/ui.js`, `static/language-picker.js`, `static/combine.js` | Views, request invalidation, accessible controls and offline language search |

## Invariants

- The standalone file pair uses the same text parser, timing checks and SRT writer as library processing. An explicit timing adjustment replaces automatic alignment. The authenticated endpoint bounds each input and serialises merges. The browser holds the result for paging and download. Review filtering happens before pagination and never edits a file.
- Per-video file choices refer to a discovered subtitle by its relative name, size and modification time, hashed into a short identifier. The server checks the choices again before processing. The browser cannot supply a source path. Existing jobs without these choices keep their original signatures.
- Source media and source subtitles are never modified. Output is published atomically without replacing an existing name. New media roots are validated before settings are saved; every job probes the actual publication method in its own destination before provider work. Temporary probes are removed on success and failure.
- Queue insertion uses a SQLite immediate transaction. Concurrent enqueue requests create at most one queued/running job for a file.
- Automatic attempts are deduplicated by media/source fingerprint and recipe. Failed work is not repeatedly billed on every scan. Explicit retries are a separate user action.
- Processing verifies current paths, inputs and recipe before publication. Queued work keeps its language choices even if the usual languages change. Changes to other processing settings or source files block publication and require another attempt.
- A complete catalogue and its file records publish in one transaction. Failed Plex pages or unreadable folder scans retain the last successful snapshot.
- All processing paths are local and checked against configured roots after resolution. Mappings use path components, reject parent traversal and prefer the most specific root.
- Credentials are masked in API responses. Existing keys are cleared when changing their provider URL unless a replacement is explicitly submitted. Thumbnail requests only use validated Plex metadata paths. Media tools accept local protocols only; optional provider network access goes through the bounded HTTP clients.
- An installation lease prevents separate processes from using the same data directory. The lease is held until worker shutdown completes.
- Media-tool health checks execute a bounded version probe and cache the result for a minute, so broken installed tools are not reported as working.
- UI navigation/filter changes invalidate older requests. Unchanged polling responses do not replace controls. User-entered metadata is escaped before HTML rendering.

## Deliberate limits

Language choices are a focused, bundled list of familiar modern languages and useful regional/script choices. There is no numeric cap. Do not turn the picker into a complete ISO registry: historic languages and obscure entries add noise without useful subtitle coverage. Use stable ISO codes and aliases for the supported choices. Generic language choices may accept regional tags; specific regional choices require matching tags, apart from the existing explicit Chinese conversion paths.

The local catalogue is independent of download coverage; language metadata is bundled and adds no runtime dependency. `data/languages.json` records service codes and public source links, reviewed on the date stored in the file. Unknown service codes must be skipped before making a request: some providers otherwise return an unfiltered search. Do not infer a wire code from an ISO code or an English display name. Translation receives the chosen language name; the catalogue does not establish model support.

When updating the catalogue, verify names and aliases against the [ISO data maintained by pycountry](https://github.com/pycountry/pycountry), then review the [SubDL integration's language table](https://github.com/subdl-maker/service.subtitles.subdl/blob/main/service.subtitles.subdl/resources/lib/subdl/languages.py), [SubSource's published language choices](https://subsource.net/) and [OpenSubtitles' language endpoint documentation](https://ai.opensubtitles.com/api-docs). Add a language for a practical subtitling use case, including local-file use even if no download service lists it. Recheck the bundled service mappings and their review date, run language/provider tests, and verify that every mapping resolves to a catalogue choice. These are protocol facts, not runtime dependencies on those websites. Service coverage can change between releases.

The picker searches locally by English name, ISO aliases and bundled native names (with the browser's internationalisation data as a fallback). It renders forty results at a time, supports keyboard selection and keeps service/model limitations visible. Opening, searching or cancelling the picker does not change settings.

One administrator account, one subtitle worker and one usual language pair with optional per-video choices. Previous pairs remain in output files and job history. No per-profile preferences, streaming transcription, optical character recognition, automatic semantic alignment or cloud account service.

Polling is intentional: it works without Plex Pass or webhooks and handles library changes while the dashboard is closed. Catalogue browsing aggregates cached rows in memory; it is suitable for a home library, not a multi-tenant media service. Posters are cached separately and capped at 500 thumbnails. SRT/provider/tool responses are size bounded; API failures do not trigger an automatic retry loop.

A generated SRT may contain two language lines but a player can wrap long text into more visual lines. Overlap checks detect timing mismatches, not whether dialogue is semantically equivalent. Machine translations carry a visible processing note; unresolved timing/readability issues carry review warnings.
