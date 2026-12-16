"""StudyDate labels for visible INFINITT G3 image panes.

Dragging a label moves the labels of every pane in the same layout alike, and
the position is kept per layout.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes as w
from collections import Counter
from datetime import date, datetime
from functools import lru_cache
import re
import threading
from typing import Callable

from guard_diagnostics import diagnostics
from read_g3_ports import G3PacsSession, StudyDatePane


Rect = tuple[int, int, int, int]
Fraction = tuple[float, float]

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
SW_SHOWNOACTIVATE = 4
GA_ROOT = 2
PM_REMOVE = 1
ULW_ALPHA = 2
GW_HWNDPREV = 3
GWL_EXSTYLE = -20
HWND_TOP = 0
# INFINITT prints name / chart no / date / time down each pane's top-left
# corner, in a font that grows with the pane. The label covers the native date
# row so the patient name stays readable. Its centre, in screen px below the
# pane top, was measured as 97 for a 1902 px pane (1x1) and 57 for 922 (2x2).
DATE_ROW_BASE, DATE_ROW_PER_PX = 19.4, 40 / 980
LABEL_OPACITY = 170  # of 255
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER = 0x0001, 0x0002, 0x0004
SWP_NOACTIVATE, SWP_NOOWNERZORDER = 0x0010, 0x0200
WM_MOUSEACTIVATE, MA_NOACTIVATE = 0x0021, 3
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_CAPTURECHANGED = 0x0200, 0x0201, 0x0202, 0x0215
IDC_SIZEALL = 32646
QS_ALLINPUT = 0x04FF
LABEL_STYLE = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
LABEL_CLASS = "PacsRisGuardStudyDate"
# Pane edges closer than this (screen px) belong to the same grid column/row.
GRID_TOLERANCE = 8


class _BlendFunction(ctypes.Structure):
    _fields_ = [("op", w.BYTE), ("flags", w.BYTE), ("opacity", w.BYTE), ("alpha_format", w.BYTE)]


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("size", w.DWORD), ("width", w.LONG), ("height", w.LONG),
        ("planes", w.WORD), ("bit_count", w.WORD), ("compression", w.DWORD),
        ("image_size", w.DWORD), ("x_ppm", w.LONG), ("y_ppm", w.LONG),
        ("colors_used", w.DWORD), ("colors_important", w.DWORD),
    ]


def _bind(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype = result
    fn.argtypes = args
    return fn


_user = ctypes.WinDLL("user32", use_last_error=True)
_gdi = ctypes.WinDLL("gdi32", use_last_error=True)
_window_pid = _bind(_user, "GetWindowThreadProcessId", w.DWORD, w.HWND, ctypes.POINTER(w.DWORD))
_visible = _bind(_user, "IsWindowVisible", w.BOOL, w.HWND)
_minimized = _bind(_user, "IsIconic", w.BOOL, w.HWND)
_enabled = _bind(_user, "IsWindowEnabled", w.BOOL, w.HWND)
_client_rect = _bind(_user, "GetClientRect", w.BOOL, w.HWND, ctypes.POINTER(w.RECT))
_client_to_screen = _bind(_user, "ClientToScreen", w.BOOL, w.HWND, ctypes.POINTER(w.POINT))
_ancestor = _bind(_user, "GetAncestor", w.HWND, w.HWND, w.UINT)
_is_child = _bind(_user, "IsChild", w.BOOL, w.HWND, w.HWND)
_is_window = _bind(_user, "IsWindow", w.BOOL, w.HWND)
_window_at = _bind(_user, "WindowFromPoint", w.HWND, w.POINT)
_create_window = _bind(
    _user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID,
)
_show_window = _bind(_user, "ShowWindow", w.BOOL, w.HWND, ctypes.c_int)
_destroy_window = _bind(_user, "DestroyWindow", w.BOOL, w.HWND)
_get_window = _bind(_user, "GetWindow", w.HWND, w.HWND, w.UINT)
_window_long = _bind(_user, "GetWindowLongW", w.LONG, w.HWND, ctypes.c_int)
_cursor_pos = _bind(_user, "GetCursorPos", w.BOOL, ctypes.POINTER(w.POINT))
_set_capture = _bind(_user, "SetCapture", w.HWND, w.HWND)
_release_capture = _bind(_user, "ReleaseCapture", w.BOOL)
_load_cursor = _bind(_user, "LoadCursorW", w.HANDLE, w.HINSTANCE, w.LPVOID)
_msg_wait = _bind(_user, "MsgWaitForMultipleObjects", w.DWORD, w.DWORD, ctypes.c_void_p, w.BOOL, w.DWORD, w.DWORD)
_WNDPROC = ctypes.WINFUNCTYPE(w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class _WndClassEx(ctypes.Structure):
    _fields_ = [
        ("size", w.UINT), ("style", w.UINT), ("wndproc", _WNDPROC), ("cls_extra", ctypes.c_int),
        ("wnd_extra", ctypes.c_int), ("instance", w.HINSTANCE), ("icon", w.HICON), ("cursor", w.HANDLE),
        ("background", w.HBRUSH), ("menu_name", w.LPCWSTR), ("class_name", w.LPCWSTR), ("small_icon", w.HICON),
    ]


_register_class = _bind(_user, "RegisterClassExW", w.ATOM, ctypes.POINTER(_WndClassEx))
_default_proc = _bind(_user, "DefWindowProcW", w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_module_handle = _bind(ctypes.WinDLL("kernel32"), "GetModuleHandleW", w.HMODULE, w.LPCWSTR)
_set_window_pos = _bind(
    _user, "SetWindowPos", w.BOOL, w.HWND, w.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT,
)
_update_layer = _bind(
    _user, "UpdateLayeredWindow", w.BOOL, w.HWND, w.HDC, ctypes.POINTER(w.POINT),
    ctypes.POINTER(w.SIZE), w.HDC, ctypes.POINTER(w.POINT), w.DWORD,
    ctypes.POINTER(_BlendFunction), w.DWORD,
)
_peek = _bind(_user, "PeekMessageW", w.BOOL, ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT)
_dispatch = _bind(_user, "DispatchMessageW", w.LPARAM, ctypes.POINTER(w.MSG))
_create_dc = _bind(_gdi, "CreateCompatibleDC", w.HDC, w.HDC)
_delete_dc = _bind(_gdi, "DeleteDC", w.BOOL, w.HDC)
_create_dib = _bind(
    _gdi, "CreateDIBSection", w.HBITMAP, w.HDC, ctypes.POINTER(_BitmapInfoHeader),
    w.UINT, ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.DWORD,
)
_select_object = _bind(_gdi, "SelectObject", w.HGDIOBJ, w.HDC, w.HGDIOBJ)
_delete_object = _bind(_gdi, "DeleteObject", w.BOOL, w.HGDIOBJ)

if hasattr(_user, "SetThreadDpiAwarenessContext"):
    _set_thread_dpi = _bind(_user, "SetThreadDpiAwarenessContext", w.HANDLE, w.HANDLE)
else:
    _set_thread_dpi = None
if hasattr(_user, "PhysicalToLogicalPointForPerMonitorDPI"):
    _to_logical = _bind(_user, "PhysicalToLogicalPointForPerMonitorDPI", w.BOOL, w.HWND, ctypes.POINTER(w.POINT))
else:
    _to_logical = None


def _client_bounds(hwnd: int) -> tuple[Rect, Rect] | None:
    rect = w.RECT()
    if not _client_rect(hwnd, ctypes.byref(rect)) or rect.right <= 0 or rect.bottom <= 0:
        return None
    start, end = w.POINT(0, 0), w.POINT(rect.right, rect.bottom)
    if not all(_client_to_screen(hwnd, ctypes.byref(p)) for p in (start, end)):
        return None
    screen = (start.x, start.y, end.x, end.y)
    if _to_logical and all(_to_logical(hwnd, ctypes.byref(p)) for p in (start, end)):
        return screen, (start.x, start.y, end.x, end.y)
    return screen, screen


def _pane_window(hwnd: int, pid: int) -> tuple[int, Rect, float] | None:
    """Validate the native image window and use its actual screen coordinates."""
    owner = _ancestor(hwnd, GA_ROOT)
    if not owner or owner == hwnd or _minimized(owner) or not _visible(hwnd):
        return None
    for window in (hwnd, owner):
        window_pid = w.DWORD()
        if not _enabled(window) or not _window_pid(window, ctypes.byref(window_pid)) or window_pid.value != pid:
            return None
    bounds = _client_bounds(hwnd)
    if bounds is None:
        return None
    screen, logical = bounds
    scale = (screen[2] - screen[0]) / max(1, logical[2] - logical[0])
    return owner, screen, scale


def _canonical_date(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}", value):
        try:
            return datetime.fromisoformat(value).date().isoformat()
        except ValueError:
            return ""
    if re.fullmatch(r"[0-9]{8}", value):
        value = f"{value[:4]}-{value[4:6]}-{value[6:]}"
    elif re.fullmatch(r"[0-9]{4}([./-])[0-9]{2}\1[0-9]{2}", value):
        value = value.replace("/", "-").replace(".", "-")
    else:
        return ""
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ""


def _positioned_panes(panes: tuple[StudyDatePane, ...], pid: int):
    occurrences = Counter(pane.hwnd for pane in panes)
    for pane in panes:
        if occurrences[pane.hwnd] != 1:
            continue
        value = _canonical_date(pane.study_date)
        if value and (window := _pane_window(pane.hwnd, pid)):
            owner, rect, scale = window
            yield pane.hwnd, owner, rect, scale, value


def _located_panes(panes: tuple[StudyDatePane, ...], pid: int):
    """Add each pane's layout, the grid of all visible panes in its PACS window."""
    grids: dict[int, list[Rect]] = {}
    for pane in panes:
        window = _pane_window(pane.hwnd, pid)
        if window:
            grids.setdefault(window[0], []).append(window[1])
    layouts = {owner: _layout_key(rects) for owner, rects in grids.items()}
    for pane, owner, rect, scale, value in _positioned_panes(panes, pid):
        if owner in layouts:
            yield pane, owner, rect, scale, layouts[owner], value


def _layout_key(rects: list[Rect]) -> str:
    """'columns x rows' of the pane grid, e.g. '2x2'."""
    def count(edges):
        edges = sorted(edges)
        return 1 + sum(1 for a, b in zip(edges, edges[1:]) if b - a > GRID_TOLERANCE)
    return f"{count(r[0] for r in rects)}x{count(r[1] for r in rects)}"


@lru_cache(maxsize=64)
def _date_pixels(value: str, size: int) -> tuple[int, int, bytes]:
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype("segoeuib.ttf", size)
    stroke = max(1, round(size / 14))
    measure = ImageDraw.Draw(Image.new("L", (1, 1)))
    l, t, r, b = measure.textbbox((0, 0), value, font=font, stroke_width=stroke)
    width, height = r - l, b - t
    white = Image.new("L", (width, height))
    alpha = Image.new("L", (width, height))
    ImageDraw.Draw(white).text((-l, -t), value, font=font, fill=255)
    ImageDraw.Draw(alpha).text((-l, -t), value, font=font, fill=255, stroke_width=stroke, stroke_fill=255)
    # The white glyph supplies all three premultiplied color channels. The
    # wider silhouette adds opaque black around it; B and R are identical.
    bgra = Image.merge("RGBA", (white, white, white, alpha)).tobytes()
    return width, height, bgra


def _label_origin(rect: Rect, scale: float, width: int, height: int, fraction: Fraction | None = None) -> tuple[int, int]:
    """Top-left of a label: over the native date row, or where the user dragged it."""
    left, top, right, bottom = rect
    if fraction is None:
        x = left + max(6, round(8 * scale))
        y = top + round(DATE_ROW_BASE + DATE_ROW_PER_PX * (bottom - top)) - height // 2
    else:
        x = left + round(fraction[0] * (right - left - width))
        y = top + round(fraction[1] * (bottom - top - height))
    return min(max(x, left), max(left, right - width)), min(max(y, top), max(top, bottom - height))


def _label_fraction(rect: Rect, width: int, height: int, x: int, y: int) -> Fraction:
    """Where a label sits in its pane: 0 at the top/left edge, 1 at the bottom/right."""
    left, top, right, bottom = rect
    return (
        min(1.0, max(0.0, (x - left) / max(1, right - left - width))),
        min(1.0, max(0.0, (y - top) / max(1, bottom - top - height))),
    )


def _uncovered(hwnd: int, x: int, y: int, width: int, height: int, ignore=frozenset()) -> bool:
    corners = ((x, y), (x + width - 1, y), (x, y + height - 1), (x + width - 1, y + height - 1))
    for px, py in (*corners, (x + width // 2, y + height // 2)):
        hit = _window_at(w.POINT(px, py))
        if hit in ignore:
            continue  # our own label, which sits directly above PACS
        if not hit or (hit != hwnd and not _is_child(hwnd, hit)):
            return False
    return True


def _keep_above(owner: int, labels: set[int]) -> None:
    """Restack labels directly above the PACS window they belong to.

    Labels are deliberately not owned by the PACS window: a cross-process owner
    makes Windows join the two threads' input queues, which stalls PACS input
    on this overlay thread.
    """
    above = _get_window(owner, GW_HWNDPREV)
    while above in labels:
        labels = labels - {above}
        above = _get_window(above, GW_HWNDPREV)
    if not labels:
        return
    # Inserting below a topmost window would make the label topmost too.
    after = above if above and not (_window_long(above, GWL_EXSTYLE) & WS_EX_TOPMOST) else HWND_TOP
    for hwnd in labels:
        _set_window_pos(hwnd, after, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER)


_handlers: dict[int, "_LabelSet"] = {}
_class_registered = False


def _label_proc(hwnd, message, wparam, lparam):
    labels = _handlers.get(hwnd)
    try:
        if labels is not None and labels.handle(hwnd, message):
            return MA_NOACTIVATE if message == WM_MOUSEACTIVATE else 0
    except Exception:
        pass
    return _default_proc(hwnd, message, wparam, lparam)


_label_proc_ref = _WNDPROC(_label_proc)


def _create_label() -> int | None:
    global _class_registered
    if not _class_registered:
        cls = _WndClassEx(
            ctypes.sizeof(_WndClassEx), 0, _label_proc_ref, 0, 0, _module_handle(None), None,
            _load_cursor(None, ctypes.c_void_p(IDC_SIZEALL)), None, None, LABEL_CLASS, None,
        )
        _class_registered = bool(_register_class(ctypes.byref(cls))) or ctypes.get_last_error() == 1410
    return _create_window(LABEL_STYLE, LABEL_CLASS, None, WS_POPUP, 0, 0, 1, 1, None, None, None, None)


def _render(hwnd: int, x: int, y: int, width: int, height: int, pixels: bytes, opacity: int = LABEL_OPACITY) -> bool:
    """Paint the label bitmap and place the window at (x, y)."""
    dc = _create_dc(None)
    if not dc:
        return False
    try:
        header = _BitmapInfoHeader(ctypes.sizeof(_BitmapInfoHeader), width, -height, 1, 32)
        bits = ctypes.c_void_p()
        bitmap = _create_dib(dc, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        if not bitmap:
            return False
        previous = _select_object(dc, bitmap)
        try:
            if not previous:
                return False
            ctypes.memmove(bits, pixels, len(pixels))
            return bool(_update_layer(
                hwnd, None, ctypes.byref(w.POINT(x, y)), ctypes.byref(w.SIZE(width, height)),
                dc, ctypes.byref(w.POINT(0, 0)), 0, ctypes.byref(_BlendFunction(0, 0, opacity, 1)), ULW_ALPHA,
            ))
        finally:
            if previous:
                _select_object(dc, previous)
            _delete_object(bitmap)
    finally:
        _delete_dc(dc)


def _draw_label(owner: int, x: int, y: int, width: int, height: int, pixels: bytes) -> int | None:
    hwnd = _create_label()
    if not hwnd:
        return None
    if not _render(hwnd, x, y, width, height, pixels):
        _destroy_window(hwnd)
        return None
    _keep_above(owner, {hwnd})
    _show_window(hwnd, SW_SHOWNOACTIVATE)
    return hwnd


class _Label:
    def __init__(self, hwnd: int, owner: int):
        self.hwnd, self.owner = hwnd, owner
        self.rect: Rect = (0, 0, 0, 0)
        self.scale, self.layout, self.look = 1.0, "", None
        self.x = self.y = self.width = self.height = 0


class _LabelSet:
    """The label windows of one overlay thread, keyed by PACS pane window."""

    def __init__(self, positions: dict[str, Fraction], on_change: Callable[[dict[str, Fraction]], None]):
        self.positions = dict(positions)
        self.on_change = on_change
        self.labels: dict[int, _Label] = {}
        self._drag: tuple[int, int, int] | None = None  # pane, cursor offset x, y
        self._moved = False

    def _windows(self) -> set[int]:
        return {label.hwnd for label in self.labels.values()}

    def sync(self, panes) -> None:
        """Show a label on each (pane, owner, rect, scale, layout, value); drop the rest."""
        seen = set()
        dragging = self._drag[0] if self._drag else None
        for pane, owner, rect, scale, layout, value in panes:
            left, top, right, bottom = rect
            inset = max(6, round(8 * scale))
            size = max(14, min(round(30 * scale), (right - left - 2 * inset) // 7))
            width, height, pixels = _date_pixels(value, size)
            if width > right - left or height > bottom - top:
                continue
            label = self.labels.get(pane)
            if label and label.owner != owner:
                self._destroy(pane)
                label = None
            if label and pane == dragging:
                seen.add(pane)
                continue
            x, y = _label_origin(rect, scale, width, height, self.positions.get(layout))
            if not _uncovered(pane, x, y, width, height, self._windows()):
                continue
            if label is None:
                hwnd = _create_label()
                if not hwnd:
                    continue
                label = self.labels[pane] = _Label(hwnd, owner)
                _handlers[hwnd] = self
            label.rect, label.scale, label.layout = rect, scale, layout
            look = (value, size)
            if label.look != look:
                if not _render(label.hwnd, x, y, width, height, pixels):
                    self._destroy(pane)
                    continue
                if label.look is None:
                    _keep_above(owner, {label.hwnd})
                    _show_window(label.hwnd, SW_SHOWNOACTIVATE)
                label.look, label.x, label.y, label.width, label.height = look, x, y, width, height
            elif (x, y) != (label.x, label.y):
                self._move(label, x, y)
            seen.add(pane)
        for pane in self.labels.keys() - seen:
            self._destroy(pane)
        for owner in {label.owner for label in self.labels.values()}:
            _keep_above(owner, {label.hwnd for label in self.labels.values() if label.owner == owner})

    def drag_to(self, pane: int, x: int, y: int) -> None:
        """Put this pane's label at (x, y) and move every label of its layout alike."""
        label = self.labels[pane]
        fraction = _label_fraction(label.rect, label.width, label.height, x, y)
        self.positions[label.layout] = fraction
        self._moved = True
        for other in self.labels.values():
            if other.layout == label.layout:
                self._move(other, *_label_origin(other.rect, other.scale, other.width, other.height, fraction))

    def end_drag(self) -> None:
        self._drag = None
        if self._moved:
            self._moved = False
            self.on_change(dict(self.positions))

    def handle(self, hwnd: int, message: int) -> bool:
        if message == WM_MOUSEACTIVATE:
            return True
        pane = next((pane for pane, label in self.labels.items() if label.hwnd == hwnd), None)
        if pane is None:
            return False
        point = w.POINT()
        if message == WM_LBUTTONDOWN and _cursor_pos(ctypes.byref(point)):
            label = self.labels[pane]
            self._drag = (pane, point.x - label.x, point.y - label.y)
            _set_capture(hwnd)
        elif message == WM_MOUSEMOVE and self._drag and self._drag[0] == pane and _cursor_pos(ctypes.byref(point)):
            self.drag_to(pane, point.x - self._drag[1], point.y - self._drag[2])
        elif message == WM_LBUTTONUP and self._drag:
            _release_capture()  # sends WM_CAPTURECHANGED, which ends the drag
        elif message == WM_CAPTURECHANGED:
            self.end_drag()
        else:
            return False
        return True

    def _move(self, label: _Label, x: int, y: int) -> None:
        _set_window_pos(label.hwnd, None, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
        label.x, label.y = x, y

    def _destroy(self, pane: int) -> None:
        label = self.labels.pop(pane)
        _handlers.pop(label.hwnd, None)
        _destroy_window(label.hwnd)

    def close(self) -> None:
        for pane in list(self.labels):
            self._destroy(pane)


class PacsDateOverlay:
    """Run separately from Guard's RIS requests so a stalled RIS can't keep labels stale."""

    def __init__(
        self,
        positions: dict[str, Fraction] | None = None,
        on_positions_changed: Callable[[dict[str, Fraction]], None] | None = None,
    ):
        self._positions = dict(positions or {})
        self._on_change = on_positions_changed or (lambda _positions: None)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="PACS study date overlay", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1)

    def _run(self) -> None:
        if _set_thread_dpi:
            _set_thread_dpi(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        labels = _LabelSet(self._positions, self._on_change)
        last = None
        msg = w.MSG()
        with G3PacsSession() as pacs:
            try:
                while not self._stop.is_set():
                    while _peek(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                        _dispatch(ctypes.byref(msg))
                    found = []
                    try:
                        panes = pacs.read_study_date_panes()
                        snapshot = (pacs.pid, panes)
                        if pacs.pid and panes and snapshot == last:
                            found = list(_located_panes(panes, pacs.pid))
                        last = snapshot
                    except (RuntimeError, OSError) as exc:
                        diagnostics.error("overlay", exc)
                        last = None
                    else:
                        diagnostics.recovered("overlay")
                    labels.sync(found)
                    # Wake early for mouse input so dragging stays smooth.
                    _msg_wait(0, None, False, 150 if pacs.pid else 500, QS_ALLINPUT)
            finally:
                labels.close()
                _date_pixels.cache_clear()
