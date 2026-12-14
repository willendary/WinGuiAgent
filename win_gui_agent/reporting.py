# -*- coding: utf-8 -*-
"""CI/CD test reporting exporters (JUnit XML)."""
from __future__ import annotations

import pathlib
from typing import Any
import xml.etree.ElementTree as ET


def write_junit_xml(report: dict[str, Any], out_path: str | pathlib.Path) -> pathlib.Path:
    """Export a WinGuiAgent scenario or compare-builds report to standard JUnit XML (GitHub Actions / Azure DevOps / GitLab)."""
    suite_name = str(report.get("name", "win_gui_agent"))
    steps = report.get("steps") or report.get("comparisons") or []
    failures = sum(1 for s in steps if not s.get("passed", False) and not s.get("error"))
    errors = sum(1 for s in steps if s.get("error"))

    testsuites = ET.Element("testsuites")
    testsuite = ET.SubElement(
        testsuites,
        "testsuite",
        attrib={
            "name": suite_name,
            "tests": str(len(steps)),
            "failures": str(failures),
            "errors": str(errors),
            "time": str(report.get("elapsed_s", 0.0)),
        },
    )

    for idx, s in enumerate(steps, 1):
        label = str(s.get("label") or f"step_{idx}_{s.get('action', 'check')}")
        action = str(s.get("action") or "visual_diff")
        tc = ET.SubElement(
            testsuite,
            "testcase",
            attrib={
                "classname": f"WinGuiAgent.{suite_name}",
                "name": f"{idx:02d}_{label}",
                "time": str(s.get("elapsed_s", 0.0)),
            },
        )
        if s.get("error"):
            err_el = ET.SubElement(
                tc,
                "error",
                attrib={"type": str(s.get("error_type", "RuntimeError")), "message": str(s["error"])},
            )
            err_el.text = f"action={action}\nerror={s['error']}"
        elif not s.get("passed", True):
            res = s.get("result") or s
            msg = str(res.get("message") or f"Step '{label}' failed (diff_ratio={res.get('diff_ratio')})")
            fail_el = ET.SubElement(tc, "failure", attrib={"type": "AssertionError", "message": msg})
            fail_el.text = str(res)

    out_p = pathlib.Path(out_path).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    tree = ET.ElementTree(testsuites)
    ET.indent(tree, space="  ")
    tree.write(out_p, encoding="utf-8", xml_declaration=True)
    return out_p
