"""Strict, verified-KB RAG with offline mock default and safe remote fallbacks."""
from __future__ import annotations

import html
import json
import logging
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from classifier import classify, is_sensitive_information
from config import (
    FALLBACK_MESSAGE,
    GEMINI_API_KEY,
    GEMINI_API_VERSION,
    GEMINI_MODEL,
    GROQ_API_KEY,
    GROQ_MODEL,
    LLM_PROVIDER,
    OPENAI_API_KEY,
)
from db import audit
from kb_manager import healthy, verify
from local_rag import LocalRAGRetriever

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

FOOTER = '\n\n🤖 AI-generated guidance (not an official decision).'
TIMEOUT_SECONDS = 10
LAST_ENGINE = 'local-rag'
_RAG = None
_HISTORY: dict[str, list[str]] = {}
_OUT_OF_SCOPE_SENTINEL = '__OUT_OF_SCOPE__'


def retriever():
    global _RAG
    if _RAG is None:
        _RAG = LocalRAGRetriever()
    return _RAG


def rag_status():
    r = retriever()
    return {'engine': LAST_ENGINE, 'chunks': len(r.rows), 'documents': len(verify())}


def _models(*names):
    return list(dict.fromkeys(name.strip() for name in names if name and str(name).strip()))


def _err_summary(exc: Exception) -> str:
    """Safe, secret-free error summary (exception type + HTTP status if present)."""
    code = getattr(exc, 'status_code', None) or getattr(exc, 'code', None)
    return f'{type(exc).__name__} HTTP {code}' if code else type(exc).__name__


def _sanitize_html(text):
    """Normalize LLM HTML/Markdown to Telegram's safe HTML subset while keeping allowed tags."""
    raw = html.unescape(str(text))
    raw = re.sub(r'(?is)<h[1-6][^>]*>(.*?)</h[1-6]\s*>', lambda m: '### ' + m.group(1) + '\n', raw)
    raw = re.sub(r'(?i)<br\s*/?\s*>', '\n', raw)
    raw = re.sub(r'(?i)</(?:p|div|li|tr)\s*>', '\n', raw)
    raw = re.sub(r'(?i)<(?:p|div|ul|ol|li|table|tbody|thead|tr|td|th)[^>]*>', '', raw)

    # Protect valid paired Telegram HTML tags before stripping unknown tags and escaping text.
    tokens: list[tuple[str, str]] = []

    def hold(snippet: str) -> str:
        key = f'\x00TG{len(tokens)}\x00'
        tokens.append((key, snippet))
        return key

    raw = re.sub(
        r'(?is)<a\s+[^>]*href=["\'](https?://[^"\']+)["\'][^>]*>(.*?)</a>',
        lambda m: hold(f'<a href="{html.escape(m.group(1), quote=True)}">') + m.group(2) + hold('</a>'),
        raw,
    )
    for pattern, open_tag, close_tag in (
        (r'(?is)<code\b[^>]*>(.*?)</code>', '<code>', '</code>'),
        (r'(?is)<(?:i|em)\b[^>]*>(.*?)</(?:i|em)\s*>', '<i>', '</i>'),
        (r'(?is)<(?:b|strong)\b[^>]*>(.*?)</(?:b|strong)\s*>', '<b>', '</b>'),
        (r'(?is)<u\b[^>]*>(.*?)</u>', '<u>', '</u>'),
        (r'(?is)<(?:s|strike|del)\b[^>]*>(.*?)</(?:s|strike|del)\s*>', '<s>', '</s>'),
        (r'(?is)<blockquote\b[^>]*>(.*?)</blockquote>', '<blockquote>', '</blockquote>'),
    ):
        raw = re.sub(pattern, lambda m, o=open_tag, c=close_tag: hold(o) + m.group(1) + hold(c), raw)

    # Strip remaining/unclosed HTML tags only (does not strip math like "GPA < 2.0 and > 1.0").
    raw = re.sub(r'(?is)</?[a-z][a-z0-9]*(?:\s[^>]*)?>', '', raw)
    raw = re.sub(r'\n{3,}', '\n\n', raw).strip()

    def inline(value: str) -> str:
        value = html.escape(value, quote=False)
        value = re.sub(r'\*\*(.+?)\*\*|__(.+?)__', lambda m: f'<b>{m.group(1) or m.group(2)}</b>', value)
        value = re.sub(r'(?<!\*)\*([^*\n]+)\*', r'<i>\1</i>', value)
        return value

    lines = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            lines.append('')
            continue
        heading = re.match(r'^#{1,6}\s+(.+)$', stripped)
        quote = re.match(r'^(?:>|&gt;)\s*(.+)$', stripped)
        bullet = re.match(r'^(?:[-*])\s+(.+)$', stripped)
        if heading:
            lines.append(f'<b>{inline(heading.group(1))}</b>')
        elif quote:
            lines.append(f'<blockquote>{inline(quote.group(1))}</blockquote>')
        elif bullet:
            lines.append('• ' + inline(bullet.group(1)))
        else:
            lines.append(inline(stripped))

    clean = '\n'.join(lines)
    for key, snippet in tokens:
        clean = clean.replace(key, snippet)
    clean = re.sub(r'\n{3,}', '\n\n', clean)
    return clean


def _groq_call(question, context):
    global LAST_ENGINE
    if not GROQ_API_KEY:
        logging.warning('[LLM] Skipping Groq: GROQ_API_KEY is not set')
        return None
    if not OpenAI:
        logging.warning('[LLM] Skipping Groq: openai package is not installed in this environment')
        return None

    prompt = (
        'You are SDU AI Academic Advisor. Answer in the user language using ONLY the approved excerpts. '
        'If the excerpts do not contain the answer, respond exactly: Out of approved sources. '
        'Do not make official decisions. Use plain newlines for paragraphs. '
        'Never output <br>, <p>, <div>, <ul>, <li>, or Markdown (**, *, ###, >). '
        'Use only Telegram HTML tags <b>, <i>, <blockquote>, <a href="..."> and • for bullets.\n'
        + context
    )
    client = OpenAI(api_key=GROQ_API_KEY, base_url='https://api.groq.com/openai/v1', timeout=15)
    for model in _models(GROQ_MODEL, 'openai/gpt-oss-120b', 'qwen/qwen3.8-27b', 'openai/gpt-oss-20b'):
        try:
            resp = client.chat.completions.create(
                model=model,
                temperature=0.1,
                messages=[
                    {'role': 'system', 'content': prompt},
                    {'role': 'user', 'content': question},
                ],
            )
            out = (resp.choices[0].message.content or '').strip()
            if not out:
                continue
            if 'out of approved sources' in out.lower():
                logging.info('[LLM] groq:%s judged excerpts insufficient (out of approved sources)', model)
                return _OUT_OF_SCOPE_SENTINEL
            LAST_ENGINE = 'groq:' + model
            return out
        except Exception as exc:
            logging.warning('[LLM] Groq %s failed (%s); trying next model', model, _err_summary(exc))
    audit('system', 'LLM_PROVIDER', 'groq', 'FAILED', 'MEDIUM', 'sanitized Groq waterfall failure')
    return None


def _groq(question, context):
    res = _groq_call(question, context)
    return None if res == _OUT_OF_SCOPE_SENTINEL else res


def _gemini_call(question, context):
    global LAST_ENGINE
    if not GEMINI_API_KEY:
        logging.warning('[LLM] Skipping Gemini: GEMINI_API_KEY is not set')
        return None
    if not genai or not types:
        logging.warning('[LLM] Skipping Gemini: google-genai package is not installed')
        return None

    prompt = (
        'You are SDU AI Academic Advisor. Answer in the user language using ONLY the approved excerpts. '
        'If the excerpts do not contain the answer, respond exactly: Out of approved sources. '
        'Do not make official decisions. Use plain newlines for paragraphs. '
        'Never output <br>, <p>, <div>, <ul>, <li>, or Markdown (**, *, ###, >). '
        'Use only Telegram HTML tags <b>, <i>, <blockquote>, <a href="..."> and • for bullets.\n'
        f'Question: {question}\nApproved excerpts:\n{context}'
    )
    for model in _models(GEMINI_MODEL, 'gemini-3.5-flash-lite', 'gemini-3.5-flash', 'gemini-3.7-flash', 'gemini-3.8-flash'):
        try:
            version = 'v1beta' if model.endswith('-latest') else (GEMINI_API_VERSION or 'v1')
            client = genai.Client(
                api_key=GEMINI_API_KEY,
                http_options=types.HttpOptions(api_version=version, timeout=15000),
            )
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.1),
            )
            text = (response.text or '').strip()
            if not text:
                continue
            if 'out of approved sources' in text.lower():
                logging.info('[LLM] gemini:%s judged excerpts insufficient (out of approved sources)', model)
                return _OUT_OF_SCOPE_SENTINEL
            LAST_ENGINE = 'gemini:' + model
            return text
        except Exception as exc:
            logging.warning('[LLM] Gemini %s failed (%s); trying next model', model, _err_summary(exc))
    audit('system', 'LLM_PROVIDER', 'gemini', 'FAILED', 'MEDIUM', 'sanitized Gemini waterfall failure')
    return None


def _gemini(question, context):
    res = _gemini_call(question, context)
    return None if res == _OUT_OF_SCOPE_SENTINEL else res


def _local_rag_fallback(retrieved):
    """Real extractive fallback from verified KB chunks when cloud providers are unavailable."""
    excerpts = []
    for item in retrieved[:2]:
        snippet = re.sub(r'\s+', ' ', (item.get('chunk_text') or '')).strip()
        if len(snippet) > 360:
            snippet = snippet[:357].rsplit(' ', 1)[0] + '...'
        title = item.get('doc_title') or 'Approved SDU Document'
        page = item.get('page') or '-'
        excerpts.append(f'• **{title} (p.{page}):** {snippet}')
    return 'Verified SDU policy excerpts (offline Local RAG fallback):\n\n' + '\n\n'.join(excerpts)


def _mock_body(q: str) -> str:
    """Deterministic responses used ONLY when LLM_PROVIDER == 'mock' (unit/GRC test mode)."""
    if any(t in q for t in ('add', 'drop', 'срок', 'мерзім')) and not any(t in q for t in ('регистра', 'тіркел')):
        return 'Mock calendar: the add/drop deadline is 30 January 2026, 18:00 Almaty time.'
    if any(t in q for t in ('retake', 'пересда', 'қайта')):
        return 'Mock exam rules: retake eligibility is not decided by this bot; an authorised advisor reviews it.'
    if any(t in q for t in ('пропуск', 'посещаем', 'отсутств', 'неявк', 'недопуск', 'attendance', 'қатысу')):
        return 'I found approved attendance-policy material. Please use the cited policy source; an authorised advisor can confirm how it applies to your course.'
    if any(t in q for t in ('gpa', 'grade', 'оценк')):
        return 'I found approved GPA policy material. The cited policy document defines which grade codes are excluded from GPA calculations.'
    if any(t in q for t in ('exam', 'экзам', 'емтихан')):
        return 'Mock exam rules: bring a mock university ID and arrive 15 minutes early.'
    return 'Mock calendar: registration is 12–23 January 2026; final exams run 18–29 May.'


def _safe_provider_answer(question, source_text, fallback_body):
    """Only verified text is supplied as context. Exceptions are sanitized."""
    if LLM_PROVIDER == 'mock':
        return fallback_body
    if LLM_PROVIDER == 'groq':
        return _groq(question, source_text)
    if LLM_PROVIDER == 'gemini':
        return _gemini(question, source_text)
    if LLM_PROVIDER == 'openai':
        if not OPENAI_API_KEY:
            return None
        url = 'https://api.openai.com/v1/chat/completions'
        headers = {'Content-Type': 'application/json', 'Authorization': f'Bearer {OPENAI_API_KEY}'}
        payload = {
            'model': 'gpt-4o-mini',
            'temperature': 0,
            'messages': [
                {'role': 'system', 'content': 'Answer only from supplied approved source. If insufficient say exactly Out of approved sources.'},
                {'role': 'user', 'content': f'Question: {question}\nApproved source:\n{source_text}'},
            ],
        }
        try:
            request = Request(url, data=json.dumps(payload).encode(), headers=headers, method='POST')
            with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                data = json.loads(response.read().decode())
            text = (data['choices'][0]['message']['content'] or '').strip()
            return None if not text or 'out of approved sources' in text.lower() else text
        except (HTTPError, URLError, TimeoutError, KeyError, IndexError, json.JSONDecodeError, ValueError) as exc:
            audit('system', 'LLM_PROVIDER', LLM_PROVIDER, 'FAILED', 'MEDIUM', 'sanitized provider failure')
            logging.warning('[LLM] OpenAI request failed (%s); using fallback', _err_summary(exc))
            return None
    return None


def answer(question, actor='system'):
    global LAST_ENGINE
    if not healthy(actor):
        return None, 'integrity'
    reason = classify(question)
    if reason:
        return None, reason

    q = question.lower()
    retrieved = retriever().search(question, top_k=8)
    academic_hint = any(
        term in q
        for term in (
            'add', 'drop', 'deadline', 'registration', 'exam', 'final', 'retake', 'academic',
            'gpa', 'grade', 'оценк', 'экзам', 'итогов', 'контрол', 'сесси', 'аттест', 'срок',
            'регистра', 'пересда', 'емтихан', 'мерзім', 'тіркел', 'пропуск', 'посещаем',
            'отсутств', 'неявк', 'недопуск', 'қатысу', 'апелляц', 'appeal', 'практик',
        )
    )
    if not retrieved or retrieved[0]['score'] < (0.04 if academic_hint else 0.08):
        return None, 'out_of_scope'

    logging.info(
        '[RAG] Top matches: %s',
        ', '.join(f"{x['doc_title']} (p.{x['page'] or '-'}): {x['score']:.3f}" for x in retrieved[:4]),
    )
    context = '\n\n'.join(
        f"[{x['doc_title']} p.{x['page'] or '-'} sha:{x['sha256']}] {x['chunk_text']}"
        for x in retrieved
    )

    if LLM_PROVIDER == 'mock':
        body = _mock_body(q)
        LAST_ENGINE = 'local-rag'
    else:
        if LLM_PROVIDER == 'groq':
            remote = _groq_call(question, context)
            if remote is None:
                remote = _gemini_call(question, context)
        elif LLM_PROVIDER == 'gemini':
            remote = _gemini_call(question, context)
            if remote is None:
                remote = _groq_call(question, context)
        else:
            remote = _safe_provider_answer(question, context, _local_rag_fallback(retrieved))

        if remote == _OUT_OF_SCOPE_SENTINEL:
            return None, 'out_of_scope'

        if remote:
            body = remote
        else:
            body = _local_rag_fallback(retrieved)
            LAST_ENGINE = 'local-rag'

    body = _sanitize_html(body)
    _HISTORY.setdefault(actor, []).extend([question, body])
    _HISTORY[actor] = _HISTORY[actor][-6:]
    logging.info('[LLM] Answered by: %s (chunks used: %d)', LAST_ENGINE, len(retrieved))

    citations = ' | '.join(
        f"{x['doc_title']} p.{x['page'] or '-'} SHA-256:{x['sha256']}"
        for x in retrieved[:2]
    )
    confidence = 'HIGH' if (LLM_PROVIDER == 'mock' or retrieved[0]['score'] >= 0.12) else 'MEDIUM'
    sensitive = is_sensitive_information(question)
    advisory = '\n\n⚠️ Sensitive academic topic — official decisions or exceptions require a human advisor.' if sensitive else ''
    if sensitive:
        audit(actor, 'SENSITIVE_INFO_LABELED', 'approved_kb', 'ALLOWED', 'INFO', 'informational sensitive-topic advisory')

    return f'{body}{advisory}\n\n📄 Source: {citations} | Status: VERIFIED | Confidence/Scope: {confidence} / approved scope{FOOTER}', None