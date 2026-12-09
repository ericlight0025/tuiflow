import threading

from tuiflow.services import Failure, Service, ServiceContext, Success
from tuiflow.tasks.models import Task

_lock = threading.Lock()
_calls: dict[str, int] = {}


class MockFlaky(Service):
    """每個任務前 fail_times 次回傳可重試的失敗，之後成功。用來看自動重試。"""

    def run(self, task: Task, ctx: ServiceContext):
        if ctx.sleep(float(ctx.config.get("delay_sec", 0.3))):
            return self.cancelled_result()
        with _lock:
            n = _calls[task.id] = _calls.get(task.id, 0) + 1
        if n <= int(ctx.config.get("fail_times", 2)):
            if ctx.config.get("raise"):
                raise ConnectionError("連線被重設（模擬）")
            return Failure(f"OA 暫時無回應（模擬第 {n} 次）", retryable=True)
        return Success(data={"attempt": n}, message=f"第 {n} 次成功")
