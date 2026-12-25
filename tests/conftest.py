import random
import shutil
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import textual.app
import textual.pilot

from tuiflow.storage.config_loader import load_config
from tuiflow.storage.repository import Repository
from tuiflow.tasks.engine import Engine

ROOT = Path(__file__).resolve().parent.parent

if sys.platform == "win32":
    # Textual 用 CPU 時間判斷畫面處理完了沒，但 Windows 的 CPU 時間約 16 毫秒才跳一次，常常太早說「好了」，
    # 畫面測試就會偶爾失敗。改成連續幾次都閒置才算處理完。
    _wait_for_idle = textual.pilot.wait_for_idle

    async def _wait_until_really_idle(*args):
        for _ in range(4):
            await _wait_for_idle(*args)

    textual.app.wait_for_idle = textual.pilot.wait_for_idle = _wait_until_really_idle


@pytest.fixture
def cfg_dir(tmp_path):
    d = tmp_path / "config"
    shutil.copytree(ROOT / "config", d)
    # 測試用：把 mock 延遲調短
    svc = (d / "services.yaml").read_text(encoding="utf-8")
    svc = svc.replace("delay_sec: 1", "delay_sec: 0.01").replace("delay_sec: 0.3", "delay_sec: 0.01")
    svc = svc.replace("seconds: 2", "seconds: 0.05").replace("seconds: 5", "seconds: 2")
    svc = svc.replace("delay_sec: 0.8", "delay_sec: 0.05").replace("step_sec: 0.4", "step_sec: 0.02")
    svc = svc.replace("delay_sec: 0.6", "delay_sec: 0.02")
    svc = svc.replace("backoff_sec: 0.5", "backoff_sec: 0.01")
    (d / "services.yaml").write_text(svc, encoding="utf-8")
    st = (d / "settings.yaml").read_text(encoding="utf-8")
    st = st.replace("  backoff_sec: 1 ", "  backoff_sec: 0.01 ").replace("  enabled: true\n  catch_up", "  enabled: false\n  catch_up")
    st = st.replace("  auto: true ", "  auto: false ")
    (d / "settings.yaml").write_text(st, encoding="utf-8")
    return d


@pytest.fixture(autouse=True)
def reset_mock_oa(monkeypatch):
    from services.mock import oa
    # 假工單的狀態平常由當天日期決定，有些日子剛好沒有「退回」的工單，測試就會失敗。
    # 測試時固定種子：每天都是同一組狀態（待簽核、處理中、退回都有）。
    monkeypatch.setattr(oa, "random", SimpleNamespace(Random=lambda _seed: random.Random(0)))
    oa.reset()
    yield
    oa.reset()


@pytest.fixture(autouse=True)
def reset_logging():
    """log 設定是整個程序共用的：每個測試結束後拿掉 log 檔、還原等級、清掉登記的秘密。"""
    from tuiflow import logging_setup
    yield
    logging_setup.reset()


@pytest.fixture(autouse=True)
def reset_settings_pane():
    """設定頁會記住上次的分類（類別變數），每個測試都從「一般」開始。"""
    from tuiflow.views.settings_screen import SettingsScreen
    SettingsScreen.remembered = "general"
    yield
    SettingsScreen.remembered = "general"


@pytest.fixture
def config(cfg_dir):
    return load_config(cfg_dir)


@pytest.fixture
def repo(tmp_path):
    r = Repository(tmp_path / "t.db")
    yield r
    r.close()


@pytest.fixture
def engine(config, repo):
    e = Engine(config, repo)
    e.start()
    yield e
    e.stop()


def wait_until(cond, timeout=10.0, interval=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(interval)
    raise AssertionError("wait_until timeout")
