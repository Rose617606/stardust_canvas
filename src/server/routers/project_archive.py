r"""项目归档网关：五条基础路由 + 两条 zip 路由。

## 五条基础路由

| # | 路由 | 状态码 | 行为 |
|---|---|---|---|
| 1 | `POST api/projects/archive/prepare-export` | **201** | 为工作区 vault 建快照 |
| 2 | `POST api/projects/archive/export` | **201** | 导出会话数据（本实现恒空支） |
| 3 | `POST api/projects/archive/asset-hashes` | **201** | 回资产路径 → 去重键 |
| 4 | `POST api/projects/archive/import` | **201** | 导入会话数据 |
| 5 | `POST api/projects/archive/rewrite-vault-paths` | **201** | 改写 vault 内的路径 |

五条都显式写 `status_code=201`：本 API 契约约定成功码为 201
（FastAPI 的 POST 默认是 200，不写就错一格）。

## zip 两条

| # | 路由 | 状态码 |
|---|---|---|
| 6 | `POST api/projects/archive/export-zip` | **200** |
| 7 | `POST api/projects/archive/import-zip` | **200** |

zip 的打包/解包由本仓服务层（`canvas/archive_bundler.py`）完成，这两条路由是它的
HTTP 出口；与基础五条相比有三处行为差别：

1. **成功码 200 而非 201**：五条的 201 表示"创建了某个资源"；
   本两条不是这个含义（一条产出文件、一条解包）⇒ 用 FastAPI 的 POST 默认 200。
2. **"宽收"＋无 whitelist**：五条的 DTO 闸是 whitelist ＋ 按字段校验；
   本两条**忽略多余的键**，只对真读的那几个键做型别/空串校验
   （复用同一套 `@IsOptional/@IsString/@IsNotEmpty` 语义，见 `_fields_first_message`）。
   两道各显式挡 `isinstance(body, Mapping)`（数组/标量体不许走到取值那一格）。
3. **直调服务层**：`canvas/archive_bundler.py` 的两个函数（同进程），**不走 HTTP**——
   与五条直调 `vault_archive` 同一形态。

**body 上限**：两条都落**100kb 那一档**（`ARCHIVE_JSON_LIMIT_BYTES`）——它们只带路径
（`destPath` / `zipPath` / `destDir`），不像五条里的 `/import` 那样在 body 里扛一整个
会话 payload（那才是 256mb 档的由来）。上传口开放后，那条路由再按需切档。

**`appVersion`**：后端没有外部传入的应用版本 ⇒ 用本仓版本号兜底
（`ARCHIVE_APP_VERSION`，与 `pyproject.toml` 同值）。

## 服务层

在 `canvas/vault_archive.py`（快照 / 哈希行源 / 选键 / 导出空支 / 导入空支 / 路径改写）；
本模块的五个方法体只做路由层：错配/异常的取码、日志、出网体。

## body 上限：四条落默认 100kb，import 落 256mb

`/api/projects/archive/import` 是 `app.py` 里**显式放宽**的一条
（`_body_parser_mounts` 的 `_ARCHIVE_IMPORT_JSON_LIMIT_BYTES` 条目）。其余四条
不在任何放宽名单里 ⇒ 落全局默认兜底 = **100kb + strict**
（`lease_heartbeat` / `assets` 两族同一条口径）。

## DTO 闸

五组字段定义（`_PREPARE_EXPORT_FIELDS`、`_EXPORT_FIELDS`、`_ASSET_HASHES_FIELDS`、
`_IMPORT_FIELDS`、`_REWRITE_FIELDS`）与带 DTO 声明的路由同口径
（未知键闸 + 逐字段校验）。**本路由的闸没有加入 `dto_whitelist.WHITELIST_CHILDREN`**——
闸在本地实现，键序用 `canvas.plugin_data` 的公开 `bucket_keys`、保留键名单用
`server.dto_whitelist` 的 `PROTOTYPE_BLIND_KEYS`；行为与 `check_dto_gate` 一致（同类实现三处：
`lease_heartbeat.py`、`assets.py`、`asset_tags.py`）。

两条固定次序：

- **whitelist（未知键）先于按字段校验**；
- 字段内消息 = **声明序的倒序**（装饰器从最后一个声明开始执行）。

## 错误体：本边界约定

错误体一律 `{code, message}`、`message` 单条字符串。
本模块的码：400 → `INVALID_REQUEST`；500 → `INTERNAL_ERROR`；503 →
`OPENCODE_SESSION_STORE_UNAVAILABLE`（会话存储缺位时使用）。

## 行为说明

1. **export 恒空支**：`payload` 恒 `null`（本仓无 OpenCode 库；`null` 表示无会话可打包）。
2. **import 非空 sessions ⇒ 503** `OPENCODE_SESSION_STORE_UNAVAILABLE`——**不静默假成功**；
   `sessions` 缺失/非数组同归此支。
3. **asset-hashes 不使用 `row.full_hash`**：本仓该值只进 `metadata`、不占行键。
4. **rewrite 自开连接**：`sqlite3.connect` 另开一条独立连接。
5. **404**：本族**没有 404 支**（五条的出口只有 201/400/413/500/503）。

## 接线（在 `app.py` 中）

```python
# 导入（挨着 `from server.routers.project_assets import router as project_assets_router`）：
from server.routers.project_archive import router as project_archive_router
# 注册（挨着 `app.include_router(project_assets_router)`）：
app.include_router(project_archive_router)
```

本 router 不依赖服务实例参数（工作区根与 vault 都从 `request.app.state.canvas_service`
取，与 `project_assets` / `asset_surface` 一样），所以**直接挂 `router`**。
"""

from __future__ import annotations

import asyncio
import logging
import os
import posixpath
import uuid
from typing import Any, Final, Mapping

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from canvas import archive_bundler, internal_storage, vault_archive
from canvas.plugin_data import bucket_keys
from server.dto_whitelist import PROTOTYPE_BLIND_KEYS
# body 读法 = 100KB（全局 body 解析的默认兜底）——复用 `assets.py` 的 reader，
# 与 `asset_surface.py` 的复用方式相同（路由之间是安全的兄弟件）。
from server.routers.assets import (
    INTERNAL_ERROR_CODE,
    INVALID_JSON_CODE,
    INVALID_REQUEST_CODE,
    _read_body_within_text_asset_limit as _read_body_within_archive_limit,
)
# strict 解析层复用 `asset_tags.py` 的实现（`asset_surface.py` 同样复用）。
from server.routers.asset_tags import _decode_body

# 本族日志器名：与 API 资源名一致，日志行可按 "ProjectArchive" 过滤。
_ARCHIVE_LOGGER: Final = logging.getLogger("ProjectArchive")

logger = logging.getLogger(__name__)

router = APIRouter()

PREPARE_EXPORT_PATH: Final = "/api/projects/archive/prepare-export"
EXPORT_PATH: Final = "/api/projects/archive/export"
ASSET_HASHES_PATH: Final = "/api/projects/archive/asset-hashes"
IMPORT_PATH: Final = "/api/projects/archive/import"
REWRITE_VAULT_PATHS_PATH: Final = "/api/projects/archive/rewrite-vault-paths"

# zip 两条：打包/解包由本仓 `canvas/archive_bundler.py` 提供。
EXPORT_ZIP_PATH: Final = "/api/projects/archive/export-zip"
IMPORT_ZIP_PATH: Final = "/api/projects/archive/import-zip"

# 五条都恒 201（显式声明，见模块 docstring）。
ARCHIVE_SUCCESS_STATUS_CODE: Final = 201
# zip 两条恒 **200**：本两条没有"创建了某个资源"的语义
# （一条产出文件、一条解包），用 FastAPI 的 POST 默认 200。
ARCHIVE_ZIP_SUCCESS_STATUS_CODE: Final = 200

# 导出 manifest 的 `appVersion`：后端没有外部传入的应用版本 ⇒ 用本仓版本号
# 兜底（与 `pyproject.toml` 的 `version` 同值）。
ARCHIVE_APP_VERSION: Final = "0.4.0"

# zip 两条的"宽收"闸（见模块 docstring 的 "zip 两条" 一节）。
BODY_MUST_BE_OBJECT_MESSAGE: Final = "body must be an object"

# 四条默认 100kb（全局 body 解析器的默认兜底）。★**单源钉**：
# 这个值必须与 `app.py` 的 `_DEFAULT_JSON_BODY_LIMIT_BYTES` 同值，
# 且与四条路由实际借用的 reader 上限同值——`tests/server/test_project_archive_routes.py`
# 有一条断言把三方钉住（防漂）。
ARCHIVE_JSON_LIMIT_BYTES: Final = 100 * 1024
# import 的 256mb（与 `app.py` 的 `_ARCHIVE_IMPORT_JSON_LIMIT_BYTES` 同值——那边是挂载用的，
# 这边是裸 app 下的读闸，两个来源同一个真相，谁改了另一个要跟着改）。
ARCHIVE_IMPORT_JSON_LIMIT_BYTES: Final = 256 * 1024 * 1024

# 快照的目录段：底目录跟当前写开关，`.tmp` 固定。
SNAPSHOT_DIR_PARTS: Final = (internal_storage.WRITE_INTERNAL_DIR_NAME, ".tmp")
SNAPSHOT_FILE_PREFIX: Final = "vault-snapshot-"
SNAPSHOT_FILE_SUFFIX: Final = ".sqlite"

# 503 的码：会话存储缺位时使用（见模块 docstring 的行为说明第 2 条）。
OPENCODE_SESSION_STORE_UNAVAILABLE_CODE: Final = "OPENCODE_SESSION_STORE_UNAVAILABLE"

# 解包目录落在工作区内时单独给码：前端据此给可读提示
# （仍是 `{code, message}` 错误体；200/400 的状态码语义不变）。
IMPORT_DEST_INSIDE_WORKSPACE_CODE: Final = "IMPORT_DEST_INSIDE_WORKSPACE"

# 路由自身的前置闸文案——与 DTO `@IsObject()` 的默认模板同句。
PAYLOAD_MUST_BE_OBJECT_MESSAGE: Final = "payload must be an object"


def _service(request: Request) -> Any:
    """这个 app 上那**唯一**一个画布服务（`assets.py` 的 `_service` 同一理由）。"""
    return request.app.state.canvas_service


def _bad_request(message: str) -> JSONResponse:
    """400 ＋ `INVALID_REQUEST`：请求本身不合法（本边界最常用的一格）。"""
    body = {"code": INVALID_REQUEST_CODE, "message": message}
    return JSONResponse(status_code=400, content=body)


def _bad_request_with_code(code: str, message: str) -> JSONResponse:
    """400，但把通用码换成前端可识别的具体码（体仍是 `{code, message}`）。"""
    body = {"code": code, "message": message}
    return JSONResponse(status_code=400, content=body)


def _server_error(message: str, error: BaseException | None = None) -> JSONResponse:
    """500。"""
    body = {"code": INTERNAL_ERROR_CODE, "message": message}
    return JSONResponse(status_code=500, content=body)


def _service_unavailable(message: str) -> JSONResponse:
    """503 ＋ `OPENCODE_SESSION_STORE_UNAVAILABLE`：本构建没有会话存储。"""
    body = {"code": OPENCODE_SESSION_STORE_UNAVAILABLE_CODE, "message": message}
    return JSONResponse(status_code=503, content=body)


def _invalid_json() -> JSONResponse:
    """400 且只有码：解析器的原始文案不外露，所以体里**没有 message 键**。"""
    return JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})


# ── DTO 闸：五个 DTO 的白名单与校验器（字段定义见下方常量）────────────────
#
# 每个字段写成 `(名字, 装饰器声明序)`——**声明序**，执行序在这里取反（见模块
# docstring 的"字段内消息 = 声明序的倒序"）。

_IS_STRING: Final = "is_string"
_IS_NOT_EMPTY: Final = "is_not_empty"
_IS_OBJECT: Final = "is_object"
_IS_ARRAY: Final = "is_array"
_IS_OPTIONAL: Final = "is_optional"

_MUST_BE_STRING: Final = "{property} must be a string"
_SHOULD_NOT_BE_EMPTY: Final = "{property} should not be empty"
_MUST_BE_OBJECT: Final = "{property} must be an object"
_MUST_BE_ARRAY: Final = "{property} must be an array"
_UNKNOWN_PROPERTY: Final = "property {property} should not exist"

# JS 的 `undefined`：区分"键不存在"与"键存在且为 null"（`isNotEmpty` 对两者都算空，
# 但 `@IsOptional` 的放行与 `format` 的文案要分开处理）。
_JS_UNDEFINED: Final = object()

# `dir` 字段三处同形：prepare-export、asset-hashes、export 三个请求体。
_DIR_FIELD: Final = ("dir", (_IS_STRING, _IS_NOT_EMPTY))

_PREPARE_EXPORT_FIELDS: Final = (_DIR_FIELD,)
_EXPORT_FIELDS: Final = (
    _DIR_FIELD,  # 与 prepare-export / asset-hashes 同形
    ("sessionId", (_IS_OPTIONAL, _IS_STRING, _IS_NOT_EMPTY)),  # 可选；非空字符串
)
_ASSET_HASHES_FIELDS: Final = (_DIR_FIELD,)
_IMPORT_FIELDS: Final = (
    ("payload", (_IS_OBJECT,)),  # 必须是对象
    ("oldDir", (_IS_STRING, _IS_NOT_EMPTY)),  # 非空字符串
    ("newDir", (_IS_STRING, _IS_NOT_EMPTY)),  # 非空字符串
    ("dbPath", (_IS_OPTIONAL, _IS_STRING, _IS_NOT_EMPTY)),  # 可选；非空字符串
)
_REWRITE_FIELDS: Final = (
    ("vaultDbPath", (_IS_STRING, _IS_NOT_EMPTY)),  # 非空字符串
    ("renames", (_IS_ARRAY,)),  # 只验是数组，元素形状在实现里软跳
)


def _is_not_empty(value: Any) -> bool:
    """`isNotEmpty`：`value !== '' && value !== null && value !== undefined`
    （`0` / `false` / `[]` / `{}` 都算**非空**）。"""
    return value is not _JS_UNDEFINED and value is not None and value != ""


def _is_string(value: Any) -> bool:
    """`isString`：`typeof value === "string"`（JSON 里只有这一种形态）。"""
    return isinstance(value, str)


def _is_object(value: Any) -> bool:
    """`@IsObject()`：非 null 的对象且**不是数组**
    （数组不满足对象判定，消息为 `{property} must be an object`）。"""
    return value is not _JS_UNDEFINED and value is not None and isinstance(value, Mapping)


def _is_array(value: Any) -> bool:
    """`isArray`：`Array.isArray(value)`。"""
    return isinstance(value, list)


_VALIDATORS: Final[Mapping[str, Any]] = {
    _IS_STRING: _is_string,
    _IS_NOT_EMPTY: _is_not_empty,
    _IS_OBJECT: _is_object,
    _IS_ARRAY: _is_array,
}
_MESSAGE_TEMPLATES: Final[Mapping[str, str]] = {
    _IS_STRING: _MUST_BE_STRING,
    _IS_NOT_EMPTY: _SHOULD_NOT_BE_EMPTY,
    _IS_OBJECT: _MUST_BE_OBJECT,
    _IS_ARRAY: _MUST_BE_ARRAY,
}


def _payload_keys(payload: Any) -> tuple[str, ...]:
    """`Object.keys(body)` 的键（含次序）——`whitelist` 迭代的就是它。

    | payload | `Object.keys` | 这里 |
    |---|---|---|
    | 对象 | 自有键，下标样键排前面 | `bucket_keys` |
    | 数组 | `["0","1",…]` | `str(index)` 升序 |
    | 其余 | —— | 空表（**走不到**：strict 解析层就拒了，见模块 docstring） |
    """
    if isinstance(payload, Mapping):
        return tuple(bucket_keys(payload))
    if isinstance(payload, list):
        return tuple(str(index) for index in range(len(payload)))
    return ()


def _field_value(payload: Any, name: str) -> Any:
    """`payload[name]` 的读法：缺键给 `undefined` 哨兵（数组/原始值同样处理）。"""
    if isinstance(payload, Mapping) and name in payload:
        return payload[name]
    return _JS_UNDEFINED


def _field_messages(name: str, value: Any, decorators: tuple[str, ...]) -> list[str]:
    """一个字段上的消息，**按管道里的执行序**（= `decorators` 的倒序）。

    `@IsOptional()` 不是校验器而是**条件**（`value !== null && value !== undefined`
    才继续跑别的）——它不产消息，但决定这个字段整段跳过。
    """
    if _IS_OPTIONAL in decorators and (value is _JS_UNDEFINED or value is None):
        return []
    messages: list[str] = []
    for decorator in reversed(decorators):
        if decorator == _IS_OPTIONAL:
            continue
        if not _VALIDATORS[decorator](value):
            messages.append(_MESSAGE_TEMPLATES[decorator].format(property=name))
    return messages


def _fields_first_message(
    fields: tuple[tuple[str, tuple[str, ...]], ...], payload: Any
) -> str | None:
    """只跑**按字段校验**那一半；违规回第一条消息，合规回 `None`。

    Why 拆出来：五条的 DTO 闸分「whitelist ＋ 按字段校验」两半，
    而 zip 两条是"宽收"——忽略多余的键、不做 whitelist。两处共用的是**同一套
    字段校验语义**（`@IsOptional` 的放行、消息模板、字段内执行序），只有 whitelist
    那一半是五条独有 ⇒ 拆开后各取所需，不把同一套规则写两遍。
    """
    messages: list[str] = []
    for name, decorators in fields:
        messages.extend(_field_messages(name, _field_value(payload, name), decorators))
    return messages[0] if messages else None


def _dto_first_message(
    fields: tuple[tuple[str, tuple[str, ...]], ...], payload: Any
) -> str | None:
    """执行白名单与按字段校验；违规回**第一条**消息，合规回 `None`。

    次序：**whitelist 先于按字段校验**，字段按 `fields` 的声明序、字段内按
    执行序。本边界的 `message` 是单条字符串，取候选消息的第一条
    （`app.py` 的其他路由族同样取首条）。
    """
    messages: list[str] = []
    allowed = frozenset(name for name, _decorators in fields)
    for key in _payload_keys(payload):
        if key not in allowed and key not in PROTOTYPE_BLIND_KEYS:
            messages.append(_UNKNOWN_PROPERTY.format(property=key))
    field_message = _fields_first_message(fields, payload)
    if field_message is not None:
        messages.append(field_message)
    return messages[0] if messages else None


# ── body 读闸 ───────────────────────────────────────────────────────────


async def _read_body_within_import_limit(request: Request) -> bytes | None:
    """读完整 body；超过 256MB 上限回 `None`（调用方回 413）。

    Why 逐块累计而不是只看 `content-length`：头**可以没有**（分块传输）——只看头的
    实现对分块请求不设防（`app._read_body_within_limit` 同一句 Why）。

    ⚠️ 与 `assets.py` 那个 100KB reader 是同一段机械的又一份：两条路由本来就不是
    同一个口径（256mb 专用 parser vs 100kb 默认兜底），参数化会把两个不同的真相
    压成同一个变量（`asset_tags.py` 有同样的取舍）。
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > ARCHIVE_IMPORT_JSON_LIMIT_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _oversized_body_response() -> JSONResponse:
    """413。构造器在 `server.app`（函数内导入以避开循环依赖）。"""
    from server.app import _payload_too_large

    return _payload_too_large()


async def _read_validated_body(
    request: Request,
    reader: Any,
    fields: tuple[tuple[str, tuple[str, ...]], ...],
) -> tuple[Any, JSONResponse | None]:
    """读体 → 解 JSON → 过 DTO 闸；任一格不放行就返回 `(None, 该回的响应)`。

    三格的先后是契约：体积超限（413）先于 JSON 语法（400），语法先于字段
    校验（400）。正常路径返回 `(body, None)`。
    """
    raw = await reader(request)
    if raw is None:
        return None, _oversized_body_response()
    body = _decode_body(raw)
    if body is None:
        return None, _invalid_json()
    rejection = _dto_first_message(fields, body)
    if rejection is not None:
        return None, _bad_request(rejection)
    return body, None


# ── ① `POST api/projects/archive/prepare-export` ─────────────────────────


@router.post(PREPARE_EXPORT_PATH, status_code=ARCHIVE_SUCCESS_STATUS_CODE)
async def prepare_export_route(request: Request) -> Any:
    """工作区 vault 快照：`{dir}` ⇒ 201 `{snapshotRelPath, sizeBytes}`。

    常规快照落 `<写开关目录>/.tmp/vault-snapshot-<uuid>.sqlite`。
    工作区不符 ⇒ 400；其余失败 ⇒ 500；两句都带 `资产库快照失败：` 前缀。
    """
    body, rejection = await _read_validated_body(
        request, _read_body_within_archive_limit, _PREPARE_EXPORT_FIELDS
    )
    if rejection is not None:
        return rejection

    directory = body["dir"]
    snapshot_name = f"{SNAPSHOT_FILE_PREFIX}{uuid.uuid4()}{SNAPSHOT_FILE_SUFFIX}"
    relative_path = posixpath.join(*SNAPSHOT_DIR_PARTS, snapshot_name)
    # normpath 归一路径（消冗余分隔符、解 `.`/`..`），再拼成绝对路径。
    snapshot_path = os.path.normpath(os.path.join(directory, relative_path))
    try:
        # snapshot_vault 持 vault 全局写锁跑 VACUUM INTO；直跑会让事件循环在持锁
        # 期间整段停摆，所以交给 worker 线程。
        snapshot = await asyncio.to_thread(
            vault_archive.snapshot_vault, _service(request), snapshot_path, directory
        )
    except Exception as error:  # noqa: BLE001 — 这一格按异常类型取码，其余全 500
        detail = str(error)
        _ARCHIVE_LOGGER.error(f"prepare-export failed for dir={directory}: {detail}")
        if isinstance(error, vault_archive.WorkspaceMismatchError):
            return _bad_request(f"资产库快照失败：{detail}")
        return _server_error(f"资产库快照失败：{detail}", error)
    return {"snapshotRelPath": relative_path, "sizeBytes": snapshot["sizeBytes"]}


# ── ② `POST api/projects/archive/export` ─────────────────────────────────


@router.post(EXPORT_PATH, status_code=ARCHIVE_SUCCESS_STATUS_CODE)
async def export_route(request: Request) -> Any:
    """`{dir, sessionId?}` ⇒ 201 `{payload}`；没有会话可打包时 `payload` 为 null。

    本构建没有 OpenCode 会话库，恒走空支；`sessionId` 只过 DTO、不参与结果。
    本路由没有 400 支：任何捕获到的异常一律 500。
    """
    body, rejection = await _read_validated_body(
        request, _read_body_within_archive_limit, _EXPORT_FIELDS
    )
    if rejection is not None:
        return rejection

    directory = body["dir"]
    session_id = body.get("sessionId")
    try:
        payload = await asyncio.to_thread(
            vault_archive.export_opencode_data, directory, _ARCHIVE_LOGGER, session_id
        )
    except Exception as error:  # noqa: BLE001 — 一律 500
        # JS 真假值口径：只有真值才拼 sessionId 后缀（空串/null/缺省都不拼）。
        suffix = f" sessionId={session_id}" if session_id else ""
        _ARCHIVE_LOGGER.error(f"export failed for dir={directory}{suffix}: {error}")
        return _server_error(f"项目归档导出失败：{error}", error)
    return {"payload": payload}


# ── ③ `POST api/projects/archive/asset-hashes` ───────────────────────────


@router.post(ASSET_HASHES_PATH, status_code=ARCHIVE_SUCCESS_STATUS_CODE)
async def asset_hashes_route(request: Request) -> Any:
    """`{dir}` ⇒ 201 `{hashes: {路径: 去重键}}`。

    工作区不符 ⇒ 400 `asset-hashes 工作区不匹配：…`；其余 vault 读失败
    降级为空表并 warn——哈希查询不许把导出链卡死。
    """
    body, rejection = await _read_validated_body(
        request, _read_body_within_archive_limit, _ASSET_HASHES_FIELDS
    )
    if rejection is not None:
        return rejection

    directory = body["dir"]
    try:
        rows = await asyncio.to_thread(
            vault_archive.list_all_vault_rows_for_workspace, _service(request), directory
        )
    except vault_archive.WorkspaceMismatchError as mismatch:
        return _bad_request(f"asset-hashes 工作区不匹配：{mismatch}")
    except Exception as error:  # noqa: BLE001 — 降级支：SQLite I/O/盘满/初始化失败
        _ARCHIVE_LOGGER.warning(
            f"asset-hashes failed for dir={directory}: {error} (returning empty map)"
        )
        return {"hashes": {}}
    return {"hashes": vault_archive.build_asset_hashes(rows)}


# ── ④ `POST api/projects/archive/import` ─────────────────────────────────


@router.post(IMPORT_PATH, status_code=ARCHIVE_SUCCESS_STATUS_CODE)
async def import_route(request: Request) -> Any:
    """`{payload, oldDir, newDir, dbPath?}` ⇒ 201 四个插入计数。

    `payload` 非对象 ⇒ 400 `payload must be an object`（DTO 已先拦，这里是纵深
    防御）；服务层拒绝 ⇒ 400；有会话要导而本构建没有会话存储 ⇒ 503。
    """
    body, rejection = await _read_validated_body(
        request, _read_body_within_import_limit, _IMPORT_FIELDS
    )
    if rejection is not None:
        return rejection

    payload = body.get("payload")
    if not isinstance(payload, Mapping):
        return _bad_request(PAYLOAD_MUST_BE_OBJECT_MESSAGE)

    old_dir = body["oldDir"]
    new_dir = body["newDir"]
    try:
        return await asyncio.to_thread(
            vault_archive.import_opencode_data,
            payload,
            new_workspace_dir=new_dir,
            old_workspace_dir=old_dir,
            db_path=body.get("dbPath"),
            log=_ARCHIVE_LOGGER,
        )
    except vault_archive.OpenCodeSessionStoreUnavailableError as unavailable:
        # 有会话要导、本实体却没有会话存储 ⇒ 明确拒绝，不静默回四零。
        _ARCHIVE_LOGGER.warning(
            f"import refused (oldDir={old_dir} newDir={new_dir}): {unavailable}"
        )
        return _service_unavailable(str(unavailable))
    except Exception as error:  # noqa: BLE001 — 这一格一律 400
        _ARCHIVE_LOGGER.error(f"import failed (oldDir={old_dir} newDir={new_dir}): {error}")
        return _bad_request(f"项目归档导入失败：{error}")


# ── ⑤ `POST api/projects/archive/rewrite-vault-paths` ─────────────────────


@router.post(REWRITE_VAULT_PATHS_PATH, status_code=ARCHIVE_SUCCESS_STATUS_CODE)
async def rewrite_vault_paths_route(request: Request) -> Any:
    """`{vaultDbPath, renames}` ⇒ 201 `{rewritten}`。

    空 `renames` 时服务层连库都不开、直接回零；守卫拒绝（非 vault 库路径等）
    在控制器归 500，文案带 `资产库路径重写失败：` 前缀。
    """
    body, rejection = await _read_validated_body(
        request, _read_body_within_archive_limit, _REWRITE_FIELDS
    )
    if rejection is not None:
        return rejection

    vault_db_path = body["vaultDbPath"]
    renames = body.get("renames")
    if renames is None:
        renames = []  # DTO 已挡 null，这里只是防御性默认
    try:
        return await asyncio.to_thread(
            vault_archive.rewrite_vault_paths, vault_db_path, renames, _ARCHIVE_LOGGER
        )
    except Exception as error:  # noqa: BLE001 — 一律 500
        _ARCHIVE_LOGGER.error(f"rewrite-vault-paths failed for {vault_db_path}: {error}")
        return _server_error(f"资产库路径重写失败：{error}", error)


# ══ zip 两条（本实现的扩展路由；打包/解包由 `canvas/archive_bundler.py` 提供，
#    见模块 docstring 的 "zip 两条" 一节）═══════════════════════════════════


# zip 两条的字段闸：只列本路由真正读取的键，
# 语义同 `@IsOptional() @IsString() @IsNotEmpty()`（执行序见 `_field_messages`）。
_EXPORT_ZIP_FIELDS: Final = (
    ("destPath", (_IS_OPTIONAL, _IS_STRING, _IS_NOT_EMPTY)),
)
_IMPORT_ZIP_FIELDS: Final = (
    ("zipPath", (_IS_STRING, _IS_NOT_EMPTY)),
    ("destDir", (_IS_OPTIONAL, _IS_STRING, _IS_NOT_EMPTY)),
)


# zip 两条「只收对象」那道闸的 Why（五条没有独立的一道）：五条走 `_dto_first_message`，
# `_payload_keys` 对数组会给出 `["0","1",…]` ⇒ whitelist 必然命中 ⇒ 400。zip 两条是
# "宽收"、**不做 whitelist**：若数组体直接走到取值格，`import-zip` 会先被 `@IsNotEmpty`
# 接住回 **400 ＋ `zipPath should not be empty`**（非 500）；`export-zip` 则因 `destPath`
# 可省、直接调 `body.get`，`list` 无 `.get` ⇒ 真 500 ⇒ 统一先用一道 `Mapping` 挡下。


@router.post(EXPORT_ZIP_PATH, status_code=ARCHIVE_ZIP_SUCCESS_STATUS_CODE)
async def export_zip_route(request: Request) -> Any:
    """zip 导出：`{destPath?}` ⇒ **200** `{filePath, size, opencodeSessionCount, dedupAliasCount}`。

    打包器在服务层（`canvas/archive_bundler.py`），本路由是它的 HTTP 出口。

    `destPath` **可给可不给**：给了就用给的（仍要过"不许落工作区内"那道
    守卫）；不给 ⇒ 服务层按"工作区同级目录 ＋ `<项目名>-<时间戳>.zip`"造一个。

    取码：`destPath` 型别/空串 ⇒ 400；**目的地落在工作区内** ⇒ 400（是调用方的入参
    问题，不是服务端故障）；**目标已存在** ⇒ 400（拒绝静默覆盖）；其余 ⇒ 500。
    两句都套 `` `项目归档导出到 zip 失败：…` ``。
    """
    raw = await _read_body_within_archive_limit(request)
    if raw is None:
        return _oversized_body_response()
    body = _decode_body(raw)
    if body is None:
        return _invalid_json()
    if not isinstance(body, Mapping):
        return _bad_request(BODY_MUST_BE_OBJECT_MESSAGE)
    message = _fields_first_message(_EXPORT_ZIP_FIELDS, body)
    if message is not None:
        return _bad_request(message)

    try:
        return await asyncio.to_thread(
            archive_bundler.export_project_to_zip,
            _service(request),
            body.get("destPath"),
            ARCHIVE_APP_VERSION,
            _ARCHIVE_LOGGER,
        )
    except archive_bundler.ProjectExportDestinationError as error:
        _ARCHIVE_LOGGER.warning(f"export-zip destination rejected: {error}")
        return _bad_request(f"项目归档导出到 zip 失败：{error}")
    except archive_bundler.ProjectExportDestinationExistsError as error:
        # 目标已存在＝入参问题（换名/先删除），不是服务端故障。
        _ARCHIVE_LOGGER.warning(f"export-zip destination exists: {error}")
        return _bad_request(f"项目归档导出到 zip 失败：{error}")
    except archive_bundler.FilePublishError as error:
        if error.reason == archive_bundler.DESTINATION_EXISTS_REASON:
            # commit 那一格才撞见（入口检查之后目标才出现）——同一归因，同一取码。
            _ARCHIVE_LOGGER.warning(f"export-zip destination exists at commit: {error}")
            return _bad_request(f"项目归档导出到 zip 失败：{error}")
        _ARCHIVE_LOGGER.error(f"export-zip failed: {error}")
        return _server_error(f"项目归档导出到 zip 失败：{error}", error)
    except Exception as error:  # noqa: BLE001 — 其余一律 500
        _ARCHIVE_LOGGER.error(f"export-zip failed: {error}")
        return _server_error(f"项目归档导出到 zip 失败：{error}", error)


@router.post(IMPORT_ZIP_PATH, status_code=ARCHIVE_ZIP_SUCCESS_STATUS_CODE)
async def import_zip_route(request: Request) -> Any:
    """zip 导入：`{zipPath, destDir?}` ⇒ **200** 解包器回体（带 `targetDir`）。

    收的是**文件系统路径**，不是上传流——上传口尚未开放。

    落位：`destDir` 给了就用；不给 ⇒ 服务层在**工作区同级目录**
    下按 manifest 的 `name` 新建一个（撞名 `-2`／`-3`…）。**不碰当前工作区**——解出来的
    目录是给用户"之后自己打开"的，本进程不去开它。

    取码：`zipPath` 缺/非串/空串、`destDir` 非串/空串 ⇒ 400；**压缩包本身不合规**
    （`InvalidProjectArchiveError`，含七句拒收文案）或**路径不存在** ⇒ 400；
    **`destDir` 落在工作区内** ⇒ 400 ＋ 可识别码 `IMPORT_DEST_INSIDE_WORKSPACE`
    （前端据此给本地化提示）；其余 ⇒ 500。
    两句都套 `` `项目归档从 zip 导入失败：…` ``——"输入不对"归 400 与五条
    那条 `/import` 的归码一致。
    """
    raw = await _read_body_within_archive_limit(request)
    if raw is None:
        return _oversized_body_response()
    body = _decode_body(raw)
    if body is None:
        return _invalid_json()
    if not isinstance(body, Mapping):
        return _bad_request(BODY_MUST_BE_OBJECT_MESSAGE)
    message = _fields_first_message(_IMPORT_ZIP_FIELDS, body)
    if message is not None:
        return _bad_request(message)

    zip_path = body["zipPath"]
    dest_dir = body.get("destDir")
    try:
        return await asyncio.to_thread(
            archive_bundler.import_project_from_zip,
            _service(request),
            zip_path,
            _ARCHIVE_LOGGER,
            dest_dir=dest_dir,
        )
    except archive_bundler.InvalidProjectArchiveError as error:
        _ARCHIVE_LOGGER.warning(f"import-zip rejected {zip_path}: {error}")
        return _bad_request(f"项目归档从 zip 导入失败：{error}")
    except archive_bundler.ProjectImportDestinationError as error:
        # 码可识别（前端按码给可读提示）；"落工作区内"同样是入参问题。
        _ARCHIVE_LOGGER.warning(f"import-zip destination rejected: {error}")
        return _bad_request_with_code(
            IMPORT_DEST_INSIDE_WORKSPACE_CODE,
            f"项目归档从 zip 导入失败：{error}",
        )
    except FileNotFoundError as error:
        # 路径不存在是**入参**问题（收的是调用方给的路径），不是服务端故障。
        _ARCHIVE_LOGGER.warning(f"import-zip path missing for {zip_path}: {error}")
        return _bad_request(f"项目归档从 zip 导入失败：{error}")
    except Exception as error:  # noqa: BLE001 — 其余一律 500
        _ARCHIVE_LOGGER.error(f"import-zip failed for {zip_path}: {error}")
        return _server_error(f"项目归档从 zip 导入失败：{error}", error)


__all__ = [
    "ARCHIVE_APP_VERSION",
    "ARCHIVE_IMPORT_JSON_LIMIT_BYTES",
    "ARCHIVE_JSON_LIMIT_BYTES",
    "ARCHIVE_SUCCESS_STATUS_CODE",
    "ARCHIVE_ZIP_SUCCESS_STATUS_CODE",
    "ASSET_HASHES_PATH",
    "BODY_MUST_BE_OBJECT_MESSAGE",
    "EXPORT_PATH",
    "EXPORT_ZIP_PATH",
    "IMPORT_PATH",
    "IMPORT_ZIP_PATH",
    "IMPORT_DEST_INSIDE_WORKSPACE_CODE",
    "OPENCODE_SESSION_STORE_UNAVAILABLE_CODE",
    "PAYLOAD_MUST_BE_OBJECT_MESSAGE",
    "PREPARE_EXPORT_PATH",
    "REWRITE_VAULT_PATHS_PATH",
    "asset_hashes_route",
    "export_route",
    "export_zip_route",
    "import_route",
    "import_zip_route",
    "prepare_export_route",
    "rewrite_vault_paths_route",
    "router",
]
