"""外部資料裡的終端機控制碼。

Textual 顯示文字時只濾掉 BEL、BS、CR 等少數控制字元，ESC 會原樣送到終端機：
工單標題裡藏 ESC ] 0 ; … 就能改視窗標題，ESC [ 2 J 能清畫面，部分終端機還能寫剪貼簿。
服務是框架唯一接觸外部的地方，所以服務回傳的內容進框架前統一清掉（Worker._call、Engine.fetch）。
log 則改成跳脫（寫成 \\x1b），查問題時看得出原本有控制碼。
"""
from __future__ import annotations

import re
from typing import Any

# 換行、tab 以外的 C0 控制字元、DEL、C1 控制字元，以及編輯器會當成換行的 U+2028／U+2029
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f  ]")


def clean_text(value: Any) -> Any:
    """字串去掉控制字元（保留換行與 tab）；不是字串就原樣回傳。"""
    return CONTROL_RE.sub("", value) if isinstance(value, str) else value


def clean_data(value: Any) -> Any:
    """遞迴清 dict、list、tuple 裡的字串，dict 的 key 也清；其他型別原樣回傳。"""
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, dict):
        return {clean_data(k): clean_data(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_data(v) for v in value]
    if isinstance(value, tuple):
        return tuple(clean_data(v) for v in value)
    return value


def escape_controls(text: str) -> str:
    """控制字元改寫成 \\xNN（U+2028 這類寫成 \\uNNNN），換行與 tab 保留。給 log 用。"""

    def esc(m: re.Match[str]) -> str:
        c = ord(m.group())
        return f"\\x{c:02x}" if c < 0x100 else f"\\u{c:04x}"

    return CONTROL_RE.sub(esc, text)
