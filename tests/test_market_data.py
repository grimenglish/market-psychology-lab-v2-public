from market_psychology import market_data
from market_psychology.market_data import (
    fetch_market_snapshot,
    parse_daum_detail_rows,
    parse_daum_futures_rows,
    parse_daum_investor_rows,
    parse_kospi_flow_html,
)


def test_parse_kospi_flow_html_reads_daily_investor_rows():
    html = """
    <table>
      <tr><th>Date</th><th>Foreign</th><th>Institutions</th><th>Individuals</th><th>Pension</th></tr>
      <tr><td>2026-12-03</td><td>+0.657</td><td>+0.681</td><td>−2.28</td><td>+0.259</td></tr>
      <tr><td>2026-12-02</td><td>+1.02</td><td>−0.974</td><td>−0.932</td><td>+0.039</td></tr>
    </table>
    """

    rows = parse_kospi_flow_html(html)

    assert rows == [
        {
            "date": "2026-12-02",
            "foreign": 1.02,
            "institutions": -0.974,
            "individuals": -0.932,
            "pension": 0.039,
        },
        {
            "date": "2026-12-03",
            "foreign": 0.657,
            "institutions": 0.681,
            "individuals": -2.28,
            "pension": 0.259,
        },
    ]


def test_parse_daum_time_and_detail_rows_keeps_missing_values_unobserved():
    payload = {
        "data": [
            {
                "time": "09:30",
                "foreign": "120",
                "institution": -45,
                "individual": "-75",
                "financialInvestment": 12,
                "pensionFund": 8,
            },
            {
                "time": "10:00",
                "foreign": "130",
                "institution": -40,
                "individual": "-90",
                "financialInvestment": 15,
            },
        ]
    }

    rows = parse_daum_investor_rows(payload, unit_scale=1)
    detail_rows = parse_daum_detail_rows(payload, unit_scale=1)

    assert rows[0]["foreign"] == 120.0
    assert rows[0]["institutions"] == -45.0
    assert rows[0]["individuals"] == -75.0
    assert detail_rows[0]["financial_investment"] == 12.0
    assert detail_rows[0]["pension"] == 8.0
    assert "pension" not in detail_rows[1]


def test_fetch_market_snapshot_keeps_partial_failures_visible(monkeypatch):
    def fake_flow_fetcher(**kwargs):
        return {
            "source": "다음 금융 테스트",
            "source_url": "https://finance.daum.net/domestic/flow",
            "fetched_at_utc": "2026-12-04T00:00:00+00:00",
            "unit": "억원 · 순매수",
            "rows": [{"date": "2026-12-04", "foreign": 10.0}],
            "intraday_rows": [],
            "detail_rows": [],
            "futures": {"status": "error", "rows": []},
        }

    def fake_quote_fetcher(symbol, **kwargs):
        if symbol == "^SOX":
            raise RuntimeError("테스트용 SOX 장애")
        return {
            "status": "ok",
            "label": kwargs.get("label", symbol),
            "symbol": symbol,
            "unit": kwargs.get("unit", "pt"),
            "source": f"test · {symbol}",
            "source_url": "https://example.test/quote",
            "fetched_at_utc": "2026-12-04T00:00:00+00:00",
            "latest": {
                "timestamp": "2026-12-04T00:00:00+00:00",
                "price": 100.0,
                "previous": 99.0,
                "change": 1.0,
                "change_pct": 1.01,
            },
            "rows": [
                {"timestamp": "2026-12-03T00:00:00+00:00", "price": 99.0},
                {"timestamp": "2026-12-04T00:00:00+00:00", "price": 100.0},
            ],
        }

    monkeypatch.setattr(
        market_data,
        "fetch_kospi_night_reference",
        lambda **kwargs: fake_quote_fetcher("^KS200", label="KOSPI200", unit="pt"),
    )
    snapshot = fetch_market_snapshot(
        flow_fetcher=fake_flow_fetcher,
        quote_fetcher=fake_quote_fetcher,
    )

    assert snapshot["summary"]["total"] == 10
    assert snapshot["summary"]["ok"] == 9
    assert snapshot["summary"]["failed"] == 1
    assert snapshot["items"]["kospi_flow"]["status"] == "ok"
    assert snapshot["items"]["phlx_semiconductor"]["status"] == "error"


def test_parse_daum_production_fields_converts_won_and_keeps_futures_contracts():
    payload = {
        "code": 200,
        "data": [
            {
                "date": "2026-12-04 15:30:00",
                "individualStraightPurchasePrice": -200_000_000,
                "foreignStraightPurchasePrice": 300_000_000,
                "institutionStraightPurchasePrice": -100_000_000,
                "details": {
                    "FINANCIAL_INVESTOR": 50_000_000,
                    "PENSION_FUND": -25_000_000,
                },
            }
        ],
    }
    futures_payload = {
        "data": [
            {
                "date": "2026-12-04 15:30:00",
                "privateSettlement": 1034,
                "foreignSettlement": 6451,
                "institutionalSettlement": -7560,
                "pensionFundInvestment": -189,
            }
        ]
    }

    rows = parse_daum_investor_rows(payload)
    details = parse_daum_detail_rows(payload)
    futures = parse_daum_futures_rows(futures_payload)

    assert rows[0]["foreign"] == 3.0
    assert rows[0]["institutions"] == -1.0
    assert rows[0]["individuals"] == -2.0
    assert details[0]["financial_investment"] == 0.5
    assert details[0]["pension"] == -0.25
    assert futures[0]["foreign"] == 6451
    assert futures[0]["institutions"] == -7560
    assert futures[0]["pension"] == -189
