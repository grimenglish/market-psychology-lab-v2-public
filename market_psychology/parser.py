from __future__ import annotations

import re
from datetime import date, datetime
from typing import Iterable

from .models import ParsedMessage


DATE_HEADER_RE = re.compile(
    r"-{3,}\s*(?P<year>\d{4})년\s*(?P<month>\d{1,2})월\s*(?P<day>\d{1,2})일"
)
DATE_HEADER_ALT_RE = re.compile(
    r"-{3,}\s*(?P<year>\d{4})[./-]\s*(?P<month>\d{1,2})[./-]\s*(?P<day>\d{1,2})"
)
MESSAGE_RE = re.compile(
    r"^\[(?P<author>[^\]]+)\]\s+\[(?P<period>오전|오후)\s+"
    r"(?P<hour>\d{1,2}):(?P<minute>\d{2})\]\s?(?P<text>.*)$"
)


def decode_chat_bytes(data: bytes) -> str:
    """Decode common KakaoTalk export encodings without requiring chardet."""

    candidates: list[tuple[int, str]] = []
    for encoding in ("utf-8-sig", "utf-16", "cp949", "euc-kr"):
        try:
            decoded = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        marker_score = (
            decoded.count("---------------") * 5
            + decoded.count("년") * 2
            + decoded.count("오전")
            + decoded.count("오후")
            + decoded.count("] [")
        )
        candidates.append((marker_score, decoded))
    if not candidates:
        return data.decode("utf-8", errors="replace")
    return max(candidates, key=lambda item: item[0])[1]


def _parse_date(line: str) -> date | None:
    match = DATE_HEADER_RE.search(line) or DATE_HEADER_ALT_RE.search(line)
    if not match:
        return None
    try:
        return date(
            int(match.group("year")),
            int(match.group("month")),
            int(match.group("day")),
        )
    except ValueError:
        return None


def _parse_datetime(day: date, period: str, hour: int, minute: int) -> datetime:
    if period == "오전":
        hour = 0 if hour == 12 else hour
    else:
        hour = 12 if hour == 12 else hour + 12
    return datetime(day.year, day.month, day.day, hour, minute)


def parse_kakao_text(text: str, source_file: str = "") -> list[ParsedMessage]:
    """Parse KakaoTalk's text export format.

    Lines that do not start a message are treated as continuations of the
    preceding message. Preamble and export metadata are ignored.
    """

    current_day: date | None = None
    parsed: list[ParsedMessage] = []
    pending: ParsedMessage | None = None

    def flush() -> None:
        nonlocal pending
        if pending is not None:
            cleaned = pending.text.strip()
            if cleaned:
                parsed.append(
                    ParsedMessage(
                        event_at=pending.event_at,
                        author=pending.author,
                        text=cleaned,
                        line_number=pending.line_number,
                        source_file=pending.source_file,
                    )
                )
        pending = None

    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.rstrip("\r")
        possible_day = _parse_date(line)
        if possible_day is not None:
            flush()
            current_day = possible_day
            continue

        match = MESSAGE_RE.match(line)
        if match and current_day is not None:
            flush()
            hour = int(match.group("hour"))
            minute = int(match.group("minute"))
            if not 1 <= hour <= 12 or not 0 <= minute < 60:
                continue
            pending = ParsedMessage(
                event_at=_parse_datetime(
                    current_day,
                    match.group("period"),
                    hour,
                    minute,
                ),
                author=match.group("author").strip(),
                text=match.group("text"),
                line_number=line_number,
                source_file=source_file,
            )
            continue

        if pending is not None and line.strip():
            pending = ParsedMessage(
                event_at=pending.event_at,
                author=pending.author,
                text=f"{pending.text}\n{line.strip()}",
                line_number=pending.line_number,
                source_file=pending.source_file,
            )

    flush()
    return parsed


def parse_kakao_bytes(data: bytes, source_file: str = "") -> list[ParsedMessage]:
    return parse_kakao_text(decode_chat_bytes(data), source_file=source_file)


def iter_date_range(messages: Iterable[ParsedMessage]) -> tuple[date | None, date | None]:
    dates = [message.event_at.date() for message in messages]
    if not dates:
        return None, None
    return min(dates), max(dates)
