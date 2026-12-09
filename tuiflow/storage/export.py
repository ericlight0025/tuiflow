"""匯出歷史成 xlsx 或 csv（csv 用 UTF-8 BOM，Excel 直接開不會亂碼）。"""
from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Callable

from tuiflow.tasks.models import Batch, Task

HEADERS = ["類型", "建立時間", "開始", "結束", "耗時(秒)", "名稱", "服務", "狀態", "試跑", "嘗試次數",
           "訊息", "失敗原因", "參數", "結果", "批次 id", "步驟"]


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(v):
    """csv 防 Excel 公式注入：OA 回來的標題等文字若以 = + - @ 開頭，前面加 ' 當純文字。"""
    if isinstance(v, str) and v.startswith(_FORMULA_START):
        return "'" + v
    return v


def _fmt(d: datetime | None) -> str:
    return d.strftime("%Y-%m-%d %H:%M:%S") if d else ""


def rows_for(objs: list[Task | Batch], steps: Callable[[str], list[Task]]) -> list[list]:
    out: list[list] = []

    def task_row(t: Task, kind: str) -> list:
        return [kind, _fmt(t.created_at), _fmt(t.started_at), _fmt(t.finished_at),
                round(t.duration_sec, 1) if t.duration_sec is not None else "", t.label, t.service_id, str(t.state),
                "是" if t.dry_run else "", t.attempts, t.message or "", t.reason or "",
                json.dumps(t.params, ensure_ascii=False, default=str),
                json.dumps(t.result_data, ensure_ascii=False, default=str) if t.result_data is not None else "",
                t.batch_id or "", (t.step_index + 1) if t.step_index is not None else ""]

    for o in objs:
        if isinstance(o, Batch):
            dur = (o.finished_at - o.created_at).total_seconds() if o.finished_at else None
            out.append(["批次", _fmt(o.created_at), _fmt(o.created_at), _fmt(o.finished_at),
                        round(dur, 1) if dur is not None else "", o.label, "", str(o.state),
                        "是" if o.dry_run else "", "", "", o.reason or "",
                        json.dumps(o.params, ensure_ascii=False, default=str), "", o.id, f"{len(o.steps)} 步"])
            out.extend(task_row(s, "批次步驟") for s in steps(o.id))
        else:
            out.append(task_row(o, "任務"))
    return out


def export_history(objs: list[Task | Batch], steps: Callable[[str], list[Task]], folder: str | Path,
                   fmt: str = "xlsx") -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rows = rows_for(objs, steps)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if fmt == "xlsx":
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill
        except ImportError:
            fmt = "csv"
        else:
            path = folder / f"tuiflow_history_{stamp}.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = "歷史"
            ws.append(HEADERS)
            for c in ws[1]:
                c.font = Font(bold=True)
            red = PatternFill("solid", fgColor="FFD9D9")
            for r in rows:
                ws.append(r)
                for c in ws[ws.max_row]:
                    if isinstance(c.value, str):
                        c.data_type = "s"  # xlsx：文字一律存成字串，不會被當公式
                if r[7] == "FAILED":
                    for c in ws[ws.max_row]:
                        c.fill = red
            widths = [8, 20, 20, 20, 9, 32, 14, 10, 6, 8, 30, 30, 40, 40, 34, 8]
            for i, w in enumerate(widths, 1):
                ws.column_dimensions[ws.cell(1, i).column_letter].width = w
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            wb.save(path)
            return path
    path = folder / f"tuiflow_history_{stamp}.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADERS)
        w.writerows([safe_cell(c) for c in r] for r in rows)  # csv：開頭加 ' 防公式
    return path
