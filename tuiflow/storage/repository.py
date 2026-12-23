"""SQLite（WAL）持久化。每條執行緒各自開連線。"""
from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from tuiflow.tasks.models import Batch, RecoveryReport, Success, Task, TaskState, now, unconfirmed_reason

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
  id            TEXT PRIMARY KEY,
  menu_key      TEXT NOT NULL,
  label         TEXT NOT NULL,
  steps_json    TEXT NOT NULL,
  current_step  INTEGER NOT NULL DEFAULT 0,
  state         TEXT NOT NULL,
  params_json   TEXT NOT NULL,
  reason        TEXT,
  created_at    TEXT NOT NULL,
  finished_at   TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
  id            TEXT PRIMARY KEY,
  batch_id      TEXT REFERENCES batches(id),
  step_index    INTEGER,
  menu_key      TEXT,
  service_id    TEXT NOT NULL,
  label         TEXT NOT NULL,
  params_json   TEXT NOT NULL,
  state         TEXT NOT NULL,
  message       TEXT,
  result_json   TEXT,
  reason        TEXT,
  created_at    TEXT NOT NULL,
  started_at    TEXT,
  finished_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_state   ON tasks(state);
CREATE INDEX IF NOT EXISTS idx_tasks_group   ON tasks(group_id);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_batch   ON tasks(batch_id, step_index);
CREATE INDEX IF NOT EXISTS idx_batches_key   ON batches(menu_key, state);
"""


def _ts(d: datetime | None) -> str | None:
    return d.isoformat(timespec="milliseconds") if d else None


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


def _public(params: dict, secret_keys: tuple[str, ...]) -> dict:
    return {k: v for k, v in params.items() if k not in secret_keys}


class Repository:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        conn = self._conn()
        conn.execute("PRAGMA journal_mode = WAL")
        self._migrate(conn)
        conn.executescript(SCHEMA)

    MIGRATIONS = {
        "tasks": {"attempts": "INTEGER NOT NULL DEFAULT 0", "dry_run": "INTEGER NOT NULL DEFAULT 0",
                  "group_id": "TEXT"},
        "batches": {"dry_run": "INTEGER NOT NULL DEFAULT 0"},
    }

    def _migrate(self, conn: sqlite3.Connection) -> None:
        """舊版 DB 補欄位；新 DB 由 SCHEMA 建表後再補。"""
        conn.executescript(SCHEMA.split("CREATE INDEX")[0])
        for table, cols in self.MIGRATIONS.items():
            have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            for col, ddl in cols.items():
                if col not in have:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA busy_timeout = 5000")
            self._local.conn = c
        return c

    def close(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None

    # ---------- 寫入 ----------

    def save_task(self, t: Task) -> None:
        self._conn().execute(
            """INSERT OR REPLACE INTO tasks
               (id, batch_id, step_index, menu_key, service_id, label, params_json, state, message,
                result_json, reason, created_at, started_at, finished_at, attempts, dry_run, group_id)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (t.id, t.batch_id, t.step_index, t.menu_key, t.service_id, t.label,
             json.dumps(_public(t.params, t.secret_keys), ensure_ascii=False, default=str),
             str(t.state), t.message,
             json.dumps(t.result_data, ensure_ascii=False, default=str) if t.result_data is not None else None,
             t.reason, _ts(t.created_at), _ts(t.started_at), _ts(t.finished_at), t.attempts, int(t.dry_run),
             t.group_id),
        )

    def save_batch(self, b: Batch) -> None:
        self._conn().execute(
            """INSERT OR REPLACE INTO batches
               (id, menu_key, label, steps_json, current_step, state, params_json, reason, created_at, finished_at,
                dry_run)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (b.id, b.menu_key, b.label, json.dumps(b.steps, ensure_ascii=False), b.current_step, str(b.state),
             json.dumps(_public(b.params, b.secret_keys), ensure_ascii=False, default=str),
             b.reason, _ts(b.created_at), _ts(b.finished_at), int(b.dry_run)),
        )

    # ---------- 讀取 ----------

    @staticmethod
    def _task(r: sqlite3.Row) -> Task:
        return Task(
            id=r["id"], service_id=r["service_id"], label=r["label"], params=json.loads(r["params_json"]),
            state=TaskState(r["state"]), menu_key=r["menu_key"], batch_id=r["batch_id"], step_index=r["step_index"],
            created_at=_dt(r["created_at"]), started_at=_dt(r["started_at"]), finished_at=_dt(r["finished_at"]),
            message=r["message"], result_data=json.loads(r["result_json"]) if r["result_json"] else None,
            reason=r["reason"], attempts=r["attempts"], dry_run=bool(r["dry_run"]), group_id=r["group_id"],
        )

    @staticmethod
    def _batch(r: sqlite3.Row) -> Batch:
        return Batch(
            id=r["id"], menu_key=r["menu_key"], label=r["label"], steps=json.loads(r["steps_json"]),
            current_step=r["current_step"], state=TaskState(r["state"]), params=json.loads(r["params_json"]),
            reason=r["reason"], created_at=_dt(r["created_at"]), finished_at=_dt(r["finished_at"]),
            dry_run=bool(r["dry_run"]),
        )

    def get_task(self, task_id: str) -> Task | None:
        r = self._conn().execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return self._task(r) if r else None

    def get_batch(self, batch_id: str) -> Batch | None:
        r = self._conn().execute("SELECT * FROM batches WHERE id=?", (batch_id,)).fetchone()
        return self._batch(r) if r else None

    def batch_steps(self, batch_id: str) -> list[Task]:
        rows = self._conn().execute(
            "SELECT * FROM tasks WHERE batch_id=? ORDER BY step_index", (batch_id,)).fetchall()
        return [self._task(r) for r in rows]

    def step_success(self, batch_id: str, step_index: int) -> Success | None:
        r = self._conn().execute(
            "SELECT * FROM tasks WHERE batch_id=? AND step_index=? AND state=?",
            (batch_id, step_index, str(TaskState.DONE))).fetchone()
        if not r:
            return None
        t = self._task(r)
        return Success(data=t.result_data or {}, message=t.message or "")

    def group_tasks(self, group_id: str) -> list[Task]:
        rows = self._conn().execute("SELECT * FROM tasks WHERE group_id=? ORDER BY created_at", (group_id,)).fetchall()
        return [self._task(r) for r in rows]

    def has_active_batch(self, menu_key: str) -> bool:
        r = self._conn().execute(
            "SELECT 1 FROM batches WHERE menu_key=? AND state IN (?,?) LIMIT 1",
            (menu_key, str(TaskState.PENDING), str(TaskState.RUNNING))).fetchone()
        return r is not None

    def list_history(self, limit: int = 100, only_failed: bool = False, name: str | None = None,
                     offset: int = 0) -> list[Task | Batch]:
        """最新在上：單一任務與批次（批次為一列）混在一起。"""
        failed = (str(TaskState.FAILED), str(TaskState.CANCELLED))
        tq = "SELECT * FROM tasks WHERE batch_id IS NULL"
        bq = "SELECT * FROM batches WHERE 1=1"
        targs: list = []
        bargs: list = []
        if only_failed:
            tq += " AND state IN (?,?)"
            bq += " AND state IN (?,?)"
            targs += failed
            bargs += failed
        if name:
            tq += " AND (label LIKE ? OR service_id LIKE ?)"
            bq += " AND label LIKE ?"
            targs += [f"%{name}%", f"%{name}%"]
            bargs += [f"%{name}%"]
        tq += " ORDER BY created_at DESC LIMIT ?"
        bq += " ORDER BY created_at DESC LIMIT ?"
        c = self._conn()
        n = offset + limit  # 兩張表合併排序，各取前 offset+limit 筆就夠
        tasks = [self._task(r) for r in c.execute(tq, (*targs, n)).fetchall()]
        batches = [self._batch(r) for r in c.execute(bq, (*bargs, n)).fetchall()]
        rows: list[Task | Batch] = [*tasks, *batches]
        rows.sort(key=lambda x: x.created_at, reverse=True)
        return rows[offset:offset + limit]

    # ---------- 重啟復原 ----------

    def recover_on_startup(self, is_write: Callable[[Task], bool] = lambda task: False) -> RecoveryReport:
        """is_write：這個任務是不是寫入類服務；是的話可能已送出，要提醒使用者先確認。"""
        c = self._conn()
        report = RecoveryReport()
        ts = _ts(now())
        # 1. RUNNING 的 Task 改 FAILED(interrupted)，不自動重跑以免重複送單
        running = [self._task(r) for r in c.execute("SELECT * FROM tasks WHERE state=?", (str(TaskState.RUNNING),))]
        for t in running:
            unconfirmed = is_write(t) and not t.dry_run
            report.unconfirmed += unconfirmed
            reason = unconfirmed_reason("程式在執行中被關掉") if unconfirmed else "interrupted"
            c.execute("UPDATE tasks SET state=?, reason=?, finished_at=? WHERE id=?",
                      (str(TaskState.FAILED), reason, ts, t.id))
            # 2. 所屬 Batch 也改 FAILED
            if t.batch_id:
                c.execute("UPDATE batches SET state=?, reason=?, finished_at=? WHERE id=? AND state IN (?,?)",
                          (str(TaskState.FAILED), f"interrupted at step {(t.step_index or 0) + 1}"
                           + (f"：{reason}" if unconfirmed else ""), ts, t.batch_id,
                           str(TaskState.PENDING), str(TaskState.RUNNING)))
        report.interrupted = len(running)
        # 進行中的批次卻沒有待跑/執行中的步驟（在兩步之間被關掉）
        orphan = c.execute(
            """SELECT * FROM batches b WHERE b.state IN (?,?) AND NOT EXISTS
               (SELECT 1 FROM tasks t WHERE t.batch_id=b.id AND t.state IN (?,?))""",
            (str(TaskState.PENDING), str(TaskState.RUNNING), str(TaskState.PENDING), str(TaskState.RUNNING))).fetchall()
        for r in orphan:
            c.execute("UPDATE batches SET state=?, reason=?, finished_at=? WHERE id=?",
                      (str(TaskState.FAILED), f"interrupted at step {r['current_step'] + 1}", ts, r["id"]))
            report.interrupted += 1
        # 3. PENDING 依建立時間重新入列；批次步驟只在 Batch 非終態時
        pending = [self._task(r) for r in c.execute(
            "SELECT * FROM tasks WHERE state=? ORDER BY created_at", (str(TaskState.PENDING),))]
        for t in pending:
            if t.batch_id:
                b = self.get_batch(t.batch_id)
                if b is None or b.state.is_terminal:
                    c.execute("UPDATE tasks SET state=?, reason='batch already ended', finished_at=? WHERE id=?",
                              (str(TaskState.CANCELLED), ts, t.id))
                    continue
            report.requeued.append(t)
        return report
