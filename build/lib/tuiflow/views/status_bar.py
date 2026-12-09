"""底部狀態列與右側佇列面板。兩者都只讀 Engine，由 App 在事件到達時呼叫 refresh_from()。"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import Static

from tuiflow.tasks.models import TaskState
from tuiflow.views.common import fmt_secs, fmt_time, state_text

if TYPE_CHECKING:
    from tuiflow.app import TuiflowApp

SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


class StatusBar(Static):
    DEFAULT_CSS = """
    StatusBar { height: 1; padding: 0 1; background: $panel; }
    StatusBar.-error { background: $error 30%; }
    """

    def on_mount(self) -> None:
        self._tick = 0
        self.set_interval(0.2, self.refresh_from)
        self.refresh_from()

    def refresh_from(self) -> None:
        app: TuiflowApp = self.app  # type: ignore[assignment]
        eng = app.engine
        self._tick = (getattr(self, "_tick", 0) + 1) % len(SPIN)
        t = Text()
        if app.dry_run:
            t.append(" 試跑模式 ", "bold black on yellow")
            t.append(" ")
        cur = eng.current
        if cur:
            el = (datetime.now() - cur.started_at).total_seconds() if cur.started_at else 0
            t.append(f"{SPIN[self._tick]} ", "bold cyan")
            t.append(cur.label, "bold")
            t.append(f"  {fmt_secs(el)}", "cyan")
        else:
            t.append("● 閒置", "green")
        q = eng.queued
        if q:
            t.append(f"   佇列 {q}", "yellow")
        if app.last_result:
            msg, ok = app.last_result
            t.append("   │ ", "dim")
            t.append(msg, "green" if ok else "bold red")
        self.set_class(bool(app.last_result and not app.last_result[1] and not cur), "-error")
        self.update(t)


class QueuePanel(Vertical):
    """右側面板：執行中、佇列、最近結果。"""

    DEFAULT_CSS = """
    QueuePanel { width: 44; border-left: tall $primary 40%; padding: 0 1; }
    QueuePanel .title { text-style: bold; color: $accent; margin-top: 1; }
    QueuePanel #running { height: auto; min-height: 2; }
    QueuePanel #queue { height: auto; max-height: 12; }
    QueuePanel #recent { height: auto; }
    """

    def compose(self):
        yield Static("執行中", classes="title")
        yield Static(id="running")
        yield Static("佇列", classes="title", id="queue-title")
        yield Static(id="queue")
        yield Static("最近結果", classes="title")
        yield Static(id="recent")

    def on_mount(self) -> None:
        self.set_interval(0.5, self.refresh_from)
        self.refresh_from()

    def refresh_from(self) -> None:
        app: TuiflowApp = self.app  # type: ignore[assignment]
        eng = app.engine
        cur = eng.current
        run = Text()
        if cur:
            el = (datetime.now() - cur.started_at).total_seconds() if cur.started_at else 0
            run.append("▶ ", "bold cyan")
            run.append(cur.label + "\n", "bold")
            run.append(f"  已執行 {fmt_secs(el)}，按 {app.config.keys.first('cancel')} 取消", "dim")
        else:
            run.append("（無）", "dim")
        self.query_one("#running", Static).update(run)

        pend = eng.pending()
        self.query_one("#queue-title", Static).update(f"佇列（{len(pend)}）")
        q = Text()
        for i, t in enumerate(pend[:10], 1):
            q.append(f"{i:>2}. ", "dim")
            q.append(t.label + "\n")
        if len(pend) > 10:
            q.append(f"    … 還有 {len(pend) - 10} 筆", "dim")
        if not pend:
            q.append("（空）", "dim")
        self.query_one("#queue", Static).update(q)

        r = Text()
        done = [x for x in eng.history(limit=60) if x.state.is_terminal][:8]
        for row in done:
            r.append(f"{fmt_time(row.finished_at or row.created_at)} ", "dim")
            r.append_text(state_text(row.state))
            r.append(f" {row.label}\n")
        self.query_one("#recent", Static).update(r if r.plain else Text("（尚無紀錄）", "dim"))
