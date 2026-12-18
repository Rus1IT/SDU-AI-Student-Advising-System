"""Local-only executive GRC dashboard. Contains no secrets or user PII."""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import threading

from aiohttp import web

import config
from audit_export import export
from db import acknowledge, audit, dashboard_state, maintenance, set_setting, setting
from kb_manager import verify
from llm_service import rag_status

PAGE = '''<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>SDU Governance Console</title>
<style>
body{margin:0;background:#f4f7fb;color:#13233b;font:15px Inter,system-ui,sans-serif}
header{background:#0F294A;color:#fff;padding:24px 6%;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
h1{margin:0;font-size:22px}
h2{margin:0 0 10px;font-size:18px}
.pill{display:inline-block;padding:6px 10px;border-radius:20px;background:#d7f5e8;color:#075b39;font-weight:700;font-size:12px;margin:3px}
.pilot{background:#ffe9a9;color:#604800}
.alert{background:#ffd6dc;color:#8a1222}
.wrap{max-width:1200px;margin:24px auto;padding:0 20px}
.metrics,.grid{display:grid;gap:16px}
.metrics{grid-template-columns:repeat(4,1fr);margin-top:16px}
.grid{grid-template-columns:1fr 1fr;margin-top:18px}
.card{background:#fff;border-radius:14px;padding:18px;box-shadow:0 2px 10px #0f294a14}
.metric{font-size:26px;font-weight:800;color:#0F294A;margin:6px 0}
.controls button,button{border:0;border-radius:8px;padding:10px 13px;font-weight:700;cursor:pointer;background:#0F294A;color:#fff;margin:4px}
.warn{background:#b97000}
.danger{background:#af2638}
.ok{background:#0b6e4f}
ul{margin:0;padding:0}
li{list-style:none;border-bottom:1px solid #edf1f5;padding:10px 0}
li:last-child{border-bottom:0}
.muted{color:#64748b;font-size:12px}
@media(max-width:860px){.metrics,.grid{grid-template-columns:1fr}}
</style>
</head>
<body>
<header>
  <div>
    <h1>SDU University — AI Student Advising Governance Console</h1>
    <span class="pill pilot">LIMITED PILOT • SANDBOX DATA</span>
  </div>
  <div id="status"></div>
</header>
<main class="wrap">
  <section class="controls card">
    <button id="btnMaint" class="danger" onclick="post('/api/control/maintenance')">🚨 Activate Human Fallback</button>
    <button id="btnTamper" class="warn" onclick="post('/api/control/tamper')">⚠️ Simulate KB Hash Mismatch</button>
    <button onclick="location='/api/export/csv'">📥 Download Board Evidence Pack (CSV)</button>
  </section>
  <section class="metrics">
    <div class="card"><b>M01 Accuracy &amp; Scope</b><div class="metric" id="answers">—</div><span class="muted" id="kbMeta">Verified answers • Target ≤5%, 0 high-risk</span></div>
    <div class="card"><b>M02 Human Authority</b><div class="metric" id="refs">—</div><span class="muted">Captured referrals / acknowledged</span></div>
    <div class="card"><b>M03 Access Governance</b><div class="metric" id="access">—</div><span class="muted">Approved accounts / 403 blocks</span></div>
    <div class="card"><b>M04 Operational Resilience</b><div class="metric" id="resilience">—</div><span class="muted">≤1h fallback / 8h RTO / 4h RPO</span></div>
  </section>
  <section class="grid">
    <div class="card"><h2>Live Advisor Referral Queue</h2><ul id="queue"></ul></div>
    <div class="card"><h2>Governance &amp; Security Feed</h2><ul id="feed"></ul></div>
  </section>
</main>
<script>
const statusEl = document.getElementById('status');
const answersEl = document.getElementById('answers');
const kbMetaEl = document.getElementById('kbMeta');
const refsEl = document.getElementById('refs');
const accessEl = document.getElementById('access');
const resilienceEl = document.getElementById('resilience');
const queueEl = document.getElementById('queue');
const feedEl = document.getElementById('feed');
const btnMaint = document.getElementById('btnMaint');
const btnTamper = document.getElementById('btnTamper');

let inFlight = false;

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, x => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[x]));
}

async function post(url) {
  try {
    const res = await fetch(url, { method: 'POST' });
    if (res.ok) await load();
  } catch (err) {
    console.warn('Control request failed:', err);
  }
}

queueEl.addEventListener('click', (ev) => {
  const btn = ev.target.closest('button[data-claim]');
  if (!btn) return;
  post('/api/claim/' + encodeURIComponent(btn.dataset.claim));
});

async function load() {
  if (inFlight) return;
  inFlight = true;
  try {
    const res = await fetch('/api/state', { cache: 'no-store' });
    if (!res.ok) return;
    const d = await res.json();
    const engineLabel = d.last_engine || d.provider;
    const kbTampered = d.kb === 'TAMPERED';

    statusEl.innerHTML =
      `<span class="pill">Engine: ${esc(engineLabel)}</span>` +
      `<span class="pill ${kbTampered ? 'alert' : ''}">KB: ${esc(d.kb)} (${esc(d.indexed_documents)} docs)</span>` +
      `<span class="pill ${d.maintenance ? 'pilot' : ''}">${d.maintenance ? 'HUMAN FALLBACK' : 'PILOT ACTIVE'}</span>`;

    btnMaint.textContent = d.maintenance ? '✅ Restore AI Advising' : '🚨 Activate Human Fallback';
    btnMaint.className = d.maintenance ? 'ok' : 'danger';
    btnTamper.textContent = d.tamper ? '✅ Clear KB Tamper Simulation' : '⚠️ Simulate KB Hash Mismatch';
    btnTamper.className = d.tamper ? 'ok' : 'warn';

    const referrals = Array.isArray(d.referrals) ? d.referrals : [];
    const feed = Array.isArray(d.feed) ? d.feed : [];
    const ackCount = referrals.filter(r => Boolean(r.acknowledged_at)).length;

    answersEl.textContent = d.answers ?? 0;
    kbMetaEl.textContent = `${d.indexed_documents ?? 0} docs • ${d.indexed_chunks ?? 0} chunks • Target ≤5%, 0 high-risk`;
    refsEl.textContent = `${referrals.length} / ${ackCount}`;
    accessEl.textContent = `${d.approved_pct ?? 100}% / ${d.denied ?? 0}`;
    resilienceEl.textContent = d.maintenance ? 'Fallback ON' : 'Ready';

    queueEl.innerHTML = referrals.map(r => {
      const statusText = r.status ? esc(r.status) : (r.acknowledged_at ? 'Acknowledged' : 'Pending');
      const claimBtn = r.acknowledged_at
        ? ''
        : ` <button data-claim="${esc(r.ticket_id)}">✅ Claim Handoff</button>`;
      return `<li><b>${esc(r.ticket_id)}</b> · ${esc(r.reason)}<br>` +
        `<span class="muted">${esc(r.actor)} · ${statusText}</span>${claimBtn}</li>`;
    }).join('') || '<li class="muted">No active referrals</li>';

    feedEl.innerHTML = feed.map(e =>
      `<li><b>${esc(e.action)}</b> · ${esc(e.outcome)}<br>` +
      `<span class="muted">${esc(e.details)}</span></li>`
    ).join('') || '<li class="muted">Awaiting activity</li>';
  } catch (err) {
    console.warn('Dashboard refresh failed:', err);
  } finally {
    inFlight = false;
  }
}

load();
setInterval(load, 2000);
</script>
</body>
</html>'''


def _kb_integrity_status() -> tuple[str, bool]:
    tampered = setting('tamper') == '1'
    files = verify()
    ok = (not tampered) and bool(files) and all(x.get('ok') for x in files)
    return ('VERIFIED' if ok else 'TAMPERED'), tampered


async def index(request: web.Request) -> web.Response:
    return web.Response(text=PAGE, content_type='text/html')


async def health(request: web.Request) -> web.Response:
    rag, (integrity, tampered) = await asyncio.gather(
        asyncio.to_thread(rag_status),
        asyncio.to_thread(_kb_integrity_status),
    )
    maint = await asyncio.to_thread(lambda: setting('maintenance') == '1')
    return web.json_response({
        'status': 'running',
        'maintenance_mode': maint,
        'tamper_simulation': tampered,
        'kb_integrity_status': integrity,
        'llm_provider': config.LLM_PROVIDER,
        'last_engine': rag['engine'],
        'indexed_documents': rag['documents'],
        'indexed_chunks': rag['chunks'],
    })


async def state(request: web.Request) -> web.Response:
    rag, (integrity, tampered), data = await asyncio.gather(
        asyncio.to_thread(rag_status),
        asyncio.to_thread(_kb_integrity_status),
        asyncio.to_thread(dashboard_state),
    )
    maint = await asyncio.to_thread(lambda: setting('maintenance') == '1')
    data.update({
        'provider': config.LLM_PROVIDER.title(),
        'kb': integrity,
        'tamper': tampered,
        'maintenance': maint,
        **rag,
        'kb_integrity_status': integrity,
        'maintenance_mode': maint,
        'last_engine': rag['engine'],
        'indexed_documents': rag['documents'],
        'indexed_chunks': rag['chunks'],
    })
    return web.json_response(data)


async def toggle_maintenance(request: web.Request) -> web.Response:
    def _toggle() -> bool:
        on = setting('maintenance') != '1'
        maintenance(on, 'dashboard_admin', 'dashboard kill-switch')
        return on

    on = await asyncio.to_thread(_toggle)
    return web.json_response({'ok': True, 'maintenance': on})


async def toggle_tamper(request: web.Request) -> web.Response:
    def _toggle() -> bool:
        on = setting('tamper') != '1'
        set_setting('tamper', '1' if on else '0')
        audit(
            'dashboard_admin',
            'KB_TAMPER_SIM',
            'knowledge_base',
            'ALLOWED',
            'HIGH' if on else 'INFO',
            'dashboard tamper simulation ' + ('enabled' if on else 'cleared'),
        )
        return on

    on = await asyncio.to_thread(_toggle)
    return web.json_response({'ok': True, 'tamper': on})


async def claim(request: web.Request) -> web.Response:
    ticket = request.match_info.get('ticket', '').strip()
    if not ticket:
        return web.json_response({'ok': False, 'error': 'missing ticket'}, status=400)
    await asyncio.to_thread(acknowledge, ticket, 'dashboard_advisor')
    return web.json_response({'ok': True, 'ticket_id': ticket})


async def csv_export(request: web.Request) -> web.FileResponse:
    csv_path, _, _ = await asyncio.to_thread(export, 'board_evidence')
    return web.FileResponse(
        csv_path,
        headers={'Content-Disposition': f'attachment; filename="{csv_path.name}"'},
    )


def start_dashboard(port: int) -> bool:
    host = os.getenv('DASHBOARD_HOST', '127.0.0.1').strip() or '127.0.0.1'
    app = web.Application()
    app.add_routes([
        web.get('/', index),
        web.get('/health', health),
        web.get('/api/state', state),
        web.post('/api/control/maintenance', toggle_maintenance),
        web.post('/api/control/tamper', toggle_tamper),
        web.post('/api/claim/{ticket}', claim),
        web.get('/api/export/csv', csv_export),
    ])

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        probe.bind((host, port))
    except OSError:
        logging.error('Dashboard could not bind %s:%s; stop the existing process or choose a free PORT.', host, port)
        return False
    finally:
        probe.close()

    def run() -> None:
        try:
            web.run_app(app, host=host, port=port, print=None, handle_signals=False)
        except Exception as exc:
            logging.error('Dashboard failed on %s:%s (%s).', host, port, type(exc).__name__)

    threading.Thread(target=run, daemon=True, name='grc-dashboard').start()
    logging.info('Executive GRC dashboard listening on http://%s:%s', host, port)
    return True