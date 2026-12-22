# -*- coding: utf-8 -*-
"""MCP Tool Registry: categorizes all 37 existing tools + 7 autonomous v2.0 tools, contextual filtering, risk metadata, and auditing."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from win_gui_agent.core.contracts import OperationClass
from win_gui_agent.core.observability import AuditLogger
from win_gui_agent.errors import InvalidArgumentError, PolicyDeniedError
from win_gui_agent.security import SecurityMode, SecurityPolicy


@dataclass(frozen=True)
class ToolMetadata:
    """Metadata attached to every MCP tool for risk classification, contextual filtering, and timeout governance."""

    name: str
    category: str  # "session" | "perception" | "interaction" | "verification" | "audit" | "database" | "autonomous" | "utility"
    operation_class: OperationClass
    default_timeout_s: float = 30.0
    keywords: tuple[str, ...] = ()
    description: str = ""
    autonomous: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "operation_class": str(self.operation_class),
            "default_timeout_s": self.default_timeout_s,
            "keywords": list(self.keywords),
            "description": self.description,
            "autonomous": self.autonomous,
        }


# Complete catalog of all 37 preserved WinGuiAgent v1.0 MCP tools
LEGACY_TOOL_CATALOG: tuple[ToolMetadata, ...] = (
    ToolMetadata("gui_start", "session", OperationClass.REVERSIBLE_INTERACTION, 45.0, ("abrir", "iniciar", "launch", "start", "app", "exe", "notepad", "programa")),
    ToolMetadata("gui_attach", "session", OperationClass.READ, 20.0, ("anexar", "attach", "pid", "janela", "processo")),
    ToolMetadata("gui_sessions", "session", OperationClass.READ, 10.0, ("sessao", "sessions", "listar", "ativos")),
    ToolMetadata("gui_diff_sessions", "verification", OperationClass.READ, 20.0, ("diff", "comparar", "visual", "sessoes")),
    ToolMetadata("gui_compare_builds", "verification", OperationClass.READ, 60.0, ("build", "regressao", "comparar", "ab")),
    ToolMetadata("gui_windows", "perception", OperationClass.READ, 10.0, ("janelas", "windows", "listar", "ativas")),
    ToolMetadata("gui_inspect", "perception", OperationClass.READ, 15.0, ("inspecionar", "arvore", "elementos", "uia", "inspect", "controles")),
    ToolMetadata("gui_screenshot", "perception", OperationClass.READ, 15.0, ("tela", "screenshot", "captura", "imagem", "print")),
    ToolMetadata("gui_crop", "perception", OperationClass.READ, 15.0, ("recorte", "crop", "regiao", "zoom")),
    ToolMetadata("gui_lint", "audit", OperationClass.READ, 20.0, ("lint", "layout", "sobreposicao", "corte")),
    ToolMetadata("gui_responsive_audit", "audit", OperationClass.REVERSIBLE_INTERACTION, 30.0, ("responsivo", "resize", "resolucao")),
    ToolMetadata("gui_a11y_audit", "audit", OperationClass.REVERSIBLE_INTERACTION, 30.0, ("acessibilidade", "a11y", "teclado", "tab")),
    ToolMetadata("gui_perf", "audit", OperationClass.READ, 10.0, ("performance", "ram", "cpu", "gdi", "handles")),
    ToolMetadata("gui_approve_baseline", "verification", OperationClass.WRITE, 15.0, ("baseline", "aprovar", "referencia")),
    ToolMetadata("gui_click", "interaction", OperationClass.REVERSIBLE_INTERACTION, 20.0, ("clicar", "click", "botao", "button", "selecionar")),
    ToolMetadata("gui_hover", "interaction", OperationClass.REVERSIBLE_INTERACTION, 15.0, ("hover", "mouse", "tooltip")),
    ToolMetadata("gui_type", "interaction", OperationClass.REVERSIBLE_INTERACTION, 20.0, ("digitar", "escrever", "type", "texto", "campo", "preencher")),
    ToolMetadata("gui_key", "interaction", OperationClass.REVERSIBLE_INTERACTION, 15.0, ("tecla", "atalho", "hotkey", "enter", "ctrl", "key")),
    ToolMetadata("gui_scroll", "interaction", OperationClass.REVERSIBLE_INTERACTION, 15.0, ("rolar", "scroll", "lista", "pagina")),
    ToolMetadata("gui_drag", "interaction", OperationClass.REVERSIBLE_INTERACTION, 20.0, ("arrastar", "drag", "drop")),
    ToolMetadata("gui_window", "interaction", OperationClass.REVERSIBLE_INTERACTION, 15.0, ("janela", "minimizar", "maximizar", "focar", "mover", "fechar")),
    ToolMetadata("gui_menu", "interaction", OperationClass.REVERSIBLE_INTERACTION, 20.0, ("menu", "arquivo", "salvar", "editar")),
    ToolMetadata("gui_select_option", "interaction", OperationClass.REVERSIBLE_INTERACTION, 20.0, ("combo", "dropdown", "opcao", "selecionar")),
    ToolMetadata("gui_set_checkbox", "interaction", OperationClass.REVERSIBLE_INTERACTION, 15.0, ("checkbox", "marcar", "desmarcar")),
    ToolMetadata("gui_read_table", "perception", OperationClass.READ, 20.0, ("tabela", "grid", "table", "linhas", "colunas")),
    ToolMetadata("gui_file_dialog", "interaction", OperationClass.WRITE, 25.0, ("arquivo", "salvar", "abrir", "dialogo", "file", "caminho")),
    ToolMetadata("gui_clipboard", "interaction", OperationClass.REVERSIBLE_INTERACTION, 10.0, ("clipboard", "copiar", "colar", "area de transferencia")),
    ToolMetadata("gui_ocr", "perception", OperationClass.READ, 25.0, ("ocr", "texto", "ler", "reconhecer")),
    ToolMetadata("gui_find_image", "perception", OperationClass.READ, 20.0, ("icone", "template", "imagem", "encontrar")),
    ToolMetadata("gui_diff", "verification", OperationClass.READ, 20.0, ("diff", "comparar", "baseline", "visual")),
    ToolMetadata("gui_wait", "verification", OperationClass.READ, 30.0, ("esperar", "aguardar", "wait", "condicao")),
    ToolMetadata("gui_assert", "verification", OperationClass.READ, 25.0, ("validar", "verificar", "assert", "confirmar")),
    ToolMetadata("gui_crash_check", "verification", OperationClass.READ, 10.0, ("crash", "erro", "travamento", "madexcept")),
    ToolMetadata("gui_query", "database", OperationClass.WRITE, 25.0, ("sql", "banco", "query", "sqlite", "firebird", "tabela")),
    ToolMetadata("gui_export_scenario", "utility", OperationClass.WRITE, 15.0, ("exportar", "cenario", "json", "gravar")),
    ToolMetadata("gui_prune", "utility", OperationClass.DESTRUCTIVE, 20.0, ("limpar", "prune", "remover", "artefatos")),
    ToolMetadata("gui_stop", "session", OperationClass.REVERSIBLE_INTERACTION, 20.0, ("fechar", "parar", "stop", "encerrar")),
)

# 7 Autonomous v2.0 platform MCP tools (opt-in on tools/list so legacy len(TOOLS)==37 stays 100% compatible)
AUTONOMOUS_TOOLS: list[dict[str, Any]] = [
    {
        "name": "agent_plan",
        "description": "Generate a structured, validated, risk-classified TaskPlan from a natural-language goal without executing actions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "Natural-language task goal."},
                "session": {"type": "string", "description": "Optional active session ID."},
            },
            "required": ["goal"],
        },
    },
    {
        "name": "agent_run",
        "description": "Execute a natural-language task autonomously with observation, verification, recovery, and mandatory human approvals for critical operations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "Natural-language task goal."},
                "session": {"type": "string", "description": "Optional active session ID."},
            },
            "required": ["goal"],
        },
    },
    {
        "name": "agent_status",
        "description": "Retrieve execution status, verified evidences, pending approvals, and failure diagnostics for an autonomous task.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Task ID to inspect (omit to list recent tasks)."},
            },
        },
    },
    {
        "name": "agent_approve",
        "description": "Submit an explicit human approval or rejection decision for a paused critical operation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "approval_id": {"type": "string"},
                "approved": {"type": "boolean"},
                "decided_by": {"type": "string", "description": "Human operator identifier (AI/model actors rejected)."},
                "comment": {"type": "string"},
                "resume": {"type": "boolean", "default": True},
            },
            "required": ["approval_id", "approved", "decided_by"],
        },
    },
    {
        "name": "agent_cancel",
        "description": "Cancel a running or paused autonomous task safely.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "reason": {"type": "string"},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "memory_search",
        "description": "Search controlled Smart Memory for validated strategies, known UI elements, or past episodes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "app_name": {"type": "string"},
                "limit": {"type": "integer", "default": 5},
            },
            "required": ["query"],
        },
    },
    {
        "name": "plugins_list",
        "description": "List installed WinGuiAgent plugins, permissions, trust level, and enabled status.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

AUTONOMOUS_TOOL_CATALOG: tuple[ToolMetadata, ...] = (
    ToolMetadata("agent_plan", "autonomous", OperationClass.READ, 45.0, ("planejar", "plan", "objetivo", "etapas"), autonomous=True),
    ToolMetadata("agent_run", "autonomous", OperationClass.REVERSIBLE_INTERACTION, 300.0, ("executar", "automatizar", "run", "tarefa", "agente"), autonomous=True),
    ToolMetadata("agent_status", "autonomous", OperationClass.READ, 10.0, ("status", "progresso", "diagnostico", "evidencia"), autonomous=True),
    ToolMetadata("agent_approve", "autonomous", OperationClass.ADMINISTRATIVE, 30.0, ("aprovar", "approve", "rejeitar", "humano"), autonomous=True),
    ToolMetadata("agent_cancel", "autonomous", OperationClass.REVERSIBLE_INTERACTION, 10.0, ("cancelar", "cancel", "interromper"), autonomous=True),
    ToolMetadata("memory_search", "autonomous", OperationClass.READ, 10.0, ("memoria", "memory", "historico", "estrategia"), autonomous=True),
    ToolMetadata("plugins_list", "autonomous", OperationClass.READ, 10.0, ("plugins", "extensoes", "modulos"), autonomous=True),
)


class McpToolRegistry:
    """Organizes MCP tools with contextual task filtering, risk classification, and audit hooks."""

    def __init__(self, *, audit_logger: AuditLogger | None = None) -> None:
        self._meta: dict[str, ToolMetadata] = {m.name: m for m in (*LEGACY_TOOL_CATALOG, *AUTONOMOUS_TOOL_CATALOG)}
        self.audit_logger = audit_logger or AuditLogger()

    def get_metadata(self, tool_name: str) -> ToolMetadata | None:
        return self._meta.get(tool_name)

    def list_legacy_names(self) -> list[str]:
        return [m.name for m in LEGACY_TOOL_CATALOG]

    def list_autonomous_names(self) -> list[str]:
        return [m.name for m in AUTONOMOUS_TOOL_CATALOG]

    def select_tools_for_task(
        self,
        goal: str,
        *,
        all_schemas: list[dict[str, Any]] | None = None,
        max_tools: int = 12,
        include_autonomous: bool = True,
    ) -> list[dict[str, Any]]:
        """Filter the full tool catalog down to only the most relevant tools for a given task goal.

        Avoids bloating small/frontier model contexts with dozens of irrelevant tool definitions.
        """
        schema_map: dict[str, dict[str, Any]] = {}
        for item in all_schemas or []:
            schema_map[str(item["name"])] = item
        if include_autonomous:
            for item in AUTONOMOUS_TOOLS:
                schema_map.setdefault(str(item["name"]), item)

        low = (goal or "").strip().lower()
        tokens = set(low.split())
        always_core = {"gui_inspect", "gui_click", "gui_type", "gui_wait", "gui_assert"}
        scored: list[tuple[float, str]] = []

        for name, meta in self._meta.items():
            if meta.autonomous and not include_autonomous:
                continue
            if all_schemas is not None and name not in schema_map:
                continue
            score = 0.25 if name in always_core else 0.0
            for kw in meta.keywords:
                if kw in low:
                    score += 1.5
                elif kw in tokens:
                    score += 1.0
            if meta.category in low:
                score += 1.0
            if score > 0.0:
                scored.append((score, name))

        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        chosen_names = [name for _, name in scored[: max(1, int(max_tools))]]
        out: list[dict[str, Any]] = []
        for name in chosen_names:
            if name in schema_map:
                out.append(schema_map[name])
            else:
                out.append(self._meta[name].to_dict())
        return out

    def check_and_audit(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        policy: SecurityPolicy | None = None,
    ) -> ToolMetadata:
        meta = self._meta.get(tool_name)
        if meta is None:
            raise InvalidArgumentError(f"Ferramenta MCP desconhecida: {tool_name!r}")
        if policy is not None and policy.mode == SecurityMode.READ_ONLY:
            if meta.operation_class != OperationClass.READ:
                raise PolicyDeniedError(
                    f"Ferramenta MCP '{tool_name}' ({meta.operation_class}) bloqueada no modo read_only.",
                    details={"tool": tool_name, "operation_class": str(meta.operation_class)},
                )
        self.audit_logger.record(
            "mcp",
            "mcp_tool_call",
            actor="mcp_registry",
            details={
                "tool": tool_name,
                "category": meta.category,
                "operation_class": str(meta.operation_class),
                "arg_keys": sorted(str(k) for k in arguments.keys()),
            },
        )
        return meta
