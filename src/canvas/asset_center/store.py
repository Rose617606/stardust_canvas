"""资产中心 SQLite 连接管理。

关键语义：

- 打开前 `mkdir -p` 库目录（`:memory:` 除外）；
- `journal_mode = WAL`（`:memory:` 或 `skip_wal` 时跳过）——
  WAL 是「独立一套库」的构成要件，且渲染端读端点可以只读并发；
- `foreign_keys = ON`——4 表的 `ON DELETE CASCADE` 语义靠它生效；
- **开库即跑迁移**；
- 引擎：Python 标准库 `sqlite3`。

**503 语义不在这里**：打开失败原样抛（sqlite3 异常），由 bundle 层统一翻成
`asset_center_unavailable`——本层不吞错（工程规范底线 #7）。
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from canvas import db_metrics
from canvas.asset_center.migrations import run_migrations

logger = logging.getLogger(__name__)

# 内存库路径的字面量。
_MEMORY_PATH = ":memory:"


class SqliteStore:
    """资产中心的 SQLite 连接：打开、PRAGMA、迁移、关闭。"""

    def __init__(
        self,
        db_path: str,
        skip_wal: bool = False,
        migrations_dir: Path | None = None,
    ) -> None:
        # 库目录不存在就递归建（内存库无目录可言）
        if db_path != _MEMORY_PATH:
            parent = Path(db_path).parent
            parent.mkdir(parents=True, exist_ok=True)
        # Why check_same_thread=False：TestClient 的线程池会在请求之间换线程，
        # 而 sqlite3 默认绑定创建线程（M6-b 挂 Repo 时加）。
        # ★ A-2 更正（审查）：本连接注释曾自述「连接的使用是
        # 严格串行的（sync 服务方法在单事件循环上整段跑完，中间无 await 让出）」
        # ——该前提已被引擎边界的 to_thread 包装（canvas_reference_paths）打破：
        # worker 线程与循环线程共用本连接。串行化现由 repo._DB_LOCK 承担（全部
        # 读写经三助手 + _transaction，锁覆盖全量连接使用点）。
        self._connection = sqlite3.connect(db_path, check_same_thread=False)
        try:
            # WAL；内存库设了也无效，跳过
            if not skip_wal and db_path != _MEMORY_PATH:
                self._connection.execute("PRAGMA journal_mode = WAL")
            # 外键约束：4 表的 ON DELETE CASCADE 靠它生效
            self._connection.execute("PRAGMA foreign_keys = ON")
            # ★ A-2：busy_timeout 显式化。Python connect 默认 timeout=5s 本就
            # 等效 5000ms（审查把「没显式设」误读为「零等待」）——写出明面，
            # 消除对隐式默认的依赖，与 vault_store 的规矩对齐。
            self._connection.execute("PRAGMA busy_timeout = 5000")
            # 开库即迁移（migrations_dir 为 None 走运行器默认目录）
            if migrations_dir is None:
                run_migrations(self._connection)
            else:
                run_migrations(self._connection, migrations_dir)
            # ★ A6（判据①）：开库即打一行库大小——
            # 内存库跳过（没有"文件大小"这回事）；取数失败只 warn，绝不挡开库。
            if db_path != _MEMORY_PATH:
                try:
                    logger.info(
                        "[db] asset-center size: %s path=%s",
                        db_metrics.format_database_size(
                            db_metrics.database_size_bytes(self._connection)
                        ),
                        db_path,
                    )
                except Exception as error:  # 防御：取数失败只降级成 warn
                    logger.warning("[db] asset-center size reading failed: %s", error)
        except BaseException:
            # 半开状态的连接不能漏出去（打开失败时资源也要干净）
            self._connection.close()
            raise

    @property
    def db(self) -> sqlite3.Connection:
        """底层连接。"""
        return self._connection

    def close(self) -> None:
        """关闭连接。"""
        self._connection.close()
