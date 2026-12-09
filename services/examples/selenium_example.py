"""網頁操作類服務範本（SeleniumService）：沿用已登入的瀏覽器 profile。

services.company.yaml:
  export_report:
    class: services.company.reports:ExportReport
    auth: corp_browser
    url: https://report.example.local/daily
    download_dir: "D:/reports"
"""
from urllib.parse import quote

from tuiflow.errors import AuthExpired
from tuiflow.services import Success
from tuiflow.services.selenium_base import SeleniumService


class ExportReport(SeleniumService):
    def run_browser(self, task, ctx, driver):
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        driver.get(ctx.config["url"])
        if "login" in driver.current_url.lower():
            raise AuthExpired("被導到登入頁")
        wait = WebDriverWait(driver, ctx.config.get("timeout_sec", 30))
        date_box = wait.until(EC.presence_of_element_located((By.ID, "date")))
        date_box.clear()
        date_box.send_keys(task.params["date"])
        if ctx.cancelled():
            return self.cancelled_result()
        driver.find_element(By.ID, "export").click()
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".export-done")))
        return Success(data={"date": task.params["date"]}, message="日報已匯出")


class OAApprove(SeleniumService):
    """範本：工單自動過流程（home_panel 動作 a）。目前實際使用 services.mock.oa:MockOAApprove。

    params 有 ticket_id 及該列其他欄位。
    """

    def run_browser(self, task, ctx, driver):
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        tid = task.params["ticket_id"]
        driver.get(ctx.config["url"].format(ticket_id=quote(str(tid), safe="")))
        if "login" in driver.current_url.lower():
            raise AuthExpired("被導到登入頁")
        wait = WebDriverWait(driver, ctx.config.get("timeout_sec", 30))
        wait.until(EC.presence_of_element_located((By.ID, "comment"))).send_keys("同意")
        driver.find_element(By.ID, "approve").click()
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".flow-success")))
        return Success(data={"ticket_id": tid}, message=f"{tid} 已自動過流程")


class OADownload(SeleniumService):
    """範本：下載工單附件到 settings.yaml 的 download_dir（home_panel 動作 d）。目前實際使用 MockOADownload。"""

    def driver(self, ctx):
        drv = super().driver(ctx)
        # Chromium 系（Edge/Chrome）：用 CDP 指定下載資料夾
        drv.execute_cdp_cmd("Page.setDownloadBehavior", {"behavior": "allow", "downloadPath": ctx.settings["download_dir"]})
        return drv

    def run_browser(self, task, ctx, driver):
        from pathlib import Path

        from selenium.webdriver.common.by import By

        tid = task.params["ticket_id"]
        folder = Path(ctx.settings["download_dir"])
        before = set(folder.glob("*"))
        driver.get(ctx.config["url"].format(ticket_id=quote(str(tid), safe="")))
        driver.find_element(By.CSS_SELECTOR, "a.attachment").click()
        for _ in range(60):  # 最多等 30 秒
            new = [p for p in set(folder.glob("*")) - before if not p.name.endswith(".crdownload")]
            if new:
                return Success(data={"ticket_id": tid, "path": str(new[0])}, message=f"已下載 {new[0].name}")
            if ctx.sleep(0.5):
                return self.cancelled_result()
        raise TimeoutError("下載逾時")
