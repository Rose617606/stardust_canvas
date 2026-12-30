"""`file_ops._vault_fork` / `_vault_delete_by_path` 的**失败回滚**边角。

正常路径（拷贝成功、行字段齐全）另有用例覆盖；
这一层专补失败注入格：

| 钉什么 | 为什么 |
|---|---|
| fork 落库失败 → 新文件撤掉、行不在、异常上抛 | 行写入抛错时新文件删除、错误继续上抛；行由写入口整段保证 |
| fork 行插不进且无既有行 → 文件撤掉 + 那句落库失败消息 | 没有既有行可回退：撤掉新副本，错误里带目标路径 |
| fork 行插不进但有既有行 → 回既有行 | 该路径已有行：返回那行，新副本留作它的文件 |
| delete 落库失败 → 行还在（事务回滚） | 删除在单个写事务里：抛错即回滚，按 id 与按路径都还读得到 |
| delete 无这一行 → 假 | 以受影响行数判成败：零行即假，不抛 |

失败注入一律打在**公开写口**上（`insert_row_and_persist` / `delete_row_by_path`），
不碰私有实现；守的判据是"失败之后工作区与库里都不留半截状态"：
文件那一半（新副本）在抛错时撤掉，行那一半由写入口**整段**保证——
要么一起在、要么一起不在。
"""

from pathlib import Path
from typing import Any

import pytest

from canvas import file_ops
from canvas.file_ops import FileOpPlainError
from canvas.vault import Vault

FORK_ID = "fork-00000000-0000-4000-8000-000000000000"


def _seed_source_row(vault: Vault, path: str, file_size: int) -> dict[str, Any]:
    row = {
        "id": "src-1",
        "path": path,
        "type": "text",
        "name": path,
        "time": "2026-01-01T00:00:00.000Z",
        "fileSize": file_size,
        "quick_hash": "h",
        "metadata": {"model": "x"},
    }
    assert vault.insert_row_and_persist(row)
    return row


def test_fork_落库失败_文件撤掉_异常上抛(tmp_path: Path, monkeypatch: Any) -> None:
    vault = Vault(tmp_path, new_asset_id=lambda: FORK_ID)
    (tmp_path / "a.md").write_bytes(b"blob")
    _seed_source_row(vault, "a.md", 4)

    def boom(asset: dict[str, Any]) -> bool:  # noqa: ARG001
        raise OSError("disk full")

    monkeypatch.setattr(vault, "insert_row_and_persist", boom)

    with pytest.raises(OSError, match="disk full"):
        file_ops._vault_fork(vault, "src-1", "b.md")

    assert not (tmp_path / "b.md").exists()  # 文件撤掉：落库抛错不留新文件
    assert vault.get(FORK_ID) is None  # 行不在库里


def test_fork_行插不进_有既有行_回既有行(tmp_path: Path, monkeypatch: Any) -> None:
    vault = Vault(tmp_path, new_asset_id=lambda: FORK_ID)
    (tmp_path / "a.md").write_bytes(b"blob")
    _seed_source_row(vault, "a.md", 4)
    existing = {
        "id": "taken-1",
        "path": "b.md",
        "type": "text",
        "name": "b.md",
        "time": "2026-01-01T00:00:00.000Z",
        "fileSize": 4,
        "quick_hash": "h",
        "metadata": {},
    }
    assert vault.insert_row_and_persist(existing)
    # 并发写者的竞态形状：unique_path 看到时还没有、insert 时已有——单写者环境里
    # 用两个猴子补丁复现：unique_path 假装没看见，insert 假装撞上。
    monkeypatch.setattr(vault, "unique_path", lambda name: "b.md")
    monkeypatch.setattr(vault, "insert_row_and_persist", lambda candidate: False)

    result = file_ops._vault_fork(vault, "src-1", "b.md")

    assert result["id"] == "taken-1"  # 回既有行：插入返回假但路径已有行


def test_fork_行插不进_无既有行_文件撤掉_错误消息固定(
    tmp_path: Path, monkeypatch: Any
) -> None:
    vault = Vault(tmp_path, new_asset_id=lambda: FORK_ID)
    (tmp_path / "a.md").write_bytes(b"blob")
    _seed_source_row(vault, "a.md", 4)
    # 盘上先放一个 b.md 占位 → unique_path 会给 b(1).md；再让插入恒失败。
    (tmp_path / "b.md").write_bytes(b"occupied")
    monkeypatch.setattr(vault, "insert_row_and_persist", lambda candidate: False)

    with pytest.raises(FileOpPlainError) as caught:
        file_ops._vault_fork(vault, "src-1", "b.md")

    assert "insertRecord returned false for path='b(1).md'" in str(caught.value)
    assert not (tmp_path / "b(1).md").exists()  # 新文件撤掉
    assert (tmp_path / "b.md").read_bytes() == b"occupied"  # 占位文件没被动


def test_delete_by_path_无此行_回假(tmp_path: Path) -> None:
    vault = Vault(tmp_path)

    assert file_ops._vault_delete_by_path(vault, "nope.md") is False


def test_delete_by_path_清行_重载后不在(tmp_path: Path) -> None:
    vault = Vault(tmp_path)
    _seed_source_row(vault, "a.md", 1)

    assert file_ops._vault_delete_by_path(vault, "a.md") is True
    assert vault.get("src-1") is None

    reloaded = Vault(tmp_path)
    assert reloaded.get("src-1") is None  # 库里也没有（另起一个实例读回来）


def test_delete_by_path_落库失败_行还在(tmp_path: Path, monkeypatch: Any) -> None:
    vault = Vault(tmp_path)
    _seed_source_row(vault, "a.md", 1)

    def boom(rel_path: Any) -> bool:
        raise OSError("disk full")

    monkeypatch.setattr(vault, "delete_row_by_path", boom)

    with pytest.raises(OSError, match="disk full"):
        file_ops._vault_delete_by_path(vault, "a.md")

    assert vault.get("src-1") is not None  # 行还在
    assert vault.get_by_path("a.md") is not None
