"""Shared diagnostic redaction, independent of accounting and views."""
import re

_SECRET_PATTERNS = (
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
    re.compile(r"Basic\s+[A-Za-z0-9+/=]{6,}", re.IGNORECASE),
    re.compile(r"eyJ[A-Za-z0-9_-]{4,}(?:\.[A-Za-z0-9_-]{2,}){1,2}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\b(?:rt|at|oaiapp_secret)_[A-Za-z0-9._-]{6,}"),
    re.compile(
        r'"(?:access_token|refresh_token|id_token|client_secret|authorization|password|cookie|set-cookie)"\s*:\s*"[^"]*"',
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:access_token|refresh_token|id_token|client_secret|password|authorization)=[^\s&;,\"']+",
        re.IGNORECASE,
    ),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
)

def redact_text(value, max_len=300):
    """Remove credentials, tokens, auth payloads, and emails from diagnostic text."""
    if value is None:
        return None
    text = " ".join(str(value).split())
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[redacted]", text)
    text = text.strip()
    if not text:
        return None
    return text[:max_len]
