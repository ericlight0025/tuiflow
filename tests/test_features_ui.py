"""設定頁、排程畫面、熱重載、篩選、快取、試跑、動作前重抓比對（TUI 操作）。"""
import os
import time
from pathlib import Path

import pytest
from textual.widgets import DataTable, Input, Switch

from tuiflow.app import TuiflowApp
from tuiflow.storage.repository import Repository
from tuiflow.tasks.engine import Engine
from tuiflow.tasks.models import TaskState
from tuiflow.views.confirm_screen import ConfirmScreen
from tuiflow.views.history_screen import HistoryScreen
from tuiflow.views.menu_screen import MenuScreen
from tuiflow.views.schedule_screen import ScheduleScreen
from tuiflow.views.settings_screen import SettingsScreen, wid
from tuiflow.views.ticket_panel import TicketPanel

SIZE = (150, 48)


async def until(pilot, cond, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        await pilot.pause(0.05)
    raise AssertionError("timeout")


def make_app(config, repo):
    eng = Engine(config, repo)
    return TuiflowApp(config, eng, eng.recover())


@pytest.fixture
def app(config, repo):
    return make_app(config, repo)


def panel(app) -> TicketPanel:
    return app.screen_stack[1].query_one(TicketPanel)


async def test_failed_save_keeps_app_running_and_files_unchanged(app, cfg_dir, monkeypatch):
    """磁碟滿時存設定、切換主題：說明原因，程式繼續跑，設定檔不變。"""
    from tuiflow.storage import settings_writer
    before = {p.name: p.read_bytes() for p in cfg_dir.iterdir()}
    real, left = os.replace, [1]

    def full_after_first(source, target):  # settings.yaml 寫得進去，接著的 keys.yaml 寫不進去
        if left:
            left.pop()
            return real(source, target)
        if str(target).endswith("keys.yaml"):
            raise OSError(28, "磁碟已滿")
        return real(source, target)

    async with app.run_test(size=SIZE) as pilot:
        monkeypatch.setattr(settings_writer.os, "replace", full_after_first)
        assert app.save_settings({"retry.times": 4}, global_keys={"history": ["h"]}) is False
        await pilot.pause()
        assert {p.name: p.read_bytes() for p in cfg_dir.iterdir()} == before  # 先寫進去的 settings.yaml 也還原
        assert any("設定存檔失敗" in n.message for n in app._notifications)

        def always_full(*_args):
            raise OSError(28, "磁碟已滿")
        monkeypatch.setattr(settings_writer.os, "replace", always_full)
        app.action_cycle_theme()
        await pilot.pause()
        assert app.is_running and any("沒有存檔" in n.message for n in app._notifications)
    assert {p.name: p.read_bytes() for p in cfg_dir.iterdir()} == before


async def test_settings_screen_save(app, cfg_dir):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("s")
        assert isinstance(app.screen, SettingsScreen)
        app.screen.query_one(f"#{wid('retry.times')}", Input).value = "abc"
        await pilot.press("ctrl+s")
        assert "數字" in str(app.screen.query_one(f"#{wid('retry.times')}_err").render())
        app.screen.query_one(f"#{wid('retry.times')}", Input).value = "4"
        app.screen.query_one(f"#{wid('notify.enabled')}", Switch).value = False
        app.screen.query_one("#j0_at", Input).value = "09:15"
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert app.config.settings["retry"]["times"] == 4
        assert app.config.settings["notify"]["enabled"] is False
        assert app.engine.config.settings["schedule"]["jobs"][0]["at"] == "09:15"
        text = (cfg_dir / "settings.yaml").read_text(encoding="utf-8")
        assert "times: 4" in text and "# 失敗後最多再試幾次" in text
        assert isinstance(app.screen, SettingsScreen)


async def test_settings_bad_job_time(app):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("s")
        app.screen.query_one("#j0_at", Input).value = "8點"
        await pilot.press("ctrl+s")
        assert "HH:MM" in str(app.screen.query_one("#j0_err").render())
        assert app.config.settings["schedule"]["jobs"][0]["at"] == "08:30"


async def test_schedule_screen_toggle_and_run_now(app):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("8")
        assert isinstance(app.screen, ScheduleScreen)
        assert app.screen.query_one(DataTable).row_count == 2
        await pilot.press("space")
        await pilot.pause()
        assert isinstance(app.screen, ScheduleScreen)
        assert app.engine.scheduler.jobs[0]["enabled"] is False
        await pilot.press("enter")  # 立即執行
        await until(pilot, lambda: any(r.service_id == "noop" and r.state == TaskState.DONE
                                       for r in app.engine.history()))


async def test_hot_reload_on_file_change(app, cfg_dir):
    async with app.run_test(size=SIZE) as pilot:
        p = cfg_dir / "menu.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace("title: 我的工作台", "title: 新工作台"), encoding="utf-8")
        app._check_config_changed()  # 等同自動偵測
        await pilot.pause()
        assert app.config.title == "新工作台"
        assert isinstance(app.screen, MenuScreen) and app.screen.crumbs == ["新工作台"]
        # 寫壞：保留舊設定
        p.write_text("items: [", encoding="utf-8")
        assert app.reload_config() is False
        assert app.config.title == "新工作台"


async def test_reload_rebinds_keys(app, cfg_dir):
    async with app.run_test(size=SIZE) as pilot:
        p = cfg_dir / "keys.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace("history: h ", "history: y "), encoding="utf-8")
        await pilot.press("ctrl+l")
        await pilot.pause()
        await pilot.press("h")
        assert not isinstance(app.screen, HistoryScreen)
        await pilot.press("y")
        assert isinstance(app.screen, HistoryScreen)


async def test_ticket_filter_remembered(config, repo, tmp_path):
    app = make_app(config, repo)
    async with app.run_test(size=SIZE) as pilot:
        p = panel(app)
        await until(pilot, lambda: p.rows and not p.loading)
        await pilot.press("tab", "slash", *"退回", "enter")
        n = sum(r["status"] == "退回" for r in p.rows)
        assert len(p.visible_rows()) == n and p.query_one(DataTable).row_count == n
        await pilot.press("asterisk")
        assert len(p.selected) == n  # 全選只選看得到的
    import threading
    gate = threading.Event()
    inst = config.services["oa_tickets"].instance
    orig = inst.run
    inst.run = lambda task, ctx: (gate.wait(5), orig(task, ctx))[1]  # 卡住 API，確認畫面先顯示快取
    app2 = make_app(config, Repository(repo.db_path))
    async with app2.run_test(size=SIZE) as pilot:
        p2 = panel(app2)
        assert p2.filter_text == "退回"
        assert p2.stale and p2.rows and p2.loading  # 啟動先顯示快取，API 還在跑
        gate.set()
        await until(pilot, lambda: not p2.stale)


async def test_action_revalidates_stale_list(config, repo):
    from services.mock import oa
    app = make_app(config, repo)
    async with app.run_test(size=SIZE) as pilot:
        p = panel(app)
        await until(pilot, lambda: p.rows and not p.loading)
        rows = [r for r in p.rows if r["status"] == "待簽核"][:3]
        oa.set_status(rows[0]["id"], "已完成")  # 別人處理掉了
        oa.set_status(rows[1]["id"], "退回")  # 別人退回了
        p.fetched_at = None  # 模擬超過 TTL
        p.selected = {r["id"] for r in rows}
        await pilot.press("tab", "d")
        await until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
        msg = app.screen.message
        assert f"{rows[0]['id']} 已不在清單" in msg and f"{rows[1]['id']} 狀態 待簽核 → 退回" in msg
        await pilot.press("y")
        await until(pilot, lambda: len(app.engine.history()) == 2 and all(
            r.state.is_terminal for r in app.engine.history()))


async def test_dry_run_toggle_and_confirm_dry(app):
    from services.mock import oa
    async with app.run_test(size=SIZE) as pilot:
        p = panel(app)
        await until(pilot, lambda: p.rows and not p.loading)
        ok = next(r for r in p.rows if r["status"] == "待簽核")
        idx = p.rows.index(ok)
        await pilot.press("tab", *(["down"] * idx), "a")
        assert isinstance(app.screen, ConfirmScreen)
        await pilot.press("d")  # 先試跑
        await until(pilot, lambda: app.engine.history() and app.engine.history()[0].state.is_terminal)
        t = app.engine.history()[0]
        assert t.dry_run and t.state == TaskState.DONE and oa.current(ok["id"]) is not None
        await pilot.press("ctrl+d")
        assert app.dry_run
        await pilot.press("3", "1")
        await until(pilot, lambda: app.engine.history()[0].label.startswith("[試跑]")
                    and app.engine.history()[0].service_id == "quick_job")


async def test_confirm_buttons_not_clipped(app):
    """確認框多了「先試跑」三個按鈕時，視窗要夠寬，「是 (Y)」不能被切掉。"""
    from textual.widgets import Button
    async with app.run_test(size=(100, 30)) as pilot:
        p = panel(app)
        await until(pilot, lambda: p.rows and not p.loading)
        await pilot.press("tab", "a")
        await until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
        await pilot.pause()
        box = app.screen.query_one("#dialog").content_region
        buttons = list(app.screen.query(Button))
        assert [b.id for b in buttons] == ["no", "dry", "yes"]
        for b in buttons:
            r = b.region
            assert box.x <= r.x and r.right <= box.right, (b.id, r, box)


async def test_history_export_key(app, config):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("3", "1")
        await until(pilot, lambda: app.engine.history() and app.engine.history()[0].state.is_terminal)
        await pilot.press("h", "x")
        await pilot.pause()
        path = app.screen.last_export
        assert path.exists() and path.suffix == ".xlsx"
        assert Path(config.settings["export"]["dir"]) == path.parent


async def test_small_window_layout(app):
    from tuiflow.views.status_bar import QueuePanel
    async with app.run_test(size=(62, 20)) as pilot:
        scr = app.screen
        assert scr.has_class("-narrow") and scr.has_class("-short")
        assert not scr.query_one(QueuePanel).display
        await pilot.press("1", "1")  # 小視窗也能開表單
        from tuiflow.views.form_screen import FormScreen
        assert isinstance(app.screen, FormScreen)


def test_window_geometry_and_fragment(tmp_path, monkeypatch):
    import json
    from tuiflow import launcher
    cols, rows, x, y = launcher.geometry(1920, 1080, 33, 33, 12)
    assert 60 <= cols <= 90 and rows >= 20 and x > 0 and y > 0
    assert launcher.geometry(1920, 1080, 33, 33, 30)[:2] == (60, 20)  # 最小值
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    p, changed = launcher.write_fragment(tmp_path / "proj", "Cascadia Mono", 18)
    assert changed and json.loads(p.read_text(encoding="utf-8"))["profiles"][0]["font"]["size"] == 18
    assert launcher.write_fragment(tmp_path / "proj", "Cascadia Mono", 18)[1] is False
    monkeypatch.setattr(launcher.shutil, "which", lambda name: None)  # 電腦有裝 Windows Terminal 時不要真的開視窗
    assert launcher.launch(tmp_path, {}) in ("不是 Windows", "找不到 Windows Terminal（wt.exe）")
