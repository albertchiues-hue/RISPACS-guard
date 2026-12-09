# PACS 檢查日期疊圖實作計畫

在 Guard 系統匣加入「放大 PACS 檢查日期」。開啟後，從同一筆影像檢查資料配對每格的位置和日期，再用 Windows 透明浮動視窗顯示。

- [x] 在 `read_g3_ports.py` 加入 `G3PacsSession.read_study_date_panes()`，複用現有 G3 連線與唯讀記憶體讀取。疊圖在連續兩次讀到相同版面與 StudyDate 後顯示。原有 Guard CLI 已通過啟動檢查。
- [x] 在 `ris_bridge/pacs_date_overlay.py` 根據 G3 每格的原生視窗取得座標及遮擋狀態，並繪製 Win32 透明標籤。測試涵蓋同版面雙螢幕、日期互換、重複日期、含時間的檢查日期及位置無效時隱藏。
- [x] 在 `ris_bridge/pacs_ris_guard.py` 接上系統匣選項與啟停流程，並打包獨立的 Windows 試用版。
- [x] 在工作站的 INFINITT G3 驗證兩台螢幕共八格均顯示日期，標籤處的滑鼠命中仍指向各自的影像分格。
