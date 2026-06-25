"""
Quick logic test for sync.py using mocks — no real credentials needed.
Verifies: filtering by modifydate, skipping deleted/empty notes, upsert payload
shape, and watermark advancement, all without hitting real APIs.

Run with: /home/claude/venv/bin/python3 test_sync_logic.py
"""

import os
import sys
from unittest.mock import MagicMock, patch

# Fake env vars so sync.py's os.environ[...] calls don't raise at import time.
os.environ["SIMPLENOTE_EMAIL"] = "fake@example.com"
os.environ["SIMPLENOTE_PASSWORD"] = "fake"
os.environ["SUPABASE_URL"] = "https://fake.supabase.co"
os.environ["SUPABASE_KEY"] = "fake-key"
os.environ["MISTRAL_API_KEY"] = "fake-key"

sys.path.insert(0, os.path.dirname(__file__))


def make_fake_embedding_response():
    resp = MagicMock()
    item = MagicMock()
    item.embedding = [0.01] * 1024
    resp.data = [item]
    return resp


def run_test():
    with patch("sync.Simplenote") as MockSimplenote, \
         patch("sync.create_client") as mock_create_client, \
         patch("sync.Mistral") as MockMistral:

        # --- Fake Simplenote ---
        fake_sn_instance = MagicMock()
        fake_notes = [
            {  # should be synced: modified after last_sync
                "key": "note-1",
                "content": "Today I went for a run and felt great.",
                "modifydate": "2000000.0",
                "deleted": False,
            },
            {  # should be SKIPPED: modified before last_sync
                "key": "note-2",
                "content": "Old note, already synced.",
                "modifydate": "500000.0",
                "deleted": False,
            },
            {  # should be SKIPPED: deleted
                "key": "note-3",
                "content": "Trashed note.",
                "modifydate": "3000000.0",
                "deleted": True,
            },
            {  # should be SKIPPED: empty content
                "key": "note-4",
                "content": "   ",
                "modifydate": "3000000.0",
                "deleted": False,
            },
        ]
        fake_sn_instance.get_note_list.return_value = (fake_notes, 0)
        MockSimplenote.return_value = fake_sn_instance

        # --- Fake Supabase ---
        fake_supabase = MagicMock()

        # get_last_sync_time -> simulate last sync at epoch 1000000
        fake_select_result = MagicMock()
        fake_select_result.data = [{"value": "1000000.0"}]
        fake_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = fake_select_result

        mock_create_client.return_value = fake_supabase

        # --- Fake Mistral ---
        fake_mistral_instance = MagicMock()
        fake_mistral_instance.embeddings.create.return_value = make_fake_embedding_response()
        MockMistral.return_value = fake_mistral_instance

        import sync
        # Re-patch module-level references since sync.py imports happened before patch in some paths
        sync.Simplenote = MockSimplenote
        sync.create_client = mock_create_client
        sync.Mistral = MockMistral

        exit_code = sync.main()

        # --- Assertions ---
        assert exit_code == 0, f"Expected exit code 0, got {exit_code}"

        upsert_calls = fake_supabase.table.return_value.upsert.call_args_list
        # We expect exactly 2 upsert calls: 1 for journal_entries (note-1), 1 for sync_state
        journal_upserts = [c for c in upsert_calls if "simplenote_key" in c.args[0]]
        sync_state_upserts = [c for c in upsert_calls if "key" in c.args[0] and c.args[0].get("key") == "journal_sync_last_run"]

        assert len(journal_upserts) == 1, f"Expected 1 journal entry upsert, got {len(journal_upserts)}"
        assert journal_upserts[0].args[0]["simplenote_key"] == "note-1"
        assert journal_upserts[0].args[0]["content"] == "Today I went for a run and felt great."
        assert len(journal_upserts[0].args[0]["embedding"]) == 1024
        assert "simplenote/journal" in journal_upserts[0].args[0]["source"]

        assert len(sync_state_upserts) == 1, f"Expected 1 sync_state upsert, got {len(sync_state_upserts)}"
        assert sync_state_upserts[0].args[0]["value"] == "2000000.0"

        # Mistral should have been called exactly once (only note-1 qualifies)
        assert fake_mistral_instance.embeddings.create.call_count == 1

        print("ALL ASSERTIONS PASSED")
        print(f"  - Notes fetched: {len(fake_notes)}")
        print(f"  - Notes synced: {len(journal_upserts)} (note-1 only, as expected)")
        print(f"  - Notes correctly skipped: note-2 (old), note-3 (deleted), note-4 (empty)")
        print(f"  - Sync watermark advanced to: {sync_state_upserts[0].args[0]['value']}")


if __name__ == "__main__":
    run_test()
