"""主畫面清單（例如 OA 工單）：啟動時呼叫 home_panel.service 取資料。

- 快取：啟動先顯示上次的清單（灰色），背景再抓新的；TTL 內自動更新不重打 API，按 r 一定重抓。
- 篩選：/ 輸入關鍵字（空白分隔，全部符合才顯示），可記住上次條件。
- 選取：空白鍵選取、* 全選（只對目前這一頁看得到的列）。
- 分頁：settings.yaml 的 ticket_panel.page_size，[ ] 換頁。
- 動作：YAML actions。清單不是剛抓的就先重抓比對，被處理掉或狀態改變的工單會列出來再確認。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Callable

from rich.text import Text
from textual import events
from textual.containers import Vertical
from textual.widgets import DataTable, Input, Static

from tuiflow.sanitize import clean_data
from tuiflow.tasks.models import Success
from tuiflow.tasks.template import render

if TYPE_CHECKING:
    from tuiflow.app import TuiflowApp

STATUS_STYLE = {"退回": "bold red", "待簽核": "yellow", "處理中": "cyan", "已完成": "green"}
CACHE_KEY = "home_panel.cache"
log = logging.getLogger("tuiflow.tickets")
FILTER_KEY = "home_panel.filter"


def match(row: dict, terms: list[str]) -> bool:
    hay = " ".join(str(v) for v in row.values()).lower()
    return all(t in hay for t in terms)


class TicketPanel(Vertical):
    DEFAULT_CSS = """
    TicketPanel { height: 1fr; border: round $secondary; padding: 0 1; margin-top: 1; }
    TicketPanel #tp-title { height: 1; }
    TicketPanel #tp-filter { display: none; }
    TicketPanel #tp-filter.-show { display: block; }
    TicketPanel DataTable { height: 1fr; }
    TicketPanel #tp-hint { height: auto; color: $text-muted; }
    """

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict] = []
        self.selected: set[str] = set()
        self.waiting: dict[str, str] = {}  # task id → 列 key；全部結束後自動重抓
        self.loading = False
        self.stale = False  # 目前顯示的是快取
        self.updated_at: datetime | None = None  # 資料的時間（快取時是快取的時間）
        self.fetched_at: datetime | None = None  # 這次執行真的從 API 抓到的時間
        self.error: str | None = None
        self.filter_text = ""
        self.page = 0
        self._after_fetch: list[Callable[[bool], None]] = []

    @property
    def tapp(self) -> "TuiflowApp":
        return self.app  # type: ignore[return-value]

    @property
    def panel(self):
        return self.tapp.config.home_panel

    @property
    def opts(self) -> dict:
        return self.tapp.config.settings["ticket_panel"]

    @property
    def state(self):
        return self.tapp.engine.state

    def compose(self):
        yield Static(id="tp-title")
        yield Input(placeholder="篩選：關鍵字，空白分隔（Enter 套用、Esc 清除）", id="tp-filter")
        yield DataTable(cursor_type="row", zebra_stripes=True, id="tp-table")
        yield Static(self._hint(), id="tp-hint")

    def on_mount(self) -> None:
        t = self.query_one(DataTable)
        t.add_column("", width=2, key="_sel")
        for c in self.panel.columns:
            t.add_column(c.label, width=c.width, key=c.key)
        if self.opts["remember_filter"]:
            self.filter_text = self.state.get(FILTER_KEY, "") or ""
            if self.filter_text:
                inp = self.query_one("#tp-filter", Input)
                inp.value = self.filter_text
                inp.add_class("-show")
        cache = self.state.get(CACHE_KEY) if self.opts["show_cache_on_start"] else None
        if cache and cache.get("service") == self.panel.service:
            self.rows = clean_data(cache.get("rows", []))  # 舊版存的快取可能還有控制碼
            self.updated_at = datetime.fromisoformat(cache["at"])
            self.stale = True
            self._rebuild()
        self._title()
        self.load(force=True)
        if self.panel.refresh_sec:
            self.set_interval(self.panel.refresh_sec, lambda: self.load(force=False))

    def _hint(self) -> Text:
        t = Text()
        for k, label in (("Tab", "切換"), ("空白", "選取"), ("*", "全選本頁"), ("/", "篩選"), ("[ ]", "換頁")):
            t.append(k, "bold")
            t.append(f" {label}  ")
        for a in self.panel.actions:
            t.append(a.key, "bold")
            t.append(f" {a.label}  ")
        if self.panel.on_select_run:
            item = self.tapp.config.find_item(self.panel.on_select_run)
            t.append("Enter", "bold")
            t.append(f" {item.label if item else ''}  ")
        t.append(self.tapp.config.keys.first("refresh"), "bold")
        t.append(" 重新整理")
        return t

    def _title(self) -> None:
        t = Text()
        t.append(self.panel.title, "bold")
        vis = self.visible_rows()
        t.append(f"（{len(vis)}/{len(self.rows)}）" if self.filter_text else f"（{len(self.rows)}）")
        if self.pages() > 1:
            t.append(f"  第 {self.page + 1}/{self.pages()} 頁", "bold")
        if self.filter_text:
            t.append(f"  篩選：{self.filter_text}", "bold yellow")
        if self.selected:
            t.append(f"  已選 {len(self.selected)}", "bold magenta")
        if self.loading:
            t.append("  載入中…", "cyan")
        if self.error:
            t.append(f"  取得失敗：{self.error}", "bold red")
        if self.stale and self.updated_at:
            t.append(f"  快取 {self.updated_at:%H:%M}", "bold black on yellow")
        elif self.updated_at and not self.loading:
            t.append(f"  更新於 {self.updated_at:%H:%M:%S}", "dim")
        if self.waiting:
            t.append(f"  處理中 {len(self.waiting)} 筆", "yellow")
        self.query_one("#tp-title", Static).update(t)

    # ---------- 取資料 ----------

    def is_fresh(self) -> bool:
        ttl = self.opts["cache_ttl_sec"]
        return (not self.stale and self.fetched_at is not None and ttl > 0
                and (datetime.now() - self.fetched_at).total_seconds() < ttl)

    def load(self, force: bool = True, then: Callable[[bool], None] | None = None) -> None:
        """force=False 時，TTL 內不重打 API。then(ok) 在抓完後呼叫。"""
        if not force and self.is_fresh():
            log.debug("工單清單用快取（%s 抓的，%d 筆）", self.fetched_at, len(self.rows))
            if then:
                then(True)
            return
        log.debug("重抓工單清單（%s）", "強制" if force else "快取過期")
        if then:
            self._after_fetch.append(then)
        if self.loading:
            return
        self.loading = True
        self._title()
        self.run_worker(self._fetch, thread=True, exclusive=True, group="home-panel")

    def _fetch(self) -> None:
        res = self.tapp.engine.fetch(self.panel.service, self.panel.params)
        self.app.call_from_thread(self._show, res)

    def _show(self, res) -> None:
        self.loading = False
        ok = isinstance(res, Success)
        if ok:
            data = res.data.get(self.panel.items_key, [])
            self.rows = [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
            self.error = None
            self.stale = False
            self.updated_at = self.fetched_at = datetime.now()
            self.selected &= {self.row_key(r) for r in self.rows}
            if self.opts["cache_ttl_sec"] > 0 or self.opts["show_cache_on_start"]:
                self.state.set(CACHE_KEY, {"service": self.panel.service, "at": self.updated_at.isoformat(),
                                           "rows": self.rows})
            self._rebuild()
            log.info("工單清單 %d 筆", len(self.rows))
        else:
            self.error = res.reason
            log.warning("工單清單取得失敗：%s", res.reason)
        self._title()
        callbacks, self._after_fetch = self._after_fetch, []
        for cb in callbacks:
            cb(ok)

    def invalidate(self) -> None:
        self.fetched_at = None

    # ---------- 畫表 ----------

    def row_key(self, row: dict) -> str:
        return str(row.get(self.panel.columns[0].key, id(row)))

    def visible_rows(self) -> list[dict]:
        terms = [t.lower() for t in self.filter_text.split()]
        return [r for r in self.rows if match(r, terms)] if terms else list(self.rows)

    @property
    def page_size(self) -> int:
        return max(1, int(self.opts.get("page_size", 20)))

    def pages(self) -> int:
        return max(1, -(-len(self.visible_rows()) // self.page_size))

    def page_rows(self) -> list[dict]:
        self.page = min(self.page, self.pages() - 1)
        s = self.page * self.page_size
        return self.visible_rows()[s:s + self.page_size]

    def turn_page(self, delta: int) -> None:
        new = min(max(self.page + delta, 0), self.pages() - 1)
        if new != self.page:
            self.page = new
            self._rebuild()
            self.query_one(DataTable).move_cursor(row=0)
            self._title()

    def _rebuild(self) -> None:
        t = self.query_one(DataTable)
        keep = t.cursor_row
        t.clear()
        busy_keys = set(self.waiting.values())
        for r in self.page_rows():
            k = self.row_key(r)
            sel = k in self.selected
            if sel:
                mark = Text("●", "bold magenta")
            elif k in busy_keys:
                mark = Text("⋯", "bold yellow")
            else:
                mark = Text("")
            cells = [mark]
            for c in self.panel.columns:
                v = str(r.get(c.key, ""))
                style = "dim" if self.stale else STATUS_STYLE.get(v, "bold magenta" if sel else "")
                cells.append(Text(v, style=style))
            t.add_row(*cells, key=k)
        if t.row_count:
            t.move_cursor(row=min(max(keep, 0), t.row_count - 1))

    # ---------- 互動 ----------

    def current_row(self) -> dict | None:
        t = self.query_one(DataTable)
        if not t.row_count:
            return None
        key = t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
        return next((r for r in self.rows if self.row_key(r) == key), None)

    def toggle_current(self) -> None:
        r = self.current_row()
        if r is None:
            return
        self.selected ^= {self.row_key(r)}
        t = self.query_one(DataTable)
        row = t.cursor_row
        self._rebuild()
        t.move_cursor(row=min(row + 1, t.row_count - 1))
        self._title()

    def toggle_all(self) -> None:
        keys = {self.row_key(r) for r in self.page_rows()}
        self.selected = self.selected - keys if keys and self.selected >= keys else self.selected | keys
        self._rebuild()
        self._title()

    def targets(self) -> list[dict]:
        if self.selected:
            return [r for r in self.rows if self.row_key(r) in self.selected]
        r = self.current_row()
        return [r] if r else []

    def set_filter(self, text: str) -> None:
        self.filter_text = text.strip()
        self.page = 0
        if self.opts["remember_filter"]:
            self.state.set(FILTER_KEY, self.filter_text or None)
        inp = self.query_one("#tp-filter", Input)
        inp.value = self.filter_text
        inp.set_class(bool(self.filter_text), "-show")
        self._rebuild()
        self._title()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.set_filter(event.value)
        self.query_one(DataTable).focus()

    def on_key(self, event: events.Key) -> None:
        inp = self.query_one("#tp-filter", Input)
        if inp.has_focus:
            if event.key == "escape":
                event.stop()
                self.set_filter("")
                self.query_one(DataTable).focus()
            return
        if not self.query_one(DataTable).has_focus:
            return
        if event.key == "space":
            event.stop()
            self.toggle_current()
        elif event.key == "asterisk" or event.character == "*":
            event.stop()
            self.toggle_all()
        elif event.key in ("left_square_bracket", "right_square_bracket") or event.character in ("[", "]"):
            event.stop()
            self.turn_page(-1 if (event.key == "left_square_bracket" or event.character == "[") else 1)
        elif event.key == "slash":
            event.stop()
            inp.add_class("-show")
            inp.focus()
        else:
            act = next((a for a in self.panel.actions if a.key == event.key), None)
            if act:
                event.stop()
                self.run_action(act)

    def run_action(self, act) -> None:
        rows = self.targets()
        if not rows:
            self.app.notify("清單是空的", severity="warning")
            return
        if self.is_fresh():
            self._submit(act, rows, [])
            return
        # 清單是快取或已過 TTL：先重抓，以 OA 當下狀態為準
        old = {self.row_key(r): dict(r) for r in rows}
        self.app.notify("先重新取得工單最新狀態…", timeout=2)

        def after(ok: bool) -> None:
            if not ok:
                self.app.notify(f"無法取得最新狀態，已取消「{act.label}」：{self.error}", severity="error")
                return
            now_rows = {self.row_key(r): r for r in self.rows}
            valid, notes = [], []
            for k, before in old.items():
                cur = now_rows.get(k)
                if cur is None:
                    notes.append(f"{k} 已不在清單，略過")
                    continue
                changed = [c.label for c in self.panel.columns if str(before.get(c.key)) != str(cur.get(c.key))]
                if changed:
                    detail = "、".join(
                        f"{c.label} {before.get(c.key)} → {cur.get(c.key)}" for c in self.panel.columns
                        if str(before.get(c.key)) != str(cur.get(c.key)))
                    notes.append(f"{k} {detail}")
                valid.append(cur)
            if notes:
                log.info("「%s」前重抓比對：%s", act.label, "；".join(notes))
            if not valid:
                self.app.notify("選取的工單都已不在清單：" + "；".join(notes), severity="warning", timeout=8)
                self.selected.clear()
                self._rebuild()
                self._title()
                return
            self._submit(act, valid, notes)
        self.load(force=True, then=after)

    def _submit(self, act, rows: list[dict], notes: list[str]) -> None:
        keys = [self.row_key(r) for r in rows]

        def submitted(task_ids: list[str]) -> None:
            self.waiting.update(zip(task_ids, keys))
            self.selected.clear()
            self._rebuild()
            self._title()
        self.tapp.controller.run_action(act, rows, self.panel.columns[0].key, submitted, notes=notes)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        run = self.panel.on_select_run
        row = self.current_row()
        if not run or row is None:
            return
        item = self.tapp.config.find_item(run)
        try:
            params = render(self.panel.on_select_params, row)
        except KeyError as e:
            self.app.notify(f"on_select 找不到欄位 {e.args[0]}", severity="error")
            return
        if item.type in ("service", "batch"):
            self.tapp.controller.start(item, params)
        else:
            self.tapp.controller.activate(item, [self.tapp.config.title])

    def check_waiting(self) -> None:
        if not self.waiting:
            return
        repo = self.tapp.engine.repo
        done = {i for i in self.waiting if (t := repo.get_task(i)) is not None and t.state.is_terminal}
        if done:
            for i in done:
                self.waiting.pop(i)
            self._rebuild()
            self._title()
            if not self.waiting:  # 動作會改 OA 資料：快取作廢、重抓
                self.invalidate()
                self.load(force=True)
