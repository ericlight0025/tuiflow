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
from tuiflow.services import Failure, Success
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
        if ctx.dry_run:  # 試跑：不按匯出、不產檔
            return Success(data={"date": task.params["date"], "result": "dry-run"}, message="（試跑）會匯出日報")
        driver.find_element(By.ID, "export").click()
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".export-done")))
        return Success(data={"date": task.params["date"]}, message="日報已匯出")


VERIFY_KEYS = ("id", "status", "node")


class OAApprove(SeleniumService):
    """範本：工單自動過流程（home_panel 動作 a）。目前實際使用 services.mock.oa:MockOAApprove。

    params：ticket_id、status、node（清單上看到的預期值）。
    公司版必須在 services.company.yaml 提供核對用的 selector，否則停在送出前：
      oa_approve:
        class: services.company.oa:OAApprove
        write: true
        url: https://oa.example.local/form/{ticket_id}
        verify: { id: "#formNo", status: "#status", node: "#flowNode", done_text: "已核准" }
        approve: "#approve"
        success: ".flow-success"
    """

    def _read(self, driver, sel: dict) -> dict:
        from selenium.webdriver.common.by import By
        return {k: driver.find_element(By.CSS_SELECTOR, sel[k]).text.strip() for k in VERIFY_KEYS}

    def _open(self, task, ctx, driver):
        tid = task.params["ticket_id"]
        driver.get(ctx.config["url"].format(ticket_id=quote(str(tid), safe="")))
        if "login" in driver.current_url.lower():
            raise AuthExpired("被導到登入頁")

    def run_browser(self, task, ctx, driver):
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        tid = task.params["ticket_id"]
        sel = ctx.config.get("verify") or {}
        missing = [k for k in VERIFY_KEYS if not sel.get(k)] + [k for k in ("approve", "success") if not ctx.config.get(k)]
        if missing:
            return Failure(f"範本缺少核對設定（{', '.join(missing)}），停在送出前，未送出")
        want = {"id": str(tid), "status": task.params.get("status"), "node": task.params.get("node")}
        if not want["status"] or not want["node"]:
            return Failure("缺少預期狀態或流程節點，無法確認，未送出")
        self._open(task, ctx, driver)
        wait = WebDriverWait(driver, ctx.config.get("timeout_sec", 30))
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, sel["id"])))
        try:
            got = self._read(driver, sel)
        except Exception as e:
            return Failure(f"{tid} 無法確認目前狀態（{type(e).__name__}），未送出")
        diff = [f"{k}：{want[k]} → {got[k]}" for k in VERIFY_KEYS if got[k] != want[k]]
        if diff:
            return Failure(f"{tid} 與預期不符（{'；'.join(diff)}），未送出")
        if ctx.dry_run:  # 試跑：核對都做，不按送出
            return Success(data={"ticket_id": tid, "result": "dry-run"}, message=f"（試跑）{tid} 可以過流程")
        if ctx.cancelled():
            return self.cancelled_result()
        driver.find_element(By.CSS_SELECTOR, ctx.config.get("comment", "#comment")).send_keys("同意")
        driver.find_element(By.CSS_SELECTOR, ctx.config["approve"]).click()
        try:
            wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ctx.config["success"])))
        except Exception as e:  # 已按送出但沒等到回覆：交給 Worker 走 check_outcome 查明
            raise TimeoutError(f"送出後未等到成功畫面（{type(e).__name__}）") from e
        return Success(data={"ticket_id": tid}, message=f"{tid} 已自動過流程")

    def check_outcome(self, task, ctx) -> str | None:
        """唯讀：重新開單讀狀態。done_text → written；狀態/節點與送出前相同 → not_written；其他 → None。"""
        sel = ctx.config.get("verify") or {}
        if not all(sel.get(k) for k in VERIFY_KEYS) or not sel.get("done_text"):
            return None
        drv = self.driver(ctx)
        try:
            self._open(task, ctx, drv)
            got = self._read(drv, sel)
        except Exception:
            return None
        finally:
            try:
                drv.quit()
            except Exception:
                pass
        if got["status"] == sel["done_text"]:
            return "written"
        if got["status"] == task.params.get("status") and got["node"] == task.params.get("node"):
            return "not_written"
        return None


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
        driver.get(ctx.config["url"].format(ticket_id=quote(str(tid), safe="")))
        link = driver.find_element(By.CSS_SELECTOR, "a.attachment")
        if ctx.dry_run:  # 試跑：找得到附件就好，不下載
            return Success(data={"ticket_id": tid, "result": "dry-run"}, message=f"（試跑）{tid} 有附件可下載")
        before = set(folder.glob("*"))
        link.click()
        for _ in range(60):  # 最多等 30 秒
            new = [p for p in set(folder.glob("*")) - before if not p.name.endswith(".crdownload")]
            if new:
                return Success(data={"ticket_id": tid, "path": str(new[0])}, message=f"已下載 {new[0].name}")
            if ctx.sleep(0.5):
                return self.cancelled_result()
        raise TimeoutError("下載逾時")
