"""在 Windows 用專用的 Windows Terminal 視窗開 tuiflow：置中、長寬占螢幕百分比、可設字體大小。

字體大小是終端機的設定，TUI 程式本身改不了，所以這裡寫一個 Windows Terminal「fragment」設定檔，
新增名為 tuiflow 的 profile（字型、大小），再用 wt --size/--pos 開新視窗。
第一次寫入 fragment 後，若 Windows Terminal 已經開著，要全部關掉再開一次才會讀到新 profile。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

PROFILE = "tuiflow"


def geometry(screen_w: int, screen_h: int, width_pct: float, height_pct: float, font_size: float,
             dpi: int = 96) -> tuple[int, int, int, int]:
    """回傳 (cols, rows, x, y)。字元寬約 0.6 倍字高，行高約 1.3 倍。"""
    px = font_size * dpi / 72
    w, h = screen_w * width_pct / 100, screen_h * height_pct / 100
    cols = max(60, int(w / (px * 0.6)))
    rows = max(20, int(h / (px * 1.3)))
    real_w, real_h = cols * px * 0.6 + 40, rows * px * 1.3 + 80  # 加上外框與標題列
    x = max(0, int((screen_w - real_w) / 2))
    y = max(0, int((screen_h - real_h) / 2))
    return cols, rows, x, y


def fragment(root: Path, font_face: str, font_size: float) -> dict:
    return {"profiles": [{
        "name": PROFILE,
        "commandline": f'cmd.exe /c "{root / "run.bat"}" run',
        "startingDirectory": str(root),
        "font": {"face": font_face, "size": font_size},
        "tabTitle": "tuiflow",
        "suppressApplicationTitle": True,
        "hidden": False,
    }]}


def fragment_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return base / "Microsoft" / "Windows Terminal" / "Fragments" / "tuiflow" / "tuiflow.json"


def write_fragment(root: Path, font_face: str, font_size: float) -> tuple[Path, bool]:
    """寫入 fragment；回傳 (路徑, 內容是否有變)。"""
    p = fragment_path()
    data = json.dumps(fragment(root, font_face, font_size), ensure_ascii=False, indent=2)
    changed = not p.exists() or p.read_text(encoding="utf-8") != data
    if changed:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(data, encoding="utf-8")
    return p, changed


def screen_size() -> tuple[int, int, int]:
    """主螢幕實際像素與 DPI（Windows）。"""
    import ctypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # type: ignore[attr-defined]
    except Exception:
        user32.SetProcessDPIAware()
    w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    try:
        dpi = user32.GetDpiForSystem()
    except Exception:
        dpi = 96
    return w, h, dpi


def launch(root: Path, opts: dict) -> str | None:
    """開專用視窗。成功回 None；不能開（不是 Windows、沒有 wt）回原因，呼叫端改在目前視窗執行。"""
    if os.name != "nt":
        return "不是 Windows"
    wt = shutil.which("wt")
    if not wt:
        return "找不到 Windows Terminal（wt.exe）"
    _, changed = write_fragment(root, opts["font_face"], opts["font_size"])
    sw, sh, dpi = screen_size()
    cols, rows, x, y = geometry(sw, sh, opts["width_pct"], opts["height_pct"], opts["font_size"], dpi)
    subprocess.Popen([wt, "-w", "new", "--size", f"{cols},{rows}", "--pos", f"{x},{y}", "-p", PROFILE])
    if changed:
        print("已寫入 Windows Terminal 的 tuiflow 設定檔。如果字體沒有變，請關掉所有 Windows Terminal 視窗再執行一次。")
    return None
