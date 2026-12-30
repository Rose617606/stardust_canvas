r"""`CanvasMaterializer`：把落盘的产物变成画布上的东西（入册 → 回填/建节点 → 连边 → 存画布）。

## 这一件在链上的位置

画布按一下 → `canvas.group_execution` → 引擎（发活 / 等出活 / 逐个取货落盘）
→ 本文件 → vault（多一行资产）＋ 画布（一次出一个结果 ⇒ 回原卡：空生成卡与
已有生成卡都同 id 原地回填；多产物仍是新节点＋派生边）＋ 落盘。

## 行为契约

| 这一段 | 约定 |
|---|---|
| 四步 | 入册 → 建节点（或回填原卡）→ 连一条 `derivation` 边 → 存画布 |
| 默认形状 | 新节点 ＋ 派生边；一次只出一个结果时回原卡（空生成卡与已有生成卡都支持） |
| 入册 metadata | `prompt` / `model` / `description` / `time` / `source_tool` 五格 |
| 边字面量 | `{id: "<source>-><target>", source, target, type, data: {prompt, model, time}}` |
| 源节点已被删 | 不加边，节点照样落 |
| 该 assetId 已有节点 | 不重复建节点（复用已有节点，只补缺的边） |
| 入册被拒 | 抛 `CanvasMaterializerError`，文案带 reason（`not-absolute-path` / `outside-workspace` / …） |
| 入册口 | `Vault.enroll_asset`，失败不抛、回 `EnrollOutcome`；键是 realpath 相对工作区（POSIX 相对），查重也用它 |
| 建节点＋落盘 | `build_media_node` ＋ `replace_canvas(source="internal")`（同款处置见 `asset_center/canvas_drop.py`） |
| 补边 | `ensure_derivation_edges`，没加边时回同一个画布引用（幂等） |
| 源节点键 | 载荷里的 `replace_node_id`（`group_execution` 的 `_run_generator_inner` 拼装） |
| 内部写者来路 | `source="internal"` |

## 非媒体产物（`files` 组）：同一条四步，不跳过

产物类别在本文件不参与任何分支：入册与建节点都不看类别，`files` 组只是
`kind` 映射成 `file`。因此 `.zip` / `.glb` 与图片走同一条四步：入册一行、
建一个节点、连一条边。节点的 `type` 由**资产行的 `type`** 决定
（`media_type_to_node_type`）：`.zip` / `.glb` 这类落 `file`，`.txt` 那类落
`text`——不是抛，也不是不建。

Why 不选"跳过并留痕"：跳过等于画布上少一个本会有的节点，而用户手里那份产物
是真的；本仓建节点这一层本来就认 `file`（认不出的类型落 `file` 而不是抛）。
类型分岔只有一处：入册行的 `type` 由 vault 按 mime ＋ 扩展名判，极端情况下
（mime 认不出的扩展名）会与组名映射分岔成 `file`。用例：
`tests/engines/test_canvas_materializer.py::test_非媒体产物_照同一条四步_落成file节点`
（用例名照旧用既有测试标识，改名会破坏既有引用）。

## 落盘时被剥掉的两处（共用裁剪表的行为，不是本文件漏写）

本文件在内存里写足的键，`replace_canvas` 的漏斗会按共用裁剪表剥掉一部分——
两处都用断言钉住了：

- **新节点 `data` 的 `description` / `model`**：它们属
  `ASSET_PROJECTED_DATA_KEYS`（`prune.py` 的 `_prune_node_data` 里
  `_ASSET_PROJECTED` 那一圈）——有 `assetId` 的节点落盘时剥掉，持久归属是资产行。
- **边上 `data` 的 `prompt` / `model`**：`EDGE_DATA_KEEP_KEYS = ("time",)`
  ——血缘快照的权威在资产行。本文件仍把三格写进内存那一份（同款处置见
  `placeholder_batch.py`），**定形交给共用的那一跳**。

## 一处读不出的

建节点那一跳里 `asset.prompt` 到底是"入册那一份 metadata"还是"传进资产库的那个
对象"——两处在本跳同值（都是 `""`），读到的两份取法对不上，所以本文件按"字面量
空串"实现。若将来发现产物行该带提示词，改的是这一格。

## 一个真网络请求都不发

本模块只有两跳 IO：`vault.enroll_asset`（本地盘 ＋ 本地库）与
`canvas_service.replace_canvas`（本地盘）。没有任何 HTTP。
"""

from __future__ import annotations

import asyncio
import asyncio
import inspect
import logging
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final

from canvas import internal_storage
from canvas.generation_task_card import (
    GENERATION_TASK_TRANSIENT_DATA_KEYS,
    REFERENCE_ID_DATA_KEYS,
    is_empty_generation_task_node,
    is_generation_task_model_id,
    is_generation_task_node_type,
)
from canvas.media_asset_record import (
    ASSET_ROLE_AUDIO_TRACK,
    ASSET_ROLE_FRAME,
    ASSET_ROLE_REFERENCE,
    insert_dependency_rows,
)
from canvas.media_node import build_media_node, ensure_derivation_edges, primary_node_id
from canvas.models import CHANGE_ORIGIN_GENERATION
from canvas.node_size import compute_node_size
from canvas.vault_store.dependencies_repo import parse_metadata, select_inputs

logger = logging.getLogger(__name__)

__all__ = ["CanvasMaterializer", "CanvasMaterializerError"]


# ── 载荷里那一格源节点 ──────────────────────────────────────────────────

# 载荷里源节点那一格的键名；`group_execution` 的 `_run_generator_inner` 在拼载荷时
# 写的就是这一格（`"replace_node_id": node_id`）。
SOURCE_NODE_ID_KEY: Final = "replace_node_id"


# ── 入册 metadata 的五格字面量 ─────────────────────────────────────────

# ★ `prompt` 是**空串**，不是漏了提示词：提示词在**源节点**上；产物行留空是既定
# 行为（`build_asset_node_data` 按 JS 真值不把空串写进节点，`asset_projection.py`）。
ASSET_PROMPT: Final = ""
ASSET_MODEL: Final = "ComfyUI"
ASSET_DESCRIPTION: Final = "ComfyUI workflow output"
ASSET_SOURCE_TOOL: Final = "comfyui"

# 内部写者：这一跳由画布服务自己保存，不是渲染端保存。
INTERNAL_WRITE_SOURCE: Final = "internal"

# 画布服务写口的两种形状：新口 `replace_canvas(mutate=...)` 把改动收进锁内；
# 旧口只收整份 `canvas=`（本文件对画布服务的契约一直是"有这个口就行"）。
MUTATE_WRITE_PARAMETER: Final = "mutate"

# ★ P-387：本文件是**生成链**的落卡点，写入必须由来路标记
# （`replace_canvas(change_origin="generation")`）。默认的 `user` 会把真正的生成写成
# 用户操作 ⇒ 前端不闪"生成完成"，UX-14 静默失效。旧口/替身没有这个形参时退回旧写法
# （见 `_accepts_change_origin`）——判据与 `_accepts_mutate` 同一条：有这个口就传。
CHANGE_ORIGIN_WRITE_PARAMETER: Final = "change_origin"

# 入册成功那一格：`EnrollOutcome.kind`（`canvas/vault.py` 的 `EnrollOutcome`）。
ENROLLED_KIND: Final = "enrolled"

# ── 单结果回原卡时保留的生成身份（E96-Ⅴ-8）──────────────────────────────

# 回原卡时 `data` 是**整块换新**（新资产行的投影），旧资产投影键（name/path/
# description/model）不许带过来——`build_media_node` 的 `extra_data` 会覆盖
# `src/canvas/asset_projection.py` 的 `build_asset_node_data` 的同名键，带上旧 path
# 就是"新 assetId 配旧图"。所以只保留**生成身份**：下一次点生成要读的那几格
# （执行器读 `model_id`/`prompt`/`params`，卡面读 `aspectRatio`/`backend` 与四个
# 参考 id 桶）。四个参考键取自 `generation_task_card.REFERENCE_ID_DATA_KEYS`，
# 不在本模块重抄字面量。
#
# ★ `image_paths` 也在这里（E96-Ⅴ-10）：它是卡上「参考图 1/2/3」/「首帧/尾帧」
# 的**直选落点**，下一次点生成由前端合成进请求体——不是资产投影（共享键表
# `asset_projected_data_keys.json` 里没有它）。漏掉它 ⇒ 回填后卡上参考槽变回
# 「未选」，而执行器仍按 `referenceImageIds` 用着那几张图：用户看不见、也改不掉。
GENERATION_IDENTITY_DATA_KEYS: Final = (
    "model_id",
    "aspectRatio",
    "backend",
    "prompt",
    "params",
    "image_paths",
    *REFERENCE_ID_DATA_KEYS,
)

# ── 生成口血缘（用户定案「做，首尾帧用 frame」）────────────────

# 首尾帧槽位＝`image_paths` 的前两格（只在 0/1 给 `frame`）。
FIRST_FRAME_SLOT_COUNT: Final = 2
# first-last-frame 的模式名（厂商/工作流写法不一，收常见拼法）。
FIRST_LAST_FRAME_MODES: Final = frozenset(
    {"first-last-frame", "first_last_frame", "FIRST_LAST_FRAME", "fl2v"}
)
# 不是资产引用的路径：URL、画布引用 URI（`stardust-ref:`，判据复用
# `canvas.group_execution` 的 `is_canvas_reference_uri`）与画布物化引用目录
# （同族过滤：URL、画布引用 URI 与画布物化引用目录都不算资产引用）。
_NON_ASSET_SCHEMES: Final = ("http://", "https://")
_NON_ASSET_PREFIXES: Final = tuple(
    f"{relative}/"
    for relative in internal_storage.internal_relative_subpaths("canvas-references")
)

# ── 引用桶（载荷拼装见 `group_execution.py` 的 `_run_generator_inner`）──────

# 图片桶：role＝首尾帧 `frame`／其余 `reference`，input_index＝原下标。
IMAGE_PATHS_BUCKET: Final = "image_paths"
# 音频桶：role＝`audio_track`，input_index＝原下标。
AUDIO_PATHS_BUCKET: Final = "audio_paths"
# 视频桶：role＝`reference`、input_index＝NULL（SQLite 的 UNIQUE 视 NULL 互异，
# 这样不会与图片 reference 的 0/1 撞键）；来路与顺序记进 metadata。
VIDEO_PATHS_BUCKET: Final = "video_paths"
LINEAGE_BUCKET_KEY: Final = "bucket"
LINEAGE_BUCKET_INDEX_KEY: Final = "bucket_index"


def _image_mode(params: Any) -> str | None:
    """从载荷 `params` 里取图片生成模式（字段名各工作流不一，按常见三种查）。"""
    if not isinstance(params, Mapping):
        return None
    for key in ("mode", "image_mode", "imageMode"):
        value = params.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _is_non_asset_reference(value: str) -> bool:
    lowered = value.lower()
    if any(lowered.startswith(scheme) for scheme in _NON_ASSET_SCHEMES):
        return True
    if value.startswith(_NON_ASSET_PREFIXES):
        return True
    # Why 函数内 import：`canvas.group_execution` 在模块级 `from engines.comfyui_engine
    # import ENGINE_BACKEND`，而 `engines.comfyui_engine` 在模块级 `from
    # engines.canvas_materializer import CanvasMaterializer`——本模块若在模块级反向
    # import `canvas.group_execution` 会成环。本函数只在运行时被调用，届时两个模块
    # 都已加载完毕，函数内取用无环；前缀的唯一事实源仍是 `canvas.group_execution`
    # 的 `CANVAS_REFERENCE_PREFIX` / `is_canvas_reference_uri`，本模块不重抄字面量。
    from canvas.group_execution import is_canvas_reference_uri

    return is_canvas_reference_uri(value)


def _is_asset_reference(value: Any) -> bool:
    """非空字符串且不是 URL／画布引用 URI（三个引用桶共用同一条过滤）。"""
    return (
        isinstance(value, str)
        and bool(value)
        and not _is_non_asset_reference(value)
    )


def _bucket_values(payload: Mapping[str, Any], key: str) -> list[Any]:
    """取载荷里的一个引用桶；缺席／不是数组 ⇒ 空表。"""
    value = payload.get(key)
    return list(value) if isinstance(value, (list, tuple)) else []


def _lineage_dependencies(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """本产物应有的**全部**依赖行（图片 ＋ 视频 ＋ 音频；text 桶刻意不产生）。

    `text_paths` 缺席的理由见 `CanvasMaterializer._write_lineage` 的 docstring：
    引擎当前对非空 text_paths 直接报 `reference-paths-unsupported`。
    """
    dependencies: list[dict[str, Any]] = []
    mode = _image_mode(payload.get("params"))
    frame_slots = mode in FIRST_LAST_FRAME_MODES
    for index, value in enumerate(_bucket_values(payload, IMAGE_PATHS_BUCKET)):
        if not _is_asset_reference(value):
            continue
        role = (
            ASSET_ROLE_FRAME
            if frame_slots and index < FIRST_FRAME_SLOT_COUNT
            else ASSET_ROLE_REFERENCE
        )
        dependencies.append({"parent_path": value, "role": role, "input_index": index})
    for index, value in enumerate(_bucket_values(payload, AUDIO_PATHS_BUCKET)):
        if not _is_asset_reference(value):
            continue
        dependencies.append(
            {
                "parent_path": value,
                "role": ASSET_ROLE_AUDIO_TRACK,
                "input_index": index,
            }
        )
    for index, value in enumerate(_bucket_values(payload, VIDEO_PATHS_BUCKET)):
        if not _is_asset_reference(value):
            continue
        # Why input_index=None：图片的 reference 边占用 0/1；SQLite 的
        # `UNIQUE (child_id, role, input_index)` 视 NULL 互异，视频边才不会撞键。
        dependencies.append(
            {
                "parent_path": value,
                "role": ASSET_ROLE_REFERENCE,
                "input_index": None,
                "metadata": {
                    LINEAGE_BUCKET_KEY: VIDEO_PATHS_BUCKET,
                    LINEAGE_BUCKET_INDEX_KEY: index,
                },
            }
        )
    return dependencies


def _dependency_identity(
    *, role: Any, input_index: Any, metadata: Any
) -> tuple[Any, ...]:
    """判重键：对齐 DB 唯一性语义 `(role, input_index)`，视频再加 `bucket_index`。

    视频的 `input_index` 恒为 NULL（UNIQUE 里互异）——不带 `bucket_index` 就分不清
    "同一条视频边"与"另一条视频边"，会重复写。
    """
    parsed = metadata if isinstance(metadata, Mapping) else None
    bucket_index = parsed.get(LINEAGE_BUCKET_INDEX_KEY) if parsed else None
    return (role, input_index, bucket_index)


def _missing_dependencies(
    dependencies: Sequence[Mapping[str, Any]],
    existing: Sequence[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    """应有行减去已有行（按 `_dependency_identity`）；已有行的 metadata 是 JSON 串。"""
    known = {
        _dependency_identity(
            role=row.get("role"),
            input_index=row.get("input_index"),
            metadata=parse_metadata(row.get("metadata")),
        )
        for row in existing
    }
    missing: list[Mapping[str, Any]] = []
    for dependency in dependencies:
        identity = _dependency_identity(
            role=dependency.get("role"),
            input_index=dependency.get("input_index"),
            metadata=dependency.get("metadata"),
        )
        if identity in known:
            continue
        known.add(identity)
        missing.append(dependency)
    return missing


@dataclass(frozen=True)
class _MaterializationPlan:
    """一次 `materialize` 中每个产物共享的上下文。"""

    payload: Mapping[str, Any]
    prompt_id: str
    source_node_id: Any
    single_result: bool


class CanvasMaterializerError(RuntimeError):
    """本文件判定的失败：入册被拒 / 行不可用 / 产物路径不成形状。

    调用方（引擎）据此把这件判成**失败**——产物落了盘但画布没变，属"没干完"
    （判定范围就是上面这三类拒绝）。
    """


class CanvasMaterializer:
    """把一份份**已落盘**的产物在画布上变成"新节点 ＋ 一条推导边"，并在资产库里记录。

    `vault` 就是 `src/canvas/vault.py` 的 `Vault`（生产接线里是
    `Canvas.vault`——与画布服务**同一个实例**）；`canvas_service` 是
    `Canvas`。两个都按"有这个口就行"用（不 import 类型，理由同
    `engines/vault_assets.py`：为注解换一条反向依赖不划算）。
    """

    def __init__(self, *, vault: Any, canvas_service: Any) -> None:
        self.vault = vault
        self.canvas_service = canvas_service

    async def materialize(
        self, *, payload: Mapping[str, Any], prompt_id: str, outputs: Sequence[str]
    ) -> None:
        """一份产物跑一遍四步；`outputs` 为空时**一步都不做**。

        `prompt_id` 只用于日志留痕；产物落点路径里已经带着它。
        """
        plan = self._materialization_plan(
            payload=payload, prompt_id=prompt_id, outputs=outputs
        )
        if plan is None:
            return
        for landed in outputs:
            await self._materialize_one(
                absolute=self._absolute_path(landed),
                source_node_id=plan.source_node_id,
                prompt_id=plan.prompt_id,
                payload=plan.payload,
                single_result=plan.single_result,
            )

    @staticmethod
    def _materialization_plan(
        *,
        payload: Mapping[str, Any],
        prompt_id: str,
        outputs: Sequence[str],
    ) -> _MaterializationPlan | None:
        """把循环外只算一次的三格收进计划；空表回 `None`。"""
        if not outputs:
            return None
        return _MaterializationPlan(
            payload=payload,
            prompt_id=prompt_id,
            source_node_id=_source_node_id(payload),
            single_result=len(outputs) == 1,
        )

    # ── 一份产物 ────────────────────────────────────────────────────────

    async def _materialize_one(
        self,
        *,
        absolute: str,
        source_node_id: Any,
        prompt_id: str,
        payload: Mapping[str, Any],
        single_result: bool,
    ) -> None:
        """入册 → 建节点 → 连边 → 存画布；`stamp` 只取一次时钟。"""
        stamp = _now_iso()
        row = await self._enroll(absolute, stamp)
        asset_id = self._require_asset_id(row, prompt_id=prompt_id)
        # 血缘先于建节点：血缘失败只留痕，不许挡住产物回画布。
        await self._write_lineage(asset_id, payload)
        sources = _source_nodes(source_node_id)
        # 预读只用于幂等快路径；真正写入在锁内回调里基于磁盘那一份重算。
        pre_read = await self.canvas_service.get_canvas()
        if self._already_materialized(
            pre_read,
            asset_id=asset_id,
            sources=sources,
            stamp=stamp,
            absolute=absolute,
            prompt_id=prompt_id,
        ):
            return
        await self._persist(
            pre_read=pre_read,
            asset_id=asset_id,
            row=row,
            sources=sources,
            stamp=stamp,
            prompt_id=prompt_id,
            absolute=absolute,
            single_result=single_result,
        )

    @staticmethod
    def _require_asset_id(row: Mapping[str, Any], *, prompt_id: str) -> str:
        """资产行必须有非空字符串 id；否则画布会多一个没有来历的节点。"""
        asset_id = row.get("id")
        if isinstance(asset_id, str) and asset_id:
            return asset_id
        message = (
            f"入册回的行没有可用 id（{asset_id!r}）：节点就是拿这一格当身份指回资产的"
            f"（`src/canvas/media_node.py` 的 `build_media_node`），空 id 会在画布上留一个没有来历的方块"
            f"（`src/canvas/asset_projection.py` 的 `build_asset_node_data`）"
        )
        logger.error("canvas materialize failed prompt=%s: %s", prompt_id, message)
        raise CanvasMaterializerError(message)

    def _already_materialized(
        self,
        canvas: Any,
        *,
        asset_id: str,
        sources: Sequence[Any],
        stamp: str,
        absolute: str,
        prompt_id: str,
    ) -> bool:
        """节点已在画布且边齐 ⇒ 无需写盘；第二格非空表示只缺边。"""
        has_node, edges_only = _edges_only_canvas(
            canvas, asset_id=asset_id, sources=sources, stamp=stamp
        )
        if not has_node or edges_only is not None:
            return False
        logger.info(
            "产物 %s 的节点已在画布上且边齐了，本次不落盘（prompt=%s）",
            absolute,
            prompt_id,
        )
        return True

    async def _enroll(self, absolute: str, stamp: str) -> dict[str, Any]:
        """入册一条并回资产行；被拒或抛异常统一转本文件失败。"""
        outcome = await self._enroll_outcome(absolute, _asset_metadata(stamp))
        return self._enrolled_record(outcome, absolute)

    async def _enroll_outcome(
        self, absolute: str, metadata: Mapping[str, Any]
    ) -> Any:
        """入册是阻塞调用（realpath / stat / 指纹 / SQL），放进线程池。"""
        try:
            return await asyncio.to_thread(
                self.vault.enroll_asset,
                absolute,
                name=os.path.basename(absolute),
                metadata=metadata,
            )
        except Exception as exc:  # noqa: BLE001 —— 入册契约是不抛；真抛也不许裸穿
            message = f"入册 {absolute!r} 时抛了异常：{exc}"
            logger.error(message, exc_info=True)
            raise CanvasMaterializerError(message) from exc

    @staticmethod
    def _enrolled_record(outcome: Any, absolute: str) -> dict[str, Any]:
        """按 kind 判成功，不按行在不在；rejected 那一格没有退路。"""
        if getattr(outcome, "kind", None) != ENROLLED_KIND or not getattr(
            outcome, "record", None
        ):
            reason = getattr(outcome, "reason", None) or "unknown"
            message = f"入册被拒（{absolute!r}）：{reason}"
            logger.error(message)
            raise CanvasMaterializerError(message)
        return dict(outcome.record)

    async def _write_lineage(self, asset_id: str, payload: Mapping[str, Any]) -> None:
        """把「产物 ← 引用桶」写进 `asset_dependencies`（图片＋视频＋音频）。

        生成口当前**只写 `image_paths` 这一个桶**；video/audio/text 三个 build
        在整份 bundle 里 0 命中。本文件按用户定案把三个可用桶都接上：

        - **图片**：首尾帧槽位（下标 0/1、first-last-frame 模式）＝ `frame`，其余参考图
          ＝ `reference`；`input_index` 用**原 `image_paths` 下标**（卡上 id 数组会因首帧
          缺失而整体前移，这里有同病注释）；
        - **音频**：每项 role＝`audio_track`，`input_index`＝原数组下标；
        - **视频**：每项 role＝`reference`、`input_index`＝**NULL**（SQLite UNIQUE 视 NULL
          互异，避开图片 reference 的 0/1），`metadata` 记
          `{"bucket": "video_paths", "bucket_index": <原下标>}` 保留顺序与来路桶；
        - **`text_paths` 不写**：引擎当前拒绝非空 text_paths（`reference-paths-unsupported`），
          故不产生该桶的边。

        三条边界：
        - URL／画布引用 URI **三个桶都过滤、不写**（同族过滤）；
        - **幂等**：先算本产物应有的全部行，再查已有行（`select_inputs` 单跳），只插
          缺的那些——不再"有 existing 就整体 return"；判重键对齐 DB 的唯一性语义
          `(role, input_index)`，视频再加 `metadata.bucket_index`；
        - 失败只 warn——产物落画布是主事，血缘是账（依赖写入失败不阻断主流程）。
        """
        if not isinstance(payload, Mapping):
            # 载荷不是对象（这一格也当"没有源节点"办；血缘同理：没有可读的桶）。
            return
        dependencies = _lineage_dependencies(payload)
        if not dependencies:
            return
        store = getattr(self.canvas_service, "vault_store", None)
        if store is None:
            return
        try:
            existing = await asyncio.to_thread(select_inputs, store, asset_id)
        except Exception as error:  # noqa: BLE001 —— 账查不到就当没写过
            logger.warning("[lineage] 查已有依赖失败：%s", error)
            return
        missing = _missing_dependencies(dependencies, existing)
        if not missing:
            return  # 同一产物重复 materialize：该有的依赖都已写过，不重复写
        try:
            await asyncio.to_thread(
                insert_dependency_rows,
                store=store,
                vault=self.vault,
                child_id=asset_id,
                dependencies=missing,
            )
        except Exception as error:  # noqa: BLE001 —— 依赖写入失败不阻断主流程
            logger.warning("[lineage] 生成产物依赖写入失败（产物照常回画布）：%s", error)

    async def _persist(
        self,
        *,
        pre_read: Any,
        asset_id: str,
        row: Mapping[str, Any],
        sources: Sequence[Any],
        stamp: str,
        prompt_id: str,
        absolute: str,
        single_result: bool,
    ) -> None:
        """落盘：优先锁内 `mutate`，旧口退回整份 `canvas=`。

        `source="internal"` 是内部写者；生成链另外声明来路 `generation`。
        预读快照只在旧口使用，锁内口以磁盘那一份为基线。
        """
        replace_canvas = self.canvas_service.replace_canvas
        write_kwargs = _generation_write_kwargs(replace_canvas)
        applied = await self._write_canvas(
            replace_canvas=replace_canvas,
            write_kwargs=write_kwargs,
            pre_read=pre_read,
            asset_id=asset_id,
            row=row,
            sources=sources,
            stamp=stamp,
            single_result=single_result,
        )
        if applied is None:
            # 旧口在快照上算出“无事可做”＝整条 _persist 提前返回，不落盘也不记日志。
            return
        if applied:
            logger.info("产物 %s 已回到画布（prompt=%s）", absolute, prompt_id)
        else:
            logger.info(
                "产物 %s 在锁内复核时已物化，本次不落盘（prompt=%s）",
                absolute,
                prompt_id,
            )

    async def _write_canvas(
        self,
        *,
        replace_canvas: Any,
        write_kwargs: Mapping[str, Any],
        pre_read: Any,
        asset_id: str,
        row: Mapping[str, Any],
        sources: Sequence[Any],
        stamp: str,
        single_result: bool,
    ) -> bool | None:
        """按写口形状选择锁内改或整份写；`None` ＝ 旧口快照无事可做。"""
        if _accepts_mutate(replace_canvas):
            return await self._write_canvas_in_lock(
                replace_canvas=replace_canvas,
                write_kwargs=write_kwargs,
                asset_id=asset_id,
                row=row,
                sources=sources,
                stamp=stamp,
                single_result=single_result,
            )
        return await self._write_canvas_snapshot(
            replace_canvas=replace_canvas,
            write_kwargs=write_kwargs,
            pre_read=pre_read,
            asset_id=asset_id,
            row=row,
            sources=sources,
            stamp=stamp,
            single_result=single_result,
        )

    async def _write_canvas_in_lock(
        self,
        *,
        replace_canvas: Any,
        write_kwargs: Mapping[str, Any],
        asset_id: str,
        row: Mapping[str, Any],
        sources: Sequence[Any],
        stamp: str,
        single_result: bool,
    ) -> bool:
        """锁内回调拿磁盘那份重算；回 `False` 表示并发复核时已物化。"""
        applied = False

        def mutate(disk: Any) -> Any:
            nonlocal applied
            next_canvas = _materialized_canvas_or_none(
                disk,
                asset_id=asset_id,
                row=row,
                sources=sources,
                stamp=stamp,
                single_result=single_result,
            )
            applied = next_canvas is not None
            return next_canvas

        await replace_canvas(
            mutate=mutate, source=INTERNAL_WRITE_SOURCE, **write_kwargs
        )
        return applied

    async def _write_canvas_snapshot(
        self,
        *,
        replace_canvas: Any,
        write_kwargs: Mapping[str, Any],
        pre_read: Any,
        asset_id: str,
        row: Mapping[str, Any],
        sources: Sequence[Any],
        stamp: str,
        single_result: bool,
    ) -> bool | None:
        """旧口只有整份画布；预读就是这次写入的基线。"""
        next_canvas = _materialized_canvas_or_none(
            pre_read,
            asset_id=asset_id,
            row=row,
            sources=sources,
            stamp=stamp,
            single_result=single_result,
        )
        if next_canvas is None:
            return None
        await replace_canvas(
            canvas=next_canvas, source=INTERNAL_WRITE_SOURCE, **write_kwargs
        )
        return True

    # ── 路径边界 ────────────────────────────────────────────────────────

    def _absolute_path(self, landed: Any) -> str:
        """产物路径 → 绝对路径：**绝对路径直接用、相对按工作区根解析**。

        - 引擎交出来的是本机原生绝对路径；
        - 相对那一支按工作区根解析；
        - ★ **转 POSIX 相对是 vault 的事**（`canvas/media_node.py` 的 `to_posix_relative`，
          由 `vault.py` 的 `Vault.enroll_asset` 调它），本层不自己转一遍——两次转换 =
          两处口径。
        """
        if isinstance(landed, os.PathLike):
            landed = os.fspath(landed)
        if not isinstance(landed, str) or not landed:
            message = f"产物路径必须是非空字符串，实际是 {landed!r}"
            logger.error(message)
            raise CanvasMaterializerError(message)
        if os.path.isabs(landed):
            return landed
        # `Path(...) / ...` 顺手把混着的分隔符归一到本机口径（产物回来的路径是 native 混合）
        return str(Path(self.vault.workspace_dir) / landed)


# ── 纯函数 ──────────────────────────────────────────────────────────────


def _source_nodes(source_node_id: Any) -> list[Any]:
    """载荷源节点 → 派生边的源列表；没有源节点时为空。"""
    return [] if source_node_id is None else [source_node_id]


def _asset_metadata(stamp: str) -> dict[str, Any]:
    """入册那一份 metadata 的五格字面量。"""
    return {
        "prompt": ASSET_PROMPT,
        "model": ASSET_MODEL,
        "description": ASSET_DESCRIPTION,
        "time": stamp,
        "source_tool": ASSET_SOURCE_TOOL,
    }


def _generation_write_kwargs(replace_canvas: Any) -> dict[str, Any]:
    """生成链的来路参数；旧写口没有这个形参时退回不传。"""
    if not _accepts_change_origin(replace_canvas):
        return {}
    return {CHANGE_ORIGIN_WRITE_PARAMETER: CHANGE_ORIGIN_GENERATION}


def _accepts_mutate(replace_canvas: Any) -> bool:
    """画布服务的写口是否收 `mutate`（锁内改）。

    Why 要判：本文件对画布服务的契约一直是"有这个口就行"——只实现整份
    `replace_canvas(canvas=...)` 的接线仍是合法实现（旧口/替身），不能被新写法
    判死。取不到签名（内建/装饰器抹掉签名）按旧口办：整份写。
    """
    try:
        parameters = inspect.signature(replace_canvas).parameters
    except (TypeError, ValueError):
        return False
    return MUTATE_WRITE_PARAMETER in parameters


def _accepts_change_origin(replace_canvas: Any) -> bool:
    """画布服务的写口是否收 `change_origin`（P-387 的来路标记）。

    与 `_accepts_mutate` 同一条鸭子类型口径：旧口/替身没有这个形参 ⇒ 不传，退回
    "未声明"的旧行为（接收侧按 `user` 处理，宁可不闪也不误闪）。取不到签名按旧口办。
    """
    try:
        parameters = inspect.signature(replace_canvas).parameters
    except (TypeError, ValueError):
        return False
    return CHANGE_ORIGIN_WRITE_PARAMETER in parameters


def _edges_only_canvas(
    canvas: Any, *, asset_id: str, sources: Sequence[Any], stamp: str
) -> tuple[bool, Any]:
    """资产已有节点时只补边：回 `(has_node, canvas_or_none)`。

    `has_node=False` ⇒ 调用方走「建新节点」；`has_node=True` 且第二格为 `None`
    ⇒ 边齐了，什么都不用写（`src/canvas/media_node.py` 的 `add_derivation_edges` 的 Why）。

    Why 抽出来：预读快路径与锁内回调必须用**同一条**判据——两处各写一遍，
    "算不算已物化"就会在某一处漂移，而那一格正是幂等的锚。
    """
    existing_node_id = primary_node_id(canvas, asset_id)
    if existing_node_id is None:
        return False, None
    outcome = ensure_derivation_edges(canvas, sources, existing_node_id, stamp)
    return True, (outcome["canvas"] if outcome["addedEdges"] else None)


def _generation_fill_target(
    canvas: Any, sources: Sequence[Any], asset_id: str
) -> Mapping[str, Any] | None:
    """返回可原地回填的**空生成卡**；已有同资产时返回它供调用方做幂等早退。

    普通媒体卡不在此列：这一格的前提不放宽（E96 的空卡判据）。
    单结果下**已有生成卡**的回填由 `_single_result_replacement_target` 另判；
    多产物不进任何回填分支，仍走新建派生节点那条路。
    """
    if not isinstance(canvas, Mapping) or len(sources) != 1:
        return None
    source_id = sources[0]
    if not isinstance(source_id, str) or source_id == "":
        return None
    nodes = canvas.get("nodes")
    if not isinstance(nodes, (list, tuple)):
        return None
    for node in nodes:
        if not isinstance(node, Mapping) or node.get("id") != source_id:
            continue
        if node.get("assetId") == asset_id or is_empty_generation_task_node(node):
            return node
    return None


def _generation_fill_data(node: Mapping[str, Any]) -> dict[str, Any]:
    """保留生成输入与用户命名，清掉本次已经结算的执行痕迹。"""
    data = node.get("data")
    if not isinstance(data, Mapping):
        return {}
    return {
        key: value
        for key, value in data.items()
        if key not in GENERATION_TASK_TRANSIENT_DATA_KEYS
    }


def _single_result_replacement_target(
    canvas: Any, sources: Sequence[Any]
) -> Mapping[str, Any] | None:
    """单结果回原卡的落点：载荷指认的**源生成卡**（同 id），找不到回 `None`。

    Why 认 `model_id` 而不是"任何源节点"：它是生成身份的锚（
    `is_reexecutable_generation_node` 的模型闸读的也是这一格），也是回原卡后
    `data` 里必须保住的第一格。没有 `model_id` 的源节点（普通媒体卡、恢复链里
    的旧占位卡）仍走原来的"新节点＋派生边"——本次口径只改生成卡这一条路。
    """
    if not isinstance(canvas, Mapping) or len(sources) != 1:
        return None
    source_id = sources[0]
    if not isinstance(source_id, str) or source_id == "":
        return None
    nodes = canvas.get("nodes")
    if not isinstance(nodes, (list, tuple)):
        return None
    for node in nodes:
        if not isinstance(node, Mapping) or node.get("id") != source_id:
            continue
        if not is_generation_task_node_type(node.get("type")):
            return None
        data = node.get("data")
        if not isinstance(data, Mapping):
            return None
        if not is_generation_task_model_id(data.get("model_id")):
            return None
        return node
    return None


def _generation_identity_data(node: Mapping[str, Any]) -> dict[str, Any]:
    """回原卡时只带**生成身份**键（见 `GENERATION_IDENTITY_DATA_KEYS` 的 Why）。"""
    data = node.get("data")
    if not isinstance(data, Mapping):
        return {}
    return {
        key: data[key] for key in GENERATION_IDENTITY_DATA_KEYS if key in data
    }


def _preserved_size_override(
    node: Mapping[str, Any], row: Mapping[str, Any]
) -> Mapping[str, Any] | None:
    """新资产量不到尺寸时，用源卡原来的 `size` 保住卡不塌。

    `fill_placeholder_node` 在 `compute_node_size` 回 `None` 时会把 `size` 键**删掉**
    （`media_node.py` 的 `fill_placeholder_node`）——回原卡路径上那等于
    "一次生成把用户摆好的卡缩没了"。新资产有宽高时照旧按资产算（比例跟着新产物走，
    与新建节点同一条口径），只在量不到时兜底。
    """
    metadata = row.get("metadata")
    metadata = metadata if isinstance(metadata, Mapping) else {}
    if compute_node_size(metadata.get("width"), metadata.get("height")) is not None:
        return None
    size = node.get("size")
    return dict(size) if isinstance(size, Mapping) else None


def _materialized_canvas_or_none(
    canvas: Any,
    *,
    asset_id: str,
    row: Mapping[str, Any],
    sources: Sequence[Any],
    stamp: str,
    single_result: bool,
) -> Any:
    """在给定画布基线上算出「物化后的画布」；无事可做回 `None`。

    `canvas` 必须是**将来要落盘的那份基线**：锁外预读只用于快路径判断，
    真正写入时由 `replace_canvas(mutate=...)` 把磁盘那一份递进来。

    `single_result` 是 E96-Ⅴ-8 的唯一判据（一次出一个结果）：
    - 空生成卡仍由 `_generation_fill_target` 原地回填（E96 原口径不动）；
    - 已有生成卡（有 `model_id`）换新资产：同 id 回填，`extra_data` 只留生成身份
      （见 `GENERATION_IDENTITY_DATA_KEYS`）；
    - 多产物：两支回填都不进，照旧"新节点＋派生边"。
    """
    if single_result:
        fill_target = _generation_fill_target(canvas, sources, asset_id)
        if fill_target is not None:
            if fill_target.get("assetId") == asset_id:
                return None
            # E96：空生成卡自己就是产物落点。复用 `build_media_node` 的 replace 支，
            # 同 id/位置回填；extra_data 保住 model_id/prompt/params/参考 id。
            built = build_media_node(
                canvas,
                row,
                None,
                sources,
                time=stamp,
                replace_node_id=fill_target["id"],
                extra_data=_generation_fill_data(fill_target),
            )
            return built["canvas"]

        replace_target = _single_result_replacement_target(canvas, sources)
        # `primary_node_id` 命中说明这条资产**已经在画布上**（重复物化/续跑）——
        # 此时只补边（下面那条路），不许再把源卡改写成同一份资产，否则一个资产
        # 会挂两个节点。
        if replace_target is not None and primary_node_id(canvas, asset_id) is None:
            built = build_media_node(
                canvas,
                row,
                None,
                sources,
                time=stamp,
                replace_node_id=replace_target["id"],
                extra_data=_generation_identity_data(replace_target),
                size_override=_preserved_size_override(replace_target, row),
            )
            return built["canvas"]

    has_node, edges_only = _edges_only_canvas(
        canvas, asset_id=asset_id, sources=sources, stamp=stamp
    )
    if has_node:
        return edges_only
    built = build_media_node(canvas, row, None, sources, time=stamp)
    return {
        **built["canvas"],
        # 拿**入参那一份**画布的边当底：`build_media_node` 只会往后追加边，不动已有边
        # （`src/canvas/media_node.py` 的 `add_derivation_edges`），所以"底 ＋ 加料的边"＝把原样那几条边替换掉。
        # 加料的形状照 `placeholder_batch.py` 的 `create_placeholder` 的 `enriched_edges`：`prompt` / `model` 在前、
        # `time` 在后（边对象的固定次序）。
        "edges": [*canvas["edges"], *_enriched_edges(built["addedEdges"])],
    }


def _source_node_id(payload: Any) -> Any:
    """载荷里那一格源节点；**空串 / 缺席 / 载荷不是对象**都当"没有源节点"。

    判据是 JS 真值那一套（`src/canvas/media_node.py` 的 `build_media_node` 的 `is_truthy(replace_node_id)`：空串等于
    没给）。没有源节点与"源节点已被删"是**同一种处置**：不连边、节点照样落
    ——产物已经落盘了，这一格不该把一次成功的生成拖垮。
    """
    if not isinstance(payload, Mapping):
        logger.warning(
            "产物回画布时载荷不是对象（实际 %s）：按「没有源节点」办——不连边，节点照落",
            type(payload).__name__,
        )
        return None
    value = payload.get(SOURCE_NODE_ID_KEY)
    if isinstance(value, str) and not value:
        return None
    return value if value else None


def _enriched_edges(added_edges: Sequence[Any]) -> list[dict[str, Any]]:
    """给新加的边上补 `prompt` / `model`（幂等；没加边时回空表）。

    Why 要补：那条边的 `data` 约定是 `{prompt, model, time}` 三格，
    而 `add_derivation_edges` 只写 `{time}`（`src/canvas/media_node.py` 的 `add_derivation_edges`）——`prompt` / `model`
    是**当次生成的快照**，资产行上那两格将来会被改写（`placeholder_batch.py` 的 `create_placeholder` 的 `enriched_edges`
    的同一条道理）。
    """
    return [
        {
            **edge,
            "data": {
                "prompt": ASSET_PROMPT,
                "model": ASSET_MODEL,
                **(edge.get("data") or {}),
            },
        }
        for edge in added_edges
    ]


def _now_iso() -> str:
    """`new Date().toISOString()` 的形状：`2026-09-27T12:34:56.789Z`。

    Why 另写一份（本仓 `canvas/` 下已有五处同款：`src/canvas/media_node.py` 的 `_now_iso`、`gateway_telemetry.py` 的 `_now_iso`、
    `src/canvas/vault.py` 的 `_now_iso`、`src/canvas/misc_ops.py` 的 `_iso_now`、
    `src/canvas/group_execution.py` 的 `Assets`）：它是**引擎侧**模块，跨包去 import 一个下划线私有名
    等于把两个包的内部绑在一起；而这个值的形状（`Z` + 毫秒）是**协议**、不是实现细节
    ——它落在画布文件里，与 `media_node._now_iso` 必须同形。
    """
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )
