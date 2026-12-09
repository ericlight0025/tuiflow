"""定時批次：列出排程、上次／下次執行時間。空白鍵啟用／停用（寫回 settings.yaml），Enter 立即執行一次。"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Static

from tuiflow.views.status_bar import StatusBar

if TYPE_CHECKING:
    from tuiflow.app import TuiflowApp

DAY_ZH = dict(zip(["mon", "tue", "wed", "thu", "fri", "sat", "sun"], "一二三四五六日"))


def rule_text(job: dict) -> str:
    if job.get("every_min"):
        return f"每 {job['every_min']} 分鐘"
    days = job["days"]
    if len(days) == 7:
        d = "每天"
    elif days == ["mon", "tue", "wed", "thu", "fri"]:
        d = "平日"
    else:
        d = "週" + "".join(DAY_ZH[x] for x in days)
    return f"{d} {job['at']}"


def when(d: datetime | None) -> str:
    if d is None:
        return "—"
    today = datetime.now().date()
    if d.date() == today:
        return d.strftime("今天 %H:%M")
    return d.strftime("%m-%d %H:%M")


class ScheduleScreen(Screen):
    BINDINGS = [
        Binding("escape", "back", "返回"),
        Binding("space", "toggle", "啟用/停用"),
        Binding("e", "toggle_all", "總開關"),
    ]
    DEFAULT_CSS = """
    ScheduleScreen #bar { height: 1; padding: 0 2; background: $boost; }
    ScheduleScreen DataTable { height: auto; max-height: 60%; margin: 1 1 0 1; }
    ScheduleScreen #log-title { margin: 1 2 0 2; text-style: bold; color: $accent; }
    ScheduleScreen #log { margin: 0 2; height: 1fr; color: $text-muted; }
    """

    @property
    def tapp(self) -> "TuiflowApp":
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static(id="bar")
        yield DataTable(cursor_type="row", zebra_stripes=True, id="jobs")
        yield Static("最近觸發紀錄", id="log-title")
        yield Static(id="log")
        yield StatusBar()
        yield Footer()

    def on_mount(self) -> None:
        t = self.query_one(DataTable)
        for label, key, w in (("啟用", "on", 4), ("名稱", "name", 26), ("目標", "run", 22), ("規則", "rule", 18),
                              ("上次", "last", 12), ("下次", "next", 12)):
            t.add_column(label, key=key, width=w)
        self.reload()
        self.set_interval(5, self.reload)
        t.focus()

    def reload(self) -> None:
        sch = self.tapp.engine.scheduler
        opts = sch.opts
        bar = Text(" 定時批次 › ")
        bar.append("總開關：")
        bar.append("開" if opts["enabled"] else "關", "bold green" if opts["enabled"] else "bold red")
        bar.append(f"   補跑錯過的排程：{'是' if opts.get('catch_up') else '否'}", "dim")
        bar.append("   空白 啟用/停用 · Enter 立即執行 · e 總開關 · 規則請在設定頁或 settings.yaml 修改", "dim")
        self.query_one("#bar", Static).update(bar)

        t = self.query_one(DataTable)
        keep = t.cursor_row
        t.clear()
        last = sch.last_runs()
        nxt = sch.next_runs()
        cfg = self.tapp.config
        for j in sch.jobs:
            item = cfg.find_item(j["run"])
            on = Text("●", "bold green") if j["enabled"] else Text("○", "dim")
            t.add_row(on, Text(j["name"]), Text(f"{j['run']} {item.label if item else '?'}"), Text(rule_text(j)),
                      when(last.get(j["name"])), when(nxt.get(j["name"])) if opts["enabled"] else "（總開關關閉）",
                      key=j["name"])
        if t.row_count:
            t.move_cursor(row=min(max(keep, 0), t.row_count - 1))
        log = Text()
        for e in reversed((self.tapp.engine.state.get("schedule.log", []) or [])[-12:]):
            log.append(f"{e['at'].replace('T', ' ')}  ", "dim")
            log.append(f"{e['name']}  ")
            log.append(e["result"] + "\n", "green" if e["result"] == "已排入" else "yellow")
        self.query_one("#log", Static).update(log if log.plain else Text("（尚無紀錄）", "dim"))

    def selected_job(self) -> dict | None:
        t = self.query_one(DataTable)
        if not t.row_count:
            return None
        name = t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
        return next((j for j in self.tapp.engine.scheduler.jobs if j["name"] == name), None)

    def action_toggle(self) -> None:
        j = self.selected_job()
        if j and self.tapp.save_settings({}, {j["name"]: {"enabled": not j["enabled"]}}):
            self.tapp.action_schedule()

    def action_toggle_all(self) -> None:
        if self.tapp.save_settings({"schedule.enabled": not self.tapp.engine.scheduler.opts["enabled"]}):
            self.tapp.action_schedule()

    def action_run_now(self) -> None:
        j = self.selected_job()
        if j:
            sch = self.tapp.engine.scheduler
            res = sch.run_job(j)
            sch._mark(j["name"], datetime.now(), f"手動：{res}")
            self.app.notify(f"{j['name']}：{res}")
            self.reload()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        self.action_run_now()

    def action_back(self) -> None:
        self.app.pop_screen()
