"""Regression cases for date formatting and native window association."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

if sys.platform != "win32":
    raise unittest.SkipTest("the date overlay uses Windows window geometry")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ris_bridge"))
from pacs_date_overlay import _canonical_date, _positioned_panes
from read_g3_ports import StudyDatePane


class PanePlacementTests(unittest.TestCase):
    def test_dates_follow_native_windows_when_current_and_prior_swap(self):
        left, right = (-1600, 20, -800, 900), (800, 40, 1500, 780)
        windows = {11: (1, left, 1.25), 12: (2, right, 1.5)}
        with patch("pacs_date_overlay._pane_window", side_effect=lambda hwnd, _pid: windows[hwnd]):
            for newer, older in ((11, 12), (12, 11)):
                panes = (
                    StudyDatePane(newer, "2026-12-08 12:34:55", "study-new"),
                    StudyDatePane(older, "2024-02-29 13:52:04", "study-prior"),
                )
                labels = list(_positioned_panes(panes, 101))
                self.assertEqual(labels, [
                    (newer, *windows[newer], "2026-12-08"),
                    (older, *windows[older], "2024-02-29"),
                ])

    def test_same_study_labels_two_native_image_panes(self):
        panes = (StudyDatePane(11, "20260314", "study"), StudyDatePane(12, "20260314", "study"))
        with patch("pacs_date_overlay._pane_window", return_value=(1, (0, 0, 600, 800), 1.0)):
            labels = list(_positioned_panes(panes, 101))
            self.assertEqual([(hwnd, day) for hwnd, _, _, _, day in labels], [(11, "2026-03-14"), (12, "2026-03-14")])

    def test_conflicting_missing_and_hidden_panes_do_not_show_dates(self):
        panes = (
            StudyDatePane(11, "20261208", "study-new"),
            StudyDatePane(11, "20241208", "study-prior"),
            StudyDatePane(12, "", ""),
            StudyDatePane(13, "20261208", "study-new"),
        )
        with patch("pacs_date_overlay._pane_window", return_value=None) as identify_window:
            self.assertEqual(list(_positioned_panes(panes, 101)), [])
            identify_window.assert_called_once_with(13, 101)

    def test_date_inputs_accepted(self):
        for value in ("20240229", "2024-02-29", "2024/02/29", "2024.02.29", "2024-02-29 00:00:00"):
            with self.subTest(value=value):
                self.assertEqual(_canonical_date(value), "2024-02-29")

    def test_invalid_dates_and_malformed_timestamps_are_rejected(self):
        for value in ("20260229", "2099-13-22", "2026-12-08 25:34:00", "", "2026/12-08"):
            with self.subTest(value=value):
                self.assertEqual(_canonical_date(value), "")


class LabelLayoutTests(unittest.TestCase):
    # Text rows of the top-left INFINITT annotation, measured in screen px from
    # the pane top at 125%: (chart no bottom, date top, date bottom, time top).
    LAYOUTS = {
        "1x1": ((1080, 16, 2615, 1918), (68, 88, 106, 123)),
        "2x2": ((1848, 995, 2615, 1920), (40, 54, 60, 74)),
    }

    def test_label_covers_native_date_row_without_touching_name(self):
        from pacs_date_overlay import _date_pixels, _label_origin

        width, height, _ = _date_pixels("2026-12-08", 38)
        for layout, (rect, (chart_end, date_top, date_end, time_top)) in self.LAYOUTS.items():
            with self.subTest(layout=layout):
                x, y = _label_origin(rect, 1.25, width, height)
                top, bottom = y - rect[1], y - rect[1] + height
                self.assertGreater(top, chart_end)   # name and chart no stay visible
                self.assertLessEqual(top, date_top)  # native date is covered
                self.assertGreaterEqual(bottom, date_end)
                self.assertLessEqual(bottom, time_top + 1)
                self.assertEqual(x, rect[0] + 10)

    def test_layout_key_counts_the_pane_grid(self):
        from pacs_date_overlay import _layout_key

        two_by_two = [(1080, 41, 1846, 963), (1848, 41, 2615, 963), (1080, 995, 1846, 1920), (1848, 996, 2615, 1921)]
        self.assertEqual(_layout_key(two_by_two), "2x2")
        self.assertEqual(_layout_key([(1080, 16, 2615, 1918)]), "1x1")
        self.assertEqual(_layout_key([(0, 0, 766, 1902), (768, 1, 1535, 1902)]), "2x1")

    def test_saved_position_is_relative_to_the_pane_and_stays_inside_it(self):
        from pacs_date_overlay import _label_fraction, _label_origin

        big, small = (0, 0, 1535, 1902), (100, 200, 866, 1122)
        fraction = _label_fraction(big, 200, 30, 667, 936)
        self.assertEqual(_label_origin(big, 1.25, 200, 30, fraction), (667, 936))
        x, y = _label_origin(small, 1.25, 200, 30, fraction)
        self.assertAlmostEqual((x - 100) / (766 - 200), fraction[0], delta=0.01)
        self.assertAlmostEqual((y - 200) / (922 - 30), fraction[1], delta=0.01)
        self.assertEqual(_label_fraction(big, 200, 30, -50, 5000), (0.0, 1.0))
        self.assertEqual(_label_origin(small, 1.25, 200, 30, (1.0, 1.0)), (866 - 200, 1122 - 30))

    def test_label_is_semi_transparent(self):
        import pacs_date_overlay as overlay

        seen = []
        real = overlay._update_layer

        def capture(*args):
            seen.append(args[7]._obj.opacity & 0xFF)  # wintypes.BYTE is signed
            return real(*args)

        with patch("pacs_date_overlay._update_layer", side_effect=capture):
            hwnd = overlay._draw_label(0, -30000, -30000, 1, 1, b"\xff\xff\xff\xff")
        self.addCleanup(overlay._destroy_window, hwnd)
        self.assertTrue(hwnd)
        self.assertTrue(0 < seen[0] < 255)


class DraggingTests(unittest.TestCase):
    # Two 2x2 panes and one 1x1 pane, all far off screen.
    PANES = (
        (11, (-30000, -30000, -29234, -29078), "6x6"),
        (12, (-29232, -30000, -28466, -29078), "6x6"),
        (13, (-28000, -30000, -26465, -28098), "12x12"),
    )

    def setUp(self):
        from pacs_date_overlay import _LabelSet

        self.owner = _ForeignOwnerWindow()
        self.addCleanup(self.owner.close)
        self.saved = []
        self.labels = _LabelSet({"12x12": (0.5, 0.5)}, self.saved.append)
        self.addCleanup(self.labels.close)
        uncovered = patch("pacs_date_overlay._uncovered", return_value=True)
        uncovered.start()
        self.addCleanup(uncovered.stop)

    def sync(self):
        self.labels.sync([(pane, self.owner.hwnd, rect, 1.25, layout, "2026-12-08")
                          for pane, rect, layout in self.PANES])

    def offset(self, pane):
        label = self.labels.labels[pane]
        return label.x - label.rect[0], label.y - label.rect[1]

    def test_dragging_one_label_moves_every_label_of_that_layout(self):
        self.sync()
        untouched = self.offset(13)
        label = self.labels.labels[11]
        self.labels.drag_to(11, label.rect[0] + 300, label.rect[1] + 400)
        self.assertEqual(self.offset(11), (300, 400))
        self.assertEqual(self.offset(12), (300, 400))
        self.assertEqual(self.offset(13), untouched)
        self.labels.end_drag()
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(set(self.saved[0]), {"6x6", "12x12"})

    def test_dragged_position_survives_the_next_refresh(self):
        self.sync()
        label = self.labels.labels[12]
        self.labels.drag_to(12, label.rect[0] + 120, label.rect[1] + 640)
        self.labels.end_drag()
        self.sync()
        self.assertEqual(self.offset(11), (120, 640))
        self.assertEqual(self.offset(12), (120, 640))

    def test_mouse_drag_on_a_label_window_moves_the_layout_and_saves_once(self):
        import ctypes
        from ctypes import wintypes as w

        send = ctypes.WinDLL("user32").SendMessageW
        send.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.sync()
        label = self.labels.labels[11]
        start = (label.x + 5, label.y + 5)
        cursor = [start]

        def at(point_ref):
            point = ctypes.cast(point_ref, ctypes.POINTER(w.POINT)).contents
            point.x, point.y = cursor[0]
            return True

        with patch("pacs_date_overlay._cursor_pos", side_effect=at):
            send(label.hwnd, 0x0201, 1, 0)  # WM_LBUTTONDOWN
            cursor[0] = (start[0] + 50, start[1] + 200)
            send(label.hwnd, 0x0200, 1, 0)  # WM_MOUSEMOVE
            send(label.hwnd, 0x0202, 0, 0)  # WM_LBUTTONUP
        self.assertEqual(self.offset(12), self.offset(11))
        self.assertEqual(self.saved, [self.labels.positions])
        self.assertIn("6x6", self.saved[0])

    def test_labels_catch_the_mouse_so_they_can_be_dragged(self):
        import ctypes

        self.sync()
        style = ctypes.WinDLL("user32").GetWindowLongW(self.labels.labels[11].hwnd, -20)
        self.assertFalse(style & 0x20)  # not WS_EX_TRANSPARENT
        self.assertTrue(style & 0x08000000)  # WS_EX_NOACTIVATE: never takes focus from PACS


class _ForeignOwnerWindow:
    """A visible top-level window owned by another thread, standing in for PACS."""

    def __init__(self):
        import threading

        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(5)

    def _run(self):
        import ctypes
        from ctypes import wintypes as w

        user = ctypes.WinDLL("user32")
        user.CreateWindowExW.restype = w.HWND
        user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                         ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
        self.thread_id = ctypes.WinDLL("kernel32").GetCurrentThreadId()
        self.hwnd = user.CreateWindowExW(0x80, "STATIC", None, 0x80000000, -30000, -30000, 200, 200,
                                         None, None, None, None)
        user.ShowWindow(self.hwnd, 4)
        self._ready.set()
        msg = w.MSG()
        while user.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user.DispatchMessageW(ctypes.byref(msg))
        user.DestroyWindow(self.hwnd)

    def close(self):
        import ctypes

        ctypes.WinDLL("user32").PostThreadMessageW(self.thread_id, 0x0012, 0, 0)  # WM_QUIT
        self._thread.join(5)


class LabelWindowTests(unittest.TestCase):
    def setUp(self):
        import ctypes
        from ctypes import wintypes as w

        self.user = ctypes.WinDLL("user32")
        self.user.GetWindow.restype = w.HWND
        self.user.GetWindow.argtypes = [w.HWND, w.UINT]
        self.user.AttachThreadInput.argtypes = [w.DWORD, w.DWORD, w.BOOL]
        self.owner = _ForeignOwnerWindow()
        self.addCleanup(self.owner.close)

    def _label(self):
        from pacs_date_overlay import _destroy_window, _draw_label

        hwnd = _draw_label(self.owner.hwnd, -30000, -30000, 1, 1, b"\xff\xff\xff\xff")
        self.assertTrue(hwnd)
        self.addCleanup(_destroy_window, hwnd)
        return hwnd

    def test_label_does_not_join_the_pacs_input_queue(self):
        import ctypes

        self._label()
        me = ctypes.WinDLL("kernel32").GetCurrentThreadId()
        # Detaching succeeds only when the two threads share an input queue.
        self.assertFalse(self.user.AttachThreadInput(me, self.owner.thread_id, False))

    def test_label_returns_directly_above_pacs_after_pacs_is_raised(self):
        from pacs_date_overlay import _keep_above

        label = self._label()
        self.assertEqual(self.user.GetWindow(self.owner.hwnd, 3), label)  # GW_HWNDPREV
        self.user.SetWindowPos(self.owner.hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # HWND_TOP
        self.assertNotEqual(self.user.GetWindow(self.owner.hwnd, 3), label)
        _keep_above(self.owner.hwnd, {label})
        self.assertEqual(self.user.GetWindow(self.owner.hwnd, 3), label)


if __name__ == "__main__":
    unittest.main()
