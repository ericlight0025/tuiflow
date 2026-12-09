"""按鍵對照：數字鍵選項目、0/Esc 返回，其餘為全域快捷鍵。"""
from __future__ import annotations

from tuiflow.storage.config_loader import MenuItem

BACK_KEYS = ("0", "escape")
GLOBAL_BINDINGS = [
    ("h", "history", "歷史"),
    ("c", "cancel_task", "取消執行中"),
    ("q", "quit", "離開"),
]


def resolve(items: list[MenuItem], key: str) -> MenuItem | None:
    return next((i for i in items if i.key == key), None)


ICONS = {"submenu": "›", "service": "▶", "batch": "▶▶", "view": "≡"}


def icon(item: MenuItem) -> str:
    return ICONS.get(item.type, " ")
