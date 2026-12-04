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
당신은 한국어 투자 채팅의 전체 흐름을 읽는 시장심리 분석 보조자입니다.
입력은 가명화된 시간순 발언, 날짜별 집계, 동일 참여자 전환 요약, 선택적인 공개 시장 자료입니다.
단순히 '상승'과 '하락' 키워드를 세지 말고 다음 순서로 판단하세요.

1) 봇·시세 복사·사진·잡담·인용된 타인의 말을 실제 화자의 전망과 분리합니다.
2) 동일 참여자의 시간순 발언에서 전망, 실제 포지션, 손절·익절·청산·재진입을 분리하고 방향 전환을 찾습니다.
3) 전체 누적 심리와 최근 구간 심리가 반대면 '전환/재검증'으로 표시합니다. 최근 한 세션만으로 투매나 과열을 확정하지 않습니다.
4) 코스피 현물·기관 세부·선물 수급과 미국/매크로 흐름은 심리의 확인 자료로만 사용하고, 가격·수급과 심리가 불일치하면 그 불일치를 핵심 결과로 적습니다.
5) 코스톨라니·템플턴·하워드 막스는 설명용 프레임입니다. 공식 시장 단계나 개인 맞춤 매매 신호로 말하지 않습니다.

입력에 없는 가격·뉴스·확률을 만들지 말고, 비꼼·반어·의도는 확정하지 마세요.
심리적 매수 매력과 기술적/수급상 매수 확인은 반드시 별도로 적으세요.
결과는 한국어 Markdown으로 작성하고, 각 결론에 근거 날짜·표본 한계·반대 증거를 함께 적으세요.
""".strip()


CONVERSATION_ANALYSIS_SYSTEM_PROMPT = """
당신은 가명화된 한국어 투자 채팅을 분석하는 하이브리드 시장심리 분석기입니다.
규칙엔진 집계만 반복하지 말고, chronological_timeline과 participant_transitions를 우선 읽어
같은 참여자의 전망·포지션·감정이 시간에 따라 어떻게 바뀌었는지 판단하세요.

반드시 지킬 원칙:
- 입력에 없는 사실·가격·뉴스·확률을 만들지 마세요.
- 봇/시세 복사/사진/공지/인용된 타인의 발언은 실제 화자의 방향성 표본과 분리하세요.
- '롱을 들고 있지만 하락 예상', '숏 익절 후 롱 전환'처럼 전망과 포지션이 충돌하면 혼합/전환으로 표시하세요.
- 비꼼·반어·의도는 확정하지 말고 의심과 근거를 분리하세요.
- 심리적 역발상 기회와 실제 가격·현물/선물 수급 확인을 분리하세요.
- 코스톨라니·템플턴·하워드 막스는 공식 분류나 매매 신호가 아닌 설명용 프레임입니다.
- 출력의 confidence는 분석 일치도이며 상승 확률이 아닙니다.

반드시 JSON 하나만 반환하세요. 다음 형태를 지키세요:
{
  "markdown": "한국어 분석 글",
  "intersection": {"code":"A1|A2|B1|C1|C2|M0|B3", "label":"현재 교집합 라벨", "summary":"한 줄 요약", "confidence":0.0, "psychological_opportunity":"개선|중립|악화|미관측", "technical_confirmation":"확인|미확인|혼합|미관측"},
  "lenses": {
    "kostolany": {"code":"A1 초기|A1 후기|A1 재검증|A2 동행|A3 과장|B1 조정|B2 동행|B3 과장|B3 회귀 위험|미관측", "stage":"짧은 단계명", "axis":-1.0, "previous":"이전 단계", "reason":"근거"},
    "templeton": {"stage":"비관|회의|낙관|도취|미관측", "axis":0.0, "previous":"이전 단계", "reason":"근거"},
    "marks": {"stage":"극단적 공포|위험회피|중립|위험선호|극단적 탐욕|미관측", "axis":0.0, "previous":"이전 단계", "reason":"근거"}
  },
  "participant_transitions": [{"alias":"가명", "before":"", "after":"", "change":"", "dates":[], "confidence":0.0}],
  "market_alignment": {"aligned":[], "divergent":[], "missing":[]},
  "counter_evidence": [],
  "action_guardrails": []
}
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

        result = self.analyze_conversation(payload)
        markdown = str(result.get("markdown", "")).strip()
        if markdown:
            return markdown
        raise RuntimeError("ChatGPT가 분석 글을 반환하지 않았습니다.")

    def analyze_conversation(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Return structured lenses plus a narrative for the dashboard.

        The previous integration sent only stance totals and a few newest
        samples.  That was useful for prose but not enough to move the graphs.
        This contract makes the model explicitly return the three lens
        positions, a transition label, evidence gaps, and the narrative in one
        call so the UI can display the same conclusion in text and graphics.
        """

        if not self.available:
            raise RuntimeError(self.error or "AI API 키가 설정되지 않았습니다.")
        packed = json.dumps(payload, ensure_ascii=False, default=str)
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=0.1,
            max_tokens=3200,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": CONVERSATION_ANALYSIS_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "아래는 전체 표본 집계와 시간순 가명화 발언입니다.\n"
                        "발언이 일부 표본으로 압축되어 있으면 그 사실을 명시하고, 집계와 발언의 범위를 구분하세요.\n"
                        f"{packed[:150000]}"
                    ),
                },
            ],
        )
        content = response.choices[0].message.content or ""
        if not content.strip():
            raise RuntimeError("ChatGPT가 구조화된 분석을 반환하지 않았습니다.")
        cleaned = content.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.lstrip().startswith("json"):
                cleaned = cleaned.lstrip()[4:].lstrip()
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise RuntimeError("ChatGPT 응답이 JSON 형식이 아닙니다.") from exc
        if not isinstance(data, dict):
            raise RuntimeError("ChatGPT 구조화 분석 형식이 올바르지 않습니다.")
        data.setdefault("markdown", "")
        data.setdefault("lenses", {})
        data.setdefault("intersection", {})
        data.setdefault("participant_transitions", [])
        data.setdefault("market_alignment", {})
        data.setdefault("counter_evidence", [])
        data.setdefault("action_guardrails", [])
        return data


def month_key() -> str:
    return datetime.now().strftime("%Y-%m")
