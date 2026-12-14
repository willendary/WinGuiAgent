# -*- coding: utf-8 -*-
"""Automated A/B visual regression & performance comparator between two executable builds (old vs new)."""
from __future__ import annotations

import html
import json
import pathlib
import time
from typing import Any

from win_gui_agent.reporting import write_junit_xml
from win_gui_agent.runner import run_scenario
from win_gui_agent.vision import compare_images


def _extract_step_screenshot(step: dict[str, Any]) -> str | None:
    res = step.get("result") or {}
    if res.get("screenshot") and pathlib.Path(res["screenshot"]).is_file():
        return str(res["screenshot"])
    state = res.get("state") if isinstance(res.get("state"), dict) else res
    wins = state.get("windows") if isinstance(state, dict) else None
    if isinstance(wins, list) and wins:
        sc = wins[0].get("screenshot")
        if sc and pathlib.Path(sc).is_file():
            return str(sc)
    return None


def _build_compare_html(report: dict[str, Any], out_path: pathlib.Path) -> pathlib.Path:
    title = html.escape(f"WinGuiAgent A/B Compare — {report['name']}")
    rows_json = json.dumps(report["comparisons"], ensure_ascii=False).replace("</", "<\\/")
    meta_json = json.dumps(
        {
            "old_exe": report["old_exe"],
            "new_exe": report["new_exe"],
            "passed": report["passed"],
            "perf_delta": report["perf_delta"],
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")

    doc = f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>{title}</title>
<style>
  :root {{ color-scheme: dark; --bg: #0b1120; --panel: #111827; --card: #1e293b; --border: #334155; --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8; --ok: #22c55e; --err: #ef4444; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: system-ui, Segoe UI, sans-serif; background: var(--bg); color: var(--text); padding: 16px; }}
  header {{ background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 14px 18px; margin-bottom: 16px; }}
  .badge {{ display: inline-block; padding: 3px 10px; border-radius: 999px; font-weight: 700; font-size: 12px; }}
  .ok {{ background: #14532d; color: #86efac; }}
  .err {{ background: #7f1d1d; color: #fca5a5; }}
  .meta {{ color: var(--muted); font-size: 12px; margin-top: 6px; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px; margin-bottom: 14px; }}
  .card.fail {{ border-left: 4px solid var(--err); }}
  .card.pass {{ border-left: 4px solid var(--ok); }}
  .card h3 {{ margin: 0 0 8px; font-size: 14px; display: flex; justify-content: space-between; align-items: center; }}
  .card img {{ width: 100%; border-radius: 6px; border: 1px solid var(--border); }}
</style>
</head>
<body>
<header>
  <h2 style="margin:0">{title} <span id="statusBadge" class="badge"></span></h2>
  <div id="meta" class="meta"></div>
</header>
<div id="list"></div>
<script>
const META = {meta_json};
const ROWS = {rows_json};
const sb = document.getElementById('statusBadge');
sb.textContent = META.passed ? 'PASS' : 'REGRESSAO DETECTADA';
sb.className = 'badge ' + (META.passed ? 'ok' : 'err');
const pd = META.perf_delta || {{}};
document.getElementById('meta').textContent =
  `OLD: ${{META.old_exe}}  |  NEW: ${{META.new_exe}}  |  RAM delta: ${{pd.ram_delta_mb ?? '-'}} MB  |  GDI delta: ${{pd.gdi_delta ?? '-'}}`;

const list = document.getElementById('list');
ROWS.forEach((r) => {{
  const c = document.createElement('div');
  c.className = 'card ' + (r.passed ? 'pass' : 'fail');
  const h = document.createElement('h3');
  const left = document.createElement('span');
  left.textContent = `#${{r.step_index}} ${{r.label}} (${{r.action}})`;
  const right = document.createElement('span');
  right.className = 'badge ' + (r.passed ? 'ok' : 'err');
  right.textContent = `diff=${{(r.diff_ratio * 100).toFixed(2)}}% · SSIM=${{r.ssim}}`;
  h.appendChild(left);
  h.appendChild(right);
  c.appendChild(h);
  if (r.diff_rel_path) {{
    const im = document.createElement('img');
    im.src = r.diff_rel_path;
    im.alt = r.label;
    c.appendChild(im);
  }}
  list.appendChild(c);
}});
</script>
</body>
</html>
"""
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def compare_builds(
    old_exe: str,
    new_exe: str,
    scenario: dict[str, Any] | str | pathlib.Path,
    out_dir: str | pathlib.Path | None = None,
    max_diff_ratio: float = 0.01,
    max_shift_px: int = 1,
    min_ssim: float | None = 0.97,
    variables: dict[str, str] | None = None,
    junit_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Run the same visual scenario on old_exe and new_exe and produce an A/B side-by-side regression report."""
    t0 = time.time()
    sc_name = pathlib.Path(scenario).stem if isinstance(scenario, (str, pathlib.Path)) else str(scenario.get("name", "ab_compare"))
    root_out = (
        pathlib.Path(out_dir).resolve()
        if out_dir
        else (pathlib.Path.cwd() / "runs" / f"compare_{sc_name}_{time.strftime('%Y%m%d_%H%M%S')}").resolve()
    )
    root_out.mkdir(parents=True, exist_ok=True)
    diffs_dir = root_out / "diffs"
    diffs_dir.mkdir(exist_ok=True)

    old_vars = {**(variables or {}), "APP_EXE": str(old_exe)}
    new_vars = {**(variables or {}), "APP_EXE": str(new_exe)}

    old_report = run_scenario(scenario, out_dir=root_out / "build_old", variables=old_vars, override_exe=str(old_exe))
    new_report = run_scenario(scenario, out_dir=root_out / "build_new", variables=new_vars, override_exe=str(new_exe))

    old_steps = old_report.get("steps") or []
    new_steps = new_report.get("steps") or []
    comparisons: list[dict[str, Any]] = []
    all_visual_ok = True

    for i in range(min(len(old_steps), len(new_steps))):
        os_step = old_steps[i]
        ns_step = new_steps[i]
        old_shot = _extract_step_screenshot(os_step)
        new_shot = _extract_step_screenshot(ns_step)
        if not old_shot or not new_shot:
            continue
        diff_png = diffs_dir / f"step_{i + 1:02d}_ab_diff.png"
        cmp = compare_images(
            baseline=old_shot,
            current=new_shot,
            max_diff_ratio=max_diff_ratio,
            max_shift_px=max_shift_px,
            min_ssim=min_ssim,
            diff_out_path=diff_png,
        )
        if not cmp["passed"]:
            all_visual_ok = False
        comparisons.append(
            {
                "step_index": i + 1,
                "label": ns_step.get("label", f"step_{i + 1}"),
                "action": ns_step.get("action", ""),
                "old_screenshot": old_shot,
                "new_screenshot": new_shot,
                "diff_png": str(diff_png),
                "diff_rel_path": f"diffs/{diff_png.name}",
                **cmp,
            }
        )

    old_perf = old_report.get("perf") or {}
    new_perf = new_report.get("perf") or {}
    perf_delta = {
        "old_peak_ram_mb": old_perf.get("peak_ram_mb"),
        "new_peak_ram_mb": new_perf.get("peak_ram_mb"),
        "ram_delta_mb": (
            round(float(new_perf["peak_ram_mb"]) - float(old_perf["peak_ram_mb"]), 2)
            if old_perf.get("peak_ram_mb") is not None and new_perf.get("peak_ram_mb") is not None
            else None
        ),
        "old_peak_gdi": old_perf.get("peak_gdi_handles"),
        "new_peak_gdi": new_perf.get("peak_gdi_handles"),
        "gdi_delta": (
            int(new_perf["peak_gdi_handles"]) - int(old_perf["peak_gdi_handles"])
            if old_perf.get("peak_gdi_handles") is not None and new_perf.get("peak_gdi_handles") is not None
            else None
        ),
    }

    passed = bool(old_report.get("passed") and new_report.get("passed") and all_visual_ok)
    report: dict[str, Any] = {
        "name": f"compare_{sc_name}",
        "passed": passed,
        "old_exe": str(old_exe),
        "new_exe": str(new_exe),
        "old_passed": bool(old_report.get("passed")),
        "new_passed": bool(new_report.get("passed")),
        "visual_passed": all_visual_ok,
        "screens_compared": len(comparisons),
        "regressions_found": sum(1 for c in comparisons if not c["passed"]),
        "elapsed_s": round(time.time() - t0, 3),
        "perf_delta": perf_delta,
        "out_dir": str(root_out),
        "comparisons": comparisons,
    }

    html_path = _build_compare_html(report, root_out / "compare_report.html")
    json_path = root_out / "compare_report.json"
    report["compare_html"] = str(html_path)
    report["compare_json"] = str(json_path)
    if junit_path:
        report["junit_xml"] = str(write_junit_xml(report, junit_path))
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
