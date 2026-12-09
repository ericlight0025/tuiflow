"""服務統一介面：Service.run(task, ctx) -> Result。

服務一律同步撰寫（在 Worker 執行緒中跑）；拋出的例外由 Worker 接住轉成 Failure。
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from tuiflow.tasks.models import Failure, Result, Success, Task

if TYPE_CHECKING:
    from tuiflow.services.auth import AuthProvider


@dataclass
class ServiceContext:
    config: dict  # services.yaml 中這個服務的設定
    auth: "AuthProvider"
    log: logging.LoggerAdapter  # 寫入 data/logs，訊息附 task_id
    cancel: threading.Event  # 使用者按取消時 set，service 自行檢查
    prev: Success | None = None  # 批次中上一步的結果
    settings: dict = field(default_factory=dict)  # settings.yaml
    dry_run: bool = False  # 試跑：不要做真的送出、寫檔等有副作用的動作
    attempt: int = 1  # 第幾次嘗試（重試時 > 1）

    def cancelled(self) -> bool:
        return self.cancel.is_set()

    def sleep(self, seconds: float) -> bool:
        """可被取消的 sleep；被取消時回 True。"""
        return self.cancel.wait(seconds)


class Service:
    """所有服務的基底。子類別實作 run()。

    建構參數由框架提供：service_id 是 services.yaml 的 key，config 是那一段設定。
    """

    def __init__(self, service_id: str, config: dict) -> None:
        self.id = service_id
        self.config = config

    def run(self, task: Task, ctx: ServiceContext) -> Result:  # pragma: no cover
        raise NotImplementedError

    @staticmethod
    def cancelled_result() -> Failure:
        return Failure("cancelled")
