"""Tests for local Guard diagnostic files and privacy boundaries."""

from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ris_bridge"))
from guard_diagnostics import Diagnostics


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "logs" / "guard.log"
        self.diag = Diagnostics()
        self.assertTrue(self.diag.start(self.path.parent, "test"))
        self.addCleanup(self.diag.close)

    def read(self):
        return self.path.read_text(encoding="utf8")

    def test_exception_has_location_but_no_values(self):
        try:
            try:
                raise TimeoutError("fake-patient-id")
            except TimeoutError as cause:
                raise RuntimeError("fake-report") from cause
        except RuntimeError as exc:
            self.diag.error("ris", exc)
            self.diag.error("ris", exc)
        self.diag.recovered("ris")
        log = self.read()
        self.assertIn("test_guard_diagnostics.py", log)
        self.assertEqual(log.count("ris error=RuntimeError cause=TimeoutError"), 1)
        self.assertIn("ris recovered", log)
        self.assertNotIn("fake-", log)

    def test_stalled_read_records_thread_then_recovers(self):
        release = threading.Event()
        entered = threading.Event()

        def blocked_read():
            secret = "fake-report"
            entered.set()
            release.wait(3)

        worker = threading.Thread(target=blocked_read, name="GuardPoll")
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            now = time.monotonic()
            self.diag.beat("poll")
            self.diag.beat("ui", 10)
            self.diag.check(now + 6)
            self.diag.check(now + 7)
            self.diag.beat("poll")
            self.diag.check(time.monotonic())
            log = self.read()
            self.assertEqual(log.count("poll stalled"), 1)
            self.assertNotIn("ui stalled", log)
            self.assertIn("GuardPoll:", log)
            self.assertIn("blocked_read", log)
            self.assertNotIn("fake-report", log)
            self.assertIn("poll responsive", log)
        finally:
            release.set()
            worker.join(1)

    def test_rotation_and_shutdown(self):
        handler = next(h for h in self.diag.log.handlers if hasattr(h, "maxBytes"))
        handler.maxBytes = 160
        for i in range(20):
            self.diag.log.info("test event %s", i)
        self.diag.close()
        self.assertIn("shutdown", self.read())
        self.assertEqual(len(list(self.path.parent.glob("guard.log*"))), 5)

    def test_unwritable_directory_does_not_prevent_startup(self):
        self.assertFalse(Diagnostics().start(self.path, "test"))
