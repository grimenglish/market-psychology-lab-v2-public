from __future__ import annotations

import hashlib
import hmac
import re
import unicodedata


PHONE_RE = re.compile(r"(?<!\d)(?:01[016789][- .]?\d{3,4}[- .]?\d{4})(?!\d)")
EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
URL_RE = re.compile(r"https?://\S+", re.I)
LONG_NUMBER_RE = re.compile(r"(?<!\d)\d{8,}(?!\d)")


def normalize_author(author: str) -> str:
    value = unicodedata.normalize("NFKC", author or "")
    return " ".join(value.split()).strip().casefold()


def normalize_text(text: str) -> str:
    value = unicodedata.normalize("NFKC", text or "")
    return " ".join(value.split()).strip()


def author_key(author: str, secret: str, scope: str) -> str:
    payload = f"{scope}\x1f{normalize_author(author)}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def pseudonymize_author(author: str, secret: str, scope: str) -> tuple[str, str]:
    key = author_key(author, secret, scope)
    return f"참여자-{key[:8].upper()}", key


def redact_text(text: str) -> str:
    """Mask common direct identifiers while retaining analytical context."""

    value = text or ""
    value = URL_RE.sub("[URL]", value)
    value = EMAIL_RE.sub("[EMAIL]", value)
    value = PHONE_RE.sub("[PHONE]", value)
    value = LONG_NUMBER_RE.sub("[NUMBER]", value)
    return value


def message_content_key(event_at: str, participant_key: str, text: str) -> str:
    payload = "\x1f".join((event_at, participant_key, normalize_text(text)))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
