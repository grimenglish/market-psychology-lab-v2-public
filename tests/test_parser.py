from datetime import datetime

from market_psychology.parser import parse_kakao_text


def test_parse_kakao_messages_and_korean_time():
    text = """곱버스방 님과 카카오톡 대화
저장한 날짜 : 2026-12-03 12:11:05

--------------- 2026년 11월 18일 수요일 ---------------
[홍길동] [오전 12:01] 제발 올라라
[홍길동] [오후 1:05] 오늘은 숏 잡았다
다음 줄도 같은 발언
--------------- 2026년 11월 19일 목요일 ---------------
[봇] [오전 9:00] 사진
"""
    rows = parse_kakao_text(text)
    assert len(rows) == 3
    assert rows[0].event_at == datetime(2026, 11, 18, 0, 1)
    assert rows[1].event_at == datetime(2026, 11, 18, 13, 5)
    assert "다음 줄" in rows[1].text
    assert rows[2].author == "봇"


def test_parse_ignores_metadata_without_date_or_message():
    rows = parse_kakao_text("제목\n저장한 날짜\n--------------- 2026년 1월 1일 금요일 ---------------\n")
    assert rows == []
