"""结果缓存：`generation_cache` / `generation_cache_runs` 两表。

## 两份数据

| 项 | 本仓库 |
|---|---|
| 数据库文件 | `<ws>/.stardust/generation-cache.sqlite` |
| 表 | 两张表 + 两条索引 + 两列兼容补丁 |
| TTL | 7 天 |
| 上限 | `generation_cache` 1000 行 / `generation_cache_runs` 5000 行 |
| 命中 | 过期先删、产出物核验、`hit_count + 1` |
| 写入 | 冲突时更新 + `prune` |
| 裁剪 | 四条：过期、超上限、runs 过期、runs 超上限 |
| 产出物判定依据 | 文件存在且落在工作区内 |

## 这是另一批库

这两张表由代码内迁移建在 `<工作区>/.stardust/generation-cache.sqlite` 里。
本模块照这条边界：**单独一个数据库文件**，不并进 `index.sqlite`、不并进画布文件、
不并进台账 JSON。

打开数据库照本仓库 SQLite 规矩（`vault_store/store.py` 的五条 pragma 与单连接 +
一把 `RLock`）：WAL / `busy_timeout=5000` / `synchronous=NORMAL` /
`foreign_keys=ON` / `cache_size=-8000`。**惰性打开数据库**（第一次读/写才建文件）：
生产入口建 app 时不写入磁盘（惰性打开数据库）。

## 记录差别

1. **`cache_key` 用任务号**：完整设计里这一格是请求摘要的 sha256。
   A4 查询按任务号找结果，而本轮唯一写入方是 A4 的成功支 ⇒ 任务号直接当键。
   请求摘要 → 缓存行的映射要等提交口接缓存时才有对端；本模块**不伪造摘要**。
2. **产出物路径允许工作区内的绝对路径**：引擎成功回表给的就是绝对路径。
   本模块放行"落在工作区里"的绝对路径，越界（含 `..` 逃逸）照样判不命中。
3. **`generation_cache_runs` 只建表、本轮不写**：该表服务 DAG 的 run_id →
   cache_key 映射；本仓库 A4 查询没有 DAG 链，写它只能编一个 run_id。表与索引建好，
   **不造假行**。

## 清理边界

| 时点 | 数据库文件 | 行 |
|---|---|---|
| TTL 到期（7 天） | 保留：不删文件、不执行 VACUUM | 读取时删该行；写入时 prune 再扫 |
| 产出物不在 | 保留 | 读取时删该行 |
| 超上限 | 保留 | prune 按 updated_at 只保留最新 1000 行；runs 保留最新 5000 行 |
| 切工作区 | 旧工作区那份留在原地；连接由 app 关闭；新工作区第一次查询才懒建 | 不搬移：两边各是各的库 |
| 卸载 | 不在卸载清理范围：本仓库没有"卸载时删工作区缓存"的代码 | 同上 |
| 关闭数据库 | 只 close 连接（SQLite 按 WAL 收尾）；不删文件、不 VACUUM | 不改动行 |

**行级 prune ≠ 文件级删除**：
- 行级：TTL/产出物不在/超上限 ⇒ DELETE 行；数据库文件、两张表、两条索引都还在；
  `hit_count` 随行消失。
- 文件级：只有人工删整个库/工作区才发生；本模块没有自动删库路径。

**备份是否覆盖**：
- 画布安全备份不覆盖：`canvas/backup.py` 的 `canvas-backups/` 只备份画布 JSON。
- 项目导出 zip 已排除：`canvas/archive_bundler.py` 的 `EXCLUDED_SUBPATHS` 收本库与
  伴生三件——`.stardust/generation-cache.sqlite` 与其 `-wal`/`-shm`/`-journal`
  （主数据库名见 `GENERATION_CACHE_FILENAME`）⇒ 导出/迁移项目时不会进包。排除理由：
  派生缓存、7 天 TTL、可按任务重建。
  （旧包若带过它们，导入剪枝 `is_archive_junk` 用同一张表，解包时一并删掉。）
- 即便旧包带过，恢复后也不可用：`response_json` 的产出物路径是原工作区绝对路径，
  换路径导入后过不了 `_workspace_file_exists` ⇒ 首次查询按"产出物不在"删行。
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from canvas import internal_storage
from canvas.vault_store.store import PRAGMA_STATEMENTS

logger = logging.getLogger(__name__)

# 缓存库文件名。
GENERATION_CACHE_FILENAME: Final = "generation-cache.sqlite"

# TTL：7 天。
CACHE_TTL_MS: Final = 7 * 24 * 60 * 60 * 1000

# 上限：主表 1000 行 / runs 5000 行。
MAX_CACHE_ROWS: Final = 1000
MAX_CACHE_RUN_ROWS: Final = 5000

# 写入方写死的两格；本模块把它们提成常量（禁止魔法字符串）。
CACHE_KIND_GENERATE: Final = "generate"
CACHE_STATUS_SUCCEEDED: Final = "succeeded"

# A4 手上没有"请求从哪儿来"的凭证：`source` 本该是调用方记着的事实；
# 本仓没有这份凭证 ⇒ **不猜**（与 `generation_ledger.resolve_generation_queue_source`
# 的 `unknown` 同一条口径）。
CACHE_SOURCE_UNKNOWN: Final = "unknown"

# 产物扩展名认不出媒体类型时的落值（列 NOT NULL，所以必须有个诚实的值）。
CACHE_MEDIA_TYPE_UNKNOWN: Final = "unknown"

# 本模块的 DDL（逐列 / 逐索引定义）。
_SCHEMA_SQL: Final = """
    CREATE TABLE IF NOT EXISTS generation_cache (
      cache_key TEXT,
      kind TEXT NOT NULL,
      source TEXT NOT NULL,
      media_type TEXT NOT NULL,
      status TEXT NOT NULL,
      request_json TEXT NOT NULL,
      response_json TEXT NOT NULL,
      created_at INTEGER NOT NULL,
      updated_at INTEGER NOT NULL,
      expires_at INTEGER,
      hit_count INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (cache_key)
    );

    CREATE TABLE IF NOT EXISTS generation_cache_runs (
      run_id TEXT,
      cache_key TEXT NOT NULL,
      synthetic INTEGER NOT NULL DEFAULT 0,
      recorded INTEGER NOT NULL DEFAULT 0,
      source TEXT,
      request_json TEXT,
      source_node_id TEXT,
      placeholder_id TEXT,
      created_at INTEGER NOT NULL,
      updated_at INTEGER NOT NULL,
      PRIMARY KEY (run_id)
    );

    CREATE INDEX IF NOT EXISTS idx_generation_cache_kind_updated ON generation_cache(kind, updated_at);
    CREATE INDEX IF NOT EXISTS idx_generation_cache_runs_cache_key ON generation_cache_runs(cache_key);
"""

# 写入方的 UPSERT：冲突时只更六格——`created_at` 与
# `hit_count` **不动**（前者是首次写入的时刻，后者是命中累计）。
_UPSERT_SQL: Final = """
    INSERT OR ABORT INTO generation_cache (
      cache_key, kind, source, media_type, status, request_json, response_json,
      created_at, updated_at, expires_at, hit_count
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
    ON CONFLICT (cache_key) DO UPDATE SET
      updated_at = excluded.updated_at,
      expires_at = excluded.expires_at,
      status = excluded.status,
      source = excluded.source,
      media_type = excluded.media_type,
      request_json = excluded.request_json,
      response_json = excluded.response_json
    WHERE true
"""

# 查询条件：只认 generate ＋ succeeded。
_LOOKUP_SQL: Final = """
    SELECT response_json, expires_at
      FROM generation_cache
     WHERE cache_key = ? AND status = 'succeeded' AND kind = 'generate'
"""


class GenerationResultCacheError(RuntimeError):
    """本文件判定为**调用方写错了**（缺必填字段 / 形状不对）——不是"缓存没命中"。"""


def _now_ms() -> int:
    """毫秒时间戳（`created_at` / `expires_at` 都是毫秒）。"""
    return int(time.time() * 1000)


def _stable_json(value: Mapping[str, Any]) -> str:
    """稳定序列化的等价物（键排序、无多余空白）——同一份内容两次写同一个串。

    ★ 只给 `request_json` 用：请求走稳定序列化，
    对响应走普通 JSON 序列化——**响应保留键序**。
    """
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_text(value: Mapping[str, Any]) -> str:
    """普通 JSON 序列化的等价物：**保留键序**（成功体的键序是对外契约的一部分）。"""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _ensure_column(
    connection: sqlite3.Connection, table: str, column: str, declaration: str
) -> None:
    """旧数据库补列；新数据库这两列已在 DDL 里。

    ★ 表名 / 列名 / 声明是本模块的常量，并非外部来源——`PRAGMA table_info` 不接受
    绑定参数（`table_info(?)` 是语法错），只能拼字符串，此处没有注入口子。
    """
    rows = connection.execute(f"PRAGMA table_info({table})").fetchall()
    if any(row[1] == column for row in rows):
        return
    connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


def _migrate(connection: sqlite3.Connection) -> None:
    """开库即建表。"""
    connection.executescript(_SCHEMA_SQL)
    _ensure_column(connection, "generation_cache_runs", "source", "TEXT")
    _ensure_column(connection, "generation_cache_runs", "request_json", "TEXT")


class GenerationResultCache:
    """`<ws>/.stardust/generation-cache.sqlite` 的唯一开库点。

    公开面只有 `lookup` / `attach` / `close` / `cache_path`；连接与游标不对外递
    （与 `VaultStore` 同一条口径）。所有读写在进程内一把 `RLock` 下串行。
    """

    def __init__(
        self,
        workspace_dir: str | Path,
        *,
        clock: Callable[[], int] | None = None,
    ) -> None:
        """`clock` 只给用例拨表用（TTL 判据要确定）；
        生产里就是 `time.time()` 的毫秒版。
        """
        self._workspace_dir = str(workspace_dir)
        self._cache_path = str(
            internal_storage.internal_subpath(
                self._workspace_dir, GENERATION_CACHE_FILENAME
            )
        )
        self._lock = threading.RLock()
        self._connection: sqlite3.Connection | None = None
        self._now: Callable[[], int] = clock if clock is not None else _now_ms

    @property
    def cache_path(self) -> str:
        """库文件的绝对路径（日志 / 用例观测用；不是连接句柄）。"""
        return self._cache_path

    # ── 读：命中 / 过期删行 / 产物校验 ─────────────────────────────────

    def lookup(self, cache_key: str) -> dict[str, Any] | None:
        """按任务号取一份可交付的结果；命中时把该行标记为「刚刚用过」。

        校验次序是「先过期、后产物」：过期的行已无再验产物的价值；坏响应
        （解析不出对象）与产物缺失一样不可交付，都按未命中当场删行——留着只会
        让下一次查询重复做同样的无用功。`hit_count` 与 `updated_at` 写在同一条
        语句里，两者必须同进同退，读者不该看到「次数涨了、时间没动」的中间态。
        """
        if not isinstance(cache_key, str) or not cache_key:
            return None
        with self._lock:
            connection = self._db()
            row = connection.execute(_LOOKUP_SQL, (cache_key,)).fetchone()
            if row is None:
                return None
            now = int(self._now())
            raw_response, expires_at = row
            if expires_at is not None and expires_at < now:
                self._delete(connection, cache_key)
                return None
            response = _parse_response(raw_response)
            if response is None:
                self._delete(connection, cache_key)
                return None
            if not self._files_exist(response):
                self._delete(connection, cache_key)
                return None
            with connection:
                connection.execute(
                    "UPDATE generation_cache SET hit_count = hit_count + 1, updated_at = ?"
                    " WHERE cache_key = ?",
                    (now, cache_key),
                )
            return response

    # ── 写：UPSERT ＋ prune ────────────────────────────────────────────

    def attach(
        self,
        *,
        cache_key: str,
        kind: str,
        source: str,
        media_type: str,
        status: str,
        request: Mapping[str, Any],
        response: Mapping[str, Any],
    ) -> bool:
        """写一条成功结果；产物不在就不写（回 `False`）。

        形状校验有意放在一切副作用之前：调用方拼错字段时要立刻得到一条可读的
        错误，而不是先落半份缓存、再让读取侧替它猜。UPSERT 与 prune 同在一个
        事务里，读者看不到「新行已到、旧行未清」的中间盘面。
        """
        for name, value in (
            ("cache_key", cache_key),
            ("kind", kind),
            ("source", source),
            ("media_type", media_type),
            ("status", status),
        ):
            if not isinstance(value, str) or not value:
                raise GenerationResultCacheError(
                    f"结果缓存字段 {name} 必须是非空字符串（实际 {value!r}）"
                )
        if not isinstance(request, Mapping):
            raise GenerationResultCacheError(
                f"request 必须是对象（实际是 {type(request).__name__}）——它整份进 "
                "request_json 那一格"
            )
        if not isinstance(response, Mapping):
            raise GenerationResultCacheError(
                f"response 必须是对象（实际是 {type(response).__name__}）——它整份进 "
                "response_json 那一格"
            )
        if not self._files_exist(response):
            return False
        now = int(self._now())
        expires_at = now + CACHE_TTL_MS
        with self._lock:
            connection = self._db()
            with connection:
                connection.execute(
                    _UPSERT_SQL,
                    (
                        cache_key,
                        kind,
                        source,
                        media_type,
                        status,
                        _stable_json(request),
                        _json_text(response),
                        now,
                        now,
                        expires_at,
                    ),
                )
                self._prune(connection)
        return True

    # ── 关库 ────────────────────────────────────────────────────────────

    def close(self) -> None:
        """关连接（重复调用无害）；关失败只留痕，不把退出弄脏。"""
        with self._lock:
            connection = self._connection
            self._connection = None
        if connection is None:
            return
        try:
            connection.close()
        except Exception:  # noqa: BLE001 —— 关停路只记不抛（照 `_app_lifespan` 那条）
            logger.warning("关闭结果缓存库失败：%s", self._cache_path, exc_info=True)

    # ── 私有：开库 / 删行 / 裁剪 / 产物判据 ────────────────────────────

    def _db(self) -> sqlite3.Connection:
        """懒开库：五条 pragma 照本仓顺序 ＋ `migrate`；半开连接不许漏出去。"""
        with self._lock:
            if self._connection is not None:
                return self._connection
            self._cache_path = str(
                internal_storage.internal_subpath(
                    self._workspace_dir, GENERATION_CACHE_FILENAME, for_write=True
                )
            )
            Path(self._cache_path).parent.mkdir(parents=True, exist_ok=True)
            # Why check_same_thread=False：A4 路由在事件循环线程、用例在测试线程，
            # 线程之间的串行由 `self._lock` 管（与 VaultStore 同一条理由）。
            connection = sqlite3.connect(self._cache_path, check_same_thread=False)
            try:
                for statement in PRAGMA_STATEMENTS:
                    connection.execute(statement)
                _migrate(connection)
                connection.commit()
            except BaseException:
                # 开库失败就关连接：半开状态不许漏出去。
                connection.close()
                raise
            self._connection = connection
            return connection

    def _delete(self, connection: sqlite3.Connection, cache_key: str) -> None:
        with connection:
            connection.execute(
                "DELETE FROM generation_cache WHERE cache_key = ?", (cache_key,)
            )

    def _prune(self, connection: sqlite3.Connection) -> None:
        """按四条界限清行：主表过期、主表超上限、runs 过期、runs 超上限。

        调用方已经开了事务，这里只发语句、不再开一层——另起事务会把「写入 +
        裁剪」拆成两个提交点，中间的盘面对读者可见。
        """
        now = int(self._now())
        statements = (
            (
                "DELETE FROM generation_cache WHERE expires_at IS NOT NULL AND expires_at < ?",
                (now,),
            ),
            (
                "DELETE FROM generation_cache WHERE cache_key IN ("
                " SELECT cache_key FROM generation_cache ORDER BY updated_at DESC"
                " LIMIT -1 OFFSET ?)",
                (MAX_CACHE_ROWS,),
            ),
            (
                "DELETE FROM generation_cache_runs WHERE updated_at < ?"
                " OR (cache_key NOT IN (SELECT cache_key FROM generation_cache)"
                " AND (synthetic = 1 OR recorded = 1))",
                (now - CACHE_TTL_MS,),
            ),
            (
                "DELETE FROM generation_cache_runs WHERE run_id IN ("
                " SELECT run_id FROM generation_cache_runs ORDER BY updated_at DESC"
                " LIMIT -1 OFFSET ?)",
                (MAX_CACHE_RUN_ROWS,),
            ),
        )
        for statement, parameters in statements:
            connection.execute(statement, parameters)

    def _files_exist(self, response: Mapping[str, Any]) -> bool:
        """产物存在判据。

        `response` 是 A4 成功体的两格：`result`（引擎回表，承重键 `ok` / `outputs`）
        ＋ `asset`（记录摘要）。任一份产物不在 / 越界 ⇒ 判"不在"。
        """
        result = response.get("result")
        asset = response.get("asset")
        if not isinstance(result, Mapping) or result.get("ok") is not True:
            return False
        if not isinstance(asset, Mapping):
            return False
        outputs = result.get("outputs")
        if not isinstance(outputs, list) or not outputs:
            return False
        for item in outputs:
            if not isinstance(item, str) or not item:
                return False
            if not self._workspace_file_exists(item):
                return False
        return True

    def _workspace_file_exists(self, path_text: str) -> bool:
        """产物在不在：相对路径按工作区根解析，绝对路径必须**落在工作区里**。

        ★ 产物存在判据（见模块头记录差异 2）：放行工作区内绝对路径，
        越界（`..` 逃逸 / 别处盘符）一律判不在。
        """
        root = Path(self._workspace_dir).resolve()
        candidate = Path(path_text)
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            resolved = candidate.resolve()
            resolved.relative_to(root)
        except (OSError, ValueError):
            return False
        return resolved.is_file()


def _parse_response(raw: str) -> dict[str, Any] | None:
    """`response_json` 解析：坏串 / 非对象 ⇒ `None`（调用方按未命中删行）。"""
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        logger.warning("结果缓存的 response_json 解析不出对象——按未命中处置")
        return None
    if not isinstance(parsed, dict):
        logger.warning(
            "结果缓存的 response_json 不是对象（实际 %s）——按未命中处置",
            type(parsed).__name__,
        )
        return None
    return parsed
