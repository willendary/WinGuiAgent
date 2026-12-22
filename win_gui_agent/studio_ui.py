# -*- coding: utf-8 -*-
"""Self-contained, zero-CDN, XSS-safe Professional Web Studio UI for WinGuiAgent v2.0."""
from __future__ import annotations

STUDIO_HTML: str = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WinGuiAgent Studio — Plataforma de Automação Autônoma</title>
<style>
  :root {
    --bg-canvas: #090E17;
    --bg-surface: #0F172A;
    --bg-elevated: #162032;
    --bg-hover: #1E293B;
    --border-subtle: #233046;
    --border-strong: #334155;
    --ink-primary: #F1F5F9;
    --ink-secondary: #94A3B8;
    --ink-muted: #64748B;
    --accent: #3B82F6;
    --accent-hover: #2563EB;
    --ok: #10B981;
    --warn: #F59E0B;
    --err: #EF4444;
    --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
    --font-mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0; height: 100%;
    background: var(--bg-canvas); color: var(--ink-primary);
    font-family: var(--font-sans); font-size: 14px; line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }
  .app-shell {
    display: grid;
    grid-template-columns: 236px minmax(0, 1fr);
    min-height: 100vh;
  }
  .sidebar {
    background: var(--bg-surface);
    border-right: 1px solid var(--border-subtle);
    display: flex; flex-direction: column;
    padding: 20px 14px;
    position: sticky; top: 0; height: 100vh;
  }
  .brand {
    display: flex; align-items: center; gap: 10px;
    padding: 4px 10px 18px 10px;
    border-bottom: 1px solid var(--border-subtle);
    margin-bottom: 14px;
  }
  .brand-mark {
    width: 28px; height: 28px; border-radius: 6px;
    background: var(--accent); color: #fff;
    display: grid; place-items: center;
    font-weight: 700; font-size: 13px; letter-spacing: -0.02em;
    flex-shrink: 0;
  }
  .brand-name { font-weight: 600; font-size: 14px; color: var(--ink-primary); letter-spacing: -0.01em; }
  .brand-sub { font-size: 11px; color: var(--ink-muted); }
  .nav-group { display: flex; flex-direction: column; gap: 4px; flex: 1; }
  .nav-btn {
    appearance: none; border: 1px solid transparent; background: transparent;
    color: var(--ink-secondary); text-align: left;
    padding: 9px 12px; border-radius: 6px;
    font-size: 13px; font-weight: 500; cursor: pointer;
    display: flex; align-items: center; justify-content: space-between;
    transition: background 120ms ease, color 120ms ease;
  }
  .nav-btn:hover { background: var(--bg-hover); color: var(--ink-primary); }
  .nav-btn[aria-current="page"] {
    background: var(--bg-elevated);
    border-color: var(--border-strong);
    color: var(--ink-primary);
    font-weight: 600;
  }
  .nav-count {
    font-family: var(--font-mono); font-size: 11px;
    color: var(--ink-muted); font-variant-numeric: tabular-nums;
  }
  .sidebar-footer {
    border-top: 1px solid var(--border-subtle);
    padding-top: 14px; margin-top: 14px;
    font-size: 12px; color: var(--ink-muted);
    display: flex; flex-direction: column; gap: 4px;
  }
  .sidebar-footer strong { color: var(--ink-secondary); font-weight: 600; }

  .main-col { display: flex; flex-direction: column; min-width: 0; }
  .topbar {
    height: 54px; background: var(--bg-surface);
    border-bottom: 1px solid var(--border-subtle);
    padding: 0 24px;
    display: flex; align-items: center; justify-content: space-between; gap: 16px;
    position: sticky; top: 0; z-index: 20;
  }
  .topbar-title { font-size: 15px; font-weight: 600; color: var(--ink-primary); }
  .topbar-meta {
    display: flex; align-items: center; gap: 16px;
    font-size: 12px; color: var(--ink-secondary);
  }
  .mono { font-family: var(--font-mono); font-variant-numeric: tabular-nums; }
  .content { padding: 24px; max-width: 1360px; width: 100%; margin: 0 auto; }
  .view { display: none; flex-direction: column; gap: 20px; }
  .view.active { display: flex; }

  .kpi-grid {
    display: grid; gap: 16px;
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
  .card {
    background: var(--bg-surface);
    border: 1px solid var(--border-subtle);
    border-radius: 8px;
    padding: 18px 20px;
  }
  .card-header {
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    margin-bottom: 14px;
  }
  .card-title { font-size: 14px; font-weight: 600; color: var(--ink-primary); margin: 0; }
  .card-sub { font-size: 12px; color: var(--ink-muted); margin: 2px 0 0 0; }
  .kpi-label { font-size: 12px; color: var(--ink-secondary); font-weight: 500; }
  .kpi-value {
    font-size: 24px; font-weight: 600; color: var(--ink-primary);
    margin: 6px 0 4px 0; letter-spacing: -0.02em; font-variant-numeric: tabular-nums;
  }
  .kpi-foot { font-size: 12px; color: var(--ink-muted); }

  .grid-2 { display: grid; gap: 16px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .grid-monitor { display: grid; gap: 16px; grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr); }

  .btn {
    appearance: none; border: 1px solid var(--border-strong);
    background: var(--bg-elevated); color: var(--ink-primary);
    padding: 8px 14px; border-radius: 6px;
    font-size: 13px; font-weight: 500; cursor: pointer;
    display: inline-flex; align-items: center; gap: 6px;
    transition: background 120ms ease, border-color 120ms ease;
  }
  .btn:hover:not(:disabled) { background: var(--bg-hover); border-color: #475569; }
  .btn:disabled { opacity: 0.45; cursor: not-allowed; }
  .btn-primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  .btn-primary:hover:not(:disabled) { background: var(--accent-hover); border-color: var(--accent-hover); }
  .btn-danger { background: rgba(239, 68, 68, 0.14); border-color: rgba(239, 68, 68, 0.45); color: #FCA5A5; }
  .btn-danger:hover:not(:disabled) { background: rgba(239, 68, 68, 0.24); }
  .btn-ok { background: rgba(16, 185, 129, 0.14); border-color: rgba(16, 185, 129, 0.45); color: #6EE7B7; }
  .btn-ok:hover:not(:disabled) { background: rgba(16, 185, 129, 0.24); }
  .btn-sm { padding: 5px 10px; font-size: 12px; }

  .input, .select, .textarea {
    width: 100%; background: var(--bg-canvas); color: var(--ink-primary);
    border: 1px solid var(--border-strong); border-radius: 6px;
    padding: 9px 12px; font-family: inherit; font-size: 13px;
  }
  .textarea { min-height: 82px; resize: vertical; line-height: 1.45; }
  .input:focus, .select:focus, .textarea:focus { outline: 2px solid var(--accent); outline-offset: -1px; }

  .table-wrap { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th {
    text-align: left; font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em;
    color: var(--ink-muted); font-weight: 600;
    padding: 8px 10px; border-bottom: 1px solid var(--border-subtle);
    white-space: nowrap;
  }
  td {
    padding: 10px; border-bottom: 1px solid var(--border-subtle);
    color: var(--ink-primary); vertical-align: top;
  }
  tr:last-child td { border-bottom: none; }
  tr.clickable:hover td { background: var(--bg-elevated); cursor: pointer; }

  .status-txt { font-family: var(--font-mono); font-size: 12px; font-weight: 600; }
  .st-ok { color: var(--ok); }
  .st-warn { color: var(--warn); }
  .st-err { color: var(--err); }
  .st-info { color: #60A5FA; }
  .st-muted { color: var(--ink-muted); }

  .alert-box {
    background: rgba(245, 158, 11, 0.08);
    border: 1px solid rgba(245, 158, 11, 0.35);
    border-radius: 8px; padding: 14px 16px;
    display: flex; flex-direction: column; gap: 10px;
  }
  .alert-box.danger {
    background: rgba(239, 68, 68, 0.08);
    border-color: rgba(239, 68, 68, 0.35);
  }
  .row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .row-between { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  .field-grid { display: grid; gap: 12px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .field label { display: block; font-size: 12px; color: var(--ink-secondary); margin-bottom: 5px; font-weight: 500; }
  .check-row { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--ink-primary); margin-top: 8px; }
  .svg-stage {
    background: #0B1220; border: 1px solid var(--border-subtle);
    border-radius: 6px; overflow: hidden; min-height: 360px;
    display: flex; align-items: center; justify-content: center;
  }
  .svg-stage svg { display: block; width: 100%; height: auto; }
  .step-card {
    background: var(--bg-elevated); border: 1px solid var(--border-subtle);
    border-radius: 6px; padding: 12px 14px;
    display: flex; flex-direction: column; gap: 6px;
  }
  .toast {
    position: fixed; right: 20px; bottom: 20px; z-index: 50;
    background: var(--bg-elevated); border: 1px solid var(--border-strong);
    color: var(--ink-primary); padding: 10px 14px; border-radius: 6px;
    font-size: 13px; display: none; max-width: 420px;
  }
  .toast.show { display: block; }
  .empty-state { padding: 24px 12px; text-align: center; color: var(--ink-muted); font-size: 13px; }
  @media (max-width: 1040px) {
    .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .grid-2, .grid-monitor { grid-template-columns: 1fr; }
  }
  @media (max-width: 780px) {
    .app-shell { grid-template-columns: 1fr; }
    .sidebar { position: static; height: auto; border-right: none; border-bottom: 1px solid var(--border-subtle); }
    .nav-group { flex-direction: row; flex-wrap: wrap; }
    .field-grid { grid-template-columns: 1fr; }
  }
</style>
</head>
<body>
<div class="app-shell">
  <aside class="sidebar" aria-label="Navegação principal">
    <div class="brand">
      <div class="brand-mark" aria-hidden="true">WG</div>
      <div>
        <div class="brand-name">WinGuiAgent</div>
        <div class="brand-sub">Autonomous Studio v2.0</div>
      </div>
    </div>
    <nav class="nav-group">
      <button class="nav-btn" data-view="dashboard" aria-current="page">
        <span>Dashboard</span><span class="nav-count" id="nav-apps-count">0</span>
      </button>
      <button class="nav-btn" data-view="chat">
        <span>Chat de Automação</span><span class="nav-count" id="nav-approvals-count">0</span>
      </button>
      <button class="nav-btn" data-view="monitor">
        <span>Monitor Visual</span><span class="nav-count" id="nav-elements-count">0</span>
      </button>
      <button class="nav-btn" data-view="tasks">
        <span>Gerenciador de Tarefas</span><span class="nav-count" id="nav-tasks-count">0</span>
      </button>
      <button class="nav-btn" data-view="settings">
        <span>Configurações</span><span class="nav-count" id="nav-plugins-count">0</span>
      </button>
    </nav>
    <div class="sidebar-footer">
      <div>Backend: <strong id="sb-backend" class="mono">—</strong></div>
      <div>Segurança: <strong id="sb-security" class="mono">—</strong></div>
      <div>IA: <strong id="sb-ai" class="mono">—</strong></div>
    </div>
  </aside>

  <div class="main-col">
    <header class="topbar">
      <div class="topbar-title" id="topbar-title">Dashboard Operacional</div>
      <div class="topbar-meta">
        <span>MCP Tools: <strong class="mono" id="tb-mcp">44</strong></span>
        <span>Memória: <strong class="mono" id="tb-mem">0</strong></span>
        <button class="btn btn-sm" id="btn-global-refresh" type="button">Atualizar</button>
      </div>
    </header>

    <main class="content">
      <!-- 1. DASHBOARD -->
      <section class="view active" id="view-dashboard" aria-label="Dashboard">
        <div id="dash-approval-banner"></div>
        <div class="kpi-grid">
          <div class="card">
            <div class="kpi-label">Estado do Agente</div>
            <div class="kpi-value" id="kpi-state">—</div>
            <div class="kpi-foot" id="kpi-backend">Backend: —</div>
          </div>
          <div class="card">
            <div class="kpi-label">Tarefas Executadas</div>
            <div class="kpi-value" id="kpi-tasks">0</div>
            <div class="kpi-foot" id="kpi-tasks-sub">0 concluídas · 0 aguardando aprovação</div>
          </div>
          <div class="card">
            <div class="kpi-label">Sessões e Aplicações</div>
            <div class="kpi-value" id="kpi-apps">0</div>
            <div class="kpi-foot" id="kpi-apps-sub">Janelas monitoradas em tempo real</div>
          </div>
          <div class="card">
            <div class="kpi-label">Recursos do Processo</div>
            <div class="kpi-value" id="kpi-ram">—</div>
            <div class="kpi-foot" id="kpi-res-sub">Threads: — · Provedor IA: —</div>
          </div>
        </div>

        <div class="grid-2">
          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">Aplicações Detectadas</h2>
                <p class="card-sub">Sessões ativas e estado de responsividade</p>
              </div>
              <button class="btn btn-sm" type="button" id="btn-jump-monitor">Abrir Monitor</button>
            </div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Aplicação</th><th>Janela</th><th>Estado</th></tr></thead>
                <tbody id="dash-apps-tbody"></tbody>
              </table>
            </div>
          </div>

          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">Histórico Recente</h2>
                <p class="card-sub">Últimas tarefas planejadas e executadas</p>
              </div>
              <button class="btn btn-sm" type="button" id="btn-jump-tasks">Ver Todas</button>
            </div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Objetivo</th><th>Status</th><th>Etapas</th></tr></thead>
                <tbody id="dash-tasks-tbody"></tbody>
              </table>
            </div>
          </div>
        </div>
      </section>

      <!-- 2. CHAT DE AUTOMACAO -->
      <section class="view" id="view-chat" aria-label="Chat de Automação">
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Instrução em Linguagem Natural</h2>
              <p class="card-sub">Descreva o objetivo; o agente gera um plano estruturado validável, executa e comprova por evidências.</p>
            </div>
          </div>
          <textarea class="textarea" id="chat-goal-input" placeholder="Ex.: Abra o Bloco de Notas, escreva um relatório executivo e salve como relatorio_executivo.txt"></textarea>
          <div class="row" style="margin-top: 10px;">
            <button class="btn btn-primary" type="button" id="btn-run-task">Executar Tarefa</button>
            <button class="btn" type="button" id="btn-plan-only">Gerar Plano</button>
            <button class="btn btn-danger" type="button" id="btn-cancel-active" disabled>Cancelar Tarefa</button>
          </div>
          <div class="row" style="margin-top: 12px;">
            <span style="font-size:12px;color:var(--ink-muted);">Exemplos rápidos:</span>
            <button class="btn btn-sm example-btn" type="button" data-goal="Abra o Bloco de Notas, escreva 'Relatorio operacional Q4 concluido com sucesso' e salve como relatorio_q4.txt">Bloco de Notas + Salvar</button>
            <button class="btn btn-sm example-btn" type="button" data-goal="Criar novo lançamento 'Fechamento Trimestral Q4' no ERP Financeiro">ERP Financeiro (Lançamento)</button>
            <button class="btn btn-sm example-btn" type="button" data-goal="Excluir arquivo temporario.txt">Ação Crítica (Aprovação Humana)</button>
            <button class="btn btn-sm example-btn" type="button" data-goal="Abrir Calculadora e pressionar Sete">Calculadora</button>
          </div>
        </div>

        <div id="chat-approval-panel"></div>

        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title" id="chat-plan-title">Plano Estruturado e Progresso</h2>
              <p class="card-sub" id="chat-plan-summary">Envie uma instrução acima para visualizar o plano detalhado.</p>
            </div>
            <span class="status-txt st-muted" id="chat-task-status">AGUARDANDO</span>
          </div>
          <div id="chat-steps-list" style="display:flex;flex-direction:column;gap:10px;">
            <div class="empty-state">Nenhuma tarefa ativa nesta sessão.</div>
          </div>
        </div>
      </section>

      <!-- 3. MONITOR VISUAL -->
      <section class="view" id="view-monitor" aria-label="Monitor Visual">
        <div class="card">
          <div class="row-between">
            <div class="row">
              <label for="mon-session-select" style="font-size:12px;color:var(--ink-secondary);">Janela monitorada:</label>
              <select class="select" id="mon-session-select" style="width:280px;"></select>
              <button class="btn btn-sm" type="button" id="btn-mon-refresh">Capturar Estado</button>
            </div>
            <div class="row">
              <button class="btn btn-sm" type="button" id="btn-spawn-notepad">Abrir Bloco de Notas</button>
              <button class="btn btn-sm" type="button" id="btn-spawn-calc">Abrir Calculadora</button>
              <button class="btn btn-sm btn-danger" type="button" id="btn-inject-dialog" style="display:none;">Simular Diálogo Inesperado</button>
            </div>
          </div>
        </div>

        <div class="grid-monitor">
          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">Preview da Janela Ativa</h2>
                <p class="card-sub" id="mon-win-meta">Inspecionando controles e caixas delimitadoras</p>
              </div>
              <span class="mono" style="font-size:12px;color:var(--ink-muted);" id="mon-hash">—</span>
            </div>
            <div class="svg-stage" id="mon-svg-stage"></div>
          </div>

          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">Árvore de Acessibilidade e Elementos</h2>
                <p class="card-sub" id="mon-el-summary">0 elementos identificados</p>
              </div>
            </div>
            <div class="table-wrap" style="max-height:460px;overflow-y:auto;">
              <table>
                <thead><tr><th>Elemento</th><th>Tipo</th><th>Coordenadas</th><th>Confiança</th></tr></thead>
                <tbody id="mon-elements-tbody"></tbody>
              </table>
            </div>
          </div>
        </div>
      </section>

      <!-- 4. GERENCIADOR DE TAREFAS -->
      <section class="view" id="view-tasks" aria-label="Gerenciador de Tarefas">
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Execuções e Histórico de Tarefas</h2>
              <p class="card-sub">Selecione uma tarefa para inspecionar etapas, evidências, recuperações e diagnóstico de falhas.</p>
            </div>
            <button class="btn btn-sm" type="button" id="btn-tasks-refresh">Recarregar</button>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>ID</th><th>Objetivo</th><th>Status</th><th>Duração</th><th>Ações</th><th>Recuperações</th></tr></thead>
              <tbody id="tasks-tbody"></tbody>
            </table>
          </div>
        </div>

        <div class="card" id="task-detail-card">
          <div class="card-header">
            <div>
              <h2 class="card-title" id="td-title">Detalhes da Tarefa</h2>
              <p class="card-sub" id="td-sub">Clique em uma linha acima para inspecionar evidências e diagnóstico.</p>
            </div>
            <div class="row">
              <button class="btn btn-sm" type="button" id="btn-td-export" style="display:none;">Exportar JSON</button>
              <button class="btn btn-sm btn-danger" type="button" id="btn-td-cancel" style="display:none;">Cancelar</button>
            </div>
          </div>
          <div id="td-body"><div class="empty-state">Nenhuma tarefa selecionada.</div></div>
        </div>
      </section>

      <!-- 5. CONFIGURACOES -->
      <section class="view" id="view-settings" aria-label="Configurações">
        <div class="grid-2">
          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">Provedor de IA e Modelos</h2>
                <p class="card-sub">Suporte multi-provedor e modo tradicional/offline (provedor = none). Chaves são apenas de escrita.</p>
              </div>
            </div>
            <div class="field-grid">
              <div class="field">
                <label for="cfg-provider">Provedor Padrão</label>
                <select class="select" id="cfg-provider">
                  <option value="none">Nenhum (Modo Tradicional/Offline)</option>
                  <option value="openai">OpenAI</option>
                  <option value="anthropic">Anthropic Claude</option>
                  <option value="gemini">Google Gemini</option>
                  <option value="ollama">Ollama (Local)</option>
                  <option value="openai_compatible">OpenAI-Compatible (DeepSeek/vLLM/LM Studio)</option>
                </select>
              </div>
              <div class="field">
                <label for="cfg-model">Modelo Padrão</label>
                <input class="input" id="cfg-model" placeholder="ex.: gpt-4o-mini, gemini-2.5-flash, llama3.1">
              </div>
              <div class="field">
                <label for="cfg-baseurl">Base URL (opcional)</label>
                <input class="input" id="cfg-baseurl" placeholder="http://127.0.0.1:11434">
              </div>
              <div class="field">
                <label for="cfg-apikey">API Key (write-only · <span id="cfg-apikey-status">não configurada</span>)</label>
                <input class="input" id="cfg-apikey" type="password" autocomplete="off" placeholder="Digite para atualizar">
              </div>
              <div class="field">
                <label for="cfg-role-plan">Modelo de Planejamento (opcional)</label>
                <input class="input" id="cfg-role-plan" placeholder="Herdar padrão">
              </div>
              <div class="field">
                <label for="cfg-role-vis">Modelo de Visão (opcional)</label>
                <input class="input" id="cfg-role-vis" placeholder="Herdar padrão">
              </div>
              <div class="field">
                <label for="cfg-role-exec">Modelo de Execução (opcional)</label>
                <input class="input" id="cfg-role-exec" placeholder="Herdar padrão">
              </div>
              <div class="field">
                <label for="cfg-role-val">Modelo de Validação (opcional)</label>
                <input class="input" id="cfg-role-val" placeholder="Herdar padrão">
              </div>
            </div>
            <div class="row" style="margin-top:14px;">
              <button class="btn btn-primary" type="button" id="btn-save-ai">Salvar Provedor de IA</button>
            </div>
          </div>

          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">Segurança, OCR e Limites</h2>
                <p class="card-sub">Permissões estritas, aprovações humanas e guardrails de orçamento.</p>
              </div>
            </div>
            <div class="field-grid">
              <div class="field">
                <label for="cfg-secmode">Modo de Segurança</label>
                <select class="select" id="cfg-secmode">
                  <option value="read_only">read_only (Somente Leitura)</option>
                  <option value="test_sandbox">test_sandbox (Sandbox de Testes)</option>
                  <option value="interactive">interactive (Interativo Padrão)</option>
                  <option value="admin">admin (Avançado)</option>
                </select>
              </div>
              <div class="field">
                <label for="cfg-ocr-timeout">Timeout OCR (segundos)</label>
                <input class="input" id="cfg-ocr-timeout" type="number" min="1" step="1">
              </div>
              <div class="field">
                <label for="cfg-max-steps">Máx. Etapas por Tarefa</label>
                <input class="input" id="cfg-max-steps" type="number" min="1" max="500">
              </div>
              <div class="field">
                <label for="cfg-max-retries">Máx. Retentativas por Etapa</label>
                <input class="input" id="cfg-max-retries" type="number" min="1" max="20">
              </div>
            </div>
            <label class="check-row"><input type="checkbox" id="cfg-req-approval"> Exigir aprovação humana verificável para ações destrutivas/privilegiadas/externas</label>
            <label class="check-row"><input type="checkbox" id="cfg-redact-pw"> Mascarar automaticamente campos de senha em capturas de tela</label>
            <label class="check-row"><input type="checkbox" id="cfg-mem-enabled"> Habilitar Memória Inteligente (com validação de pré-condições)</label>
            <div class="row" style="margin-top:14px;">
              <button class="btn btn-primary" type="button" id="btn-save-sec">Salvar Segurança e Limites</button>
            </div>
          </div>
        </div>

        <div class="grid-2">
          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">Plugins Instalados</h2>
                <p class="card-sub">Extensões registradas com controle de permissões e isolamento</p>
              </div>
            </div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Plugin</th><th>Permissões</th><th>Execuções</th><th>Estado</th></tr></thead>
                <tbody id="cfg-plugins-tbody"></tbody>
              </table>
            </div>
          </div>

          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">Memória Inteligente</h2>
                <p class="card-sub" id="cfg-mem-path">Armazenamento controlado por aplicação com expiração TTL</p>
              </div>
              <button class="btn btn-sm btn-danger" type="button" id="btn-clear-memory">Limpar Memória</button>
            </div>
            <div id="cfg-mem-stats" style="font-size:13px;color:var(--ink-secondary);"></div>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Logs de Auditoria Estruturados</h2>
              <p class="card-sub">Registro cronológico de eventos de planejamento, execução, validação e segurança</p>
            </div>
            <button class="btn btn-sm" type="button" id="btn-audit-refresh">Atualizar Logs</button>
          </div>
          <div class="table-wrap" style="max-height:300px;overflow-y:auto;">
            <table>
              <thead><tr><th>Hora</th><th>Nível</th><th>Ator</th><th>Evento</th><th>Detalhes</th></tr></thead>
              <tbody id="cfg-audit-tbody"></tbody>
            </table>
          </div>
        </div>
      </section>
    </main>
  </div>
</div>

<div class="toast" id="toast" role="status" aria-live="polite"></div>

<script>
(() => {
  "use strict";

  const VIEW_TITLES = {
    dashboard: "Dashboard Operacional",
    chat: "Chat de Automação",
    monitor: "Monitor Visual",
    tasks: "Gerenciador de Tarefas",
    settings: "Configurações da Plataforma"
  };

  let currentView = "dashboard";
  let activeTaskId = null;
  let selectedTaskId = null;

  const $ = (id) => document.getElementById(id);

  function showToast(msg) {
    const el = $("toast");
    el.textContent = String(msg || "");
    el.classList.add("show");
    clearTimeout(el._timer);
    el._timer = setTimeout(() => el.classList.remove("show"), 3600);
  }

  function clearNode(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function mk(tag, attrs, text) {
    const el = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (k === "class") el.className = v;
        else el.setAttribute(k, String(v));
      }
    }
    if (text !== undefined && text !== null) el.textContent = String(text);
    return el;
  }

  function statusClass(st) {
    const s = String(st || "").toLowerCase();
    if (s === "completed" || s === "success" || s === "verified" || s === "recovered" || s === "running" || s === "approved" || s === "ok") return "status-txt st-ok";
    if (s === "awaiting_approval" || s === "partial" || s === "pending" || s === "planning" || s === "warning") return "status-txt st-warn";
    if (s === "failed" || s === "rejected" || s === "cancelled" || s === "error") return "status-txt st-err";
    return "status-txt st-muted";
  }

  async function api(path, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    if (opts.body && typeof opts.body !== "string") {
      opts.body = JSON.stringify(opts.body);
      opts.headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(path, opts);
    const data = await resp.json().catch(() => ({ error: "Resposta inválida do servidor" }));
    if (!resp.ok) {
      throw new Error(data.error || ("HTTP " + resp.status));
    }
    return data;
  }

  function switchView(viewName) {
    if (!VIEW_TITLES[viewName]) return;
    currentView = viewName;
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + viewName));
    document.querySelectorAll(".nav-btn").forEach((b) => {
      if (b.dataset.view === viewName) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });
    $("topbar-title").textContent = VIEW_TITLES[viewName];
    refreshCurrentView();
  }

  async function refreshCurrentView() {
    try {
      if (currentView === "dashboard") await loadDashboard();
      else if (currentView === "monitor") await loadMonitor();
      else if (currentView === "tasks") await loadTasks();
      else if (currentView === "settings") await loadSettings();
      else if (currentView === "chat") {
        await loadDashboard(true);
        if (activeTaskId) await refreshActiveChatTask();
      }
    } catch (err) {
      showToast("Erro: " + err.message);
    }
  }

  async function loadDashboard(sidebarOnly) {
    const d = await api("/api/studio/dashboard");
    $("sb-backend").textContent = d.backend || "—";
    $("sb-security").textContent = (d.security && d.security.mode) || "—";
    const defAi = d.ai && d.ai.default ? d.ai.default : { provider: "none", model: "" };
    $("sb-ai").textContent = defAi.provider === "none" ? "offline" : (defAi.provider + "/" + (defAi.model || "default"));
    $("tb-mcp").textContent = String(d.mcp_tools_count || 0);
    $("tb-mem").textContent = String((d.memory && d.memory.total_entries) || 0);
    $("nav-apps-count").textContent = String((d.detected_apps || []).length);
    $("nav-approvals-count").textContent = String((d.pending_approvals || []).length);
    $("nav-tasks-count").textContent = String((d.task_stats && d.task_stats.total) || 0);
    $("nav-plugins-count").textContent = String(d.plugins_count || 0);

    if (sidebarOnly) return;

    $("kpi-state").textContent = (d.status && d.status.state) ? String(d.status.state).toUpperCase() : "READY";
    $("kpi-backend").textContent = "Backend: " + (d.backend || "—") + " · Uptime " + Math.round((d.status && d.status.uptime_s) || 0) + "s";
    const ts = d.task_stats || {};
    $("kpi-tasks").textContent = String(ts.total || 0);
    $("kpi-tasks-sub").textContent = (ts.completed || 0) + " concluídas · " + (ts.awaiting_approval || 0) + " aguardando aprovação";
    $("kpi-apps").textContent = String((d.detected_apps || []).length);
    $("kpi-apps-sub").textContent = (d.sessions || []).length + " sessão(ões) ativa(s)";
    const res = d.resources || {};
    $("kpi-ram").textContent = (res.memory_rss_mb !== undefined ? res.memory_rss_mb + " MB" : "—");
    $("kpi-res-sub").textContent = "Threads: " + (res.threads || 0) + " · IA: " + (defAi.provider || "none");

    // Pending approvals banner
    const banner = $("dash-approval-banner");
    clearNode(banner);
    if (d.pending_approvals && d.pending_approvals.length > 0) {
      const box = mk("div", { class: "alert-box" });
      box.appendChild(mk("strong", null, d.pending_approvals.length + " operação(ões) crítica(s) aguardando aprovação humana"));
      d.pending_approvals.forEach((ap) => {
        const line = mk("div", { class: "row-between" });
        line.appendChild(mk("span", null, ap.action + " (" + ap.operation_class + ") — " + ap.reason));
        const btnGo = mk("button", { class: "btn btn-sm btn-primary", type: "button" }, "Revisar no Chat");
        btnGo.addEventListener("click", () => {
          activeTaskId = ap.task_id;
          switchView("chat");
        });
        line.appendChild(btnGo);
        box.appendChild(line);
      });
      banner.appendChild(box);
    }

    // Apps table
    const appsBody = $("dash-apps-tbody");
    clearNode(appsBody);
    const apps = d.detected_apps || [];
    if (!apps.length) {
      const tr = mk("tr");
      const td = mk("td", { colspan: "3", class: "empty-state" }, "Nenhuma aplicação detectada.");
      tr.appendChild(td); appsBody.appendChild(tr);
    } else {
      apps.forEach((w) => {
        const tr = mk("tr");
        tr.appendChild(mk("td", { class: "mono" }, w.app_name || "—"));
        tr.appendChild(mk("td", null, w.title || "—"));
        const st = w.crashed ? "CRASH" : (w.responsive ? "RESPONSIVA" : "TRAVADA");
        tr.appendChild(mk("td", { class: statusClass(w.responsive && !w.crashed ? "completed" : "failed") }, st));
        appsBody.appendChild(tr);
      });
    }

    // Recent tasks table
    const tasksBody = $("dash-tasks-tbody");
    clearNode(tasksBody);
    const recent = d.recent_tasks || [];
    if (!recent.length) {
      const tr = mk("tr");
      const td = mk("td", { colspan: "3", class: "empty-state" }, "Nenhuma tarefa executada ainda.");
      tr.appendChild(td); tasksBody.appendChild(tr);
    } else {
      recent.slice(0, 8).forEach((t) => {
        const tr = mk("tr", { class: "clickable" });
        tr.appendChild(mk("td", null, (t.request || "").slice(0, 64)));
        tr.appendChild(mk("td", { class: statusClass(t.status) }, String(t.status || "").toUpperCase()));
        const sc = (t.plan && t.plan.steps) ? t.plan.steps.length : 0;
        tr.appendChild(mk("td", { class: "mono" }, String(sc)));
        tr.addEventListener("click", () => {
          selectedTaskId = t.task_id;
          switchView("tasks");
        });
        tasksBody.appendChild(tr);
      });
    }
  }

  function renderPlanOrTask(plan, task) {
    const list = $("chat-steps-list");
    const appPanel = $("chat-approval-panel");
    clearNode(list);
    clearNode(appPanel);

    const status = task ? String(task.status || "PENDING") : "PLANNED";
    $("chat-task-status").className = statusClass(status);
    $("chat-task-status").textContent = status.toUpperCase();
    $("chat-plan-title").textContent = plan ? ("Plano: " + plan.goal) : "Plano Estruturado e Progresso";
    $("chat-plan-summary").textContent = task
      ? (task.summary || task.error || ("Tarefa " + task.task_id))
      : (plan ? (plan.steps.length + " etapa(s) planejada(s) por " + (plan.planner_source || "deterministic")) : "");

    $("btn-cancel-active").disabled = !(task && ["running", "awaiting_approval", "planning"].includes(status.toLowerCase()));

    // Human approval panel if awaiting approval
    const taskApprovals = (task && task.approvals) ? task.approvals : [];
    if (taskApprovals.length > 0) {
      const pending = taskApprovals.filter((a) => String(a.status || "").toUpperCase() === "PENDING");
      pending.forEach((ap) => {
        const box = mk("div", { class: "alert-box danger" });
        box.appendChild(mk("strong", null, "Aprovação Humana Obrigatória — " + ap.operation_class));
        box.appendChild(mk("div", null, "Ação: " + ap.action + " | Motivo: " + ap.reason));
        box.appendChild(mk("div", { class: "mono", style: "font-size:12px;color:var(--ink-secondary);" }, "Parâmetros: " + JSON.stringify(ap.parameters_preview || {})));
        const controls = mk("div", { class: "row" });
        const opInput = mk("input", { class: "input", style: "width:200px;", value: "operador_humano", placeholder: "Seu identificador", "aria-label": "Identificador do operador humano" });
        const btnApprove = mk("button", { class: "btn btn-ok", type: "button" }, "Aprovar e Continuar");
        const btnReject = mk("button", { class: "btn btn-danger", type: "button" }, "Rejeitar Operação");
        btnApprove.addEventListener("click", () => decideApproval(ap.approval_id, true, opInput.value));
        btnReject.addEventListener("click", () => decideApproval(ap.approval_id, false, opInput.value));
        controls.appendChild(opInput);
        controls.appendChild(btnApprove);
        controls.appendChild(btnReject);
        box.appendChild(controls);
        appPanel.appendChild(box);
      });
    }

    const steps = (plan && plan.steps) ? plan.steps : [];
    if (!steps.length) {
      list.appendChild(mk("div", { class: "empty-state" }, "Nenhuma etapa no plano."));
      return;
    }
    const verMap = (task && task.step_verifications) ? task.step_verifications : {};
    const actList = (task && task.actions) ? task.actions : [];
    steps.forEach((st, idx) => {
      const card = mk("div", { class: "step-card" });
      const head = mk("div", { class: "row-between" });
      head.appendChild(mk("strong", null, (idx + 1) + ". " + st.title));
      head.appendChild(mk("span", { class: statusClass(st.status) }, String(st.status || "PENDING").toUpperCase()));
      card.appendChild(head);

      const meta = mk("div", { class: "mono", style: "font-size:12px;color:var(--ink-secondary);" },
        "ação=" + (st.action || "—") + " · classe=" + st.operation_class + (st.requires_approval ? " · REQUER_APROVAÇÃO" : "")
      );
      card.appendChild(meta);
      card.appendChild(mk("div", { style: "font-size:12px;color:var(--ink-secondary);" }, "Esperado: " + (st.expected_result || "—")));
      if (st.validation_criteria && st.validation_criteria.length) {
        const critStr = st.validation_criteria.map((c) => {
          if (typeof c === "string") return c;
          const val = c.value || c.path || c.name || "";
          return val ? (c.kind + ":" + val) : (c.kind || JSON.stringify(c));
        }).join(" | ");
        card.appendChild(mk("div", { class: "mono", style: "font-size:11px;color:var(--ink-muted);" }, "Validação: " + critStr));
      }
      const ver = verMap[st.step_id];
      if (ver) {
        const vLine = mk("div", { class: statusClass(ver.status), style: "font-size:12px;" },
          "Verificação [" + String(ver.status).toUpperCase() + "]: " + (ver.summary || "")
        );
        card.appendChild(vLine);
      }
      const errAct = actList.slice().reverse().find((a) => a.step_id === st.step_id && a.error);
      if (errAct && errAct.error) {
        card.appendChild(mk("div", { class: "status-txt st-err", style: "font-size:12px;" }, "Erro: " + errAct.error));
      }
      list.appendChild(card);
    });
  }

  async function refreshActiveChatTask() {
    if (!activeTaskId) return;
    const t = await api("/api/studio/tasks/" + encodeURIComponent(activeTaskId));
    renderPlanOrTask(t.plan, t);
  }

  async function decideApproval(approvalId, approved, decidedBy) {
    try {
      const res = await api("/api/studio/approvals/" + encodeURIComponent(approvalId) + "/decide", {
        method: "POST",
        body: { approved: !!approved, decided_by: (decidedBy || "operador_humano").trim(), resume: true }
      });
      showToast(approved ? "Aprovação confirmada; tarefa retomada." : "Operação rejeitada com segurança.");
      if (res.task) {
        activeTaskId = res.task.task_id;
        renderPlanOrTask(res.task.plan, res.task);
      }
      await loadDashboard(true);
    } catch (err) {
      showToast("Erro na aprovação: " + err.message);
    }
  }

  async function loadMonitor(sessionId) {
    const q = sessionId ? ("?session_id=" + encodeURIComponent(sessionId)) : "";
    const m = await api("/api/studio/monitor" + q);
    const sel = $("mon-session-select");
    clearNode(sel);
    (m.windows || []).forEach((w) => {
      const opt = mk("option", { value: w.session_id }, w.app_name + " — " + w.title);
      if (m.snapshot && m.snapshot.session_id === w.session_id) opt.selected = true;
      sel.appendChild(opt);
    });

    const snap = m.snapshot || {};
    $("mon-win-meta").textContent = (snap.app_name || "—") + " · " + (snap.window_title || "—") + (snap.is_responding !== false ? " (Responsiva)" : " (Não responsiva)");
    $("mon-hash").textContent = "hash:" + (snap.state_hash || "—");
    $("btn-inject-dialog").style.display = (m.backend === "virtual_sandbox") ? "inline-flex" : "none";

    // Parse sanitized server SVG safely via DOMParser (image/svg+xml)
    const stage = $("mon-svg-stage");
    clearNode(stage);
    if (m.preview_svg) {
      const parser = new DOMParser();
      const doc = parser.parseFromString(m.preview_svg, "image/svg+xml");
      const svgEl = doc.documentElement;
      if (svgEl && svgEl.tagName.toLowerCase() === "svg") {
        stage.appendChild(document.importNode(svgEl, true));
      }
    }

    const els = snap.elements || [];
    $("nav-elements-count").textContent = String(els.length);
    $("mon-el-summary").textContent = els.length + " elemento(s) identificado(s) · Backend: " + (m.backend || "—");
    const tbody = $("mon-elements-tbody");
    clearNode(tbody);
    if (!els.length) {
      const tr = mk("tr");
      tr.appendChild(mk("td", { colspan: "4", class: "empty-state" }, "Nenhum elemento acessível."));
      tbody.appendChild(tr);
    } else {
      els.forEach((el) => {
        const tr = mk("tr");
        const nameCell = mk("td");
        nameCell.appendChild(mk("div", { style: "font-weight:500;" }, el.name || el.element_id));
        if (el.automation_id) nameCell.appendChild(mk("div", { class: "mono", style: "font-size:11px;color:var(--ink-muted);" }, el.automation_id));
        tr.appendChild(nameCell);
        tr.appendChild(mk("td", { class: "mono" }, el.control_type));
        tr.appendChild(mk("td", { class: "mono", style: "font-size:11px;" }, "[" + (el.rect || []).join(",") + "]"));
        tr.appendChild(mk("td", { class: "mono" }, Math.round((el.confidence || 0) * 100) + "%"));
        tbody.appendChild(tr);
      });
    }
  }

  async function loadTasks() {
    const data = await api("/api/studio/tasks");
    const tasks = data.tasks || [];
    $("nav-tasks-count").textContent = String(tasks.length);
    const tbody = $("tasks-tbody");
    clearNode(tbody);
    if (!tasks.length) {
      const tr = mk("tr");
      tr.appendChild(mk("td", { colspan: "6", class: "empty-state" }, "Nenhuma tarefa registrada."));
      tbody.appendChild(tr);
      return;
    }
    tasks.forEach((t) => {
      const tr = mk("tr", { class: "clickable" });
      tr.appendChild(mk("td", { class: "mono", style: "font-size:12px;" }, t.task_id));
      tr.appendChild(mk("td", null, (t.request || "").slice(0, 72)));
      tr.appendChild(mk("td", { class: statusClass(t.status) }, String(t.status || "").toUpperCase()));
      tr.appendChild(mk("td", { class: "mono" }, (t.duration_s || 0) + "s"));
      tr.appendChild(mk("td", { class: "mono" }, String((t.actions || []).length)));
      tr.appendChild(mk("td", { class: "mono" }, String((t.recoveries || []).length)));
      tr.addEventListener("click", () => inspectTask(t.task_id));
      tbody.appendChild(tr);
    });
    if (selectedTaskId) {
      const found = tasks.find((x) => x.task_id === selectedTaskId);
      if (found) await inspectTask(selectedTaskId);
    } else if (tasks.length) {
      await inspectTask(tasks[0].task_id);
    }
  }

  async function inspectTask(taskId) {
    selectedTaskId = taskId;
    const t = await api("/api/studio/tasks/" + encodeURIComponent(taskId));
    const diag = await api("/api/studio/tasks/" + encodeURIComponent(taskId) + "/diagnose");
    $("td-title").textContent = "Tarefa " + t.task_id + " — " + String(t.status || "").toUpperCase();
    $("td-sub").textContent = (t.request || "") + " (" + (t.summary || "") + ")";
    $("btn-td-export").style.display = "inline-flex";
    const cancelBtn = $("btn-td-cancel");
    cancelBtn.style.display = ["running", "awaiting_approval", "planning"].includes(String(t.status || "").toLowerCase()) ? "inline-flex" : "none";

    const body = $("td-body");
    clearNode(body);

    if (diag && diag.root_cause && diag.failure_category && diag.failure_category !== "none") {
      const box = mk("div", { class: "alert-box", style: "margin-bottom:14px;" });
      box.appendChild(mk("strong", null, "Diagnóstico Forense (" + diag.failure_category + "): " + diag.root_cause));
      const recs = Array.isArray(diag.recommendations) && diag.recommendations.length ? diag.recommendations.join(" ") : "—";
      box.appendChild(mk("div", null, "Recomendação: " + recs));
      body.appendChild(box);
    }

    const steps = (t.plan && t.plan.steps) ? t.plan.steps : [];
    const verMap = t.step_verifications || {};
    const actList = t.actions || [];
    const wrap = mk("div", { style: "display:flex;flex-direction:column;gap:8px;" });
    steps.forEach((s) => {
      const sc = mk("div", { class: "step-card" });
      const top = mk("div", { class: "row-between" });
      const stepActs = actList.filter((a) => a.step_id === s.step_id);
      top.appendChild(mk("strong", null, s.step_id + " — " + s.title));
      top.appendChild(mk("span", { class: statusClass(s.status) }, String(s.status).toUpperCase() + " (tentativas: " + stepActs.length + ")"));
      sc.appendChild(top);
      const ver = verMap[s.step_id];
      if (ver) {
        sc.appendChild(mk("div", { style: "font-size:12px;color:var(--ink-secondary);" },
          "Verificação [" + String(ver.status).toUpperCase() + "]: " + ver.summary
        ));
        (ver.evidences || []).forEach((ev) => {
          sc.appendChild(mk("div", { class: "mono", style: "font-size:11px;color:var(--ink-muted);" }, "• [" + ev.kind + "] " + ev.summary));
        });
      }
      const errAct = stepActs.slice().reverse().find((a) => a.error);
      if (errAct && errAct.error) sc.appendChild(mk("div", { class: "status-txt st-err", style: "font-size:12px;" }, "Erro: " + errAct.error));
      wrap.appendChild(sc);
    });
    body.appendChild(wrap);
  }

  async function loadSettings() {
    const [cfg, plugs, audit] = await Promise.all([
      api("/api/studio/settings"),
      api("/api/studio/plugins"),
      api("/api/studio/audit?limit=30")
    ]);
    const ai = cfg.ai || {};
    $("cfg-provider").value = ai.provider || "none";
    $("cfg-model").value = ai.model || "";
    $("cfg-baseurl").value = ai.base_url || "";
    $("cfg-apikey").value = "";
    $("cfg-apikey-status").textContent = ai.api_key_configured ? "configurada" : "não configurada";
    const rm = cfg.role_models || {};
    $("cfg-role-plan").value = rm.planning_model || "";
    $("cfg-role-vis").value = rm.vision_model || "";
    $("cfg-role-exec").value = rm.execution_model || "";
    $("cfg-role-val").value = rm.validation_model || "";

    $("cfg-secmode").value = cfg.security_mode || "interactive";
    $("cfg-ocr-timeout").value = String(cfg.ocr_timeout_s || 15);
    const lim = cfg.execution_limits || {};
    $("cfg-max-steps").value = String(lim.max_steps || 40);
    $("cfg-max-retries").value = String(lim.max_retries_per_step || 3);
    $("cfg-req-approval").checked = !!cfg.require_approval_for_critical;
    $("cfg-redact-pw").checked = !!cfg.redact_passwords_in_images;
    $("cfg-mem-enabled").checked = !!(cfg.memory && cfg.memory.enabled);

    // Memory stats
    const ms = cfg.memory || {};
    $("cfg-mem-path").textContent = "SQLite: " + (ms.db_path || "—");
    const mDiv = $("cfg-mem-stats");
    clearNode(mDiv);
    const fmtPairs = (obj) => {
      const entries = Object.entries(obj || {});
      return entries.length ? entries.map(([k, v]) => k + ": " + v).join(" · ") : "nenhum";
    };
    mDiv.appendChild(mk("div", { class: "mono" }, "Total de registros ativos: " + (ms.total_entries || 0)));
    mDiv.appendChild(mk("div", { style: "margin-top:8px;" }, "Por tipo: " + fmtPairs(ms.by_kind)));
    mDiv.appendChild(mk("div", { style: "margin-top:4px;" }, "Por aplicação: " + fmtPairs(ms.by_app)));

    // Plugins table
    const pt = $("cfg-plugins-tbody");
    clearNode(pt);
    (plugs.plugins || []).forEach((pl) => {
      const tr = mk("tr");
      const nameTd = mk("td");
      nameTd.appendChild(mk("div", { style: "font-weight:600;" }, pl.name + " v" + pl.version));
      nameTd.appendChild(mk("div", { style: "font-size:11px;color:var(--ink-muted);" }, pl.description || ""));
      tr.appendChild(nameTd);
      tr.appendChild(mk("td", { class: "mono", style: "font-size:11px;" }, (pl.permissions || []).join(", ")));
      tr.appendChild(mk("td", { class: "mono" }, String(pl.execution_count || 0)));
      const btnTd = mk("td");
      const toggle = mk("button", { class: "btn btn-sm " + (pl.enabled ? "btn-ok" : ""), type: "button" }, pl.enabled ? "Ativo" : "Inativo");
      toggle.addEventListener("click", async () => {
        try {
          await api("/api/studio/plugins/" + encodeURIComponent(pl.name) + "/toggle", {
            method: "POST",
            body: { enabled: !pl.enabled }
          });
          showToast("Plugin " + pl.name + (pl.enabled ? " desativado." : " ativado."));
          await loadSettings();
        } catch (err) {
          showToast("Erro: " + err.message);
        }
      });
      btnTd.appendChild(toggle);
      tr.appendChild(btnTd);
      pt.appendChild(tr);
    });

    // Audit table
    const at = $("cfg-audit-tbody");
    clearNode(at);
    const logs = (audit.events || []).slice().reverse();
    if (!logs.length) {
      const tr = mk("tr");
      tr.appendChild(mk("td", { colspan: "5", class: "empty-state" }, "Sem eventos registrados."));
      at.appendChild(tr);
    } else {
      logs.forEach((ev) => {
        const tr = mk("tr");
        const dtObj = typeof ev.epoch === "number" ? new Date(ev.epoch * 1000) : (ev.ts ? new Date(ev.ts) : null);
        const dt = (dtObj && !Number.isNaN(dtObj.getTime())) ? dtObj.toLocaleTimeString() : "—";
        const stVal = String(ev.status || "ok");
        tr.appendChild(mk("td", { class: "mono", style: "font-size:11px;" }, dt));
        tr.appendChild(mk("td", { class: statusClass(stVal) }, stVal.toUpperCase()));
        tr.appendChild(mk("td", { class: "mono", style: "font-size:12px;" }, ev.actor || "—"));
        const evtName = ev.category ? (ev.category + "." + (ev.action || "")) : (ev.action || "—");
        tr.appendChild(mk("td", { class: "mono", style: "font-size:12px;" }, evtName));
        tr.appendChild(mk("td", { class: "mono", style: "font-size:11px;color:var(--ink-secondary);" }, JSON.stringify(ev.details || {}).slice(0, 140)));
        at.appendChild(tr);
      });
    }
  }

  // Event bindings
  document.querySelectorAll(".nav-btn").forEach((b) => {
    b.addEventListener("click", () => switchView(b.dataset.view));
  });
  $("btn-global-refresh").addEventListener("click", refreshCurrentView);
  $("btn-jump-monitor").addEventListener("click", () => switchView("monitor"));
  $("btn-jump-tasks").addEventListener("click", () => switchView("tasks"));

  document.querySelectorAll(".example-btn").forEach((b) => {
    b.addEventListener("click", () => { $("chat-goal-input").value = b.dataset.goal || ""; });
  });

  $("btn-plan-only").addEventListener("click", async () => {
    const goal = $("chat-goal-input").value.trim();
    if (!goal) { showToast("Informe uma instrução primeiro."); return; }
    try {
      const res = await api("/api/studio/plan", { method: "POST", body: { goal } });
      activeTaskId = null;
      renderPlanOrTask(res.plan, null);
      showToast("Plano estruturado gerado (" + res.plan.steps.length + " etapas).");
    } catch (err) {
      showToast("Erro ao planejar: " + err.message);
    }
  });

  $("btn-run-task").addEventListener("click", async () => {
    const goal = $("chat-goal-input").value.trim();
    if (!goal) { showToast("Informe uma instrução primeiro."); return; }
    try {
      const res = await api("/api/studio/run", { method: "POST", body: { goal } });
      activeTaskId = res.task.task_id;
      renderPlanOrTask(res.task.plan, res.task);
      showToast("Tarefa " + res.task.task_id + ": " + String(res.task.status).toUpperCase());
      await loadDashboard(true);
    } catch (err) {
      showToast("Erro ao executar: " + err.message);
    }
  });

  $("btn-cancel-active").addEventListener("click", async () => {
    if (!activeTaskId) return;
    try {
      await api("/api/studio/tasks/" + encodeURIComponent(activeTaskId) + "/cancel", { method: "POST", body: { reason: "Cancelado via Studio" } });
      showToast("Tarefa cancelada.");
      await refreshActiveChatTask();
      await loadDashboard(true);
    } catch (err) {
      showToast("Erro ao cancelar: " + err.message);
    }
  });

  $("btn-mon-refresh").addEventListener("click", () => loadMonitor($("mon-session-select").value));
  $("mon-session-select").addEventListener("change", () => loadMonitor($("mon-session-select").value));
  $("btn-spawn-notepad").addEventListener("click", async () => {
    try {
      const r = await api("/api/studio/monitor/spawn", { method: "POST", body: { app: "notepad" } });
      showToast("Bloco de Notas aberto no sandbox.");
      await loadMonitor(r.session_id);
    } catch (err) { showToast("Erro: " + err.message); }
  });
  $("btn-spawn-calc").addEventListener("click", async () => {
    try {
      const r = await api("/api/studio/monitor/spawn", { method: "POST", body: { app: "calc" } });
      showToast("Calculadora aberta no sandbox.");
      await loadMonitor(r.session_id);
    } catch (err) { showToast("Erro: " + err.message); }
  });
  $("btn-inject-dialog").addEventListener("click", async () => {
    try {
      const sid = $("mon-session-select").value || undefined;
      await api("/api/studio/monitor/inject-failure", {
        method: "POST",
        body: { session_id: sid, unexpected_dialog: "Atualizacao de sistema disponivel" }
      });
      showToast("Diálogo inesperado injetado no sandbox para teste de autorrecuperação.");
      await loadMonitor(sid);
    } catch (err) { showToast("Erro: " + err.message); }
  });

  $("btn-tasks-refresh").addEventListener("click", loadTasks);
  $("btn-td-export").addEventListener("click", async () => {
    if (!selectedTaskId) return;
    try {
      const report = await api("/api/studio/tasks/" + encodeURIComponent(selectedTaskId) + "/export");
      const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = selectedTaskId + "_report.json";
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      showToast("Relatório forense exportado: " + selectedTaskId + "_report.json");
    } catch (err) { showToast("Erro ao exportar: " + err.message); }
  });
  $("btn-td-cancel").addEventListener("click", async () => {
    if (!selectedTaskId) return;
    try {
      await api("/api/studio/tasks/" + encodeURIComponent(selectedTaskId) + "/cancel", { method: "POST", body: { reason: "Cancelado via Gerenciador de Tarefas" } });
      showToast("Tarefa cancelada.");
      await loadTasks();
    } catch (err) { showToast("Erro: " + err.message); }
  });

  $("btn-save-ai").addEventListener("click", async () => {
    try {
      const body = {
        ai: {
          provider: $("cfg-provider").value,
          model: $("cfg-model").value.trim(),
          base_url: $("cfg-baseurl").value.trim()
        },
        role_models: {
          planning_model: $("cfg-role-plan").value.trim(),
          vision_model: $("cfg-role-vis").value.trim(),
          execution_model: $("cfg-role-exec").value.trim(),
          validation_model: $("cfg-role-val").value.trim()
        }
      };
      const key = $("cfg-apikey").value.trim();
      if (key) body.ai.api_key = key;
      await api("/api/studio/settings", { method: "POST", body });
      showToast("Configuração de IA atualizada.");
      await loadSettings();
      await loadDashboard(true);
    } catch (err) { showToast("Erro: " + err.message); }
  });

  $("btn-save-sec").addEventListener("click", async () => {
    try {
      await api("/api/studio/settings", {
        method: "POST",
        body: {
          security_mode: $("cfg-secmode").value,
          ocr_timeout_s: Number($("cfg-ocr-timeout").value || 15),
          require_approval_for_critical: $("cfg-req-approval").checked,
          redact_passwords_in_images: $("cfg-redact-pw").checked,
          memory_enabled: $("cfg-mem-enabled").checked,
          execution_limits: {
            max_steps: Number($("cfg-max-steps").value || 40),
            max_retries_per_step: Number($("cfg-max-retries").value || 3)
          }
        }
      });
      showToast("Configurações de segurança e limites salvas.");
      await loadSettings();
      await loadDashboard(true);
    } catch (err) { showToast("Erro: " + err.message); }
  });

  $("btn-clear-memory").addEventListener("click", async () => {
    try {
      const r = await api("/api/studio/memory/clear", { method: "POST", body: {} });
      showToast("Memória limpa (" + (r.deleted || 0) + " registros removidos).");
      await loadSettings();
      await loadDashboard(true);
    } catch (err) { showToast("Erro: " + err.message); }
  });

  $("btn-audit-refresh").addEventListener("click", loadSettings);

  // Initial load
  loadDashboard();
})();
</script>
</body>
</html>
"""
