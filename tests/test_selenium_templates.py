"""Selenium 範本（假 WebDriver）：試跑不按送出、缺核對設定停在送出前、不符就不送。"""
import logging
import sys
import threading
import types

import pytest

from tuiflow.services.base import ServiceContext
from tuiflow.services.auth import NoAuth
from tuiflow.tasks.models import Failure, Success, Task


@pytest.fixture(autouse=True)
def fake_selenium(monkeypatch):
    by = types.SimpleNamespace(ID="id", CSS_SELECTOR="css")
    ec = types.SimpleNamespace(presence_of_element_located=lambda loc: (lambda d: d.find_element(*loc)))

    class Wait:
        def __init__(self, driver, timeout):
            self.driver = driver

        def until(self, cond):
            return cond(self.driver)
    mods = {
        "selenium": types.ModuleType("selenium"),
        "selenium.webdriver": types.ModuleType("selenium.webdriver"),
        "selenium.webdriver.common": types.ModuleType("selenium.webdriver.common"),
        "selenium.webdriver.common.by": types.SimpleNamespace(By=by),
        "selenium.webdriver.support": types.SimpleNamespace(expected_conditions=ec),
        "selenium.webdriver.support.ui": types.SimpleNamespace(WebDriverWait=Wait),
    }
    for k, v in mods.items():
        monkeypatch.setitem(sys.modules, k, v)


class El:
    def __init__(self, drv, sel, text=""):
        self.drv, self.sel, self.text = drv, sel, text

    def click(self):
        self.drv.clicks.append(self.sel)

    def send_keys(self, s):
        self.drv.typed.append((self.sel, s))

    def clear(self):
        pass


class FakeDriver:
    def __init__(self, page: dict, success=True):
        self.page, self.success = page, success
        self.clicks, self.typed, self.current_url = [], [], "https://oa/form"

    def get(self, url):
        self.current_url = url

    def find_element(self, by, sel):
        if sel == ".flow-success" and not self.success:
            raise RuntimeError("no success")
        return El(self, sel, self.page.get(sel, ""))


SEL = {"id": "#formNo", "status": "#status", "node": "#flowNode", "done_text": "已核准"}
CONF = {"url": "https://oa/form/{ticket_id}", "verify": SEL, "approve": "#approve", "success": ".flow-success"}
PAGE = {"#formNo": "OA1", "#status": "待簽核", "#flowNode": "主管簽核"}


def ctx(conf, dry=False):
    return ServiceContext(config=conf, auth=NoAuth(), log=logging.LoggerAdapter(logging.getLogger("t"), {}),
                          cancel=threading.Event(), settings={"download_dir": "/tmp"}, dry_run=dry)


def task(**kw):
    return Task(service_id="oa_approve", label="x",
                params={"ticket_id": "OA1", "status": "待簽核", "node": "主管簽核", **kw})


def svc():
    from services.examples.selenium_example import OAApprove
    return OAApprove("oa_approve", CONF)


def test_missing_verify_config_stops_before_submit():
    d = FakeDriver(PAGE)
    r = svc().run_browser(task(), ctx({"url": CONF["url"]}), d)
    assert isinstance(r, Failure) and "停在送出前" in r.reason and d.clicks == []


def test_dry_run_does_not_click_submit():
    d = FakeDriver(PAGE)
    r = svc().run_browser(task(), ctx(CONF, dry=True), d)
    assert isinstance(r, Success) and "試跑" in r.message and d.clicks == []


def test_mismatch_not_submitted():
    d = FakeDriver({**PAGE, "#flowNode": "財務審核"})
    r = svc().run_browser(task(), ctx(CONF), d)
    assert isinstance(r, Failure) and "未送出" in r.reason and d.clicks == []


def test_submit_and_timeout_raises_for_outcome_check():
    d = FakeDriver(PAGE)
    assert isinstance(svc().run_browser(task(), ctx(CONF), d), Success) and d.clicks == ["#approve"]
    d2 = FakeDriver(PAGE, success=False)
    with pytest.raises(TimeoutError):
        svc().run_browser(task(), ctx(CONF), d2)
    assert d2.clicks == ["#approve"]


def test_check_outcome_read_only(monkeypatch):
    s = svc()
    pages = iter([{**PAGE, "#status": "已核准"}, PAGE, {**PAGE, "#status": "處理中"}])
    drivers = []

    def make(c):
        drivers.append(FakeDriver(next(pages)))
        drivers[-1].quit = lambda: None
        return drivers[-1]
    monkeypatch.setattr(s, "driver", make)
    assert s.check_outcome(task(), ctx(CONF)) == "written"
    assert s.check_outcome(task(), ctx(CONF)) == "not_written"
    assert s.check_outcome(task(), ctx(CONF)) is None
    assert all(d.clicks == [] for d in drivers)


def test_export_and_download_dry_run(tmp_path):
    from services.examples.selenium_example import ExportReport, OADownload
    d = FakeDriver({})
    r = ExportReport("export_report", {"url": "https://r"}).run_browser(
        Task(service_id="e", label="x", params={"date": "2026-12-09"}), ctx({"url": "https://r"}, dry=True), d)
    assert isinstance(r, Success) and d.clicks == []
    c = ctx({"url": "https://oa/{ticket_id}"}, dry=True)
    c.settings["download_dir"] = str(tmp_path)
    r = OADownload("oa_download", {}).run_browser(task(), c, d)
    assert isinstance(r, Success) and d.clicks == [] and list(tmp_path.iterdir()) == []
