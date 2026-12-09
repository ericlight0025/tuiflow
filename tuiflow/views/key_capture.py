"""錄製按鍵：按下任何鍵就回傳它的鍵名（例如 f5、ctrl+r、h）。Backspace 或按「取消」放棄。"""
from __future__ import annotations

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static


class KeyCaptureScreen(ModalScreen[str | None]):
    DEFAULT_CSS = """
    KeyCaptureScreen { align: center middle; }
    KeyCaptureScreen #dialog { width: 46; height: auto; border: thick $accent; background: $surface; padding: 1 2; }
    KeyCaptureScreen Button { margin-top: 1; }
    """

    def __init__(self, what: str) -> None:
        super().__init__()
        self.what = what

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Static(Text(f"設定「{self.what}」\n\n請直接按下要使用的鍵…", "bold"))
            yield Static(Text("Backspace 取消（數字鍵保留給選單）", "dim"))
            yield Button("取消", id="cancel")

    def on_mount(self) -> None:
        self.set_focus(None)

    async def _on_key(self, event: events.Key) -> None:  # 在綁定鍵之前攔截
        event.stop()
        event.prevent_default()
        if event.key == "backspace":
            self.dismiss(None)
        else:
            self.dismiss(event.key)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(None)
