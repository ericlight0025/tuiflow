import pytest

from tuiflow.errors import ConfigError
from tuiflow.storage.config_loader import load_config
from tuiflow.tasks.template import render


def test_loads_default_config(config):
    assert config.title == "我的工作台"
    assert config.find_item("1.1").service == "query_order"
    assert config.find_item("2").type == "batch"
    assert config.find_item("1.3").secret_keys == ("password",)
    assert config.find_item("9.9") is None


def _break(cfg_dir, old, new, file="menu.yaml"):
    p = cfg_dir / file
    p.write_text(p.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")


@pytest.mark.parametrize("old,new,path", [
    ("service: query_order\n        fields:\n          - { name: order_no",
     "service: nope\n        fields:\n          - { name: order_no", "items[0].items[0].service"),
    ('  - key: "2"\n    label: 每日例行', '  - key: "1"\n    label: 每日例行', "items[1].key"),
    ('  - key: "9"', '  - key: "0"', "items[3].key"),
    ("type: view", "type: weird", "items[3].type"),
])
def test_menu_errors_point_to_path(cfg_dir, old, new, path):
    _break(cfg_dir, old, new)
    with pytest.raises(ConfigError) as e:
        load_config(cfg_dir)
    assert e.value.path == path


def test_bad_class_fails_at_startup(cfg_dir):
    _break(cfg_dir, "services.mock.echo:MockEcho", "services.mock.nope:Nope", "services.yaml")
    with pytest.raises(ConfigError) as e:
        load_config(cfg_dir)
    assert e.value.path == "services.query_order.class"


def test_render():
    ctx = {"date": "2026-12-09", "prev": {"order_no": "AB1", "n": 3}}
    assert render("{prev.n}", ctx) == 3
    assert render("單號 {prev.order_no} / {date}", ctx) == "單號 AB1 / 2026-12-09"
    assert render({"a": ["{date}"]}, ctx) == {"a": ["2026-12-09"]}
    with pytest.raises(KeyError):
        render("{prev.missing}", ctx)


def test_keys_loaded(config):
    k = config.keys
    assert k.global_keys["quit"] == ("q", "ctrl+q")
    assert [(s.key, s.run) for s in k.shortcuts][:2] == [("f1", "1.1"), ("f2", "1.2")]


@pytest.mark.parametrize("old,new,path", [
    ('{ key: f1, run: "1.1"', '{ key: f1, run: "7.7"', "shortcuts[0].run"),
    ('{ key: f2,', '{ key: f1,', "shortcuts[1].key"),
    ('{ key: f2,', '{ key: "5",', "shortcuts[1].key"),
    ("history: h ", "history: c ", "global.cancel"),
    ("history: h ", "histroy: h ", "global.histroy"),
])
def test_keys_errors(cfg_dir, old, new, path):
    _break(cfg_dir, old, new, "keys.yaml")
    with pytest.raises(ConfigError) as e:
        load_config(cfg_dir)
    assert e.value.path == path


def test_keys_file_optional(cfg_dir):
    (cfg_dir / "keys.yaml").unlink()
    assert load_config(cfg_dir).keys.first("history") == "h"


def test_company_example_config_loads(cfg_dir):
    """公司範本的 auth 與 examples 類別在沒有 selenium 的電腦上也能載入。"""
    text = (cfg_dir / "services.company.example.yaml").read_text(encoding="utf-8")
    text = text.replace("services.company.orders:QueryOrder", "services.examples.http_example:QueryOrder")
    text = text.replace("services.company.reports:ExportReport", "services.examples.selenium_example:ExportReport")
    (cfg_dir / "services.yaml").write_text(text, encoding="utf-8")
    c = load_config(cfg_dir)
    assert c.services["export_report"].auth_name == "corp_browser"
    assert type(c.auth["corp_sso"]).__name__ == "WindowsSSO"


def test_oa_templates_importable():
    """範本類別在沒裝 selenium 的電腦上也能 import。"""
    from services.examples.http_example import OATickets
    from services.examples.selenium_example import OAApprove, OADownload
    from tuiflow.services import Service
    assert all(issubclass(c, Service) for c in (OATickets, OAApprove, OADownload))
