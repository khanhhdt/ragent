import re
from typing import Any

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_VN_PHONE_RE = re.compile(r"(?<!\d)(?:\+84|0)(?:3|5|7|8|9)\d{8}(?!\d)")
_LONG_DIGIT_ID_RE = re.compile(r"(?<!\d)\d{9,16}(?!\d)")
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}\b", re.IGNORECASE)
_SECRET_KV_RE = re.compile(
    r"(\b(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|authorization)\b\s*[:=]\s*)([^\s,;\"']+)",
    re.IGNORECASE,
)

_SENSITIVE_KEYS = {
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "access_key",
    "authorization",
    "auth_header",
    "bank_account",
    "card_number",
    "cccd",
    "cmnd",
    "ssn",
}


def redact_text(value: str) -> str:
    if not value:
        return value
    text = _BEARER_RE.sub("Bearer [REDACTED]", value)
    text = _SECRET_KV_RE.sub(r"\1[REDACTED]", text)
    text = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    text = _VN_PHONE_RE.sub("[REDACTED_PHONE]", text)
    text = _LONG_DIGIT_ID_RE.sub("[REDACTED_ID]", text)
    return text


def redact_value(value: Any, *, key: str | None = None) -> Any:
    if key and key.casefold() in _SENSITIVE_KEYS:
        return "[REDACTED]"
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: redact_value(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return [redact_value(item) for item in value]
    return value


def redact_dict(data: dict[str, Any] | None) -> dict[str, Any] | None:
    if data is None:
        return None
    return {str(k): redact_value(v, key=str(k)) for k, v in data.items()}
