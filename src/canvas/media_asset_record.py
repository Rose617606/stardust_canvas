r"""媒体固化产物的记录口：vault 资产行 ＋ `asset_dependencies` ＋ 画布节点与推导边。

本文件是**三条固化路由共用**的那一层（拼接／嵌音／抽音），三层，
次序承重：

```
① 入册一行（vault assets）      ← 被拒 ⇒ **抛**，但整段由 `record()` 兜住
② 依赖行（asset_dependencies）  ← 失败**不抛**，折成 depErrors 逐条 logger.error
③ 画布（新节点 ＋ derivation 边）← 同一段；source_node_id / replace_node_id 两格
```

★ 整段包在 try/catch 里、**失败只 warn** ⇒ **记录失败不影响 HTTP**：
产物已在盘上、响应照 201，库里/画布上可能没记录。
这是本文件的对外契约：记录是记账那一半，响应码不由这里决定。

## 本文件是全仓 `asset_dependencies` 的**首个写入者**

表结构来自 `src/canvas/vault_store/migrations/0001_init.sql`，但全仓**之前没有写入者**
（`vault_store/migrate.py`、`src/canvas/vault.py` 的 `Vault` 的「行形状」都写着"表就位 / 不接线"）。
四件事本文件要自己扛：

1. **`asset_role_defs` 是空表**：`role TEXT NOT NULL REFERENCES asset_role_defs(role)`
   而开库就 `PRAGMA foreign_keys = ON`（`vault_store/store.py` 的 `PRAGMA_STATEMENTS`）——
   不先播种角色行，第一行依赖就撞 FK。播种语句是
   `INSERT OR IGNORE INTO asset_role_defs (role, display_name, description,
   deprecated, created_at) VALUES (?, ?, ?, 0, ?)`，按角色枚举逐个补齐；
   枚举外的角色一律报错（见 `_ensure_role_defs`）。
   ★ 本文件**只播种用到的两个角色**（`source` / `audio_track`），不播全集。
2. **`input_index` 全仓零命中**：按 schema 的语义填（0 起、数组下标；NULL = 与顺序无关）。
3. **父行解析**：**先当 id 查、再当路径查**；
   查不到 ⇒ `parent_id` 留 NULL、`metadata.parent_path` 记下来（悬空边留痕）；
   自引用抛 `DependencyWriteError`。
4. **写口**：语句走 `VaultStore._connection`——那是接缝约定的**唯一允许入口**
   （`tests/canvas/test_vault_store_handle_gate.py` 的"诚实的边界"那段），并且整段圈在
   `store.write_transaction()` 里（锁 ＋ `BEGIN IMMEDIATE`）。★ 已记录：更合适的落点是
   `vault_store/` 里再开一个域子仓库（`dependencies_repo.py`），但那超出本文件允许改动的
   文件范围；本文件按"首个写入者"扛下来。

## 落点：`generate_output_path` 的路径口径

扩展名由 `file_type` 查 `EXT_MAP`（`video` → `.mp4`、`audio` → `.mp3` …），
也可由调用方用扩展名覆盖值改写；目录默认在 `<工作区根>/output_files/media_edit/`，
所有产物按生产者分目录（如 yt-dlp 一族的 `output_files/yt_dlp/`）。

`generate_output_path` 的签名带两个可选参数（扩展名覆盖值、目录），
调用方按需传入；两者的**默认值不变**，既有四条调用方零改动。
扩展名覆盖值只接受整串匹配 `.[a-z0-9]+` 的形态，否则当没给。

- **目录**：`<工作区根>/output_files/media_edit/`——`output_files/<生产者>/` 是本仓
  既有形状（ComfyUI 那条是 `output_files/comfyui/<promptId>/<digest>/`），
  **按调用方分目录**（`generate_output_path(subdir=…)`，默认值仍＝本族那一个）：
  yt-dlp 入册尾段写 `output_files/yt_dlp/`；
- **命名**：清洗后截到 60 字符上限；
  用 `wx` 独占占位做唯一化，撞了 `_1`/`_2`…；
- **没给可用名 ⇒ 随机 12 位**：规范 UUID 串**带连字符**（`8-4-4-4-12`），
  切前 12 位 ⇒ 8 位十六进制 ＋ `-` ＋ 3 位。

## 一处**没做**：`reference_images` 不写

`reference_images` 那一格不写：它按**资产 id 数组**消费（画布引用 URI /
项目资产锚点物化 / 媒体解析那几支都折算成 id）。本文件不写这一格——硬写相对
路径会在一个"存 id"的格里放错形状的数据；**血缘那一半已由**
`asset_dependencies` 承担**，这正是本层的职责。宽高时长探测同此：
`Vault.enroll_asset` 没有 width/height/duration 入参可从，不做；
不做不会挡住血缘记录（边已由依赖行落库）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final

from canvas.media_node import (
    build_media_node,
    ensure_derivation_edges,
    primary_node_id,
    to_posix_relative,
)

logger = logging.getLogger(__name__)

__all__: list[str] = [
    "ASSET_ROLE_AUDIO_TRACK",
    "ASSET_ROLE_SOURCE",
    "MEDIA_EDIT_OUTPUT_SUBDIR",
    "MediaAssetRecorder",
    "RecordingOutcome",
    "generate_output_path",
    "insert_dependency_rows",
    "resolve_input_path",
    "sanitize_filename",
    "sanitize_filename_preserving_spaces",
    "to_workspace_relative",
]


# ── 落点（`generate_output_path`，见模块 docstring）────────────────────


# `output_files/<生产者>/`——ComfyUI 那条的同族（`src/engines/comfyui_engine.py` 的 `OUTPUT_TEMPLATE_DIR`）。
MEDIA_EDIT_OUTPUT_SUBDIR: Final = "output_files/media_edit"

# `EXT_MAP` **五值齐备**。`image` / `subtitle` 两格**有调用方**：
# yt-dlp 入册尾段按 `classify_asset` 的 kind 传 `file_type`，
# 同时也传扩展名覆盖值（源文件后缀），两条都会走「有覆盖值」那一支——
# 五值齐备是为 `generate_output_path` 的**回退那一格**（没记录的 file_type
# 落 `.bin`）不留"少两格"的洞。
EXT_MAP: Final[Mapping[str, str]] = {
    "image": ".png",
    "video": ".mp4",
    "audio": ".mp3",
    "subtitle": ".json",
    "srt": ".srt",
}

# 扩展名覆盖值只接受**整串**匹配 `.[a-z0-9]+` 的形态；不合规的当"没给"
# （`fullmatch` 是整串匹配，等价于锚定 `^…$`）。
_EXTENSION_OVERRIDE_RE: Final = re.compile(r"\.[a-z0-9]+")

# 没记录的 file_type ⇒ `.bin`。
DEFAULT_EXTENSION: Final = ".bin"

# 文件名里的随机 id 长度 / 文件名总长上限 / 去重后缀上限。
FILENAME_ID_LENGTH: Final = 12
MAX_FILENAME_LENGTH: Final = 60
MAX_DEDUP_SUFFIX: Final = 1_000

# 文件名危险字符集：路径分隔符、通配符、引号、尖括号、竖线、控制字符。
UNSAFE_FILENAME_CHARS: Final = re.compile(r'[/\\:*?"<>|\0]')
_LINE_BREAKS: Final = re.compile(r"[\r\n\t]+")
_WHITESPACE_RUN: Final = re.compile(r"\s+")
_DASH_RUN: Final = re.compile(r"-{2,}")
_EDGE_DASHES: Final = re.compile(r"^-+|-+$")
_TRAILING_DASHES: Final = re.compile(r"-+$")


# ── 角色（只取用到的两值）────────────────────────────────────────────


ASSET_ROLE_SOURCE: Final = "source"
ASSET_ROLE_AUDIO_TRACK: Final = "audio_track"
# 生成口血缘：首尾帧记 `frame`，其余参考图记 `reference`。
# 两条角色分开记录，不共用兜底口径。
ASSET_ROLE_FRAME: Final = "frame"
ASSET_ROLE_REFERENCE: Final = "reference"

# `ROLE_DEFS` 里这几行的文案与 `vault_store/dependencies_repo.py` 的同名表一致
#（`frame` / `reference` 两格以那边为准）。
ROLE_DEFS: Final[Mapping[str, tuple[str, str]]] = {
    ASSET_ROLE_SOURCE: (
        "Source",
        "Primary derivation input (e.g. the original image in img2img / upscale / remix).",
    ),
    ASSET_ROLE_AUDIO_TRACK: (
        "Audio Track",
        "Audio track input for lip-sync, video soundtrack, or audio analysis.",
    ),
    ASSET_ROLE_FRAME: (
        "Frame",
        "Specific video frame referenced as input.",
    ),
    ASSET_ROLE_REFERENCE: (
        "Reference",
        "Generic / catch-all reference used when a more specific role is unknown "
        "(also the role assigned by the legacy reference_images backfill migration).",
    ),
}


# ── 入册那一份 metadata 的默认字面量 ──────────────────────────────


# 三条固化路由都**不传** metadata ⇒ 三个键都是字面量空串（`prompt` / `model` /
# `description`），`source_tool` 缺席。★ `record(metadata=…)` 可逐键盖
#（yt-dlp 那条传 `model:"yt-dlp"` 一族）——这三格是**不传时的默认值**，
# 不是"永远的值"。
ASSET_PROMPT: Final = ""
ASSET_MODEL: Final = ""
ASSET_DESCRIPTION: Final = ""

# 内部写者：服务端自己落盘时的缺省 `source`。
INTERNAL_WRITE_SOURCE: Final = "internal"

# 入册成功那一格：`EnrollOutcome.kind`（`canvas/vault.py` 的 `EnrollOutcome`）。
ENROLLED_KIND: Final = "enrolled"


class MediaRecordingError(RuntimeError):
    """本文件判定的失败（入册被拒 / 行里没有可用 id / 依赖自引用）。

    ⚠️ 本文件的公开口 `record()` **不把它抛出去**——整段失败只折成 warn。
    它只在"有人直接调内部口"时看得见。
    """


class DependencyWriteError(RuntimeError):
    """依赖行写失败。调用方把错误折成 `depErrors` 日志、**不抛**。"""


# ── 纯函数：命名与落点 ──────────────────────────────────────────────────


def sanitize_filename(name: str) -> str:
    """文件名清洗：去危险字符 → 换行/制表折成空格 → 空白 run 折成 `-` →
    合并连续 `-` → 去首尾 `-` → 截到 60 字符。截断之后**再去一次尾随 `-`**：
    只对截断后的串做——截断可能正好切在 `-` 上，先截再补这一步才能保证
    结果不以 `-` 结尾。

    Why 顺序固定：先删危险字符再折叠空白，避免删字符后新拼出的空白 run 逃过折叠；
    首尾去 `-` 在折叠之后、截断之后各管一次。
    """
    sanitized = UNSAFE_FILENAME_CHARS.sub("", name)
    sanitized = _LINE_BREAKS.sub(" ", sanitized)
    sanitized = _WHITESPACE_RUN.sub("-", sanitized)
    sanitized = _DASH_RUN.sub("-", sanitized)
    sanitized = _EDGE_DASHES.sub("", sanitized)
    if len(sanitized) > MAX_FILENAME_LENGTH:
        sanitized = _TRAILING_DASHES.sub("", sanitized[:MAX_FILENAME_LENGTH])
    return sanitized


def sanitize_filename_preserving_spaces(name: str) -> str:
    """空格保留版文件名清洗：三条连线加工的用户名要**空格保留**。

    与 `sanitize_filename` 的差**只有一处**：不做「空白 run → `-`」的折叠；其余顺序
    照旧（去危险字符 → 换行折空格 → 合并 `-` → 去首尾 `-` → 截 60）。Why 不直接改
    `sanitize_filename`：它是 yt-dlp／生成／音色等共用件，「空白折 `-`」的既有口径
    不能为这三条改掉；只在显式要求保留空格的调用方走本函数。
    """
    sanitized = UNSAFE_FILENAME_CHARS.sub("", name)
    sanitized = _LINE_BREAKS.sub(" ", sanitized)
    sanitized = _DASH_RUN.sub("-", sanitized)
    sanitized = _EDGE_DASHES.sub("", sanitized)
    if len(sanitized) > MAX_FILENAME_LENGTH:
        sanitized = _TRAILING_DASHES.sub("", sanitized[:MAX_FILENAME_LENGTH])
    return sanitized


def _find_unique_path(directory: Path, base_name: str, extension: str) -> Path:
    """`wx` 独占建文件，撞了就 `base_1`、`base_2`…

    Why 用 `open("wx")` 而不是 `exists()` 再拼：`wx` 是**原子占位**——两个并发请求
    同时挑同一个名字时，只有一个人建得出来，另一个撞 `EEXIST` 去试下一个；
    先查再建则两方都可能"看见空位"，后写的静默覆盖先写的产物。

    1000 次都撞（`MAX_DEDUP_SUFFIX`）⇒ 末尾挂随机 12 位；返回**已占位**的路径。
    """
    for index in range(MAX_DEDUP_SUFFIX + 1):
        name = f"{base_name}{extension}" if index == 0 else f"{base_name}_{index}{extension}"
        candidate = directory / name
        try:
            handle = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            continue
        os.close(handle)
        return candidate
    return directory / f"{base_name}_{_random_id()}{extension}"


def _random_id() -> str:
    """随机文件名 id：带连字符的 UUID 串切前 `FILENAME_ID_LENGTH` 位。

    规范 UUID 是 `8-4-4-4-12` 的连字符形态，切前 12 位 ⇒ `xxxxxxxx-xxx`。
    ★ 固定用这个形状（不是 `uuid4().hex[:12]`——那会少一个连字符）：
    两种形状都能当文件名，但文件名进的是**路径**，形状漂了就是两套口径。
    """
    return str(uuid.uuid4())[:FILENAME_ID_LENGTH]


def generate_output_path(
    workspace_dir: str | os.PathLike[str],
    file_type: str,
    filename: Any = None,
    *,
    subdir: str = MEDIA_EDIT_OUTPUT_SUBDIR,
    extension: str | None = None,
    preserve_spaces: bool = False,
) -> Path:
    """把产物落成唯一路径：`<工作区根>/<subdir>/<清洗后的名><扩展名>`。

    两个分支：

    - `filename` 是**真值**（空串 / `None` 都算没给）⇒ `sanitize_filename` 之后
      走唯一化（`base_1`、`base_2`…）；
    - 清洗完是空串、或压根没给 ⇒ **随机 12 位**名（那一支**不做**唯一化——
      随机名本身就是它的唯一化）。

    可选参数（都有默认值，调用方按需传入）：

    - `subdir`＝落点目录（相对工作区根）。默认写 `output_files/media_edit`
      （本仓 `output_files/<生产者>/` 的形状）——yt-dlp 那一族写它的
      `output_files/yt_dlp`；调用方可另给一个相对目录。默认值没动既有四条调用方；
    - `extension`＝扩展名覆盖值：**整串**匹配 `^\\.[a-z0-9]+$` 才生效，否则当没给；
      没给才落到 `EXT_MAP[file_type]`，再缺就 `.bin`；覆盖值须是小写字母数字后缀。
    - `preserve_spaces`：`True` ⇒ 用
      `sanitize_filename_preserving_spaces`（保留用户输入的空格）；默认 `False` 与
      「空白折 `-`」的口径一致（yt-dlp／生成／音色等共用这一口径）。

    ⚠️ `Path(...)/…` 那一跳把分隔符归一到本机口径；回的是**绝对路径**
    （相对路径由调用方另算）。
    """
    directory = Path(workspace_dir) / subdir
    directory.mkdir(parents=True, exist_ok=True)
    safe_override = (
        extension
        if isinstance(extension, str) and _EXTENSION_OVERRIDE_RE.fullmatch(extension)
        else None
    )
    resolved_extension = safe_override or EXT_MAP.get(file_type, DEFAULT_EXTENSION)
    # `preserve_spaces=True`（三条连线加工）：只对这几位调用方保留用户输入里的
    # 空格（其余危险字符仍删），见 `sanitize_filename_preserving_spaces` 的 Why。
    base_name = (
        sanitize_filename_preserving_spaces(filename)
        if preserve_spaces
        else sanitize_filename(filename)
    ) if filename else ""
    if not base_name:
        return directory / f"{_random_id()}{resolved_extension}"
    return _find_unique_path(directory, base_name, resolved_extension)


def to_workspace_relative(
    workspace_dir: str | os.PathLike[str], absolute_path: str | os.PathLike[str]
) -> str:
    """绝对路径 → **POSIX 正斜杠、相对工作区根**。

    单一出处是 `canvas.media_node.to_posix_relative`（vault 的 `path` 列只存 POSIX，
    `WHERE path = ?` 是精确匹配）——本函数只是把"这一跳叫什么"
    摆在本文件里，好让调用方不必知道底下是谁。
    """
    return to_posix_relative(os.fspath(workspace_dir), os.fspath(absolute_path))


def resolve_input_path(
    workspace_dir: str | os.PathLike[str], relative_path: str
) -> str:
    """输入路径 → 绝对路径，越界抛。

    ★ 复用既有公开面 `canvas.asset_center.workspace_path.WorkspacePaths`——
    同一个类、同两句判据、同一句 `Path traversal detected: <rel>`；自己再写一份
    = 两处会各自漂，入口路径的校验只许有一个出处。越界判据：解析后的绝对路径
    必须仍在工作区根之下，否则抛错。
    抛的是 `canvas.asset_center.error_envelope.BadRequestError`（`str(error)` 就是那句
    `Path traversal detected: <rel>`）——路由层按它翻 400。
    """
    from canvas.asset_center.workspace_path import WorkspacePaths

    return WorkspacePaths(os.fspath(workspace_dir)).safe_resolve(relative_path)


# ── 依赖行（本仓首个写入者，见模块 docstring）──────────────────────────


_INSERT_DEPENDENCY_SQL: Final = (
    "INSERT INTO asset_dependencies"
    " (child_id, parent_id, role, input_index, operation, metadata, created_at)"
    " VALUES (?, ?, ?, ?, ?, ?, ?)"
)

# 角色行播种：`INSERT OR IGNORE` 幂等，重复执行不报错。
_UPSERT_ROLE_SQL: Final = (
    "INSERT OR IGNORE INTO asset_role_defs"
    " (role, display_name, description, deprecated, created_at)"
    " VALUES (?, ?, ?, 0, ?)"
)


def _ensure_role_defs(store: Any, roles: Sequence[str], created_at: int) -> None:
    """播种用到的角色行（只播用到的两个值）。

    ★ 这是 FK 的硬前置：`role TEXT NOT NULL REFERENCES asset_role_defs(role)`
    ＋ `PRAGMA foreign_keys = ON`（`vault_store/store.py` 的 `PRAGMA_STATEMENTS`）。没这一步，
    第一行依赖就 `FOREIGN KEY constraint failed`。
    `INSERT OR IGNORE` 是幂等的，重复调用不会报错。
    """
    for role in dict.fromkeys(roles):
        definition = ROLE_DEFS.get(role)
        if definition is None:
            raise DependencyWriteError(f"unknown asset role: {role!r}")
        display_name, description = definition
        store._connection.execute(
            _UPSERT_ROLE_SQL, (role, display_name, description, created_at)
        )


def _find_parent_id(vault: Any, parent_path: str) -> str | None:
    """父行解析：**先当 id 查、再当路径查**。

    调用方给的可能是资产 id，也可能是相对路径；两条都查到才算命中。
    两条都查不到 ⇒ 回 `None`（悬空边，由 `metadata.parent_path` 留痕）。
    """
    by_id = vault.get(parent_path)
    if isinstance(by_id, Mapping) and isinstance(by_id.get("id"), str):
        return by_id["id"]
    by_path = vault.get_by_path(parent_path)
    if isinstance(by_path, Mapping) and isinstance(by_path.get("id"), str):
        return by_path["id"]
    return None


def insert_dependency_rows(
    *,
    store: Any,
    vault: Any,
    child_id: str,
    dependencies: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """把一行行依赖写进 `asset_dependencies`。

    四格行为契约：

    | 格 | 行为 |
    |---|---|
    | 空表 | 直接回 `[]`（不开事务） |
    | 子行不在 | 由入册先于本跳保证（本函数不开子行）＋ FK 兜底 |
    | 自引用 | 抛 `DependencyWriteError`（`依赖自引用被拒绝：…`），由调用方折成 depErrors |
    | 悬空父 | `parent_id` NULL ＋ `metadata.parent_path`（`metadata` 与调用方给的键合并，调用方优先） |

    `input_index`（0 起数组下标）与 `operation` 原样透传；`metadata` 空 ⇒ 写 NULL
    （空 Mapping 与 `None` 同处置）。
    """
    if not dependencies:
        return []
    workspace_dir = os.fspath(vault.workspace_dir)
    created_at = _now_ms()
    inserts: list[dict[str, Any]] = []
    # 一个写事务圈住"播种角色 ＋ 逐行插入"（`store.write_transaction()`：RLock ＋
    # `BEGIN IMMEDIATE`）——半路失败时角色行与依赖行一起回滚。
    with store.write_transaction():
        _ensure_role_defs(store, [dep["role"] for dep in dependencies], created_at)
        for dep in dependencies:
            role = dep["role"]
            parent_path = to_posix_relative(workspace_dir, dep["parent_path"])
            parent_id = _find_parent_id(vault, parent_path)
            if parent_id is not None and parent_id == child_id:
                raise DependencyWriteError(
                    "依赖自引用被拒绝：父级 "
                    f'"{dep["parent_path"]}" 解析到子资产 {child_id}'
                )
            metadata = dep.get("metadata")
            metadata = dict(metadata) if isinstance(metadata, Mapping) else None
            if parent_id is None:
                metadata = {"parent_path": parent_path, **(metadata or {})}
            store._connection.execute(
                _INSERT_DEPENDENCY_SQL,
                (
                    child_id,
                    parent_id,
                    role,
                    dep.get("input_index"),
                    dep.get("operation"),
                    json.dumps(metadata, ensure_ascii=False) if metadata else None,
                    created_at,
                ),
            )
            inserts.append(
                {
                    "parent_path": parent_path,
                    "parent_id": parent_id,
                    "role": role,
                    "input_index": dep.get("input_index"),
                }
            )
    return inserts


# ── 记录三件 ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class RecordingOutcome:
    """一次记录的结果。**失败不抛**——`enrolled=False` 对应那句 warn。

    它不回 HTTP：记录是记账那一半，响应码不由这里决定。
    留着是给日志与测试看的：`reason` / `dependency_errors` 说清"哪一层没落"。
    """

    enrolled: bool
    asset_id: str | None = None
    node_id: str | None = None
    dependency_rows: int = 0
    dependency_errors: tuple[str, ...] = ()
    reason: str | None = None


class MediaAssetRecorder:
    """一条已落盘的产物 → 资产行 ＋ 依赖行 ＋ 画布节点与边。

    `vault` / `canvas_service` 是 `Canvas` 上那两个（同一个工作区实例）；
    `store` 是 `Canvas.vault_store`（依赖行那一跳要它）。
    """

    def __init__(self, *, vault: Any, canvas_service: Any, store: Any) -> None:
        self.vault = vault
        self.canvas_service = canvas_service
        self.store = store

    async def record(
        self,
        *,
        relative_path: str,
        source_node_id: Any = None,
        dependencies: Sequence[Mapping[str, Any]] = (),
        replace_node_id: Any = None,
        node_extra_data: Mapping[str, Any] | None = None,
        size_override: Mapping[str, Any] | None = None,
        metadata: Mapping[str, Any] | None = None,
        media_type: str | None = None,
        attach_to_canvas: bool = True,
    ) -> RecordingOutcome:
        """记录一条已落盘的产物：**整段 try/catch，失败只 warn**。

        调用方（三条路由）**不看返回值**——产物在盘上就是成功，记录是记账那一半。

        `metadata` ＝ 入册那一行的**逐件覆盖值**：默认三格（`prompt` / `model` /
        `description`）＋ `time` 是本文件常量（三条既有调用方**都不传** ⇒ 行为一分不动）；
        给了就逐键盖上去；覆盖值只影响 metadata，不改行上的其它列。
        yt-dlp 那条传的是逐件值（`model:"yt-dlp"` /
        `description:"Downloaded from <url>"` / `source_tool` / `session_id` /
        `turn_id`）。

        `media_type`：调用方按**输入桶**给的媒体类型（拼接：全音频 ⇒ `"audio"`）。
        给值时它会顶掉按扩展名推出来的类型，产物节点跟着记录成音频卡——
        `.mp4` 容器不参与判定。不传 ⇒ 与从前相同。

        `node_extra_data` / `size_override`：原地回填一张**已有内容**的卡时，
        `build_media_node` 的 `replace_node_id` 支会**整块替换** `data`、
        并用新资产的尺寸重算 `size`。于是：
        - 旧卡上的生成身份（`model_id` / `prompt` / `params` / 参考素材 id …）会被新
          资产的投影盖掉 ⇒ 调用方用 `node_extra_data` 只把**该留的身份键**带进去；
        - 新资产量不出宽高时 `size` 键会被摘掉 ⇒ 调用方用 `size_override` 保住原尺寸。
        两格都只透传给 `build_media_node`，不参与入册；不传 ⇒ 与从前相同
        （新增节点那一支不受影响）。
        """
        try:
            stamp = _now_iso()
            row = await self._enroll(
                relative_path, stamp, metadata, media_type=media_type
            )
            dep_errors = await self._write_dependencies(row, dependencies)
            # 图层拆分由 add_nodes_and_group 统一建卡组；这里只入册/写依赖时
            # 关掉本挂节点的一跳，避免同一资产被 record 与建组各写一遍。
            node_id = (
                await self._attach(
                    row,
                    source_node_id=source_node_id,
                    replace_node_id=replace_node_id,
                    node_extra_data=node_extra_data,
                    size_override=size_override,
                    stamp=stamp,
                )
                if attach_to_canvas
                else None
            )
        except Exception as error:  # noqa: BLE001 —— 契约是"不抛"
            # 句子保持既有措辞，排障时与调用方日志对得上。
            logger.warning(
                "Failed to record edited asset %s: %s", relative_path, error
            )
            return RecordingOutcome(enrolled=False, reason=str(error))
        return RecordingOutcome(
            enrolled=True,
            asset_id=str(row.get("id")),
            node_id=node_id,
            dependency_rows=len(dependencies) - len(dep_errors),
            dependency_errors=tuple(dep_errors),
        )

    # ── ① 入册 ──────────────────────────────────────────────────────────

    async def _enroll(
        self,
        relative_path: str,
        stamp: str,
        overrides: Mapping[str, Any] | None = None,
        *,
        media_type: str | None = None,
    ) -> dict[str, Any]:
        """入册一行。被拒 ⇒ **抛**。

        `overrides` 逐键盖在四格默认值上——**不是替换**：组装 metadata 时每一格
        先落默认值（缺键才落空串），调用方给多少写多少。
        `media_type` 原样交给 `vault.enroll_asset`（显式媒体类型，见 `record` docstring）。
        """
        absolute = resolve_input_path(self.vault.workspace_dir, relative_path)
        metadata: dict[str, Any] = {
            "prompt": ASSET_PROMPT,
            "model": ASSET_MODEL,
            "description": ASSET_DESCRIPTION,
            "time": stamp,
        }
        if overrides:
            metadata.update(overrides)
        outcome = await asyncio.to_thread(
            self.vault.enroll_asset,
            absolute,
            name=os.path.basename(absolute),
            metadata=metadata,
            media_type=media_type,
        )
        if getattr(outcome, "kind", None) != ENROLLED_KIND or not getattr(
            outcome, "record", None
        ):
            reason = getattr(outcome, "reason", None) or "unknown"
            raise MediaRecordingError(
                f"资产入册失败：{relative_path}（{reason}）"
            )
        return dict(outcome.record)

    # ── ② 依赖行 ────────────────────────────────────────────────────────

    async def _write_dependencies(
        self, row: Mapping[str, Any], dependencies: Sequence[Mapping[str, Any]]
    ) -> list[str]:
        """依赖行：失败**不抛**，折成 `depErrors`。

        三条固化路由的调用方都不看它的返回值做分支——
        所以本文件只把句子带回 outcome，不向上抛。
        """
        if not dependencies:
            return []
        child_id = row.get("id")
        if not isinstance(child_id, str) or not child_id:
            # 没有 id 的资产行当不了 `child_id`（FK 指着 assets(id)）。
            message = f"asset row has no usable id: {row.get('path')!r}"
            logger.error(
                "[ERR_ASSETS_DEP_INSERT] asset_path=%r error=%r",
                row.get("path"),
                message,
            )
            return [message]
        try:
            await asyncio.to_thread(
                insert_dependency_rows,
                store=self.store,
                vault=self.vault,
                child_id=child_id,
                dependencies=dependencies,
            )
        except Exception as error:  # noqa: BLE001 —— 依赖写失败折成 depErrors，不往外抛
            message = str(error)
            # 逐条 error：一条依赖一行，带上 parent_path / role / 同一句错误。
            for dependency in dependencies:
                logger.error(
                    '[ERR_ASSETS_DEP_INSERT] asset_path="%s" parent_path="%s" role="%s" error="%s"',
                    row.get("path"),
                    dependency.get("parent_path"),
                    dependency.get("role"),
                    message,
                )
            return [message] * len(dependencies)
        return []

    # ── ③ 画布 ──────────────────────────────────────────────────────────

    async def _attach(
        self,
        row: Mapping[str, Any],
        *,
        source_node_id: Any,
        replace_node_id: Any,
        node_extra_data: Mapping[str, Any] | None = None,
        size_override: Mapping[str, Any] | None = None,
        stamp: str,
    ) -> str | None:
        """新节点 ＋ 一条 `derivation` 边。

        形状照本仓既有链（`engines/canvas_materializer.py` 的四步）：

        - 该资产在画布上**已有主节点** ⇒ 不重复建，只补一次幂等边
          （`ensure_derivation_edges`，与 `service.create_media_node`
          同一处置）；
        - `replace_node_id` 命中 ⇒ `build_media_node` 自己走**原地填充**那一支，
          整块短路、不加边；`node_extra_data` / `size_override`
          随 `build_media_node` 的两个同名选项下去，用来在"填一张非空卡"时保住
          生成身份与卡面尺寸（见 `record` 的 docstring）；
        - 边上**只写 `time`**：本族 `prompt` / `model` 两格恒为空串，
          落盘又被 `constants.py` 的 `EDGE_DATA_KEEP_KEYS` 剥掉，
          所以不必多写一遍。
        """
        asset_id = row.get("id")
        if not isinstance(asset_id, str) or not asset_id:
            raise MediaRecordingError(
                f"asset row has no usable id for {row.get('path')!r}"
            )
        sources = [source_node_id] if _has_source_node(source_node_id) else []
        canvas = await self.canvas_service.get_canvas()
        existing_node_id = primary_node_id(canvas, asset_id)
        if existing_node_id is not None:
            outcome = ensure_derivation_edges(canvas, sources, existing_node_id, stamp)
            if outcome["addedEdges"]:
                await self._persist(outcome["canvas"])
            return existing_node_id
        built = build_media_node(
            canvas,
            row,
            None,
            sources,
            time=stamp,
            replace_node_id=replace_node_id,
            extra_data=node_extra_data,
            size_override=size_override,
        )
        await self._persist(built["canvas"])
        node = built.get("node")
        node_id = node.get("id") if isinstance(node, Mapping) else None
        return node_id if isinstance(node_id, str) else None

    async def _persist(self, canvas: Any) -> None:
        """落盘：`source="internal"`——服务端自己写，不是渲染端保存。"""
        await self.canvas_service.replace_canvas(
            canvas=canvas, source=INTERNAL_WRITE_SOURCE
        )


# ── 小工具 ──────────────────────────────────────────────────────────────


def _has_source_node(value: Any) -> bool:
    """真值判定（空串等于没给）——与 `media_node` 的 `is_truthy` 同一口径。

    没有源节点与"源节点已被删"是同一种处置：不连边、节点照样落；
    两种情形都走"只建节点、不加 derivation 边"那一支（避免悬空边）。
    """
    if isinstance(value, str):
        return value != ""
    return bool(value)


def _now_ms() -> int:
    """epoch 毫秒（毫秒级 UTC 时间戳；`asset_dependencies.created_at` 这一列就是它）。"""
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def _now_iso() -> str:
    """ISO-8601 UTC 形状：`2026-09-30T12:34:56.789Z`。

    ⚠️ 这是本仓**又一份**同款：
    各处都是下划线私有名、没有公开件可 import。这个值的形状（`Z` ＋ 毫秒）是**协议**
    ——它落在画布文件的边上、也落在资产行的 `metadata.time` 上，
    与那几处必须同形。
    已记录：收口时值得提成一个公开件（`canvas/` 下一个 `js_time.py`）。
    """
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )
