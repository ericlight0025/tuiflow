from tests.conftest import wait_until
from tuiflow.storage.repository import Repository
from tuiflow.tasks.engine import Engine
from tuiflow.tasks.models import Batch, Task, TaskState


def test_recover_on_startup(config, tmp_path):
    db = tmp_path / "r.db"
    repo = Repository(db)
    running = Task(service_id="quick_job", label="跑到一半", state=TaskState.RUNNING)
    pending = Task(service_id="quick_job", label="還在排隊")
    b = Batch(menu_key="2", label="每日例行", steps=[{"service": "export_report"}, {"service": "query_order"}],
              state=TaskState.RUNNING, current_step=1)
    b_step = Task(service_id="query_order", label="批次步驟", batch_id=b.id, step_index=1, state=TaskState.RUNNING)
    b2 = Batch(menu_key="3.5", label="排隊批次", steps=[{"service": "quick_job"}], state=TaskState.RUNNING)
    b2_step = Task(service_id="quick_job", label="批次待跑", batch_id=b2.id, step_index=0)
    for x in (running, pending, b_step, b2_step):
        repo.save_task(x)
    repo.save_batch(b)
    repo.save_batch(b2)
    repo.close()

    repo = Repository(db)
    eng = Engine(config, repo)
    report = eng.recover()
    assert report.interrupted == 2
    assert {t.id for t in report.requeued} == {pending.id, b2_step.id}
    assert "上次中斷 2 筆，已重新排入 2 筆" == report.message
    assert repo.get_task(running.id).reason == "interrupted"
    assert repo.get_batch(b.id).state == TaskState.FAILED
    assert repo.get_batch(b.id).reason == "interrupted at step 2"
    eng.start()
    try:
        wait_until(lambda: repo.get_task(pending.id).state == TaskState.DONE)
        wait_until(lambda: repo.get_batch(b2.id).state == TaskState.DONE)
    finally:
        eng.stop()
