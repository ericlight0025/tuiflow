# tuiflow

個人用、YAML 驅動的 TUI 自動化工具（Python + Textual）。按數字鍵選功能，背景單一 Worker 依序執行，結果存 SQLite，可在 TUI 查歷史。

在家用 `services/mock` 把框架做完；到公司只新增 `services/company/` 與 `config/services.company.yaml`，核心不動。

設計文件：個人 TUI 自動化框架 設計文件 v1（Claude Doc）

![主畫面：選單 + OA 工單](docs/screenshots/6_tickets_selected.png)

## 安裝與執行

需要 Python 3.12 以上。

```bat
py -m venv .venv
.venv\Scripts\pip install -e .[dev]
.venv\Scripts\python -m tuiflow check   :: 只檢查 YAML
run.bat                                 :: 開 TUI（建議在 Windows Terminal）
```

macOS / Linux：`python3 -m venv .venv && .venv/bin/pip install -e '.[dev]' && .venv/bin/python -m tuiflow`

跑測試：`.venv\Scripts\python -m pytest`

## 操作

| 鍵 | 動作 |
|---|---|
| `1`-`9` | 選擇選單項目（也可上下鍵 + Enter） |
| `0` / `Esc` | 返回上一層 |
| `m` | 回主選單 |
| `h` | 執行歷史 |
| `c` | 取消執行中的任務 |
| `q` / `Ctrl+Q` | 離開 |
| `r` | 重新取主畫面工單清單 |
| `F1` `F2` `F5` `Ctrl+T` | 直達鍵（在 `config/keys.yaml` 設定） |

表單：`Enter` 下一欄、最後一欄 `Enter` 或 `Ctrl+S` 送出、`Esc` 取消。
歷史畫面：`Enter` 看詳情／展開批次、`r` 以相同參數重跑、`f` 只看失敗、`/` 篩選名稱。

畫面右側是佇列面板（執行中、排隊中、最近結果），底部狀態列顯示目前任務、佇列數與最後結果。

## 主畫面 OA 工單（目前為 mock）

啟動時呼叫 `home_panel.service`（`oa_tickets`）取工單清單顯示在主選單下方。這次呼叫不排進佇列，也不寫進歷史，之後每 `refresh_sec` 秒自動更新，按 `r` 可以手動更新。

| 鍵（清單有焦點時，`Tab` 切換） | 動作 |
|---|---|
| `空白` | 選取／取消目前這張（可多選） |
| `*` | 全選／全不選 |
| `a` | 自動過流程（`oa_approve`）：每張排一個任務，執行前會確認 |
| `d` | 下載文件（`oa_download`）：存到 `settings.yaml` 的 `download_dir/日期/` |
| `Enter` | 帶單號開「查單號」（`on_select`） |

沒有選取時，動作只對游標所在那一張。處理中的工單前面顯示 `⋯`，全部跑完後會自動重新取清單。

這三支服務目前都是 `services/mock/oa.py` 的 mock：「退回」狀態的工單過流程會失敗，成功的會從清單消失。公司版的寫法範本在 `services/examples/`（`OATickets`、`OAApprove`、`OADownload`）。動作在 `menu.yaml` 的 `home_panel.actions` 設定，`params` 可以用 `{欄位}` 取那一列的值。

## 設定檔（`config/`）

| 檔案 | 內容 |
|---|---|
| `menu.yaml` | 選單樹、批次步驟、輸入欄位、主畫面清單（`home_panel`） |
| `services.yaml` | 有哪些服務、用哪個類別、怎麼認證（在家指向 mock） |
| `keys.yaml` | 全域鍵與直達鍵 |
| `settings.yaml` | DB 路徑、log、下載資料夾、瀏覽器 driver 路徑、`tuiflow login` 網址 |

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
- `services/company/` 已在 `.gitignore`，公司程式碼只放公司電腦。

## 到公司

1. clone 這個 repo，建 venv，`pip install -e .[selenium]`（Windows 整合認證另裝 `httpx-negotiate-sspi` 或 `httpx-ntlm`）。
2. `config/services.company.example.yaml` 複製成 `config/services.company.yaml`，填真實 URL。
3. 在 `services/company/` 寫服務（參考 `services/examples/`）。
4. `run.bat login` 開瀏覽器手動登入 SSO 一次，之後 Selenium 沿用 profile。
5. `run.bat check` 確認設定，然後 `run.bat`。

## 目錄

```
config/            YAML 設定
tuiflow/
  app.py           Textual App、快速鍵註冊
  views/           選單、工單清單、表單、確認、歷史、狀態列、佇列面板
  controller/      MenuController、keymap
  tasks/           Engine（Facade）、Worker、BatchRunner、EventBus、models
  services/        Service 介面、HttpService、SeleniumService、auth
  storage/         Repository（SQLite WAL）、config_loader
services/mock/     在家用的 MockEcho、MockSlow、MockFail、OA 工單三支（oa.py）
services/examples/ 公司服務寫法範本
tests/             引擎、佇列壓力、重啟復原、設定、TUI 操作測試
```

## v1 不做

WAITING 輪詢（狀態已保留）、自動重試、多 Worker、瀏覽器池、定時觸發。見設計文件 v2 路線圖。
