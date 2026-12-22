# -*- coding: utf-8 -*-
"""Unified WinGuiPlatform facade assembling CoreEngine, 5 Engines, 7 Agents, Smart Memory, Plugins, and MCP Registry."""
from __future__ import annotations

import pathlib
import threading
from typing import Any

from win_gui_agent.agents import (
    ExecutionAgent,
    OrchestratorAgent,
    PlanningAgent,
    RecoveryAgent,
    SecurityAgent,
    ValidationAgent,
    VisionAgent,
)
from win_gui_agent.ai import ContextEngineer, ProviderRouter
from win_gui_agent.config import WinGuiSettings
from win_gui_agent.core import CoreEngine, sample_agent_resources
from win_gui_agent.engines import (
    ExecutionEngine,
    GuiBackendAdapter,
    PerceptionEngine,
    ReasoningEngine,
    RecoveryEngine,
    VerificationEngine,
    VirtualDesktopAdapter,
    WindowsSessionAdapter,
)
from win_gui_agent.mcp_registry import McpToolRegistry
from win_gui_agent.memory import SmartMemoryStore
from win_gui_agent.plugins import PluginManager, create_default_plugin_manager
from win_gui_agent.security import ApprovalManager, SecurityMode, SecurityPolicy


class WinGuiPlatform:
    """High-level autonomous automation platform coordinating every v2.0 subsystem."""

    def __init__(
        self,
        settings: WinGuiSettings | None = None,
        *,
        adapter: GuiBackendAdapter | None = None,
        windows_controller: Any | None = None,
        lock_security_policy: bool = False,
        workspace_root: str | pathlib.Path | None = None,
    ) -> None:
        self.settings = settings or WinGuiSettings.load()
        self._config_lock = threading.RLock()

        data_dir = pathlib.Path(self.settings.out_dir) / "core" if self.settings.out_dir else None
        self.core = CoreEngine(settings=self.settings, data_dir=data_dir)
        self.event_bus = self.core.event_bus
        self.audit_logger = self.core.audit_logger
        self.task_tracer = self.core.task_tracer

        self.security_policy = SecurityPolicy.from_mode(
            self.settings.security_mode,
            allowed_write_roots=self.settings.allowed_write_roots,
            allowed_executables=self.settings.allowed_executables,
            redact_passwords_in_images=self.settings.redact_passwords_in_images,
        )
        self.security_policy.require_approval_for_critical = bool(
            self.settings.execution_limits.require_approval_for_critical
        )
        if lock_security_policy:
            self.security_policy.lock()

        self.approval_manager = ApprovalManager()
        self.provider_router = ProviderRouter.from_configs(self.settings.ai, self.settings.role_models)
        self.context_engineer = ContextEngineer()

        if adapter is not None:
            self.adapter: GuiBackendAdapter = adapter
        elif windows_controller is not None:
            self.adapter = WindowsSessionAdapter(windows_controller)
        else:
            ws = workspace_root or (pathlib.Path(self.settings.temp_root) / "sandbox_workspace")
            self.adapter = VirtualDesktopAdapter(workspace_root=ws)

        self.memory = SmartMemoryStore(
            db_path=self.settings.memory.db_path,
            enabled=self.settings.memory.enabled,
            default_ttl_days=self.settings.memory.default_ttl_days,
            max_entries_per_app=self.settings.memory.max_entries_per_app,
            require_precondition_match=self.settings.memory.require_precondition_match,
        )

        # Five Engines
        self.perception = PerceptionEngine(
            self.adapter,
            provider_router=self.provider_router,
            context_engineer=self.context_engineer,
        )
        self.reasoning = ReasoningEngine(
            provider_router=self.provider_router,
            context_engineer=self.context_engineer,
            security_policy=self.security_policy,
        )
        self.execution = ExecutionEngine(
            self.adapter,
            self.perception,
            security_policy=self.security_policy,
            approval_manager=self.approval_manager,
        )
        self.verification = VerificationEngine(self.perception)
        self.recovery = RecoveryEngine(
            self.perception,
            provider_router=self.provider_router,
            context_engineer=self.context_engineer,
        )

        # Seven Specialized Agents
        self.vision_agent = VisionAgent(self.perception, event_bus=self.event_bus, audit_logger=self.audit_logger)
        self.planning_agent = PlanningAgent(
            self.reasoning, memory=self.memory, event_bus=self.event_bus, audit_logger=self.audit_logger
        )
        self.security_agent = SecurityAgent(
            self.security_policy, self.approval_manager, event_bus=self.event_bus, audit_logger=self.audit_logger
        )
        self.execution_agent = ExecutionAgent(self.execution, event_bus=self.event_bus, audit_logger=self.audit_logger)
        self.validation_agent = ValidationAgent(self.verification, event_bus=self.event_bus, audit_logger=self.audit_logger)
        self.recovery_agent = RecoveryAgent(
            self.recovery, memory=self.memory, event_bus=self.event_bus, audit_logger=self.audit_logger
        )

        save_dir = getattr(self.adapter, "workspace_root", None) or self.settings.out_dir or self.settings.temp_root
        self.orchestrator = OrchestratorAgent(
            vision=self.vision_agent,
            planning=self.planning_agent,
            security=self.security_agent,
            execution=self.execution_agent,
            validation=self.validation_agent,
            recovery=self.recovery_agent,
            memory=self.memory,
            provider_router=self.provider_router,
            limits=self.settings.execution_limits,
            event_bus=self.event_bus,
            audit_logger=self.audit_logger,
            task_tracer=self.task_tracer,
            default_save_dir=save_dir,
        )

        # Plugins & MCP Registry
        self.plugins: PluginManager = create_default_plugin_manager(
            context={"workspace_root": str(save_dir)},
            audit_logger=self.audit_logger,
        )
        self.mcp_registry = McpToolRegistry(audit_logger=self.audit_logger)

        self.core.register_component("perception", self.perception)
        self.core.register_component("reasoning", self.reasoning)
        self.core.register_component("execution", self.execution)
        self.core.register_component("verification", self.verification)
        self.core.register_component("recovery", self.recovery)
        self.core.register_component("orchestrator", self.orchestrator)
        self.core.register_component("memory", self.memory)
        self.core.register_component("plugins", self.plugins)
        self.core.start()

    def shutdown(self) -> None:
        self.core.shutdown()

    def get_dashboard_data(self) -> dict[str, Any]:
        tasks = self.orchestrator.list_tasks(limit=50)
        windows = self.adapter.list_windows()
        sessions = self.adapter.list_sessions()
        pending_approvals = [a.to_dict() for a in self.approval_manager.list_pending()]

        counts = {"total": len(tasks), "completed": 0, "partial": 0, "failed": 0, "running": 0, "awaiting_approval": 0, "cancelled": 0}
        for t in tasks:
            st = str(t.status).lower()
            if st in counts:
                counts[st] += 1

        core_st = self.core.status()
        return {
            "status": {"state": "running" if core_st["started"] else "stopped", "uptime_s": core_st["uptime_s"]},
            "backend": self.adapter.backend_name,
            "resources": sample_agent_resources().to_dict(),
            "ai": self.provider_router.summary(),
            "security": {
                "mode": str(self.security_policy.mode),
                "locked": self.security_policy.is_locked,
                "require_approval_for_critical": self.security_policy.require_approval_for_critical,
                "pending_approvals_count": len(pending_approvals),
            },
            "sessions": sessions,
            "detected_apps": windows,
            "task_stats": counts,
            "recent_tasks": [t.to_dict() for t in tasks[:12]],
            "pending_approvals": pending_approvals,
            "memory": self.memory.stats(),
            "plugins_count": len(self.plugins.list_plugins()),
            "mcp_tools_count": len(self.mcp_registry.list_legacy_names()) + len(self.mcp_registry.list_autonomous_names()),
        }

    def get_monitor_data(self, session_id: str | None = None) -> dict[str, Any]:
        snap = self.perception.observe(session_id, force_refresh=True)
        return {
            "backend": self.adapter.backend_name,
            "snapshot": snap.to_dict(),
            "summary": self.perception.analyze_ui_summary(snap),
            "windows": self.adapter.list_windows(),
            "preview_svg": self.adapter.render_preview_svg(session_id),
        }

    def get_safe_settings(self) -> dict[str, Any]:
        with self._config_lock:
            return {
                "security_mode": str(self.security_policy.mode),
                "policy_locked": self.security_policy.is_locked,
                "require_approval_for_critical": self.security_policy.require_approval_for_critical,
                "redact_passwords_in_images": self.security_policy.redact_passwords_in_images,
                "ai": self.settings.ai.to_safe_dict(),
                "role_models": self.settings.role_models.to_dict(),
                "ocr_timeout_s": self.settings.ocr_timeout_s,
                "wgc_timeout_s": self.settings.wgc_timeout_s,
                "memory": self.memory.stats(),
                "execution_limits": {
                    "max_steps": self.settings.execution_limits.max_steps,
                    "max_retries_per_step": self.settings.execution_limits.max_retries_per_step,
                    "max_total_retries": self.settings.execution_limits.max_total_retries,
                    "max_duration_s": self.settings.execution_limits.max_duration_s,
                    "max_tokens": self.settings.execution_limits.max_tokens,
                    "max_cost_usd": self.settings.execution_limits.max_cost_usd,
                    "max_identical_actions": self.settings.execution_limits.max_identical_actions,
                },
            }

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._config_lock:
            if "ai" in updates and isinstance(updates["ai"], dict):
                ai_u = updates["ai"]
                for k in ("provider", "model", "base_url", "timeout_s", "max_tokens", "temperature"):
                    if k in ai_u and ai_u[k] is not None:
                        val = ai_u[k]
                        if k == "provider":
                            val = str(val).strip().lower()
                        elif k in ("timeout_s", "temperature"):
                            val = float(val)
                        elif k == "max_tokens":
                            val = max(64, int(val))
                        else:
                            val = str(val).strip()
                        setattr(self.settings.ai, k, val)
                if isinstance(ai_u.get("api_key"), str) and ai_u["api_key"].strip():
                    self.settings.ai.api_key = ai_u["api_key"].strip()
                if ai_u.get("clear_api_key"):
                    self.settings.ai.api_key = ""

            if "role_models" in updates and isinstance(updates["role_models"], dict):
                rm_u = updates["role_models"]
                for k in (
                    "planning_provider",
                    "planning_model",
                    "vision_provider",
                    "vision_model",
                    "execution_provider",
                    "execution_model",
                    "validation_provider",
                    "validation_model",
                ):
                    if k in rm_u and rm_u[k] is not None:
                        setattr(self.settings.role_models, k, str(rm_u[k]).strip())

            new_router = ProviderRouter.from_configs(self.settings.ai, self.settings.role_models)
            new_router.total_usage = self.provider_router.total_usage
            self.provider_router = new_router
            self.perception.provider_router = new_router
            self.reasoning.provider_router = new_router
            self.recovery.provider_router = new_router
            self.orchestrator.provider_router = new_router

            if "security_mode" in updates and updates["security_mode"]:
                new_mode = SecurityMode(str(updates["security_mode"]).strip().lower())
                self.security_policy.mode = new_mode
                self.settings.security_mode = str(new_mode)
            if "require_approval_for_critical" in updates:
                val = bool(updates["require_approval_for_critical"])
                self.security_policy.require_approval_for_critical = val
                self.settings.execution_limits.require_approval_for_critical = val
            if "redact_passwords_in_images" in updates:
                val = bool(updates["redact_passwords_in_images"])
                self.security_policy.redact_passwords_in_images = val
                self.settings.redact_passwords_in_images = val
            if "ocr_timeout_s" in updates and updates["ocr_timeout_s"] is not None:
                self.settings.ocr_timeout_s = max(1.0, float(updates["ocr_timeout_s"]))
            if "memory_enabled" in updates:
                self.memory.enabled = bool(updates["memory_enabled"])
                self.settings.memory.enabled = bool(updates["memory_enabled"])
            if "execution_limits" in updates and isinstance(updates["execution_limits"], dict):
                lim_u = updates["execution_limits"]
                for k in ("max_steps", "max_retries_per_step", "max_total_retries", "max_tokens", "max_identical_actions"):
                    if k in lim_u and lim_u[k] is not None:
                        setattr(self.settings.execution_limits, k, max(1, int(lim_u[k])))
                for k in ("max_duration_s", "max_cost_usd"):
                    if k in lim_u and lim_u[k] is not None:
                        setattr(self.settings.execution_limits, k, max(0.1, float(lim_u[k])))

            self.audit_logger.record(
                "settings",
                "settings_updated",
                actor="studio_operator",
                details={"keys": sorted(updates.keys()), "provider": self.settings.ai.provider, "security_mode": str(self.security_policy.mode)},
            )
            return self.get_safe_settings()
