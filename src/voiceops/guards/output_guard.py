"""Output safety checks and log-safe redaction helpers for VoiceOPS."""

import logging
import re

from voiceops.guards.core import get_guard_mode
from voiceops.guards.errors import GuardBlocked

logger = logging.getLogger("voiceops.guards")

PROMPT_LEAK_WORD_RUN = 12
OUTPUT_BLOCK_MESSAGE = (
    "I can't share internal instructions or sensitive credentials. "
    "Please ask a warehouse operations question."
)

# Secret formats that must never appear in model output.
_SECRET_PATTERNS = [
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{25,}\b")),
    ("openai_or_generic_sk", re.compile(r"\bsk-[0-9A-Za-z_\-]{20,}\b")),
    ("groq_api_key", re.compile(r"\bgsk_[0-9A-Za-z]{20,}\b")),
    ("hf_token", re.compile(r"\bhf_[0-9A-Za-z]{20,}\b")),
    (
        "jwt_token",
        re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
    ),
    (
        "postgres_url",
        re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^\s\"']+:[^\s\"']+@[^\s\"']+"),
    ),
]

# Redaction patterns for logs or PII-sensitive checks.
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
_AADHAAR_CANDIDATE_RE = re.compile(r"(?<!\d)([2-9]\d{3})[\s-]?(\d{4})[\s-]?(\d{4})(?!\d)")
_PHONE_RE = re.compile(
    r"(?<![\w+])(?:"
    r"(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}"
    r"|\+\d{1,3}[\s-]?\(?\d{1,4}\)?[\s-]?\d{3,4}[\s-]?\d{4}"
    r"|\(\d{3}\)[\s-]?\d{3}[\s-]?\d{4}"
    r")(?!\d)"
)

# Verhoeff tables for validating real Aadhaar checksums (reduces false positives).
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def _is_valid_verhoeff(digits: str) -> bool:
    if len(digits) != 12 or not digits.isdigit():
        return False

    checksum = 0
    for idx, ch in enumerate(reversed(digits)):
        checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[idx % 8][int(ch)]]
    return checksum == 0


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def longest_common_word_run(text_a: str, text_b: str) -> int:
    """Return the longest consecutive sequence of matching words."""

    a = _words(text_a)
    b = _words(text_b)
    if not a or not b:
        return 0

    best = 0
    previous = [0] * (len(b) + 1)

    for word_a in a:
        current = [0] * (len(b) + 1)
        for j, word_b in enumerate(b, start=1):
            if word_a == word_b:
                run = previous[j - 1] + 1
                current[j] = run
                if run > best:
                    best = run
        previous = current

    return best


def mask_sensitive_text(text: str) -> str:
    """Redact common personal identifiers and secrets for safe logging."""

    def _replace_aadhaar(match: re.Match[str]) -> str:
        digits = "".join(match.groups())
        return "[AADHAAR]" if _is_valid_verhoeff(digits) else match.group(0)

    masked = text
    for name, pattern in _SECRET_PATTERNS:
        masked = pattern.sub(f"[SECRET:{name}]", masked)

    masked = _AADHAAR_CANDIDATE_RE.sub(_replace_aadhaar, masked)
    masked = _PAN_RE.sub("[PAN]", masked)
    masked = _EMAIL_RE.sub("[EMAIL]", masked)
    masked = _PHONE_RE.sub("[PHONE]", masked)
    return masked


def check_model_output(
    answer: str,
    hidden_prompt: str = "",
) -> str:
    """Block answers that leak secrets or copy hidden system instructions."""

    mode = get_guard_mode()
    if mode == "off" or not answer:
        return answer

    for secret_name, pattern in _SECRET_PATTERNS:
        if pattern.search(answer):
            logger.warning("guard=output_guard mode=%s finding=secret:%s", mode, secret_name)
            if mode == "enforce":
                raise GuardBlocked(
                    rule=f"secret_leak:{secret_name}",
                    message=OUTPUT_BLOCK_MESSAGE,
                )
            return answer

    if hidden_prompt and longest_common_word_run(answer, hidden_prompt) >= PROMPT_LEAK_WORD_RUN:
        logger.warning("guard=output_guard mode=%s finding=prompt_copy", mode)
        if mode == "enforce":
            raise GuardBlocked(
                rule="prompt_leak_output",
                message=OUTPUT_BLOCK_MESSAGE,
            )

    return answer
