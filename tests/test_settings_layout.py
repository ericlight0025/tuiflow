"""Mac 風格設定頁：左側分類切換、搜尋、未儲存提示、錯誤跳到對應分類、還原、窄視窗。"""
from textual.widgets import Button, ContentSwitcher, Input, OptionList, Select, Static, Switch

from tuiflow.settings_schema import SCHEMA
from tuiflow.views.settings_screen import CATEGORIES, SettingsScreen, all_categories, wid
from tests.test_features_ui import SIZE, until
from tests.test_features_ui import app  # noqa: F401  fixture


def pane(scr) -> str:
    return scr.query_one(ContentSwitcher).current or ""


def nav_ids(scr) -> list[str | None]:
    nav = scr.query_one("#nav", OptionList)
    return [nav.get_option_at_index(i).id for i in range(nav.option_count)]


def text(w) -> str:
    return str(w.render())


def in_pane(w, key: str) -> bool:
    return any(getattr(a, "id", None) == f"pane-{key}" for a in w.ancestors)


async def open_settings(app, pilot) -> SettingsScreen:
    await pilot.press("s")
    await until(pilot, lambda: isinstance(app.screen, SettingsScreen) and app.screen._ready)
    return app.screen


def test_every_section_has_a_category():
    """SCHEMA 的每個分組都放進了側欄分類（分類名稱打錯會掉到「其他」）。"""
    mapped = {c for cat in CATEGORIES for c in cat.cards if not c.startswith("@")}
    missing = {s.section for s in SCHEMA} - mapped
    assert not missing, f"新的設定分組要加進 settings_screen.CATEGORIES：{missing}"
    assert [c.key for c in all_categories()] == [c.key for c in CATEGORIES]


async def test_every_setting_shown_once(app):
    """換版面沒有漏掉或重複任何欄位。"""
    async with app.run_test(size=SIZE) as pilot:
        scr = await open_settings(app, pilot)
        for s in SCHEMA:
            found = scr.query(f"#{wid(s.path)}")
            assert len(found) == 1, s.path
            assert sum(in_pane(found.first(), c.key) for c in CATEGORIES) == 1, s.path


async def test_open_has_no_pending_changes(app):
    """剛打開不能有假變更（每個欄位的顯示值都要能原樣存回），也不能動到目前主題。"""
    async with app.run_test(size=SIZE) as pilot:
        app.theme = "nord"
        scr = await open_settings(app, pilot)
        assert scr.pending_count() == 0
        assert "都已儲存" in text(scr.query_one("#dirty"))
        assert app.theme == "nord"


async def test_sidebar_switches_pane_and_is_remembered(app):
    async with app.run_test(size=SIZE) as pilot:
        scr = await open_settings(app, pilot)
        assert pane(scr) == "pane-general" and scr.focused is scr.query_one("#nav")
        await pilot.press("down")
        await pilot.pause()
        assert pane(scr) == "pane-appearance" and "外觀" in text(scr.query_one("#pane-title"))
        await pilot.press("down", "down", "down")
        await pilot.pause()
        assert pane(scr) == "pane-schedule"
        await pilot.press("enter")  # 進右邊第一個欄位
        await pilot.pause()
        assert scr.focused is not None and in_pane(scr.focused, "schedule")
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, SettingsScreen)
        scr = await open_settings(app, pilot)  # 重開回到上次的分類
        assert pane(scr) == "pane-schedule"
        nav = scr.query_one("#nav", OptionList)
        assert nav.get_option_at_index(nav.highlighted).id == "schedule"


async def test_search_filters_categories_and_marks_rows(app):
    async with app.run_test(size=SIZE) as pilot:
        scr = await open_settings(app, pilot)
        await pilot.press("ctrl+f")
        assert scr.focused is scr.query_one("#search")
        scr.query_one("#search", Input).value = "重試"
        await pilot.pause()
        assert nav_ids(scr) == ["run"] and pane(scr) == "pane-run"
        assert scr.query_one(f"#row-{wid('retry.times')}").has_class("-match")
        assert not scr.query_one(f"#row-{wid('history.page_size')}").has_class("-match")
        await pilot.press("enter")  # 跳到第一個符合的欄位
        await pilot.pause()
        assert scr.focused.id == wid("retry.times")

        scr.query_one("#search", Input).value = "快速鍵"  # 分類名稱也能搜
        await pilot.pause()
        assert nav_ids(scr) == ["keys"]
        scr.query_one("#search", Input).value = "zzz找不到"
        await pilot.pause()
        assert nav_ids(scr) == [None]  # 「沒有符合的設定」

        scr.query_one("#search", Input).focus()
        await pilot.press("escape")  # Esc 先清搜尋，不離開設定頁
        await pilot.pause()
        assert app.screen is scr and scr.query_one("#search", Input).value == ""
        assert nav_ids(scr) == [c.key for c in CATEGORIES]
        assert not scr.query(".row.-match")


async def test_dirty_indicator_counts_changes(app):
    async with app.run_test(size=SIZE) as pilot:
        scr = await open_settings(app, pilot)
        dirty = scr.query_one("#dirty", Static)
        scr.query_one(f"#{wid('retry.times')}", Input).value = "5"
        scr.query_one(f"#{wid('notify.enabled')}", Switch).toggle()
        await pilot.pause()
        assert "2 項變更" in text(dirty) and dirty.has_class("-dirty")
        scr.query_one(f"#{wid('retry.times')}", Input).value = str(app.config.settings["retry"]["times"])
        scr.query_one("#k_history", Input).value = "y"
        await pilot.pause()
        assert "2 項變更" in text(dirty)  # 改回原值的不算，快速鍵也算
        scr.query_one("#k_history", Input).value = ", ".join(app.config.keys.global_keys["history"])
        scr.query_one(f"#{wid('notify.enabled')}", Switch).toggle()
        await pilot.pause()
        assert "都已儲存" in text(dirty) and not dirty.has_class("-dirty")


async def test_save_error_jumps_to_its_category(app):
    async with app.run_test(size=SIZE) as pilot:
        scr = await open_settings(app, pilot)
        assert pane(scr) == "pane-general"
        scr.query_one(f"#{wid('retry.times')}", Input).value = "abc"
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert pane(scr) == "pane-run" and scr.focused.id == wid("retry.times")
        assert scr.query_one(f"#{wid('retry.times')}_err").has_class("-show")
        scr.query_one(f"#{wid('retry.times')}", Input).value = "3"
        scr.query_one("#j0_at", Input).value = "8點"
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert pane(scr) == "pane-schedule" and in_pane(scr.focused, "schedule")
        assert not scr.query_one(f"#{wid('retry.times')}_err").has_class("-show")
        assert "HH:MM" in text(scr.query_one("#j0_err"))
        assert app.config.settings["retry"]["times"] != 3  # 有錯就整批不存


async def test_revert_discards_changes(app, cfg_dir):
    before = (cfg_dir / "settings.yaml").read_text(encoding="utf-8")
    async with app.run_test(size=SIZE) as pilot:
        scr = await open_settings(app, pilot)
        scr.query_one(f"#{wid('retry.times')}", Input).value = "7"
        scr.query_one(f"#{wid('theme')}", Select).value = "nord"
        await pilot.pause()
        assert app.theme == "nord"  # 預覽
        scr.query_one("#revert", Button).press()
        await until(pilot, lambda: isinstance(app.screen, SettingsScreen) and app.screen is not scr
                    and app.screen._ready)
        fresh = app.screen
        assert fresh.query_one(f"#{wid('retry.times')}", Input).value == str(app.config.settings["retry"]["times"])
        assert app.theme == "textual-dark"
    assert (cfg_dir / "settings.yaml").read_text(encoding="utf-8") == before


async def test_narrow_layout(app):
    async with app.run_test(size=(80, 26)) as pilot:
        scr = await open_settings(app, pilot)
        await pilot.pause()
        assert scr.has_class("-narrow") and scr.query_one("#sidebar").outer_size.width == 20
        await pilot.resize_terminal(*SIZE)
        await pilot.pause()
        assert not scr.has_class("-narrow") and scr.query_one("#sidebar").outer_size.width == 24
