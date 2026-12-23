"""重試、試跑、群組通知、排程、匯出、設定寫回（引擎層）。"""
import csv
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tests.conftest import wait_until
from tuiflow.errors import ConfigError
from tuiflow.settings_schema import normalize, validate_jobs
from tuiflow.storage.config_loader import load_config
from tuiflow.storage.export import export_history
from tuiflow.storage.settings_writer import update_settings
from tuiflow.tasks.events import GROUP_DONE
from tuiflow.tasks.models import TaskState
from tuiflow.tasks.scheduler import next_run


def done(engine, t):
    return engine.repo.get_task(t.id).state.is_terminal


# ---------- 重試 ----------

def test_retry_until_success(engine, config):
    t = engine.submit(config.find_item("3.8"), {})
    wait_until(lambda: done(engine, t))
    s = engine.repo.get_task(t.id)
    assert s.state == TaskState.DONE and s.attempts == 3


def test_retry_gives_up(engine, config):
    config.services["flaky_job"].config["fail_times"] = 9
    t = engine.submit(config.find_item("3.8"), {})
    wait_until(lambda: done(engine, t))
    s = engine.repo.get_task(t.id)
    assert s.state == TaskState.FAILED and s.attempts == 4 and "已試 4 次" in s.reason


def test_retry_on_connection_error(engine, config):
    config.services["flaky_job"].config["raise"] = True
    t = engine.submit(config.find_item("3.8"), {})
    wait_until(lambda: done(engine, t))
    assert engine.repo.get_task(t.id).state == TaskState.DONE


def test_non_retryable_not_retried(engine, config):
    t = engine.submit(config.find_item("3.3.1"), {})
    wait_until(lambda: done(engine, t))
    assert engine.repo.get_task(t.id).attempts == 1


def test_default_retry_from_settings(engine, config):
    # 沒有個別 retry 設定的服務用 settings.retry（times=2）
    config.services["quick_job"].config.pop("retry", None)
    from services.mock import flaky
    config.services["quick_job"].instance = flaky.MockFlaky("quick_job", {"fail_times": 2, "delay_sec": 0.01})
    t = engine.submit(config.find_item("3.1"), {})
    wait_until(lambda: done(engine, t))
    assert engine.repo.get_task(t.id).attempts == 3


# ---------- 試跑 ----------

def test_dry_run_has_no_side_effects(engine, config):
    from services.mock import oa
    items = engine.fetch("oa_tickets").data["items"]
    ok = next(t for t in items if t["status"] != "退回")
    _, tasks = engine.submit_group(config.find_item("home.a"), [ok], ["x"], dry_run=True)
    _, dl = engine.submit_group(config.find_item("home.d"), [ok], ["y"], dry_run=True)
    wait_until(lambda: done(engine, tasks[0]) and done(engine, dl[0]))
    t = engine.repo.get_task(tasks[0].id)
    assert t.dry_run and t.label.startswith("[試跑]") and "試跑" in t.message
    assert oa.current(ok["id"]) is not None  # 沒有真的過流程
    assert not Path(config.settings["download_dir"]).exists() or not list(Path(config.settings["download_dir"]).rglob("*"))


def test_dry_run_batch_propagates(engine, config):
    b = engine.submit(config.find_item("2"), {"date": "2026-12-09"}, dry_run=True)
    wait_until(lambda: engine.repo.get_batch(b.id).state.is_terminal)
    assert all(s.dry_run for s in engine.batch_steps(b.id))
    engine.notifier.flush()
    log = Path(config.settings["db_path"]).parent / "notifications.log"
    # 試跑時批次裡的「通知」步驟不會真的送出（批次結束通知照常送）
    assert "日報 2026-12-09 完成" not in (log.read_text(encoding="utf-8") if log.exists() else "")


# ---------- 群組與通知 ----------

def test_group_done_and_notify(engine, config):
    seen = []
    engine.bus.subscribe(GROUP_DONE, seen.append)
    rows = engine.fetch("oa_tickets").data["items"]
    gid, tasks = engine.submit_group(config.find_item("home.a"), rows, [r["id"] for r in rows],
                                     label="自動過流程 ×12", source="ticket")
    wait_until(lambda: seen)
    g = seen[0]
    rejected = sum(r["status"] == "退回" for r in rows)
    assert g["total"] == 12 and g["failed"] == rejected and g["done"] == 12 - rejected
    engine.notifier.flush()
    log = (Path(config.settings["db_path"]).parent / "notifications.log").read_text(encoding="utf-8")
    assert "自動過流程 ×12" in log and f"失敗 {rejected}" in log


def test_notify_single_failure_and_switch_off(engine, config):
    t = engine.submit(config.find_item("3.3.1"), {})
    wait_until(lambda: done(engine, t))
    wait_until(lambda: any("失敗任務" in n["title"] or "回傳 Failure" in n["title"] for n in engine.notifier.sent))
    config.settings["notify"]["enabled"] = False
    n = len(engine.notifier.sent)
    t2 = engine.submit(config.find_item("3.3.1"), {})
    wait_until(lambda: done(engine, t2))
    assert len(engine.notifier.sent) == n


# ---------- 排程 ----------

JOB_AT = {"name": "早上", "run": "3.7", "at": "08:30", "every_min": None,
          "days": ["mon", "tue", "wed", "thu", "fri"], "enabled": True, "params": {}}
JOB_EVERY = {"name": "心跳", "run": "3.7", "at": None, "every_min": 30, "days": [], "enabled": True, "params": {}}


def test_next_run_logic():
    wed = datetime(2026, 12, 9, 8, 0)  # 週三
    start = wed - timedelta(hours=1)
    assert next_run(JOB_AT, wed, None, start) == datetime(2026, 12, 9, 8, 30)
    assert next_run(JOB_AT, wed.replace(hour=9), None, start) == datetime(2026, 12, 9, 8, 30)  # 到期
    assert next_run(JOB_AT, wed.replace(hour=9), datetime(2026, 12, 9, 8, 30, 5), start) == datetime(2026, 12, 10, 8, 30)
    fri_night = datetime(2026, 12, 11, 22, 0)
    assert next_run(JOB_AT, fri_night, datetime(2026, 12, 11, 8, 30), start) == datetime(2026, 12, 14, 8, 30)  # 跳過週末
    assert next_run(JOB_EVERY, wed, None, start) == start + timedelta(minutes=30)
    assert next_run({**JOB_AT, "enabled": False}, wed, None, start) is None


def test_scheduler_fires_noop_once(engine, config):
    sch = engine.scheduler
    config.settings["schedule"]["enabled"] = True
    config.settings["schedule"]["jobs"] = [dict(JOB_AT, days=["mon", "tue", "wed", "thu", "fri", "sat", "sun"]),
                                           dict(JOB_EVERY)]
    now = datetime.now()
    sch.started = now - timedelta(minutes=40)
    at = (now - timedelta(minutes=1)).strftime("%H:%M")
    config.settings["schedule"]["jobs"][0]["at"] = at
    fired = sch.tick(now)
    assert sorted(fired) == ["心跳", "早上"]
    assert sch.tick(now + timedelta(seconds=20)) == []  # 不會重複
    wait_until(lambda: len(engine.history()) == 2 and all(r.state == TaskState.DONE for r in engine.history()))
    t = engine.history()[0]
    assert t.service_id == "noop" and t.label.startswith("排程：")
    assert sch.tick(now + timedelta(minutes=31)) == ["心跳"]


def test_broken_schedule_is_recorded_and_does_not_block_the_next(engine, config, monkeypatch):
    """選單項目的 params 有 {xxx} 但排程沒給值：記成失敗，後面的排程照跑，也不會每個 tick 重來。"""
    monkeypatch.setattr(config.find_item("3.7"), "params", {"x": "{no_such_value}"})
    job = {"at": None, "every_min": 30, "days": [], "enabled": True, "params": {}}
    config.settings["schedule"]["enabled"] = True
    config.settings["schedule"]["jobs"] = [{**job, "name": "壞的", "run": "3.7"}, {**job, "name": "好的", "run": "3.1"}]
    engine.scheduler.started = datetime.now() - timedelta(minutes=40)
    assert engine.scheduler.tick() == ["壞的", "好的"]
    assert engine.scheduler.tick() == []
    results = {h["name"]: h["result"] for h in engine.state.get("schedule.log")}
    assert results == {"壞的": "失敗：參數代換失敗，找不到 no_such_value", "好的": "已排入"}


def test_missed_schedule_skipped_unless_catch_up(engine, config):
    sch = engine.scheduler
    config.settings["schedule"]["enabled"] = True
    job = dict(JOB_AT, days=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])
    now = datetime.now().replace(second=0, microsecond=0)
    job["at"] = (now - timedelta(hours=2)).strftime("%H:%M")
    if (now - timedelta(hours=2)).date() != now.date():
        pytest.skip("凌晨跑測試時跨日")
    config.settings["schedule"]["jobs"] = [job]
    sch.started = now - timedelta(minutes=5)
    assert sch.tick(now) == []
    assert "錯過" in engine.state.get("schedule.log")[-1]["result"]
    engine.state.set("schedule.last", None)
    config.settings["schedule"]["catch_up"] = True
    assert sch.tick(now) == ["早上"]


def test_schedule_skips_running_batch(engine, config):
    config.services["quick_job"].config["delay_sec"] = 0.2
    config.settings["schedule"]["enabled"] = True
    engine.submit(config.find_item("3.5"), {})
    job = dict(JOB_EVERY, run="3.5")
    config.settings["schedule"]["jobs"] = [job]
    engine.scheduler.started = datetime.now() - timedelta(minutes=31)
    engine.scheduler.tick()
    assert engine.state.get("schedule.log")[-1]["result"] == "略過：批次執行中"


# ---------- 匯出 ----------

@pytest.mark.parametrize("fmt", ["xlsx", "csv"])
def test_export(engine, config, tmp_path, fmt):
    b = engine.submit(config.find_item("3.4"), {})
    t = engine.submit(config.find_item("1.1"), {"order_no": "AB12345678"})
    wait_until(lambda: engine.repo.get_batch(b.id).state.is_terminal and done(engine, t))
    path = export_history(engine.history(), engine.batch_steps, tmp_path, fmt)
    assert path.suffix == f".{fmt}"
    if fmt == "csv":
        rows = list(csv.reader(path.open(encoding="utf-8-sig")))
    else:
        from openpyxl import load_workbook
        rows = [[c.value for c in r] for r in load_workbook(path).active.iter_rows()]
    assert rows[0][0] == "類型"
    kinds = [r[0] for r in rows[1:]]
    assert kinds.count("批次") == 1 and kinds.count("批次步驟") == 2 and kinds.count("任務") == 1


@pytest.mark.parametrize("fmt", ["xlsx", "csv"])
def test_export_blocks_formula_injection(engine, config, tmp_path, fmt):
    """OA 回來的文字若是公式（=HYPERLINK...），匯出後 Excel 不能當公式執行。"""
    evil = '=HYPERLINK("http://evil","x")'
    t = engine.submit(config.find_item("1.1"), {"order_no": "AB12345678"}, label=evil)
    wait_until(lambda: done(engine, t))
    path = export_history(engine.history(), engine.batch_steps, tmp_path, fmt)
    if fmt == "csv":
        names = [r[5] for r in csv.reader(path.open(encoding="utf-8-sig"))]
        assert "'" + evil in names
    else:
        from openpyxl import load_workbook
        cells = [r[5] for r in load_workbook(path).active.iter_rows(min_row=2)]
        c = next(c for c in cells if c.value == evil)
        assert c.data_type == "s"


# ---------- 設定 ----------

def test_settings_validation_paths():
    with pytest.raises(ConfigError) as e:
        normalize({"retry": {"times": -1}})
    assert e.value.path == "retry.times"
    with pytest.raises(ConfigError) as e:
        normalize({"export": {"format": "pdf"}})
    assert e.value.path == "export.format"
    with pytest.raises(ConfigError) as e:
        validate_jobs([{"name": "a", "run": "1", "at": "25:00"}])
    assert e.value.path == "schedule.jobs[0].at"
    with pytest.raises(ConfigError):
        validate_jobs([{"name": "a", "run": "1", "at": "08:00", "every_min": 5}])


def test_schedule_run_must_exist(cfg_dir):
    p = cfg_dir / "settings.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace('run: "3.7"', 'run: "6.6"', 1), encoding="utf-8")
    with pytest.raises(ConfigError) as e:
        load_config(cfg_dir)
    assert e.value.path == "schedule.jobs[0].run"


def test_settings_writer_keeps_comments(cfg_dir):
    p = cfg_dir / "settings.yaml"
    update_settings(p, {"retry.times": 5, "notify.events": ["batch", "failure"]}, {"早上例行（空服務）": {"enabled": False}})
    text = p.read_text(encoding="utf-8")
    assert "# 失敗後最多再試幾次" in text and "times: 5" in text
    c = load_config(cfg_dir)
    assert c.settings["retry"]["times"] == 5
    assert c.settings["notify"]["events"] == ["batch", "failure"]
    assert c.settings["schedule"]["jobs"][0]["enabled"] is False
