"""资产中心实体包的 ZIP 导入导出服务。

`AssetCenterZipIo` 负责把实体（含附件与封面）导出成 ZIP，以及从 ZIP
导入回实体库：

- 导出：`export_entity`（单实体）、`export_entities_batch`（多实体套外层 ZIP）；
- 导入：`import_entity`（`create-new` / `overwrite` / `copy` 三种 mode），
  内部走 `import_as_new_entity` 或 `overwrite_entity_from_import`；
- 小工具：`to_entity_summary`（409 冲突体里的实体投影）、
  `resolve_unique_entity_name`（重名改名）。

关键语义：

- **ZIP 布局**：`<实体名 sanitize 过>/manifest.json` +
  `<实体名>/attachments/<ord>_<原始文件名 sanitize 过>` + 可选 `<实体名>/cover.png`。
  **`<ord>` 是 0 基**、保留网格序；`manifest.attachments[i].id` 是派生值
  `a-<ord 三位补零>`（不是真附件 id——真 id 在导入时重新生成）。
- **缺盘的 blob 容忍**：记 warn + **仍写进 manifest**，
  只是不往 ZIP 里塞文件——「静默跳过会掩盖损坏」。
- **封面从 `metadata.coverBlobPath` 里摘出去**：
  manifest 写的是 `portableMetadata`（**没有** coverBlobPath 键），
  封面另存 `cover.png` 并在 `manifest.cover` 里记 `{path, byteSize}`。
- **批量导出是"ZIP 套 ZIP"**：外层每个条目都是一个
  **完整的单实体导出**，于是"解开 → 喂给多文件导入选择器"天然可用。
  同名内层条目去重成 `Alice-v1.zip` / `Alice-v1-2.zip`；
  **全被跳过才 400**，个别实体没附件只 warn。
- **导入的三种 mode**：`create-new`（默认，撞 `manifest.id`
  的活动实体 → 409）、`overwrite`（就地替换：旧 blob 进废纸篓 → 单事务里改字段
  + 删旧附件行 + 插新行，`id`/`createdAt` 不动、`updatedAt` 跟着走）、`copy`
  （忽略 `manifest.id`，走 `Echo` → `Echo_2` 的重名改名路）。
  **`manifest.id` 缺席（老导出）时三种 mode 都退化成 `create-new` + 改名**
  ——没有 id 可比。
- **导入的附件是"先写盘、后进库"**：每个附件生成新 UUID 的
  blob 路径、`mkdir -p` + 写文件，再收集成 `attachment_inputs` 交给
  `create_entity`/`insert_attachments`。**没有 content-addressed 去重**。
- **重名后缀封顶 999**：撞到 999 个
  同名不是"改名能解决"的量级了，**抛**（防自动化导入把库灌爆，且不静默加时间戳）。
  ⚠️ 抛错时传的是**裸字符串**——响应体因此是裸字符串，
  信封 code 落 400 的默认 `invalid_request`（`error_envelope.py` 的 `STATUS_TO_DEFAULT_CODE`）。
- **`to_entity_summary` 是给 409 用的投影**：不复用 repo 的
  `row_to_entity_summary`（那条要 list 查询），从已 hydrate 的行直接组装。

**本实现的取舍**：

- **ZIP 引擎用 stdlib `zipfile`**（读写同一套）。条目布局、名字、顺序固定；
  **压缩字节不保证跨实现相同**（没有字节级等价要求）。
- **`ConflictError`（409）在本模块自建**：`error_envelope.py` 是共用件、本包无写权，
  且它的 `STATUS_TO_DEFAULT_CODE` 早就有 `409: "import_entity_conflict"`。
- **`trashService` 缺席时回落 `fs.rm`**（@Optional 注入，缺席是合法状态）。
- **导入文件整份进内存**：`POST import` 的 tmp 文件在路由层读入内存
  后再交给本服务（不在这里做磁盘流式读）。
"""

from __future__ import annotations

import io
import json
import logging
import math
import ntpath
import os
import posixpath
import re
import zipfile
from typing import Any

from canvas.asset_center import repo
from canvas.asset_center.attachment_validator import (
    ATTACHMENT_KINDS,
    ENTITY_TYPES,
    extension_of,
    validate_attachment_format,
)
from canvas.asset_center.bundle import AssetCenterBundle, AssetCenterBundleOps
from canvas.asset_center.error_envelope import (
    AssetCenterHttpError,
    BadRequestError,
    NotFoundError,
)
from canvas.asset_center.helpers import js_path_join
from canvas.asset_center.service import (
    AssetCenter,
    _metadata_for_attachment_replace,
    _transaction,
)
from canvas.asset_center.symlink_dir import _js_errno_code, _rm
from canvas.asset_center.zip_helpers import (
    MANIFEST_FILENAME,
    MANIFEST_VERSION,
    UNDEFINED,
    find_manifest_entry,
    js_member,
    js_pad_start,
    js_string,
    js_to_iso_string,
    parse_manifest_major,
    read_zip_buffer_to_map,
    sanitize_for_filename,
)
from canvas.value_semantics import is_truthy, trim_text

logger = logging.getLogger(__name__)

# 支持的最大 manifest 主版本——预解析一次，判据只写一遍
_SUPPORTED_MAJOR = parse_manifest_major(MANIFEST_VERSION)

# 导入接口 `mode` 查询参数的合法值（`@Query("mode")` 的白名单；缺席时传 None）
IMPORT_MODES: tuple[str, ...] = ("create-new", "overwrite", "copy")
_DEFAULT_IMPORT_MODE = "create-new"
_IMPORT_MODES_JOINED = ", ".join(IMPORT_MODES)

# `manifest.stats.byKind` 的五个键——**字面量元组**，
# 不从 `ATTACHMENT_EXTENSIONS` 推导（两者当前同值、同序）
_MANIFEST_BY_KIND_KEYS: tuple[str, ...] = ("image", "video", "audio", "text", "document")

# 封面在 ZIP 里的固定条目名
_COVER_ENTRY_NAME = "cover.png"

# 重名后缀的封顶：后缀从 2 数到 999
_MAX_NAME_SUFFIX = 1000

# 重名查重时给 repo 的 limit
_NAME_LOOKUP_LIMIT = 200

# 外层 ZIP 内层条目的 `.zip` 后缀替换（重名去重时用）
_ZIP_SUFFIX_RE = re.compile(r"\.zip$")


class ConflictError(AssetCenterHttpError):
    """409 冲突错误（与上游 `ConflictError` 同形）。

    Why 在本模块自建而不放进 `error_envelope.py`：`error_envelope.py` 是多个包共用的件、
    本包无写权；而它的 `STATUS_TO_DEFAULT_CODE` 已经把 409 的默认码备好了
    （`import_entity_conflict`）——本类只是把状态码钉住。
    """

    def __init__(self, response: Any) -> None:
        super().__init__(response, 409)


def _build_zip(members: list[tuple[str, bytes]]) -> bytes:
    """把 `[(条目名, 内容)]` 压成一个 ZIP 字节串。

    用 `zipfile.ZIP_DEFLATED` 压缩；条目顺序 = 追加顺序（调用方传入成员的顺序）。
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in members:
            archive.writestr(name, payload)
    return buffer.getvalue()


def _decode_manifest_data(data: bytes) -> str:
    """把 manifest 条目字节按 UTF-8 解码：非法字节换 U+FFFD，**不抛**。"""
    return data.decode("utf-8", errors="replace")


def _is_nan(value: float) -> bool:
    """**只认真 NaN**：仅当值是 float 型 NaN 时为真，不做类型强转。"""
    return isinstance(value, float) and math.isnan(value)


def is_unsupported_manifest_version(raw_version: Any) -> bool:
    """判断 manifest 版本是否不受支持：三支条件，短路次序承重。

    - 版本不是字符串（`typeof version !== "string"`）→ 不支持；
    - 主版本号解析不出数（NaN）→ 不支持；
    - 主版本号大于当前支持的最大版本 → 不支持。

    Why 单独成一函数：三支的次序就是判据——第一支短路掉后面两支，于是
    "非字符串版本"这一格**不会**走到解析函数（解析要按分隔符切分字符串，
    非字符串没有这个方法）。参数是**已取好的成员值**（取成员本身会抛，
    见 `js_member`）。
    """
    if not isinstance(raw_version, str):
        return True
    major = parse_manifest_major(raw_version)
    return _is_nan(major) or major > _SUPPORTED_MAJOR


def _read_bytes(path: str) -> bytes:
    """把磁盘文件整份读进内存，作为 ZIP 条目内容。"""
    with open(path, "rb") as handle:
        return handle.read()


def _js_object_spread(source: Any, extra: dict[str, Any]) -> dict[str, Any]:
    """按 JS 对象展开语义合并 `source` 与 `extra`（后写赢）。

    `manifest.metadata` 是 JSON 解析出来的**任何**值，所以按 JS 的对象展开逐格
    对齐：对象 → 拷键（后写赢）；数组/字符串 → 转成数字键（**键是字符串**，
    JS 对象的键恒为字符串）；`null`/`undefined`/数字/布尔 → 空表。
    """
    spread: dict[str, Any] = {}
    if isinstance(source, dict):
        spread.update(source)
    elif isinstance(source, (list, str)):
        spread.update({str(index): item for index, item in enumerate(source)})
    spread.update(extra)
    return spread


class AssetCenterZipIo:
    """资产中心的 ZIP 导入导出服务。"""

    def __init__(
        self,
        bundle_service: AssetCenterBundleOps,
        asset_center: AssetCenter,
        trash_service: Any = None,
    ) -> None:
        self.bundle_service = bundle_service
        self.asset_center = asset_center
        # trashService 是可选注入（@Optional）；缺席时 overwrite 回落 fs.rm
        self.trash_service = trash_service

    # ── 导出 ──────────────────────────────────────────────────

    def export_entity(self, entity_id: str) -> dict[str, Any]:
        """导出单个实体：返回 `{zipBuffer, filename}`。"""
        bundle = self.bundle_service.get_bundle(require_write=False)
        entity = bundle.ent_repo.get(entity_id) if bundle is not None else None
        if bundle is None or entity is None:
            raise NotFoundError(
                {
                    "code": "entity_not_found",
                    "message": f"实体 {entity_id} 不存在",
                }
            )
        attachments = bundle.att_repo.list_by_entity(entity_id)
        if len(attachments) == 0:
            raise BadRequestError(
                {
                    "code": "export_no_attachments",
                    "message": (
                        f"实体 {entity_id} 没有任何附件，无法导出。"
                        "请先添加附件再试。"
                    ),
                }
            )
        safe_name = sanitize_for_filename(entity["name"])
        root_dir = safe_name
        by_kind = {kind: 0 for kind in _MANIFEST_BY_KIND_KEYS}
        total_size = 0
        manifest_attachments: list[dict[str, Any]] = []
        members: list[tuple[str, bytes]] = []
        for index, attachment in enumerate(attachments):
            if not attachment:
                continue
            # 附件序号：`att.ord ?? i` 语义——`ord` 为 null/undefined 时退回遍历下标
            ord_value = (
                attachment["ord"] if attachment["ord"] is not None else index
            )
            safe_filename = sanitize_for_filename(
                attachment["originalFilename"], "file"
            )
            rel_path_in_zip = f"attachments/{ord_value}_{safe_filename}"
            abs_blob_path = js_path_join(bundle.root_path, attachment["blobPath"])
            if os.path.exists(abs_blob_path):
                members.append(
                    (f"{root_dir}/{rel_path_in_zip}", _read_bytes(abs_blob_path))
                )
                by_kind[attachment["kind"]] = by_kind.get(attachment["kind"], 0) + 1
                total_size += attachment["byteSize"]
            else:
                logger.warning(
                    "exportEntity %s: attachment %s missing on disk at %s; "
                    "recording in manifest but skipping file.",
                    entity_id,
                    attachment["id"],
                    abs_blob_path,
                )
            manifest_attachments.append(
                {
                    "id": f"a-{js_pad_start(ord_value, 3)}",
                    "path": rel_path_in_zip,
                    "originalFilename": attachment["originalFilename"],
                    "kind": attachment["kind"],
                    "byteSize": attachment["byteSize"],
                    "ord": ord_value,
                    "meta": attachment["meta"],
                }
            )
        # 从元数据里摘出 `coverBlobPath`，其余键组成 `portableMetadata`——
        # 元数据是 repo 解析出来的 dict（解析恒回对象），
        # 等价于「去掉 coverBlobPath 这个键」
        metadata = entity["metadata"]
        cover_blob_path = metadata.get("coverBlobPath")
        portable_metadata = {
            key: value for key, value in metadata.items() if key != "coverBlobPath"
        }
        cover_abs_path = (
            self.asset_center.resolve_blob_path(bundle, cover_blob_path)
            if cover_blob_path
            else None
        )
        manifest_cover = None
        if cover_abs_path is not None and os.path.exists(cover_abs_path):
            manifest_cover = {
                "path": _COVER_ENTRY_NAME,
                "byteSize": os.stat(cover_abs_path).st_size,
            }
        if manifest_cover is not None and cover_abs_path is not None:
            members.append(
                (f"{root_dir}/{manifest_cover['path']}", _read_bytes(cover_abs_path))
            )
        manifest: dict[str, Any] = {
            "version": MANIFEST_VERSION,
            "id": entity["id"],
            "name": entity["name"],
            "description": entity["description"],
            "type": entity["type"],
            "createdAt": js_to_iso_string(entity["createdAt"]),
            "updatedAt": js_to_iso_string(entity["updatedAt"]),
            "stats": {
                "assetCount": len(manifest_attachments),
                "totalSize": total_size,
                "byKind": by_kind,
            },
            "metadata": portable_metadata,
        }
        if manifest_cover is not None:
            manifest["cover"] = manifest_cover
        manifest["attachments"] = manifest_attachments
        members.append(
            (
                f"{root_dir}/{MANIFEST_FILENAME}",
                # 两空格缩进、非 ASCII **不转义**（`ensure_ascii=False`）——
                # 文本形状与 `JSON.stringify(manifest, null, 2)` 一致
                json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8"),
            )
        )
        return {"zipBuffer": _build_zip(members), "filename": f"{safe_name}-v1.zip"}

    def export_entities_batch(self, entity_ids: list[str]) -> dict[str, Any]:
        """批量导出：N 个单实体导出各作内层 ZIP，套一个外层 ZIP。"""
        if not entity_ids:
            raise BadRequestError(
                {
                    "code": "invalid_request",
                    "message": "entityIds must be a non-empty array",
                }
            )
        members: list[tuple[str, bytes]] = []
        used_names: set[str] = set()
        included = 0
        for entity_id in entity_ids:
            try:
                single = self.export_entity(entity_id)
            except Exception as error:  # noqa: BLE001 —— 单个实体导出失败只记警告并跳过，继续整批
                logger.warning(
                    "exportEntitiesBatch: skipping %s: %s", entity_id, error
                )
                continue
            inner_name = single["filename"]
            suffix = 2
            # ⚠️ 已知边界：`filename` 若不以 `.zip` 结尾，后缀替换不生效 →
            # 重名循环不会终止。`export_entity` 恒回 `…-v1.zip`，
            # 所以这一格不可达（记录在案；补处理等于给不可达路径加新行为）
            while inner_name in used_names:
                inner_name = _ZIP_SUFFIX_RE.sub(f"-{suffix}.zip", single["filename"])
                suffix += 1
            used_names.add(inner_name)
            members.append((inner_name, single["zipBuffer"]))
            included += 1
        if included == 0:
            raise BadRequestError(
                {
                    "code": "export_no_attachments",
                    "message": (
                        "所选实体都没有可导出的附件。"
                    ),
                }
            )
        return {
            "zipBuffer": _build_zip(members),
            "filename": f"asset-export-{included}.zip",
        }

    # ── 导入 ──────────────────────────────────────────────────

    def import_entity(
        self, zip_buffer: bytes, mode: str | None = None
    ) -> dict[str, Any]:
        """从 ZIP 导入实体：返回 `{entity, warnings}`。

        `mode` 缺席（None）时按 `create-new` 处理——路由层把"没给 query 参数"
        翻成 None 再传进来。
        """
        resolved_mode = _DEFAULT_IMPORT_MODE if mode is None else mode
        bundle = self.bundle_service.get_bundle(require_write=True)
        if bundle is None:
            raise RuntimeError("asset center bundle missing after requireWrite")
        try:
            entries = read_zip_buffer_to_map(zip_buffer)
        except Exception as error:  # noqa: BLE001 —— ZIP 解析的任何异常都翻成 400
            raise BadRequestError(
                {"code": "import_invalid_zip", "message": f"Invalid ZIP: {error}"}
            ) from error
        manifest_entry = find_manifest_entry(entries)
        if manifest_entry is None:
            raise BadRequestError(
                {
                    "code": "import_invalid_zip",
                    "message": (
                        "ZIP 包必须在根目录或唯一子目录下包含 "
                        "manifest.json"
                    ),
                }
            )
        try:
            manifest = json.loads(_decode_manifest_data(manifest_entry["data"]))
        except ValueError as error:
            raise BadRequestError(
                {
                    "code": "import_manifest_invalid",
                    "message": f"Invalid manifest: not valid JSON ({error})",
                }
            ) from error
        raw_version = js_member(manifest, "version")
        if is_unsupported_manifest_version(raw_version):
            raise BadRequestError(
                {
                    "code": "import_version_unsupported",
                    "message": (
                        f"该资产由更新版本的应用导出（清单 "
                        f"v{js_string(raw_version)}），当前版本只支持 "
                        f"v{MANIFEST_VERSION}。请先升级再重试。"
                    ),
                }
            )
        # 走到这里 manifest 必是 dict（非 dict 的 `version` 读不出来、上面那一格
        # 已经 400 了）——所以下面直接用 `.get`
        raw_name = manifest.get("name")
        if not isinstance(raw_name, str) or len(trim_text(raw_name)) == 0:
            raise BadRequestError(
                {
                    "code": "import_manifest_invalid",
                    "message": "Invalid manifest: missing or empty `name`",
                }
            )
        raw_type = manifest.get("type")
        if raw_type not in ENTITY_TYPES:
            raise BadRequestError(
                {
                    "code": "import_manifest_invalid",
                    "message": f"清单中出现了未知的实体类型：{js_string(raw_type)}",
                }
            )
        raw_attachments = manifest.get("attachments")
        if not isinstance(raw_attachments, list):
            raise BadRequestError(
                {
                    "code": "import_manifest_invalid",
                    "message": "Invalid manifest: `attachments` must be an array",
                }
            )
        imported_manifest_summary = {
            "id": manifest.get("id"),
            "name": trim_text(raw_name),
            "type": raw_type,
        }
        if resolved_mode == _DEFAULT_IMPORT_MODE and is_truthy(manifest.get("id")):
            existing = bundle.ent_repo.get_including_deleted(manifest.get("id"))
            if existing is not None and existing["deletedAt"] is None:
                raise ConflictError(
                    {
                        "code": "import_entity_conflict",
                        "message": (
                            f"Entity with id {manifest.get('id')} already exists "
                            "in the asset center"
                        ),
                        "existingEntity": self.to_entity_summary(existing),
                        "importedManifest": imported_manifest_summary,
                    }
                )
        warnings: list[dict[str, Any]] = []
        prefix = manifest_entry["dirPrefix"]
        attachment_inputs: list[dict[str, Any]] = []
        raw_cover = manifest.get("cover")
        if is_truthy(raw_cover):
            if js_member(raw_cover, "path") != _COVER_ENTRY_NAME:
                raise BadRequestError(
                    {
                        "code": "import_manifest_invalid",
                        "message": "Invalid manifest: cover path must be cover.png",
                    }
                )
            cover_entry = entries.get(f"{prefix}{_COVER_ENTRY_NAME}")
            if cover_entry is None:
                raise BadRequestError(
                    {
                        "code": "attachment_file_missing",
                        "message": "ZIP 中缺少封面文件",
                    }
                )
            cover_blob_path = posixpath.join(
                "attachments", f"{repo._uuid_v4()}.png"
            )
            abs_cover_path = js_path_join(bundle.root_path, cover_blob_path)
            os.makedirs(os.path.dirname(abs_cover_path), exist_ok=True)
            with open(abs_cover_path, "wb") as handle:
                handle.write(cover_entry)
            manifest["metadata"] = _js_object_spread(
                manifest.get("metadata"), {"coverBlobPath": cover_blob_path}
            )
        else:
            stale_metadata = manifest.get("metadata")
            if isinstance(stale_metadata, dict) and is_truthy(
                stale_metadata.get("coverBlobPath")
            ):
                # 旧导出可能带陈旧的 coverBlobPath——这里把它摘掉，
                # 其余 metadata 键原样保留
                manifest["metadata"] = {
                    key: value
                    for key, value in stale_metadata.items()
                    if key != "coverBlobPath"
                }
        for attachment in raw_attachments:
            raw_path = js_member(attachment, "path")
            if not isinstance(raw_path, str) or len(raw_path) == 0:
                raise BadRequestError(
                    {
                        "code": "import_manifest_invalid",
                        "message": "Invalid manifest: attachment entry missing `path`",
                    }
                )
            raw_filename = js_member(attachment, "originalFilename")
            if not isinstance(raw_filename, str) or len(raw_filename) == 0:
                raise BadRequestError(
                    {
                        "code": "import_manifest_invalid",
                        "message": (
                            "Invalid manifest: attachment entry missing "
                            "`originalFilename`"
                        ),
                    }
                )
            raw_kind = js_member(attachment, "kind")
            if raw_kind not in ATTACHMENT_KINDS:
                raise BadRequestError(
                    {
                        "code": "import_manifest_invalid",
                        "message": (
                            f'Invalid manifest: unknown attachment kind '
                            f'"{js_string(raw_kind)}" (expected: '
                            f'{", ".join(ATTACHMENT_KINDS)})'
                        ),
                    }
                )
            format_check = validate_attachment_format(raw_kind, raw_filename)
            if not format_check["ok"]:
                raise BadRequestError(
                    {
                        "code": "attachment_format_unsupported",
                        "message": format_check["reason"],
                    }
                )
            file_entry = entries.get(f"{prefix}{raw_path}")
            if file_entry is None:
                raise BadRequestError(
                    {
                        "code": "attachment_file_missing",
                        "message": f"ZIP 中缺少附件文件：{raw_path}",
                    }
                )
            attachment_id = repo._uuid_v4()
            extension = extension_of(raw_filename)
            rel_blob_path = posixpath.join(
                "attachments", f"{attachment_id}.{extension}"
            )
            abs_blob_path = js_path_join(bundle.root_path, rel_blob_path)
            os.makedirs(os.path.dirname(abs_blob_path), exist_ok=True)
            with open(abs_blob_path, "wb") as handle:
                handle.write(file_entry)
            attachment_input: dict[str, Any] = {
                "blobPath": rel_blob_path,
                "kind": raw_kind,
                "originalFilename": raw_filename,
                "byteSize": len(file_entry),
            }
            raw_meta = js_member(attachment, "meta")
            if isinstance(raw_meta, (dict, list)):
                attachment_input["meta"] = raw_meta
            attachment_inputs.append(attachment_input)
        desired_name = trim_text(raw_name)
        if resolved_mode == "overwrite" and is_truthy(manifest.get("id")):
            existing = bundle.ent_repo.get_including_deleted(manifest.get("id"))
            if existing is None or existing["deletedAt"] is not None:
                return self.import_as_new_entity(
                    bundle, desired_name, manifest, attachment_inputs, warnings
                )
            overwritten = self.overwrite_entity_from_import(
                bundle, existing, manifest, attachment_inputs
            )
            return {"entity": overwritten, "warnings": warnings}
        return self.import_as_new_entity(
            bundle, desired_name, manifest, attachment_inputs, warnings
        )

    def import_as_new_entity(
        self,
        bundle: AssetCenterBundle,
        desired_name: str,
        manifest: dict[str, Any],
        attachment_inputs: list[dict[str, Any]],
        warnings: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """以新实体导入：重名时改名，然后创建实体。"""
        final_name = self.resolve_unique_entity_name(bundle, desired_name)
        if final_name != desired_name:
            warnings.append(
                {"code": "entity_renamed", "params": {"name": final_name}}
            )
        create_input: dict[str, Any] = {
            "type": manifest["type"],
            "name": final_name,
        }
        description = manifest.get("description")
        if isinstance(description, str) and len(description) > 0:
            create_input["description"] = description
        metadata = manifest.get("metadata")
        if isinstance(metadata, (dict, list)):
            create_input["metadata"] = metadata
        if len(attachment_inputs) > 0:
            create_input["attachments"] = list(attachment_inputs)
        entity = self.asset_center.create_entity(create_input)
        return {"entity": entity, "warnings": warnings}

    def overwrite_entity_from_import(
        self,
        bundle: AssetCenterBundle,
        existing: dict[str, Any],
        manifest: dict[str, Any],
        attachment_inputs: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """用导入内容就地覆盖已有实体。

        Why 旧 blob 先送废纸篓、再进事务：盘上的硬失败不许留下"库已经改了一半、
        blob 只清了一半"的行——先做不可回滚的那一半，做失败了库里什么都还没动。
        """
        self.asset_center.validate_attachments(
            bundle, existing["type"], 0, list(attachment_inputs)
        )
        old_attachments = bundle.att_repo.list_by_entity(existing["id"])
        for attachment in old_attachments:
            abs_path = js_path_join(bundle.root_path, attachment["blobPath"])
            try:
                if self.trash_service is not None:
                    self.trash_service.trash_item(abs_path)
                else:
                    _rm(abs_path, recursive=True, force=True)
            except BaseException as error:  # noqa: BLE001 —— 清理旧 blob 的任何异常都只记警告
                if _js_errno_code(error) == "ENOENT":
                    continue
                logger.warning(
                    "importEntity overwrite: failed to trash old blob %s: %s",
                    abs_path,
                    error,
                )

        def _overwrite() -> dict[str, Any]:
            fields_patch: dict[str, Any] = {"name": trim_text(manifest["name"])}
            if isinstance(manifest.get("description"), str):
                fields_patch["description"] = manifest["description"]
            metadata = manifest.get("metadata")
            metadata_given = isinstance(metadata, (dict, list))
            # 本路径绕过了 `update_entity`，但同样是「整组替换附件」的写口，
            # 所以复用 service 的同一判据（`_metadata_for_attachment_replace`）：
            # 有效 metadata 取 manifest 给的那份，否则取库里的旧值；封面若不被本次
            # 新附件行承载，就在**同一事务**里删键（保留其他 metadata 键）。
            # manifest.cover 导入的 cover.png 是本次刚写出的有效封面（按约定单独
            # 落盘、不在附件行里），必须算作「仍被承载」，否则覆盖导入会丢掉合法封面。
            retained_blob_paths = {
                attachment["blobPath"] for attachment in attachment_inputs
            }
            if isinstance(metadata, dict):
                imported_cover_blob_path = metadata.get("coverBlobPath")
                if isinstance(imported_cover_blob_path, str) and imported_cover_blob_path:
                    retained_blob_paths.add(imported_cover_blob_path)
            write_metadata, metadata_value = _metadata_for_attachment_replace(
                metadata if metadata_given else existing["metadata"],
                metadata_given,
                retained_blob_paths,
            )
            if write_metadata:
                fields_patch["metadata"] = metadata_value
            bundle.ent_repo.update(existing["id"], fields_patch)
            for attachment in old_attachments:
                bundle.att_repo.delete(attachment["id"])
            self.asset_center.insert_attachments(
                bundle, existing["id"], list(attachment_inputs)
            )
            refreshed = bundle.ent_repo.get(existing["id"])
            if refreshed is None:
                raise RuntimeError("entity disappeared during overwrite")
            return refreshed

        updated = _transaction(bundle.store.db, _overwrite)
        previous_cover_blob_path = existing["metadata"].get("coverBlobPath")
        # 旧封面若是本次被替换掉的附件行，文件已在上面随旧附件清掉——与
        # `update_entity` 的封面守卫同口径，不再让 `cleanup_replaced_cover`
        # 做第二次删除（否则只会稳定产出一行 ENOENT 假告警）。
        if previous_cover_blob_path not in {
            attachment["blobPath"] for attachment in old_attachments
        }:
            self.asset_center.cleanup_replaced_cover(
                bundle,
                existing["id"],
                previous_cover_blob_path,
                updated["metadata"].get("coverBlobPath"),
            )
        return updated

    # ── 小工具 ────────────────────────────────────────────────

    def to_entity_summary(self, entity: dict[str, Any]) -> dict[str, Any]:
        """给 409 冲突响应用的实体投影。"""
        summary: dict[str, Any] = {
            "id": entity["id"],
            "name": entity["name"],
            "type": entity["type"],
            "description": entity["description"],
            "updatedAt": entity["updatedAt"],
            "useCount": entity["useCount"],
        }
        if is_truthy(entity.get("coverUrl")):
            summary["coverUrl"] = entity["coverUrl"]
        return summary

    def resolve_unique_entity_name(
        self, bundle: AssetCenterBundle, desired: str
    ) -> str:
        """解析唯一实体名：`Echo` → `Echo_2` → `Echo_3`…

        Why 拿 `list({q, limit})` 而不是专用查询：同名实体的量级是"个位数"，
        复用子串搜索够用，不值得为它加一个 repo 方法。
        """
        existing = {
            summary["name"]
            for summary in bundle.ent_repo.list(
                {"q": desired, "limit": _NAME_LOOKUP_LIMIT}
            )
        }
        if desired not in existing:
            return desired
        for suffix in range(2, _MAX_NAME_SUFFIX):
            candidate = f"{desired}_{suffix}"
            if candidate not in existing:
                return candidate
        raise BadRequestError(
            f'Cannot resolve unique name for "{desired}": 999 collisions already '
            "exist in the asset center. Please rename or remove duplicate entities "
            "before re-importing."
        )
