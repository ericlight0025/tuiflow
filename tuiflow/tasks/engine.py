"""Engine：View/Controller 唯一認得的 Facade，不直接碰 Queue、Repository、BatchRunner。"""
from __future__ import annotations

import logging
import threading
import time
import traceback
from pathlib import Path

from tuiflow.errors import BatchAlreadyRunning, TuiflowError
from tuiflow.logging_setup import register_secrets, summarize, task_context
from tuiflow.storage.config_loader import AppConfig, MenuItem
from tuiflow.storage.repository import Repository
from tuiflow.storage.state import StateStore
from tuiflow.tasks.batch_runner import BatchRunner
from tuiflow.tasks.events import GROUP_DONE, TASK_UPDATED, EventBus
from tuiflow.services.base import ServiceContext
from tuiflow.tasks.models import (Batch, Failure, RecoveryReport, Result, Success, Task, TaskState, Waiting,
                                  clean_result, new_id)

DRY_PREFIX = "[試跑] "
from tuiflow.tasks.template import render
from tuiflow.tasks.worker import TaskLogAdapter, Worker

log = logging.getLogger("tuiflow.engine")


class Engine:
    def __init__(self, config: AppConfig, repo: Repository, bus: EventBus | None = None,
                 state: StateStore | None = None) -> None:
        self.config = config
        self.repo = repo
        base = Path(repo.db_path if repo.db_path != ":memory:" else config.settings["db_path"]).parent
        self.state = state or StateStore(base / "state.json")
        self.bus = bus or EventBus()
        self.worker = Worker(self)
        self.batch_runner = BatchRunner(self)
        self.cancelled_pending: set[str] = set()
        # 批次完整參數（含 secret 欄位）只留在記憶體
        self.batch_params: dict[str, dict] = {}
        self.batch_secret_keys: dict[str, tuple[str, ...]] = {}
        self._lock = threading.Lock()
        # 全域試跑開關：所有提交路徑（選單、OA 多選、排程、立即執行、重跑）都在 submit 時套用並固定在任務上
        self.dry_run: bool = bool(config.settings.get("dry_run", {}).get("default", False))
        self.groups: dict[str, dict] = {}  # group_id → {label, ids, source, dry_run}
        self.batch_source: dict[str, str] = {}  # batch_id → schedule 等來源（通知用）
        from tuiflow.tasks.notifier import Notifier
        from tuiflow.tasks.scheduler import Scheduler
        self.notifier = Notifier(self)
        self.scheduler = Scheduler(self)

    # ---------- 生命週期 ----------

    def start(self) -> None:
        self.worker.start()
        self.scheduler.start()

    def stop(self) -> None:
        self.scheduler.stop()
        self.worker.stop()
        self.notifier.flush(2)

    def apply_config(self, config: AppConfig) -> None:
        """熱重載：換新設定。佇列中的任務照跑（服務被移除的會失敗並說明）。"""
        self.config = config
        log.info("套用新設定：%d 個服務、佇列中 %d 筆", len(config.services), self.queued)

    def recover(self) -> RecoveryReport:
        """啟動時呼叫一次（在 start 前後皆可）。呼叫前要先取得 InstanceLock。"""
        services = self.config.services
        report = self.repo.recover_on_startup(
            lambda t: t.service_id in services and bool(services[t.service_id].config.get("write")))
        for t in report.requeued:
            missing = self._missing_secrets(t)
            if missing:  # 秘密值只在記憶體，重啟後沒了：不能跑，標明要從歷史補填
                self.worker._finish(t, TaskState.FAILED, Failure(
                    f"需重新輸入：{'、'.join(missing)}（秘密欄位不保存，重啟後已清除）。請在歷史按 r 補填後執行"))
                report.need_input += 1
                continue
            self.worker.put(t)
        if report.interrupted or report.requeued:
            log.info(report.message)
        return report

    def _missing_secrets(self, t: Task) -> list[str]:
        item = self.config.find_item(t.menu_key) if t.menu_key else None
        if item is None:
            return []
        if t.batch_id and t.batch_id in self.batch_params:
            return []
        return [f.label for f in item.fields if f.secret and f.required and not t.params.get(f.name)]

    # ---------- 送出 ----------

    def effective_dry_run(self, dry_run: bool | None) -> bool:
        """單次指定試跑，或全域試跑開著，都算試跑。結果在排入時固定在任務上。"""
        return bool(dry_run) or self.dry_run

    def _build_task(self, item: MenuItem, params: dict, label: str | None, dry_run: bool,
                    group_id: str | None, raw: bool) -> Task:
        params = dict(params)
        fixed = {} if raw else render(item.params, params)
        return Task(service_id=item.service, label=(DRY_PREFIX if dry_run else "") + (label or item.label),
                    params={**params, **fixed}, menu_key=item.path, secret_keys=item.secret_keys,
                    dry_run=dry_run, group_id=group_id)

    def _enqueue(self, task: Task) -> None:
        register_secrets(task.params, task.secret_keys)
        log.info("排入 task=%s「%s」service=%s%s", task.id[:8], task.label, task.service_id,
                 "（試跑）" if task.dry_run else "")
        self.repo.save_task(task)
        self.bus.publish(TASK_UPDATED, {"task": task})
        self.worker.put(task)

    def submit(self, item: MenuItem, params: dict | None = None, label: str | None = None,
               dry_run: bool | None = None, group_id: str | None = None, *, raw: bool = False) -> Task | Batch:
        """raw=True：params 已是最終值（歷史重跑用），不再用 item.params 代換。"""
        params = dict(params or {})
        dry_run = self.effective_dry_run(dry_run)
        prefix = DRY_PREFIX if dry_run else ""
        if item.type == "service":
            task = self._build_task(item, params, label, dry_run, group_id, raw)
            self._enqueue(task)
            return task
        if item.type == "batch":
            with self._lock:  # 擋同一批次重複觸發
                if self.repo.has_active_batch(item.path):
                    raise BatchAlreadyRunning(f"「{item.label}」執行中，請等它結束")
                batch = Batch(menu_key=item.path, label=prefix + (label or item.label),
                              steps=[dict(s) for s in item.steps], params=params, secret_keys=item.secret_keys,
                              dry_run=dry_run)
                self.batch_params[batch.id] = params
                self.batch_secret_keys[batch.id] = item.secret_keys
                register_secrets(params, item.secret_keys)
                log.info("排入批次 batch=%s「%s」%d 步%s", batch.id[:8], batch.label, len(batch.steps),
                         "（試跑）" if dry_run else "")
                first = self.batch_runner.start(batch)
            self.bus.publish(TASK_UPDATED, {"task": first})
            self.worker.put(first)
            return batch
        raise TuiflowError(f"{item.type} 不能送出執行")

    def submit_group(self, item: MenuItem, rows: list[dict], labels: list[str], *, dry_run: bool | None = None,
                     label: str | None = None, source: str = "manual") -> tuple[str, list[Task]]:
        """一次排入多個同類任務（例如多張工單）；全部結束時發 GROUP_DONE 一次。

        先代換、驗證全部參數並登記完整群組，最後才交給 Worker：第一筆就算瞬間完成，也看得到全部成員。
        """
        if item.type != "service":
            raise TuiflowError(f"{item.type} 不能多筆送出")
        dry_run = self.effective_dry_run(dry_run)
        gid = new_id()
        tasks = [self._build_task(item, row, lb, dry_run, gid, False) for row, lb in zip(rows, labels)]
        if not tasks:
            return gid, []
        with self._lock:
            self.groups[gid] = {"label": (DRY_PREFIX if dry_run else "") + (label or item.label),
                                "ids": [t.id for t in tasks], "source": source, "dry_run": dry_run,
                                "item": item.path}
        for t in tasks:
            register_secrets(t.params, t.secret_keys)
            self.repo.save_task(t)
        log.info("排入群組 group=%s「%s」%d 筆（%s）%s", gid[:8], self.groups[gid]["label"], len(tasks), source,
                 "（試跑）" if dry_run else "")
        log.debug("群組 %s 成員：%s", gid[:8], ", ".join(f"{t.id[:8]}={t.label}" for t in tasks))
        for t in tasks:
            self.bus.publish(TASK_UPDATED, {"task": t})
            self.worker.put(t)
        return gid, tasks

    def task_finished(self, task: Task) -> None:
        """Worker 每個任務結束時呼叫；檢查所屬 group 是否全部結束。"""
        if not task.group_id:
            return
        with self._lock:
            g = self.groups.get(task.group_id)
            if g is None:
                return
            tasks = [self.repo.get_task(i) for i in g["ids"]]
            if not all(t and t.state.is_terminal for t in tasks):
                return
            self.groups.pop(task.group_id, None)
        summary: dict = {
            "group_id": task.group_id, "label": g["label"], "source": g["source"], "dry_run": g["dry_run"],
            "total": len(tasks),
            "done": sum(t.state == TaskState.DONE for t in tasks),
            "failed": sum(t.state == TaskState.FAILED for t in tasks),
            "cancelled": sum(t.state == TaskState.CANCELLED for t in tasks),
            "failures": [(t.label, t.reason) for t in tasks if t.state == TaskState.FAILED],
        }
        log.info("群組 %s 結束：成功 %d、失敗 %d、取消 %d", task.group_id[:8], summary["done"], summary["failed"],
                 summary["cancelled"])
        self.bus.publish(GROUP_DONE, summary)

    def cancel(self, task_id: str | None = None) -> bool:
        """預設取消目前執行中的任務；指定 id 時也可取消還在排隊的任務（立即寫入 CANCELLED）。"""
        with self.worker.claim_lock:  # 和 Worker 領取任務互斥
            cur = self.worker.current
            if task_id is None or (cur and cur.id == task_id):
                if cur and self.worker.current_cancel:
                    self.worker.current_cancel.set()
                    log.info("取消執行中 task=%s「%s」", cur.id[:8], cur.label)
                    return True
                return False
            if task_id in self.cancelled_pending:
                return False
            queued = next((t for t in self.pending() if t.id == task_id), None)
            if queued is None:
                return False
            self.cancelled_pending.add(task_id)  # Worker 之後拿到會直接丟掉
        log.info("取消排隊中 task=%s「%s」", task_id[:8], queued.label)
        self.worker._finish(queued, TaskState.CANCELLED, Failure("cancelled"))
        return True

    # ---------- 唯讀呼叫（主畫面清單用） ----------

    def make_ctx(self, task: Task, cancel: threading.Event | None = None, prev: Success | None = None) -> ServiceContext:
        sdef = self.config.services[task.service_id]
        return ServiceContext(
            config=sdef.config, auth=self.config.auth[sdef.auth_name or "none"],
            log=TaskLogAdapter(logging.getLogger(f"tuiflow.service.{task.service_id}"), {"task_id": task.id}),
            cancel=cancel or threading.Event(), prev=prev, settings=self.config.settings, dry_run=task.dry_run,
            idempotency_key=task.id,
        )

    def fetch(self, service_id: str, params: dict | None = None) -> Result:
        """在呼叫端的執行緒直接跑 service，不進佇列、不寫歷史。只用在唯讀查詢（例如取工單清單）。"""
        task = Task(service_id=service_id, label=self.config.label_of(service_id), params=dict(params or {}))
        ctx = self.make_ctx(task)
        t0 = time.monotonic()
        with task_context(task.id):
            ctx.log.debug("fetch %s params=%s", service_id, task.params)
            try:
                result = clean_result(self.config.services[service_id].instance.run(task, ctx))  # 外部資料
            except Exception as e:
                ctx.log.exception("fetch %s 失敗", service_id)
                return clean_result(Failure(f"{type(e).__name__}: {e}", detail=traceback.format_exc(limit=5)[-2000:]))
            ms = (time.monotonic() - t0) * 1000
            if isinstance(result, Success):
                ctx.log.debug("fetch %s 完成 %.0f ms：%s", service_id, ms, summarize(result.data))
            else:
                ctx.log.warning("fetch %s 沒成功 %.0f ms：%s", service_id, ms, getattr(result, "reason", result))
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

    def history(self, limit: int = 100, only_failed: bool = False, name: str | None = None,
                offset: int = 0) -> list[Task | Batch]:
        return self.repo.list_history(limit, only_failed, name, offset)

    def batch_running(self, menu_key: str) -> bool:
        return self.repo.has_active_batch(menu_key)

    def get(self, obj_id: str) -> Task | Batch | None:
        return self.repo.get_task(obj_id) or self.repo.get_batch(obj_id)

    def batch_steps(self, batch_id: str) -> list[Task]:
        return self.repo.batch_steps(batch_id)
