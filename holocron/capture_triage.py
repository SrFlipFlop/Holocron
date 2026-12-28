"""Pure triage and URL-extraction helpers for capture input (no DB/HTTP imports)."""

from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from . import social_document, source_versions
from .urls import canonical_url

MAX_CAPTURE_TEXT_LENGTH = source_versions.MAX_SOURCE_TEXT_LENGTH
MAX_NOTE_LENGTH = 4096
MAX_BATCH_URLS = 100

SHORTENER_HOSTS = frozenset({
    "lnkd.in",
    "t.co",
    "bit.ly",
    "tinyurl.com",
    "ow.ly",
    "buff.ly",
    "dlvr.it",
    "ift.tt",
    "rb.gy",
    "shorturl.at",
    "goo.gl",
})

_URL_TOKEN_RE = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_TRAILING_PUNCT = ".,;:!?'\"`>\u2026\u201d\u2019"
_PAIRED_CLOSERS = {")": "(", "]": "[", "}": "{"}


@dataclass(frozen=True)
class LineEntry:
    ordinal: int
    raw: str
    canonical: str | None
    valid: bool
    error: str


@dataclass(frozen=True)
class EmbeddedUrl:
    raw: str
    canonical: str
    host: str
    is_social_permalink: bool
    is_shortener: bool


@dataclass(frozen=True)
class CaptureClassification:
    raw_text: str
    char_count: int
    lines: tuple[LineEntry, ...]
    valid_count: int
    invalid_count: int
    embedded_urls: tuple[EmbeddedUrl, ...]
    kind: str
    error: str = ""

    @property
    def standalone_lines(self) -> tuple[str, ...]:
        return tuple(entry.raw for entry in self.lines)


def _trim_url_token(token: str) -> str:
    """Trim trailing inline punctuation and unmatched closing delimiters in O(n)."""
    if not token:
        return ""
    counts = {"(": 0, ")": 0, "[": 0, "]": 0, "{": 0, "}": 0}
    for ch in token:
        if ch in counts:
            counts[ch] += 1
    end = len(token)
    while end > 0:
        last = token[end - 1]
        if last in _TRAILING_PUNCT:
            end -= 1
            continue
        opener = _PAIRED_CLOSERS.get(last)
        if opener is not None and counts[last] > counts[opener]:
            counts[last] -= 1
            end -= 1
            continue
        break
    return token[:end]


def is_social_permalink(url_or_parts) -> bool:
    """Return True when a public URL looks like a social post permalink."""
    parts = urlsplit(url_or_parts) if isinstance(url_or_parts, str) else url_or_parts
    host = (parts.hostname or "").lower().rstrip(".")
    path = (parts.path or "").lower()
    if host in ("linkedin.com", "www.linkedin.com"):
        return path.startswith(("/posts/", "/feed/update/"))
    if social_document.platform_name(host) == "X":
        return bool(re.match(r"^/[^/]+/status/\d+", path))
    return False


def is_shortener_host(url_or_host: str) -> bool:
    if "://" in url_or_host:
        host = (urlsplit(url_or_host).hostname or "").lower().rstrip(".")
    else:
        host = url_or_host.lower().rstrip(".")
    return host in SHORTENER_HOSTS


def extract_embedded_urls(text: str) -> tuple[EmbeddedUrl, ...]:
    """Extract deduplicated public HTTP(S) URLs embedded in prose, trimming inline punctuation."""
    if not isinstance(text, str) or not text:
        return ()
    seen: set[str] = set()
    found: list[EmbeddedUrl] = []
    for match in _URL_TOKEN_RE.finditer(text):
        cleaned = _trim_url_token(match.group(0))
        if not cleaned:
            continue
        try:
            canon = canonical_url(cleaned)
        except ValueError:
            continue
        if canon in seen:
            continue
        seen.add(canon)
        parts = urlsplit(canon)
        host = (parts.hostname or "").lower().rstrip(".")
        found.append(
            EmbeddedUrl(
                raw=cleaned,
                canonical=canon,
                host=host,
                is_social_permalink=is_social_permalink(parts),
                is_shortener=host in SHORTENER_HOSTS,
            )
        )
    return tuple(found)


def _looks_like_url_attempt(line: str) -> bool:
    """Heuristic for a standalone URL attempt versus prose commentary."""
    if any(ch.isspace() for ch in line):
        return False
    lower = line.lower()
    if lower.startswith(("http://", "https://", "ftp://", "file://", "javascript:", "data:", "www.")):
        return True
    if "://" in line:
        return True
    return False


def _suggest_title(text: str) -> str:
    for line in text.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:120]
    return ""


def classify_capture_input(raw_text: str) -> CaptureClassification:
    """Classify raw capture input without mutating, clipping, or persisting anything."""
    if not isinstance(raw_text, str):
        return CaptureClassification(
            raw_text="",
            char_count=0,
            lines=(),
            valid_count=0,
            invalid_count=0,
            embedded_urls=(),
            kind="empty",
            error="Enter a public HTTP or HTTPS URL (one per line, up to 2048 characters each).",
        )

    char_count = len(raw_text)
    if char_count > MAX_CAPTURE_TEXT_LENGTH:
        return CaptureClassification(
            raw_text=raw_text,
            char_count=char_count,
            lines=(),
            valid_count=0,
            invalid_count=0,
            embedded_urls=(),
            kind="too_long",
            error=(
                f"Submitted input is {char_count:,} characters, which exceeds the "
                f"{MAX_CAPTURE_TEXT_LENGTH:,}-character limit. Nothing was clipped or saved."
            ),
        )

    raw_lines = [line.strip() for line in raw_text.replace("\r\n", "\n").replace("\r", "\n").splitlines() if line.strip()]
    if not raw_lines:
        return CaptureClassification(
            raw_text=raw_text,
            char_count=char_count,
            lines=(),
            valid_count=0,
            invalid_count=0,
            embedded_urls=(),
            kind="empty",
            error="Enter a public HTTP or HTTPS URL (one per line, up to 2048 characters each).",
        )

    entries: list[LineEntry] = []
    valid_count = 0
    invalid_count = 0
    for ordinal, line in enumerate(raw_lines, 1):
        try:
            canon = canonical_url(line)
            entries.append(LineEntry(ordinal=ordinal, raw=line, canonical=canon, valid=True, error=""))
            valid_count += 1
        except ValueError as err:
            entries.append(LineEntry(ordinal=ordinal, raw=line, canonical=None, valid=False, error=str(err)))
            invalid_count += 1

    embedded = extract_embedded_urls(raw_text)
    entries_tuple = tuple(entries)

    if len(raw_lines) > MAX_BATCH_URLS and (valid_count > 0 or all(_looks_like_url_attempt(l) for l in raw_lines)):
        return CaptureClassification(
            raw_text=raw_text,
            char_count=char_count,
            lines=entries_tuple,
            valid_count=valid_count,
            invalid_count=invalid_count,
            embedded_urls=embedded,
            kind="too_many_lines",
            error=(
                f"Submitted {len(raw_lines)} lines, which exceeds the {MAX_BATCH_URLS}-URL batch limit. "
                "Nothing was clipped or saved."
            ),
        )

    if valid_count == 1 and invalid_count == 0:
        kind = "single_url"
        error = ""
    elif valid_count > 1 and invalid_count == 0:
        kind = "url_batch"
        error = ""
    elif valid_count > 0 and invalid_count > 0:
        kind = "mixed_batch"
        error = ""
    elif len(raw_lines) == 1 and not any(ch.isspace() for ch in raw_lines[0]) and not embedded:
        kind = "invalid_single"
        error = entries[0].error
    elif embedded and valid_count == 0:
        kind = "prose_with_urls"
        error = (
            "No source items were saved. Link capture expects one public HTTP or HTTPS URL per line, "
            "not prose with embedded links."
        )
    elif any(any(ch.isspace() for ch in l) for l in raw_lines) and not all(_looks_like_url_attempt(l) for l in raw_lines):
        kind = "prose_plain"
        error = (
            "No source items were saved. Link capture expects one public HTTP or HTTPS URL per line. "
            "Use Paste source text below to retain and analyze this text."
        )
    else:
        kind = "all_invalid"
        error = (
            "No source items were saved. Every submitted line was invalid — "
            "enter one public HTTP or HTTPS URL per line."
        )

    return CaptureClassification(
        raw_text=raw_text,
        char_count=char_count,
        lines=entries_tuple,
        valid_count=valid_count,
        invalid_count=invalid_count,
        embedded_urls=embedded,
        kind=kind,
        error=error,
    )


def suggested_metadata(classification: CaptureClassification) -> dict[str, str]:
    """Derive conservative default metadata for prefilling source-text review."""
    permalink = ""
    platform = ""
    for item in classification.embedded_urls:
        if item.is_social_permalink:
            permalink = item.canonical
            platform = social_document.platform_name(item.canonical)
            break
    return {
        "suggested_title": _suggest_title(classification.raw_text),
        "suggested_reference_url": permalink,
        "suggested_platform": platform,
    }
