from __future__ import annotations

import json
import re
import urllib.request
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo


KOSPI_FLOW_URL = "https://sigmarange.com/kospi"
KOSPI_FLOW_SOURCE = "SigmaRange · KRX KOSPI 현물 투자자별 수급"
DAUM_FLOW_URL = "https://finance.daum.net/domestic/flow"
DAUM_FLOW_TIME_API = "https://finance.daum.net/api/investor/KOSPI/times"
DAUM_FLOW_DAILY_API = "https://finance.daum.net/api/investor/KOSPI/days"
DAUM_FLOW_FUTURES_API = "https://finance.daum.net/api/investor/future/times"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
KOSPI_NIGHT_INFO_URL = (
    "https://global.krx.co.kr/contents/GLB/02/0201/0201041004/GLB0201041004.jsp"
)

# Yahoo Finance symbols are used only for public, read-only reference data.
# ^KS200 is intentionally marked as a proxy below: Yahoo exposes the KOSPI200
# index, not a guaranteed live KRX night-futures contract.
MARKET_REFERENCE_SPECS: tuple[dict[str, str], ...] = (
    {
        "key": "kospi_cash",
        "label": "코스피 현물 지수",
        "symbol": "^KS11",
        "unit": "pt",
        "category": "국내",
        "reason": "코스피 현물 가격과 투자자별 수급의 방향 비교",
    },
    {
        "key": "kospi_night",
        "label": "코스피200 야간선물 참고",
        "symbol": "^KS200",
        "unit": "pt",
        "category": "국내",
        "reason": "직접 야간선물 API가 없을 때 KOSPI200 기준값으로 갭 방향을 가늠하는 보조값",
    },
    {
        "key": "nasdaq_futures",
        "label": "나스닥100 선물",
        "symbol": "NQ=F",
        "unit": "pt",
        "category": "미국",
        "reason": "한국 기술주·성장주 위험선호의 밤사이 대표 지표",
    },
    {
        "key": "nasdaq_flow",
        "label": "나스닥 종합 흐름",
        "symbol": "^IXIC",
        "unit": "pt",
        "category": "미국",
        "reason": "나스닥 전체 지수의 최근 흐름과 방향성 확인",
    },
    {
        "key": "sp500_futures",
        "label": "S&P500 선물",
        "symbol": "ES=F",
        "unit": "pt",
        "category": "미국",
        "reason": "기술주에 치우치지 않은 글로벌 위험선호 교차검증",
    },
    {
        "key": "usd_krw",
        "label": "원/달러 환율",
        "symbol": "KRW=X",
        "unit": "원",
        "category": "매크로",
        "reason": "외국인 수급의 원화 환산과 위험회피 여부 확인",
    },
    {
        "key": "vix",
        "label": "VIX 변동성",
        "symbol": "^VIX",
        "unit": "지수",
        "category": "매크로",
        "reason": "미국 주식시장 공포·헤지 수요의 보조 확인",
    },
    {
        "key": "us10y",
        "label": "미국 10년물 금리",
        "symbol": "^TNX",
        "unit": "%",
        "category": "매크로",
        "reason": "할인율 상승이 성장주·위험자산에 주는 압력 확인",
    },
    {
        "key": "phlx_semiconductor",
        "label": "필라델피아 반도체",
        "symbol": "^SOX",
        "unit": "pt",
        "category": "매크로",
        "reason": "삼성전자·SK하이닉스 등 국내 반도체 심리의 교차검증",
    },
)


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


def _normal_key(value: Any) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", str(value).lower())


def _iter_record_dicts(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _iter_record_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_record_dicts(child)


def _record_value(record: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    wanted = {_normal_key(alias) for alias in aliases}
    for key, value in record.items():
        if _normal_key(key) in wanted:
            return value
    return None


def _record_number(record: dict[str, Any], aliases: tuple[str, ...]) -> float | None:
    value = _record_value(record, aliases)
    if isinstance(value, (dict, list, tuple)):
        return None
    return _number(str(value)) if value is not None else None


def _record_time(record: dict[str, Any]) -> str | None:
    value = _record_value(
        record,
        (
            "time",
            "timestamp",
            "datetime",
            "date",
            "tradeDate",
            "tradeTime",
            "baseDate",
            "bizdate",
            "localDate",
            "시간",
            "일자",
        ),
    )
    if value is None:
        return None
    if isinstance(value, (int, float)):
        number = int(value)
        if number > 10_000_000_000:
            return datetime.fromtimestamp(number / 1000, timezone.utc).isoformat(
                timespec="minutes"
            )
        if number > 1_000_000_000:
            return datetime.fromtimestamp(number, timezone.utc).isoformat(
                timespec="minutes"
            )
    return _clean(str(value))


_DAUM_INVESTOR_ALIASES: dict[str, tuple[str, ...]] = {
    "foreign": (
        "foreign",
        "foreigner",
        "foreignStraightPurchasePrice",
        "foreignNet",
        "foreignNetBuy",
        "foreignNetPurchase",
        "foreignAmount",
        "fgn",
        "외국인",
    ),
    "institutions": (
        "institution",
        "institutions",
        "institutional",
        "institutionStraightPurchasePrice",
        "institutionNet",
        "institutionNetBuy",
        "institutionNetPurchase",
        "organization",
        "org",
        "기관",
    ),
    "individuals": (
        "individual",
        "individuals",
        "individualStraightPurchasePrice",
        "individualNet",
        "individualNetBuy",
        "individualNetPurchase",
        "retail",
        "personal",
        "개인",
    ),
}

_DAUM_DETAIL_ALIASES: dict[str, tuple[str, ...]] = {
    "financial_investment": (
        "financialInvestment",
        "financeInvestment",
        "securities",
        "증권",
        "금융투자",
        "FINANCIAL_INVESTOR",
    ),
    "investment_trust": (
        "investmentTrust",
        "trust",
        "MUTUAL_FUND",
        "투신",
        "투자신탁",
    ),
    "private_fund": (
        "privateFund",
        "private",
        "PRIVATE_EQUITY_FUND",
        "사모",
        "사모펀드",
    ),
    "pension": ("pension", "pensionFund", "PENSION_FUND", "연기금"),
    "insurance": ("insurance", "INSURANCE_COMPANIES", "보험"),
    "bank": ("bank", "BANK", "은행"),
    "national": ("national", "nation", "ETC", "국가"),
}

_DAUM_FUTURES_ALIASES: dict[str, tuple[str, ...]] = {
    "foreign": ("foreignSettlement", "foreign", "외국인"),
    "institutions": ("institutionalSettlement", "institution", "기관"),
    "individuals": ("privateSettlement", "individual", "개인"),
    "financial_investment": ("financialInvestment", "금융투자"),
    "insurance": ("insuranceInvestment", "insurance", "보험"),
    "investment_trust": ("trustInvestment", "investmentTrust", "투신"),
    "bank": ("bankInvestment", "bank", "은행"),
    "pension": ("pensionFundInvestment", "pension", "연기금"),
    "etc_investment": ("etcInvestment", "기타금융"),
}


def parse_daum_investor_rows(
    payload: Any,
    *,
    unit_scale: float = 100_000_000,
) -> list[dict[str, Any]]:
    """Normalise Daum time/daily investor responses without assuming one schema."""

    parsed: list[dict[str, Any]] = []
    seen: set[tuple[str, tuple[tuple[str, float], ...]]] = set()
    for record in _iter_record_dicts(payload):
        label = _record_time(record)
        if not label:
            continue
        values: dict[str, float] = {}
        for name, aliases in _DAUM_INVESTOR_ALIASES.items():
            number = _record_number(record, aliases)
            if number is not None:
                values[name] = number / unit_scale if unit_scale else number
        if not values:
            continue
        fingerprint = (label, tuple(sorted(values.items())))
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        parsed.append({"date": label, "time": label, **values})
    return sorted(parsed, key=lambda row: str(row.get("date", "")))


def parse_daum_detail_rows(
    payload: Any,
    *,
    unit_scale: float = 100_000_000,
) -> list[dict[str, Any]]:
    """Extract institution subcategories when the current Daum payload exposes them."""

    parsed: list[dict[str, Any]] = []
    seen: set[tuple[str, tuple[tuple[str, float], ...]]] = set()
    for record in _iter_record_dicts(payload):
        label = _record_time(record)
        if not label:
            continue
        detail_record = record.get("details")
        value_record = detail_record if isinstance(detail_record, dict) else record
        values: dict[str, float] = {}
        for name, aliases in _DAUM_DETAIL_ALIASES.items():
            number = _record_number(value_record, aliases)
            if number is not None:
                values[name] = number / unit_scale if unit_scale else number
        if not values:
            continue
        fingerprint = (label, tuple(sorted(values.items())))
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        parsed.append({"date": label, "time": label, **values})
    return sorted(parsed, key=lambda row: str(row.get("date", "")))


def parse_daum_futures_rows(payload: Any) -> list[dict[str, Any]]:
    """Normalise Daum KOSPI200 futures net-position rows in contract units."""

    parsed: list[dict[str, Any]] = []
    seen: set[tuple[str, tuple[tuple[str, float], ...]]] = set()
    for record in _iter_record_dicts(payload):
        label = _record_time(record)
        if not label:
            continue
        values: dict[str, float] = {}
        for name, aliases in _DAUM_FUTURES_ALIASES.items():
            number = _record_number(record, aliases)
            if number is not None:
                values[name] = number
        if not values:
            continue
        fingerprint = (label, tuple(sorted(values.items())))
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        parsed.append({"date": label, "time": label, **values})
    return sorted(parsed, key=lambda row: str(row.get("date", "")))


def _daum_api_headers() -> dict[str, str]:
    return {
        "Referer": DAUM_FLOW_URL,
        "Origin": "https://finance.daum.net",
        "X-Requested-With": "XMLHttpRequest",
    }


def _daum_get(url: str, params: dict[str, str], *, timeout: int = 15) -> Any:
    query = urlencode(params)
    return _fetch_json(f"{url}?{query}", timeout=timeout, extra_headers=_daum_api_headers())


def _today_kst_compact() -> str:
    return datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y%m%d")


def _fetch_daum_investor_rows(
    *,
    market: str,
    term: str,
    per_page: int,
    details: bool,
    timeout: int,
) -> tuple[Any, list[dict[str, Any]]]:
    if market == "FUTURE":
        url = DAUM_FLOW_FUTURES_API
        params = {
            "page": "1",
            "perPage": str(per_page),
            "terms": term,
            "pagination": "true",
        }
        payload = _daum_get(url, params, timeout=timeout)
        return payload, parse_daum_futures_rows(payload)
    url = (
        DAUM_FLOW_TIME_API
        if term == "times"
        else DAUM_FLOW_DAILY_API
    )
    params = {
        "perPage": str(per_page),
        "page": "1",
        "pagination": "true",
    }
    if details:
        params["details"] = "true"
    payload = _daum_get(url, params, timeout=timeout)
    return payload, parse_daum_investor_rows(payload)


def fetch_daum_kospi_flow(*, limit: int = 30, timeout: int = 15) -> dict[str, Any]:
    """Fetch Daum's intraday, daily, detail and futures investor-flow panels.

    Daum may change the JSON field names behind its page. The parser therefore
    keeps the raw payload out of the app and normalises only recognised investor
    fields. Missing panels remain explicitly unavailable instead of becoming 0.
    """

    try:
        _, intraday_rows = _fetch_daum_investor_rows(
            market="KOSPI", term="times", per_page=500, details=True, timeout=timeout,
        )
    except Exception:
        intraday_rows = []
    daily_error: str | None = None
    try:
        daily_payload, daily_rows = _fetch_daum_investor_rows(
            market="KOSPI",
            term="days",
            per_page=max(20, int(limit)),
            details=True,
            timeout=timeout,
        )
    except Exception as exc:
        daily_payload, daily_rows = {}, []
        daily_error = str(exc)[:300]
    detail_rows = parse_daum_detail_rows(daily_payload)

    futures_error: str | None = None
    try:
        futures_payload, futures_rows = _fetch_daum_investor_rows(
            market="FUTURE",
            term="times",
            per_page=500,
            details=False,
            timeout=timeout,
        )
    except Exception as exc:
        futures_payload, futures_rows = None, []
        futures_error = str(exc)[:300]

    if not daily_rows and not intraday_rows:
        raise RuntimeError("다음 금융 수급 응답에서 코스피 투자자별 행을 찾지 못했습니다.")

    summary_rows = (daily_rows or intraday_rows)[-max(1, int(limit)) :]
    if summary_rows and detail_rows:
        latest_detail = detail_rows[-1]
        if latest_detail.get("pension") is not None:
            summary_rows[-1]["pension"] = latest_detail["pension"]

    return {
        "source": "다음 금융 · 투자자별 매매동향",
        "source_url": DAUM_FLOW_URL,
        "source_apis": {
            "intraday": DAUM_FLOW_TIME_API,
            "daily": DAUM_FLOW_DAILY_API,
            "futures": DAUM_FLOW_FUTURES_API,
        },
        "fetched_at_utc": _utc_now(),
        "unit": "억원 · 순매수(다음 금융 원자료 단위)",
        "provisional": True,
        "market": "KOSPI",
        # Existing dashboard consumers use rows for the date-level summary.
        "rows": summary_rows,
        "intraday_rows": intraday_rows,
        "detail_rows": detail_rows,
        "daily_error": daily_error,
        "futures": {
            "status": "ok" if futures_rows else "error",
            "source": "다음 금융 · 선물 수급",
            "source_url": DAUM_FLOW_URL,
            "rows": futures_rows,
            "unit": "계약 · 누적 순매수",
            "error": None if futures_rows else futures_error or "다음 금융 선물 수급 행을 찾지 못했습니다.",
            "raw_available": futures_payload is not None,
        },
    }


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _yahoo_quote_url(symbol: str) -> str:
    return f"https://finance.yahoo.com/quote/{quote(symbol, safe='')}"


def _fetch_json(
    url: str,
    *,
    timeout: int = 15,
    extra_headers: dict[str, str] | None = None,
) -> Any:
    headers = {
        "User-Agent": "Mozilla/5.0 (Market Psychology Lab; read-only market data)",
        "Accept": "application/json,text/plain,*/*",
        "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
    }
    if extra_headers:
        headers.update(extra_headers)
    request = urllib.request.Request(
        url,
        headers=headers,
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read()
    payload = json.loads(body.decode("utf-8", errors="replace"))
    if not isinstance(payload, (dict, list)):
        raise RuntimeError("공개 시세 응답 형식이 올바르지 않습니다.")
    return payload


def _format_yahoo_rows(
    timestamps: list[Any],
    closes: list[Any],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for timestamp, close in zip(timestamps, closes):
        price = _float_or_none(close)
        try:
            stamp = int(timestamp)
        except (TypeError, ValueError):
            continue
        if price is None:
            continue
        rows.append(
            {
                "timestamp": datetime.fromtimestamp(stamp, timezone.utc).isoformat(
                    timespec="minutes"
                ),
                "price": price,
            }
        )
    return rows


def fetch_yahoo_quote(
    symbol: str,
    *,
    label: str | None = None,
    unit: str = "pt",
    timeout: int = 15,
    range_: str = "5d",
    interval: str = "1h",
) -> dict[str, Any]:
    """Fetch a public Yahoo Finance chart as a small, explainable quote object.

    This is deliberately a chart endpoint rather than an auto-refresh loop. The
    app calls it only after the user clicks the market snapshot button.
    """

    query = (
        f"?range={quote(range_)}&interval={quote(interval)}"
        "&includePrePost=true&events=div%2Csplits"
    )
    payload = _fetch_json(YAHOO_CHART_URL.format(quote(symbol, safe="")) + query, timeout=timeout)
    chart = payload.get("chart") or {}
    error = chart.get("error")
    if error:
        message = error.get("description") if isinstance(error, dict) else str(error)
        raise RuntimeError(f"{symbol} 공개 시세 오류: {message}")
    results = chart.get("result") or []
    if not results or not isinstance(results[0], dict):
        raise RuntimeError(f"{symbol} 공개 시세가 비어 있습니다.")
    result = results[0]
    timestamps = result.get("timestamp") or []
    quote_rows = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    rows = _format_yahoo_rows(timestamps, quote_rows.get("close") or [])
    meta = result.get("meta") or {}
    price = rows[-1]["price"] if rows else _float_or_none(meta.get("regularMarketPrice"))
    if price is None:
        raise RuntimeError(f"{symbol} 공개 시세의 현재값을 찾지 못했습니다.")
    previous = _float_or_none(meta.get("previousClose"))
    if previous is None:
        previous = _float_or_none(meta.get("chartPreviousClose"))
    if previous is None and len(rows) >= 2:
        previous = _float_or_none(rows[-2]["price"])
    change = price - previous if previous is not None else None
    change_pct = (change / previous * 100) if change is not None and previous else None
    latest_timestamp = rows[-1].get("timestamp") if rows else _utc_now()
    return {
        "status": "ok",
        "label": label or symbol,
        "symbol": symbol,
        "unit": unit,
        "source": f"Yahoo Finance · {symbol}",
        "source_url": _yahoo_quote_url(symbol),
        "fetched_at_utc": _utc_now(),
        "bar_minutes": {"1h": 60, "30m": 30, "15m": 15}.get(interval),
        "latest": {
            "timestamp": latest_timestamp,
            "price": price,
            "previous": previous,
            "change": change,
            "change_pct": change_pct,
        },
        "rows": rows[-120:],
    }


def fetch_kospi_night_reference(*, timeout: int = 15) -> dict[str, Any]:
    """Return a clearly-labelled KOSPI200 reference for the night-futures slot.

    Yahoo's public ``^KS200`` instrument is the KOSPI200 index, not a guaranteed
    live KRX night-futures contract. Keeping this as an explicit proxy prevents
    the dashboard from presenting a stale cash index as an actual futures quote.
    A licensed KRX/broker API can replace this adapter later without changing
    the dashboard contract.
    """

    item = fetch_yahoo_quote(
        "^KS200",
        label="코스피200 기준지수 · 야간선물 대체 참고",
        unit="pt",
        timeout=timeout,
    )
    item.update(
        {
            "key": "kospi_night",
            "category": "국내",
            "proxy": True,
            "warning": (
                "공개 무료 ^KS200은 KOSPI200 기준지수입니다. 실제 KRX 야간선물 체결값이 "
                "아니므로 장중·야간 갭의 참고용으로만 표시합니다."
            ),
            "night_futures_info_url": KOSPI_NIGHT_INFO_URL,
        }
    )
    return item


def _failed_market_item(spec: dict[str, str], error: Exception) -> dict[str, Any]:
    return {
        "status": "error",
        "key": spec["key"],
        "label": spec["label"],
        "symbol": spec["symbol"],
        "unit": spec["unit"],
        "category": spec["category"],
        "error": str(error)[:300],
        "source_url": _yahoo_quote_url(spec["symbol"]),
        "reason": spec.get("reason", ""),
    }


def fetch_market_snapshot(
    *,
    limit: int = 30,
    timeout: int = 15,
    quote_fetcher: Any | None = None,
    flow_fetcher: Any | None = None,
) -> dict[str, Any]:
    """Fetch the complete one-click market context with independent statuses.

    A failure in one public source is retained in ``items`` instead of aborting
    the whole snapshot. This makes outages visible and keeps partial data useful.
    ``quote_fetcher`` and ``flow_fetcher`` are injectable for deterministic tests.
    """

    fetch_quote = quote_fetcher or fetch_yahoo_quote
    fetch_flow = flow_fetcher or fetch_daum_kospi_flow
    items: dict[str, dict[str, Any]] = {}
    try:
        items["kospi_flow"] = {
            "status": "ok",
            "key": "kospi_flow",
            "label": "코스피 투자자별 수급",
            "category": "국내",
            **fetch_flow(limit=limit, timeout=timeout),
        }
    except Exception as exc:
        # Keep the dashboard useful during a Daum schema or availability
        # change, while making the fallback visible in the source label.
        if flow_fetcher is None:
            try:
                fallback = fetch_kospi_investor_flow(limit=limit, timeout=timeout)
                fallback["fallback_warning"] = (
                    "다음 금융 수급을 읽지 못해 일별 공개 대체표를 표시했습니다. "
                    "시간별·세부기관·선물 수급은 대체표에 포함되지 않습니다."
                )
                items["kospi_flow"] = {
                    "status": "ok",
                    "key": "kospi_flow",
                    "label": "코스피 투자자별 수급 · 대체표",
                    "category": "국내",
                    **fallback,
                }
            except Exception as fallback_exc:
                items["kospi_flow"] = {
                    "status": "error",
                    "key": "kospi_flow",
                    "label": "코스피 투자자별 수급",
                    "category": "국내",
                    "source_url": DAUM_FLOW_URL,
                    "error": f"다음 금융: {str(exc)[:180]} / 대체표: {str(fallback_exc)[:100]}",
                }
        else:
            items["kospi_flow"] = {
                "status": "error",
                "key": "kospi_flow",
                "label": "코스피 투자자별 수급",
                "category": "국내",
                "source_url": DAUM_FLOW_URL,
                "error": str(exc)[:300],
            }

    def fetch_reference(spec: dict[str, str]) -> dict[str, Any]:
        try:
            if spec["key"] == "kospi_night":
                item = fetch_kospi_night_reference(timeout=timeout)
            else:
                item = fetch_quote(
                    spec["symbol"],
                    label=spec["label"],
                    unit=spec["unit"],
                    timeout=timeout,
                )
                item.update(
                    {
                        "key": spec["key"],
                        "category": spec["category"],
                        "reason": spec.get("reason", ""),
                        "proxy": False,
                    }
                )
            return item
        except Exception as exc:
            return _failed_market_item(spec, exc)

    with ThreadPoolExecutor(max_workers=4) as executor:
        for spec, item in zip(MARKET_REFERENCE_SPECS, executor.map(fetch_reference, MARKET_REFERENCE_SPECS)):
            items[spec["key"]] = item

    ok_items = [item for item in items.values() if item.get("status") == "ok"]
    failed_items = [item for item in items.values() if item.get("status") != "ok"]
    warnings = [
        str(item["warning"])
        for item in items.values()
        if item.get("warning")
    ]
    return {
        "status": "ok" if ok_items else "error",
        "fetched_at_utc": _utc_now(),
        "items": items,
        "summary": {
            "total": len(items),
            "ok": len(ok_items),
            "failed": len(failed_items),
            "warnings": warnings,
        },
    }
