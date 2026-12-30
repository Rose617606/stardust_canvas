r"""工作流统一注册表 v1（P-474）—— 解析 / 校验 / 合并，**全是纯函数**。

## 这一件回答什么

"这台机器上有哪些工作流能选？"——答案来自**两份来路的合并视图**：

| 来路 | 行 | `track` | 谁产生 |
|---|---|---|---|
| 本地工作流目录（`WorkflowLibrary.list_workflows`） | 目录遍历派生 | `"local"` | 调用方传入摘要（本模块**不 import 引擎层**） |
| `<pluginDataDir>/comfyui/workflow-registry.json` | 注册表文件条目 | `"cloud"` | 构建期 seed ＋ 运行时 `RegistryStore` |

`GET /api/canvas/workflows` 与 MCP `_select_workflow` 消费的是**同一份**合并结果
（前者出网、后者按 `workflowId` 选型）——不允许"云表一套、本地遍历另一套"。

## 落点（这是踩过的坑，别改）

注册表文件与 `agent-workflow-access.json` / `workflow-metadata.json` **同目录**，
**绝不能放进 `comfyui-workflows/`**：`WorkflowLibrary.list_workflows` 会把该目录下
每个 `*.json`（除 `*.manifest.json`）当一条工作流 `load()`，注册表放进去会让整张
清单抛错（`engines/workflow_library.py` 的 `list_workflows` 逐条走 `load()`）。

## 条目 schema（条目级，**不复制参数级**）

```json
{
  "schema_version": 1,
  "workflows": [
    {
      "id": "MiniMax-H3",
      "display_name": "MiniMax H3",
      "track": "cloud",
      "media_type": "video",
      "executor": {"kind": "minimax_v3", "model_name": "MiniMax-H3"},
      "enabled": true,
      "source": "cloud",
      "version": "<sha256 十六进制>"
    }
  ]
}
```

- `label` / `type` / `enum` / `range` / `default` 这些**参数级**信息仍归货单与
  `model_registries`，本文件里一个都不出现；
- `executor.kind` ＝ 该条在 `model_registries` 里的 **`backend`**（H3 系列是
  `minimax_v3`，Kling 是 `kling`，Seedance 是 `seedance`，Veo 是 `veo3`，
  图片编辑族是 `nano_banana`……），`executor.model_name` ＝ 名册的 `model_name`
  （缺这一格时用 id 兜底）。v1 只是**记录**执行器，**不接执行**；
- `version` 是**条目内容 hash**（`entry_content_version`）。写者（`RegistryStore`）
  每次写都重算；读面只要求它是**非空字符串**，不重算也不查具体形状——读面要容忍
  "被人工打开看过"的文件，同时版本仍是写者留下的内容指纹；
- `track` 在本文件里**只允许 `cloud`**：本地行一律由目录遍历派生，写进文件就变成
  "同一个 id 两份来路"，正是 P-474 要消掉的那种分叉。

## 单一写者

运行时唯一写者是 `RegistryStore.write`（原子 temp＋rename，复用
`canvas/durable_write.replace_durably`）。目录只被遍历、读面只走
`merge_workflow_rows` 一个合并函数。

首启 seed 也走同一个写者：桌面壳把随包注册表放到
`<STARDUST_DATA_DIR>/comfyui/workflow-registry.seed.json`；`RegistryStore.read()` 在
**用户文件不存在**时读它，并原子提拔到 `<pluginDataDir>/comfyui/workflow-registry.json`
（失败口径见类 docstring）。用户文件存在时永远用户优先、种子一个字节都不碰。

★ **一次性提拔，不是每次启动合并**：提拔成功后 seed 只是历史副本；**随包新增的
云模型不会自动并入**用户文件。要重新吃 seed，只能**手动删除**
`<pluginDataDir>/comfyui/workflow-registry.json`（v1 没有 UI/API 出口）。
这是 e1 拍板的 v1 口径；做升级合并需要单独的 merge/migration 方案。

## v1 的边界

- **不吸收** `agent-workflow-access.json` / `workflow-metadata.json`（读合并时调用方
  愿意带上就带上，本模块不管）；
- **不接执行器**：云条目选型放行，执行仍由现有引擎闸响亮拒绝（P-474 的"部分修"）；
- 云行与本地行 **id 撞名**：读层**拒绝那条云行**并记 warning（本地行优先）。
  不抛 500——一份多余的云条目不该让整个菜单消失；但撞名必须留痕，否则就是静默顶替。
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final, NoReturn, Protocol

# 原子落盘那一条骨架（临时文件 → fsync → rename）。Why 不在这里再写一份：
# 落点耐久性只该有一个实现，漂移方向永远是变弱。
from canvas.durable_write import replace_durably

logger = logging.getLogger(__name__)

#: 本进程内已经报过"种子提拔写失败"的用户文件路径。Why 要它：同步路由走线程池，
#: 用户文件不在时每个请求都会尝试提拔一次；磁盘只读/权限错会让 error 日志每请求
#: 刷一条。**仍然每次重试**（一次写尝试很便宜，磁盘恢复后能自愈），只是每个路径
#: 每进程只记一条 error。成功提拔时把路径移除，后续再失败会重新记。
_PROMOTION_FAILURE_REPORTED: set[Path] = set()
_PROMOTION_FAILURE_LOCK = threading.Lock()

# ── 文件与 schema ────────────────────────────────────────────────────

REGISTRY_FILE_NAME: Final = "workflow-registry.json"

#: schema 世代。读到别的数字**响亮拒绝**——旧读者读新文件比读坏文件更糟
#: （它会按自己那套字段解释一份完全不同的东西）。
SCHEMA_VERSION: Final = 1

#: 一份注册表的上限。40 条云行 ≈ 20KB；4MB 是防御性天花板，不是容量规划。
MAX_REGISTRY_BYTES: Final = 4 * 1024 * 1024

KEY_SCHEMA_VERSION: Final = "schema_version"
KEY_WORKFLOWS: Final = "workflows"
KEY_ID: Final = "id"
KEY_DISPLAY_NAME: Final = "display_name"
KEY_TRACK: Final = "track"
KEY_MEDIA_TYPE: Final = "media_type"
KEY_EXECUTOR: Final = "executor"
KEY_ENABLED: Final = "enabled"
KEY_SOURCE: Final = "source"
KEY_VERSION: Final = "version"

REGISTRY_TOP_LEVEL_KEYS: Final = frozenset({KEY_SCHEMA_VERSION, KEY_WORKFLOWS})
REGISTRY_ENTRY_KEYS: Final = frozenset(
    {
        KEY_ID,
        KEY_DISPLAY_NAME,
        KEY_TRACK,
        KEY_MEDIA_TYPE,
        KEY_EXECUTOR,
        KEY_ENABLED,
        KEY_SOURCE,
        KEY_VERSION,
    }
)

# ── 域的取值（常量，不写字面量）─────────────────────────────────────

TRACK_LOCAL: Final = "local"
TRACK_CLOUD: Final = "cloud"

MEDIA_TYPE_IMAGE: Final = "image"
MEDIA_TYPE_VIDEO: Final = "video"
MEDIA_TYPE_AUDIO: Final = "audio"
MEDIA_TYPES: Final = frozenset({MEDIA_TYPE_IMAGE, MEDIA_TYPE_VIDEO, MEDIA_TYPE_AUDIO})

SOURCE_BUNDLED: Final = "bundled"
SOURCE_IMPORTED: Final = "imported"
SOURCE_CLOUD: Final = "cloud"
SOURCES: Final = frozenset({SOURCE_BUNDLED, SOURCE_IMPORTED, SOURCE_CLOUD})

#: 本地行的执行器 kind（目录遍历派生）。云行的 kind 是**各模型名册的
#: `backend`**（minimax_v3 / kling / seedance / veo3 / nano_banana / …），
#: 不是一个封闭枚举——所以这里只钉本地那一个值，云行按非空字符串校验。
EXECUTOR_KIND_COMFYUI_WORKFLOW: Final = "comfyui_workflow"
#: H3 家族的 backend 值（验收夹具与默认生成器测试用；不是云行的唯一合法 kind）。
EXECUTOR_KIND_MINIMAX_V3: Final = "minimax_v3"

EXECUTOR_KEY_KIND: Final = "kind"
EXECUTOR_KEY_MODEL_NAME: Final = "model_name"
#: 云行执行器的两个键**恰好**这两个（kind = 名册 backend，model_name = 模型名）。
EXECUTOR_KEYS_CLOUD: Final = frozenset(
    {EXECUTOR_KEY_KIND, EXECUTOR_KEY_MODEL_NAME}
)

#: 本地行的执行器（目录遍历派生）：货单在库那一侧，执行器只可能是 ComfyUI 工作流。
LOCAL_EXECUTOR: Final = {EXECUTOR_KEY_KIND: EXECUTOR_KIND_COMFYUI_WORKFLOW}

class WorkflowRegistryError(ValueError):
    """注册表读不了 / schema 不符。**响亮失败**：调用方映射成 500，不静默降级。

    Why 不是"坏一条跳一条"：注册表是构建期 seed 的产物，坏掉意味着打包/发布环节
    出问题；安静地少 40 条云行，用户只会以为"这个版本没有云模型"。
    """


class LocalWorkflowSummary(Protocol):
    """本地摘要的**结构面**（`engines.workflow_library.WorkflowSummary` 满足它）。

    Why 用 Protocol 而不是 import 引擎层：画布层不反向依赖引擎层；调用方把摘要
    传进来，本模块只读这四个属性。

    `param_schema`（P-461-B）是可选的信封：只有带 schema 的本地行才有；`None`
    ＝这一行没有参数视图（API 行**不带** `paramSchema` 键，不造空信封）。
    """

    workflow_id: str
    display_name: str
    media_type: str | None
    param_schema: Mapping[str, Any] | None


@dataclass(frozen=True)
class RegistryEntry:
    """注册表文件里的一条（v1 只有云行）。字段名＝文件 schema 的 snake_case。"""

    workflow_id: str
    display_name: str
    track: str
    media_type: str | None
    executor: Mapping[str, str]
    enabled: bool
    source: str
    version: str


@dataclass(frozen=True)
class WorkflowViewRow:
    """合并视图里的一行（= `GET /api/canvas/workflows` 的一条）。

    ★ 旧三键（`workflowId` / `displayName` / `mediaType`）在前、取值保持不变；
    新键（`track` / `enabled` / `executor` / `source`）只追加。键序是线上契约
    （dict 保插入序、`JSONResponse` 不重排），所以 `to_api_dict` 里的字面量顺序
    就是接口顺序。

    ★ P-461-B：`param_schema` 是**可选**的最后一格。非 `None` 时行尾追加
    `paramSchema`；`None` 时**这个键根本不出现**——空信封与"没有参数视图"在
    前端是两种语义（presence 判断），不能混。
    """

    workflow_id: str
    display_name: str
    media_type: str | None
    track: str
    enabled: bool
    executor: Mapping[str, str]
    source: str
    param_schema: Mapping[str, Any] | None = None

    def to_api_dict(self) -> dict[str, Any]:
        row: dict[str, Any] = {
            "workflowId": self.workflow_id,
            "displayName": self.display_name,
            "mediaType": self.media_type,
            "track": self.track,
            "enabled": self.enabled,
            "executor": dict(self.executor),
            "source": self.source,
        }
        if self.param_schema is not None:
            # 深拷一份：行是 frozen，但嵌套 dict 可变；共享同一份会让"改了这行"
            # 变成"改了所有引用它的地方"。
            row["paramSchema"] = copy.deepcopy(self.param_schema)
        return row


def _is_non_empty_text(value: Any) -> bool:
    """非空且不是全空白。

    Why 不用 `.strip()`：本仓有一条机械闸扫 `src/` 里的裸 `.strip()`（JS `trim`
    的语义面收在 `canvas.value_semantics.trim_text`）；这里不是 JS 的副本、也不需要那 25 个码位，
    用 `isspace()` 表达"看得见"即可。
    """
    return isinstance(value, str) and value != "" and not value.isspace()


def _entry_content(entry: RegistryEntry) -> dict[str, Any]:
    """条目内容（**不含 `version`**）——hash 的输入与写盘体的共用一份。"""
    return {
        KEY_ID: entry.workflow_id,
        KEY_DISPLAY_NAME: entry.display_name,
        KEY_TRACK: entry.track,
        KEY_MEDIA_TYPE: entry.media_type,
        KEY_EXECUTOR: dict(entry.executor),
        KEY_ENABLED: entry.enabled,
        KEY_SOURCE: entry.source,
    }


def entry_content_version(entry: RegistryEntry) -> str:
    """条目内容 hash：`sha256` over 规范 JSON（键排序、紧凑分隔、UTF-8）。

    Why 规范 JSON 而不是"原始字节"：同一份条目换个排版/键序仍应是同一个版本，
    否则 `version` 记的是格式而不是内容。
    """
    canonical = json.dumps(
        _entry_content(entry),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def make_cloud_entry(
    *,
    workflow_id: str,
    display_name: str,
    media_type: str | None,
    executor_kind: str,
    model_name: str,
    enabled: bool = True,
) -> RegistryEntry:
    """造一条云条目（`track:"cloud"`、`source:"cloud"`）。

    - `executor_kind` ＝ 名册的 **`backend`**（H3 是 `minimax_v3`，Kling 是
      `kling`，Seedance 是 `seedance`……）；
    - `model_name` 由调用方给——名册里少数条目没有这一格（如 Midjourney 家族），
      生成器用 id 兜底；
    - v1 只是记录执行器，**未接执行**（选型放行、执行仍由现有引擎闸拒绝）。
    """
    entry = RegistryEntry(
        workflow_id=workflow_id,
        display_name=display_name,
        track=TRACK_CLOUD,
        media_type=media_type,
        executor={
            EXECUTOR_KEY_KIND: executor_kind,
            EXECUTOR_KEY_MODEL_NAME: model_name,
        },
        enabled=enabled,
        source=SOURCE_CLOUD,
        version="",
    )
    return replace(entry, version=entry_content_version(entry))


def _entry_payload(entry: RegistryEntry) -> dict[str, Any]:
    """写盘体：内容 ＋ **重算的** version（写者保证内容与指纹一致）。"""
    payload = _entry_content(entry)
    payload[KEY_VERSION] = entry_content_version(entry)
    return payload


def _raise_schema(subject: str, reason: str) -> NoReturn:
    raise WorkflowRegistryError(f"工作流注册表 schema 不符（{subject}）：{reason}")


def _parse_executor(value: Any, workflow_id: str, subject: str) -> Mapping[str, str]:
    """云行执行器：**恰好** `{kind, model_name}`，两个值都必须是非空字符串。

    Why `kind` 不做封闭枚举：它是各模型名册的 `backend`（minimax_v3 / kling /
    seedance / veo3 / nano_banana / …）。把它写死成今天那几个值，名册新增一条
    云模型就得同步改这里，而漏改的后果是**整张注册表 500**——比多认一个未知
    backend 更糟。执行分派（未来那一层）自己按 kind 分支并响亮拒绝未知值。
    """
    if not isinstance(value, Mapping):
        _raise_schema(subject, f"条目 {workflow_id!r} 的 executor 不是对象")
    unknown = set(value) - EXECUTOR_KEYS_CLOUD
    if unknown:
        _raise_schema(
            subject,
            f"条目 {workflow_id!r} 的 executor 带未知键：{sorted(unknown)}",
        )
    kind = value.get(EXECUTOR_KEY_KIND)
    if not _is_non_empty_text(kind):
        _raise_schema(
            subject,
            f"条目 {workflow_id!r} 的 executor.kind 必须是非空字符串（名册 backend）",
        )
    model_name = value.get(EXECUTOR_KEY_MODEL_NAME)
    if not _is_non_empty_text(model_name):
        _raise_schema(
            subject,
            f"条目 {workflow_id!r} 的 executor.model_name 必须是非空字符串",
        )
    return {
        EXECUTOR_KEY_KIND: str(kind),
        EXECUTOR_KEY_MODEL_NAME: str(model_name),
    }


def _parse_entry(item: Any, index: int, subject: str) -> RegistryEntry:
    if not isinstance(item, Mapping):
        _raise_schema(subject, f"第 {index} 条不是对象")
    unknown = set(item) - REGISTRY_ENTRY_KEYS
    if unknown:
        _raise_schema(subject, f"第 {index} 条带未知键：{sorted(unknown)}")

    workflow_id = item.get(KEY_ID)
    if not _is_non_empty_text(workflow_id):
        _raise_schema(subject, f"第 {index} 条的 id 必须是非空字符串")
    workflow_id = str(workflow_id)

    display_name = item.get(KEY_DISPLAY_NAME)
    if not _is_non_empty_text(display_name):
        _raise_schema(subject, f"条目 {workflow_id!r} 的 display_name 必须是非空字符串")
    display_name = str(display_name)

    track = item.get(KEY_TRACK)
    if track != TRACK_CLOUD:
        _raise_schema(
            subject,
            f"条目 {workflow_id!r} 的 track 必须是 {TRACK_CLOUD!r}"
            "（本地行由目录扫描派生，不写进注册表）",
        )

    media_type = item.get(KEY_MEDIA_TYPE)
    if media_type is not None and (
        not isinstance(media_type, str) or media_type not in MEDIA_TYPES
    ):
        _raise_schema(
            subject,
            f"条目 {workflow_id!r} 的 media_type 不在 {sorted(MEDIA_TYPES)} 或 null 里",
        )

    executor = _parse_executor(item.get(KEY_EXECUTOR), workflow_id, subject)

    enabled_value = item.get(KEY_ENABLED, True)
    if not isinstance(enabled_value, bool):
        _raise_schema(subject, f"条目 {workflow_id!r} 的 enabled 必须是布尔值")
    enabled: bool = enabled_value

    # `source` 只查域（bundled / imported / cloud）：track 与 source 的对应关系
    # 是**写者的语义**，读面不为它加隐性约束（schema 允许三个值就收三个值）。
    source = item.get(KEY_SOURCE)
    if not isinstance(source, str) or source not in SOURCES:
        _raise_schema(
            subject,
            f"条目 {workflow_id!r} 的 source 不在 {sorted(SOURCES)} 里",
        )

    version_value = item.get(KEY_VERSION)
    if not _is_non_empty_text(version_value):
        _raise_schema(
            subject,
            f"条目 {workflow_id!r} 的 version 必须是非空字符串（内容 hash）",
        )
    version = str(version_value)

    return RegistryEntry(
        workflow_id=workflow_id,
        display_name=display_name,
        track=TRACK_CLOUD,
        media_type=None if media_type is None else str(media_type),
        executor=executor,
        enabled=enabled,
        source=source,
        version=version,
    )


def parse_registry_payload(
    payload: Any, *, source: str | Path | None = None
) -> tuple[RegistryEntry, ...]:
    """校验一份注册表 JSON（已 `json.loads` 的对象）→ 条目元组。

    条数上限不在这里（那是 `load_registry` 的字节闸）；这里只管形状与域。
    """
    subject = "工作流注册表" if source is None else f"工作流注册表 {source}"
    if not isinstance(payload, Mapping):
        _raise_schema(subject, "顶层必须是对象")
    unknown_top = set(payload) - REGISTRY_TOP_LEVEL_KEYS
    if unknown_top:
        _raise_schema(subject, f"顶层带未知键：{sorted(unknown_top)}")
    schema_version = payload.get(KEY_SCHEMA_VERSION)
    if isinstance(schema_version, bool) or schema_version != SCHEMA_VERSION:
        _raise_schema(
            subject,
            f"schema_version 必须是 {SCHEMA_VERSION}（实际 {schema_version!r}）",
        )
    items = payload.get(KEY_WORKFLOWS)
    if not isinstance(items, list):
        _raise_schema(subject, "workflows 必须是数组")

    entries: list[RegistryEntry] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(items):
        entry = _parse_entry(item, index, subject)
        # 文件内重号＝schema 坏（写者有唯一 id 的前提）。云/本地撞名是另一格，
        # 在 merge_workflow_rows 里"拒云留本地"。
        if entry.workflow_id in seen_ids:
            _raise_schema(subject, f"文件内重复 id：{entry.workflow_id!r}")
        seen_ids.add(entry.workflow_id)
        entries.append(entry)
    return tuple(entries)


def load_registry(path: str | Path) -> tuple[RegistryEntry, ...] | None:
    """读注册表文件：**文件不在 ⇒ `None`**（调用方回落纯遍历）。

    其余读不了（权限 / 超大 / 坏 JSON / schema 不符）一律抛
    `WorkflowRegistryError`——**响亮失败**，不静默回一份少了几条的清单。
    """
    registry_path = Path(path)
    # Why 先 `stat` 再读：`read_bytes` 会把整份文件拉进内存，一个 10GB 的坏文件
    # 会在"尺寸闸"之前先把进程撑爆。尺寸闸必须在读之前就生效（读后再查一次，
    # 防"stat 之后文件又长大"）。
    try:
        file_size = registry_path.stat().st_size
    except FileNotFoundError:
        return None
    except OSError as error:
        raise WorkflowRegistryError(
            f"工作流注册表读不了（{registry_path}）：{error}"
        ) from error
    if file_size > MAX_REGISTRY_BYTES:
        raise WorkflowRegistryError(
            f"工作流注册表超过 {MAX_REGISTRY_BYTES} 字节（{registry_path}）"
        )
    try:
        raw = registry_path.read_bytes()
    except FileNotFoundError:
        # 检查与读之间被删掉：这一格仍是"文件不在" ⇒ 回落纯遍历，不是错误。
        return None
    except OSError as error:
        raise WorkflowRegistryError(
            f"工作流注册表读不了（{registry_path}）：{error}"
        ) from error
    if len(raw) > MAX_REGISTRY_BYTES:
        raise WorkflowRegistryError(
            f"工作流注册表超过 {MAX_REGISTRY_BYTES} 字节（{registry_path}）"
        )
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise WorkflowRegistryError(
            f"工作流注册表不是合法 JSON（{registry_path}）：{error}"
        ) from error
    return parse_registry_payload(payload, source=registry_path)


class RegistryStore:
    """注册表的**唯一写者** ＋ 读门面。

    - `read()`：用户文件优先；用户文件**不在**时，若给了 `seed_path`，读那份随包
      种子并**原子提拔**（copy-if-absent）到用户文件位置；
    - `write()`：原子 temp＋rename（`canvas.durable_write.replace_durably`），并
      **重算每条 version**——调用方给什么版本都不影响落盘指纹。

    ## 种子提拔的失败口径（分层，别混）

    | 情形 | 处置 | 理由 |
    |---|---|---|
    | 种子**坏**（坏 JSON / schema 不符 / 超大 / 读不了） | `WorkflowRegistryError` → 路由 500 | 种子是构建期产物，坏掉＝打包缺陷；静默回落纯遍历正是 P-474 的病根 |
    | 种子读得动、**写用户文件失败** | `logger.error(exc_info=True)` ＋ **返回种子条目（只读降级）** | 读面已经拿到了正确内容；为一次缓存式落盘失败把整个菜单打成 500 不划算，下次请求会重试 |
    | 用户文件**存在** | 永远用户优先；不读、不写种子 | 用户改过的东西不许被随包种子顶掉 |
    | 用户文件存在但坏 | 按用户文件坏处理（500） | 与「注册表坏 ⇒ 响亮失败」同一条；不偷偷回退到种子 |

    Why 单个固定临时名而不是 uuid：v1 只有一个写者（构建期 seed 或运行时唯一写者），
    固定名让崩溃残留可预测（下次写覆盖它），也不会在目录里积垃圾。
    """

    def __init__(self, path: str | Path, *, seed_path: str | Path | None = None) -> None:
        self._path = Path(path)
        self._seed_path = None if seed_path is None else Path(seed_path)

    @property
    def path(self) -> Path:
        return self._path

    @property
    def seed_path(self) -> Path | None:
        return self._seed_path

    def read(self) -> tuple[RegistryEntry, ...] | None:
        entries = load_registry(self._path)
        if entries is not None:
            return entries
        if self._seed_path is None:
            return None
        # 种子先过完整 schema 闸（`load_registry` 同一道）。坏种子在这里抛 500。
        seed_entries = load_registry(self._seed_path)
        if seed_entries is None:
            return None
        # 读种子期间用户文件可能已被别人写下：再查一次，用户优先。
        user_entries = load_registry(self._path)
        if user_entries is not None:
            return user_entries
        try:
            self.write(seed_entries)
        except OSError:
            # 只读降级：内容已经读到了，落盘失败只影响"下次还要再提拔一次"。
            # 重试保留（磁盘恢复能自愈）；error 日志按路径每进程只记一次，防刷屏。
            with _PROMOTION_FAILURE_LOCK:
                should_report = self._path not in _PROMOTION_FAILURE_REPORTED
                if should_report:
                    _PROMOTION_FAILURE_REPORTED.add(self._path)
            if should_report:
                logger.error(
                    "工作流注册表种子提拔失败（本次按只读种子降级；"
                    "后续请求仍会重试，本进程不再重复记这条）：%s -> %s",
                    self._seed_path,
                    self._path,
                    exc_info=True,
                )
            return seed_entries
        with _PROMOTION_FAILURE_LOCK:
            _PROMOTION_FAILURE_REPORTED.discard(self._path)
        return seed_entries

    def write(self, entries: Sequence[RegistryEntry]) -> None:
        payload = {
            KEY_SCHEMA_VERSION: SCHEMA_VERSION,
            KEY_WORKFLOWS: [_entry_payload(entry) for entry in entries],
        }
        # Why 末尾补换行：这份文件会进版本库/diff，文本文件以换行结尾是常识；
        # 也让两次生成字节级一致（生成器测试钉了"可复现"）。
        data = (
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        replace_durably(
            self._path,
            lambda handle: handle.write(data),
            tmp_name=f".{self._path.name}.tmp",
        )


def _local_row(summary: LocalWorkflowSummary) -> WorkflowViewRow:
    """本地摘要 → 合并视图行。

    `source` 记 `bundled`：目录遍历**分不出**"随包"与"用户导入"（v1 不吸收导入
    台账）——这是已记录的近似，不是"随包"的强断言。

    `param_schema` 走 `getattr`：Protocol 要求它有，但既有测试/调用方的摘要替身可能
    只有旧三格；缺了按"没有参数视图"处理（不是错误——老行本来就该没有）。有则深拷。
    """
    return WorkflowViewRow(
        workflow_id=summary.workflow_id,
        display_name=summary.display_name,
        media_type=summary.media_type,
        track=TRACK_LOCAL,
        enabled=True,
        # 拷贝一份：`WorkflowViewRow` 是 frozen，但 dict 本身可变；共享同一个常量
        # 会让"改了一行"变成"改了所有行"。
        executor=dict(LOCAL_EXECUTOR),
        source=SOURCE_BUNDLED,
        param_schema=copy.deepcopy(getattr(summary, "param_schema", None)),
    )


def _cloud_row(entry: RegistryEntry) -> WorkflowViewRow:
    return WorkflowViewRow(
        workflow_id=entry.workflow_id,
        display_name=entry.display_name,
        media_type=entry.media_type,
        track=TRACK_CLOUD,
        enabled=entry.enabled,
        executor=entry.executor,
        source=entry.source,
        # P-461-B 第一段：云端样本没上路由/注册表，云行一律没有参数视图。
        # ★ 不造空信封——前端按 `paramSchema` 是否存在判断。
        param_schema=None,
    )


def merge_workflow_rows(
    local_summaries: Sequence[LocalWorkflowSummary],
    cloud_entries: Sequence[RegistryEntry] = (),
) -> tuple[WorkflowViewRow, ...]:
    """**唯一的合并函数**：本地行在前（保持库给的顺序），云行在后（保持文件顺序）。

    Why 本地行在前：P-474 要求"旧三键的值与行序与今天完全一致"——把云行追加在尾部，
    今天的整段行序原样成为前缀，任何按老顺序读的消费者不会看到位置变化。

    云 / 本地 id 撞名 ⇒ **拒绝那条云行**并记 warning（本地行优先）。不静默顶替，
    也不 500：一份多余的云条目不该让整个菜单消失，但撞名必须留痕。
    """
    local_rows = [_local_row(summary) for summary in local_summaries]
    local_ids = {row.workflow_id for row in local_rows}
    cloud_rows: list[WorkflowViewRow] = []
    for entry in cloud_entries:
        if entry.workflow_id in local_ids:
            logger.warning(
                "工作流注册表：云条目 %r 与本地工作流同 id——已拒绝该云条目"
                "（本地行优先；track 冲突 local/cloud）",
                entry.workflow_id,
            )
            continue
        cloud_rows.append(_cloud_row(entry))
    return tuple(local_rows + cloud_rows)


__all__ = [
    "EXECUTOR_KIND_COMFYUI_WORKFLOW",
    "EXECUTOR_KIND_MINIMAX_V3",
    "MAX_REGISTRY_BYTES",
    "MEDIA_TYPE_AUDIO",
    "MEDIA_TYPE_IMAGE",
    "MEDIA_TYPE_VIDEO",
    "MEDIA_TYPES",
    "REGISTRY_FILE_NAME",
    "SCHEMA_VERSION",
    "SOURCE_BUNDLED",
    "SOURCE_CLOUD",
    "SOURCE_IMPORTED",
    "SOURCES",
    "TRACK_CLOUD",
    "TRACK_LOCAL",
    "LocalWorkflowSummary",
    "RegistryEntry",
    "RegistryStore",
    "WorkflowRegistryError",
    "WorkflowViewRow",
    "entry_content_version",
    "load_registry",
    "make_cloud_entry",
    "merge_workflow_rows",
    "parse_registry_payload",
]
