"""Non-destructive smoke tests. Windows networking and elevation are mocked."""

import ast
import json
from pathlib import Path
from string import Formatter
from tempfile import TemporaryDirectory
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import MagicMock, patch

import dual_nic_route_tool as app
from route_tool_i18n import MESSAGES, translate


class CatalogTests(unittest.TestCase):
    def test_keys_and_placeholders(self):
        tree = ast.parse(Path(app.__file__).read_text(encoding="utf-8"))
        placeholders = {
            key: {name for _, name, _, _ in Formatter().parse(zh) if name}
            for key, (zh, _) in MESSAGES.items()
        }
        for key, (zh, en) in MESSAGES.items():
            self.assertTrue(zh and en, key)
            self.assertEqual(placeholders[key], {
                name for _, name, _, _ in Formatter().parse(en) if name
            }, key)
            for language in ("zh-CN", "en"):
                translate(language, key, **dict.fromkeys(placeholders[key], "example"))

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            method = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
            if method not in {"t", "log", "_label", "_dialog", "translate"}:
                continue
            offset = 1 if method in {"_label", "_dialog", "translate"} else 0
            if method == "_dialog":
                title = node.args[0]
                if isinstance(title, ast.Constant):
                    self.assertIn(title.value, MESSAGES)
            key = node.args[offset]
            if isinstance(key, ast.Constant):
                arguments = {arg.arg for arg in node.keywords if arg.arg not in {"confirm"}}
                if method == "_label":
                    arguments.clear()
                self.assertEqual(arguments, placeholders[key.value], key.value)


class RouteSmokeTests(unittest.TestCase):
    def test_apply_guard_and_restore(self):
        old = {"dest": "0.0.0.0", "mask": "0.0.0.0", "gateway": "192.0.2.1",
               "interface": "192.0.2.2", "metric": "10"}
        dhcp = dict(old, gateway="198.51.100.1")
        calls = []

        def log(key, **values):
            translate("zh-CN", key, **values)
            translate("en", key, **values)
            calls.append(key)

        with TemporaryDirectory() as directory:
            with patch.object(app, "BACKUP_DIR", directory), \
                 patch.object(app, "run_command", return_value=(0, "", "")) as command, \
                 patch.object(app.time, "sleep"), \
                 patch.object(app, "find_interface_index_by_ip", return_value=4), \
                 patch.object(app, "get_routes", side_effect=[[old], [old], [], [dhcp]] + [[]] * 5):
                self.assertTrue(app.apply_dual_routes(4, old["gateway"], 8, dhcp["gateway"],
                                                      "10.20.1.5/16；invalid/99", log))
                backup = app.find_latest_backup()
                self.assertEqual(json.loads(Path(backup).read_text(encoding="utf-8")), [old])
                self.assertTrue(app.restore_routes(log))
                self.assertIsNone(app.find_latest_backup())
        self.assertIn("guard_removed", calls)
        self.assertIn("invalid_network", calls)
        command.assert_any_call(["route", "add", "10.20.0.0", "mask", "255.255.0.0",
                                 dhcp["gateway"], "metric", "1", "if", "8"])

    def test_failed_add_attempts_rollback(self):
        with patch.object(app, "backup_routes", return_value=("fake.json", [])), \
             patch.object(app, "get_routes", return_value=[]), \
             patch.object(app, "run_command", return_value=(1, "", "")), \
             patch.object(app, "restore_routes") as restore:
            def log(key, **values):
                translate("en", key, **values)

            self.assertFalse(app.apply_dual_routes(4, "192.0.2.1", 8, "198.51.100.1",
                                                   "10.0.0.0/8", log))
            restore.assert_called_once_with(log)


class WindowSmokeTests(unittest.TestCase):
    def test_live_switch_help_dialogs_and_layout(self):
        adapters = [
            {"name": "Ethernet", "gateway": "192.0.2.1", "idx": 4},
            {"name": "LAN", "gateway": "", "idx": 8},
        ]
        root = tk.Tk()
        self.addCleanup(root.destroy)
        with patch.object(app, "get_interfaces", return_value=adapters), \
             patch.object(app, "is_admin", return_value=True), \
             patch.object(app, "run_command", side_effect=AssertionError("real command blocked")):
            ui = app.App(root)
            self.addCleanup(root.after_cancel, ui.log_poll)
            ui.wan_combo.current(0)
            ui.lan_combo.current(1)
            ui.lan_net_var.set("10.20.0.0/16")
            ui.show_help()

            for index, language in ((1, "en"), (0, "zh-CN")):
                ui.language_combo.current(index)
                ui.language_combo.event_generate("<<ComboboxSelected>>")
                root.geometry("%dx%d" % root.minsize())
                root.update()
                self.assertIn(translate(language, "app_title"), root.title())
                self.assertIn(translate(language, "guide"), ui.help_window.title())
                self.assertIn(translate(language, "guide_body"), ui.help_text.get("1.0", "end"))
                self.assertIn(translate(language, "adapters_found", count=2),
                              ui.log_text.get("1.0", "end"))
                self.assertEqual((ui.wan_combo.current(), ui.lan_combo.current()), (0, 1))
                self.assertIn(translate(language, "no_gateway"), ui.lan_combo.get())
                self.assertEqual(ui.lan_net_var.get(), "10.20.0.0/16")
                for control in ui.labels.values():
                    self.assertTrue(control.winfo_ismapped())
                    self.assertGreaterEqual(control.winfo_width(), control.winfo_reqwidth())

            def dialog_text(window):
                result = []
                for child in window.winfo_children():
                    if isinstance(child, (ttk.Label, ttk.Button)):
                        result.append(child.cget("text"))
                    result.extend(dialog_text(child))
                return result

            ui.language_combo.current(1)
            ui.language_combo.event_generate("<<ComboboxSelected>>")
            seen = []

            def cancel_dialog():
                window = root.focus_get().winfo_toplevel()
                seen.extend(dialog_text(window))
                window.destroy()

            root.after(120, cancel_dialog)
            self.assertFalse(ui._dialog("restore_confirm", "restore_prompt",
                                        confirm=True, file="backup.json"))
            self.assertIn("Continue", seen)
            self.assertIn("Cancel", seen)
            self.assertTrue(any("backup.json" in line for line in seen))

    def test_elevation_keeps_selected_language(self):
        shell = MagicMock()
        shell.shell32.ShellExecuteW.return_value = 42
        with patch.object(app.ctypes, "windll", shell, create=True), \
             patch.object(app.sys, "argv", ["dual_nic_route_tool.py", "--lang=zh-CN"]):
            self.assertEqual(app.run_as_admin("en"), 42)
        arguments = shell.shell32.ShellExecuteW.call_args.args[3]
        self.assertIn("--lang=en", arguments)
        self.assertNotIn("--lang=zh-CN", arguments)


if __name__ == "__main__":
    unittest.main()
