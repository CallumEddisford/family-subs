"""Disposable browser fixture: real app and worker, synthetic files, no providers."""

import os
import re
import shutil
from pathlib import Path

import uvicorn

from familysubs.app import create_app, digest
from familysubs.catalog import identifier
from familysubs.engine import Engine
from familysubs.subtitles import Cue, compose

root = Path(os.environ["FAMILYSUBS_TEST_ROOT"])
root.mkdir(parents=True, exist_ok=True)
if any(root.iterdir()):
    raise SystemExit(
        "Browser tests need an empty temporary folder; existing files were left untouched."
    )
media = root / "media"
media.mkdir(parents=True)
for title in (
    "A Place Between",
    "The Quiet Coast",
    "Sunday, Together",
    "Across the Blue",
    "Small Hours",
    "Wildflower",
    "Harbour Days S01E01 - The Long Way Home",
    "Harbour Days S01E02 - A Letter That Took the Scenic Route Around the Coast",
    "Harbour Days S02E01 - Coming Back",
):
    (media / f"{title}.mkv").write_bytes(b"Synthetic browser fixture; not playable media.")
    for suffix, texts in (
        (
            "en",
            [
                "The best stories are the ones we share.",
                "Shall we stay a little longer?",
                "There is always room for one more.",
            ],
        ),
        ("zh-TW", ["最好的故事，一起看。", "我們再待一下，好嗎？", "永遠有你的位置。"]),
        ("ar", ["لنشاهد الفيلم معًا.", "هل نبقى قليلًا؟", "هناك مكان للجميع."]),
        ("cym", ["Helo, bawb.", "Gadewch i ni wylio.", "Diolch yn fawr."]),
        ("urd", ["آئیے ایک ساتھ دیکھتے ہیں۔", "کیا ہم رک جائیں؟", "سب کے لیے جگہ ہے۔"]),
    ):
        (media / f"{title}.{suffix}.srt").write_text(
            compose([Cue(1000 + i * 4000, 4000 + i * 4000, texts[i % 3]) for i in range(65)]),
            encoding="utf-8",
        )
(media / "Wildflower.srt").write_text(
    compose(
        [Cue(1000 + i * 4000, 4000 + i * 4000, f"Bonjour {i + 1}") for i in range(65) if i != 59]
    ),
    encoding="utf-8",
)
# Synthetic Plex-like TV metadata, without connecting to an external Plex server.
# Scanning, queueing, local subtitle handling and persistence still use the real app.
folder_snapshot = Engine.folder_snapshot


def fixture_snapshot(self, settings, errors):
    libraries, entities, files = folder_snapshot(self, settings, errors)
    for entity in entities:
        if entity["title"] == "A Place Between":
            entity["thumb"] = "synthetic-poster"
    episodes = [row for row in entities if row["title"].startswith("Harbour Days S")]
    if episodes:
        show_key = identifier("browser-fixture-show")
        entities = [row for row in entities if row not in episodes]
        entities.append(
            dict(
                episodes[0],
                key=show_key,
                kind="show",
                title="Harbour Days",
                sort_title="Harbour Days",
                year=2025,
                summary="Three neighbours find their way home, one shared meal at a time.",
            )
        )
        for row in files:
            match = re.match(r"Harbour Days S(\d+)E(\d+) - (.*)", row["title"])
            if match:
                row.update(
                    entity_key=show_key,
                    season=int(match[1]),
                    episode=int(match[2]),
                    title=match[3],
                    resolution="1080",
                    duration=2400000,
                )
    return libraries, entities, files


Engine.folder_snapshot = fixture_snapshot
app = create_app(root / "state")
app.state.store.set("setup_token_hash", digest("browser-test-setup"))
try:
    uvicorn.run(app, host="127.0.0.1", port=18787, access_log=False)
finally:
    shutil.rmtree(root, ignore_errors=True)
