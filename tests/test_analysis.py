from market_psychology.analysis import analyze_message, needs_ai_reanalysis


def test_hope_is_not_forecast():
    result = analyze_message("제발 올라라")
    assert result.emotion == "hope"
    assert result.forecast == "unknown"
    assert result.stance == "hope"


def test_position_and_forecast_are_separate():
    result = analyze_message("숏뷰지만 오늘은 롱 잡았다")
    assert result.position == "mixed"
    assert result.forecast in {"bearish", "mixed", "skeptical"}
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
    assert trade.is_relevant is True
    assert trade.position == "mixed"
    assert "trade_action" in trade.expression_types
    assert shorthand.is_relevant is True
    assert shorthand.position == "short"


def test_report_bot_is_not_counted_as_human_sentiment():
    result = analyze_message(
        "코스피 5,411.72p 하락 1.93% 상승 172 보합 35 하락 700",
        author="드리고봇G",
    )
    assert result.is_bot is True
    assert result.is_relevant is False
