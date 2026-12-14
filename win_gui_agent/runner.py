# -*- coding: utf-8 -*-
"""Declarative JSON visual test scenario runner with variable expansion, perf tracking, GIF, JUnit XML & HTML reports."""
from __future__ import annotations

import json
import os
import pathlib
import re
import time
from typing import Any

from win_gui_agent.daemon import GuiSessionController
from win_gui_agent.reporting import write_junit_xml
from win_gui_agent.video import build_gif_from_shots

_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_vars(obj: Any, variables: dict[str, str]) -> Any:
    if isinstance(obj, str):
        return _VAR_RE.sub(lambda m: variables.get(m.group(1), os.environ.get(m.group(1), m.group(0))), obj)
    if isinstance(obj, list):
        return [_expand_vars(x, variables) for x in obj]
    if isinstance(obj, dict):
        return {k: _expand_vars(v, variables) for k, v in obj.items()}
    return obj


def run_scenario(
    scenario: dict[str, Any] | str | pathlib.Path,
    out_dir: str | pathlib.Path | None = None,
    variables: dict[str, str] | None = None,
    override_exe: str | None = None,
    junit_path: str | pathlib.Path | None = None,
    record_gif: bool = False,
) -> dict[str, Any]:
    """Execute a declarative multi-step visual test scenario and emit report.json, replay.html, optional GIF & JUnit XML."""
    base_dir = pathlib.Path.cwd()
    if isinstance(scenario, (str, pathlib.Path)):
        sc_path = pathlib.Path(scenario).resolve()
        base_dir = sc_path.parent
        data = json.loads(sc_path.read_text(encoding="utf-8"))
        default_name = sc_path.stem
    else:
        data = dict(scenario)
        default_name = str(data.get("name", "scenario"))

    name = str(data.get("name", default_name))
    merged_vars = {
        "SCENARIO_DIR": str(base_dir),
        **{str(k): str(v) for k, v in (data.get("vars") or {}).items()},
        **{str(k): str(v) for k, v in (variables or {}).items()},
    }
    resolved_dir = (
        pathlib.Path(out_dir).resolve()
        if out_dir
        else (pathlib.Path.cwd() / "runs" / f"{name}_{time.strftime('%Y%m%d_%H%M%S')}").resolve()
    )
    resolved_dir.mkdir(parents=True, exist_ok=True)
    merged_vars["OUT_DIR"] = str(resolved_dir)

    steps = _expand_vars(data.get("steps") or [], merged_vars)
    continue_on_error = bool(data.get("continue_on_error", False))
    want_gif = bool(record_gif or data.get("record_gif", False))

    ctrl = GuiSessionController(out_dir=resolved_dir)
    step_results: list[dict[str, Any]] = []
    t_start = time.time()
    all_passed = True

    dispatch = {
        "start": ctrl.start,
        "attach": ctrl.attach,
        "windows": ctrl.list_windows,
        "inspect": ctrl.inspect,
        "screenshot": ctrl.screenshot,
        "crop": ctrl.crop,
        "click": ctrl.click,
        "hover": ctrl.hover,
        "drag": ctrl.drag,
        "scroll": ctrl.scroll,
        "type": ctrl.type_text,
        "key": ctrl.key,
        "menu": ctrl.menu,
        "window": ctrl.window,
        "select": ctrl.select_option,
        "checkbox": ctrl.set_checkbox,
        "table": ctrl.read_table,
        "file_dialog": ctrl.file_dialog,
        "clipboard": ctrl.clipboard,
        "ocr": ctrl.ocr,
        "find_image": ctrl.find_image,
        "diff": ctrl.diff,
        "lint": ctrl.lint,
        "responsive_audit": ctrl.responsive_audit,
        "a11y_audit": ctrl.a11y_audit,
        "perf": ctrl.perf_summary,
        "approve_baseline": ctrl.approve_baseline,
        "wait": ctrl.wait,
        "assert": ctrl.assert_state,
        "query": ctrl.query,
        "export_scenario": ctrl.export_scenario,
        "stop": ctrl.stop,
    }

    try:
        for idx, raw_step in enumerate(steps, 1):
            step = dict(raw_step)
            action = str(step.pop("action", "")).strip().lower()
            label = str(step.pop("label", f"step_{idx}_{action}"))
            if action == "start" and override_exe:
                step["exe_path"] = override_exe
            step_t0 = time.time()
            try:
                if action == "sleep":
                    time.sleep(float(step.get("seconds", step.get("s", 1.0))))
                    res: dict[str, Any] = {"slept": float(step.get("seconds", step.get("s", 1.0)))}
                    passed = True
                elif action == "crash":
                    res = ctrl.crash_check()
                    passed = not bool(res.get("detected"))
                elif action in dispatch:
                    res = dispatch[action](step)
                    if action in ("assert", "diff", "lint", "responsive_audit", "a11y_audit"):
                        passed = bool(res.get("passed", False))
                    else:
                        passed = True
                else:
                    raise ValueError(f"Acao desconhecida no cenario: {action!r}")

                step_results.append(
                    {
                        "index": idx,
                        "label": label,
                        "action": action,
                        "passed": passed,
                        "elapsed_s": round(time.time() - step_t0, 3),
                        "result": res,
                    }
                )
                if not passed:
                    all_passed = False
                    if not continue_on_error:
                        break
            except Exception as exc:  # noqa: BLE001
                all_passed = False
                step_results.append(
                    {
                        "index": idx,
                        "label": label,
                        "action": action,
                        "passed": False,
                        "elapsed_s": round(time.time() - step_t0, 3),
                        "error": str(exc),
                        "error_type": type(exc).__name__,
                    }
                )
                if not continue_on_error:
                    break
    finally:
        perf_summary = ctrl.perf.summary()
        try:
            stop_info = ctrl.stop()
        finally:
            ctrl.close()

    gif_path = None
    if want_gif:
        shots = [
            ev["screenshot"]
            for ev in ctrl.events
            if ev.get("screenshot") and pathlib.Path(ev["screenshot"]).is_file()
        ]
        if shots:
            gp = build_gif_from_shots(shots, resolved_dir / "session.gif")
            gif_path = str(gp) if gp else None

    report: dict[str, Any] = {
        "name": name,
        "passed": all_passed,
        "total_steps": len(steps),
        "executed_steps": len(step_results),
        "passed_steps": sum(1 for s in step_results if s["passed"]),
        "failed_steps": sum(1 for s in step_results if not s["passed"]),
        "elapsed_s": round(time.time() - t_start, 3),
        "out_dir": str(resolved_dir),
        "replay_html": stop_info.get("replay_html"),
        "session_gif": gif_path or stop_info.get("session_gif"),
        "perf": perf_summary,
        "cleanup": stop_info,
        "steps": step_results,
    }
    if junit_path:
        report["junit_xml"] = str(write_junit_xml(report, junit_path))

    report_path = resolved_dir / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_json"] = str(report_path)
    return report
