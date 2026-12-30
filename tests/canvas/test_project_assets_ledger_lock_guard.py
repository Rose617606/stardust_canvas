"""D-02b 守卫单测：`project_assets._anchor_ledger_lock` 的接线不变量。

真 vault 上账本读改写必须与 `Vault.project_asset_anchors` /
`set_project_asset_anchors` 的读写口共用 `VaultStore.write_lock`；接线漂移
（`_index_lock` 不是那一个对象，或缺失）必须**响亮失败**，不许静默退回模块锁
——模块锁挡不住 `Vault` 自己的读写口，propagate 与 anchor 的丢更新窗口会重新
打开，且两发回执仍是 201。本文件钉的是守卫本身，不是并发行为
（并发行为见 `tests/seam/test_d02b_anchor_propagate_race.py`）。

★ 变异读数：让 `_anchor_ledger_lock` 静默退回模块锁（或删掉守卫）⇒ 本条红。
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from canvas import project_assets as project_assets_module
from canvas.vault import Vault


def _vault(workspace: Path) -> Vault:
    return Vault(workspace, sleep=lambda _seconds: None)


def test_真vault_账本锁就是_store_write_lock(tmp_path: Path) -> None:
    """线接对时守卫放行：返回的必须是 `store.write_lock` 那一个对象。"""
    vault = _vault(tmp_path)
    assert (
        project_assets_module._anchor_ledger_lock(vault)  # noqa: SLF001
        is vault._store.write_lock  # noqa: SLF001
    )


def test_index_lock_漂移或缺失_响亮失败(tmp_path: Path) -> None:
    """两种接线漂移都不许静默降级成模块锁。"""
    vault = _vault(tmp_path)

    # ① `_index_lock` 指向另一把锁：比较不成立 ⇒ 抛不变量异常。
    original_lock = vault._index_lock  # noqa: SLF001
    vault._index_lock = threading.RLock()  # noqa: SLF001
    try:
        with pytest.raises(project_assets_module.AnchorLedgerLockInvariantError):
            project_assets_module._anchor_ledger_lock(vault)  # noqa: SLF001
    finally:
        vault._index_lock = original_lock  # noqa: SLF001

    # ② 缺 `_index_lock`：会退回模块锁 ⇒ 同样抛。
    del vault._index_lock  # noqa: SLF001
    with pytest.raises(project_assets_module.AnchorLedgerLockInvariantError):
        project_assets_module._anchor_ledger_lock(vault)  # noqa: SLF001


def test_无store测试替身_走模块兜底锁() -> None:
    """测试替身没有 `_store`：不是真 vault，走模块兜底锁（同进程仍串行）。"""

    class _VaultStub:
        pass

    assert (
        project_assets_module._anchor_ledger_lock(_VaultStub())  # noqa: SLF001
        is project_assets_module._ANCHOR_LEDGER_FALLBACK_LOCK  # noqa: SLF001
    )
