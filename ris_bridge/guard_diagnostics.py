"""Local Guard diagnostics. Never format exception messages, source lines or locals."""

import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import threading
import time
import traceback


def _locations(frames):
    return " > ".join(
        f"{os.path.basename(frame.f_code.co_filename)}:{line}:{frame.f_code.co_name}"
        for frame, line in frames
    )


class Diagnostics:
    def __init__(self):
        self.log = logging.Logger("Guard", logging.INFO)
        self.log.addHandler(logging.NullHandler())
        self._stop = threading.Event()
        self._thread = None
        self._errors = {}
        self._deadlines = {}
        self._stalled = {}
        self._heartbeat = 0
        self._lock = threading.Lock()

    def start(self, directory, version):
        try:
            directory = Path(directory)
            directory.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                directory / "guard.log", maxBytes=1024 * 1024, backupCount=4, encoding="utf-8"
            )
        except OSError:
            return False
        handler.setFormatter(logging.Formatter(
            "%(asctime)s pid=%(process)d %(threadName)s %(levelname)s %(message)s"
        ))
        self.log.addHandler(handler)
        self.log.info("start version=%s", version)
        self._old_hooks = threading.excepthook, sys.unraisablehook
        threading.excepthook = lambda args: self.error("thread", args.exc_value)
        sys.unraisablehook = lambda args: self.error("callback", args.exc_value)
        self.beat("ui")
        self._heartbeat = time.monotonic()
        self._thread = threading.Thread(target=self._watch, name="GuardWatch", daemon=True)
        self._thread.start()
        return True

    def close(self):
        if self._thread is None:
            return
        self._stop.set()
        self._thread.join(timeout=1)
        threading.excepthook, sys.unraisablehook = self._old_hooks
        self.log.info("shutdown")
        for handler in self.log.handlers[:]:
            if isinstance(handler, RotatingFileHandler):
                self.log.removeHandler(handler)
                handler.close()
        self._thread = None

    def error(self, component, exc):
        if self._thread is None or exc is None:
            return
        cause = exc.__cause__ or exc
        signature = (type(exc).__name__, type(cause).__name__, getattr(cause, "winerror", None))
        now = time.monotonic()
        with self._lock:
            previous, last = self._errors.get(component, (None, 0))
            if previous == signature and now - last < 60:
                return
            self._errors[component] = (signature, now)
        self.log.error("%s error=%s cause=%s winerror=%s stack=%s", component, *signature,
                       _locations(traceback.walk_tb(exc.__traceback__)))

    def recovered(self, component):
        with self._lock:
            previous = self._errors.pop(component, None)
        if previous:
            self.log.info("%s recovered", component)

    def beat(self, component, delay=0):
        # Allow for the configured interval between scheduled polls.
        with self._lock:
            self._deadlines[component] = time.monotonic() + delay

    def _watch(self):
        while not self._stop.wait(1):
            self.check(time.monotonic())

    def check(self, now):
        with self._lock:
            deadlines = self._deadlines.copy()
        for component, due in deadlines.items():
            if now - due < 5:
                if self._stalled.pop(component, None) is not None:
                    self.log.info("%s responsive", component)
                continue
            if component in self._stalled and now - self._stalled[component] < 60:
                continue
            self._stalled[component] = now
            names = {t.ident: t.name for t in threading.enumerate()}
            stacks = [
                f"{names.get(ident, ident)}: {_locations(traceback.walk_stack(frame))}"
                for ident, frame in sys._current_frames().items()
                if ident != threading.get_ident()
            ]
            self.log.warning("%s stalled %.1fs\n%s", component, now - due, "\n".join(stacks))
        if now - self._heartbeat >= 60:
            self._heartbeat = now
            self.log.info("heartbeat stalled=%s", ",".join(self._stalled) or "none")


diagnostics = Diagnostics()
