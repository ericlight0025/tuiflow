"""審查修正：從畫面操作的路徑（排程立即執行、歷史重跑）。"""
from services.mock import oa
from tests.test_features_ui import SIZE, until
from tests.test_features_ui import app  # noqa: F401  fixture
from tuiflow.tasks.models import TaskState
from tuiflow.views.confirm_screen import ConfirmScreen
from tuiflow.views.schedule_screen import ScheduleScreen


async def test_schedule_screen_run_now_respects_dry_run(app):
    async with app.run_test(size=SIZE) as pilot:
        app.dry_run = True
        assert app.engine.dry_run
        await pilot.press("8")
        assert isinstance(app.screen, ScheduleScreen)
        await pilot.press("enter")  # 立即執行
        await until(pilot, lambda: any(r.service_id == "noop" and r.state.is_terminal for r in app.engine.history()))
        assert all(r.dry_run for r in app.engine.history() if r.service_id == "noop")


async def test_rerun_oa_download_keeps_ticket_id(app):
    row = oa._tickets(12)[0]
    async with app.run_test(size=SIZE) as pilot:
        eng = app.engine
        _, ts = eng.submit_group(app.config.find_item("home.d"), [row], [row["id"]])
        await until(pilot, lambda: eng.repo.get_task(ts[0].id).state.is_terminal)
        app.controller.rerun(eng.repo.get_task(ts[0].id))
        await until(pilot, lambda: len([t for t in eng.history() if t.service_id == "oa_download"]) == 2)
        new = [t for t in eng.history() if t.service_id == "oa_download" and t.id != ts[0].id][0]
        await until(pilot, lambda: eng.repo.get_task(new.id).state.is_terminal)
        new = eng.repo.get_task(new.id)
        assert new.params["ticket_id"] == row["id"] and new.state == TaskState.DONE


async def test_rerun_dry_record_stays_dry(app):
    async with app.run_test(size=SIZE) as pilot:
        eng = app.engine
        t = eng.submit(app.config.find_item("3.1"), {}, dry_run=True)
        await until(pilot, lambda: eng.repo.get_task(t.id).state.is_terminal)
        assert not app.dry_run
        app.controller.rerun(eng.repo.get_task(t.id))
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)  # 會先提示這次也是試跑
        await pilot.press("y")
        await until(pilot, lambda: len(eng.history()) == 2 and all(r.state.is_terminal for r in eng.history()))
        assert all(r.dry_run for r in eng.history())


async def test_rerun_refuses_when_service_rebound(app):
    async with app.run_test(size=SIZE) as pilot:
        eng = app.engine
        t = eng.submit(app.config.find_item("3.1"), {})
        await until(pilot, lambda: eng.repo.get_task(t.id).state.is_terminal)
        old = eng.repo.get_task(t.id)
        old.service_id = "slow_job"  # 模擬：選單 3.1 已改綁別的服務
        app.controller.rerun(old)
        await pilot.pause()
        assert len(eng.history()) == 1
