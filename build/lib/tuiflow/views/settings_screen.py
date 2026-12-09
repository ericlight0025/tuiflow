"""設定頁：settings.yaml 的所有參數在同一頁檢視與修改，Ctrl+S 儲存後立即重載。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Input, Label, Select, Static, Switch

import re

from textual.containers import Vertical

from tuiflow.settings_schema import SCHEMA, Setting, coerce, get, validate_jobs
from tuiflow.storage.config_loader import GLOBAL_ACTIONS
from tuiflow.views.status_bar import StatusBar

if TYPE_CHECKING:
    from tuiflow.app import TuiflowApp


def wid(path: str) -> str:
    return "s_" + path.replace(".", "__")


def job_wid(i: int, field: str) -> str:
    return f"j{i}_{field}"


ACTION_LABELS = {
    "history": "執行歷史", "cancel": "取消執行中", "home": "回主選單", "quit": "離開", "back": "返回上一層",
    "refresh": "重抓工單清單", "dry_run": "切換試跑模式", "settings": "設定頁", "schedule": "排程畫面",
    "reload": "重載設定", "theme": "輪換主題",
}
KEY_RE = re.compile(r"^((ctrl|shift|alt)\+)*([a-z][a-z0-9_]*|.)$")


def menu_choices(items, crumbs=()) -> list[tuple[str, str]]:
    out = []
    for it in items:
        names = [*crumbs, it.label]
        out.append((f"{it.path}  {' › '.join(names)}", it.path))
        out.extend(menu_choices(it.items, names))
    return out


class SettingsScreen(Screen):
    BINDINGS = [
        Binding("ctrl+s", "save", "儲存", priority=True),
        Binding("escape", "back", "返回"),
    ]
    DEFAULT_CSS = """
    SettingsScreen #bar { height: 1; padding: 0 2; background: $boost; }
    SettingsScreen VerticalScroll { padding: 0 2; }
    SettingsScreen .section { margin-top: 1; text-style: bold; color: $accent; border-bottom: solid $accent 40%; }
    SettingsScreen .row { height: 3; }
    SettingsScreen .row Label { width: 26; padding-top: 1; }
    SettingsScreen .row Input { width: 36; }
    SettingsScreen .row Select { width: 36; }
    SettingsScreen .row Switch { width: 10; }
    SettingsScreen .help { padding: 1 0 0 2; color: $text-muted; width: 1fr; }
    SettingsScreen .err { color: $error; padding: 1 0 0 2; width: auto; }
    SettingsScreen .job { height: 3; }
    SettingsScreen .job .name { width: 30; padding-top: 1; }
    SettingsScreen .job Input { width: 14; }
    SettingsScreen .key-row { height: 3; }
    SettingsScreen .key-row Label { width: 26; padding-top: 1; }
    SettingsScreen .key-row Input { width: 20; }
    SettingsScreen .key-row Select { width: 44; }
    SettingsScreen .key-row Button { min-width: 6; margin-left: 1; }
    SettingsScreen #sc-list { height: auto; }
    SettingsScreen #buttons { height: auto; margin: 1 0 2 0; }
    SettingsScreen Button { margin-right: 2; }
    """

    @property
    def tapp(self) -> "TuiflowApp":
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        st = self.tapp.config.settings
        yield Header(show_clock=True)
        yield Static(Text(" 設定 › 修改後按 Ctrl+S 儲存，立即生效（寫回 config/settings.yaml，保留註解）"), id="bar")
        with VerticalScroll():
            section = None
            for s in SCHEMA:
                if s.section != section:
                    section = s.section
                    yield Static(section, classes="section")
                    if section == "定時批次":
                        pass
                with Horizontal(classes="row"):
                    yield Label(Text(s.label))
                    yield self._widget(s, self._display_value(s, st))
                    yield Static("", classes="err", id=wid(s.path) + "_err")
                    yield Static(Text(s.help), classes="help")
                if s.path == "schedule.catch_up":
                    yield from self._jobs()
            yield from self._keys_section()
            with Horizontal(id="buttons"):
                yield Button("儲存 (Ctrl+S)", id="save", variant="primary")
                yield Button("還原", id="revert")
                yield Button("返回 (Esc)", id="back")
        yield StatusBar()
        yield Footer()

    def _display_value(self, s: Setting, st: dict) -> Any:
        v = get(st, s.path, s.default)
        # 路徑顯示相對專案根，比較好讀
        if s.type == "path" and v:
            from pathlib import Path
            root = Path(st["_config_dir"]).parent
            try:
                v = str(Path(v).relative_to(root)).replace("\\", "/")
            except ValueError:
                pass
        return v

    def _widget(self, s: Setting, v: Any):
        if s.type == "bool":
            return Switch(value=bool(v), id=wid(s.path))
        if s.type == "choice":
            return Select([(o, o) for o in s.options], value=v if v in s.options else s.default,
                          id=wid(s.path), allow_blank=False)
        if s.type == "list":
            return Input(", ".join(map(str, v or [])), id=wid(s.path))
        return Input("" if v is None else (f"{v:g}" if isinstance(v, float) else str(v)), id=wid(s.path))

    def _jobs(self):
        yield Static(Text("排程（名稱與目標請在 settings.yaml 修改）", "dim"))
        for i, j in enumerate(self.tapp.engine.scheduler.jobs):
            with Horizontal(classes="job"):
                yield Switch(value=j["enabled"], id=job_wid(i, "enabled"))
                yield Static(Text(f"{j['name']}（{j['run']}）"), classes="name")
                if j.get("every_min"):
                    yield Label("每幾分鐘 ")
                    yield Input(str(j["every_min"]), id=job_wid(i, "every_min"))
                else:
                    yield Label("時間 HH:MM ")
                    yield Input(j["at"], id=job_wid(i, "at"))
                yield Static("", classes="err", id=job_wid(i, "err"))

    # ---------- 快速鍵 ----------

    def _keys_section(self):
        cfg = self.tapp.config
        yield Static("快速鍵", classes="section")
        yield Static(Text("鍵名例：h、f5、ctrl+r、shift+f2、escape。多個鍵用逗號分隔。按「錄」後直接按鍵即可。數字鍵保留給選單。",
                          "dim"))
        for action in GLOBAL_ACTIONS:
            with Horizontal(classes="key-row"):
                yield Label(Text(ACTION_LABELS.get(action, action)))
                yield Input(", ".join(cfg.keys.global_keys[action]), id=f"k_{action}")
                yield Button("錄", id=f"rec-k_{action}")
                yield Static("", classes="err", id=f"k_{action}_err")
        if cfg.home_panel and cfg.home_panel.actions:
            yield Static(Text("工單動作鍵（清單有焦點時，單一小寫字母）", "bold"))
            for i, a in enumerate(cfg.home_panel.actions):
                with Horizontal(classes="key-row"):
                    yield Label(Text(a.label))
                    yield Input(a.key, id=f"ak_{i}")
                    yield Button("錄", id=f"rec-ak_{i}")
                    yield Static("", classes="err", id=f"ak_{i}_err")
        yield Static(Text("直達鍵（按一下直接開某個選單項目）", "bold"))
        self._sc_n = 0
        self._choices = menu_choices(cfg.menu)
        with Vertical(id="sc-list"):
            for sc in cfg.keys.shortcuts:
                yield self._sc_row(sc.key, sc.run)
        yield Button("＋ 新增直達鍵", id="sc-add")

    def _sc_row(self, key: str, run: str | None) -> Horizontal:
        i = self._sc_n
        self._sc_n += 1
        valid = {v for _, v in self._choices}
        return Horizontal(
            Input(key, id=f"sc{i}_key", placeholder="鍵"),
            Button("錄", id=f"rec-sc{i}_key"),
            Select(self._choices, value=run if run in valid else Select.NULL, id=f"sc{i}_run",
                   prompt="選擇選單項目"),
            Button("刪除", id=f"sc{i}_del", variant="error"),
            Static("", classes="err", id=f"sc{i}_key_err"),
            classes="key-row sc-row", id=f"sc{i}",
        )

    def _capture(self, target_id: str, what: str) -> None:
        from tuiflow.views.key_capture import KeyCaptureScreen

        def got(key: str | None) -> None:
            if key:
                inp = self.query_one(f"#{target_id}", Input)
                inp.value = key
        self.app.push_screen(KeyCaptureScreen(what), got)

    def collect_keys(self) -> tuple[dict | None, list | None, dict, dict[str, str]]:
        cfg = self.tapp.config
        errors: dict[str, str] = {}
        used: dict[str, str] = {}

        def check(key: str, err_id: str, owner: str) -> bool:
            if not KEY_RE.match(key):
                errors[err_id] = f"鍵名格式不對：{key}"
                return False
            if key.isdigit():
                errors[err_id] = "數字鍵保留給選單"
                return False
            if key in used:
                errors[err_id] = f"和「{used[key]}」重複"
                return False
            used[key] = owner
            return True

        gk: dict[str, list[str]] = {}
        for action in GLOBAL_ACTIONS:
            keys = [k.strip() for k in self.query_one(f"#k_{action}", Input).value.split(",") if k.strip()]
            if not keys:
                errors[f"k_{action}_err"] = "至少要一個鍵"
                continue
            if all(check(k, f"k_{action}_err", ACTION_LABELS.get(action, action)) for k in keys):
                gk[action] = keys
        ak: dict[int, str] = {}
        if cfg.home_panel:
            for i, a in enumerate(cfg.home_panel.actions):
                k = self.query_one(f"#ak_{i}", Input).value.strip()
                if not re.fullmatch(r"[a-z]", k):
                    errors[f"ak_{i}_err"] = "要是單一小寫字母"
                elif check(k, f"ak_{i}_err", a.label) and k != a.key:
                    ak[i] = k
        scs: list[dict] = []
        for row in self.query(".sc-row"):
            i = row.id[2:]
            k = self.query_one(f"#sc{i}_key", Input).value.strip()
            run = self.query_one(f"#sc{i}_run", Select).value
            if not k and run is Select.NULL:
                continue
            if not k:
                errors[f"sc{i}_key_err"] = "請設定鍵"
                continue
            if run is Select.NULL:
                errors[f"sc{i}_key_err"] = "請選擇選單項目"
                continue
            item = cfg.find_item(str(run))
            if check(k, f"sc{i}_key_err", f"直達 {item.label if item else run}"):
                scs.append({"key": k, "run": str(run), "label": item.label if item else ""})
        cur_g = {a: list(v) for a, v in cfg.keys.global_keys.items()}
        cur_s = [{"key": s.key, "run": s.run, "label": s.label} for s in cfg.keys.shortcuts]
        return (gk if gk != cur_g else None), (scs if scs != cur_s else None), ak, errors

    # ---------- 讀值 / 儲存 ----------

    def _raw(self, s: Setting) -> Any:
        w = self.query_one(f"#{wid(s.path)}")
        return w.value

    def collect(self) -> tuple[dict, dict, dict[str, str]]:
        st = self.tapp.config.settings
        changes: dict = {}
        errors: dict[str, str] = {}
        for s in SCHEMA:
            try:
                v = coerce(s, self._raw(s))
            except ValueError as e:
                errors[wid(s.path)] = str(e)
                continue
            cur = self._display_value(s, st)
            cur_c = coerce(s, cur) if cur is not None or not s.nullable else None
            if v != cur_c:
                changes[s.path] = v
        job_changes: dict[str, dict] = {}
        jobs = [dict(j) for j in self.tapp.engine.scheduler.jobs]
        for i, j in enumerate(jobs):
            patch: dict = {}
            en = self.query_one(f"#{job_wid(i, 'enabled')}", Switch).value
            if en != j["enabled"]:
                patch["enabled"] = en
            if j.get("every_min"):
                raw = self.query_one(f"#{job_wid(i, 'every_min')}", Input).value.strip()
                try:
                    val = int(raw)
                except ValueError:
                    errors[job_wid(i, "err")] = "要是整數"
                    continue
                if val != j["every_min"]:
                    patch["every_min"] = val
            else:
                raw = self.query_one(f"#{job_wid(i, 'at')}", Input).value.strip()
                if raw != j["at"]:
                    patch["at"] = raw
            if patch:
                j.update(patch)
                job_changes[j["name"]] = patch
        try:
            validate_jobs(jobs)
        except Exception as e:  # ConfigError
            path = getattr(e, "path", "") or ""
            idx = int(path.split("[")[1].split("]")[0]) if "[" in path else 0
            errors[job_wid(idx, "err")] = str(e).split(": ", 1)[-1]
        return changes, job_changes, errors

    def action_save(self) -> None:
        changes, job_changes, errors = self.collect()
        gk, scs, ak, kerr = self.collect_keys()
        for w in self.query(".err"):
            w.update("")
        for k, msg in errors.items():
            self.query_one(f"#{k}_err" if k.startswith("s_") else f"#{k}", Static).update(Text(msg))
        for k, msg in kerr.items():
            self.query_one(f"#{k}", Static).update(Text(msg))
        errors.update(kerr)
        if errors:
            self.app.notify(f"有 {len(errors)} 個欄位不正確", severity="error")
            return
        if not changes and not job_changes and gk is None and scs is None and not ak:
            self.app.notify("沒有變更")
            return
        if self.tapp.save_settings(changes, job_changes, global_keys=gk, shortcuts=scs, action_keys=ak):
            n = len(changes) + len(job_changes) + (len(gk or {}) and 1) + (scs is not None) + len(ak)
            self.app.notify(f"已儲存 {n} 項設定" + ("（DB／Log 路徑要重開才生效）"
                                                  if {"db_path", "log_dir"} & set(changes) else ""))
            self.tapp.action_settings()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == wid("theme") and event.value is not Select.NULL:
            self.app.theme = str(event.value)  # 即時預覽

    def _restore_theme(self) -> None:
        self.app.theme = self.tapp.config.settings.get("theme") or "textual-dark"

    def action_back(self) -> None:
        self._restore_theme()  # 沒存就還原預覽
        self.app.pop_screen()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid.startswith("rec-"):
            target = bid[4:]
            row = event.button.parent
            label = row.query_one(Label).render() if row.query(Label) else "直達鍵"
            self._capture(target, str(label))
            return
        if bid == "sc-add":
            row = self._sc_row("", None)
            await self.query_one("#sc-list").mount(row)
            row.query_one(Input).focus()
            return
        if bid.endswith("_del") and bid.startswith("sc"):
            self.query_one(f"#{bid[:-4]}").remove()
            return
        if event.button.id == "save":
            self.action_save()
        elif event.button.id == "revert":
            self._restore_theme()
            self.app.pop_screen()
            self.tapp.action_settings()
        else:
            self.action_back()
