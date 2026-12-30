r"""资产面 `:id` 族的路由——五个成员：标签写入两条、missing 状态机三条。

| 路由 | 状态码 | 行为 |
|---|---|---|
| `PATCH /api/assets/:id/tags` | 200 | 单资产标签覆写；空 id 回手写 400 |
| `PATCH /api/assets/tags/mutations/batch` | 200 | 批量 assign/remove 标签 |
| `POST /api/assets/:id/merge-candidate` | **201** | 合并丢失资产的候选文件；服务体 `merge_missing_candidate`（`canvas/asset_missing.py`） |
| `POST /api/assets/:id/remove-missing` | **201** | 移除丢失资产记录；服务体 `remove_missing_asset`（`canvas/asset_missing.py`） |
| `POST /api/assets/:id/locate` | **201** | 手工定位丢失资产；服务体 `locate_missing_asset`（`canvas/asset_missing.py`） |

## missing 状态机三件

**为什么在这一个文件里**：这三条与上面两条同为 `/api/assets/:id/*`（`:id` 面），四条
`:id` 路由（`merge-candidate` → `remove-missing` → `reconcile` → `locate`）的挂载点
连在一起——`POST /api/assets/reconcile` 落在 `routers/assets_reconcile.py`，其余三条
在本文件（判据＝`/api/assets/:id/tags` 这个 `:id` 面的现挂处；另一条 `:id` 路由
`:id/metadata` 在 `asset_surface.py`）。

**三条共同的契约**：

- **状态码 201**：三条 `@Post(...)` 上都没有 `@HttpCode` ⇒ 落按方法取默认
  （POST 默认取 CREATED）——与本文件的 PATCH 两条（200）**不同**。
- **成功体恒 `{ok: true}`**。
- **body 上限 100KB**：三条都不在放宽名单里，共用本边界统一的 JSON 读取与解析闸；
  解析层拒收坏 JSON（`INVALID_JSON`）对本文件另两条同样生效。
  ⚠️ `remove-missing` **不使用任何 body 字段**，但仍**读取并校验 body**：读取闸
  （100KB 上限）与解析闸（JSON 语法）在这一条同样生效——超限回 413、坏 JSON 回
  400；省掉读取会让这两种情形退成 201（可观察的差别，不是洁癖）。
- **错误体：本族 400/500 都是"真句进体"**（与"真句只进日志"的一族相反；本族边界错误体
  按"真句进体"处理）：merge / remove 的一切失败都是 `BadRequestError(err.message)`
  ⇒ 400；**locate 多一档**——消息命中
  `/\b(ENOSPC|EIO|EACCES|EPERM|EROFS|EMFILE|ENFILE|SQLITE_BUSY)\b/` 时抛
  `InternalServerErrorException`（500），其余仍是 400。
  ⇒ 服务层把 **OSError 支**的机器名拼进消息（`asset_missing._node_error_message`），
  白名单才判得动；**sqlite 支**的消息不含码（`err.message`），`SQLITE_BUSY` 那格同样打不响。
- **DTO**：merge / locate 各一个单键 DTO（`candidateId` / `newPath`，都是
  `IsString` + `IsNotEmpty`）；**非对象 body 落 `should not be empty`**
  ——那是"属性缺失"那一格（装饰器**逆序应用**：`IsNotEmpty` 先于 `IsString`），
  与本文件 tags 那个 `each value …` 的落点不同（两个 DTO 的装饰器集不同，别互相套）。

**服务层与存储层**：三支的编排在 `canvas/asset_missing.py`；合并那一步要的
`clearCandidateRefs` ＋ 一个跨删改的复合事务口，补进
`canvas/vault_store/repo.py` / `canvas/vault.py`（理由见那两处 docstring）。

**接线**：本文件的 router 已经在 `server/app.py` 里那句
`app.include_router(asset_tags_router)` 挂着 ⇒ 不需要额外接线；下面两行只是记形状：

```python
from server.routers.asset_tags import router as asset_tags_router
app.include_router(asset_tags_router)
```

## 单条路由的契约

- body = `UpdateAssetTagsDto`：白名单唯一键 `tagIds`，
  `@IsArray() @IsString({each: true})`——**空数组合法**（"清掉全部标签"）。
- 出网体 `{ok: true, tagIds: [...]}`：`tagIds` 是**写后那一份**。
- id 走 URL；服务层会 trim（`assignment.assetId.trim()`）——两侧带空白
  的 id 会命中去空格后的资产行。
- **喂得动两个前端下游**：URL id + 响应 `tagIds` 能拼出 `[{id, tagIds}]`——
  `assetIndex.mergeAssetTagIds`（计数/筛选快照）与 `assetTagSync.requestAssetTagSync`
  （节点 `data.tagIds` 对应）都吃这个形状。

## 批量突变路由的契约

- body = `MutateAssetTagsBatchDto`：白名单三键
  `assetIds`（IsArray + ArrayNotEmpty + ArrayMaxSize(500) + IsString each）、
  `tagId`（IsString + IsNotEmpty）、`operation`（IsIn assign/remove）。
- 出网体 `{ok: true, updatedAssets: [{id, tagIds}, ...]}`：
  **每个入参资产一条**（哪怕没有实际变化）；`tagIds` 是写后那一份。
- **直接喂两个前端下游**：`updatedAssets` 就是 `{id, tagIds}[]` 形状。

## DTO 闸（本地，与 `assets.py` 的 `_create_text_asset_dto_message` 同一形态）

- 次序照 DTO 校验器（**先 whitelist 后逐个字段**）+ TS 装饰器**逆序应用**
  （从数组尾往前跑）：`assetIds` 上是 IsString(each) → ArrayMaxSize → ArrayNotEmpty →
  IsArray；`tagId` 上是 IsNotEmpty → IsString。
- 单条消息 → **第一条违规**（本边界约定）。
- `stripProtoKeys` 的三键（`__proto__` / `prototype` / `constructor`）在 whitelist
  **之前被静默剥掉**——带 `constructor` 键的 body 是合法的。
- 数组 body：whitelist 把下标当键 → `property 0 should not exist`。
- **以上各格全部经真跑校验管道证实**（DTO 类 + ValidationPipe +
  DTO 校验器 / 类型转换器）。
- 非对象/非数组 body（null/字符串/数字/布尔）：**JSON 请求体解析器的 strict 先拒**
  （首非空白字符不是 `{`/`[` 就抛 SyntaxError）——本路由在解析层对照这一格
  （回 `INVALID_JSON`；V8 的错误文案不可复现，记录在案）。空 body 是
  合法的 `{}`（JSON 请求体解析器 空 body 回 `{}`）。
- ⚠️ 本路由的 DTO 闸**没有**记录进 `dto_whitelist.WHITELIST_CHILDREN`——与 `assets.py` 同一处
  欠账（该文件不在本包允许清单），统一迁移时两处一起迁入。

## 错误体：本边界约定

这几格抛上游异常（体 `{statusCode, message, error}`、无 `code` 键）；
文案直接透传，形状走 `{code, message}`。本路由的码：400 → `INVALID_REQUEST`；
资产 404 → `ASSET_NOT_FOUND`；标签 404 → `CANVAS_TAG_NOT_FOUND`（复用
`canvas_tag_error_response`）；500 → `INTERNAL_ERROR`。

## body 上限：两条**不一样**（两条各落各的 parser）

- `PATCH /api/assets/tags/mutations/batch`：这条挂了**专用 parser**
  `createCanvasTagBatchJsonParser()`，上限
  `CANVAS_TAG_BATCH_JSON_LIMIT_BYTES = 1024*1024`（**1MB**）——本路由
  同值（`ASSET_TAGS_BATCH_MAX_BODY_BYTES`）。
- `PATCH /api/assets/:id/tags`：**不在任何放宽名单里**（放宽名单只挂
  `tags/batch` 与 `tags/mutations/batch` 两条），落全局 `app.use(json())` 默认兜底
  **100KB**——本路由同值（借 assets 路由的 100KB reader）。
- 超限都是 413 `{code: PAYLOAD_TOO_LARGE}`。

## ◐ 未建（本包范围外）

- `PATCH /api/assets/tags/batch`（批量**覆写**；渲染端路径表有
  `assetTagsBatch` 但无消费者）。服务层的 `update_asset_tags_batch` 已就位（单条
  路由内部走它），将来开这条只差一个装饰器。
"""

import json
import logging
import re
from typing import Any, Mapping

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from canvas.asset_missing import (
    locate_missing_asset,
    merge_missing_candidate,
    remove_missing_asset,
)
from canvas.asset_tags import (
    MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH,
    AssetTagAssetNotFoundError,
    AssetTagMetadataInvalidError,
    AssetTagRequestRejectedError,
    AssetTags,
)
from canvas.service import Canvas
from canvas.tag_registry import CanvasTagError
# JS `Object.keys` 的键序（下标样键在前）——本路由的本地 DTO 闸用它迭代白名单，
# 与 `check_dto_gate` 的键序一致（assets.py 同一条注释）。
from canvas.plugin_data import bucket_keys
# 与 assets.py 同一套边界常量（该文件在路由之间是安全的兄弟件）。body 读法两条各
# 归各的口径（见模块 docstring"body 上限"节）：单条 `:id/tags` 借 assets 那份 100KB
# reader（全局 json() 默认兜底）；批量突变是本模块自己的 1MB reader。
from server.routers.assets import (
    INVALID_JSON_CODE,
    INVALID_REQUEST_CODE,
    INTERNAL_ERROR_CODE,
    _read_body_within_text_asset_limit as _read_body_within_asset_tags_single_limit,
)

logger = logging.getLogger(__name__)

router = APIRouter()

UPDATE_ASSET_TAGS_PATH = "/api/assets/{asset_id}/tags"
MUTATE_ASSET_TAGS_BATCH_PATH = "/api/assets/tags/mutations/batch"
# missing 状态机三件（第四格 `api/assets/reconcile` 在
# `routers/assets_reconcile.py`）。
MERGE_CANDIDATE_PATH = "/api/assets/{asset_id}/merge-candidate"
REMOVE_MISSING_PATH = "/api/assets/{asset_id}/remove-missing"
LOCATE_MISSING_PATH = "/api/assets/{asset_id}/locate"

# POST 方法默认状态码（POST 默认 CREATED，**在处理器之前**）。
# 三条 `@Post` 都没有 `@HttpCode` ⇒ 就是 201
# ——与本文件那两条 PATCH（200）不同，别按"同族同码"套。
MISSING_ROUTE_STATUS_CODE = status.HTTP_201_CREATED

# locate 的 500 白名单（`/\b(ENOSPC|EIO|EACCES|EPERM|EROFS|EMFILE|ENFILE|SQLITE_BUSY)\b/`）。
# 判的是**消息文本**，不是 errno 字段——所以服务层要把机器名拼进消息
# （`asset_missing._node_error_message` 的 Why）。
LOCATE_STORAGE_ERROR_RE = re.compile(
    r"\b(ENOSPC|EIO|EACCES|EPERM|EROFS|EMFILE|ENFILE|SQLITE_BUSY)\b"
)

# 空 id 的手写 400。上游路由的 `:id` 段匹配不到空段，FastAPI 同理——
# 死代码分支，保留以守住契约。
ASSET_ID_PATH_PARAM_REQUIRED_MESSAGE = "缺少 asset id 路径参数"

ASSET_NOT_FOUND_CODE = "ASSET_NOT_FOUND"

# 批量突变路由的 body 上限：`CANVAS_TAG_BATCH_JSON_LIMIT_BYTES = 1024 * 1024`，
# 经 `createCanvasTagBatchJsonParser()` 挂在这条路由上。
ASSET_TAGS_BATCH_MAX_BODY_BYTES = 1024 * 1024

# `UpdateAssetTagsDto` 的白名单。
_UPDATE_ASSET_TAGS_WHITELIST = frozenset({"tagIds"})
# `MutateAssetTagsBatchDto` 的白名单。
_MUTATE_ASSET_TAGS_WHITELIST = frozenset({"assetIds", "tagId", "operation"})
# `MergeCandidateDto` 与 `LocateMissingDto`——各一个键，都是 `IsString` + `IsNotEmpty`。
_MERGE_CANDIDATE_WHITELIST = frozenset({"candidateId"})
_LOCATE_MISSING_WHITELIST = frozenset({"newPath"})

# `stripProtoKeys` 的三键：whitelist 之前被**静默剥掉**，不算未知字段。
_PROTO_KEYS = ("__proto__", "prototype", "constructor")

# DTO 校验器的默认消息（模板取自 DTO 校验器；
# 组装顺序经真跑校验管道证实，见模块 docstring）。
_EACH_VALUE_ASSET_IDS_MESSAGE = "each value in assetIds must be a string"
_EACH_VALUE_TAG_IDS_MESSAGE = "each value in tagIds must be a string"


def _service(request: Request) -> Canvas:
    """这个 app 上那**唯一**一个画布服务（assets.py 的同名助手同一理由）。"""
    return request.app.state.canvas_service


def _asset_tags_service(request: Request) -> AssetTags:
    """资产标签服务——每请求现建（无共享可变状态；`Vault` 是它的存储面）。"""
    return AssetTags(_service(request).vault)


def _bad_request(message: str) -> JSONResponse:
    """400 的体：`{code, message}`（本边界约定，见模块 docstring）。"""
    return JSONResponse(status_code=400, content={"code": INVALID_REQUEST_CODE, "message": message})


def _not_found(message: str) -> JSONResponse:
    """404 的体：`{code, message}`。"""
    return JSONResponse(status_code=404, content={"code": ASSET_NOT_FOUND_CODE, "message": message})


def _server_error(message: str) -> JSONResponse:
    """500 的体：`{code, message}`；调用方负责先记 error 日志。"""
    return JSONResponse(status_code=500, content={"code": INTERNAL_ERROR_CODE, "message": message})


def _invalid_json() -> JSONResponse:
    """JSON 请求体解析器 strict 那一格的 400（见模块 docstring；V8 文案不可复现）。"""
    return JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})


def _decode_body(raw: bytes | None) -> Any:
    """JSON 请求体解析器 json() 的解析面（strict 默认开）。

    空 body → `{}`（JSON 请求体解析器 空 body 回 `{}`）；
    解析失败、或解析值不是对象/数组（null / 字符串 / 数字 / 布尔 body——等价于
    首非空白字符不是 `{`/`[`）→ `None`（调用方回 `_invalid_json`）。
    """
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, (dict, list)):
        return None
    return payload


def _strip_proto_keys(value: Any) -> None:
    """`stripProtoKeys` 的 JSON 面：三键剥掉、其余值递归。"""
    if isinstance(value, dict):
        for key in _PROTO_KEYS:
            value.pop(key, None)
        for nested in value.values():
            _strip_proto_keys(nested)
    elif isinstance(value, list):
        for nested in value:
            _strip_proto_keys(nested)


async def _read_body_within_asset_tags_batch_limit(request: Request) -> bytes | None:
    """读完整 body；超过 1MB 上限回 `None`（调用方回 413）。

    Why 逐块累计而不是只看 `content-length`：头**可以没有**（分块传输）——只看头的
    实现对分块请求不设防（`app._read_body_within_limit` 同一句 Why，那里是 16MB 口径）。

    ⚠️ 与 assets 路由那个 100KB reader 是同一段机械的第二份：`assets.py` 不在本路由的
    改动范围，且两条路由**本来就不是同一个口径**（1MB 专用 parser vs 100KB
    默认兜底）——参数化反而会把两个不同的真相压成同一个变量。
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > ASSET_TAGS_BATCH_MAX_BODY_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _first_unknown_key(payload: Mapping[str, Any], whitelist: frozenset[str]) -> str | None:
    """whitelist 的第一条违规键；无违规回 `None`。"""
    for key in bucket_keys(payload):
        if key not in whitelist:
            return key
    return None


def _update_asset_tags_dto_message(payload: Any) -> str | None:
    """`UpdateAssetTagsDto` + 全局管道的校验；违规回**第一句**，合规回 `None`。

    次序照 DTO 校验器（whitelist 先于逐个字段）+ 装饰器逆序应用
    （`tagIds` 上 IsString(each) 先、IsArray 后）。数组 body 与非对象 body 各格经
    真跑校验管道逐例证实。
    """
    if isinstance(payload, list):
        # 非空数组：whitelist 把下标当键；空数组没有键，掉进逐个字段。
        if payload:
            return "property 0 should not exist"
        return _EACH_VALUE_TAG_IDS_MESSAGE
    if not isinstance(payload, dict):
        # 原始类型 / null：plainToInstance 得到无键实例 → 与 {} 走同一分支（真跑证实）。
        return _EACH_VALUE_TAG_IDS_MESSAGE
    _strip_proto_keys(payload)
    unknown = _first_unknown_key(payload, _UPDATE_ASSET_TAGS_WHITELIST)
    if unknown is not None:
        return f"property {unknown} should not exist"
    tag_ids = payload.get("tagIds")
    if isinstance(tag_ids, list):
        if any(not isinstance(item, str) for item in tag_ids):
            return _EACH_VALUE_TAG_IDS_MESSAGE
        return None
    if not isinstance(tag_ids, str):
        return _EACH_VALUE_TAG_IDS_MESSAGE
    # 字符串过得了 IsString(each) 的非数组分支，但过不了 IsArray。
    return "tagIds must be an array"


def _mutate_asset_tags_dto_message(payload: Any) -> str | None:
    """`MutateAssetTagsBatchDto` + 全局管道的校验；违规回**第一句**，合规回 `None`。

    装饰器逆序应用：`assetIds` = IsString(each) → ArrayMaxSize → ArrayNotEmpty →
    IsArray；`tagId` = IsNotEmpty → IsString；`operation` = IsIn。各格经真跑校验
    管道逐例证实。
    """
    if isinstance(payload, list):
        if payload:
            return "property 0 should not exist"
        return _EACH_VALUE_ASSET_IDS_MESSAGE
    if not isinstance(payload, dict):
        return _EACH_VALUE_ASSET_IDS_MESSAGE
    _strip_proto_keys(payload)
    unknown = _first_unknown_key(payload, _MUTATE_ASSET_TAGS_WHITELIST)
    if unknown is not None:
        return f"property {unknown} should not exist"
    asset_ids = payload.get("assetIds")
    if isinstance(asset_ids, list):
        if any(not isinstance(item, str) for item in asset_ids):
            return _EACH_VALUE_ASSET_IDS_MESSAGE
        if len(asset_ids) > MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH:
            return (
                "assetIds must contain no more than "
                f"{MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH} elements"
            )
        if not asset_ids:
            return "assetIds should not be empty"
    else:
        if not isinstance(asset_ids, str):
            return _EACH_VALUE_ASSET_IDS_MESSAGE
        return (
            "assetIds must contain no more than "
            f"{MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH} elements"
        )
    tag_id = payload.get("tagId")
    if tag_id is None or tag_id == "":
        return "tagId should not be empty"
    if not isinstance(tag_id, str):
        return "tagId must be a string"
    operation = payload.get("operation")
    if operation not in ("assign", "remove"):
        return "operation must be one of the following values: assign, remove"
    return None


def _single_string_property_dto_message(
    payload: Any, whitelist: frozenset[str], key: str
) -> str | None:
    """单键 `IsString` + `IsNotEmpty` DTO 的校验；违规回**第一句**，合规回 `None`。

    `MergeCandidateDto`（`candidateId`）与 `LocateMissingDto`（`newPath`）**同一个形状**
    （两块的定义相同），所以共用一个闸——两个键名只在消息里出现。

    次序照 DTO 校验器（whitelist 先于逐个字段）＋ 装饰器**逆序应用**
    （`@IsString() @IsNotEmpty()` ⇒ `IsNotEmpty` 先跑）：属性缺失 / `null` / 空串都落在
    `should not be empty`，其余非串值才落 `must be a string`。
    ⚠️ 非对象 body（原始类型 / 数组）拿到的是**无键实例** ⇒ 与"属性缺失"落同一分支
    （`should not be empty`）——这与本文件 tags 那个 `each value in tagIds must be a
    string` **不是同一格**：那边 `IsString({each: true})` 排在 `IsArray` 前，
    两个 DTO 的装饰器集不同，别互相套。
    """
    if isinstance(payload, list):
        # 非空数组：whitelist 把下标当键；空数组没有键，掉进逐个字段。
        if payload:
            return "property 0 should not exist"
        return f"{key} should not be empty"
    if not isinstance(payload, dict):
        return f"{key} should not be empty"
    _strip_proto_keys(payload)
    unknown = _first_unknown_key(payload, whitelist)
    if unknown is not None:
        return f"property {unknown} should not exist"
    value = payload.get(key)
    if value is None or value == "":
        return f"{key} should not be empty"
    if not isinstance(value, str):
        return f"{key} must be a string"
    return None


def _asset_tags_failure(error: BaseException) -> JSONResponse:
    """服务层的失败 → 边界体。标签族走 `canvas_tag_error_response`（复用 409 结构
    与 500 记日志），资产族在这里就地收。"""
    if isinstance(error, AssetTagRequestRejectedError):
        return _bad_request(str(error))
    if isinstance(error, AssetTagAssetNotFoundError):
        return _not_found(str(error))
    if isinstance(error, AssetTagMetadataInvalidError):
        logger.error("asset tags write failed", exc_info=True)
        return _server_error(str(error))
    if isinstance(error, CanvasTagError):
        from server.app import canvas_tag_error_response

        return canvas_tag_error_response(error)
    logger.error("asset tags route failed", exc_info=True)
    return _server_error(str(error))


@router.patch(UPDATE_ASSET_TAGS_PATH)
async def update_asset_tags_route(request: Request, asset_id: str) -> Any:
    """`PATCH /api/assets/:id/tags` → 200 `{ok, tagIds}`。"""
    if not asset_id:
        # 空 id 的手写 400；`{asset_id}` 匹配不到空段——死代码分支。
        return _bad_request(ASSET_ID_PATH_PARAM_REQUIRED_MESSAGE)
    # 100KB：这条不在放宽名单里（放宽名单只挂 tags/batch 两条），
    # 落全局 json() 默认兜底。
    raw = await _read_body_within_asset_tags_single_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    payload = _decode_body(raw)
    if payload is None:
        return _invalid_json()
    message = _update_asset_tags_dto_message(payload)
    if message is not None:
        return _bad_request(message)
    try:
        result = _asset_tags_service(request).update_asset_tags(
            asset_id, payload["tagIds"]
        )
    except Exception as error:  # noqa: BLE001 — 这一格是上游异常族 → 边界体
        return _asset_tags_failure(error)
    return result


@router.patch(MUTATE_ASSET_TAGS_BATCH_PATH)
async def mutate_asset_tags_route(request: Request) -> Any:
    """`PATCH /api/assets/tags/mutations/batch` → 200 `{ok, updatedAssets}`。"""
    # 1MB：这条挂了专用 parser。
    raw = await _read_body_within_asset_tags_batch_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    payload = _decode_body(raw)
    if payload is None:
        return _invalid_json()
    message = _mutate_asset_tags_dto_message(payload)
    if message is not None:
        return _bad_request(message)
    try:
        result = _asset_tags_service(request).mutate_asset_tags_batch(payload)
    except Exception as error:  # noqa: BLE001 — 这一格是上游异常族 → 边界体
        return _asset_tags_failure(error)
    return result


@router.post(MERGE_CANDIDATE_PATH, status_code=MISSING_ROUTE_STATUS_CODE)
async def merge_candidate_route(request: Request, asset_id: str) -> Any:
    """`POST /api/assets/:id/merge-candidate` → 201 `{ok: true}`。

    流程：空 id 先回手写 400；解析 body、过单键 DTO 闸；调用
    `merge_missing_candidate`，**一切失败都是 400**（服务层的每一族异常都翻成
    `BadRequestError`，失败消息直接进体）——本边界只换错误体的形状
    （`{code, message}`）。
    """
    if not asset_id:
        # 空 id 的手写 400；`{asset_id}` 匹配不到空段——死代码分支。
        return _bad_request(ASSET_ID_PATH_PARAM_REQUIRED_MESSAGE)
    raw = await _read_body_within_asset_tags_single_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    payload = _decode_body(raw)
    if payload is None:
        return _invalid_json()
    message = _single_string_property_dto_message(
        payload, _MERGE_CANDIDATE_WHITELIST, "candidateId"
    )
    if message is not None:
        return _bad_request(message)
    try:
        merge_missing_candidate(_service(request).vault, asset_id, payload["candidateId"])
    except Exception as error:  # noqa: BLE001 — 这一格是 `catch → BadRequestError`
        return _bad_request(str(error))
    return {"ok": True}


@router.post(REMOVE_MISSING_PATH, status_code=MISSING_ROUTE_STATUS_CODE)
async def remove_missing_route(request: Request, asset_id: str) -> Any:
    """`POST /api/assets/:id/remove-missing` → 201 `{ok: true}`。

    **这条不使用任何 body 字段**——没有字段表可校验。但本边界所有 JSON 路由共用的
    读取闸与解析闸对它同样生效：读取超 100KB 回 413、坏 JSON 回 400。所以这一条
    **也读 body（读完即丢）**——省掉这一步，那两格会退成 201（可观察的差别）。
    """
    if not asset_id:
        # 空 id 的手写 400，同 merge 那条。
        return _bad_request(ASSET_ID_PATH_PARAM_REQUIRED_MESSAGE)
    raw = await _read_body_within_asset_tags_single_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    if _decode_body(raw) is None:
        return _invalid_json()
    try:
        remove_missing_asset(_service(request).vault, asset_id)
    except Exception as error:  # noqa: BLE001 — 这一格是 `catch → BadRequestError`
        return _bad_request(str(error))
    return {"ok": True}


@router.post(LOCATE_MISSING_PATH, status_code=MISSING_ROUTE_STATUS_CODE)
async def locate_missing_route(request: Request, asset_id: str) -> Any:
    """`POST /api/assets/:id/locate` → 201 `{ok: true}`。

    路径算术的两支（区外、区内）在服务层（`canvas/asset_missing.locate_missing_asset`）；
    这一层只负责**错误分档**：消息命中存储错误白名单 → 500（记一条 error 日志），
    其余 → 400。

    ★ 两档的**消息都是真句**（直接进体，不只进日志）。
    """
    if not asset_id:
        # 空 id 的手写 400，同另两条。
        return _bad_request(ASSET_ID_PATH_PARAM_REQUIRED_MESSAGE)
    raw = await _read_body_within_asset_tags_single_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    payload = _decode_body(raw)
    if payload is None:
        return _invalid_json()
    message = _single_string_property_dto_message(payload, _LOCATE_MISSING_WHITELIST, "newPath")
    if message is not None:
        return _bad_request(message)
    service = _service(request)
    try:
        locate_missing_asset(
            service.vault, service.workspace_dir, asset_id, payload["newPath"]
        )
    except Exception as error:  # noqa: BLE001 — 这一格是"白名单 500、其余 400"
        text = str(error)
        if LOCATE_STORAGE_ERROR_RE.search(text):
            logger.error("asset locate route failed", exc_info=True)
            return _server_error(text)
        return _bad_request(text)
    return {"ok": True}


__all__ = [
    "ASSET_NOT_FOUND_CODE",
    "ASSET_ID_PATH_PARAM_REQUIRED_MESSAGE",
    "ASSET_TAGS_BATCH_MAX_BODY_BYTES",
    "LOCATE_MISSING_PATH",
    "LOCATE_STORAGE_ERROR_RE",
    "MERGE_CANDIDATE_PATH",
    "MISSING_ROUTE_STATUS_CODE",
    "MUTATE_ASSET_TAGS_BATCH_PATH",
    "REMOVE_MISSING_PATH",
    "UPDATE_ASSET_TAGS_PATH",
    "locate_missing_route",
    "merge_candidate_route",
    "mutate_asset_tags_route",
    "remove_missing_route",
    "router",
    "update_asset_tags_route",
]
