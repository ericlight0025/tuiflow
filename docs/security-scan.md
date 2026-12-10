# 弱點掃描紀錄

## 2026-12-10（第二次：main 97fa6eb 全面重掃）

範圍：main 97fa6eb 的 `tuiflow/`、`services/`、`config/`，以及 GitHub 上所有分支與 PR 的 git 歷史（共 20 個 commit）。工具：pip-audit、bandit、機密掃描（金鑰格式、帳密寫法、內部網址、私有 IP、email、UNC 路徑），加上人工檢查。

| # | 項目 | 結果 | 處理 |
|---|---|---|---|
| 1 | 相依套件已知漏洞（pip-audit）：目前安裝的版本、pyproject 宣告套件的最新版（含 selenium、keyring）、httpx-ntlm、httpx-negotiate-sspi 2.0.0 + pywin32 312 | 無 | — |
| 2 | 靜態掃描（bandit，5,057 行） | 只有低風險 12 項，和前兩次相同：mock 用 `random`、範本的 `try/except/pass`、開 Windows Terminal 與「開啟 log」的子程序（list 參數、沒有 shell） | 不用改 |
| 3 | git 歷史（所有分支與 PR）裡的密碼、token、公司資料 | 無。只有測試用的假值（`SECRET = 'corp'`、假的 Bearer）和 `*.example.local` 範本網址；commit 作者都是 GitHub noreply 信箱 | — |
| 4 | 舊歷史（PR #1 的兩個 commit）誤提交了 `build/` 打包產物 | 沒有敏感內容，只是 mock 與範本程式的副本 | 現在的 main 沒有；`.gitignore` 已排除 `build/` |
| 5 | **終端機控制碼注入（CWE-150）**：服務回傳的文字（例如工單標題、錯誤訊息）含 ESC 時，Textual 會原樣送到終端機。`ESC ] 0 ;` 可改視窗標題、`ESC [ 2 J` 可清畫面，OSC 52 在部分終端機可寫剪貼簿，也能偽造畫面上顯示的內容 | **已修**（中） | 服務回傳（`Worker._call`、`Engine.fetch`）一律清掉換行與 tab 以外的控制字元；工單快取載入時也清；提示訊息再擋一次。用真的偽終端機跑 TUI 驗證 |
| 6 | 控制碼寫進 log：用 `type` 或 `tuiflow log` 看 log 時會被終端機執行 | **已修**（低） | log 裡的控制字元寫成 `\x1b` 這種形式（traceback 也是）；`tuiflow log` 印出前再跳脫一次，舊 log 也安全 |
| 7 | 畫面上的外部資料被當成 markup（例如 `[@click=…]`） | 安全 | 表格與詳情都用純文字；提示訊息預設關掉 markup |
| 8 | GitHub 的 Dependabot alerts | 未開啟 | 建議到 repo 的 Settings → Code security 開啟，套件出現漏洞時 GitHub 會通知 |

httpx-negotiate-sspi 2.0.0 的 `httpx` extra 要求 httpx < 0.29：公司若用它做 Windows 整合認證，httpx 會停在 0.28.x（目前沒有已知漏洞）。

## 2026-12-10

範圍：V0.1 之後新增的程式：每頁筆數（#2）、Mac 風格設定頁（#3）、除錯 Log（#4）。工具：pip-audit、bandit，加上人工檢查。

| # | 項目 | 結果 | 處理 |
|---|---|---|---|
| 1 | 相依套件已知漏洞（pip-audit） | 無 | — |
| 2 | 靜態掃描（bandit） | 只有低風險：「開啟 log」「開啟資料夾」用 `os.startfile`／`xdg-open`（list 參數、沒有 shell） | 只開 `.log`／`.txt` 檔，其他一律改開資料夾 |
| 3 | 密碼、token 寫進 log | **已處理** | 表單 secret 欄位的值、`auth.secret()` 讀到的值登記遮蔽成 `***`（traceback 也遮）；另外遮 `password=`、`token:`、`Bearer …` 這類寫法 |
| 4 | 按鍵寫進 log 洩漏輸入的密碼 | 安全 | 只記動作名稱（例如 `toggle_dry_run`），不記按鍵與輸入的文字 |
| 5 | log 偽造：工單標題等外部資料含換行，假造出另一行 log（CWE-117） | **已修** | 訊息裡的換行跳脫成 `\n`；traceback 照舊多行 |
| 6 | log 路徑設錯，把 log 附加到 `settings.yaml` 或資料庫 | **已修** | `log.file` 副檔名限定 `.log`／`.txt`，設定頁與載入時都檢查 |
| 7 | 第三方套件的 DEBUG log（Selenium 會記送出的欄位值） | 注意 | 預設 `libs_level: WARNING`；改 DEBUG 時已登記的密碼仍會遮，但分享 log 前先看過 |
| 8 | log 檔寫入失敗時把錯誤印到畫面 | 安全 | 不輸出到終端機；設定頁顯示最近一次錯誤 |
| 9 | 歷史分頁 | 安全 | `LIMIT` 參數化；每頁筆數有下限 5 |
| 10 | 設定頁搜尋、分類與欄位名稱 | 安全 | 純文字顯示，不解析 markup |

## 2026-12-09

範圍：`tuiflow/`、`services/`、`config/`、git 全部歷史。工具：pip-audit、bandit，加上人工檢查。

| # | 項目 | 結果 | 處理 |
|---|---|---|---|
| 1 | 相依套件已知漏洞（pip-audit） | 無 | — |
| 2 | 靜態掃描（bandit） | 只有低風險 5 項：mock 用 `random`、launcher 用 `subprocess`（list 參數、沒有 shell） | 不用改 |
| 3 | git 歷史中的密碼、token | 無；只有環境變數名稱 `CORP_API_TOKEN` 這種佔位 | — |
| 4 | 匯出 xlsx／csv 的公式注入：OA 標題如果是 `=HYPERLINK(...)`，Excel 開檔會當公式 | **已修** | xlsx 一律存成文字；csv 開頭加 `'` |
| 5 | 排程畫面的名稱用 Rich markup 解析，名稱含 `[/x]` 會讓畫面出錯 | **已修** | 改用純文字 |
| 6 | Selenium 範本把工單號直接拼進網址 | **已修** | 改成 URL 編碼 |
| 7 | 畫面顯示 OA 資料（工單清單、歷史、詳情、通知） | 安全 | 都用純文字，不解析 markup |
| 8 | `{prev.x}` 參數代換 | 安全 | 只查 dict，不能碰物件屬性 |
| 9 | SQL | 安全 | 參數化；f-string 只用在程式內固定的表名、欄名 |
| 10 | `secret: true` 欄位 | 安全 | 不寫入 DB、log、匯出 |
| 11 | YAML 載入 | 安全 | `safe_load`／ruamel safe |
| 12 | TLS | 預設驗證憑證（`verify_tls: true`） | 公司若要關掉，只對單一服務設定 |

## 到公司要注意（設計上的信任邊界，不是 bug）

- `services.yaml` 和 `TUIFLOW_SERVICES` 會載入指定的 Python 類別：能改 `config/` 的人就能執行程式碼。`config/` 只給自己寫入權限。
- `data/`（SQLite、state.json、logs、匯出）是明文，會有工單資料；`DEBUG` 等級的 log 還有每一步的參數與結果。放在自己的使用者資料夾，不要放共用磁碟；回報問題要附 log 時先看過內容。
- 服務的錯誤訊息會進歷史；真服務拋例外時不要把 token 或完整網址放進訊息。
- repo 是公開的：公司程式碼、網址、設定只放 `services/company/`、`config/services.company.yaml`（已在 .gitignore）。
- 套件版本只有下限：到公司第一次裝好、測過之後執行 `pip freeze > requirements.lock`，之後重裝用 `pip install -r requirements.lock`，避免裝到沒驗證過的新版本。
