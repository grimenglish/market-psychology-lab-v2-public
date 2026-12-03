from market_psychology.briefing import build_participant_profiles, infer_kostolany_stage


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
