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
    idempotency_key: str = ""  # 同一任務重送時不變（= task.id）；服務端支援時帶給 API 防重複寫入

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

    # 寫入類服務（services.yaml 設 write: true）可實作：
    #   def check_outcome(self, task, ctx) -> "written" | "not_written" | None
    # run() 丟例外（逾時、HTTP 5xx、回覆解析失敗…）或回傳可重試的 Failure 時，Worker 會呼叫它「唯讀」查明結果，
    # 使用者按了取消也會查：written → 當成功；not_written → 才允許重送；None（不確定）→ 失敗「送出結果待確認」。
    # 能確定沒送出的不查：AuthExpired、ConfigError、HTTP 3xx／4xx、不可重試的 Failure。
    # services.yaml 設 idempotent: true（服務端支援 ctx.idempotency_key）時，不確定也可重送。

    @staticmethod
    def cancelled_result() -> Failure:
        return Failure("cancelled")
