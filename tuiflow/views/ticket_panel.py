"""主畫面清單（例如 OA 工單）：啟動時呼叫 home_panel.service 取資料。

空白鍵選取、* 全選、動作鍵（YAML actions）對選取的列各排一個任務、Enter 開 on_select 指定的功能。
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from rich.text import Text
from textual import events
from textual.containers import Vertical
from textual.widgets import DataTable, Static

from tuiflow.tasks.models import Success
from tuiflow.tasks.template import render

if TYPE_CHECKING:
    from tuiflow.app import TuiflowApp

STATUS_STYLE = {"退回": "bold red", "待簽核": "yellow", "處理中": "cyan", "已完成": "green"}


class TicketPanel(Vertical):
    DEFAULT_CSS = """
    TicketPanel { height: 1fr; border: round $secondary; padding: 0 1; margin-top: 1; }
    TicketPanel #tp-title { height: 1; }
    TicketPanel DataTable { height: 1fr; }
    TicketPanel #tp-hint { height: auto; color: $text-muted; }
    """

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict] = []
        self.selected: set[str] = set()
        self.waiting: dict[str, str] = {}  # 動作排入的 task id → 列 key；全部結束後自動重新整理
        self.loading = False
        self.updated_at: datetime | None = None
        self.error: str | None = None

    @property
    def tapp(self) -> "TuiflowApp":
        return self.app  # type: ignore[return-value]

    @property
    def panel(self):
        return self.tapp.config.home_panel

    def compose(self):
        yield Static(id="tp-title")
        yield DataTable(cursor_type="row", zebra_stripes=True, id="tp-table")
        yield Static(self._hint(), id="tp-hint")

    def on_mount(self) -> None:
        t = self.query_one(DataTable)
        t.add_column("", width=2, key="_sel")
        for c in self.panel.columns:
            t.add_column(c.label, width=c.width, key=c.key)
        self._title()
        self.load()
        if self.panel.refresh_sec:
            self.set_interval(self.panel.refresh_sec, self.load)

    def _hint(self) -> Text:
        t = Text()
        t.append("Tab", "bold")
        t.append(" 切換到清單  ")
        t.append("空白", "bold")
        t.append(" 選取  ")
        t.append("*", "bold")
        t.append(" 全選  ")
        for a in self.panel.actions:
            t.append(a.key, "bold")
            t.append(f" {a.label}  ")
        if self.panel.on_select_run:
            item = self.tapp.config.find_item(self.panel.on_select_run)
            t.append("Enter", "bold")
            t.append(f" {item.label if item else ''}  ")
        t.append(self.tapp.config.keys.first("refresh"), "bold")
        t.append(" 重新整理")
        return t

    def _title(self) -> None:
        t = Text()
        t.append(self.panel.title, "bold")
        t.append(f"（{len(self.rows)}）")
        if self.selected:
            t.append(f"  已選 {len(self.selected)}", "bold magenta")
        if self.loading:
            t.append("  載入中…", "cyan")
        elif self.error:
            t.append(f"  取得失敗：{self.error}", "bold red")
        elif self.updated_at:
            t.append(f"  更新於 {self.updated_at:%H:%M:%S}", "dim")
        if self.waiting:
            t.append(f"  處理中 {len(self.waiting)} 筆", "yellow")
        self.query_one("#tp-title", Static).update(t)

    # ---------- 載入 ----------

    def load(self) -> None:
        if self.loading:
            return
        self.loading = True
        self._title()
        self.run_worker(self._fetch, thread=True, exclusive=True, group="home-panel")

    def _fetch(self) -> None:
        res = self.tapp.engine.fetch(self.panel.service, self.panel.params)
        self.app.call_from_thread(self._show, res)

    def _show(self, res) -> None:
        self.loading = False
        if isinstance(res, Success):
            data = res.data.get(self.panel.items_key, [])
            self.rows = [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
            self.error = None
            self.updated_at = datetime.now()
            keys = {self.row_key(r) for r in self.rows}
            self.selected &= keys
            self._rebuild()
        else:
            self.error = res.reason
        self._title()

    def row_key(self, row: dict) -> str:
        return str(row.get(self.panel.columns[0].key, id(row)))

    def _rebuild(self) -> None:
        t = self.query_one(DataTable)
        keep = t.cursor_row
        t.clear()
        for r in self.rows:
            k = self.row_key(r)
            sel = k in self.selected
            busy = k in self.waiting.values()
            cells = [Text("●", "bold magenta") if sel else Text("⋯", "bold yellow") if busy else Text("")]
            for c in self.panel.columns:
                v = str(r.get(c.key, ""))
                style = STATUS_STYLE.get(v, "")
                cells.append(Text(v, style=("bold magenta" if sel and not style else style)))
            t.add_row(*cells, key=k)
        if t.row_count:
            t.move_cursor(row=min(keep, t.row_count - 1))

    # ---------- 互動 ----------

    def current_row(self) -> dict | None:
        t = self.query_one(DataTable)
        if not t.row_count:
            return None
        key = t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
        return next((r for r in self.rows if self.row_key(r) == key), None)

    def toggle_current(self) -> None:
        r = self.current_row()
        if r is None:
            return
        self.selected ^= {self.row_key(r)}
        t = self.query_one(DataTable)
        row = t.cursor_row
        self._rebuild()
        t.move_cursor(row=min(row + 1, t.row_count - 1))
        self._title()

    def toggle_all(self) -> None:
        keys = {self.row_key(r) for r in self.rows}
        self.selected = set() if self.selected >= keys else keys
        self._rebuild()
        self._title()

    def targets(self) -> list[dict]:
        if self.selected:
            return [r for r in self.rows if self.row_key(r) in self.selected]
        r = self.current_row()
        return [r] if r else []

    def on_key(self, event: events.Key) -> None:
        if not self.query_one(DataTable).has_focus:
            return
        if event.key == "space":
            event.stop()
            self.toggle_current()
        elif event.key == "asterisk" or event.character == "*":
            event.stop()
            self.toggle_all()
        else:
            act = next((a for a in self.panel.actions if a.key == event.key), None)
            if act:
                event.stop()
                self.run_action(act)

    def run_action(self, act) -> None:
        rows = self.targets()
        if not rows:
            self.app.notify("清單是空的", severity="warning")
            return

        keys = [self.row_key(r) for r in rows]

        def submitted(task_ids: list[str]) -> None:
            self.waiting.update(zip(task_ids, keys))
            self.selected.clear()
            self._rebuild()
            self._title()
        self.tapp.controller.run_action(act, rows, self.panel.columns[0].key, submitted)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        run = self.panel.on_select_run
        row = self.current_row()
        if not run or row is None:
            return
        item = self.tapp.config.find_item(run)
        try:
            params = render(self.panel.on_select_params, row)
        except KeyError as e:
            self.app.notify(f"on_select 找不到欄位 {e.args[0]}", severity="error")
            return
        if item.type in ("service", "batch"):
            self.tapp.controller.start(item, params)
        else:
            self.tapp.controller.activate(item, [self.tapp.config.title])

    def check_waiting(self) -> None:
        if not self.waiting:
            return
        repo = self.tapp.engine.repo
        done = {i for i in self.waiting if (t := repo.get_task(i)) is not None and t.state.is_terminal}
        if done:
            for i in done:
                self.waiting.pop(i)
            self._rebuild()
            self._title()
            if not self.waiting:
                self.load()
