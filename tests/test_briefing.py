from market_psychology.briefing import infer_kostolany_stage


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
