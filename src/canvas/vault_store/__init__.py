"""工作区资产索引库（vault）的存储底座 —— 存储换底的 P1。

这个包是**唯一的硬前置**，只做四件事：

1. `<ws>/.stardust/index.sqlite` 的开库（六条 pragma）；
2. 1 份初始迁移 `0001_stardust_vault.sql`（一份事务化建出完整结构）；
3. 一把进程内 `RLock` + 显式写事务；
4. 一条**跨包规矩**的门禁：公开成员不得返回连接 / 游标
   （即不提供「按库名取连接」这类外借入口）。

往后在这上面长出来的三个子仓库（可并行开发）：

| 包 | 文件 | 是什么 |
|---|---|---|
| P2 | `repo.py` | `AssetRepo` —— `assets` 域（36 条语句） |
| P3 | `text_versions_repo.py` / `project_anchors_repo.py` | 两个域子仓库 |
| P4 | `recovery.py` | 索引自我修复（见证 / manifest / `VACUUM INTO` / 启动闸） |

三个包共用一条不变量：**同一个 `VaultStore` 实例、同一条连接、同一把锁**；它们都
构造时注入 `VaultStore`，语句走包内接缝 `store._connection`（私有），**不许新增任何
公开成员往外递句柄**——撞门禁就见 `tests/canvas/test_vault_store_handle_gate.py`。

★ **本文件由 P1 独家定稿**（包内约定第 1 条）：「`vault_store/__init__.py`
由 P1 独家定稿，且**不导出任何子仓库**——只导出 `VaultStore` 与错误类型，`__all__`
**精确等于**那个清单。」
**Why 这条要紧**：P2/P3/P4 的新模块都落在 P1 建的同一个目录里；若每个包都要在
`__init__.py` 上挂一笔，"文件不相交"当场不成立（那条约定第 2 条）——所以子仓库一律
**按模块路径** import（`from canvas.vault_store.text_versions_repo import TextVersionRepo`），
**不经过包的顶层**。`store.py` 里的其余名字（`MIGRATIONS_DIR` / `run_migrations` /
`resolve_workspace_asset_index_path` / 那两个常量）同理按模块路径取。
⇒ 白名单由 `test_package_exports_are_exactly_the_whitelist` **精确**钉住（多一个少一个都红）。
"""

from canvas.vault_store.store import (
    MigrationConflictError,
    MigrationFailedError,
    SchemaAheadError,
    VaultStore,
)

__all__ = [
    "MigrationConflictError",
    "MigrationFailedError",
    "SchemaAheadError",
    "VaultStore",
]
