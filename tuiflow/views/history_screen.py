"""執行歷史：最新在上，批次一列可展開，Enter 看詳情，r 重跑，/ 篩選，f 只看失敗。"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Footer, Header, Input, Static

from tuiflow.tasks.models import Batch, Task, TaskState
from tuiflow.views.common import fmt_secs, fmt_time, state_text
from tuiflow.views.status_bar import StatusBar

if TYPE_CHECKING:
    from tuiflow.app import TuiflowApp


class HistoryScreen(Screen):
    BINDINGS = [
        Binding("escape", "back", "返回"),
        Binding("0", "back", "返回", show=False),
        Binding("r", "rerun", "重跑"),
        Binding("f", "toggle_failed", "只看失敗"),
        Binding("slash", "filter", "篩選"),
        Binding("x", "export", "匯出"),
        Binding("left_square_bracket", "page(-1)", "上一頁"),
        Binding("right_square_bracket", "page(1)", "下一頁"),
    ]
    DEFAULT_CSS = """
    HistoryScreen #bar { height: 1; padding: 0 2; background: $boost; color: $text-muted; }
    HistoryScreen #filter { display: none; margin: 0 2; }
    HistoryScreen #filter.-show { display: block; }
    HistoryScreen DataTable { height: 1fr; margin: 0 1; }
    """

    def __init__(self) -> None:
        super().__init__()
        self.only_failed = False
        self.name_filter = ""
        self.expanded: set[str] = set()
        self.rows: dict[str, Task | Batch] = {}
        self.page = 0
        self.has_next = False

    @property
    def tapp(self) -> "TuiflowApp":
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static(id="bar")
        yield Input(placeholder="篩選名稱，Enter 套用，Esc 清除", id="filter")
        yield DataTable(cursor_type="row", zebra_stripes=True, id="table")
        yield StatusBar()
        yield Footer()

    def on_mount(self) -> None:
        t = self.query_one(DataTable)
        t.add_column("時間", width=12, key="time")
        t.add_column("名稱", width=36, key="name")
        t.add_column("狀態", width=7, key="state")
        t.add_column("耗時", width=7, key="dur")
        t.add_column("摘要", key="summary")
        self.reload()
        t.focus()

    def _bar(self) -> Text:
        t = Text(f" 執行歷史 › 第 {self.page + 1} 頁（每頁 {self.page_size} 筆）   ")
        t.append("Enter 詳情／展開批次  [ ] 換頁", "dim")
        if self.only_failed:
            t.append("  [只看失敗]", "bold red")
        if self.name_filter:
            t.append(f"  [篩選：{self.name_filter}]", "bold yellow")
        return t

    @property
    def page_size(self) -> int:
        return int(self.tapp.config.settings.get("history", {}).get("page_size", 50))

    def action_page(self, delta: int) -> None:
        if (delta > 0 and not self.has_next) or (delta < 0 and self.page == 0):
            return
        self.page += delta
        self.query_one(DataTable).move_cursor(row=0)
        self.reload()

    def reload(self) -> None:
        table = self.query_one(DataTable)
        keep = table.cursor_row
        table.clear()
        self.rows.clear()
        eng = self.tapp.engine
        size = self.page_size
        objs = eng.history(size + 1, self.only_failed, self.name_filter or None, offset=self.page * size)
        if not objs and self.page:  # 篩選後頁數變少
            self.page = 0
            objs = eng.history(size + 1, self.only_failed, self.name_filter or None)
        self.has_next = len(objs) > size
        for obj in objs[:size]:
            self._add(table, obj)
            if isinstance(obj, Batch) and obj.id in self.expanded:
                for step in eng.batch_steps(obj.id):
                    self._add(table, step, indent=True)
        self.query_one("#bar", Static).update(self._bar())
        if table.row_count:
            table.move_cursor(row=min(keep, table.row_count - 1))

    def _add(self, table: DataTable, obj: Task | Batch, indent: bool = False) -> None:
        if isinstance(obj, Batch):
            mark = "▾ " if obj.id in self.expanded else "▸ "
            name = Text(mark + obj.label, style="bold")
            name.append(f"  ({obj.current_step + 1}/{len(obj.steps)})", "dim")
            dur = fmt_secs((obj.finished_at - obj.created_at).total_seconds()) if obj.finished_at else ""
        else:
            name = Text(("    └ " if indent else "") + obj.label)
            dur = fmt_secs(obj.duration_sec)
        summary = Text(obj.summary, style="red" if obj.state == TaskState.FAILED else "")
        table.add_row(fmt_time(obj.created_at), name, state_text(obj.state), dur, summary, key=obj.id)
        self.rows[obj.id] = obj

    def selected(self) -> Task | Batch | None:
        table = self.query_one(DataTable)
        if not table.row_count:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        return self.rows.get(key)

    # ---------- actions ----------

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.action_open()

    def action_open(self) -> None:
        obj = self.selected()
        if obj is None:
            return
        if isinstance(obj, Batch):
            self.expanded ^= {obj.id}
            self.reload()
        else:
            self.app.push_screen(DetailScreen(obj))

    def action_rerun(self) -> None:
        obj = self.selected()
        if obj:
            self.tapp.controller.rerun(obj)

    def action_export(self) -> None:
        from tuiflow.storage.export import export_history

        eng = self.tapp.engine
        opts = self.tapp.config.settings["export"]
        rows = eng.history(100000, self.only_failed, self.name_filter or None)
        try:
            path = export_history(rows, eng.batch_steps, opts["dir"], opts["format"])
        except OSError as e:  # 例如 Excel 正開著同名檔
            self.app.notify(f"匯出失敗：{e}", severity="error")
            return
        self.last_export = path
        self.app.notify(f"已匯出 {len(rows)} 筆到 {path}", timeout=8)

    def action_toggle_failed(self) -> None:
        self.only_failed, self.page = not self.only_failed, 0
        self.reload()

    def action_filter(self) -> None:
        f = self.query_one("#filter", Input)
        f.add_class("-show")
        f.focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.name_filter, self.page = event.value.strip(), 0
        if not self.name_filter:
            event.input.remove_class("-show")
        self.reload()
        self.query_one(DataTable).focus()

    def action_back(self) -> None:
        f = self.query_one("#filter", Input)
        if f.has_focus or f.has_class("-show"):
            f.value = ""
            f.remove_class("-show")
            if self.name_filter:
                self.name_filter, self.page = "", 0
                self.reload()
            self.query_one(DataTable).focus()
            return
        self.app.pop_screen()


class DetailScreen(ModalScreen[None]):
    BINDINGS = [Binding("escape", "close", "關閉"), Binding("enter", "close", "關閉", show=False),
                Binding("r", "rerun", "重跑")]
    DEFAULT_CSS = """
    DetailScreen { align: center middle; }
    DetailScreen #dialog { border: thick $primary; background: $surface; padding: 1 2; }
    """

    def __init__(self, task: Task) -> None:
        super().__init__()
        self.task_obj = task

    def compose(self) -> ComposeResult:
        t = self.task_obj
        body = Text()
        body.append(t.label + "\n\n", "bold")

        def row(k: str, v) -> None:
            body.append(f"{k:<8}", "dim")
            body.append(v if isinstance(v, Text) else Text(str(v or "")))
            body.append("\n")
        row("狀態", state_text(t.state))
        row("服務", t.service_id)
        row("選單", t.menu_key)
        row("建立", t.created_at)
        row("開始", t.started_at)
        row("結束", t.finished_at)
        row("耗時", fmt_secs(t.duration_sec))
        if t.message:
            row("訊息", t.message)
        if t.reason:
            row("原因", Text(t.reason, "bold red"))
        body.append("\n參數\n", "bold")
        body.append(json.dumps(t.params, ensure_ascii=False, indent=2, default=str) + "\n")
        if t.result_data is not None:
            body.append("\n結果\n", "bold")
            body.append(json.dumps(t.result_data, ensure_ascii=False, indent=2, default=str))
        with Vertical(id="dialog"):
            with VerticalScroll():
                yield Static(body)
            yield Static(Text("Esc 關閉 · r 重跑", "dim"))

    def on_mount(self) -> None:
        from tuiflow.views.dialog import apply_dialog_size
        apply_dialog_size(self, 56, 14)

    def action_close(self) -> None:
        self.dismiss(None)

    def action_rerun(self) -> None:
        self.dismiss(None)
        self.app.controller.rerun(self.task_obj)  # type: ignore[attr-defined]
