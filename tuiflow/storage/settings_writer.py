"""寫回 settings.yaml：用 ruamel.yaml 保留註解與排版。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ruamel.yaml import YAML


def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 200
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def update_settings(path: str | Path, changes: dict[str, Any], job_changes: dict[str, dict] | None = None) -> str:
    """changes：{"retry.times": 3, ...}；job_changes：{"排程名稱": {"enabled": False}}。回傳寫入前的內容（備份用）。"""
    path = Path(path)
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    y = _yaml()
    data = y.load(old) if old.strip() else {}
    if data is None:
        data = {}
    for key, value in changes.items():
        cur = data
        parts = key.split(".")
        for p in parts[:-1]:
            if p not in cur or not isinstance(cur[p], dict):
                cur[p] = {}
            cur = cur[p]
        if isinstance(value, list):
            from ruamel.yaml.comments import CommentedSeq
            seq = CommentedSeq(value)
            seq.fa.set_flow_style()
            value = seq
        cur[parts[-1]] = value
    for name, patch in (job_changes or {}).items():
        jobs = (data.get("schedule") or {}).get("jobs") or []
        for j in jobs:
            if j.get("name") == name:
                for k, v in patch.items():
                    if v is None:
                        j.pop(k, None)
                    else:
                        j[k] = v
    with path.open("w", encoding="utf-8") as f:
        y.dump(data, f)
    return old


def _flow(value):
    from ruamel.yaml.comments import CommentedMap, CommentedSeq

    if isinstance(value, list):
        seq = CommentedSeq(value)
        seq.fa.set_flow_style()
        return seq
    if isinstance(value, dict):
        m = CommentedMap(value)
        m.fa.set_flow_style()
        return m
    return value


def update_keys(path: str | Path, global_keys: dict[str, list[str]] | None = None,
                shortcuts: list[dict] | None = None) -> str:
    """寫回 keys.yaml。global_keys：{"history": ["h"], ...}；shortcuts：[{"key","run","label"}]。回傳舊內容。"""
    path = Path(path)
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    y = _yaml()
    data = (y.load(old) if old.strip() else None) or {}
    if global_keys is not None:
        g = data.get("global")
        if g is None:
            data["global"] = g = {}
        for action, keys in global_keys.items():
            g[action] = keys[0] if len(keys) == 1 else _flow(list(keys))
    if shortcuts is not None:
        from ruamel.yaml.comments import CommentedSeq
        seq = CommentedSeq([_flow({k: v for k, v in sc.items() if v not in (None, "")}) for sc in shortcuts])
        data["shortcuts"] = seq
    with path.open("w", encoding="utf-8") as f:
        y.dump(data, f)
    return old


def update_action_keys(path: str | Path, keys: dict[int, str]) -> str:
    """寫回 menu.yaml 的 home_panel.actions[i].key。回傳舊內容。"""
    path = Path(path)
    old = path.read_text(encoding="utf-8")
    y = _yaml()
    data = y.load(old)
    acts = (data.get("home_panel") or {}).get("actions") or []
    for i, k in keys.items():
        acts[i]["key"] = k
    with path.open("w", encoding="utf-8") as f:
        y.dump(data, f)
    return old
