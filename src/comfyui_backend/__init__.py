"""首启托管 ComfyUI 后端（MVP 骨架）。

## 这个包回答什么

「第一台干净机器上，怎么把托管 ComfyUI 装起来、起起来、把模型目录接上。」
安装包**只带清单 + 脚本**，二进制不随包嵌；首次启动按清单下载 → 双校验 →
解压到版本目录 → 建 venv → 离线装依赖 → 原子改名 → 拉进程 → 轮询就绪。

## 五件与模块对应

| 件 | 模块 | 管什么 |
|---|---|---|
| 1 | `manifest` | 清单 schema、`FILL` 占位拒绝、win32-x64 显卡目标选择 |
| 2 | `downloader` | `.part` 断点、sha256/size 双校验、失败冷却 |
| 3 | `installer` | `backend/<id>.tmp` → 原子改名、venv 路径、`.ready`/`current.json` |
| 4 | `launcher` | argv/env 组装、`/system_stats` 就绪轮询、限时停 |
| 5 | `model_paths` / `model_dirs` / `model_pack` | `activeDirectory` 唯一真源与事务写、目录快照/校验、starter 包下载与已装判定 |

模型目录快照正常**只读**；P-435 老配置分叉时，首次快照会做**一次性对齐写**
（对齐 `activeDirectory` + 写标记），之后不再写。

## 执行链现状

`installer` 已覆盖完整执行链：字节数 + sha256 双校验 → 安全解压到
`backend/<id>.tmp` → 建 venv → 离线 pip → 原子改名 → 写 `current.json` →
**最后**写 `.ready`；失败落 `install-state.json`（全局诊断，不参与完成判定）
并回滚本次版本目录/标记/指针，保证下次可重试。硬杀留下的 staging/版本目录
由 `backend/<id>.tmp.lock` 判定归属：pid 已死才改名隔离（`stale-*`，保留证据），
存活/无法判定回 `staging-exists`/`target-exists`（retryable），不误伤另一进程。

## 本包不做（范围外，不是忘了）

- 不下载 ComfyUI 二进制；模型包下载只在 `model_pack` 的清单范围内进行；
- 不接线桌面壳与安装包脚本：本轮是**可独立验收的骨架**；
- 不做候选清单远端拉取（`STARDUST_COMFYUI_CANDIDATE_LATEST_URL` 那条支线）。

## 对外契约

每个模块的拒绝分支都用稳定的 `code` 字符串（如 `unpublished`、`size-mismatch`、
`target-exists`、`start-timeout`），上层负责翻成人话；日志只记原因，不记凭据。
"""

from __future__ import annotations

__all__: list[str] = []
