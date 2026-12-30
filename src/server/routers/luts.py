r"""LUT 预设库四条路由（本仓实现）。

| 路由 | 状态 | 成功形状 |
|---|---|---|
| `GET /api/luts` | 200 | `{"luts":[…]}` |
| `POST /api/luts/import` | **201** | `{"name":…}` |
| `GET /api/luts/content?name=…` | 200 | `{"content":…}` |
| `DELETE /api/luts/{name}` | 200 | `{"ok":true}` |

**201 是路由方法默认值**：导入路由按创建语义返回 201，不是笔误。

## 存储形状（两处纯目录，零数据库）

- 内置预设：`vendor/luts-presets/`（只读；可选随包目录）。**目录不存在或为空时
  优雅降级为「没有内置预设」**：列表只回工作区件，读取走工作区 → not found。
- 用户件：`<工作区根>/<内部目录>/luts/`（写只写活动内部目录）。
- 读时工作区优先、预设兜底；列表用 Map 去重，预设先入、工作区后入 ⇒ 同名时
  工作区条目覆盖预设并丢掉 `isPreset` 标记（界面会显示在「我的」下）。

## 实现约定

1. 错误体按本仓约定出 `{code, message}`，消息文本是本模块自己维护的对外契约。
2. 排序用码点序（`str` 比较），不依赖区域设置。
3. `list` 工作区段读取失败按「只回预设」处理，同时补日志。
4. `delete` 的预设存在性探测失败只记账，不改变删除语义。
5. 预设目录选固定点位 `vendor/luts-presets/`，不做多候选探测。
6. 上传只复现 32MiB 上限并返回 413，不模拟其他 multipart 限额。
7. 500 的体里带原始错误消息，状态码保持 500。

## 范围

本文件只做 LUT 库的增删查；套色由 ffmpeg `lut3d` 路径负责，不在本文件。

## 接线

`app.include_router(luts_router)` 已接线。
"""

from __future__ import annotations

import asyncio
import errno
import logging
import os
import re
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, File, Query, Request, UploadFile
from fastapi.responses import JSONResponse

from canvas import internal_storage
from canvas.asset_center.helpers import path_extname
from canvas.value_semantics import trim_text
from canvas.service import Canvas
from canvas.undo import operation_stack, trash_buffer
from canvas.upload_commit import decode_form_data_filename

logger = logging.getLogger(__name__)

router = APIRouter()

# ── 路由装饰器对照 ────────────────────────────────────────────────────
# FastAPI 的路由路径写全前导斜杠（框架不会自动补）。

LUTS_LIST_ROUTE: Final = "/api/luts"
LUTS_IMPORT_ROUTE: Final = "/api/luts/import"
LUTS_CONTENT_ROUTE: Final = "/api/luts/content"
LUTS_DELETE_ROUTE: Final = "/api/luts/{name}"

# 导入按创建语义返回 201（POST 的框架默认值）。
IMPORT_STATUS_CODE: Final = 201

# ── 存储（两处纯目录，零数据库）──────────────────────────────────────

# 内部目录名跟当前写开关。
INTERNAL_DIR_NAME: Final = internal_storage.WRITE_INTERNAL_DIR_NAME
LUTS_DIR_NAME: Final = "luts"

# 预设目录固定为随包目录；不存在时由解析函数一次性告警。
PRESETS_DIR: Final = Path(__file__).resolve().parents[3] / "vendor" / "luts-presets"

# ── 常量值 ──────────────────────────────────────────────────────────

MAX_NAME_BYTES: Final = 200
MAX_IMPORT_BYTES: Final = 32 * 1024 * 1024
DEFAULT_LUT_NAME: Final = "lut.cube"
CUBE_SUFFIX: Final = ".cube"
# 撞名后缀循环上界（含 9999）。
UNIQUE_SUFFIX_LIMIT: Final = 9999
# 上传分块大小，只影响超限发现的及时性。
_READ_CHUNK_BYTES: Final = 64 * 1024

# WINDOWS_RESERVED：CON/PRN/AUX/NUL ＋ COM1..9 ＋ LPT1..9。
WINDOWS_RESERVED: Final = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10)}
)

# ── 出网句子与错误码 ────────────────────────────────────────────────

NAME_REQUIRED_MESSAGE: Final = "缺少 name 查询参数"
FILE_REQUIRED_MESSAGE: Final = "缺少文件"
INVALID_NAME_MESSAGE: Final = "LUT 名称无效"
NAME_TOO_LONG_TEMPLATE: Final = "LUT 名称过长（上限 {limit} 字节）"
EXTENSION_REQUIRED_MESSAGE: Final = "LUT name must end with .cube"
RESERVED_NAME_MESSAGE: Final = "LUT name uses a reserved device name"
NOT_FOUND_TEMPLATE: Final = "LUT 不存在：{name}"
PRESET_IMMUTABLE_MESSAGE: Final = "内置 LUT 预设不可删除"
# 上传超限的对外句子（413 的 message）。
FILE_TOO_LARGE_MESSAGE: Final = "文件过大"

# 码是本仓约定补的（接口异常体只有 statusCode/message/error，无 code）。
LUT_NAME_REQUIRED_CODE: Final = "LUT_NAME_REQUIRED"
LUT_FILE_REQUIRED_CODE: Final = "LUT_FILE_REQUIRED"
LUT_INVALID_NAME_CODE: Final = "LUT_INVALID_NAME"
LUT_NAME_TOO_LONG_CODE: Final = "LUT_NAME_TOO_LONG"
LUT_EXTENSION_REQUIRED_CODE: Final = "LUT_EXTENSION_REQUIRED"
LUT_RESERVED_NAME_CODE: Final = "LUT_RESERVED_NAME"
LUT_NOT_FOUND_CODE: Final = "LUT_NOT_FOUND"
LUT_PRESET_IMMUTABLE_CODE: Final = "LUT_PRESET_IMMUTABLE"
LUT_FILE_TOO_LARGE_CODE: Final = "LUT_FILE_TOO_LARGE"
LUT_INTERNAL_CODE: Final = "LUT_INTERNAL"


# ── 拒绝错误（句子是本模块契约，码由异常自带）───────────────────────


class LutNameError(ValueError):
    """名称校验失败（400）；`code` 用于出网错误体。"""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


class LutNotFoundError(LookupError):
    """工作区与预设均未找到；保持 400，不是 404。"""


class LutPresetImmutableError(Exception):
    """尝试删除内置预设；返回 403。"""


# ── 服务层（函数式，入参带 base_dir）─────────────────────────────────


def workspace_luts_dir(base_dir: str, *, for_write: bool = False) -> str:
    """LUT 目录；读按目录级选择，写跟当前写开关。"""
    return str(
        internal_storage.internal_subpath(base_dir, LUTS_DIR_NAME, for_write=for_write)
    )


# 构造期缓存：进程内记忆化，建过一次就不再 mkdir。
_mkdir_cache: Final[set[str]] = set()


def ensure_workspace_luts_dir(base_dir: str) -> str:
    """惰性创建 LUT 写目录，并做进程内记忆化。"""
    directory = workspace_luts_dir(base_dir, for_write=True)
    if directory in _mkdir_cache:
        return directory
    os.makedirs(directory, exist_ok=True)
    _mkdir_cache.add(directory)
    return directory


# 构造期告警只响一次；本仓在首次解析失败时补。
_presets_missing_warned: Final[list[bool]] = [False]


def resolve_presets_dir() -> str | None:
    """定位内置预设目录；不存在回 `None`，只告警一次。"""
    if PRESETS_DIR.is_dir():
        return str(PRESETS_DIR)
    if not _presets_missing_warned[0]:
        _presets_missing_warned[0] = True
        logger.warning("内置 LUT 预设目录不存在（%s）——预设将不可用", PRESETS_DIR)
    return None


# 预设清单/内容缓存：
# 预设是只读出厂件，进程内读一次。按目录键缓存（测试可传显式目录）；
# 固定目录 ⇒ 语义与接口「只读一次」一致。
_preset_entries_cache: Final[dict[str, list[dict[str, Any]]]] = {}
_preset_content_cache: Final[dict[tuple[str, str], str]] = {}


def _read_text(path: str) -> str:
    """按 UTF-8 解码；坏字节替换为 U+FFFD，不抛异常。"""
    return Path(path).read_bytes().decode("utf-8", errors="replace")


def _scan_cube_entries(directory: str) -> list[tuple[str, int, float]]:
    """遍历目录中的 `.cube` 文件；单条 `stat` 失败跳过。"""
    with os.scandir(directory) as scan:
        names = [
            entry.name
            for entry in scan
            if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(CUBE_SUFFIX)
        ]
    entries: list[tuple[str, int, float]] = []
    for name in names:
        try:
            stat_result = os.stat(os.path.join(directory, name))
        except OSError:
            continue
        # mtime 用毫秒数（mtime 以毫秒计）。
        entries.append((name, stat_result.st_size, stat_result.st_mtime_ns / 1_000_000))
    return entries


def list_preset_entries(presets_dir: str | None) -> list[dict[str, Any]]:
    """读取内置预设清单，进程内缓存。"""
    if presets_dir is None:
        return []
    cached = _preset_entries_cache.get(presets_dir)
    if cached is not None:
        return cached
    try:
        entries: list[dict[str, Any]] = [
            {"name": name, "sizeBytes": size, "mtime": mtime, "isPreset": True}
            for name, size, mtime in _scan_cube_entries(presets_dir)
        ]
    except OSError as error:
        # 该格有日志，照旧。
        logger.warning("Failed to read preset LUTs: %s", error)
        entries = []
    _preset_entries_cache[presets_dir] = entries
    return entries


def list_luts(base_dir: str, presets_dir: str | None = None) -> dict[str, Any]:
    """合并预设与工作区 LUT；同名时工作区覆盖预设，预设优先排序。"""
    if presets_dir is None:
        presets_dir = resolve_presets_dir()
    merged: dict[str, dict[str, Any]] = {}
    for entry in list_preset_entries(presets_dir):
        merged[str(entry["name"])] = entry
    # 读取失败时只回预设；本仓要求记录日志，不静默吞错。
    try:
        ws_dir = workspace_luts_dir(base_dir)
        for name, size, mtime in _scan_cube_entries(ws_dir):
            merged[name] = {"name": name, "sizeBytes": size, "mtime": mtime}
    except OSError:
        logger.warning(
            "工作区 LUT 目录扫描失败（base_dir=%s）——按预设清单兜底", base_dir, exc_info=True
        )
    entries = sorted(
        merged.values(),
        # `!!a.isPreset !== !!b.isPreset → a.isPreset ? -1 : 1`：
        # 工作区条目没有 isPreset 键 ⇒ .get 回 None ⇒ falsy ⇒ 排后。
        key=lambda entry: (not bool(entry.get("isPreset")), str(entry["name"])),
    )
    return {"luts": entries}


def assert_simple_name(name: Any) -> str:
    """名称五关校验；全部通过返回原名。"""
    if not name or not isinstance(name, str):
        raise LutNameError(INVALID_NAME_MESSAGE, LUT_INVALID_NAME_CODE)
    if len(name.encode("utf-8")) > MAX_NAME_BYTES:
        raise LutNameError(
            NAME_TOO_LONG_TEMPLATE.format(limit=MAX_NAME_BYTES), LUT_NAME_TOO_LONG_CODE
        )
    if (
        "/" in name
        or "\\" in name
        or name.startswith(".")
        # 名称正则故意拦 C0 控制字节。
        or re.search(r"[\x00-\x1f]", name)
    ):
        raise LutNameError(INVALID_NAME_MESSAGE, LUT_INVALID_NAME_CODE)
    if not name.lower().endswith(CUBE_SUFFIX):
        raise LutNameError(EXTENSION_REQUIRED_MESSAGE, LUT_EXTENSION_REQUIRED_CODE)
    stem = name[: -len(CUBE_SUFFIX)]
    # JS `stem.toUpperCase` vs Python `upper`：比对集合是纯 ASCII 保留名，无差。
    if stem.upper() in WINDOWS_RESERVED:
        raise LutNameError(RESERVED_NAME_MESSAGE, LUT_RESERVED_NAME_CODE)
    return name


# 名称清洗的两段正则：非法字符与前导点。
_INVALID_NAME_CHARS_RE: Final = re.compile(r"[/\\:\x00-\x1f]")  # `/` `\` `:` NUL ＋ C0
_LEADING_DOTS_RE: Final = re.compile(r"^\.+")


def sanitize_name(original: str) -> str:
    """导入名清洗：替换非法字符、补后缀、限长、避开保留设备名。"""
    cleaned = trim_text(_LEADING_DOTS_RE.sub("_", _INVALID_NAME_CHARS_RE.sub("_", original)))
    if not cleaned:
        cleaned = DEFAULT_LUT_NAME
    if not cleaned.lower().endswith(CUBE_SUFFIX):
        cleaned = f"{cleaned}{CUBE_SUFFIX}"
    if len(cleaned.encode("utf-8")) > MAX_NAME_BYTES:
        # 按字节截：一个字符一个字符往回退，退到装得下为止。
        stem = cleaned[: -len(CUBE_SUFFIX)]
        end = len(stem)
        while end > 0 and len((stem[:end] + CUBE_SUFFIX).encode("utf-8")) > MAX_NAME_BYTES:
            end -= 1
        cleaned = stem[:end] + CUBE_SUFFIX
    stem = cleaned[: -len(CUBE_SUFFIX)]
    if stem.upper() in WINDOWS_RESERVED:
        cleaned = f"_{cleaned}"
    return cleaned


def write_unique(directory: str, base: str, content: bytes) -> str:
    """以独占创建抢名；撞名时追加 ` (n)`。"""
    extension = path_extname(base)
    stem = base[: -len(extension)] if extension else base
    candidate = base
    for index in range(UNIQUE_SUFFIX_LIMIT + 1):
        try:
            with open(os.path.join(directory, candidate), "xb") as handle:
                handle.write(content)
            return candidate
        except FileExistsError:
            candidate = f"{stem} ({index + 1}){extension}"
    raise RuntimeError("LUT 名称冲突过多")  # → 500


def import_lut(base_dir: str, original_name: str, content: bytes) -> dict[str, str]:
    """导入 LUT：清洗名称，只写工作区。"""
    directory = ensure_workspace_luts_dir(base_dir)
    safe = sanitize_name(decode_form_data_filename(original_name))
    return {"name": write_unique(directory, safe, content)}


def read_lut_content(base_dir: str, name: str, presets_dir: str | None = None) -> str:
    """工作区优先、预设兜底；均未找到返回 400。"""
    safe = assert_simple_name(name)
    ws_path = os.path.join(workspace_luts_dir(base_dir), safe)
    try:
        return _read_text(ws_path)
    except OSError as error:
        if error.errno != errno.ENOENT:
            raise
    if presets_dir is None:
        presets_dir = resolve_presets_dir()
    if presets_dir is not None:
        cache_key = (presets_dir, safe)
        cached = _preset_content_cache.get(cache_key)
        if cached is not None:
            return cached
        try:
            text = _read_text(os.path.join(presets_dir, safe))
        except OSError as error:
            if error.errno != errno.ENOENT:
                raise
        else:
            _preset_content_cache[cache_key] = text
            return text
    raise LutNotFoundError(NOT_FOUND_TEMPLATE.format(name=safe))


def delete_lut(base_dir: str, name: str, presets_dir: str | None = None) -> dict[str, bool]:
    """删除工作区 LUT；内置预设返回 403；不存在也成功。"""
    safe = assert_simple_name(name)
    ws_path = os.path.join(workspace_luts_dir(base_dir, for_write=True), safe)
    try:
        os.unlink(ws_path)
        return {"ok": True}
    except OSError as error:
        if error.errno != errno.ENOENT:
            raise
    if presets_dir is None:
        presets_dir = resolve_presets_dir()
    if presets_dir is not None:
        try:
            os.stat(os.path.join(presets_dir, safe))
        except OSError as access_error:
            if access_error.errno != errno.ENOENT:
                logger.warning("预设存在性探测失败（name=%s）：%s", safe, access_error)
        else:
            raise LutPresetImmutableError(PRESET_IMMUTABLE_MESSAGE)
    return {"ok": True}


# ── 路由处理器 ────────────────────────────────────────────────────────


def _service(request: Request) -> Canvas:
    """取当前 app 的画布服务。"""
    return request.app.state.canvas_service


def _workspace_dir(request: Request) -> str:
    return os.fspath(_service(request).workspace_dir)


def _bad_request(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=400, content={"code": code, "message": message})


def _internal_error(error: Exception) -> JSONResponse:
    """500 错误：保留原始错误消息。"""
    return JSONResponse(
        status_code=500, content={"code": LUT_INTERNAL_CODE, "message": str(error)}
    )


def _lut_name_error(error: LutNameError) -> JSONResponse:
    return _bad_request(error.code, str(error))


@router.get(LUTS_LIST_ROUTE, response_model=None)
async def list_luts_route(request: Request) -> dict[str, Any] | JSONResponse:
    """`GET /api/luts`：列出预设与工作区 LUT。"""
    try:
        return await asyncio.to_thread(list_luts, _workspace_dir(request))
    except Exception as error:  # noqa: BLE001 — 统一转 500（不静默）
        logger.error("LUT list failed", exc_info=True)
        return _internal_error(error)


@router.post(LUTS_IMPORT_ROUTE, status_code=IMPORT_STATUS_CODE, response_model=None)
async def import_lut_route(
    request: Request, file: UploadFile | None = File(default=None)
) -> dict[str, str] | JSONResponse:
    """`POST /api/luts/import`：上传并保存 LUT；成功 201。"""
    if file is None or not file.filename:
        # 没有 filename 的上传 part 按缺失处理（`if (!file)`）。
        # （`if (!file)`）。
        return _bad_request(LUT_FILE_REQUIRED_CODE, FILE_REQUIRED_MESSAGE)
    raw = await _read_file_within_limit(file)
    if raw is None:
        return JSONResponse(
            status_code=413,
            content={"code": LUT_FILE_TOO_LARGE_CODE, "message": FILE_TOO_LARGE_MESSAGE},
        )
    try:
        return await asyncio.to_thread(import_lut, _workspace_dir(request), file.filename, raw)
    except Exception as error:  # noqa: BLE001 — 统一转 500（不静默）
        logger.error("LUT import failed", exc_info=True)
        return _internal_error(error)


async def _read_file_within_limit(file: UploadFile) -> bytes | None:
    """逐块读取上传；超过上限回 `None`。"""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_IMPORT_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


@router.get(LUTS_CONTENT_ROUTE, response_model=None)
async def lut_content_route(
    request: Request, name: str | None = Query(default=None)
) -> dict[str, str] | JSONResponse:
    """`GET /api/luts/content`：读取指定 LUT 内容；缺名返回 400。"""
    if not name:
        return _bad_request(LUT_NAME_REQUIRED_CODE, NAME_REQUIRED_MESSAGE)
    try:
        content = await asyncio.to_thread(read_lut_content, _workspace_dir(request), name)
    except LutNameError as error:
        return _lut_name_error(error)
    except LutNotFoundError as error:
        # ★ 400 不是 404——本模块的固定语义。
        return _bad_request(LUT_NOT_FOUND_CODE, str(error))
    except Exception as error:  # noqa: BLE001 — 统一转 500（不静默）
        logger.error("LUT content read failed", exc_info=True)
        return _internal_error(error)
    return {"content": content}


async def _delete_lut_with_undo(base_dir: str, name: str) -> dict[str, bool]:
    """删除工作区 LUT 并进入撤销缓冲；幂等与预设 403 语义不变。"""
    safe = assert_simple_name(name)
    ws_path = os.path.join(workspace_luts_dir(base_dir, for_write=True), safe)
    try:
        entry_uuid = await trash_buffer.buffer_delete(base_dir, ws_path)
    except FileNotFoundError:
        # 工作区没有这个 LUT ⇒ 按本模块语义判预设（预设目录里有 ⇒ 403）
        # Why: resolve_presets_dir 内含阻塞 stat/is_dir，挪线程避免卡住事件循环。
        presets_dir = await asyncio.to_thread(resolve_presets_dir)
        if presets_dir is not None:
            try:
                # 阻塞调用的异步闸：事件循环上不许直调 os.stat ⇒ 挪线程。
                await asyncio.to_thread(os.stat, os.path.join(presets_dir, safe))
            except OSError as access_error:
                if access_error.errno != errno.ENOENT:
                    logger.warning(
                        "预设存在性探测失败（name=%s）：%s", safe, access_error
                    )
            else:
                raise LutPresetImmutableError(PRESET_IMMUTABLE_MESSAGE)
        return {"ok": True}
    operation_stack.push(
        base_dir, {"type": "delete", "uuid": entry_uuid, "originalPath": ws_path}
    )
    return {"ok": True}


@router.delete(LUTS_DELETE_ROUTE, response_model=None)
async def delete_lut_route(request: Request, name: str) -> dict[str, bool] | JSONResponse:
    """`DELETE /api/luts/{name}`：幂等删除；内置预设返回 403。"""
    try:
        return await _delete_lut_with_undo(_workspace_dir(request), name)
    except LutNameError as error:
        return _lut_name_error(error)
    except LutPresetImmutableError as error:
        return JSONResponse(
            status_code=403,
            content={"code": LUT_PRESET_IMMUTABLE_CODE, "message": str(error)},
        )
    except Exception as error:  # noqa: BLE001 — 统一转 500（不静默）
        logger.error("LUT delete failed", exc_info=True)
        return _internal_error(error)


__all__ = [
    "LutNameError",
    "LutNotFoundError",
    "LutPresetImmutableError",
    "PRESETS_DIR",
    "assert_simple_name",
    "delete_lut",
    "import_lut",
    "list_luts",
    "read_lut_content",
    "router",
    "sanitize_name",
    "workspace_luts_dir",
    "write_unique",
]
