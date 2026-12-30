"""资产中心 bundle 服务。

| 本模块的符号 | 职责 |
|---|---|
| `resolve_root` | 解析当前活动根目录（每次重读 env） |
| `get_active_root` | 返回本网关的有效根，供搬家源校验 |
| `has_database` | 判断库文件是否存在，区分「空库」与「库文件不存在」 |
| `get_bundle` | 取当前根下的 bundle：懒开、缓存、失败回 503 |
| `reset` | 关库清缓存，下一次取按新根重开 |
| `set_active_root` | 改写 env 中的根目录并 reset，使换目录即时生效 |

关键语义：

- **懒开 + 读端点不建库**：`require_write=False` 且库文件不存在 → `None`，
  读端点回空集合而不是把库凭空建出来。
- **~~开库前先查迁移锁~~（已撤，审计 #3）**：这里之前有一道 `.migration.lock`
  闸，只读不写、从不生效，已撤。真要防并发要补写者／释放，那是另一笔。
- **缓存按 rootPath 复用**：同根返回同一个 bundle（store 单例）；根变了先关旧
  再开新。
- **打开失败 → 503 `asset_center_unavailable`**：ADR-009 定的错误契约——
  磁盘级错误（NAS 掉了/盘满/库损坏/权限）不许污染调用方主循环，日志里留
  原始错误供对账。
- **`resolve_root` 每读一次 env**：主进程改目录后经 `internal/reset` 广播重置，
  下次取 bundle 就落在新根上。

**有意取舍**：
- bundle 结构带全量 `{store, root_path, 4 Repo, materializer}`——Repo 由 M6-b
  挂上、Materializer 由 M6-d 挂上，与 store 同一次组装。
- `wipeAll` 不建在本模块——唯一消费方 `POST internal/reset`；清根执行体另置
  `canvas.asset_center.wipe` 的 `wipe_all`。
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass

from canvas.asset_center import paths
from canvas.asset_center.materializer import Materializer
from canvas.asset_center.repo import (
    EntityAttachmentRepo,
    EntityRepo,
    EntitySuggestionRepo,
    WorkspaceEntityRefRepo,
)
from canvas.asset_center.store import SqliteStore
from canvas.group_execution import ServiceUnavailableError
from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)

# 派生库路径的两个字面量常量化（工程规范底线 #1）
META_DIR_NAME = "meta"
ASSET_CENTER_SQLITE_FILENAME = "asset-center.sqlite"

# 503 信封（{code, message}）
UNAVAILABLE_ENVELOPE = {
    "code": "asset_center_unavailable",
    "message": "ASSET_CENTER_UNAVAILABLE",
}


@dataclass(frozen=True)
class AssetCenterBundle:
    """资产中心 bundle 的组装结果。

    store、4 个 Repo 与 Materializer 在同一次组装中挂上（M6-b／M6-d），
    共用同一个库与根路径。
    """

    store: SqliteStore
    root_path: str
    ent_repo: EntityRepo
    att_repo: EntityAttachmentRepo
    ref_repo: WorkspaceEntityRefRepo
    sug_repo: EntitySuggestionRepo
    materializer: Materializer


class AssetCenterBundleOps:
    """资产中心 bundle 的懒开与缓存服务（不含 `wipeAll`）。"""

    def __init__(self) -> None:
        self._bundle: AssetCenterBundle | None = None
        # ★ A-2（审查）：懒开库的原子闸。get_bundle 的
        # check（缓存命中）→ 开库 → 赋值 之前是 check-then-act：两线程同时
        # 首取会各开一条连接跑迁移，输家 SQLITE_BUSY → 503 且连接泄漏
        # （审查真跑复现）。慢路径（开库段）进这把锁并二查缓存。
        self._open_lock = threading.Lock()

    def resolve_root(self) -> str:
        """解析当前活动根目录。

        Why 入参是 env 值本身：调用方传入 env 值，本函数负责 env → 默认两档；
        env 检查是第一优先级，每次调用都重读 env。
        """
        return paths.resolve_asset_center_root(os.environ.get(paths.STARDUST_ASSET_CENTER_DIR_ENV))

    def get_active_root(self) -> str:
        """返回本网关的有效根，供搬家源校验。"""
        return self.resolve_root()

    def has_database(self) -> bool:
        """判断库文件是否存在：区分「空库」与「库文件不存在」的正信号——读端点
        对不存在的库回空集合，调用方要分类必须用这个，不能拿
        `entities.length === 0` 当「已初始化空库」。"""
        return os.path.exists(
            os.path.join(self.resolve_root(), META_DIR_NAME, ASSET_CENTER_SQLITE_FILENAME)
        )

    def get_bundle(self, require_write: bool = False) -> AssetCenterBundle | None:
        """取当前根下的 bundle：库不存在且不要求写时回 `None`，否则懒开并缓存。"""
        root_path = self.resolve_root()
        # 这里之前有一道 `.migration.lock` 闸，只读不写、从不生效，已撤。
        # 真要防并发要补写者／释放，那是另一笔。
        # 快路径：缓存命中直接回（无锁读；CPython 属性读原子）
        if self._bundle is not None and self._bundle.root_path == root_path:
            return self._bundle
        # ★ A-2：慢路径（开库段）原子化——双查缓存，输家拿赢家的那份
        with self._open_lock:
            if self._bundle is not None and self._bundle.root_path == root_path:
                return self._bundle
            db_path = os.path.join(root_path, META_DIR_NAME, ASSET_CENTER_SQLITE_FILENAME)
            db_exists = os.path.exists(db_path)
            if not db_exists and not require_write:
                return None
            if self._bundle is not None:
                # 根变了——先关旧（关失败只 warn 不挡路），再开新
                try:
                    self._bundle.store.close()
                except Exception as error:
                    logger.warning(
                        "getBundle: failed to close previous bundle before reopen: %s",
                        error,
                    )
                self._bundle = None
            logger.info(
                "Initializing SqliteStore at %s (requireWrite=%s)", db_path, require_write
            )
            try:
                store = SqliteStore(db_path)
            except Exception as error:
                logger.error("Asset-center SqliteStore unavailable at %s: %s", db_path, error)
                raise ServiceUnavailableError(dict(UNAVAILABLE_ENVELOPE)) from error
            ent_repo = EntityRepo(store.db)
            att_repo = EntityAttachmentRepo(store.db)
            ref_repo = WorkspaceEntityRefRepo(store.db)
            sug_repo = EntitySuggestionRepo(store.db)
            # Materializer 与 4 Repo 同一次组装（M6-d 挂上的槽位）
            materializer = Materializer(
                ent_repo=ent_repo,
                att_repo=att_repo,
                ref_repo=ref_repo,
                asset_center_root=root_path,
            )
            bundle = AssetCenterBundle(
                store=store,
                root_path=root_path,
                ent_repo=ent_repo,
                att_repo=att_repo,
                ref_repo=ref_repo,
                sug_repo=sug_repo,
                materializer=materializer,
            )
            self._bundle = bundle
            return bundle

    def reset(self) -> None:
        """关库清缓存，下一次取按新根重开。"""
        if self._bundle is not None:
            self._bundle.store.close()
            self._bundle = None

    def set_active_root(self, directory: str | None) -> None:
        """切换活动根目录。

        Why 必须改 env 而不只是 reset：`resolve_root` 每次重读 env——spawn 出的
        网关子进程 env 在启动时冻结，纯 reset 只会重读到同一个旧值；改 env 才能
        让同会话换目录生效。空/纯空白 → 删 env（回落配置/默认），reset-to-default。
        """
        if directory is None:
            trimmed = ""
        else:
            trimmed = trim_text(directory)
        if trimmed != "":
            os.environ[paths.STARDUST_ASSET_CENTER_DIR_ENV] = trimmed
        else:
            os.environ.pop(paths.STARDUST_ASSET_CENTER_DIR_ENV, None)
        self.reset()
