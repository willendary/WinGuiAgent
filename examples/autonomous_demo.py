# -*- coding: utf-8 -*-
"""Reproducible end-to-end demonstration of WinGuiAgent v2.0 Autonomous Automation Platform.

Runs purely with Python 3.11 stdlib (no external API keys required) using the explicit
VirtualDesktopAdapter sandbox and real disk file verification.
"""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile

_REPO_ROOT = str(pathlib.Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from win_gui_agent.config import WinGuiSettings
from win_gui_agent.engines.adapter import VirtualDesktopAdapter
from win_gui_agent.platform import WinGuiPlatform


def run_demo() -> dict:
    with tempfile.TemporaryDirectory(prefix="wga_demo_") as tmp:
        root = pathlib.Path(tmp)
        settings = WinGuiSettings.load()
        settings.memory.db_path = str(root / "memory.sqlite3")
        adapter = VirtualDesktopAdapter(workspace_root=root / "desktop")
        plat = WinGuiPlatform(settings=settings, adapter=adapter)
        try:
            # 1. Autonomous Notepad report creation + real disk verification
            t1 = plat.orchestrator.start_task(
                "Abra o Bloco de Notas, escreva 'Relatorio executivo trimestral validado' e salve como relatorio_q4.txt"
            )
            saved_file = root / "desktop" / "relatorio_q4.txt"

            # 2. Destructive operation -> blocked pending verifiable human approval -> approved by human -> completed
            target_del = root / "desktop" / "temporario.txt"
            target_del.write_text("rascunho temporario", encoding="utf-8")
            t2 = plat.orchestrator.start_task(f"Excluir arquivo {target_del}")
            paused_status = str(t2.status)
            approval_id = t2.approvals[0].approval_id
            _, t2_resumed = plat.orchestrator.decide_approval(
                approval_id,
                approved=True,
                decided_by="engenharia_qa",
                comment="Arquivo temporario validado para remocao.",
                resume=True,
            )

            # 3. Built-in plugin execution (CSV export + OCR pattern extraction)
            csv_path = root / "desktop" / "resumo.csv"
            csv_write = plat.plugins.execute(
                "excel_csv",
                "write_csv",
                {"path": str(csv_path), "rows": [{"item": "NF-1024", "valor": "R$ 1.250,00"}]},
            )
            ocr_entities = plat.plugins.execute(
                "ocr_patterns",
                "extract_entities",
                {"text": "Fatura NF-1024 vencimento 22/12/2026 valor R$ 1.250,00 contato billing@empresa.com.br"},
            )

            return {
                "scenario_1_notepad": {
                    "task_status": str(t1.status),
                    "file_exists_on_disk": saved_file.is_file(),
                    "file_content": saved_file.read_text(encoding="utf-8") if saved_file.is_file() else "",
                    "steps_verified": len(t1.step_verifications),
                },
                "scenario_2_human_approval": {
                    "paused_status": paused_status,
                    "final_status": str(t2_resumed.status) if t2_resumed else "none",
                    "file_removed_from_disk": not target_del.exists(),
                },
                "scenario_3_plugins": {
                    "csv_written": csv_write,
                    "ocr_entities": ocr_entities,
                },
                "memory_stats": plat.memory.stats(),
                "audit_events_recorded": len(plat.audit_logger.query(limit=100)),
            }
        finally:
            plat.shutdown()


if __name__ == "__main__":
    print(json.dumps(run_demo(), ensure_ascii=False, indent=2))
