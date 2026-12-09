import random
import string

from tuiflow.services import Service, ServiceContext, Success
from tuiflow.tasks.models import Task


class MockSlow(Service):
    """sleep 數秒（可取消），回傳一個假單號給下一步用。

    秒數：params.seconds > services.yaml seconds > 3。
    """

    def run(self, task: Task, ctx: ServiceContext):
        seconds = float(task.params.get("seconds") or ctx.config.get("seconds", 3))
        steps = max(1, int(seconds * 10))
        for _ in range(steps):
            if ctx.sleep(seconds / steps):
                ctx.log.info("cancelled")
                return self.cancelled_result()
        order_no = "".join(random.choices(string.ascii_uppercase, k=2)) + "".join(random.choices(string.digits, k=8))
        return Success(data={"order_no": order_no, "seconds": seconds, "date": task.params.get("date")},
                       message=f"花了 {seconds:g} 秒，產生單號 {order_no}")
