from market_psychology.analysis import analyze_message, needs_ai_reanalysis


def test_hope_is_not_forecast():
    result = analyze_message("제발 올라라")
    assert result.emotion == "hope"
    assert result.forecast == "unknown"
    assert result.stance == "hope"


def test_position_and_forecast_are_separate():
    result = analyze_message("숏뷰지만 오늘은 롱 잡았다")
    assert result.position == "long"
    assert result.forecast == "bearish"
    assert result.stance == "mixed"
    assert "position" in result.expression_types


def test_sarcasm_is_flagged_as_suspected_not_fact():
    result = analyze_message("코스피 1만 가겠네 ㅋㅋ")
    assert result.sarcasm_flag is True
    assert result.sarcasm_confidence > 0
    assert needs_ai_reanalysis(result)


def test_media_message_is_not_directional():
    result = analyze_message("사진", author="알림봇")
    assert result.is_bot is True
    assert result.is_relevant is False


def test_market_flow_and_trade_actions_are_relevant():
    flow = analyze_message("외인 던지네 기관 방어")
    trade = analyze_message("장초에 롱 샀다가 손절하고 숏 재진입")
    shorthand = analyze_message("곱 익절")

    assert flow.is_relevant is True
    assert flow.target != "general"
    assert flow.forecast == flow.position == "unknown"
    assert flow.stance == "neutral"
    assert trade.is_relevant is True
    assert trade.position == "short"
    assert "trade_action" in trade.expression_types
    assert shorthand.is_relevant is True
    assert shorthand.position == "unknown"
    assert shorthand.stance == "neutral"


def test_observation_and_quotes_do_not_create_forecasts():
    assert analyze_message("외인 매도, 기관 매수").stance == "neutral"
    assert analyze_message("지수가 오른다고 하던데").stance == "unknown"
    assert analyze_message("하락은 아님").stance != "bullish"
    assert analyze_message("코스피 상승 안 함").stance != "bullish"
    assert analyze_message("실시간으로 지수 하락 확인").is_bot is False


def test_report_bot_is_not_counted_as_human_sentiment():
    result = analyze_message(
        "코스피 5,411.72p 하락 1.93% 상승 172 보합 35 하락 700",
        author="드리고봇G",
    )
    assert result.is_bot is True
    assert result.is_relevant is False
