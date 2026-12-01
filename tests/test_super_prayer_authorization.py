"""Run the production authorization handlers without Qt or Windows drivers."""

import ast
from pathlib import Path
import unittest
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[1]


class SuperPrayerAuthorizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ROOT / "ui" / "modern_main_window.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        window = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "MainWindow")
        names = {"apply_authorized_modes", "_switch_mode_tab", "start_worker", "_verification_panel_states"}
        module = ast.Module(body=[node for node in window.body if isinstance(node, ast.FunctionDef) and node.name in names], type_ignores=[])
        cls.dialog = Mock()
        namespace = {"QTimer": Mock(), "QMessageBox": cls.dialog}
        exec(compile(module, str(path), "exec"), namespace)
        cls.window_type = type("AuthorizationWindow", (), {name: namespace[name] for name in names})

    def setUp(self):
        self.dialog.reset_mock()
        window = self.window = self.window_type()
        for name in (
            "dead_flower_tab", "live_flower_tab", "taunt_tab", "super_prayer_tab",
            "temple_tab", "follow_heal_tab", "monitor_tab", "emulator_tab",
            "_close_emulator_session", "_schedule_save", "_update_mode_tab_style",
            "_update_movement_mode_visibility", "_refresh_primary_action",
            "_sync_taunt_verification", "_start_super_prayer_worker", "logger",
            "_mode_title", "update_log_display", "taunt_panel", "super_prayer_panel",
        ):
            setattr(window, name, Mock())
        self.class_header = Mock()
        window._mode_group_headers = [(self.class_header, ("taunt", "super_prayer"))]
        window.mode = "dead"
        window.authorized_modes = set()
        window.is_worker_running = False
        window._emulator_page_selected = False
        window.remote_monitor_client = None
        window.stop_worker = Mock(side_effect=lambda: setattr(window, "is_worker_running", False))

    def test_granted_mode_shows_entry_group_and_can_start(self):
        self.window.apply_authorized_modes(["super_prayer"])
        self.window.super_prayer_tab.setVisible.assert_called_with(True)
        self.class_header.setVisible.assert_called_with(True)
        self.assertEqual(self.window.mode, "super_prayer")
        self.window.start_worker()
        self.window._start_super_prayer_worker.assert_called_once_with()

    def test_taunt_grant_does_not_grant_super_prayer(self):
        self.window.apply_authorized_modes(["dead", "taunt"])
        self.window.super_prayer_tab.setVisible.assert_called_with(False)
        self.window._switch_mode_tab("super_prayer")
        self.assertEqual(self.window.mode, "dead")
        # A stale saved mode cannot bypass the common start guard.
        self.window.mode = "super_prayer"
        self.window.start_worker()
        self.window._start_super_prayer_worker.assert_not_called()
        self.dialog.warning.assert_called_once()

    def test_revocation_hides_entry_stops_worker_and_disables_verification(self):
        self.window.apply_authorized_modes(["dead", "super_prayer"])
        self.window._switch_mode_tab("super_prayer")
        self.assertEqual(self.window.mode, "super_prayer")
        self.window.is_worker_running = True
        self.window.apply_authorized_modes(["dead"])
        self.window.stop_worker.assert_called_once_with()
        self.window.super_prayer_tab.setVisible.assert_called_with(False)
        self.class_header.setVisible.assert_called_with(False)
        self.assertEqual(self.window.mode, "dead")
        self.window.super_prayer_panel.verification_checkbox.isChecked.return_value = True
        (_, _), (checked, authorized) = self.window._verification_panel_states()
        self.assertTrue(checked)
        self.assertFalse(authorized)
        self.window._sync_taunt_verification.assert_called()


if __name__ == "__main__":
    unittest.main()
