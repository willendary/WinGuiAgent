# -*- coding: utf-8 -*-
"""XSS-safe Interactive Live Monitor (SoM, Remote Click, Perf KPIs, Multi-Session, Baseline Approve) & Replay HTML."""
from __future__ import annotations

import html
import json
import pathlib
from typing import Any

LIVE_HTML = """<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>WinGuiAgent — Monitor Visual Ao Vivo</title>
<style>
  :root {
    color-scheme: dark;
    --bg: #0b1120; --panel: #111827; --card: #1e293b; --border: #334155;
    --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8;
    --ok: #22c55e; --warn: #f59e0b; --err: #ef4444;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, Segoe UI, sans-serif; background: var(--bg); color: var(--text); display: flex; flex-direction: column; height: 100vh; }
  header { display: flex; align-items: center; gap: 7px; padding: 7px 12px; background: var(--panel); border-bottom: 1px solid var(--border); font-size: 12px; flex-wrap: wrap; }
  .badge { padding: 2px 9px; border-radius: 999px; font-weight: 700; font-size: 11px; letter-spacing: .3px; }
  .b-ok { background: #14532d; color: #86efac; }
  .b-wait { background: #451a03; color: #fcd34d; }
  .b-err { background: #7f1d1d; color: #fca5a5; }
  .b-off { background: #334155; color: #cbd5e1; }
  .pill { font-family: ui-monospace, Consolas, monospace; font-size: 11px; color: var(--accent); background: #0f172a; padding: 2px 7px; border-radius: 5px; border: 1px solid var(--border); }
  .spacer { flex: 1; }
  select, input[type=text] { background: #0f172a; color: var(--text); border: 1px solid #475569; border-radius: 6px; padding: 3px 7px; font-size: 11px; }
  button { background: #1e293b; color: var(--text); border: 1px solid #475569; border-radius: 6px; padding: 4px 9px; font-size: 11px; cursor: pointer; }
  button:hover { background: #334155; }
  button.active { background: #0284c7; border-color: #38bdf8; color: #fff; }
  button.warn { background: #92400e; border-color: #f59e0b; color: #fef3c7; }
  main { flex: 1; display: grid; grid-template-columns: 1fr 310px; min-height: 0; }
  body.compact main { grid-template-columns: 1fr; }
  body.compact aside { display: none; }
  body.compact header { padding: 4px 8px; gap: 5px; }
  @media (max-width: 780px) { main { grid-template-columns: 1fr; grid-template-rows: 1fr 190px; } }
  .stage { display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 8px; overflow: hidden; background: #020617; position: relative; gap: 6px; outline: none; }
  .stage.remote-on img { border-color: var(--warn); box-shadow: 0 0 0 2px rgba(245, 158, 11, 0.35); }
  .stage img { max-width: 100%; max-height: calc(100% - 34px); object-fit: contain; border-radius: 6px; border: 1px solid var(--border); background: #0f172a; cursor: crosshair; }
  .remote-bar { display: none; gap: 6px; align-items: center; width: 100%; max-width: 680px; }
  .remote-bar.show { display: flex; }
  .remote-bar input { flex: 1; }
  aside { border-left: 1px solid var(--border); background: var(--panel); display: flex; flex-direction: column; min-height: 0; }
  aside h2 { margin: 0; padding: 8px 10px; font-size: 11px; text-transform: uppercase; color: var(--muted); border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; }
  #log { flex: 1; overflow-y: auto; padding: 6px; font-size: 11px; display: flex; flex-direction: column; gap: 5px; }
  .ev { padding: 6px 8px; border-radius: 6px; background: var(--card); border: 1px solid #1e293b; cursor: pointer; }
  .ev:hover { border-color: var(--accent); }
  .ev.pass { border-left: 3px solid var(--ok); }
  .ev.fail { border-left: 3px solid var(--err); }
  .ev .top { display: flex; justify-content: space-between; color: var(--muted); font-size: 10px; }
  .ev .act { color: var(--accent); font-weight: 700; }
  .ev .msg { margin-top: 3px; word-break: break-word; }
</style>
</head>
<body>
<header>
  <strong>WinGuiAgent</strong>
  <select id="sessSel" title="Sessao ativa"><option value="default">default</option></select>
  <span id="badge" class="badge b-wait">CONECTANDO</span>
  <span id="virtualPill" class="pill" title="Modo de execucao e isolamento">VIRTUAL: -</span>
  <span id="perfPill" class="pill" title="RAM / GDI / USER handles">RAM: -</span>
  <span id="coords" class="pill">x: -, y: -</span>
  <span class="spacer"></span>
  <button id="btnRemote" title="Permite clicar direto na tela ao vivo (inclusive em Desktop Isolado ou Sandbox)">Controle Remoto</button>
  <button id="btnSom">Caixas SoM</button>
  <button id="btnStream" class="active" title="Alterna entre MJPEG continuo (baixa latencia) e polling de snapshots">Stream MJPEG</button>
  <button id="btnCompact" title="Alterna layout compacto estilo Picture-in-Picture">PiP</button>
  <button id="btnLive" class="active">Ao Vivo</button>
  <button id="btnPause">Pausar</button>
</header>
<main>
  <div id="stage" class="stage" tabindex="0">
    <img id="screen" alt="Tela do aplicativo em teste" src="/live.jpg?max_w=1080&som=0&session=default" />
    <div id="remoteBar" class="remote-bar">
      <input id="remoteText" type="text" placeholder="Digite direto na tela acima ou envie texto em lote aqui" />
      <label style="font-size:11px;display:flex;align-items:center;gap:3px;color:var(--muted);white-space:nowrap" title="Envia com secret=true (mascarado nos logs/replay)"><input id="chkSecret" type="checkbox" /> Senha</label>
      <button id="btnSendText">Enviar</button>
      <button id="btnSendBack" title="Backspace">⌫</button>
      <button id="btnSendTab">TAB</button>
      <button id="btnSendEnter">ENTER</button>
      <button id="btnSendEsc">ESC</button>
      <button id="btnApproveBase" title="Salvar captura atual como baseline">Aprovar Baseline</button>
    </div>
  </div>
  <aside>
    <h2><span>Eventos (<span id="evCount">0</span>)</span><span id="assertSummary"></span></h2>
    <div id="log"></div>
  </aside>
</main>
<script>
const urlParams = new URLSearchParams(window.location.search);
let paused = false;
let liveMode = true;
let streamMode = urlParams.get('stream') !== '0';
let showSom = urlParams.get('som') === '1';
let remoteControl = urlParams.get('remote') === '1';
let compactMode = urlParams.get('compact') === '1';
let streamFps = Math.max(1, Math.min(12, Number(urlParams.get('fps') || '4') || 4));
let currentSession = urlParams.get('session') || 'default';

const stage = document.getElementById('stage');
const img = document.getElementById('screen');
const chkSecret = document.getElementById('chkSecret');
let activeTargetHwnd = null;
let inputChain = Promise.resolve();
function enqueueRemote(path, body) {
  inputChain = inputChain.then(async () => {
    const payload = { ...body };
    if ((path === '/type' || path === '/key') && activeTargetHwnd && !payload.child_hwnd) {
      payload.child_hwnd = activeTargetHwnd;
    }
    const res = await postApi(path, payload);
    if (path === '/click' && res && res.detail && res.detail.target_hwnd) {
      activeTargetHwnd = res.detail.target_hwnd;
    }
    if (!streamMode) refreshFrame();
  }).catch(() => {});
  return inputChain;
}
const badge = document.getElementById('badge');
const virtualPill = document.getElementById('virtualPill');
const perfPill = document.getElementById('perfPill');
const coords = document.getElementById('coords');
const logEl = document.getElementById('log');
const evCount = document.getElementById('evCount');
const assertSummary = document.getElementById('assertSummary');
const sessSel = document.getElementById('sessSel');
const btnSom = document.getElementById('btnSom');
const btnStream = document.getElementById('btnStream');
const btnCompact = document.getElementById('btnCompact');
const btnLive = document.getElementById('btnLive');
const btnPause = document.getElementById('btnPause');
const btnRemote = document.getElementById('btnRemote');
const remoteBar = document.getElementById('remoteBar');
const remoteText = document.getElementById('remoteText');

if (compactMode) document.body.classList.add('compact');
btnCompact.classList.toggle('active', compactMode);
btnStream.classList.toggle('active', streamMode);
btnSom.classList.toggle('active', showSom);
btnRemote.classList.toggle('warn', remoteControl);
remoteBar.classList.toggle('show', remoteControl);

function updateStreamSrc() {
  if (!liveMode || paused) return;
  if (streamMode) {
    img.src = withTokenQs(`/stream.mjpeg?max_w=1080&fps=${streamFps}&som=${showSom ? 1 : 0}&session=${encodeURIComponent(currentSession)}&t=${Date.now()}`);
  } else {
    refreshFrame();
  }
}

sessSel.onchange = () => {
  currentSession = sessSel.value || 'default';
  liveMode = true;
  btnLive.classList.add('active');
  updateStreamSrc();
  refreshEvents();
};
btnSom.onclick = () => { showSom = !showSom; btnSom.classList.toggle('active', showSom); updateStreamSrc(); };
btnStream.onclick = () => { streamMode = !streamMode; btnStream.classList.toggle('active', streamMode); updateStreamSrc(); };
btnCompact.onclick = () => { compactMode = !compactMode; document.body.classList.toggle('compact', compactMode); btnCompact.classList.toggle('active', compactMode); };
btnPause.onclick = () => {
  paused = !paused;
  btnPause.textContent = paused ? 'Retomar' : 'Pausar';
  btnPause.classList.toggle('active', paused);
  if (!paused && liveMode) updateStreamSrc();
};
btnLive.onclick = () => { liveMode = true; btnLive.classList.add('active'); updateStreamSrc(); };
btnRemote.onclick = () => {
  remoteControl = !remoteControl;
  btnRemote.classList.toggle('warn', remoteControl);
  remoteBar.classList.toggle('show', remoteControl);
  stage.classList.toggle('remote-on', remoteControl);
  if (remoteControl) stage.focus();
};
chkSecret.onchange = () => { remoteText.type = chkSecret.checked ? 'password' : 'text'; };

const qsToken = urlParams.get('token') || '';
if (qsToken) sessionStorage.setItem('wga_auth_token', qsToken);
let authToken = qsToken || sessionStorage.getItem('wga_auth_token') || '';
function authHeaders(extra = {}) {
  const h = { ...extra };
  if (authToken) h['Authorization'] = 'Bearer ' + authToken;
  return h;
}
function withTokenQs(url) {
  return authToken ? (url + (url.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(authToken)) : url;
}
async function postApi(path, body) {
  const r = await fetch(path, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ session: currentSession, ...body }),
  });
  if (r.status === 401 && !authToken) {
    const t = prompt('Este servidor exige token Bearer (WINGUI_AUTH_TOKEN):');
    if (t) { authToken = t.trim(); sessionStorage.setItem('wga_auth_token', authToken); return postApi(path, body); }
  }
  return r.json();
}

function getImageXY(e) {
  const rect = img.getBoundingClientRect();
  if (!rect.width || !rect.height || !img.naturalWidth) return null;
  const rx = Math.round(((e.clientX - rect.left) / rect.width) * img.naturalWidth);
  const ry = Math.round(((e.clientY - rect.top) / rect.height) * img.naturalHeight);
  return { x: rx, y: ry };
}

img.addEventListener('mousemove', (e) => {
  const p = getImageXY(e);
  if (p) coords.textContent = `x: ${p.x}, y: ${p.y}`;
});

img.addEventListener('click', (e) => {
  if (!remoteControl || !liveMode) return;
  stage.focus();
  const p = getImageXY(e);
  if (!p) return;
  enqueueRemote('/click', { x: p.x, y: p.y, capture: false, wait_after: 0.05, self_heal: false });
});

img.addEventListener('dblclick', (e) => {
  if (!remoteControl || !liveMode) return;
  stage.focus();
  const p = getImageXY(e);
  if (!p) return;
  enqueueRemote('/click', { x: p.x, y: p.y, double: true, capture: false, wait_after: 0.05, self_heal: false });
});

img.addEventListener('contextmenu', (e) => {
  if (!remoteControl || !liveMode) return;
  e.preventDefault();
  stage.focus();
  const p = getImageXY(e);
  if (!p) return;
  enqueueRemote('/click', { x: p.x, y: p.y, right: true, capture: false, wait_after: 0.05, self_heal: false });
});

img.addEventListener('wheel', (e) => {
  if (!remoteControl || !liveMode) return;
  e.preventDefault();
  const p = getImageXY(e);
  const delta = e.deltaY < 0 ? 3 : -3;
  enqueueRemote('/scroll', { delta, ...(p ? { x: p.x, y: p.y } : {}), capture: false, wait_after: 0.05 });
}, { passive: false });

const WEB_KEY_MAP = {
  Backspace: 'BACK', Delete: 'DELETE', Enter: 'ENTER', Tab: 'TAB', Escape: 'ESC',
  ArrowLeft: 'LEFT', ArrowRight: 'RIGHT', ArrowUp: 'UP', ArrowDown: 'DOWN',
  Home: 'HOME', End: 'END', PageUp: 'PGUP', PageDown: 'PGDN', Insert: 'INSERT',
  F1: 'F1', F2: 'F2', F3: 'F3', F4: 'F4', F5: 'F5', F6: 'F6',
  F7: 'F7', F8: 'F8', F9: 'F9', F10: 'F10', F11: 'F11', F12: 'F12',
};

stage.addEventListener('keydown', (e) => {
  if (!remoteControl || !liveMode) return;
  if (document.activeElement === remoteText) return;
  const k = e.key;
  if (k === 'Shift' || k === 'Control' || k === 'Alt' || k === 'Meta') return;
  e.preventDefault();
  if ((e.ctrlKey || e.metaKey) && !e.altKey) {
    const up = WEB_KEY_MAP[k] || (k.length === 1 ? k.toUpperCase() : '');
    if (up) enqueueRemote('/key', { key: (e.shiftKey ? 'CTRL+SHIFT+' : 'CTRL+') + up, use_last_target: true, silent: true, capture: false, wait_after: 0 });
    return;
  }
  if (WEB_KEY_MAP[k]) {
    let chord = WEB_KEY_MAP[k];
    if (e.shiftKey && ['TAB','LEFT','RIGHT','UP','DOWN','HOME','END'].includes(chord)) chord = 'SHIFT+' + chord;
    if (e.altKey) chord = 'ALT+' + chord;
    enqueueRemote('/key', { key: chord, use_last_target: true, silent: true, capture: false, wait_after: 0 });
    return;
  }
  if (k.length === 1 && !e.altKey) {
    enqueueRemote('/type', { text: k, clear: false, mode: 'char', click_first: false, use_last_target: true, secret: true, silent: true, capture: false, wait_after: 0 });
  }
});

document.getElementById('btnSendText').onclick = () => {
  if (!remoteText.value) return;
  const txt = remoteText.value;
  const isSec = !!chkSecret.checked;
  remoteText.value = '';
  enqueueRemote('/type', { text: txt, clear: false, mode: 'char', click_first: false, use_last_target: true, secret: isSec, silent: isSec, capture: false, wait_after: 0.05 });
};
document.getElementById('btnSendBack').onclick = () => enqueueRemote('/key', { key: 'BACK', use_last_target: true, silent: true, capture: false, wait_after: 0.05 });
document.getElementById('btnSendTab').onclick = () => enqueueRemote('/key', { key: 'TAB', use_last_target: true, silent: true, capture: false, wait_after: 0.05 });
document.getElementById('btnSendEnter').onclick = () => enqueueRemote('/key', { key: 'ENTER', use_last_target: true, capture: false, wait_after: 0.1 });
document.getElementById('btnSendEsc').onclick = () => enqueueRemote('/key', { key: 'ESC', use_last_target: true, capture: false, wait_after: 0.1 });
document.getElementById('btnApproveBase').onclick = async () => {
  const dest = prompt('Caminho da imagem baseline para aprovar/atualizar:');
  if (!dest) return;
  const res = await postApi('/approve-baseline', { baseline: dest });
  alert(res.approved ? ('Baseline salva em: ' + res.baseline) : ('Erro: ' + (res.error || 'desconhecido')));
};

function refreshFrame() {
  if (!paused && liveMode && !streamMode) {
    const nxt = new Image();
    nxt.onload = () => { img.src = nxt.src; };
    nxt.src = withTokenQs(`/live.jpg?max_w=1080&som=${showSom ? 1 : 0}&session=${encodeURIComponent(currentSession)}&t=${Date.now()}`);
  }
}

async function refreshSessions() {
  try {
    const r = await fetch('/sessions', { cache: 'no-store', headers: authHeaders() });
    if (!r.ok) return;
    const data = await r.json();
    const names = Object.keys(data.sessions || {});
    if (names.length && names.length !== sessSel.options.length) {
      sessSel.textContent = '';
      for (const n of names) {
        const opt = document.createElement('option');
        opt.value = n;
        opt.textContent = n;
        if (n === currentSession) opt.selected = true;
        sessSel.appendChild(opt);
      }
    }
  } catch (e) {}
}

async function refreshEvents() {
  try {
    const r = await fetch('/events?session=' + encodeURIComponent(currentSession), { cache: 'no-store', headers: authHeaders() });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const data = await r.json();
    const h = data.health || {};
    const events = data.events || [];
    evCount.textContent = String(events.length);

    if (h.remote_url) {
      virtualPill.textContent = `SANDBOX REMOTO`;
    } else if (h.isolated_desktop) {
      virtualPill.textContent = `VIRTUAL · Desktop Isolado`;
    } else if (h.no_steal) {
      virtualPill.textContent = `NO-STEAL · Background`;
    } else {
      virtualPill.textContent = `DESKTOP PADRAO`;
    }

    if (h.perf_latest) {
      const p = h.perf_latest;
      perfPill.textContent = `RAM ${p.working_set_mb}MB · GDI ${p.gdi_handles} · USER ${p.user_handles}`;
    } else {
      perfPill.textContent = 'RAM: -';
    }

    let passN = 0, failN = 0;
    for (const ev of events) {
      if (ev.passed === true) passN++;
      if (ev.passed === false) failN++;
    }
    assertSummary.textContent = (passN + failN) ? `OK:${passN} FAIL:${failN}` : '';

    if (data.crash_detected || data.mad_except_detected) {
      badge.className = 'badge b-err';
      badge.textContent = data.mad_except_detected ? 'MADEXCEPT' : 'CRASH';
    } else if (h.uipi && h.uipi.uipi_blocked) {
      badge.className = 'badge b-err';
      badge.textContent = 'UIPI/ADMIN';
    } else if (h.active_pid) {
      badge.className = 'badge b-ok';
      badge.textContent = `ATIVO · PID ${h.active_pid}`;
    } else {
      badge.className = 'badge b-wait';
      badge.textContent = 'AGUARDANDO';
    }

    logEl.textContent = '';
    for (const ev of [...events].reverse()) {
      const div = document.createElement('div');
      div.className = 'ev' + (ev.passed === true ? ' pass' : (ev.passed === false ? ' fail' : ''));
      const top = document.createElement('div');
      top.className = 'top';
      const act = document.createElement('span');
      act.className = 'act';
      act.textContent = String(ev.action || '');
      const tm = document.createElement('span');
      tm.textContent = String(ev.time || '');
      top.appendChild(act);
      top.appendChild(tm);

      const msg = document.createElement('div');
      msg.className = 'msg';
      const shotLabel = ev.diff_name ? ' [DIFF/LINT]' : (ev.annotated_name ? ' [SoM]' : (ev.screenshot_name ? ' [IMG]' : ''));
      msg.textContent = String(ev.summary || '') + shotLabel;

      div.appendChild(top);
      div.appendChild(msg);

      const previewFile = ev.diff_name || (showSom && ev.annotated_name) || ev.screenshot_name;
      if (previewFile) {
        div.onclick = () => {
          liveMode = false;
          btnLive.classList.remove('active');
          img.src = `/shots/${encodeURIComponent(previewFile)}?session=${encodeURIComponent(currentSession)}&t=${Date.now()}`;
        };
      }
      logEl.appendChild(div);
    }
  } catch (e) {
    badge.className = 'badge b-off';
    badge.textContent = 'OFFLINE';
  }
}

setInterval(refreshFrame, 450);
setInterval(refreshEvents, 800);
setInterval(refreshSessions, 2500);
updateStreamSrc();
refreshEvents();
refreshSessions();
</script>
</body>
</html>
"""


def generate_replay_html(out_dir: pathlib.Path, events: list[dict[str, Any]]) -> pathlib.Path:
    """Generate a self-contained, XSS-safe replay.html inside out_dir with SoM/Diff toggle, GIF link and assertion stats."""
    steps: list[dict[str, Any]] = []
    for i, ev in enumerate(events, 1):
        shot_name = ev.get("screenshot_name") or (pathlib.Path(ev["screenshot"]).name if ev.get("screenshot") else "")
        ann_name = ev.get("annotated_name") or (pathlib.Path(ev["annotated"]).name if ev.get("annotated") else "")
        diff_name = ev.get("diff_name") or (pathlib.Path(ev["diff_png"]).name if ev.get("diff_png") else "")
        steps.append(
            {
                "idx": i,
                "time": str(ev.get("time", "")),
                "action": str(ev.get("action", "")),
                "window_cls": str(ev.get("window_cls", "")),
                "summary": str(ev.get("summary", "")),
                "passed": ev.get("passed"),
                "shot": shot_name if (shot_name and (out_dir / shot_name).is_file()) else "",
                "annotated": ann_name if (ann_name and (out_dir / ann_name).is_file()) else "",
                "diff": diff_name if (diff_name and (out_dir / diff_name).is_file()) else "",
            }
        )

    shots = [s for s in steps if s["shot"] or s["annotated"] or s["diff"]]
    if not shots:
        for i, p in enumerate(sorted(out_dir.glob("*.png")), 1):
            shots.append(
                {
                    "idx": i,
                    "time": "",
                    "action": "screenshot",
                    "window_cls": p.stem,
                    "summary": p.name,
                    "passed": None,
                    "shot": p.name,
                    "annotated": "",
                    "diff": "",
                }
            )

    pass_count = sum(1 for s in steps if s["passed"] is True)
    fail_count = sum(1 for s in steps if s["passed"] is False)
    has_gif = (out_dir / "session.gif").is_file()

    steps_json = json.dumps(steps, ensure_ascii=False).replace("</", "<\\/")
    shots_json = json.dumps(shots, ensure_ascii=False).replace("</", "<\\/")
    title = html.escape(f"WinGuiAgent Replay — {out_dir.name}")
    gif_link = '<a href="session.gif" target="_blank" style="color:#38bdf8;font-size:12px;text-decoration:none;border:1px solid #334155;padding:3px 8px;border-radius:6px">Ver GIF</a>' if has_gif else ""

    doc = f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>{title}</title>
<style>
  :root {{ color-scheme: dark; --bg: #0b1120; --panel: #111827; --card: #1e293b; --border: #334155; --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8; --ok: #22c55e; --err: #ef4444; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: system-ui, Segoe UI, sans-serif; background: var(--bg); color: var(--text); display: flex; flex-direction: column; height: 100vh; }}
  header {{ display: flex; align-items: center; gap: 8px; padding: 8px 14px; background: var(--panel); border-bottom: 1px solid var(--border); font-size: 13px; flex-wrap: wrap; }}
  .kpi {{ padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; }}
  .k-ok {{ background: #14532d; color: #86efac; }}
  .k-err {{ background: #7f1d1d; color: #fca5a5; }}
  button {{ background: #1e293b; color: var(--text); border: 1px solid #475569; border-radius: 6px; padding: 4px 10px; cursor: pointer; font-size: 12px; }}
  button:hover {{ background: #334155; }}
  button.active {{ background: #0284c7; border-color: #38bdf8; color: #fff; }}
  .spacer {{ flex: 1; }}
  main {{ flex: 1; display: grid; grid-template-columns: 1fr 350px; min-height: 0; }}
  .view {{ display: flex; flex-direction: column; padding: 10px; background: #020617; min-height: 0; }}
  .imgwrap {{ flex: 1; display: flex; align-items: center; justify-content: center; min-height: 0; }}
  .imgwrap img {{ max-width: 100%; max-height: 100%; object-fit: contain; border-radius: 6px; border: 1px solid var(--border); }}
  .caption {{ padding: 8px 4px 0; font-size: 13px; color: var(--accent); }}
  aside {{ border-left: 1px solid var(--border); background: var(--panel); display: flex; flex-direction: column; min-height: 0; }}
  .filters {{ display: flex; gap: 5px; padding: 8px; border-bottom: 1px solid var(--border); }}
  .timeline {{ flex: 1; overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 6px; }}
  .row {{ padding: 7px 9px; border-radius: 6px; background: var(--card); border: 1px solid #1e293b; font-size: 12px; cursor: pointer; }}
  .row.active {{ border-color: var(--accent); background: #0c4a6e66; }}
  .row.pass {{ border-left: 3px solid var(--ok); }}
  .row.fail {{ border-left: 3px solid var(--err); }}
  .row .t {{ color: var(--muted); font-size: 11px; }}
</style>
</head>
<body>
<header>
  <strong>{title}</strong>
  <span class="kpi k-ok">PASS: {pass_count}</span>
  <span class="kpi k-err">FAIL: {fail_count}</span>
  {gif_link}
  <button id="prevBtn">&#9664; Anterior</button>
  <button id="playBtn">&#9654; Play</button>
  <button id="nextBtn">Proximo &#9654;</button>
  <span id="counter" style="color:var(--muted)">0 / 0</span>
  <span class="spacer"></span>
  <button id="modeRaw" class="active">Original</button>
  <button id="modeSom">SoM</button>
  <button id="modeDiff">Diff/Lint</button>
</header>
<main>
  <div class="view">
    <div class="imgwrap"><img id="mainImg" alt="Screenshot" /></div>
    <div id="caption" class="caption"></div>
  </div>
  <aside>
    <div class="filters">
      <button id="fAll" class="active">Todos</button>
      <button id="fAssert">Assercoes</button>
      <button id="fFail">Falhas</button>
    </div>
    <div id="timeline" class="timeline"></div>
  </aside>
</main>
<script>
const SHOTS = {shots_json};
const EVENTS = {steps_json};
let idx = 0;
let timer = null;
let viewMode = 'raw';
let filterMode = 'all';

const img = document.getElementById('mainImg');
const cap = document.getElementById('caption');
const ctr = document.getElementById('counter');
const tl = document.getElementById('timeline');
const playBtn = document.getElementById('playBtn');
const modeButtons = {{ raw: document.getElementById('modeRaw'), som: document.getElementById('modeSom'), diff: document.getElementById('modeDiff') }};
const filterButtons = {{ all: document.getElementById('fAll'), assert: document.getElementById('fAssert'), fail: document.getElementById('fFail') }};

function pickImage(s) {{
  if (viewMode === 'diff' && s.diff) return s.diff;
  if (viewMode === 'som' && s.annotated) return s.annotated;
  return s.shot || s.annotated || s.diff || '';
}}

function setViewMode(m) {{
  viewMode = m;
  for (const [k, btn] of Object.entries(modeButtons)) btn.classList.toggle('active', k === m);
  show(idx);
}}
modeButtons.raw.onclick = () => setViewMode('raw');
modeButtons.som.onclick = () => setViewMode('som');
modeButtons.diff.onclick = () => setViewMode('diff');

function show(i) {{
  if (!SHOTS.length) return;
  idx = Math.max(0, Math.min(SHOTS.length - 1, i));
  const s = SHOTS[idx];
  if (s.diff && !s.shot && !s.annotated) viewMode = 'diff';
  img.src = pickImage(s);
  const statusTag = s.passed === true ? '[PASS] ' : (s.passed === false ? '[FAIL] ' : '');
  cap.textContent = `[${{idx + 1}}/${{SHOTS.length}}] ${{statusTag}}${{s.time}} ${{s.action}} — ${{s.summary}}`;
  ctr.textContent = `${{idx + 1}} / ${{SHOTS.length}}`;
  modeButtons.som.disabled = !s.annotated;
  modeButtons.diff.disabled = !s.diff;
  document.querySelectorAll('.row[data-shot-idx]').forEach(el => {{
    el.classList.toggle('active', Number(el.dataset.shotIdx) === idx);
  }});
}}

function renderTimeline() {{
  tl.textContent = '';
  EVENTS.forEach((ev) => {{
    if (filterMode === 'assert' && ev.passed === null) return;
    if (filterMode === 'fail' && ev.passed !== false) return;
    const row = document.createElement('div');
    row.className = 'row' + (ev.passed === true ? ' pass' : (ev.passed === false ? ' fail' : ''));
    const myShot = SHOTS.findIndex(x => x.idx === ev.idx);
    if (myShot >= 0) row.dataset.shotIdx = String(myShot);

    const head = document.createElement('div');
    head.className = 't';
    head.textContent = `#${{ev.idx}} · ${{ev.time}} · ${{ev.action}}` + (ev.passed === true ? ' [PASS]' : (ev.passed === false ? ' [FAIL]' : ''));
    const body = document.createElement('div');
    body.textContent = ev.summary;
    row.appendChild(head);
    row.appendChild(body);
    if (myShot >= 0) row.onclick = () => show(myShot);
    tl.appendChild(row);
  }});
}}

for (const [k, btn] of Object.entries(filterButtons)) {{
  btn.onclick = () => {{
    filterMode = k;
    for (const [fk, fb] of Object.entries(filterButtons)) fb.classList.toggle('active', fk === k);
    renderTimeline();
  }};
}}

document.getElementById('prevBtn').onclick = () => show(idx - 1);
document.getElementById('nextBtn').onclick = () => show(idx + 1);
playBtn.onclick = () => {{
  if (timer) {{
    clearInterval(timer);
    timer = null;
    playBtn.textContent = '\\u25b6 Play';
  }} else {{
    playBtn.textContent = '\\u23f8 Pausar';
    timer = setInterval(() => {{
      if (idx + 1 >= SHOTS.length) idx = -1;
      show(idx + 1);
    }}, 1200);
  }}
}};

document.addEventListener('keydown', (e) => {{
  if (e.key === 'ArrowLeft') show(idx - 1);
  if (e.key === 'ArrowRight') show(idx + 1);
  if (e.key === ' ') {{ e.preventDefault(); playBtn.click(); }}
}});

renderTimeline();
show(0);
</script>
</body>
</html>
"""
    out_path = out_dir / "replay.html"
    out_path.write_text(doc, encoding="utf-8")
    return out_path
