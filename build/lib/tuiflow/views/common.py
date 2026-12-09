from __future__ import annotations

from datetime import datetime

from rich.text import Text

from tuiflow.tasks.models import TaskState

STATE_STYLE = {
    TaskState.PENDING: ("排隊中", "yellow"),
    TaskState.RUNNING: ("執行中", "bold cyan"),
    TaskState.WAITING: ("等待中", "magenta"),
    TaskState.DONE: ("完成", "green"),
    TaskState.FAILED: ("失敗", "bold red"),
    TaskState.CANCELLED: ("已取消", "dim"),
}


def state_text(state: TaskState) -> Text:
    label, style = STATE_STYLE[state]
    return Text(label, style=style)


def fmt_time(d: datetime | None) -> str:
    if d is None:
        return ""
    return d.strftime("%H:%M:%S") if d.date() == datetime.now().date() else d.strftime("%m-%d %H:%M")


def fmt_secs(s: float | None) -> str:
    if s is None:
        return ""
    return f"{s:.0f}s" if s < 60 else f"{int(s // 60)}m{int(s % 60):02d}s"
