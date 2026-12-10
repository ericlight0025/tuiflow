"""外部資料裡的終端機控制碼（ESC 等）：服務回傳時清掉、log 裡跳脫、tuiflow log 印出前跳脫。

沒處理時，工單標題裡的 ESC ] 0 ; … 會被 Textual 原樣送到終端機（改標題、清畫面、寫剪貼簿）。
"""
import logging
import os
import re
import sys
import time
from pathlib import Path

import pytest

from tests.conftest import ROOT, wait_until
from tuiflow import logging_setup
from tuiflow.sanitize import clean_data, clean_text, escape_controls
from tuiflow.tasks.models import Failure, Success, TaskState, clean_result

# OSC 0 改標題（BEL 結尾）、OSC 52 寫剪貼簿（ST 結尾）、清畫面、NUL、DEL、C1 CSI、U+2028
EVIL = "OA\x1b]0;改標題\x07\x1b]52;c;ZXZpbA==\x1b\\\x1b[2J\x00\x7f\x9b31m 尾"
CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f  ]")


def test_clean_text_keeps_text_newline_and_tab():
    assert clean_text(EVIL) == "OA]0;改標題]52;c;ZXZpbA==\\[2J31m尾"
    assert clean_text("第一行\n\t第二行") == "第一行\n\t第二行"
    assert clean_text(42) == 42 and clean_text(None) is None


def test_clean_data_recursive():
    out = clean_data({"items": [{"title": EVIL, "n": 1}], "k\x1b": ("a\x07", None, 2.5)})
    assert out == {"items": [{"title": clean_text(EVIL), "n": 1}], "k": ("a", None, 2.5)}


def test_clean_result_keeps_flags():
    f = clean_result(Failure(EVIL, retryable=True, detail=EVIL))
    assert f.retryable and not CTRL.search(f.reason) and not CTRL.search(f.detail)
    s = clean_result(Success(data={"t": EVIL}, message=EVIL))
    assert not CTRL.search(s.message) and not CTRL.search(s.data["t"])


def test_escape_controls_for_logs():
    assert escape_controls("a\x1b[2Jb\tc\nd ") == "a\\x1b[2Jb\tc\nd\\u2028"


def test_task_results_and_errors_are_cleaned(engine, config, monkeypatch):
    from services.mock import echo

    monkeypatch.setattr(echo.MockEcho, "run", lambda self, task, ctx: Success(data={"title": EVIL}, message=EVIL))
    t = engine.submit(config.find_item("3.1"), {})
    wait_until(lambda: engine.repo.get_task(t.id).state.is_terminal)
    got = engine.repo.get_task(t.id)
    assert got.state == TaskState.DONE
    assert got.message == clean_text(EVIL) and got.result_data == {"title": clean_text(EVIL)}

    def boom(self, task, ctx):
        raise RuntimeError(EVIL)

    monkeypatch.setattr(echo.MockEcho, "run", boom)
    t = engine.submit(config.find_item("3.1"), {})
    wait_until(lambda: engine.repo.get_task(t.id).state.is_terminal)
    got = engine.repo.get_task(t.id)
    assert got.state == TaskState.FAILED and not CTRL.search(got.reason) and "改標題" in got.reason


def test_fetched_ticket_list_is_cleaned(engine, monkeypatch):
    from services.mock import oa

    real = oa.MockOATickets.run

    def evil(self, task, ctx):
        res = real(self, task, ctx)
        return Success(data={**res.data, "items": [{**x, "title": EVIL} for x in res.data["items"]]}, message=EVIL)

    monkeypatch.setattr(oa.MockOATickets, "run", evil)
    res = engine.fetch("oa_tickets", {"status": "all"})
    assert isinstance(res, Success) and res.data["items"]
    assert not CTRL.search(res.message)
    assert all(x["title"] == clean_text(EVIL) for x in res.data["items"])


def test_log_file_escapes_control_codes(tmp_path):
    f = tmp_path / "c.log"
    logging_setup.configure({"log": {"enabled": True, "file": str(f), "level": "INFO", "max_mb": 5, "backups": 1,
                                     "libs_level": "WARNING"}})
    log = logging.getLogger("tuiflow.test")
    log.info("工單標題 %s", EVIL)
    try:
        raise ValueError(EVIL)
    except ValueError:
        log.exception("例外")
    logging_setup.reset()
    text = f.read_text(encoding="utf-8")
    assert not CTRL.search(text)
    assert "工單標題 OA\\x1b]0;改標題\\x07\\x1b]52;" in text.splitlines()[0]
    assert "Traceback (most recent call last):" in text and "\n  File " in text  # traceback 照舊多行


def test_log_command_escapes_old_files(config, capsys, monkeypatch):
    import tuiflow.__main__ as cli

    path = Path(config.settings["log"]["file"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("舊版寫的一行\x1b]0;改標題\x07\x1b[2J\n第二行\t有 tab\n", encoding="utf-8")
    monkeypatch.setattr(cli, "load_or_exit", lambda: config)
    cli.cmd_log(5)
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out
    assert "舊版寫的一行\\x1b]0;改標題\\x07\\x1b[2J\n第二行\t有 tab\n" in out


PTY_APP = r'''
import sys
from pathlib import Path
from tuiflow.app import TuiflowApp
from tuiflow.storage.config_loader import load_config
from services.mock import oa

real = oa.MockOATickets.run
def evil(self, task, ctx):
    res = real(self, task, ctx)
    items = [{**x, "title": "OA\x1b]0;PWNED-TITLE\x1b\\" + x["title"]} for x in res.data["items"]]
    return type(res)(data={**res.data, "items": items}, message=res.message)
oa.MockOATickets.run = evil

from tuiflow.storage.repository import Repository
from tuiflow.tasks.engine import Engine

config = load_config(Path(sys.argv[1]))
engine = Engine(config, Repository(Path(sys.argv[2])))
app = TuiflowApp(config, engine, engine.recover())
app.call_later(lambda: app.set_timer(3, app.exit))
try:
    app.run()
finally:
    engine.stop()
'''


@pytest.mark.skipif(os.name == "nt", reason="pty 只在 Linux／macOS")
def test_real_terminal_gets_no_escape_from_ticket_title(cfg_dir, tmp_path):
    """在真的偽終端機裡跑 TUI：工單標題裡的 ESC 序列不能出現在送給終端機的輸出。"""
    import fcntl
    import pty
    import select
    import struct
    import termios

    script = tmp_path / "pty_app.py"
    script.write_text(PTY_APP, encoding="utf-8")
    pid, fd = pty.fork()
    if pid == 0:  # 子程序：跑 TUI
        os.environ.update(TERM="xterm-256color", PYTHONPATH=str(ROOT))
        os.chdir(ROOT)
        os.execv(sys.executable, [sys.executable, str(script), str(cfg_dir), str(tmp_path / "t.db")])
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 34, 120, 0, 0))
    out, end = b"", time.monotonic() + 30
    while time.monotonic() < end:
        if select.select([fd], [], [], 0.2)[0]:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
    os.waitpid(pid, 0)
    assert b"PWNED-TITLE" in out, "工單清單沒有畫出來，測試無效"
    assert b"\x1b]0;PWNED-TITLE" not in out
