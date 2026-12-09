"""彈出視窗共用：依 settings.yaml 的 dialog 設定置中、長寬取螢幕百分比（預設各 1/3）。"""
from __future__ import annotations


def apply_dialog_size(screen, min_width: int = 48, min_height: int = 10) -> None:
    opts = screen.app.config.settings.get("dialog", {})
    d = screen.query_one("#dialog")
    d.styles.width = f"{opts.get('width_pct', 33)}%"
    d.styles.height = f"{opts.get('height_pct', 33)}%"
    d.styles.min_width = min_width
    d.styles.min_height = min_height
