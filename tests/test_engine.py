import threading
import time

import pytest

from tests.conftest import wait_until
from tuiflow.errors import BatchAlreadyRunning
from tuiflow.tasks.events import BATCH_UPDATED, TASK_UPDATED
from tuiflow.tasks.models import Batch, TaskState


def state_of(engine, task_id):
    t = engine.repo.get_task(task_id)
    return t.state if t else None


def batch_state(engine, batch_id):
    return engine.repo.get_batch(batch_id).state


def test_single_service_success(engine, config):
    item = config.find_item("1.1")
    t = engine.submit(item, {"order_no": "AB12345678"})
    wait_until(lambda: state_of(engine, t.id) == TaskState.DONE)
    saved = engine.repo.get_task(t.id)
    assert saved.result_data["order_no"] == "AB12345678"
    assert saved.started_at and saved.finished_at


@pytest.mark.parametrize("key,reason", [
    ("3.3.1", "MockFail 故意失敗"),
    ("3.3.2", "RuntimeError: MockFail 故意拋出的例外"),
    ("3.3.3", "登入已失效"),
    ("3.3.4", "waiting not supported"),
])
def test_failures_become_failed(engine, config, key, reason):
    t = engine.submit(config.find_item(key), {})
    wait_until(lambda: state_of(engine, t.id) == TaskState.FAILED)
    assert reason in engine.repo.get_task(t.id).reason


def test_worker_survives_failure(engine, config):
    bad = engine.submit(config.find_item("3.3.2"), {})
    good = engine.submit(config.find_item("3.1"), {})
    wait_until(lambda: state_of(engine, good.id) == TaskState.DONE)
    assert state_of(engine, bad.id) == TaskState.FAILED


def test_batch_runs_all_steps_and_passes_prev(engine, config):
    b = engine.submit(config.find_item("2"), {"date": "2026-12-09"})
    assert isinstance(b, Batch)
    wait_until(lambda: batch_state(engine, b.id) == TaskState.DONE)
    steps = engine.batch_steps(b.id)
    assert [s.state for s in steps] == [TaskState.DONE] * 3
    order_no = steps[0].result_data["order_no"]
    assert steps[1].params["order_no"] == order_no  # {prev.order_no}
    assert steps[2].params["text"] == f"日報 2026-12-09 完成，單號 {order_no}"
    assert all(s.params["date"] == "2026-12-09" for s in steps)  # 共用 fields


def test_batch_stops_on_failure(engine, config):
    b = engine.submit(config.find_item("3.4"), {})
    wait_until(lambda: batch_state(engine, b.id) == TaskState.FAILED)
    time.sleep(0.2)
    steps = engine.batch_steps(b.id)
    assert len(steps) == 2  # 第 3 步不會被建立
    assert steps[1].state == TaskState.FAILED
    assert engine.repo.get_batch(b.id).reason.startswith("第 2 步失敗")


def test_duplicate_batch_rejected(engine, config):
    item = config.find_item("3.5")
    b = engine.submit(item, {})
    with pytest.raises(BatchAlreadyRunning):
        engine.submit(item, {})
    wait_until(lambda: batch_state(engine, b.id) == TaskState.DONE)
    b2 = engine.submit(item, {})  # 結束後可以再跑
    wait_until(lambda: batch_state(engine, b2.id) == TaskState.DONE)


def test_cancel_running(engine, config):
    t = engine.submit(config.find_item("3.2"), {})  # 慢任務 2 秒
    wait_until(lambda: engine.current is not None)
    assert engine.cancel() is True
    wait_until(lambda: state_of(engine, t.id) == TaskState.CANCELLED)


def test_cancel_pending(engine, config):
    slow = engine.submit(config.find_item("3.2"), {})
    queued = engine.submit(config.find_item("3.1"), {})
    assert engine.cancel(queued.id) is True
    # 排隊中的取消立即寫入 SQLite，不用等前一筆跑完
    assert state_of(engine, queued.id) == TaskState.CANCELLED
    wait_until(lambda: state_of(engine, slow.id) == TaskState.RUNNING)
    engine.cancel()
    wait_until(lambda: state_of(engine, slow.id) == TaskState.CANCELLED)


def test_cancel_batch(engine, config):
    from tuiflow.storage.config_loader import MenuItem
    item = MenuItem(key="7", label="取消測試", type="batch", path="t.cancel",
                    steps=[{"service": "slow_job", "params": {}}, {"service": "quick_job", "params": {}}])
    b = engine.submit(item, {})
    wait_until(lambda: engine.current is not None)
    engine.cancel()
    wait_until(lambda: batch_state(engine, b.id) == TaskState.CANCELLED)
    assert len(engine.batch_steps(b.id)) == 1


def test_secret_not_stored(engine, config):
    t = engine.submit(config.find_item("1.3"), {"user": "eric", "password": "p@ss"})
    wait_until(lambda: state_of(engine, t.id) == TaskState.DONE)
    saved = engine.repo.get_task(t.id)
    assert "password" not in saved.params
    assert "password" not in (saved.result_data or {})
    raw = engine.repo._conn().execute("SELECT params_json, result_json FROM tasks").fetchall()
    assert all("p@ss" not in (r[0] or "") + (r[1] or "") for r in raw)


def test_events_published(engine, config):
    seen = []
    lock = threading.Lock()

    def h(topic):
        def f(p):
            with lock:
                seen.append((topic, str((p.get("task") or p.get("batch")).state)))
        return f
    engine.bus.subscribe(TASK_UPDATED, h("task"))
    engine.bus.subscribe(BATCH_UPDATED, h("batch"))
    b = engine.submit(config.find_item("3.4"), {})
    wait_until(lambda: batch_state(engine, b.id) == TaskState.FAILED)
    time.sleep(0.1)
    assert ("batch", "FAILED") in seen
    assert ("task", "RUNNING") in seen and ("task", "DONE") in seen
