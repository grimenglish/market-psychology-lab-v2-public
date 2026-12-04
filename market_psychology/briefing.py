"""Explainable briefing helpers for the dashboard.

The stage model is intentionally a chat-sample interpretation.  It is not a
price-based market-timing signal and should stay visibly labelled as such in
the UI.
"""

from __future__ import annotations

from collections import Counter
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


def _row_signal(row: dict[str, Any]) -> float:
    """Estimate a day's directional signal without collapsing dimensions.

    Forecast/stance is the primary signal.  Position is a smaller secondary
    signal because a person can hold a long while openly expecting a decline,
    or short while merely hedging.  Older restored rows do not have the new
    context fields, so the function gracefully falls back to the original
    stance-only balance.
    """

    if "participant_signal" in row:
        return float(row["participant_signal"])
    classified = int(row.get("classified", 0) or 0)
    if not classified:
        return 0.0
    bullish = int(row.get("bullish", 0) or 0) + int(row.get("euphoric", 0) or 0)
    bearish = int(row.get("bearish", 0) or 0) + int(row.get("skeptical", 0) or 0)
    stance_balance = (bullish - bearish) / classified
    long_count = int(row.get("long_count", 0) or 0)
    short_count = int(row.get("short_count", 0) or 0)
    position_total = long_count + short_count
    if not position_total:
        return round(stance_balance, 4)
    position_balance = (long_count - short_count) / position_total
    return round(stance_balance * 0.7 + position_balance * 0.3, 4)


def _period_signal(metrics: list[dict[str, Any]]) -> float:
    signals = [_row_signal(row) for row in metrics if row.get("classified")]
    return round(sum(signals) / len(signals), 4) if signals else 0.0


def select_contrasting_profiles(
    profiles: list[dict[str, Any]],
    *,
    limit: int = 3,
    relevant_total: int | None = None,
) -> list[dict[str, Any]]:
    """Pick contrasting voices while preferring sufficiently observed authors."""

    if not profiles or limit <= 0:
        return []
    needed = min(limit, len(profiles))
    pool: list[dict[str, Any]] | None = None
    for minimum in (5, 3):
        candidate_pool = [
            profile
            for profile in profiles
            if int(profile.get("message_count", 0) or 0) >= minimum
        ]
        if len(candidate_pool) >= needed:
            pool = candidate_pool
            break
    if pool is None:
        pool = sorted(
            profiles,
            key=lambda item: int(item.get("message_count", 0) or 0),
            reverse=True,
        )[:needed]

    used: set[str] = set()

    def choose(sort_key: Any) -> dict[str, Any] | None:
        for candidate in sorted(pool or [], key=sort_key, reverse=True):
            if candidate["author_key"] not in used:
                used.add(candidate["author_key"])
                return candidate
        return None

    selected: list[dict[str, Any]] = []
    for sort_key in (
        lambda item: (item["direction_score"], item["message_count"]),
        lambda item: (-item["direction_score"], item["message_count"]),
        lambda item: (-abs(item["direction_score"]), item["message_count"]),
    ):
        candidate = choose(sort_key)
        if candidate:
            selected.append(candidate)
    role_keys = ("optimistic_anchor", "cautious_anchor", "balanced_observer")
    denominator = relevant_total or sum(
        int(profile.get("message_count", 0) or 0) for profile in profiles
    )
    for index, profile in enumerate(selected[:limit]):
        profile["role"] = role_keys[index] if index < len(role_keys) else "observer"
        profile["sample_share"] = round(
            int(profile.get("message_count", 0) or 0) / max(1, denominator), 4
        )
        profile["sample_quality"] = (
            "표본 충분"
            if int(profile.get("message_count", 0) or 0) >= 5
            else "참고용 표본"
        )
    return selected[:limit]


def build_participant_profiles(
    rows: list[dict[str, Any]],
    *,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Build the same contrasting profiles from already-loaded analysis rows.

    This is also the compatibility path for a long-lived Streamlit cache that
    still holds an older repository object after a code-only deployment.
    """

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        try:
            if not int(row.get("is_relevant", 0) or 0) or int(row.get("is_bot", 0) or 0):
                continue
        except (TypeError, ValueError):
            continue
        author_key = str(row.get("author_key") or row.get("author_alias") or "")
        if not author_key:
            continue
        grouped.setdefault(author_key, []).append(row)
    if not grouped:
        return []

    relevant_total = sum(len(items) for items in grouped.values())
    profiles: list[dict[str, Any]] = []
    for author_key, author_rows in grouped.items():
        ordered = sorted(
            author_rows,
            key=lambda item: str(item.get("event_at", "")),
            reverse=True,
        )
        stance_counts = Counter(str(row.get("stance", "unknown")) for row in author_rows)
        position_counts = Counter(
            str(row.get("position"))
            for row in author_rows
            if str(row.get("position")) not in {"unknown", ""}
        )
        target_counts = Counter(
            str(row.get("target"))
            for row in author_rows
            if str(row.get("target")) not in {"general", ""}
        )
        horizon_counts = Counter(
            str(row.get("horizon"))
            for row in author_rows
            if str(row.get("horizon")) not in {"unknown", ""}
        )
        emotion_counts = Counter(
            str(row.get("emotion"))
            for row in author_rows
            if str(row.get("emotion")) not in {"unknown", ""}
        )
        evidence = [
            {
                "event_at": str(row.get("event_at", "")),
                "text": str(row.get("text_redacted", "")),
                "stance": str(row.get("stance", "unknown")),
                "position": str(row.get("position", "unknown")),
                "confidence": round(float(row.get("confidence", 0.0) or 0.0), 3),
                "sarcasm_flag": bool(row.get("sarcasm_flag", 0)),
                "rationale": str(row.get("rationale", "") or ""),
            }
            for row in ordered[:3]
        ]
        bullish_count = sum(
            1
            for row in author_rows
            if str(row.get("stance")) in {"bullish", "euphoric"}
        )
        bearish_count = sum(
            1
            for row in author_rows
            if str(row.get("stance")) in {"bearish", "skeptical"}
        )
        polarity_values = [float(row.get("polarity_score", 0.0) or 0.0) for row in author_rows]
        confidence_values = [float(row.get("confidence", 0.0) or 0.0) for row in author_rows]
        profiles.append(
            {
                "author_key": author_key,
                "author_alias": str(ordered[0].get("author_alias", author_key)),
                "message_count": len(author_rows),
                "bullish_count": bullish_count,
                "bearish_count": bearish_count,
                "mixed_count": sum(
                    1
                    for row in author_rows
                    if str(row.get("stance")) in {"mixed", "neutral", "hope"}
                ),
                "directional_count": bullish_count + bearish_count,
                "direction_score": round(
                    (bullish_count - bearish_count) / max(1, len(author_rows)), 4
                ),
                "avg_polarity": round(sum(polarity_values) / max(1, len(polarity_values)), 4),
                "avg_confidence": round(sum(confidence_values) / max(1, len(confidence_values)), 4),
                "active_days": len({str(row.get("event_at", ""))[:10] for row in author_rows}),
                "last_event_at": str(ordered[0].get("event_at", "")),
                "stance_counts": dict(stance_counts),
                "position_counts": dict(position_counts),
                "target_counts": dict(target_counts),
                "horizon_counts": dict(horizon_counts),
                "emotion_counts": dict(emotion_counts),
                "latest": evidence[0] if evidence else {},
                "evidence": evidence,
            }
        )

    return select_contrasting_profiles(
        profiles,
        limit=limit,
        relevant_total=relevant_total,
    )


def infer_kostolany_stage(metrics: list[dict[str, Any]]) -> dict[str, Any]:
    """Estimate a Kostolany-egg location from explainable chat aggregates."""

    metrics = sorted((row for row in metrics if row.get("classified")), key=lambda row: row.get("day", ""))
    classified = _count(metrics, "classified")
    if not classified:
        stage = KOSTOLANY_STAGES[1]
        return {
            **stage,
            "index": 1,
            "name": "미관측",
            "short": "분류 표본 없음",
            "confidence": 0.0,
            "bull_ratio": 0.0,
            "bear_ratio": 0.0,
            "euphoric_ratio": 0.0,
            "skeptical_ratio": 0.0,
            "momentum": 0.0,
            "sample_size": 0,
            "observed_days": 0,
            "reason": "투자 관련 발언이 아직 없어 위치를 계산할 수 없습니다.",
        }

    if len(metrics) > 3:
        recent = metrics[-3:]
        prior = metrics[-6:-3]
    elif len(metrics) > 1:
        recent = metrics[-1:]
        prior = metrics[:-1]
    else:
        recent = metrics
        prior = []
    recent_total = _count(recent, "classified")
    euphoric_ratio = _count(recent, "euphoric") / recent_total
    skeptical_ratio = _count(recent, "skeptical") / recent_total
    bull_ratio = _count(recent, "bullish") / recent_total + euphoric_ratio
    bear_ratio = _count(recent, "bearish") / recent_total + skeptical_ratio
    recent_signal = _period_signal(recent)
    balanced_signals = [float(row.get("balanced_signal", _row_signal(row))) for row in recent]
    signals_by_group: dict[str, list[float]] = {}
    for row in recent:
        for group, score in row.get("group_signals", {}).items():
            signals_by_group.setdefault(group, []).append(score)
    group_signals = [sum(values) / len(values) for values in signals_by_group.values()]
    prior_signal = _period_signal(prior)
    # Keep the old polarity measure for backwards-compatible history exports,
    # but use the context-aware signal for turning points.
    momentum = recent_signal - prior_signal if prior else 0.0
    sufficient_comparison = _count(recent, "classified") >= 20 and _count(prior, "classified") >= 20
    negative_reversal = sufficient_comparison and prior_signal >= 0.08 and recent_signal <= -0.08
    positive_reversal = sufficient_comparison and prior_signal <= -0.08 and recent_signal >= 0.08
    transition_code = ""
    risk_code = ""

    if negative_reversal:
        # This is the situation the reference ChatGPT analysis called
        # "A1 재검증 / B3 회귀 위험": the older accumulation/early-rise idea
        # is being tested by a recent change in speech and positions.  Do not
        # jump straight to capitulation from a single bad session.
        index = 1
        transition_code = "A1 재검증"
        risk_code = "B3 회귀 위험"
        reason = "참여자별 방향 점수가 이전 구간의 상승 우세에서 최근 구간의 하락 우세로 바뀌었습니다."
    elif positive_reversal:
        index = 1
        transition_code = "B3 회복 시도"
        reason = "참여자별 방향 점수가 이전 구간의 하락 우세에서 최근 구간의 상승 우세로 바뀌었습니다."
    elif bull_ratio >= 0.62 and euphoric_ratio >= 0.12 and recent_signal >= 0.12:
        index = 3
        reason = "상승 발언과 도취 발언이 동시에 높아 기대가 과열될 수 있는 모습입니다."
    elif bear_ratio >= 0.62 and bull_ratio >= 0.10 and momentum > 0.03:
        index = 0
        reason = "비관 발언이 우세하지만 최근 상승 신호가 되살아나 축적 구간으로 추정합니다."
    elif bear_ratio >= 0.75 and recent_signal <= -0.2:
        index = 5
        reason = "하락·회의 발언이 표본의 대부분을 차지해 투매·절망 쪽으로 치우쳤습니다."
    elif bear_ratio >= 0.62 and recent_signal <= -0.10:
        index = 4
        reason = "하락 전망과 방어적 발언이 넓게 관측되어 약세 확산 구간으로 추정합니다."
    elif bull_ratio >= 0.62 and skeptical_ratio >= 0.10:
        index = 1
        reason = "상승 발언은 늘었지만 회의와 검증 발언도 함께 있어 초기 상승으로 봅니다."
    elif bull_ratio >= 0.55 and recent_signal >= 0.10:
        index = 2
        reason = "상승 전망이 하락 전망보다 넓게 퍼져 낙관·추세 구간으로 추정합니다."
    elif abs(bull_ratio - bear_ratio) <= 0.12 and euphoric_ratio >= 0.08 and recent_signal >= 0.08:
        index = 3
        reason = "방향성은 팽팽하지만 도취 발언이 보여 분배·과열 가능성을 경고합니다."
    elif recent_signal <= -0.12:
        index = 4
        reason = "하락 발언이 상승 발언보다 뚜렷하게 많아 약세 쪽으로 기울었습니다."
    elif momentum > 0.03:
        index = 1
        reason = "전체 표본은 혼합이지만 최근 발언의 방향성이 개선되고 있습니다."
    elif momentum < -0.03:
        index = 4
        reason = "전체 표본은 혼합이지만 최근 발언의 방향성이 악화되고 있습니다."
    elif recent_signal >= 0.055:
        index = 1
        reason = "상승 쪽으로 소폭 기울었습니다. 방향이 이어지는지는 추가 관측이 필요합니다."
    else:
        index = 2
        reason = "뚜렷한 방향을 정하기에 근거가 부족합니다."

    signal_strength = abs(bull_ratio - bear_ratio) + abs(momentum) * 0.5
    confidence = 0.38 + min(0.25, classified / 1000) + min(0.28, signal_strength * 0.6)
    if classified < 30:
        confidence = min(confidence, 0.55)
    if not prior and not (bull_ratio >= 0.55 or bear_ratio >= 0.62):
        confidence = min(confidence, 0.51)
    if negative_reversal or positive_reversal:
        confidence = min(confidence, 0.72)
    authors = sum(int(row.get("authors", 0) or 0) for row in recent)
    if authors and authors < 3:
        confidence = min(confidence, 0.55)
    context_total = sum(int(row.get("classified", 0) or 0) for row in recent)
    quote_rate = sum(int(row.get("quote_count", 0) or 0) for row in recent) / max(1, context_total)
    sarcasm_rate = sum(int(row.get("sarcasm_count", 0) or 0) for row in recent) / max(1, context_total)
    if quote_rate > 0.25 or sarcasm_rate > 0.25:
        confidence = min(confidence, 0.62)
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
        "recent_signal": round(recent_signal, 4),
        "balanced_signal": round(sum(balanced_signals) / len(balanced_signals), 4),
        "chat_groups_diverge": bool(group_signals and min(group_signals) <= -0.08 and max(group_signals) >= 0.08),
        "recent_rooms": max(int(row.get("room_count", 0)) for row in recent),
        "eligible_rooms": max(int(row.get("eligible_room_count", 0)) for row in recent),
        "prior_signal": round(prior_signal, 4),
        "negative_reversal": negative_reversal,
        "positive_reversal": positive_reversal,
        "transition_code": transition_code,
        "risk_code": risk_code,
        "recent_authors": authors,
        "recent_sample_size": recent_total,
        "recent_positive": _count(recent, "bullish") + _count(recent, "euphoric"),
        "recent_negative": _count(recent, "bearish") + _count(recent, "skeptical"),
        "has_prior_period": bool(prior),
        "recent_quote_rate": round(quote_rate, 4),
        "recent_sarcasm_rate": round(sarcasm_rate, 4),
        "sample_size": classified,
        "observed_days": len(metrics),
        "latest_day": recent[-1].get("day", ""),
        "stage_unclear": index == 2 and recent_signal < 0.10,
        "reason": reason,
    }


def infer_intersection_state(stage: dict[str, Any]) -> dict[str, Any]:
    """Translate the three lenses into one compact, explainable UI code.

    The A/B/C code is a product-facing summary, not an established market
    classification.  It keeps the dashboard decisive while preserving the
    underlying Kostolany, Templeton, and Marks readings beside it.
    """

    bull_ratio = float(stage.get("bull_ratio", 0.0) or 0.0)
    bear_ratio = float(stage.get("bear_ratio", 0.0) or 0.0)
    euphoric_ratio = float(stage.get("euphoric_ratio", 0.0) or 0.0)
    kostolany_index = int(stage.get("index", 1))

    signal = float(stage.get("recent_signal", bull_ratio - bear_ratio) or 0.0)
    recent_euphoric = float(stage.get("recent_euphoric_ratio", euphoric_ratio) or 0.0)
    if signal >= 0.32 and (euphoric_ratio >= 0.12 or recent_euphoric >= 0.12):
        templeton_stage = "도취"
    elif signal >= 0.16:
        templeton_stage = "낙관"
    elif signal <= -0.28:
        templeton_stage = "비관"
    else:
        templeton_stage = "회의"

    pendulum = round(signal * 100, 1)
    if pendulum >= 12:
        marks_stage = "위험선호 쪽"
        marks_code = "H+"
    elif pendulum <= -12:
        marks_stage = "위험회피 쪽"
        marks_code = "H-"
    else:
        marks_stage = "중립·균형"
        marks_code = "H0"

    transition_code = str(stage.get("transition_code", "") or "")
    risk_code = str(stage.get("risk_code", "") or "")
    if not stage.get("sample_size"):
        code, label, summary = "—", "미관측", "분류된 투자 발언이 쌓이면 현재 위치를 표시합니다."
        templeton_stage, marks_stage, marks_code = "미관측", "미관측", "—"
    elif transition_code == "A1 재검증":
        code, label = "A1", "A1 재검증 · B3 회귀 위험"
        summary = "이전 구간은 상승 쪽, 최근 구간은 하락 쪽으로 이동했습니다. 가격과 수급으로 확인할 구간입니다."
    elif transition_code == "B3 회복 시도":
        code, label = "B3", "B3 회복 시도 · 확인 필요"
        summary = "공포 이후 반등·매수 발언이 늘었지만 회복이 추세 전환인지 단기 반등인지 아직 분리해야 합니다."
    elif kostolany_index >= 5:
        code, label = "C2", "투매·절망"
        summary = "세 관점의 교집합은 방어가 우선인 약세 극단입니다. 공포와 실제 훼손을 분리해 확인해야 합니다."
    elif kostolany_index >= 4:
        code, label = "C1", "약세 확산·방어"
        summary = "세 관점의 교집합은 약세와 방어 심리입니다. 하락 전망이 실제 정보 훼손인지 점검해야 합니다."
    elif kostolany_index == 3 or templeton_stage == "도취":
        code, label = "B1", "분배·과열 경계"
        summary = "상승 기대가 과열 쪽으로 기울 수 있는 교집합입니다. 추격보다 기대와 가치의 간격을 확인해야 합니다."
    elif kostolany_index == 2 and templeton_stage == "낙관":
        code, label = "A2", "상승 확산·낙관"
        summary = "상승 전망이 넓게 확산되는 교집합입니다. 낙관이 실제 정보보다 앞서는지 확인해야 합니다."
    elif not stage.get("stage_unclear") and kostolany_index in {0, 1, 2} and templeton_stage in {"회의", "낙관"}:
        code, label = "A1", "상승 기대·확신 부족"
        summary = "상승 가능성은 보이지만 세 관점 모두 확신이나 과열로 단정하지 않습니다. 확인과 포지션 크기가 핵심입니다."
    else:
        code, label = "M0", "혼합·관망"
        summary = "관측된 발언으로는 세 관점에서 공통으로 강한 방향을 확인하기 어렵습니다."

    # A consented ChatGPT pass may provide a structured contextual overlay.
    # Rules remain the fallback, while the overlay keeps the graph and the
    # generated narrative on the same current position.
    ai_intersection = stage.get("ai_intersection")
    if isinstance(ai_intersection, dict):
        code = str(ai_intersection.get("code") or code)
        label = str(ai_intersection.get("label") or label)
        summary = str(ai_intersection.get("summary") or summary)
    ai_templeton = str(stage.get("ai_templeton_stage", "") or "")
    if ai_templeton in {"비관", "회의", "낙관", "도취"}:
        templeton_stage = ai_templeton
    ai_marks_axis = stage.get("ai_marks_axis")
    if ai_marks_axis is not None:
        try:
            pendulum = round(max(-100.0, min(100.0, float(ai_marks_axis))), 1)
        except (TypeError, ValueError):
            pass
    if pendulum >= 12:
        marks_stage = "위험선호 쪽"
        marks_code = "H+"
    elif pendulum <= -12:
        marks_stage = "위험회피 쪽"
        marks_code = "H-"
    else:
        marks_stage = "중립·균형"
        marks_code = "H0"

    if not stage.get("sample_size"):
        marks_stage, marks_code = "미관측", "—"
    templeton_code = {"비관": "T0", "회의": "T1", "낙관": "T2", "도취": "T3"}.get(templeton_stage, "—")
    return {
        "code": code,
        "label": label,
        "summary": summary,
        "confidence": float(stage.get("confidence", 0.0) or 0.0),
        "sample_size": int(stage.get("sample_size", 0) or 0),
        "pendulum": pendulum,
        "transition_code": transition_code,
        "risk_code": risk_code,
        "recent_signal": signal,
        "marks_stage": marks_stage,
        "templeton_stage": templeton_stage,
        "axes": {
            "kostolany": "단계 미확정" if stage.get("stage_unclear") else "미관측" if not stage.get("sample_size") else f"K{kostolany_index} · {stage.get('name', '미관측')}",
            "templeton": f"{templeton_code} · {templeton_stage}",
            "marks": f"{marks_code} · {marks_stage}",
        },
    }


def _daily_direction_score(row: dict[str, Any]) -> float:
    classified = int(row.get("classified", 0) or 0)
    if not classified:
        return 0.0
    bullish = int(row.get("bullish", 0) or 0) + int(row.get("euphoric", 0) or 0)
    bearish = int(row.get("bearish", 0) or 0) + int(row.get("skeptical", 0) or 0)
    return round((bullish - bearish) / classified, 4)


def build_theory_history(
    metrics: list[dict[str, Any]],
    *,
    limit: int = 45,
) -> list[dict[str, Any]]:
    """Build date-by-date positions for the three explainable theory views.

    Each day is evaluated with the same rules used for the current dashboard
    using only messages observed up to that day. This makes the final point
    exactly match the current dashboard while keeping the trajectory free of
    future-information leakage. It is deliberately a chat-sample trajectory,
    not a price or trading signal.
    """

    ordered = sorted(
        [row for row in metrics if row.get("day") and row.get("classified")],
        key=lambda row: str(row.get("day", "")),
    )
    if not ordered or limit <= 0:
        return []

    history: list[dict[str, Any]] = []
    for index in range(max(0, len(ordered) - limit), len(ordered)):
        row = ordered[index]
        window = ordered[: index + 1]
        stage = infer_kostolany_stage(window)
        history.append(theory_history_point(str(row["day"]), row, stage))
    return history


def theory_history_point(
    observed_at: str, row: dict[str, Any], stage: dict[str, Any]
) -> dict[str, Any]:
    state = infer_intersection_state(stage)
    pendulum = state["pendulum"]
    return {
        "day": observed_at,
        "direction_score": _daily_direction_score(row),
        "polarity": round(float(row.get("polarity", 0.0) or 0.0), 4),
        "confidence": state["confidence"],
        "sample_size": int(row.get("classified", 0) or 0),
        "kostolany_index": int(stage.get("index", 1)),
        "stage_unclear": bool(stage.get("stage_unclear")),
        "lens_code": stage.get("lens_code"),
        "kostolany_name": str(stage.get("name", "미관측")),
        "kostolany_short": str(stage.get("short", "미관측")),
        "templeton_stage": state["templeton_stage"],
        "templeton_code": state["axes"]["templeton"].split(" · ", 1)[0],
        "marks_pendulum": pendulum,
        "marks_stage": state["marks_stage"],
        "marks_code": state["axes"]["marks"].split(" · ", 1)[0],
        "intersection_code": state["code"],
        "intersection_label": state["label"],
        "transition_code": state["transition_code"],
        "risk_code": state["risk_code"],
        "recent_signal": state["recent_signal"],
        "balanced_signal": stage.get("balanced_signal", state["recent_signal"]),
        "chat_groups_diverge": bool(stage.get("chat_groups_diverge")),
        "recent_rooms": int(stage.get("recent_rooms", 0)),
        "eligible_rooms": int(stage.get("eligible_rooms", 0)),
        "recent_authors": int(stage.get("recent_authors", 0)),
        "reason": str(stage.get("reason") or ""),
        "positive": int(stage.get("recent_positive", 0)),
        "negative": int(stage.get("recent_negative", 0)),
        "recent_sample_size": int(stage.get("recent_sample_size", 0)),
        "prior_signal": stage.get("prior_signal") if stage.get("has_prior_period") else None,
    }
