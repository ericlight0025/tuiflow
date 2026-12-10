"""設定頁（Mac「系統設定」風格）：左側分類、右側圓角分組卡片，每列左邊標籤、右邊控制項。

所有參數仍來自 settings_schema.SCHEMA；改完按 Ctrl+S 儲存，寫回 YAML（保留註解）並立即生效。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.css.query import NoMatches
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import (Button, ContentSwitcher, Footer, Header, Input, Label, OptionList, Select, Static,
                             Switch)
from textual.widgets.option_list import Option

from tuiflow import logging_setup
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


@dataclass(frozen=True)
class Category:
    key: str
    name: str
    icon: str
    color: str
    cards: tuple[str, ...]  # SCHEMA 的 section 名稱；@ 開頭是特殊卡片
    blurb: str


CATEGORIES: list[Category] = [
    Category("general", "一般", "⚙", "#8e8e93", ("檔案位置", "試跑", "熱重載"), "資料位置、試跑與設定重載"),
    Category("appearance", "外觀", "◐", "#5e5ce6", ("@preview", "佈景主題", "程式視窗", "彈出視窗"),
             "主題、字體與視窗大小"),
    Category("tickets", "工單清單", "≡", "#ff9f0a", ("工單清單",), "主畫面 OA 工單的更新、快取與分頁"),
    Category("run", "執行與歷史", "↻", "#30d158", ("失敗自動重試", "執行歷史", "匯出"), "失敗重試、歷史分頁與匯出"),
    Category("schedule", "定時批次", "◷", "#ff453a", ("定時批次", "@jobs"), "排程開關與時間"),
    Category("notify", "通知", "✉", "#ff375f", ("完成通知",), "批次、工單、排程完成或失敗時通知"),
    Category("browser", "瀏覽器", "◎", "#0a84ff", ("瀏覽器",), "Selenium driver 與登入頁"),
    Category("keys", "快速鍵", "⌘", "#636366", ("@keys.global", "@keys.actions", "@keys.shortcuts"),
             "全域鍵、工單動作鍵與直達鍵；按「錄」後直接按鍵"),
    Category("log", "除錯 Log", "▤", "#64d2ff", ("除錯 Log", "@logfile"),
             "像 log4j 把每一步寫進檔案；可開關、選等級與路徑，存檔立即生效"),
]
CARD_TITLES = {"@preview": "主題預覽", "@jobs": "排程", "@keys.global": "全域鍵", "@keys.actions": "工單動作鍵",
               "@keys.shortcuts": "直達鍵", "@logfile": "目前的 Log 檔"}
SWATCHES = [("primary", "主色"), ("secondary", "次色"), ("accent", "強調"), ("success", "成功"),
            ("warning", "警告"), ("error", "錯誤")]
LOG_SUFFIXES = {".log", ".txt"}  # 「開啟 log」只開這些副檔名，其他的改開資料夾


def open_with_os(path: Path) -> None:
    """用系統預設程式開檔案或資料夾（Windows 檔案總管／記事本）。"""
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])  # noqa: S603, S607
    else:
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603, S607


def human_size(n: float) -> str:
    if n < 1024:
        return f"{int(n)} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def all_categories() -> list[Category]:
    """SCHEMA 裡沒被分類到的 section 自動放進「其他」，新增設定不會不見。"""
    used = {c for cat in CATEGORIES for c in cat.cards}
    rest = tuple(dict.fromkeys(s.section for s in SCHEMA if s.section not in used))
    if not rest:
        return list(CATEGORIES)
    return [*CATEGORIES, Category("other", "其他", "…", "#8e8e93", rest, "其他設定")]


def badge(cat: Category) -> Text:
    """側欄項目：彩色圖示方塊＋名稱（圖示都選 1 格寬的字元，各終端機對齊一致）。"""
    return Text.assemble((f" {cat.icon} ", f"bold #ffffff on {cat.color}"), " ", cat.name)


class SettingsScreen(Screen):
    BINDINGS = [
        Binding("ctrl+s", "save", "儲存", priority=True),
        Binding("ctrl+f", "search", "搜尋"),
        Binding("escape", "back", "返回"),
    ]
    DEFAULT_CSS = """
    SettingsScreen #body { height: 1fr; }
    SettingsScreen #sidebar { width: 24; height: 1fr; background: $panel; padding: 1 1 0 1;
                              border-right: solid $foreground 12%; }
    SettingsScreen #search { margin-bottom: 1; }
    SettingsScreen #nav { height: 1fr; border: none; background: transparent; padding: 0; scrollbar-size-vertical: 1; }
    SettingsScreen #nav > .option-list--option { padding: 0 1; }
    SettingsScreen #nav > .option-list--option-highlighted { background: $primary 40%; color: $text; text-style: bold; }
    SettingsScreen #nav:focus > .option-list--option-highlighted { background: $primary; color: $text; }
    SettingsScreen #main { width: 1fr; height: 1fr; padding: 0 2; }
    SettingsScreen #pane-head { height: auto; padding: 1 1 0 1; }
    SettingsScreen #pane-title { text-style: bold; }
    SettingsScreen #pane-blurb { color: $text-muted; }
    SettingsScreen ContentSwitcher { height: 1fr; }
    SettingsScreen .pane { height: 1fr; padding-bottom: 1; scrollbar-size-vertical: 1; }
    SettingsScreen .group-title { color: $text-muted; text-style: bold; padding: 1 1 0 1; }
    SettingsScreen .card { height: auto; border: round $foreground 25%; background: $boost; padding: 0 1; }
    SettingsScreen .note { color: $text-muted; padding: 0 1; }
    SettingsScreen .row { height: auto; border-bottom: solid $foreground 10%; align-vertical: middle; }
    SettingsScreen .row:last-child { border-bottom: none; }
    SettingsScreen .row:focus-within { background: $primary 15%; }
    SettingsScreen .row.-match .title { color: $accent; text-style: bold underline; }
    SettingsScreen .label-col { width: 1fr; height: auto; padding-right: 1; }
    SettingsScreen .help { color: $text-muted; }
    SettingsScreen .err { color: $error; display: none; }
    SettingsScreen .err.-show { display: block; }
    SettingsScreen .row Input { width: 26; }
    SettingsScreen .row Select { width: 26; }
    SettingsScreen .row Switch { border: none; height: 1; padding: 0 1; background: transparent; }
    SettingsScreen .row Switch:focus { background: $primary 35%; border: none; }
    SettingsScreen .row Switch > .switch--slider { color: $foreground 60%; background: $foreground 15%; }
    SettingsScreen .row Switch.-on > .switch--slider { color: $success; background: $success 35%; }
    SettingsScreen .row Button { margin-left: 1; min-width: 5; }
    SettingsScreen .row .unit { width: auto; color: $text-muted; padding: 0 1; }
    SettingsScreen .key-row Input { width: 16; }
    SettingsScreen .job Input { width: 8; }
    SettingsScreen .sc-row .label-col Select { width: 1fr; }
    SettingsScreen .sc-row Input { width: 12; }
    SettingsScreen #sc-add { margin: 1 0 0 1; }
    SettingsScreen .swatches { height: auto; padding: 1 0; }
    SettingsScreen .sw { width: 1fr; height: 3; content-align: center middle; color: auto 90%; margin-right: 1; }
    SettingsScreen .sw-primary { background: $primary; }
    SettingsScreen .sw-secondary { background: $secondary; }
    SettingsScreen .sw-accent { background: $accent; }
    SettingsScreen .sw-success { background: $success; }
    SettingsScreen .sw-warning { background: $warning; }
    SettingsScreen .sw-error { background: $error; margin-right: 0; }
    SettingsScreen #actions { height: auto; padding: 0 2; background: $panel; align-vertical: middle; }
    SettingsScreen #dirty { width: 1fr; color: $text-muted; }
    SettingsScreen #dirty.-dirty { color: $warning; text-style: bold; }
    SettingsScreen #actions Button { margin-left: 1; min-width: 8; padding: 0 2; }
    SettingsScreen.-narrow #sidebar { width: 20; }
    SettingsScreen.-narrow .row Input, SettingsScreen.-narrow .row Select { width: 18; }
    SettingsScreen.-narrow .key-row Input { width: 12; }
    SettingsScreen.-narrow .job Input { width: 8; }
    """

    remembered: ClassVar[str] = "general"  # 重開設定頁時回到上次的分類

    def __init__(self) -> None:
        super().__init__()
        self.cats = all_categories()
        self._index: dict[str, list[tuple[str, str]]] = {c.key: [] for c in self.cats}
        self._labels: dict[str, str] = {}  # 錄鍵視窗顯示用
        self._ready = False

    @property
    def tapp(self) -> "TuiflowApp":
        return self.app  # type: ignore[return-value]

    # ---------- 畫面 ----------

    def compose(self) -> ComposeResult:
        st = self.tapp.config.settings
        start = self.remembered if any(c.key == self.remembered for c in self.cats) else self.cats[0].key
        yield Header(show_clock=True)
        with Horizontal(id="body"):
            with Vertical(id="sidebar"):
                yield Input(placeholder="搜尋設定 (Ctrl+F)", id="search", compact=True)
                yield OptionList(*[Option(badge(c), id=c.key) for c in self.cats], id="nav")
            with Vertical(id="main"):
                with Vertical(id="pane-head"):
                    yield Static(id="pane-title")
                    yield Static(id="pane-blurb")
                with ContentSwitcher(initial=f"pane-{start}"):
                    for cat in self.cats:
                        with VerticalScroll(id=f"pane-{cat.key}", classes="pane"):
                            for card in cat.cards:
                                yield from self._card(cat, card, st)
        with Horizontal(id="actions"):
            yield Static(id="dirty")
            yield Button("還原", id="revert", compact=True)
            yield Button("返回", id="back", compact=True)
            yield Button("儲存 (Ctrl+S)", id="save", variant="primary", compact=True)
        yield StatusBar()
        yield Footer()

    def on_mount(self) -> None:
        nav = self.query_one("#nav", OptionList)
        key = self.query_one(ContentSwitcher).current[5:]  # type: ignore[index]
        nav.highlighted = [c.key for c in self.cats].index(key)
        self._show(key)
        nav.focus()
        self._layout(self.app.size.width)
        self.call_after_refresh(self._mark_ready)

    def _mark_ready(self) -> None:
        self._ready = True
        self._refresh_dirty()

    def on_resize(self, event: events.Resize) -> None:
        self._layout(event.size.width)

    def _layout(self, width: int) -> None:
        self.set_class(width < 90, "-narrow")

    def _card(self, cat: Category, card: str, st: dict):
        yield Static(CARD_TITLES.get(card, card), classes="group-title")
        with Vertical(classes="card", id=f"card-{cat.key}-{len(self._index[cat.key])}-{abs(hash(card)) % 10**6}"):
            if card == "@preview":
                yield from self._preview()
            elif card == "@jobs":
                yield from self._jobs()
            elif card == "@keys.global":
                yield from self._global_keys(cat)
            elif card == "@keys.actions":
                yield from self._action_keys(cat)
            elif card == "@keys.shortcuts":
                yield from self._shortcuts()
            elif card == "@logfile":
                yield from self._logfile(cat)
            else:
                for s in SCHEMA:
                    if s.section == card:
                        yield from self._row(cat, s, st)

    def _row(self, cat: Category, s: Setting, st: dict):
        rid = f"row-{wid(s.path)}"
        self._index[cat.key].append((rid, f"{s.label} {s.help} {s.path} {s.section}".lower()))
        with Horizontal(classes="row", id=rid):
            with Vertical(classes="label-col"):
                yield Label(Text(s.label), classes="title")
                if s.help:
                    yield Static(Text(s.help), classes="help")
                yield Static("", classes="err", id=wid(s.path) + "_err")
            yield self._widget(s, self._display_value(s, st))

    def _preview(self):
        with Horizontal(classes="swatches"):
            for name, label in SWATCHES:
                yield Static(label, classes=f"sw sw-{name}")
        yield Static(Text("選佈景主題會立即預覽；沒儲存就離開會還原。", "dim"), classes="note")

    def _logfile(self, cat: Category):
        st = logging_setup.status()
        if st["enabled"]:
            shown = st["file"]
            try:  # 在專案資料夾裡就顯示相對路徑，跟上面的欄位一致
                shown = st["file"].relative_to(Path(self.tapp.config.settings["_config_dir"]).parent).as_posix()
            except ValueError:
                pass
            desc = f"{shown}（{human_size(st['size'])}）"
        else:
            desc = "目前沒有寫 log；打開上面的「寫 log 檔」再儲存就會開始"
        rid = "row-logfile"
        self._index[cat.key].append((rid, f"log 檔 位置 開啟 資料夾 {desc}".lower()))
        with Horizontal(classes="row", id=rid):
            with Vertical(classes="label-col"):
                yield Label(Text("寫入位置"), classes="title")
                yield Static(Text(desc), classes="help", id="logfile-desc")
                yield Static(Text(f"最近一次寫入失敗：{st['error']}" if st["error"] else ""),
                             classes="err -show" if st["error"] else "err", id="logfile-err")
            yield Button("開啟 log", id="log-open", compact=True, disabled=not st["enabled"])
            yield Button("開啟資料夾", id="log-folder", compact=True)
        yield Static(Text("密碼、token 不會寫進 log（換成 ***）。命令列看最後幾行：python -m tuiflow log", "dim"),
                     classes="note")

    def _open_log(self, folder: bool) -> None:
        cur = logging_setup.current_file()
        target = cur or Path(self.tapp.config.settings["log"]["file"])
        if folder or target.suffix.lower() not in LOG_SUFFIXES:
            target = target.parent
        if not target.exists():
            self.app.notify(f"還沒有這個位置：{target}", severity="warning")
            return
        try:
            open_with_os(target)
        except OSError as e:
            self.app.notify(f"無法開啟 {target}：{e}", severity="error")

    def _display_value(self, s: Setting, st: dict) -> Any:
        v = get(st, s.path, s.default)
        # 路徑顯示相對專案根，比較好讀
        if s.type == "path" and v:
            root = Path(st["_config_dir"]).parent
            try:
                v = str(Path(v).relative_to(root)).replace("\\", "/")
            except ValueError:
                pass
        return v

    def _widget(self, s: Setting, v: Any) -> Widget:
        if s.type == "bool":
            return Switch(value=bool(v), id=wid(s.path))
        if s.type == "choice":
            return Select([(o, o) for o in s.options], value=v if v in s.options else s.default,
                          id=wid(s.path), allow_blank=False, compact=True)
        if s.type == "list":
            return Input(", ".join(map(str, v or [])), id=wid(s.path), compact=True)
        return Input("" if v is None else (f"{v:g}" if isinstance(v, float) else str(v)), id=wid(s.path),
                     compact=True, placeholder="（留空）" if s.nullable else "")

    def _jobs(self):
        jobs = self.tapp.engine.scheduler.jobs
        if not jobs:
            yield Static(Text("沒有排程。在 settings.yaml 的 schedule.jobs 新增。", "dim"), classes="note")
        cfg = self.tapp.config
        for i, j in enumerate(jobs):
            item = cfg.find_item(j["run"])
            target = f"{j['run']} {item.label if item else '?'}"
            rule = f"每 {j['every_min']} 分鐘" if j.get("every_min") else f"每天 {j['at']}"
            rid = f"jobrow{i}"
            self._index["schedule"].append((rid, f"{j['name']} {target} 排程".lower()))
            with Horizontal(classes="row job", id=rid):
                with Vertical(classes="label-col"):
                    yield Label(Text(j["name"]), classes="title")
                    yield Static(Text(f"{target} · {rule}"), classes="help")
                    yield Static("", classes="err", id=job_wid(i, "err"))
                if j.get("every_min"):
                    yield Label("每", classes="unit")
                    yield Input(str(j["every_min"]), id=job_wid(i, "every_min"), compact=True)
                    yield Label("分鐘", classes="unit")
                else:
                    yield Label("時間", classes="unit")
                    yield Input(j["at"], id=job_wid(i, "at"), compact=True, placeholder="HH:MM")
                yield Switch(value=j["enabled"], id=job_wid(i, "enabled"))
        yield Static(Text("名稱與目標請在 settings.yaml 修改", "dim"), classes="note")

    # ---------- 快速鍵 ----------

    def _key_row(self, cat: Category, rid: str, label: str, inp_id: str, value: str):
        self._labels[inp_id] = label
        self._index[cat.key].append((rid, f"{label} {value} 快速鍵".lower()))
        with Horizontal(classes="row key-row", id=rid):
            with Vertical(classes="label-col"):
                yield Label(Text(label), classes="title")
                yield Static("", classes="err", id=f"{inp_id}_err")
            yield Input(value, id=inp_id, compact=True)
            yield Button("錄", id=f"rec-{inp_id}", compact=True)

    def _global_keys(self, cat: Category):
        keys = self.tapp.config.keys
        for action in GLOBAL_ACTIONS:
            yield from self._key_row(cat, f"krow-{action}", ACTION_LABELS.get(action, action), f"k_{action}",
                                     ", ".join(keys.global_keys[action]))
        yield Static(Text("鍵名例：h、f5、ctrl+r、shift+f2、escape；多個鍵用逗號分隔。數字鍵保留給選單。", "dim"),
                     classes="note")

    def _action_keys(self, cat: Category):
        hp = self.tapp.config.home_panel
        if not (hp and hp.actions):
            yield Static(Text("主畫面沒有設定工單動作。", "dim"), classes="note")
            return
        for i, a in enumerate(hp.actions):
            yield from self._key_row(cat, f"akrow-{i}", a.label, f"ak_{i}", a.key)
        yield Static(Text("工單清單有焦點時使用，要是單一小寫字母。", "dim"), classes="note")

    def _shortcuts(self):
        cfg = self.tapp.config
        self._sc_n = 0
        self._choices = menu_choices(cfg.menu)
        with Vertical(id="sc-list"):
            for sc in cfg.keys.shortcuts:
                yield self._sc_row(sc.key, sc.run)
        yield Button("＋ 新增直達鍵", id="sc-add", compact=True)

    def _sc_row(self, key: str, run: str | None) -> Horizontal:
        i = self._sc_n
        self._sc_n += 1
        valid = {v for _, v in self._choices}
        self._labels[f"sc{i}_key"] = "直達鍵"
        return Horizontal(
            Vertical(
                Select(self._choices, value=run if run in valid else Select.NULL, id=f"sc{i}_run",
                       prompt="選擇選單項目", compact=True),
                Static("", classes="err", id=f"sc{i}_key_err"),
                classes="label-col",
            ),
            Input(key, id=f"sc{i}_key", placeholder="鍵", compact=True),
            Button("錄", id=f"rec-sc{i}_key", compact=True),
            Button("－", id=f"sc{i}_del", variant="error", compact=True),
            classes="row key-row sc-row", id=f"sc{i}",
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
            try:  # 正在刪除的列：子元件可能已經先被移除
                k = row.query_one(f"#sc{i}_key", Input).value.strip()
                run = row.query_one(f"#sc{i}_run", Select).value
            except NoMatches:
                continue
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

    # ---------- 分類切換與搜尋 ----------

    def _show(self, key: str) -> None:
        cat = next(c for c in self.cats if c.key == key)
        self.query_one(ContentSwitcher).current = f"pane-{key}"
        self.query_one("#pane-title", Static).update(Text.assemble((f" {cat.icon} ", f"bold #ffffff on {cat.color}"),
                                                                   " ", (cat.name, "bold")))
        self.query_one("#pane-blurb", Static).update(Text(cat.blurb))
        type(self).remembered = key

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option.id:
            self._show(event.option.id)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option.id:
            self._show(event.option.id)
            self._focus_pane()

    def _focus_pane(self, prefer_match: bool = False) -> None:
        pane = self.query_one(f"#{self.query_one(ContentSwitcher).current}")
        rows = list(pane.query(".row.-match")) if prefer_match else []
        scope = rows[0] if rows else pane
        for w in scope.query("Input, Select, Switch, Button"):
            if w.focusable:
                w.focus()
                w.scroll_visible()
                return

    def action_search(self) -> None:
        self.query_one("#search", Input).focus()

    def _apply_search(self, term: str) -> None:
        term = term.strip().lower()
        nav = self.query_one("#nav", OptionList)
        shown: list[Category] = []
        for cat in self.cats:
            hits = {rid for rid, hay in self._index[cat.key] if term and term in hay}
            for rid, _ in self._index[cat.key]:
                self.query_one(f"#{rid}").set_class(rid in hits, "-match")
            if not term or hits or term in cat.name.lower():
                shown.append(cat)
        nav.clear_options()
        if not shown:
            nav.add_option(Option(Text("沒有符合的設定", "dim"), disabled=True))
            return
        nav.add_options([Option(badge(c), id=c.key) for c in shown])
        keys = [c.key for c in shown]
        cur = (self.query_one(ContentSwitcher).current or "")[5:]
        nav.highlighted = keys.index(cur) if cur in keys else 0
        self._show(keys[nav.highlighted])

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

    def pending_count(self) -> int:
        changes, job_changes, _ = self.collect()
        gk, scs, ak, _ = self.collect_keys()
        return len(changes) + len(job_changes) + (gk is not None) + (scs is not None) + len(ak)

    def _refresh_dirty(self) -> None:
        if not self._ready or not self.is_attached:
            return
        try:
            n = self.pending_count()
        except NoMatches:  # 畫面正在增刪元件
            return
        d = self.query_one("#dirty", Static)
        d.update(Text(f"● {n} 項變更尚未儲存" if n else "所有變更都已儲存"))
        d.set_class(bool(n), "-dirty")

    def _set_err(self, err_id: str, msg: str) -> None:
        w = self.query_one(f"#{err_id}", Static)
        w.update(Text(msg))
        w.set_class(bool(msg), "-show")

    def _goto(self, widget_id: str) -> None:
        """跳到出錯欄位所在的分類並聚焦。"""
        w = self.query_one(f"#{widget_id}")
        pane = next((a for a in w.ancestors if isinstance(a, Widget) and (a.id or "").startswith("pane-")), None)
        if pane is None:
            return
        key = pane.id[5:]  # type: ignore[index]
        if self.query_one("#search", Input).value:
            self.query_one("#search", Input).value = ""
            self._apply_search("")
        nav = self.query_one("#nav", OptionList)
        nav.highlighted = [c.key for c in self.cats].index(key)
        self._show(key)
        row = next((a for a in w.ancestors if isinstance(a, Widget) and a.has_class("row")), None)
        if row is not None:
            row.scroll_visible()
            for c in row.query("Input, Select, Switch"):
                c.focus()
                break

    def action_save(self) -> None:
        changes, job_changes, errors = self.collect()
        gk, scs, ak, kerr = self.collect_keys()
        for w in self.query(".err"):
            w.update("")
            w.remove_class("-show")
        err_ids = [f"{k}_err" if k.startswith("s_") else k for k in errors] + list(kerr)
        for k, msg in errors.items():
            self._set_err(f"{k}_err" if k.startswith("s_") else k, msg)
        for k, msg in kerr.items():
            self._set_err(k, msg)
        if err_ids:
            self.app.notify(f"有 {len(err_ids)} 個欄位不正確", severity="error")
            self._goto(err_ids[0])
            return
        if not changes and not job_changes and gk is None and scs is None and not ak:
            self.app.notify("沒有變更")
            return
        if self.tapp.save_settings(changes, job_changes, global_keys=gk, shortcuts=scs, action_keys=ak):
            n = len(changes) + len(job_changes) + (len(gk or {}) and 1) + (scs is not None) + len(ak)
            self.app.notify(f"已儲存 {n} 項設定" + ("（資料庫路徑要重開才生效）" if "db_path" in changes else ""))
            self.tapp.action_settings()

    # ---------- 事件 ----------

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "search":
            self._apply_search(event.value)
        else:
            self._refresh_dirty()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "search":
            event.stop()
            self._focus_pane(prefer_match=True)

    def on_switch_changed(self, event: Switch.Changed) -> None:
        self._refresh_dirty()

    def on_select_changed(self, event: Select.Changed) -> None:
        # 只預覽使用者改的值；元件掛上時發的 Changed 不算
        if self._ready and event.select.id == wid("theme") and event.value is not Select.NULL:
            self.app.theme = str(event.value)  # 即時預覽
        self._refresh_dirty()

    def _restore_theme(self) -> None:
        self.app.theme = self.tapp.config.settings.get("theme") or "textual-dark"

    def action_back(self) -> None:
        search = self.query_one("#search", Input)
        if search.has_focus and search.value:  # Esc 先清掉搜尋
            search.value = ""
            return
        self._restore_theme()  # 沒存就還原預覽
        self.app.pop_screen()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid.startswith("rec-"):
            target = bid[4:]
            self._capture(target, self._labels.get(target, "直達鍵"))
            return
        if bid in ("log-open", "log-folder"):
            self._open_log(folder=bid == "log-folder")
            return
        if bid == "sc-add":
            row = self._sc_row("", None)
            await self.query_one("#sc-list").mount(row)
            row.query_one(Input).focus()
            self._refresh_dirty()
            return
        if bid.endswith("_del") and bid.startswith("sc"):
            await self.query_one(f"#{bid[:-4]}").remove()
            self._refresh_dirty()
            return
        if bid == "save":
            self.action_save()
        elif bid == "revert":
            self._restore_theme()
            self.app.pop_screen()
            self.tapp.action_settings()
        else:
            self.action_back()
