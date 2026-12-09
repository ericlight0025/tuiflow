"""YAML params 的 {name} / {prev.xxx} 代換。"""
from __future__ import annotations

import re
from typing import Any

_PH = re.compile(r"\{([A-Za-z_][\w.]*)\}")


def _lookup(name: str, ctx: dict) -> Any:
    cur: Any = ctx
    for part in name.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise KeyError(name)
    return cur


def render(value: Any, ctx: dict) -> Any:
    """字串整串就是一個 placeholder 時保留原型別；否則做字串代換。"""
    if isinstance(value, dict):
        return {k: render(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, ctx) for v in value]
    if not isinstance(value, str):
        return value
    m = _PH.fullmatch(value)
    if m:
        return _lookup(m.group(1), ctx)
    return _PH.sub(lambda mm: str(_lookup(mm.group(1), ctx)), value)
