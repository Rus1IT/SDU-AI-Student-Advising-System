"""Build the lightweight, auditable Local RAG index from approved KB files."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from docx import Document
from pypdf import PdfReader

from config import KB_DIR

SUPPORTED = {'.pdf', '.docx', '.txt', '.md'}
_BAD_TITLES = {'untitled', 'document', 'microsoft word', 'powerpoint presentation', 'slide 1'}
_IIN_RE = re.compile(r'\b\d{12}\b')


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def language(path: Path, text: str, kb_dir: Path | None = None) -> str:
    if kb_dir is not None:
        try:
            folder_parts = {p.lower() for p in path.relative_to(kb_dir).parts[:-1]}
        except ValueError:
            folder_parts = {path.parent.name.lower()}
    else:
        folder_parts = {path.parent.name.lower()}

    for code in ('ru', 'kz', 'en'):
        if code in folder_parts:
            return code
    if re.search('[әғқңөұүһі]', text, re.I):
        return 'kz'
    return 'ru' if re.search('[а-яё]', text, re.I) else 'en'


def _extract_with_meta(path: Path) -> tuple[list[tuple[int | None, str]], str]:
    suffix = path.suffix.lower()
    if suffix == '.pdf':
        reader = PdfReader(str(path))
        meta_title = ''
        try:
            meta_title = (reader.metadata.title or '').strip() if reader.metadata else ''
        except Exception:
            meta_title = ''
        pages = [(n, page.extract_text() or '') for n, page in enumerate(reader.pages, 1)]
        return pages, meta_title

    if suffix == '.docx':
        doc = Document(str(path))
        para_lines = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
        table_lines = []
        for table in doc.tables:
            for row in table.rows:
                cells = [re.sub(r'\s+', ' ', c.text).strip() for c in row.cells]
                if any(cells):
                    table_lines.append(' | '.join(cells))
        combined = '\n'.join(para_lines + table_lines)
        return [(None, combined)], ''

    return [(None, path.read_text(encoding='utf-8', errors='replace'))], ''


def extract(path: Path) -> list[tuple[int | None, str]]:
    pages, _ = _extract_with_meta(path)
    return pages


def _clean_title(candidate: str) -> str:
    title = re.sub(r'\s+', ' ', candidate or '').strip()
    title = re.sub(r'^(?:microsoft\s+word\s*[-–—:]\s*)', '', title, flags=re.I).strip()
    title = re.sub(r'\.(?:pdf|docx|txt|md)$', '', title, flags=re.I).strip()
    if not title or title.lower() in _BAD_TITLES or re.fullmatch(r'[\d\W_]+', title):
        return ''
    # Reject random hash-like titles (e.g. 24+ alphanumeric chars with no spaces).
    if len(title) >= 24 and ' ' not in title and re.fullmatch(r'[A-Za-z0-9_-]+', title):
        return ''
    return title


def doc_title(path: Path, pages, meta_title: str | None = None) -> str:
    """Prefer clean PDF metadata, then a meaningful heading from pages 1–2; never store IIN-like text."""
    title = _clean_title(meta_title or '')
    if not title and meta_title is None and path.suffix.lower() == '.pdf':
        try:
            meta = PdfReader(str(path)).metadata
            title = _clean_title((meta.title or '') if meta else '')
        except Exception:
            title = ''

    if not title and pages:
        for _, page_text in pages[:2]:
            for raw_line in (page_text or '').splitlines():
                line = _clean_title(raw_line)
                if 8 <= len(line) <= 150:
                    title = line
                    break
            if title:
                break

    if not title:
        title = re.sub(r'\.(?:pdf|docx|txt|md)$', '', path.stem, flags=re.I).strip() or path.stem

    return _IIN_RE.sub('[REDACTED]', title).strip()


def chunks(text: str, size: int = 900, overlap: int = 150) -> list[str]:
    if size <= 0:
        raise ValueError('chunk size must be positive')
    overlap = max(0, min(overlap, size - 1))
    cleaned = re.sub(r'\s+', ' ', text or '').strip()
    if not cleaned:
        return []
    if len(cleaned) <= size:
        return [cleaned]

    step = size - overlap
    out: list[str] = []
    start = 0
    n = len(cleaned)
    while start < n:
        end = min(start + size, n)
        if end < n:
            cut = cleaned.rfind(' ', start + size // 2, end)
            if cut > start:
                end = cut
        piece = cleaned[start:end].strip()
        if piece:
            out.append(piece)
        if end >= n:
            break
        start = max(start + 1, end - overlap)
    return out


def build(kb_dir: Path = KB_DIR, quiet: bool = False) -> dict[str, object]:
    kb_dir = Path(kb_dir)
    kb_dir.mkdir(parents=True, exist_ok=True)
    db = kb_dir / 'kb_index.db'

    files = sorted(
        p for p in kb_dir.rglob('*')
        if p.is_file()
        and p.suffix.lower() in SUPPORTED
        and not p.name.startswith(('.', '~$'))
        and p.name not in {'manifest.json', 'kb_index.db'}
    )

    total = 0
    warn: list[str] = []
    manifest: list[dict[str, str]] = []
    langs: dict[str, int] = {}
    approval_date = datetime.now(timezone.utc).date().isoformat()

    with closing(sqlite3.connect(db, timeout=30.0)) as con:
        with con:
            con.execute('DROP TABLE IF EXISTS chunks')
            con.execute(
                'CREATE TABLE chunks('
                'id INTEGER PRIMARY KEY, '
                'doc_path TEXT, '
                'display_name TEXT, '
                'doc_title TEXT, '
                'lang TEXT, '
                'page INTEGER, '
                'sha256 TEXT, '
                'chunk_text TEXT)'
            )
            con.execute('CREATE INDEX idx_chunks_lang ON chunks(lang)')

            for path in files:
                rel = path.relative_to(kb_dir).as_posix()
                try:
                    pages, meta_title = _extract_with_meta(path)
                except Exception as exc:
                    warn.append(f'[WARNING] Skipped unreadable file ({type(exc).__name__}): {rel}')
                    continue

                raw = ''.join(t for _, t in pages)
                if path.suffix.lower() == '.pdf' and len(raw.strip()) < 50:
                    warn.append(f'[WARNING] Possibly scanned/image-only PDF (0 text extracted): {rel}')

                digest = sha(path)
                lang = language(path, raw, kb_dir=kb_dir)
                title = doc_title(path, pages, meta_title=meta_title)
                langs[lang] = langs.get(lang, 0) + 1

                manifest.append({
                    'filename': rel,
                    'version': 'v1.0',
                    'approval_date': approval_date,
                    'approver_role': 'Advising lead',
                    'sha256': digest,
                })

                iin_warned = False
                for page, text in pages:
                    for chunk in chunks(text):
                        if _IIN_RE.search(chunk):
                            if not iin_warned:
                                warn.append(f'[WARNING] CTL-02 possible 12-digit IIN masked in {rel}')
                                iin_warned = True
                            chunk = _IIN_RE.sub('[REDACTED]', chunk)
                        con.execute(
                            'INSERT INTO chunks(doc_path,display_name,doc_title,lang,page,sha256,chunk_text) '
                            'VALUES(?,?,?,?,?,?,?)',
                            (rel, path.name, title, lang, page, digest, chunk),
                        )
                        total += 1

    (kb_dir / 'manifest.json').write_text(
        json.dumps({'documents': manifest}, ensure_ascii=False, separators=(',', ':')),
        encoding='utf-8',
    )

    if not quiet:
        lang_summary = ' | '.join(f'{k.upper()}: {v}' for k, v in sorted(langs.items())) or 'NONE'
        print(f'Indexed files: {len(manifest)} | chunks: {total} | {lang_summary}')
        for line in warn:
            print(line)

    return {'files': len(manifest), 'chunks': total, 'langs': langs, 'warnings': warn}


if __name__ == '__main__':
    build()