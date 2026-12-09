from tuiflow.services import Service, ServiceContext, Success
from tuiflow.tasks.models import Task, now


class MockNoop(Service):
    """空服務：什麼都不做，只回報被觸發的時間。給定時批次驗證排程用。"""

    def run(self, task: Task, ctx: ServiceContext):
        if ctx.sleep(float(ctx.config.get("delay_sec", 0.2))):
            return self.cancelled_result()
        t = now().strftime("%Y-%m-%d %H:%M:%S")
        return Success(data={"triggered_at": t, "job": task.params.get("_job")}, message=f"空服務於 {t} 執行")
