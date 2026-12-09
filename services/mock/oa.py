"""假的 OA 系統：工單清單、自動過流程、下載文件。

三支服務共用模組內的狀態，所以「過流程」成功的工單，重新整理清單後會消失。
"""
import random
import threading
from datetime import date, timedelta
from pathlib import Path

from tuiflow.services import Failure, Service, ServiceContext, Success
from tuiflow.tasks.models import Task

TITLES = ["請款單簽核", "採購申請", "出差申請", "加班單", "合約用印", "設備報修", "請假單", "教育訓練報名",
          "客戶退貨處理", "系統權限申請", "會議室預約異動", "費用報銷"]
APPLICANTS = ["王小明", "陳美玲", "林志豪", "張雅婷", "李建國", "黃淑芬"]
STATUSES = ["待簽核", "待簽核", "待簽核", "處理中", "退回"]

_lock = threading.Lock()
_done: set[str] = set()  # 已過流程的工單


def reset() -> None:
    with _lock:
        _done.clear()


def _tickets(count: int) -> list[dict]:
    today = date.today()
    rnd = random.Random(today.toordinal())  # 同一天單號、狀態固定，方便測試
    out = []
    for i in range(count):
        out.append({
            "id": f"OA{today:%y%m%d}{i + 1:02d}",
            "title": rnd.choice(TITLES),
            "applicant": rnd.choice(APPLICANTS),
            "status": rnd.choice(STATUSES),
            "due": (today + timedelta(days=rnd.randint(-2, 7))).isoformat(),
        })
    return out


class MockOATickets(Service):
    """工單清單 API。services.yaml：count（預設 8）、delay_sec、fail（true 模擬 API 失敗）。"""

    def run(self, task: Task, ctx: ServiceContext):
        if ctx.sleep(float(ctx.config.get("delay_sec", 0.8))):
            return self.cancelled_result()
        if ctx.config.get("fail"):
            return Failure("OA 系統回應 503 Service Unavailable")
        with _lock:
            items = [t for t in _tickets(int(ctx.config.get("count", 8))) if t["id"] not in _done]
        want = task.params.get("status")
        if want and want != "all":
            items = [x for x in items if x["status"] == want]
        return Success(data={"items": items, "total": len(items)}, message=f"取得 {len(items)} 筆工單")


class MockOAApprove(Service):
    """自動過流程：狀態「退回」的工單會失敗，其他成功並從待辦清單移除。"""

    def run(self, task: Task, ctx: ServiceContext):
        tid = task.params["ticket_id"]
        for step in ("開啟工單", "填寫意見", "送出簽核"):
            if ctx.sleep(float(ctx.config.get("step_sec", 0.4))):
                return self.cancelled_result()
            ctx.log.info("%s：%s", tid, step)
        if task.params.get("status") == "退回":
            return Failure(f"{tid} 已被退回，需要人工處理")
        with _lock:
            _done.add(tid)
        return Success(data={"ticket_id": tid, "result": "已送出"}, message=f"{tid} 已自動過流程")


class MockOADownload(Service):
    """下載工單附件：在下載資料夾寫一個假檔案。"""

    def run(self, task: Task, ctx: ServiceContext):
        tid = task.params["ticket_id"]
        if ctx.sleep(float(ctx.config.get("delay_sec", 0.6))):
            return self.cancelled_result()
        folder = Path(ctx.settings["download_dir"]) / date.today().isoformat()
        folder.mkdir(parents=True, exist_ok=True)
        safe = "".join(c for c in str(task.params.get("title", "")) if c not in '\\/:*?"<>|')
        path = folder / f"{tid}_{safe or 'attachment'}.txt"
        path.write_text(
            f"工單 {tid}\n主旨：{task.params.get('title', '')}\n申請人：{task.params.get('applicant', '')}\n"
            f"（mock 附件，公司版會是實際下載的檔案）\n", encoding="utf-8")
        return Success(data={"ticket_id": tid, "path": str(path)}, message=f"已下載 {path.name}")
