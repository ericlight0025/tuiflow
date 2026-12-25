"""用 Textual Pilot 實際按鍵操作 TUI。"""
import asyncio
import time

import pytest
from textual.widgets import DataTable, Input

from tuiflow.app import TuiflowApp
from tuiflow.tasks.engine import Engine
from tuiflow.tasks.models import TaskState
from tuiflow.views.confirm_screen import ConfirmScreen
from tuiflow.views.form_screen import FormScreen
from tuiflow.views.history_screen import DetailScreen, HistoryScreen
from tuiflow.views.menu_screen import MenuScreen

SIZE = (130, 40)


async def until(pilot, cond, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        await pilot.pause(0.05)
    raise AssertionError("timeout")


@pytest.fixture
def app(config, repo):
    eng = Engine(config, repo)
    return TuiflowApp(config, eng, eng.recover())


def all_rows(engine):
    return engine.history(200)


async def test_menu_navigation_and_form(app):
    async with app.run_test(size=SIZE) as pilot:
        assert isinstance(app.screen, MenuScreen)
        await pilot.press("1")
        assert isinstance(app.screen, MenuScreen) and app.screen.crumbs == ["我的工作台", "查詢"]
        await pilot.press("0")
        assert app.screen.crumbs == ["我的工作台"]
        await pilot.press("1", "1")
        assert isinstance(app.screen, FormScreen)
        await pilot.press(*"bad", "enter")  # 格式不符
        assert isinstance(app.screen, FormScreen)
        inp = app.screen.query_one("#f_order_no", Input)
        inp.value = "AB12345678"
        await pilot.press("ctrl+s")
        assert isinstance(app.screen, MenuScreen)
        await until(pilot, lambda: any(r.state == TaskState.DONE for r in all_rows(app.engine))
                    and app.last_result)  # 先寫入資料庫，畫面晚一點才收到
        assert app.last_result[1]
        await pilot.press("escape")
        assert app.screen.crumbs == ["我的工作台"]


async def test_batch_with_shortcut_and_confirm(app):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("f5")  # 每日例行
        assert isinstance(app.screen, FormScreen)
        await pilot.press("enter")  # 日期預設 today，最後一欄 Enter 送出
        assert isinstance(app.screen, ConfirmScreen)
        await pilot.press("y")
        await until(pilot, lambda: any(r.state == TaskState.DONE and r.label == "每日例行"
                                       for r in all_rows(app.engine)) and app.last_result)
        assert "全部 3 步完成" in app.last_result[0]


async def test_twenty_queued_from_ui(app):
    async with app.run_test(size=SIZE) as pilot:
        peak = [0]
        app.engine.bus.subscribe("task.updated", lambda p: peak.__setitem__(0, max(peak[0], app.engine.queued)))
        await pilot.press("3", "6")  # 進「測試工具」，一次排 20 個
        await pilot.press("1", "1", "1")  # 再按 3 次快任務
        await pilot.press("4", "5")  # 兩個批次
        assert peak[0] >= 15
        await until(pilot, lambda: app.engine.queued == 0 and app.engine.current is None
                    and all(r.state.is_terminal for r in all_rows(app.engine)), timeout=60)
        rows = all_rows(app.engine)
        singles = [r for r in rows if getattr(r, "service_id", None) == "quick_job"]
        assert len(singles) == 23 and all(r.state == TaskState.DONE for r in singles)
        states = {r.label: r.state for r in rows if hasattr(r, "steps")}
        assert states["批次：第 2 步失敗"] == TaskState.FAILED
        assert states["批次：10 步"] == TaskState.DONE


async def test_duplicate_batch_blocked_in_ui(app):
    app.config.services["quick_job"].config["delay_sec"] = 0.2  # 讓 10 步批次跑久一點
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("3", "5", "5")
        await pilot.pause(0.2)
        batches = [r for r in all_rows(app.engine) if r.label == "批次：10 步"]
        assert len(batches) == 1


async def test_cancel_key(app):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("3", "2")
        await until(pilot, lambda: app.engine.current is not None)
        await pilot.press("c")
        await until(pilot, lambda: all_rows(app.engine)[0].state == TaskState.CANCELLED and app.last_result)
        assert not app.last_result[1]


async def test_history_screen(app):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("3", "1")
        await pilot.press("3", "1")  # 已在子選單，按 3 進「失敗任務」再 1
        await pilot.press("0", "4")  # 返回「測試工具」，跑會失敗的批次
        await until(pilot, lambda: app.engine.queued == 0 and app.engine.current is None
                    and len(all_rows(app.engine)) == 3 and all(r.state.is_terminal for r in all_rows(app.engine)))
        await pilot.press("h")
        assert isinstance(app.screen, HistoryScreen)
        table = app.screen.query_one(DataTable)
        assert table.row_count == 3
        await pilot.press("enter")  # 最上面是批次 → 展開
        await pilot.pause()
        assert table.row_count == 5
        await pilot.press("down", "enter")  # 第 1 步 → 詳情
        assert isinstance(app.screen, DetailScreen)
        await pilot.press("escape")
        await pilot.press("f")  # 只看失敗
        await pilot.pause()
        assert app.screen.only_failed and table.row_count >= 2
        await pilot.press("f", "slash", *"快任務", "enter")
        await pilot.pause()
        assert table.row_count == 1
        await pilot.press("r")  # 重跑
        await until(pilot, lambda: len([r for r in all_rows(app.engine) if r.label == "快任務（按多次可排很多個）"]) == 2)
        await pilot.press("escape", "escape")
        assert isinstance(app.screen, MenuScreen)


async def test_secret_form_and_rerun_asks_again(app):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("1", "3")
        assert isinstance(app.screen, FormScreen)
        app.screen.query_one("#f_user", Input).value = "eric"
        app.screen.query_one("#f_password", Input).value = "p@ss"
        await pilot.press("ctrl+s")
        await until(pilot, lambda: all_rows(app.engine) and all_rows(app.engine)[0].state == TaskState.DONE)
        t = all_rows(app.engine)[0]
        assert "password" not in t.params
        app.controller.rerun(t)
        await pilot.pause()
        assert isinstance(app.screen, FormScreen)
        assert app.screen.query_one("#f_user", Input).value == "eric"
        assert app.screen.query_one("#f_password", Input).value == ""


async def test_brackets_not_eaten_as_markup(app):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("1", "1", *"ab1", "enter")
        err = app.screen.query_one("#e_order_no")
        assert "[A-Z]" in str(err.render())
