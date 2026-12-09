"""網頁操作類服務範本（SeleniumService）：沿用已登入的瀏覽器 profile。

services.company.yaml:
  export_report:
    class: services.company.reports:ExportReport
    auth: corp_browser
    url: https://report.example.local/daily
    download_dir: "D:/reports"
"""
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
