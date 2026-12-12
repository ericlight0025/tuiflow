"""讀 config/ 下的 YAML，做載入時基本檢查（不做完整 schema 驗證）。"""
from __future__ import annotations

import importlib
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from tuiflow.errors import ConfigError
from tuiflow.services.auth import NoAuth, build_auth
from tuiflow.services.base import Service
from tuiflow.settings_schema import normalize, validate_jobs

ITEM_TYPES = ("submenu", "service", "batch", "view")
FIELD_TYPES = ("text", "date", "int", "choice")
VIEWS = ("history", "schedule", "settings")


@dataclass
class Field:
    name: str
    label: str
    type: str = "text"
    required: bool = False
    pattern: str | None = None
    default: Any = None
    options: list[str] = field(default_factory=list)
    secret: bool = False

    def default_value(self) -> str:
        if self.default is None:
            return ""
        if self.type == "date" and self.default == "today":
            return date.today().isoformat()
        return str(self.default)


@dataclass
class MenuItem:
    key: str
    label: str
    type: str
    path: str  # 例如 "2.1"，批次用它擋重複
    service: str | None = None
    params: dict = field(default_factory=dict)
    fields: list[Field] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    confirm: bool = False
    view: str | None = None
    repeat: int = 1  # service 專用：按一次排入 N 個相同任務（測試佇列用）
    items: list["MenuItem"] = field(default_factory=list)

    @property
    def secret_keys(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields if f.secret)


@dataclass
class ServiceDef:
    id: str
    class_path: str
    config: dict
    auth_name: str | None
    instance: Service


@dataclass
class Column:
    key: str
    label: str
    width: int | None = None


@dataclass
class HomePanel:
    """主畫面清單：啟動時呼叫 service，把 Success.data[items_key] 畫成表格。"""
    title: str
    service: str
    params: dict = field(default_factory=dict)
    items_key: str = "items"
    columns: list[Column] = field(default_factory=list)
    refresh_sec: int = 0
    on_select_run: str | None = None
    on_select_params: dict = field(default_factory=dict)
    actions: list["MenuItem"] = field(default_factory=list)  # path 為 home.<key>


@dataclass
class Shortcut:
    key: str
    run: str  # 選單路徑
    label: str


GLOBAL_ACTIONS = {
    "history": ("h",),
    "cancel": ("c",),
    "home": ("m",),
    "quit": ("q",),
    "back": ("escape",),
    "refresh": ("r",),
    "dry_run": ("ctrl+d",),
    "settings": ("s",),
    "schedule": ("p",),
    "reload": ("ctrl+l",),
    "theme": ("t",),
}


@dataclass
class KeysConfig:
    global_keys: dict[str, tuple[str, ...]] = field(default_factory=lambda: dict(GLOBAL_ACTIONS))
    shortcuts: list[Shortcut] = field(default_factory=list)

    def first(self, action: str) -> str:
        return self.global_keys[action][0]


@dataclass
class AppConfig:
    root_dir: Path  # config 資料夾
    title: str
    menu: list[MenuItem]
    services: dict[str, ServiceDef]
    auth: dict[str, NoAuth]
    settings: dict
    keys: KeysConfig = field(default_factory=KeysConfig)
    home_panel: HomePanel | None = None

    def find_item(self, path: str) -> MenuItem | None:
        if path.startswith("home.") and self.home_panel:
            return next((a for a in self.home_panel.actions if a.path == path), None)
        items = self.menu
        found = None
        for key in path.split("."):
            found = next((i for i in items if i.key == key), None)
            if found is None:
                return None
            items = found.items
        return found

    def label_of(self, service_id: str) -> str:
        return self.services[service_id].config.get("label", service_id) if service_id in self.services else service_id

    def resolve_path(self, p: str) -> Path:
        """settings 裡的相對路徑以專案根（config 的上一層）為準。"""
        path = Path(os.path.expandvars(os.path.expanduser(p)))
        return path if path.is_absolute() else (self.root_dir.parent / path)


def config_dir() -> Path:
    return Path(os.environ.get("TUIFLOW_CONFIG", "config")).resolve()


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        raise ConfigError("找不到檔案", file=str(path))
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"YAML 格式錯誤：{e}", file=str(path)) from e
    if not isinstance(data, dict):
        raise ConfigError("最外層必須是 mapping", file=str(path))
    return data


# 只允許從這些套件載入服務類別：import 模組時會執行它的頂層程式，
# 被改過的 YAML 不應能載入任意模組（例如 os、subprocess 或其他套件）。
ALLOWED_SERVICE_PACKAGES = ("services", "tuiflow")


def import_class(class_path: str) -> type:
    if ":" not in class_path:
        raise ValueError("格式要是 module:Class")
    mod_name, cls_name = class_path.split(":", 1)
    if mod_name.split(".", 1)[0] not in ALLOWED_SERVICE_PACKAGES:
        raise ValueError(f"只允許 {' / '.join(p + '.*' for p in ALLOWED_SERVICE_PACKAGES)} 底下的模組")
    mod = importlib.import_module(mod_name)
    return getattr(mod, cls_name)


def _load_services(data: dict, file: str) -> tuple[dict[str, ServiceDef], dict[str, NoAuth]]:
    auth: dict[str, NoAuth] = {"none": NoAuth()}
    for name, conf in (data.get("auth") or {}).items():
        auth[name] = build_auth(name, conf or {})

    services: dict[str, ServiceDef] = {}
    for sid, conf in (data.get("services") or {}).items():
        conf = conf or {}
        cpath = conf.get("class")
        if not cpath:
            raise ConfigError("缺少 class", path=f"services.{sid}.class", file=file)
        try:
            cls = import_class(cpath)
        except Exception as e:  # 啟動時就報錯，不延後到按下才發現
            raise ConfigError(f"無法載入 {cpath}：{type(e).__name__}: {e}", path=f"services.{sid}.class", file=file) from e
        if not (isinstance(cls, type) and issubclass(cls, Service)):
            raise ConfigError(f"{cpath} 不是 tuiflow.services.Service 子類別", path=f"services.{sid}.class", file=file)
        auth_name = conf.get("auth")
        if auth_name and auth_name not in auth:
            raise ConfigError(f"未定義的 auth：{auth_name}", path=f"services.{sid}.auth", file=file)
        services[sid] = ServiceDef(sid, cpath, conf, auth_name, cls(sid, conf))
    return services, auth


def _parse_fields(raw: Any, where: str, file: str) -> list[Field]:
    out: list[Field] = []
    names: set[str] = set()
    for i, f in enumerate(raw or []):
        p = f"{where}.fields[{i}]"
        if not isinstance(f, dict) or "name" not in f:
            raise ConfigError("欄位需要 name", path=p, file=file)
        t = f.get("type", "text")
        if t not in FIELD_TYPES:
            raise ConfigError(f"不支援的欄位型別 {t}（可用：{', '.join(FIELD_TYPES)}）", path=f"{p}.type", file=file)
        if t == "choice" and not f.get("options"):
            raise ConfigError("choice 欄位需要 options", path=f"{p}.options", file=file)
        if f["name"] in names:
            raise ConfigError(f"欄位名稱重複：{f['name']}", path=f"{p}.name", file=file)
        if f.get("pattern"):
            try:
                re.compile(f["pattern"])
            except re.error as e:
                raise ConfigError(f"pattern 不是合法 regex：{e}", path=f"{p}.pattern", file=file) from e
        names.add(f["name"])
        out.append(Field(
            name=f["name"], label=f.get("label", f["name"]), type=t, required=bool(f.get("required", False)),
            pattern=f.get("pattern"), default=f.get("default"), options=[str(o) for o in f.get("options", [])],
            secret=bool(f.get("secret", False)),
        ))
    return out


def _parse_items(raw: Any, where: str, parent_path: str, services: dict, file: str) -> list[MenuItem]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError("items 必須是非空的 list", path=where, file=file)
    items: list[MenuItem] = []
    seen: set[str] = set()
    for i, it in enumerate(raw):
        p = f"{where}[{i}]"
        if not isinstance(it, dict):
            raise ConfigError("項目必須是 mapping", path=p, file=file)
        key = str(it.get("key", ""))
        if not re.fullmatch(r"[1-9]", key):
            raise ConfigError(f"key 必須是 1-9 的單一數字（0 保留給返回），目前是 {key!r}", path=f"{p}.key", file=file)
        if key in seen:
            raise ConfigError(f"同層 key 重複：{key}", path=f"{p}.key", file=file)
        seen.add(key)
        t = it.get("type")
        if t not in ITEM_TYPES:
            raise ConfigError(f"type 必須是 {', '.join(ITEM_TYPES)} 之一", path=f"{p}.type", file=file)
        path = f"{parent_path}.{key}" if parent_path else key
        item = MenuItem(key=key, label=str(it.get("label", key)), type=t, path=path,
                        confirm=bool(it.get("confirm", False)), params=dict(it.get("params") or {}))
        item.fields = _parse_fields(it.get("fields"), p, file)
        if t == "submenu":
            item.items = _parse_items(it.get("items"), f"{p}.items", path, services, file)
        elif t == "service":
            sid = it.get("service")
            if sid not in services:
                raise ConfigError(f"service {sid!r} 不存在於 services.yaml", path=f"{p}.service", file=file)
            item.service = sid
            rep = it.get("repeat", 1)
            if not isinstance(rep, int) or not 1 <= rep <= 100:
                raise ConfigError("repeat 必須是 1-100 的整數", path=f"{p}.repeat", file=file)
            item.repeat = rep
        elif t == "batch":
            steps = it.get("steps")
            if not isinstance(steps, list) or not steps:
                raise ConfigError("batch 需要非空的 steps", path=f"{p}.steps", file=file)
            for j, s in enumerate(steps):
                sid = s.get("service") if isinstance(s, dict) else None
                if sid not in services:
                    raise ConfigError(f"service {sid!r} 不存在於 services.yaml", path=f"{p}.steps[{j}].service", file=file)
                item.steps.append({"service": sid, "params": dict(s.get("params") or {})})
        elif t == "view":
            if it.get("view") not in VIEWS:
                raise ConfigError(f"view 必須是 {', '.join(VIEWS)} 之一", path=f"{p}.view", file=file)
            item.view = it["view"]
        items.append(item)
    return items


def _parse_home_panel(raw: Any, menu: list[MenuItem], services: dict, file: str) -> HomePanel | None:
    if raw is None:
        return None
    w = "home_panel"
    if not isinstance(raw, dict):
        raise ConfigError("必須是 mapping", path=w, file=file)
    sid = raw.get("service")
    if sid not in services:
        raise ConfigError(f"service {sid!r} 不存在於 services.yaml", path=f"{w}.service", file=file)
    cols_raw = raw.get("columns")
    if not isinstance(cols_raw, list) or not cols_raw:
        raise ConfigError("需要非空的 columns", path=f"{w}.columns", file=file)
    cols = []
    for i, c in enumerate(cols_raw):
        if not isinstance(c, dict) or "key" not in c:
            raise ConfigError("欄位需要 key", path=f"{w}.columns[{i}]", file=file)
        cols.append(Column(str(c["key"]), str(c.get("label", c["key"])), c.get("width")))
    refresh = raw.get("refresh_sec", 0)
    if not isinstance(refresh, int) or refresh < 0:
        raise ConfigError("refresh_sec 必須是 >= 0 的整數", path=f"{w}.refresh_sec", file=file)
    panel = HomePanel(title=str(raw.get("title", "清單")), service=sid, params=dict(raw.get("params") or {}),
                      items_key=str(raw.get("items_key", "items")), columns=cols, refresh_sec=refresh)
    sel = raw.get("on_select")
    if sel:
        run = str(sel.get("run", ""))
        tmp = AppConfig(Path("."), "", menu, {}, {}, {})
        if tmp.find_item(run) is None:
            raise ConfigError(f"找不到選單路徑 {run}", path=f"{w}.on_select.run", file=file)
        panel.on_select_run, panel.on_select_params = run, dict(sel.get("params") or {})
    seen: set[str] = set()
    for i, a in enumerate(raw.get("actions") or []):
        p = f"{w}.actions[{i}]"
        if not isinstance(a, dict):
            raise ConfigError("動作必須是 mapping", path=p, file=file)
        key = str(a.get("key", ""))
        if not re.fullmatch(r"[a-z]", key):
            raise ConfigError(f"動作鍵要是單一小寫字母，目前是 {key!r}", path=f"{p}.key", file=file)
        if key in seen:
            raise ConfigError(f"動作鍵重複：{key}", path=f"{p}.key", file=file)
        seen.add(key)
        if a.get("service") not in services:
            raise ConfigError(f"service {a.get('service')!r} 不存在於 services.yaml", path=f"{p}.service", file=file)
        panel.actions.append(MenuItem(
            key=key, label=str(a.get("label", key)), type="service", path=f"home.{key}", service=a["service"],
            params=dict(a.get("params") or {}), confirm=bool(a.get("confirm", False))))
    return panel


_KEY_RE = re.compile(r"^((ctrl|shift|alt)\+)*([a-z][a-z0-9_]*|.)$")


def _parse_keys(data: dict, menu_root: list[MenuItem], file: str) -> KeysConfig:
    kc = KeysConfig()
    used: dict[str, str] = {}

    def check(key: Any, where: str) -> str:
        if not isinstance(key, str) or not _KEY_RE.match(key):
            raise ConfigError(f"鍵名格式不對：{key!r}（例：h、f1、ctrl+r）", path=where, file=file)
        if key.isdigit():
            raise ConfigError(f"數字鍵 {key} 保留給選單", path=where, file=file)
        if key in used:
            raise ConfigError(f"鍵 {key} 重複（已用於 {used[key]}）", path=where, file=file)
        used[key] = where
        return key

    for action, raw in (data.get("global") or {}).items():
        if action not in GLOBAL_ACTIONS:
            raise ConfigError(f"未知的全域動作 {action}（可用：{', '.join(GLOBAL_ACTIONS)}）",
                              path=f"global.{action}", file=file)
        keys = raw if isinstance(raw, list) else [raw]
        if not keys:
            raise ConfigError("至少要一個鍵", path=f"global.{action}", file=file)
        kc.global_keys[action] = tuple(check(k, f"global.{action}") for k in keys)
    for action, keys in kc.global_keys.items():  # 沒寫到的用預設，也要檢查衝突
        if action not in (data.get("global") or {}):
            for k in keys:
                check(k, f"global.{action}")

    root = AppConfig(Path("."), "", menu_root, {}, {}, {})
    for i, sc in enumerate(data.get("shortcuts") or []):
        where = f"shortcuts[{i}]"
        if not isinstance(sc, dict) or "key" not in sc or "run" not in sc:
            raise ConfigError("需要 key 與 run", path=where, file=file)
        key = check(sc["key"], f"{where}.key")
        run = str(sc["run"])
        item = root.find_item(run)
        if item is None:
            raise ConfigError(f"找不到選單路徑 {run}", path=f"{where}.run", file=file)
        kc.shortcuts.append(Shortcut(key, run, str(sc.get("label") or item.label)))
    return kc




def load_config(cfg_dir: Path | None = None) -> AppConfig:
    cfg_dir = (cfg_dir or config_dir()).resolve()
    # 讓 services.mock / services.company 可以被 import（專案根 = config 的上一層）
    root = str(cfg_dir.parent)
    if root not in sys.path:
        sys.path.insert(0, root)

    settings_file = cfg_dir / "settings.yaml"
    settings = normalize(_read_yaml(settings_file) if settings_file.exists() else {})

    services_file = cfg_dir / os.environ.get("TUIFLOW_SERVICES", "services.yaml")
    services, auth = _load_services(_read_yaml(services_file), str(services_file.name))

    menu_file = cfg_dir / "menu.yaml"
    menu_data = _read_yaml(menu_file)
    menu = _parse_items(menu_data.get("items"), "items", "", services, menu_file.name)

    home_panel = _parse_home_panel(menu_data.get("home_panel"), menu, services, menu_file.name)

    keys_file = cfg_dir / "keys.yaml"
    keys = _parse_keys(_read_yaml(keys_file) if keys_file.exists() else {}, menu, keys_file.name)

    if home_panel:  # 工單動作鍵不能和全域鍵、直達鍵撞
        taken = {k: f"global.{a}" for a, ks in keys.global_keys.items() for k in ks}
        taken.update({s.key: "shortcuts" for s in keys.shortcuts})
        for i, act in enumerate(home_panel.actions):
            if act.key in taken:
                raise ConfigError(f"動作鍵 {act.key} 已用在 keys.yaml 的 {taken[act.key]}",
                                  path=f"home_panel.actions[{i}].key", file=menu_file.name)

    jobs = validate_jobs((settings.get("schedule") or {}).get("jobs"))
    tmp = AppConfig(cfg_dir, "", menu, services, auth, settings, keys, home_panel)
    for i, j in enumerate(jobs):
        it = tmp.find_item(j["run"])
        if it is None or it.type not in ("service", "batch"):
            raise ConfigError(f"找不到可執行的選單項目 {j['run']}", path=f"schedule.jobs[{i}].run", file="settings.yaml")
    settings["schedule"]["jobs"] = jobs
    if settings["notify"]["enabled"] and settings["notify"]["service"] not in services:
        raise ConfigError(f"service {settings['notify']['service']!r} 不存在於 services.yaml",
                          path="notify.service", file="settings.yaml")
    if home_panel and "refresh_sec" not in (menu_data.get("home_panel") or {}):
        home_panel.refresh_sec = settings["ticket_panel"]["refresh_sec"]

    cfg = AppConfig(cfg_dir, str(menu_data.get("title", "tuiflow")), menu, services, auth, settings, keys, home_panel)
    for k in ("download_dir", "db_path"):
        settings[k] = str(cfg.resolve_path(settings[k]))
    settings["log"]["file"] = str(cfg.resolve_path(settings["log"]["file"]))
    settings["export"]["dir"] = str(cfg.resolve_path(settings["export"]["dir"]))
    settings["_config_dir"] = str(cfg_dir)
    return cfg
