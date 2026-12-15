"""Single-instance mutex and activation tests for PACS-RIS Guard."""

import os
import queue
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock
import uuid

if sys.platform != "win32":
    raise unittest.SkipTest("Guard is Windows-only")

RIS_BRIDGE_DIR = str(Path(__file__).resolve().parents[1] / "ris_bridge")
if RIS_BRIDGE_DIR not in sys.path:
    sys.path.insert(0, RIS_BRIDGE_DIR)

import pacs_ris_guard as guard_mod  # noqa: E402


def _unique_mutex_name() -> str:
    return f"Local\\RadSoon_PacsRisGuard_Test_{os.getpid()}_{uuid.uuid4().hex}"


class SingleInstanceMutexTests(unittest.TestCase):
    def test_same_process_mutex_blocks_duplicate_until_released(self):
        name = _unique_mutex_name()
        first = guard_mod.SingleInstanceGuard(mutex_name=name)
        second = guard_mod.SingleInstanceGuard(mutex_name=name)
        self.addCleanup(first.release)
        self.addCleanup(second.release)

        self.assertTrue(first.acquire())
        self.assertFalse(first.already_running)

        self.assertFalse(second.acquire())
        self.assertTrue(second.already_running)

        first.release()
        self.assertTrue(second.acquire())
        self.assertFalse(second.already_running)

    def test_cross_process_mutex_blocks_duplicate_until_released(self):
        name = _unique_mutex_name()
        first = guard_mod.SingleInstanceGuard(mutex_name=name)
        self.addCleanup(first.release)
        self.assertTrue(first.acquire())

        child_code = (
            "import sys; "
            f"sys.path.insert(0, {RIS_BRIDGE_DIR!r}); "
            "import pacs_ris_guard as g; "
            f"s = g.SingleInstanceGuard(mutex_name={name!r}); "
            "ok = s.acquire(); "
            "print(f'{ok}:{s.already_running}'); "
            "s.release()"
        )
        res_blocked = subprocess.run(
            [sys.executable, "-c", child_code],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(res_blocked.stdout.strip(), "False:True")

        first.release()
        res_free = subprocess.run(
            [sys.executable, "-c", child_code],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(res_free.stdout.strip(), "True:False")

    def test_access_denied_treated_as_already_running(self):
        name = _unique_mutex_name()
        guard = guard_mod.SingleInstanceGuard(mutex_name=name)
        with mock.patch.object(guard_mod._kernel32, "CreateMutexW", return_value=0), mock.patch.object(
            guard_mod.ctypes, "get_last_error", return_value=guard_mod.ERROR_ACCESS_DENIED
        ):
            self.assertFalse(guard.acquire())
            self.assertTrue(guard.already_running)
            self.assertEqual(guard.last_error, guard_mod.ERROR_ACCESS_DENIED)


class AcquireGuiSingletonTests(unittest.TestCase):
    def test_returns_none_and_activates_existing_when_mutex_held(self):
        name = _unique_mutex_name()
        holder = guard_mod.SingleInstanceGuard(mutex_name=name)
        self.addCleanup(holder.release)
        self.assertTrue(holder.acquire())

        with mock.patch.object(guard_mod, "find_existing_gui_window", return_value=0), mock.patch.object(
            guard_mod, "activate_existing_gui_instance", return_value=True
        ) as act_mock:
            res = guard_mod.acquire_gui_singleton(replace=False, mutex_name=name)

        self.assertIsNone(res)
        act_mock.assert_called_once_with(legacy=False)

    def test_legacy_window_yields_mutex_and_activates_legacy(self):
        name = _unique_mutex_name()
        with mock.patch.object(guard_mod, "find_existing_gui_window", return_value=12345), mock.patch.object(
            guard_mod, "activate_existing_gui_instance", return_value=True
        ) as act_mock:
            res = guard_mod.acquire_gui_singleton(replace=False, mutex_name=name)

        self.assertIsNone(res)
        act_mock.assert_called_once_with(legacy=True)

        # Mutex must have been released so a future launch is not self-blocked.
        verify = guard_mod.SingleInstanceGuard(mutex_name=name)
        self.addCleanup(verify.release)
        self.assertTrue(verify.acquire())

    def test_replace_closes_existing_and_acquires_after_release(self):
        name = _unique_mutex_name()
        holder = guard_mod.SingleInstanceGuard(mutex_name=name)
        self.addCleanup(holder.release)
        self.assertTrue(holder.acquire())

        def fake_close():
            holder.release()

        with mock.patch.object(guard_mod, "close_existing_gui_instances", side_effect=fake_close) as close_mock, mock.patch.object(
            guard_mod, "find_existing_gui_window", return_value=0
        ):
            res = guard_mod.acquire_gui_singleton(replace=True, mutex_name=name, replace_timeout=1.0)

        self.assertIsNotNone(res)
        self.addCleanup(res.release)
        close_mock.assert_called_once()

    def test_replace_timeout_returns_none_and_activates_existing(self):
        name = _unique_mutex_name()
        holder = guard_mod.SingleInstanceGuard(mutex_name=name)
        self.addCleanup(holder.release)
        self.assertTrue(holder.acquire())

        with mock.patch.object(guard_mod, "close_existing_gui_instances") as close_mock, mock.patch.object(
            guard_mod, "find_existing_gui_window", return_value=0
        ), mock.patch.object(guard_mod, "activate_existing_gui_instance", return_value=True) as act_mock:
            res = guard_mod.acquire_gui_singleton(replace=True, mutex_name=name, replace_timeout=0.1)

        self.assertIsNone(res)
        close_mock.assert_called_once()
        act_mock.assert_called_once_with(legacy=False)


class MainAndTrayCommandTests(unittest.TestCase):
    def test_main_exits_early_when_singleton_not_acquired(self):
        with mock.patch.object(guard_mod, "acquire_gui_singleton", return_value=None) as acq_mock, mock.patch.object(
            guard_mod, "G3PacsSession"
        ) as pacs_mock, mock.patch.object(guard_mod, "GuardApp") as app_mock:
            rc = guard_mod.main(argv=[])

        self.assertEqual(rc, 0)
        acq_mock.assert_called_once_with(replace=False)
        pacs_mock.assert_not_called()
        app_mock.assert_not_called()

    def test_main_cli_once_bypasses_gui_singleton(self):
        fake_pacs_cm = mock.MagicMock()
        fake_pacs_cm.__enter__.return_value = mock.MagicMock()
        fake_pacs_cm.__exit__.return_value = False

        with mock.patch.object(guard_mod, "acquire_gui_singleton") as acq_mock, mock.patch.object(
            guard_mod, "RisBridgeClient", return_value=mock.MagicMock()
        ), mock.patch.object(guard_mod, "G3PacsSession", return_value=fake_pacs_cm), mock.patch.object(
            guard_mod, "run_cli", return_value=0
        ) as cli_mock:
            rc = guard_mod.main(argv=["--once", "--cli"])

        self.assertEqual(rc, 0)
        acq_mock.assert_not_called()
        cli_mock.assert_called_once()

    def test_process_tray_commands_handles_activate_existing(self):
        fake_app = mock.MagicMock()
        fake_app._tray_queue = queue.Queue()
        fake_app._tray_queue.put("activate_existing")

        cont = guard_mod.GuardApp._process_tray_commands(fake_app)

        self.assertTrue(cont)
        fake_app.add_log.assert_called_once()
        fake_app.panel.show.assert_called_once()
        fake_app._show_toast.assert_called_once_with(
            "MATCH",
            "PACS-RIS Guard 已在執行中",
            "已為您開啟目前執行中的控制面板",
            seconds=2.5,
        )


if __name__ == "__main__":
    unittest.main()
