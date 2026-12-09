"""外部審查（main@4b4859f）指出的缺陷的回歸測試。"""
import os
import subprocess
import sys
import textwrap
import threading
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from services.mock import oa
from tests.conftest import ROOT, wait_until
from tuiflow.storage.instance_lock import AlreadyRunning, InstanceLock
from tuiflow.storage.repository import Repository
from tuiflow.tasks.engine import Engine
from tuiflow.tasks.events import GROUP_DONE, TASK_UPDATED
from tuiflow.tasks.models import TaskState

EVERY = {"name": "心跳", "run": "3.7", "at": None, "every_min": 30, "days": [], "enabled": True, "params": {}}


def st(engine, tid):
    return engine.repo.get_task(tid)


def ticket(status="待簽核"):
    return next(t for t in oa._tickets(12) if t["status"] == status)


def approve(engine, config, row):
    _, ts = engine.submit_group(config.find_item("home.a"), [row], [row["id"]])
    wait_until(lambda: st(engine, ts[0].id).state.is_terminal)
    return st(engine, ts[0].id)


# ---------- 1. 試跑模式統一由 Engine 決定 ----------

def test_schedule_tick_respects_dry_run(engine, config):
    engine.dry_run = True
    config.settings["schedule"]["enabled"] = True
    config.settings["schedule"]["jobs"] = [dict(EVERY)]
    engine.scheduler.started = datetime.now() - timedelta(minutes=40)
    assert engine.scheduler.tick() == ["心跳"]
    wait_until(lambda: engine.history() and engine.history()[0].state.is_terminal)
    t = engine.history()[0]
    assert t.dry_run and t.label.startswith("[試跑]")


def test_schedule_run_now_respects_dry_run(engine, config):
    engine.dry_run = True
    assert engine.scheduler.run_job(dict(EVERY)) == "已排入"
    wait_until(lambda: engine.history() and engine.history()[0].state.is_terminal)
    assert engine.history()[0].dry_run


def test_dry_mode_fixed_at_submit(engine, config):
    engine.dry_run = True
    t = engine.submit(config.find_item("3.1"), {})
    engine.dry_run = False  # 排入後才關掉，不影響已排入的
    wait_until(lambda: st(engine, t.id).state.is_terminal)
    assert st(engine, t.id).dry_run


# ---------- 2. OA 防誤送、防重送 ----------

def test_approve_rejects_changed_node(engine, config):
    row = ticket()
    oa.set_node(row["id"], "總經理簽核")
    t = approve(engine, config, {**row})
    assert t.state == TaskState.FAILED and "流程節點已變更" in t.reason
    assert oa.write_count(row["id"]) == 0


def test_approve_rejects_changed_status(engine, config):
    row = ticket()
    oa.set_status(row["id"], "處理中")
    t = approve(engine, config, row)
    assert t.state == TaskState.FAILED and "狀態已變更" in t.reason and oa.write_count(row["id"]) == 0


def test_approve_unknown_state_not_sent(engine, config):
    oa.simulate_read_error(True)
    row = ticket()
    t = approve(engine, config, row)
    assert t.state == TaskState.FAILED and "無法確認" in t.reason
    assert oa.write_count(row["id"]) == 0


def test_written_but_timeout_writes_once(engine, config):
    """OA 已寫入但回覆逾時：唯讀查明為已寫入 → 成功，只寫一次（全域 retry.times=2 也不重送）。"""
    assert config.settings["retry"]["times"] >= 1
    row = ticket()
    oa.simulate_timeout_after_write(1)
    t = approve(engine, config, row)
    assert t.state == TaskState.DONE and "確認已寫入" in t.message
    assert oa.write_count(row["id"]) == 1 and t.attempts == 1


def test_unknown_outcome_marked_pending_confirmation(engine, config, monkeypatch):
    monkeypatch.setattr(oa.MockOAApprove, "check_outcome", lambda self, task, ctx: None)
    row = ticket()
    oa.simulate_timeout_after_write(1)
    t = approve(engine, config, row)
    assert t.state == TaskState.FAILED and "送出結果待確認" in t.reason
    assert oa.write_count(row["id"]) == 1 and t.attempts == 1


def test_not_written_may_resend(engine, config, monkeypatch):
    real = oa.MockOAApprove.run
    calls = {"n": 0}

    def flaky(self, task, ctx):
        calls["n"] += 1
        if calls["n"] == 1:
            raise TimeoutError("連線逾時（還沒送出）")
        return real(self, task, ctx)
    monkeypatch.setattr(oa.MockOAApprove, "run", flaky)
    row = ticket()
    t = approve(engine, config, row)
    assert t.state == TaskState.DONE and t.attempts == 2 and oa.write_count(row["id"]) == 1


# ---------- 3. 退出、取消、單一執行個體 ----------

def test_stop_leaves_next_pending_and_recovers(config, tmp_path):
    repo = Repository(tmp_path / "x.db")
    eng = Engine(config, repo)
    eng.start()
    slow = eng.submit(config.find_item("3.2"), {})
    nxt = eng.submit(config.find_item("3.1"), {})
    wait_until(lambda: st(eng, slow.id).state == TaskState.RUNNING)
    eng.stop()
    assert st(eng, slow.id).state == TaskState.CANCELLED
    assert st(eng, nxt.id).state == TaskState.PENDING and st(eng, nxt.id).started_at is None
    repo.close()
    repo2 = Repository(tmp_path / "x.db")
    eng2 = Engine(config, repo2)
    report = eng2.recover()
    assert [t.id for t in report.requeued] == [nxt.id]
    eng2.start()
    wait_until(lambda: st(eng2, nxt.id).state == TaskState.DONE)
    eng2.stop()
    repo2.close()


def test_cancel_pending_written_immediately_and_race_safe(engine, config):
    blocker = engine.submit(config.find_item("3.2"), {})
    wait_until(lambda: st(engine, blocker.id).state == TaskState.RUNNING)
    queued = [engine.submit(config.find_item("3.1"), {}) for _ in range(5)]
    assert engine.cancel(queued[0].id)
    assert st(engine, queued[0].id).state == TaskState.CANCELLED  # 不用等前面跑完
    assert not engine.cancel(queued[0].id)
    engine.cancel()
    # 取消與領取同時發生：結果一定一致（取消成功 → 從未開始）
    outcome = {}

    def spam():
        for t in queued[1:]:
            outcome[t.id] = engine.cancel(t.id)
    th = threading.Thread(target=spam)
    th.start()
    th.join()
    wait_until(lambda: all(st(engine, t.id).state.is_terminal for t in queued))
    for t in queued[1:]:
        final = st(engine, t.id)
        # 取消成功 → 一定是 CANCELLED（排隊中被取消就從未開始；已被領取則是執行中被取消）
        assert final.state == (TaskState.CANCELLED if outcome[t.id] else TaskState.DONE)
        if final.state == TaskState.CANCELLED and final.started_at is None:
            assert final.attempts == 0


HOLDER = textwrap.dedent("""
    import sys, time
    sys.path.insert(0, {root!r})
    from tuiflow.storage.instance_lock import InstanceLock
    lock = InstanceLock({db!r}).acquire()
    print("locked", flush=True)
    time.sleep(30)
""")


def test_second_instance_on_same_db_exits(config, tmp_path, monkeypatch):
    import tuiflow.__main__ as cli

    db = config.resolve_path(config.settings["db_path"])
    p = subprocess.Popen([sys.executable, "-c", HOLDER.format(root=str(ROOT), db=str(db))],
                         stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "locked"
        with pytest.raises(AlreadyRunning):
            InstanceLock(db).acquire()
        monkeypatch.setattr(cli, "load_or_exit", lambda: config)
        monkeypatch.setattr(cli, "setup_logging", lambda c: None)
        with pytest.raises(SystemExit) as e:
            cli.cmd_run()
        assert e.value.code == 3
        assert not Path(db).exists()  # 沒動到 DB，也沒有 recover
    finally:
        p.kill()
        p.wait()
    with InstanceLock(db):  # 持有程序結束 → 鎖自動釋放
        pass


# ---------- 4. 群組提交競態 ----------

def test_group_done_once_even_if_first_task_finishes_instantly(engine, config, monkeypatch):
    done_events = []
    engine.bus.subscribe(GROUP_DONE, done_events.append)
    first_done = threading.Event()
    engine.bus.subscribe(TASK_UPDATED, lambda p: p["task"].state.is_terminal and first_done.set())
    real_put = engine.worker.put
    n = {"put": 0}

    def put_and_wait(task):
        real_put(task)
        n["put"] += 1
        if n["put"] == 1:  # 讓第一筆先跑完，才排第二筆
            assert first_done.wait(5)
    monkeypatch.setattr(engine.worker, "put", put_and_wait)
    gid, tasks = engine.submit_group(config.find_item("3.1"), [{}, {}, {}], ["a", "b", "c"])
    wait_until(lambda: done_events)
    time.sleep(0.2)
    assert len(done_events) == 1
    assert done_events[0]["total"] == 3 and done_events[0]["done"] == 3


def test_group_validates_all_before_queueing(engine, config):
    item = config.find_item("home.a")
    good = ticket()
    with pytest.raises(KeyError):
        engine.submit_group(item, [good, {"id": "X"}], ["1", "2"])  # 第二列缺欄位
    assert engine.history() == []  # 一筆都沒排入


# ---------- 5. 秘密欄位重啟 ----------

def test_secret_task_after_restart_needs_input(config, tmp_path):
    repo = Repository(tmp_path / "s.db")
    eng = Engine(config, repo)  # 不 start：任務停在 PENDING
    t = eng.submit(config.find_item("1.3"), {"user": "eric", "password": "pw"})
    assert "password" not in repo.get_task(t.id).params
    repo.close()
    repo2 = Repository(tmp_path / "s.db")
    eng2 = Engine(config, repo2)
    report = eng2.recover()
    t2 = repo2.get_task(t.id)
    assert t2.state == TaskState.FAILED and "需重新輸入：密碼" in t2.reason
    assert report.need_input == 1 and "補填" in report.message
    repo2.close()


# ---------- 6. 公開打包 ----------

def test_wheel_excludes_company_package(tmp_path):
    src = tmp_path / "src"
    ignore = __import__("shutil").ignore_patterns("build", "dist", "data", ".git", "__pycache__", "*.egg-info", "tests")
    __import__("shutil").copytree(ROOT, src, ignore=ignore)
    comp = src / "services" / "company"
    (comp / "sub").mkdir(parents=True)
    (comp / "__init__.py").write_text("SECRET = 'corp'\n")
    (comp / "sub" / "__init__.py").write_text("")
    out = tmp_path / "whl"
    r = subprocess.run([sys.executable, "-m", "pip", "wheel", "-q", "--no-deps", "-w", str(out), str(src)],
                       capture_output=True, text=True)
    if r.returncode != 0 and "setuptools" in r.stderr and "find" in r.stderr.lower():
        pytest.skip("離線環境抓不到 setuptools，無法建 wheel")
    assert r.returncode == 0, r.stderr[-2000:]
    names = zipfile.ZipFile(next(out.glob("*.whl"))).namelist()
    assert any(n.startswith("services/mock/") for n in names)
    assert not any(n.startswith("services/company") for n in names)
