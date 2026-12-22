# -*- coding: utf-8 -*-
"""Real execution dispatcher for the 7 opt-in autonomous MCP tools (agent_*, memory_search, plugins_list)."""
from __future__ import annotations

from typing import Any

from win_gui_agent.errors import InvalidArgumentError
from win_gui_agent.mcp_registry import AUTONOMOUS_TOOLS, McpToolRegistry
from win_gui_agent.platform import WinGuiPlatform
from win_gui_agent.security import SecurityPolicy

_AUTONOMOUS_BY_NAME: dict[str, dict[str, Any]] = {t["name"]: t for t in AUTONOMOUS_TOOLS}


def is_autonomous_tool(name: str) -> bool:
    return name in _AUTONOMOUS_BY_NAME


def _validate_required(tool_def: dict[str, Any], args: dict[str, Any]) -> None:
    schema = tool_def.get("inputSchema") or {}
    required = schema.get("required") or []
    missing = [k for k in required if k not in args or args[k] is None or (isinstance(args[k], str) and not args[k].strip())]
    if missing:
        raise InvalidArgumentError(
            f"Argumento(s) obrigatorio(s) ausente(s) em '{tool_def['name']}': {', '.join(missing)}.",
            details={"tool": tool_def["name"], "missing": missing},
        )


class AutonomousMcpDispatcher:
    """Routes the 7 autonomous v2.0 MCP tools to a live WinGuiPlatform instance with policy & audit enforcement."""

    def __init__(
        self,
        platform: WinGuiPlatform | None = None,
        *,
        registry: McpToolRegistry | None = None,
        policy: SecurityPolicy | None = None,
    ) -> None:
        self._owns_platform = platform is None
        self.platform = platform or WinGuiPlatform()
        self.registry = registry or self.platform.mcp_registry
        self._explicit_policy = policy

    def dispatch(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        tool_def = _AUTONOMOUS_BY_NAME.get(name)
        if tool_def is None:
            raise InvalidArgumentError(f"Ferramenta MCP autonoma desconhecida: {name!r}", details={"tool": name})
        args = dict(arguments or {})
        _validate_required(tool_def, args)
        eff_policy = self._explicit_policy or self.platform.security_policy
        self.registry.check_and_audit(name, args, policy=eff_policy)

        if name == "agent_plan":
            goal = str(args["goal"]).strip()
            sess = str(args.get("session") or "").strip() or None
            plan = self.platform.orchestrator.plan_task(goal, session_id=sess)
            return {"ok": True, "plan": plan.to_dict()}

        if name == "agent_run":
            goal = str(args["goal"]).strip()
            sess = str(args.get("session") or "").strip() or None
            task = self.platform.orchestrator.start_task(goal, session_id=sess, background=False)
            return {"ok": True, "task": task.to_dict()}

        if name == "agent_status":
            tid = str(args.get("task_id") or "").strip()
            if tid:
                task = self.platform.orchestrator.get_task(tid)
                if task is None:
                    raise InvalidArgumentError(f"Tarefa nao encontrada: {tid!r}", details={"task_id": tid})
                return {
                    "ok": True,
                    "task": task.to_dict(),
                    "diagnostics": self.platform.orchestrator.diagnose_task(tid),
                }
            recent = [t.to_dict() for t in self.platform.orchestrator.list_tasks(limit=20)]
            return {"ok": True, "tasks": recent, "count": len(recent)}

        if name == "agent_approve":
            aid = str(args["approval_id"]).strip()
            approved = bool(args["approved"])
            decided_by = str(args["decided_by"]).strip()
            comment = str(args.get("comment") or "")
            resume = bool(args.get("resume", True))
            decision, task = self.platform.orchestrator.decide_approval(
                aid,
                approved=approved,
                decided_by=decided_by,
                comment=comment,
                resume=resume,
            )
            return {
                "ok": True,
                "decision": decision.to_dict(),
                "task": task.to_dict() if task is not None else None,
            }

        if name == "agent_cancel":
            tid = str(args["task_id"]).strip()
            reason = str(args.get("reason") or "Cancelado via MCP")
            ok = self.platform.orchestrator.cancel_task(tid, reason=reason)
            return {"ok": ok, "task_id": tid, "reason": reason}

        if name == "memory_search":
            query = str(args["query"]).strip()
            app_name = str(args.get("app_name") or "").strip() or None
            limit = max(1, min(50, int(args.get("limit", 5))))
            entries = [
                e.to_dict()
                for e in self.platform.memory.search_similar(query, app_name=app_name, limit=limit)
            ]
            return {"ok": True, "entries": entries, "count": len(entries), "stats": self.platform.memory.stats()}

        if name == "plugins_list":
            items = self.platform.plugins.list_plugins()
            return {"ok": True, "plugins": items, "count": len(items)}

        raise InvalidArgumentError(f"Handler ausente para ferramenta MCP autonoma: {name!r}")

    def shutdown(self) -> None:
        if self._owns_platform:
            self.platform.shutdown()
