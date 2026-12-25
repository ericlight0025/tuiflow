"""單一背景 Worker：一次跑一個任務，永不因單一任務而死。"""
from __future__ import annotations

import logging
import queue
import threading
import time
import traceback
from dataclasses import replace
from typing import TYPE_CHECKING

from tuiflow.errors import AuthExpired, ConfigError
from tuiflow.logging_setup import summarize, task_context
from tuiflow.tasks.events import TASK_UPDATED
from tuiflow.tasks.models import Failure, Result, Success, Task, TaskState, Waiting, clean_result, now, unconfirmed_reason

if TYPE_CHECKING:
    from tuiflow.tasks.engine import Engine

log = logging.getLogger("tuiflow.worker")

try:
    import httpx

    RETRYABLE_ERRORS: tuple[type[BaseException], ...] = (ConnectionError, TimeoutError, httpx.TransportError)
except ImportError:  # pragma: no cover
    RETRYABLE_ERRORS = (ConnectionError, TimeoutError)


class TaskLogAdapter(logging.LoggerAdapter):
    """service 用的 ctx.log：每一行 log 都帶 task=（任務 id 前 8 碼）。"""

    def process(self, msg, kwargs):
        kwargs["extra"] = {**(self.extra or {}), **(kwargs.get("extra") or {})}
        return msg, kwargs


class Worker:
    def __init__(self, engine: "Engine") -> None:
        self.engine = engine
        self.queue: queue.Queue[Task | None] = queue.Queue()
        self.current: Task | None = None
        self.current_cancel: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self.claim_lock = threading.Lock()  # 領取任務 vs. 取消排隊中任務
        self._stopping = threading.Event()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="tuiflow-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5) -> None:
        """退出：先停止領取新任務，再取消執行中的任務。還沒開始的任務保持 PENDING，下次啟動復原。"""
        with self.claim_lock:
            self._stopping.set()
            if self.current_cancel:
                self.current_cancel.set()
        self.queue.put(None)  # 叫醒等待中的 get
        if self._thread:
            self._thread.join(timeout)

    def put(self, task: Task) -> None:
        self.queue.put(task)

    # ---------- 執行 ----------

    def _loop(self) -> None:
        while True:
            task = self.queue.get()
            with self.claim_lock:
                if task is None or self._stopping.is_set():
                    break  # 拿到的這筆不動，DB 裡仍是 PENDING
                if task.id in self.engine.cancelled_pending:  # 排隊中已被取消（已寫入 CANCELLED）
                    self.engine.cancelled_pending.discard(task.id)
                    continue
                self.current, self.current_cancel = task, threading.Event()
            try:
                with task_context(task.id):
                    self._run_one(task)
            except Exception:  # 框架本身的錯；記下來但不讓 Worker 死
                log.exception("worker crashed on task %s", task.id)

    def _run_one(self, task: Task) -> None:
        eng = self.engine
        cancel = self.current_cancel or threading.Event()
        self.current, self.current_cancel = task, cancel
        sdef = eng.config.services.get(task.service_id)
        if sdef is None:  # 熱重載後服務被移除
            self.current, self.current_cancel = None, None
            self._finish(task, TaskState.FAILED, Failure(f"service {task.service_id} 已不存在於設定"))
            return
        task.state, task.started_at = TaskState.RUNNING, now()
        eng.repo.save_task(task)
        eng.bus.publish(TASK_UPDATED, {"task": task})

        prev = None
        if task.batch_id and task.step_index:
            prev = eng.repo.step_success(task.batch_id, task.step_index - 1)
        ctx = eng.make_ctx(task, cancel, prev)
        retry = sdef.config.get("retry") or eng.config.settings.get("retry") or {}
        max_attempts = 1 + int(retry.get("times", 0))
        backoff = float(retry.get("backoff_sec", 1))
        # 寫入類服務（簽核、送單）：預設只送一次。出錯而且可能已送出時，先唯讀查明結果（按了取消也要查），
        # 確認沒寫入或有冪等鍵才重送。最後仍查不出來就記「送出結果待確認」，不可以記成已取消。
        is_write = bool(sdef.config.get("write"))
        idempotent = bool(sdef.config.get("idempotent"))
        ctx.log.info("start %s「%s」%s params=%s", task.service_id, task.label, " (dry-run)" if task.dry_run else "",
                     {k: v for k, v in task.params.items() if k not in task.secret_keys})
        ctx.log.debug("佇列剩 %d 筆；重試最多 %d 次、寫入類=%s、冪等=%s%s", self.queue.qsize(), max_attempts - 1,
                      is_write, idempotent, f"；批次 {task.batch_id[:8]} 第 {(task.step_index or 0) + 1} 步"
                      if task.batch_id else "")
        t0 = time.monotonic()
        # 寫入類：到目前為止有沒有哪一次可能已送出、但還沒查明。重送時對方說「這次沒送出」，不代表前一次沒送出，
        # 所以只有成功或查明結果才會清掉。
        unconfirmed = False
        try:
            while True:
                task.attempts += 1
                ctx.attempt = task.attempts
                ta = time.monotonic()
                result, maybe_sent = self._call(sdef, task, ctx)
                ctx.log.debug("第 %d 次呼叫 %.0f ms → %s", task.attempts, (time.monotonic() - ta) * 1000,
                              self._describe(result))
                if isinstance(result, Success):
                    unconfirmed = False
                elif is_write and maybe_sent and not task.dry_run:
                    outcome = self._check_outcome(sdef, task, ctx, result)
                    if outcome == "written":
                        result = Success(data={"confirmed_after_error": result.reason},
                                         message=f"沒收到正常回覆，但查詢確認已寫入（{result.reason}）")
                    unconfirmed = outcome not in ("written", "not_written")
                if (isinstance(result, Failure) and result.retryable and task.attempts < max_attempts
                        and not cancel.is_set() and (idempotent or not unconfirmed)):
                    wait = backoff * (2 ** (task.attempts - 1))
                    ctx.log.warning("attempt %d failed: %s; retry in %.1fs", task.attempts, result.reason, wait)
                    task.message = f"第 {task.attempts} 次失敗，{wait:g} 秒後重試：{result.reason}"
                    eng.repo.save_task(task)
                    eng.bus.publish(TASK_UPDATED, {"task": task})
                    if cancel.wait(wait):
                        if not unconfirmed:
                            result = Failure("cancelled")
                        break
                    continue
                break
        finally:
            self.current, self.current_cancel = None, None
        if unconfirmed:
            result = Failure(unconfirmed_reason(result.reason), False, result.detail)
        if isinstance(result, Failure) and task.attempts > 1 and result.reason != "cancelled":
            result = Failure(f"{result.reason}（已試 {task.attempts} 次）", result.retryable, result.detail)

        if isinstance(result, Success):
            state = TaskState.DONE
        elif not unconfirmed and (cancel.is_set() or result.reason == "cancelled"):
            state = TaskState.CANCELLED
        else:
            state = TaskState.FAILED
        ctx.log.log(logging.WARNING if state == TaskState.FAILED else logging.INFO, "end %s -> %s %s（%.0f ms，%d 次）",
                    task.service_id, state.value, result.reason if isinstance(result, Failure) else result.message,
                    (time.monotonic() - t0) * 1000, task.attempts)
        # 關閉程式時也會設 cancel，但那不是使用者取消批次：剩下的步驟留到下次啟動再跑
        self._finish(task, state, result, cancelled=cancel.is_set() and not self._stopping.is_set())

    @staticmethod
    def _describe(result: Result) -> str:
        if isinstance(result, Success):
            return f"Success {result.message or ''} data={summarize(result.data)}"
        if isinstance(result, Failure):
            return f"Failure retryable={result.retryable} {result.reason}"
        return type(result).__name__

    @staticmethod
    def _check_outcome(sdef, task: Task, ctx, failure: Failure) -> str | None:
        """寫入服務出錯、可能已送出：用服務的 check_outcome 唯讀查明。"written"／"not_written"／None（查不出來）。"""
        check = getattr(sdef.instance, "check_outcome", None)
        outcome = None
        if check is not None:
            try:
                # 換一個沒按過取消的 ctx：使用者按了取消也要查到底，不然服務會放棄查詢
                outcome = check(task, replace(ctx, cancel=threading.Event()))
            except Exception as e:  # 查不到也當作未知
                ctx.log.warning("check_outcome failed: %s", e)
        ctx.log.warning("write failed (%s); outcome=%s", failure.reason, outcome)
        return outcome

    @staticmethod
    def _call(sdef, task: Task, ctx) -> tuple[Result, bool]:
        """呼叫服務，回傳 (結果, 是否可能已送出)；後者只有寫入類服務會用到。

        回傳內容與例外訊息都是外部資料，先清掉終端機控制碼再往下傳（畫面、歷史、下一步）。
        """
        maybe_sent = False
        try:
            result = sdef.instance.run(task, ctx)
            if isinstance(result, Waiting):
                result, maybe_sent = Failure("waiting not supported"), True
            elif not isinstance(result, (Success, Failure)):
                result, maybe_sent = Failure(f"service 回傳了不支援的型別：{type(result).__name__}"), True
            elif isinstance(result, Failure):
                maybe_sent = result.retryable  # 不可重試的 Failure 是服務自己判斷過的，照它說的
        except AuthExpired as e:
            ctx.log.warning("auth expired: %s", e)
            result = Failure(f"登入已失效，請先在瀏覽器重新登入（{e}）")
        except RETRYABLE_ERRORS as e:  # 網路斷線、逾時：可以重試
            ctx.log.warning("transient error: %s", e)
            result = Failure(f"{type(e).__name__}: {e}", retryable=True, detail=traceback.format_exc(limit=5)[-2000:])
            maybe_sent = True
        except Exception as e:
            ctx.log.exception("service raised")
            result = Failure(f"{type(e).__name__}: {e}", detail=traceback.format_exc(limit=5)[-2000:])
            # HTTP 3xx／4xx 是對方明確拒絕；5xx、解析回覆失敗等都可能已經寫入
            status = getattr(getattr(e, "response", None), "status_code", None)
            maybe_sent = not isinstance(e, ConfigError) and not (isinstance(status, int) and status < 500)
        return clean_result(result), maybe_sent

    def _finish(self, task: Task, state: TaskState, result: Result, cancelled: bool = False) -> None:
        eng = self.engine
        task.state, task.finished_at = state, now()
        if isinstance(result, Success):
            task.result_data, task.message = dict(result.data), result.message
        elif isinstance(result, Failure):
            task.reason = result.reason
            task.message = None
        eng.repo.save_task(task)
        eng.bus.publish(TASK_UPDATED, {"task": task, "result": result})
        if task.batch_id:
            eng.batch_runner.on_step_finished(task, result, cancelled)
        eng.task_finished(task)
