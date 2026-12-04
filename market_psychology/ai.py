from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from typing import Any

from .models import AnalysisResult


AI_SYSTEM_PROMPT = """
당신은 한국어 투자 채팅의 문맥 분류 보조자입니다.
개인의 자산, 성격, 신원, 투자능력은 추론하지 마세요.
발언 자체에 드러난 전망, 희망, 포지션, 감정, 대상, 기간만 분류하세요.
비꼼이나 반어는 확정하지 말고 의심 여부와 근거를 분리하세요.
반드시 JSON 하나만 반환하세요.
키: forecast, position, emotion, target, horizon, stance,
polarity_score, confidence, sarcasm_flag, sarcasm_confidence,
is_relevant, rationale
허용값:
forecast=bearish|skeptical|neutral|bullish|euphoric|mixed|unknown
position=long|short|flat|mixed|unknown
emotion=fear|greed|hope|frustration|calm|mixed|unknown
horizon=short|medium|long|unknown
stance=bearish|skeptical|neutral|bullish|euphoric|mixed|hope|unknown
confidence와 sarcasm_confidence는 0에서 1 사이 숫자,
polarity_score는 -1에서 1 사이 숫자입니다.
""".strip()


CONVERSATION_SUMMARY_SYSTEM_PROMPT = """
당신은 한국어 투자 대화의 전체 흐름을 설명하는 시장심리 분석 보조자입니다.
입력에는 한 표본의 전체 집계, 날짜별 분포, 익명화된 대표 참여자, 일부 가명화 표본 발언,
선택적으로 다음 금융의 코스피 시간별·일별·세부기관·선물 수급과 공개 미국·매크로 시장 스냅샷이 들어옵니다.

반드시 지켜야 할 규칙:
- 입력에 없는 사실, 종목 전망, 가격 예측, 매매 지시를 만들지 마세요.
- 개인의 자산, 성격, 능력, 신원은 추론하지 마세요.
- 코스톨라니·템플턴·하워드 막스 해석은 설명용 프레임으로만 표현하고 공식 시장 분류처럼 말하지 마세요.
- 비꼼·반어와 감정은 확정하지 말고 데이터의 의심 신호와 한계를 함께 적으세요.
- 표본 편향, 미관측, 규칙 분류의 확실성, 당일 수급의 잠정성, 공개 시세의 지연·누락 가능성,
  코스피 야간선물 직접값과 대체 참고값의 차이를 명시하세요.
- 결과는 한국어 Markdown으로 작성하세요.

다음 구조로 간결하지만 충분히 구체적인 글을 작성하세요:
1. 한 줄 결론
2. 전체 대화에서 반복된 흐름
3. 상승·하락·관망 3개 관점 비교
4. 세 투자철학의 교집합과 현재 코드
5. 코스피 수급·선물·미국/매크로 흐름과 대화 심리의 일치/불일치
6. 확인해야 할 반대 증거와 데이터 한계
""".strip()


class OptionalAIAnalyzer:
    """Lazy OpenAI-compatible analyzer used only for selected ambiguous rows."""

    def __init__(
        self,
        api_key: str | None,
        model: str = "gpt-4o-mini",
        monthly_limit: int = 100,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.monthly_limit = monthly_limit
        self.client: Any | None = None
        self.error: str | None = None
        if api_key:
            try:
                from openai import OpenAI

                self.client = OpenAI(api_key=api_key)
            except Exception as exc:
                self.error = f"AI 모듈을 불러오지 못했습니다: {exc}"

    @property
    def available(self) -> bool:
        return bool(self.client and not self.error)

    def analyze(
        self,
        text: str,
        *,
        context: str = "",
    ) -> AnalysisResult:
        if not self.available:
            raise RuntimeError(self.error or "AI API 키가 설정되지 않았습니다.")
        user_prompt = (
            "다음 발언만 분석하세요. 원문에 없는 내용을 추정하지 마세요.\n"
            f"앞뒤 문맥(선택): {context[:1200]}\n"
            f"발언: {text[:3000]}"
        )
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=0,
            max_tokens=500,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": AI_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        )
        content = response.choices[0].message.content or "{}"
        data = json.loads(content)
        result = AnalysisResult(
            forecast=str(data.get("forecast", "unknown")),
            position=str(data.get("position", "unknown")),
            emotion=str(data.get("emotion", "unknown")),
            target=str(data.get("target", "general")),
            horizon=str(data.get("horizon", "unknown")),
            stance=str(data.get("stance", "unknown")),
            polarity_score=max(-1.0, min(1.0, float(data.get("polarity_score", 0)))),
            confidence=max(0.0, min(1.0, float(data.get("confidence", 0)))),
            sarcasm_flag=bool(data.get("sarcasm_flag", False)),
            sarcasm_confidence=max(
                0.0, min(1.0, float(data.get("sarcasm_confidence", 0)))
            ),
            is_relevant=bool(data.get("is_relevant", False)),
            rationale=str(data.get("rationale", "AI 재분석")),
            analyzer_version=f"ai:{self.model}",
            ai_reviewed=True,
        )
        if result.forecast not in {
            "bearish",
            "skeptical",
            "neutral",
            "bullish",
            "euphoric",
            "mixed",
            "unknown",
        }:
            result.forecast = "unknown"
        if result.stance not in {
            "bearish",
            "skeptical",
            "neutral",
            "bullish",
            "euphoric",
            "mixed",
            "hope",
            "unknown",
        }:
            result.stance = "unknown"
        return result

    def summarize_conversation(self, payload: dict[str, Any]) -> str:
        """Write a narrative from full-sample aggregates and redacted samples."""

        if not self.available:
            raise RuntimeError(self.error or "AI API 키가 설정되지 않았습니다.")
        packed = json.dumps(payload, ensure_ascii=False, default=str)
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=0.2,
            max_tokens=1800,
            messages=[
                {"role": "system", "content": CONVERSATION_SUMMARY_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "아래는 전체 표본을 규칙 엔진으로 집계한 자료와 가명화된 대표 표본입니다.\n"
                        "집계 수치는 전체를 기준으로 설명하고, 발언 인용은 대표 표본임을 구분하세요.\n"
                        f"{packed[:60000]}"
                    ),
                },
            ],
        )
        content = response.choices[0].message.content or ""
        if not content.strip():
            raise RuntimeError("ChatGPT가 분석 글을 반환하지 않았습니다.")
        return content.strip()


def month_key() -> str:
    return datetime.now().strftime("%Y-%m")
