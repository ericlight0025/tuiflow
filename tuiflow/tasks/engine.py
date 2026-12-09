"""Engine：View/Controller 唯一認得的 Facade，不直接碰 Queue、Repository、BatchRunner。"""
from __future__ import annotations

import logging
import threading
import traceback

from tuiflow.errors import BatchAlreadyRunning, TuiflowError
from tuiflow.storage.config_loader import AppConfig, MenuItem
from tuiflow.storage.repository import Repository
from tuiflow.tasks.batch_runner import BatchRunner
from tuiflow.tasks.events import TASK_UPDATED, EventBus
from tuiflow.services.base import ServiceContext
from tuiflow.tasks.models import Batch, Failure, RecoveryReport, Result, Success, Task, TaskState, Waiting
from tuiflow.tasks.template import render
from tuiflow.tasks.worker import TaskLogAdapter, Worker

log = logging.getLogger("tuiflow.engine")


class Engine:
    def __init__(self, config: AppConfig, repo: Repository, bus: EventBus | None = None) -> None:
        self.config = config
        self.repo = repo
        self.bus = bus or EventBus()
        self.worker = Worker(self)
        self.batch_runner = BatchRunner(self)
        self.cancelled_pending: set[str] = set()
        # 批次完整參數（含 secret 欄位）只留在記憶體
        self.batch_params: dict[str, dict] = {}
        self.batch_secret_keys: dict[str, tuple[str, ...]] = {}
        self._lock = threading.Lock()

    # ---------- 生命週期 ----------

    def start(self) -> None:
        self.worker.start()

    def stop(self) -> None:
        self.worker.stop()

    def recover(self) -> RecoveryReport:
        """啟動時呼叫一次（在 start 前後皆可）。"""
        report = self.repo.recover_on_startup()
        for t in report.requeued:
            self.worker.put(t)
        if report.interrupted or report.requeued:
            log.info(report.message)
        return report

    # ---------- 送出 ----------

    def submit(self, item: MenuItem, params: dict | None = None, label: str | None = None) -> Task | Batch:
        params = dict(params or {})
        if item.type == "service":
            fixed = render(item.params, params)
            task = Task(service_id=item.service, label=label or item.label, params={**params, **fixed},
                        menu_key=item.path, secret_keys=item.secret_keys)
            self.repo.save_task(task)
            self.bus.publish(TASK_UPDATED, {"task": task})
            self.worker.put(task)
            return task
        if item.type == "batch":
            with self._lock:  # 擋同一批次重複觸發
                if self.repo.has_active_batch(item.path):
                    raise BatchAlreadyRunning(f"「{item.label}」執行中，請等它結束")
                batch = Batch(menu_key=item.path, label=item.label, steps=[dict(s) for s in item.steps],
                              params=params, secret_keys=item.secret_keys)
                self.batch_params[batch.id] = params
                self.batch_secret_keys[batch.id] = item.secret_keys
                first = self.batch_runner.start(batch)
            self.bus.publish(TASK_UPDATED, {"task": first})
            self.worker.put(first)
            return batch
        raise TuiflowError(f"{item.type} 不能送出執行")

    def cancel(self, task_id: str | None = None) -> bool:
        """預設取消目前執行中的任務；指定 id 時也可取消還在排隊的任務。"""
        cur = self.worker.current
        if task_id is None or (cur and cur.id == task_id):
            if cur and self.worker.current_cancel:
                self.worker.current_cancel.set()
                return True
            return False
        t = self.repo.get_task(task_id)
        if t and t.state == TaskState.PENDING:
            self.cancelled_pending.add(task_id)
            return True
        return False

    # ---------- 唯讀呼叫（主畫面清單用） ----------

    def make_ctx(self, task: Task, cancel: threading.Event | None = None, prev: Success | None = None) -> ServiceContext:
        sdef = self.config.services[task.service_id]
        return ServiceContext(
            config=sdef.config, auth=self.config.auth[sdef.auth_name or "none"],
            log=TaskLogAdapter(logging.getLogger(f"tuiflow.service.{task.service_id}"), {"task_id": task.id}),
            cancel=cancel or threading.Event(), prev=prev, settings=self.config.settings,
        )

    def fetch(self, service_id: str, params: dict | None = None) -> Result:
        """在呼叫端的執行緒直接跑 service，不進佇列、不寫歷史。只用在唯讀查詢（例如取工單清單）。"""
        task = Task(service_id=service_id, label=self.config.label_of(service_id), params=dict(params or {}))
        ctx = self.make_ctx(task)
        try:
            result = self.config.services[service_id].instance.run(task, ctx)
        except Exception as e:
            ctx.log.exception("fetch failed")
            return Failure(f"{type(e).__name__}: {e}", detail=traceback.format_exc(limit=5)[-2000:])
        if isinstance(result, Waiting):
            return Failure("waiting not supported")
        return result

    # ---------- 查詢 ----------

    @property
    def current(self) -> Task | None:
        return self.worker.current

    @property
    def queued(self) -> int:
        return len(self.pending())

    def pending(self) -> list[Task]:
        """佇列中還沒開始的任務（依排入順序）。"""
        with self.worker.queue.mutex:
            items = list(self.worker.queue.queue)
        return [t for t in items if t is not None and t.id not in self.cancelled_pending]

    def history(self, limit: int = 100, only_failed: bool = False, name: str | None = None) -> list[Task | Batch]:
        return self.repo.list_history(limit, only_failed, name)

    def batch_running(self, menu_key: str) -> bool:
        return self.repo.has_active_batch(menu_key)

    def get(self, obj_id: str) -> Task | Batch | None:
        return self.repo.get_task(obj_id) or self.repo.get_batch(obj_id)

    def batch_steps(self, batch_id: str) -> list[Task]:
        return self.repo.batch_steps(batch_id)
