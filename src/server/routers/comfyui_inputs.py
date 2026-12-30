r"""参考图上传口 —— `POST /api/comfyui/inputs/import`。

| 路由 | 状态码 |
|---|---|
| `POST /api/comfyui/inputs/import` | **200** / 400 / 413 / 502 / 503 / 500 |

## 流转

```
收 multipart（file ＋ media_kind）→ 200MB 闸 → 服务端定名 hub-<uuid>-<safe_base><ext>
→ ① 落工作区根一份（原名）拿相对路径 → ② 调 comfyui_client.upload_image 把字节传远端（用定名）
→ 回 {filename, media_kind, workspace_path}
```

**为什么"双落"**：落地要两份——远端 ComfyUI 的 input 目录一份 `hub-…`，工作区根一份原名。
第一份走远端 `POST /upload/image`，不走本机目录拷贝：ComfyUI 跑在远端租卡上，同机拷贝不成立。
这是运行处境决定的，不是省掉的一步。

## 这一层**不**做什么

- **不碰 `comfyui_engine.py` 的拒收三段**（参考图落进载荷那一路的放行与注入由那一层负责）；
- 不做 `input_bindings` 那一层（媒体输入只能走绑定）；
- 发活时不再传（上传即传，不额外做一次物化拷贝）。

## 失败面（逐格）

| 情况 | 出口 | 依据 |
|---|---|---|
| 超 200MB | **413** `{code:"PAYLOAD_TOO_LARGE", message:"文件过大"}` | 读文件时逐块累计，超限即回 413 |
| `media_kind` 不是三值之一 | **400** `{code:"MEDIA_KIND_INVALID", message:"media_kind must be image, audio, or video"}` | 路由层校验，先于文件检查 |
| 文件没到 / 空文件 | **400** `{code:"FILE_REQUIRED", message:"缺少文件"}` | 读文件后判空 |
| 扩展名不在该媒种白名单 | **400** `{code:"UNSUPPORTED_FILE_TYPE", message:"不支持的 {media_kind} 文件类型"}` | 定名前按媒种查白名单 |
| 入册失败 | **503** `{code:"WORKSPACE_ENROLL_FAILED", message:"工作区资产入册失败：…"}` | 入册结果缺 id 或带 `enrollError`；缺键落 `缺少资产 id` |
| 远端那一发失败 | **502** `{code:"COMFYUI_UPLOAD_FAILED", message:<客户端报错文案>}` | ★ **本实现新增的一格**：ComfyUI 在远端，上传失败时工作区那份**已经在盘上**，可重传 |
| 其余意外 / 接线缺口 | **500** `{code:"INTERNAL_ERROR", message:<异常文案>}` | 走本仓统一出口（`server/http_errors.error_response`，500 必记日志） |

★ **错误体形状**：一律 `{code, message}`（全仓库"错误体必带码"）。上游框架的默认错误体是
`{statusCode, message, error}`、没有 `code`，本路由不用那一形状。

## 接线（本模块**不碰** `src/server/app.py`）

```python
from server.routers.comfyui_inputs import router as comfyui_inputs_router
app.include_router(comfyui_inputs_router)
```

**只要这一行**：远端客户端从**既有挂点**取（`app.state.canvas_group_executor.generate_engine.client`，
与 `generation_queue._generation_client` 同一条理由——不另建第二个连接池）、工作区从
`app.state.canvas_service` 取。接线落地之前，本口在真 app 上是 **404**（不是 200 空体）。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any, Final

import httpx
from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse

from canvas.asset_center.helpers import path_extname
from canvas.value_semantics import trim_text, is_truthy
from canvas.service import Canvas
from canvas.upload_commit import decode_form_data_filename, store_uploaded_file
from engines.comfyui_client import ComfyUIClientError, ComfyUIFilenameError
from server.http_errors import error_response

logger = logging.getLogger(__name__)

# ── 线上常量 ────────────────────────────────────────────────────────────

# 完整路径 = `api/comfyui` ＋ `inputs/import`。
# 路由段不带前导斜杠（框架自己补），本路由写全。
INPUT_IMPORT_PATH: Final = "/api/comfyui/inputs/import"

# 成功状态码 **200**：`@HttpCode(200)` 把 POST 方法默认的 201 压掉了。
SUCCESS_STATUS_CODE: Final = 200

# 上传文件 200MB 上限。唯一的闸在 `_read_file_within_limit`（逐块累计），
# 超限出口是 **413**（见模块 docstring）。
MAX_COMFY_INPUT_BYTES: Final = 200 * 1024 * 1024

# 三个合法媒种值。**元组，不是集合**：值域必须严格是这三个，顺序只影响可读性。
MEDIA_KINDS: Final = ("image", "audio", "video")

# 扩展名白名单：三个媒种各一组，比较前已统一转小写。
# ★ 查表**不防**越界 `media_kind`（直接下标会抛 `KeyError`）——但那条到不了：入口先把三值卡死了。
# 次序就是防御：先卡枚举，再查表（不另造一个防）。
ALLOWED_INPUT_EXTENSIONS: Final[dict[str, frozenset[str]]] = {
    "image": frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}),
    "audio": frozenset({".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac"}),
    "video": frozenset({".mp4", ".mov", ".webm", ".mkv", ".avi"}),
}

# 定名模板：`hub-<uuid>-<safe_base><extension>`。
NAME_PREFIX: Final = "hub"

# 清洗基名时**没传第二个参** ⇒ 走默认上限 12 个码点。
DEFAULT_NAME_MAX_CHARS: Final = 12

# 基名再截 100 个码点。★ **通常空转**：前面已按 12 个码点截过。
# 保留它的理由：那个 12 一旦变，这一句就是唯一还兜着的上限。
SAFE_BASE_MAX_CHARS: Final = 100

# 清洗第一步的字符类：`[\\/:*?"<>|\x00-\x1f]` → 空格。
_FORBIDDEN_NAME_CHARS_RE: Final = re.compile(r'[\\/:*?"<>|\x00-\x1f]')

# 空白折叠用的 `\s+`。★ **显式写 JS 的 `\s`**（含 U+FEFF），不用 Python 那个——两边的
# 方言不一样（Python 的 `\s` 多 U+001C-U+001F 与 U+0085、少 U+FEFF）。那几格已被别的层
# 吃掉（U+001C-U+001F 在上一句换成空格；U+0085 / U+FEFF 都在 ASCII 之外，后面的 ASCII
# 过滤会处理），显式写出来只是不让"两处方言差"混进这一格。
# 字符集与 `trim_text` 那 25 个码位是**同一集**（ECMAScript 的 StrWhiteSpace）。
_JS_WHITESPACE_RE: Final = re.compile(
    "[\u0009\u000a\u000b\u000c\u000d\u0020\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+"
)

# 回执三键：`filename` / `media_kind` / `workspace_path`——**键序即书写序**。
RECEIPT_FILENAME_KEY: Final = "filename"
RECEIPT_MEDIA_KIND_KEY: Final = "media_kind"
RECEIPT_WORKSPACE_PATH_KEY: Final = "workspace_path"

# 错误体里带的码（见模块 docstring 的失败面那张表）。
MEDIA_KIND_INVALID_CODE: Final = "MEDIA_KIND_INVALID"
FILE_REQUIRED_CODE: Final = "FILE_REQUIRED"
PAYLOAD_TOO_LARGE_CODE: Final = "PAYLOAD_TOO_LARGE"
UNSUPPORTED_FILE_TYPE_CODE: Final = "UNSUPPORTED_FILE_TYPE"
WORKSPACE_ENROLL_FAILED_CODE: Final = "WORKSPACE_ENROLL_FAILED"
COMFYUI_UPLOAD_FAILED_CODE: Final = "COMFYUI_UPLOAD_FAILED"

# 错误文案（出处见模块 docstring 的失败面那张表）。
MEDIA_KIND_MESSAGE: Final = "media_kind must be image, audio, or video"
FILE_REQUIRED_MESSAGE: Final = "缺少文件"
# 413 用 `文件过大` 这句文案（`LIMIT_FILE_SIZE`）；尺寸闸先响，不会走到别的超限文案。
TOO_LARGE_MESSAGE: Final = "文件过大"
# `不支持的 {media_kind} 文件类型`——模板串，逐个媒种拼。
UNSUPPORTED_FILE_TYPE_TEMPLATE: Final = "不支持的 {media_kind} 文件类型"
ENROLL_FAILED_MESSAGE_PREFIX: Final = "工作区资产入册失败："
# 入册错误文案的兜底那半（缺键时用它）。
MISSING_ASSET_ID_MESSAGE: Final = "缺少资产 id"

# 500 那条出口的日志前缀（`error_response` 只记 exc_info，不记这是哪条路由）。
LOG_CONTEXT: Final = "api/comfyui/inputs/import"

router = APIRouter()


class ComfyUIInputsNotWiredError(RuntimeError):
    """这台 app 上没接远端客户端（`app.state.canvas_group_executor.generate_engine.client`）。"""


# ── 依赖：两件既有挂点 ───────────────────────────────────────────────────


def _service(request: Request) -> Canvas:
    """`app.state.canvas_service`（与 `upload_import.py:_service` 同一处挂点）。"""
    return request.app.state.canvas_service


def _remote_client(request: Request) -> Any:
    """远端客户端＝**引擎上那一个**（`app.py` 的 `_build_group_executor` 建的那个 `ComfyUIClient`）。

    Why 不另建一个：它揣着一个惰性建的 httpx 连接池，而退场时只有引擎那一个会被
    `aclose()`（`app.py` 的 `_close_generation_http_client`）——另建一个就是漏一个
    没人关的连接池。与 `generation_queue.py:_generation_client` 同一条理由、同一个挂点。
    """
    engine = getattr(
        getattr(request.app.state, "canvas_group_executor", None), "generate_engine", None
    )
    client = getattr(engine, "client", None)
    if not callable(getattr(client, "upload_image", None)):
        raise ComfyUIInputsNotWiredError(
            "这台 app 上没有接上云端客户端（app.state.canvas_group_executor.generate_engine"
            ".client 没有 upload_image）——参考图那一跳要打它"
        )
    return client


# ── 定名 ────────────────────────────────────────────────────────────────


def _sanitize_file_name(seed: str, max_chars: int = DEFAULT_NAME_MAX_CHARS) -> str:
    r"""清洗文件名基名：违禁字符 → 空格；折叠空白；trim；去首部点；trim；超 `max_chars`
    个**码点**则截断再 trim。任一时刻空就回空串。

    ★ 两处 trim 走 **`trim_text`**（`canvas/value_semantics.py`，ECMAScript `String.prototype.trim()` 的
    25 个码位，真跑扫全 BMP 得来）——**不用 `str.strip()`**：两边的空白类**双向不同**
    （Python 多 `U+001C`-`U+001F` / `U+0085`、JS 多 `U+FEFF`），这里要对齐的是 JS 的
    `.trim()`。仓库那条机械闸（`tests/canvas/test_bare_strip_call_sites.py`）就是守这个。
    ★ 截断按**码点**计（不是 UTF-16 码元）⇒ Python 的 `[:n]` 同义。
    """
    if not seed:
        return ""
    cleaned = _FORBIDDEN_NAME_CHARS_RE.sub(" ", seed)
    cleaned = trim_text(_JS_WHITESPACE_RE.sub(" ", cleaned))
    cleaned = trim_text(re.sub(r"^\.+", "", cleaned))
    if not cleaned:
        return ""
    if len(cleaned) > max_chars:
        cleaned = trim_text(cleaned[:max_chars])
    return cleaned


def _extension_of(decoded_name: str) -> str:
    """取扩展名（小写）。

    本产品判据：**前导点文件按无扩展名处理**——基名以点开头（`.png` / `..png` /
    `.hidden.png`）就回空串，于是过不了白名单、路由回 400。其余名字取最后一段后缀
    并统一小写（`path_extname` 是本仓既有的 win32 扩展名提取，55 例表）。
    """
    if os.path.basename(decoded_name).startswith("."):
        return ""
    return path_extname(decoded_name).lower()


def _basename_without_extension(decoded_name: str, extension: str) -> str:
    """取去掉扩展名的基名：`os.path.basename(decoded_name)` 再剥掉 `extension` 后缀。

    ★ **剥后缀大小写不敏感**：`extension` 已统一小写，基名按同一口径比较后剥除——
    `PHOTO.PNG` 的基名是 `PHOTO`，定名里带的是小写的 `.png`。

    ★ 这一格用 `os.path.basename`（`ntpath` 语义）。带尾随分隔符的名字
    （`"dir/"` / `"dir\\"` / `"trailing.\\"`）在这一格回空——它们到不了本路由：
    命名在白名单**之后**跑，而没有哪个带尾随分隔符的名字能过白名单。
    """
    base = os.path.basename(decoded_name)
    if extension and base.lower().endswith(extension):
        return base[: len(base) - len(extension)]
    return base


def _ascii_base(seed: str) -> str:
    """把非 ASCII 码点抹掉，再补一次 trim（**本模块自己加的那一层**）。

    Why 要这一层：远端只收 ASCII 文件名（`comfyui_client.py` 的 `_require_ascii_filename`
    有核对闸：`黑金高级` → `�ڽ�߼�`）——那个闸不动，改的是"服务端**先**给自己定一个
    ASCII 名"（定名权本来就在服务端）。非 ASCII 原名照收，只是拼进落地名之前先抹掉。

    Why 抹完还要 trim：清洗那一步的 trim 在 ASCII 过滤**之前**——`黑 金` 会过滤成 ` `
    （一个孤零零的空格），不修就拼出 `hub-<uuid>- .png`；且"抹空就退回媒种"那条
    （`or media_kind`）读起来也不该被一个空格骗过去。
    （这一处 trim 是 ASCII 过滤带来的，不是另一种空白语义；串这时已经全 ASCII，
    走同一个 `trim_text` 只是不另开第二套空白语义。）
    """
    return trim_text("".join(ch for ch in seed if ch.isascii()))


def comfyui_input_name(decoded_name: str, media_kind: str) -> str:
    """服务端定名：`hub-<uuid>-<safe_base><extension>`。

    组装链：扩展名（小写）→ 剥出基名 → 清洗（默认 12 个码点上限）→ 抹掉非 ASCII
    → 截 `SAFE_BASE_MAX_CHARS` 个码点；空则退回 `media_kind`。uuid 用标准 v4
    （`uuid.uuid4()`）。客户端送的原名只影响 `safe_base`——**所以中文原名不被拒收**。
    """
    extension = _extension_of(decoded_name)
    stem = _basename_without_extension(decoded_name, extension)
    safe_base = _ascii_base(_sanitize_file_name(stem))[:SAFE_BASE_MAX_CHARS] or media_kind
    return f"{NAME_PREFIX}-{uuid.uuid4()}-{safe_base}{extension}"


# ── 读文件（带 200MB 闸）────────────────────────────────────────────────


async def _read_file_within_limit(file: UploadFile) -> bytes | None:
    """读上传文件的字节；超过 `MAX_COMFY_INPUT_BYTES` 回 `None`（调用方回 413）。

    逐块累计而不是 `await file.read()` 一次读全：超限文件不该整份进内存——多部分表单解析的
    `fileSize` 也是边收边断（`fileStream.on("limit")` → `abortWithCode("LIMIT_FILE_SIZE")`）。
    与 `upload_import.py:_read_upload_file_within_limit` 同一实现、不同上限（各路由各带
    一份，理由见 `generation_queue.py` 里那个逐块读帮助函数的 docstring）。
    """
    chunk_size = 64 * 1024
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(chunk_size):
        total += len(chunk)
        if total > MAX_COMFY_INPUT_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


# ── 出口形状（三格 ＋ 五类错）──────────────────────────────────────────


def _receipt(filename: str, media_kind: str, workspace_path: str) -> dict[str, str]:
    """回执三格——键序即书写序。"""
    return {
        RECEIPT_FILENAME_KEY: filename,
        RECEIPT_MEDIA_KIND_KEY: media_kind,
        RECEIPT_WORKSPACE_PATH_KEY: workspace_path,
    }


def _bad_request(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=400, content={"code": code, "message": message})


def _payload_too_large() -> JSONResponse:
    return JSONResponse(
        status_code=413, content={"code": PAYLOAD_TOO_LARGE_CODE, "message": TOO_LARGE_MESSAGE}
    )


def _service_unavailable(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=503, content={"code": code, "message": message})


def _bad_gateway(message: str) -> JSONResponse:
    return JSONResponse(
        status_code=502, content={"code": COMFYUI_UPLOAD_FAILED_CODE, "message": message}
    )


# ── 路由 ────────────────────────────────────────────────────────────────


@router.post(INPUT_IMPORT_PATH, status_code=SUCCESS_STATUS_CODE, response_model=None)
async def import_comfyui_input(
    request: Request,
    file: UploadFile | None = File(default=None),
    media_kind: str | None = Form(default=None),
) -> JSONResponse:
    """`POST /api/comfyui/inputs/import`。

    **校验次序**（先后是承重的，逐条有用例钉）：

    1. **尺寸闸**——读文件时逐块累计，超限直接 413（先于媒种校验）；
    2. **`media_kind`**——路由层第一句校验；
    3. **文件在不在**——读完判空；
    4. **扩展名白名单**（按媒种查，扩展名先小写化）；
    5. 定名 → 落工作区根（原名那份）→ 传远端（定名那份）→ 回执三格。

    ★ 第 2 步在第 3 步之前：所以"没文件 ＋ 坏媒种"回的是**媒种**那一句（有用例钉）。

    请求只认两个字段：`file`（multipart 文件 part）与 `media_kind`（同一次 multipart 的
    普通字段）——没有第三个（文件名来自 part 自己的 `filename=`）。
    """
    raw_data: bytes | None
    if file is not None and file.filename:
        raw_data = await _read_file_within_limit(file)
    else:
        # 没有那个 part（多部分表单解析不会给 `file`），或 part 没有 `filename=`（解析器直接
        # 跳过它）⇒ 都归"文件没到"那一格。
        raw_data = b""
    if raw_data is None:
        return _payload_too_large()

    if media_kind not in MEDIA_KINDS:
        return _bad_request(MEDIA_KIND_INVALID_CODE, MEDIA_KIND_MESSAGE)
    if not raw_data:
        return _bad_request(FILE_REQUIRED_CODE, FILE_REQUIRED_MESSAGE)

    # ★ 原名先解码再判扩展名/取基名：多部分表单解析（与 Starlette 的 multipart 解析同形）按
    # latin1 读 Content-Disposition，UTF-8 名字到这里是 mojibake。
    original_name = (file.filename if file is not None else "") or ""
    decoded_name = decode_form_data_filename(original_name)
    extension = _extension_of(decoded_name)
    if extension not in ALLOWED_INPUT_EXTENSIONS[media_kind]:
        return _bad_request(
            UNSUPPORTED_FILE_TYPE_CODE,
            UNSUPPORTED_FILE_TYPE_TEMPLATE.format(media_kind=media_kind),
        )

    filename = comfyui_input_name(decoded_name, media_kind)

    # ★ 一个 try 包住 ①落盘＋②远端两跳：里面每一格失败都有自己的出口（没有一格静默）；
    # "这台 app 没接上线"（工作区/远端客户端缺）也落同一个 500 出口，不会裸抛。
    try:
        # ── ① 落工作区根一份（原名）拿相对路径 ─────────────────────────
        # 走既有写面 `canvas.upload_commit.store_uploaded_file`（解名＋非法字符替换＋
        # `wx` 独占写（同名让位）＋`relative`），本路由不另造一份拼法。
        service = _service(request)
        workspace_dir = os.fspath(service.workspace_dir)
        stored = await asyncio.to_thread(
            store_uploaded_file,
            raw_data,
            original_name,
            folder=None,
            use_default_dir=False,
            staging=False,
            workspace_dir=workspace_dir,
            # use_default_dir=False ⇒ relative_base 就是 workspace_dir；这一格不参与，
            # 传工作区根免得在本模块再定义一遍"默认目录"。
            default_base_dir=workspace_dir,
            vault=service.vault,
        )

        # 入册判据是两套值语义：条件走**真值**（空串算假），消息走 **nullish**
        # （空串算有值，缺键才落兜底）。
        enroll_error = stored.get("enrollError")
        if not is_truthy(stored.get("id")) or is_truthy(enroll_error):
            reason = MISSING_ASSET_ID_MESSAGE if enroll_error is None else enroll_error
            logger.error("参考图入册失败（工作区那份已落盘）：%s", reason)
            return _service_unavailable(
                WORKSPACE_ENROLL_FAILED_CODE,
                f"{ENROLL_FAILED_MESSAGE_PREFIX}{reason}",
            )

        workspace_path = str(stored["relative"])

        # ── ② 把字节传远端（用定名）；upload_image 收路径，读的是工作区那份 ──
        disk_path = Path(workspace_dir) / workspace_path
        await _remote_client(request).upload_image(disk_path, filename=filename)
    except ComfyUIFilenameError as error:
        # 这个名字是本模块自己拼的：不合规是本模块的 bug，不是远端的锅——报 502
        # 会把排障引向云端（本仓的码要能指出该改哪一边）。
        logger.error("参考图定名不合规（本模块自己拼的名字）：%r", filename, exc_info=True)
        return error_response(error, context=LOG_CONTEXT)
    except (ComfyUIClientError, httpx.HTTPError) as error:
        # 工作区那份已经在盘上（① 在 ② 前）⇒ 可重传；报错不静默。
        logger.error("参考图上传：远端那一发失败（定名=%s）", filename, exc_info=True)
        return _bad_gateway(str(error))
    except Exception as error:  # noqa: BLE001 — 统一转成本仓的错误出口（500 必记日志）
        return error_response(error, context=LOG_CONTEXT)

    return JSONResponse(
        status_code=SUCCESS_STATUS_CODE,
        content=_receipt(filename, media_kind, workspace_path),
    )


__all__ = [
    "ALLOWED_INPUT_EXTENSIONS",
    "COMFYUI_UPLOAD_FAILED_CODE",
    "DEFAULT_NAME_MAX_CHARS",
    "ENROLL_FAILED_MESSAGE_PREFIX",
    "FILE_REQUIRED_CODE",
    "FILE_REQUIRED_MESSAGE",
    "INPUT_IMPORT_PATH",
    "MAX_COMFY_INPUT_BYTES",
    "MEDIA_KINDS",
    "MEDIA_KIND_INVALID_CODE",
    "MEDIA_KIND_MESSAGE",
    "MISSING_ASSET_ID_MESSAGE",
    "NAME_PREFIX",
    "PAYLOAD_TOO_LARGE_CODE",
    "RECEIPT_FILENAME_KEY",
    "RECEIPT_MEDIA_KIND_KEY",
    "RECEIPT_WORKSPACE_PATH_KEY",
    "SAFE_BASE_MAX_CHARS",
    "SUCCESS_STATUS_CODE",
    "TOO_LARGE_MESSAGE",
    "UNSUPPORTED_FILE_TYPE_CODE",
    "UNSUPPORTED_FILE_TYPE_TEMPLATE",
    "WORKSPACE_ENROLL_FAILED_CODE",
    "ComfyUIInputsNotWiredError",
    "comfyui_input_name",
    "router",
]
