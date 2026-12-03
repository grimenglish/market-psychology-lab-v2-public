from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class ParsedMessage:
    """A message parsed from an exported chat file."""

    event_at: datetime
    author: str
    text: str
    line_number: int
    source_file: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["event_at"] = self.event_at.isoformat(sep=" ")
        return data


@dataclass
class AnalysisResult:
    """Explainable baseline analysis for one message.

    The dimensions are deliberately separate. A bullish position does not
    automatically mean a bullish forecast, and hope is not treated as a
    forecast.
    """

    forecast: str = "unknown"
    position: str = "unknown"
    emotion: str = "unknown"
    target: str = "general"
    horizon: str = "unknown"
    stance: str = "unknown"
    polarity_score: float = 0.0
    confidence: float = 0.0
    sarcasm_flag: bool = False
    sarcasm_confidence: float = 0.0
    is_relevant: bool = False
    is_bot: bool = False
    is_quote: bool = False
    expression_types: list[str] = field(default_factory=list)
    rationale: str = ""
    analyzer_version: str = "rules-2.0.0"
    ai_reviewed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
