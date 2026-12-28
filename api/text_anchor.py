"""Boundary-safe text anchoring shared by generation checks and S1-2 association.

One source of truth for locating a candidate ``claim_text`` inside saved
content: exact span first, then a sentence-final-punctuation-tolerant span,
always on ASCII word/digit token boundaries so a truncated word or number can
never be matched mid-token.
"""
from __future__ import annotations

import re

__all__ = [
    "CLAIM_TRAILING_PUNCT",
    "bounded_occurrences",
    "locate_claim_text_spans",
]

CLAIM_TRAILING_PUNCT = "。！？.!?；;"
_ASCII_WORD_CHAR_RE = re.compile(r"[A-Za-z0-9]")


def bounded_occurrences(text: str, needle: str) -> list[tuple[int, int]]:
    """Return every occurrence of ``needle`` that sits on token boundaries."""
    if not needle or not text:
        return []
    check_before = bool(_ASCII_WORD_CHAR_RE.match(needle[0]))
    check_after = bool(_ASCII_WORD_CHAR_RE.match(needle[-1]))
    found: list[tuple[int, int]] = []
    start = 0
    while True:
        index = text.find(needle, start)
        if index < 0:
            return found
        end = index + len(needle)
        left_ok = not (
            check_before
            and index > 0
            and _ASCII_WORD_CHAR_RE.match(text[index - 1])
        )
        right_ok = not (
            check_after
            and end < len(text)
            and _ASCII_WORD_CHAR_RE.match(text[end])
        )
        if left_ok and right_ok:
            found.append((index, end))
        start = index + 1


def locate_claim_text_spans(text: str, claim_text: str) -> list[tuple[int, int]]:
    """Candidate claim spans: exact if present, else terminal-punct tolerant."""
    if not isinstance(text, str) or not isinstance(claim_text, str):
        return []
    exact = bounded_occurrences(text, claim_text)
    if exact:
        return exact
    trimmed = claim_text.rstrip(CLAIM_TRAILING_PUNCT)
    if not trimmed.strip():
        return []
    return bounded_occurrences(text, trimmed)
