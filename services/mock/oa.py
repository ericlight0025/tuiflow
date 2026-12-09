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
NODES = ["主管簽核", "經理簽核", "財務審核"]

_lock = threading.Lock()
_done: set[str] = set()  # 已過流程的工單
_status: dict[str, str] = {}  # 模擬「別人在 OA 上改了狀態」
_node: dict[str, str] = {}  # 模擬「流程節點被改了」
_writes: dict[str, int] = {}  # 每張工單實際被送出幾次（驗證不重送）
_sim = {"timeout_after_write": 0, "read_error": False}


def reset() -> None:
    with _lock:
        _done.clear()
        _status.clear()
        _node.clear()
        _writes.clear()
        _sim.update(timeout_after_write=0, read_error=False)


def set_node(ticket_id: str, node: str) -> None:
    with _lock:
        _node[ticket_id] = node


def simulate_timeout_after_write(times: int = 1) -> None:
    """測試用：接下來 N 次送出「OA 已寫入，但回覆逾時」。"""
    with _lock:
        _sim["timeout_after_write"] = times


def simulate_read_error(on: bool = True) -> None:
    """測試用：讀取工單失敗（無法確認目前狀態）。"""
    with _lock:
        _sim["read_error"] = on


def write_count(ticket_id: str) -> int:
    with _lock:
        return _writes.get(ticket_id, 0)


def set_status(ticket_id: str, status: str) -> None:
    """測試用：模擬工單在 OA 端被別人改了狀態（"已完成" 會讓它從待辦消失）。"""
    with _lock:
        _status[ticket_id] = status


def current(ticket_id: str, count: int = 50) -> dict | None:
    """OA 端這張工單現在的樣子；已不在待辦就回 None。"""
    with _lock:
        if _sim["read_error"]:
            raise ConnectionError("OA 讀取工單逾時")
        if ticket_id in _done or _status.get(ticket_id) == "已完成":
            return None
        t = next((x for x in _tickets(count) if x["id"] == ticket_id), None)
        if t and ticket_id in _status:
            t = {**t, "status": _status[ticket_id]}
        if t and ticket_id in _node:
            t = {**t, "node": _node[ticket_id]}
        return t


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
            "node": NODES[i % len(NODES)],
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
            items = []
            for t in _tickets(int(ctx.config.get("count", 8))):
                st = _status.get(t["id"], t["status"])
                if t["id"] in _done or st == "已完成":
                    continue
                items.append({**t, "status": st, "node": _node.get(t["id"], t["node"])})
        want = task.params.get("status")
        if want and want != "all":
            items = [x for x in items if x["status"] == want]
        return Success(data={"items": items, "total": len(items)}, message=f"取得 {len(items)} 筆工單")


def verify_before_submit(task: Task) -> Failure | None:
    """正式送出前再讀一次 OA：核對單號、目前狀態、預期流程節點。不一致或讀不到都不送。"""
    tid = task.params.get("ticket_id")
    want_status, want_node = task.params.get("status"), task.params.get("node")
    if not tid or not want_status or not want_node:
        return Failure("缺少單號／預期狀態／預期流程節點，無法確認，未送出")
    try:
        now_t = current(tid)
    except Exception as e:
        return Failure(f"{tid} 無法確認目前狀態（{type(e).__name__}: {e}），未送出")
    if now_t is None:
        return Failure(f"{tid} 已不在待辦（可能已被處理），未送出")
    if now_t["id"] != tid:
        return Failure(f"讀到的單號 {now_t['id']} 和 {tid} 不符，未送出")
    if now_t["status"] != want_status:
        return Failure(f"{tid} 狀態已變更：{want_status} → {now_t['status']}，未送出")
    if now_t.get("node") != want_node:
        return Failure(f"{tid} 流程節點已變更：{want_node} → {now_t.get('node')}，未送出")
    if now_t["status"] == "退回":
        return Failure(f"{tid} 已被退回，需要人工處理")
    return None


class MockOAApprove(Service):
    """自動過流程（寫入類，services.yaml 要設 write: true）。

    送出前核對單號、狀態、流程節點；送出後若逾時，check_outcome 以唯讀方式查明是否已寫入。
    """

    def run(self, task: Task, ctx: ServiceContext):
        tid = task.params["ticket_id"]
        for step in ("開啟工單", "檢查目前狀態", "填寫意見"):
            if ctx.sleep(float(ctx.config.get("step_sec", 0.4))):
                return self.cancelled_result()
            ctx.log.info("%s：%s", tid, step)
            if step == "檢查目前狀態":
                bad = verify_before_submit(task)
                if bad:
                    return bad
        if ctx.dry_run:  # 試跑：檢查都做，但不真的送出
            return Success(data={"ticket_id": tid, "result": "dry-run"}, message=f"（試跑）{tid} 可以過流程")
        if ctx.cancelled():
            return self.cancelled_result()
        # 送出前最後一次核對（中間可能有人動過）
        bad = verify_before_submit(task)
        if bad:
            return bad
        ctx.log.info("%s：送出簽核（idempotency_key=%s）", tid, ctx.idempotency_key[:8])
        with _lock:
            _done.add(tid)
            _writes[tid] = _writes.get(tid, 0) + 1
            timeout = _sim["timeout_after_write"] > 0
            if timeout:
                _sim["timeout_after_write"] -= 1
        if timeout:
            raise TimeoutError("送出後等待 OA 回覆逾時")
        return Success(data={"ticket_id": tid, "result": "已送出"}, message=f"{tid} 已自動過流程")

    def check_outcome(self, task: Task, ctx: ServiceContext) -> str | None:
        """唯讀查明：已過流程 → written；還在待辦 → not_written；查不到 → None（不確定）。"""
        tid = task.params["ticket_id"]
        try:
            with _lock:
                if _sim["read_error"]:
                    return None
                if tid in _done:
                    return "written"
            return "not_written" if current(tid) is not None else None
        except Exception:
            return None


class MockOADownload(Service):
    """下載工單附件：在下載資料夾寫一個假檔案。"""

    def run(self, task: Task, ctx: ServiceContext):
        tid = task.params["ticket_id"]
        if ctx.sleep(float(ctx.config.get("delay_sec", 0.6))):
            return self.cancelled_result()
        folder = Path(ctx.settings["download_dir"]) / date.today().isoformat()
        safe = "".join(c for c in str(task.params.get("title", "")) if c not in '\\/:*?"<>|')
        path = folder / f"{tid}_{safe or 'attachment'}.txt"
        if ctx.dry_run:
            return Success(data={"ticket_id": tid, "path": str(path)}, message=f"（試跑）會下載到 {path.name}")
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"工單 {tid}\n主旨：{task.params.get('title', '')}\n申請人：{task.params.get('applicant', '')}\n"
            f"（mock 附件，公司版會是實際下載的檔案）\n", encoding="utf-8")
        return Success(data={"ticket_id": tid, "path": str(path)}, message=f"已下載 {path.name}")
