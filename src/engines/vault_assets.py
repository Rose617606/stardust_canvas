"""`Assets` 实现：把 vault 的**同步**读口包成引擎边界要的**异步**形状。

## 这一件在链上的位置

画布按一下 → `canvas.group_execution` 的 `CanvasGroupExecutor` →（参考素材要解析路径时）
→ **本文件** → `Vault.get`。

## 期望值从哪来（每一格都有出处，复核可逐格对照）

| 这一段 | 出处 |
|---|---|
| 契约形状：一个异步 `get(asset_id)` | `Assets`（`src/canvas/group_execution.py` 的 `Assets`，协议形状为 "`assetsService.get(id)`" 的接口形态（引擎边界）：回 `{path}` 或空） |
| 底下那一跳：`Vault.get`（按 `asset_id` 查，非字符串回 `None`；底层 `AssetStore.get` → `selectByIdStmt`） | `src/canvas/vault.py` 的 `Vault.get` |
| 回的是**库里那一行**（`id` / `path` POSIX 相对 / `name` / `type` / `metadata`…） | 行组装在 `src/canvas/vault.py` 的 `Vault._enroll`；`path` 是 POSIX 相对见 `src/canvas/vault.py` 的 `Vault._enroll` |
| 消费方怎么用：自己读 `.path`、按 **JS 真值**过滤空串 | `resolve_asset_paths`（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.resolve_asset_paths`） |
| 非字符串 id 判成"查不到"，**不抛** | `src/canvas/vault.py` 的 `Vault.get`（"Why 非字符串回 `None` 而不是抛"） |

## 为什么是"薄包一层"（这一件的全部内容就是这一句）

引擎边界要的是 `await assets.get(id)`（协议是 `async def`），而 `Vault.get` 是同步的
——本文件补的就是这一跳。**归一、挑字段、造新 dict 一概不做**：

- 行的形状是 vault 的契约（`path` 已经是 POSIX 相对，见上表），本层再转一次路径
  就等于把两处口径绑在一起；
- 消费方的判据（`.path` 的真值）是**照真实行形状**定的，包一层就是换了一个输入域；
- 加一道 `isinstance(asset_id, str)` 会把"没有这一行"劈成两种（上游只有一种：
  一次 `WHERE id = ?` 查不到）。

## 与 `asset_center/canvas_drop.py` 的 `VaultAssetsBridge` 的关系

那个桥（`src/canvas/asset_center/canvas_drop.py` 的 `VaultAssetsBridge`）**不是**该对象的别名，
也不该合并：

- 它的 `get` 是**同步**的（对上的是 asset_center 那套上游风格的调用面），
  本边界要的是 `async def`；
- 它还带一个 `update(asset_id, {metadata})`，而 `Assets` 协议里**没有**这个方法。

两处要的是同一个底层读口（`Vault.get`），所以**共用那一跳**就够了，不必共用外壳。
"""

from __future__ import annotations

import asyncio
from typing import Any

__all__ = ["VaultAssets"]


class VaultAssets:
    """`canvas.group_execution.Assets` 的实现（引擎边界上的资产读口）。

    `vault` 就是 `src/canvas/vault.py` 的 `Vault`（生产接线里是
    `Canvas.vault` —— 与画布服务**同一个实例**，`src/server/app.py`）。
    为了不给测试造一个真库，本类只要求它有一个 `get`；这也是这个类不 import
    `Vault` 类型的原因（导入只为注解而换来一条反向依赖，不值）。
    """

    def __init__(self, vault: Any) -> None:
        self._vault = vault

    async def get(self, asset_id: str) -> Any:
        """按 id 问 vault 要那一行；查不到回 `None`。

        ★ 原样进、原样出，**一个字段都不动**（见模块 docstring）：返回的就是
        `Vault.get` 交出来的那个对象（`is`），不是等值拷贝——消费方要判的
        "拿到的是不是库里那一行"因此成立（`to_thread` 传的是引用，`is` 语义不变）。

        ★ Why `to_thread`（审查 A-3）：`Vault.get` 是同步的
        （进 `store.write_lock` + SELECT），直跑＝事件循环线程排队等同一把被
        enroll 长临界区握住的锁。同批注入的 `canvas_reference_paths` /
        `workspace_file_reader` 都守这条纪律，本文件对齐——阻塞 I/O 不许留在
        事件循环上。
        """
        return await asyncio.to_thread(self._vault.get, asset_id)
