from __future__ import annotations

import re
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any


KOSPI_FLOW_URL = "https://sigmarange.com/kospi"
KOSPI_FLOW_SOURCE = "SigmaRange · KRX KOSPI 현물 투자자별 수급"


class _RowParser(HTMLParser):
    """Extract table rows without adding a scraping dependency."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._row is not None and self._cell is not None:
            self._row.append(" ".join(self._cell))
            self._cell = None
        elif tag == "tr" and self._row:
            self.rows.append(self._row)
            self._row = None
            self._cell = None


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("\xa0", " ")).strip()


def _number(value: str) -> float | None:
    cleaned = _clean(value).replace("−", "-").replace(",", "")
    match = re.search(r"[-+]?\d+(?:\.\d+)?", cleaned)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def parse_kospi_flow_html(source: str) -> list[dict[str, Any]]:
    """Parse daily KOSPI net-buying rows from the public source page."""

    parser = _RowParser()
    parser.feed(source)
    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for cells in parser.rows:
        cells = [_clean(cell) for cell in cells]
        if len(cells) < 5 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cells[0]):
            continue
        values = [_number(cell) for cell in cells[1:5]]
        if any(value is None for value in values):
            continue
        day = cells[0]
        if day in seen:
            continue
        seen.add(day)
        parsed.append(
            {
                "date": day,
                "foreign": float(values[0]),
                "institutions": float(values[1]),
                "individuals": float(values[2]),
                "pension": float(values[3]),
            }
        )
    return sorted(parsed, key=lambda row: row["date"])


def fetch_kospi_investor_flow(*, limit: int = 30, timeout: int = 15) -> dict[str, Any]:
    """Fetch current-to-date KOSPI investor flow on explicit user action.

    Values are daily net buying in trillion KRW. The upstream page states that
    the latest session can be revised during market hours, so the UI labels it
    as provisional rather than treating it as a closed-market final value.
    """

    request = urllib.request.Request(
        KOSPI_FLOW_URL,
        headers={
            "User-Agent": "Mozilla/5.0 (Market Psychology Lab; read-only market data)",
            "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read()
    source = body.decode("utf-8", errors="replace")
    rows = parse_kospi_flow_html(source)
    if not rows:
        raise RuntimeError("공개 수급 표에서 날짜별 코스피 수급 행을 찾지 못했습니다.")
    rows = rows[-max(1, int(limit)) :]
    return {
        "source": KOSPI_FLOW_SOURCE,
        "source_url": KOSPI_FLOW_URL,
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "unit": "조원 · 일별 순매수(매수-매도)",
        "provisional": True,
        "rows": rows,
    }
