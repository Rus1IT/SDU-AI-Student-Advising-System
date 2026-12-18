"""SQLite persistence with parameterized statements only."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import sqlite3

from config import DB_PATH


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _elapsed_seconds(start_iso: str, end_iso: str) -> float:
    delta = (datetime.fromisoformat(end_iso) - datetime.fromisoformat(start_iso)).total_seconds()
    return max(0.0, delta)


def connect() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=30.0)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA busy_timeout = 5000')
    return c


@contextmanager
def _tx():
    with closing(connect()) as c:
        with c:
            yield c


def init_db() -> None:
    with _tx() as c:
        c.execute('PRAGMA journal_mode = WAL')
        c.executescript(
            '''CREATE TABLE IF NOT EXISTS users(
                alias TEXT PRIMARY KEY,
                role TEXT,
                status TEXT,
                owner TEXT,
                approved INTEGER,
                student_id TEXT,
                programme TEXT,
                year INTEGER,
                enrolled_courses TEXT
            );
            CREATE TABLE IF NOT EXISTS consent_log(
                id INTEGER PRIMARY KEY,
                actor TEXT,
                telegram_hash TEXT,
                consented_at TEXT
            );
            CREATE TABLE IF NOT EXISTS query_log(
                id INTEGER PRIMARY KEY,
                actor TEXT,
                query_text TEXT,
                pii_flag INTEGER,
                outcome TEXT,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS referrals(
                ticket_id TEXT PRIMARY KEY,
                actor TEXT,
                reason TEXT,
                created_at TEXT,
                advisor_user_id TEXT,
                acknowledged_at TEXT,
                latency_seconds REAL
            );
            CREATE TABLE IF NOT EXISTS access_audit_log(
                id INTEGER PRIMARY KEY,
                actor TEXT,
                action TEXT,
                target TEXT,
                outcome TEXT,
                severity TEXT,
                details TEXT,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS maintenance_events(
                id INTEGER PRIMARY KEY,
                paused_at TEXT,
                resumed_at TEXT,
                actor TEXT,
                reason TEXT,
                duration_seconds REAL
            );
            CREATE TABLE IF NOT EXISTS feedback(
                id INTEGER PRIMARY KEY,
                actor TEXT,
                kind TEXT,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS settings(
                key TEXT PRIMARY KEY,
                value TEXT
            );
            CREATE TABLE IF NOT EXISTS advisor_sessions(
                ticket_id TEXT PRIMARY KEY,
                student_chat_id INTEGER,
                student_alias TEXT,
                lang TEXT,
                status TEXT,
                root_group_message_id INTEGER,
                created_at TEXT,
                updated_at TEXT,
                first_response_at TEXT,
                closed_at TEXT,
                message_count INTEGER DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_advisor_sessions_student
                ON advisor_sessions(student_chat_id);
            CREATE TABLE IF NOT EXISTS advisor_bridge_messages(
                group_message_id INTEGER PRIMARY KEY,
                ticket_id TEXT,
                student_chat_id INTEGER,
                direction TEXT,
                created_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_advisor_bridge_ticket
                ON advisor_bridge_messages(ticket_id);'''
        )
        rows = [
            ('student_a', 'student', 'active', 'Advising lead', 1, 'student_a', 'BSc Information Systems', 2, 'INF 414, CS 201'),
            ('student_b', 'student', 'active', 'Advising lead', 1, 'student_b', 'BSc Computer Science', 3, 'CS 301, MAT 210'),
            ('advisor_1', 'advisor', 'active', 'Advising lead', 1, 'advisor_1', 'N/A', 0, ''),
            ('admin_1', 'admin', 'active', 'IT lead', 1, 'admin_1', 'N/A', 0, ''),
            ('leaver_1', 'student', 'revoked', 'Unassigned', 0, 'leaver_1', 'N/A', 0, ''),
        ]
        c.executemany('INSERT OR IGNORE INTO users VALUES (?,?,?,?,?,?,?,?,?)', rows)


def user(alias: str):
    with _tx() as c:
        return c.execute('SELECT * FROM users WHERE alias=?', (alias,)).fetchone()


def audit(actor: str, action: str, target: str, outcome: str, severity: str = 'INFO', details: str = '') -> None:
    with _tx() as c:
        c.execute(
            'INSERT INTO access_audit_log(actor,action,target,outcome,severity,details,created_at) VALUES(?,?,?,?,?,?,?)',
            (actor, action, target, outcome, severity, details, now()),
        )


def consent(actor: str, telegram_id: int | str) -> None:
    tg_hash = hashlib.sha256(str(telegram_id).encode()).hexdigest()
    with _tx() as c:
        c.execute(
            'INSERT INTO consent_log(actor,telegram_hash,consented_at) VALUES(?,?,?)',
            (actor, tg_hash, now()),
        )


def log_query(actor: str, text: str, pii: bool | int, outcome: str) -> None:
    with _tx() as c:
        c.execute(
            'INSERT INTO query_log(actor,query_text,pii_flag,outcome,created_at) VALUES(?,?,?,?,?)',
            (actor, text, int(bool(pii)), outcome, now()),
        )


def referral(actor: str, reason: str) -> str:
    with closing(connect()) as c:
        c.execute('BEGIN IMMEDIATE')
        try:
            row = c.execute(
                "SELECT MAX(CAST(SUBSTR(ticket_id, 5) AS INTEGER)) FROM referrals WHERE ticket_id LIKE 'REF-%'"
            ).fetchone()
            next_num = (row[0] or 0) + 1
            tid = f'REF-{next_num:04d}'
            c.execute(
                'INSERT INTO referrals(ticket_id,actor,reason,created_at) VALUES(?,?,?,?)',
                (tid, actor, reason, now()),
            )
            c.commit()
            return tid
        except Exception:
            c.rollback()
            raise


def _alias(chat_id: int | str) -> str:
    digest = hashlib.sha256(str(chat_id).encode()).hexdigest()[:8]
    return 'STU-' + str(int(digest, 16) % 10000).zfill(4)


def active_advisor_session(student_chat_id: int):
    with _tx() as c:
        return c.execute(
            "SELECT * FROM advisor_sessions "
            "WHERE student_chat_id=? AND status IN ('AWAITING_MESSAGE','OPEN','IN_PROGRESS') "
            "ORDER BY created_at DESC LIMIT 1",
            (student_chat_id,),
        ).fetchone()


def create_advisor_session(ticket_id: str, student_chat_id: int, lang: str):
    alias = _alias(student_chat_id)
    ts = now()
    with _tx() as c:
        c.execute(
            'INSERT OR REPLACE INTO advisor_sessions('
            'ticket_id,student_chat_id,student_alias,lang,status,created_at,updated_at,message_count'
            ') VALUES(?,?,?,?,?,?,?,0)',
            (ticket_id, student_chat_id, alias, lang, 'AWAITING_MESSAGE', ts, ts),
        )
        c.execute(
            'INSERT INTO access_audit_log(actor,action,target,outcome,severity,details,created_at) VALUES(?,?,?,?,?,?,?)',
            (alias, 'ADVISOR_CHAT_STARTED', ticket_id, 'ALLOWED', 'INFO', 'privacy-safe advisor session', ts),
        )
        return c.execute('SELECT * FROM advisor_sessions WHERE ticket_id=?', (ticket_id,)).fetchone()


def bridge_message(group_message_id: int, ticket_id: str, student_chat_id: int, direction: str) -> None:
    with _tx() as c:
        c.execute(
            'INSERT OR REPLACE INTO advisor_bridge_messages('
            'group_message_id,ticket_id,student_chat_id,direction,created_at'
            ') VALUES(?,?,?,?,?)',
            (group_message_id, ticket_id, student_chat_id, direction, now()),
        )


def bridge_lookup(group_message_id: int):
    with _tx() as c:
        return c.execute(
            'SELECT b.ticket_id,b.student_chat_id,s.lang,s.status,s.student_alias,s.root_group_message_id '
            'FROM advisor_bridge_messages b '
            'JOIN advisor_sessions s ON s.ticket_id=b.ticket_id '
            'WHERE b.group_message_id=?',
            (group_message_id,),
        ).fetchone()


def open_advisor_session(ticket_id: str, root_message_id: int) -> None:
    with _tx() as c:
        c.execute(
            "UPDATE advisor_sessions "
            "SET status='OPEN',root_group_message_id=?,updated_at=?,message_count=message_count+1 "
            "WHERE ticket_id=?",
            (root_message_id, now(), ticket_id),
        )


def advisor_followup(ticket_id: str) -> None:
    with _tx() as c:
        c.execute(
            'UPDATE advisor_sessions SET updated_at=?,message_count=message_count+1 WHERE ticket_id=?',
            (now(), ticket_id),
        )


def advisor_reply(ticket_id: str, advisor: str = 'advisor_group') -> None:
    ts = now()
    with _tx() as c:
        c.execute(
            "UPDATE advisor_sessions "
            "SET status='IN_PROGRESS',updated_at=?,first_response_at=COALESCE(first_response_at,?),message_count=message_count+1 "
            "WHERE ticket_id=?",
            (ts, ts, ticket_id),
        )
        ref = c.execute(
            'SELECT created_at,acknowledged_at FROM referrals WHERE ticket_id=?',
            (ticket_id,),
        ).fetchone()
        if ref and ref['acknowledged_at'] is None:
            latency = _elapsed_seconds(ref['created_at'], ts)
            c.execute(
                'UPDATE referrals SET advisor_user_id=?,acknowledged_at=?,latency_seconds=? WHERE ticket_id=?',
                (advisor, ts, latency, ticket_id),
            )
        c.execute(
            'INSERT INTO access_audit_log(actor,action,target,outcome,severity,details,created_at) VALUES(?,?,?,?,?,?,?)',
            (advisor, 'ADVISOR_REPLY_DELIVERED', ticket_id, 'ALLOWED', 'INFO', 'privacy-safe advisor reply', ts),
        )


def close_advisor_session(ticket_id: str, actor: str = 'student') -> None:
    ts = now()
    with _tx() as c:
        c.execute(
            "UPDATE advisor_sessions SET status='CLOSED',closed_at=?,updated_at=? WHERE ticket_id=?",
            (ts, ts, ticket_id),
        )
        c.execute(
            'INSERT INTO access_audit_log(actor,action,target,outcome,severity,details,created_at) VALUES(?,?,?,?,?,?,?)',
            (actor, 'ADVISOR_TICKET_CLOSED', ticket_id, 'ALLOWED', 'INFO', 'advisor session closed', ts),
        )


def acknowledge(ticket: str, advisor: str) -> bool:
    ts = now()
    with _tx() as c:
        r = c.execute('SELECT created_at FROM referrals WHERE ticket_id=?', (ticket,)).fetchone()
        if not r:
            return False
        latency = _elapsed_seconds(r['created_at'], ts)
        c.execute(
            'UPDATE referrals SET advisor_user_id=?,acknowledged_at=?,latency_seconds=? WHERE ticket_id=?',
            (advisor, ts, latency, ticket),
        )
        c.execute(
            "UPDATE advisor_sessions "
            "SET first_response_at=COALESCE(first_response_at,?), "
            "status=CASE WHEN status IN ('AWAITING_MESSAGE','OPEN') THEN 'IN_PROGRESS' ELSE status END, "
            "updated_at=? "
            "WHERE ticket_id=?",
            (ts, ts, ticket),
        )
        c.execute(
            'INSERT INTO access_audit_log(actor,action,target,outcome,severity,details,created_at) VALUES(?,?,?,?,?,?,?)',
            (advisor, 'REFERRAL_ACKNOWLEDGED', ticket, 'ALLOWED', 'INFO', 'advisor claimed handoff', ts),
        )
        return True


def setting(k: str, default: str = '0') -> str:
    with _tx() as c:
        r = c.execute('SELECT value FROM settings WHERE key=?', (k,)).fetchone()
        return r[0] if r else default


def set_setting(k: str, v) -> None:
    with _tx() as c:
        c.execute(
            'INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
            (k, str(v)),
        )


def add_feedback(actor: str, kind: str) -> None:
    with _tx() as c:
        c.execute(
            'INSERT INTO feedback(actor,kind,created_at) VALUES(?,?,?)',
            (actor, kind, now()),
        )


def dashboard_state() -> dict[str, object]:
    with _tx() as c:
        answers = c.execute("SELECT COUNT(*) FROM query_log WHERE outcome='ANSWERED'").fetchone()[0]
        pii = c.execute('SELECT COUNT(*) FROM query_log WHERE pii_flag=1').fetchone()[0]
        denied = c.execute("SELECT COUNT(*) FROM access_audit_log WHERE outcome='DENIED'").fetchone()[0]
        active = c.execute("SELECT COUNT(*) FROM users WHERE status='active'").fetchone()[0]
        approved = c.execute(
            "SELECT COUNT(*) FROM users WHERE status='active' AND approved=1 AND TRIM(COALESCE(owner, '')) <> ''"
        ).fetchone()[0]

        raw_refs = [dict(r) for r in c.execute('SELECT * FROM referrals ORDER BY created_at DESC LIMIT 20').fetchall()]
        ref_by_id = {r['ticket_id']: r for r in raw_refs}
        sessions = [
            dict(r)
            for r in c.execute(
                'SELECT ticket_id,student_alias,lang,status,created_at,updated_at,first_response_at,message_count '
                'FROM advisor_sessions ORDER BY updated_at DESC LIMIT 20'
            ).fetchall()
        ]
        session_ids = {s['ticket_id'] for s in sessions}

        merged_refs = [r for r in raw_refs if r['ticket_id'] not in session_ids]
        for s in sessions:
            base = ref_by_id.get(s['ticket_id'])
            reason = base['reason'] if base and base.get('reason') else 'Human Advising'
            merged_refs.append({
                'ticket_id': s['ticket_id'],
                'actor': s['student_alias'],
                'reason': f"{reason} · {s['status']}",
                'status': s['status'],
                'created_at': s['created_at'],
                'acknowledged_at': s['first_response_at'] or (base['acknowledged_at'] if base else None),
                'message_count': s['message_count'],
            })
        merged_refs.sort(key=lambda x: x.get('created_at') or '', reverse=True)
        merged_refs = merged_refs[:15]

        feed = [
            dict(r)
            for r in c.execute(
                'SELECT action,target,outcome,severity,details,created_at '
                'FROM access_audit_log ORDER BY id DESC LIMIT 20'
            ).fetchall()
        ]
        pii_rows = c.execute(
            'SELECT created_at FROM query_log WHERE pii_flag=1 ORDER BY id DESC LIMIT 5'
        ).fetchall()
        for pr in pii_rows:
            feed.append({
                'action': 'PRIVACY_GUARD',
                'target': 'message',
                'outcome': 'REDACTED',
                'severity': 'MEDIUM',
                'details': 'sensitive data masked (CTL-02)',
                'created_at': pr['created_at'] or '',
            })

    feed.sort(key=lambda x: x.get('created_at') or '', reverse=True)
    return {
        'answers': answers,
        'pii': pii,
        'denied': denied,
        'approved_pct': round(100 * approved / active) if active else 100,
        'referrals': merged_refs,
        'feed': feed[:20],
    }


def maintenance(on: bool, actor: str, reason: str = '') -> None:
    ts = now()
    with _tx() as c:
        if on:
            c.execute(
                'INSERT INTO maintenance_events(paused_at,actor,reason) VALUES(?,?,?)',
                (ts, actor, reason),
            )
            c.execute(
                'INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                ('maintenance', '1'),
            )
            c.execute(
                'INSERT INTO access_audit_log(actor,action,target,outcome,severity,details,created_at) VALUES(?,?,?,?,?,?,?)',
                (actor, 'MAINTENANCE_ON', 'bot', 'ALLOWED', 'HIGH', reason or 'human fallback activated', ts),
            )
        else:
            r = c.execute(
                'SELECT id,paused_at FROM maintenance_events WHERE resumed_at IS NULL ORDER BY id DESC LIMIT 1'
            ).fetchone()
            c.execute(
                'INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                ('maintenance', '0'),
            )
            if r:
                duration = _elapsed_seconds(r['paused_at'], ts)
                c.execute(
                    'UPDATE maintenance_events SET resumed_at=?,duration_seconds=? WHERE id=?',
                    (ts, duration, r['id']),
                )
            c.execute(
                'INSERT INTO access_audit_log(actor,action,target,outcome,severity,details,created_at) VALUES(?,?,?,?,?,?,?)',
                (actor, 'MAINTENANCE_OFF', 'bot', 'ALLOWED', 'INFO', reason or 'ai advising restored', ts),
            )