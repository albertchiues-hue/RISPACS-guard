"""Regression tests for the Guard event loop, without real PACS or RIS data."""

import queue
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

if sys.platform != "win32":
    raise unittest.SkipTest("Guard is Windows-only")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ris_bridge"))
import pacs_ris_guard as guard


class GuardPollingTests(unittest.TestCase):
    def setUp(self):
        app = self.app = guard.GuardApp.__new__(guard.GuardApp)
        app.root = mock.Mock()
        app.tray = self.tray = mock.Mock()
        app._date_overlay = None
        app._closing = False
        app._requests = queue.Queue()
        app._results = queue.Queue()
        app._tray_queue = queue.Queue()
        app._update_queue = queue.Queue()
        app._pending_since = app._poll_error = None
        app.interval_ms = 300
        app.enable_intercept = app.check_accession = True
        app.logs = []
        app._apply_theme = mock.Mock()
        app._set_visible = mock.Mock()
        app._render_poll = mock.Mock()

    def test_tray_quit_during_blocked_read(self):
        app = self.app
        started = threading.Event()
        release = threading.Event()

        def blocked(*args):
            started.set()
            release.wait(3)

        with mock.patch.object(guard, "G3PacsSession") as session, mock.patch.object(
            guard, "poll_once", side_effect=blocked
        ):
            worker = threading.Thread(target=guard._poll_worker,
                args=(None, app._requests, app._results), daemon=True)
            worker.start()
            try:
                app.poll()
                self.assertTrue(started.wait(1))
                app.poll()
                self.assertTrue(app._requests.empty())
                app.root.after.reset_mock()
                app._tray_queue.put("quit")
                app._service_tray()
                app.root.destroy.assert_called_once()
                self.tray.stop.assert_called_once()
                app.root.after.assert_not_called()
                self.assertTrue(worker.is_alive())
                session.return_value.__exit__.assert_not_called()
            finally:
                release.set()
                worker.join(1)
            self.assertFalse(worker.is_alive())
            session.return_value.__exit__.assert_called_once()

    def test_worker_recovers_after_pacs_exception(self):
        app = self.app
        options = (True, True)
        result = ({}, None, {})
        for request in (options, options, None):
            app._requests.put(request)
        with mock.patch.object(guard, "G3PacsSession"), mock.patch.object(
            guard, "poll_once", side_effect=[RuntimeError("private"), result]
        ):
            guard._poll_worker(None, app._requests, app._results)
        self.assertEqual(app._results.get_nowait(), (options, None, "RuntimeError"))
        self.assertEqual(app._results.get_nowait(), (options, result, None))

    def test_timeout_discards_late_result_and_recovers(self):
        app = self.app
        app.poll()
        app._pending_since -= 6
        app.poll()
        self.assertTrue(app._poll_error)
        app._set_visible.assert_called_with(True)
        response = ((True, True), ({}, None, {}), None)
        app._results.put(response)
        app.poll()
        app._render_poll.assert_not_called()
        app.poll()
        app._results.put(response)
        app.poll()
        app._render_poll.assert_called_once()
        self.assertIsNone(app._poll_error)

    def test_render_error_does_not_stop_scheduling(self):
        app = self.app
        app.poll()
        app._results.put(((True, True), ({}, None, {}), None))
        app._render_poll.side_effect = ValueError("private")
        app.poll()
        app.root.after.assert_called_with(300, app.poll)
        self.assertEqual(app._poll_error, "ValueError")
        self.assertNotIn("private", str(app.logs))

    def test_settings_change_discards_pending_result(self):
        app = self.app
        app.poll()
        app.check_accession = False
        app._results.put(((True, True), ({}, None, {}), None))
        app.poll()
        app._render_poll.assert_not_called()
        app.root.after.assert_called_with(0, app.poll)
