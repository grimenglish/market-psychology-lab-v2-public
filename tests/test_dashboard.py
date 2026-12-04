import json
from types import SimpleNamespace

from market_psychology.ai import DEFAULT_MODEL, OptionalAIAnalyzer, pack_briefing_payload
from market_psychology.briefing import build_theory_history, infer_kostolany_stage


def test_briefing_keeps_latest_rows_market_and_valid_json_under_budget():
    timeline = [
        {"id": index, "text": "상승과 하락 사이에서 포지션을 변경" * 18}
        for index in range(80)
    ]
    payload = {"chronological_timeline": timeline, "market_snapshot": {"items": {"kospi": {"unit": "억원"}}}}
    packed = pack_briefing_payload(payload, budget=7000)
    result = json.loads(packed)
    assert len(packed.encode("utf-8")) <= 7000
    assert result["market_snapshot"] == payload["market_snapshot"]
    assert result["chronological_timeline"][0]["id"] == 0
    assert result["chronological_timeline"][-1]["id"] == 79


def test_sol_chat_completion_request_and_result():
    def complete(**options):
        assert options["model"] == DEFAULT_MODEL
        assert options["reasoning_effort"] == "medium"
        assert options["max_completion_tokens"] == 6200
        assert "temperature" not in options
        answer = {
            "markdown": "근거가 부족합니다.",
            "intersection": {"code": "M0"},
            "lenses": {"kostolany": {}, "templeton": {}, "marks": {}},
        }
        return SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=json.dumps(answer)))]
        )

    analyzer = OptionalAIAnalyzer(None)
    analyzer.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=complete)))
    assert analyzer.analyze_conversation({})["intersection"]["code"] == "M0"


def test_single_day_chart_and_flow_summary():
    from app import _kostolany_history_svg, _rules_conversation_brief

    metrics = [{"day": "2026-12-04", "classified": 20, "neutral": 20, "participant_signal": 0}]
    stage = infer_kostolany_stage(metrics)
    graph = _kostolany_history_svg(build_theory_history(metrics), stage)
    flow = {"unit": "억원", "rows": [{"date": "2026-12-04", "foreign": -10103, "institutions": 5000}]}
    markdown = _rules_conversation_brief({"messages": 20, "relevant": 20}, metrics, [], flow)
    assert "단계 보류" in graph
    assert "<polyline" not in graph
    assert "-10,103억" in markdown
    assert "-10103.000조" not in markdown
