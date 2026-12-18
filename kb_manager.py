"""CTL-01 approved source integrity gate."""
from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

from config import KB_DIR
from db import audit, setting


def digest(path: Path | str) -> str:
    """Compute SHA-256 in 64 KB chunks without loading large PDFs into memory."""
    h = hashlib.sha256()
    with Path(path).open('rb') as fh:
        for block in iter(lambda: fh.read(65536), b''):
            h.update(block)
    return h.hexdigest()


def manifest() -> dict:
    return json.loads((KB_DIR / 'manifest.json').read_text(encoding='utf-8'))


def _safe_kb_path(filename: str) -> Path | None:
    if not isinstance(filename, str) or not filename.strip():
        return None
    root = KB_DIR.resolve()
    try:
        candidate = (root / filename).resolve()
        candidate.relative_to(root)
    except (OSError, ValueError):
        return None
    return candidate


def verify() -> list[dict]:
    try:
        m = manifest()
    except (OSError, json.JSONDecodeError, ValueError):
        return []

    documents = m.get('documents') if isinstance(m, dict) else None
    if not isinstance(documents, list):
        return []

    tampered = setting('tamper', '0') == '1'
    results: list[dict] = []

    for d in documents:
        if not isinstance(d, dict):
            results.append({'filename': '', 'sha256': '', 'live_hash': 'INVALID_ENTRY', 'ok': False})
            continue
        filename = d.get('filename', '')
        expected = str(d.get('sha256', '') or '')
        path = _safe_kb_path(filename)
        if path is None:
            live = 'INVALID_PATH'
            ok = False
        elif not path.is_file():
            live = 'MISSING'
            ok = False
        else:
            try:
                live = digest(path)
                ok = (not tampered) and bool(expected) and hmac.compare_digest(live, expected)
            except OSError:
                live = 'UNREADABLE'
                ok = False
        results.append({**d, 'live_hash': live, 'ok': ok})

    return results


def healthy(actor: str = 'system') -> bool:
    results = verify()
    ok = bool(results) and all(x.get('ok') for x in results)
    if not ok:
        reason = (
            'Missing, empty, or corrupted KB manifest'
            if not results
            else 'SHA-256 mismatch or simulated tamper'
        )
        audit(actor, 'KB_INTEGRITY', 'knowledge_base', 'DENIED', 'HIGH', reason)
    return ok


def docs() -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    for d in verify():
        if not d.get('ok'):
            continue
        filename = d.get('filename', '')
        if Path(filename).suffix.lower() not in {'.md', '.txt'}:
            continue
        path = _safe_kb_path(filename)
        if path and path.is_file():
            out.append((filename, d.get('version', ''), path.read_text(encoding='utf-8', errors='replace')))
    return out