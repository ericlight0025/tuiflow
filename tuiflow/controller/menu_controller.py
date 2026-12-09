"""依 YAML 決定：進子選單、跳表單、確認、送出任務或開內建畫面。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable

from tuiflow.errors import BatchAlreadyRunning, TuiflowError
from tuiflow.storage.config_loader import MenuItem
from tuiflow.tasks.engine import Engine
from tuiflow.tasks.models import Batch, Task

if TYPE_CHECKING:
    from tuiflow.app import TuiflowApp


class MenuController:
    def __init__(self, app: "TuiflowApp", engine: Engine) -> None:
        self.app = app
        self.engine = engine

    def activate(self, item: MenuItem, crumbs: list[str]) -> None:
        from tuiflow.views.menu_screen import MenuScreen

        if item.type == "submenu":
            self.app.push_screen(MenuScreen(item.items, [*crumbs, item.label]))
        elif item.type == "view":
            {"history": self.app.action_history, "schedule": self.app.action_schedule,
             "settings": self.app.action_settings}[item.view]()
        else:
            self.start(item)

    def start(self, item: MenuItem, initial: dict | None = None, *, force_dry: bool = False) -> None:
        """service / batch：擋重複 → 表單 → 確認 → 送出。"""
        from tuiflow.views.form_screen import FormScreen

        if item.type == "batch" and self.engine.batch_running(item.path):
            self.app.notify(f"「{item.label}」執行中，請等它結束", severity="warning")
            return
        if item.fields:
            self.app.push_screen(FormScreen(item, initial or {}),
                                 lambda p: p is not None and self._confirm(item, p, force_dry=force_dry))
        else:
            self._confirm(item, dict(initial or {}), force_dry=force_dry)

    def _confirm(self, item: MenuItem, params: dict, *, force_dry: bool = False, raw: bool = False) -> None:
        from tuiflow.views.confirm_screen import ConfirmScreen

        dry_mode = force_dry or self.app.dry_run
        if item.confirm or force_dry:
            steps = "、".join(self.engine.config.label_of(s["service"]) for s in item.steps)
            msg = f"確定執行「{item.label}」？" + (f"\n\n步驟：{steps}" if steps else "")
            if force_dry:
                msg += "\n\n原紀錄是試跑，這次也用試跑。"
            self.app.push_screen(ConfirmScreen(msg, allow_dry=True, dry_mode=dry_mode),
                                 lambda r: r and self.submit(item, params, dry=r == "dry" or force_dry, raw=raw))
        else:
            self.submit(item, params, raw=raw)

    def submit(self, item: MenuItem, params: dict, dry: bool = False, raw: bool = False) -> None:
        try:
            n = item.repeat if item.type == "service" and not raw else 1
            if n > 1:
                self.engine.submit_group(item, [dict(params)] * n, [f"{item.label} #{i + 1}" for i in range(n)],
                                         dry_run=dry)
            else:
                self.engine.submit(item, params, dry_run=dry, raw=raw)
        except BatchAlreadyRunning as e:
            self.app.notify(str(e), severity="warning")
            return
        except TuiflowError as e:
            self.app.notify(str(e), severity="error")
            return
        n = f" ×{item.repeat}" if item.repeat > 1 else ""
        self.app.notify(f"已排入：{item.label}{n}（佇列 {self.engine.queued}）", timeout=2)
        self.app.refresh_status()

    def run_action(self, action: MenuItem, rows: list[dict], id_key: str,
                   on_submitted: Callable[[list[str]], None] | None = None, notes: list[str] | None = None) -> None:
        """主畫面清單動作：每一列排一個任務（列資料當參數，action.params 可用 {欄位}）。"""
        ids = [str(r.get(id_key, "")) for r in rows]

        def go(result: bool | str = True) -> None:
            if not result:
                return
            dry = result == "dry"
            task_ids = []
            try:
                _, tasks = self.engine.submit_group(action, [dict(r) for r in rows],
                                                    [f"{action.label} {rid}" for rid in ids], dry_run=dry,
                                                    label=f"{action.label} ×{len(rows)}", source="ticket")
                task_ids = [t.id for t in tasks]
            except (TuiflowError, KeyError) as e:
                self.app.notify(f"{action.label} 排入失敗：{e}", severity="error")
            if task_ids:
                self.app.notify(f"已排入：{action.label} ×{len(task_ids)}（佇列 {self.engine.queued}）", timeout=3)
                self.app.refresh_status()
                if on_submitted:
                    on_submitted(task_ids)

        if action.confirm or notes:  # 狀態有變動時一定讓你確認
            from tuiflow.views.confirm_screen import ConfirmScreen
            preview = "、".join(ids[:5]) + (f" … 共 {len(ids)} 張" if len(ids) > 5 else "")
            changed = ("\n\n與畫面上的資料不同（已用 OA 最新狀態）：\n" + "\n".join(f"・{n}" for n in notes[:8])
                       + (f"\n… 還有 {len(notes) - 8} 筆" if len(notes) > 8 else "")) if notes else ""
            self.app.push_screen(ConfirmScreen(f"確定對 {len(ids)} 張執行「{action.label}」？\n\n{preview}{changed}",
                                               allow_dry=True, dry_mode=self.app.dry_run), go)
        else:
            go()

    def rerun(self, obj: Task | Batch) -> None:
        """以原任務保存的（非敏感）參數重跑；試跑紀錄重跑仍是試跑；有 secret 欄位就重開表單補填。"""
        item = self.engine.config.find_item(obj.menu_key) if obj.menu_key else None
        if item is None or item.type not in ("service", "batch"):
            self.app.notify("找不到原本的選單項目，無法重跑", severity="error")
            return
        if isinstance(obj, Task) and obj.batch_id:
            obj = self.engine.get(obj.batch_id) or obj  # 步驟列 → 重跑整個批次
        # 核對目前綁定的服務：選單改綁別的服務就不用舊參數硬跑
        if isinstance(obj, Task) and item.type == "service" and item.service != obj.service_id:
            self.app.notify(f"「{item.label}」現在綁定 {item.service}，原紀錄是 {obj.service_id}，不能重跑",
                            severity="error")
            return
        if isinstance(obj, Batch) and (item.type != "batch" or
                                       [s["service"] for s in item.steps] != [s["service"] for s in obj.steps]):
            self.app.notify(f"「{item.label}」的步驟已變更，不能用舊紀錄重跑", severity="error")
            return
        params = dict(obj.params)  # DB 只存非敏感參數
        if item.secret_keys:
            keep = {f.name for f in item.fields}
            self.start(item, {k: v for k, v in params.items() if k in keep},
                       force_dry=obj.dry_run)  # 密碼類欄位沒存，要重新輸入
        elif item.type == "batch" and self.engine.batch_running(item.path):
            self.app.notify(f"「{item.label}」執行中，請等它結束", severity="warning")
        else:
            self._confirm(item, params, force_dry=obj.dry_run, raw=item.type == "service")
