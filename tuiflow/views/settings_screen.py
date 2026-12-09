"""設定頁：settings.yaml 的所有參數在同一頁檢視與修改，Ctrl+S 儲存後立即重載。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Input, Label, Select, Static, Switch

from tuiflow.settings_schema import SCHEMA, Setting, coerce, get, validate_jobs
from tuiflow.views.status_bar import StatusBar

if TYPE_CHECKING:
    from tuiflow.app import TuiflowApp


def wid(path: str) -> str:
    return "s_" + path.replace(".", "__")


def job_wid(i: int, field: str) -> str:
    return f"j{i}_{field}"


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
        for w in self.query(".err"):
            w.update("")
        for k, msg in errors.items():
            self.query_one(f"#{k}_err" if k.startswith("s_") else f"#{k}", Static).update(Text(msg))
        if errors:
            self.app.notify(f"有 {len(errors)} 個欄位不正確", severity="error")
            return
        if not changes and not job_changes:
            self.app.notify("沒有變更")
            return
        if self.tapp.save_settings(changes, job_changes):
            n = len(changes) + len(job_changes)
            self.app.notify(f"已儲存 {n} 項設定" + ("（DB／Log 路徑要重開才生效）"
                                                  if {"db_path", "log_dir"} & set(changes) else ""))
            self.tapp.action_settings()

    def action_back(self) -> None:
        self.app.pop_screen()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save":
            self.action_save()
        elif event.button.id == "revert":
            self.app.pop_screen()
            self.tapp.action_settings()
        else:
            self.action_back()
