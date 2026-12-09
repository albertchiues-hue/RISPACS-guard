#!/usr/bin/env python3
"""
INFINITT G3 PACS (3.0.11.5 BN 11) Live Port / Series / Image Reader
-------------------------------------------------------------------
Read-only memory inspector (no injection, no binary patching) that reads
the Series and currently displayed Image for every Port (VirtualMonitor)
in a running G3PACS.exe process.

Requirements:
    - Windows, Python 3.8+ (standard library only, 32-bit or 64-bit Python)
    - INFINITT G3 Viewer 3.0.11.5 BN 11 (verified at runtime via RTTI)

Usage:
    python read_g3_ports.py
    python read_g3_ports.py --visible-only
    python read_g3_ports.py --json
    python read_g3_ports.py --uids
    python read_g3_ports.py --watch 0.5

Can also be imported as a module:
    from read_g3_ports import read_g3_ports
    ports = read_g3_ports()
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
import struct
import sys
import time
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Offsets for INFINITT G3 Viewer 3.0.11.5 BN 11
# ---------------------------------------------------------------------------
RVA_LAYOUT_MANAGER = 0x3B16E0          # G3Viewer.dll global CVLayoutManager
OFF_LM_VM_LIST = 0x40                  # CList<CVVirtualMonitor*>

OFF_VM_PORT_ID = 0x68                  # int port index
OFF_VM_DATA_UNIT = 0x80                # CVDataUnit*
OFF_VM_PANE_ARRAY = 0x84               # CArray<CVWindowPane*>
OFF_VM_INFO = 0xAC                     # CVVirtualMonitorInfo*
OFF_VM_FU_ARRAY = 0xD0                 # CArray<CVFunctionUnit*>
OFF_VM_VISIBLE = 0x10C                 # int (1 = visible on screen, 0 = hidden)

OFF_VMI_ARRAY_DATA = 0x08              # CVVirtualMonitorInfo +0x04 CArray m_pData -> _VIRTUAL_MONITOR_INFO[0]
OFF_PANE_WND = 0x4C                    # CVWnd* with this pane's native window
OFF_PANE_RECT = 0x5C                   # RECT {left, top, right, bottom}
OFF_WND_HWND = 0x20                    # CVWnd / MFC CWnd::m_hWnd (32-bit)

OFF_DU_STUDY = 0x30                    # CVDataStudyInfo*
OFF_DU_SERIES = 0x34                   # CVDataSeriesInfo*

OFF_STUDY_PATIENT_ID = 0x50            # CStringW PatientID
OFF_STUDY_PATIENT_AGE = 0x60           # CStringW PatientAge
OFF_STUDY_UID = 0x64                   # CStringW StudyInstanceUID
OFF_STUDY_DATE = 0x68                  # CStringW StudyDate
OFF_STUDY_PATIENT_SEX = 0x6C           # CStringW PatientSex
OFF_STUDY_DESC = 0x70                  # CStringW StudyDescription
OFF_STUDY_MODALITY = 0x74              # CStringW Modality
OFF_STUDY_BODYPART = 0x84              # CStringW BodyPartExamined
OFF_STUDY_ACCESSION_NO = 0x88          # CStringW AccessionNo
OFF_STUDY_SERIES_DATA = 0xEC           # CVDataSeriesInfo** (m_pData)
OFF_STUDY_SERIES_COUNT = 0xF0          # int (m_nSize)

OFF_SER_STUDY_UID = 0x08               # CStringW StudyInstanceUID
OFF_SER_SERIES_UID = 0x0C              # CStringW SeriesInstanceUID
OFF_SER_NUMBER = 0x14                  # CStringW SeriesNumber (DICOM Se#)
OFF_SER_MODALITY = 0x18                # CStringW Modality
OFF_SER_DATETIME = 0x1C                # CStringW SeriesDateTime
OFF_SER_DESCRIPTION = 0x24             # CStringW SeriesDescription
OFF_SER_BODYPART = 0x28                # CStringW BodyPartExamined
OFF_SER_INST_ARRAY = 0x30              # CArray<CVDataInstanceInfo*>

OFF_INST_SOP_UID = 0x30                # CStringW SOPInstanceUID
OFF_INST_NUMBER = 0x80                 # int DICOM InstanceNumber

OFF_2DFU_RENDERER = 0x34               # CV2DRenderer*
OFF_2DFU_VIEW = 0x38                   # CV2DView*
OFF_2DFU_PARAMSET = 0x3C               # CV2DParamSet*
OFF_2DPARAMSET_CUR_IDX = 0x120         # int 0-based current image index
OFF_2DRENDERER_CUR_IDX = 0x130         # int 0-based rendered image index


# ---------------------------------------------------------------------------
# Win32 API bindings (x86 / x64 safe)
# ---------------------------------------------------------------------------
TH32CS_SNAPPROCESS = 0x00000002
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("th32ModuleID", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("GlblcntUsage", wintypes.DWORD),
        ("ProccntUsage", wintypes.DWORD),
        ("modBaseAddr", ctypes.c_void_p),
        ("modBaseSize", wintypes.DWORD),
        ("hModule", wintypes.HMODULE),
        ("szModule", wintypes.WCHAR * 256),
        ("szExePath", wintypes.WCHAR * 260),
    ]


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE

kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = wintypes.BOOL

kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = wintypes.BOOL

kernel32.Module32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
kernel32.Module32FirstW.restype = wintypes.BOOL

kernel32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
kernel32.Module32NextW.restype = wintypes.BOOL

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE

kernel32.ReadProcessMemory.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]
kernel32.ReadProcessMemory.restype = wintypes.BOOL

kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass
class PortInfo:
    port_index: int
    monitor_index: int
    visible: bool
    rect: Tuple[int, int, int, int]
    empty: bool
    modality: str = ""
    series_number: str = ""
    series_index_in_study: Optional[int] = None
    total_series_in_study: Optional[int] = None
    series_description: str = ""
    series_datetime: str = ""
    body_part: str = ""
    image_index: Optional[int] = None          # 1-based displayed slice index
    total_images: int = 0
    dicom_instance_number: Optional[int] = None
    study_instance_uid: str = ""
    series_instance_uid: str = ""
    sop_instance_uid: str = ""
    patient_id: str = ""
    accession_no: str = ""
    study_date: str = ""
    study_description: str = ""
    patient_sex: str = ""


@dataclass(frozen=True)
class StudyDatePane:
    hwnd: int
    study_date: str
    study_uid: str = field(repr=False)


# ---------------------------------------------------------------------------
# Low-level 32-bit process memory reader
# ---------------------------------------------------------------------------
class ProcessMemoryReader:
    def __init__(self, pid: int):
        self.pid = pid
        self.handle = kernel32.OpenProcess(
            PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, pid
        )
        if not self.handle:
            err = ctypes.get_last_error()
            raise PermissionError(
                f"無法開啟 G3PACS.exe (PID={pid}) 進行讀取 (Win32 Error {err})，"
                f"請確認權限是否與 G3PACS.exe 一致。"
            )
        self._rtti_cache: Dict[int, Optional[str]] = {}

    def close(self) -> None:
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self) -> "ProcessMemoryReader":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def read_bytes(self, addr: int, size: int) -> Optional[bytes]:
        if addr < 0x10000 or addr >= 0x7FFF0000 or size <= 0:
            return None
        buf = ctypes.create_string_buffer(size)
        n_read = ctypes.c_size_t(0)
        ok = kernel32.ReadProcessMemory(
            self.handle, ctypes.c_void_p(addr), buf, size, ctypes.byref(n_read)
        )
        if not ok or n_read.value != size:
            return None
        return buf.raw

    def read_u32(self, addr: int) -> int:
        raw = self.read_bytes(addr, 4)
        return struct.unpack("<I", raw)[0] if raw else 0

    def read_i32(self, addr: int) -> int:
        raw = self.read_bytes(addr, 4)
        return struct.unpack("<i", raw)[0] if raw else 0

    def read_cstring_w(self, field_addr: int) -> str:
        """Read an ATL/MFC 32-bit CStringW stored at field_addr."""
        psz = self.read_u32(field_addr)
        if psz < 0x00100000 or psz >= 0x7FFF0000 or (psz & 1):
            return ""
        hdr = self.read_bytes(psz - 16, 16)
        if not hdr:
            return ""
        p_mgr, length, alloc_len, refs = struct.unpack("<Iiii", hdr)
        if (
            p_mgr < 0x00100000
            or p_mgr >= 0x7FFF0000
            or length < 0
            or length > 1024
            or alloc_len < length
            or refs < -1
        ):
            return ""
        if length == 0:
            return ""
        raw = self.read_bytes(psz, length * 2)
        if not raw:
            return ""
        return raw.decode("utf-16-le", errors="replace")

    def read_mfc_carray_ptrs(self, arr_addr: int, max_items: int = 20000) -> List[int]:
        """Read MFC CArray<T*>: +4 m_pData, +8 m_nSize."""
        p_data = self.read_u32(arr_addr + 4)
        n_size = self.read_i32(arr_addr + 8)
        if p_data < 0x10000 or n_size <= 0 or n_size > max_items:
            return []
        raw = self.read_bytes(p_data, n_size * 4)
        if not raw:
            return []
        return list(struct.unpack(f"<{n_size}I", raw))

    def read_mfc_clist_ptrs(self, list_addr: int, max_items: int = 500) -> List[int]:
        """Read MFC CList<T*>: +4 m_pNodeHead, +12 m_nCount; CNode {pNext, pPrev, data}."""
        node = self.read_u32(list_addr + 4)
        count = self.read_i32(list_addr + 12)
        if count <= 0 or count > max_items:
            return []
        out: List[int] = []
        guard = 0
        while node and guard < count + 5:
            raw = self.read_bytes(node, 12)
            if not raw:
                break
            p_next, _p_prev, data = struct.unpack("<III", raw)
            out.append(data)
            node = p_next
            guard += 1
        return out

    def read_rtti_name(self, obj_addr: int) -> Optional[str]:
        """Resolve 32-bit MSVC RTTI class name from object's vtable pointer."""
        vtbl = self.read_u32(obj_addr)
        if vtbl in self._rtti_cache:
            return self._rtti_cache[vtbl]
        name = self._read_rtti_from_vtbl(vtbl)
        self._rtti_cache[vtbl] = name
        return name

    def _read_rtti_from_vtbl(self, vtbl: int) -> Optional[str]:
        if vtbl < 0x00400000 or vtbl >= 0x7FFF0000 or (vtbl & 3):
            return None
        col = self.read_u32(vtbl - 4)
        if col < 0x00400000 or col >= 0x7FFF0000 or (col & 3):
            return None
        cb = self.read_bytes(col, 20)
        if not cb:
            return None
        sig, offset, _cd_off, td_ptr, _chd_ptr = struct.unpack("<IIIII", cb)
        if sig != 0 or offset > 0x10000:
            return None
        nb = self.read_bytes(td_ptr + 8, 96)
        if not nb or not nb.startswith(b".?A"):
            return None
        nul = nb.find(b"\x00")
        if nul > 0:
            nb = nb[:nul]
        return nb.decode("ascii", errors="ignore")


# ---------------------------------------------------------------------------
# Process & module discovery
# ---------------------------------------------------------------------------
def find_process_id(exe_name: str = "G3PACS.exe") -> Optional[int]:
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE:
        return None
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            target = exe_name.lower()
            while True:
                if pe.szExeFile.lower() == target:
                    return int(pe.th32ProcessID)
                if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                    break
    finally:
        kernel32.CloseHandle(snap)
    return None


def find_module_base(pid: int, module_name: str) -> Optional[int]:
    snap = kernel32.CreateToolhelp32Snapshot(
        TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid
    )
    if snap == INVALID_HANDLE_VALUE:
        return None
    try:
        me = MODULEENTRY32W()
        me.dwSize = ctypes.sizeof(MODULEENTRY32W)
        if kernel32.Module32FirstW(snap, ctypes.byref(me)):
            target = module_name.lower()
            while True:
                if me.szModule.lower() == target:
                    return int(me.modBaseAddr)
                if not kernel32.Module32NextW(snap, ctypes.byref(me)):
                    break
    finally:
        kernel32.CloseHandle(snap)
    return None


# ---------------------------------------------------------------------------
# High-level INFINITT G3 port reader
# ---------------------------------------------------------------------------
def _read_ports_from_reader(
    mem: ProcessMemoryReader,
    g3viewer_base: int,
    include_patient_info: bool = False,
) -> List[PortInfo]:
    """Read all Ports (CVVirtualMonitor) using an open ProcessMemoryReader."""
    lm_addr = g3viewer_base + RVA_LAYOUT_MANAGER

    # Runtime safety check: verify CVLayoutManager RTTI matches expected build
    lm_rtti = mem.read_rtti_name(lm_addr)
    if lm_rtti != ".?AVCVLayoutManager@@":
        raise RuntimeError(
            f"版本不相符：G3Viewer.dll+0x{RVA_LAYOUT_MANAGER:X} 的 RTTI 為 "
            f"{lm_rtti!r}（預期 '.?AVCVLayoutManager@@'）。"
            f"本腳本僅適用於 INFINITT G3 3.0.11.5 BN 11。"
        )

    vms = mem.read_mfc_clist_ptrs(lm_addr + OFF_LM_VM_LIST)
    ports: List[PortInfo] = []

    for idx, vm in enumerate(vms):
        # Monitor index from CVVirtualMonitorInfo -> CArray<_VIRTUAL_MONITOR_INFO>[0]
        vmi = mem.read_u32(vm + OFF_VM_INFO)
        vmi_data = mem.read_u32(vmi + OFF_VMI_ARRAY_DATA) if vmi else 0
        mon_idx = mem.read_i32(vmi_data) if vmi_data else -1

        visible = mem.read_i32(vm + OFF_VM_VISIBLE) != 0

        # Viewport rectangle from first CVWindowPane
        panes = mem.read_mfc_carray_ptrs(vm + OFF_VM_PANE_ARRAY)
        rect = (0, 0, 0, 0)
        if panes:
            raw_rect = mem.read_bytes(panes[0] + OFF_PANE_RECT, 16)
            if raw_rect:
                rect = struct.unpack("<iiii", raw_rect)

        du = mem.read_u32(vm + OFF_VM_DATA_UNIT)
        if not du:
            ports.append(
                PortInfo(
                    port_index=idx,
                    monitor_index=mon_idx,
                    visible=visible,
                    rect=rect,
                    empty=True,
                )
            )
            continue

        study = mem.read_u32(du + OFF_DU_STUDY)
        ser = mem.read_u32(du + OFF_DU_SERIES)
        if not ser:
            ports.append(
                PortInfo(
                    port_index=idx,
                    monitor_index=mon_idx,
                    visible=visible,
                    rect=rect,
                    empty=True,
                )
            )
            continue

        study_uid = mem.read_cstring_w(ser + OFF_SER_STUDY_UID)
        series_uid = mem.read_cstring_w(ser + OFF_SER_SERIES_UID)
        series_num = mem.read_cstring_w(ser + OFF_SER_NUMBER)
        modality = mem.read_cstring_w(ser + OFF_SER_MODALITY)
        series_dt = mem.read_cstring_w(ser + OFF_SER_DATETIME)
        series_desc = mem.read_cstring_w(ser + OFF_SER_DESCRIPTION)
        body_part = mem.read_cstring_w(ser + OFF_SER_BODYPART)

        patient_id = ""
        accession_no = ""
        study_date = ""
        study_desc = ""
        patient_sex = ""
        ser_pos: Optional[int] = None
        total_ser: Optional[int] = None

        if study:
            if include_patient_info:
                patient_id = mem.read_cstring_w(study + OFF_STUDY_PATIENT_ID)
                accession_no = mem.read_cstring_w(study + OFF_STUDY_ACCESSION_NO)
                study_date = mem.read_cstring_w(study + OFF_STUDY_DATE)
                study_desc = mem.read_cstring_w(study + OFF_STUDY_DESC)
                patient_sex = mem.read_cstring_w(study + OFF_STUDY_PATIENT_SEX)

            # Find position of this series inside CVDataStudyInfo's series list
            s_data = mem.read_u32(study + OFF_STUDY_SERIES_DATA)
            s_cnt = mem.read_i32(study + OFF_STUDY_SERIES_COUNT)
            if s_data >= 0x10000 and 0 < s_cnt < 1000:
                total_ser = s_cnt
                raw_s = mem.read_bytes(s_data, s_cnt * 4)
                if raw_s:
                    s_ptrs = struct.unpack(f"<{s_cnt}I", raw_s)
                    for k, sp in enumerate(s_ptrs):
                        if sp == ser:
                            ser_pos = k + 1
                            break

        inst_ptrs = mem.read_mfc_carray_ptrs(ser + OFF_SER_INST_ARRAY)
        total_images = len(inst_ptrs)

        # Locate CV2DFunctionUnit (verified via RTTI, fallback to index 0)
        fus = mem.read_mfc_carray_ptrs(vm + OFF_VM_FU_ARRAY)
        fu_2d = 0
        for fu in fus:
            if mem.read_rtti_name(fu) == ".?AVCV2DFunctionUnit@@":
                fu_2d = fu
                break
        if not fu_2d and fus:
            fu_2d = fus[0]

        cur_idx_0: Optional[int] = None
        if fu_2d:
            pset = mem.read_u32(fu_2d + OFF_2DFU_PARAMSET)
            if pset:
                val = mem.read_i32(pset + OFF_2DPARAMSET_CUR_IDX)
                if 0 <= val < total_images:
                    cur_idx_0 = val
            if cur_idx_0 is None:
                rend = mem.read_u32(fu_2d + OFF_2DFU_RENDERER)
                if rend:
                    val = mem.read_i32(rend + OFF_2DRENDERER_CUR_IDX)
                    if 0 <= val < total_images:
                        cur_idx_0 = val

        image_index_1: Optional[int] = None
        dicom_inst_num: Optional[int] = None
        sop_uid = ""
        if cur_idx_0 is not None and 0 <= cur_idx_0 < total_images:
            image_index_1 = cur_idx_0 + 1
            inst = inst_ptrs[cur_idx_0]
            if inst:
                sop_uid = mem.read_cstring_w(inst + OFF_INST_SOP_UID)
                dicom_inst_num = mem.read_i32(inst + OFF_INST_NUMBER)

        ports.append(
            PortInfo(
                port_index=idx,
                monitor_index=mon_idx,
                visible=visible,
                rect=rect,
                empty=False,
                modality=modality,
                series_number=series_num,
                series_index_in_study=ser_pos,
                total_series_in_study=total_ser,
                series_description=series_desc,
                series_datetime=series_dt,
                body_part=body_part,
                image_index=image_index_1,
                total_images=total_images,
                dicom_instance_number=dicom_inst_num,
                study_instance_uid=study_uid,
                series_instance_uid=series_uid,
                sop_instance_uid=sop_uid,
                patient_id=patient_id,
                accession_no=accession_no,
                study_date=study_date,
                study_description=study_desc,
                patient_sex=patient_sex,
            )
        )

    return ports


def read_g3_ports(
    pid: Optional[int] = None, include_patient_info: bool = False
) -> List[PortInfo]:
    """Read all Ports (CVVirtualMonitor) from the running G3PACS.exe process."""
    if pid is None:
        pid = find_process_id("G3PACS.exe")
        if pid is None:
            raise RuntimeError("找不到執行中的 G3PACS.exe，請先開啟 INFINITT PACS。")

    g3viewer_base = find_module_base(pid, "G3Viewer.dll")
    if not g3viewer_base:
        raise RuntimeError(
            f"在 G3PACS.exe (PID={pid}) 中找不到 G3Viewer.dll，請確認已登入開啟 Viewer。"
        )

    with ProcessMemoryReader(pid) as mem:
        return _read_ports_from_reader(
            mem, g3viewer_base, include_patient_info=include_patient_info
        )


class G3PacsSession:
    """Cached handle session for fast (~0.2 ms) repeated polling of G3PACS.exe."""

    def __init__(self, pid: Optional[int] = None):
        self.fixed_pid = pid
        self.pid: Optional[int] = None
        self.g3viewer_base: Optional[int] = None
        self._reader: Optional[ProcessMemoryReader] = None

    def close(self) -> None:
        if self._reader is not None:
            self._reader.close()
            self._reader = None
        self.pid = None
        self.g3viewer_base = None

    def __enter__(self) -> "G3PacsSession":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _ensure_connected(self) -> bool:
        if self._reader is not None and self.g3viewer_base:
            # Fast RTTI sanity check; if process restarted or handle stale, reconnect
            if self._reader.read_rtti_name(self.g3viewer_base + RVA_LAYOUT_MANAGER) == ".?AVCVLayoutManager@@":
                return True
            self.close()

        pid = self.fixed_pid if self.fixed_pid is not None else find_process_id("G3PACS.exe")
        if not pid:
            return False
        base = find_module_base(pid, "G3Viewer.dll")
        if not base:
            return False
        try:
            reader = ProcessMemoryReader(pid)
        except PermissionError:
            raise
        except Exception:
            return False

        if reader.read_rtti_name(base + RVA_LAYOUT_MANAGER) != ".?AVCVLayoutManager@@":
            reader.close()
            raise RuntimeError(
                f"版本不相符：G3Viewer.dll+0x{RVA_LAYOUT_MANAGER:X} 不是 CVLayoutManager。"
            )
        self.pid = pid
        self.g3viewer_base = base
        self._reader = reader
        return True

    def read_ports(self, include_patient_info: bool = True) -> List[PortInfo]:
        if not self._ensure_connected():
            return []
        assert self._reader is not None and self.g3viewer_base is not None
        try:
            return _read_ports_from_reader(
                self._reader,
                self.g3viewer_base,
                include_patient_info=include_patient_info,
            )
        except Exception:
            self.close()
            if not self._ensure_connected():
                return []
            assert self._reader is not None and self.g3viewer_base is not None
            return _read_ports_from_reader(
                self._reader,
                self.g3viewer_base,
                include_patient_info=include_patient_info,
            )

    def read_study_date_panes(self) -> Tuple[StudyDatePane, ...]:
        """Read only the layout and study fields needed by the date overlay."""
        if not self._ensure_connected():
            return ()
        assert self._reader is not None and self.g3viewer_base is not None
        mem = self._reader
        layout = self.g3viewer_base + RVA_LAYOUT_MANAGER
        panes = []
        for vm in mem.read_mfc_clist_ptrs(layout + OFF_LM_VM_LIST):
            unit = mem.read_u32(vm + OFF_VM_DATA_UNIT)
            study = mem.read_u32(unit + OFF_DU_STUDY) if unit else 0
            series = mem.read_u32(unit + OFF_DU_SERIES) if unit else 0
            study_uid = mem.read_cstring_w(study + OFF_STUDY_UID) if study else ""
            date = ""
            if study_uid and series and study_uid == mem.read_cstring_w(series + OFF_SER_STUDY_UID):
                if mem.read_i32(series + OFF_SER_INST_ARRAY + 8) > 0:
                    date = mem.read_cstring_w(study + OFF_STUDY_DATE)
            for pane in mem.read_mfc_carray_ptrs(vm + OFF_VM_PANE_ARRAY, max_items=128):
                if mem.read_rtti_name(pane) != ".?AVCVWindowPane@@":
                    continue
                wnd = mem.read_u32(pane + OFF_PANE_WND)
                if wnd and mem.read_rtti_name(wnd) == ".?AVCVWnd@@":
                    hwnd = mem.read_u32(wnd + OFF_WND_HWND)
                    if hwnd:
                        panes.append(StudyDatePane(hwnd, date, study_uid))
        return tuple(panes)

    def get_active_patient_summary(self) -> dict:
        ports = self.read_ports(include_patient_info=True)
        if not ports:
            return {
                "connected": self._reader is not None,
                "visible_patient_ids": [],
                "visible_accessions": [],
                "visible_study_dates": [],
                "ports": [],
            }
        vis_pids: List[str] = []
        vis_accs: List[str] = []
        vis_dates: List[str] = []
        for p in ports:
            if p.empty or not p.visible:
                continue
            pid_s = p.patient_id.strip()
            acc_s = p.accession_no.strip()
            date_s = p.study_date.strip()[:10] if p.study_date else ""
            if pid_s and pid_s not in vis_pids:
                vis_pids.append(pid_s)
            if acc_s and acc_s not in vis_accs:
                vis_accs.append(acc_s)
            if date_s and date_s not in vis_dates:
                vis_dates.append(date_s)
        return {
            "connected": True,
            "visible_patient_ids": vis_pids,
            "visible_accessions": vis_accs,
            "visible_study_dates": vis_dates,
            "ports": ports,
        }


# ---------------------------------------------------------------------------
# CLI formatting
# ---------------------------------------------------------------------------
def format_table(ports: List[PortInfo], show_uids: bool = False) -> str:
    lines: List[str] = []
    header = (
        f"{'Port':<6} {'Mon':<4} {'Vis':<4} {'Date':<10} {'Mod':<4} "
        f"{'Se#':<6} {'StudySe':<8} {'Im':<10} {'Series Description'}"
    )
    lines.append(header)
    lines.append("-" * max(len(header) + 18, 92))
    for p in ports:
        vis_s = "YES" if p.visible else "no"
        if p.empty:
            lines.append(
                f"P{p.port_index:<5} M{p.monitor_index:<3} {vis_s:<4} {'(EMPTY)'}"
            )
            continue
        date_only = p.series_datetime[:10] if p.series_datetime else ""
        study_se = (
            f"{p.series_index_in_study}/{p.total_series_in_study}"
            if p.series_index_in_study and p.total_series_in_study
            else "-"
        )
        im_str = (
            f"{p.image_index}/{p.total_images}"
            if p.image_index is not None
            else f"-/{p.total_images}"
        )
        lines.append(
            f"P{p.port_index:<5} M{p.monitor_index:<3} {vis_s:<4} {date_only:<10} "
            f"{p.modality:<4} {p.series_number:<6} {study_se:<8} {im_str:<10} "
            f"{p.series_description}"
        )
        if show_uids:
            lines.append(f"       StudyUID : {p.study_instance_uid}")
            lines.append(f"       SeriesUID: {p.series_instance_uid}")
            lines.append(f"       SOPUID   : {p.sop_instance_uid}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="讀取 INFINITT G3 PACS (3.0.11.5 BN 11) 各 Port 目前顯示的 Series 與 Image"
    )
    parser.add_argument("--pid", type=int, default=None, help="指定 G3PACS.exe 的 PID")
    parser.add_argument(
        "--visible-only", action="store_true", help="僅顯示目前螢幕上可見的 Port"
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 格式輸出")
    parser.add_argument("--uids", action="store_true", help="表格模式中一併顯示 DICOM UID")
    parser.add_argument(
        "--include-patient",
        action="store_true",
        help="一併讀取 PatientID / AccessionNo（預設不顯示以避免印出個資）",
    )
    parser.add_argument(
        "--watch",
        type=float,
        nargs="?",
        const=0.5,
        default=None,
        help="持續監看並每 N 秒更新一次（預設 0.5 秒）",
    )
    args = parser.parse_args()

    def run_once() -> None:
        ports = read_g3_ports(pid=args.pid, include_patient_info=args.include_patient)
        if args.visible_only:
            ports = [p for p in ports if p.visible]
        if args.json:
            print(json.dumps([asdict(p) for p in ports], ensure_ascii=False, indent=2))
        else:
            print(format_table(ports, show_uids=args.uids))
            if args.include_patient:
                for p in ports:
                    if not p.empty and (p.patient_id or p.accession_no):
                        print(f"  P{p.port_index}: PatID={p.patient_id}  Acc={p.accession_no}  StudyDate={p.study_date}")

    try:
        if args.watch is not None:
            interval = max(0.1, args.watch)
            while True:
                if not args.json:
                    os.system("cls")
                    print(f"[{time.strftime('%H:%M:%S')}] INFINITT G3 Ports (Ctrl+C 結束)\n")
                run_once()
                time.sleep(interval)
        else:
            run_once()
    except KeyboardInterrupt:
        return 0
    except Exception as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
