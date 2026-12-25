"""寫入類服務（簽核、送單）：已經送出的，不可以記成「已取消」或「失敗」，否則使用者會重跑一次、重複送單。"""
import threading

import httpx
import pytest

from services.mock import oa
from tests.conftest import wait_until
from tuiflow.errors import AuthExpired, ConfigError
from tuiflow.storage.config_loader import MenuItem
from tuiflow.storage.repository import Repository
from tuiflow.tasks.engine import Engine
from tuiflow.tasks.models import Failure, Success, Task, TaskState


def http_error(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://oa.example/approve")
    return httpx.HTTPStatusError(f"HTTP {code}", request=request, response=httpx.Response(code, request=request))


@pytest.fixture
def approve(engine, config, monkeypatch):
    """排入一張工單的「自動過流程」並等它結束。回傳函式：approve(...) -> (task, 實際寫入次數, check_outcome 的呼叫紀錄)。

    before／after：送出前／送出後要丟的例外或要回傳的結果；outcome：check_outcome 的結果，"real" 用 mock OA 的真實狀態。
    cancel：service 正在跑的時候按下取消。
    """
    real_run, real_check = oa.MockOAApprove.run, oa.MockOAApprove.check_outcome

    def go(before=None, after=None, outcome="real", cancel=False, dry_run=False):
        row = next(t for t in oa._tickets(12) if t["status"] == "待簽核")
        checks, running, resume = [], threading.Event(), threading.Event()

        def finish(result):
            if cancel:
                running.set()
                resume.wait(5)
            if isinstance(result, Exception):
                raise result
            return result

        def run(self, task, ctx):
            if before is not None:
                return finish(before)
            result = real_run(self, task, ctx)
            return result if after is None or not isinstance(result, Success) else finish(after)

        def check(self, task, ctx):
            checks.append(ctx.cancelled())
            if isinstance(outcome, Exception):
                raise outcome
            return real_check(self, task, ctx) if outcome == "real" else outcome

        monkeypatch.setattr(oa.MockOAApprove, "run", run)
        monkeypatch.setattr(oa.MockOAApprove, "check_outcome", check)
        if outcome == "沒有實作":
            monkeypatch.delattr(oa.MockOAApprove, "check_outcome")
        task = engine.submit_group(config.find_item("home.a"), [row], [row["id"]], dry_run=dry_run)[1][0]
        if cancel:
            assert running.wait(5)
            assert engine.cancel(task.id)
            resume.set()
        wait_until(lambda: engine.repo.get_task(task.id).state.is_terminal)
        return engine.repo.get_task(task.id), oa.write_count(row["id"]), checks
    return go


SENT_THEN = [TimeoutError("等待回覆逾時"), http_error(500), http_error(502), http_error(504), ValueError("回覆不是 JSON")]


@pytest.mark.parametrize("cancel", [False, True], ids=["", "使用者按了取消"])
@pytest.mark.parametrize("error", SENT_THEN, ids=str)
def test_sent_then_error_is_looked_up(approve, error, cancel):
    task, writes, checks = approve(after=error, cancel=cancel)
    assert (task.state, writes, task.attempts) == (TaskState.DONE, 1, 1) and "確認已寫入" in task.message
    assert checks == [False]  # 查一次，而且取消不會讓查詢也跟著放棄


@pytest.mark.parametrize("cancel", [False, True], ids=["", "使用者按了取消"])
@pytest.mark.parametrize("outcome", [None, RuntimeError("查詢也失敗")], ids=["查不出來", "查詢失敗"])
@pytest.mark.parametrize("error", [TimeoutError("逾時"), http_error(502)], ids=str)
def test_unknown_outcome_is_never_cancelled_or_plain_failure(approve, error, outcome, cancel):
    task, writes, _ = approve(after=error, outcome=outcome, cancel=cancel)
    assert (task.state, writes, task.attempts) == (TaskState.FAILED, 1, 1)
    assert "送出結果待確認" in task.reason and "勿直接重跑" in task.reason


def test_service_without_check_outcome_is_pending_confirmation(approve):
    task, writes, _ = approve(after=http_error(502), outcome="沒有實作")
    assert (task.state, writes) == (TaskState.FAILED, 1) and "送出結果待確認" in task.reason


def test_service_returning_nothing_after_sending_is_looked_up(approve):
    task, writes, checks = approve(after="忘了回傳 Success")
    assert (task.state, writes, checks) == (TaskState.DONE, 1, [False])


def test_cancel_when_nothing_was_sent_stays_cancelled(approve):
    task, writes, checks = approve(before=TimeoutError("連線逾時"), cancel=True)
    assert (task.state, writes, checks) == (TaskState.CANCELLED, 0, [False])
    task, writes, checks = approve(before=Failure("cancelled"), cancel=True)
    assert (task.state, writes, checks) == (TaskState.CANCELLED, 0, [])


def test_server_error_that_was_not_written_is_a_plain_failure(approve):
    task, writes, _ = approve(before=http_error(503))
    assert (task.state, writes, task.attempts) == (TaskState.FAILED, 0, 1)
    assert "HTTP 503" in task.reason and "待確認" not in task.reason


@pytest.mark.parametrize("error", [AuthExpired("401"), ConfigError("缺 url"), http_error(302), http_error(403), http_error(409)],
                         ids=str)
def test_errors_that_mean_not_sent_are_not_looked_up(approve, error):
    task, writes, checks = approve(before=error)
    assert (task.state, writes, checks) == (TaskState.FAILED, 0, []) and "待確認" not in task.reason


def test_dry_run_never_looks_up(approve):
    task, writes, checks = approve(before=TimeoutError("逾時"), dry_run=True)
    assert (task.state, writes, checks) == (TaskState.FAILED, 0, []) and "待確認" not in task.reason


def test_idempotent_service_still_unknown_after_every_resend(approve, config):
    config.services["oa_approve"].config["idempotent"] = True
    task, _, checks = approve(before=TimeoutError("逾時"), outcome=None)
    assert task.state == TaskState.FAILED and "送出結果待確認" in task.reason
    assert task.attempts == len(checks) == 1 + config.settings["retry"]["times"]


def test_resend_refused_does_not_settle_the_first_unknown_one(approve, config):
    """第一次其實寫進去了但查不出來；重送時服務說「已不在待辦，未送出」，講的只是第二次。"""
    config.services["oa_approve"].config["idempotent"] = True
    task, writes, _ = approve(after=TimeoutError("逾時"), outcome=None)
    assert (task.state, writes, task.attempts) == (TaskState.FAILED, 1, 2) and "送出結果待確認" in task.reason


def test_cancel_while_waiting_to_resend_an_unknown_one(engine, config, monkeypatch):
    config.services["oa_approve"].config["idempotent"] = True
    config.services["oa_approve"].config["retry"] = {"times": 2, "backoff_sec": 30}
    monkeypatch.setattr(oa.MockOAApprove, "check_outcome", lambda self, task, ctx: None)
    oa.simulate_timeout_after_write(1)
    row = next(t for t in oa._tickets(12) if t["status"] == "待簽核")
    task = engine.submit_group(config.find_item("home.a"), [row], [row["id"]])[1][0]
    wait_until(lambda: "秒後重試" in (engine.repo.get_task(task.id).message or ""))
    engine.cancel(task.id)
    wait_until(lambda: engine.repo.get_task(task.id).state.is_terminal)
    task = engine.repo.get_task(task.id)
    assert task.state == TaskState.FAILED and "送出結果待確認" in task.reason and oa.write_count(row["id"]) == 1


def test_read_services_are_unchanged(engine, config, monkeypatch):
    from services.mock.oa import MockOADownload
    for error, attempts in ((http_error(502), 1), (TimeoutError("逾時"), 1 + config.settings["retry"]["times"])):
        def run(self, task, ctx, error=error):
            raise error
        monkeypatch.setattr(MockOADownload, "run", run)
        row = oa._tickets(1)[0]
        task = engine.submit_group(config.find_item("home.d"), [row], [row["id"]])[1][0]
        wait_until(lambda: engine.repo.get_task(task.id).state.is_terminal)
        task = engine.repo.get_task(task.id)
        assert (task.state, task.attempts) == (TaskState.FAILED, attempts) and "待確認" not in task.reason


def test_program_killed_while_sending_is_pending_confirmation(config, tmp_path):
    """程式在執行中被關掉：寫入類可能已送出，讀取類只是中斷。"""
    repo = Repository(tmp_path / "r.db")
    sending = Task(service_id="oa_approve", label="簽核中", state=TaskState.RUNNING)
    trial = Task(service_id="oa_approve", label="試跑中", state=TaskState.RUNNING, dry_run=True)
    reading = Task(service_id="quick_job", label="讀取中", state=TaskState.RUNNING)
    for t in (sending, trial, reading):
        repo.save_task(t)
    report = Engine(config, repo).recover()
    assert "送出結果待確認" in repo.get_task(sending.id).reason and repo.get_task(sending.id).state == TaskState.FAILED
    assert repo.get_task(trial.id).reason == repo.get_task(reading.id).reason == "interrupted"
    assert report.interrupted == 3 and "1 筆送出結果待確認" in report.message


@pytest.mark.parametrize("after", [TimeoutError("等待回覆逾時"), None], ids=["查明已寫入", "正常回覆"])
def test_cancelled_batch_stops_even_if_the_running_step_was_written(engine, monkeypatch, after):
    """批次跑到寫入步驟時按取消：這一步已經寫入，照實記成功；但後面的步驟不可以再跑。"""
    running, resume = threading.Event(), threading.Event()

    def run(self, task, ctx):
        running.set()
        resume.wait(5)
        if after is not None:
            raise after
        return Success()

    monkeypatch.setattr(oa.MockOAApprove, "run", run)
    monkeypatch.setattr(oa.MockOAApprove, "check_outcome", lambda self, task, ctx: "written")
    item = MenuItem(key="7", label="取消測試", type="batch", path="t.cancel",
                    steps=[{"service": "oa_approve", "params": {}}, {"service": "quick_job", "params": {}}])
    batch = engine.submit(item, {})
    assert running.wait(5)
    assert engine.cancel()
    resume.set()
    wait_until(lambda: engine.repo.get_batch(batch.id).state.is_terminal)
    batch, steps = engine.repo.get_batch(batch.id), engine.batch_steps(batch.id)
    assert batch.state == TaskState.CANCELLED and "第 1 步已完成" in batch.reason
    assert [s.state for s in steps] == [TaskState.DONE]
