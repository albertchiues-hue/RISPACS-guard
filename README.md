<p align="center">
  <img src="ris_bridge/assets/icon128.png" width="84" alt="PACS-RIS Guard Logo" />
</p>

# PACS-RIS Guard (`v3.3.2`)

**INFINITT G3 PACS × Java 1.4.2 RIS 智慧防呆與防錯報守護工具**  
Smart patient & accession-number mismatch guard for **INFINITT G3 PACS (`3.0.11.5`)** and legacy **Java 1.4.2 (`j2re1.4.2_19`) Swing RIS**.

---

## 當 Guard 沒有回應時

在 Windows 檔案總管的網址列輸入 `%LOCALAPPDATA%\RadSoon-PacsRisGuard\logs`。請記下發生時間，保留 `guard.log` 和同資料夾的 `guard.log.1` 到 `guard.log.4`（若有）。每個檔案約 1 MiB，重新啟動後會接續記錄。

桌面版每分鐘記錄一次 `heartbeat`。主介面（`ui`）、系統匣（`tray`）或輪詢（`poll`）逾期 5 秒時，會記錄 `stalled` 和各 Python 執行緒的堆疊，恢復後記錄 `responsive`。若程式突然終止或整個 Python 執行環境凍結，可能只留下最後一次心跳。日誌只保存在本機，不記錄病人識別資料、報告、變數內容或原始例外訊息。

## 核心功能 Features

- **唯讀讀取 G3 PACS 視窗狀態**：透過 `ReadProcessMemory` 直接讀取 `CVLayoutManager` 中**目前可見 Port** 的病歷號、檢查單號（Accession No.）、檢查日期與多視窗狀態，**完全不修改 `G3PACS.exe` 二進位檔案**。
- **Java 1.4.2 `assistive_technologies` 橋接模組 (`RisBridgeAgent` v3)**：安裝於 `j2re1.4.2_19\lib\ext`（與 `jre6` 完全隔離），免修改或重新打包醫院 JNLP/WebStart 程式。
- **靜默待命、僅在打字編輯不符時浮動提醒**：
  - 打報告途中單純切換 PACS 看其他病人或舊片時保持安靜，不打擾閱片。
  - 若在 PACS 與 RIS **病人不符（紅色）** 或 **檢查單號不在 PACS 可見視窗／可能看成舊片（黃色）** 時於報告框編輯文字，立即顯示無焦點干擾（`WS_EX_NOACTIVATE`）浮動警示條與可選警示音。
- **等級二送出攔截 (`F2` / `F3`)**：在病人或檢查單號不符狀態下點擊或按下 `存檔(F2)` / `存檔發送(F3)`，會先於 Java RIS 內彈出預設「取消」的確認視窗（`暫存` 不攔截），確認放行後再執行原動作。
- **Rad Soon 系統匣與控制面板**：支援淺色／深色主題、即時切換「檢查單號比對（防看成舊片）」、「F2/F3 送出攔截」、「警示音效」與 Windows 開機自動啟動。
- **放大檢查日期**：在 Guard 控制面板或系統匣選單開啟「放大 PACS 檢查日期」。各影像分格會以半透明大字 `YYYY-MM-DD` 蓋在 PACS 原本的日期上（不擋病人姓名）。可直接拖曳標籤，同一版面（如 2x2）的所有分格會一起移動，位置依版面分別記憶。無法確認日期或分格位置時會隱藏標籤。此功能預設關閉。
- **GitHub 自動檢查與一鍵更新**：啟動時於背景靜默檢查 GitHub Releases 最新版本，亦可隨時從控制面板或系統匣點擊「檢查更新」，透過 SHA-256 驗證後一鍵升級安裝。

---

## 同事一鍵安裝 Quick Install

1. 前往本儲存庫右側 **[Releases](https://github.com/albertchiues-hue/RISPACS-guard/releases)** 下載最新版的 `PacsRisGuard-Setup.exe`（免安裝 Python）。
2. 雙擊執行 `PacsRisGuard-Setup.exe`，確認偵測到 `Java 1.4.2 JRE`（預設 `C:\Program Files (x86)\Java\j2re1.4.2_19`，亦可手動指定路徑）後點擊 **「立即安裝」**。
3. 若安裝時 Java 報告系統（RIS）原本開著，**重開一次 RIS** 即可載入 `RisBridgeAgent` v3 橋接模組。
4. 日後可隨時透過 Windows「新增或移除程式」或安裝目錄內的 `Uninstall.exe` 完整移除並自動還原 `accessibility.properties.bak`。

---

## 隱私與臨床安全設計 Privacy & Safety Guarantees

- **零 PACS 二進位修改**：[read_g3_ports.py](read_g3_ports.py) 僅以唯讀方式讀取記憶體指標與字串。
- **本機連線驗證與抗 CSRF**：Java 橋接僅監聽 `127.0.0.1` 隨機連接埠、每次啟動產生隨機 128-bit Token 寫入 `%TEMP%\infinitt_ris_bridge.json`，並拒絕非 JSON-line（如瀏覽器 HTTP GET/POST）請求。
- **零病人個資落地**：不記錄、不上傳也不儲存病歷號、病人姓名、檢查單號或報告內容至硬碟或介面紀錄。
- **Fail-Open 安全機制**：若 PACS 關閉、目前無開啟影像或 Python 監控未連線／超過 5 秒未同步，`F2`/`F3` 送出攔截自動放行，不阻礙臨床作業。
- **不影響其他 Java 版本**：僅套用於指定的 Java 1.4.2 JRE，不觸碰 `jre6` 或其他 JRE。

---

## 從原始碼建置 Building from Source

需先安裝 Python 3.x（搭配 `Pillow`；建置Script會自動安裝 `pyinstaller`）、Windows .NET Framework 4.x `csc.exe`，以及編譯 Java 1.4 用的 `jdk1.6.0_02` + `j2re1.4.2_19\lib\rt.jar`：

```powershell
# 1. 重新編譯 Java 1.4.2 (class major 48) RisBridgeAgent.jar
.\ris_bridge\Build-RisBridge.ps1

# 2. 封裝獨立 PacsRisGuard.exe 與 PacsRisGuard-Setup.exe
.\ris_bridge\Build-Installer.ps1
```

---

## 目錄結構 Repository Layout

- [read_g3_ports.py](read_g3_ports.py) — INFINITT G3 PACS 唯讀記憶體掃描器
- [ris_bridge/pacs_ris_guard.py](ris_bridge/pacs_ris_guard.py) — 主監控程式、打字不符偵測、Win32 系統匣與 Rad Soon 控制面板
- [ris_bridge/ris_client.py](ris_bridge/ris_client.py) — Java RIS Bridge TCP/JSON 客戶端
- [ris_bridge/ris_selectors.json](ris_bridge/ris_selectors.json) — 博愛醫院 Pohai RIS 欄位路徑設定
- [ris_bridge/java/risbridge/RisBridgeAgent.java](ris_bridge/java/risbridge/RisBridgeAgent.java) — Java 1.4.2 `assistive_technologies` 代理程式與 `F2`/`F3` 攔截器
- [ris_bridge/installer/SetupWizard.cs](ris_bridge/installer/SetupWizard.cs) — Rad Soon 風格 Windows 安裝／解除安裝精靈
- [ris_bridge/Build-RisBridge.ps1](ris_bridge/Build-RisBridge.ps1) / [ris_bridge/Build-Installer.ps1](ris_bridge/Build-Installer.ps1) — JAR 與安裝程式建置腳本
