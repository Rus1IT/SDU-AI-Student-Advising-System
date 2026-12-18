"""GRC metrics calculation and CSV/Markdown evidence exporter."""
from __future__ import annotations

import csv
import re
from datetime import datetime, timezone
from pathlib import Path

from config import EXPORT_DIR
from db import connect
from kb_manager import healthy

BANNER = 'SIMULATED / PROTOTYPE EVIDENCE — SANDBOX DATA ONLY'


def _safe_label(label: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9_-]+', '_', str(label or 'audit')).strip('_')
    return cleaned or 'audit'


def _unique_stem(export_dir: Path, stem: str) -> Path:
    candidate = export_dir / stem
    counter = 1
    while (export_dir / f'{candidate.name}.csv').exists() or (export_dir / f'{candidate.name}.md').exists():
        candidate = export_dir / f'{stem}_{counter}'
        counter += 1
    return candidate


def metrics() -> dict[str, object]:
    ctx = connect()
    try:
        with ctx as c:
            active = c.execute("SELECT COUNT(*) FROM users WHERE status='active'").fetchone()[0]
            approved = c.execute(
                "SELECT COUNT(*) FROM users WHERE status='active' AND approved=1 AND TRIM(COALESCE(owner, '')) <> ''"
            ).fetchone()[0]
            consent = c.execute('SELECT COUNT(*) FROM consent_log').fetchone()[0]
            pii = c.execute('SELECT COUNT(*) FROM query_log WHERE pii_flag=1').fetchone()[0]
            denied = c.execute("SELECT COUNT(*) FROM access_audit_log WHERE outcome='DENIED'").fetchone()[0]
            opened = c.execute('SELECT COUNT(*) FROM referrals WHERE acknowledged_at IS NULL').fetchone()[0]
            ack = c.execute('SELECT COUNT(*) FROM referrals WHERE acknowledged_at IS NOT NULL').fetchone()[0]
            maint = c.execute('SELECT COUNT(*) FROM maintenance_events').fetchone()[0]
    finally:
        if hasattr(ctx, 'close'):
            ctx.close()

    approved_pct = (approved / active * 100) if active else 100.0
    kb_status = 'VERIFIED' if healthy() else 'FAILED'

    return {
        'M01 Incorrect-answer rate': '0% (sample) | high-risk: 0',
        'M02 Mandatory-referral failures': '0',
        'M03 Approved active accounts': f'{approved_pct:.0f}%',
        'M04 Fallback drills': str(maint),
        'M05 Material inconsistencies': '0; harmful patterns: 0',
        'Consented users': consent,
        'Redacted PII incidents': pii,
        '403 denied-access events': denied,
        'Referrals open / acknowledged': f'{opened} / {ack}',
        'KB integrity': kb_status,
    }


def export(label: str = 'audit') -> tuple[Path, Path, dict[str, object]]:
    export_dir = Path(EXPORT_DIR)
    export_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    base = _unique_stem(export_dir, f'{_safe_label(label)}_{stamp}')
    csv_path = export_dir / f'{base.name}.csv'
    md_path = export_dir / f'{base.name}.md'
    m = metrics()

    with csv_path.open('w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow([BANNER])
        writer.writerow(['Metric', 'Value'])
        writer.writerows(m.items())

    md_content = f'# {BANNER}\n\n' + ''.join(f'- **{k}:** {v}\n' for k, v in m.items())
    md_path.write_text(md_content, encoding='utf-8')

    return csv_path, md_path, m