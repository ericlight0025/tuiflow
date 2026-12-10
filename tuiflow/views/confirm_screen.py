from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll

from tuiflow.views.dialog import apply_dialog_size
from textual.screen import ModalScreen
from textual.widgets import Button, Static


class ConfirmScreen(ModalScreen[bool | str]):
    """回傳 True（是）、False（否），allow_dry 時多一個 "dry"（試跑）。"""

    BINDINGS = [
        Binding("y", "yes", "是"),
        Binding("enter", "yes", "是", show=False),
        Binding("n", "no", "否"),
        Binding("escape", "no", "否", show=False),
        Binding("d", "dry", "試跑", show=False),
    ]
    DEFAULT_CSS = """
    ConfirmScreen { align: center middle; }
    ConfirmScreen #dialog { border: thick $warning; background: $surface; padding: 1 2; }
    ConfirmScreen #msg { height: 1fr; }
    ConfirmScreen #buttons { height: auto; margin-top: 1; align-horizontal: right; }
    ConfirmScreen Button { margin-left: 1; min-width: 12; }
    """

    def __init__(self, message: str, allow_dry: bool = False, dry_mode: bool = False) -> None:
        super().__init__()
        self.message = message
        self.allow_dry = allow_dry and not dry_mode
        self.dry_mode = dry_mode

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            with VerticalScroll(id="msg"):
                yield Static(Text(self.message))
            if self.dry_mode:
                yield Static(Text("目前是試跑模式：不會真的送出", "bold yellow"))
            with Horizontal(id="buttons"):
                yield Button("否 (N)", id="no")
                if self.allow_dry:
                    yield Button("先試跑 (D)", id="dry", variant="primary")
                yield Button("試跑 (Y)" if self.dry_mode else "是 (Y)", id="yes", variant="warning")

    def on_mount(self) -> None:
        # 三個按鈕（多了「先試跑」）要比較寬，不然「是 (Y)」會被切掉
        apply_dialog_size(self, 58 if self.allow_dry else 48, 11)
        self.query_one("#yes", Button).focus()

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_no(self) -> None:
        self.dismiss(False)

    def action_dry(self) -> None:
        if self.allow_dry:
            self.dismiss("dry")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss("dry" if event.button.id == "dry" else event.button.id == "yes")
