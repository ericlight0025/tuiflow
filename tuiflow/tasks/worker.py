"""單一背景 Worker：一次跑一個任務，永不因單一任務而死。"""
from __future__ import annotations

import logging
import queue
import threading
import traceback
from typing import TYPE_CHECKING

from tuiflow.errors import AuthExpired
from tuiflow.services.base import ServiceContext
from tuiflow.tasks.events import TASK_UPDATED
from tuiflow.tasks.models import Failure, Result, Success, Task, TaskState, Waiting, now

if TYPE_CHECKING:
    from tuiflow.tasks.engine import Engine

log = logging.getLogger("tuiflow.worker")


class TaskLogAdapter(logging.LoggerAdapter):
    def process(self, msg, kwargs):
        return f"[{self.extra['task_id'][:8]}] {msg}", kwargs


class Worker:
    def __init__(self, engine: "Engine") -> None:
        self.engine = engine
        self.queue: queue.Queue[Task | None] = queue.Queue()
        self.current: Task | None = None
        self.current_cancel: threading.Event | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="tuiflow-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5) -> None:
        if self.current_cancel:
            self.current_cancel.set()
        self.queue.put(None)
        if self._thread:
            self._thread.join(timeout)

    def put(self, task: Task) -> None:
        self.queue.put(task)

    # ---------- 執行 ----------

    def _loop(self) -> None:
        while True:
            task = self.queue.get()
            if task is None:
                break
            try:
                self._run_one(task)
            except Exception:  # 框架本身的錯；記下來但不讓 Worker 死
                log.exception("worker crashed on task %s", task.id)

    def _run_one(self, task: Task) -> None:
        eng = self.engine
        if task.id in eng.cancelled_pending:  # 還沒開始就被取消
            eng.cancelled_pending.discard(task.id)
            self._finish(task, TaskState.CANCELLED, Failure("cancelled"))
            return

        sdef = eng.config.services[task.service_id]
        cancel = threading.Event()
        self.current, self.current_cancel = task, cancel
        task.state, task.started_at = TaskState.RUNNING, now()
        eng.repo.save_task(task)
        eng.bus.publish(TASK_UPDATED, {"task": task})

        auth = eng.config.auth[sdef.auth_name or "none"]
        prev = None
        if task.batch_id and task.step_index:
            prev = eng.repo.step_success(task.batch_id, task.step_index - 1)
        ctx = ServiceContext(
            config=sdef.config, auth=auth,
            log=TaskLogAdapter(logging.getLogger(f"tuiflow.service.{task.service_id}"), {"task_id": task.id}),
            cancel=cancel, prev=prev, settings=eng.config.settings,
        )
        ctx.log.info("start %s params=%s", task.service_id,
                     {k: v for k, v in task.params.items() if k not in task.secret_keys})
        try:
            result: Result = sdef.instance.run(task, ctx)
            if not isinstance(result, (Success, Failure, Waiting)):
                result = Failure(f"service 回傳了不支援的型別：{type(result).__name__}")
        except AuthExpired as e:
            ctx.log.warning("auth expired: %s", e)
            result = Failure(f"登入已失效，請先在瀏覽器重新登入（{e}）")
        except Exception as e:
            ctx.log.exception("service raised")
            tb = traceback.format_exc(limit=5)
            result = Failure(f"{type(e).__name__}: {e}", detail=tb[-2000:])
        finally:
            self.current, self.current_cancel = None, None

        if isinstance(result, Success):
            state = TaskState.DONE
        elif isinstance(result, Waiting):
            state, result = TaskState.FAILED, Failure("waiting not supported")
        elif cancel.is_set() or result.reason == "cancelled":
            state = TaskState.CANCELLED
        else:
            state = TaskState.FAILED
        ctx.log.info("end %s -> %s %s", task.service_id, state,
                     result.reason if isinstance(result, Failure) else result.message)
        self._finish(task, state, result)

    def _finish(self, task: Task, state: TaskState, result: Result) -> None:
        eng = self.engine
        task.state, task.finished_at = state, now()
        if isinstance(result, Success):
            task.result_data, task.message = dict(result.data), result.message
        elif isinstance(result, Failure):
            task.reason = result.reason
        eng.repo.save_task(task)
        eng.bus.publish(TASK_UPDATED, {"task": task, "result": result})
        if task.batch_id:
            eng.batch_runner.on_step_finished(task, result)
