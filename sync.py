"""
journal-sync: Pulls notes from Simplenote, generates embeddings via Mistral,
and upserts them into a Supabase `journal_entries` table for use as AI context.

Designed to run weekly via GitHub Actions, but safe to run manually/daily too —
it only processes notes that are new or modified since the last successful run.
"""

import os
import sys
import time
from datetime import datetime, timezone

from simplenote import Simplenote
from supabase import create_client
from mistralai.client import Mistral

# ---------------------------------------------------------------------------
# Config (from environment / GitHub Actions secrets)
# ---------------------------------------------------------------------------

SIMPLENOTE_EMAIL = os.environ["SIMPLENOTE_EMAIL"]
SIMPLENOTE_PASSWORD = os.environ["SIMPLENOTE_PASSWORD"]
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]  # service role key (needed for writes)
MISTRAL_API_KEY = os.environ["MISTRAL_API_KEY"]

EMBED_MODEL = "mistral-embed"
SYNC_STATE_KEY = "journal_sync_last_run"  # row id in sync_state table
SOURCE_PREFIX = "simplenote/journal"

# Mistral's embedding endpoint caps input length; truncate defensively so a
# single huge note can't crash the whole run. ~8000 tokens ~ 30000 chars (rough).
MAX_CONTENT_CHARS = 28000

# Be polite to the Mistral API (free/low tiers rate-limit aggressively).
SECONDS_BETWEEN_EMBED_CALLS = 1.0


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# Supabase helpers
# ---------------------------------------------------------------------------

def get_last_sync_time(supabase) -> float:
    """Returns the epoch timestamp of the last successful sync, or 0 if none."""
    res = (
        supabase.table("sync_state")
        .select("value")
        .eq("key", SYNC_STATE_KEY)
        .execute()
    )
    if res.data:
        return float(res.data[0]["value"])
    return 0.0


def set_last_sync_time(supabase, epoch_ts: float) -> None:
    supabase.table("sync_state").upsert(
        {"key": SYNC_STATE_KEY, "value": str(epoch_ts)}
    ).execute()


def upsert_journal_entry(supabase, note_key: str, content: str, embedding: list, modifydate: str) -> None:
    supabase.table("journal_entries").upsert(
        {
            "simplenote_key": note_key,
            "content": content,
            "source": f"{SOURCE_PREFIX} ({note_key})",
            "embedding": embedding,
            "note_modified_at": datetime.fromtimestamp(
                float(modifydate), tz=timezone.utc
            ).isoformat(),
        },
        on_conflict="simplenote_key",
    ).execute()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    log("Starting journal-sync run")

    sn = Simplenote(SIMPLENOTE_EMAIL, SIMPLENOTE_PASSWORD)
    supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
    mistral = Mistral(api_key=MISTRAL_API_KEY)

    last_sync = get_last_sync_time(supabase)
    log(f"Last successful sync (epoch): {last_sync}")

    notes, status = sn.get_note_list()
    if status != 0:
        log(f"ERROR: failed to fetch note list from Simplenote: {notes}")
        return 1

    log(f"Fetched {len(notes)} total notes from Simplenote")

    # Only process notes modified since last sync, and skip trashed notes.
    candidates = [
        n for n in notes
        if not n.get("deleted", False)
        and float(n.get("modifydate", 0)) > last_sync
    ]
    log(f"{len(candidates)} notes are new/modified since last sync")

    if not candidates:
        log("Nothing to sync. Done.")
        return 0

    newest_modifydate = last_sync
    processed = 0
    failed = 0

    for note in candidates:
        key = note["key"]
        content = (note.get("content") or "").strip()
        modifydate = note.get("modifydate", "0")

        if not content:
            log(f"  Skipping note {key}: empty content")
            continue

        if len(content) > MAX_CONTENT_CHARS:
            log(f"  Note {key} is long ({len(content)} chars) — truncating for embedding safety")
            content = content[:MAX_CONTENT_CHARS]

        try:
            embed_resp = mistral.embeddings.create(model=EMBED_MODEL, inputs=[content])
            embedding = embed_resp.data[0].embedding

            upsert_journal_entry(supabase, key, content, embedding, modifydate)

            processed += 1
            newest_modifydate = max(newest_modifydate, float(modifydate))
            log(f"  Synced note {key} ({len(content)} chars)")

        except Exception as e:
            failed += 1
            log(f"  ERROR processing note {key}: {e}")

        time.sleep(SECONDS_BETWEEN_EMBED_CALLS)

    # Only advance the sync watermark if at least one note succeeded (or
    # nothing failed) — avoids silently skipping notes on a partially-failed run.
    if failed == 0:
        set_last_sync_time(supabase, newest_modifydate)
        log(f"Updated last sync time to {newest_modifydate}")
    else:
        log(f"{failed} note(s) failed — NOT advancing sync watermark, will retry next run")

    log(f"Done. Processed {processed} notes, {failed} failures.")
    return 1 if failed > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
