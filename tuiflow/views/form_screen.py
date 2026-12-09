"""執行前的輸入表單：依 YAML fields 產生，送出時檢查必填、格式。"""
from __future__ import annotations

import re

from rich.text import Text
from datetime import date

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static

from tuiflow.storage.config_loader import Field, MenuItem
from tuiflow.views.dialog import apply_dialog_size


def validate(fields: list[Field], values: dict[str, str]) -> tuple[dict, dict[str, str]]:
    """回傳 (轉型後的參數, 錯誤訊息 by 欄位名)。"""
    out: dict = {}
    errors: dict[str, str] = {}
    for f in fields:
        v = (values.get(f.name) or "").strip()
        if not v:
            if f.required:
                errors[f.name] = "必填"
            continue
        if f.type == "int":
            try:
                out[f.name] = int(v)
            except ValueError:
                errors[f.name] = "要是整數"
            continue
        if f.type == "date":
            try:
                date.fromisoformat(v)
            except ValueError:
                errors[f.name] = "日期格式 YYYY-MM-DD"
                continue
        if f.type == "choice" and v not in f.options:
            errors[f.name] = f"只能是 {', '.join(f.options)}"
            continue
        if f.pattern and not re.fullmatch(f.pattern, v):
            errors[f.name] = f"格式不符（{f.pattern}）"
            continue
        out[f.name] = v
    return out, errors


class FormScreen(ModalScreen[dict | None]):
    BINDINGS = [
        Binding("escape", "cancel", "取消"),
        Binding("ctrl+s", "submit", "執行", priority=True),
    ]
    DEFAULT_CSS = """
    FormScreen { align: center middle; }
    FormScreen #dialog { border: thick $primary; background: $surface; padding: 1 2; }
    FormScreen #title { text-style: bold; color: $accent; margin-bottom: 1; }
    FormScreen .field-label { margin-top: 1; }
    FormScreen .req { color: $error; }
    FormScreen .err { color: $error; height: auto; }
    FormScreen #fields { height: 1fr; }
    FormScreen #buttons { height: auto; margin-top: 1; align-horizontal: right; }
    FormScreen Button { margin-left: 2; }
    FormScreen #help { color: $text-muted; margin-top: 1; }
    """

    def __init__(self, item: MenuItem, initial: dict | None = None) -> None:
        super().__init__()
        self.item = item
        self.initial = initial or {}

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Static(Text(self.item.label), id="title")
            with VerticalScroll(id="fields"):
                for f in self.item.fields:
                    label = f.label + (" *" if f.required else "")
                    yield Label(Text(label), classes="field-label")
                    value = str(self.initial.get(f.name, "")) if f.name in self.initial else f.default_value()
                    if f.secret:
                        value = ""
                    if f.type == "choice":
                        yield Select([(o, o) for o in f.options], value=value if value in f.options else Select.BLANK,
                                     id=f"f_{f.name}", allow_blank=not f.required)
                    else:
                        yield Input(value=value, id=f"f_{f.name}", password=f.secret, placeholder=self._placeholder(f))
                    yield Static("", id=f"e_{f.name}", classes="err")
            yield Static("Enter 下一欄／最後一欄送出 · Ctrl+S 執行 · Esc 取消", id="help")
            with Horizontal(id="buttons"):
                yield Button("取消", id="cancel")
                yield Button("執行", id="ok", variant="primary")

    def on_mount(self) -> None:
        apply_dialog_size(self, 50, 12 + 3 * min(len(self.item.fields), 2))
        if self.item.fields:
            self.query_one(f"#f_{self.item.fields[0].name}").focus()

    @staticmethod
    def _placeholder(f: Field) -> str:
        if f.type == "date":
            return "YYYY-MM-DD"
        if f.type == "int":
            return "整數"
        return f.pattern or ""

    def values(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for f in self.item.fields:
            w = self.query_one(f"#f_{f.name}")
            v = w.value
            out[f.name] = "" if v is Select.BLANK or v is None else str(v)
        return out

    def action_submit(self) -> None:
        params, errors = validate(self.item.fields, self.values())
        for f in self.item.fields:
            self.query_one(f"#e_{f.name}", Static).update(Text(errors.get(f.name, "")))
        if errors:
            first = next(f for f in self.item.fields if f.name in errors)
            self.query_one(f"#f_{first.name}").focus()
            return
        self.dismiss(params)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self.action_submit()
        else:
            self.action_cancel()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        ids = [f"f_{f.name}" for f in self.item.fields]
        idx = ids.index(event.input.id) if event.input.id in ids else -1
        if idx == len(ids) - 1:
            self.action_submit()
        else:
            self.focus_next()
