# journal-sync

Weekly automation that pulls your Simplenote journal entries, embeds them
with Mistral (`mistral-embed`), and backs them up into a `journal_entries`
table in Supabase — same project as `samarth-brain` — so new entries are
automatically available as AI context.

## How it works

1. GitHub Actions runs `sync.py` weekly (Mondays, 03:00 UTC) — or anytime via
   the "Run workflow" button in the Actions tab.
2. The script fetches all Simplenote notes, filters to only those modified
   since the last successful run (tracked in a `sync_state` table), embeds
   each one's full content, and upserts it into `journal_entries`.
3. Deleted/trashed notes and empty notes are skipped automatically.
4. If a note fails to embed/sync, the sync watermark does NOT advance — so
   it'll be retried on the next run instead of being silently skipped.

## One-time setup

### 1. Create the tables in Supabase

Open the SQL Editor in your Supabase project and run everything in
`schema.sql`. This creates `journal_entries` and `sync_state`.

### 2. Add GitHub Actions secrets

In this repo: **Settings → Secrets and variables → Actions → New repository secret**

| Secret name | Value |
|---|---|
| `SIMPLENOTE_EMAIL` | your Simplenote login email |
| `SIMPLENOTE_PASSWORD` | your Simplenote login password |
| `SUPABASE_URL` | your Supabase project URL |
| `SUPABASE_KEY` | Supabase **service role** key (needed to write data — find it in Project Settings → API) |
| `MISTRAL_API_KEY` | your Mistral API key |

### 3. Push this repo to GitHub

```bash
git init
git add .
git commit -m "Initial journal-sync setup"
git branch -M main
git remote add origin https://github.com/SamarthKulkarni16/journal-sync.git
git push -u origin main
```

### 4. Test it manually

Go to the **Actions** tab → "Sync Simplenote journal to Supabase" →
**Run workflow**. Check the logs to confirm notes synced successfully.
After it runs once, check the `journal_entries` table in Supabase to confirm
rows appeared.

## Local testing (optional)

```bash
pip install -r requirements.txt
export SIMPLENOTE_EMAIL=...
export SIMPLENOTE_PASSWORD=...
export SUPABASE_URL=...
export SUPABASE_KEY=...
export MISTRAL_API_KEY=...
python sync.py
```

There's also `test_sync_logic.py`, which tests the script's filtering/upsert
logic using mocks — no real credentials or API calls needed:

```bash
python test_sync_logic.py
```

## Notes

- Each Simplenote note becomes exactly **one row** in `journal_entries` (no
  chunking), keyed by `simplenote_key` so edits update the existing row
  instead of creating duplicates.
- Notes longer than ~28,000 characters get truncated before embedding (safety
  margin under `mistral-embed`'s input limit) — unlikely to matter for daily
  journal entries, but worth knowing if you ever paste something huge in.
- To wire `journal_entries` into samarth-brain's retrieval, you'll want a
  query function similar to whatever currently searches `memories` (likely a
  Postgres function using `<=>` cosine distance on the `embedding` column) —
  happy to help with that once you're ready.
