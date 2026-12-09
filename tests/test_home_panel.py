"""主畫面 OA 工單清單：取清單、多選、自動過流程、下載文件（全部 mock）。"""
import time
from pathlib import Path

import pytest
from textual.widgets import DataTable, Input

from tests.conftest import wait_until
from tuiflow.app import TuiflowApp
from tuiflow.errors import ConfigError
from tuiflow.storage.config_loader import load_config
from tuiflow.tasks.engine import Engine
from tuiflow.tasks.models import Failure, Success, TaskState
from tuiflow.views.confirm_screen import ConfirmScreen
from tuiflow.views.form_screen import FormScreen
from tuiflow.views.ticket_panel import TicketPanel

SIZE = (140, 44)


# ---------- 設定與 Engine.fetch ----------

def test_home_panel_config(config):
    hp = config.home_panel
    assert hp.service == "oa_tickets" and hp.on_select_run == "1.1"
    assert [a.key for a in hp.actions] == ["a", "d"]
    assert config.find_item("home.a").service == "oa_approve"
    assert Path(config.settings["download_dir"]).is_absolute()


def _break(cfg_dir, old, new, file="menu.yaml"):
    p = cfg_dir / file
    p.write_text(p.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")


@pytest.mark.parametrize("old,new,path", [
    ("    - key: d\n", "    - key: r\n", "home_panel.actions[1].key"),  # 撞到全域 refresh
    ("    - key: d\n", "    - key: a\n", "home_panel.actions[1].key"),
    ('    run: "1.1"\n    params: { order_no', '    run: "8.8"\n    params: { order_no', "home_panel.on_select.run"),
    ("  service: oa_tickets", "  service: nope", "home_panel.service"),
])
def test_home_panel_errors(cfg_dir, old, new, path):
    _break(cfg_dir, old, new)
    with pytest.raises(ConfigError) as e:
        load_config(cfg_dir)
    assert e.value.path == path


def test_fetch_does_not_touch_queue_or_history(engine):
    r = engine.fetch("oa_tickets", {"status": "all"})
    assert isinstance(r, Success) and len(r.data["items"]) == 12
    assert engine.history() == [] and engine.queued == 0
    assert isinstance(engine.fetch("fail_job", {"mode": "exception"}), Failure)


def test_approve_and_download_through_queue(engine, config):
    items = engine.fetch("oa_tickets").data["items"]
    ok = next(t for t in items if t["status"] != "退回")
    bad = next(t for t in items if t["status"] == "退回")
    ta = engine.submit(config.find_item("home.a"), ok)
    tb = engine.submit(config.find_item("home.a"), bad)
    td = engine.submit(config.find_item("home.d"), ok)
    wait_until(lambda: all(engine.repo.get_task(t.id).state.is_terminal for t in (ta, tb, td)))
    assert engine.repo.get_task(ta.id).state == TaskState.DONE
    assert "退回" in engine.repo.get_task(tb.id).reason
    path = Path(engine.repo.get_task(td.id).result_data["path"])
    assert path.exists() and ok["id"] in path.name
    left = {t["id"] for t in engine.fetch("oa_tickets").data["items"]}
    assert ok["id"] not in left and bad["id"] in left


# ---------- TUI ----------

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


def panel(app) -> TicketPanel:
    return app.screen_stack[1].query_one(TicketPanel)


async def test_panel_loads_on_start(app):
    async with app.run_test(size=SIZE) as pilot:
        p = panel(app)
        await until(pilot, lambda: p.rows)
        assert p.query_one(DataTable).row_count == 12
        assert app.engine.history() == []  # 取清單不寫歷史
        await pilot.press("3")  # 子選單沒有清單
        assert not app.screen.query(TicketPanel)


async def test_select_multiple_and_download(app):
    async with app.run_test(size=SIZE) as pilot:
        p = panel(app)
        await until(pilot, lambda: p.rows)
        await pilot.press("tab")
        assert p.query_one(DataTable).has_focus
        await pilot.press("space", "space", "space")  # 選前三張
        assert len(p.selected) == 3
        await pilot.press("d")
        await until(pilot, lambda: len(app.engine.history()) == 3
                    and all(r.state.is_terminal for r in app.engine.history()))
        files = list(Path(app.config.settings["download_dir"]).rglob("*.txt"))
        assert len(files) == 3
        assert not p.selected


async def test_select_all_and_auto_approve_then_refresh(app):
    async with app.run_test(size=SIZE) as pilot:
        p = panel(app)
        await until(pilot, lambda: p.rows)
        rejected = sum(1 for r in p.rows if r["status"] == "退回")
        await pilot.press("tab", "asterisk")
        assert len(p.selected) == 12
        await pilot.press("a")
        assert isinstance(app.screen, ConfirmScreen)
        await pilot.press("y")
        await until(pilot, lambda: not p.waiting and not p.loading and len(p.rows) == rejected, timeout=30)
        hist = app.engine.history()
        assert len(hist) == 12
        assert sum(1 for r in hist if r.state == TaskState.FAILED) == rejected


async def test_enter_opens_form_with_ticket_id(app):
    async with app.run_test(size=SIZE) as pilot:
        p = panel(app)
        await until(pilot, lambda: p.rows)
        first = p.rows[0]["id"]
        await pilot.press("tab", "enter")
        assert isinstance(app.screen, FormScreen)
        assert app.screen.query_one("#f_order_no", Input).value == first


async def test_refresh_key_and_failure_shown(app):
    async with app.run_test(size=SIZE) as pilot:
        p = panel(app)
        await until(pilot, lambda: p.rows)
        app.config.services["oa_tickets"].config["fail"] = True
        await pilot.press("r")
        await until(pilot, lambda: p.error is not None)
        assert "503" in p.error and len(p.rows) == 12  # 失敗時保留舊清單
        app.config.services["oa_tickets"].config["fail"] = False
        await pilot.press("r")
        await until(pilot, lambda: p.error is None and not p.loading)
