from __future__ import annotations

import re
from collections.abc import Iterable

from .models import AnalysisResult, ParsedMessage


ANALYZER_VERSION = "hybrid-rules-3.0.0"

# These are deliberately small, auditable seed dictionaries. They can be
# extended in the UI later without changing the database schema.
BULLISH = (
    "상승",
    "오른다",
    "오를",
    "오르네",
    "떡상",
    "반등",
    "돌파",
    "신고가",
    "상방",
    "롱뷰",
    "상승 전망",
    "간다",
    "불장",
    "회복",
    "양봉",
    "지지",
    "방어",
    "사는중",
    "사고있",
    "줍",
    "신뢰 회복",
)
BEARISH = (
    "하락",
    "떨어",
    "빠진",
    "떡락",
    "폭락",
    "하방",
    "숏뷰",
    "하락 전망",
    "떨어질",
    "빠질",
    "폭락할",
    "꽂",
    "쳐박",
    "망한다",
    "빠지",
    "밀리",
    "음봉",
    "던지",
    "팔기",
    "팔고",
    "지지 철회",
    "데드캣",
    "저점",
    "무너",
    "추가 하락",
    "개망",
    "망했",
)
SKEPTICAL = (
    "구라롱",
    "가짜 상승",
    "개미꼬시",
    "개미 꼬시",
    "속지",
    "못 믿",
    "못믿",
    "상승 불신",
    "휩쏘",
    "낚시",
)
HOPEFUL = (
    "제발 올라",
    "올라라",
    "오르면 좋",
    "기도",
    "살려줘",
    "버텨줘",
)
FEARFUL = ("무섭", "공포", "불안", "두렵", "패닉", "힘들", "절망")
GREEDY = ("신났", "도취", "몰빵", "추격매수", "추격 매수", "풀매수", "불장")
FRUSTRATED = ("짜증", "화난", "답답", "억울", "물렸", "손실")
POSITION_TERMS = (
    "롱",
    "숏",
    "매수",
    "매도",
    "손절",
    "익절",
    "진입",
    "청산",
    "포지션",
    "레버",
    "곱버스",
    "인버스",
    "곱버",
    "곱 익절",
    "손절",
    "익절",
    "재진입",
    "탑승",
    "물타",
    "추매",
    "평단",
    "보유",
    "전환",
)
TARGET_TERMS = (
    "코스피",
    "코스닥",
    "나스닥",
    "S&P",
    "반도체",
    "삼성전자",
    "하이닉스",
    "선물",
    "환율",
    "비트코인",
    "시장",
    "외인",
    "외국인",
    "기관",
    "금투",
    "연기금",
    "ETF",
    "인버스",
    "레버리지",
    "수급",
    "음봉",
    "양봉",
    "지지",
    "저점",
    "고점",
    "평단",
    "닉스",
    "삼전",
)
BOT_MARKERS = (
    "사진",
    "동영상",
    "이모티콘",
    "파일",
    "삭제된 메시지",
    "dreago.kr",
    "시가총액",
    "매수금액 / 평단",
)
SARCASM_MARKERS = (
    "ㅋㅋ",
    "ㅎㅎ",
    "구라",
    "개미꼬시",
    "개미 꼬시",
    "대풀",
    "코스피 1만",
    "코스피 10만",
    "가겠네",
    "이겠네",
    "라네",
)


def _hits(text: str, terms: Iterable[str]) -> list[str]:
    return [term for term in terms if term.casefold() in text.casefold()]


def _contains_any(text: str, terms: Iterable[str]) -> bool:
    return bool(_hits(text, terms))


def _negated_hits(text: str, terms: Iterable[str]) -> list[str]:
    """Return terms that are explicitly denied or treated as unreliable.

    KakaoTalk messages frequently compress a full sentence into forms such as
    ``상승 안 함``, ``오른다는 건 구라`` or ``하락은 아님``.  A plain
    substring counter would count the first keyword in the wrong direction.
    The window is intentionally small and auditable; uncertain cases remain
    eligible for the optional AI review instead of being force-corrected.
    """

    negations = ("안", "못", "않", "아니", "의심", "구라", "가짜", "실패", "회귀")
    found: list[str] = []
    lowered = text.casefold()
    for term in terms:
        start = 0
        needle = term.casefold()
        while True:
            index = lowered.find(needle, start)
            if index < 0:
                break
            prefix = lowered[max(0, index - 10) : index]
            if any(marker.casefold() in prefix for marker in negations):
                found.append(term)
                break
            start = index + max(1, len(needle))
    return list(dict.fromkeys(found))


def _extract_target(text: str) -> str:
    hits = _hits(text, TARGET_TERMS)
    if hits:
        return ", ".join(dict.fromkeys(hits))
    ticker = re.search(r"(?<!\d)\d{6}(?!\d)", text)
    return ticker.group(0) if ticker else "general"


def _extract_horizon(text: str) -> str:
    if _contains_any(text, ("오늘", "지금", "장중", "내일", "단타", "초단기")):
        return "short"
    if _contains_any(text, ("이번주", "이번 주", "다음주", "다음 주", "단기")):
        return "short"
    if _contains_any(text, ("한달", "한 달", "분기", "몇달", "몇 달", "중기")):
        return "medium"
    if _contains_any(text, ("장기", "내년", "몇년", "몇 년", "길게")):
        return "long"
    return "unknown"


def _extract_position(text: str) -> tuple[str, list[str]]:
    long_hits = _hits(
        text,
        ("롱", "매수", "레버", "롱포지션", "상방", "줍", "탑승", "물타", "추매"),
    )
    short_hits = _hits(
        text,
        (
            "숏",
            "매도",
            "곱버스",
            "곱버",
            "인버스",
            "숏포지션",
            "하방",
            "공매도",
        ),
    )
    # KakaoTalk traders often abbreviate 곱버스 as simply "곱".  Keep this
    # narrowly bounded so a nickname such as "곱곱" is not treated as a trade.
    if re.search(r"(?<![가-힣])곱(?:버|\s|$)", text):
        short_hits.append("곱")
    terms = list(dict.fromkeys(long_hits + short_hits))
    if long_hits and short_hits:
        return "mixed", terms
    if long_hits:
        return "long", terms
    if short_hits:
        return "short", terms
    if _contains_any(text, ("관망", "현금", "포지션 없음")):
        return "flat", ["관망"]
    return "unknown", terms


def _extract_emotion(text: str) -> tuple[str, list[str]]:
    fear = _hits(text, FEARFUL)
    greed = _hits(text, GREEDY)
    frustration = _hits(text, FRUSTRATED)
    hope = _hits(text, HOPEFUL)
    labels = fear + greed + frustration + hope
    if sum(bool(value) for value in (fear, greed, frustration, hope)) > 1:
        return "mixed", list(dict.fromkeys(labels))
    if fear:
        return "fear", fear
    if greed:
        return "greed", greed
    if frustration:
        return "frustration", frustration
    if hope:
        return "hope", hope
    return "unknown", []


def _forecast(
    text: str,
    bull_hits: list[str],
    bear_hits: list[str],
    skeptical_hits: list[str],
) -> tuple[str, list[str]]:
    # Explicit disbelief is kept separate from a plain bearish forecast.
    if skeptical_hits:
        return "skeptical", skeptical_hits
    if bull_hits and bear_hits:
        return "mixed", list(dict.fromkeys(bull_hits + bear_hits))
    if bull_hits:
        if _contains_any(text, ("도취", "무조건", "끝없이", "천장 없음")):
            return "euphoric", bull_hits
        return "bullish", bull_hits
    if bear_hits:
        return "bearish", bear_hits
    return "unknown", []


def _sarcasm(text: str, forecast: str, skeptical_hits: list[str]) -> tuple[bool, float, list[str]]:
    hits = _hits(text, SARCASM_MARKERS)
    if skeptical_hits:
        hits.extend(skeptical_hits)
    hits = list(dict.fromkeys(hits))
    if not hits:
        return False, 0.0, []
    confidence = min(0.95, 0.35 + 0.15 * len(hits))
    if forecast in ("bullish", "euphoric") and len(hits) >= 1:
        confidence = min(0.98, confidence + 0.15)
    return confidence >= 0.5, confidence, hits


def analyze_message(message: ParsedMessage | str, author: str = "") -> AnalysisResult:
    text = message.text if isinstance(message, ParsedMessage) else str(message)
    text = text.strip()
    bot = (
        _contains_any(text, BOT_MARKERS)
        or "봇" in author.casefold()
        or "실시간" in text
    )
    quoted = (
        text.startswith(">")
        or text.startswith("인용")
        or "라고 했다" in text
        or "라던데" in text
        or "라고 하" in text
    )
    bull_hits = _hits(text, BULLISH)
    bear_hits = _hits(text, BEARISH)
    skeptical_hits = _hits(text, SKEPTICAL)
    hope_hits = _hits(text, HOPEFUL)
    position, position_hits = _extract_position(text)
    trade_hits = _hits(text, POSITION_TERMS)
    negated_bull_hits = _negated_hits(text, bull_hits)
    negated_bear_hits = _negated_hits(text, bear_hits)
    if negated_bull_hits:
        skeptical_hits.extend(f"부정된 {term}" for term in negated_bull_hits)
        bull_hits = [term for term in bull_hits if term not in negated_bull_hits]
    if negated_bear_hits:
        bull_hits.extend(f"하락 부정 {term}" for term in negated_bear_hits)
        bear_hits = [term for term in bear_hits if term not in negated_bear_hits]
    skeptical_hits = list(dict.fromkeys(skeptical_hits))
    emotion, emotion_hits = _extract_emotion(text)
    forecast, forecast_hits = _forecast(text, bull_hits, bear_hits, skeptical_hits)
    target = _extract_target(text)
    horizon = _extract_horizon(text)
    sarcasm_flag, sarcasm_confidence, sarcasm_hits = _sarcasm(
        text, forecast, skeptical_hits
    )

    relevant = bool(
        forecast != "unknown"
        or position != "unknown"
        or trade_hits
        or hope_hits
        or (emotion != "unknown" and target != "general")
        or (sarcasm_flag and target != "general")
    )
    # Bot and media rows remain visible for audit, but are not part of the
    # human market-psychology sample.
    if bot:
        relevant = False

    if forecast == "skeptical":
        stance = "skeptical"
    elif forecast in ("mixed",) or position == "mixed":
        stance = "mixed"
    elif forecast in ("bullish", "euphoric"):
        stance = forecast
    elif forecast == "bearish":
        stance = "bearish"
    elif position == "long":
        stance = "bullish"
    elif position == "short":
        stance = "bearish"
    elif hope_hits and forecast == "unknown":
        stance = "hope"
    elif relevant:
        stance = "neutral"
    else:
        stance = "unknown"

    expression_types: list[str] = []
    if forecast != "unknown":
        expression_types.append("forecast")
    if hope_hits:
        expression_types.append("hope")
    if position != "unknown":
        expression_types.append("position")
    if trade_hits:
        expression_types.append("trade_action")
    if emotion != "unknown":
        expression_types.append("emotion")
    if target != "general":
        expression_types.append("target")
    if horizon != "unknown":
        expression_types.append("horizon")
    if sarcasm_flag:
        expression_types.append("sarcasm_suspected")
    if quoted:
        expression_types.append("quote")
    if bot:
        expression_types.append("bot")

    positive = len(bull_hits) + (1 if position == "long" else 0)
    negative = len(bear_hits) + len(skeptical_hits) + (1 if position == "short" else 0)
    polarity_score = max(-1.0, min(1.0, (positive - negative) / 4.0))
    evidence_count = len(
        set(bull_hits + bear_hits + skeptical_hits + hope_hits + position_hits + trade_hits)
    )
    confidence = 0.12 if not relevant else min(0.97, 0.28 + evidence_count * 0.11)
    if forecast == "mixed" or sarcasm_flag:
        confidence = max(0.2, confidence - 0.12)
    if trade_hits and forecast == "unknown":
        confidence = min(confidence, 0.62)
    if quoted:
        confidence = min(confidence, 0.58)
    if bot:
        confidence = min(confidence, 0.25)

    rationale_parts: list[str] = []
    if forecast_hits:
        rationale_parts.append(f"전망 단서: {', '.join(forecast_hits[:4])}")
    if position_hits:
        rationale_parts.append(f"포지션 단서: {', '.join(position_hits[:4])}")
    if emotion_hits:
        rationale_parts.append(f"감정 단서: {', '.join(emotion_hits[:4])}")
    if sarcasm_hits:
        rationale_parts.append(f"비꼼/반어 단서: {', '.join(sarcasm_hits[:4])}")
    if bot:
        rationale_parts.append("미디어·봇성 메시지")
    rationale = "; ".join(rationale_parts) or "명시적 투자 방향성 단서 부족"

    return AnalysisResult(
        forecast=forecast,
        position=position,
        emotion=emotion,
        target=target,
        horizon=horizon,
        stance=stance,
        polarity_score=round(polarity_score, 4),
        confidence=round(confidence, 4),
        sarcasm_flag=sarcasm_flag,
        sarcasm_confidence=round(sarcasm_confidence, 4),
        is_relevant=relevant,
        is_bot=bot,
        is_quote=quoted,
        expression_types=expression_types,
        rationale=rationale,
        analyzer_version=ANALYZER_VERSION,
    )


def needs_ai_reanalysis(result: AnalysisResult, threshold: float = 0.55) -> bool:
    return result.is_relevant and (
        result.confidence < threshold or result.sarcasm_flag or result.stance == "mixed"
    )
