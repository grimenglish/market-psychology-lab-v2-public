import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from market_psychology.ai import DEFAULT_MODEL, OptionalAIAnalyzer, pack_briefing_payload
from market_psychology.models import ParsedMessage
from market_psychology.storage import SQLiteRepository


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


def test_dashboard_renders_single_day_with_correct_flow_unit(tmp_path):
    db = tmp_path / "dashboard.db"
    repo = SQLiteRepository(db)
    source = repo.ensure_source("dashboard-test", "검증 표본", "open_chat", "general", True)
    repo.ingest(
        "dashboard-test",
        source,
        [ParsedMessage(datetime(2026, 12, 4, 9), "참여자", "외인 매도 기관 매수", 1)],
    )
    repo.close()
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30)
    app.secrets.update({
        "GOOGLE_SHEETS_ID": "",
        "GOOGLE_OWNER_ID": "dashboard-test",
        "OPENAI_API_KEY": "",
        "LOCAL_DB_PATH": str(db),
    })
    app.session_state["market_snapshot"] = {
        "summary": {"ok": 1, "failed": 0, "total": 1},
        "items": {
            "kospi_flow": {
                "status": "ok",
                "unit": "억원",
                "rows": [{"date": "2026-12-04", "foreign": -10103, "institutions": 5000}],
            },
        },
    }
    app.run()
    assert not app.exception
    markdown = "\n".join(item.value for item in app.markdown)
    assert "단계 보류" in markdown
    assert "-10,103억" in markdown
    assert "-10103.000조" not in markdown
    assert "A1 후기 → A2" not in markdown
