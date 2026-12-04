from datetime import datetime
from types import SimpleNamespace

from market_psychology.fusion import KST, assess_market_chat
from market_psychology.fusion_ui import _save_files
from market_psychology.storage import SQLiteRepository


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=KST)


def _chat(signal: float) -> dict:
    return {
        "day": "2026-12-04 11:00:00", "balanced_signal": signal,
        "recent_sample_size": 90, "eligible_rooms": 2, "recent_rooms": 2,
    }


def _market(price: float, buyers: int) -> dict:
    return {
        "fetched_at_utc": _at(4, 15, 45).isoformat(),
        "items": {
            "kospi_cash": {
                "status": "ok", "label": "코스피 현물", "bar_minutes": 60,
                "rows": [
                    {"timestamp": _at(3, 14, 30).isoformat(), "price": 5000},
                    {"timestamp": _at(4, 12, 30).isoformat(), "price": 5000},
                    {"timestamp": _at(4, 14, 30).isoformat(), "price": price},
                ],
            },
            "kospi_flow": {
                "status": "ok", "unit": "억원",
                "rows": [{"date": "2026-12-04", "foreign": buyers * 2}],
                "intraday_rows": [
                    {"time": "2026-12-04 12:00:00", "foreign": 0, "institutions": 0},
                    {"time": "2026-12-04 15:30:00", "foreign": buyers, "institutions": buyers // 2},
                ],
            },
        },
    }


def test_confirmation_can_make_a_conditional_buy_case():
    report = assess_market_chat(_chat(0.2), _market(5075, 5500), _at(4, 15, 46), live=True)
    assert report.combined is not None and report.combined > 0.24
    assert report.no_position == "분할 매수 검토"
    assert report.holding.startswith("보유")


def test_optimistic_chat_does_not_hide_corroborated_market_risk():
    report = assess_market_chat(_chat(0.25), _market(4875, -6500), _at(4, 15, 46), live=True)
    assert report.label == "심리·시장 엇갈림"
    assert report.no_position == "신규 진입 대기"
    assert report.holding == "비중 축소·매도 검토"


def test_history_ignores_prices_and_flow_from_after_the_cutoff():
    report = assess_market_chat(_chat(0.15), _market(4875, -6500), _at(4, 14))
    assert all(item.observed <= report.as_of for item in report.evidence)
    assert {item.key: item.score for item in report.evidence} == {"kospi_cash": 0.0, "cash_flow": 0.0}
    assert report.no_position == "신규 진입 대기"


def test_current_totals_are_not_mapped_to_past_midnight():
    market = _market(5075, 5500)
    market["items"]["kospi_flow"]["intraday_rows"] = []
    historical = assess_market_chat(_chat(0.25), market, _at(4, 14))
    assert historical.combined is None
    assert all(item.key != "cash_flow" for item in historical.evidence)
    live = assess_market_chat(_chat(0.25), market, _at(4, 15, 46), live=True)
    assert any(item.key == "cash_flow" and item.observed == _at(4, 15, 45) for item in live.evidence)


def test_stale_and_proxy_data_do_not_trigger_directional_actions():
    snapshot = _market(5075, 5500)
    snapshot["items"]["kospi_night"] = snapshot["items"].pop("kospi_cash")
    proxy = assess_market_chat(_chat(0.25), snapshot, _at(4, 15, 46), live=True)
    stale = assess_market_chat(_chat(0.25), _market(5075, 5500), _at(5, 11), live=True)
    for result in (proxy, stale):
        assert result.no_position == "신규 진입 대기"
        assert result.holding != "비중 축소·매도 검토"


def test_batch_preserves_room_identity_and_deduplicates_per_room(tmp_path):
    repo = SQLiteRepository(tmp_path / "rooms.db")
    content = "--------------- 2026년 12월 4일 ---------------\n[같은닉네임] [오후 1:00] 코스피 하락 예상"
    file = SimpleNamespace(name="export.txt", getvalue=lambda: content.encode())
    batch = [
        (file, "__new__", "롱 모임", "long", "open_chat", True),
        (file, "__new__", "숏 모임", "short", "open_chat", True),
    ]
    assert [row["추가"] for row in _save_files(repo, "owner", batch, {})] == [1, 1]
    assert [row["추가"] for row in _save_files(repo, "owner", batch, {})] == [0, 0]
    assert repo.overview("owner")["participants"] == 2
    repo.close()
