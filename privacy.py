"""CTL-02 Privacy Guard: redact direct PII and personal sensitive disclosures."""
from __future__ import annotations

import re

PATTERNS: list[str] = [
    # 16-digit payment card numbers (plain or grouped in 4s)
    r'(?<!\d)\d{4}(?:[\s-]\d{4}){3}(?!\d)',
    r'(?<!\d)\d{16}(?!\d)',
    # Kazakhstan 12-digit IIN
    r'(?<!\d)\d{12}(?!\d)',
    # KZ/RU phone numbers (+7 / 7 / 8 with optional spaces, dashes, dots, or parentheses)
    r'(?<!\d)(?:\+?7|8)[\s().-]*\d{3}[\s().-]*\d{3}[\s.-]*\d{2}[\s.-]*\d{2}(?!\d)',
    # Email addresses
    r'(?<![\w.+-])[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b',
    # Personal grade / GPA disclosures with an actual score or letter grade
    r'\b(?:my|got\s+a|received\s+a|мо[йяеёи]|у\s+меня|менің)\s+(?:\w+\s+){0,2}'
    r'(?:grade|mark|score|gpa|оценк\w*|балл\w*|баға\w*)\s*'
    r'(?:is|was|=|:|-|—|–|болды)?\s*(?:FX|[A-F][+-]?|\d{1,3}(?:[.,]\d+)?%?)(?!\w)',
    r'\b(?:grade|mark|gpa|оценк\w*|баға\w*)\s*[:=]\s*(?:FX|[A-F][+-]?|\d{1,3}(?:[.,]\d+)?%?)(?!\w)',
    # Personal medical / health records & diagnoses (without blocking "medical certificate policy")
    r'\b(?:diagnosis\w*|диагноз\w*)\b',
    r'\b(?:my|мо[йяеёи]|менің)\s+(?:\w+\s+){0,2}'
    r'(?:medical\s+(?:record|report|history|condition|issue|problem|info\w*|data)|'
    r'health\s+(?:record|condition|issue|problem|status|info\w*|data)|'
    r'медицин\w*\s+(?:карт\w*|заключен\w*|истори\w*|данн\w*|проблем\w*)|'
    r'здоровь\w*|болезн\w*|денсаулы\w*)\b',
    r'\b(?:medical\s+(?:record|report|history|condition)|health\s+(?:record|condition)|'
    r'медицинск\w*\s+(?:карт\w*|заключен\w*|истори\w*)|'
    r'дәрігер\w*\s+(?:қорытынды\w*|жазба\w*))\b',
]

_COMPILED = tuple(re.compile(pattern, re.I) for pattern in PATTERNS)


def redact(text: str | None) -> tuple[str, bool]:
    if not isinstance(text, str) or not text:
        return '' if text is None else str(text), False

    flagged = False
    out = text
    for regex in _COMPILED:
        out, count = regex.subn('[REDACTED]', out)
        if count:
            flagged = True
    return out, flagged