#!/usr/bin/env python3
"""
INFINITT PACS <-> Java 1.4.2 RIS Smart Mismatch Guard
----------------------------------------------------
Event-driven patient & accession-number mismatch protection:
    1. Silent while merely viewing another patient/exam on PACS (no passive alerts).
    2. Typing / editing while PACS != RIS -> immediately pops non-focus-stealing
       warning banner (WS_EX_NOACTIVATE) + optional beep.
    3. Pressing Save/Send ("存檔(F2)" / "存檔發送(F3)") while mismatched ->
       intercepted inside Java RIS with a modal confirmation dialog defaulting
       to Cancel (Level 2 protection). Fail-open if PACS is closed or guard stops.
    4. Pure-Win32 System Tray icon lets you toggle Accession Number checking,
       F2/F3 interception, and beep anytime without restarting RIS.

Usage:
    python pacs_ris_guard.py
    python pacs_ris_guard.py --beep
    python pacs_ris_guard.py --no-check-accession
    python pacs_ris_guard.py --cli
    python pacs_ris_guard.py --once --cli
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
import queue
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PARENT_DIR = os.path.dirname(SCRIPT_DIR)
if PARENT_DIR not in sys.path:
    sys.path.insert(0, PARENT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from read_g3_ports import G3PacsSession, PortInfo  # noqa: E402
from pacs_date_overlay import PacsDateOverlay  # noqa: E402
from guard_diagnostics import diagnostics  # noqa: E402
from ris_client import RisBridgeClient  # noqa: E402

APP_VERSION = "v3.3.2"
APP_TITLE = "PACS-RIS Guard"
GITHUB_REPO = "albertchiues-hue/RISPACS-guard"
GITHUB_API_LATEST = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_REG_NAME = "RadSoonPacsRisGuard"


def parse_semver(tag: str) -> Tuple[int, ...]:
    """Parse version tags like 'v3.1.0' or '3.10.2' into integer tuples for safe comparison."""
    s = (tag or "").strip().lstrip("vV")
    nums = [int(m) for m in re.findall(r"\d+", s)]
    return tuple(nums) if nums else (0,)


def check_for_update(
    current_version: str = APP_VERSION,
    api_url: str = GITHUB_API_LATEST,
    timeout: float = 6.0,
) -> Dict[str, Any]:
    """Query GitHub Releases latest endpoint for a newer PACS-RIS Guard release."""
    cur_norm = current_version if str(current_version).startswith(("v", "V")) else f"v{current_version}"
    base: Dict[str, Any] = {
        "ok": False,
        "has_update": False,
        "current_version": cur_norm,
        "latest_version": "",
        "download_url": "",
        "asset_name": "",
        "asset_size": 0,
        "sha256": "",
        "release_url": f"https://github.com/{GITHUB_REPO}/releases",
        "notes": "",
        "error": "",
    }
    try:
        req = urllib.request.Request(
            api_url,
            headers={
                "User-Agent": f"RadSoon-PacsRisGuard/{cur_norm}",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        base["error"] = f"GitHub API HTTP {exc.code}"
        return base
    except Exception as exc:
        base["error"] = str(exc)
        return base

    tag = str(data.get("tag_name") or "").strip()
    latest_norm = tag if tag.startswith(("v", "V")) else (f"v{tag}" if tag else "")
    assets = data.get("assets") or []

    chosen = None
    for a in assets:
        name = str(a.get("name") or "")
        if name.lower().endswith("-setup.exe"):
            chosen = a
            break
    if chosen is None:
        for a in assets:
            name = str(a.get("name") or "")
            if name.lower().endswith(".exe"):
                chosen = a
                break

    dl_url = str(chosen.get("browser_download_url") or "") if chosen else ""
    asset_name = str(chosen.get("name") or "") if chosen else ""
    asset_size = int(chosen.get("size") or 0) if chosen else 0
    digest = str(chosen.get("digest") or "") if chosen else ""
    sha256 = digest.split(":", 1)[1].strip() if digest.lower().startswith("sha256:") else ""

    has_update = bool(tag) and (parse_semver(tag) > parse_semver(cur_norm))
    return {
        "ok": True,
        "has_update": has_update,
        "current_version": cur_norm,
        "latest_version": latest_norm,
        "download_url": dl_url,
        "asset_name": asset_name,
        "asset_size": asset_size,
        "sha256": sha256,
        "release_url": str(data.get("html_url") or base["release_url"]),
        "notes": str(data.get("body") or ""),
        "error": "",
    }


def download_and_verify_update(
    download_url: str,
    asset_name: str = "PacsRisGuard-Setup.exe",
    expected_sha256: str = "",
    progress_cb: Optional[Callable[[int, int], None]] = None,
    timeout: float = 30.0,
) -> str:
    """Download installer asset to %TEMP% and verify its SHA-256 digest if available."""
    if not download_url:
        raise ValueError("缺少安裝程式下載網址")
    safe_name = os.path.basename(asset_name or "PacsRisGuard-Setup.exe") or "PacsRisGuard-Setup.exe"
    upd_dir = os.path.join(tempfile.gettempdir(), "RadSoon-PacsRisGuard-Update")
    os.makedirs(upd_dir, exist_ok=True)
    dst_path = os.path.join(upd_dir, safe_name)

    req = urllib.request.Request(
        download_url,
        headers={
            "User-Agent": f"RadSoon-PacsRisGuard/{APP_VERSION}",
            "Accept": "application/octet-stream",
        },
    )
    h = hashlib.sha256()
    downloaded = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        with open(dst_path, "wb") as f:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                downloaded += len(chunk)
                if progress_cb:
                    progress_cb(downloaded, total)

    actual_sha = h.hexdigest().lower()
    exp = (expected_sha256 or "").strip().lower()
    if exp and actual_sha != exp:
        try:
            os.remove(dst_path)
        except OSError:
            pass
        raise ValueError("SHA-256 驗證失敗，已中止更新")
    return dst_path


def launch_installer_upgrade(installer_path: str) -> bool:
    """Launch the downloaded Setup.exe in /upgrade mode with UAC elevation."""
    if sys.platform != "win32":
        return False
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            installer_path,
            "/upgrade",
            os.path.dirname(installer_path),
            1,
        )
        if int(rc) > 32:
            return True
    except Exception:
        pass
    try:
        import subprocess
        subprocess.Popen([installer_path, "/upgrade"], cwd=os.path.dirname(installer_path))
        return True
    except Exception:
        return False


def _default_settings_file() -> str:
    if getattr(sys, "frozen", False):
        local_app = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
        cfg_dir = os.path.join(local_app, "RadSoon-PacsRisGuard")
        os.makedirs(cfg_dir, exist_ok=True)
        return os.path.join(cfg_dir, "guard_settings.json")
    return os.path.join(SCRIPT_DIR, "guard_settings.json")


SETTINGS_FILE = _default_settings_file()


def get_asset_path(filename: str) -> Optional[str]:
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "assets", filename))
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), "assets", filename))
    candidates.append(os.path.join(SCRIPT_DIR, "assets", filename))
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return None


def enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def get_autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    py_dir = os.path.dirname(sys.executable)
    pyw = os.path.join(py_dir, "pythonw.exe")
    exe = pyw if os.path.isfile(pyw) else sys.executable
    return f'"{exe}" "{os.path.abspath(__file__)}"'


def get_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, AUTOSTART_REG_PATH, 0, winreg.KEY_READ) as k:
                    val, _ = winreg.QueryValueEx(k, AUTOSTART_REG_NAME)
                    if val and str(val).strip():
                        return True
            except FileNotFoundError:
                continue
            except OSError:
                continue
        return False
    except Exception:
        return False


def set_autostart_enabled(enabled: bool) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        if enabled:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, AUTOSTART_REG_NAME, 0, winreg.REG_SZ, get_autostart_command())
            return True

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_SET_VALUE) as k:
                try:
                    winreg.DeleteValue(k, AUTOSTART_REG_NAME)
                except FileNotFoundError:
                    pass
        except FileNotFoundError:
            pass

        hklm_present = False
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, AUTOSTART_REG_PATH, 0, winreg.KEY_READ) as k:
                val, _ = winreg.QueryValueEx(k, AUTOSTART_REG_NAME)
                hklm_present = bool(val and str(val).strip())
        except Exception:
            hklm_present = False

        if hklm_present:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, AUTOSTART_REG_PATH, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, AUTOSTART_REG_NAME)
            except PermissionError:
                return False
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Settings persistence (non-PHI toggles only)
# ---------------------------------------------------------------------------
def load_settings(path: str = SETTINGS_FILE) -> Dict[str, Any]:
    defaults: Dict[str, Any] = {
        "check_accession": True,
        "enable_intercept": True,
        "beep": True,
        "show_study_dates": False,
        "study_date_positions": {},
        "theme": "light",
    }
    if not os.path.isfile(path):
        return defaults
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        for k in ("check_accession", "enable_intercept", "beep", "show_study_dates"):
            if k in raw and isinstance(raw[k], bool):
                defaults[k] = raw[k]
        if raw.get("theme") in ("light", "dark"):
            defaults["theme"] = raw["theme"]
        defaults["study_date_positions"] = _clean_date_positions(raw.get("study_date_positions"))
    except Exception:
        pass
    return defaults


def _clean_date_positions(value: Any) -> Dict[str, Tuple[float, float]]:
    """Keep {layout: (x, y)} entries whose coordinates are fractions of the pane."""
    positions: Dict[str, Tuple[float, float]] = {}
    if isinstance(value, dict):
        for layout, point in value.items():
            if (
                isinstance(layout, str)
                and isinstance(point, (list, tuple))
                and len(point) == 2
                and all(type(v) in (int, float) and 0 <= v <= 1 for v in point)
            ):
                positions[layout] = (float(point[0]), float(point[1]))
    return positions


def save_settings(settings: Dict[str, Any], path: str = SETTINGS_FILE) -> None:
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        payload = {
            "check_accession": bool(settings.get("check_accession", True)),
            "enable_intercept": bool(settings.get("enable_intercept", True)),
            "beep": bool(settings.get("beep", True)),
            "show_study_dates": bool(settings.get("show_study_dates", False)),
            "study_date_positions": _clean_date_positions(settings.get("study_date_positions")),
            "theme": settings.get("theme") if settings.get("theme") in ("light", "dark") else "light",
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Matching logic
# ---------------------------------------------------------------------------
def normalize_id(val: str) -> str:
    if not val:
        return ""
    return "".join(ch for ch in val.strip() if not ch.isspace() and ch != "-").upper()


def evaluate_match(
    pacs_summary: Dict[str, Any],
    ris_state: Optional[Dict[str, Any]],
    ris_err: str = "",
) -> Dict[str, Any]:
    pacs_connected = bool(pacs_summary.get("connected"))
    raw_pacs_pids: List[str] = pacs_summary.get("visible_patient_ids") or []
    raw_pacs_accs: List[str] = pacs_summary.get("visible_accessions") or []
    raw_pacs_dates: List[str] = pacs_summary.get("visible_study_dates") or []
    ports: List[PortInfo] = pacs_summary.get("ports") or []

    norm_pacs_pids: List[str] = []
    for p in raw_pacs_pids:
        np = normalize_id(p)
        if np and np not in norm_pacs_pids:
            norm_pacs_pids.append(np)

    norm_pacs_accs = {normalize_id(a) for a in raw_pacs_accs if normalize_id(a)}

    ris_pid = (ris_state or {}).get("patientId", "").strip()
    ris_acc = (ris_state or {}).get("accessionNo", "").strip()
    norm_ris_pid = normalize_id(ris_pid)
    norm_ris_acc = normalize_id(ris_acc)

    base = {
        "pacs_pids": raw_pacs_pids,
        "pacs_accs": raw_pacs_accs,
        "pacs_dates": raw_pacs_dates,
        "ris_pid": ris_pid,
        "ris_acc": ris_acc,
        "ports": ports,
    }

    if not pacs_connected:
        return {
            **base,
            "status": "WAITING",
            "headline": "等待 PACS 連線",
            "detail": "未偵測到 G3PACS.exe",
        }

    if len(norm_pacs_pids) > 1:
        return {
            **base,
            "status": "MULTI_PATIENT_PACS",
            "headline": f"PACS 混開 {len(norm_pacs_pids)} 位病人！",
            "detail": f"可見 Port 病歷號: {', '.join(raw_pacs_pids)}",
        }

    if ris_state is None:
        return {
            **base,
            "status": "WAITING",
            "headline": "等待 RIS Bridge",
            "detail": ris_err or "Java RIS 尚未啟動或未載入 RisBridgeAgent",
            "ris_pid": "",
            "ris_acc": "",
        }

    if not norm_pacs_pids or not norm_ris_pid:
        missing = []
        if not norm_pacs_pids:
            missing.append("PACS 無影像")
        if not norm_ris_pid:
            missing.append("RIS 未偵測到病歷號")
        return {
            **base,
            "status": "WAITING",
            "headline": "待命中",
            "detail": " / ".join(missing),
        }

    pacs_pid_disp = raw_pacs_pids[0]
    if norm_pacs_pids[0] != norm_ris_pid:
        return {
            **base,
            "status": "MISMATCH",
            "headline": "警告：PACS 與 RIS 病人不同！",
            "detail": f"PACS: {pacs_pid_disp}  ≠  RIS: {ris_pid}",
        }

    if norm_ris_acc and norm_pacs_accs:
        acc_matched = False
        for pa in norm_pacs_accs:
            if norm_ris_acc == pa:
                acc_matched = True
                break
            if len(norm_ris_acc) >= 8 and len(pa) >= 8 and (norm_ris_acc in pa or pa in norm_ris_acc):
                acc_matched = True
                break
        if not acc_matched:
            date_info = f"PACS可見日期: {', '.join(raw_pacs_dates)} | " if raw_pacs_dates else ""
            return {
                **base,
                "status": "ACCESSION_DIFF",
                "headline": "注意：同病人但檢查單號不同（可能看成舊片）",
                "detail": f"{date_info}RIS單號={ris_acc} 不在 PACS 可見視窗中",
            }

    return {
        **base,
        "status": "MATCH",
        "headline": f"PACS = RIS ({ris_pid})",
        "detail": f"Acc: {ris_acc}" if ris_acc else "病歷號相符",
    }


PATIENT_MISMATCH_STATUSES = ("MISMATCH", "MULTI_PATIENT_PACS")
ALL_MISMATCH_STATUSES = ("MISMATCH", "MULTI_PATIENT_PACS", "ACCESSION_DIFF")


class TypingMismatchDetector:
    """Triggers an alert ONLY when the user edits the RIS report while mismatched."""

    def __init__(self) -> None:
        self.episode_key: Optional[tuple] = None
        self.episode_start_ts: float = 0.0
        self.baseline_edit_count: int = 0
        self.baseline_report_hash: Optional[int] = None
        self.alert_active: bool = False
        self.dismissed: bool = False

    def dismiss(self) -> None:
        self.alert_active = False
        self.dismissed = True

    def reset(self) -> None:
        self.episode_key = None
        self.episode_start_ts = 0.0
        self.alert_active = False
        self.dismissed = False

    def update(
        self,
        raw_status: str,
        ris_pid: str = "",
        pacs_pids: Optional[List[str]] = None,
        ris_acc: str = "",
        pacs_accs: Optional[List[str]] = None,
        check_accession: bool = True,
        edit_count: int = 0,
        report_hash: Optional[int] = None,
        reliable_edit_tracking: bool = True,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        t = time.monotonic() if now is None else now
        monitored = ALL_MISMATCH_STATUSES if check_accession else PATIENT_MISMATCH_STATUSES
        if raw_status not in monitored:
            self.episode_key = None
            self.episode_start_ts = 0.0
            self.baseline_edit_count = edit_count
            self.baseline_report_hash = report_hash
            self.alert_active = False
            self.dismissed = False
            return {"alert_active": False, "should_beep": False, "edit_detected": False}

        norm_pacs = tuple(sorted(normalize_id(x) for x in (pacs_pids or []) if normalize_id(x)))
        if raw_status == "ACCESSION_DIFF":
            norm_accs = tuple(sorted(normalize_id(x) for x in (pacs_accs or []) if normalize_id(x)))
            key = (raw_status, normalize_id(ris_pid), norm_pacs, normalize_id(ris_acc), norm_accs)
        else:
            key = (raw_status, normalize_id(ris_pid), norm_pacs)

        if self.episode_key != key:
            self.episode_key = key
            self.episode_start_ts = t
            self.baseline_edit_count = edit_count
            self.baseline_report_hash = report_hash
            self.alert_active = False
            self.dismissed = False
            return {"alert_active": False, "should_beep": False, "edit_detected": False}

        edit_detected = False
        if edit_count > self.baseline_edit_count:
            edit_detected = True
        elif (
            not reliable_edit_tracking
            and (t - self.episode_start_ts) >= 0.5
            and report_hash is not None
            and self.baseline_report_hash is not None
            and report_hash != self.baseline_report_hash
        ):
            edit_detected = True

        if edit_detected:
            self.baseline_edit_count = edit_count
            self.baseline_report_hash = report_hash
            should_beep = not self.alert_active
            self.alert_active = True
            self.dismissed = False
            return {"alert_active": True, "should_beep": should_beep, "edit_detected": True}

        if self.dismissed:
            return {"alert_active": False, "should_beep": False, "edit_detected": False}

        return {"alert_active": self.alert_active, "should_beep": False, "edit_detected": False}


def poll_once(
    pacs: G3PacsSession,
    ris: RisBridgeClient,
    enable_intercept: bool = True,
    check_accession: bool = True,
) -> tuple[Dict[str, Any], Optional[Dict[str, Any]], Dict[str, Any]]:
    pacs_sum = pacs.get_active_patient_summary()
    ris_state = None
    ris_err = ""
    try:
        ris_state = ris.sync_and_read(
            pacs_connected=bool(pacs_sum.get("connected")),
            pacs_patient_ids=pacs_sum.get("visible_patient_ids") or [],
            pacs_accessions=pacs_sum.get("visible_accessions") or [],
            pacs_study_dates=pacs_sum.get("visible_study_dates") or [],
            intercept_enabled=enable_intercept,
            check_accession=check_accession,
            include_report=False,
        )
    except Exception as exc:
        diagnostics.error("ris", exc)
        ris_err = str(exc)
    else:
        diagnostics.recovered("ris")

    ev = evaluate_match(pacs_sum, ris_state, ris_err)
    return pacs_sum, ris_state, ev


# ---------------------------------------------------------------------------
# Win32 non-focus-stealing helpers
# ---------------------------------------------------------------------------
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
HWND_TOPMOST = -1
SW_SHOWNOACTIVATE = 4


def apply_noactivate_style(tk_root) -> None:
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        tk_root.update_idletasks()
        hwnd = user32.GetParent(tk_root.winfo_id()) or tk_root.winfo_id()
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style |= WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        user32.SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Pure-Win32 System Tray Icon (zero external pip dependencies)
# ---------------------------------------------------------------------------
if sys.platform == "win32":
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(
        LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    )

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uTimeoutOrVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_byte * 16),
            ("hBalloonIcon", wintypes.HICON),
        ]

    class ICONINFO(ctypes.Structure):
        _fields_ = [
            ("fIcon", wintypes.BOOL),
            ("xHotspot", wintypes.DWORD),
            ("yHotspot", wintypes.DWORD),
            ("hbmMask", wintypes.HBITMAP),
            ("hbmColor", wintypes.HBITMAP),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    _kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wintypes.ATOM
    _user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    _user32.UnregisterClassW.restype = wintypes.BOOL
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    _user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    _user32.FindWindowW.restype = wintypes.HWND
    _user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.DefWindowProcW.restype = LRESULT
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    _user32.GetMessageW.restype = wintypes.BOOL
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.TranslateMessage.restype = wintypes.BOOL
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.restype = LRESULT
    _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostMessageW.restype = wintypes.BOOL
    _user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    _user32.SetTimer.restype = ctypes.c_size_t
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.PostQuitMessage.restype = None
    _user32.CreatePopupMenu.argtypes = []
    _user32.CreatePopupMenu.restype = wintypes.HMENU
    _user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    _user32.AppendMenuW.restype = wintypes.BOOL
    _user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
    ]
    _user32.TrackPopupMenu.restype = wintypes.BOOL
    _user32.DestroyMenu.argtypes = [wintypes.HMENU]
    _user32.DestroyMenu.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    _user32.LoadIconW.restype = wintypes.HICON
    _user32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
    _user32.CreateIconIndirect.restype = wintypes.HICON
    _user32.DestroyIcon.argtypes = [wintypes.HICON]
    _user32.DestroyIcon.restype = wintypes.BOOL
    if hasattr(_user32, "ChangeWindowMessageFilterEx"):
        _user32.ChangeWindowMessageFilterEx.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.DWORD, wintypes.LPVOID
        ]
        _user32.ChangeWindowMessageFilterEx.restype = wintypes.BOOL

    _gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
    _gdi32.CreateBitmap.restype = wintypes.HBITMAP
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteObject.restype = wintypes.BOOL

    _shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    _shell32.Shell_NotifyIconW.restype = wintypes.BOOL


WM_TIMER = 0x0113
WM_NULL = 0x0000
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_GUARD_QUIT = WM_USER + 21
WM_GUARD_ACTIVATE = WM_USER + 22
MSGFLT_ALLOW = 1
ERROR_ACCESS_DENIED = 5
ERROR_ALREADY_EXISTS = 183
TRAY_WINDOW_TITLE = "InfinittPacsRisGuard_Singleton"
SINGLE_INSTANCE_MUTEX_NAME = r"Local\RadSoon_PacsRisGuard_SingleInstance"
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

MF_STRING = 0x00000000
MF_CHECKED = 0x00000008
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100

CMD_OPEN_PANEL = 1000
CMD_TOGGLE_ACCESSION = 1001
CMD_TOGGLE_INTERCEPT = 1002
CMD_TOGGLE_BEEP = 1003
CMD_TOGGLE_THEME = 1004
CMD_CHECK_UPDATE = 1005
CMD_TOGGLE_STUDY_DATES = 1006
CMD_QUIT = 1009

# Rad Soon color tokens for tray status dots
TRAY_COLORS = {
    "blue": (0x0B, 0x57, 0xD0),   # --accent (#0B57D0): Patient ID + Accession ON
    "green": (0x14, 0x6C, 0x2E),  # --success (#146C2E): Patient ID only (Accession OFF)
    "amber": (0xD9, 0x77, 0x06),  # warning amber: Accession typing warning
    "red": (0xB3, 0x26, 0x1E),    # --danger (#B3261E): Patient ID typing warning
}


def _create_circle_hicon(rgb: tuple[int, int, int]) -> int:
    r_col, g_col, b_col = rgb
    size = 16
    color_buf = bytearray(size * size * 4)
    mask_buf = bytearray(size * 2)  # 16 px wide -> 2 bytes per row (WORD aligned)
    cx = (size - 1) / 2.0
    cy = (size - 1) / 2.0
    for y in range(size):
        row_mask = 0
        for x in range(size):
            dist2 = (x - cx) ** 2 + (y - cy) ** 2
            idx = (y * size + x) * 4
            if dist2 <= 42.25:  # outer white border (r ~ 6.5)
                if dist2 >= 27.0:
                    # Crisp white ring
                    color_buf[idx : idx + 4] = bytes((255, 255, 255, 255))
                else:
                    color_buf[idx : idx + 4] = bytes((b_col, g_col, r_col, 255))
            else:
                row_mask |= (1 << (15 - x))
        mask_buf[y * 2] = (row_mask >> 8) & 0xFF
        mask_buf[y * 2 + 1] = row_mask & 0xFF

    hbm_color = _gdi32.CreateBitmap(size, size, 1, 32, bytes(color_buf))
    hbm_mask = _gdi32.CreateBitmap(size, size, 1, 1, bytes(mask_buf))
    if not hbm_color or not hbm_mask:
        if hbm_color:
            _gdi32.DeleteObject(hbm_color)
        if hbm_mask:
            _gdi32.DeleteObject(hbm_mask)
        return _user32.LoadIconW(None, ctypes.c_void_p(32512))

    ii = ICONINFO()
    ii.fIcon = True
    ii.xHotspot = 0
    ii.yHotspot = 0
    ii.hbmMask = hbm_mask
    ii.hbmColor = hbm_color
    hicon = _user32.CreateIconIndirect(ctypes.byref(ii))
    _gdi32.DeleteObject(hbm_color)
    _gdi32.DeleteObject(hbm_mask)
    if not hicon:
        return _user32.LoadIconW(None, ctypes.c_void_p(32512))
    return hicon


class Win32TrayIcon:
    """Zero-dependency Win32 notification area (System Tray) icon."""

    def __init__(
        self,
        get_state_fn: Callable[[], Dict[str, bool]],
        command_queue: "queue.Queue[str]",
    ) -> None:
        self.get_state_fn = get_state_fn
        self.command_queue = command_queue
        self._lock = threading.Lock()
        self._hwnd: Optional[int] = None
        self._hinst: Optional[int] = None
        self._cls_name = f"PacsRisGuardTray_{id(self)}"
        self._icons: Dict[str, int] = {}
        self._current_color = "blue"
        self._current_tip = "PACS-RIS 防呆監控"
        self._nid: Optional[NOTIFYICONDATAW] = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._wndproc = None

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        self._thread = threading.Thread(
            target=self._run_loop, daemon=True, name="PacsRisTray"
        )
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return self._hwnd is not None

    def update(self, color_key: str, tooltip: str) -> None:
        if sys.platform != "win32":
            return
        with self._lock:
            if not self._hwnd or self._nid is None:
                return
            if color_key in self._icons:
                self._current_color = color_key
                self._nid.hIcon = self._icons[color_key]
            self._current_tip = tooltip[:127]
            self._nid.szTip = self._current_tip
            self._nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            _shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._nid))

    def stop(self) -> None:
        if sys.platform != "win32":
            return
        with self._lock:
            hwnd = self._hwnd
            if hwnd and self._nid is not None:
                _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                self._nid = None
        if hwnd:
            _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run_loop(self) -> None:
        hinst = _kernel32.GetModuleHandleW(None)
        self._hinst = hinst
        for key, rgb in TRAY_COLORS.items():
            self._icons[key] = _create_circle_hicon(rgb)

        def wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TIMER:
                diagnostics.beat("tray")
                return 0
            if msg == WM_TRAYICON:
                ev = lparam & 0xFFFF
                if ev == WM_LBUTTONUP:
                    self.command_queue.put("open_panel")
                elif ev == WM_RBUTTONUP:
                    self._show_popup_menu(hwnd)
                return 0
            if msg == WM_GUARD_QUIT:
                diagnostics.log.info("quit requested via window message")
                self.command_queue.put("quit")
                return 0
            if msg == WM_GUARD_ACTIVATE:
                self.command_queue.put("activate_existing")
                return 0
            if msg == WM_CLOSE:
                _user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                _user32.PostQuitMessage(0)
                return 0
            return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc = WNDPROC(wnd_proc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = self._cls_name
        atom = _user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            self._ready.set()
            return

        hwnd = _user32.CreateWindowExW(
            0, self._cls_name, TRAY_WINDOW_TITLE, 0, 0, 0, 0, 0, None, None, hinst, None
        )
        if not hwnd:
            _user32.UnregisterClassW(self._cls_name, hinst)
            self._ready.set()
            return

        try:
            if hasattr(_user32, "ChangeWindowMessageFilterEx"):
                _user32.ChangeWindowMessageFilterEx(hwnd, WM_GUARD_ACTIVATE, MSGFLT_ALLOW, None)
        except Exception:
            pass

        with self._lock:
            self._hwnd = hwnd
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_TRAYICON
            nid.hIcon = self._icons[self._current_color]
            nid.szTip = self._current_tip[:127]
            _shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
            self._nid = nid

        if _user32.SetTimer(hwnd, 1, 1000, None):
            diagnostics.beat("tray")
        else:
            diagnostics.log.warning("tray timer unavailable")
        self._ready.set()

        msg = wintypes.MSG()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))

        with self._lock:
            if self._nid is not None:
                _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                self._nid = None
            self._hwnd = None
            for hicon in self._icons.values():
                if hicon:
                    _user32.DestroyIcon(hicon)
            self._icons.clear()
        _user32.UnregisterClassW(self._cls_name, hinst)

    def _show_popup_menu(self, hwnd: int) -> None:
        st = self.get_state_fn()
        hmenu = _user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            acc_flags = MF_STRING | (MF_CHECKED if st.get("check_accession") else 0)
            int_flags = MF_STRING | (MF_CHECKED if st.get("enable_intercept") else 0)
            beep_flags = MF_STRING | (MF_CHECKED if st.get("beep") else 0)
            date_flags = MF_STRING | (MF_CHECKED if st.get("show_study_dates") else 0)
            dark_flags = MF_STRING | (MF_CHECKED if st.get("dark_theme") else 0)

            _user32.AppendMenuW(hmenu, MF_STRING, CMD_OPEN_PANEL, "開啟 PACS-RIS Guard 控制面板")
            _user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(hmenu, acc_flags, CMD_TOGGLE_ACCESSION, "檢查單號比對 (防看成舊片)")
            _user32.AppendMenuW(hmenu, int_flags, CMD_TOGGLE_INTERCEPT, "存檔/發送攔截 (F2/F3)")
            _user32.AppendMenuW(hmenu, beep_flags, CMD_TOGGLE_BEEP, "警示音效")
            _user32.AppendMenuW(hmenu, date_flags, CMD_TOGGLE_STUDY_DATES, "放大 PACS 檢查日期")
            _user32.AppendMenuW(hmenu, dark_flags, CMD_TOGGLE_THEME, "深色主題")
            _user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            upd_ver = st.get("update_version")
            upd_label = f"立即更新至 {upd_ver}..." if upd_ver else "檢查更新..."
            _user32.AppendMenuW(hmenu, MF_STRING, CMD_CHECK_UPDATE, upd_label)
            _user32.AppendMenuW(hmenu, MF_STRING, CMD_QUIT, "結束 PACS-RIS 防呆")

            pt = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            _user32.SetForegroundWindow(hwnd)
            cmd = _user32.TrackPopupMenu(
                hmenu,
                TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            _user32.PostMessageW(hwnd, WM_NULL, 0, 0)

            if cmd == CMD_OPEN_PANEL:
                self.command_queue.put("open_panel")
            elif cmd == CMD_TOGGLE_ACCESSION:
                self.command_queue.put("toggle_accession")
            elif cmd == CMD_TOGGLE_INTERCEPT:
                self.command_queue.put("toggle_intercept")
            elif cmd == CMD_TOGGLE_BEEP:
                self.command_queue.put("toggle_beep")
            elif cmd == CMD_TOGGLE_STUDY_DATES:
                self.command_queue.put("toggle_study_dates")
            elif cmd == CMD_TOGGLE_THEME:
                self.command_queue.put("toggle_theme")
            elif cmd == CMD_CHECK_UPDATE:
                self.command_queue.put("check_update")
            elif cmd == CMD_QUIT:
                diagnostics.log.info("quit requested via tray")
                self.command_queue.put("quit")
        finally:
            _user32.DestroyMenu(hmenu)


class SingleInstanceGuard:
    """Windows named mutex guard preventing duplicate PACS-RIS Guard instances."""

    def __init__(self, mutex_name: str = SINGLE_INSTANCE_MUTEX_NAME) -> None:
        self.mutex_name = mutex_name
        self._handle: Optional[int] = None
        self.already_running: bool = False
        self.last_error: int = 0

    def acquire(self) -> bool:
        if self._handle is not None:
            return True
        if sys.platform != "win32":
            return True
        handle = _kernel32.CreateMutexW(None, False, self.mutex_name)
        err = ctypes.get_last_error()
        self.last_error = err
        if not handle:
            if err == ERROR_ACCESS_DENIED:
                self.already_running = True
                return False
            # Fail-open on unexpected OS error so clinical guard is not blocked.
            self.already_running = False
            return True
        if err == ERROR_ALREADY_EXISTS:
            try:
                _kernel32.CloseHandle(handle)
            except Exception:
                pass
            self.already_running = True
            return False
        self._handle = int(handle)
        self.already_running = False
        return True

    def release(self) -> None:
        if self._handle is not None and sys.platform == "win32":
            try:
                _kernel32.CloseHandle(self._handle)
            except Exception:
                pass
        self._handle = None

    def __enter__(self) -> "SingleInstanceGuard":
        self.acquire()
        return self

    def __exit__(self, _exc_type, _exc_val, _exc_tb) -> None:
        self.release()


def find_existing_gui_window() -> int:
    """Return HWND of an existing PacsRisGuard tray message window, or 0."""
    if sys.platform != "win32":
        return 0
    try:
        return int(_user32.FindWindowW(None, TRAY_WINDOW_TITLE) or 0)
    except Exception:
        return 0


def activate_existing_gui_instance(legacy: bool = False) -> bool:
    """Bring up the control panel of an already-running GUI PacsRisGuard instance."""
    if sys.platform != "win32":
        return False
    hwnd = find_existing_gui_window()
    if not hwnd:
        return False
    try:
        if legacy:
            return bool(_user32.PostMessageW(hwnd, WM_TRAYICON, 0, WM_LBUTTONUP))
        return bool(_user32.PostMessageW(hwnd, WM_GUARD_ACTIVATE, 0, 0))
    except Exception:
        return False


def acquire_gui_singleton(
    replace: bool = False,
    mutex_name: str = SINGLE_INSTANCE_MUTEX_NAME,
    replace_timeout: float = 3.0,
) -> Optional[SingleInstanceGuard]:
    """Acquire exclusive GUI singleton lock, optionally replacing an older instance."""
    guard = SingleInstanceGuard(mutex_name=mutex_name)
    if not replace:
        if not guard.acquire():
            activate_existing_gui_instance(legacy=False)
            return None
        if find_existing_gui_window():
            # Legacy pre-mutex instance running: yield lock and activate its panel.
            guard.release()
            activate_existing_gui_instance(legacy=True)
            return None
        return guard

    acquired = guard.acquire()
    legacy_hwnd = find_existing_gui_window()
    if acquired and not legacy_hwnd:
        return guard
    if acquired:
        guard.release()

    close_existing_gui_instances()
    deadline = time.monotonic() + max(0.0, replace_timeout)
    while time.monotonic() < deadline:
        if guard.acquire():
            if not find_existing_gui_window():
                return guard
            guard.release()
        time.sleep(0.05)

    activate_existing_gui_instance(legacy=False)
    return None


def close_existing_gui_instances() -> None:
    """Close any previously running GUI PacsRisGuard instance cleanly via WM_GUARD_QUIT."""
    if sys.platform != "win32":
        return
    try:
        for _ in range(10):
            hwnd = _user32.FindWindowW(None, TRAY_WINDOW_TITLE)
            if not hwnd:
                break
            _user32.PostMessageW(hwnd, WM_GUARD_QUIT, 0, 0)
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                if not _user32.FindWindowW(None, TRAY_WINDOW_TITLE):
                    break
                time.sleep(0.05)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Rad Soon Design System Tokens & Canvas UI Primitives
# ---------------------------------------------------------------------------
RS_THEMES: Dict[str, Dict[str, str]] = {
    "light": {
        "surface_base": "#FFFFFF",
        "surface_subtle": "#F8FAFD",
        "surface_hover": "#F0F4F9",
        "surface_well": "#E9EEF6",
        "surface_raised": "#FFFFFF",
        "surface_inverse": "#1F1F1F",
        "surface_inverse_hover": "#3C3C3C",
        "border_default": "#E1E3E1",
        "border_strong": "#C4C7C5",
        "text_primary": "#1F1F1F",
        "text_secondary": "#444746",
        "text_tertiary": "#6B6F6D",
        "text_disabled": "#A9ACAA",
        "text_inverse": "#FFFFFF",
        "accent": "#0B57D0",
        "accent_soft": "#D3E3FD",
        "accent_border": "#8AB4F8",
        "success": "#146C2E",
        "success_soft": "#C4EED0",
        "warning": "#8C4A00",
        "warning_soft": "#FFEFC9",
        "warning_border": "#E8B959",
        "danger": "#B3261E",
        "danger_soft": "#F9DEDC",
        "danger_border": "#E49C98",
    },
    "dark": {
        "surface_base": "#131314",
        "surface_subtle": "#1E1F20",
        "surface_hover": "#282A2C",
        "surface_well": "#282A2C",
        "surface_raised": "#37393B",
        "surface_inverse": "#E3E3E3",
        "surface_inverse_hover": "#FFFFFF",
        "border_default": "#333537",
        "border_strong": "#444746",
        "text_primary": "#E3E3E3",
        "text_secondary": "#C4C7C5",
        "text_tertiary": "#8E918F",
        "text_disabled": "#5E6060",
        "text_inverse": "#131314",
        "accent": "#A8C7FA",
        "accent_soft": "#232B38",
        "accent_border": "#5D7BA6",
        "success": "#6DD58C",
        "success_soft": "#1A2E22",
        "warning": "#FDD663",
        "warning_soft": "#332C18",
        "warning_border": "#7E6728",
        "danger": "#F2B8B5",
        "danger_soft": "#382020",
        "danger_border": "#8A4D4A",
    },
}

TRANSP_KEY = "#010203"


def draw_rounded_rect(
    canvas: Any,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    r: float,
    fill: str = "",
    outline: str = "",
    width: float = 1.0,
    tags: str = "",
) -> int:
    """Draw a smooth rounded rectangle on a Tkinter Canvas."""
    r = max(0.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(
        pts,
        smooth=True,
        splinesteps=24,
        fill=fill,
        outline=outline if outline else fill,
        width=width if outline else 0,
        tags=tags,
    )


def draw_vector_icon(
    canvas: Any,
    kind: str,
    cx: float,
    cy: float,
    size: float,
    color: str,
    bg_color: str,
    tags: str = "",
) -> None:
    """Draw crisp Rad Soon Lucide-style icons on a Canvas (no inconsistent Unicode glyphs)."""
    r = size / 2.0
    sw = max(1.3, size / 9.5)
    if kind == "danger":
        canvas.create_oval(
            cx - r, cy - r, cx + r, cy + r,
            outline=color, width=sw, fill="", tags=tags,
        )
        canvas.create_line(
            cx, cy - r * 0.42, cx, cy + r * 0.14,
            fill=color, width=sw, capstyle="round", tags=tags,
        )
        dr = max(1.0, sw * 0.65)
        canvas.create_oval(
            cx - dr, cy + r * 0.36 - dr, cx + dr, cy + r * 0.36 + dr,
            fill=color, outline=color, tags=tags,
        )
    elif kind == "warning":
        pts = [cx, cy - r * 0.92, cx + r * 0.98, cy + r * 0.80, cx - r * 0.98, cy + r * 0.80]
        canvas.create_polygon(
            pts, fill="", outline=color, width=sw, joinstyle="round", tags=tags,
        )
        canvas.create_line(
            cx, cy - r * 0.25, cx, cy + r * 0.22,
            fill=color, width=sw, capstyle="round", tags=tags,
        )
        dr = max(1.0, sw * 0.6)
        canvas.create_oval(
            cx - dr, cy + r * 0.46 - dr, cx + dr, cy + r * 0.46 + dr,
            fill=color, outline=color, tags=tags,
        )
    elif kind == "success":
        canvas.create_oval(
            cx - r, cy - r, cx + r, cy + r,
            outline=color, width=sw, fill="", tags=tags,
        )
        canvas.create_line(
            cx - r * 0.42, cy + r * 0.02, cx - r * 0.10, cy + r * 0.34, cx + r * 0.46, cy - r * 0.32,
            fill=color, width=sw, capstyle="round", joinstyle="round", tags=tags,
        )
    elif kind == "dot":
        canvas.create_oval(
            cx - r * 0.55, cy - r * 0.55, cx + r * 0.55, cy + r * 0.55,
            fill=color, outline=color, tags=tags,
        )
    elif kind == "close":
        d = r * 0.58
        canvas.create_line(cx - d, cy - d, cx + d, cy + d, fill=color, width=sw, capstyle="round", tags=tags)
        canvas.create_line(cx + d, cy - d, cx - d, cy + d, fill=color, width=sw, capstyle="round", tags=tags)
    elif kind == "moon":
        canvas.create_oval(cx - r * 0.72, cy - r * 0.72, cx + r * 0.72, cy + r * 0.72, fill=color, outline="", tags=tags)
        canvas.create_oval(cx - r * 0.20, cy - r * 0.90, cx + r * 0.95, cy + r * 0.25, fill=bg_color, outline="", tags=tags)
    elif kind == "sun":
        cr = r * 0.40
        canvas.create_oval(cx - cr, cy - cr, cx + cr, cy + cr, outline=color, width=sw, tags=tags)
        import math
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            canvas.create_line(
                cx + math.cos(rad) * r * 0.64,
                cy + math.sin(rad) * r * 0.64,
                cx + math.cos(rad) * r * 0.88,
                cy + math.sin(rad) * r * 0.88,
                fill=color,
                width=max(1.2, sw * 0.85),
                capstyle="round",
                tags=tags,
            )


def capture_hwnd_png(hwnd: int, out_path: str) -> bool:
    """Capture an exact HWND via PrintWindow into a PNG file (works in headless/isolated desktops)."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        from PIL import Image  # type: ignore

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        rect = wintypes.RECT()
        _user32.GetWindowRect(hwnd, ctypes.byref(rect))
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w <= 0 or h <= 0:
            return False

        user32_g = ctypes.windll.user32
        gdi32_g = ctypes.windll.gdi32
        hdc_screen = user32_g.GetDC(0)
        hdc_mem = gdi32_g.CreateCompatibleDC(hdc_screen)
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h  # top-down
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB
        bits_ptr = ctypes.c_void_p()
        hbmp = gdi32_g.CreateDIBSection(hdc_mem, ctypes.byref(bmi), 0, ctypes.byref(bits_ptr), None, 0)
        old_bmp = gdi32_g.SelectObject(hdc_mem, hbmp)
        # PW_RENDERFULLCONTENT = 2
        ok = user32_g.PrintWindow(hwnd, hdc_mem, 2)
        if not ok:
            user32_g.PrintWindow(hwnd, hdc_mem, 0)
        buf = (ctypes.c_ubyte * (w * h * 4)).from_address(bits_ptr.value)
        raw = bytes(buf)
        gdi32_g.SelectObject(hdc_mem, old_bmp)
        gdi32_g.DeleteObject(hbmp)
        gdi32_g.DeleteDC(hdc_mem)
        user32_g.ReleaseDC(0, hdc_screen)

        img = Image.frombuffer("RGBA", (w, h), raw, "raw", "BGRA", 0, 1).convert("RGB")
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        img.save(out_path, "PNG")
        return True
    except Exception:
        return False


class RadPillButton:
    """Pill-shaped button following Rad Soon Design System (primary ink, secondary, ghost, danger)."""

    def __init__(
        self,
        parent: Any,
        text: str,
        command: Callable[[], None],
        variant: str = "secondary",
        height_px: int = 28,
        pad_x: int = 14,
        scale: float = 1.0,
        icon_kind: Optional[str] = None,
    ) -> None:
        import tkinter as tk

        self.tk = tk
        self.text = text
        self.command = command
        self.variant = variant
        self.scale = scale
        self.icon_kind = icon_kind
        self.h = int(round(height_px * scale))
        self.pad_x = int(round(pad_x * scale))
        self.font = ("Microsoft JhengHei UI", -int(round(12 * scale)), "bold" if variant == "primary" else "normal")
        self.hovered = False
        self.pressed = False
        self.theme = RS_THEMES["light"]
        self.parent_bg = self.theme["surface_base"]

        # Measure approximate text width
        tmp = tk.Label(parent, text=text, font=self.font)
        tw = tmp.winfo_reqwidth()
        tmp.destroy()
        icon_w = int(round(18 * scale)) if icon_kind else 0
        self.w = max(int(round(56 * scale)), tw + self.pad_x * 2 + icon_w)

        self.canvas = tk.Canvas(
            parent,
            width=self.w,
            height=self.h,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            takefocus=0,
        )
        self.canvas.bind("<Enter>", self._on_enter)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)

    def widget(self) -> Any:
        return self.canvas

    def set_text(self, text: str, icon_kind: Optional[str] = None, variant: Optional[str] = None) -> None:
        self.text = text
        if icon_kind is not None:
            self.icon_kind = icon_kind
        if variant is not None:
            self.variant = variant
        self.font = ("Microsoft JhengHei UI", -int(round(12 * self.scale)), "bold" if self.variant == "primary" else "normal")
        tmp = self.tk.Label(self.canvas.master, text=text, font=self.font)
        tw = tmp.winfo_reqwidth()
        tmp.destroy()
        icon_w = int(round(18 * self.scale)) if self.icon_kind else 0
        self.w = max(int(round(56 * self.scale)), tw + self.pad_x * 2 + icon_w)
        self.canvas.config(width=self.w)
        self.redraw()

    def apply_theme(self, theme: Dict[str, str], parent_bg: str) -> None:
        self.theme = theme
        self.parent_bg = parent_bg
        self.canvas.config(bg=parent_bg)
        self.redraw()

    def _on_enter(self, _ev: Any) -> None:
        self.hovered = True
        self.redraw()

    def _on_leave(self, _ev: Any) -> None:
        self.hovered = False
        self.pressed = False
        self.redraw()

    def _on_press(self, _ev: Any) -> None:
        self.pressed = True
        self.redraw()

    def _on_release(self, ev: Any) -> None:
        was_pressed = self.pressed
        self.pressed = False
        self.redraw()
        if was_pressed and 0 <= ev.x <= self.w and 0 <= ev.y <= self.h:
            self.command()

    def redraw(self) -> None:
        c = self.canvas
        t = self.theme
        c.delete("all")

        if self.variant == "primary":
            fill = t["surface_inverse_hover"] if self.hovered else t["surface_inverse"]
            outline = fill
            fg = t["text_inverse"]
        elif self.variant == "danger":
            fill = t["danger_soft"] if self.hovered else t["surface_base"]
            outline = t["danger_border"] if self.hovered else t["border_default"]
            fg = t["danger"]
        elif self.variant == "ghost":
            fill = t["surface_hover"] if self.hovered else self.parent_bg
            outline = ""
            fg = t["text_secondary"]
        else:  # secondary
            fill = t["surface_well"] if self.pressed else (t["surface_hover"] if self.hovered else t["surface_base"])
            outline = t["border_strong"] if self.hovered else t["border_default"]
            fg = t["text_primary"]

        r = self.h / 2.0
        draw_rounded_rect(c, 1, 1, self.w - 1, self.h - 1, r, fill=fill, outline=outline, width=1.0)
        cx = self.w / 2.0
        cy = self.h / 2.0
        if self.icon_kind:
            icon_sz = 12 * self.scale
            icon_x = self.pad_x + icon_sz * 0.5
            draw_vector_icon(c, self.icon_kind, icon_x, cy, icon_sz, fg, fill)
            cx = (icon_x + icon_sz * 0.6 + self.w - self.pad_x) / 2.0
        c.create_text(cx, cy, text=self.text, fill=fg, font=self.font, anchor="center")


class RadSegmentedControl:
    """Pill-shaped segmented track (Rad Soon tokens: --surface-well track, --surface-raised thumb)."""

    def __init__(
        self,
        parent: Any,
        options: List[Tuple[str, str]],
        selected_key: str,
        on_change: Callable[[str], None],
        width_px: int = 428,
        height_px: int = 34,
        scale: float = 1.0,
    ) -> None:
        import tkinter as tk

        self.options = options
        self.selected_key = selected_key
        self.on_change = on_change
        self.scale = scale
        self.w = int(round(width_px * scale))
        self.h = int(round(height_px * scale))
        self.font_active = ("Microsoft JhengHei UI", -int(round(12 * scale)), "bold")
        self.font_idle = ("Microsoft JhengHei UI", -int(round(12 * scale)), "normal")
        self.theme = RS_THEMES["light"]
        self.parent_bg = self.theme["surface_base"]

        self.canvas = tk.Canvas(
            parent,
            width=self.w,
            height=self.h,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            takefocus=0,
        )
        self.canvas.bind("<Button-1>", self._on_click)

    def widget(self) -> Any:
        return self.canvas

    def set_value(self, key: str) -> None:
        if self.selected_key != key:
            self.selected_key = key
            self.redraw()

    def apply_theme(self, theme: Dict[str, str], parent_bg: str) -> None:
        self.theme = theme
        self.parent_bg = parent_bg
        self.canvas.config(bg=parent_bg)
        self.redraw()

    def _on_click(self, ev: Any) -> None:
        n = max(1, len(self.options))
        idx = min(n - 1, max(0, int(ev.x / (self.w / n))))
        key = self.options[idx][0]
        if key != self.selected_key:
            self.selected_key = key
            self.redraw()
            self.on_change(key)

    def redraw(self) -> None:
        c = self.canvas
        t = self.theme
        c.delete("all")
        draw_rounded_rect(c, 1, 1, self.w - 1, self.h - 1, self.h / 2.0, fill=t["surface_well"], outline="")
        n = max(1, len(self.options))
        pad = 3 * self.scale
        seg_w = (self.w - 2 * pad) / n
        for i, (key, label) in enumerate(self.options):
            x1 = pad + i * seg_w
            x2 = x1 + seg_w
            is_sel = (key == self.selected_key)
            if is_sel:
                draw_rounded_rect(
                    c, x1, pad, x2, self.h - pad, (self.h - 2 * pad) / 2.0,
                    fill=t["surface_raised"], outline=t["border_default"], width=1.0,
                )
            c.create_text(
                (x1 + x2) / 2.0,
                self.h / 2.0,
                text=label,
                fill=t["text_primary"] if is_sel else t["text_secondary"],
                font=self.font_active if is_sel else self.font_idle,
                anchor="center",
            )


class RadChoiceRow:
    """Rounded 10px row with 4px square checkbox and optional Kbd chips (Rad Soon ChoiceChip)."""

    def __init__(
        self,
        parent: Any,
        label: str,
        checked: bool,
        on_toggle: Callable[[bool], None],
        kbds: Optional[List[str]] = None,
        width_px: int = 428,
        height_px: int = 34,
        scale: float = 1.0,
    ) -> None:
        import tkinter as tk

        self.label = label
        self.checked = checked
        self.on_toggle = on_toggle
        self.kbds = kbds or []
        self.scale = scale
        self.w = int(round(width_px * scale))
        self.h = int(round(height_px * scale))
        self.hovered = False
        self.theme = RS_THEMES["light"]
        self.parent_bg = self.theme["surface_base"]
        self.font_label = ("Microsoft JhengHei UI", -int(round(12 * scale)), "normal")
        self.font_kbd = ("Consolas", -int(round(10 * scale)), "normal")

        self.canvas = tk.Canvas(
            parent,
            width=self.w,
            height=self.h,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            takefocus=0,
        )
        self.canvas.bind("<Enter>", lambda _e: self._set_hover(True))
        self.canvas.bind("<Leave>", lambda _e: self._set_hover(False))
        self.canvas.bind("<Button-1>", self._on_click)

    def widget(self) -> Any:
        return self.canvas

    def set_checked(self, val: bool) -> None:
        if self.checked != val:
            self.checked = val
            self.redraw()

    def apply_theme(self, theme: Dict[str, str], parent_bg: str) -> None:
        self.theme = theme
        self.parent_bg = parent_bg
        self.canvas.config(bg=parent_bg)
        self.redraw()

    def _set_hover(self, h: bool) -> None:
        self.hovered = h
        self.redraw()

    def _on_click(self, _ev: Any) -> None:
        self.checked = not self.checked
        self.redraw()
        self.on_toggle(self.checked)

    def redraw(self) -> None:
        c = self.canvas
        t = self.theme
        c.delete("all")
        s = self.scale

        if self.checked:
            fill = t["accent_soft"]
            outline = t["accent_border"]
        elif self.hovered:
            fill = t["surface_hover"]
            outline = t["border_strong"]
        else:
            fill = t["surface_subtle"]
            outline = t["border_default"]

        draw_rounded_rect(c, 1, 1, self.w - 1, self.h - 1, 10 * s, fill=fill, outline=outline, width=1.0)

        # 4px square checkbox (never circular, per DESIGN.md)
        box = 15 * s
        bx = 12 * s
        by = (self.h - box) / 2.0
        if self.checked:
            draw_rounded_rect(c, bx, by, bx + box, by + box, 4 * s, fill=t["accent"], outline=t["accent"])
            tick_color = "#062E6F" if t["text_inverse"] == "#131314" else "#FFFFFF"
            c.create_line(
                bx + box * 0.24, by + box * 0.52,
                bx + box * 0.44, by + box * 0.72,
                bx + box * 0.78, by + box * 0.30,
                fill=tick_color,
                width=max(1.5, 1.8 * s),
                capstyle="round",
                joinstyle="round",
            )
        else:
            draw_rounded_rect(c, bx, by, bx + box, by + box, 4 * s, fill=t["surface_base"], outline=t["border_strong"], width=1.0)

        c.create_text(
            bx + box + 10 * s,
            self.h / 2.0,
            text=self.label,
            fill=t["text_primary"],
            font=self.font_label,
            anchor="w",
        )

        # Trailing Kbd chips (e.g. F2, F3)
        rx = self.w - 10 * s
        for key in reversed(self.kbds):
            kw = max(24 * s, (len(key) * 7 + 12) * s)
            kh = 20 * s
            kx1 = rx - kw
            ky1 = (self.h - kh) / 2.0
            draw_rounded_rect(c, kx1, ky1, rx, ky1 + kh, 6 * s, fill=t["surface_well"], outline=t["border_default"], width=1.0)
            c.create_text((kx1 + rx) / 2.0, self.h / 2.0, text=key, fill=t["text_secondary"], font=self.font_kbd, anchor="center")
            rx = kx1 - 4 * s


class RadSoonControlPanel:
    """Rad Soon MainWindow-styled Control Panel (460px, Light/Dark, opens from tray)."""

    def __init__(self, app: "GuardApp", scale: float = 1.0) -> None:
        import tkinter as tk

        self.tk = tk
        self.app = app
        self.scale = scale
        s = scale
        self.width_px = int(round(460 * s))
        self.win = tk.Toplevel(app.root)
        self.win.title(f"{APP_TITLE} — Rad Soon")
        self.win.resizable(False, False)
        self.win.protocol("WM_DELETE_WINDOW", self.hide)
        self.win.withdraw()
        self._visible = False
        self._icon_photo = None
        self._last_state: Dict[str, Any] = {}

        # Try setting Rad Soon window icon
        try:
            ico = get_asset_path("app.ico")
            if ico:
                self.win.iconbitmap(ico)
        except Exception:
            pass
        try:
            png = get_asset_path("icon48.png")
            if png:
                from PIL import Image, ImageTk  # type: ignore
                im = Image.open(png).resize((int(round(24 * s)), int(round(24 * s))))
                self._icon_photo = ImageTk.PhotoImage(im)
        except Exception:
            pass

        pad_x = int(round(16 * s))
        self.outer = tk.Frame(self.win, bd=0)
        self.outer.pack(fill="both", expand=True)

        # 1. Header
        self.hdr = tk.Frame(self.outer, padx=pad_x, pady=int(round(12 * s)))
        self.hdr.pack(fill="x")
        self.hdr_left = tk.Frame(self.hdr)
        self.hdr_left.pack(side="left")
        if self._icon_photo is not None:
            self.lbl_icon = tk.Label(self.hdr_left, image=self._icon_photo, bd=0)
            self.lbl_icon.pack(side="left", padx=(0, int(round(8 * s))))
        else:
            self.lbl_icon = None
        self.lbl_title = tk.Label(
            self.hdr_left,
            text=APP_TITLE,
            font=("Microsoft JhengHei UI", -int(round(17 * s)), "bold"),
        )
        self.lbl_title.pack(side="left")
        self.lbl_ver = tk.Label(
            self.hdr_left,
            text=APP_VERSION,
            font=("Consolas", -int(round(11 * s))),
            padx=int(round(6 * s)),
        )
        self.lbl_ver.pack(side="left", anchor="s", pady=(0, int(round(2 * s))))

        self.btn_theme = RadPillButton(
            self.hdr,
            text="深色",
            command=self.app.toggle_theme,
            variant="secondary",
            height_px=26,
            pad_x=10,
            scale=s,
            icon_kind="moon",
        )
        self.btn_theme.widget().pack(side="right")

        # 2. Divider + StatusRows (PACS & RIS)
        self.div_top = tk.Frame(self.outer, height=1)
        self.div_top.pack(fill="x", padx=pad_x)

        self.row_pacs_canvas = tk.Canvas(
            self.outer, width=self.width_px - 2 * pad_x, height=int(round(46 * s)), bd=0, highlightthickness=0
        )
        self.row_pacs_canvas.pack(padx=pad_x)

        self.div_mid = tk.Frame(self.outer, height=1)
        self.div_mid.pack(fill="x", padx=pad_x)

        self.row_ris_canvas = tk.Canvas(
            self.outer, width=self.width_px - 2 * pad_x, height=int(round(46 * s)), bd=0, highlightthickness=0
        )
        self.row_ris_canvas.pack(padx=pad_x)

        self.div_bot = tk.Frame(self.outer, height=1)
        self.div_bot.pack(fill="x", padx=pad_x)

        # 3. Contextual Banner (shown only on warning/mismatch)
        self.banner_wrap = tk.Frame(self.outer, padx=pad_x)
        self.banner_canvas = tk.Canvas(
            self.banner_wrap, width=self.width_px - 2 * pad_x, height=int(round(50 * s)), bd=0, highlightthickness=0
        )
        self.banner_canvas.pack(pady=(int(round(12 * s)), 0))
        self._banner_visible = False

        # 4. Mode section
        self.body = tk.Frame(self.outer, padx=pad_x, pady=int(round(14 * s)))
        self.body.pack(fill="both", expand=True)

        self.sec_mode_hdr = tk.Frame(self.body)
        self.sec_mode_hdr.pack(fill="x", pady=(0, int(round(6 * s))))
        self.lbl_sec_mode = tk.Label(
            self.sec_mode_hdr, text="檢查單號比對模式", font=("Microsoft JhengHei UI", -int(round(12 * s)), "bold")
        )
        self.lbl_sec_mode.pack(side="left")
        self.lbl_sec_mode_hint = tk.Label(
            self.sec_mode_hdr, text="與系統匣圖示同步", font=("Microsoft JhengHei UI", -int(round(11 * s)))
        )
        self.lbl_sec_mode_hint.pack(side="right")

        self.seg_mode = RadSegmentedControl(
            self.body,
            options=[("acc_on", "病歷號＋檢查單號"), ("acc_off", "僅比對病歷號")],
            selected_key="acc_on" if self.app.check_accession else "acc_off",
            on_change=self._on_mode_change,
            width_px=428,
            height_px=34,
            scale=s,
        )
        self.seg_mode.widget().pack(pady=(0, int(round(14 * s))))

        # 5. Guard Options section
        self.lbl_sec_opts = tk.Label(
            self.body, text="防護設定", font=("Microsoft JhengHei UI", -int(round(12 * s)), "bold"), anchor="w"
        )
        self.lbl_sec_opts.pack(fill="x", pady=(0, int(round(6 * s))))

        self.chk_intercept = RadChoiceRow(
            self.body,
            label="存檔 / 送出不符時跳出確認攔截",
            checked=self.app.enable_intercept,
            on_toggle=self.app.set_intercept_enabled,
            kbds=["F2", "F3"],
            width_px=428,
            height_px=34,
            scale=s,
        )
        self.chk_intercept.widget().pack(pady=(0, int(round(6 * s))))

        self.chk_beep = RadChoiceRow(
            self.body,
            label="編輯不符時播放警示音效",
            checked=self.app.beep,
            on_toggle=self.app.set_beep_enabled,
            width_px=428,
            height_px=34,
            scale=s,
        )
        self.chk_beep.widget().pack(pady=(0, int(round(6 * s))))

        self.chk_study_dates = RadChoiceRow(
            self.body,
            label="放大 PACS 檢查日期",
            checked=self.app.show_study_dates,
            on_toggle=self.app.set_study_dates_enabled,
            width_px=428,
            height_px=34,
            scale=s,
        )
        self.chk_study_dates.widget().pack(pady=(0, int(round(6 * s))))

        self.chk_autostart = RadChoiceRow(
            self.body,
            label="Windows 開機自動啟動監控",
            checked=get_autostart_enabled(),
            on_toggle=self._on_autostart_toggle,
            width_px=428,
            height_px=34,
            scale=s,
        )
        self.chk_autostart.widget().pack(pady=(0, int(round(14 * s))))

        # 6. Recent non-PHI activity log
        self.sec_log_hdr = tk.Frame(self.body)
        self.sec_log_hdr.pack(fill="x", pady=(0, int(round(6 * s))))
        self.lbl_sec_log = tk.Label(
            self.sec_log_hdr, text="最近系統紀錄（不含病人個資）", font=("Microsoft JhengHei UI", -int(round(12 * s)), "bold")
        )
        self.lbl_sec_log.pack(side="left")

        self.log_canvas = tk.Canvas(
            self.body, width=self.width_px - 2 * pad_x, height=int(round(92 * s)), bd=0, highlightthickness=0
        )
        self.log_canvas.pack()

        # 7. Footer ActionBar
        self.div_footer = tk.Frame(self.outer, height=1)
        self.div_footer.pack(fill="x")
        self.footer = tk.Frame(self.outer, padx=pad_x, pady=int(round(10 * s)))
        self.footer.pack(fill="x")

        self.btn_hide = RadPillButton(
            self.footer,
            text="縮小至系統匣",
            command=self.hide,
            variant="ghost",
            height_px=28,
            pad_x=12,
            scale=s,
        )
        self.btn_hide.widget().pack(side="left")

        self.btn_update = RadPillButton(
            self.footer,
            text="檢查更新",
            command=self.app.on_update_button_click,
            variant="secondary",
            height_px=28,
            pad_x=12,
            scale=s,
        )
        self.btn_update.widget().pack(side="left", padx=(int(round(6 * s)), 0))

        self.btn_quit = RadPillButton(
            self.footer,
            text="結束程式",
            command=self.app.shutdown,
            variant="danger",
            height_px=28,
            pad_x=14,
            scale=s,
        )
        self.btn_quit.widget().pack(side="right")

        self.apply_theme()

    def _on_mode_change(self, key: str) -> None:
        self.app.set_check_accession(key == "acc_on")

    def _on_autostart_toggle(self, enabled: bool) -> None:
        ok = set_autostart_enabled(enabled)
        if not ok:
            self.chk_autostart.set_checked(get_autostart_enabled())
            self.app._show_toast("WAITING", "開機啟動由安裝程式管理", "需系統管理員權限才能取消全機自動啟動", seconds=2.5)
        else:
            self.app.add_log("已開啟開機自動啟動" if enabled else "已取消開機自動啟動")

    def show(self) -> None:
        self.win.update_idletasks()
        sw = self.win.winfo_screenwidth()
        sh = self.win.winfo_screenheight()
        ww = self.win.winfo_reqwidth()
        wh = self.win.winfo_reqheight()
        x = max(20, (sw - ww) // 2)
        y = max(20, (sh - wh) // 2 - int(round(30 * self.scale)))
        self.win.geometry(f"+{x}+{y}")
        self.win.deiconify()
        try:
            self.win.attributes("-topmost", True)
        except Exception:
            pass
        self.win.lift()
        self.win.focus_force()
        try:
            self.win.after(50, lambda: self.win.attributes("-topmost", False))
        except Exception:
            pass
        self._visible = True
        self.refresh_controls()

    def hide(self) -> None:
        self.win.withdraw()
        self._visible = False

    def is_visible(self) -> bool:
        return self._visible

    def refresh_controls(self) -> None:
        self.seg_mode.set_value("acc_on" if self.app.check_accession else "acc_off")
        self.chk_intercept.set_checked(self.app.enable_intercept)
        self.chk_beep.set_checked(self.app.beep)
        self.chk_study_dates.set_checked(self.app.show_study_dates)
        self.chk_autostart.set_checked(get_autostart_enabled())

    def apply_theme(self) -> None:
        t = RS_THEMES.get(self.app.theme_mode, RS_THEMES["light"])
        base = t["surface_base"]
        subtle = t["surface_subtle"]

        self.win.config(bg=base)
        self.outer.config(bg=base)
        self.hdr.config(bg=base)
        self.hdr_left.config(bg=base)
        if self.lbl_icon is not None:
            self.lbl_icon.config(bg=base)
        self.lbl_title.config(bg=base, fg=t["text_primary"])
        self.lbl_ver.config(bg=base, fg=t["text_tertiary"])

        if self.app.theme_mode == "dark":
            self.btn_theme.set_text("淺色", icon_kind="sun")
        else:
            self.btn_theme.set_text("深色", icon_kind="moon")
        self.btn_theme.apply_theme(t, base)

        for div in (self.div_top, self.div_mid, self.div_bot, self.div_footer):
            div.config(bg=t["border_default"])

        self.row_pacs_canvas.config(bg=base)
        self.row_ris_canvas.config(bg=base)
        self.banner_wrap.config(bg=base)
        self.banner_canvas.config(bg=base)
        self.body.config(bg=base)
        self.sec_mode_hdr.config(bg=base)
        self.lbl_sec_mode.config(bg=base, fg=t["text_secondary"])
        self.lbl_sec_mode_hint.config(bg=base, fg=t["text_tertiary"])
        self.seg_mode.apply_theme(t, base)

        self.lbl_sec_opts.config(bg=base, fg=t["text_secondary"])
        self.chk_intercept.apply_theme(t, base)
        self.chk_beep.apply_theme(t, base)
        self.chk_study_dates.apply_theme(t, base)
        self.chk_autostart.apply_theme(t, base)

        self.sec_log_hdr.config(bg=base)
        self.lbl_sec_log.config(bg=base, fg=t["text_secondary"])
        self.log_canvas.config(bg=base)

        self.footer.config(bg=subtle)
        self.btn_hide.apply_theme(t, subtle)
        self.btn_update.apply_theme(t, subtle)
        self.btn_quit.apply_theme(t, subtle)

        if self._last_state:
            self.update_status(**self._last_state)
        else:
            self._draw_logs([])

    def _draw_status_row(
        self,
        canvas: Any,
        label: str,
        value: str,
        tone: str,
        badge_text: str,
        badge_tone: str,
    ) -> None:
        t = RS_THEMES.get(self.app.theme_mode, RS_THEMES["light"])
        s = self.scale
        w = int(canvas["width"])
        h = int(canvas["height"])
        canvas.delete("all")

        tone_color = {
            "success": t["success"],
            "warning": t["warning"],
            "danger": t["danger"],
            "accent": t["accent"],
            "neutral": t["text_tertiary"],
        }.get(tone, t["text_tertiary"])

        dot_r = 4 * s
        dx = 6 * s
        dy = h / 2.0
        canvas.create_oval(dx - dot_r, dy - dot_r, dx + dot_r, dy + dot_r, fill=tone_color, outline=tone_color)

        tx = 20 * s
        canvas.create_text(
            tx, 14 * s, text=label, fill=t["text_tertiary"],
            font=("Microsoft JhengHei UI", -int(round(11 * s))), anchor="w",
        )
        canvas.create_text(
            tx, 31 * s, text=value, fill=t["text_primary"],
            font=("Microsoft JhengHei UI", -int(round(12 * s))), anchor="w",
        )

        if badge_text:
            badge_bg, badge_fg = {
                "success": (t["success_soft"], t["success"]),
                "warning": (t["warning_soft"], t["warning"]),
                "danger": (t["danger_soft"], t["danger"]),
                "accent": (t["accent_soft"], t["accent"]),
            }.get(badge_tone, (t["surface_well"], t["text_secondary"]))
            font_b = ("Microsoft JhengHei UI", -int(round(11 * s)), "bold")
            tmp = self.tk.Label(canvas, text=badge_text, font=font_b)
            bw = tmp.winfo_reqwidth() + int(round(18 * s))
            tmp.destroy()
            bh = 22 * s
            bx1 = w - bw - 2 * s
            by1 = (h - bh) / 2.0
            draw_rounded_rect(c_or_canvas := canvas, bx1, by1, w - 2 * s, by1 + bh, bh / 2.0, fill=badge_bg, outline="")
            c_or_canvas.create_text((bx1 + w - 2 * s) / 2.0, h / 2.0, text=badge_text, fill=badge_fg, font=font_b, anchor="center")

    def _draw_logs(self, entries: List[Tuple[str, str]]) -> None:
        c = self.log_canvas
        t = RS_THEMES.get(self.app.theme_mode, RS_THEMES["light"])
        s = self.scale
        w = int(c["width"])
        h = int(c["height"])
        c.delete("all")
        draw_rounded_rect(c, 1, 1, w - 1, h - 1, 10 * s, fill=t["surface_subtle"], outline=t["border_default"], width=1.0)
        if not entries:
            c.create_text(
                w / 2.0,
                h / 2.0,
                text="正常監控中（僅於不符並編輯報告時提示，不記錄病人個資）",
                fill=t["text_tertiary"],
                font=("Microsoft JhengHei UI", -int(round(11.5 * s))),
                anchor="center",
            )
            return
        y = 14 * s
        step = 18 * s
        for ts, msg in entries[-4:]:
            c.create_text(
                12 * s, y, text=ts, fill=t["text_tertiary"],
                font=("Consolas", -int(round(11 * s))), anchor="w",
            )
            c.create_text(
                74 * s, y, text=msg, fill=t["text_primary"],
                font=("Microsoft JhengHei UI", -int(round(11.5 * s))), anchor="w",
            )
            y += step

    def update_status(
        self,
        pacs_connected: bool,
        pacs_port_count: int,
        pacs_visible_pids: int,
        ris_connected: bool,
        agent_ver: int,
        match_status: str,
        logs: List[Tuple[str, str]],
        alert_active: bool = False,
    ) -> None:
        self._last_state = {
            "pacs_connected": pacs_connected,
            "pacs_port_count": pacs_port_count,
            "pacs_visible_pids": pacs_visible_pids,
            "ris_connected": ris_connected,
            "agent_ver": agent_ver,
            "match_status": match_status,
            "logs": list(logs),
            "alert_active": alert_active,
        }
        if not self._visible:
            return

        if pacs_connected:
            if pacs_visible_pids > 1:
                p_val = f"G3PACS 已連線 · 偵測到 {pacs_visible_pids} 位病人同時開啟"
                p_tone, p_badge, p_btone = "danger", "多病人混開", "danger"
            elif pacs_visible_pids == 1:
                p_val = f"G3PACS 已偵測 · {pacs_port_count} 個 Port 視窗"
                p_tone, p_badge, p_btone = "success", "G3 Active", "accent"
            else:
                p_val = "G3PACS 已連線 · 目前無可見影像"
                p_tone, p_badge, p_btone = "neutral", "無影像", "neutral"
        else:
            p_val = "未偵測到 G3PACS.exe（已啟動自動等候）"
            p_tone, p_badge, p_btone = "neutral", "離線", "neutral"

        self._draw_status_row(self.row_pacs_canvas, "PACS", p_val, p_tone, p_badge, p_btone)

        if ris_connected:
            ver_tag = f"Bridge v{agent_ver}" if agent_ver > 0 else "舊版 Bridge"
            r_val = f"Pohai RIS 已連線 ({ver_tag})"
            if agent_ver < 3:
                r_tone, r_badge, r_btone = "warning", "需重開 RIS", "warning"
            elif match_status in PATIENT_MISMATCH_STATUSES:
                r_tone, r_badge, r_btone = "danger", "病人不一致", "danger"
            elif match_status == "ACCESSION_DIFF" and self.app.check_accession:
                r_tone, r_badge, r_btone = "warning", "單號不符", "warning"
            elif match_status == "MATCH":
                r_tone, r_badge, r_btone = "success", "相符", "success"
            else:
                r_tone, r_badge, r_btone = "neutral", "待命中", "neutral"
        else:
            r_val = "等待 Java 1.4.2 RIS 啟動（連線後自動保護）"
            r_tone, r_badge, r_btone = "neutral", "等待中", "neutral"

        self._draw_status_row(self.row_ris_canvas, "RIS", r_val, r_tone, r_badge, r_btone)

        # Inline Banner only if agent needs restart OR active alert
        banner_kind = None
        banner_title = ""
        banner_sub = ""
        if ris_connected and agent_ver < 3:
            banner_kind = "warning"
            banner_title = "請重新啟動 Java 報告系統一次"
            banner_sub = "RIS 目前尚未載入 v3 打字偵測與檢查單號攔截模組"
        elif alert_active and match_status in PATIENT_MISMATCH_STATUSES:
            banner_kind = "danger"
            banner_title = "正在編輯報告，但 PACS 與 RIS 病人不一致"
            banner_sub = "請切換回正確病人影像；直接送出將被系統攔截確認"
        elif alert_active and match_status == "ACCESSION_DIFF":
            banner_kind = "warning"
            banner_title = "正在編輯報告，檢查單號不在 PACS 可見視窗"
            banner_sub = "可能正看著舊片打字；直接送出將跳出檢查單號確認"

        if banner_kind:
            t = RS_THEMES.get(self.app.theme_mode, RS_THEMES["light"])
            s = self.scale
            c = self.banner_canvas
            w = int(c["width"])
            h = int(c["height"])
            c.delete("all")
            if banner_kind == "danger":
                bg, fg, bdr = t["danger_soft"], t["danger"], t["danger_border"]
            else:
                bg, fg, bdr = t["warning_soft"], t["warning"], t["warning_border"]
            draw_rounded_rect(c, 1, 1, w - 1, h - 1, 10 * s, fill=bg, outline=bdr, width=1.0)
            draw_vector_icon(c, banner_kind, 20 * s, h / 2.0, 16 * s, fg, bg)
            c.create_text(
                36 * s, 17 * s, text=banner_title, fill=fg,
                font=("Microsoft JhengHei UI", -int(round(12 * s)), "bold"), anchor="w",
            )
            c.create_text(
                36 * s, 34 * s, text=banner_sub, fill=t["text_primary"],
                font=("Microsoft JhengHei UI", -int(round(11 * s))), anchor="w",
            )
            if not self._banner_visible:
                self.banner_wrap.pack(after=self.div_bot, fill="x")
                self._banner_visible = True
        elif self._banner_visible:
            self.banner_wrap.pack_forget()
            self._banner_visible = False

        self._draw_logs(logs)


def _poll_worker(ris, requests, results) -> None:
    # Only this thread owns the cached PACS handle, even during shutdown.
    with G3PacsSession() as pacs:
        while True:
            options = requests.get()
            if options is None:
                return
            try:
                result = poll_once(pacs, ris, *options)
            except Exception as exc:
                diagnostics.error("poll", exc)
                # Report only the error type because messages can contain patient data.
                results.put((options, None, type(exc).__name__))
            else:
                diagnostics.recovered("poll")
                results.put((options, result, None))


class GuardApp:
    def __init__(
        self,
        ris: RisBridgeClient,
        interval: float = 0.3,
        beep: bool = True,
        enable_intercept: bool = True,
        check_accession: bool = True,
        theme_mode: str = "light",
        show_when_ok: bool = False,
        show_panel: bool = False,
        enable_tray: bool = True,
        show_study_dates: bool = False,
        study_date_positions: Optional[Dict[str, Tuple[float, float]]] = None,
    ):
        import tkinter as tk

        enable_dpi_awareness()
        self.tk = tk
        self._closing = False
        self._requests = queue.Queue()
        self._results = queue.Queue()
        self._pending_since = None
        self._poll_error = None
        self.ris = ris
        self.interval_ms = max(100, int(interval * 1000))
        self.beep = beep
        self.enable_intercept = enable_intercept
        self.check_accession = check_accession
        self.theme_mode = theme_mode if theme_mode in ("light", "dark") else "light"
        self.show_when_ok = show_when_ok
        self.show_study_dates = show_study_dates
        self.study_date_positions = dict(study_date_positions or {})
        self._date_overlay: Optional[PacsDateOverlay] = None
        self.detector = TypingMismatchDetector()
        self.startup_until = time.monotonic() + 2.5
        self.toast_until = 0.0
        self.toast_status = "WAITING"
        self.toast_headline = ""
        self.toast_detail = ""
        self.old_agent_warned = False
        self.old_agent_until = 0.0
        self._is_visible = True
        self._tray_queue: "queue.Queue[str]" = queue.Queue()
        self._update_queue: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self._state_lock = threading.Lock()
        self.tray: Optional[Win32TrayIcon] = None
        self.logs: List[Tuple[str, str]] = []
        self._last_alert_logged = False
        self.available_update: Optional[Dict[str, Any]] = None
        self._update_busy = False

        self.root = tk.Tk()
        self.root.report_callback_exception = lambda kind, exc, tb: diagnostics.error("tk", exc)
        self.root.title("PACS-RIS Guard HUD")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)

        self._supports_transp = False
        if sys.platform == "win32":
            try:
                self.root.config(bg=TRANSP_KEY)
                self.root.wm_attributes("-transparentcolor", TRANSP_KEY)
                self._supports_transp = True
            except Exception:
                self._supports_transp = False

        self.hud_canvas = tk.Canvas(
            self.root,
            width=int(round(520 * self.scale)),
            height=int(round(58 * self.scale)),
            bd=0,
            highlightthickness=0,
            bg=TRANSP_KEY if self._supports_transp else RS_THEMES[self.theme_mode]["surface_base"],
            takefocus=0,
        )
        self.hud_canvas.pack(fill="both", expand=True)

        self._close_bbox = (0.0, 0.0, 0.0, 0.0)
        self._close_hovered = False
        self._hud_state: Tuple[str, str, str] = ("WAITING", "PACS-RIS Guard 已啟動", self._mode_summary())
        self._hud_w = int(round(520 * self.scale))
        self._hud_h = int(round(58 * self.scale))

        sw = self.root.winfo_screenwidth()
        self.root.geometry(f"+{max(20, (sw - self._hud_w) // 2)}+{int(round(10 * self.scale))}")

        # Drag support + non-focus close hitbox
        self._drag_x = 0
        self._drag_y = 0
        self._dragging = False
        self.hud_canvas.bind("<ButtonPress-1>", self._on_hud_press)
        self.hud_canvas.bind("<B1-Motion>", self._on_hud_drag)
        self.hud_canvas.bind("<ButtonRelease-1>", self._on_hud_release)
        self.hud_canvas.bind("<Motion>", self._on_hud_motion)
        self.hud_canvas.bind("<Leave>", self._on_hud_leave)

        self._apply_theme("WAITING", "PACS-RIS Guard 已啟動", self._mode_summary())
        apply_noactivate_style(self.root)

        self.panel = RadSoonControlPanel(self, scale=self.scale)
        if show_panel:
            self.panel.show()

        if enable_tray and sys.platform == "win32":
            self.tray = Win32TrayIcon(self._get_tray_state, self._tray_queue)
            if not self.tray.start():
                diagnostics.log.error("tray startup failed")
            self._update_tray_icon(alert_status=None)

        # Silent GitHub update check 5s after startup
        self.root.after(5000, lambda: self.start_update_check(silent=True))

    def add_log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.logs.append((ts, msg))
        if len(self.logs) > 20:
            self.logs = self.logs[-20:]

    def _mode_summary(self) -> str:
        acc_str = "單號比對:ON" if self.check_accession else "單號比對:OFF"
        int_str = "F2/F3攔截:ON" if self.enable_intercept else "F2/F3攔截:OFF"
        return f"{acc_str} · {int_str}（點擊系統匣圖示可開啟面板）"

    def _get_tray_state(self) -> Dict[str, Any]:
        with self._state_lock:
            return {
                "check_accession": self.check_accession,
                "enable_intercept": self.enable_intercept,
                "beep": self.beep,
                "show_study_dates": self.show_study_dates,
                "dark_theme": (self.theme_mode == "dark"),
                "update_version": self.available_update.get("latest_version") if self.available_update else None,
            }

    def _save_current_settings(self) -> None:
        with self._state_lock:
            payload = {
                "check_accession": self.check_accession,
                "enable_intercept": self.enable_intercept,
                "beep": self.beep,
                "show_study_dates": self.show_study_dates,
                "study_date_positions": dict(self.study_date_positions),
                "theme": self.theme_mode,
            }
        save_settings(payload)

    def set_check_accession(self, enabled: bool) -> None:
        with self._state_lock:
            self.check_accession = enabled
            self.detector.reset()
        msg = "檢查單號比對：已開啟（防看成舊片）" if enabled else "檢查單號比對：已關閉（僅比對病歷號）"
        self.add_log(msg)
        self._show_toast("MATCH" if enabled else "WAITING", msg, self._mode_summary())
        self._save_current_settings()
        self.panel.refresh_controls()
        self._update_tray_icon(alert_status=None)

    def set_intercept_enabled(self, enabled: bool) -> None:
        with self._state_lock:
            self.enable_intercept = enabled
        msg = "存檔/發送攔截 (F2/F3)：已開啟" if enabled else "存檔/發送攔截 (F2/F3)：已關閉"
        self.add_log(msg)
        self._show_toast("WAITING", msg, self._mode_summary())
        self._save_current_settings()
        self.panel.refresh_controls()

    def set_beep_enabled(self, enabled: bool) -> None:
        with self._state_lock:
            self.beep = enabled
        msg = "警示音效：已開啟" if enabled else "警示音效：已關閉"
        self.add_log(msg)
        self._show_toast("WAITING", msg, self._mode_summary())
        self._save_current_settings()
        self.panel.refresh_controls()

    def set_study_dates_enabled(self, enabled: bool) -> None:
        if enabled == self.show_study_dates:
            return
        with self._state_lock:
            self.show_study_dates = enabled
        if enabled:
            self._open_date_overlay()
        else:
            self._close_date_overlay()
        self.add_log("PACS 檢查日期疊圖已開啟" if enabled else "PACS 檢查日期疊圖已關閉")
        self._save_current_settings()
        self.panel.refresh_controls()

    def toggle_theme(self) -> None:
        with self._state_lock:
            self.theme_mode = "dark" if self.theme_mode == "light" else "light"
        self._save_current_settings()
        self.panel.apply_theme()
        st, hl, dt = self._hud_state
        self._apply_theme(st, hl, dt)

    def _refresh_update_button(self, label: str, variant: Optional[str] = None) -> None:
        t = RS_THEMES.get(self.theme_mode, RS_THEMES["light"])
        self.panel.btn_update.set_text(label, variant=variant)
        self.panel.btn_update.apply_theme(t, t["surface_subtle"])

    def on_update_button_click(self) -> None:
        if self._update_busy:
            return
        if self.available_update and self.available_update.get("download_url"):
            self._prompt_and_install_update(self.available_update)
            return
        self.start_update_check(silent=False)

    def start_update_check(self, silent: bool = False) -> None:
        if self._update_busy:
            return
        self._update_busy = True
        if not silent:
            self._refresh_update_button("檢查中...", variant="secondary")

        def worker() -> None:
            res = check_for_update(current_version=APP_VERSION)
            self._update_queue.put(("check_done", (res, silent)))

        threading.Thread(target=worker, daemon=True, name="UpdateCheck").start()

    def _prompt_and_install_update(self, info: Dict[str, Any]) -> None:
        from tkinter import messagebox

        latest = info.get("latest_version") or ""
        dl_url = info.get("download_url") or ""
        asset_name = info.get("asset_name") or "PacsRisGuard-Setup.exe"
        sha256 = info.get("sha256") or ""
        if not dl_url:
            messagebox.showinfo(
                "GitHub 更新",
                f"偵測到新版本 {latest}，但此 Release 尚未附帶安裝檔。\n\n請前往 GitHub 下載：\n{info.get('release_url')}",
                parent=self.panel.win if self.panel.is_visible() else self.root,
            )
            return

        size_mb = (info.get("asset_size") or 0) / (1024 * 1024)
        size_note = f"（約 {size_mb:.1f} MB）" if size_mb > 0 else ""
        parent = self.panel.win if self.panel.is_visible() else self.root
        if not messagebox.askyesno(
            "發現新版本",
            f"目前已安裝 {APP_VERSION}，GitHub 上有最新版 {latest}{size_note}。\n\n要立即從 GitHub 下載、驗證 SHA-256 並自動升級嗎？",
            parent=parent,
        ):
            return

        self._update_busy = True
        self._refresh_update_button("下載中 0%", variant="secondary")
        self.add_log(f"正在從 GitHub 下載更新 {latest}...")

        def dl_worker() -> None:
            try:
                def on_prog(done: int, total: int) -> None:
                    if total > 0:
                        pct = int(done * 100 / total)
                        self._update_queue.put(("dl_progress", pct))

                path = download_and_verify_update(
                    dl_url,
                    asset_name=asset_name,
                    expected_sha256=sha256,
                    progress_cb=on_prog,
                )
                self._update_queue.put(("dl_done", (True, path)))
            except Exception as exc:
                self._update_queue.put(("dl_done", (False, str(exc))))

        threading.Thread(target=dl_worker, daemon=True, name="UpdateDownload").start()

    def _process_update_events(self) -> None:
        from tkinter import messagebox

        while not self._update_queue.empty():
            kind, payload = self._update_queue.get_nowait()
            if kind == "check_done":
                self._update_busy = False
                res, silent = payload
                if not res.get("ok"):
                    self._refresh_update_button("檢查更新", variant="secondary")
                    if not silent:
                        err = res.get("error") or "無法連線至 GitHub"
                        self.add_log(f"檢查更新失敗：{err}")
                        messagebox.showwarning(
                            "檢查更新失敗",
                            f"無法連線至 GitHub 檢查最新版本：\n{err}",
                            parent=self.panel.win if self.panel.is_visible() else self.root,
                        )
                    continue

                if res.get("has_update"):
                    self.available_update = res
                    latest = res.get("latest_version") or ""
                    self._refresh_update_button(f"更新至 {latest}", variant="primary")
                    self.add_log(f"發現新版本 {latest}（目前 {APP_VERSION}）")
                    if silent:
                        self._show_toast(
                            "MATCH",
                            f"發現新版本 {latest}",
                            "點擊系統匣圖示開啟控制面板即可一鍵更新",
                            seconds=3.5,
                        )
                    else:
                        self._prompt_and_install_update(res)
                else:
                    self.available_update = None
                    self._refresh_update_button("檢查更新", variant="secondary")
                    if not silent:
                        self.add_log(f"已是最新版本 ({APP_VERSION})")
                        self._show_toast("MATCH", f"目前已是最新版本 ({APP_VERSION})", "與 GitHub Release 一致", seconds=2.0)
            elif kind == "dl_progress":
                self._refresh_update_button(f"下載中 {int(payload)}%", variant="secondary")
            elif kind == "dl_done":
                self._update_busy = False
                ok, val = payload
                if ok:
                    self.add_log("更新檔下載並通過 SHA-256 驗證，啟動升級程式...")
                    launched = launch_installer_upgrade(val)
                    if launched:
                        self.shutdown()
                        return
                    self._refresh_update_button("檢查更新", variant="secondary")
                    messagebox.showwarning(
                        "啟動更新失敗",
                        f"無法自動執行安裝程式，請手動執行：\n{val}",
                        parent=self.panel.win if self.panel.is_visible() else self.root,
                    )
                else:
                    self._refresh_update_button(
                        f"更新至 {self.available_update.get('latest_version')}" if self.available_update else "檢查更新",
                        variant="primary" if self.available_update else "secondary",
                    )
                    self.add_log(f"下載更新失敗：{val}")
                    messagebox.showerror(
                        "下載更新失敗",
                        f"從 GitHub 下載或驗證更新檔失敗：\n{val}",
                        parent=self.panel.win if self.panel.is_visible() else self.root,
                    )

    def _update_tray_icon(self, alert_status: Optional[str]) -> None:
        if not self.tray:
            return
        if self._poll_error:
            color = "amber"
            st_text = "監控異常，請手動核對"
        elif alert_status in PATIENT_MISMATCH_STATUSES:
            color = "red"
            st_text = "警示：病人不一致！"
        elif alert_status == "ACCESSION_DIFF":
            color = "amber"
            st_text = "注意：檢查單號不一致！"
        elif self.check_accession:
            color = "blue"
            st_text = "監控中（病歷號＋檢查單號）"
        else:
            color = "green"
            st_text = "監控中（僅比對病歷號）"
        self.tray.update(color, f"{APP_TITLE} - {st_text}")

    def _show_toast(self, status: str, headline: str, detail: str, seconds: float = 2.0) -> None:
        self.toast_status = status
        self.toast_headline = headline
        self.toast_detail = detail
        self.toast_until = time.monotonic() + seconds

    def _process_tray_commands(self) -> bool:
        while not self._tray_queue.empty():
            cmd = self._tray_queue.get_nowait()
            if cmd == "quit":
                self.shutdown()
                return False
            if cmd == "open_panel":
                self.panel.show()
            elif cmd == "activate_existing":
                self.add_log("偵測到重複啟動，已保留目前執行中的 Guard")
                self.panel.show()
                self._show_toast("MATCH", "PACS-RIS Guard 已在執行中", "已為您開啟目前執行中的控制面板", seconds=2.5)
            elif cmd == "toggle_accession":
                self.set_check_accession(not self.check_accession)
            elif cmd == "toggle_intercept":
                self.set_intercept_enabled(not self.enable_intercept)
            elif cmd == "toggle_beep":
                self.set_beep_enabled(not self.beep)
            elif cmd == "toggle_study_dates":
                self.set_study_dates_enabled(not self.show_study_dates)
            elif cmd == "toggle_theme":
                self.toggle_theme()
            elif cmd == "save_settings":
                self._save_current_settings()
            elif cmd == "check_update":
                if self.available_update and self.available_update.get("download_url"):
                    self._prompt_and_install_update(self.available_update)
                else:
                    self.panel.show()
                    self.start_update_check(silent=False)
        return True

    def on_dismiss(self) -> None:
        self.detector.dismiss()
        self.startup_until = 0.0
        self.toast_until = 0.0
        self._set_visible(False)

    def _open_date_overlay(self) -> None:
        with self._state_lock:
            positions = dict(self.study_date_positions)
        self._date_overlay = PacsDateOverlay(positions, self._on_study_dates_moved)

    def _on_study_dates_moved(self, positions: Dict[str, Tuple[float, float]]) -> None:
        """Runs on the overlay thread when a drag ends; saving happens on the Tk thread."""
        with self._state_lock:
            self.study_date_positions = dict(positions)
        self._tray_queue.put("save_settings")

    def _close_date_overlay(self) -> None:
        if self._date_overlay:
            self._date_overlay.close()
            self._date_overlay = None

    def shutdown(self) -> None:
        if self._closing:
            return
        diagnostics.log.info("shutdown requested")
        self._closing = True
        self._requests.put(None)
        try:
            self._close_date_overlay()
        except Exception:
            pass
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
            self.tray = None
        try:
            self.root.destroy()
        except Exception:
            pass

    def _hit_close(self, x: float, y: float) -> bool:
        x1, y1, x2, y2 = self._close_bbox
        return x1 <= x <= x2 and y1 <= y <= y2

    def _on_hud_press(self, ev: Any) -> None:
        if self._hit_close(ev.x, ev.y):
            self._dragging = False
            self.on_dismiss()
            return
        self._dragging = True
        self._drag_x = ev.x_root - self.root.winfo_x()
        self._drag_y = ev.y_root - self.root.winfo_y()

    def _on_hud_drag(self, ev: Any) -> None:
        if self._dragging:
            self.root.geometry(f"+{ev.x_root - self._drag_x}+{ev.y_root - self._drag_y}")

    def _on_hud_release(self, _ev: Any) -> None:
        self._dragging = False

    def _on_hud_motion(self, ev: Any) -> None:
        hov = self._hit_close(ev.x, ev.y)
        if hov != self._close_hovered:
            self._close_hovered = hov
            self.hud_canvas.config(cursor="hand2" if hov else "fleur")
            st, hl, dt = self._hud_state
            self._apply_theme(st, hl, dt)

    def _on_hud_leave(self, _ev: Any) -> None:
        if self._close_hovered:
            self._close_hovered = False
            self.hud_canvas.config(cursor="")
            st, hl, dt = self._hud_state
            self._apply_theme(st, hl, dt)

    def _apply_theme(self, status: str, headline: str, detail: str) -> None:
        self._hud_state = (status, headline, detail)
        t = RS_THEMES.get(self.theme_mode, RS_THEMES["light"])
        s = self.scale

        if status in PATIENT_MISMATCH_STATUSES:
            card_bg = t["danger_soft"]
            accent = t["danger"]
            border = t["danger_border"]
            icon_kind = "danger"
        elif status == "ACCESSION_DIFF":
            card_bg = t["warning_soft"]
            accent = t["warning"]
            border = t["warning_border"]
            icon_kind = "warning"
        elif status == "MATCH":
            card_bg = t["surface_raised"]
            accent = t["success"]
            border = t["border_default"]
            icon_kind = "dot"
        else:
            card_bg = t["surface_raised"]
            accent = t["accent"]
            border = t["border_default"]
            icon_kind = "dot"

        font_title = ("Microsoft JhengHei UI", -int(round(13 * s)), "bold")
        font_detail = ("Consolas" if ("PACS" in detail or "RIS" in detail) else "Microsoft JhengHei UI", -int(round(11.5 * s)))

        tmp1 = self.tk.Label(self.hud_canvas, text=headline, font=font_title)
        tmp2 = self.tk.Label(self.hud_canvas, text=detail, font=font_detail)
        tw = max(tmp1.winfo_reqwidth(), tmp2.winfo_reqwidth())
        tmp1.destroy()
        tmp2.destroy()

        w = max(int(round(360 * s)), min(int(round(780 * s)), tw + int(round(92 * s))))
        h = int(round(58 * s))
        self._hud_w = w
        self._hud_h = h

        c = self.hud_canvas
        c.config(width=w, height=h)
        c.delete("all")

        r = 12 * s if self._supports_transp else 2 * s
        draw_rounded_rect(c, 1, 1, w - 1, h - 1, r, fill=card_bg, outline=border, width=max(1.0, 1.2 * s))

        draw_vector_icon(c, icon_kind, 22 * s, h / 2.0, 18 * s, accent, card_bg)

        text_x = 40 * s
        if detail:
            c.create_text(text_x, 19 * s, text=headline, fill=accent, font=font_title, anchor="w")
            c.create_text(text_x, 39 * s, text=detail, fill=t["text_primary"], font=font_detail, anchor="w")
        else:
            c.create_text(text_x, h / 2.0, text=headline, fill=accent, font=font_title, anchor="w")

        # Close pill on right
        cr = 11 * s
        ccx = w - 20 * s
        ccy = h / 2.0
        self._close_bbox = (ccx - cr - 2 * s, ccy - cr - 2 * s, ccx + cr + 2 * s, ccy + cr + 2 * s)
        if self._close_hovered:
            c.create_oval(ccx - cr, ccy - cr, ccx + cr, ccy + cr, fill=t["surface_hover"], outline="")
        draw_vector_icon(c, "close", ccx, ccy, 10 * s, t["text_secondary"], card_bg)

    def _set_visible(self, visible: bool) -> None:
        if visible and not self._is_visible:
            self.root.deiconify()
            apply_noactivate_style(self.root)
            self._is_visible = True
        elif not visible and self._is_visible:
            self.root.withdraw()
            self._is_visible = False

    def _play_alert_beep(self) -> None:
        if not self.beep or sys.platform != "win32":
            return
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONHAND)
        except Exception:
            pass

    def _service_tray(self) -> None:
        diagnostics.beat("ui")
        try:
            if self._process_tray_commands():
                self._process_update_events()
        except Exception as exc:
            diagnostics.error("ui", exc)
            self.add_log(f"介面操作失敗（{type(exc).__name__}）")
        finally:
            if not self._closing:
                self.root.after(50, self._service_tray)

    def _report_poll_error(self, reason: str) -> None:
        if self._poll_error == reason:
            return
        diagnostics.log.warning("monitor unavailable reason=%s", reason)
        self._poll_error = reason
        self.add_log(f"監控異常（{reason}）")
        self._update_tray_icon(None)
        self._apply_theme("WAITING", "監控異常，請手動核對", f"{reason}，等待恢復中")
        self._set_visible(True)

    def poll(self) -> None:
        if self._closing:
            return
        delay = self.interval_ms
        try:
            options = (self.enable_intercept, self.check_accession)
            if self._pending_since is None:
                diagnostics.beat("poll")
                self._requests.put(options)
                self._pending_since = time.monotonic()
            try:
                previous, result, error = self._results.get_nowait()
            except queue.Empty:
                delay = 25
                if time.monotonic() - self._pending_since >= 5:
                    self._report_poll_error("讀取逾時")
                return
            elapsed = time.monotonic() - self._pending_since
            self._pending_since = None
            if previous != options or elapsed >= 5:
                # Request fresh data after a settings change or a stalled read.
                delay = 0
                if elapsed >= 5:
                    self._report_poll_error("讀取逾時")
                return
            if error:
                self._report_poll_error(error)
                return
            recovering = self._poll_error
            self._poll_error = None
            self._render_poll(*result)
            diagnostics.recovered("render")
            if recovering:
                diagnostics.log.info("monitor recovered")
                self.add_log("監控已恢復")
        except Exception as exc:
            diagnostics.error("render", exc)
            self._report_poll_error(type(exc).__name__)
        finally:
            if not self._closing:
                if self._pending_since is None:
                    diagnostics.beat("poll", delay / 1000)
                self.root.after(delay, self.poll)

    def _render_poll(self, pacs_sum, ris_state, ev) -> None:
        st = ev["status"]

        edit_count = int((ris_state or {}).get("reportEditCount", 0) or 0)
        report_hash = (ris_state or {}).get("reportHash")
        agent_ver = int((ris_state or {}).get("agentVersion", 0) or 0)
        det = self.detector.update(
            raw_status=st,
            ris_pid=ev.get("ris_pid", ""),
            pacs_pids=ev.get("pacs_pids", []),
            ris_acc=ev.get("ris_acc", ""),
            pacs_accs=ev.get("pacs_accs", []),
            check_accession=self.check_accession,
            edit_count=edit_count,
            report_hash=report_hash,
            reliable_edit_tracking=(agent_ver >= 3),
        )

        if det["should_beep"]:
            self._play_alert_beep()

        if det["alert_active"] and not self._last_alert_logged:
            self._last_alert_logged = True
            if st == "MULTI_PATIENT_PACS":
                self.add_log("警示：編輯報告時 PACS 同時開啟多位病人")
            elif st == "ACCESSION_DIFF":
                self.add_log("警示：編輯報告時檢查單號不在 PACS 可見視窗")
            else:
                self.add_log("警示：編輯報告時 PACS 與 RIS 病人不同")
        elif not det["alert_active"]:
            self._last_alert_logged = False

        if ris_state is not None and agent_ver < 3:
            if not self.old_agent_warned:
                self.old_agent_warned = True
                self.old_agent_until = time.monotonic() + 5.0
                self.add_log("提示：RIS 尚未載入新版 Bridge v3，請重開 RIS")
        elif ris_state is not None and agent_ver >= 3:
            self.old_agent_warned = False
            self.old_agent_until = 0.0

        now = time.monotonic()
        if det["alert_active"]:
            if st == "MULTI_PATIENT_PACS":
                headline = "警告：正在編輯報告，但 PACS 混開多位病人！"
            elif st == "ACCESSION_DIFF":
                headline = "注意：正在編輯報告，但檢查單號不在 PACS 可見視窗（可能看成舊片）！"
            else:
                headline = "警告：正在編輯報告，但 PACS 與 RIS 病人不同！"
            self._apply_theme(st, headline, ev["detail"])
            self._set_visible(True)
            self._update_tray_icon(alert_status=st)
        elif now < self.toast_until:
            self._apply_theme(self.toast_status, self.toast_headline, self.toast_detail)
            self._set_visible(True)
            self._update_tray_icon(alert_status=None)
        elif now < self.old_agent_until:
            self._apply_theme(
                "WAITING",
                "請重開 Java 報告系統一次",
                "目前 RIS 尚未載入最新版打字偵測與單號攔截模組 (v3)",
            )
            self._set_visible(True)
            self._update_tray_icon(alert_status=None)
        elif self.show_when_ok:
            self._apply_theme(st, ev["headline"], ev["detail"])
            self._set_visible(True)
            self._update_tray_icon(alert_status=None)
        elif now < self.startup_until:
            self._apply_theme("WAITING", "PACS-RIS Guard 已啟動", self._mode_summary())
            self._set_visible(True)
            self._update_tray_icon(alert_status=None)
        else:
            self._set_visible(False)
            self._update_tray_icon(alert_status=None)

        if self.panel.is_visible():
            self.panel.update_status(
                pacs_connected=bool(pacs_sum.get("connected")),
                pacs_port_count=len(pacs_sum.get("ports") or []),
                pacs_visible_pids=len(ev.get("pacs_pids") or []),
                ris_connected=(ris_state is not None),
                agent_ver=agent_ver,
                match_status=st,
                logs=self.logs,
                alert_active=bool(det["alert_active"]),
            )

    def render_demo_screenshots(self, out_dir: str) -> int:
        """Render anonymized Rad Soon previews (Light/Dark MainWindow + Danger/Warning HUDs)."""
        os.makedirs(out_dir, exist_ok=True)
        demo_logs = [
            ("19:10:02", "PACS 與 RIS 連線正常 (Bridge v3)"),
            ("19:12:18", "檢查單號比對：已開啟（防看成舊片）"),
            ("19:15:40", "警示：編輯報告時檢查單號不在 PACS 可見視窗"),
        ]

        # 1. Danger HUD
        self._apply_theme(
            "MISMATCH",
            "警告：正在編輯報告，但 PACS 與 RIS 病人不同！",
            "PACS: MOCK-PAT-0092  !=  RIS: MOCK-PAT-0041",
        )
        self.root.deiconify()
        self.root.update_idletasks()
        self.root.update()
        capture_hwnd_png(self.root.winfo_id(), os.path.join(out_dir, "hud_danger_mismatch.png"))

        # 2. Warning HUD
        self._apply_theme(
            "ACCESSION_DIFF",
            "注意：正在編輯報告，但檢查單號不在 PACS 可見視窗（可能看成舊片）！",
            "PACS可見日期: 2021-04-12 | RIS單號=ACC-DEMO-20261207",
        )
        self.root.update_idletasks()
        self.root.update()
        capture_hwnd_png(self.root.winfo_id(), os.path.join(out_dir, "hud_warning_accession.png"))
        self.root.withdraw()

        # 3. Control Panel (Light)
        self.theme_mode = "light"
        self.panel.apply_theme()
        self.panel.show()
        self.panel.update_status(
            pacs_connected=True,
            pacs_port_count=2,
            pacs_visible_pids=1,
            ris_connected=True,
            agent_ver=3,
            match_status="MATCH",
            logs=demo_logs,
            alert_active=False,
        )
        self.panel.win.update_idletasks()
        self.panel.win.update()
        hwnd_panel = _user32.GetParent(self.panel.win.winfo_id()) or self.panel.win.winfo_id()
        capture_hwnd_png(hwnd_panel, os.path.join(out_dir, "panel_light.png"))

        # 4. Control Panel (Dark + Warning Banner)
        self.theme_mode = "dark"
        self.panel.apply_theme()
        self.panel.update_status(
            pacs_connected=True,
            pacs_port_count=2,
            pacs_visible_pids=1,
            ris_connected=True,
            agent_ver=3,
            match_status="ACCESSION_DIFF",
            logs=demo_logs,
            alert_active=True,
        )
        self.panel.win.update_idletasks()
        self.panel.win.update()
        capture_hwnd_png(hwnd_panel, os.path.join(out_dir, "panel_dark_alert.png"))

        self.shutdown()
        return 0

    def run(self) -> int:
        try:
            if self.show_study_dates:
                self._open_date_overlay()
            threading.Thread(
                target=_poll_worker, args=(self.ris, self._requests, self._results),
                name="GuardPoll", daemon=True,
            ).start()
            self.root.after(50, self._service_tray)
            self.root.after(50, self.poll)
            self.root.mainloop()
        finally:
            self.shutdown()
        return 0


# ---------------------------------------------------------------------------
# CLI Mode
# ---------------------------------------------------------------------------
def run_cli(
    pacs: G3PacsSession,
    ris: RisBridgeClient,
    interval: float,
    once: bool,
    anonymize: bool = False,
    enable_intercept: bool = True,
    check_accession: bool = True,
) -> int:
    detector = TypingMismatchDetector()
    while True:
        pacs_sum, ris_state, ev = poll_once(
            pacs,
            ris,
            enable_intercept=enable_intercept,
            check_accession=check_accession,
        )
        edit_count = int((ris_state or {}).get("reportEditCount", 0) or 0)
        report_hash = (ris_state or {}).get("reportHash")
        agent_ver = int((ris_state or {}).get("agentVersion", 0) or 0)
        det = detector.update(
            raw_status=ev["status"],
            ris_pid=ev.get("ris_pid", ""),
            pacs_pids=ev.get("pacs_pids", []),
            ris_acc=ev.get("ris_acc", ""),
            pacs_accs=ev.get("pacs_accs", []),
            check_accession=check_accession,
            edit_count=edit_count,
            report_hash=report_hash,
            reliable_edit_tracking=(agent_ver >= 3),
        )
        ts = time.strftime("%H:%M:%S")
        if anonymize:
            print(
                f"[{ts}] status={ev['status']} check_acc={check_accession} "
                f"alert_active={det['alert_active']} "
                f"edit_cnt={edit_count} intercept_cnt={(ris_state or {}).get('interceptCount', 0)} "
                f"pacs_connected={pacs_sum['connected']} "
                f"pacs_pids_cnt={len(ev['pacs_pids'])} ris_has_pid={bool(ev['ris_pid'])}"
            )
        else:
            tag = "TYPING_ALERT" if det["alert_active"] else ev["status"]
            print(f"[{ts}] [{tag}] {ev['headline']} | {ev['detail']}")
        if once:
            return 0
        time.sleep(max(0.1, interval))


def main(argv: Optional[List[str]] = None, *, show_panel_by_default: bool = False) -> int:
    saved = load_settings()
    parser = argparse.ArgumentParser(
        description="INFINITT PACS <-> Java 1.4.2 RIS 智慧防呆（Rad Soon 設計系統＋系統匣控制）"
    )
    parser.add_argument("--interval", type=float, default=0.3, help="輪詢間隔秒數（預設 0.3）")
    parser.add_argument("--beep", dest="beep", action="store_true", default=None, help="開啟警示音")
    parser.add_argument("--no-beep", dest="beep", action="store_false", help="關閉警示音")
    parser.add_argument(
        "--check-accession",
        dest="check_accession",
        action="store_true",
        default=None,
        help="開啟檢查單號比對（預設開啟，亦可在系統匣即時切換）",
    )
    parser.add_argument(
        "--no-check-accession",
        dest="check_accession",
        action="store_false",
        help="關閉檢查單號比對（僅比對病歷號）",
    )
    parser.add_argument(
        "--no-intercept",
        dest="enable_intercept",
        action="store_false",
        default=None,
        help="停用存檔(F2)/存檔發送(F3) 等級二攔截視窗",
    )
    parser.add_argument(
        "--show-when-ok",
        action="store_true",
        help="即使未觸發警示也維持顯示狀態列（預設隱藏）",
    )
    parser.add_argument("--show-panel", action="store_true", default=show_panel_by_default, help="啟動時開啟主控制面板")
    parser.add_argument("--show-study-dates", action="store_true", default=None, help="啟動時放大 PACS 檢查日期")
    parser.add_argument("--no-tray", action="store_true", help="停用右下角系統匣圖示")
    parser.add_argument("--cli", action="store_true", help="使用文字模式而非浮動視窗")
    parser.add_argument("--once", action="store_true", help="檢查一次即結束（搭配 --cli）")
    parser.add_argument("--anonymize", action="store_true", help="CLI 模式隱藏病歷號")
    parser.add_argument("--state-file", default=None, help="指定 RIS bridge state 檔")
    parser.add_argument("--replace", action="store_true", help="若已有執行中的 PACS-RIS Guard，先關閉舊實例再啟動")
    parser.add_argument("--check-update", action="store_true", help="檢查 GitHub Releases 是否有新版本並結束")
    parser.add_argument("--demo-screenshot", default=None, help="產生匿名 UI 預覽 PNG 並結束")
    args = parser.parse_args(argv)

    if args.check_update:
        info = check_for_update(current_version=APP_VERSION)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0 if info.get("ok") else 1

    is_gui_mode = not (args.demo_screenshot or args.cli or args.once)
    single_instance: Optional[SingleInstanceGuard] = None
    if is_gui_mode:
        single_instance = acquire_gui_singleton(replace=args.replace)
        if single_instance is None:
            if sys.stderr is not None:
                try:
                    print("PACS-RIS Guard 已在執行中，已略過重複啟動。", file=sys.stderr)
                except Exception:
                    pass
            return 0

    check_accession = saved["check_accession"] if args.check_accession is None else args.check_accession
    enable_intercept = saved["enable_intercept"] if args.enable_intercept is None else args.enable_intercept
    beep = saved["beep"] if args.beep is None else args.beep
    theme_mode = saved.get("theme", "light")

    try:
        logging_ready = False
        if is_gui_mode:
            base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
            logging_ready = diagnostics.start(os.path.join(base, "RadSoon-PacsRisGuard", "logs"), APP_VERSION)
        ris = RisBridgeClient(state_file=args.state_file) if args.state_file else RisBridgeClient()
        try:
            if args.demo_screenshot:
                app = GuardApp(
                    ris=ris,
                    interval=args.interval,
                    beep=beep,
                    enable_intercept=enable_intercept,
                    check_accession=check_accession,
                    theme_mode=theme_mode,
                    show_when_ok=False,
                    show_panel=False,
                    enable_tray=False,
                )
                return app.render_demo_screenshots(args.demo_screenshot)
            if args.cli or args.once:
                with G3PacsSession() as pacs:
                    return run_cli(
                        pacs,
                        ris,
                        interval=args.interval,
                        once=args.once,
                        anonymize=args.anonymize,
                        enable_intercept=enable_intercept,
                        check_accession=check_accession,
                    )
            app = GuardApp(
                ris=ris,
                interval=args.interval,
                beep=beep,
                enable_intercept=enable_intercept,
                check_accession=check_accession,
                theme_mode=theme_mode,
                show_when_ok=args.show_when_ok,
                show_panel=args.show_panel,
                enable_tray=not args.no_tray,
                show_study_dates=saved["show_study_dates"] if args.show_study_dates is None else args.show_study_dates,
                study_date_positions=saved["study_date_positions"],
            )
            if not logging_ready:
                app.add_log("無法寫入診斷日誌，請檢查資料夾權限")
            return app.run()
        except KeyboardInterrupt:
            return 0
    except Exception as exc:
        diagnostics.error("main", exc)
        raise
    finally:
        if single_instance is not None:
            diagnostics.close()
            single_instance.release()


if __name__ == "__main__":
    sys.exit(main())
