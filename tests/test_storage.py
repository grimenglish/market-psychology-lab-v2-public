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
