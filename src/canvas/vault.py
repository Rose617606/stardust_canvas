"""资产库（vault）：一个工作区的资产行与相邻元数据，落在 SQLite 里。

**存储形状**：资产行、标签名册、文本版本行和项目锚点账本共用一个 SQLite 库
（`<workspace>/.stardust/index.sqlite`），由同一个连接、一把 `RLock` 和显式写事务
管理。三个域子仓库（`AssetRepo` / `TextVersionRepo` / `ProjectAnchorRepo`）共用这条
连接。这套实现是给“写者只有本进程”的工作区做的，不是通用文件同步器。

**本模块负责**：
- 两条查法（`get` / `get_by_path`）；
- 资产在盘上是否仍存在（`asset_status` / `asset_resolve`）；
- 创建文本节点对应的文本资产（文件落工作区根）；
- 入册（`enroll_asset`）及其拒绝契约；
- 标签、文本版本、项目锚点等相邻读写的入口。

**不负责**：reconcile、文件监听、软删清理、三级指纹匹配、候选合并、
`asset_dependencies` 的完整同步。这些族分别住在 `vault_reconcile` / `asset_watcher` /
`asset_missing` 等模块，接线在服务启动路径上完成。

## 两条硬约束

**入册失败不抛异常**：回 `{kind: "rejected", reason: "<机器可读字符串>"}`。调用方据此
区分“资产没入过库”与“库坏了”。reason 常量见下面的 `REJECT_*`；管线里的意外统一
收成 `enroll-threw: <msg>`。

**`.md` 文本文件落工作区根**，不落内部目录：粘贴进来的文档就是普通用户文档，应与
“新建文本节点”和 AI 文本生成写在同一处。

## 行形状

行是 `AssetInfo` 的超集，另加对账族会读的列：`{id, path, type, name, time,
fileSize, quick_hash, metadata} ∪ {status, mtime_ms, dev_id, inode, birthtime_ms,
mime_type, updated_at, candidate_asset_id, candidate_path, soft_deleted_at}`。
`width` / `height` / `duration_ms` / `full_hash` 只放 `metadata`，不单列。

文本资产文件走 `durable_write.replace_durably`；mime 表由本模块维护，不读系统
mime DB，也不做 magic-bytes 兜底。索引里的行契约（键名、`None` 与 `{}` 的约定）
保持稳定。

## 并发守则

所有读写都进同一把 `VaultStore.write_lock`，写入口再用 `BEGIN IMMEDIATE` 开事务。
读口也进锁：两个域是整块替换语义，`replace_all` 的中间态会出现空块；单连接共享时
读口不进锁会看见“版本/账本全没了”的窗口。它只罩本进程线程，不罩第二个进程；
跨连接串行由 SQLite 的 `journal_mode = WAL` 与 `busy_timeout` 承担。
"""

# 类 `Vault` 里有方法 `list`（公开读口，名字不能改），类体内任何 `list[...]` 注解
# 在 3.12 会解析到那个方法而不是内建类型，类体求值时抛
# `TypeError: 'function' object is not subscriptable`（3.14 因 PEP 649 延迟求值没炸）。
# 延迟注解让求值退回到模块/内建作用域；本仓 src/ 另有 201 处同样写法。
from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal, Mapping, Sequence

from .durable_write import replace_durably
# Why 借这一支：`status` / `resolve` 那两句都是 `path15.join(workspaceDir, asset.path)`
# ——node:path（win32）的 `join` 会把**段内**的 `/` 也归一成 `\`，`ntpath.join` 只
# 处理段间。资产行里的 `path` 恒为 POSIX 正斜杠（本模块自己的键形状），所以这一层
# 不是可有可无的：少了它，`C:/ws` 这种用户输入的工作区根会拼出混合斜杠的路径。
from .asset_center.helpers import js_path_join
# Why 借这一支：这里的判据是 **真值**——`[]` 与 `{}` 都算真，
# Python 的 `not raw` 会把它们判成假。这一格恰好同结果，但判据的名字必须指向真值判断，
# 免得哪天有人"顺手"把它换成 `not raw` 而没人发现（`value_semantics.is_truthy` 的 docstring
# 记着这条规矩的来历）。
from .value_semantics import is_truthy, trim_text
# Why 借这一支：`toPosixRelative` 与 `to_posix_relative` 是同一个函数，
# 本项目已经在 media_node 里把它抄对并测过（含跨盘符兜底）。资产 `path` 的键形状
# 与它必须完全一致，抄第二份迟早分叉。
from .media_node import to_posix_relative
# ── 存储底座（SQLite 仓）────────────────────────────────
#
# Why 三个子仓库**按模块路径** import 而不是走包顶层（`canvas.vault_store`）：
# 包顶层的 `__all__` 精确等于白名单
# （`VaultStore` + 三个错误类型），子仓库一律按模块路径取，那条白名单才守得住
# （由 `tests/canvas/test_vault_store_handle_gate.py` 钉住）。
#
# Why 这一跳不构成环：`repo.py` / 两个域子仓库**只** import `vault_store.store`，
# 从不 import `canvas.vault`（方向恒为 vault → vault_store）。
from .vault_store.project_anchors_repo import ProjectAnchorRepo
from .vault_store.repo import AssetRepo
from .vault_store.store import VaultStore
from .vault_store.text_versions_repo import TextVersionRepo

logger = logging.getLogger(__name__)

# ── 落盘 ────────────────────────────────────────────────────────

# JSON 目录文件名（`<workspace>/vault.json`）。★ 它**不是**索引——索引住在
# `<workspace>/.stardust/index.sqlite`（`vault_store/store.py` 两个常量、拼路径）。
# Why 常量还留着（不删）：迁移器把它当**输入文件名**
# （`JSON_CATALOG_FILENAME`（`vault_store/migrate.py`）完全就是这个名字，读完改名
# `.bak`、写四个标记）。★【P7】——那两条 glob 与那个 import 已不在：只剩常量名。
VAULT_FILE_NAME = "vault.json"

# **旧**索引的格式代际。**不认识就拒绝加载**（迁移器按它判"这份 `vault.json`
# 认不认得"），不是猜着读——静默按空表读进来，那批行会被当成"本来就没有"。
VAULT_FILE_VERSION = 1

# 标签名册的顶层键。**与 `assets` 并列、可缺省**；与资产行同一次读写。
#
# Why 加一个兄弟键而**不动 `version`**：`version` 是**文件格式代际**。名册是新加的一份
# 数据，旧文件里没有它是完全正常的——把它做成"必须有的键"等于宣布"我们所有的旧
# `vault.json` 都不认识了"，代价与收益完全不成比例。缺这个键 = 这个工作区还没建过名册。
#
# Why 名册与资产行**同一份文件**（而不是另起 `canvas-tags.json`）：两者在
# **同一个 SQLite 事务**里（`DELETE tags/:id` 在同一事务中先写名册、再剥掉 N 个资产行的
# `metadata.tagIds`）。若拆成两处存储，"一起成功或一起失败"物理上
# 做不到——原子性是正确性约束，不是风格偏好。
VAULT_CANVAS_TAGS_KEY = "canvasTags"

# 文本版本行的顶层键。与 `assets` / `canvasTags` 并列、可缺省。
#
# Why 版本行与资产行**同库**（而不是另起 `text-versions.json`）：两者在
# **同一个 SQLite 库**里（`text_document_versions` 表 + `FOREIGN KEY (asset_id)
# REFERENCES assets(id) ON DELETE CASCADE`），
# 资产删行时版本行随行级联。若拆到另一个库，"资产删了、版本行还在"就没有
# 一个同库内的落点（与 `VAULT_CANVAS_TAGS_KEY` 上面"名册与资产行同库"是
# 同一条判据：原子性是正确性约束，不是风格偏好）。
# 内容不在这一键里——CAS 对象在 `.stardust/text-versions/objects/`，
# 行上只有元数据（hash/大小/标题/注记）——"Only METADATA lives here"
# （头部注释）同一口径。
VAULT_TEXT_VERSIONS_KEY = "textVersions"

# 项目资产锚点账本的顶层键。与 `assets` / `canvasTags` / `textVersions` 并列、可缺省。
#
# Why 与资产行**同库**（而不是另起 `project-asset-anchors.json`）：账本的
# `project_asset_anchors` 表就在 **workspace vault sqlite** 里（vault 库的
# 连接入口 ＋ 锚点表的建表 SQL）。账本真的落在那张表里
# （`ProjectAnchorRepo`）。账本与资产行没有同一次事务关系（两条独立 SQL 路径，
# `set_text_versions` 的 Why 同源）。
# 事务不同，但"同一个库"这一点成立。
#
# ★ **四个兄弟键常量（这一行 + 上面两个）在本模块内已无调用点**——键名对应
# `.stardust/index.sqlite` 的 `assets` / `workspace_meta` / `text_document_versions` /
# `project_asset_anchors` 表，不再是一份 JSON 的顶层键。留着是因为：
# ①它们是模块级公开面（`test_vault_write_lock.py` 从 `canvas.vault` import 其中两个）；
# ②迁移器要按这些键名从输入的 `vault.json` 里取数据。
VAULT_PROJECT_ASSET_ANCHORS_KEY = "projectAssetAnchors"

# ── 建（文本节点那条）────────────────────────────────────────────

# 文本资产的类型。（显式传 `type:"text"`）
TEXT_ASSET_TYPE = "text"

# 名字派生不出基名时的兜底。
DEFAULT_TEXT_ASSET_NAME = "untitled.md"

# 文本一律按 UTF-8 落盘（`Buffer.from(opts.content, "utf-8")`）。
TEXT_ENCODING = "utf-8"

# ── 入册 ────────────────────────────────────────────────────────

# 子进程竞态重试：3 次 × 100ms。
DEFAULT_ENROLL_RETRY_ATTEMPTS = 3
DEFAULT_ENROLL_RETRY_SLEEP_MS = 100

# 指纹：前 4MB 的摘要（`QUICK_HASH_BYTES` 定义在本模块；算法见下面的 blake2b 说明）。
#
# Why 换成 blake2b：xxh3 不在标准库里。这个值只用来回答"这一段字节变没变"，
# 没有跨实现比较的对象（我们两侧都自己算），所以算法的**身份**不承重、
# **能不能算出来**才承重——`hash-failed` 是拒绝契约里的一格（比如 stat 过得了
# 但读不出来：目录、被独占打开的文件、ACL 拒绝）。
QUICK_HASH_ALGORITHM = "blake2b"
QUICK_HASH_DIGEST_SIZE = 16
QUICK_HASH_READ_BYTES = 4 * 1024 * 1024

# 拒绝原因：**机器可读字符串**，调用方按它分支（注释）。
# 这些值是既定契约值，不要改写。
REJECT_NOT_ABSOLUTE_PATH = "not-absolute-path"
REJECT_VAULT_INIT_FAILED = "vault-init-failed"
REJECT_REALPATH_FAILED = "realpath-failed"
REJECT_OUTSIDE_WORKSPACE = "outside-workspace"
REJECT_FILE_NOT_FOUND = "file-not-found"
REJECT_SYMLINK_CROSS_WORKSPACE = "symlink-cross-workspace"
REJECT_STAT_FAILED = "stat-failed"
REJECT_HASH_FAILED = "hash-failed"
# 前缀 + 原始消息（`enroll-threw: <消息>`）。
ENROLL_THREW_PREFIX = "enroll-threw: "

# 元数据读不成对象时，原始值留在哪个键下。（`__corrupt_metadata_`）
CORRUPT_METADATA_KEY_PREFIX = "__corrupt_metadata_"

# ── 行上的身份列（对账族读写的那几格）───────────────────────────────
#
# `assets` 是 20 列的表（第 21 列 `soft_deleted_at` 由后续迁移补）。下面这两组常量是
# **对账族要用的那一半**的格子名——名字完全对齐列名，因为对账的每一格语义都挂在
# 它上面（`dev_id`/`inode` 是 Tier1.5 的键、`birthtime_ms` 是 antiCollision 的第二条
# 判据、`mtime_ms`+`size` 是 classify 的判据、`quick_hash`+`size` 是候选匹配的键）。
#
# 两个格子是**改名映射**（`ASSET_FIELD_SIZE` / `ASSET_FIELD_CREATED_AT`）：M1 就定了
# 这两个键名（`AssetInfo` 的形状），这一层不再另存一份同值的列
# ——行上少一列，就少一处会漂的双写。
ASSET_FIELD_STATUS = "status"
ASSET_FIELD_MTIME_MS = "mtime_ms"
ASSET_FIELD_DEV_ID = "dev_id"
ASSET_FIELD_INODE = "inode"
ASSET_FIELD_BIRTHTIME_MS = "birthtime_ms"
ASSET_FIELD_MIME_TYPE = "mime_type"
ASSET_FIELD_UPDATED_AT = "updated_at"
ASSET_FIELD_CANDIDATE_ASSET_ID = "candidate_asset_id"
ASSET_FIELD_CANDIDATE_PATH = "candidate_path"
ASSET_FIELD_SOFT_DELETED_AT = "soft_deleted_at"
# 对应列名 `size`。
ASSET_FIELD_SIZE = "fileSize"
# 对应列名 `created_at`（同上）。
ASSET_FIELD_CREATED_AT = "time"

# `status` 的两个取值（`NOT NULL DEFAULT 'active'`；
# `missing` 由 Phase 4 写入、Phase 5 撤回）。
# ★ 本模块内已无调用点（写口的 SQL 在 `AssetRepo`），**但名字留着**：它们是
# 模块级公开面（`tests/canvas/test_asset_handlers.py` 等件从 `canvas.vault` import 它们；
# ★（P3 k5）：`src/` 里提及这两个名字的行 **36 处／5 件**——`grep -rn …
# src/ --include=*.py | wc -l` 跑过；**宽口径含 `.pyc`** 会得到「41 处」，不要复用那个口径。
# `repo.py` 是同名同值的另一份，记录着"可以把那边换成 import"）。
# Why 不换：那一换要动几十行、行为零变化，属另一笔清理；本包只保证**值不变**。
ASSET_STATUS_ACTIVE = "active"
ASSET_STATUS_MISSING = "missing"

# ── 两张扩展名表 ─────────────────────────────────────────────────

# 扩展名 → 业务类型。**完全取自 `MEDIA_EXTENSIONS2`**。
# 注意两处缺席：`.htable`（表格节点没有资产行）与常见文本格式
# （`.json` / `.csv` / `.html` 都不在表里）。
_MEDIA_TYPE_BY_EXTENSION: Mapping[str, str] = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    ".bmp": "image",
    ".heic": "image",
    ".heif": "image",
    ".mp4": "video",
    ".mov": "video",
    ".avi": "video",
    ".mkv": "video",
    ".webm": "video",
    ".mp3": "audio",
    ".wav": "audio",
    ".aac": "audio",
    ".flac": "audio",
    ".ogg": "audio",
    ".m4a": "audio",
    ".txt": "text",
    ".md": "text",
}

# 扩展名 → mime。**这是手写表**：不依赖外部的 `mime-types` 包
# （那一份数据来自本机 mime DB）。
#
# Why 手写而不是用 Python 的 `mimetypes`：那一份是**跟机器走**的（Windows 上读注册表、
# Linux 上读 /etc/mime.types），同一份代码在两台机器上会把同一个文件判成不同的资产
# `type`——而 `type` 是要落进 vault.json 与画布节点的。宁可少认几种，不要不确定。
#
# 表覆盖三段：① MEDIA_EXTENSIONS 全集；② mime 恰好落在 `fileTypeFromMime` 那三项
# 文本分支里、而扩展名表给不出 `text` 的（`.json` / `.log` / `.text`）；③ 常见图片
# 格式里扩展名表没有、但按 mime DB 口径仍认成 image 的（`.svg` / `.tif` / `.ico` /
# `.avif`）。此外的扩展名一律 `application/octet-stream`，由扩展名表兜底。
_MIME_BY_EXTENSION: Mapping[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    # 两条显式 override。
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".svg": "image/svg+xml",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".ico": "image/vnd.microsoft.icon",
    ".avif": "image/avif",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".avi": "video/x-msvideo",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".txt": "text/plain",
    ".log": "text/plain",
    ".text": "text/plain",
    ".md": "text/markdown",
    ".json": "application/json",
}

# `inferMimeType` 认不出来时回的那个字面量。
OCTET_STREAM = "application/octet-stream"

# `fileTypeFromMime` 里"算文本"的三种 mime。**等值判据，不是 `text/` 前缀**
# （：`text/csv` 会掉到扩展名那一级）。
_TEXT_MIME_TYPES: frozenset[str] = frozenset(
    {"text/markdown", "text/plain", "application/json"}
)

# 名字里不许出现的路径成分。与 `protocol.resolve_canvas_node_data_path` 同一条判据：
# `..` 只在**自成一段**时才算越界（`a..b.md` 是正常文件名）。
_PARENT_SEGMENT = ".."
# 盘符（`C:x` 在 Windows 上**不是**相对路径）。`os.path.isabs` 在 POSIX 上不认它，
# 所以这一条要单独判——否则一份在 Linux 上写出来的 `C:/a.md` 会被当成工作区内的相对路径。
_DRIVE_LETTER_RE = re.compile(r"^[a-zA-Z]:")


def _now_iso() -> str:
    """`new Date().toISOString()` 的形状。

    Why 不直接用 `datetime.isoformat()`：那会给出 `+00:00` 后缀与六位微秒，而 JS 恒定
    是 `Z` + **三位**毫秒。这个字符串进 vault.json、进节点的 `time` 字段——形状变了
    就是文件字节变了。

    与 `media_node._now_iso` 是同一个函数的两份：那一份服务边上的 `data.time`，
    这一份服务资产行的 `time`。两处各自被不同的写者用，暂时不合并（原因见本模块说明）。
    """
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _new_asset_id() -> str:
    """资产 id 的形状：UUID v4。（`randomUUID()`）"""
    return str(uuid.uuid4())


def _now_ms() -> int:
    """`Date.now()`：epoch **毫秒**整数。

    对账族的时间刻度全是这一个（`runReconcile` 的 `now` 选项、`updated_at` 列、
    软删窗口、回声表的 TTL）。与 `_now_iso` 那一个**不是**同一种东西：那是给人看的
    定宽字符串，这是给比较与相减用的整数，两者各存各的格子（`time` 对 `updated_at`）。
    """
    return int(time.time() * 1000)


def _mtime_ms(info: Any) -> int:
    """`Math.floor(stat.mtimeMs)`。

    Why 用 `st_mtime_ns` 整除去取整、而不是 `int(info.st_mtime * 1000)`：后者先在浮点
    里乘一次，亚毫秒的部分会**进位**（`x.9996` 变成下一秒），于是同一份没变过的文件
    两次 stat 可能给出差 1 的值，`classify` 就把它判成 `dirty`。`st_mtime_ns` 是整数，
    整除是精确的向下取整——与 JS 的 `Math.floor` 同向。
    """
    nano = getattr(info, "st_mtime_ns", None)
    if nano is not None:
        return int(nano) // 1_000_000
    return int(float(getattr(info, "st_mtime", 0.0)) * 1000)


def _birthtime_ms(info: Any) -> int | None:
    """`Number.isFinite(stat.birthtimeMs) && stat.birthtimeMs > 0 ? Math.floor(...) : null`


    **为 0 或没有这一列 → `None`，不是保留旧值。** 理由：不支持
    btime 的文件系统上报 0，而上一行里的值是在**源机器**上采的常量，永远不可能等于
    本机的下一次 stat；`antiCollisionPass` 对 `None` 会退回 `size`+`mtime` 双判
    所以 `None` 才是诚实的"这份 fs 不记 btime"。
    """
    nano = getattr(info, "st_birthtime_ns", None)
    if nano is not None:
        value_ms = int(nano) // 1_000_000
        return value_ms if value_ms > 0 else None
    seconds = getattr(info, "st_birthtime", None)
    if seconds is None:
        return None
    value_ms = int(float(seconds) * 1000)
    return value_ms if value_ms > 0 else None


def _floor_ms(value: Any) -> int | None:
    """`Math.floor(fields.mtimeMs)`：写口收到的毫秒**可能是小数**。


    `int()` 是向零截断，负数会跟 `Math.floor` 反着走；时间戳不会是负的，但这一格
    不为负数写——它对齐的是 `Math.floor` 的语义本身。`None` 照传（调用方没给这一格
    的场合，写口不该凭空造一个 0）。

    写口那一族（`mark_active` / `rebind_to_orphan` / `update_fingerprint`）
    今天全在 `AssetRepo` 里，**各带自己那一份同形的 `_floor_ms`**（`repo.py`
    记着"`canvas.vault` → 本模块，借它会成环"）。这一份**留着**：
    它是本模块的公开（模块级）接缝之一，且 `_reenroll` 那一族仍可能路过
    ——删它要另开一笔跨包清理，不在本包范围内。
    """
    if value is None:
        return None
    return int(math.floor(float(value)))


def ensure_md_name(name: Any) -> str:
    """文本节点的文件名：剥掉原扩展名、补 `.md`。

    先去掉首尾空白：空名回 `untitled.md`；否则切最后一个点得到基名、补 `.md`。

    三处对齐：

    - `?.` 只短路 `null` / `undefined`，所以 `""` 与 `" "` 走的是**下一句**的
      真值判（结果一样，判据不同）；
    - 判据是 `lastDot > 0` **不是 `>= 0`**——`.hidden` 的点在 0 位，整名当基名，
      于是得到 `.hidden.md` 而不是 `.md`；
    - 切的是**最后一个**点，`a.b.md` 的基名是 `a.b`。

    非字符串（数字、对象）在 Node 那边抛 TypeError（`trim` 不是函数）——**与既有
    实现一致**，这里同样抛而不是静默当成没给。形状闸在路由的 DTO 上。
    """
    if name is None:
        return DEFAULT_TEXT_ASSET_NAME
    if not isinstance(name, str):
        raise TypeError(f"canvas text asset name must be a string, got {name!r}")
    # Why trim_text：名字先做 null 安全的 trim——`"\ufeff"` 回落 `untitled.md`，
    # `strip()` 会得到 `"\ufeff.md"`，**磁盘上多一个怪名文件**，按本名的查找全落空。
    trimmed = trim_text(name)
    if not trimmed:
        return DEFAULT_TEXT_ASSET_NAME
    last_dot = trimmed.rfind(".")
    base = trimmed[:last_dot] if last_dot > 0 else trimmed
    return f"{base}.md"


def detect_file_type(filename: Any) -> str:
    """按扩展名认业务类型；认不出来是字面量 `file`。

    找最后一个点：没有点回 `file`；有点则取该段（含点）转小写查表，查不到也回这个兜底值。

    注意它切的是**整个字符串的最后一个点**（不是 `path.extname`）——`a.b/c` 在它眼里
    的"扩展名"是 `.b/c`，一样认不出来，一样回 `file`。两句都在：没有点就直接回，
    有点则拿整段去查表。

    非字符串会给 `filename.lastIndexOf is not a function` 的 TypeError；这里从宽
    回 `file`（它是 `file_type_from_mime` 的兜底路径，一个手改坏的值不该把一次入册
    变成崩溃）。属我们的收紧，已注明。
    """
    if not isinstance(filename, str):
        return "file"
    dot = filename.rfind(".")
    if dot < 0:
        return "file"
    return _MEDIA_TYPE_BY_EXTENSION.get(filename[dot:].lower(), "file")


def file_type_from_mime(mime: Any, path_hint: Any) -> str:
    """mime → 业务类型；认不出来退回扩展名那一级。

    先算出扩展名兜底：`image/` / `video/` / `audio/` 三个前缀判，加 `text/markdown` /
    `text/plain` / `application/json` 三个**等值**判；其余回兜底。`text/html` /
    `text/csv` 都不算文本。

    非字符串 mime 会给 `.startsWith is not a function` 的 TypeError；这里按
    "没给"处理（走兜底）——mime 只可能来自我们自己的 `infer_mime_type`，不可达。
    """
    fallback = detect_file_type(path_hint) if path_hint else "file"
    if not isinstance(mime, str) or mime == "":
        return fallback
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    if mime in _TEXT_MIME_TYPES:
        return "text"
    return fallback


def infer_mime_type(abs_path: str | os.PathLike[str]) -> str:
    """按扩展名推 mime。

    两级设计：扩展名表（+ 本机 mime DB）认不出来时**读文件头**再认一次
    （magic-bytes）。**我们只做第一级**，记录为已知差异：
    magic 那一级的价值是"扩展名说谎的文件也能被认对"，而我们现在没有任何一条
    路径会把这种文件送进来（写方是文本节点创建，落的是我们自己起的 `.md` 名），
    而第二级靠的是 `file-type` 这个能认一百多种格式的包——用一张能认四五种的
    手写签名表去顶它，失败方向是"真图片被当成 file"，与不写一样。
    """
    extension = os.path.splitext(os.fspath(abs_path))[1].lower()
    if extension == "":
        return OCTET_STREAM
    return _MIME_BY_EXTENSION.get(extension, OCTET_STREAM)


def _quick_hash(abs_path: str | os.PathLike[str]) -> str:
    """前 4MB 的指纹。（4MB 常量 `QUICK_HASH_BYTES` 定义在本模块）

    Why 只读前 4MB："够用且不用把整个视频读一遍"。
    代价是首 4MB 相同的两个大文件指纹相同——这个值在我们这边
    没有任何比较对象（见 `QUICK_HASH_ALGORITHM`）。

    读不出来就抛：调用方按 `hash-failed` 拒绝。这一格是**真会发生的**——
    进程能 `stat` 一个文件但读不动它（目录、被独占打开、ACL 拒绝）。
    """
    digest = hashlib.blake2b(digest_size=QUICK_HASH_DIGEST_SIZE)
    with open(abs_path, "rb") as handle:
        digest.update(handle.read(QUICK_HASH_READ_BYTES))
    return digest.hexdigest()


def _node_realpath(path: str | os.PathLike[str]) -> str | None:
    """Node 版 `fs.realpath` 的语义：路径不存在就**算失败**。

    Why 要补这一刀：`fs.realpath` 对不存在的路径抛 ENOENT，于是
    "父目录不存在"应回 `realpath-failed`；Python 的 `os.path.realpath` **不抛**
    （它尽力而归），不补这一刀，同一个输入在我们这边会一路走到 `file-not-found`。
    同一个输入给出两个不同的 reason，正是这份对齐最该避免的那类偏差。

    顺带把 Node 也会抛的那几种（路径里有空字节 → ValueError）一起收成 `None`。
    """
    try:
        if not os.path.exists(path):
            return None
        return os.path.realpath(path)
    except (OSError, ValueError):
        return None


def _copy_row(row: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """行的副本。**今天不再有调用方**（留档：它对应"副本里那一行"那道防线）。

    Why 它退休：副本是唯一"读路径交出去的是**内部**那份可变 dict"的来路。今天每条读
    都是一条 SELECT + 行映射（`AssetRepo._row_from_record` 造的是一个**新** dict，
    库里的状态不可能被调用方隔着改到），那一层防御连同副本一起不再需要。
    Why 不删（本包不删）：它有跨包引用面（`node_views` / 边上一族拿它当"回副本"的
    同一条判据被反复引用），删它属另一笔清理；本包只把**本模块内的调用点**清干净。
    """
    if row is None:
        return None
    return copy.deepcopy(dict(row))


def _clean_metadata(metadata: Any) -> dict[str, Any] | None:
    """调用方给的元数据必须是 JSON 对象；不是就按"没给"处理并告警。

    Why 不能直接存：元数据是**一个无 schema 的 JSON 袋**，
    但袋子的**外壳**必须是对象。存进去一个字符串，读回来只会被解析成 `{}`
    ——那是一次没人看得见的丢失。宁可当场不存并留一条日志。
    """
    if metadata is None:
        return None
    if not isinstance(metadata, Mapping):
        logger.warning(
            "ignoring asset metadata that is not a JSON object: %r", type(metadata).__name__
        )
        return None
    return dict(metadata)


# 归属键：哪个资产打了哪个标签，存在**资产行的这个 metadata 键**上
# 。名册管"有哪些标签"，这里管"谁挂了它"——两件事。
TAG_IDS_METADATA_KEY = "tagIds"


def parse_metadata(raw: Any) -> dict[str, Any] | None:
    """行的元数据 → 一个对象；**读不成对象回 `None`**。（`parseMetadata`）

    假值回空对象；解析结果是非数组对象才收回；解析失败或形状不对回 `None`。

    三格分开，`None` 与 `{}` 是**两件事**：

    - **假值**（`null` / `undefined` / `""` / `0`）→ **`{}`**（"没有元数据"）；
    - 解析得出来但是数组 / 数字 / 字符串 → **`None`**（"有东西，但不是元数据"）；
    - 解析不出来 → **`None`**。

    判假的判据是 **JS 真值**（`is_truthy`），不是 Python 的真值：`[]` 与 `{}` 在 JS 里
    是**真**，于是它们是"有东西但不是对象"→ `None`；照 Python 写成 `if not raw` 会让
    `[]` 落进"没有元数据"那一格（`tagIdsFromMetadata(None)` 与 `tagIdsFromMetadata({})`
    结果一样，所以这一处**看不出差别**——但下一处看不看得出要靠运气，不用运气）。

    输入侧那一格是**字符串列**；我们的行**直接存对象**。两种都收：
    字符串走解析（手改过的文件里可能有），对象直接当结果。**这是我们的形状差异的
    落点**，行为对齐之后，上层两个调用方（找行、剥标签）读到的就是同一份合并结果。
    """
    if not is_truthy(raw):
        return {}
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return None
        return dict(parsed) if isinstance(parsed, Mapping) else None
    return None


def metadata_tag_ids(metadata: Any) -> list[str]:
    """元数据里的标签 id，**只收字符串项**。（`tagIdsFromMetadata`）

    `tagIds` 不是数组就当空表（不是"整行不算数"）——`[]` 那一格与"没有这个键"
    在这一层是同一件事。
    """
    if not isinstance(metadata, Mapping):
        return []
    tag_ids = metadata.get(TAG_IDS_METADATA_KEY)
    if not isinstance(tag_ids, list):
        return []
    return [tag_id for tag_id in tag_ids if isinstance(tag_id, str)]


# ── 「这个资产行在盘上还在不在」：`status` / `resolve` ───────────────────
#
# **收编理由（M7-c）**：M7-a 先把这两个写成 `canvas/asset_preview.py` 里的模块级
# 函数（那一包不许碰 `vault.py`）；同一族的 M7-b（依赖血缘）要资产行的
# `path`/`name`/`status` 三列、引用包也要判可用性——各包各抄一份就是三个写者。
# **它们是 vault 的读面**（就在 `AssetStore` 上），所以收在这里，签名
# 直接复用 M7-a 那两份（那边换成一个 import 即可；本包不改别人的文件，相关事项
# 已另行记下）。
#
# Why 不是 `Vault` 的方法：签名要与既有的模块级那一份**可互换**（一个是 import
# 换行就搬走的量级），而 `workspace_dir` 是调用方手上现成的东西——接受它当参数，
# 比多一个"先拿到 Vault 实例"的前置更少约束。


def asset_status(
    workspace_dir: str, assets: Any, asset_id: Any
) -> dict[str, Any] | None:
    """`AssetStore.status`→ `checkStatus`。

    资产行不存在回 `None`；否则把工作区目录与资产路径拼起来，盘上存在记 `active`、
    否则记 `missing`，连同 id 与 path 一起回。

    **判的是"盘上那个文件在不在"，不是资产行里的某个字段**——所以这一格只能这样算。★【P7 更正】那个括号**早已不成立**：对账族 2a 落地时行上就补了 `status`
    那一格（`ASSET_FIELD_STATUS`；对账相位真的在读它，见 `vault_reconcile.py`）——**不变的是**这一格现场 stat，不读行上那格旧账。

    `fileExists` 是 `fs.access`——`os.path.exists` 是同一判据
    （断链两侧都是假）。⚠️ **不是 `os.path.isfile`**：目录也算 `active`
    （`fs.access` 不看类型）。

    同族但**不在本仓库**：`statusAll()`——没有消费面。
    """
    asset = assets.get(asset_id)
    if not asset:
        return None
    workspace_path = js_path_join(str(workspace_dir), asset.get("path"))
    return {
        "id": asset.get("id"),
        "status": "active" if os.path.exists(workspace_path) else "missing",
        "path": asset.get("path"),
    }


def asset_resolve(workspace_dir: str, assets: Any, asset_id: Any) -> str | None:
    """`AssetStore.resolve`。

    资产行不存在回 `None`；拼出的工作区路径在盘上存在就回它，否则返回空值。

    与 `asset_status` **共用同一条 `path.join` + `fileExists`**——两处各写一份时才会分岔，
    本仓只写一份。所以"`status` 说 active
    但 `resolve` 回空"这一格**在单机上不可能发生**（同一次 `join`、同一个判据）。
    """
    asset = assets.get(asset_id)
    if not asset:
        return None
    workspace_path = js_path_join(str(workspace_dir), asset.get("path"))
    return workspace_path if os.path.exists(workspace_path) else None


@dataclass(frozen=True)
class EnrollOutcome:
    """`ensureEnrolled` 的判别联合。（注释）

    两格形状**互斥**且都必须存在：

    - `enrolled`：`record` 是那一行，`inserted` 说这次是新建还是命中已有；
    - `rejected`：`reason` 是机器可读字符串，`record` 空。

    做成一个 dataclass 而不是两个类：调用方读的是 `kind`，而两种形状共同的部分
    （"没有行"）不必分两个类型去表达。
    """

    kind: Literal["enrolled", "rejected"]
    record: dict[str, Any] | None = None
    inserted: bool = False
    reason: str | None = None

    @classmethod
    def enrolled(cls, record: Mapping[str, Any], *, inserted: bool) -> "EnrollOutcome":
        return cls(kind="enrolled", record=dict(record), inserted=inserted)

    @classmethod
    def rejected(cls, reason: str) -> "EnrollOutcome":
        return cls(kind="rejected", reason=reason)


@dataclass(frozen=True)
class RowMoveOutcome:
    """`Vault.move_row_to_path` 的判别联合。（`handleVaultRename`）

    三格对应四步里的**后三步**（定位键是旧路径、改法是按 id 改 path + name）：

    - `moved`：改成了，`row` 是那一行的新形状（`name` 是新路径的 basename）；
    - `no-such-row`：旧路径上没有行——这一格**静默返回**；
    - `path-taken`：新路径被**别人**占着——`path` 上的 UNIQUE 约束抛错，
      调用方（改名路由）照 `catch → warn → return` 处置。

    为什么判别联合而不是真/假：两种调用方的处置**不同**（对账相位要抛、改名路由要
    warn 后回假，见 `_replace_row` 的 Why），把处置权留给调用方，这个类型才不必长两套。
    形状照 `EnrollOutcome`（同族的判别联合都在本模块顶部）。
    """

    kind: Literal["moved", "no-such-row", "path-taken"]
    row: dict[str, Any] | None = None

    @classmethod
    def moved(cls, row: Mapping[str, Any]) -> "RowMoveOutcome":
        return cls(kind="moved", row=dict(row))

    @classmethod
    def no_such_row(cls) -> "RowMoveOutcome":
        return cls(kind="no-such-row")

    @classmethod
    def path_taken(cls) -> "RowMoveOutcome":
        return cls(kind="path-taken")


@dataclass(frozen=True)
class VaultSnapshot:
    """某一刻的资产表，两个视图**取自同一次遍历**。（见 `Vault.snapshot`）

    两个字段是两条查法的键空间，不是彼此的别名：`by_path` 服务 `media-node` /
    `file-node`，`by_id` 服务 `add-node`与节点详情
    。做成一个对象而不是两个返回值，是为了让"它们来自同一时刻"
    这件事**没有第二种写法**。
    """

    by_id: dict[str, dict[str, Any]]
    by_path: dict[str, dict[str, Any]]


class VaultUnreadableError(Exception):
    """索引文件读不成库。

    与"库是空的"必须分开：把读不出来当成空表，下一次写入会把全部资产行覆盖掉
    （画布那一侧对同一件事的处置是"拒绝退化成空画布"，见 `service.py` 的写序第 3 步）。
    """


class Vault:
    """一个工作区的资产行。三条仓储对象合一（`AssetStore`、
    `VaultRepo`、资产域服务 ）。

    Why 合一：那三层的分工是 SQLite 的产物（预编译语句 / 事务 / 迁移），而本仓的
    "仓库"与"服务"之间没有一条真实的接缝——**今天这句仍然成立**：
    "预编译语句 + 事务"这两半落进 `vault_store/` 的三个域子仓库，`Vault` 仍是
    调用方看见的那**唯一一个**对象（43 处调用点、14 个文件）。

    ★ **零内存副本**：这个实例不持有行副本与名册副本，
    落盘也不靠"整份重写 JSON"。
    今天**一个副本都不留**——每条读是一条 SELECT、每条写进一个事务
    （`VaultRepo` 的字段只有"句柄 + 一组预编译语句"，
     全类零 `Map`/`Set`，不留副本）。
    名字与语义**保留**的两件：`_index_lock`（见下）与 `_replace_row`（后者是
    私有共用实现，今天唯一的调用方是 `_reenroll`）。

    **单写者**：这个实例就是工作区资产行的唯一写者（与画布的单写者前提同一句话）。
    没有外部写者，所以不做 reconcile、不做指纹重绑定、不做文件监听。★【P7 更正：说的是**这个类不自己发起**、不是本仓没有——对账与监听建在 `vault_reconcile.py`/`asset_watcher.py` 并已接进生产（**`server/entry.py` 的 `boot_workspace` 里那句 `boot_reconcile_async(...)`**〔对账〕／**同文件的 `start_workspace_watcher`**〔监听〕），**单写者前提未动**】

    「单写者」是**对进程外**说的（没有别的进程会写这个工作区）；**进程内**同时来
    两个线程是常事——`enroll_asset` 有五条路由在 `asyncio.to_thread` 里调它。所以
    这个实例还带一把锁 `_index_lock`——★**它就是 `VaultStore.write_lock` 那一个
    `RLock` 对象**（不是第二把）：三个域子仓库的每条语句都在同一把锁里，
    "读口也进这把锁"才成立。**临界区比"那一次写"宽**（照着写实现会
    低估它）：入册那一路从两遍 `_node_realpath`、`os.stat`、`_quick_hash`
    （最多读 4MB）、`infer_mime_type` 到入库全在里面，**含撞名重试那段睡眠**
    （`3 × retry_sleep_ms`，攥着锁在睡）；`create_text_asset` 的 `replace_durably`
    （含 fsync）与它的 `_quick_hash` 也在里面。
    Why 宽是有意为之：名字一旦定了就得连文件带行一起写完（`unique_path` 与写盘必须
    同拍），中途放锁窗口就又开了；代价是这一段里别的写口得
    排队。那一格靠 SQLite 的事务。

    可注入的**四样**（都是给测试的接缝，默认走真实现）：`now` / `now_ms` /
    `new_asset_id` / `sleep`。【更正（早前一次小修）：
    原写「三样」、漏了 `now_ms`——`__init__` 跑过四个接缝】

    ★ **新增一个可注入的接缝 `store`**（默认 `None` = 自己开一个）：
    `VaultStore` 的开库点。"开库前移"接上之后由 `Canvas` 传进来；
    在此之前（以及所有只写 `Vault(workspace)` 的调用点）它自己
    `VaultStore.open(workspace_dir)`——**43 处调用点一处都不用改**（判据 ①）。
    """

    def __init__(
        self,
        workspace_dir: str | os.PathLike[str],
        *,
        store: VaultStore | None = None,
        now: Callable[[], str] = _now_iso,
        now_ms: Callable[[], int] = _now_ms,
        new_asset_id: Callable[[], str] = _new_asset_id,
        sleep: Callable[[float], None] = time.sleep,
        retry_attempts: int = DEFAULT_ENROLL_RETRY_ATTEMPTS,
        retry_sleep_ms: int = DEFAULT_ENROLL_RETRY_SLEEP_MS,
    ) -> None:
        self._workspace_dir = Path(workspace_dir)
        self._now = now
        # 两个时钟各有各的消费面：`_now`（ISO 字符串）服务 `time` 那一格，
        # `_now_ms`（epoch 毫秒整数）服务对账族的全部时间刻度。注入它们，测试才能
        # 把「5.5 秒的宽限」与「10 秒的 TTL」摆成可控的量，而不是靠睡。
        self._now_ms = now_ms
        self._new_asset_id = new_asset_id
        self._sleep = sleep
        self._retry_attempts = retry_attempts
        self._retry_sleep_ms = retry_sleep_ms
        # Why 自己开一个（而不是要求必须注入）：**调用点一个都不许改**（判据 ①）。
        # ⚠️ 这也是"一个工作区上可能出现第二个 `VaultStore` 实例"的来路（两次
        # `Vault(ws)`）；那**不是**缺陷——同一份库上两条连接这件事有 WAL +
        # `busy_timeout` 兜着（`store.py` 逐条对齐【P7 更正】），而**跨进程写租约族**
        # 本仓不抄这一族。
        self._store = store if store is not None else VaultStore.open(self._workspace_dir)
        # 三个域子仓库：构造时注入**同一个** `VaultStore`（连接与锁都
        # 从它拿，不是全局函数；"取句柄那一跳收紧"就落在这里）。
        self._repo = AssetRepo(self._store)
        self._text_versions_repo = TextVersionRepo(self._store)
        self._anchors_repo = ProjectAnchorRepo(self._store)
        # 索引的一把锁：★**就是 store 那把**（类 docstring 那条）。Why 保留这个名字：
        # 名字与语义都不变：`_index_lock` 仍罩住整段写路径，
        # 那几条**计数锁深度**的测试才能原样活下去。
        # Why `RLock`：临界区**天然嵌套**——`enroll_asset` / `create_text_asset` /
        # `commit_changes` 都握着锁，而下游的 `unique_path` / `_ensure_loaded` 自己
        # 也要这把锁；不可重入的 `Lock` 会当场自锁。
        self._index_lock = self._store.write_lock
        # 库可用性那一格（`_loaded`）：它不是"副本装填过没有"的缓存，
        # 只剩**语义**：这一格是"库读不出来 ≠ 库是空的"那条分界线的落点
        # （`VaultUnreadableError` 的 docstring），见 `_read_index`。
        self._loaded = False

    # ── 位置 ────────────────────────────────────────────────────

    @property
    def workspace_dir(self) -> Path:
        return self._workspace_dir

    @property
    def index_path(self) -> Path:
        """索引的绝对路径。（对应 `get path()`）

        ★ **返回值**：`<ws>/.stardust/index.sqlite`（`VaultStore.index_path`）。签名与类型（`Path`）
        照旧——其余公开成员签名照旧，只是内部读库。要 `<ws>/vault.json` 那个文件路径的调用方请用模块常量
        `VAULT_FILE_NAME`，别再拿这个属性当它。
        ★【P7】这一段原本还有第二个调用方——它随 `VAULT_INDEX_GLOBS` 一并退休了
        （索引搬进 `.stardust/` 之后，走查靠的是恒定支 `STARDUST_DIR_GLOB`）。
        """
        return Path(self._store.index_path)

    # ── 两条查法─────────────────────────────

    def get(self, asset_id: Any) -> dict[str, Any] | None:
        """按 **id** 查。（`AssetStore.get` → `getRecord`）

        谁在用：`add-node`、节点详情。

        Why 非字符串回 `None` 而不是抛：`asset_id` 可能来自一个手拼的调用。
        拿它去查库（一个对象参数在原驱动那里会抛），这里从宽——
        "查不到"与崩溃是两件事，而这一格的语义是"没有这一行"。已注明。

        ★ **软删的行按 id 查得到**（与
        那段注释）：`selectByIdStmt = SELECT * FROM assets WHERE id = ?`——**刻意**
        不跟着路径那条一起过滤。握着 asset_id 的画布/对话在 10 秒撤销窗口里还得解析
        得出来，否则一次"可撤销的删除"会先把后台操作打断。

        今天这一口是 `AssetRepo.get`（一条 SELECT + 行映射，零副本）。
        """
        return self._repo.get(asset_id)

    def get_by_path(self, posix_relative_path: Any) -> dict[str, Any] | None:
        """按**相对工作区、POSIX 正斜杠**的路径查。

        谁在用：`media-node` / `file-node`。
        **不是 `get` 的别名**——键的形状不同，两张表各自成索引。

        查法是**精确匹配**（`WHERE path = ?`）：归一由调用方做
        （`to_posix_relative`）。库里偷偷归一的话，"没入过库"
        与"路径写错了"就变成同一件事，而 404 把这两件事分开。

        ★ **软删的行按路径查不到**（那段注释）：
        `selectByPathStmt = SELECT * FROM assets WHERE path = ? AND soft_deleted_at IS NULL`
        。资产面板不该列出一行用户刚点过删除的东西——而撤销
        窗口里要能解析的是 **id**，见 `get`。

        今天这一口是 `AssetRepo.get_by_path`（同一条过滤 SQL）。
        """
        return self._repo.get_by_path(posix_relative_path)

    def get_by_path_unfiltered(self, posix_relative_path: Any) -> dict[str, Any] | None:
        """按路径查，**看得见软删的行**。（`getByPathUnfiltered`）

        Why 留着这条口：软删的行**仍然占着那个路径**（`path` 上的 UNIQUE
        约束；今天**也是**——`path` 那一列上的唯一索引由引擎守，不再是"内存里那张
        路径表"）。谁想回答"这个路径为什么插不进新行"，只有这一条查法答得出——
        `get_by_path` 会对它撒谎说"没有"。

        今天这一口是 `AssetRepo.get_by_path_unfiltered`。
        """
        return self._repo.get_by_path_unfiltered(posix_relative_path)

    # ── 仓库层的五条查询（`list_all` / `list_active` / `list_missing` / `count_active`
    # / `find_hash_size_match`）────────────────────
    #
    # 五条各有**绑好的 SQL**（`WHERE` 写死在语句里），对账族的每个
    # 相位都从它们取名单。逐条对应、不合并：上面 `list` 与下面 `list_all` 的差别
    # 就是两条 SQL 的差别（一条不过滤软删、一条过滤）。
    #
    # ⚠️ 这三条 `list_*` 的返回注解写的是 `Sequence[...]` 而不是裸 `list[...]`：`Vault`
    # 自己有一个叫 `list` 的成员，凡是**类体里的** `list[...]` 注解都解析到那个成员上
    # （`'function' object is not subscriptable`）——`tests/test_annotation_names_resolve.py`
    # 那道闸照的就是这个判据，`Vault.list` 与 `Vault.rows_tagged_with` 已经躺在它的
    # 「已核清单」里。新写的这三条**不进那份清单**（那是别人的闸，本包不许改），于是把注解
    # 换成 `Sequence`：当场可求值，返回的仍是 list（`Sequence` 是它的上界，调用方零影响）。

    def list_all(self) -> Sequence[dict[str, Any]]:
        """软删之外的全部行，按 `path` 排。（`listAll`）

        SQL：`WHERE soft_deleted_at IS NULL ORDER BY path`。
        Phase 1（归类）与相位 2.5（比率闸）取的就是这份名单。

        排序是 SQL 的 `ORDER BY path`（同序；`path`
        那一列 NOT NULL，不需要"缺键排最前"的容错）。
        """
        return self._repo.list_all()

    def list_active(self) -> Sequence[dict[str, Any]]:
        """`status = 'active'` 且没软删的行，按 `path` 排。（`listActive`）

        SQL：`WHERE status = 'active' AND soft_deleted_at IS NULL ORDER BY path`。
        """
        return self._repo.list_active()

    def list_missing(self) -> Sequence[dict[str, Any]]:
        """`status = 'missing'` 且没软删的行，按 `path` 排。（`listMissing`）

        SQL：`WHERE status = 'missing' AND soft_deleted_at IS NULL ORDER BY path`。
        """
        return self._repo.list_missing()

    def list(self) -> list[dict[str, Any]]:
        """全部行，按 `created_at, id` 排。

        Why 用 `time` 字符串排而不另存一个数值列：`time` 的定宽 UTC 形状下**字典序
        等于时间序**（这正是 `backup.py` 里"轮转按文件名字典序"依赖的同一条性质）。
        行上少存一列，就少一处会漂移的双写。

        这条性质今天**承重**了：列上是 `created_at` 的 epoch ms **整数**，
        SQL 的 `ORDER BY created_at, id` 给的是整数序——它与 `time` 字符串的字典序
        给出同一顺序，**当且仅当**每一行的 `time` 都是那个定宽形状（`repo.py`
        记录了这条等价关系；`iso_to_epoch_ms` 的严格正是为它服务的）。

        ⚠️ 这一条**不过滤软删**——这句 SQL 就是 `SELECT * FROM assets ORDER BY
        created_at, id`，一个 `WHERE` 都没有；带过滤的是下面 `list_all`（另一条
        SQL，另一个调用面）。两条合成一条会错一边，所以两个都留着。
        """
        return self._repo.list()

    # ── 同一族的另外两条（那一组名单的开头有 Why 全族排在这里）────────

    def count_active(self) -> int:
        """`active` 且没软删的条数——比率闸的分母。（`countActive`）

        SQL：`SELECT COUNT(*) AS c FROM assets WHERE status = 'active' AND
        soft_deleted_at IS NULL`。
        """
        return self._repo.count_active()

    def find_hash_size_match(
        self, quick_hash: Any, size: Any, exclude_id: Any
    ) -> dict[str, Any] | None:
        """找一条 `(quick_hash, size)` 都相同、`active`、没软删、**不是自己**的行。
        （`findHashSizeMatch`）

        SQL：`WHERE quick_hash = ? AND size = ? AND status = 'active' AND id != ?
        AND soft_deleted_at IS NULL ORDER BY id LIMIT 1`。

        三处承重：**排除自己**（缺这一条，一个 missing 行会把自己提成自己的候选）、
        **只认 active**（拿一条 missing 行去当候选等于两行一起消失）、**`ORDER BY id`
        取第一个**（跨轮对账的候选必须确定：同一份工作区扫两遍要给同一个答案）。
        ⚠️ `exclude_id` **非字符串**时**一个都不排除**：
        `AssetRepo.find_hash_size_match` 把它落成空串再进 `id != ?`
        （`repo.py` 记着这条对齐，因为 SQL 的 `id != NULL` 恒为 NULL）。
        """
        return self._repo.find_hash_size_match(quick_hash, size, exclude_id)

    # ── 标签名册那个顶层键（与资产行同一次读写）──────────────────────────
    #
    # **只有读写口，没有判据。**名册的形状、CAS、种子、字素宽度全在
    # `tag_registry` / `tag_service` 里；这一层只保证两件事：与资产行**同一次读**、
    # 与资产行**同一次写**。

    def canvas_tags(self) -> Any:
        """库里 `canvasTags` 那一键的**原样**内容；没有这一键回 `None`。

        与 `get` / `get_by_path` 同样是**那一刻的一份副本**：读路径把可变 dict 交出去，
        调用方一改就隔着库改到了别人（`_copy_row` 同一条判据）。

        今天这一口是 `AssetRepo.canvas_tags()`（读 `workspace_meta` 那一行）。
        **`None` 的语义一字不动**：那一行不在 ⇒ `None`（"没建过名册"）。
        解不出来的坏值**原样交上去**给 `tag_registry.parse_persisted_registry` 判
        ——判坏名册是它的活，这一层不抢（`repo.py` 的同一条判据）。

        ★ **进锁**：读口也走 `VaultStore.write_lock`——单连接共享，
        不加锁就可能读到别人写了一半的东西。
        """
        return self._repo.canvas_tags()

    def set_canvas_tags(self, registry: Any) -> None:
        """整份替换名册，**与资产行在同一次事务里**落库。

        `None` 是**删掉这个键**（回到"没建过名册"），不是写一个 `null` 进去。
        转发关系**一字不改**：仍走 `self.commit_changes((), registry)`
        ——那里是"改多处、存一次"这**一个**口子的所在地，两条路各写一份撤回逻辑
        迟早漂成两种。那个口子的**底座**是 SQL 事务（`replace_durably` → SQL 事务），
        不是这个转发（`AssetRepo.set_canvas_tags` 自己也是 `commit_changes((), …)`
        的同一条转发）。
        """
        self.commit_changes((), registry)

    def text_versions(self) -> Any:
        """库里 `textVersions` 那一键的**原样**内容：`{id: 行}`。

        与 `canvas_tags` 同一条判据（**那一刻的一份副本**）：版本服务是这一键的
        唯一写者与读者，写时整份替换、读时拿副本。

        ★★ **接口约定：空表回 `{}`，不是 `None`**：
        一张表分不开"键不存在"（`None`）与"键是空对象"（`{}`），**所以空表回 `{}`**。
        有两条路，本包取**(甲)**——接受"空表 ⇒ `{}`"，因为两个消费者本来就归一：
        `text_versions.py` 的 `_load_rows` 与 `project_assets.py` 的 `load_anchor_rows`
        都把非 Mapping 归一成 `{}`。**(乙)**（另存一个"这一键建过没有"的标记）**没做**
        ——那是加法，要另行记录，不许悄悄加。
        """
        return self._text_versions_repo.rows()

    def set_text_versions(self, rows: Any) -> None:
        """整份替换文本版本行，**与资产行在同一次事务语义下**落库。

        `None` 与 `{}` 都是**清空**这一块（回到"没有版本行"）。
        与 `set_canvas_tags` 分两处实现（不是"合并成一个 set 键函数"）：那个走
        `AssetRepo.commit_changes`（它要跟"剥标签"的资产行一起改），这个**只动自己的表**
        ——版本保存与资产行没有同一次事务关系，就是两条独立的 SQL 路径
        （**`vault.py`** 那句 Why 完全保留；今天它落在
        `TextVersionRepo.replace_all`：一个写事务里 `DELETE` 再逐行 `INSERT`）。
        """
        self._text_versions_repo.replace_all(rows)

    def project_asset_anchors(self) -> Any:
        """库里 `projectAssetAnchors` 那一块的**原样**内容：`{anchorRelPath: 行}`。

        与 `text_versions` 同一条判据（**那一刻的一份副本**）：锚定族是这一块的
        唯一写者与读者，写时整份替换、读时拿副本。

        ★ 空表回 `{}`（不是 `None`）——与 `text_versions` 同一条约定，见那里的 Why。
        """
        return self._anchors_repo.rows()

    def set_project_asset_anchors(self, rows: Any) -> None:
        """整份替换锚点账本，**与资产行在同一次事务语义下**落库。

        `None` 与 `{}` 都是**清空**这一块。与 `set_text_versions` 同形（同一条判据：
        账本与资产行没有同一次事务关系，是独立的 SQL 路径）。
        """
        self._anchors_repo.replace_all(rows)

    def rows_tagged_with(self, tag_id: Any) -> list[dict[str, Any]]:
        """打了这个标签的资产行。（`findTaggedRows`）

        两句都在：**元数据读不成对象的行不算**，而 `tagIdsFromMetadata` 里非字符串的
        项也不算数。

        次序是**文件里的行序**（`SELECT` 的 rowid 次）。`list()` 那份按
        `(time, id)` 排，是**另一条**次序——别拿它当默认。

        今天这一口是 `AssetRepo.rows_tagged_with`：`WHERE metadata IS NOT NULL`
        那一条 SQL 对齐，Python 侧的 `parse_metadata` + `metadata_tag_ids` 过滤也对齐
        （读不成对象的行不算、非字符串的项不算）。
        """
        return self._repo.rows_tagged_with(tag_id)

    def commit_changes(
        self,
        rows: Sequence[Mapping[str, Any]],
        canvas_tags: Any,
    ) -> None:
        """**若干资产行 + 名册一次换掉，只落一次库。**

        Why 有这么一个口子：删一个标签要同时写两处——名册里少一条、每个打过它的
        资产行剥掉那个 id。这两句要在**同一个 SQLite 事务**里
        （`db.transaction`）。我们这边的"同一个事务"就是
        **同一个 SQLite 事务**
        （`AssetRepo.commit_changes`：先校验、再逐行 UPDATE、最后写名册，全在一个
        `store.write_transaction()` 里）——盘上/库里永远不会出现"名册删了、行还留着
        悬空引用"（或反过来）的中间态，而那两半**都有人读**（渲染端读行上的 `tagIds`，
        名册读 `tags`）。

        这就是名册与资产行必须同一次事务落库所要的口子，`set_canvas_tags` 也走它。

        三处契约（**一字不动**，只是搬运到了 `AssetRepo.commit_changes`）：

        - `rows` 里的每一行按 **`id`** 定位，必须**已经在册**（`rows_tagged_with`
          给出来的行必然满足），且 `path` 与在册那一行**一致**——本口子只改内容、
          不改身份。一个拼错的 id 会往索引里塞一行**没有任何路径**的新行，
          那是静默的数据损坏，宁可当场抛（`ValueError`，错误类型按原约定）。
        - 落库失败时**两半一起撤回去**（一个事务，要么都成要么都不成）。
        - `canvas_tags=None` 是**删掉那个键**，不是写 `null` 进去。
        """
        self._repo.commit_changes(rows, canvas_tags)

    def snapshot(self) -> "VaultSnapshot":
        """**一次遍历同时产出两张表**，给 `MediaNodeDeps` 用。

        Why 必须一次产出、而不是"先给 id 表再给 path 表"：两张表是同一份数据的两个
        视图。分成两次取的话，中间落进一次写入就会分叉——`asset_by_id` 有某一行而
        `asset_by_path` 没有，于是 `media-node` / `file-node` 按路径查不到，回一个
        **假 404**「这个资产没入过库」，而资产就在库里。分叉的方向反过来（path 表有、
        id 表没有）会让 `add-node` 按 id 查不到——两个方向的错都是同一类：**调用方
        拿到的诊断指向"你没入库"，而真相是"我们不一致"**。

        Why 两张表里**同一行是同一个对象**：它们在库里本来就是同一行；那个二元组是
        `AssetRepo.snapshot` 一次 `SELECT` 全表建出来的（`repo.py`），
        两份视图共用同一份行对象——"原子"与"不重复造"两件事一次解决。

        返回的是**那一刻**的视图（每条查询真的打一次库）：此后新入册的资产不进
        这份快照，也改不动它（每次调用都是新造的行 dict，不与库里的状态共用）。
        """
        repo_snapshot = self._repo.snapshot()
        return VaultSnapshot(by_id=repo_snapshot.by_id, by_path=repo_snapshot.by_path)

    # ── 唯一名派生───────────────────────────

    def unique_path(self, name: str) -> str:
        """相对工作区的唯一路径；撞了加 `(1)`、`(2)`…

        **两侧都要问**：只看盘，一条"文件被删了但行还在"的记录会被覆盖；只看表，
        一个用户自己放进来的同名文件会被覆盖。序号的形状对齐：基名与扩展名之间插
        `(N)`，从 **1** 起，第一个候选就是 `(1)`（不是先试 `(0)`）。

        **我们的收紧**（本模块已记录）：名字跑出工作区时抛 `ValueError`。若只用
        `path.join(workspaceDir, name)`，一个带 `..` 的名字会一路写到工作区外面去。
        路径闸放在这里而不是 `ensure_md_name` 里——那个函数只管名字的形状。

        ★★ **TOCTOU**：这一口单独用是"先查后用"，**不原子**。
        今天**没有"整份重写 `vault.json`"那张兜底**——
        所以**两个调用方（`create_text_asset` / `file_write` 族的 fork 路）必须把
        "查 + 用"圈进同一个 `AssetRepo.write_transaction()`**，本口自己也进同一把锁
        （`_index_lock`，读口也进锁那条守则）。
        Why 不在本口里自己开事务：`create_text_asset` 的临界区比"定名"宽得多
        （写文件 + fsync 都在里面，见类 docstring），事务必须由**调用方**圈住整段
        才叫同拍；本口自己开一个事务的话，出了本口就失效。
        """
        self._assert_workspace_relative(name)
        with self._index_lock:
            return self._unique_path_locked(name)

    def _unique_path_locked(self, name: str) -> str:
        """`unique_path` 的本体（**调用方已持锁**；`create_text_asset` 在写事务里调它）。"""
        if not self._is_path_taken(name):
            return name
        extension = os.path.splitext(name)[1]
        base = name[: len(name) - len(extension)] if extension else name
        counter = 1
        while True:
            candidate = f"{base}({counter}){extension}"
            counter += 1
            if not self._is_path_taken(candidate):
                return candidate

    def _is_path_taken(self, relative_path: str) -> bool:
        """盘上有这个文件，**或者**表里有这一行。

        表那一半是 `AssetRepo.path_taken`（一条 SELECT）：
        **问的是未过滤软删的那张路径表**（软删的行仍占着那个路径；
        记录差异 R2 就是这一格对齐下来的）。
        """
        if (self._workspace_dir / relative_path).exists():
            return True
        return self._repo.path_taken(relative_path)

    def _assert_workspace_relative(self, relative_path: Any) -> None:
        """名字必须是工作区内的相对路径。

        Why 逐条挡（而不是 `os.path.normpath` 之后再看一眼）：归一之后 `..` 已经
        被折叠掉了，**看不出它存在过**；而工作区外的写入是这一刻就要拒的事。
        `..` 只在自成一段时算越界（`a..b.md` / `..hidden` 都是正常文件名）。
        """
        if not isinstance(relative_path, str) or relative_path == "":
            raise ValueError(f"asset path must be a non-empty string, got {relative_path!r}")
        normalized = relative_path.replace("\\", "/")
        if os.path.isabs(relative_path) or normalized.startswith("/"):
            raise ValueError(f"asset path must be workspace-relative, got {relative_path!r}")
        if _DRIVE_LETTER_RE.match(normalized):
            raise ValueError(f"asset path must not carry a drive letter, got {relative_path!r}")
        if any(segment == _PARENT_SEGMENT for segment in normalized.split("/")):
            raise ValueError(f"asset path must not escape the workspace, got {relative_path!r}")

    def _assert_row_path_is_usable(self, path: Any) -> None:
        """**行上的 `path` 必须是非空字符串**（`None` 除外——那一格留给引擎）。

        ★【一处已知缺口：`path` 空串那一格】这一格的拒斥由本层承担：早前 `_replace_row`
        完全写着

            if not isinstance(new_path, str) or new_path == "":
                raise ValueError(f"assets.path is NOT NULL (id={asset_id!r})")

        今天那一格交给引擎守，而引擎只拦 **`NULL`**（`path TEXT NOT NULL`）——
        **空串是合法的 TEXT**（跑过：`insert_row_and_persist({"path": ""})` 回 `True`、
        库里落成 `path=''`）。原本以为的"`path` 为空 ⇒ 引擎 NOT NULL"
        **只对 `None` 成立**（复核时已跑过点出）。

        Why 拒空串（而不是记录成差异）：一条 `path=""` 的行**不是身份**——它早前
        是"整库下一次读盘拒载"的毒药（`_read_index` 的 "no usable path"），今天则是
        `get_by_path("")` 拿得到、`asset_status` 把工作区目录当文件、对账当孤儿处理的一格
        垃圾。写侧就把它挡住（`_replace_row` 那三行），这一格照旧。

        Why `None` 要先放行：那一格要"**让引擎抛**（SQLite 的约束）"
        ⇒ 判据必须是引擎的 `sqlite3.IntegrityError`，在 Python 里先抛会把错误类型学改掉。

        Why 非字符串（`42` 这种）也拒：列是 TEXT 亲和性 ⇒ 引擎会**悄悄转成 `"42"`**
        （跑过），那也是一条"不是身份"的行；`_replace_row` 同样拒（`not isinstance(...)`）。

        ★ **这是一处收紧**（复核时的补记）：内核对空串的态度是"收下"——
        `INSERT OR IGNORE` 在空串上照插不误（那正是"整库下一次读盘
        拒载"的来路）。所以这一格不是"对齐"，而是**我们这侧
        多说了一句**：行的身份必须可用。

        ★ **两格错误类型的变化**（一处小瑕，如实记录）：闸跑在
        **入参归一之前**，于是 `mark_active(id, None, now)` 从旧的 `dict(None)` 的
        `TypeError` 变成 `AttributeError`（`fields.get` 打不上）；`insert_row_and_persist(42)`
        从 `TypeError` 变成 `ValueError`。两者都是**错误输入**、生产不可达（六个调用点
        全给 Mapping/dict），但"照旧"这个词对这两格**不成立**。
        """
        if path is None:
            return # 交给引擎（那一格是 SQLite 抛）
        if not isinstance(path, str) or path == "":
            raise ValueError(
                f"assets.path must be a non-empty string, got {path!r} "
                f"(a row without a usable path is not an identity)"
            )

    # ── 建：文本节点那条──

    def create_text_asset(
        self,
        content: str,
        name: Any,
        *,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """在**工作区根**写一份新的 `.md` 并给它一行。（`AssetStore.create`）

        五步，顺序对齐：

        1. `ensureMdName` 定名；
        2. `uniquePath` 去重——**问盘也问表**；
        3. 落盘（`writeFileAtomic` 的对应件是 `replace_durably`）；
        4. 组装行：`name` 取**实际写下去的那个 basename**（不是调用方给的名字）
           ——`uniquePath` 可能加了 `(N)`，用原名会让两份不同的文件在列表里同名；
        5. 入索引（`insertRecord`：stat + 指纹 + mime）。

        两处口径说清楚：

        - `fileSize` 取**写下去那串字节的长度**。曾有两处来源：返回给调用方的对象是
          `data.length`，落库那一列是 `stat.size`。两者在
          这条路上必然相等（中间没有第三方写者），我们只留一个。
        - **文件先落、行后落**。行写失败时留下的正是 enroll 那句注释描述的状态：
          文件在盘上，只是没有行。这是既定形状，不是漏写。

        ★★ **"定名 + 写文件 + 插行"整段圈在同一个写事务里**（那条
        TOCTOU）：`unique_path` 问的是"盘上 + 表里有没有这个名字"，而那之后才真去写
        文件与行——三个动作**必须同拍**，否则两个并发创建会各自查到"没人用"。
        今天**没有"整份重写 `vault.json`"那张兜底**，
        只能显式圈（`with self._repo.write_transaction()`，见 `repo.py` 的
        调用形状）。
        ⚠️ 两条守则随之落在这里（`repo.py` 的相关注记）：**嵌套不是 savepoint**
        ——内层出错要么整段抛出去要么别吞（吞掉会把内层已执行的写一起提交）；
        **关库前先静默写者**——那是关机路径的事。
        """
        if not isinstance(content, str):
            raise TypeError(f"text asset content must be a string, got {content!r}")
        # Why 锁从**定名**就开始、一直罩到落库：`unique_path` 问的是"盘上 + 表里有没有
        # 这个名字"，而那之后才真去写文件——中间放开就会让两个线程定到同一个名字，
        # 后者把前者刚写下去的文件盖掉（表里还留着前一行的 path，两份行指向一份文件）。
        with self._index_lock:
            data = content.encode(TEXT_ENCODING)
            file_name = ensure_md_name(name)
            # 写事务从"定名"起算：查（`_is_path_taken`）与插（`insert_row_and_persist`）
            # 在**同一个** `BEGIN IMMEDIATE` 里，TOCTOU 那一格才真的关掉。
            with self._repo.write_transaction():
                workspace_path = self._unique_path_locked(file_name)
                abs_path = self._workspace_dir / workspace_path

                # 临时名用 `.<basename>.tmp-<uuid>`——位置由 replace_durably
                # 定死（同目录），名字里的目录成分由它当场拒。
                tmp_name = f".{os.path.basename(workspace_path)}.tmp-{uuid.uuid4()}"
                replace_durably(abs_path, lambda handle: handle.write(data), tmp_name=tmp_name)

                asset: dict[str, Any] = {
                    "id": self._new_asset_id(),
                    "path": workspace_path,
                    "type": TEXT_ASSET_TYPE,
                    "name": os.path.basename(workspace_path),
                    "time": self._now(),
                    "fileSize": len(data),
                    "quick_hash": _quick_hash(abs_path),
                    "metadata": _clean_metadata(metadata) or {},
                }
                if not self._repo.insert_row_and_persist(asset):
                    # `unique_path` 已经保证这条路走不到（同一个写事务里没有别人能在两步
                    # 之间插一行）。留着是因为这一格真实存在（SQLite 的
                    # UNIQUE 约束是别的进程也会撞上的），而"行没插进去"绝不能静默当成成功。
                    existing = self._repo.get_by_path_unfiltered(asset["path"])
                    if existing is None:
                        raise RuntimeError(
                            f"[Vault.create_text_asset] insert returned false for path="
                            f"{asset['path']!r} but no existing row found"
                        )
                    return existing
                # ★ **回读**而不是把 `asset` 原样交出去：库会给缺的列套默认值
                # （`status` / `mtime_ms` / `updated_at`…，记录差异 R4），而 `type` 住在
                # `metadata.__type` 里（R13）。回读拿到的才是"库里真有这一行"的形状
                # ——与 `get` / `enroll_asset` 给调用方的东西同一份口径。
                stored = self._repo.get_by_path_unfiltered(asset["path"])
                if stored is None:
                    # 同一个写事务里刚插进去的行读不到 = 存储层出了没人预料到的事。
                    # 宁可当场喊（工程规范 #7：不许静默失败），也不回一份"大概是这样"的行。
                    raise RuntimeError(
                        f"[Vault.create_text_asset] row vanished after insert: "
                        f"{asset['path']!r}"
                    )
                return stored

    # ── 入册───────────────

    def enroll_asset(
        self,
        abs_path: Any,
        *,
        name: Any = None,
        metadata: Mapping[str, Any] | None = None,
        media_type: Any = None,
    ) -> EnrollOutcome:
        """给定绝对路径 → 保证有一行。（`ensureEnrolled`）

        **契约**：失败**不抛异常**；拒绝原因是机器可读字符串；
        文件在盘上、只是没有行。

        顺序是承重的：绝对路径 →
        库能不能用 → realpath 边界两遍 → 子进程竞态重试 → 指纹 → mime → 入库。
        前两格在 try 之外（它们不是"管线里出了意外"），其余一切意外都塌成
        `enroll-threw: <msg>`。

        Why 整条管线在 `_index_lock` 里：`_enroll` 的下游是写（`ensure_enrolled` 那条
        upsert、或 `_reenroll` 的读-改-写），同进程两个线程并行时要串行（不然
        "后落盘的那个拿旧 body 盖掉前一个"，今天由同一把锁 + 一个写事务接住）。
        锁放在**两个 try 之外**、**校验之内**：校验那几格一个字节都不碰索引，而两格
        拒绝的映射（`REJECT_VAULT_INIT_FAILED` / `enroll-threw`）必须原样留着——
        所以是包住那两段 try，不是取代它们。
        ⚠️ **这一段里含睡眠**（撞文件那 3 × `retry_sleep_ms`）——攥着锁在睡，
        与类 docstring 那条"临界区比那一次写宽"同形。

        `name` 用 **`??` 语义**：没给才回退到 basename，**空串照收**
        ——`""` 不是"没给"，这是 `??` 与 `||` 的分界。

        `media_type`（定）：调用方**显式**指定资产的媒体类型，
        给非空字符串时**顶掉** mime/扩展名推出来的那一格（`type` 住进
        `metadata.__type`，节点类型跟着它走）。Why：拼接的音频⊕音频产物是
        `.mp4` 容器（后端落点口径不动），按扩展名会推成 video；当时定"节点类型由
        输入桶决定、容器扩展名不参与判定"，所以由调用方把桶的结论传下来。
        ★ 路径**已在库里**时也生效：资产 watcher 可能先扫到产物并把它入册成
        video（`.mp4` 扩展名），随后 recorder 带 `media_type="audio"` 进来——
        这里会把既有行的 `type` 修成 audio 再回读（不静默放过；真机逮到过
        "音频拼接产物记录成视频卡"）。修不了（无 id/存储错）留日志并交旧行。
        """
        if isinstance(abs_path, os.PathLike):
            abs_path = os.fspath(abs_path)
        if not isinstance(abs_path, str):
            logger.warning("enrollAsset rejected: not a path at all: %r", abs_path)
            return EnrollOutcome.rejected(REJECT_NOT_ABSOLUTE_PATH)
        if not os.path.isabs(abs_path):
            logger.warning("enrollAsset rejected: not an absolute path: %s", abs_path)
            return EnrollOutcome.rejected(REJECT_NOT_ABSOLUTE_PATH)
        with self._index_lock:
            try:
                self._ensure_loaded()
            except Exception as error: # noqa: BLE001 — 库起不来只有一种出口
                logger.error("enrollAsset vault init failed: %s: %s", abs_path, error)
                return EnrollOutcome.rejected(REJECT_VAULT_INIT_FAILED)
            try:
                return self._enroll(
                    abs_path, name=name, metadata=metadata, media_type=media_type
                )
            except Exception as error: # noqa: BLE001 — 契约：最后一格也得是"拒绝"
                logger.error("enrollAsset failed: %s: %s", abs_path, error, exc_info=True)
                return EnrollOutcome.rejected(f"{ENROLL_THREW_PREFIX}{error}")

    def _enroll(
        self,
        abs_path: str,
        *,
        name: Any,
        metadata: Mapping[str, Any] | None,
        media_type: Any = None,
    ) -> EnrollOutcome:
        """入册管线本体。**每一格拒绝都当场回 reason**。"""
        real_workspace = _node_realpath(self._workspace_dir)
        if real_workspace is None:
            logger.warning("enrollAsset rejected: workspace realpath failed: %s", abs_path)
            return EnrollOutcome.rejected(REJECT_REALPATH_FAILED)

        real_parent = _node_realpath(os.path.dirname(abs_path))
        if real_parent is None:
            logger.warning("enrollAsset rejected: parent dir realpath failed: %s", abs_path)
            return EnrollOutcome.rejected(REJECT_REALPATH_FAILED)
        # Why 判一级为 `..` 而不是解析之后再看：这两句完全对齐（** 与 **）。
        # 副作用是工作区根下一个**名字以 `..` 开头**的目录里的文件会被拒（`path.relative`
        # 给出 `..foo`）——拒的方向是安全的那一侧。
        parent_relative = os.path.relpath(real_parent, real_workspace)
        if parent_relative.startswith(_PARENT_SEGMENT) or os.path.isabs(parent_relative):
            logger.warning("enrollAsset rejected: parent dir outside workspace: %s", abs_path)
            return EnrollOutcome.rejected(REJECT_OUTSIDE_WORKSPACE)

        exists = os.path.exists(abs_path)
        attempt = 0
        while attempt < self._retry_attempts and not exists:
            self._sleep(self._retry_sleep_ms / 1000)
            exists = os.path.exists(abs_path)
            attempt += 1
        if not exists:
            return EnrollOutcome.rejected(REJECT_FILE_NOT_FOUND)

        real_abs = _node_realpath(abs_path)
        if real_abs is None:
            logger.warning("enrollAsset rejected: realpath failed after file appeared: %s", abs_path)
            return EnrollOutcome.rejected(REJECT_REALPATH_FAILED)
        real_relative = os.path.relpath(real_abs, real_workspace)
        if real_relative.startswith(_PARENT_SEGMENT) or os.path.isabs(real_relative):
            logger.warning("enrollAsset rejected: symlink crossing workspace: %s", abs_path)
            return EnrollOutcome.rejected(REJECT_SYMLINK_CROSS_WORKSPACE)

        # 入册的键是**realpath 相对工作区**的那个路径，不是调用方给的那一串
        # （`realRel`）。于是同一份文件走符号链接进来时，落脚的是
        # 它**真实**的那个路径——查得到、也查得到同一份。
        verified_path = to_posix_relative(real_workspace, real_abs)

        cached = self._repo.get_by_path_unfiltered(verified_path)
        if cached is not None:
            # 快速路径：已经在库里就到此为止，不再 stat / 指纹。
            # ★ 这一跳是一条 SELECT（`get_by_path_unfiltered`：软删的行也算"已经在库里"）。
            # 与读口的过滤口径不同：这里不过滤 `soft_deleted_at`。
            outcome = self._reenroll(cached, metadata)
            # ★ 显式 media_type 必须**修**旧行（P-304 音频拼接）：
            # 资产 watcher 可能先扫到产物（.mp4 按扩展名入册成 video），随后 recorder
            # 带 media_type="audio" 入册——只记 warning 会让产物变成视频卡（真机逮到）。
            # 行的类型存在 `metadata.__type`，`_replace_row` 合并 `type` 后由
            # `_columns_from_row` 重新序列化；改完回读，交回的才是库里的真行。
            stored = outcome.record if isinstance(outcome.record, Mapping) else None
            stored_type = stored.get("type") if stored is not None else None
            if (
                isinstance(media_type, str)
                and media_type != ""
                and stored_type != media_type
            ):
                asset_id = stored.get("id") if stored is not None else cached.get("id")
                if isinstance(asset_id, str) and asset_id != "":
                    try:
                        repaired = self._replace_row(asset_id, {"type": media_type})
                    except Exception as error: # noqa: BLE001 —— 修不了也得留痕，不静默
                        logger.error(
                            "[enroll] explicit media_type=%r repair failed for path=%s"
                            " (stored type=%r): %s",
                            media_type,
                            verified_path,
                            stored_type,
                            error,
                            exc_info=True,
                        )
                        return outcome
                    if repaired:
                        refreshed = self._repo.get(asset_id)
                        if refreshed is not None:
                            return EnrollOutcome.enrolled(refreshed, inserted=False)
                    logger.warning(
                        "[enroll] explicit media_type=%r repair returned no row for"
                        " path=%s (stored type=%r)",
                        media_type,
                        verified_path,
                        stored_type,
                    )
                else:
                    logger.warning(
                        "[enroll] explicit media_type=%r ignored for already-enrolled"
                        " path=%s: row has no usable id",
                        media_type,
                        verified_path,
                    )
            return outcome

        try:
            info = os.stat(real_abs)
        except OSError as error:
            logger.warning("enrollAsset rejected: stat failed: %s (%s)", abs_path, error)
            return EnrollOutcome.rejected(REJECT_STAT_FAILED)
        try:
            quick = _quick_hash(real_abs)
        except OSError as error:
            logger.warning("enrollAsset rejected: quickHash failed: %s (%s)", abs_path, error)
            return EnrollOutcome.rejected(REJECT_HASH_FAILED)

        # 一遍求值、两处使用（`type` 与 `mime_type` 那一格同源）。
        mime = infer_mime_type(real_abs)
        derived_type = file_type_from_mime(mime, verified_path)
        # `media_type` 是**调用方给的桶结论**（P-304 音频拼接，见 `enroll_asset`
        # docstring）：非空字符串才顶掉派生值，空串/None 维持原来的派生值。
        resolved_type = (
            media_type
            if isinstance(media_type, str) and media_type != ""
            else derived_type
        )
        # `created_at` 与 `updated_at` 盖的是**同一个**时刻。取两次时钟会让两个格子
        # 差几毫秒，"入册之后改过没有"就没了准话。
        stamped_ms = self._now_ms()

        asset: dict[str, Any] = {
            "id": self._new_asset_id(),
            "path": verified_path,
            "type": resolved_type,
            # 名字只在**没给**时才回退到 basename——`??`：空串照收。
            "name": os.path.basename(verified_path) if name is None else name,
            # 对应列名 `created_at`（`upsertStmt` 的 `@created_at`）。
            ASSET_FIELD_CREATED_AT: self._now(),
            # 对应列名 `size`。
            ASSET_FIELD_SIZE: info.st_size,
            "quick_hash": quick,
            "metadata": _clean_metadata(metadata) or {},
            # ── 对账族读的那些格子（同一张字段表）──────────
            # `'active'` 是**写进 INSERT 的字面量**（不依赖列默认值兜底）。
            ASSET_FIELD_STATUS: ASSET_STATUS_ACTIVE,
            ASSET_FIELD_MTIME_MS: _mtime_ms(info),
            # 那两句 `Number.isFinite(stat.dev) ? stat.dev : null`：Python 的
            # `os.stat` 恒给整数，所以这一格**永远不为 None**（差异已记录）。
            ASSET_FIELD_DEV_ID: info.st_dev,
            ASSET_FIELD_INODE: info.st_ino,
            ASSET_FIELD_BIRTHTIME_MS: _birthtime_ms(info),
            ASSET_FIELD_MIME_TYPE: mime,
            # `created_at: ts2, updated_at: ts2`——入册那一刻两者同值。
            ASSET_FIELD_UPDATED_AT: stamped_ms,
            ASSET_FIELD_CANDIDATE_ASSET_ID: None,
            ASSET_FIELD_CANDIDATE_PATH: None,
            ASSET_FIELD_SOFT_DELETED_AT: None,
        }
        # ★★ **upsert + 回读在同一个写事务里**（`AssetRepo.ensure_enrolled`）：
        # 插入被忽略 = 这个路径已经有人占着
        # （`INSERT ... ON CONFLICT (path) DO NOTHING` 之后读出来的是**既有那一行**、
        # `inserted:false`）。单写者前提下"被忽略"这条路不可达（同进程有锁、跨进程有
        # UNIQUE）；保留这条分支是因为"被忽略"绝不能静默当成"插进去了"。
        outcome = self._repo.ensure_enrolled(asset)
        if not outcome.inserted:
            return self._reenroll(outcome.row, metadata)
        return EnrollOutcome.enrolled(outcome.row, inserted=True)

    def _reenroll(
        self, row: dict[str, Any], metadata: Mapping[str, Any] | None
    ) -> EnrollOutcome:
        """命中已有行：带元数据就并进去。

        Why 必须有这一格：没有它，重入册时给的元数据会被**静默丢掉**——调用方以为
        存上了，库里是旧的。判据是 `Object.keys(opts.metadata).length > 0`，
        空对象不走合并；`??` 之外这里还有一层真值判。

        落库那一跳走 `_replace_row`（**它今天唯一的调用方**）——这一格就是
        `mergeMetadataTx`：读-改-写一行，改的是**库里那一行**。
        整个读-改-写落在一个写事务里。
        """
        cleaned = _clean_metadata(metadata)
        if not cleaned:
            return EnrollOutcome.enrolled(row, inserted=False)

        existing = row.get("metadata")
        if existing is None:
            merged: dict[str, Any] = {}
        elif isinstance(existing, Mapping):
            merged = dict(existing)
        else:
            # 读不成对象：把**原始 blob 原样**留在一个带时间戳的键下，而不是
            # 直接覆盖掉——作为证据的可能要留着。手工改坏的行
            # 才会走到这里（我们自己只写对象）。
            corrupt_key = f"{CORRUPT_METADATA_KEY_PREFIX}{self._now()}"
            logger.warning("asset row %s metadata is not an object; keeping it under %s",
                           row.get("id"), corrupt_key)
            merged = {corrupt_key: existing}
        # 浅合并（`Object.assign` 的形状）：同名键被覆盖、别的键留着。
        merged.update(cleaned)
        # 一个写事务里读-改-写（`_replace_row`）——`merged` 只是"要写成什么样"，
        # 落库失败会当场抛，**库里那一行不会半途变成新的**（事务回滚）。
        self._replace_row(row.get("id"), {"metadata": merged})
        # ★ 回读而不是回算：库会给缺列套默认值、`type` 住在 `metadata.__type` 里
        # （R4 / R13），所以"调用方拿到的行"必须与"库里那一行"逐格同源。
        # 这一跳读不到时**退回落库前的行 + 合并后的元数据**（不可能发生：刚在同一个
        # 事务里写过它；真发生了也不许静默交一份错行出去——那条由 `_replace_row`
        # 的返回值钉住，见下）。
        stored = self._repo.get(row.get("id"))
        if stored is None:
            return EnrollOutcome.enrolled({**row, "metadata": merged}, inserted=False)
        return EnrollOutcome.enrolled(stored, inserted=False)

    # ── 写口：一个 `UPDATE` 语句一格的等价物 ──────────────────────
    #
    # 那一组绑好的 SQL 语句一共**九条**，落库即时可见。
    # 这里每一格 = **一条 SQL**（`AssetRepo` 里对应的 UPDATE，各自在
    # 一个写事务里）；没有"改内存 + 整份重写"那一段。**八个公开写口**
    # 各走各的 UPDATE 语句——**为什么不共用一个通用口**：八条语句形状不同
    # （`mark_active` 还有两支），压回"读一行、并 changes"会把逐口测过的
    # 事务边界与 SQL 形状作废（判据集与错误类型学
    # 都挂在那八条上）。
    # ⚠️ **第九条 `clear_candidate_refs`** 只被候选合并流调用；
    # 加上跨删改的复合口 `merge_missing_with_candidate`（那一串语句在
    # `merge_missing_impl` 的一个 `db.transaction` 里，含 `asset_dependencies` 两条边改写），
    # 本类今天一共 **10 条写口**（8 个常用口 + 新 2 条；其中 2 条是复合/清引用口；单语句九条另计）。
    # ★★ **候选合并流的次序**：`merge_missing_with_candidate` 在同一个
    # `db.transaction` 里先改 `asset_dependencies` 的两条边（出边与入边都改指
    # survivor），再按需写 `metadata`、跑第九条 `clear_candidate_refs` 清两列候选指针，
    # 最后才删候选行。次序不能换：候选行一删，引擎的 `ON DELETE CASCADE` /
    # `ON DELETE SET NULL` 会先清掉边，两条 UPDATE 就再也找不到该改的行。
    #
    # 返回**真值**：这些方法是 `run(...).changes > 0` 的形状，
    # 调用方（如相位代码）据返回值决定是否 continue。行不存在 → 假、
    # 不抛（SQLite 的 `UPDATE ... WHERE id = ?` 对不存在的 id 就是 0 行受影响）。

    def _replace_row(self, asset_id: Any, changes: Mapping[str, Any]) -> bool:
        """**一个写事务里读-改-写一行**；行不存在回假。

        ★★ **保留，且换义**——它没有那两个手抛，
        语义是"读-改-写 + **撞约束时让引擎抛**"：

        - 早前：`assets.path is NOT NULL`与
          `UNIQUE constraint failed: assets.path=…`是**Python 手抛**的
          ——注释自己写着"这一格是 SQLite 抛"。
        - 今天：**两条手抛都撤掉**，交给引擎的 `NOT NULL` / `UNIQUE` 约束
          （"缺的第 5 样：引擎级约束"就落在这里）。
        - **改身份仍然不许**：`AssetRepo.commit_changes` 会以 `ValueError` 拒掉
          "行不在册 / 改了 `path`"——错误类型保持原约定，所以这一格照旧。

        Why 撞路径的处置在这里是"抛"（而不是像 `move_row_to_path` 那样 `path-taken`
        回假）：那边是**改名**路由的一格，文件已经改名成功、为一次存储侧失败把 201
        变成 500 不划算（`AssetHandler.handle_rename` 的 Why 写得很长）；这边是
        **对账的相位体**，撞 UNIQUE 就是抛——异常顺着 `runReconcileImpl` 的 `try`
        出去、由 `finally` 放锁，整轮对账就此中断。两种处置各自对应各自的调用面，
        不许互相借（"逐口约定，不许统一"）。

        **今天唯一的调用方是 `_reenroll`**（元数据合并那一格 = `mergeMetadataTx`，
        ）：那正是"读一行 → 改一格 → 写回"的形状。
        """
        with self._repo.write_transaction():
            if not isinstance(asset_id, str):
                return False
            current = self._repo.get(asset_id)
            if current is None:
                return False
            updated = {**current, **dict(changes)}
            # ★【一处已知缺口】行的身份形状在这一层守（`None` 除外，那一格归引擎）：
            # 本层手工校验这两行；引擎只拦 `NULL`
            # ⇒ 空串/非字符串会**静默落库**。见 `_assert_row_path_is_usable`。
            self._assert_row_path_is_usable(updated.get("path"))
            # `commit_changes` 里那句 `_columns_from_row` 会把行契约写回那 17 列；
            # 身份（id / path）由它自己校验，改了就抛 ValueError（错误类型保持原约定）。
            # 名册那一半**原样传当前值**（读-改-写都在同一个写事务里，不存在交错）。
            self._repo.commit_changes((updated,), self._repo.canvas_tags())
            return True

    def mark_soft_deleted(self, posix_relative_path: Any, deleted_at_ms: int) -> bool:
        """按路径打软删标记。（`markSoftDeleted`）

        SQL：`UPDATE assets SET soft_deleted_at = ? WHERE path = ?`。

        ★ **不碰 `updated_at`**：那句 SET 只有一列。软删不是"这行变过"，而且撤销
        窗口那一族要看的是**删的时点**（`soft_deleted_at`）——顺手改 `updated_at` 会让
        "多久没动过"这个信号被一次删除刷掉。

        Why 按路径而不是按 id：调用面（Phase 0 / 资产面板删除）手里只有路径；软删的行
        **仍占着那个路径**，所以它在库里那一行还在（`get_by_path` 只是不吐它）。

        一条 `UPDATE`（`AssetRepo.mark_soft_deleted`），不再"读一行再改内存"。
        """
        return self._repo.mark_soft_deleted(posix_relative_path, deleted_at_ms)

    def mark_missing(self, asset_id: Any, now_ms_value: int) -> bool:
        """把一行翻成 `missing`。（`markMissing`）

        SQL：`UPDATE assets SET status = 'missing', updated_at = ? WHERE id = ?`。

        **身份列原样留着**（path / dev_id / inode / quick_hash / birthtime_ms / mtime_ms
        / size）：下一次对账就是靠这些格子把这个 id 重新绑到搬走的文件上（Tier1.5 的
        inode 表、Phase 4 的候选匹配）。`updated_at` 盖章 = 30 天清理的倒计时起点。
        """
        return self._repo.mark_missing(asset_id, now_ms_value)

    def mark_active(self, asset_id: Any, fields: Mapping[str, Any], now_ms_value: int) -> bool:
        """把一行翻回 `active` 并刷身份列，**总是**清候选。（`markActive`）

        两条支路，判据对齐（`name` / `birthtimeMs` / `quickHash` / `mimeType` 四个键
        任一个非缺失）：

        * **带指纹**（`markActiveFullStmt`）：连 `birthtime_ms` /
          `quick_hash` / `mime_type` / `name` 一起刷——调用方刚把新文件 stat + 哈希 +
          mime 过一遍（手动定位那一族），这几格必须是新文件的；
        * **不带指纹**（`markActiveStmt`）：只刷 `path` / `size` /
          `mtime_ms` / `dev_id` / `inode`——调用方只有 stat 信息（Phase 5 的脏行复活
          那一支就走这条）。

        两支最后都跑 `clearCandidateStmt`：行已经不再 missing 了，任何"疑似副本"的
        提示都失去意义。

        两条支路今天落在 `AssetRepo.mark_active`（`MARK_ACTIVE_SQL` /
        `MARK_ACTIVE_FULL_SQL`，两支各一条语句、清候选写在 SET 里），**判据集一字不改**：
        含 `name`、且 `birthtime` 那一格仍是**蛇形** `birthtime_ms`——那是照今天 `Vault`
        的判据抄的（历史格式是驼峰），差别与撤法记录在 `repo.py` 的相关注记。
        ★ ★ **`path` 那一格的错误类型**：`None` 走引擎的
        `sqlite3.IntegrityError`（NOT NULL）——**这是对齐引擎语义的方向**
        （"这一格就是 SQLite 抛"）。
        ⚠️ 但引擎只拦 `NULL`：**空串/非字符串**仍由本层拒（`_assert_row_path_is_usable`，
        与早前一致——那一格没有专门约定，见 `_assert_row_path_is_usable` 的说明）。
        """
        self._assert_row_path_is_usable(fields.get("path"))
        return self._repo.mark_active(asset_id, fields, now_ms_value)

    def rebind_to_orphan(self, asset_id: Any, fields: Mapping[str, Any], now_ms_value: int) -> bool:
        """把一行重绑到刚在盘上发现的孤儿路径上。（`rebindToOrphan`）

        与 `mark_active` 同一对支路，两处差别对齐：

        * 判据少一个键（`birthtimeMs` / `quickHash` / `mimeType` 任一个非缺失——
          **不含 `name`**）：只有 stat 信息的调用方也会带 name
          （phase2 一定带），所以 name 不能当"刷过指纹"的信号；
        * 轻路径要**单独补一条 `UPDATE assets SET name = ?, updated_at = ?`**
          ——名字是新的（路径换了），指纹是旧的。

        两支同样都清候选。

        落在 `AssetRepo.rebind_to_orphan`（两条 SQL 各把三段合成一条；
        `name` **无条件在 SET 里**，与 `mark_active` 的差别对齐）。判据集的蛇形
        `birthtime` 与 `mark_active` 同源。
        ⚠️ 同 `mark_active`：**空串/非字符串的 `path` 仍由本层拒**（那一格没有专门约定，
        见 `_assert_row_path_is_usable` 的说明；`None` 归引擎）。
        """
        self._assert_row_path_is_usable(fields.get("path"))
        return self._repo.rebind_to_orphan(asset_id, fields, now_ms_value)

    def set_candidate(
        self, missing_id: Any, candidate_id: Any, candidate_path: Any, now_ms_value: int
    ) -> bool:
        """给 missing 行挂上候选。（`setCandidate`）

        SQL：`UPDATE assets SET candidate_asset_id = ?, candidate_path = ?, updated_at = ?
        WHERE id = ?`。渲染端拿 `AssetInfo.candidate` 给用户看
        那条"要不要合并"的提示。
        """
        return self._repo.set_candidate(missing_id, candidate_id, candidate_path, now_ms_value)

    def clear_candidate(self, missing_id: Any, now_ms_value: int) -> bool:
        """摘掉候选。（`clearCandidate`）

        SQL：`UPDATE assets SET candidate_asset_id = NULL, candidate_path = NULL,
        updated_at = ? WHERE id = ?`。Phase 4 用它撤掉一条
        已经不再成立的候选（原来挂着、这一轮找不到匹配了）。
        """
        return self._repo.clear_candidate(missing_id, now_ms_value)

    def clear_candidate_refs(self, candidate_id: Any, now_ms_value: int) -> bool:
        """把**指着这个候选**的行一次清干净。（`clearCandidateRefs`）

        SQL：`UPDATE assets SET candidate_asset_id = NULL, candidate_path = NULL,
        updated_at = ? WHERE candidate_asset_id = ?`（`clearCandidateRefsStmt`）。**第九条语句**；唯一的调用点在候选合并流里
        它排在删候选行**之前**——见 `merge_missing_with_candidate`。

        ★ 今天它**不是**唯一入口：合并那一口在自己的事务里也会调它（同一个动作、
        同一个时刻）。单独留着这一口是因为它是一条独立的语句、账上也曾按"缺这一条"
        记，删掉它那条账就再也对不上了。
        """
        return self._repo.clear_candidate_refs(candidate_id, now_ms_value)

    def merge_missing_with_candidate(
        self,
        missing_id: Any,
        candidate: Mapping[str, Any],
        merged_metadata: Any,
        merged_type: Any,
        now_ms_value: int,
    ) -> bool:
        """**候选合并：一个写事务罩那一串语句**。（`mergeMissingImpl` 的 `db.transaction`，
        ）

        次序与逐条对应写在 `AssetRepo.merge_missing_with_candidate` 的 docstring 里
        （那一份是权威，别在这儿重抄）。给调用方的两条：

        - `candidate` 是**行形状**的候选行（`get` 的产物）；`merged_metadata` /
          `merged_type` 是调用方算好的合并结果（行形状的 `metadata`＋行上的 `type`）；
        - **业务前置校验不在这儿**：missing 行在不在、是不是 `missing` 态、候选是不是
          `active`，都由调用方在进事务**之前**判（就是这个次序）。
        """
        return self._repo.merge_missing_with_candidate(
            missing_id, candidate, merged_metadata, merged_type, now_ms_value
        )

    def update_fingerprint(
        self, asset_id: Any, fields: Mapping[str, Any], now_ms_value: int
    ) -> bool:
        """一格原子刷 `size` + `mtime_ms` + `quick_hash`。（`updateFingerprint`）

        SQL：`UPDATE assets SET size = ?, mtime_ms = ?, quick_hash = ?, updated_at = ?
        WHERE id = ?`。

        Why 三格必须一起（四条理由，最短那条）：文件真变了之后只刷
        `size`+`mtime_ms` 而留着旧 `quick_hash`，下一轮 `classify` 会把这一行判成
        `unchanged`（大小/时间/ino 全对得上），于是 Phase 5 永远不再给它重算指纹——
        那个陈旧的 `quick_hash` 会一直活着，而 Phase 4 的候选匹配正是拿它当键。
        """
        return self._repo.update_fingerprint(asset_id, fields, now_ms_value)

    def touch_modified(self, asset_id: Any, size: Any, mtime_ms_value: Any) -> bool:
        """刷 `size` + `mtime_ms`（哈希留给对账）。（`touchModified`）

        SQL：`UPDATE assets SET size = ?, mtime_ms = ?, updated_at = ? WHERE id = ?`。

        ★ `updated_at` 盖的是**墙上钟**（这一格自己取 `Date.now()` 的对应值，不像同族那样收
        `nowMs` 参数）——调用方给不了时刻，这一格就是"此刻"。`mtime_ms` 参数**不再
        取整**（`touchModified` 直接落调用方算好的值）。
        时钟由**本口**取（`self._now_ms()`）再传给 `AssetRepo.touch_modified`
        ——`repo.py` 的记录差异 R3：把时钟收成参数是
        为了**让本口那个可注入的 `now_ms` 缝继续有效**（不这么办，测试注入的时钟就死了）。
        """
        return self._repo.touch_modified(asset_id, size, mtime_ms_value, self._now_ms())

    # ── 复合写口：文件写族那三件（整段动作一次落库）──────────────────
    #
    # 这三件以**复合写口**落在本类（`file_ops.py` 侧留 `_vault_fork` /
    # `_vault_delete_by_path` 两个薄适配），经本类的私有口操作同一个实例。
    # 复合动作整段落在 `_index_lock` 里：从文件名确定到行落库中途不放锁；
    # 否则一次**已经回报成功**的入册可能被并发的复合写覆盖。
    # 这是"整段动作一次落库"的边界，不是把文件 I/O 搬进事务。
    #
    # 所以这三件收回本类，由这一把锁罩住**整段**。
    # ★ 落库的"整段"由 `AssetRepo` 各自的写事务罩住（`BEGIN IMMEDIATE`）：
    # 快照与赋回两步不存在（零副本），"谁先谁覆盖"由事务串行点接管
    # （跨进程还有库文件的 UNIQUE + `busy_timeout`）。
    #
    # `file_ops` 那边**两个**函数名留着（`_vault_fork` / `_vault_delete_by_path`，路由与 undo 的调用面不变），变成薄适配：**文件侧**
    # 的动作（拷文件 / 撤文件 / 抛哪一族错）与**路由侧**的处置（warn 后回假）在那边，索引侧的复合动作在这里。
    # ★【P7】`_vault_update_path` 不在 `file_ops.py` 里——路径重绑只有本类这一条路。

    def insert_row_and_persist(self, asset: dict[str, Any]) -> bool:
        """插一行进索引；路径已被占就回假、什么都不改。（`AssetStore.fork`）

        对应 `insertRecord` 那一格：**行没插进去**（路径已被占）回假，调用方自己
        判"是不是要回既有行"（那条支路用的是软删过滤后的查法）。

        `AssetRepo.insert_row_and_persist`：`INSERT`（主键 / 唯一冲突 → `False`，
        不抛），**失败什么都不改**由事务回滚保证——早前那两句 `pop`（"行根本没进库"
        的保证）随之退休：没有副本可 `pop`，而事务里的失败本来就不落库。
        ⚠️ 与 `INSERT OR IGNORE` 有一处**字面不同**：它连 `NOT NULL`
        违例一起忽略（回 `False`），本仓让它抛（一处有意的差异；错误类型按约定方向）。
        ⚠️ **行上的 `path` 先过身份闸**（`_assert_row_path_is_usable`）：早前 `_insert_row`
        没有这一格，一条 `path=""` 的行会先落进内存、**下一次读盘整库拒载**（"no usable
        path"）；今天空串/非字符串当场拒（`ValueError`），`None` 仍归引擎的 NOT NULL
        （错误类型按约定）。见 `_assert_row_path_is_usable` 的说明。
        """
        self._assert_row_path_is_usable(asset.get("path") if isinstance(asset, Mapping) else asset)
        return self._repo.insert_row_and_persist(asset)

    def move_row_to_path(self, old_rel_path: str, new_rel_path: str) -> RowMoveOutcome:
        """改名/搬移之后把那一行重绑到新路径。（`VaultRepo.updatePath`）

        四步完全照 `handleVaultRename`：按**旧路径**定位 → 没有
        这一行静默返回 → 新路径被**别人**占着回 `path-taken` → 否则按 **id** 换
        `path` + `name`。`name` 取**新路径的 basename**（`path28.basename(newRelPath)`），
        不是调用方给的新名字——撞名加号之后两者会不同（同一条判据）。

        `AssetRepo.move_row_to_path`：定位、撞名判定与 UPDATE **都在同一个
        写事务里**（查与改同拍），并且兜一道 UNIQUE——判定与 UPDATE 之间真有别人插进来，
        `IntegrityError` 也翻成 `path-taken`（逐口约定：**这条路的撞车
        `warn + 回假`、对账相位体那条才抛，两种处置不许统一**）。
        两个判别联合**完全段映射**（`repo.RowMoveOutcome` → 本模块的 `RowMoveOutcome`，
        `kind`/`row` 同形），返回的仍是**本模块那个类型**（调用方 `isinstance` 不受影响）。
        ⚠️【记录差异 R1】这条 SQL 的 SET 里有 `updated_at`，本仓（照当下的 `Vault`）
        **不盖它**——换的是存储，不是语义。
        ⚠️ **`new_rel_path` 先过身份闸**（空串/非字符串拒）：早前这一路**没有**这一格
        （它不走 `_replace_row`），所以这是**一处收紧**——理由与 `insert_row_and_persist`
        同源：一条 `path=""` 的行不是身份。见 `_assert_row_path_is_usable` 的说明。
        """
        self._assert_row_path_is_usable(new_rel_path)
        outcome = self._repo.move_row_to_path(old_rel_path, new_rel_path)
        if outcome.kind == "moved":
            return RowMoveOutcome.moved(outcome.row or {})
        if outcome.kind == "path-taken":
            return RowMoveOutcome.path_taken()
        return RowMoveOutcome.no_such_row()

    def delete_row_by_path(self, rel_path: str) -> bool:
        """按路径硬删一行；没有这一行回假。（`deleteByPath`）

        一条 `DELETE ... WHERE path = ?`（`AssetRepo.delete_row_by_path`），
        返回 `rowcount > 0`。失败由事务回滚兜住——不再有"内存里没了而盘上还在"这种
        半截状态可修（零副本），早前那两句撤回随之退休。
        ★ 软删的行**也删**（那句注释）。
        """
        return self._repo.delete_row_by_path(rel_path)

    # ── 索引的读与写（只剩"库可用性"探针这一格）────────────────────

    def _ensure_loaded(self) -> None:
        """**库可用性检查**。读不出来一律抛，不退化成空表。

        Why 懒而不是在 `__init__` 里：实例化的地方（`Canvas.__init__`）不该在
        构造期做重活；开库（pragma + 迁移）本身在 `VaultStore.__init__` 里已经做了，
        这一格只是"真要用的时候确认它读得动"。

        Why 加载失败不退化成空表：空表的意思就是"这个工作区一份资产都没有"，
        下一次写入会把那份状态当成事实。读不出来与本来就没有是两件事，
        `VaultUnreadableError` 就是这条分界线。

        今天这个口只剩**一个**调用方（`enroll_asset` 的
        `REJECT_VAULT_INIT_FAILED` 那一格）——**没有副本要装填了**，所以
        "读盘与赋值之间"那个窗口**在结构上不存在了**（**`tests/canvas/test_vault_write_lock.py` 的 `test_并发首读_不许把并发入册的行换掉`**
        当年打桩在 `_read_index` 上制造它，本包给的结论就是这一条：窗口没了，
        那条用例要测那个形状已不可能（窗口不存在），**已改写为真并发**）。
        读口不再调它（每条读自己就是一条 SELECT，多一次探测只是白花一次往返）。
        """
        with self._index_lock:
            if self._loaded:
                return
            self._read_index()
            self._loaded = True

    def _read_index(self) -> None:
        """**加载**：从库读一次，**读不出来就抛 `VaultUnreadableError`**。

        ★ **退休，改义为"加载"**：它读的不是整份 `vault.json`，
        而是库；库的 schema 由引擎守
        （NOT NULL / UNIQUE / 类型都是列上的事实），"逐行校验"那一半**退休**，
        留下来的那半是**语义**：这一格是"库读不出来 ≠ 库是空的"的落点。

        Why 用 `count_active()` 当探针：它真的读 `assets` 表（不是 `SELECT 1`），
        而且**不碰行映射**——行的读口在遇到坏的 `created_at` 时会硬抛（记录差异 R15），
        那是"行坏了"，与"库读不出来"是两件事，不该在这一格里混淆。

        ⚠️ **它不再返回任何东西**：没有副本要交出去（零副本那条）。签名从
        "读盘 → 五元组"缩成"读一次 → `None`"——它一直是私有口，调用面只有
        `_ensure_loaded` 与（早前）那几条打桩的测试。
        """
        try:
            self._repo.count_active()
        except sqlite3.Error as error:
            raise VaultUnreadableError(
                f"资产库不可读：{self._store.index_path}：{error}"
            ) from error

    # ── 复合写口：整块「读 → 改 → 写回」在同一个临界区（D-02 跨口收口）────
    #
    # Why 这一组口存在：`text_versions` / `project_asset_anchors` 那一对读口与
    # `set_text_versions` / `set_project_asset_anchors` 那一对写口各自原子，但
    # **两次调用之间锁是放开的**（`rows()` 返回即放 `write_lock`，`replace_all()`
    # 才重新拿锁做整块替换）——两个调用方"读整块 → 改 → 写回整块"交错时，后写者
    # 拿的是自己读到的旧块，先写者那一行被整块抹掉（D-02 跑过：两发都成功返回、
    # 末态只剩一行）。把读、改、写圈进**同一个**临界区，两个并发写者的修改就
    # **都**保留。这是两条路里的「复合写口」那条
    # （读写整段圈在同一个事务里，见下）。
    #
    # Why 整段（含读）圈在 `store.write_transaction()` 里、而不是只拿
    # `write_lock`：与本类既有复合口（`_replace_row` / `move_row_to_path` /
    # `merge_missing_with_candidate`）同一条判据——查与改同拍，一个事务里完成。
    # `BEGIN IMMEDIATE` 先于 SELECT 就位 ⇒ 进程外写者只能等到 COMMIT
    # （`busy_timeout=5000` 兜底，见 `vault_store/store.py` 的 `PRAGMA_STATEMENTS`）；
    # 进程内由 RLock 罩住整段（`rows()` / `replace_all()` 内部的取锁都可重入，
    # 不会自锁）。
    #
    # ⚠️ mutator 的代价契约：回调跑多久，锁就攥多久 ⇒ **只许做内存里的快动作**
    # （加一行、改一格、清空）；重 I/O（读文件 / 哈希 / 压缩）留在口外——
    # `text_versions.py` 的 `save` 已是这个拆法（快照在锁外、行表在内）。
    #
    # Why 不改"写口按行 upsert"来免掉整块替换：表上有唯一部分索引
    # `idx_tdv_one_initial`（迁移 `0009`），"基线换人"在中途会撞它（见
    # `vault_store/text_versions_repo.py` 模块 docstring 第 2 条）；整块替换是
    # 这两个域的既定契约，改它动的是契约、不是本口。
    #
    # Why 这一组排在本类**末尾**而不是紧挨着那两对读写口：本类有大量 docstring
    # 位置按行号指向它（`vault_store/repo.py` 的记录表、`asset_handlers.py` 等），
    # 插在中间会把下方所有行号整体下移，牵连无关文件的位置修理；排在末尾
    # 只增不挪，本 diff 就只落 `vault.py` 一个文件。
    def mutate_text_versions(
        self, mutate: Callable[[dict[str, dict[str, Any]]], Any]
    ) -> None:
        """整块「读 → 改 → 写回」一个临界区：`{id: 行}`，与 `text_versions()` 同形状。

        `mutate` **就地**改传给它的整块（返回值忽略），本口随后把整块落库。
        两个并发写者各调一次本口 ⇒ 两笔修改都保留（各自整段串行），不会再
        "后写者用旧快照盖掉先写者"（D-02 跨口）。失败整段回滚：库里要么是
        mutator 之前的块、要么是之后的块，没有中间态。
        """
        self._mutate_block(self._text_versions_repo, mutate, domain="text_versions")

    def mutate_project_asset_anchors(
        self, mutate: Callable[[dict[str, dict[str, Any]]], Any]
    ) -> None:
        """整块「读 → 改 → 写回」一个临界区：`{anchorRelPath: 行}`，与
        `project_asset_anchors()` 同形状。契约与 `mutate_text_versions` 逐条相同。
        """
        self._mutate_block(self._anchors_repo, mutate, domain="project_asset_anchors")

    def _mutate_block(
        self,
        repo: TextVersionRepo | ProjectAnchorRepo,
        mutate: Callable[[dict[str, dict[str, Any]]], Any],
        *,
        domain: str,
    ) -> None:
        """两个复合写口的共用实现：读整块 → 回调改 → 写回整块，一个写事务罩整段。

        Why 共用一份实现：两个域同形（`rows()` / `replace_all()` 同名同语义，差的
        是各自的表与行契约），拆成两份就是两处会漂的"读-改-写"逻辑
        （工程规范 #4 DRY）；而**不许**在 `vault_store` 里抽共用的原因是包边界
        （两个域子仓库是文件不相交的平行切片，见 `vault_store/text_versions_repo.py`
        模块 docstring 末条）——这一层（`Vault`）抽才不破那条边界。

        Why 先校验 mutator 再开事务：`write_transaction` 要发 `BEGIN IMMEDIATE`，
        一个不可调用的入参是调用方写错、与库无关——挡在事务外少一次无谓的
        BEGIN/ROLLBACK，也把错误类型留成清楚的 `TypeError`。
        """
        if not callable(mutate):
            raise TypeError(
                f"{domain} mutator must be callable, got {type(mutate).__name__}"
            )
        with self._store.write_transaction():
            block = repo.rows()
            mutate(block)
            repo.replace_all(block)


__all__ = [
    "DEFAULT_ENROLL_RETRY_ATTEMPTS",
    "DEFAULT_ENROLL_RETRY_SLEEP_MS",
    "DEFAULT_TEXT_ASSET_NAME",
    "ENROLL_THREW_PREFIX",
    "EnrollOutcome",
    "OCTET_STREAM",
    "REJECT_FILE_NOT_FOUND",
    "REJECT_HASH_FAILED",
    "REJECT_NOT_ABSOLUTE_PATH",
    "REJECT_OUTSIDE_WORKSPACE",
    "REJECT_REALPATH_FAILED",
    "REJECT_STAT_FAILED",
    "REJECT_SYMLINK_CROSS_WORKSPACE",
    "REJECT_VAULT_INIT_FAILED",
    "RowMoveOutcome",
    "TAG_IDS_METADATA_KEY",
    "TEXT_ASSET_TYPE",
    "VAULT_CANVAS_TAGS_KEY",
    "VAULT_FILE_NAME",
    "VAULT_FILE_VERSION",
    "VAULT_TEXT_VERSIONS_KEY",
    "Vault",
    "VaultSnapshot",
    "VaultUnreadableError",
    "detect_file_type",
    "ensure_md_name",
    "file_type_from_mime",
    "infer_mime_type",
    "metadata_tag_ids",
    "parse_metadata",
]