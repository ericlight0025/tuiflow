"""除錯 Log：寫檔格式、開關／等級／路徑即時生效、輪替、密碼遮蔽、任務 id、設定頁與命令列。"""
import logging
import re
from logging.handlers import BaseRotatingHandler
from pathlib import Path

import pytest
from textual.widgets import Button, Input, Select, Switch

from tests.conftest import wait_until
from tests.test_features_ui import SIZE, until
from tests.test_features_ui import app  # noqa: F401  fixture
from tuiflow import logging_setup
from tuiflow.services import auth
from tuiflow.tasks.models import TaskState
from tuiflow.views import settings_screen
from tuiflow.views.settings_screen import SettingsScreen, wid

LINE_RE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} (DEBUG|INFO |WARNING|ERROR|CRITICAL) "
                     r"\[[^\]]+\] [\w.]+:\d+ (task=[0-9a-f]{8} )?- .*$")


def settings(path: Path, **kw) -> dict:
    return {"log": {"enabled": True, "file": str(path), "level": "INFO", "max_mb": 5, "backups": 3,
                    "libs_level": "WARNING", **kw}}


def read(path: Path) -> str:
    for h in logging.getLogger().handlers:
        h.flush()
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_line_format_like_log4j(tmp_path):
    f = tmp_path / "logs" / "t.log"
    assert logging_setup.configure(settings(f)) == f
    logging.getLogger("tuiflow.test").info("哈囉 %s", 42)
    line = read(f).splitlines()[-1]
    assert LINE_RE.match(line), line
    assert " INFO  [MainThread] tuiflow.test:" in line and line.endswith("- 哈囉 42")


def test_switch_off_level_and_path_apply_live(tmp_path):
    f1, f2 = tmp_path / "a.log", tmp_path / "sub" / "b.log"
    lg = logging.getLogger("tuiflow.test")
    logging_setup.configure(settings(f1))
    lg.debug("看不到 debug")
    lg.info("one")
    logging_setup.configure(settings(f1, level="DEBUG"))
    lg.debug("看得到 debug")
    logging_setup.configure(settings(f1, enabled=False))
    assert logging_setup.current_file() is None
    lg.warning("關掉後不寫")
    logging_setup.configure(settings(f2))
    lg.info("two")
    a, b = read(f1), read(f2)
    assert "one" in a and "看得到 debug" in a and "看不到 debug" not in a and "關掉後不寫" not in a
    assert "two" in b and "two" not in a


def test_third_party_level_separate(tmp_path):
    f = tmp_path / "t.log"
    logging_setup.configure(settings(f, level="DEBUG", libs_level="WARNING"))
    logging.getLogger("httpx").info("HTTP Request: GET /tickets")
    logging.getLogger("services.company.oa").debug("公司服務的 debug")
    logging.getLogger("tuiflow.x").debug("自己的 debug")
    text = read(f)
    assert "HTTP Request" not in text and "公司服務的 debug" in text and "自己的 debug" in text
    logging_setup.configure(settings(f, libs_level="DEBUG"))
    logging.getLogger("httpx").info("HTTP Request: GET /again")
    assert "GET /again" in read(f)


def test_rotation_and_locked_file(tmp_path, monkeypatch):
    f = tmp_path / "r.log"
    logging_setup.configure(settings(f, max_mb=0.002, backups=2))  # 約 2 KB 一個檔
    lg = logging.getLogger("tuiflow.test")
    for i in range(120):
        lg.info("第 %03d 行 %s", i, "x" * 40)
    assert (tmp_path / "r.log.1").exists() and (tmp_path / "r.log.2").exists()
    assert not (tmp_path / "r.log.3").exists()

    # Windows：檔案被別的程式開著不能改名 → 繼續寫原檔、不丟 log、不印到畫面
    def locked(self, source, dest):
        raise PermissionError(13, "檔案被其他程式使用中")
    monkeypatch.setattr(BaseRotatingHandler, "rotate", locked)
    for i in range(80):
        lg.info("鎖住時 %03d %s", i, "y" * 40)
    text = read(f)
    assert "鎖住時 000" in text and "鎖住時 079" in text
    assert "無法輪替" in logging_setup.status()["error"]


def test_bad_path_raises_and_stays_off(tmp_path):
    blocker = tmp_path / "file.txt"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(logging_setup.LogConfigError):
        logging_setup.configure(settings(blocker / "t.log"))
    assert logging_setup.current_file() is None
    logging.getLogger("tuiflow.test").error("不會印到畫面")  # NullHandler 接住


def test_secrets_are_masked(tmp_path):
    f = tmp_path / "s.log"
    logging_setup.configure(settings(f))
    logging_setup.register_secret("Hunter2-pass")
    logging_setup.register_secret("ab")  # 太短不登記
    lg = logging.getLogger("tuiflow.test")
    lg.info("登入用 Hunter2-pass")
    lg.info("password=abc12345 user=eric")
    lg.info("headers={'Authorization': 'Bearer eyJhbGciOiJIUzI1NiJ9.payload'}")
    lg.info("{'token': 'tok_9f8e7d6c', 'api_key': \"k-123456\"}")
    lg.info("代號 ab 不遮")
    try:
        raise RuntimeError("連線失敗 pwd: Hunter2-pass")
    except RuntimeError:
        lg.exception("例外訊息也要遮")
    text = read(f)
    for leaked in ("Hunter2-pass", "abc12345", "eyJhbGciOiJIUzI1NiJ9", "tok_9f8e7d6c", "k-123456"):
        assert leaked not in text, leaked
    assert "登入用 ***" in text and "password=***" in text and "Bearer ***" in text
    assert "user=eric" in text and "代號 ab 不遮" in text


def test_auth_secret_registered(tmp_path, monkeypatch):
    f = tmp_path / "a.log"
    logging_setup.configure(settings(f))
    monkeypatch.setenv("TUIFLOW_TEST_TOKEN", "tok-from-env-777")
    assert auth.secret("TUIFLOW_TEST_TOKEN") == "tok-from-env-777"
    logging.getLogger("httpx").warning("request failed with tok-from-env-777")
    assert "tok-from-env-777" not in read(f) and "request failed with ***" in read(f)


def test_task_log_has_task_id_and_no_secret(engine, config):
    f = Path(config.settings["log"]["file"])
    logging_setup.configure({"log": {**config.settings["log"], "level": "DEBUG"}})
    t = engine.submit(config.find_item("1.3"), {"user": "eric", "password": "S3cret-Pw!"})
    wait_until(lambda: engine.repo.get_task(t.id).state.is_terminal)
    assert engine.repo.get_task(t.id).state == TaskState.DONE
    logging.getLogger("tuiflow.service.bad").info("某個服務不小心印了 S3cret-Pw!")
    text = read(f)
    assert "S3cret-Pw!" not in text
    mine = [ln for ln in text.splitlines() if f"task={t.id[:8]}" in ln]
    assert any(" start query_order" in ln for ln in mine) and any(" end query_order -> DONE" in ln for ln in mine)
    assert any("第 1 次呼叫" in ln for ln in mine)  # DEBUG 細節
    assert f"排入 task={t.id[:8]}" in text


async def test_settings_page_log_category(app, cfg_dir, monkeypatch):
    opened = []
    monkeypatch.setattr(settings_screen, "open_with_os", opened.append)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("s")
        await until(pilot, lambda: isinstance(app.screen, SettingsScreen) and app.screen._ready)
        scr = app.screen
        log_file = Path(app.config.settings["log"]["file"])
        assert logging_setup.current_file() == log_file  # 開程式就照設定寫
        for path in ("log.enabled", "log.level", "log.file", "log.max_mb", "log.backups", "log.libs_level"):
            w = scr.query_one(f"#{wid(path)}")
            assert any(getattr(a, "id", None) == "pane-log" for a in w.ancestors), path
        assert "data/logs/tuiflow.log（" in str(scr.query_one("#logfile-desc").render())
        scr.query_one("#log-open", Button).press()
        scr.query_one("#log-folder", Button).press()
        await pilot.pause()
        assert opened == [log_file, log_file.parent]

        scr.query_one(f"#{wid('log.level')}", Select).value = "DEBUG"
        scr.query_one(f"#{wid('log.file')}", Input).value = "data/debug/app.log"
        await pilot.press("ctrl+s")
        await until(pilot, lambda: isinstance(app.screen, SettingsScreen) and app.screen is not scr)
        new_file = cfg_dir.parent / "data" / "debug" / "app.log"
        assert logging_setup.current_file() == new_file
        assert logging.getLogger("tuiflow").level == logging.DEBUG
        text = (cfg_dir / "settings.yaml").read_text(encoding="utf-8")
        assert "level: DEBUG" in text and "file: data/debug/app.log" in text and "# 像 log4j" in text
        assert "設定頁儲存：log.level=DEBUG" in read(log_file)  # 存檔前寫在舊檔
        logging.getLogger("tuiflow.test").debug("新檔的 debug")
        assert "新檔的 debug" in read(new_file)

        scr = app.screen
        await until(pilot, lambda: scr._ready)
        scr.query_one(f"#{wid('log.enabled')}", Switch).value = False
        await pilot.press("ctrl+s")
        await until(pilot, lambda: logging_setup.current_file() is None)


def test_cli_banner_and_log_command(config, capsys, monkeypatch):
    import tuiflow.__main__ as cli

    path = cli.setup_logging(config)
    assert path == Path(config.settings["log"]["file"])
    logging.getLogger("tuiflow.test").info("最後一行")
    read(path)
    monkeypatch.setattr(cli, "load_or_exit", lambda: config)
    cli.cmd_log(3)
    out = capsys.readouterr().out
    assert f"log 檔：{path}" in out and "最後一行" in out
    assert "tuiflow 0.1.0 run 啟動" in read(path)


def test_newlines_cannot_forge_lines(tmp_path):
    f = tmp_path / "i.log"
    logging_setup.configure(settings(f))
    title = "請款單\n2026-12-10 00:00:00.000 ERROR [MainThread] tuiflow.fake:1 - 偽造的一行"
    logging.getLogger("tuiflow.test").info("工單標題 %s", title)
    lines = read(f).splitlines()
    assert len(lines) == 1 and "請款單\\n2026-12-10" in lines[0]
    try:
        raise ValueError("x")
    except ValueError:
        logging.getLogger("tuiflow.test").exception("traceback 照舊多行")
    assert "Traceback (most recent call last):" in read(f).splitlines()[2]


def test_log_file_must_be_log_or_txt():
    from tuiflow.settings_schema import SCHEMA, coerce

    s = next(x for x in SCHEMA if x.path == "log.file")
    assert coerce(s, "data/logs/debug.txt") == "data/logs/debug.txt"
    for bad in ("config/settings.yaml", "data/tuiflow.db", "data/logs"):
        with pytest.raises(ValueError, match="副檔名"):
            coerce(s, bad)
