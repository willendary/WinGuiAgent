# -*- coding: utf-8 -*-
"""Tests for generic profiles and pluggable sandboxes (None, TempDir, FirebirdSky)."""
from __future__ import annotations

import pathlib
import tempfile
import unittest
import winreg

from win_gui_agent.config import AppProfile, ExtraDbSpec, FirebirdSkyConfig, TempDirConfig
from win_gui_agent.sandboxes import FirebirdSkySandbox, NoneSandbox, TempDirSandbox, create_sandbox
from win_gui_agent.sandboxes.firebird_sky import (
    assert_disposable_path,
    build_registry_values,
    delete_reg_tree,
    reg_key_exists,
)


class ProfileAndSandboxTests(unittest.TestCase):
    def test_generic_profile_defaults_to_none_sandbox(self) -> None:
        prof = AppProfile.from_dict({"name": "notepad", "exe_path": "notepad.exe"})
        self.assertEqual(prof.sandbox, "none")
        sb = create_sandbox(prof)
        self.assertIsInstance(sb, NoneSandbox)
        info = sb.prepare()
        self.assertEqual(info["kind"], "none")
        self.assertEqual(sb.launch_args(), [])
        clean = sb.cleanup()
        self.assertFalse(clean["tmp_dir_exists"])

    def test_legacy_sky_profile_auto_detected(self) -> None:
        prof = AppProfile.from_dict(
            {
                "name": "financeiro",
                "exe_path": r"C:\Sky\Financeiro.exe",
                "reg_base_key": r"Software\SkyInformatica\FinanceiroDX\BancoDados",
                "fb_port": 3051,
                "extra_dbs": {"10": {"db_name": "auditoria.fdb", "xml_name": "auditoria.xml"}},
            }
        )
        self.assertEqual(prof.sandbox, "firebird_sky")
        self.assertEqual(prof.firebird_sky.fb_port, 3051)
        self.assertEqual(len(prof.firebird_sky.extra_dbs), 1)

    def test_tempdir_sandbox_seeds_and_cleans(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            seed_file = root / "settings.ini"
            seed_file.write_text("theme=dark\n", encoding="utf-8")
            seed_dir = root / "plugins"
            seed_dir.mkdir()
            (seed_dir / "p1.txt").write_text("ok", encoding="utf-8")

            cfg = TempDirConfig(
                temp_root=str(root / "sandboxes"),
                seed_files=[str(seed_file)],
                seed_dirs=[str(seed_dir)],
                set_cwd=True,
                isolate_appdata=True,
                env_dir_vars=["APP_DATA_DIR"],
            )
            sb = TempDirSandbox(cfg, session_id="td01")
            info = sb.prepare()
            tmp = pathlib.Path(info["tmp_dir"])
            self.assertTrue((tmp / "settings.ini").is_file())
            self.assertTrue((tmp / "plugins" / "p1.txt").is_file())
            env = sb.launch_env()
            self.assertEqual(env["APP_DATA_DIR"], str(tmp))
            self.assertTrue(pathlib.Path(env["APPDATA"]).is_dir())
            self.assertEqual(sb.launch_cwd(), str(tmp))

            clean = sb.cleanup()
            self.assertFalse(clean["tmp_dir_exists"])
            self.assertFalse(tmp.exists())

    def test_assert_disposable_path_rejects_unsafe_paths(self) -> None:
        src = pathlib.Path(r"D:\Dados\cliente_real\financeiro.fdb")
        with self.assertRaises(ValueError):
            assert_disposable_path(r"D:\Dados\cliente_real", src)
        with self.assertRaises(ValueError):
            assert_disposable_path(r"D:\Dados", src)
        with self.assertRaises(ValueError):
            assert_disposable_path(r"D:\Dados\cliente_real\gui_agent_x", src)
        with self.assertRaises(ValueError):
            assert_disposable_path(r"D:\temp_skydbval\nao_prefixado", src)

        ok = assert_disposable_path(r"D:\temp_skydbval\gui_agent_test123", src)
        self.assertEqual(ok.name, "gui_agent_test123")

    def test_firebird_sky_registry_strings_and_cleanup(self) -> None:
        vals = build_registry_values(
            tmp_dir=r"D:\temp_skydbval\gui_agent_abc",
            fb_port=3050,
            fb_password="masterkey",
            main_db_name="financeiro.fdb",
            xml_name="financeiro.xml",
            extra_dbs=[ExtraDbSpec(slot=10, db_name="auditoria.fdb", xml_name="auditoria.xml")],
        )
        for k, v in vals.items():
            self.assertIsInstance(v, str, msg=f"Registry key {k} must be str (REG_SZ)")

        test_reg_base = r"Software\SkyInformatica\WinGuiAgentUnitTests"
        try:
            with tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                src_dir = root / "src"
                src_dir.mkdir()
                (src_dir / "financeiro.fdb").write_bytes(b"dummy-fdb")
                (src_dir / "auditoria.fdb").write_bytes(b"dummy-aud")

                cfg = FirebirdSkyConfig(
                    source_fdb=str(src_dir / "financeiro.fdb"),
                    reg_base_key=test_reg_base,
                    temp_root=str(root / "tmp"),
                    gfix_path=str(root / "missing_gfix.exe"),
                )
                sb = FirebirdSkySandbox(cfg, session_id="ut01")
                info = sb.prepare()
                self.assertEqual(len(info["copied_fdbs"]), 2)
                self.assertEqual(sb.launch_args(), [f"SERVER={sb.server_profile_name}"])
                self.assertTrue(reg_key_exists(winreg.HKEY_CURRENT_USER, sb.reg_root + "\\Database"))

                clean = sb.cleanup()
                self.assertFalse(clean["tmp_dir_exists"])
                self.assertFalse(clean["reg_key_exists"])
        finally:
            delete_reg_tree(winreg.HKEY_CURRENT_USER, test_reg_base)


if __name__ == "__main__":
    unittest.main()
