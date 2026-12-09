"""設定頁改快速鍵（全域鍵、直達鍵、工單動作鍵）、錄鍵、主題切換與預覽。"""
from textual.widgets import Input, Select

from tuiflow.views.history_screen import HistoryScreen
from tuiflow.views.key_capture import KeyCaptureScreen
from tuiflow.views.settings_screen import SettingsScreen, wid
from tests.test_features_ui import SIZE, make_app, until  # noqa: F401
from tests.test_features_ui import app  # noqa: F401  fixture


async def test_edit_global_key_and_shortcut(app, cfg_dir):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("s")
        scr = app.screen
        scr.query_one("#k_history", Input).value = "y"
        scr.query_one("#sc0_key", Input).value = "f3"
        await pilot.press("ctrl+s")
        await pilot.pause()
        text = (cfg_dir / "keys.yaml").read_text(encoding="utf-8")
        assert "history: y" in text and "# 開執行歷史" in text  # 註解保留
        assert "key: f3" in text and "key: f1" not in text
        assert app.config.keys.global_keys["history"] == ("y",)
        await pilot.press("escape")
        await pilot.press("escape")
        await pilot.press("y")
        await pilot.pause()
        assert isinstance(app.screen, HistoryScreen)


async def test_add_and_delete_shortcut(app, cfg_dir):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("s")
        scr = app.screen
        n = len(app.config.keys.shortcuts)
        scr.query_one("#sc-add").press()
        await until(pilot, lambda: len(scr.query(".sc-row")) == n + 1 and scr.query(".sc-row").last().query(Select))
        await pilot.pause()
        new = scr.query(".sc-row").last()
        i = new.id[2:]
        scr.query_one(f"#sc{i}_key", Input).value = "f8"
        scr.query_one(f"#sc{i}_run", Select).value = "3.7"
        scr.query_one("#sc0").remove()
        await pilot.pause()
        await pilot.press("ctrl+s")
        await pilot.pause()
        keys = [s.key for s in app.config.keys.shortcuts]
        assert "f8" in keys and "f1" not in keys and len(keys) == n
        assert app.config.find_item("3.7") is not None


async def test_conflicting_key_rejected(app, cfg_dir):
    before = (cfg_dir / "keys.yaml").read_text(encoding="utf-8")
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("s")
        scr = app.screen
        scr.query_one("#k_history", Input).value = "c"  # 和取消重複
        scr.query_one("#ak_0", Input).value = "AB"
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert "重複" in str(scr.query_one("#k_cancel_err").render()) + str(scr.query_one("#k_history_err").render())
        assert "小寫" in str(scr.query_one("#ak_0_err").render())
    assert (cfg_dir / "keys.yaml").read_text(encoding="utf-8") == before


async def test_action_key_change(app, cfg_dir):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("s")
        app.screen.query_one("#ak_1", Input).value = "g"
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert app.config.home_panel.actions[1].key == "g"
        assert "key: g" in (cfg_dir / "menu.yaml").read_text(encoding="utf-8")


async def test_key_capture(app):
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("s")
        scr = app.screen
        scr._capture("k_history", "執行歷史")
        await pilot.pause()
        assert isinstance(app.screen, KeyCaptureScreen)
        await pilot.press("f9")
        await pilot.pause()
        assert scr.query_one("#k_history", Input).value == "f9"
        scr._capture("k_history", "執行歷史")
        await pilot.pause()
        await pilot.press("backspace")
        await pilot.pause()
        assert app.screen is scr and scr.query_one("#k_history", Input).value == "f9"


async def test_theme_cycle_and_preview(app, cfg_dir):
    async with app.run_test(size=SIZE) as pilot:
        assert app.theme == "textual-dark"
        await pilot.press("t")
        await pilot.pause()
        assert app.theme == "textual-light"
        assert "theme: textual-light" in (cfg_dir / "settings.yaml").read_text(encoding="utf-8")
        await pilot.press("s")
        assert isinstance(app.screen, SettingsScreen)
        app.screen.query_one(f"#{wid('theme')}", Select).value = "nord"
        await pilot.pause()
        assert app.theme == "nord"  # 即時預覽
        await pilot.press("escape")  # 沒存 → 還原
        await pilot.pause()
        assert app.theme == "textual-light"
        await pilot.press("s")
        app.screen.query_one(f"#{wid('theme')}", Select).value = "dracula"
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert app.theme == "dracula" and app.config.settings["theme"] == "dracula"
