import shutil
import threading
import time
from pathlib import Path

import pytest

from tuiflow.storage.config_loader import load_config
from tuiflow.storage.repository import Repository
from tuiflow.tasks.engine import Engine

ROOT = Path(__file__).resolve().parent.parent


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
def reset_mock_oa():
    from services.mock import oa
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
