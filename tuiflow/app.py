"""Textual App 進入點：接 Engine 事件、註冊 keys.yaml 的快速鍵。"""
from __future__ import annotations

import logging
from pathlib import Path

from textual.app import App
from textual.message import Message
from textual.screen import ModalScreen

from tuiflow.controller.menu_controller import MenuController
from tuiflow import logging_setup
from tuiflow.errors import ConfigError
from tuiflow.sanitize import clean_text
from tuiflow.storage.config_loader import AppConfig, load_config
from tuiflow.tasks.engine import Engine
from tuiflow.tasks.events import BATCH_UPDATED, GROUP_DONE, TASK_UPDATED
from tuiflow.tasks.models import Batch, RecoveryReport, Task, TaskState
from tuiflow.views.history_screen import HistoryScreen
from tuiflow.views.menu_screen import MenuScreen
from tuiflow.views.status_bar import QueuePanel, StatusBar
from tuiflow.views.ticket_panel import TicketPanel

log = logging.getLogger("tuiflow.app")


class TaskUpdated(Message):
    def __init__(self, task: Task) -> None:
        super().__init__()
        self.task = task


class BatchUpdated(Message):
    def __init__(self, batch: Batch) -> None:
        super().__init__()
        self.batch = batch


class GroupDone(Message):
    def __init__(self, summary: dict) -> None:
        super().__init__()
        self.summary = summary


class TuiflowApp(App):
    TITLE = "tuiflow"
    CSS = """
    Screen { background: $background; }
    """

    @property
    def dry_run(self) -> bool:
        """試跑開關放在 Engine，所有提交路徑（含排程）一致。"""
        return self.engine.dry_run

    @dry_run.setter
    def dry_run(self, value: bool) -> None:
        self.engine.dry_run = bool(value)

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
        engine.bus.subscribe(GROUP_DONE, lambda p: self.post_message(GroupDone(p)))
        self._mtimes = self._config_mtimes()

    def bind(self, keys: str, action: str, **kw) -> None:  # type: ignore[override]
        self._dyn_keys = getattr(self, "_dyn_keys", [])
        self._dyn_keys.extend(k.strip() for k in keys.split(","))
        super().bind(keys, action, **kw)

    def _register_keys(self) -> None:
        for key in getattr(self, "_dyn_keys", []):  # 熱重載：先拿掉舊的動態鍵
            self._bindings.key_to_bindings.pop(key, None)
        self._dyn_keys = []
        k = self.config.keys.global_keys
        self.bind(",".join(k["history"]), "history", description="歷史")
        self.bind(",".join(k["cancel"]), "cancel_task", description="取消")
        self.bind(",".join(k["home"]), "home", description="主選單")
        self.bind(",".join(k["quit"]), "quit", description="離開")
        self.bind(",".join(k["back"]), "back", description="返回", show=False)
        if self.config.home_panel:
            self.bind(",".join(k["refresh"]), "refresh", description="重新整理")
        self.bind(",".join(k["dry_run"]), "toggle_dry_run", description="試跑")
        self.bind(",".join(k["schedule"]), "schedule", description="排程")
        self.bind(",".join(k["settings"]), "settings", description="設定")
        self.bind(",".join(k["reload"]), "reload", description="重載設定", show=False)
        self.bind(",".join(k["theme"]), "cycle_theme", description="主題", show=False)
        for sc in self.config.keys.shortcuts:
            self.bind(sc.key, f"shortcut('{sc.run}')", description=sc.label, show=False)

    def on_mount(self) -> None:
        self.apply_logging(self.config.settings)
        self.theme = self.config.settings.get("theme") or "textual-dark"
        self.push_screen(MenuScreen(self.config.menu, [self.config.title]))
        self.engine.start()
        rl = self.config.settings["reload"]
        if rl["auto"]:
            self.set_interval(rl["check_sec"], self._check_config_changed)
        if self.recovery and self.recovery.message:
            self.last_result = (self.recovery.message, self.recovery.interrupted == 0)
            self.notify(self.recovery.message, severity="warning", timeout=8)

    def on_unmount(self) -> None:
        self.engine.stop()

    async def run_action(self, action, default_namespace=None, namespaces=None) -> bool:  # type: ignore[override]
        """DEBUG：記下按鍵觸發的動作（只記 App／畫面層的動作名稱，不記輸入的文字）。"""
        if log.isEnabledFor(logging.DEBUG):
            scr = self.screen_stack[-1] if self.screen_stack else None
            if default_namespace is None or default_namespace is self or default_namespace is scr:
                log.debug("動作 %s（畫面 %s）", action, type(scr).__name__)
        return await super().run_action(action, default_namespace, namespaces)

    def _handle_exception(self, error: Exception) -> None:
        log.critical("畫面發生未處理的例外，程式即將結束", exc_info=error)
        super()._handle_exception(error)

    def notify(self, message, *, title="", severity="information", timeout=None, markup=False):  # type: ignore[override]
        """預設關掉 markup：任務名稱、錯誤訊息裡的 [ ] 不能被當成樣式；控制字元也清掉。"""
        super().notify(clean_text(message), title=clean_text(title), severity=severity, timeout=timeout, markup=markup)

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

    def on_group_done(self, msg: GroupDone) -> None:
        g = msg.summary
        if g["total"] > 1 or g["source"] == "schedule":
            ok = g["failed"] == 0
            text = f"{g['label']}：成功 {g['done']}、失敗 {g['failed']}" + (f"、取消 {g['cancelled']}" if g["cancelled"] else "")
            self.last_result = (text, ok)
            self.notify(text, title="完成", severity="information" if ok else "warning", timeout=6)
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

    # ---------- 設定 / 熱重載 ----------

    def _config_mtimes(self) -> dict[str, float]:
        d = Path(self.config.settings["_config_dir"])
        return {p.name: p.stat().st_mtime for p in d.glob("*.yaml")}

    def _check_config_changed(self) -> None:
        now = self._config_mtimes()
        if now != self._mtimes:
            self._mtimes = now
            self.reload_config(reason="偵測到設定檔變更")

    def reload_config(self, reason: str = "") -> bool:
        try:
            new = load_config(Path(self.config.settings["_config_dir"]))
        except ConfigError as e:
            log.error("重新載入設定失敗（%s），沿用舊設定：%s", reason or "手動", e)
            self.notify(f"設定有錯，沿用舊設定：{e}", severity="error", timeout=12)
            return False
        self.config = new
        self.apply_logging(new.settings)
        log.info("已重新載入設定（%s）", reason or "手動")
        self.engine.apply_config(new)
        self.title = new.title
        self.theme = new.settings.get("theme") or "textual-dark"
        self._register_keys()
        # 回主選單並用新選單重建
        while len(self.screen_stack) > 2:
            self.pop_screen()
        self.switch_screen(MenuScreen(new.menu, [new.title]))
        self._mtimes = self._config_mtimes()
        self.notify(f"已重新載入設定{'（' + reason + '）' if reason else ''}", timeout=3)
        return True

    def apply_logging(self, settings: dict) -> None:
        """套用 log 設定（開關、等級、路徑），不用重開。檔案開不了就提示並關掉 log 檔。"""
        try:
            logging_setup.configure(settings)
        except logging_setup.LogConfigError as e:
            self.notify(f"Log 檔無法寫入，已停止寫 log：{e}", severity="error", timeout=10)

    def _update_terminal_font(self) -> None:
        """字體改了：立即寫入 Windows Terminal 的 tuiflow 設定檔，下次開啟就是新字體。"""
        import os

        if os.name != "nt":
            return
        from tuiflow.launcher import write_fragment
        w = self.config.settings["window"]
        try:
            write_fragment(self.config.root_dir.parent, w["font_face"], w["font_size"])
            self.notify("字體已寫入 Windows Terminal 設定，下次開啟生效；現在可用 Ctrl+= / Ctrl+- 縮放", timeout=6)
        except OSError as e:
            self.notify(f"寫入 Windows Terminal 設定失敗：{e}", severity="warning")

    def save_settings(self, changes: dict, job_changes: dict | None = None, *,
                      global_keys: dict | None = None, shortcuts: list | None = None,
                      action_keys: dict | None = None) -> bool:
        """寫回 settings.yaml / keys.yaml / menu.yaml 並重載；重載失敗（例如鍵衝突）就全部還原。"""
        from tuiflow.storage.settings_writer import update_action_keys, update_keys, update_settings

        d = Path(self.config.settings["_config_dir"])
        backups: dict[Path, str] = {}
        try:
            if changes or job_changes:
                backups[d / "settings.yaml"] = update_settings(d / "settings.yaml", changes, job_changes)
            if global_keys is not None or shortcuts is not None:
                backups[d / "keys.yaml"] = update_keys(d / "keys.yaml", global_keys, shortcuts)
            if action_keys:
                backups[d / "menu.yaml"] = update_action_keys(d / "menu.yaml", action_keys)
        except OSError as e:  # 磁碟滿、檔案被鎖：說明原因，不要讓整個程式結束
            log.error("設定存檔失敗：%s", e)
            self.notify(f"設定存檔失敗：{e}", severity="error", timeout=12)
            self._restore_config(backups)
            return False
        log.info("設定頁儲存：%s", ", ".join(
            [f"{k}={v}" for k, v in changes.items()] + [f"排程「{n}」{p}" for n, p in (job_changes or {}).items()]
            + (["全域鍵"] if global_keys is not None else []) + (["直達鍵"] if shortcuts is not None else [])
            + (["工單動作鍵"] if action_keys else [])))
        if self.reload_config("設定頁儲存"):
            if {"window.font_size", "window.font_face"} & set(changes):
                self._update_terminal_font()
            return True
        self._restore_config(backups)
        return False

    def _restore_config(self, backups: dict[Path, str]) -> None:
        from tuiflow.storage.settings_writer import write_text

        for p, text in backups.items():
            try:
                write_text(p, text)
            except OSError as e:
                log.error("還原 %s 失敗：%s", p.name, e)
        self._mtimes = self._config_mtimes()

    def action_reload(self) -> None:
        self.reload_config("手動")

    def action_cycle_theme(self) -> None:
        from tuiflow.settings_schema import THEMES
        from tuiflow.storage.settings_writer import update_settings
        names = [t for t in THEMES if t in self.available_themes]
        nxt = names[(names.index(self.theme) + 1) % len(names)] if self.theme in names else names[0]
        self.theme = nxt
        self.config.settings["theme"] = nxt
        log.debug("輪換主題：%s", nxt)
        try:
            update_settings(Path(self.config.settings["_config_dir"]) / "settings.yaml", {"theme": nxt})
        except OSError as e:
            log.error("主題存檔失敗：%s", e)
            self.notify(f"主題已切換，但沒有存檔：{e}", severity="warning")
        self._mtimes = self._config_mtimes()  # 自己寫的，不觸發熱重載
        self.notify(f"主題：{nxt}", timeout=2)

    def action_settings(self) -> None:
        from tuiflow.views.settings_screen import SettingsScreen
        if not self._modal_open() and not isinstance(self.screen, SettingsScreen):
            self.push_screen(SettingsScreen())

    def action_schedule(self) -> None:
        from tuiflow.views.schedule_screen import ScheduleScreen
        if not self._modal_open() and not isinstance(self.screen, ScheduleScreen):
            self.push_screen(ScheduleScreen())

    def action_toggle_dry_run(self) -> None:
        self.dry_run = not self.dry_run
        log.info("試跑模式：%s", "開" if self.dry_run else "關")
        self.notify("已切換到試跑模式：之後排入的任務都不會真的送出" if self.dry_run else "已關閉試跑模式",
                    severity="warning" if self.dry_run else "information")
        self.refresh_status()

    def action_refresh(self) -> None:
        for screen in self.screen_stack:
            for p in screen.query(TicketPanel):
                p.load(force=True)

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
