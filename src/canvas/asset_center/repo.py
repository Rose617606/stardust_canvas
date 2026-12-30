"""资产中心 4 个 Repo（实体 / 附件 / 工作区引用 / 建议）：表行的读写口。

本模块的读写都落在调用方传入的当前活连接上；只做 SQL 与
行 → API 对象的映射。

关键语义：

- **行读取**：查询结果按列名组装 dict；Python 侧用
  `cursor.description` 建 dict（与 migrations.py 的 `dict(zip(names, row))`
  同一机械）——**不动** `SqliteStore` 的 `row_factory`（全局共享态，少一处共享）。
- **`update` 的空 patch 早退**：无字段可改时**不动**
  `updated_at`。
- **`increment_use_count` 不 bump `updated_at`**，且 0 行更新**抛错**：
  静默吞掉会让 UI 的使用次数排序与事实漂移而没有信号。
- **`get` 滤软删行**，`get_including_deleted` 不滤——两条
  读路永远不吵架：按 id 取单条时，软删与否是调用方显式选的。
- **id 生成**：行 id 用 RFC 9562 UUIDv7；Python 3.14 stdlib `uuid.uuid7()`，
  3.12/3.13 回退到 `secrets` 手拼的同规格值。
- **时间戳**：全部经 `_now_ms()`（毫秒时间戳）——全模块唯一的时间入口。
  测试时固定同一毫秒值，结果即确定（含键序）。
- **JSON 落库**：`json.dumps(..., ensure_ascii=False, separators=(",", ":"))`：
  无空格、非 ASCII 原样——盘上字节紧凑且稳定。
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
import uuid
from typing import Any, Sequence

from canvas.asset_center.attachment_validator import ENTITY_TYPES
from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)

# ★ 资产中心单库单连接的**连接锁**。
# 前提是「连接的使用严格串行（sync 服务方法在单事件循环上整段
# 跑完）」——引擎边界的 to_thread 包装（canvas_reference_paths）
# 打破了它：worker 线程与循环线程共用这条无锁连接，并发写事务交错（SAVEPOINT
# 互搅）已真跑复现。模块级 RLock 是对的刀口：资产中心同一时刻只有一条活连接
# （bundle 换根时旧关新开），锁保护的是「对当前活连接的使用」；全部读写
# 都经本模块三助手 + service._transaction，四个函数包锁即全量串行化。
# Why RLock：_transaction 的锁内事务体还会调三助手读，须可重入。
_DB_LOCK = threading.RLock()

ENTITY_TYPE_SET = set(ENTITY_TYPES)
# **4 类**——document 不在内（schema 有 5 类，suggestion 白名单 4 类）
ATTACHMENT_KIND_SET = {"image", "video", "audio", "text"}

# `_ABSENT` 哨兵（与 None 区分：读取缺席与显式 null 的判据不同——
# Python 的 dict.get 缺省都是 None，必须分开）
_ABSENT = object()


# RFC 9562 §5.7 UUIDv7 位布局（自最高位起）：[48 位 unix_ts_ms][4 位 ver=0111]
# [12 位 rand_a][2 位 var=10][62 位 rand_b]。
_UUID_V7_TIMESTAMP_BITS = 48
_UUID_V7_TIMESTAMP_MASK = (1 << _UUID_V7_TIMESTAMP_BITS) - 1
_UUID_V7_VERSION = 0b0111
_UUID_V7_RAND_A_BITS = 12
_UUID_V7_RAND_B_BITS = 62
_UUID_V7_TIMESTAMP_SHIFT = 80
_UUID_V7_VERSION_SHIFT = 76
_UUID_V7_RAND_A_SHIFT = 64
_UUID_V7_VARIANT = 0b10
_UUID_V7_VARIANT_SHIFT = 62


def _uuid_v7() -> str:
    """生成 RFC 9562 UUIDv7 字符串。

    Why 两条路：`uuid.uuid7()` 是 Python 3.14 才进 stdlib 的；3.12/3.13
    运行期没有该属性，直接调用会在首次建实体时炸 `AttributeError`。回退路径按
    RFC 9562 §5.7 手拼同规格的值（48 位毫秒时间戳 ＋ ver 0111 ＋ rand_a
    12 位 ＋ var 10 ＋ rand_b 62 位），随机位取 `secrets`（CSPRNG）——不退
    uuid4（版本位就错）、不用 random（非密码学安全）。
    """
    native_uuid7 = getattr(uuid, "uuid7", None)
    if native_uuid7 is not None:
        return str(native_uuid7())

    timestamp_ms = _now_ms() & _UUID_V7_TIMESTAMP_MASK
    rand_a = secrets.randbits(_UUID_V7_RAND_A_BITS)
    rand_b = secrets.randbits(_UUID_V7_RAND_B_BITS)
    return str(
        uuid.UUID(
            int=(
                (timestamp_ms << _UUID_V7_TIMESTAMP_SHIFT)
                | (_UUID_V7_VERSION << _UUID_V7_VERSION_SHIFT)
                | (rand_a << _UUID_V7_RAND_A_SHIFT)
                | (_UUID_V7_VARIANT << _UUID_V7_VARIANT_SHIFT)
                | rand_b
            )
        )
    )


def _uuid_v4() -> str:
    """生成 UUIDv4 字符串（blob 文件名用的随机 id 流）。

    实体行与 blob 文件名是两条独立的 id 流（v7 / v4）——分开两个函数，
    测试时可各自换计数桩，互不牵连。
    """
    return str(uuid.uuid4())


def _now_ms() -> int:
    """全模块唯一的时间入口：当前毫秒时间戳。"""
    return int(time.time() * 1000)


def _row(db: Any, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
    """单行查询：按列名组装一行 dict；无行回 None。"""
    with _DB_LOCK:
        cursor = db.execute(sql, params)
        names = [description[0] for description in cursor.description]
        row = cursor.fetchone()
        return dict(zip(names, row)) if row is not None else None


def _rows(db: Any, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
    """多行查询：按列名组装 dict 行列表。"""
    with _DB_LOCK:
        cursor = db.execute(sql, params)
        names = [description[0] for description in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


def _run(db: Any, sql: str, params: Sequence[Any] = ()) -> int:
    """执行写语句：回受影响行数（`changes`）。

    Why 带提交判定：Python sqlite3 默认「隐式事务」模式——DML 会隐式 BEGIN、
    不提交；本模块把**显式事务之外**的写语句视为独立事务，执行后补 commit
    （`db.in_transaction` 为真 = 服务层事务助手已 BEGIN，提交由它收口），
    让跨连接读看得到已提交的行。
    """
    with _DB_LOCK:
        in_explicit_transaction = db.in_transaction
        cursor = db.execute(sql, params)
        if not in_explicit_transaction:
            db.commit()
        return cursor.rowcount


def _json_dumps(value: Any) -> str:
    """序列化 JSON：分隔符无空格、非 ASCII 原样输出。"""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _encode_uri_component(value: str) -> str:
    """URL 组件编码：字母数字与 `!'()*-._~` 不转义。"""
    from urllib.parse import quote

    return quote(value, safe="!'()*-._~")


def parse_json_object2(value: Any) -> dict[str, Any]:
    """解析 JSON 对象：非对象/解析失败一律 `{}`。

    失败落 warning：错误消息与值的前 80 字符（超长带 `...`）。
    """
    if not value:
        return {}
    try:
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
        return {}
    except (ValueError, TypeError, RecursionError) as error:
        message = str(error)
        shown = value[:80] if isinstance(value, str) else str(value)[:80]
        suffix = "..." if len(str(value)) > 80 else ""
        logger.warning(
            '[asset-center.repo] parseJsonObject failed: %s; value="%s%s"',
            message,
            shown,
            suffix,
        )
        return {}


def entity_cover_url(entity_id: str, cover_blob_path: str) -> str:
    """实体封面的接口 URL（带 blob 路径版本参数）。"""
    return (
        f"/api/asset-center/entities/{entity_id}/cover"
        f"?v={_encode_uri_component(cover_blob_path)}"
    )


def row_to_entity(row: dict[str, Any]) -> dict[str, Any]:
    """实体行 → API 对象；键序固定（序列化即按此顺序）。"""
    metadata = parse_json_object2(row["metadata_json"])
    entity: dict[str, Any] = {
        "id": row["id"],
        "type": row["type"],
        "name": row["name"],
        "description": row["description"],
        "schema": parse_json_object2(row["schema_json"]),
        "metadata": metadata,
        "useCount": row["use_count"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "deletedAt": row["deleted_at"],
        "recycledAt": row["recycled_at"],
    }
    if metadata.get("coverBlobPath"):
        entity["coverUrl"] = entity_cover_url(row["id"], metadata["coverBlobPath"])
    return entity


def row_to_entity_summary(row: dict[str, Any]) -> dict[str, Any]:
    """实体行 → 摘要对象；键序固定（序列化即按此顺序）。"""
    base: dict[str, Any] = {
        "id": row["id"],
        "name": row["name"],
        "type": row["type"],
        "description": row["description"],
        "updatedAt": row["updated_at"],
        "useCount": row["use_count"],
    }
    if row["cover_blob_path"]:
        base["coverUrl"] = entity_cover_url(row["id"], row["cover_blob_path"])
    if row["thumb_attachment_id"]:
        base["thumbnailUrl"] = (
            f"/api/asset-center/attachments/{row['thumb_attachment_id']}/blob"
        )
    if row["primary_attachment_kind"]:
        base["primaryAttachmentKind"] = row["primary_attachment_kind"]
    return base


class EntityRepo:
    """entities 表的读写口。"""

    def __init__(self, db: Any) -> None:
        self.db = db

    def list(self, opts: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """列出实体（摘要投影）。

        Why 两条 SQL 分支：无 `q`（含纯空白）时
        查询单表（无 JOIN 成本）；有 `q` 时三字段 LIKE 走 LEFT JOIN + DISTINCT
        去重（同名附件命中去重）。两条 SQL 的投影列与排序一致。
        """
        options = opts or {}
        limit = options.get("limit") if options.get("limit") is not None else 100
        order_by = (
            "e.use_count DESC, e.updated_at DESC"
            if options.get("sort") == "use_count"
            else "e.updated_at DESC"
        )
        conditions: list[str] = []
        params: list[Any] = []
        if not options.get("includeDeleted"):
            conditions.append("e.deleted_at IS NULL")
        if options.get("type"):
            conditions.append("e.type = ?")
            params.append(options["type"])
        query = trim_text(options.get("q")) if options.get("q") is not None else None
        thumb_subquery = (
            "(\n"
            "      SELECT a.id FROM entity_attachments a\n"
            "      WHERE a.entity_id = e.id\n"
            "        AND a.kind IN ('image', 'video')\n"
            "      ORDER BY CASE a.kind WHEN 'image' THEN 0 ELSE 1 END, a.ord ASC\n"
            "      LIMIT 1\n"
            "    )"
        )
        primary_kind_subquery = (
            "(\n"
            "      SELECT a.kind FROM entity_attachments a\n"
            "      WHERE a.entity_id = e.id\n"
            "      ORDER BY a.ord ASC\n"
            "      LIMIT 1\n"
            "    )"
        )
        if not query:
            params.append(limit)
            where_clause = (
                f"WHERE {' AND '.join(conditions)}" if conditions else ""
            )
            rows = _rows(
                self.db,
                "SELECT e.id, e.name, e.type, e.description, e.updated_at, e.use_count,\n"
                "                  json_extract(e.metadata_json, '$.coverBlobPath') AS cover_blob_path,\n"
                f"                  {thumb_subquery} AS thumb_attachment_id,\n"
                f"                  {primary_kind_subquery} AS primary_attachment_kind\n"
                "           FROM entities e\n"
                f"           {where_clause}\n"
                f"           ORDER BY {order_by}\n"
                "           LIMIT ?",
                params,
            )
            return [row_to_entity_summary(row) for row in rows]
        like = f"%{query}%"
        conditions.append(
            "(e.name LIKE ? OR e.description LIKE ? OR a.original_filename LIKE ?)"
        )
        params.extend([like, like, like, limit])
        rows = _rows(
            self.db,
            "SELECT DISTINCT e.id, e.name, e.type, e.description, e.updated_at, e.use_count,\n"
            "                json_extract(e.metadata_json, '$.coverBlobPath') AS cover_blob_path,\n"
            f"                {thumb_subquery} AS thumb_attachment_id,\n"
            f"                {primary_kind_subquery} AS primary_attachment_kind\n"
            "         FROM entities e\n"
            "         LEFT JOIN entity_attachments a\n"
            "           ON a.entity_id = e.id\n"
            f"         WHERE {' AND '.join(conditions)}\n"
            f"         ORDER BY {order_by}\n"
            "         LIMIT ?",
            params,
        )
        return [row_to_entity_summary(row) for row in rows]

    def get(self, entity_id: str) -> dict[str, Any] | None:
        """按 id 取实体；软删行不可见。"""
        row = _row(
            self.db,
            "SELECT * FROM entities WHERE id = ? AND deleted_at IS NULL",
            (entity_id,),
        )
        return row_to_entity(row) if row is not None else None

    def get_including_deleted(self, entity_id: str) -> dict[str, Any] | None:
        """按 id 取实体，软删行也返回。"""
        row = _row(self.db, "SELECT * FROM entities WHERE id = ?", (entity_id,))
        return row_to_entity(row) if row is not None else None

    def count(self, opts: dict[str, Any] | None = None) -> int:
        """数实体行；默认只数未软删的。"""
        options = opts or {}
        where = "" if options.get("includeDeleted") else "WHERE deleted_at IS NULL"
        row = _row(self.db, f"SELECT COUNT(*) AS c FROM entities {where}")
        return row["c"] if row is not None else 0

    def create(self, input_: dict[str, Any]) -> dict[str, Any]:
        """插入实体行并回读。"""
        entity_id = _uuid_v7()
        now = _now_ms()
        _run(
            self.db,
            "INSERT INTO entities (\n"
            "            id, type, name, description,\n"
            "            schema_json, metadata_json,\n"
            "            created_at, updated_at\n"
            "         ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                entity_id,
                input_["type"],
                input_["name"],
                input_.get("description") if input_.get("description") is not None else "",
                _json_dumps(input_.get("schema") if input_.get("schema") is not None else {}),
                _json_dumps(input_.get("metadata") if input_.get("metadata") is not None else {}),
                now,
                now,
            ),
        )
        created = self.get(entity_id)
        if created is None:
            raise ValueError("create entity: insert succeeded but row not found")
        return created

    def update(self, entity_id: str, patch: dict[str, Any]) -> None:
        """按 patch 更新实体；空 patch 早退（不动 updated_at）。"""
        sets: list[str] = []
        params: list[Any] = []
        if "type" in patch:
            sets.append("type = ?")
            params.append(patch["type"])
        if "name" in patch:
            sets.append("name = ?")
            params.append(patch["name"])
        if "description" in patch:
            sets.append("description = ?")
            params.append(patch["description"])
        if "schema" in patch:
            sets.append("schema_json = ?")
            params.append(_json_dumps(patch["schema"]))
        if "metadata" in patch:
            sets.append("metadata_json = ?")
            params.append(_json_dumps(patch["metadata"]))
        if len(sets) == 0:
            return
        sets.append("updated_at = ?")
        params.append(_now_ms())
        params.append(entity_id)
        _run(self.db, f"UPDATE entities SET {', '.join(sets)} WHERE id = ?", params)

    def soft_delete(self, entity_id: str) -> None:
        """软删实体：写 deleted_at 与 updated_at。"""
        now = _now_ms()
        _run(
            self.db,
            "UPDATE entities SET deleted_at = ?, updated_at = ? WHERE id = ?",
            (now, now, entity_id),
        )

    def recycle(self, entity_id: str) -> None:
        """移入回收站：写 recycled_at 与 updated_at。"""
        now = _now_ms()
        _run(
            self.db,
            "UPDATE entities SET recycled_at = ?, updated_at = ? WHERE id = ?",
            (now, now, entity_id),
        )

    def increment_use_count(self, entity_id: str) -> None:
        """使用次数 +1；0 行更新抛错。

        Why 0 行更新抛错：静默吞掉会让 UI 的使用次数排序与事实漂移，
        而没有信号。
        """
        changes = _run(
            self.db,
            "UPDATE entities SET use_count = use_count + 1 WHERE id = ?",
            (entity_id,),
        )
        if changes != 1:
            raise ValueError(
                f"incrementUseCount：实体 {entity_id} 不存在或已被删除"
            )


def row_to_entity_attachment(row: dict[str, Any]) -> dict[str, Any]:
    """附件行 → API 对象。"""
    return {
        "id": row["id"],
        "entityId": row["entity_id"],
        "kind": row["kind"],
        "blobPath": row["blob_path"],
        "originalFilename": row["original_filename"],
        "byteSize": row["byte_size"],
        "ord": row["ord"],
        "meta": normalize_attachment_meta(parse_json_object2(row["meta_json"])),
    }


def normalize_attachment_meta(raw: dict[str, Any]) -> dict[str, Any]:
    """归一化附件 meta：旧 `caption` 字段迁到
    `user_desc`（已存在则不覆盖）。"""
    legacy_caption = raw.get("caption")
    if not isinstance(legacy_caption, str) or len(legacy_caption) == 0:
        return raw
    meta = {key: value for key, value in raw.items() if key != "caption"}
    if meta.get("user_desc") is None:
        meta["user_desc"] = legacy_caption
    return meta


class EntityAttachmentRepo:
    """entity_attachments 表的读写口。"""

    def __init__(self, db: Any) -> None:
        self.db = db

    def create(self, input_: dict[str, Any]) -> dict[str, Any]:
        """插入附件行并回读。id 缺席才生成（仅 None 视为缺席）。"""
        attachment_id = (
            input_["id"] if input_.get("id") is not None else _uuid_v7()
        )
        _run(
            self.db,
            "INSERT INTO entity_attachments (\n"
            "           id, entity_id, kind, blob_path, original_filename,\n"
            "           byte_size, ord, meta_json\n"
            "         ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                attachment_id,
                input_["entityId"],
                input_["kind"],
                input_["blobPath"],
                input_["originalFilename"],
                input_["byteSize"],
                input_.get("ord") if input_.get("ord") is not None else 0,
                _json_dumps(input_.get("meta") if input_.get("meta") is not None else {}),
            ),
        )
        created = self.get(attachment_id)
        if created is None:
            raise ValueError("create attachment: insert succeeded but row not found")
        return created

    def get(self, attachment_id: str) -> dict[str, Any] | None:
        """按 id 取附件。"""
        row = _row(
            self.db, "SELECT * FROM entity_attachments WHERE id = ?", (attachment_id,)
        )
        return row_to_entity_attachment(row) if row is not None else None

    def list_by_entity(self, entity_id: str) -> list[dict[str, Any]]:
        """列出一个实体的全部附件（按 ord、id 升序）。"""
        rows = _rows(
            self.db,
            "SELECT * FROM entity_attachments\n"
            "         WHERE entity_id = ?\n"
            "         ORDER BY ord ASC, id ASC",
            (entity_id,),
        )
        return [row_to_entity_attachment(row) for row in rows]

    def find_by_entity_and_filename(
        self, entity_id: str, original_filename: str
    ) -> dict[str, Any] | None:
        """按实体 + 原始文件名查附件。同名附件确定性地取
        `ord` 最小者（即附件在实体内的排序位）。"""
        row = _row(
            self.db,
            "SELECT * FROM entity_attachments\n"
            "         WHERE entity_id = ? AND original_filename = ?\n"
            "         ORDER BY ord ASC, id ASC\n"
            "         LIMIT 1",
            (entity_id, original_filename),
        )
        return row_to_entity_attachment(row) if row is not None else None

    def delete(self, attachment_id: str) -> None:
        """只删行不碰盘（blob 清理是服务层的职责）。"""
        _run(self.db, "DELETE FROM entity_attachments WHERE id = ?", (attachment_id,))

    def list_all_blob_paths(self) -> set[str]:
        """全表仍被引用的 blob 路径（附件行 ∪ 实体封面字段，去重）。

        Why 只读全表：回收"本次被移除的 blob"之前，要先判它**还被不被人引用**——
        与 `cleanup_replaced_cover` 的判定一致（附件里还引用的不动）——本方法
        是这条回收判定的只读入口。

        Why 还要查 `entities.metadata_json.coverBlobPath`：封面字段可以
        **独立于附件行**存在——设封面写 metadata、移除附件只 PATCH `attachments`
        （UI 不动 metadata）。只查附件表会把封面当成孤儿回收，`get_entity_cover_blob`
        随即 404 `attachment_file_missing`。软删/回收站的实体也照算：行还在库里，
        恢复后封面仍须可取。
        """
        paths = {
            row["blob_path"]
            for row in _rows(
                self.db, "SELECT DISTINCT blob_path FROM entity_attachments", ()
            )
        }
        # 用与出网投影同一个解析器（`parse_json_object2`）：NULL、坏 JSON、非对象
        # 一律退化为 {}。一条坏行只落 warning，绝不炸掉整个守卫。
        for row in _rows(self.db, "SELECT metadata_json FROM entities", ()):
            cover_blob_path = parse_json_object2(row["metadata_json"]).get(
                "coverBlobPath"
            )
            # 只收非空字符串：非字符串无法 resolve 成盘上路径，收进来也守不住文件。
            if isinstance(cover_blob_path, str) and cover_blob_path:
                paths.add(cover_blob_path)
        return paths

    def update_meta(
        self, attachment_id: str, meta: dict[str, Any]
    ) -> dict[str, Any] | None:
        """整份替换 meta；id 不存在回 None。"""
        changes = _run(
            self.db,
            "UPDATE entity_attachments SET meta_json = ? WHERE id = ?",
            (_json_dumps(meta), attachment_id),
        )
        if changes == 0:
            return None
        return self.get(attachment_id)


def row_to_workspace_entity_ref(row: dict[str, Any]) -> dict[str, Any]:
    """workspace_entity_refs 行 → API 对象。"""
    return {
        "workspacePath": row["workspace_path"],
        "entityId": row["entity_id"],
        "materializePath": row["materialize_path"],
        "materializedAt": row["materialized_at"],
    }


class WorkspaceEntityRefRepo:
    """workspace_entity_refs 表的读写口。"""

    def __init__(self, db: Any) -> None:
        self.db = db

    def upsert(self, input_: dict[str, Any]) -> dict[str, Any]:
        """复合主键幂等：每次重盖 path 与时间戳。"""
        now = _now_ms()
        _run(
            self.db,
            "INSERT INTO workspace_entity_refs (\n"
            "           workspace_path, entity_id, materialize_path, materialized_at\n"
            "         ) VALUES (?, ?, ?, ?)\n"
            "         ON CONFLICT (workspace_path, entity_id) DO UPDATE SET\n"
            "           materialize_path = excluded.materialize_path,\n"
            "           materialized_at = excluded.materialized_at",
            (input_["workspacePath"], input_["entityId"], input_["materializePath"], now),
        )
        row = self.get(input_["workspacePath"], input_["entityId"])
        if row is None:
            raise ValueError("upsert ref: row not found after insert")
        return row

    def get(
        self, workspace_path: str, entity_id: str
    ) -> dict[str, Any] | None:
        """按复合主键取引用。"""
        row = _row(
            self.db,
            "SELECT * FROM workspace_entity_refs WHERE workspace_path = ? AND entity_id = ?",
            (workspace_path, entity_id),
        )
        return row_to_workspace_entity_ref(row) if row is not None else None

    def list_by_workspace(self, workspace_path: str) -> list[dict[str, Any]]:
        """列出某 workspace 的全部引用（按 materialized_at 降序）。"""
        rows = _rows(
            self.db,
            "SELECT * FROM workspace_entity_refs\n"
            "         WHERE workspace_path = ?\n"
            "         ORDER BY materialized_at DESC",
            (workspace_path,),
        )
        return [row_to_workspace_entity_ref(row) for row in rows]

    def list_by_entity(self, entity_id: str) -> list[dict[str, Any]]:
        """反查哪些 workspace 引用该实体（按 materialized_at 降序）。"""
        rows = _rows(
            self.db,
            "SELECT * FROM workspace_entity_refs\n"
            "         WHERE entity_id = ?\n"
            "         ORDER BY materialized_at DESC",
            (entity_id,),
        )
        return [row_to_workspace_entity_ref(row) for row in rows]

    def delete(self, workspace_path: str, entity_id: str) -> None:
        """按复合主键删除引用。"""
        _run(
            self.db,
            "DELETE FROM workspace_entity_refs WHERE workspace_path = ? AND entity_id = ?",
            (workspace_path, entity_id),
        )

    def delete_by_workspace(self, workspace_path: str) -> None:
        """删除某 workspace 的全部引用。"""
        _run(
            self.db,
            "DELETE FROM workspace_entity_refs WHERE workspace_path = ?",
            (workspace_path,),
        )

    def count_by_entity(self, entity_id: str) -> int:
        """数某实体被多少个引用行指向。"""
        row = _row(
            self.db,
            "SELECT COUNT(*) AS c FROM workspace_entity_refs WHERE entity_id = ?",
            (entity_id,),
        )
        return row["c"] if row is not None else 0


def is_record(value: Any) -> bool:
    """是否为 JSON 对象（dict）。"""
    return value is not None and isinstance(value, dict)


def is_optional_record(value: Any) -> bool:
    """`_ABSENT` 哨兵或 dict 都过；
    **None 不过**（`None` 不是 dict）。"""
    if value is _ABSENT:
        return True
    return is_record(value)


def is_suggested_entity(value: Any) -> bool:
    """agent 草稿的字段级白名单。"""
    if not is_record(value):
        return False
    if not isinstance(value.get("type"), str) or value["type"] not in ENTITY_TYPE_SET:
        return False
    if not isinstance(value.get("name"), str) or len(value["name"]) == 0:
        return False
    if "description" in value and not isinstance(value["description"], str):
        return False
    if not is_optional_record(value.get("schema", _ABSENT)):
        return False
    attachment_refs = value.get("attachmentRefs", _ABSENT)
    if attachment_refs is _ABSENT:
        return True
    if not isinstance(attachment_refs, list):
        return False
    return all(
        is_record(ref)
        and isinstance(ref.get("blobPath"), str)
        and isinstance(ref.get("kind"), str)
        and ref["kind"] in ATTACHMENT_KIND_SET
        and isinstance(ref.get("originalFilename"), str)
        for ref in attachment_refs
    )


def parse_suggested_entity_json(raw: str, suggestion_id: str) -> dict[str, Any]:
    """解析建议实体的 JSON；不合法抛 ValueError。"""
    parsed = parse_json_object2(raw)
    if not is_suggested_entity(parsed):
        raise ValueError(
            f"Invalid suggested_json for entity_suggestions row {suggestion_id}"
        )
    return parsed


def row_to_entity_suggestion(row: dict[str, Any]) -> dict[str, Any]:
    """entity_suggestions 行 → API 对象。"""
    out: dict[str, Any] = {
        "id": row["id"],
        "suggested": parse_suggested_entity_json(row["suggested_json"], row["id"]),
        "source": row["source"],
        "status": row["status"],
        "createdAt": row["created_at"],
        "resolvedAt": row["resolved_at"],
        "resolvedEntityId": row["resolved_entity_id"],
    }
    if row["source_chat_id"] is not None:
        out["sourceChatId"] = row["source_chat_id"]
    if row["source_agent_call_id"] is not None:
        out["sourceAgentCallId"] = row["source_agent_call_id"]
    return out


class EntitySuggestionRepo:
    """entity_suggestions 表的读写口。"""

    def __init__(self, db: Any) -> None:
        self.db = db

    def create(self, input_: dict[str, Any]) -> dict[str, Any]:
        """插入建议行（恒 'pending' 落库）并回读。"""
        suggestion_id = _uuid_v7()
        now = _now_ms()
        _run(
            self.db,
            "INSERT INTO entity_suggestions (\n"
            "           id, suggested_json, source, source_chat_id, source_agent_call_id,\n"
            "           status, created_at\n"
            "         ) VALUES (?, ?, ?, ?, ?, 'pending', ?)",
            (
                suggestion_id,
                _json_dumps(input_["suggested"]),
                input_["source"],
                input_.get("sourceChatId"),
                input_.get("sourceAgentCallId"),
                now,
            ),
        )
        created = self.get(suggestion_id)
        if created is None:
            raise ValueError("create suggestion: insert succeeded but row not found")
        return created

    def get(self, suggestion_id: str) -> dict[str, Any] | None:
        """按 id 取建议。"""
        row = _row(
            self.db, "SELECT * FROM entity_suggestions WHERE id = ?", (suggestion_id,)
        )
        return row_to_entity_suggestion(row) if row is not None else None

    def list_pending(
        self, opts: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """列出 'pending' 状态的建议（按 created_at 降序）。"""
        options = opts or {}
        limit = options.get("limit") if options.get("limit") is not None else 100
        rows = _rows(
            self.db,
            "SELECT * FROM entity_suggestions\n"
            "         WHERE status = 'pending'\n"
            "         ORDER BY created_at DESC\n"
            "         LIMIT ?",
            (limit,),
        )
        return [row_to_entity_suggestion(row) for row in rows]

    def approve(self, suggestion_id: str, resolved_entity_id: str) -> None:
        """采纳建议：`WHERE status = 'pending'` 防双采纳。"""
        now = _now_ms()
        _run(
            self.db,
            "UPDATE entity_suggestions\n"
            "         SET status = 'approved', resolved_at = ?, resolved_entity_id = ?\n"
            "         WHERE id = ? AND status = 'pending'",
            (now, resolved_entity_id, suggestion_id),
        )

    def reject(self, suggestion_id: str) -> None:
        """驳回建议；只对 'pending' 生效。"""
        now = _now_ms()
        _run(
            self.db,
            "UPDATE entity_suggestions\n"
            "         SET status = 'rejected', resolved_at = ?\n"
            "         WHERE id = ? AND status = 'pending'",
            (now, suggestion_id),
        )

    def expire_pending_before(self, cutoff_ms: int) -> int:
        """把截止前的 'pending' 建议置 'expired'；回受影响行数。"""
        now = _now_ms()
        return _run(
            self.db,
            "UPDATE entity_suggestions\n"
            "         SET status = 'expired', resolved_at = ?\n"
            "         WHERE status = 'pending' AND created_at < ?",
            (now, cutoff_ms),
        )
