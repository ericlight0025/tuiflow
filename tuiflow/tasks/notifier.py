"""完成通知：批次結束、多張工單動作結束、排程結束、任何失敗時，呼叫 settings.notify.service。

通知在獨立執行緒送出，不佔用 Worker；通知服務本身失敗只寫 log。
"""
from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

from tuiflow.tasks.events import BATCH_UPDATED, GROUP_DONE, TASK_UPDATED
from tuiflow.tasks.models import Failure, TaskState

if TYPE_CHECKING:
    from tuiflow.tasks.engine import Engine

log = logging.getLogger("tuiflow.notifier")


class Notifier:
    def __init__(self, engine: "Engine") -> None:
        self.engine = engine
        self.sent: list[dict] = []  # 最近送出的通知（測試與畫面用）
        self._threads: list[threading.Thread] = []
        engine.bus.subscribe(BATCH_UPDATED, self._on_batch)
        engine.bus.subscribe(GROUP_DONE, self._on_group)
        engine.bus.subscribe(TASK_UPDATED, self._on_task)

    @property
    def opts(self) -> dict:
        return self.engine.config.settings["notify"]

    def _want(self, event: str) -> bool:
        return bool(self.opts.get("enabled")) and event in self.opts.get("events", [])

    def _on_batch(self, p: dict) -> None:
        b = p["batch"]
        if not b.state.is_terminal:
            return
        source = self.engine.batch_source.pop(b.id, "manual")
        event = "schedule" if source == "schedule" else "batch"
        failed = b.state != TaskState.DONE
        if self._want(event) or (failed and self._want("failure")):
            msg = f"全部 {len(b.steps)} 步完成" if not failed else (b.reason or str(b.state))
            self.send(f"批次「{b.label}」{'完成' if not failed else '失敗'}", msg, "error" if failed else "info")

    def _on_group(self, g: dict) -> None:
        event = "schedule" if g["source"] == "schedule" else "group"
        failed = g["failed"] > 0
        if not (self._want(event) or (failed and self._want("failure"))):
            return
        if g["total"] == 1 and event == "group":
            return
        msg = f"成功 {g['done']}、失敗 {g['failed']}" + (f"、取消 {g['cancelled']}" if g["cancelled"] else "")
        if g["failures"]:
            msg += "；" + "；".join(f"{lb}：{r}" for lb, r in g["failures"][:5])
        self.send(f"「{g['label']}」結束", msg, "error" if failed else "info")

    def _on_task(self, p: dict) -> None:
        t = p["task"]
        # 單一任務失敗（不屬於批次或群組，避免重複通知）
        if t.state == TaskState.FAILED and not t.batch_id and not t.group_id and self._want("failure"):
            self.send(f"「{t.label}」失敗", t.reason or "", "error")

    def send(self, title: str, message: str, level: str = "info") -> None:
        item = {"title": title, "message": message, "level": level}
        self.sent.append(item)
        del self.sent[:-50]
        sid = self.opts.get("service")
        if not sid or sid not in self.engine.config.services:
            return

        log.info("通知（%s）%s：%s", level, title, message)

        def go() -> None:
            res = self.engine.fetch(sid, item)
            if isinstance(res, Failure):
                log.warning("notify failed: %s", res.reason)
        th = threading.Thread(target=go, name="tuiflow-notify", daemon=True)
        self._threads.append(th)
        self._threads = [x for x in self._threads if x.is_alive() or x is th]
        th.start()

    def flush(self, timeout: float = 5) -> None:
        for th in list(self._threads):
            th.join(timeout)
