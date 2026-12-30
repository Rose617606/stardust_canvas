"""`VaultAssets`（`canvas.group_execution.Assets` 的实现）的单元测试。

## 期望值从哪来（逐条坐标）

| 这一段 | 出处 |
|---|---|
| 契约形状：**一个异步 `get(asset_id)`** | `Assets`（`src/canvas/group_execution.py` 的 `Assets` Protocol 定义） |
| 回什么：**vault 那一行**（含 `id` / `path`）或 `None` | 同上 Protocol docstring；行形状见 `src/canvas/vault.py` 的 `Vault._enroll` |
| 底下的读口是 `Vault.get`（按 id） | `src/canvas/vault.py` 的 `Vault.get` |
| ★ **不做路径解析、不做类型转换** | 消费方 `resolve_asset_paths` 自己读 `.path` 并按 JS 真值过滤（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.resolve_asset_paths`）；vault 那边也不是"转换"——行的 `path` 本来就是 POSIX 相对（`src/canvas/vault.py` 的 `Vault._enroll`） |
| 非字符串 id 的处置**在 vault 那一层**（回 `None`，不抛） | `src/canvas/vault.py` 的 `Vault.get`（"Why 非字符串回 `None` 而不是抛"）——本层**不许**加一道自己的清洗 |

## 这一件为什么这么薄

它的全部价值在于"把 vault 的**同步**读口包成执行器边界要的**异步**形状"这一跳。
任何"顺手归一"（`to_posix_relative` / `str()` / 挑字段造新 dict）都会让消费方
拿到一个**不是库里那一行**的东西——`resolve_asset_paths` 的真值判据是照着
真实行形状定的，包一层就等于换了一个输入域。
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from canvas.group_execution import CanvasGroupExecutor
from engines.vault_assets import VaultAssets


class _FakeVault:
    """记下每次问的是什么 id、把预置的行直接交出去。

    ★ 非字符串判成"查不到"这一格是**照真库**写的（`src/canvas/vault_store/repo.py` 的
    `find_hash_size_match`：`if not isinstance(asset_id, str): return None`）——
    替身不照真库的话，"本层不清洗"这句就测不出实话
    （一个 dict 键会让替身当场 TypeError）。
    """

    def __init__(self, rows: dict[Any, Any]) -> None:
        self.rows = rows
        self.asked: list[Any] = []

    def get(self, asset_id: Any) -> Any:
        self.asked.append(asset_id)
        if not isinstance(asset_id, str):
            return None
        return self.rows.get(asset_id)


# ── 契约形状 ────────────────────────────────────────────────────────


def test_get是异步的_形状照Protocol() -> None:
    """`Assets` 里那一句是 `async def get(...)`（`src/canvas/group_execution.py` 的 `Assets`）。

    改坏了怎么红：把 `async` 去掉 ⇒ 本用例当场红；而真实故障是
    `resolve_asset_paths` 拿一个 dict 去 `await`（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.resolve_asset_paths`），
    画布侧报一句看不出所以然的 TypeError。
    """
    assert inspect.iscoroutinefunction(VaultAssets.get) is True


def test_构造只吃一个vault_别的位置参数不认() -> None:
    """形状是 `__init__(self, vault)`——不塞第二个位置参数。"""
    with pytest.raises(TypeError):
        VaultAssets(object(), object())  # type: ignore[misc]


# ── 拿得到 / 拿不到 ─────────────────────────────────────────────────


async def test_查得到时_回的就是vault那一行_同一个对象() -> None:
    """**同一个对象**（`is`），不是等值的拷贝——"薄包一层"的全部意思。

    改坏了怎么红：把 `return row` 换成 `return dict(row)` ⇒ 本用例红。
    真故障是消费方拿到的行与库里那行**脱钩**（改一处另一处不变），
    排障时看到两份"都对不上"的数据。
    """
    row = {"id": "asset-1", "path": "output_files/comfyui/p1/abc/x.png", "name": "x.png"}
    vault = _FakeVault({"asset-1": row})

    assert await VaultAssets(vault).get("asset-1") is row


async def test_查不到时回None() -> None:
    """查不到就是 `None`（Protocol docstring "回 `{path}` 或空"）。"""
    assert await VaultAssets(_FakeVault({})).get("asset-missing") is None


@pytest.mark.parametrize("row", [42, "not-a-row", [], {}])
async def test_行形状畸形也原样带出_本层不做类型转换(row: Any) -> None:
    """库给了个不成形状的东西，本层**不替它修**、也不改判成 `None`。

    Why：本层判"这行能不能用"就等于把 vault 的判据复制了一份（两份判据迟早漂）。
    真正该判的地方是消费方（`resolve_asset_paths` 用 `_member` + JS 真值）
    与建节点那一层（`create_add_node` 判可用 id，`src/canvas/service.py` 的 `Canvas.create_add_node`）。
    """
    vault = _FakeVault({"asset-1": row})

    assert await VaultAssets(vault).get("asset-1") is row


# ── 传参：给什么、问什么 ────────────────────────────────────────────


@pytest.mark.parametrize("asset_id", ["asset-1", "", None, 42, {"a": 1}])
async def test_调用方给什么id就原样问vault(asset_id: Any) -> None:
    """id **一个字节都不清洗**：`None` / `42` / 空串 / 一个 dict 都直接交给 vault。

    判据在 vault 那一层（`src/canvas/vault.py` 的 `Vault.get`：非字符串回 `None` 而不是抛）。
    本层若加一道 `isinstance(asset_id, str)`，等于在"没有这一行"之外多造一种
    "参数不合法"——而那两种在库里是同一种（一次 `WHERE id = ?` 查不到）。
    """
    vault = _FakeVault({})

    await VaultAssets(vault).get(asset_id)

    assert vault.asked == [asset_id]


async def test_不缓存_每次调用都问一次vault() -> None:
    """本层**不掺记忆**：两次问同一个 id 就是两次读口调用。

    改坏了怎么红：在 `VaultAssets` 里加一个 `_cache` ⇒ 本用例红。
    Why 不许有：撤删窗口里同一 id 的行会变（`src/canvas/vault.py` 的 `Vault.get`），
    缓存等于在执行器边界上替库做一次"我记得它是那样"。
    """
    row = {"id": "asset-1", "path": "a/b.png"}
    vault = _FakeVault({"asset-1": row})
    assets = VaultAssets(vault)

    assert await assets.get("asset-1") is row
    assert await assets.get("asset-1") is row
    assert vault.asked == ["asset-1", "asset-1"]


# ── 线程约束（代码评审 A-3）──────────────────────────


async def test_底层读口跑在worker线程_不占事件循环() -> None:
    """★ A-3：`Vault.get` 是同步的（进 `store.write_lock` + SELECT），async def
    里直跑＝事件循环线程排队等同一把被 enroll 长临界区（4MB 哈希＋重试睡眠，
    `src/canvas/vault.py` 的 `Vault.enroll_asset`）握住的锁——整站请求停摆等这一格。

    同一次注入（`src/server/app.py` 的 `create_app`）的另外两件（`canvas_reference_paths.py`
    与 `workspace_file_reader.py`）都走 `asyncio.to_thread`，这一层此前是唯一漏网。

    改坏了怎么红：把 `to_thread` 换回直调 ⇒ 记录到的线程 == 事件循环线程 ⇒ 红。
    """
    import threading

    main_thread = threading.get_ident()
    seen: dict[str, int] = {}

    class _ThreadRecordingVault:
        def get(self, asset_id: Any) -> Any:
            seen["thread"] = threading.get_ident()
            return {"id": asset_id, "path": "a/b.png"}

    assets = VaultAssets(_ThreadRecordingVault())

    assert await assets.get("asset-1") == {"id": "asset-1", "path": "a/b.png"}
    assert seen["thread"] != main_thread, "同步 SQLite 读被留在了事件循环线程上（A-3 回归）"


# ── 消费方那一侧：真接上执行器能用 ──────────────────────────────────


async def test_接上执行器_能解析出资产路径并照真值过滤() -> None:
    """把这一层交给 `CanvasGroupExecutor`，`resolve_asset_paths` 拿得到路径
    （`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.resolve_asset_paths`）——**这是这一层存在的唯一目的**。

    三格一起钉：查得到的带出 `path`；查不到的静默跳过；`path` 是空串的
    也跳过（JS 真值）。
    """
    rows = {
        "asset-1": {"id": "asset-1", "path": "output_files/comfyui/p1/abc/a.png"},
        "asset-empty-path": {"id": "asset-empty-path", "path": ""},
    }
    executor = CanvasGroupExecutor(canvas_service=object(), assets=VaultAssets(_FakeVault(rows)))

    resolved = await executor.resolve_asset_paths(
        ["asset-1", "asset-missing", "asset-empty-path"]
    )

    assert resolved == ["output_files/comfyui/p1/abc/a.png"]
