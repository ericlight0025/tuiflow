"""批次推進：一步成功才建下一步，任一步失敗或取消即停止整個批次。"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from tuiflow.tasks.events import BATCH_UPDATED
from tuiflow.tasks.models import Batch, Failure, Result, Success, Task, TaskState, now
from tuiflow.tasks.template import render

if TYPE_CHECKING:
    from tuiflow.tasks.engine import Engine

log = logging.getLogger("tuiflow.batch")


class BatchRunner:
    def __init__(self, engine: "Engine") -> None:
        self.engine = engine

    def make_step(self, batch: Batch, index: int, prev: Success | None) -> Task:
        """依 YAML 的 step 定義建 Task：共用批次 fields 的值，step params 可用 {prev.xxx}。"""
        eng = self.engine
        step = batch.steps[index]
        full = eng.batch_params.get(batch.id, batch.params)  # 記憶體中含 secret 欄位
        ctx = {**full, "prev": prev.data if prev else {}}
        params = {**full, **render(step.get("params") or {}, ctx)}
        return Task(
            service_id=step["service"],
            label=f"{batch.label} {index + 1}/{len(batch.steps)} {eng.config.label_of(step['service'])}",
            params=params, menu_key=batch.menu_key, batch_id=batch.id, step_index=index,
            secret_keys=batch.secret_keys, dry_run=batch.dry_run,
        )

    def start(self, batch: Batch) -> Task:
        batch.state, batch.current_step = TaskState.RUNNING, 0
        first = self.make_step(batch, 0, None)
        self.engine.repo.save_batch(batch)
        self.engine.repo.save_task(first)
        self.engine.bus.publish(BATCH_UPDATED, {"batch": batch})
        return first

    def on_step_finished(self, task: Task, result: Result, cancelled: bool = False) -> None:
        """cancelled：使用者在這一步執行中按了取消。這一步可能還是成功（已經寫入），但後面的不可以再跑。"""
        eng = self.engine
        batch = eng.repo.get_batch(task.batch_id)
        if batch is None or batch.state.is_terminal:
            return
        batch.secret_keys = tuple(eng.batch_secret_keys.get(batch.id, ()))
        idx = task.step_index or 0
        total = len(batch.steps)
        nxt: Task | None = None
        if task.state == TaskState.DONE and isinstance(result, Success):
            if idx + 1 >= total:
                batch.state, batch.finished_at, batch.current_step = TaskState.DONE, now(), idx
                batch.reason = None
            elif cancelled:
                batch.state, batch.finished_at, batch.current_step = TaskState.CANCELLED, now(), idx
                batch.reason = f"第 {idx + 1} 步已完成；使用者按了取消，後面的步驟沒有執行"
            else:
                batch.current_step = idx + 1
                try:
                    nxt = self.make_step(batch, idx + 1, result)
                except KeyError as e:  # {prev.xxx} 找不到
                    batch.state, batch.finished_at = TaskState.FAILED, now()
                    batch.reason = f"第 {idx + 2} 步參數代換失敗：找不到 {e.args[0]}"
        else:
            batch.state = TaskState.CANCELLED if task.state == TaskState.CANCELLED else TaskState.FAILED
            batch.finished_at, batch.current_step = now(), idx
            why = result.reason if isinstance(result, Failure) else str(task.state)
            batch.reason = f"第 {idx + 1} 步{'取消' if batch.state == TaskState.CANCELLED else '失敗'}：{why}"

        eng.repo.save_batch(batch)
        if nxt is not None:
            eng.repo.save_task(nxt)
            log.info("批次 %s 第 %d/%d 步完成，接著「%s」", batch.id[:8], idx + 1, total, nxt.label)
        if batch.state.is_terminal:
            log.log(logging.INFO if batch.state == TaskState.DONE else logging.WARNING, "批次 %s「%s」結束：%s %s",
                    batch.id[:8], batch.label, batch.state.value, batch.reason or "")
            eng.batch_params.pop(batch.id, None)
            eng.batch_secret_keys.pop(batch.id, None)
        eng.bus.publish(BATCH_UPDATED, {"batch": batch})
        if nxt is not None:
            eng.worker.put(nxt)
