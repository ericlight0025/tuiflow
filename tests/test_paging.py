"""每頁筆數（工單清單、執行歷史）與字體大小設定。"""
from datetime import datetime, timedelta

from textual.widgets import DataTable, Input

from tests.test_features_ui import SIZE, panel, until
from tests.test_features_ui import app  # noqa: F401  fixture
from tuiflow.tasks.models import Task, TaskState
from tuiflow.views.history_screen import HistoryScreen
from tuiflow.views.settings_screen import SettingsScreen, wid


def test_repository_offset(repo):
    ids = []
    for i in range(7):
        t = Task(service_id="quick_job", label=f"t{i}", state=TaskState.DONE,
                 created_at=datetime(2026, 12, 10) + timedelta(seconds=i))
        repo.save_task(t)
        ids.append(t.id)
    page1 = repo.list_history(3)
    page3 = repo.list_history(3, offset=6)
    assert [o.label for o in page1] == ["t6", "t5", "t4"]
    assert [o.label for o in page3] == ["t0"]


async def test_ticket_panel_pages(app):
    app.config.settings["ticket_panel"]["page_size"] = 5
    async with app.run_test(size=SIZE) as pilot:
        p = panel(app)
        await until(pilot, lambda: p.rows and not p.loading)
        total = len(p.rows)
        t = p.query_one(DataTable)
        t.focus()
        assert t.row_count == 5 and p.pages() == -(-total // 5)
        await pilot.press("right_square_bracket")
        assert p.page == 1 and t.row_count == min(5, total - 5)
        await pilot.press("asterisk")  # 全選只選本頁
        assert len(p.selected) == t.row_count
        await pilot.press("left_square_bracket")
        assert p.page == 0
        await pilot.press("left_square_bracket")  # 第一頁再往前不動
        assert p.page == 0


async def test_history_pages(app):
    app.config.settings["history"]["page_size"] = 5
    for i in range(12):
        app.engine.repo.save_task(Task(service_id="quick_job", label=f"h{i}", state=TaskState.DONE,
                                       created_at=datetime(2026, 12, 10) + timedelta(seconds=i)))
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("h")
        scr = app.screen
        assert isinstance(scr, HistoryScreen)
        t = scr.query_one(DataTable)
        assert t.row_count == 5 and scr.has_next
        await pilot.press("right_square_bracket")
        await pilot.press("right_square_bracket")
        assert scr.page == 2 and t.row_count == 2 and not scr.has_next
        await pilot.press("right_square_bracket")
        assert scr.page == 2
        assert "第 3 頁" in str(scr.query_one("#bar").render())


async def test_settings_page_size_and_font(app, cfg_dir, monkeypatch):
    calls = []
    monkeypatch.setattr(type(app), "_update_terminal_font", lambda self: calls.append(1))
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("s")
        assert isinstance(app.screen, SettingsScreen)
        app.screen.query_one(f"#{wid('history.page_size')}", Input).value = "30"
        app.screen.query_one(f"#{wid('ticket_panel.page_size')}", Input).value = "10"
        app.screen.query_one(f"#{wid('window.font_size')}", Input).value = "20"
        await pilot.press("ctrl+s")
        await pilot.pause()
        s = app.config.settings
        assert s["history"]["page_size"] == 30 and s["ticket_panel"]["page_size"] == 10
        assert s["window"]["font_size"] == 20 and calls == [1]
        text = (cfg_dir / "settings.yaml").read_text(encoding="utf-8")
        assert "page_size: 30" in text and "# 一頁最多幾筆" in text
