"""最小 EventBus：Worker 執行緒 publish，App 訂閱後轉成 Textual 訊息。"""
from __future__ import annotations

import logging
import threading
from collections import defaultdict
from typing import Callable

TASK_UPDATED = "task.updated"
BATCH_UPDATED = "batch.updated"
GROUP_DONE = "group.done"  # 同一次操作排入的多個任務全部結束

log = logging.getLogger(__name__)


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable[[dict], None]]] = defaultdict(list)
        self._lock = threading.Lock()

    def subscribe(self, topic: str, handler: Callable[[dict], None]) -> None:
        with self._lock:
            self._handlers[topic].append(handler)

    def publish(self, topic: str, payload: dict) -> None:
        with self._lock:
            handlers = list(self._handlers.get(topic, ()))
        for h in handlers:
            try:
                h(payload)
            except Exception:  # 訂閱者出錯不能拖垮 Worker
                log.exception("event handler failed: %s", topic)
