from tuiflow.services import Service, ServiceContext, Success
from tuiflow.tasks.models import Task


class MockEcho(Service):
    """把收到的參數原樣回傳。services.yaml 可設 delay_sec 模擬延遲。"""

    def run(self, task: Task, ctx: ServiceContext):
        if ctx.sleep(float(ctx.config.get("delay_sec", 0.5))):
            return self.cancelled_result()
        data = {k: v for k, v in task.params.items() if k not in task.secret_keys}
        if ctx.prev:
            data["prev"] = ctx.prev.data
        ctx.log.info("echo %s", data)
        return Success(data=data, message=f"OK：{', '.join(f'{k}={v}' for k, v in data.items() if k != 'prev') or '無參數'}")
