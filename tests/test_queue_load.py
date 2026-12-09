"""壓力測試：一次排 20 個以上任務加多個批次，全部依序跑完、一次只跑一個。"""
import threading

from tests.conftest import wait_until
from tuiflow.storage.config_loader import MenuItem
from tuiflow.tasks.events import TASK_UPDATED
from tuiflow.tasks.models import TaskState


def test_twenty_tasks_and_batches(engine, config):
    running_now = []
    max_parallel = [0]
    order = []
    lock = threading.Lock()

    def on_task(p):
        t = p["task"]
        with lock:
            if t.state == TaskState.RUNNING and t.id not in running_now:
                running_now.append(t.id)
                order.append(t.id)
                max_parallel[0] = max(max_parallel[0], len(running_now))
            elif t.state.is_terminal and t.id in running_now:
                running_now.remove(t.id)
    engine.bus.subscribe(TASK_UPDATED, on_task)

    quick = config.find_item("3.1")
    assert config.find_item("3.6").repeat == 20
    singles = [engine.submit(quick, {"i": i}) for i in range(20)]
    batches = [engine.submit(config.find_item(k), {"date": "2026-12-09"}) for k in ("2", "3.4", "3.5")]
    # 再加 5 個不同的批次，模擬連續發動
    for n in range(5):
        item = MenuItem(key="8", label=f"壓測批次{n}", type="batch", path=f"load.{n}",
                        steps=[{"service": "quick_job", "params": {"n": i}} for i in range(4)])
        batches.append(engine.submit(item, {}))
    assert engine.queued >= 20

    def all_done():
        return (all(engine.repo.get_task(t.id).state.is_terminal for t in singles)
                and all(engine.repo.get_batch(b.id).state.is_terminal for b in batches))
    wait_until(all_done, timeout=60)

    assert all(engine.repo.get_task(t.id).state == TaskState.DONE for t in singles)
    # 單一任務依排入順序執行
    single_ids = [t.id for t in singles]
    assert [i for i in order if i in single_ids] == single_ids
    states = {b.label: engine.repo.get_batch(b.id).state for b in batches}
    assert states["每日例行"] == TaskState.DONE
    assert states["批次：第 2 步失敗"] == TaskState.FAILED
    assert states["批次：10 步"] == TaskState.DONE
    assert all(states[f"壓測批次{n}"] == TaskState.DONE for n in range(5))
    assert max_parallel[0] == 1  # 單一 Worker
    assert engine.queued == 0
    total = 20 + 3 + 2 + 10 + 5 * 4
    assert len(order) == total
