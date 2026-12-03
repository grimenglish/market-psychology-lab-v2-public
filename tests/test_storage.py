from datetime import datetime

from market_psychology.models import ParsedMessage
from market_psychology.storage import SQLiteRepository


def test_overlap_dedup_preserves_occurrence_count(tmp_path):
    repo = SQLiteRepository(tmp_path / "test.db")
    source = repo.ensure_source("owner", "테스트방", "open_chat", "short", True)
    repeated = ParsedMessage(datetime(2026, 12, 1, 9, 0), "닉네임", "숏 진입", 1)
    rows = [repeated, repeated]

    first = repo.ingest("owner", source, rows, file_name="first.txt")
    second = repo.ingest("owner", source, rows, file_name="same.txt")
    third = repo.ingest(
        "owner",
        source,
        [repeated, repeated, repeated],
        file_name="new_occurrence.txt",
    )

    assert first.inserted_rows == 2
    assert second.inserted_rows == 0
    assert third.inserted_rows == 1
    assert repo.overview("owner")["messages"] == 3
    assert repo.recent_analyses("owner", limit=10)[0]["author_alias"].startswith("참여자-")
    repo.close()


def test_original_text_is_opt_in(tmp_path):
    repo = SQLiteRepository(tmp_path / "test.db")
    source = repo.ensure_source("owner", "테스트방", "open_chat", "general", True)
    message = ParsedMessage(datetime(2026, 12, 1, 9, 0), "닉네임", "전화 010-1234-5678", 1)
    repo.ingest("owner", source, [message], store_original=False)
    row = repo.recent_analyses("owner", limit=1)[0]
    assert row["raw_text"] is None
    assert "[PHONE]" in row["text_redacted"]
    repo.close()
