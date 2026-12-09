"""多層數字選單：數字鍵選項目，0 / Esc 返回，上方顯示麵包屑。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Footer, Header, OptionList, Static
from textual.widgets.option_list import Option

from tuiflow.controller.keymap import icon, resolve
from tuiflow.storage.config_loader import MenuItem
from tuiflow.views.status_bar import QueuePanel, StatusBar
from tuiflow.views.ticket_panel import TicketPanel

if TYPE_CHECKING:
    from tuiflow.app import TuiflowApp


class MenuScreen(Screen):
    DEFAULT_CSS = """
    MenuScreen #crumbs { height: 1; padding: 0 2; background: $boost; color: $text-muted; }
    MenuScreen #main { height: 1fr; }
    MenuScreen #left { width: 1fr; padding: 1 2; }
    MenuScreen #menu { height: auto; max-height: 100%; border: round $primary; padding: 0 1; }
    MenuScreen #hint { color: $text-muted; margin-top: 1; }
    MenuScreen.-narrow QueuePanel { display: none; }
    MenuScreen.-narrow #left { padding: 0 1; }
    MenuScreen.-short #hint { display: none; }
    MenuScreen.-short #crumbs { display: none; }
    MenuScreen.-short TicketPanel #tp-hint { display: none; }
    MenuScreen.-short TicketPanel { margin-top: 0; }
    """

    def __init__(self, items: list[MenuItem], crumbs: list[str]) -> None:
        super().__init__()
        self.items = items
        self.crumbs = crumbs

    @property
    def tapp(self) -> "TuiflowApp":
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static(Text(" › ".join(self.crumbs)), id="crumbs")
        with Horizontal(id="main"):
            with Vertical(id="left"):
                yield OptionList(*[self._option(i) for i in self.items], id="menu")
                if self.is_root and self.tapp.config.home_panel:
                    yield TicketPanel()
                yield Static(self._hint(), id="hint")
            yield QueuePanel()
        yield StatusBar()
        yield Footer()

    @property
    def is_root(self) -> bool:
        return len(self.crumbs) == 1

    def on_mount(self) -> None:
        self.query_one("#menu", OptionList).focus()
        self._layout(self.app.size.width, self.app.size.height)

    def on_resize(self, event: events.Resize) -> None:
        self._layout(event.size.width, event.size.height)

    def _layout(self, w: int, h: int) -> None:
        """小視窗（例如螢幕 1/3、大字體）：收起右側面板與提示文字，佇列狀態看底部狀態列。"""
        self.set_class(w < 100, "-narrow")
        self.set_class(h < 30, "-short")

    def _option(self, item: MenuItem) -> Option:
        t = Text()
        t.append(f" {item.key} ", "bold reverse")
        t.append(f" {icon(item):<2} ", "bold " + {"batch": "magenta", "submenu": "cyan", "view": "yellow"}.get(item.type, "green"))
        t.append(item.label)
        sc = next((s.key for s in self.tapp.config.keys.shortcuts if s.run == item.path), None)
        if sc:
            t.append(f"  [{sc}]", "dim italic")
        return Option(t, id=item.key)

    def _hint(self) -> Text:
        keys = self.tapp.config.keys
        t = Text()
        t.append("數字鍵", "bold")
        t.append(" 選擇  ")
        t.append("0" if len(self.crumbs) > 1 else "", "bold")
        t.append(" 返回  " if len(self.crumbs) > 1 else "")
        t.append("▶ 執行  ▶▶ 批次  › 子選單  ≡ 畫面", "dim")
        if keys.shortcuts:
            t.append("\n直達鍵：", "dim")
            t.append("  ".join(f"{s.key} {s.label}" for s in keys.shortcuts), "dim")
        return t

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        item = resolve(self.items, event.option.id or "")
        if item:
            self.tapp.controller.activate(item, self.crumbs)

    def on_key(self, event: events.Key) -> None:
        if event.character and event.character.isdigit():
            event.stop()
            if event.character == "0":
                self.go_back()
                return
            item = resolve(self.items, event.character)
            if item:
                self.query_one("#menu", OptionList).highlighted = self.items.index(item)
                self.tapp.controller.activate(item, self.crumbs)
            else:
                self.app.bell()

    def go_back(self) -> None:
        if len(self.app.screen_stack) > 2:  # 預設 screen + 主選單
            self.app.pop_screen()
