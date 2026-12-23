# tuiflow

個人用、YAML 驅動的 TUI 自動化工具（Python + Textual）。按數字鍵選功能，背景單一 Worker 依序執行，結果存 SQLite，可在 TUI 查歷史。

在家用 `services/mock` 把框架做完；到公司只新增 `services/company/` 與 `config/services.company.yaml`，核心不動。

設計文件：個人 TUI 自動化框架 設計文件 v1（Claude Doc）

![主畫面：選單 + OA 工單](docs/screenshots/6_tickets_selected.png)

## 架構

![架構圖](docs/architecture.png)

畫面只跟 `Engine` 說話；任務排進一條佇列，由一個背景 Worker 依序執行服務，狀態經 `EventBus` 回到畫面。工單清單用 `Engine.fetch` 直接呼叫，不進佇列。完整說明（任務狀態、自動過流程的防呆、目錄職責）見 [docs/architecture.html](docs/architecture.html)。

![任務狀態](docs/task-states.png)

## 安裝與執行

需要 Python 3.12 以上。

```bat
py -m venv .venv
.venv\Scripts\pip install -e .[dev]
.venv\Scripts\python -m tuiflow check   :: 只檢查 YAML
run.bat                                 :: 開 TUI（建議在 Windows Terminal）
.venv\Scripts\python -m tuiflow log -n 100   :: 看 log 檔位置與最後 100 行
```

macOS / Linux：`python3 -m venv .venv && .venv/bin/pip install -e '.[dev]' && .venv/bin/python -m tuiflow`

跑測試：`.venv\Scripts\python -m pytest`（推送到 main 和每個 PR，GitHub Actions 會在 Ubuntu 與 Windows 各跑一次全部測試）

## 操作

| 鍵 | 動作 |
|---|---|
| `1`-`9` | 選擇選單項目（也可上下鍵 + Enter） |
| `0` / `Esc` | 返回上一層 |
| `m` | 回主選單 |
| `h` | 執行歷史 |
| `c` | 取消執行中的任務 |
| `q` / `Ctrl+Q` | 離開 |
| `r` | 重新取主畫面工單清單（不管快取） |
| `s` | 設定頁（左邊分類、右邊分組卡片；`Ctrl+F` 搜尋，`Ctrl+S` 儲存立即生效） |
| `p` | 定時批次畫面 |
| `Ctrl+D` | 切換試跑模式（不真的送出、不寫檔） |
| `Ctrl+L` | 重新載入 config/*.yaml（也會自動偵測變更） |
| `t` | 輪換佈景主題（記到 `settings.yaml`） |
| `F1` `F2` `F5` `Ctrl+T` | 直達鍵（在 `config/keys.yaml` 或設定頁修改） |

以上全部的鍵都可以改：按 `s` 進設定頁的「快速鍵」分類，直接輸入或按「錄」後按下想要的鍵。直達鍵可新增、刪除，選要開的選單項目。工單動作鍵（`a`、`d`）也在這裡改。存檔會寫回 `keys.yaml`／`menu.yaml`（保留註解），立即生效；鍵重複或格式錯會標出來，不會存。

表單：`Enter` 下一欄、最後一欄 `Enter` 或 `Ctrl+S` 送出、`Esc` 取消。
歷史畫面：`Enter` 看詳情／展開批次、`r` 以相同參數重跑、`f` 只看失敗、`/` 篩選名稱、`[` `]` 換頁、`x` 匯出 xlsx/csv（`settings.yaml` 的 `export`）。命令列也可以：`tuiflow export --days 7 --format csv`。

畫面右側是佇列面板（執行中、排隊中、最近結果），底部狀態列顯示目前任務、佇列數與最後結果。

## 主畫面 OA 工單（目前為 mock）

啟動時呼叫 `home_panel.service`（`oa_tickets`）取工單清單顯示在主選單下方。這次呼叫不排進佇列，也不寫進歷史，之後每 `refresh_sec` 秒自動更新，按 `r` 可以手動更新。

| 鍵（清單有焦點時，`Tab` 切換） | 動作 |
|---|---|
| `空白` | 選取／取消目前這張（可多選） |
| `*` | 全選／全不選（只選本頁） |
| `[` `]` | 上一頁／下一頁（每頁筆數 `ticket_panel.page_size`，預設 20） |
| `a` | 自動過流程（`oa_approve`）：每張排一個任務，執行前會確認 |
| `d` | 下載文件（`oa_download`）：存到 `settings.yaml` 的 `download_dir/日期/` |
| `Enter` | 帶單號開「查單號」（`on_select`） |

`/` 可以篩選（關鍵字用空白分隔，每個都要符合），條件會記住；`*` 全選只選篩選後、目前這一頁看得到的。沒有選取時，動作只對游標所在那一張。

**快取**：啟動時先顯示上次的清單（灰色、標「快取」），背景再抓新的。`cache_ttl_sec` 秒內自動更新不會重打 API。按動作鍵時如果清單不是剛抓的，會先重抓並比對：已經不在清單的工單直接略過，狀態變了的會列在確認框讓你確認。過流程的服務送出前也會再查一次當下狀態。處理中的工單前面顯示 `⋯`，全部跑完後會自動重新取清單。

這三支服務目前都是 `services/mock/oa.py` 的 mock：「退回」狀態的工單過流程會失敗，成功的會從清單消失。公司版的寫法範本在 `services/examples/`（`OATickets`、`OAApprove`、`OADownload`）。動作在 `menu.yaml` 的 `home_panel.actions` 設定，`params` 可以用 `{欄位}` 取那一列的值。

## 其他功能（參數都在 `settings.yaml`，按 `s` 在設定頁修改）

- **設定頁**：仿 Mac「系統設定」。左邊是分類（一般、外觀、工單清單、執行與歷史、定時批次、通知、瀏覽器、快速鍵、除錯 Log），`↑` `↓` 切換、`Enter` 進右邊；右邊是圓角分組卡片，每列左邊是名稱和說明，右邊是開關、下拉或輸入框。`Ctrl+F` 搜尋設定（標出符合的欄位，`Enter` 跳過去），下方顯示還有幾項沒存；存檔有錯會跳到那個分類並標紅，整批不存。`還原` 放棄這次的修改。視窗窄於 90 欄會自動縮小側欄。

  ![設定頁](docs/screenshots/11_settings.png)

- **失敗自動重試**：只有可重試的失敗才會重試，包括網路斷線、逾時、`Failure(retryable=True)`。次數和等待時間在 `retry` 設定，第二次之後等待時間加倍。各服務可以在 `services.yaml` 用 `retry:` 個別覆寫。測試工具 › 8「不穩定任務」可以看效果。
- **試跑**：`Ctrl+D` 全域切換，狀態列會出現黃色「試跑模式」。確認框有「先試跑 (D)」可以單次試跑。服務用 `ctx.dry_run` 判斷要不要跳過有副作用的步驟，mock 服務都已支援。
- **定時批次**：排程器真的會照時間觸發，`schedule.jobs` 可以設 `at: "08:30"` 加 `days`，或用 `every_min`。目前兩個排程都是觸發空服務（`MockNoop`）。最後執行時間存在 `data/state.json`，重開不會重複觸發；程式沒開而錯過的排程預設略過（`catch_up`）。`p` 畫面可以啟用／停用排程或立即執行一次。
- **完成通知**：批次結束、多張工單動作結束、排程結束、任何失敗時，呼叫 `notify.service`。目前是 mock，會寫到 `data/notifications.log`。
- **每頁筆數**：工單清單（`ticket_panel.page_size`，預設 20）與執行歷史（`history.page_size`，預設 50），`[` `]` 換頁；工單的 `*` 全選只選本頁。
- **字體大小**：`window.font_size`。設定頁存檔會立即寫入 Windows Terminal 的 tuiflow 設定，下次開啟生效；開著時可用 `Ctrl+=` / `Ctrl+-` 即時縮放。
- **佈景主題**：設定頁可選 21 個 Textual 內建主題，選了立即預覽，沒存檔就還原。`t` 直接輪換。
- **熱重載**：改 `config/*.yaml` 會自動重載。設定寫錯時保留舊設定，並提示錯在哪裡。
- **除錯 Log**：像 log4j，每一步都寫進 `data/logs/tuiflow.log`：時間（到毫秒）、等級、執行緒、模組與行號、任務 id。超過 5 MB 自動輪替，保留 5 個舊檔。設定頁的「除錯 Log」分類可以開關、選等級（查問題用 `DEBUG`）、改路徑和大小，存檔立即生效不用重開；「開啟 log」「開啟資料夾」直接打開。httpx、selenium 等第三方套件另外設等級（預設 `WARNING`）。密碼、token 會換成 `***`：表單的 secret 欄位、`auth.secret()` 讀到的值都登記遮蔽，`password=…`、`Bearer …` 這類寫法也會遮掉。程式當掉時 traceback 會寫進 log，結束時提示 log 位置。

  ```
  2026-12-10 08:59:18.613 INFO  [tuiflow-worker] tuiflow.service.oa_approve:107 task=4768f3bf - start oa_approve「自動過流程 OA26121001」
  2026-12-10 08:59:19.815 DEBUG [tuiflow-worker] tuiflow.service.oa_approve:119 task=4768f3bf - 第 1 次呼叫 1202 ms → Success OA26121001 已自動過流程
  2026-12-10 08:59:26.033 WARNING [tuiflow-worker] tuiflow.service.flaky_job:128 task=e643a2b1 - attempt 1 failed: OA 暫時無回應; retry in 0.5s
  ```

## 設定檔（`config/`）

| 檔案 | 內容 |
|---|---|
| `menu.yaml` | 選單樹、批次步驟、輸入欄位、主畫面清單（`home_panel`） |
| `services.yaml` | 有哪些服務、用哪個類別、怎麼認證（在家指向 mock） |
| `keys.yaml` | 全域鍵與直達鍵 |
| `settings.yaml` | 所有可調參數：路徑、除錯 Log、重試、試跑、工單清單快取、排程、通知、匯出、熱重載（設定頁可直接改） |

設定資料夾預設 `./config`，可用環境變數 `TUIFLOW_CONFIG` 指定；服務檔可用 `TUIFLOW_SERVICES` 指定（`run.bat` 偵測到 `services.company.yaml` 會自動用它）。

### menu.yaml 項目類型

| type | 必填 | 按下後 |
|---|---|---|
| `submenu` | `items` | 進子選單 |
| `service` | `service`；選用 `fields`、`params`、`repeat` | 有 fields 先跳表單，否則直接排入佇列 |
| `batch` | `steps`；選用 `fields`、`confirm` | 表單 → 確認 → 依序執行，任一步失敗就停 |
| `view` | `view: history` | 開執行歷史 |

欄位型別：`text`、`date`（`default: today`）、`int`、`choice`（配 `options`）。可加 `required`、`pattern`、`secret: true`（不寫入歷史，重跑時要重新輸入）。

批次步驟的 `params` 可以用 `{欄位名}` 與 `{prev.xxx}`（上一步 `Success.data`）。

### keys.yaml

```yaml
global:
  history: h
  cancel: c
  home: m
  quit: [q, ctrl+q]
  back: escape
  refresh: r
  dry_run: ctrl+d
  settings: s
  schedule: p
  reload: ctrl+l
  theme: t
shortcuts:
  - { key: f1, run: "1.1", label: 查單號 }   # run = 選單路徑
  - { key: f5, run: "2",   label: 每日例行 }
```

數字鍵保留給選單；重複的鍵、不存在的選單路徑，啟動時就會報錯並指出位置。

## 寫一個服務

```python
from tuiflow.services import Service, Success, Failure

class MyService(Service):
    def run(self, task, ctx):
        if ctx.cancelled():
            return self.cancelled_result()
        return Success(data={"x": 1}, message="完成")
```

- 同步撰寫即可，在 Worker 執行緒中跑；拋出的例外會被接住變成失敗紀錄。
- API 類繼承 `HttpService`（`self.client(ctx)` 已套 auth），網頁類繼承 `SeleniumService`（實作 `run_browser`，driver 會自動關）。範本在 `services/examples/`。
- `services/company/` 已在 `.gitignore`，公司程式碼只放公司電腦，也不會打進 wheel。
- 有副作用的服務一定要看 `ctx.dry_run`：試跑時做完檢查就回 Success，不按送出、不寫檔。
- **寫入類服務**（簽核、送單）在 `services.yaml` 設 `write: true`：預設只送一次，不套用全域重試。送出前要再讀一次並核對單號、狀態、流程節點，不符或讀不到就回 Failure。送出後逾時、收到 HTTP 5xx 或回覆解析失敗，框架會呼叫服務的 `check_outcome(task, ctx)` 唯讀查明，期間按了取消也會查：`"written"` 視為成功、`"not_written"` 才重送、`None` 記為「送出結果待確認」，不會記成已取消。能確定沒送出的（登入失效、HTTP 3xx／4xx、服務自己回不可重試的 Failure）不查，直接算失敗。執行中程式被關掉，下次啟動也記為「送出結果待確認」。服務端支援冪等鍵（`ctx.idempotency_key`）時可加 `idempotent: true`。
- 同一個資料庫只能開一個 tuiflow（`<db>.lock` 檔案鎖），第二個會提示後退出。

## 到公司

1. clone 這個 repo，建 venv，`pip install -e .[selenium]`（Windows 整合認證另裝 `httpx-negotiate-sspi` 或 `httpx-ntlm`）。
2. `config/services.company.example.yaml` 複製成 `config/services.company.yaml`，填真實 URL。
3. 在 `services/company/` 寫服務（參考 `services/examples/`）。
4. `run.bat login` 開瀏覽器手動登入 SSO 一次，之後 Selenium 沿用 profile。
5. `run.bat check` 確認設定，然後 `run.bat`。
6. 出問題時：設定頁「除錯 Log」把等級改 `DEBUG`（連線問題再把第三方套件也改 `DEBUG`），重做一次，再看 `data/logs/tuiflow.log`（`python -m tuiflow log -n 200`）。分享 log 前先看過內容。

## 目錄

```
config/            YAML 設定
tuiflow/
  app.py           Textual App、快速鍵註冊、熱重載、設定存檔
  logging_setup.py 除錯 Log：寫檔、輪替、task id、遮蔽密碼
  launcher.py      Windows Terminal 專用視窗
  settings_schema.py settings.yaml 欄位定義（驗證與設定頁共用）
  views/           選單、工單清單、表單、確認、歷史、設定頁（Mac 風格）、排程、錄鍵、狀態列、佇列面板
  controller/      MenuController、keymap
  tasks/           Engine（Facade）、Worker、BatchRunner、Scheduler、Notifier、EventBus、models
  services/        Service 介面、HttpService、SeleniumService、auth
  storage/         Repository（SQLite WAL）、config_loader、寫回 YAML、state.json、匯出、單一執行鎖
services/mock/     在家用的 MockEcho、MockSlow、MockFail、MockFlaky、MockNoop、MockNotify、OA 工單三支（oa.py）
services/examples/ 公司服務寫法範本
tests/             引擎、佇列壓力、重啟復原、設定、設定頁、除錯 Log、TUI 操作測試
docs/              架構圖、弱點掃描紀錄、截圖
```

## 截圖

| 畫面 | 檔案 |
|---|---|
| 主選單＋OA 工單 | [1_main_menu](docs/screenshots/1_main_menu.png)、[6 多選](docs/screenshots/6_tickets_selected.png)、[8 處理中](docs/screenshots/8_approving.png)、[9 跑完重抓](docs/screenshots/9_after_refresh.png) |
| 確認框 | [7 自動過流程（含先試跑）](docs/screenshots/7_approve_confirm.png)、[10 試跑模式](docs/screenshots/10_dry_run_confirm.png)、[4 批次](docs/screenshots/4_batch_confirm.png) |
| 佇列與歷史 | [2 一次排 20 筆](docs/screenshots/2_queue_20.png)、[5 執行歷史](docs/screenshots/5_history.png) |
| 表單 | [3 欄位錯誤](docs/screenshots/3_form_error.png) |
| 設定頁 | [一般](docs/screenshots/11_settings.png)、[外觀](docs/screenshots/11_settings_appearance.png)、[快速鍵](docs/screenshots/11_settings_keys.png)、[搜尋](docs/screenshots/11_settings_search.png)、[除錯 Log](docs/screenshots/11_settings_log.png) |
| 其他 | [12 排程畫面](docs/screenshots/12_schedule.png)、[13 小視窗](docs/screenshots/13_small_window.png) |

## v1 不做

WAITING 輪詢（狀態已保留）、多 Worker、瀏覽器池。見設計文件 v2 路線圖。

## 授權

MIT，見 [LICENSE](LICENSE)。
