"""`vault_archive.snapshot_vault` 的直接行为契约。

路由测试已覆盖端到端；本件把快照函数自己的四格钉死：
1. 工作区不符 ⇒ 先报错、**不碰磁盘**（不建目录、不 VACUUM）；
2. 通过后顺序固定：建父目录 → 清旧快照 → 写锁内 `VACUUM INTO` → 回读大小；
3. 返回形状恰好 `{"sizeBytes": ...}`，值是快照文件的真实字节数；
4. 旧快照先删（旧内容不会留在新快照里），缺席的旧件按 force 删除处理。
"""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from canvas.vault_archive import WorkspaceMismatchError, snapshot_vault

SNAPSHOT_PAYLOAD = b"snapshot: fresh vault bytes"


class _FakeConnection:
    def __init__(
        self,
        executed: list[tuple[str, tuple[object, ...]]],
        lock_states: list[bool],
        lock: threading.Lock,
    ) -> None:
        self._executed = executed
        self._lock_states = lock_states
        self._lock = lock

    def execute(self, sql: str, params: tuple[object, ...]) -> None:
        # 真 VACUUM INTO 拒绝已存在的目标文件：旧快照必须先删掉。
        target = Path(str(params[0]))
        assert not target.exists(), "VACUUM INTO target already exists"
        self._lock_states.append(self._lock.locked())
        self._executed.append((sql, params))
        target.write_bytes(SNAPSHOT_PAYLOAD)


class _FakeStore:
    def __init__(self) -> None:
        self.executed: list[tuple[str, tuple[object, ...]]] = []
        self.lock_states: list[bool] = []
        self.write_lock = threading.Lock()
        self._connection = _FakeConnection(self.executed, self.lock_states, self.write_lock)


def _service(workspace: Path, store: _FakeStore) -> SimpleNamespace:
    return SimpleNamespace(workspace_dir=str(workspace), vault_store=store)


def test_mismatch_raises_before_any_disk_action(tmp_path: Path) -> None:
    store = _FakeStore()
    service = _service(tmp_path / "bound", store)
    target = tmp_path / "nested" / "snapshot.sqlite"

    with pytest.raises(WorkspaceMismatchError) as raised:
        snapshot_vault(service, str(target), str(tmp_path / "other"))

    assert raised.value.requested_dir == str(tmp_path / "other")
    assert raised.value.bound_dir == str(tmp_path / "bound")
    assert store.executed == []
    assert not target.parent.exists()


def test_mismatch_message_renders_none_and_keeps_empty_string() -> None:
    # 绑定值为 None ⇒ 占位 <none>；空串照留（只有 None 才换占位）。
    assert "<none>" in str(WorkspaceMismatchError("req", None))

    store = _FakeStore()
    service = SimpleNamespace(workspace_dir="", vault_store=store)
    with pytest.raises(WorkspaceMismatchError) as empty_bound:
        snapshot_vault(service, "x.sqlite", "req")
    assert str(empty_bound.value).endswith("绑定的是 ")


def test_success_creates_parent_discards_old_and_returns_measured_size(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    store = _FakeStore()
    target = workspace / ".stardust" / ".tmp" / "snapshot.sqlite"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"stale bytes that must be replaced")

    result = snapshot_vault(_service(workspace, store), str(target), str(workspace))

    assert result == {"sizeBytes": len(SNAPSHOT_PAYLOAD)}
    assert target.read_bytes() == SNAPSHOT_PAYLOAD
    assert len(store.executed) == 1
    sql, params = store.executed[0]
    assert sql == "VACUUM INTO ?"
    assert params == (str(target),)
    assert store.lock_states == [True]  # VACUUM 时写锁确实拿着
    assert store.write_lock.locked() is False  # 已退出写锁


def test_missing_old_snapshot_is_tolerated(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    store = _FakeStore()
    target = workspace / "parent-does-not-exist" / "snapshot.sqlite"

    result = snapshot_vault(_service(workspace, store), str(target), str(workspace))

    assert result == {"sizeBytes": len(SNAPSHOT_PAYLOAD)}
    assert target.is_file()
