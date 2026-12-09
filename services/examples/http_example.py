"""API 類服務範本（HttpService）。

services.company.yaml:
  query_order:
    class: services.company.orders:QueryOrder
    auth: corp_sso
    base_url: https://erp.example.local/api
    timeout_sec: 30
"""
from tuiflow.services import Failure, Success
from tuiflow.services.http_base import HttpService


class QueryOrder(HttpService):
    def run(self, task, ctx):
        order_no = task.params["order_no"]
        with self.client(ctx) as c:
            resp = self.check(c.get(f"/orders/{order_no}"))  # 401/403 → AuthExpired
        body = resp.json()
        if not body.get("found"):
            return Failure(f"查無單號 {order_no}")
        # data 會存進歷史，批次下一步可用 {prev.status}
        return Success(data={"order_no": order_no, "status": body["status"]}, message=f"{order_no}：{body['status']}")


class OATickets(HttpService):
    """範本：主畫面 OA 工單清單（menu.yaml 的 home_panel.service）。目前實際使用 services.mock.oa:MockOATickets。

    services.company.yaml:
      oa_tickets:
        class: services.company.oa:OATickets
        auth: corp_sso
        base_url: https://oa.example.local/api
        path: /workflow/my-tasks
    回傳 Success.data = {"items": [ {欄位: 值, ...}, ... ]}，欄位名要對上 home_panel.columns 的 key。
    """

    def run(self, task, ctx):
        with self.client(ctx) as c:
            resp = self.check(c.get(ctx.config.get("path", "/tasks"), params=task.params))
        rows = resp.json()  # 依公司 API 實際格式轉換
        items = [{"id": r["formNo"], "title": r["subject"], "applicant": r["applicant"],
                  "status": r["status"], "due": r.get("dueDate", "")} for r in rows]
        return Success(data={"items": items}, message=f"取得 {len(items)} 筆工單")
