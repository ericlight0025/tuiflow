"""定時批次：依 settings.yaml 的 schedule.jobs 觸發選單項目（service 或 batch）。

背景執行緒每 tick_sec 檢查一次；tick(now) 可直接呼叫（測試用）。
最後執行時間存在 state.json，重開程式不會重複觸發。
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from tuiflow.errors import BatchAlreadyRunning, TuiflowError
from tuiflow.settings_schema import DAYS
from tuiflow.storage.config_loader import MenuItem

if TYPE_CHECKING:
    from tuiflow.tasks.engine import Engine

log = logging.getLogger("tuiflow.scheduler")
LAST_KEY = "schedule.last"
LOG_KEY = "schedule.log"


def _at_today(job: dict, now: datetime) -> datetime:
    h, m = map(int, job["at"].split(":"))
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


def _slots(job: dict, now: datetime, direction: int):
    """依 days 列出 at 的時間點：direction=-1 往回（<= now）、+1 往後（> now）。"""
    base = _at_today(job, now)
    for i in range(0, 9):
        t = base + timedelta(days=i * direction)
        if DAYS[t.weekday()] not in job["days"]:
            continue
        if (direction < 0 and t <= now) or (direction > 0 and t > now):
            yield t


def last_slot(job: dict, now: datetime) -> datetime | None:
    """at 類排程最近一個 <= now 的時間點。"""
    return next(_slots(job, now, -1), None)


def next_run(job: dict, now: datetime, last: datetime | None, started: datetime,
             catch_up: bool = False) -> datetime | None:
    """下一次應觸發的時間；<= now 代表已到期還沒跑。

    程式開啟前就過去的時間點，只有 catch_up=True 才算到期。
    """
    if not job["enabled"]:
        return None
    if job.get("every_min"):
        return (last or started) + timedelta(minutes=job["every_min"])
    prev = last_slot(job, now)
    floor = last if last else (None if catch_up else started - timedelta(minutes=1))
    if prev and (floor is None or prev > floor):
        return prev
    return next(_slots(job, now, +1), None)


class Scheduler:
    def __init__(self, engine: "Engine", tick_sec: float = 15) -> None:
        self.engine = engine
        self.tick_sec = tick_sec
        self.started = datetime.now()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def opts(self) -> dict:
        return self.engine.config.settings["schedule"]

    @property
    def jobs(self) -> list[dict]:
        return self.opts.get("jobs", [])

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="tuiflow-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(2)

    def _loop(self) -> None:
        while not self._stop.wait(self.tick_sec):
            try:
                self.tick()
            except Exception:
                log.exception("scheduler tick failed")

    # ---------- 狀態 ----------

    def last_runs(self) -> dict[str, datetime]:
        raw = self.engine.state.get(LAST_KEY, {}) or {}
        return {k: datetime.fromisoformat(v) for k, v in raw.items()}

    def _mark(self, name: str, when: datetime, result: str) -> None:
        last = self.engine.state.get(LAST_KEY, {}) or {}
        last[name] = when.isoformat(timespec="seconds")
        self.engine.state.set(LAST_KEY, last)
        hist = (self.engine.state.get(LOG_KEY, []) or [])[-49:]
        hist.append({"name": name, "at": when.isoformat(timespec="seconds"), "result": result})
        self.engine.state.set(LOG_KEY, hist)

    def next_runs(self, now: datetime | None = None) -> dict[str, datetime | None]:
        now = now or datetime.now()
        last = self.last_runs()
        cu = bool(self.opts.get("catch_up"))
        return {j["name"]: next_run(j, now, last.get(j["name"]), self.started, cu) for j in self.jobs}

    # ---------- 觸發 ----------

    def tick(self, now: datetime | None = None) -> list[str]:
        """檢查並觸發到期的排程，回傳這次觸發的排程名稱。"""
        if not self.opts.get("enabled"):
            return []
        now = now or datetime.now()
        fired = []
        with self._lock:
            last = self.last_runs()
            cu = bool(self.opts.get("catch_up"))
            for job in self.jobs:
                lr = last.get(job["name"])
                if job.get("at") and job["enabled"] and not cu:
                    # 程式沒開時錯過的排程：記一筆「略過」，之後不再提
                    prev = last_slot(job, now)
                    if prev and prev < self.started - timedelta(minutes=1) and (lr is None or lr < prev):
                        self._mark(job["name"], prev, "錯過（程式未開），略過")
                        log.info("排程「%s」%s 錯過（程式未開），略過", job["name"], prev)
                        last = self.last_runs()
                        lr = last.get(job["name"])
                nxt = next_run(job, now, lr, self.started, cu)
                if nxt is None or nxt > now:
                    continue
                fired.append(job["name"])
                self._mark(job["name"], now, self.run_job(job))
        return fired

    def run_job(self, job: dict) -> str:
        eng = self.engine
        item: MenuItem | None = eng.config.find_item(job["run"])
        if item is None:
            log.error("排程「%s」找不到選單項目 %s", job["name"], job["run"])
            return f"失敗：找不到 {job['run']}"
        params = {f.name: f.default_value() for f in item.fields}
        params.update({k: (v if v != "today" else datetime.now().date().isoformat())
                       for k, v in job.get("params", {}).items()})
        params["_job"] = job["name"]
        label = f"排程：{job['name']}"
        try:
            if item.type == "batch":
                b = eng.submit(item, params, label=label)
                eng.batch_source[b.id] = "schedule"
            else:
                eng.submit_group(item, [params], [label], label=label, source="schedule")
        except BatchAlreadyRunning:
            log.info("排程「%s」略過：批次執行中", job["name"])
            return "略過：批次執行中"
        except TuiflowError as e:
            log.error("排程「%s」失敗：%s", job["name"], e)
            return f"失敗：{e}"
        except Exception as e:  # 一個排程設錯不可以擋住後面的，也要讓排程畫面看得到原因
            log.exception("排程「%s」失敗", job["name"])
            return f"失敗：參數代換失敗，找不到 {e.args[0]}" if isinstance(e, KeyError) else f"失敗：{type(e).__name__}: {e}"
        log.info("排程「%s」觸發 → %s", job["name"], job["run"])
        return "已排入"
