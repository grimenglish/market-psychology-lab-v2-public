"""Explainable briefing helpers for the dashboard.

The stage model is intentionally a chat-sample interpretation.  It is not a
price-based market-timing signal and should stay visibly labelled as such in
the UI.
"""

from __future__ import annotations

from typing import Any


KOSTOLANY_STAGES: tuple[dict[str, Any], ...] = (
    {
        "id": "accumulation",
        "name": "바닥·축적",
        "short": "비관 속 매집",
        "description": "비관과 회의가 남아 있지만 일부 참여자가 먼저 상승 가능성을 말하기 시작한 구간",
        "color": "#3b82f6",
    },
    {
        "id": "early_rise",
        "name": "초기 상승",
        "short": "의심 속 상승",
        "description": "상승 신호가 늘지만 아직 확신보다 의심과 검증이 함께 남아 있는 구간",
        "color": "#14b8a6",
    },
    {
        "id": "optimism",
        "name": "낙관·추세",
        "short": "상승 확산",
        "description": "상승 전망과 추세 추종 발언이 넓게 퍼지는 구간",
        "color": "#22c55e",
    },
    {
        "id": "distribution",
        "name": "분배·과열",
        "short": "도취 경계",
        "description": "상승과 도취가 강해져 기대가 가격보다 앞설 수 있는 구간",
        "color": "#f59e0b",
    },
    {
        "id": "decline",
        "name": "하락·공포",
        "short": "약세 확산",
        "description": "하락 전망과 방어적 포지션이 우세해지는 구간",
        "color": "#f97316",
    },
    {
        "id": "capitulation",
        "name": "투매·절망",
        "short": "비관의 끝",
        "description": "비관과 공포가 극단으로 몰리지만 바닥 신호가 아직 검증되지 않은 구간",
        "color": "#ef4444",
    },
)


def _count(metrics: list[dict[str, Any]], key: str) -> int:
    return sum(int(row.get(key, 0) or 0) for row in metrics)


def _weighted_polarity(metrics: list[dict[str, Any]]) -> float:
    total = _count(metrics, "classified")
    if not total:
        return 0.0
    return sum(
        float(row.get("polarity", 0.0) or 0.0)
        * int(row.get("classified", 0) or 0)
        for row in metrics
    ) / total


def infer_kostolany_stage(metrics: list[dict[str, Any]]) -> dict[str, Any]:
    """Estimate a Kostolany-egg location from explainable chat aggregates."""

    classified = _count(metrics, "classified")
    if not classified:
        stage = KOSTOLANY_STAGES[1]
        return {
            **stage,
            "index": 1,
            "confidence": 0.0,
            "bull_ratio": 0.0,
            "bear_ratio": 0.0,
            "euphoric_ratio": 0.0,
            "skeptical_ratio": 0.0,
            "momentum": 0.0,
            "sample_size": 0,
            "reason": "투자 관련 발언이 아직 없어 위치를 계산할 수 없습니다.",
        }

    bullish = _count(metrics, "bullish") + _count(metrics, "euphoric")
    bearish = _count(metrics, "bearish") + _count(metrics, "skeptical")
    euphoric = _count(metrics, "euphoric")
    skeptical = _count(metrics, "skeptical")
    bull_ratio = bullish / classified
    bear_ratio = bearish / classified
    euphoric_ratio = euphoric / classified
    skeptical_ratio = skeptical / classified

    recent = metrics[-3:]
    prior = metrics[-6:-3] if len(metrics) > 3 else metrics[:-3]
    momentum = _weighted_polarity(recent) - _weighted_polarity(prior)

    if bull_ratio >= 0.62 and euphoric_ratio >= 0.12:
        index = 3
        reason = "상승 발언과 도취 발언이 동시에 높아 기대가 과열될 수 있는 모습입니다."
    elif bear_ratio >= 0.62 and bull_ratio >= 0.10 and momentum > 0.03:
        index = 0
        reason = "비관 발언이 우세하지만 최근 상승 신호가 되살아나 축적 구간으로 추정합니다."
    elif bear_ratio >= 0.75:
        index = 5
        reason = "하락·회의 발언이 표본의 대부분을 차지해 투매·절망 쪽으로 치우쳤습니다."
    elif bear_ratio >= 0.62:
        index = 4
        reason = "하락 전망과 방어적 발언이 넓게 관측되어 약세 확산 구간으로 추정합니다."
    elif bull_ratio >= 0.62 and skeptical_ratio >= 0.10:
        index = 1
        reason = "상승 발언은 늘었지만 회의와 검증 발언도 함께 있어 초기 상승으로 봅니다."
    elif bull_ratio >= 0.55:
        index = 2
        reason = "상승 전망이 하락 전망보다 넓게 퍼져 낙관·추세 구간으로 추정합니다."
    elif abs(bull_ratio - bear_ratio) <= 0.12 and euphoric_ratio >= 0.08:
        index = 3
        reason = "방향성은 팽팽하지만 도취 발언이 보여 분배·과열 가능성을 경고합니다."
    elif bear_ratio > bull_ratio + 0.15:
        index = 4
        reason = "하락 발언이 상승 발언보다 뚜렷하게 많아 약세 쪽으로 기울었습니다."
    elif momentum > 0.03:
        index = 1
        reason = "전체 표본은 혼합이지만 최근 발언의 방향성이 개선되고 있습니다."
    elif momentum < -0.03:
        index = 4
        reason = "전체 표본은 혼합이지만 최근 발언의 방향성이 악화되고 있습니다."
    else:
        index = 2
        reason = "상승·하락 발언이 크게 벌어지지 않아 중간 구간으로 표시합니다."

    signal_strength = abs(bull_ratio - bear_ratio) + abs(momentum) * 0.5
    confidence = 0.38 + min(0.25, classified / 1000) + min(0.28, signal_strength * 0.6)
    if classified < 30:
        confidence = min(confidence, 0.55)
    confidence = round(min(0.95, confidence), 3)
    return {
        **KOSTOLANY_STAGES[index],
        "index": index,
        "confidence": confidence,
        "bull_ratio": round(bull_ratio, 4),
        "bear_ratio": round(bear_ratio, 4),
        "euphoric_ratio": round(euphoric_ratio, 4),
        "skeptical_ratio": round(skeptical_ratio, 4),
        "momentum": round(momentum, 4),
        "sample_size": classified,
        "reason": reason,
    }
