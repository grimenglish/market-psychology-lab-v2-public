import sqlite3
from datetime import datetime

from market_psychology.models import ParsedMessage
from market_psychology.analysis import ANALYZER_VERSION
from market_psychology.storage import SQLiteRepository


def test_intraday_checkpoints_only_use_observed_scoped_messages(tmp_path):
    repo = SQLiteRepository(tmp_path / "checkpoints.db")
    source = repo.ensure_source("owner", "장중 표본", "open_chat", "general", True)
    other = repo.ensure_source("owner", "다른 방", "open_chat", "general", True)
    for hour, text in ((9, "코스피 상승 전망"), (13, "코스피 하락 전망")):
        messages = [ParsedMessage(datetime(2026, 12, 4, hour, i), "참여자", text, i) for i in range(35)]
        repo.ingest("owner", source, messages)
    repo.ingest("owner", other, [ParsedMessage(datetime(2026, 12, 4, 16), "지인", "상승 전망", 1)])
    first, latest = repo.intraday_checkpoints("owner", source["id"], "2026-12-04")
    assert first[11:16] == "09:34"
    assert latest[11:16] == "13:34"
    assert repo.daily_metrics("owner", source["id"], through=first)[0]["classified"] == 35
    assert repo.daily_metrics("owner", source["id"])[0]["classified"] == 70
    repo.close()


def test_refresh_keeps_reviewed_rows_and_reclassifies_older_rows(tmp_path):
    repo = SQLiteRepository(tmp_path / "rules.db")
    source = repo.ensure_source("owner", "테스트방", "open_chat", "general", True)
    messages = [
        ParsedMessage(datetime(2026, 12, 4, 10, i), "참여자", "곱 익절", i)
        for i in range(2)
    ]
    result = repo.ingest("owner", source, messages, store_original=False)
    preserved = result.new_message_rows[0]["id"]
    with repo.connection:
        repo.connection.execute("UPDATE analyses SET analyzer_version = 'hybrid-rules-3.0.0', position = 'short'")
    repo.update_analysis("owner", preserved, {"stance": "mixed"}, reason="검토")
    assert repo.refresh_rules("owner") == 1
    assert repo.refresh_rules("owner") == 0
    reviewed, updated = repo.all_rows("owner")["analyses"]
    assert reviewed["stance"] == "mixed"
    assert updated["position"] == "unknown"
    assert updated["analyzer_version"] == ANALYZER_VERSION
    assert repo.overview("owner")["messages"] == 2
    metrics = repo.daily_metrics("owner")
    assert len(metrics) == 1
    assert metrics[0]["classified"] == repo.overview("owner")["relevant"] == 2
    assert metrics[0]["neutral"] == 1
    assert metrics[0]["mixed"] == 1
    assert metrics[0]["participant_signal"] == 0
    repo.close()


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


def test_participant_profiles_select_contrasting_three_views(tmp_path):
    repo = SQLiteRepository(tmp_path / "profiles.db")
    source = repo.ensure_source("owner", "관점방", "open_chat", "general", True)
    messages = []
    for index, text in enumerate(
        [
            "상승한다 롱 매수 간다",
            "반등하고 신고가 간다",
            "상방 돌파, 롱뷰",
            "하락한다 숏 매도 조심",
            "폭락할 수 있어 하방",
            "숏포지션 유지, 떨어질 듯",
            "관망 중이지만 상승과 하락 모두 가능",
            "롱도 숏도 아직 모르겠다",
            "현금 관망, 시장을 더 확인",
        ]
    ):
        author = ("상승참여자", "하락참여자", "관망참여자")[index // 3]
        messages.append(
            ParsedMessage(datetime(2026, 12, 1, 9, index), author, text, index)
        )
    repo.ingest("owner", source, messages)

    profiles = repo.participant_profiles("owner", source["id"])

    assert len(profiles) == 3
    assert profiles[0]["direction_score"] > 0
    assert profiles[1]["direction_score"] < 0
    assert abs(profiles[2]["direction_score"]) < 0.5
    assert all(profile["evidence"] for profile in profiles)
    assert {profile["role"] for profile in profiles} == {
        "optimistic_anchor",
        "cautious_anchor",
        "balanced_observer",
    }
    repo.close()


def test_upload_history_and_event_date_delete_cascade(tmp_path):
    repo = SQLiteRepository(tmp_path / "retention.db")
    source = repo.ensure_source("owner", "보관방", "open_chat", "general", True)
    first = repo.ingest(
        "owner",
        source,
        [ParsedMessage(datetime(2026, 12, 1, 9, 0), "첫참여자", "상승 기대", 1)],
        file_name="first.txt",
    )
    second = repo.ingest(
        "owner",
        source,
        [ParsedMessage(datetime(2026, 12, 2, 9, 0), "둘째참여자", "현금 관망", 1)],
        file_name="second.txt",
    )

    uploads = repo.list_uploads("owner")
    assert {row["id"] for row in uploads} == {first.upload_id, second.upload_id}
    assert all(row["chat_start"] for row in uploads)
    assert repo.get_message("owner", first.new_message_rows[0]["id"])["upload_id"] == first.upload_id

    assert repo.update_analysis(
        "owner",
        first.new_message_rows[0]["id"],
        {"stance": "bullish"},
        reason="테스트 정정",
    )
    plan = repo.preview_delete(
        "owner",
        criterion="event",
        start_date="2026-12-01",
        end_date="2026-12-01",
    )
    assert plan["message_count"] == 1
    assert plan["analysis_count"] == 1
    assert plan["correction_count"] == 1

    result = repo.delete_by_plan("owner", plan)
    assert result["message_count"] == 1
    assert repo.overview("owner")["messages"] == 1
    assert repo.get_message("owner", first.new_message_rows[0]["id"]) is None
    assert repo.list_deletion_logs("owner")[0]["status"] == "completed"
    repo.close()


def test_saved_date_delete_can_remove_upload_log(tmp_path):
    repo = SQLiteRepository(tmp_path / "saved-date.db")
    source = repo.ensure_source("owner", "저장일방", "open_chat", "general", True)
    result = repo.ingest(
        "owner",
        source,
        [ParsedMessage(datetime(2026, 11, 1, 9, 0), "참여자", "롱 진입", 1)],
        file_name="saved.txt",
    )
    saved_day = result.upload_row["created_at"][:10]
    plan = repo.preview_delete(
        "owner",
        criterion="stored",
        start_date=saved_day,
        end_date=saved_day,
    )
    assert plan["message_count"] == 1
    repo.delete_by_plan("owner", plan, remove_upload_logs=True)
    assert repo.overview("owner")["messages"] == 0
    assert repo.list_uploads("owner") == []
    repo.close()


def test_existing_schema_is_upgraded_for_retention_fields(tmp_path):
    db_path = tmp_path / "legacy.db"
    connection = sqlite3.connect(db_path)
    connection.executescript(
        """
        CREATE TABLE messages (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, source_id TEXT NOT NULL,
            event_at TEXT NOT NULL, author_alias TEXT NOT NULL,
            author_key TEXT NOT NULL, text_redacted TEXT NOT NULL,
            raw_author TEXT, raw_text TEXT, content_key TEXT NOT NULL,
            occurrence_index INTEGER NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE uploads (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, source_id TEXT NOT NULL,
            file_name TEXT NOT NULL, file_hash TEXT, total_rows INTEGER NOT NULL,
            inserted_rows INTEGER NOT NULL, skipped_rows INTEGER NOT NULL,
            parser_version TEXT NOT NULL, created_at TEXT NOT NULL
        );
        """
    )
    connection.commit()
    connection.close()

    repo = SQLiteRepository(db_path)
    message_columns = {
        row[1] for row in repo.connection.execute("PRAGMA table_info(messages)")
    }
    upload_columns = {
        row[1] for row in repo.connection.execute("PRAGMA table_info(uploads)")
    }
    assert "upload_id" in message_columns
    assert {"chat_start", "chat_end", "store_original"} <= upload_columns
    repo.close()
