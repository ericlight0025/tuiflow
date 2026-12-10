"""除錯 Log（像 log4j）：寫到檔案、超過大小自動輪替；可開關、選等級、設定路徑，存檔立即生效。

一行的格式：
  2026-12-10 08:40:21.123 INFO  [tuiflow-worker] tuiflow.worker:118 task=3f2a9c1b - 訊息

- tuiflow 與 services 底下的 logger 用 log.level；httpx、selenium 等第三方套件用 log.libs_level
- 在 Worker 執行任務期間，任何 logger 寫的 log 都會帶上 task=（任務 id 前 8 碼）
- 密碼、token 不會寫進檔案：表單 secret 欄位的值、auth.secret() 讀到的值在使用時登記，
  寫檔前換成 ***；另外遮掉 password=…、token: …、Authorization: Bearer … 這類寫法
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
import re
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Iterable, Iterator

from tuiflow.sanitize import escape_controls

LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR"]
OUR_LOGGERS = ("tuiflow", "services")
FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-5s [%(threadName)s] %(name)s:%(lineno)d %(task)s- %(message)s"
DATEFMT = "%Y-%m-%d %H:%M:%S"
MASK = "***"
MIN_SECRET_LEN = 4  # 太短的值（例如 "1"）不登記，不然整份 log 都被遮掉

current_task: contextvars.ContextVar[str | None] = contextvars.ContextVar("tuiflow_task", default=None)


class LogConfigError(Exception):
    """log 檔無法開啟（路徑不對、沒有權限）。"""


# ---------- 遮蔽秘密 ----------

_secrets: frozenset[str] = frozenset()
_secret_re: re.Pattern[str] | None = None
_secret_lock = threading.Lock()

_KEY_VALUE_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|passcode|secret|token|api[_-]?key|access[_-]?key|client[_-]?secret"
    r"|cookie|session[_-]?id)(['\"]?\s*[:=]\s*['\"]?)([^\s'\",;&}\]]+)")
_AUTH_HEADER_RE = re.compile(r"(?i)\b(bearer|basic|ntlm|negotiate)\s+[A-Za-z0-9._~+/=-]{8,}")


def register_secret(value: Any) -> None:
    """登記一個秘密值：之後寫進 log 的文字裡出現它，就換成 ***。"""
    global _secrets, _secret_re
    text = "" if value is None else str(value).strip()
    if len(text) < MIN_SECRET_LEN or text in _secrets:
        return
    with _secret_lock:
        new = _secrets | {text}
        _secret_re = re.compile("|".join(re.escape(v) for v in sorted(new, key=len, reverse=True)))
        _secrets = new


def register_secrets(params: dict, keys: Iterable[str]) -> None:
    for k in keys:
        if params.get(k):
            register_secret(params[k])


def redact(text: str) -> str:
    pat = _secret_re
    if pat is not None:
        text = pat.sub(MASK, text)
    text = _KEY_VALUE_RE.sub(lambda m: m.group(1) + m.group(2) + MASK, text)
    return _AUTH_HEADER_RE.sub(lambda m: m.group(1) + " " + MASK, text)


@contextlib.contextmanager
def task_context(task_id: str | None) -> Iterator[None]:
    """這段期間寫的 log 都帶 task=…（Worker、Engine.fetch 用）。"""
    token = current_task.set(task_id)
    try:
        yield
    finally:
        current_task.reset(token)


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        tid = getattr(record, "task_id", None) or current_task.get()
        record.task = f"task={tid[:8]} " if tid else ""
        return True


class RedactingFormatter(logging.Formatter):
    """整行（含例外的 traceback）格式化後再遮蔽。

    訊息裡的換行改成 \\n：工單標題之類的外部資料不能偽造出另一行 log（log injection）。
    traceback 本來就是多行，照舊。其他控制字元（ESC、BEL…）一律寫成 \\x1b 這種形式，
    用 type 或 tuiflow log 在終端機看 log 時才不會被執行（改標題、清畫面、寫剪貼簿）。
    """

    def formatMessage(self, record: logging.LogRecord) -> str:  # noqa: N802
        record.message = record.message.replace("\r", "\\r").replace("\n", "\\n")
        return super().formatMessage(record)

    def format(self, record: logging.LogRecord) -> str:
        return escape_controls(redact(super().format(record)))


class SafeRotatingFileHandler(RotatingFileHandler):
    """Windows 上 log 檔被別的程式開著時無法輪替：先繼續寫原檔，一分鐘後再試。

    寫檔失敗不印到畫面（會弄亂 TUI），只記下最後一次的錯誤給設定頁顯示。
    """

    retry_sec = 60.0

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._next_rollover = 0.0
        self.last_error: str | None = None

    def shouldRollover(self, record: logging.LogRecord) -> bool:  # noqa: N802
        if time.monotonic() < self._next_rollover:
            return False
        return bool(super().shouldRollover(record))

    def doRollover(self) -> None:  # noqa: N802
        try:
            super().doRollover()
        except OSError as e:
            self._next_rollover = time.monotonic() + self.retry_sec
            self.last_error = f"無法輪替：{e}"
            if self.stream is None:
                self.stream = self._open()

    def handleError(self, record: logging.LogRecord) -> None:  # noqa: N802
        err = sys.exc_info()[1]
        self.last_error = f"{type(err).__name__}: {err}" if err else "寫入失敗"


# ---------- 設定 ----------

_handler: SafeRotatingFileHandler | None = None
_null = logging.NullHandler()  # 沒有檔案時也不要讓 logging 印到畫面
_saved_levels: dict[str, int] | None = None
_lock = threading.Lock()


def _options(settings: dict) -> dict:
    conf = settings.get("log") or {}
    return {
        "enabled": bool(conf.get("enabled", True)),
        "level": str(conf.get("level", "INFO")).upper(),
        "libs_level": str(conf.get("libs_level", "WARNING")).upper(),
        "file": Path(conf.get("file") or "data/logs/tuiflow.log"),
        "max_bytes": max(1, int(float(conf.get("max_mb", 5)) * 1024 * 1024)),
        "backups": max(0, int(conf.get("backups", 5))),
    }


def configure(settings: dict) -> Path | None:
    """依 settings["log"] 設定 logging；可重複呼叫（存檔後立即生效）。

    回傳目前寫入的 log 檔；關閉時回傳 None。檔案開不了會丟 LogConfigError，此時 log 檔是關閉的。
    """
    global _handler, _saved_levels
    o = _options(settings)
    root = logging.getLogger()
    with _lock:
        if _saved_levels is None:
            _saved_levels = {"": root.level, **{n: logging.getLogger(n).level for n in OUR_LOGGERS}}
        if _null not in root.handlers:
            root.addHandler(_null)
        root.setLevel(o["libs_level"])
        for n in OUR_LOGGERS:
            logging.getLogger(n).setLevel(o["level"])
        old = _handler
        keep = (old is not None and o["enabled"] and Path(old.baseFilename) == o["file"].resolve()
                and old.maxBytes == o["max_bytes"] and old.backupCount == o["backups"])
        if old is not None and not keep:
            root.removeHandler(old)
            old.close()
            _handler = None
        if not o["enabled"] or keep:
            return o["file"] if keep else None
        try:
            o["file"].parent.mkdir(parents=True, exist_ok=True)
            h = SafeRotatingFileHandler(o["file"], maxBytes=o["max_bytes"], backupCount=o["backups"],
                                        encoding="utf-8")
        except OSError as e:
            raise LogConfigError(f"無法寫入 {o['file']}：{e.strerror or e}") from e
        h.setFormatter(RedactingFormatter(FORMAT, DATEFMT))
        h.addFilter(ContextFilter())
        root.addHandler(h)
        _handler = h
    return o["file"]


def status() -> dict:
    """設定頁顯示用：目前寫到哪個檔、多大、最近的錯誤。"""
    h = _handler
    if h is None:
        return {"enabled": False, "file": None, "size": 0, "error": None}
    p = Path(h.baseFilename)
    try:
        size = p.stat().st_size
    except OSError:
        size = 0
    return {"enabled": True, "file": p, "size": size, "error": h.last_error}


def current_file() -> Path | None:
    return Path(_handler.baseFilename) if _handler else None


def reset() -> None:
    """拿掉 log 檔並還原 logger 等級、清掉登記的秘密（測試用）。"""
    global _handler, _saved_levels, _secrets, _secret_re
    root = logging.getLogger()
    with _lock:
        if _handler is not None:
            root.removeHandler(_handler)
            _handler.close()
            _handler = None
        if _null in root.handlers:
            root.removeHandler(_null)
        if _saved_levels is not None:
            for name, level in _saved_levels.items():
                logging.getLogger(name or None).setLevel(level)
            _saved_levels = None
    with _secret_lock:
        _secrets, _secret_re = frozenset(), None


# ---------- 沒接到的例外 ----------

_hooks_installed = False


def install_excepthooks() -> None:
    """主執行緒與背景執行緒沒接到的例外都寫進 log（含 traceback）。"""
    global _hooks_installed
    if _hooks_installed:
        return
    _hooks_installed = True
    log = logging.getLogger("tuiflow.crash")
    prev_sys, prev_thread = sys.excepthook, threading.excepthook

    def sys_hook(exc_type, exc, tb):  # type: ignore[no-untyped-def]
        if not issubclass(exc_type, KeyboardInterrupt):
            log.critical("未處理的例外", exc_info=(exc_type, exc, tb))
        prev_sys(exc_type, exc, tb)

    def thread_hook(args):  # type: ignore[no-untyped-def]
        if args.exc_type is not SystemExit:
            log.critical("執行緒 %s 未處理的例外", getattr(args.thread, "name", "?"),
                         exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        prev_thread(args)

    sys.excepthook, threading.excepthook = sys_hook, thread_hook


def summarize(value: Any, limit: int = 300) -> str:
    """DEBUG 用：把結果資料縮成一行。"""
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + f"…（共 {len(text)} 字）"
