"""Answer-first CTL-03 routing: only personal binding requests create referrals."""
from __future__ import annotations

import re

HARD_PATTERNS = (
    # English: binding personal action/exception requests
    r'\b(?:'
    r'approve\s+my\b|'
    r'grant\s+my\s+(?:\w+\s+){0,2}appeal\b|'
    r'(?:change|fix|update)\s+my\s+(?:\w+\s+){0,2}(?:grade|gpa|mark|score)\b|'
    r'cancel\s+my\s+(?:\w+\s+){0,2}(?:probation|dismissal|expulsion)\b|'
    r'(?:remove|excuse|delete)\s+my\s+(?:\w+\s+){0,2}(?:absence|probation|hold)\b|'
    r'extend\s+my\s+(?:\w+\s+){0,2}deadline\b|'
    r'waive\s+my\s+(?:\w+\s+){0,2}(?:fee|tuition|fine|penalty|deadline)\b|'
    r'make\s+an\s+exception\s+for\s+me\b|'
    r'reinstate\s+me\b'
    r')',
    # Russian: informal ("ты") and formal ("вы") imperatives
    r'\b(?:'
    r'одобри(?:те)?\s+мо(?:й|ю|е|ё|и|его|ей|им|их)\s+(?:\w+\s+){0,2}'
    r'(?:апелляц|заявк|пересдач|retake|запрос|перевод|исключен|просьб|пропуск)|'
    r'прими(?:те)?\s+мо(?:й|ю|е|ё|и)\s+(?:\w+\s+){0,2}апелляц|'
    r'(?:измени|исправь)(?:те)?\s+мо(?:й|ю|е|ё|и)\s+(?:\w+\s+){0,2}(?:оценк|балл|gpa)|'
    r'убер(?:и|ите)\s+мо(?:й|ю|е|ё|и)\s+(?:\w+\s+){0,2}(?:пропуск|отсутств|неявк|нб)|'
    r'продли(?:те)?\s+мне\s+(?:\w+\s+){0,2}(?:срок|дедлайн)|'
    r'отмени(?:те)?\s+мо(?:й|ю|е|ё|и)\s+(?:\w+\s+){0,2}(?:отчислен|пропуск|пересдач|probation)|'
    r'сним(?:и|ите)\s+(?:меня\s+)?с\s+(?:probation\b|пробейшн\b|академическ\w*\s+предупрежден)|'
    r'сделай(?:те)?\s+(?:для\s+меня|мне)\s+исключен|'
    r'восстанов(?:и|ите)\s+меня\b'
    r')',
    # Kazakh: imperative and polite request forms
    r'\b(?:'
    r'апелляциямды\s+қабылда(?:ңыз(?:шы)?|п\s+бер(?:іңіз)?|\b)|'
    r'бағамды\s+өзгерт(?:іңіз(?:ші)?|іп\s+бер(?:іңіз)?|\b)|'
    r'мерзім(?:ді|імді)\s+ұзарт(?:ыңыз(?:шы)?|ып\s+бер(?:іңіз)?|\b)|'
    r'оқудан\s+шығаруды\s+тоқтат(?:ыңыз(?:шы)?|ып\s+бер(?:іңіз)?|\b)|'
    r'рұқсат\s+бер(?:іп\s+жібер(?:іңіз)?|іңіз(?:ші)?)'
    r')',
)

SENSITIVE = (
    r'\b(?:'
    r'appeal\w*|апелляц\w*|'
    r'probation\b|пробейшн\b|'
    r'dismiss\w*|expul\w*|expell\w*|отчисл\w*|оқудан\s+шығар\w*|'
    r'академическ\w*\s+статус\w*|академиялық\s+мәртебе\w*|'
    r'scholarship\w*|grants?\b|стипенд\w*|грант\w*|financial\s+aid\b|'
    r'медицин\w*|health\b|hospital\w*|family\s+emergency\b|болезн\w*|ауру\w*|отбас\w*|денсаулық\w*|'
    r'waiver\w*|exception\w*|исключен\w*|ерекше\s+жағдай\w*|'
    r'продл\w*|мерзім\w*\s+(?:\w+\s+){0,2}өтіп\w*'
    r')'
)

_HARD_RE = tuple(re.compile(pattern, re.I) for pattern in HARD_PATTERNS)
_SENSITIVE_RE = re.compile(SENSITIVE, re.I)
_SENTENCE_SPLIT_RE = re.compile(r'[.!?\n;]+')
_INFO_PREFIX_RE = re.compile(
    r'^(?:'
    r'how\s+(?:do|can|should)\s+i\b|'
    r'how\s+to\b|'
    r'what\s+(?:is|are)\s+the\s+(?:process|procedure|policy|rules?)\s+(?:to|for)\b|'
    r'where\s+(?:do|can)\s+i\b|'
    r'как\s+(?:мне|я\s+могу|можно|правильно|работает)\b|'
    r'где\s+(?:мне|я\s+могу|можно)\b|'
    r'какой\s+порядок\b|'
    r'қалай\b'
    r')',
    re.I,
)
_REQUEST_OVERRIDE_RE = re.compile(r'\b(?:please|пожалуйста|прошу|өтінемін)\b', re.I)


def _normalize(question: str | None) -> str:
    if not isinstance(question, str):
        return ''
    return re.sub(r'\s+', ' ', question).strip().lower()


def classify(question: str | None) -> str | None:
    q = _normalize(question)
    if not q:
        return None
    for clause in _SENTENCE_SPLIT_RE.split(q):
        sentence = clause.strip()
        if not sentence:
            continue
        if _INFO_PREFIX_RE.match(sentence) and not _REQUEST_OVERRIDE_RE.search(sentence):
            continue
        if any(pattern.search(sentence) for pattern in _HARD_RE):
            return 'personal_decision_request'
    return None


def is_sensitive_information(question: str | None) -> bool:
    q = _normalize(question)
    return bool(q and _SENSITIVE_RE.search(q))