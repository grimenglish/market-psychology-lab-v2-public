"""Evidence-weighted market and chat assessment for broad KOSPI exposure."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo


KST = ZoneInfo("Asia/Seoul")
INTEGRATION_THRESHOLD = 0.18


@dataclass(frozen=True)
class Evidence:
    key: str
    label: str
    score: float
    reading: str
    observed: datetime


@dataclass(frozen=True)
class FusionResult:
    as_of: datetime
    chat: float | None
    market: float | None
    combined: float | None
    label: str
    reason: str
    no_position: str
    holding: str
    confirm: str
    invalidation: str
    risks: tuple[str, ...]
    evidence: tuple[Evidence, ...]


def observed_at(value: Any, *, default_tz: Any = KST) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=default_tz)).astimezone(KST)


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _bound(value: float) -> float:
    return max(-1.0, min(1.0, value))


def _last_weekday(point: datetime) -> datetime:
    while point.weekday() >= 5:
        point -= timedelta(days=1)
    return point


def _timed_flow(rows: list[dict[str, Any]], cutoff: datetime) -> tuple[datetime, dict[str, Any]] | None:
    latest = None
    session_day = _last_weekday(cutoff).date()
    for row in rows:
        when = observed_at(row.get("time") or row.get("date"))
        if when and when.time() != time.min and when.date() == session_day and when <= cutoff:
            if latest is None or when >= latest[0]:
                latest = when, row
    return latest


def _cash_flow(item: dict[str, Any], cutoff: datetime, fetched: datetime | None) -> Evidence | None:
    timed = _timed_flow(item.get("intraday_rows") or [], cutoff)
    if timed is None and fetched and fetched <= cutoff:
        # Daily totals often carry midnight timestamps. Use them only in a
        # current snapshot, with the actual fetch time as the availability time.
        rows = item.get("rows") or []
        if rows:
            row = rows[-1]
            session = observed_at(row.get("date"))
            if session and session.date() == _last_weekday(cutoff).date():
                timed = fetched, row
    if timed is None:
        return None
    when, row = timed
    unit = str(item.get("unit", ""))
    if "억원" in unit:
        multiplier = 1
    elif "조원" in unit:
        multiplier = 10_000
    else:
        return None
    legs = []
    labels = []
    for key, label, scale, weight in (
        ("foreign", "외국인", 4500, 0.65),
        ("institutions", "기관", 3000, 0.35),
    ):
        value = _number(row.get(key))
        if value is not None:
            value *= multiplier
            legs.append((_bound(value / scale), weight))
            labels.append(f"{label} {value:+,.0f}억")
    if not legs:
        return None
    return Evidence("cash_flow", "코스피 현물 수급", sum(s * w for s, w in legs), " · ".join(labels), when)


def _futures_flow(flow: dict[str, Any], cutoff: datetime) -> Evidence | None:
    futures = flow.get("futures") or {}
    if futures.get("status") != "ok":
        return None
    timed = _timed_flow(futures.get("rows") or [], cutoff)
    if timed is None:
        return None
    when, row = timed
    foreign = _number(row.get("foreign"))
    if foreign is None:
        return None
    return Evidence("futures_flow", "코스피200 선물 수급", _bound(foreign / 6500), f"외국인 {foreign:+,.0f}계약", when)


def _price_change(
    item: dict[str, Any], cutoff: datetime, *, local_close: bool = False,
) -> tuple[float, datetime] | None:
    """Use completed chart bars and a prior session/24h baseline."""
    if item.get("status") != "ok":
        return None
    minutes = item.get("bar_minutes")
    if type(minutes) is not int or minutes <= 0:
        return None
    series = []
    collected = observed_at(item.get("fetched_at_utc"), default_tz=timezone.utc)
    available_by = min(cutoff, collected) if collected else cutoff
    for row in item.get("rows") or []:
        stamp = observed_at(row.get("timestamp"), default_tz=timezone.utc)
        price = _number(row.get("price"))
        if stamp and price is not None and price > 0:
            available = stamp + timedelta(minutes=minutes)
            if available <= available_by:
                series.append((available, price))
    series.sort()
    if len(series) < 2:
        return None
    end, price = series[-1]
    if local_close:
        if end.date() != _last_weekday(cutoff).date():
            return None
        base = next((v for t, v in reversed(series[:-1]) if t.date() < end.date() and end - t <= timedelta(days=4)), None)
    else:
        if cutoff - end > timedelta(hours=38):
            return None
        anchor = end - timedelta(hours=20)
        base = next((v for t, v in reversed(series[:-1]) if t <= anchor and end - t <= timedelta(hours=44)), None)
    return ((price / base - 1) * 100, end) if base else None


def _price_evidence(
    items: dict[str, Any], key: str, cutoff: datetime, scale: float, *,
    local: bool = False, sign: int = 1,
) -> Evidence | None:
    item = items.get(key) or {}
    change = _price_change(item, cutoff, local_close=local)
    if change is None:
        return None
    value, when = change
    label = "코스피200 현물 참고" if key == "kospi_night" else str(item.get("label", key))
    return Evidence(key, label, _bound(sign * value / scale), f"{value:+.2f}%", when)


def _evidence(
    snapshot: dict[str, Any], cutoff: datetime, fetched: datetime | None,
) -> tuple[tuple[Evidence, ...], list[tuple[float, float]], dict[str, float]]:
    items = snapshot.get("items") or {}
    flow = items.get("kospi_flow") or {}
    domestic = [
        _price_evidence(items, "kospi_cash", cutoff, 2.0, local=True)
        or _price_evidence(items, "kospi_night", cutoff, 2.0, local=True),
        _cash_flow(flow, cutoff, fetched) if flow.get("status") == "ok" else None,
        _futures_flow(flow, cutoff),
    ]
    evidence = [point for point in domestic if point]
    weights = {"kospi_cash": 3.0, "kospi_night": 1.0, "cash_flow": 2.5, "futures_flow": 1.7}
    factors = [(point.score, weights[point.key]) for point in evidence]
    domestic_scores = {point.key: point.score for point in evidence}
    for specs, weight in (
        ((("nasdaq_futures", 2.0, 1), ("nasdaq_flow", 2.0, 1), ("sp500_futures", 1.8, 1), ("phlx_semiconductor", 3.0, 1)), 1.5),
        ((("usd_krw", 0.9, -1), ("vix", 12.0, -1), ("us10y", 2.5, -1)), 0.9),
    ):
        group = [
            point for key, scale, sign in specs
            if (point := _price_evidence(items, key, cutoff, scale, sign=sign))
        ]
        if group:
            factors.append((sum(point.score for point in group) / len(group), weight))
            evidence.extend(group)
    return tuple(evidence), factors, domestic_scores


def assess_market_chat(
    chat_point: dict[str, Any], snapshot: dict[str, Any], cutoff: datetime, *,
    live: bool = False,
) -> FusionResult:
    """Recalculate the same rules at the selected market/observation time."""
    cutoff = cutoff.astimezone(KST)
    fetched = observed_at(snapshot.get("fetched_at_utc"), default_tz=timezone.utc)
    evidence, factors, domestic = _evidence(snapshot, cutoff, fetched if live else None)
    market = sum(score * weight for score, weight in factors) / sum(weight for _, weight in factors) if factors else None
    chat_date = observed_at(chat_point.get("day"))
    chat = None
    risks = []
    if (
        chat_date and chat_date <= cutoff and cutoff - chat_date <= timedelta(hours=72)
        and chat_point.get("recent_sample_size", 0) >= 30
        and (chat_point.get("eligible_rooms", 0) > 0 or chat_point.get("recent_authors", 0) >= 3)
    ):
        chat = _bound(float(chat_point.get("balanced_signal", 0.0)) / 0.35)
    else:
        risks.append("채팅 표본이 얇거나 시장 시각과 차이가 큽니다.")
    if chat_point.get("chat_groups_diverge"):
        risks.append("채팅방 유형 사이에 방향 차이가 큽니다.")
    if chat is not None and chat_point.get("recent_rooms", 0) == 1:
        risks.append("채팅은 한 방의 표본입니다.")
    known_prices = {item.key: item.score for item in evidence}
    if "kospi_cash" not in domestic:
        risks.append("코스피 현물 가격 확인이 부족합니다.")
    if "kospi_night" in domestic:
        risks.append("코스피200 야간 항목은 현물 지수 참고값입니다.")
    domestic_diverges = (
        sum(score >= INTEGRATION_THRESHOLD for score in domestic.values()) > 0
        and sum(score <= -INTEGRATION_THRESHOLD for score in domestic.values()) > 0
    )
    macro_stress = any(known_prices.get(key, 0) <= -0.65 for key in ("vix", "usd_krw", "us10y"))
    if domestic_diverges:
        risks.append("국내 가격과 수급 또는 현물과 선물 수급이 엇갈립니다.")
    if macro_stress:
        risks.append("변동성·환율·금리 중 위험회피 신호가 있습니다.")
    latest_domestic = max((point.observed for point in evidence if point.key in domestic), default=None)
    stale = live and (
        not fetched or cutoff - fetched > timedelta(hours=8)
        or not latest_domestic or cutoff - latest_domestic > timedelta(hours=30)
    )
    if stale:
        risks.append("실행 판단에 쓰기에는 시장 관측이 오래됐습니다. 다음 거래의 시세를 확인하세요.")
    confirm = "코스피 현물 가격과 외국인·기관 순매수 방향을 함께 확인하세요."
    invalidation = "가격과 수급의 방향이 다시 엇갈리면 새 판정을 기다리세요."
    combined = None
    label = "자료 추가 확인"
    reason = "비교 가능한 채팅 표본과 국내 가격·수급 가운데 두 가지 이상이 필요합니다."
    no_position = "신규 진입 대기"
    holding = "보유 비중과 사전에 정한 손실 기준 점검"
    if chat is not None and market is not None and len(domestic) >= 2:
        chat_weight = 0.25
        if chat_point.get("chat_groups_diverge") or chat_point.get("recent_rooms", 0) == 1:
            chat_weight = 0.14
        combined = market * (1 - chat_weight) + chat * chat_weight
        opposed = min(chat, market) <= -INTEGRATION_THRESHOLD and max(chat, market) >= INTEGRATION_THRESHOLD
        cash_price, flows = domestic.get("kospi_cash", 0), domestic.get("cash_flow", 0)
        if opposed:
            label = "심리·시장 엇갈림"
            reason = "채팅과 시장의 방향이 반대입니다. 가격·수급 확인에 더 큰 비중을 두었습니다."
        elif combined >= INTEGRATION_THRESHOLD:
            label = "상승 확인 중"
            reason = "가격·수급과 채팅을 합친 방향이 상승 쪽으로 기울었습니다."
        elif combined <= -INTEGRATION_THRESHOLD:
            label = "위험회피 우세"
            reason = "가격·수급과 채팅을 합친 방향이 약세 쪽으로 기울었습니다."
        else:
            label = "혼합·관망"
            reason = "합산 방향의 강도가 약합니다. 시장 자료가 같은 방향으로 모이는지 확인할 구간입니다."

        if not stale and cash_price <= -0.22 and (flows <= -0.20 or domestic.get("futures_flow", 0) <= -0.30):
            holding = "비중 축소·매도 검토"
            confirm = "코스피 하락과 현물 또는 선물 매도가 이어지는지 확인하세요."
            invalidation = "지수가 회복하고 현물 수급도 개선되면 축소 근거를 재검토하세요."
        elif not (stale or opposed or domestic_diverges or macro_stress) and combined >= 0.24 and cash_price >= 0.22 and flows >= 0.20:
            no_position = "분할 매수 검토"
            holding = "보유 우선 · 추가 비중은 확인 후 검토"
            confirm = "가격 강세와 현물 순매수가 다음 관측에도 이어지는지 확인하세요."
            invalidation = "현물 수급이 매도로 돌아서거나 가격이 강세를 잃으면 매수 검토를 보류하세요."
        elif not stale and cash_price >= 0 and flows >= 0:
            holding = "보유 · 수급 재확인"
    return FusionResult(
        cutoff, chat, market, combined, label, reason, no_position, holding,
        confirm, invalidation, tuple(risks), evidence,
    )
