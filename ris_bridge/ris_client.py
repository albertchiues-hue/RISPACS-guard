#!/usr/bin/env python3
"""
Python client for RisBridgeAgent (Java 1.4.2 assistive_technologies bridge).
Communicates over 127.0.0.1 using the per-session token written to
%TEMP%/infinitt_ris_bridge.json.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import tempfile
from typing import Any, Dict, Optional


DEFAULT_STATE_FILE = os.path.join(tempfile.gettempdir(), "infinitt_ris_bridge.json")


def _default_selectors_file() -> str:
    if getattr(sys, "frozen", False):
        local_app = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
        candidates = [
            os.path.join(local_app, "RadSoon-PacsRisGuard", "ris_selectors.json"),
            os.path.join(os.path.dirname(sys.executable), "ris_selectors.json"),
            os.path.join(getattr(sys, "_MEIPASS", ""), "ris_selectors.json"),
        ]
        for c in candidates:
            if c and os.path.isfile(c):
                return c
        return candidates[1]
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "ris_selectors.json")


DEFAULT_SELECTORS_FILE = _default_selectors_file()


def load_selectors(path: str = DEFAULT_SELECTORS_FILE) -> Dict[str, str]:
    """Load optional manual Swing path overrides from ris_selectors.json."""
    if path is None or not str(path).strip():
        return {}
    target = _default_selectors_file() if path == DEFAULT_SELECTORS_FILE else path
    if not target or not os.path.isfile(target):
        return {}
    try:
        with open(target, "r", encoding="utf-8") as f:
            data = json.load(f)
        out: Dict[str, str] = {}
        for k in ("patientPath", "accessionPath", "reportPath"):
            v = data.get(k)
            if isinstance(v, str) and v.strip():
                out[k] = v.strip()
        return out
    except Exception:
        return {}


class RisBridgeError(RuntimeError):
    """Raised when the RIS bridge returns an error or cannot be reached."""


class RisBridgeClient:
    def __init__(
        self,
        state_file: str = DEFAULT_STATE_FILE,
        selectors_file: str = DEFAULT_SELECTORS_FILE,
        timeout: float = 2.0,
    ):
        self.state_file = state_file
        self.selectors_file = selectors_file
        self.timeout = timeout
        self._cached_port: Optional[int] = None
        self._cached_token: Optional[str] = None
        self._cached_mtime: Optional[float] = None

    def _load_connection_info(self) -> tuple[int, str]:
        if not os.path.isfile(self.state_file):
            raise RisBridgeError(
                f"找不到 RIS Bridge 連線資訊 ({self.state_file})，請確認 Java 報告系統已啟動並已安裝 RisBridgeAgent。"
            )
        st = os.stat(self.state_file)
        if (
            self._cached_port is not None
            and self._cached_token is not None
            and self._cached_mtime == st.st_mtime
        ):
            return self._cached_port, self._cached_token

        with open(self.state_file, "r", encoding="utf-8") as f:
            info = json.load(f)
        port = int(info["port"])
        token = str(info["token"])
        self._cached_port = port
        self._cached_token = token
        self._cached_mtime = st.st_mtime
        return port, token

    def _invalidate_cache(self) -> None:
        self._cached_port = None
        self._cached_token = None
        self._cached_mtime = None

    def request(self, cmd: str, **params: Any) -> Dict[str, Any]:
        port, token = self._load_connection_info()
        payload: Dict[str, Any] = {"token": token, "cmd": cmd}
        for k, v in params.items():
            if v is not None:
                payload[k] = v

        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=self.timeout) as sock:
                sock.settimeout(self.timeout)
                sock.sendall(line)
                chunks = []
                while True:
                    data = sock.recv(65536)
                    if not data:
                        break
                    chunks.append(data)
                    if b"\n" in data:
                        break
        except OSError as exc:
            self._invalidate_cache()
            raise RisBridgeError(f"無法連線至 RIS Bridge (127.0.0.1:{port}): {exc}") from exc

        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            raise RisBridgeError("RIS Bridge 回傳空內容")
        resp = json.loads(raw)
        if not resp.get("ok"):
            raise RisBridgeError(resp.get("error") or f"未知錯誤: {resp}")
        return resp

    def is_available(self) -> bool:
        try:
            self.ping()
            return True
        except Exception:
            return False

    def ping(self) -> Dict[str, Any]:
        return self.request("ping")

    def inspect(self, mask: bool = True) -> Dict[str, Any]:
        return self.request("inspect", mask=mask)

    def read_state(
        self,
        selectors: Optional[Dict[str, str]] = None,
        include_report: bool = False,
    ) -> Dict[str, Any]:
        sel = selectors if selectors is not None else load_selectors(self.selectors_file)
        return self.request(
            "read_state",
            patientPath=sel.get("patientPath"),
            accessionPath=sel.get("accessionPath"),
            reportPath=sel.get("reportPath"),
            includeReport=include_report,
        )

    def sync_and_read(
        self,
        pacs_connected: bool,
        pacs_patient_ids: list[str],
        pacs_accessions: list[str],
        pacs_study_dates: Optional[list[str]] = None,
        intercept_enabled: bool = True,
        check_accession: bool = True,
        selectors: Optional[Dict[str, str]] = None,
        include_report: bool = False,
    ) -> Dict[str, Any]:
        sel = selectors if selectors is not None else load_selectors(self.selectors_file)
        try:
            return self.request(
                "sync_and_read",
                pacsConnected=bool(pacs_connected),
                pacsPatientIds=list(pacs_patient_ids),
                pacsAccessions=list(pacs_accessions),
                pacsStudyDates=list(pacs_study_dates or []),
                interceptEnabled=bool(intercept_enabled),
                checkAccession=bool(check_accession),
                patientPath=sel.get("patientPath"),
                accessionPath=sel.get("accessionPath"),
                reportPath=sel.get("reportPath"),
                includeReport=include_report,
            )
        except RisBridgeError as exc:
            if "UNKNOWN_CMD" in str(exc):
                resp = self.read_state(selectors=sel, include_report=include_report)
                resp["syncSupported"] = False
                return resp
            raise

    def read_report(self, report_path: Optional[str] = None) -> Dict[str, Any]:
        sel = load_selectors(self.selectors_file)
        return self.request(
            "read_report",
            patientPath=sel.get("patientPath"),
            accessionPath=sel.get("accessionPath"),
            reportPath=report_path or sel.get("reportPath"),
        )

    def insert_text(
        self,
        text: str,
        mode: str = "caret",
        report_path: Optional[str] = None,
        expected_patient_id: Optional[str] = None,
        confirm_replace_all: bool = False,
    ) -> Dict[str, Any]:
        sel = load_selectors(self.selectors_file)
        return self.request(
            "insert_text",
            text=text,
            mode=mode,
            patientPath=sel.get("patientPath"),
            reportPath=report_path or sel.get("reportPath"),
            expectedPatientId=expected_patient_id,
            confirmReplaceAll=confirm_replace_all,
        )


def _print_inspect_table(resp: Dict[str, Any]) -> None:
    comps = resp.get("components", [])
    print(f"Showing components: {len(comps)}")
    for c in comps:
        flag = "*" if c.get("focused") else ("E" if c.get("editable") else " ")
        cls_short = c.get("class", "").split(".")[-1]
        print(
            f"[{flag}] {c.get('path')} | {cls_short} "
            f"({c.get('x')},{c.get('y')} {c.get('w')}x{c.get('h')}) | "
            f"text={c.get('text')!r}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="RIS Java 1.4.2 Bridge 測試與讀寫客戶端"
    )
    parser.add_argument("--state-file", default=DEFAULT_STATE_FILE, help="指定 bridge state JSON 檔")
    parser.add_argument("--ping", action="store_true", help="測試連線")
    parser.add_argument("--inspect", action="store_true", help="列出 Swing 元件樹（預設遮罩輸入文字）")
    parser.add_argument("--raw", action="store_true", help="搭配 --inspect 顯示未遮罩文字（本機對位用）")
    parser.add_argument("--state", action="store_true", help="讀取病歷號、檢查單號與報告框狀態")
    parser.add_argument("--read-report", action="store_true", help="讀取完整報告文字")
    parser.add_argument("--insert", default=None, help="寫入文字到報告框")
    parser.add_argument(
        "--mode",
        choices=("caret", "append", "replace_all"),
        default="caret",
        help="寫入模式（預設 caret：插入在游標處）",
    )
    parser.add_argument("--expected-pid", default=None, help="安全防護：寫入前必須相符的病歷號")
    parser.add_argument("--report-path", default=None, help="手動指定報告框 Swing path")
    parser.add_argument("--confirm-replace-all", action="store_true", help="確認 replace_all 模式")
    parser.add_argument("--json", action="store_true", help="以 JSON 輸出")
    args = parser.parse_args()

    client = RisBridgeClient(state_file=args.state_file)
    try:
        if args.ping:
            resp = client.ping()
        elif args.inspect:
            resp = client.inspect(mask=not args.raw)
            if not args.json:
                _print_inspect_table(resp)
                return 0
        elif args.read_report:
            resp = client.read_report(report_path=args.report_path)
        elif args.insert is not None:
            resp = client.insert_text(
                text=args.insert,
                mode=args.mode,
                report_path=args.report_path,
                expected_patient_id=args.expected_pid,
                confirm_replace_all=args.confirm_replace_all,
            )
        else:
            # Default: --state
            resp = client.read_state()

        print(json.dumps(resp, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
