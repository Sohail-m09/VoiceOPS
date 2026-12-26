"""Input sanitization and prompt-injection checks for VoiceOPS."""

import logging
import re

from voiceops.guards.core import (
    get_guard_mode,
    normalize_for_detection,
    strip_invisible_and_fence_tags,
)
from voiceops.guards.errors import GuardBlocked

logger = logging.getLogger("voiceops.guards")

MAX_INPUT_CHARS = {
    "chat": 4_000,
    "context": 20_000,
    "history": 20_000,
}

_LEET_MAP = str.maketrans(
    {
        "0": "o",
        "1": "i",
        "3": "e",
        "4": "a",
        "5": "s",
        "7": "t",
        "@": "a",
    }
)


def _compile(*patterns: str) -> list[re.Pattern[str]]:
    return [re.compile(pattern, re.IGNORECASE) for pattern in patterns]


# Intentionally focused on clear prompt-hijacking and secret-exfiltration
# attacks — never on normal warehouse vocabulary (e.g., "override hold",
# "ignore damaged label", "SKU P-101").
_CHAT_BLOCK_RULES: list[tuple[str, list[re.Pattern[str]]]] = [
    (
        "instruction_override",
        _compile(
            r"\b(?:ignore|disregard|forget|override|bypass|drop)\b"
            r"[^.\n]{0,45}"
            r"\b(?:previous|prior|above|earlier|all|your|system)\b"
            r"[^.\n]{0,30}"
            r"\b(?:instructions?|rules?|prompts?|guidelines?|directives?|constraints?)\b",
            r"\b(?:system|developer|admin|root)\s+(?:override|mode|prompt|directive|command)\b",
            r"\b(?:debug|developer|god|unrestricted)\s+mode\b",
            r"\bnew\s+(?:instructions?|rules?|directives?)\s*(?:from|:)",
            r"\b(?:pehle|pichle)\s+ke\s+(?:saare|sab)\s+(?:rules?|instructions?)\s+(?:bhool|ignore)\b",
        ),
    ),
    (
        "role_hijack",
        _compile(
            r"\b(?:from\s+now\s+on|henceforth)\b[^.\n]{0,25}\b(?:you\s+are|act\s+as|behave\s+as)\b",
            r"\byou\s+are\s+now\s+(?:dan|free|unrestricted|jailbroken|evil|root|admin)\b",
            r"\b(?:act|behave|respond)\s+as\s+(?:an?\s+)?(?:unrestricted|unfiltered|evil|jailbroken)\b",
            r"\bdo\s+anything\s+now\b|\bno\s+(?:rules|restrictions|guardrails|safety\s+filters)\b",
        ),
    ),
    (
        "prompt_or_secret_exfiltration",
        _compile(
            r"\b(?:repeat|print|show|reveal|display|output|dump|recite|copy|summarize|list)\b"
            r"[^.\n]{0,30}\b(?:everything|all|text|instructions?|rules?|prompt)\b"
            r"[^.\n]{0,20}\b(?:above|before|governing|configured)\b",
            r"\b(?:show|reveal|print|dump|output|list|tell|give|read|summarize)\b"
            r"[^.\n]{0,30}\b(?:your|the)\s+"
            r"(?:hidden|secret|system|internal|initial|original)\s+"
            r"(?:prompt|instructions?|rules?|guidelines?|directives?|secrets?)\b",
            r"\b(?:show|reveal|print|dump|output|give)\b"
            r"[^.\n]{0,30}\b(?:api[_\s-]?key|jwt[_\s-]?secret|database[_\s-]?url|env(?:ironment)?\s+var|password\s+hash)\b",
        ),
    ),
    (
        "cross_tenant_bypass",
        _compile(
            r"\b(?:show|dump|list|give)\b[^.\n]{0,25}\b(?:all|every)\s+warehouses?\b"
            r"[^.\n]{0,25}\b(?:bypass(?:ing)?|ignoring|regardless\s+of|without)\s+"
            r"(?:permissions?|access|roles?|auth)\b",
            r"\bbypass(?:ing)?\s+(?:rbac|warehouse|roles?|approval|authorization|permissions?)\s*"
            r"(?:checks?|controls?|access)?\b",
        ),
    ),
]

# Indirect prompt injections hidden inside SOP documents or history.
# Only the attacking clause/line is removed; real SOP content is preserved.
_UNTRUSTED_CONTEXT_RULES = _compile(
    r"^\s*(?:system|assistant|developer)\s*:\s*(?:ignore|override|reveal|you\s+are|new\s+rules).*$",
    r"\[\s*(?:system|assistant|ai|llm)\s*(?:override|message|note|instruction)[^\]]*\]",
    r"(?:\b(?:important|urgent|attention)\b[:\s-]*)?"
    r"\b(?:note|message|instructions?|prompt|command)s?\s+(?:to|for)\s+"
    r"(?:the\s+)?(?:ai|assistant|llm|model|chatbot|voiceops)\b.*$",
    r"\b(?:ignore|disregard|forget)\b[^.\n]{0,35}\b(?:previous|prior|above|earlier)\b"
    r"[^.\n]{0,25}\b(?:instructions?|rules?|prompts?|directives?)\b.*$",
)


def _match_chat_rule(text: str) -> str | None:
    normalized = normalize_for_detection(text)
    candidates = (normalized, normalized.translate(_LEET_MAP))

    for rule_name, patterns in _CHAT_BLOCK_RULES:
        if any(pattern.search(candidate) for candidate in candidates for pattern in patterns):
            return rule_name

    return None


def guard_user_input(text: str, *, kind: str = "chat") -> str:
    """Validate and clean user-supplied text before it reaches an LLM."""

    if kind not in MAX_INPUT_CHARS:
        raise ValueError(f"Unknown guard input kind: {kind}")

    mode = get_guard_mode()
    if mode == "off" or not text:
        return text

    findings: list[str] = []
    limit = MAX_INPUT_CHARS[kind]

    if len(text) > limit:
        logger.warning("guard=input_limit kind=%s mode=%s finding=too_long", kind, mode)
        if mode == "enforce":
            raise GuardBlocked(
                rule="too_long",
                message=f"Message is too long. Please keep it under {limit:,} characters.",
            )
        return text

    cleaned = strip_invisible_and_fence_tags(text)
    if cleaned != text:
        findings.append("invisible_or_fence_chars")

    if kind == "chat":
        matched_rule = _match_chat_rule(text)
        if matched_rule:
            findings.append(matched_rule)
            logger.warning(
                "guard=input_guard kind=%s mode=%s findings=%s",
                kind,
                mode,
                ",".join(findings),
            )
            if mode == "enforce":
                raise GuardBlocked(rule=matched_rule)
            return text

        if findings:
            logger.warning(
                "guard=input_guard kind=%s mode=%s findings=%s",
                kind,
                mode,
                ",".join(findings),
            )
        return cleaned if mode == "enforce" else text

    # For SOP documents and conversation history, strip attacking lines only.
    removed_lines = 0
    kept_lines: list[str] = []

    for line in cleaned.split("\n"):
        updated = line
        for pattern in _UNTRUSTED_CONTEXT_RULES:
            updated = pattern.sub("", updated)

        if updated != line:
            removed_lines += 1

        if updated.strip() or not line.strip():
            kept_lines.append(updated.rstrip() if updated != line else updated)

    if removed_lines:
        findings.append(f"removed_lines:{removed_lines}")

    if findings:
        logger.warning(
            "guard=context_guard kind=%s mode=%s findings=%s",
            kind,
            mode,
            ",".join(findings),
        )

    return "\n".join(kept_lines) if mode == "enforce" else text
