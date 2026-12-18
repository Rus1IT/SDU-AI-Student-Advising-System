"""Fast, dependency-light lexical retrieval for EN/RU/KZ approved documents."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import re
import sqlite3

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from config import KB_DIR

GLOSSARY: dict[str, str] = {
    'exam': 'экзамен итоговый контроль сессия аттестация емтихан final',
    'final': 'экзамен итоговый контроль сессия аттестация емтихан exam',
    'емтихан': 'экзамен итоговый контроль сессия аттестация exam final',
    'экзамен': 'итоговый контроль сессия аттестация емтихан exam final',
    'retake': 'пересдача fx летний семестр ретейк қайта тапсыру',
    'fx': 'пересдача retake летний семестр ретейк қайта',
    'қайта': 'пересдача retake fx летний семестр',
    'пересдача': 'retake fx летний семестр ретейк қайта',
    'appeal': 'апелляция апелляциялық',
    'апелляц': 'appeal апелляция',
    'add': 'регистрация эдд дроп drop тіркеу',
    'drop': 'регистрация эдд дроп add тіркеу',
    'registration': 'регистрация эдд дроп тіркеу add drop',
    'тірке': 'регистрация registration add drop',
    'attendance': 'посещаемость отсутствие неявка лимит пропусков процент посещаемости недопуск қатысу',
    'қатысу': 'attendance посещаемость отсутствие неявка лимит пропусков недопуск',
    'пропуск': 'attendance посещаемость отсутствие неявка лимит пропусков процент посещаемости недопуск қатысу',
    'сколько можно': 'лимит пропусков процент посещаемости недопуск attendance',
    'отсутств': 'attendance посещаемость неявка пропуск қатысу',
    'неявк': 'attendance посещаемость отсутствие пропуск',
    'недопуск': 'attendance посещаемость лимит пропусков',
    'probation': 'отчисление академическая задолженность gpa академиялық',
    'dismissal': 'отчисление академическая задолженность gpa оқудан шығару',
    'отчислен': 'dismissal probation академическая задолженность gpa оқудан шығару',
    'deadline': 'срок дедлайн мерзім',
    'мерзім': 'deadline срок дедлайн',
    'срок': 'deadline дедлайн мерзім',
    'medical': 'медицинская справка уважительная причина медициналық анықтама',
    'справк': 'medical медицинская справка уважительная причина анықтама',
    'анықтама': 'medical медицинская справка уважительная причина',
    'scholarship': 'стипендия грант шәкіртақы',
    'grant': 'стипендия грант scholarship шәкіртақы',
    'шәкіртақы': 'scholarship grant стипендия грант',
    'стипенд': 'scholarship grant шәкіртақы',
    'dorm': 'общежитие жатақхана dormitory',
    'жатақхана': 'dorm dormitory общежитие',
    'общежит': 'dorm dormitory жатақхана',
    'transfer': 'перевод ауысу',
    'ауысу': 'transfer перевод',
    'перевод': 'transfer ауысу',
    'withdrawal': 'отказ от курса withdrawal w aw',
    'gpa': 'оценки не влияющие средний балл W AW I AU P NP',
    'grade': 'оценки оценка средний балл GPA баға',
    'оценк': 'grade grades не влияющие средний балл GPA W AW I AU P NP баға',
    'баға': 'grade grades оценка средний балл GPA',
}


def _compile_glossary(glossary: dict[str, str]) -> list[tuple[re.Pattern[str], list[str]]]:
    compiled: list[tuple[re.Pattern[str], list[str]]] = []
    for key, expansion in glossary.items():
        if re.fullmatch(r'[a-z0-9]+', key):
            # Short ASCII keys require exact word match (optional plural) to avoid "add" -> "address".
            pattern = rf'\b{re.escape(key)}s?\b' if len(key) <= 5 else rf'\b{re.escape(key)}'
        else:
            # Cyrillic/Kazakh stems match at word start (handles inflections, avoids mid-word noise).
            pattern = rf'(?<!\w){re.escape(key)}'
        compiled.append((re.compile(pattern, re.I), expansion.split()))
    return compiled


_GLOSSARY_PATTERNS = _compile_glossary(GLOSSARY)
_KZ_RE = re.compile(r'[әғқңөұүһі]', re.I)
_RU_RE = re.compile(r'[а-яё]', re.I)
_TOKEN_RE = re.compile(r'\w+', re.UNICODE)


def _detect_lang(text: str) -> str:
    if _KZ_RE.search(text):
        return 'kz'
    if _RU_RE.search(text):
        return 'ru'
    return 'en'


class LocalRAGRetriever:
    def __init__(self, db_path: Path | str = KB_DIR / 'kb_index.db'):
        self.db_path = Path(db_path)
        self.rows: list[tuple] = []
        self.document_count: int = 0
        self.word: TfidfVectorizer | None = None
        self.char: TfidfVectorizer | None = None
        self.word_matrix = None
        self.char_matrix = None
        self._db_mtime: float | None = None
        self.reload()

    def reload(self) -> None:
        if not self.db_path.exists():
            from ingest_kb import build
            build(kb_dir=self.db_path.parent, quiet=True)

        self.rows = []
        self.document_count = 0
        self.word = None
        self.char = None
        self.word_matrix = None
        self.char_matrix = None

        if not self.db_path.exists():
            return

        with closing(sqlite3.connect(self.db_path, timeout=30.0)) as con:
            cols = {r[1] for r in con.execute('PRAGMA table_info(chunks)').fetchall()}
            if 'lang' in cols:
                self.rows = con.execute(
                    'SELECT display_name, doc_title, page, sha256, chunk_text, lang FROM chunks'
                ).fetchall()
            else:
                base_rows = con.execute(
                    'SELECT display_name, doc_title, page, sha256, chunk_text FROM chunks'
                ).fetchall()
                self.rows = [(*r, _detect_lang(r[4] or '')) for r in base_rows]
            self.document_count = con.execute(
                'SELECT COUNT(DISTINCT doc_path) FROM chunks'
            ).fetchone()[0]

        try:
            self._db_mtime = self.db_path.stat().st_mtime
        except OSError:
            self._db_mtime = None

        # Index title + body together so queries naming a document title match cleanly.
        texts = [f"{r[1] or ''} {r[4] or ''}".strip() for r in self.rows]
        if texts and any(texts):
            try:
                self.word = TfidfVectorizer(
                    ngram_range=(1, 2),
                    lowercase=True,
                    token_pattern=r'(?u)\b\w+\b',
                )
                self.word_matrix = self.word.fit_transform(texts)
            except ValueError:
                self.word = None
                self.word_matrix = None
            try:
                self.char = TfidfVectorizer(
                    analyzer='char_wb',
                    ngram_range=(3, 5),
                    lowercase=True,
                )
                self.char_matrix = self.char.fit_transform(texts)
            except ValueError:
                self.char = None
                self.char_matrix = None

    def _maybe_reload(self) -> None:
        try:
            mtime = self.db_path.stat().st_mtime
        except OSError:
            return
        if self._db_mtime is not None and mtime != self._db_mtime:
            self.reload()

    def expanded(self, q: str) -> str:
        low = (q or '').lower()
        existing = set(_TOKEN_RE.findall(low))
        extras: list[str] = []
        seen: set[str] = set()
        for pattern, terms in _GLOSSARY_PATTERNS:
            if pattern.search(low):
                for tok in terms:
                    tl = tok.lower()
                    if tl not in existing and tl not in seen:
                        seen.add(tl)
                        extras.append(tok)
        return f"{q} {' '.join(extras)}".strip() if extras else (q or '')

    def search(self, query: str, top_k: int = 6) -> list[dict]:
        self._maybe_reload()
        if not self.rows or not isinstance(query, str) or not query.strip() or top_k <= 0:
            return []
        if self.word is None and self.char is None:
            return []

        q_lang = _detect_lang(query)
        q = self.expanded(query)

        if self.word is not None and self.char is not None:
            w = cosine_similarity(self.word.transform([q]), self.word_matrix)[0]
            c = cosine_similarity(self.char.transform([q]), self.char_matrix)[0]
            scores = 0.6 * c + 0.4 * w
        elif self.char is not None:
            scores = cosine_similarity(self.char.transform([q]), self.char_matrix)[0]
        else:
            scores = cosine_similarity(self.word.transform([q]), self.word_matrix)[0]

        # Give a modest boost to same-language chunks once you add EN/KZ PDFs,
        # while keeping cross-lingual retrieval working whenever only another language has the answer.
        adjusted = scores.copy()
        for idx, row in enumerate(self.rows):
            row_lang = row[5] if len(row) > 5 else ''
            if row_lang == q_lang and adjusted[idx] >= 0.05:
                adjusted[idx] = min(1.0, adjusted[idx] * 1.15)

        order = adjusted.argsort()[::-1][:top_k]
        return [
            {
                'display_name': self.rows[i][0],
                'doc_title': self.rows[i][1],
                'page': self.rows[i][2],
                'sha256': (self.rows[i][3] or '')[:8],
                'score': float(adjusted[i]),
                'chunk_text': self.rows[i][4],
                'lang': self.rows[i][5] if len(self.rows[i]) > 5 else '',
            }
            for i in order
        ]