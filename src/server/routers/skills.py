r"""技能包九条路由。

| 路由 | 状态 | 成功形状 |
|---|---|---|
| `GET /api/skills` | 200 | 裸数组 |
| `GET /api/skills/runtime` | 200 | 裸数组（本地遍历） |
| `POST /api/skills/{name}/toggle` | 200 | `{"ok",…,"skill",…,"userOverrides",…,"restartRequired":true}` |
| `POST /api/skills/permissions` | 200 | `{"ok":true}` |
| `GET /api/skills/{name}/files` | 200 | `{"skillName","skillPath","tree"}` |
| `GET /api/skills/{name}/file-content?path=` | 200 | `{"content","mimeType"}` |
| `POST /api/skills/reload` | 200 | `{"ok":true}` |
| `POST /api/skills/upload-check` | 200 | `{"ok":true}` |
| `GET /api/skills/paths` | 200 | 单元素裸数组：派生目录绝对路径 |

## `GET /api/skills/paths`

桌面壳要把技能目录写进 opencode 运行时的 `skills.paths`，而目录规则只能有一份——
`canvas.skills_service`。本路由是它**唯一的只读出网口**：

- 出网＝**单元素裸数组**：`[<派生根绝对路径>]`（`Skills.materialize_resolved_skills_dir`）；
- 派生根里**每个技能名只有一份**（`SKILL.md` ＋ 可选 `meta.yaml`），内容＝
  `list_skills()` 首见胜的那一份 ⇒ opencode 的 `concurrency:"unbounded"` 没有同名可抢；
- 每次请求**重建**（内容寻址：没变就复用同一路径，变了换新版本目录）——删掉/改名
  技能后，下一次请求不再包含它；
- 落点：`STARDUST_DATA_DIR`（桌面壳注入的数据根）→ `hub_root()`；都在应用数据目录，不写工作区；
- ⚠️ 当前只带正文（`skill` 工具只读正文）；附件分发是待办项；
- ★ 派生目录只收 `is_skill_enabled` 为真的技能，且过滤发生在
  内容摘要之前——启用/停用会换版本目录名。opencode 1.18.18 的 `Skill.state` /
  `Config.state` 是实例级缓存，`skills.paths` 只在实例初始化时读；**没有热重载**。
  所以 `toggle` 回执带 `restartRequired:true`：停用/启用要**重启应用**（Agent 随应用
  重启）才真正作用到已运行的 agent。页面仍列出停用项（`enabled:false`）。

**四条 POST 的 200 都不是笔误**：四条都显式回 200（`HttpCode(200)`），压掉按方法给的 `CREATED` 默认。

## 畸形 JSON 体 ⇒ 400

请求体在进入路由处理器**之前**统一解析：解不开 ⇒ **400**（码 `SKILL_INVALID_BODY`，
句子是本模块自拟的）；解开了但不是对象（`[1,2]`）⇒ 仍按"没给"处理（体原样进处理器
也是取不到键）。详见 `_read_body_object` 的表格。

## 没有 DTO 闸（**不记录 `dto_gate`**）

四条 POST 的 `@Body()` 是全放行的，两半各有一条依据：

- `toggle` / `permissions` 的参数类型写成
  `typeof ToggleBody === "undefined" ? Object : ToggleBody` 与
  `typeof PermissionsBody === "undefined" ? Object : PermissionsBody`，
  而这两个类并未声明——`typeof` 一个未声明的标识符不抛、求值成 `"undefined"`
  ⇒ 两支都取 `Object`；
- `reload` / `upload-check` 的参数类型本来就是 `Object`。

全局 `ValidationPipe` 第一句就把 `metatype === Object` 的入参放走
（这是校验管道的第一句判据），所以**这四条一条都不走白名单**。

## 两处降级

1. **`upload-check` 降级**：只保留本地那三行（校验名字 ⇒ `{ok:true}`），
   **云上传半边不做**——云端安装流会把技能包打 zip、算 sha256、presign、PUT 到 OSS、
   confirm、再写 `~/.stardust/skill-sync.json`，而云端技能生态已停用。
2. **`runtime` 降级**：恒走 `list_runtime_skills()`（＝本地遍历），
   运行时取件半边不做。

## `POST /api/skills/reload` 与事件总线

该事件只做一件事：往 `EventBus` 发 `skills:reload`，由 WS 广播给渲染端
（消费端是 `broadcast`）。本仓**没有 WS 广播**，所以走本仓既定做法
（`canvas/event_bus.py` 的头注释）：**载荷按约定形状拼装 ＋ `emit` 做成注入点**，
默认 `NullEventBus` **有意丢掉**。载荷形状由
`tests/server/test_skills_routes.py` 那五条钉住，另有一条哨兵守着
「引用 `skills_reload` 的文件集合恰好＝本模块」（`test_skills_reload消费端未建_哨兵`）。

★ **重扫时机**：没有 WS 消费端，若只 emit，按钮就是**空转**（`emit` 进 `NullEventBus`
直接丢）。所以本路由在 emit **之前**先同步跑 `Skills.refresh()`（重取目录快照
＋ 重新遍历 `SKILL.md`），失败转 500；成功才 emit、才回 `{ok:true}`。**POST 的回执形状
不变**（仍是 `{ok:true}`）——新清单由前端在成功后重新 `GET /api/skills` 拿，
清单的形状只有 GET 一个出口。WS 消费端**仍未建**（哨兵口径不变）。

## 接线（**后置**——本模块不碰 `app.py`）

```python
from server.routers.skills import router as skills_router   # import 段，按模块路径排序
app.include_router(skills_router)                            # include 块末尾追加
```

⚠️ 本族**没有次序承重**：两条 `{name}` 通配都是**三段**路径
（`/api/skills/{name}/toggle`、`/api/skills/{name}/files` 等），而四条固定路径
（`/api/skills`、`/runtime`、`/permissions`、`/reload`、`/upload-check`）**都是两段**
——今天核对两两不撞。`test_固定段不被通配吃掉` 是**前向保险**：将来谁加一条两段通配，
它会红。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Mapping
from typing import Any, Final

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from canvas.event_bus import EventBus, NullEventBus
from canvas.value_semantics import is_truthy
from canvas.skills_service import (
    SkillFileNotFoundError,
    SkillNotFoundError,
    SkillPathTraversalError,
    get_service,
    is_valid_skill_name,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# ── 路由常量（上游路由的路径不带前导斜杠，FastAPI 要写全）──────────────────

SKILLS_LIST_ROUTE: Final = "/api/skills"
SKILLS_RUNTIME_ROUTE: Final = "/api/skills/runtime"
SKILLS_TOGGLE_ROUTE: Final = "/api/skills/{name}/toggle"
SKILLS_PERMISSIONS_ROUTE: Final = "/api/skills/permissions"
SKILLS_FILES_ROUTE: Final = "/api/skills/{name}/files"
SKILLS_FILE_CONTENT_ROUTE: Final = "/api/skills/{name}/file-content"
SKILLS_RELOAD_ROUTE: Final = "/api/skills/reload"
SKILLS_UPLOAD_CHECK_ROUTE: Final = "/api/skills/upload-check"
# 桌面壳取 `skills.paths` 的唯一只读口。
SKILLS_PATHS_ROUTE: Final = "/api/skills/paths"

# ── 出网固定文案 ───────────────────────────────────────────────────────

INVALID_NAME_MESSAGE: Final = "技能名称无效"
PATH_REQUIRED_MESSAGE: Final = "缺少 path 查询参数"

# ── 事件名与载荷 type ───────────────────────────────────────────────────

SKILLS_RELOAD_EVENT_NAME: Final = "skills:reload"
SKILLS_RELOAD_EVENT_TYPE: Final = "skills_reload"

# ── 出网错误码 ──────────────────────────────────────────────────────────

SKILL_INVALID_NAME_CODE: Final = "SKILL_INVALID_NAME"
SKILL_INVALID_BODY_CODE: Final = "SKILL_INVALID_BODY"  # 畸形 JSON 体
SKILL_BODY_TOO_LARGE_CODE: Final = "SKILL_BODY_TOO_LARGE"  # 请求体超过上限（100 KB）
SKILL_PATH_REQUIRED_CODE: Final = "SKILL_PATH_REQUIRED"
SKILL_NOT_FOUND_CODE: Final = "SKILL_NOT_FOUND"
SKILL_FILE_NOT_FOUND_CODE: Final = "SKILL_FILE_NOT_FOUND"
SKILL_PATH_TRAVERSAL_CODE: Final = "SKILL_PATH_TRAVERSAL"
SKILL_INTERNAL_CODE: Final = "SKILL_INTERNAL"

_NOT_FOUND_STATUS: Final = 404
_BAD_REQUEST_STATUS: Final = 400
_INTERNAL_STATUS: Final = 500


# ── 事件总线（注入点；默认实现有意丢掉）────────────────────────────────

_event_bus: list[EventBus] = [NullEventBus()]


def get_event_bus() -> EventBus:
    """当前那条总线。默认 `NullEventBus`——**载荷按形状拼好、emit 丢掉**（没有对应物）。"""
    return _event_bus[0]


def set_event_bus(bus: EventBus | None) -> None:
    """换一条总线（`None` ＝ 复位成默认那条空实现）。

    Why 做成模块级注入点而不是构造参数：总线是 **进程级**依赖（依赖注入进
    控制器的就是这一形态），而本仓的路由是模块级 `router`（没有每请求的构造点）。
    见 `canvas/event_bus.py` 头注释：本仓库没有总线，emit 一律做成注入点。
    """
    _event_bus[0] = bus if bus is not None else NullEventBus()


# ── 出网小件 ───────────────────────────────────────────────────────────


def _bad_request(code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=_BAD_REQUEST_STATUS, content={"code": code, "message": message}
    )


def _not_found(code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=_NOT_FOUND_STATUS, content={"code": code, "message": message}
    )


def _internal_error(error: BaseException) -> JSONResponse:
    """500：状态码用 500（上游兜底）；句子不用 `Internal server error` 而带原始错误文本——
    同处置见 `audio_peaks`／`luts`（底线 7：一个说不出原因的 500 等于让人去猜）。"""
    return JSONResponse(
        status_code=_INTERNAL_STATUS,
        content={"code": SKILL_INTERNAL_CODE, "message": str(error)},
    )


class BodyGateRejection(Exception):
    """请求体在进入路由处理器**之前**被挡掉时抛这个（见 `_read_body_object`）。

    `status_code`／`code` 由子类定：状态码 400（语法/strict）或 413（超限），
    `code` 是本模块自拟的。
    """

    status_code: int = _BAD_REQUEST_STATUS
    code: str = SKILL_INVALID_BODY_CODE


class MalformedJsonBodyError(BodyGateRejection):
    """首字符不是 `{`/`[`（strict 违约）或 JSON 解不开 —— 两条都按 400 处置。"""


class OversizedJsonBodyError(BodyGateRejection):
    """请求体超过上限 —— 按 413 处置。"""

    status_code = 413
    code = SKILL_BODY_TOO_LARGE_CODE


# 上限取 `options.limit`（`typeof options.limit === "undefined" || options.limit === null`
# 时用 102400）——默认不传 options ⇒ 上限就是 **102400 字节**。
_MAX_JSON_BODY_BYTES: Final = 102400


# 第一个有效字符的判定**只跳这四个**（空格/tab/LF/CR），不跳别的空白。
_FIRST_CHAR_RE: Final = re.compile(r"^[\x20\x09\x0a\x0d]*([^\x20\x09\x0a\x0d])")


async def _read_body_object(request: Request) -> Mapping[str, Any]:
    """把 body 当**一个不透明对象**收（四条 POST 都没有 DTO）。

    请求体在**进路由处理器之前**先解析，所以"什么算有体、什么体会被拒"都在这里定。
    逐格判定如下：

    | 体的形态 | 处置 |
    |---|---|
    | 一个字节都没有（空体） | 回 `{}` |
    | 体 **> 102400 字节** | 抛 `OversizedJsonBodyError` ⇒ **413** |
    | 首字符（跳 `\\x20\\x09\\x0a\\x0d` 后）不是 `{` 或 `[` | 抛 `MalformedJsonBodyError` ⇒ **400** |
    | 首字符合法但 JSON 解不开 | 抛 `MalformedJsonBodyError` ⇒ **400** |
    | 解开了、是**数组** | 回 `{}`（取不到键，与"没给"等价） |
    | 解开了、是**对象** | 原样返回 |

    ⚠️ **`5` / `"x"` / `true` / `null` 属于第三行**（首字符不是 `{`/`[` ⇒ 400），
    **不是**"进处理器但取不到键"。
    ⚠️ **空体属于第一行**（回 `{}`，不是 400）——钉住它的是 `test_空体_*` 那三条。
    ⚠️ **两处未做**：①按 content-type 过滤（type 不匹配时按没有体处理）——本模块一律
    解析；②压缩体（inflate）与 **charset** 均不支持——charset 不合法时按 400 处置，
    而不是 415。
    """
    raw = await request.body()
    if not raw:
        return {}  # 空体回 `{}`（很常见的一种客户端笔误）
    if len(raw) > _MAX_JSON_BODY_BYTES:
        logger.warning(
            "技能包：请求体 %d 字节，超过 %d 字节上限",
            len(raw),
            _MAX_JSON_BODY_BYTES,
        )
        raise OversizedJsonBodyError(
            f"request entity too large (limit {_MAX_JSON_BODY_BYTES} bytes)"
        )
    try:
        text = raw.decode("utf-8")  # 请求体按 UTF-8 解码
    except UnicodeDecodeError as error:
        # ⚠️ UTF-8 解码失败按 400 处置（charset 场景是 415，本模块不用那种状态码）。
        # 日志写清实际口径。
        logger.warning(
            "技能包：请求体不是合法 UTF-8（%s）——按 400 处置",
            error,
        )
        raise MalformedJsonBodyError(str(error)) from error
    match = _FIRST_CHAR_RE.match(text)
    first = match.group(1) if match is not None else None
    if first not in ("{", "["):
        logger.warning("技能包：请求体首字符不是 { 或 [（%r）——strict 违约 400", first)
        raise MalformedJsonBodyError("strict violation")
    try:
        payload = json.loads(text)
    except Exception as error:  # noqa: BLE001 — 解不开按 400 处置
        logger.warning("技能包：请求体不是 JSON（%s）——按 400 处置", error)
        raise MalformedJsonBodyError(str(error)) from error
    if not isinstance(payload, Mapping):
        logger.warning(
            "技能包：请求体不是对象（实际是 %s）——按「没给」处理", type(payload).__name__
        )
        return {}
    return payload


def _body_error(error: BodyGateRejection) -> JSONResponse:
    """体闸的拒绝 ⇒ 对应的**状态码**（400／413）＋ `{code, message}`。"""
    return JSONResponse(
        status_code=error.status_code,
        content={"code": error.code, "message": str(error)},
    )


def _js_length(value: Any) -> int | None:
    """JS 的 `value?.length`：只有字符串/数组有长度，其余是 `undefined`。

    用于 `body?.skills?.length`——`{}`、`5`、`true` 都没有
    `.length`，所以这三种取值一律是「没给」，而不是「长度是 0 的列表」。
    """
    if isinstance(value, (str, list, tuple)):
        return len(value)
    return None


# ── 路由 ───────────────────────────────────────────────────────────────


@router.get(SKILLS_LIST_ROUTE, response_model=None)
async def list_skills_route() -> list[dict[str, Any]] | JSONResponse:
    """`GET /api/skills`：直通 service，**裸数组**出网。"""
    try:
        return await asyncio.to_thread(get_service().list_skills)
    except Exception as error:  # noqa: BLE001 — 统一转 500（不静默）
        logger.error("skills list failed", exc_info=True)
        return _internal_error(error)


@router.get(SKILLS_RUNTIME_ROUTE, response_model=None)
async def list_runtime_skills_route() -> list[dict[str, Any]] | JSONResponse:
    """`GET /api/skills/runtime`。

    ★ **本地遍历**：恒走 `Skills.list_runtime_skills`——出网形状＝上一条。
    降级逻辑写在该方法里，不是写在这条路由上。直调 `list_skills` 会让服务层那个方法
    变成**零调用的死码**，所以这里必须经它出网。
    """
    try:
        return await asyncio.to_thread(get_service().list_runtime_skills)
    except Exception as error:  # noqa: BLE001 — 统一转 500（不静默）
        logger.error("skills runtime list failed", exc_info=True)
        return _internal_error(error)


@router.get(SKILLS_PATHS_ROUTE, response_model=None)
async def list_skill_paths_route() -> list[str] | JSONResponse:
    """`GET /api/skills/paths`。

    出网＝**单元素裸数组**（派生根绝对路径）。重建要读盘/写盘，必须 `to_thread`
    （事件循环上禁同步 I/O）。失败走本族统一的 500 `{code:"SKILL_INTERNAL",
    message}`（不静默）。
    """
    try:
        root = await asyncio.to_thread(
            get_service().materialize_resolved_skills_dir
        )
        return [os.path.abspath(root)]
    except Exception as error:  # noqa: BLE001 — 统一转 500（不静默）
        logger.error("skills paths failed", exc_info=True)
        return _internal_error(error)


@router.post(SKILLS_TOGGLE_ROUTE, response_model=None)
async def toggle_skill_route(
    request: Request, name: str
) -> dict[str, Any] | JSONResponse:
    """`POST /api/skills/{name}/toggle`。

    `HttpCode(200)`。**不校验名字格式**——走的是查盘那条路。
    """
    try:
        payload = await _read_body_object(request)
    except BodyGateRejection as error:
        return _body_error(error)
    try:
        service = get_service()
        skill = await asyncio.to_thread(
            service.toggle_skill, name, payload.get("enabled")
        )
    except SkillNotFoundError as error:
        return _not_found(SKILL_NOT_FOUND_CODE, str(error))
    except Exception as error:  # noqa: BLE001 — 统一转 500（不静默）
        logger.error("skills toggle failed", exc_info=True)
        return _internal_error(error)
    return {
        "ok": True,
        "skill": skill,
        "userOverrides": service.get_user_overrides(),
        # ★ opencode 1.18.18 的 `Skill.state`/`Config.state` 是实例级缓存，
        # `skills.paths` 只在实例初始化时读，进程内没有可靠热重载。回执必须如实
        # 告诉调用方"要重启应用（Agent 随应用重启）才生效"，不许只回 ok。
        "restartRequired": True,
    }


@router.post(SKILLS_PERMISSIONS_ROUTE, response_model=None)
async def set_skills_permissions_route(request: Request) -> dict[str, bool] | JSONResponse:
    """`POST /api/skills/permissions`。

    ★ **只写内存、不落盘**。
    ★ 体里没有 `overrides` ⇒ 在 `Object.keys(undefined)` 上**抛** ⇒ 500
    ——不补类型校验（详见 `skills_service._object_keys_length`）。
    """
    try:
        payload = await _read_body_object(request)
    except BodyGateRejection as error:
        return _body_error(error)
    try:
        await asyncio.to_thread(
            get_service().set_user_overrides, payload.get("overrides")
        )
    except Exception as error:  # noqa: BLE001 — 统一转 500（不静默）
        logger.error("skills permissions set failed", exc_info=True)
        return _internal_error(error)
    return {"ok": True}


@router.get(SKILLS_FILES_ROUTE, response_model=None)
async def get_skill_files_route(name: str) -> dict[str, Any] | JSONResponse:
    """`GET /api/skills/{name}/files`。

    本路由唯一的自有逻辑：`is_valid_skill_name` 不过就 400（先于查盘）。
    """
    if not is_valid_skill_name(name):
        return _bad_request(SKILL_INVALID_NAME_CODE, INVALID_NAME_MESSAGE)
    try:
        return await asyncio.to_thread(get_service().get_skill_files, name)
    except SkillNotFoundError as error:
        return _not_found(SKILL_NOT_FOUND_CODE, str(error))
    except Exception as error:  # noqa: BLE001 — 统一转 500（不静默）
        logger.error("skills files failed", exc_info=True)
        return _internal_error(error)


@router.get(SKILLS_FILE_CONTENT_ROUTE, response_model=None)
async def get_skill_file_content_route(
    name: str, path: str | None = Query(default=None)
) -> dict[str, Any] | JSONResponse:
    """`GET /api/skills/{name}/file-content`。

    本路由两关：名字格式（400）与 `!path`（400，**JS 假值**：没给与空串同一判据）。
    之后的三格（越界 400 / 文件不在 404 / 太大 200＋`tooLarge`）都在服务层。
    """
    if not is_valid_skill_name(name):
        return _bad_request(SKILL_INVALID_NAME_CODE, INVALID_NAME_MESSAGE)
    if not path:
        return _bad_request(SKILL_PATH_REQUIRED_CODE, PATH_REQUIRED_MESSAGE)
    try:
        return await asyncio.to_thread(get_service().get_skill_file_content, name, path)
    except SkillPathTraversalError as error:
        return _bad_request(SKILL_PATH_TRAVERSAL_CODE, str(error))
    except SkillFileNotFoundError as error:
        return _not_found(SKILL_FILE_NOT_FOUND_CODE, str(error))
    except SkillNotFoundError as error:
        return _not_found(SKILL_NOT_FOUND_CODE, str(error))
    except Exception as error:  # noqa: BLE001 — 统一转 500（不静默）
        logger.error("skills file content failed", exc_info=True)
        return _internal_error(error)


@router.post(SKILLS_RELOAD_ROUTE, response_model=None)
async def reload_skills_route(request: Request) -> dict[str, bool] | JSONResponse:
    """`POST /api/skills/reload`。

    载荷两处**条件展开**：
    `type` 恒在；`unloadedSkills` 只在 `body?.skills?.length` 为真时出现
    （**空数组不出**）；`autoUpdate` 只在 `body?.autoUpdate` 为真时出现，
    **值恒为 `true`**（不是把体里的值搬过来）。

    ★ 重扫时机：emit 之前先同步重扫（`Skills.refresh`）——重扫失败 ⇒ 500，
    **不 emit、不回 `{ok:true}`**（失败不许假装成功）；成功才发事件、才回执。
    回执形状不变，新清单由前端重新 `GET /api/skills` 取（见模块头注）。
    """
    try:
        payload = await _read_body_object(request)
    except BodyGateRejection as error:
        return _body_error(error)
    event: dict[str, Any] = {"type": SKILLS_RELOAD_EVENT_TYPE}
    if is_truthy(_js_length(payload.get("skills"))):
        event["unloadedSkills"] = payload["skills"]
    if is_truthy(payload.get("autoUpdate")):
        event["autoUpdate"] = True
    try:
        await asyncio.to_thread(get_service().refresh)
    except Exception as error:  # noqa: BLE001 — 统一转 500（不静默）
        logger.error("skills reload failed", exc_info=True)
        return _internal_error(error)
    get_event_bus().emit(SKILLS_RELOAD_EVENT_NAME, event)
    return {"ok": True}


@router.post(SKILLS_UPLOAD_CHECK_ROUTE, response_model=None)
async def upload_check_route(request: Request) -> dict[str, bool] | JSONResponse:
    """`POST /api/skills/upload-check`。

    ★ **本地校验**：校验名字 ⇒ 回 `{ok:true}`。**云端上传不做**——那条路径会把技能包
    打 zip 传到云端 OSS 的安装流，而云端技能生态已停用 ⇒ 本路由
    **不连网、不落盘、不写 `~/.stardust/skill-sync.json`**。
    """
    try:
        payload = await _read_body_object(request)
    except BodyGateRejection as error:
        return _body_error(error)
    name = payload.get("name")
    if not is_truthy(name) or not is_valid_skill_name(name):
        return _bad_request(SKILL_INVALID_NAME_CODE, INVALID_NAME_MESSAGE)
    return {"ok": True}


__all__ = [
    "INVALID_NAME_MESSAGE",
    "BodyGateRejection",
    "MalformedJsonBodyError",
    "OversizedJsonBodyError",
    "PATH_REQUIRED_MESSAGE",
    "SKILLS_FILE_CONTENT_ROUTE",
    "SKILLS_FILES_ROUTE",
    "SKILLS_LIST_ROUTE",
    "SKILLS_PATHS_ROUTE",
    "SKILLS_PERMISSIONS_ROUTE",
    "SKILLS_RELOAD_EVENT_NAME",
    "SKILLS_RELOAD_EVENT_TYPE",
    "SKILLS_RELOAD_ROUTE",
    "SKILLS_RUNTIME_ROUTE",
    "SKILLS_TOGGLE_ROUTE",
    "SKILLS_UPLOAD_CHECK_ROUTE",
    "get_event_bus",
    "router",
    "set_event_bus",
]
