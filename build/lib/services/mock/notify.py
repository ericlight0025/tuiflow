from datetime import datetime
from pathlib import Path

from tuiflow.services import Service, ServiceContext, Success
from tuiflow.tasks.models import Task


class MockNotify(Service):
    """假的通知服務（代替 Teams / Email / Windows 通知）：寫一行到 data/notifications.log。

    params：title、message（或 text）、level（info / error）。
    """

    def run(self, task: Task, ctx: ServiceContext):
        title = task.params.get("title", "tuiflow")
        msg = task.params.get("message") or task.params.get("text", "")
        level = task.params.get("level", "info")
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} [{level}] {title}：{msg}"
        if ctx.dry_run:
            return Success(data={"line": line}, message=f"（試跑，未送出）{title}")
        log_file = Path(ctx.settings.get("notify_log") or Path(ctx.settings["log_dir"]).parent / "notifications.log")
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        return Success(data={"line": line, "file": str(log_file)}, message=f"已通知：{title}")
