"""settings.yaml 的欄位定義：載入時驗證、設定頁產生畫面都用這一份。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tuiflow.errors import ConfigError

THEMES = [  # Textual 內建主題
    "textual-dark", "textual-light", "nord", "gruvbox", "tokyo-night", "monokai", "dracula", "flexoki",
    "catppuccin-mocha", "catppuccin-macchiato", "catppuccin-frappe", "catppuccin-latte",
    "solarized-dark", "solarized-light", "atom-one-dark", "atom-one-light",
    "rose-pine", "rose-pine-moon", "rose-pine-dawn", "ansi-dark", "ansi-light",
]
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
NOTIFY_EVENTS = ["batch", "group", "schedule", "failure"]
LOG_LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR"]


@dataclass
class Setting:
    path: str  # 以 . 分隔，例如 retry.times
    label: str
    type: str  # str / int / float / bool / choice / list / path
    default: Any
    section: str
    options: list[str] = field(default_factory=list)
    help: str = ""
    min: float | None = None
    nullable: bool = False
    suffixes: tuple[str, ...] = ()  # path 類型限定副檔名，例如 log 檔只能是 .log / .txt


SCHEMA: list[Setting] = [
    Setting("db_path", "資料庫路徑", "path", "data/tuiflow.db", "檔案位置", help="改了要重開才生效"),
    Setting("theme", "佈景主題", "choice", "textual-dark", "佈景主題", THEMES, help="選了立即預覽；按 t 也能輪換"),
    Setting("download_dir", "下載資料夾", "path", "data/downloads", "檔案位置"),
    Setting("log.enabled", "寫 log 檔", "bool", True, "除錯 Log", help="關掉就完全不寫；存檔立即生效"),
    Setting("log.level", "等級", "choice", "INFO", "除錯 Log", LOG_LEVELS, help="DEBUG 最完整，查問題時用"),
    Setting("log.file", "Log 檔路徑", "path", "data/logs/tuiflow.log", "除錯 Log", suffixes=(".log", ".txt"),
            help="相對路徑以專案根目錄為準；資料夾會自動建立；副檔名 .log 或 .txt"),
    Setting("log.max_mb", "單檔上限 MB", "int", 5, "除錯 Log", min=1, help="超過就輪替成 .1 .2 …"),
    Setting("log.backups", "保留舊檔數", "int", 5, "除錯 Log", min=0),
    Setting("log.libs_level", "第三方套件等級", "choice", "WARNING", "除錯 Log", LOG_LEVELS,
            help="httpx、selenium、urllib3；查連線問題時改 DEBUG"),
    Setting("window.enabled", "用專用視窗開啟", "bool", True, "程式視窗", help="Windows Terminal；關掉 = 在目前視窗執行"),
    Setting("window.width_pct", "視窗寬度 %", "int", 33, "程式視窗", min=20, help="置中，下次開啟生效"),
    Setting("window.height_pct", "視窗高度 %", "int", 33, "程式視窗", min=20, help="下次開啟生效"),
    Setting("window.font_size", "字體大小", "float", 16, "程式視窗", min=8, help="pt。存檔立即寫入 Windows Terminal 設定，下次開啟生效；開著時 Ctrl+= / Ctrl+- 可即時縮放"),
    Setting("window.font_face", "字型", "str", "Cascadia Mono", "程式視窗"),
    Setting("dialog.width_pct", "彈出視窗寬度 %", "int", 33, "彈出視窗", min=20, help="置中，占畫面寬度百分比"),
    Setting("dialog.height_pct", "彈出視窗高度 %", "int", 33, "彈出視窗", min=20, help="內容放不下會出現捲軸"),
    Setting("browser_driver_path", "瀏覽器 driver 路徑", "path", None, "瀏覽器", nullable=True,
            help="留空 = 讓 Selenium Manager 自動下載"),
    Setting("login_url", "tuiflow login 網址", "str", "https://www.bing.com", "瀏覽器"),
    Setting("retry.times", "重試次數", "int", 2, "失敗自動重試", min=0, help="0 = 不重試"),
    Setting("retry.backoff_sec", "第一次重試等待秒數", "float", 1, "失敗自動重試", min=0, help="之後每次加倍"),
    Setting("dry_run.default", "啟動時就在試跑模式", "bool", False, "試跑"),
    Setting("ticket_panel.refresh_sec", "工單自動更新秒數", "int", 300, "工單清單", min=0, help="0 = 不自動更新"),
    Setting("ticket_panel.remember_filter", "記住篩選條件", "bool", True, "工單清單"),
    Setting("ticket_panel.cache_ttl_sec", "清單快取秒數", "int", 60, "工單清單", min=0,
            help="這段時間內自動更新不重打 OA；按 r 一定重抓；0 = 不快取"),
    Setting("ticket_panel.show_cache_on_start", "啟動先顯示上次清單", "bool", True, "工單清單"),
    Setting("ticket_panel.page_size", "工單清單每頁筆數", "int", 20, "工單清單", min=5, help="[ ] 換頁"),
    Setting("history.page_size", "執行歷史每頁筆數", "int", 50, "執行歷史", min=5, help="[ ] 換頁"),
    Setting("schedule.enabled", "啟用定時批次", "bool", True, "定時批次"),
    Setting("schedule.catch_up", "啟動後補跑錯過的排程", "bool", False, "定時批次"),
    Setting("notify.enabled", "啟用完成通知", "bool", True, "完成通知"),
    Setting("notify.service", "通知服務 id", "str", "notify", "完成通知"),
    Setting("notify.events", "通知時機", "list", NOTIFY_EVENTS, "完成通知", NOTIFY_EVENTS,
            help="batch / group / schedule / failure，逗號分隔"),
    Setting("export.dir", "匯出資料夾", "path", "data/exports", "匯出"),
    Setting("export.format", "匯出格式", "choice", "xlsx", "匯出", ["xlsx", "csv"]),
    Setting("reload.auto", "自動偵測設定變更", "bool", True, "熱重載"),
    Setting("reload.check_sec", "偵測間隔秒數", "float", 2, "熱重載", min=0.5),
]
# schedule.jobs 是 list，設定頁另外用表格處理


def get(d: dict, path: str, default: Any = None) -> Any:
    cur: Any = d
    for p in path.split("."):
        if not isinstance(cur, dict) or p not in cur:
            return default
        cur = cur[p]
    return cur


def put(d: dict, path: str, value: Any) -> None:
    parts = path.split(".")
    cur = d
    for p in parts[:-1]:
        if not isinstance(cur.get(p), dict):
            cur[p] = {}
        cur = cur[p]
    cur[parts[-1]] = value


def coerce(s: Setting, raw: Any) -> Any:
    """把 YAML 或輸入框的值轉成正確型別；錯就丟 ValueError。"""
    if raw is None or raw == "":
        if s.nullable:
            return None
        if s.type in ("str", "path"):
            raise ValueError("不能空白")
    if s.type == "bool":
        if isinstance(raw, bool):
            return raw
        if str(raw).lower() in ("true", "1", "yes", "on"):
            return True
        if str(raw).lower() in ("false", "0", "no", "off"):
            return False
        raise ValueError("要是 true / false")
    if s.type in ("int", "float"):
        try:
            v = int(raw) if s.type == "int" else float(raw)
        except (TypeError, ValueError):
            raise ValueError("要是數字") from None
        if s.type == "int" and isinstance(raw, float) and raw != int(raw):
            raise ValueError("要是整數")
        if s.min is not None and v < s.min:
            raise ValueError(f"不能小於 {s.min:g}")
        return v
    if s.type == "path" and s.suffixes and Path(str(raw)).suffix.lower() not in s.suffixes:
        raise ValueError(f"副檔名要是 {' 或 '.join(s.suffixes)}")
    if s.type == "choice":
        if str(raw) not in s.options:
            raise ValueError(f"只能是 {' / '.join(s.options)}")
        return str(raw)
    if s.type == "list":
        items = raw if isinstance(raw, list) else [x.strip() for x in str(raw).split(",") if x.strip()]
        bad = [x for x in items if s.options and x not in s.options]
        if bad:
            raise ValueError(f"不認得 {', '.join(map(str, bad))}（可用：{', '.join(s.options)}）")
        return list(items)
    return str(raw)


def normalize(data: dict, file: str = "settings.yaml") -> dict:
    """補預設值、轉型；錯誤時指出 YAML 路徑。"""
    out = dict(data)
    for s in SCHEMA:
        raw = get(data, s.path, s.default)
        try:
            put(out, s.path, coerce(s, raw) if raw is not None or not s.nullable else None)
        except ValueError as e:
            raise ConfigError(str(e), path=s.path, file=file) from None
    return out


def validate_jobs(jobs: Any, file: str = "settings.yaml") -> list[dict]:
    import re

    if jobs is None:
        return []
    if not isinstance(jobs, list):
        raise ConfigError("jobs 必須是 list", path="schedule.jobs", file=file)
    out = []
    names = set()
    for i, j in enumerate(jobs):
        p = f"schedule.jobs[{i}]"
        if not isinstance(j, dict) or not j.get("name") or not j.get("run"):
            raise ConfigError("每個排程需要 name 與 run", path=p, file=file)
        if j["name"] in names:
            raise ConfigError(f"排程名稱重複：{j['name']}", path=f"{p}.name", file=file)
        names.add(j["name"])
        at, every = j.get("at"), j.get("every_min")
        if (at is None) == (every is None):
            raise ConfigError("at 與 every_min 要剛好給一個", path=p, file=file)
        if at is not None and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(at)):
            raise ConfigError(f"at 要是 HH:MM，目前是 {at!r}", path=f"{p}.at", file=file)
        if every is not None and (not isinstance(every, int) or every < 1):
            raise ConfigError("every_min 要是 >= 1 的整數", path=f"{p}.every_min", file=file)
        days = j.get("days") or DAYS
        if any(d not in DAYS for d in days):
            raise ConfigError(f"days 只能用 {', '.join(DAYS)}", path=f"{p}.days", file=file)
        out.append({"name": str(j["name"]), "run": str(j["run"]), "at": str(at) if at is not None else None,
                    "every_min": every, "days": list(days), "enabled": bool(j.get("enabled", True)),
                    "params": dict(j.get("params") or {})})
    return out
