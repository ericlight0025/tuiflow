"""Task / Batch / Result 資料模型。"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum

from tuiflow.sanitize import clean_data, clean_text


class TaskState(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING = "WAITING"  # v1 只保留，v2 才實作輪詢
    DONE = "DONE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"

    @property
    def is_terminal(self) -> bool:
        return self in (TaskState.DONE, TaskState.FAILED, TaskState.CANCELLED)


# ---------- Result ----------

@dataclass(frozen=True)
class Success:
    data: dict = field(default_factory=dict)  # 給下一步（ctx.prev）或歷史畫面顯示
    message: str = ""


@dataclass(frozen=True)
class Waiting:
    """v1 只保留型別，Worker 視為 FAILED("waiting not supported")。"""
    poll_after_sec: int
    token: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Failure:
    reason: str
    retryable: bool = False  # 可自動重試（寫入類服務另有限制，見 Worker）
    detail: str | None = None  # traceback 摘要


Result = Success | Waiting | Failure


def clean_result(result: Result) -> Result:
    """服務回傳的字串清掉終端機控制碼（外部資料，見 tuiflow/sanitize.py）。"""
    if isinstance(result, Success):
        return replace(result, data=clean_data(result.data), message=clean_text(result.message))
    if isinstance(result, Failure):
        return replace(result, reason=clean_text(result.reason), detail=clean_text(result.detail))
    return result


def unconfirmed_reason(why: str) -> str:
    """寫入類服務可能已送出、但查不出結果時的失敗原因；提醒使用者先查再跑，避免重複送單。"""
    return f"送出結果待確認：{why}。請到系統確認，勿直接重跑"


# ---------- Task / Batch ----------

def new_id() -> str:
    return uuid.uuid4().hex


def now() -> datetime:
    return datetime.now()


@dataclass
class Task:
    service_id: str
    label: str
    params: dict = field(default_factory=dict)
    id: str = field(default_factory=new_id)
    state: TaskState = TaskState.PENDING
    menu_key: str | None = None
    batch_id: str | None = None
    step_index: int | None = None
    created_at: datetime = field(default_factory=now)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    message: str | None = None  # Success.message
    result_data: dict | None = None  # Success.data
    reason: str | None = None  # Failure.reason
    secret_keys: tuple[str, ...] = ()  # 這些參數不寫入 DB
    attempts: int = 0  # 實際執行次數（含重試）
    dry_run: bool = False  # 試跑：service 應跳過有副作用的步驟
    group_id: str | None = None  # 同一次操作排入的多個任務（例如多張工單）

    @property
    def duration_sec(self) -> float | None:
        if self.started_at and self.finished_at:
            return (self.finished_at - self.started_at).total_seconds()
        return None

    @property
    def summary(self) -> str:
        return self.reason or self.message or ""


@dataclass
class Batch:
    menu_key: str
    label: str
    steps: list[dict]  # [{"service": "export_report", "params": {...}}, ...]
    params: dict = field(default_factory=dict)
    id: str = field(default_factory=new_id)
    current_step: int = 0
    state: TaskState = TaskState.PENDING
    reason: str | None = None
    created_at: datetime = field(default_factory=now)
    finished_at: datetime | None = None
    secret_keys: tuple[str, ...] = ()
    dry_run: bool = False

    @property
    def summary(self) -> str:
        return self.reason or ""


@dataclass
class RecoveryReport:
    interrupted: int = 0  # 被中斷而改成 FAILED 的任務數
    unconfirmed: int = 0  # 其中寫入類、可能已送出的任務數
    requeued: list[Task] = field(default_factory=list)
    need_input: int = 0  # 重啟後缺秘密欄位、要從歷史補填的任務數

    @property
    def message(self) -> str:
        if not self.interrupted and not self.requeued:
            return ""
        msg = f"上次中斷 {self.interrupted} 筆，已重新排入 {len(self.requeued) - self.need_input} 筆"
        if self.unconfirmed:
            msg += f"；{self.unconfirmed} 筆送出結果待確認，請看歷史"
        if self.need_input:
            msg += f"；{self.need_input} 筆需在歷史補填密碼類欄位"
        return msg
