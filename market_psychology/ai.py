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


def month_key() -> str:
    return datetime.now().strftime("%Y-%m")
