"""命令列入口：

  python -m tuiflow          開 TUI
  python -m tuiflow check    只檢查 config/ 的 YAML
  python -m tuiflow login    用設定的 profile 開瀏覽器，手動登入 SSO 後關閉
  python -m tuiflow log      顯示 log 檔位置與最後幾行（-n 行數）
"""
from __future__ import annotations

import argparse
import logging
import platform
import sys
from pathlib import Path

from tuiflow import __version__, logging_setup
from tuiflow.errors import ConfigError
from tuiflow.sanitize import escape_controls
from tuiflow.storage.config_loader import AppConfig, config_dir, load_config

log = logging.getLogger("tuiflow")


def setup_logging(config: AppConfig, command: str = "run") -> Path | None:
    """依 settings.yaml 的 log 設定寫檔；沒接到的例外也寫進去。回傳 log 檔（關閉時 None）。"""
    try:
        path = logging_setup.configure(config.settings)
    except logging_setup.LogConfigError as e:
        print(f"（{e}，這次不寫 log）", file=sys.stderr)
        return None
    logging_setup.install_excepthooks()
    o = config.settings["log"]
    log.info("===== tuiflow %s %s 啟動 =====", __version__, command)
    log.info("Python %s／%s；設定 %s；資料庫 %s", platform.python_version(), platform.platform(), config.root_dir,
             config.settings["db_path"])
    log.info("log 等級 %s（第三方 %s），單檔 %s MB、保留 %s 個", o["level"], o["libs_level"], o["max_mb"],
             o["backups"])
    return path


def load_or_exit() -> AppConfig:
    try:
        return load_config()
    except ConfigError as e:
        print(f"設定錯誤（{config_dir()}）：\n  {e}", file=sys.stderr)
        sys.exit(2)


def cmd_run() -> None:
    from tuiflow.app import TuiflowApp
    from tuiflow.storage.repository import Repository
    from tuiflow.tasks.engine import Engine

    from tuiflow.storage.instance_lock import AlreadyRunning, InstanceLock

    config = load_or_exit()
    log_file = setup_logging(config)
    db_path = config.resolve_path(config.settings["db_path"])
    lock = InstanceLock(db_path)
    try:
        lock.acquire()  # 一定要在 recover() 之前
    except AlreadyRunning as e:
        print(str(e), file=sys.stderr)
        sys.exit(3)
    try:
        repo = Repository(db_path)
        engine = Engine(config, repo)
        report = engine.recover()
        app = TuiflowApp(config, engine, report)
        try:
            app.run()
        finally:
            engine.stop()
            log.info("===== tuiflow 結束（代碼 %s）=====", app.return_code)
        log_file = logging_setup.current_file() or log_file
        if app.return_code and log_file:
            print(f"詳細錯誤已寫入 log：{log_file}", file=sys.stderr)
    finally:
        lock.release()


def cmd_check() -> None:
    c = load_or_exit()
    n = 0

    def count(items):
        nonlocal n
        for i in items:
            n += 1
            count(i.items)
    count(c.menu)
    print(f"OK：{len(c.services)} 個服務、{n} 個選單項目、{len(c.keys.shortcuts)} 個直達鍵（{c.root_dir}）")


def cmd_login() -> None:
    from tuiflow.services.auth import BrowserProfile
    from tuiflow.services.selenium_base import make_driver

    c = load_or_exit()
    setup_logging(c, "login")
    prof = next((a for a in c.auth.values() if isinstance(a, BrowserProfile)), None)
    if prof is None:
        print("services.yaml 沒有 type: browser_profile 的 auth", file=sys.stderr)
        sys.exit(2)
    path = prof.browser_profile()
    path.mkdir(parents=True, exist_ok=True)
    drv = make_driver(prof.browser, path, c.settings.get("browser_driver_path"))
    try:
        drv.get(c.settings.get("login_url") or "about:blank")
        input(f"已用 profile {path} 開啟瀏覽器。登入完成後回到這裡按 Enter 關閉…")
    finally:
        drv.quit()


def cmd_export(days: int, fmt: str | None, only_failed: bool) -> None:
    from datetime import datetime, timedelta

    from tuiflow.storage.export import export_history
    from tuiflow.storage.repository import Repository

    c = load_or_exit()
    setup_logging(c, "export")
    repo = Repository(c.resolve_path(c.settings["db_path"]))
    since = datetime.now() - timedelta(days=days)
    rows = [r for r in repo.list_history(100000, only_failed) if r.created_at >= since]
    path = export_history(rows, repo.batch_steps, c.settings["export"]["dir"], fmt or c.settings["export"]["format"])
    print(f"已匯出 {len(rows)} 筆：{path}")


def cmd_log(lines: int) -> None:
    """顯示 log 檔位置與最後幾行。"""
    c = load_or_exit()
    o = c.settings["log"]
    path = Path(o["file"])
    print(f"log 檔：{path}（{'寫入中' if o['enabled'] else '已關閉'}，等級 {o['level']}）")
    if not path.exists():
        print("（還沒有 log 檔）")
        return
    with path.open(encoding="utf-8", errors="replace") as f:
        tail = f.readlines()[-lines:]
    print(escape_controls("".join(tail)), end="")  # 舊版寫的 log 可能還有控制碼


def cmd_window() -> None:
    """run.bat 預設走這裡：開專用 Windows Terminal 視窗；不行就在目前視窗執行。"""
    from tuiflow.launcher import launch

    c = load_or_exit()
    opts = c.settings["window"]
    if opts["enabled"]:
        why = launch(c.root_dir.parent, opts)
        if why is None:
            return
        print(f"（{why}，改在目前視窗執行）")
    cmd_run()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="tuiflow")
    p.add_argument("command", nargs="?", default="run", choices=["run", "window", "check", "login", "export", "log"])
    p.add_argument("--days", type=int, default=30, help="export：最近幾天（預設 30）")
    p.add_argument("--format", choices=["xlsx", "csv"], help="export：檔案格式（預設看 settings.yaml）")
    p.add_argument("--failed", action="store_true", help="export：只匯出失敗")
    p.add_argument("-n", "--lines", type=int, default=40, help="log：顯示最後幾行（預設 40）")
    args = p.parse_args(argv)
    if args.command == "export":
        cmd_export(args.days, args.format, args.failed)
        return
    if args.command == "log":
        cmd_log(args.lines)
        return
    {"run": cmd_run, "window": cmd_window, "check": cmd_check, "login": cmd_login}[args.command]()


if __name__ == "__main__":
    main()
