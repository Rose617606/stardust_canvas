"""资产中心存储底座（`api/asset-center` 31 条路由的服务层，M6-a 包）。

本包只有服务层、没有路由。模块切法：

| 模块 | 职责 |
|---|---|
| `paths` | 数据路径与布局常量 |
| `migrations` | 迁移执行器 |
| `store` | SQLite 存储 |
| `bundle` | 资产包服务的存储半面 |

**不在本包**（收窄后交出，记录在案）：
- 4 个 Repo → **M6-b**（行投影尚未逐项核对）；
- `Materializer` → **M6-d**（Windows hardlink/junction 真机验证先行）；
- `wipeAll` → **M6-g**（唯一消费方 `POST internal/reset` 不做）。
"""
