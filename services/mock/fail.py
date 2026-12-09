from tuiflow.errors import AuthExpired
from tuiflow.services import Failure, Service, ServiceContext, Waiting
from tuiflow.tasks.models import Task


class MockFail(Service):
    """故意失敗。mode（params 優先，再看 services.yaml）：

    - failure（預設）：回傳 Failure
    - exception：拋出例外，驗證 Worker 會接住
    - auth：拋 AuthExpired，驗證登入失效提示
    - waiting：回傳 Waiting，v1 應記為 FAILED("waiting not supported")
    """

    def run(self, task: Task, ctx: ServiceContext):
        if ctx.sleep(float(ctx.config.get("delay_sec", 0.5))):
            return self.cancelled_result()
        mode = task.params.get("mode") or ctx.config.get("mode", "failure")
        if mode == "exception":
            raise RuntimeError("MockFail 故意拋出的例外")
        if mode == "auth":
            raise AuthExpired("HTTP 401")
        if mode == "waiting":
            return Waiting(poll_after_sec=60, token={"job": "demo"})
        return Failure("MockFail 故意失敗", retryable=True)
