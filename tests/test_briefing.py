from market_psychology.briefing import (
    build_theory_history,
    build_participant_profiles,
    infer_intersection_state,
    infer_kostolany_stage,
)


def test_kostolany_stage_marks_euphoria_as_distribution():
    metrics = [
        {
            "day": "2026-12-01",
            "classified": 100,
            "bullish": 58,
            "euphoric": 18,
            "bearish": 10,
            "skeptical": 4,
            "polarity": 0.42,
        }
    ]

    stage = infer_kostolany_stage(metrics)

    assert stage["id"] == "distribution"
    assert stage["sample_size"] == 100
    assert stage["confidence"] > 0


def test_kostolany_stage_marks_empty_sample_without_overclaiming():
    stage = infer_kostolany_stage([])

    assert stage["sample_size"] == 0
    assert stage["confidence"] == 0.0
    assert "계산할 수 없습니다" in stage["reason"]


def test_intersection_state_exposes_a1_when_expectation_leads_confidence():
    stage = {
        "index": 2,
        "name": "낙관·추세",
        "confidence": 0.673,
        "sample_size": 45547,
        "bull_ratio": 0.094,
        "bear_ratio": 0.023,
        "euphoric_ratio": 0.0002,
    }

    state = infer_intersection_state(stage)

    assert state["code"] == "A1"
    assert state["templeton_stage"] == "회의"
    assert state["marks_stage"] == "중립·균형"
    assert state["axes"]["kostolany"].startswith("K2")


def test_theory_history_keeps_dates_and_three_lens_positions():
    metrics = [
        {
            "day": "2026-11-25",
            "classified": 20,
            "bullish": 3,
            "euphoric": 0,
            "bearish": 10,
            "skeptical": 4,
            "polarity": -0.35,
            "confidence": 0.62,
        },
        {
            "day": "2026-12-04",
            "classified": 30,
            "bullish": 15,
            "euphoric": 2,
            "bearish": 4,
            "skeptical": 2,
            "polarity": 0.25,
            "confidence": 0.71,
        },
    ]

    history = build_theory_history(metrics)

    assert [row["day"] for row in history] == ["2026-11-25", "2026-12-04"]
    assert history[0]["marks_code"] == "H-"
    assert history[1]["templeton_code"] in {"T1", "T2"}
    assert "kostolany_index" in history[1]


def test_profile_builder_supports_cached_recent_analysis_rows():
    rows = []
    for index, (author, stance, position) in enumerate(
        [
            ("참여자-상승", "bullish", "long"),
            ("참여자-상승", "bullish", "long"),
            ("참여자-하락", "bearish", "short"),
            ("참여자-하락", "bearish", "short"),
            ("참여자-관망", "mixed", "flat"),
        ]
    ):
        rows.append(
            {
                "author_alias": author,
                "event_at": f"2026-12-01 09:0{index}",
                "text_redacted": f"근거 발언 {index}",
                "stance": stance,
                "position": position,
                "target": "시장",
                "horizon": "short",
                "emotion": "unknown",
                "polarity_score": 0.5 if stance == "bullish" else -0.5 if stance == "bearish" else 0,
                "confidence": 0.7,
                "is_relevant": 1,
                "is_bot": 0,
                "sarcasm_flag": 0,
                "rationale": "규칙 근거",
            }
        )

    profiles = build_participant_profiles(rows)

    assert len(profiles) == 3
    assert profiles[0]["role"] == "optimistic_anchor"
    assert profiles[1]["role"] == "cautious_anchor"
    assert profiles[2]["role"] == "balanced_observer"


def test_recent_reversal_is_not_reported_as_plain_optimism():
    metrics = [
        {
            "day": "2026-12-01",
            "classified": 100,
            "bullish": 45,
            "euphoric": 0,
            "bearish": 12,
            "skeptical": 3,
            "long_count": 35,
            "short_count": 8,
            "authors": 20,
        },
        {
            "day": "2026-12-02",
            "classified": 100,
            "bullish": 8,
            "euphoric": 0,
            "bearish": 48,
            "skeptical": 12,
            "long_count": 8,
            "short_count": 34,
            "authors": 25,
        },
    ]

    stage = infer_kostolany_stage(metrics)
    state = infer_intersection_state(stage)

    assert stage["transition_code"] == "A1 재검증"
    assert stage["risk_code"] == "B3 회귀 위험"
    assert "재검증" in state["label"]


def test_single_day_and_missing_data_do_not_assert_a_transition():
    assert infer_intersection_state(infer_kostolany_stage([]))["label"] == "미관측"
    stage = infer_kostolany_stage([{"day": "2026-12-04", "classified": 100, "bullish": 12, "bearish": 10}])
    assert stage["momentum"] == 0
    assert stage["transition_code"] == ""
    assert infer_intersection_state(stage)["code"] == "M0"
