"""Textual App 進入點：接 Engine 事件、註冊 keys.yaml 的快速鍵。"""
from __future__ import annotations

from textual.app import App
from textual.message import Message
from textual.screen import ModalScreen

from tuiflow.controller.menu_controller import MenuController
from tuiflow.storage.config_loader import AppConfig
from tuiflow.tasks.engine import Engine
from tuiflow.tasks.events import BATCH_UPDATED, TASK_UPDATED
from tuiflow.tasks.models import Batch, RecoveryReport, Task, TaskState
from tuiflow.views.history_screen import HistoryScreen
from tuiflow.views.menu_screen import MenuScreen
from tuiflow.views.status_bar import QueuePanel, StatusBar
from tuiflow.views.ticket_panel import TicketPanel


class TaskUpdated(Message):
    def __init__(self, task: Task) -> None:
        super().__init__()
        self.task = task


class BatchUpdated(Message):
    def __init__(self, batch: Batch) -> None:
        super().__init__()
        self.batch = batch


class TuiflowApp(App):
    TITLE = "tuiflow"
    CSS = """
    Screen { background: $background; }
    """

    def __init__(self, config: AppConfig, engine: Engine, recovery: RecoveryReport | None = None) -> None:
        super().__init__()
        self.config = config
        self.engine = engine
        self.recovery = recovery
        self.controller = MenuController(self, engine)
        self.last_result: tuple[str, bool] | None = None
        self.title = config.title
        self.sub_title = "tuiflow"
        self._register_keys()
        # Worker 執行緒 → post_message 是 thread-safe 的
        engine.bus.subscribe(TASK_UPDATED, lambda p: self.post_message(TaskUpdated(p["task"])))
        engine.bus.subscribe(BATCH_UPDATED, lambda p: self.post_message(BatchUpdated(p["batch"])))

    def _register_keys(self) -> None:
        k = self.config.keys.global_keys
        self.bind(",".join(k["history"]), "history", description="歷史")
        self.bind(",".join(k["cancel"]), "cancel_task", description="取消")
        self.bind(",".join(k["home"]), "home", description="主選單")
        self.bind(",".join(k["quit"]), "quit", description="離開")
        self.bind(",".join(k["back"]), "back", description="返回", show=False)
        if self.config.home_panel:
            self.bind(",".join(k["refresh"]), "refresh", description="重新整理")
        for sc in self.config.keys.shortcuts:
            self.bind(sc.key, f"shortcut('{sc.run}')", description=sc.label, show=False)

    def on_mount(self) -> None:
        self.theme = self.config.settings.get("theme") or "textual-dark"
        self.push_screen(MenuScreen(self.config.menu, [self.config.title]))
        self.engine.start()
        if self.recovery and self.recovery.message:
            self.last_result = (self.recovery.message, self.recovery.interrupted == 0)
            self.notify(self.recovery.message, severity="warning", timeout=8)

    def on_unmount(self) -> None:
        self.engine.stop()

    def notify(self, message, *, title="", severity="information", timeout=None, markup=False):  # type: ignore[override]
        """預設關掉 markup：任務名稱、錯誤訊息裡的 [ ] 不能被當成樣式。"""
        super().notify(message, title=title, severity=severity, timeout=timeout, markup=markup)

    # ---------- 事件 ----------

    def refresh_status(self) -> None:
        for screen in self.screen_stack:
            for w in screen.query(StatusBar):
                w.refresh_from()
            for w in screen.query(QueuePanel):
                w.refresh_from()

    def on_task_updated(self, msg: TaskUpdated) -> None:
        t = msg.task
        if t.state.is_terminal and not t.batch_id:
            ok = t.state == TaskState.DONE
            text = f"{t.label}：{t.message or '完成'}" if ok else f"{t.label} {state_label(t.state)}：{t.reason}"
            self.last_result = (text, ok)
            self.notify(text, severity="information" if ok else "error", timeout=4 if ok else 8)
        self._after_update()

    def on_batch_updated(self, msg: BatchUpdated) -> None:
        b = msg.batch
        if b.state.is_terminal:
            ok = b.state == TaskState.DONE
            text = f"{b.label}：全部 {len(b.steps)} 步完成" if ok else f"{b.label}：{b.reason}"
            self.last_result = (text, ok)
            self.notify(text, title="批次", severity="information" if ok else "error", timeout=5 if ok else 10)
        self._after_update()

    def _after_update(self) -> None:
        self.refresh_status()
        for screen in self.screen_stack:
            for p in screen.query(TicketPanel):
                p.check_waiting()
        if isinstance(self.screen, HistoryScreen):
            self.screen.reload()

    # ---------- actions ----------

    def _modal_open(self) -> bool:
        return isinstance(self.screen, ModalScreen)

    def action_history(self) -> None:
        if not self._modal_open() and not isinstance(self.screen, HistoryScreen):
            self.push_screen(HistoryScreen())

    def action_cancel_task(self) -> None:
        cur = self.engine.current
        if self.engine.cancel():
            self.notify(f"已要求取消：{cur.label if cur else ''}", severity="warning")
        else:
            self.notify("目前沒有執行中的任務")

    def action_refresh(self) -> None:
        for screen in self.screen_stack:
            for p in screen.query(TicketPanel):
                p.load()

    def action_home(self) -> None:
        if self._modal_open():
            return
        while len(self.screen_stack) > 2:
            self.pop_screen()

    def action_back(self) -> None:
        scr = self.screen
        if isinstance(scr, HistoryScreen):
            scr.action_back()
        elif isinstance(scr, MenuScreen):
            scr.go_back()

    def action_shortcut(self, path: str) -> None:
        if self._modal_open():
            return
        item = self.config.find_item(path)
        if item is None:
            return
        # 讓麵包屑正確：先回主選單，再一路開到該項目的上一層
        self.action_home()
        crumbs = [self.config.title]
        items = self.config.menu
        keys = path.split(".")
        for k in keys[:-1]:
            parent = next(i for i in items if i.key == k)
            crumbs.append(parent.label)
            items = parent.items
            self.push_screen(MenuScreen(items, list(crumbs)))
        self.controller.activate(item, crumbs)


def state_label(state: TaskState) -> str:
    return {TaskState.FAILED: "失敗", TaskState.CANCELLED: "已取消"}.get(state, str(state))
