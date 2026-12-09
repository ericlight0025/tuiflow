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
