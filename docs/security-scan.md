# 弱點掃描紀錄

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
