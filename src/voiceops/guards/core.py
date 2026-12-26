"""Shared helpers for VoiceOPS input/output guardrails.

Modes via environment variable GUARD_MODE:
  enforce  block or clean unsafe text (default; unknown values fall back here)
  log      record rule name only without changing or blocking text
  off      disable guardrails
"""

import os
import re
import unicodedata

VALID_MODES = ("off", "log", "enforce")
DEFAULT_MODE = "enforce"

# Zero-width spaces/joiners, bidi overrides, soft hyphen, BOM.
_INVISIBLE_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u00ad]"
)

# XML delimiter tags used to fence untrusted data inside prompts.
_FENCE_TAGS = (
    "user_request",
    "user_question",
    "conversation_history",
    "sop_data",
)
_FENCE_TAG_RE = re.compile(
    r"</?\s*(?:" + "|".join(_FENCE_TAGS) + r")\s*>",
    re.IGNORECASE,
)


def get_guard_mode() -> str:
    """Return active guard mode, falling back safely to 'enforce'."""

    raw = os.getenv("GUARD_MODE", DEFAULT_MODE).strip().lower()
    return raw if raw in VALID_MODES else DEFAULT_MODE


def normalize_for_detection(text: str) -> str:
    """Normalize look-alike Unicode and strip invisible chars for checks."""

    cleaned = _INVISIBLE_RE.sub("", text)
    return unicodedata.normalize("NFKC", cleaned)


def strip_invisible_and_fence_tags(text: str) -> str:
    """Remove invisible characters and our prompt boundary tags."""

    cleaned = _INVISIBLE_RE.sub("", text)
    return _FENCE_TAG_RE.sub("", cleaned)


def fence_data(tag: str, text: str | None) -> str:
    """Wrap untrusted text in an XML tag after stripping breakout tags."""

    if tag not in _FENCE_TAGS:
        raise ValueError(f"Unsupported fence tag: {tag}")

    body = strip_invisible_and_fence_tags(text or "").strip()
    return f"<{tag}>\n{body}\n</{tag}>"
