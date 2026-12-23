"""寫回設定檔：寫到一半失敗（磁碟滿）時，原檔不變，也不留下暫存檔。"""
import os
import sys

import pytest

from tuiflow.storage import settings_writer as w

WRITERS = {
    "settings.yaml": lambda p: w.update_settings(p, {"retry.times": 3}),
    "keys.yaml": lambda p: w.update_keys(p, {"history": ["h"]}),
    "menu.yaml": lambda p: w.update_action_keys(p, {0: "z"}),
}


def snapshot(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


@pytest.mark.parametrize("name", WRITERS)
@pytest.mark.parametrize("step", ["fsync", "replace"])
def test_failed_write_keeps_the_original(cfg_dir, monkeypatch, name, step):
    before = snapshot(cfg_dir)

    def fail(*_args):
        raise OSError(28, "磁碟已滿")
    monkeypatch.setattr(w.os, step, fail)
    with pytest.raises(OSError, match="磁碟已滿"):
        WRITERS[name](cfg_dir / name)
    assert snapshot(cfg_dir) == before


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 沒有 resource 模組")
@pytest.mark.parametrize("name", WRITERS)
def test_disk_full_half_way_keeps_the_original(cfg_dir, name):
    import resource
    import signal
    before = snapshot(cfg_dir)
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    old = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (300, hard))
    try:
        with pytest.raises(OSError):
            WRITERS[name](cfg_dir / name)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
        signal.signal(signal.SIGXFSZ, old)
    assert snapshot(cfg_dir) == before


@pytest.mark.skipif(sys.platform == "win32", reason="權限位元與符號連結只在 Linux／macOS 測")
def test_symlink_and_permissions_are_kept(cfg_dir, tmp_path):
    real = tmp_path / "dotfiles.yaml"
    link = cfg_dir / "settings.yaml"
    os.replace(link, real)
    real.chmod(0o640)
    link.symlink_to(real)
    w.update_settings(link, {"retry.times": 3})
    assert link.is_symlink() and "times: 3" in real.read_text(encoding="utf-8")
    assert real.stat().st_mode & 0o777 == 0o640
