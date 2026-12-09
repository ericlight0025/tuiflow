"""SeleniumService 基底：用設定的 profile 開 Edge/Chrome，結束時一定關閉。

子類別實作 run_browser(task, ctx, driver)，不用自己管 driver 生命週期。
"""
from __future__ import annotations

from typing import Any

from tuiflow.services.base import Service, ServiceContext
from tuiflow.tasks.models import Failure, Result, Task


def make_driver(browser: str, profile_dir, driver_path: str | None = None, headless: bool = False) -> Any:
    try:
        from selenium import webdriver
    except ImportError as e:  # 在家沒裝 selenium 也能跑 mock
        raise RuntimeError("需要 pip install selenium（或 pip install -e .[selenium]）") from e

    if browser == "chrome":
        opts = webdriver.ChromeOptions()
        service_cls, driver_cls = webdriver.ChromeService, webdriver.Chrome
    else:
        opts = webdriver.EdgeOptions()
        service_cls, driver_cls = webdriver.EdgeService, webdriver.Edge
    if profile_dir:
        opts.add_argument(f"--user-data-dir={profile_dir}")
    if headless:
        opts.add_argument("--headless=new")
    service = service_cls(executable_path=driver_path) if driver_path else service_cls()
    return driver_cls(options=opts, service=service)


class SeleniumService(Service):
    def driver(self, ctx: ServiceContext) -> Any:
        browser = ctx.config.get("browser") or getattr(ctx.auth, "browser", "edge")
        return make_driver(
            browser,
            ctx.auth.browser_profile(),
            ctx.settings.get("browser_driver_path"),
            ctx.config.get("headless", False),
        )

    def run(self, task: Task, ctx: ServiceContext) -> Result:
        try:
            drv = self.driver(ctx)
        except Exception as e:
            msg = str(e)
            if "user data directory is already in use" in msg.lower():
                return Failure("瀏覽器 profile 被其他視窗鎖住，請先關閉該瀏覽器視窗", detail=msg[:500])
            raise
        try:
            return self.run_browser(task, ctx, drv)
        finally:
            try:
                drv.quit()
            except Exception:
                ctx.log.warning("driver.quit() failed", exc_info=True)

    def run_browser(self, task: Task, ctx: ServiceContext, driver: Any) -> Result:  # pragma: no cover
        raise NotImplementedError
