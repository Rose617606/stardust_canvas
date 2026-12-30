r"""项目库 · 三条路由（体验 #10「多项目／切画布」的对外面，链A·A14）。

| 路由 | 状态码 | 是什么 |
|---|---|---|
| `GET /api/projects` | 200 | 列出项目根下**每一格画布**（含"哪一格是本进程当前绑的"） |
| `POST /api/projects` | 201 | 在项目根下建一格新画布目录（体 `{name}`） |
| `POST /api/projects/switch` | 200 | 把本进程绑着的工作区换到另一格（体 `{dir}`） |

## 这三条是**本仓新增口**

本仓新增三条路由，把"列项目／建项目／切项目"暴露给画布前端。命名照项目库
术语：项目库（`project.hubTitle`）、类型 tab「本地项目／共创项目」
（云那半不接）。`switch` 的 `dir` 与其它路由同一判据：`trim_text` 去两端空白后
为空即拒。

## 状态码为什么这样定

`POST /api/projects` ＝**建资源** ⇒ 201（与本仓 `POST /api/canvas` 那条同口径：
不自造 200）。`POST /api/projects/switch` ＝**一个动作**、不新建任何东西 ⇒ 200
（回体里 `changed` 说明是不是真换了格）。两条都是自造口，没有上游默认可言。

## 次序

三条路径与既有任何一条都不撞（`/api/projects` 是新前缀）⇒ **没有包含次序要求**，
照追加约定排在 include 块末尾。
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from canvas.value_semantics import trim_text
from server.projects import (
    PROJECT_NOT_FOUND_CODE,
    ProjectError,
    create_project,
    list_projects,
    resolve_projects_root,
    switch_workspace,
)

logger = logging.getLogger(__name__)

router = APIRouter()

PROJECTS_PATH: Final = "/api/projects"
PROJECTS_SWITCH_PATH: Final = "/api/projects/switch"

#: 建资源 ⇒ 201（见模块 docstring）。
PROJECTS_CREATE_STATUS_CODE: Final = 201

#: 请求体里那两个键名（外部输入的名字，集中在这里，别散在判断里）。
_PROJECT_NAME_KEY: Final = "name"
_PROJECT_DIR_KEY: Final = "dir"

#: 体解析失败的两个码（与 `files_read.py` 的 `INVALID_JSON` 同一形状）。
_INVALID_JSON_CODE: Final = "INVALID_JSON"
_INVALID_BODY_CODE: Final = "INVALID_BODY"


def _workspace_dir(request: Request) -> Path:
    """工作区根 = 那**唯一**一个画布服务的 `workspace_dir`（与 `files_read` 同形状）。

    ★ 切换之后这个值**会变**：路由每次都从 `app.state` 现读，所以换绑当场生效。
    """
    return Path(request.app.state.canvas_service.workspace_dir)


def _payload_too_large() -> JSONResponse:
    from server.app import _payload_too_large as build

    return build()


async def _read_json_object(request: Request) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """读一个 JSON **对象**体：超限 ⇒ 413；解析不了/不是对象 ⇒ 400。

    三段防御（外部输入先校验再处理）：① 体大小走全局那一把尺；② 空体按 `{}`
    （与本仓其它口一致）；③ **不是对象**（数组/字符串/数字）当场 400 —— 后面
    两个键都从对象里取，放进去只会得到一个 `TypeError` 500。
    """
    from server.app import _read_body_within_limit

    raw = await _read_body_within_limit(request)
    if raw is None:
        return None, _payload_too_large()
    try:
        parsed = json.loads(raw) if raw else {}
    except (ValueError, RecursionError):
        logger.warning("rejected a projects body that is not valid JSON")
        return None, JSONResponse(status_code=400, content={"code": _INVALID_JSON_CODE})
    if not isinstance(parsed, dict):
        logger.warning("rejected a projects body that is not a JSON object")
        return None, JSONResponse(status_code=400, content={"code": _INVALID_BODY_CODE})
    return parsed, None


def _project_error_response(error: ProjectError) -> JSONResponse:
    """业务错 → `{code, message}`（本仓错误体契约；码表见 `server/projects.py`）。"""
    status = 404 if error.code == PROJECT_NOT_FOUND_CODE else 409
    return JSONResponse(status_code=status, content={"code": error.code, "message": error.message})


@router.get(PROJECTS_PATH)
async def list_projects_route(request: Request) -> dict[str, Any]:
    """列出项目根下的每一格画布（当前那格的 `isCurrent` 为真）。

    回体形状：`{root, current, projects: [...]}` —— `root`/`current` 都给**绝对路径**
    （本机自用形态：这一层没有"给客户看的相对路径"问题，且壳要靠它显示"格在哪"）。
    """
    current = _workspace_dir(request)
    root = resolve_projects_root(current)
    return {
        "root": str(root),
        "current": str(current),
        "projects": list_projects(root, current),
    }


@router.post(PROJECTS_PATH, status_code=PROJECTS_CREATE_STATUS_CODE)
async def create_project_route(request: Request) -> Any:
    """建一格新画布目录（体 `{name}`；名字先清洗、后处理）。"""
    body, failure = await _read_json_object(request)
    if failure is not None:
        return failure
    assert body is not None  # failure is None ⇒ body 一定在（两分支互斥）
    current = _workspace_dir(request)
    root = resolve_projects_root(current)
    try:
        entry = create_project(root, body.get(_PROJECT_NAME_KEY, ""), current=current)
    except ProjectError as error:
        return _project_error_response(error)
    return {"root": str(root), "project": entry}


@router.post(PROJECTS_SWITCH_PATH)
async def switch_project_route(request: Request) -> Any:
    """把本进程绑着的工作区换到体里 `{dir}` 那一格（**同进程换画布**）。

    落在**当前工作区的项目根**里才允许（`dir` 要么就是根底下的一个直接子目录、
    要么是根自己）——Why：这个口是"项目库内的切换"，放开成任意路径就是一个
    "让网关去开任意目录"的口子（外部输入不许直接当落点用）。
    """
    body, failure = await _read_json_object(request)
    if failure is not None:
        return failure
    assert body is not None
    current = _workspace_dir(request)
    root = resolve_projects_root(current)

    raw_dir = body.get(_PROJECT_DIR_KEY)
    # 本仓输入校验：与其它路由同一条判据——`trim_text` 去两端空白后为空即拒
    # （不在这一处另造一套空白规则）。
    if not isinstance(raw_dir, str) or not trim_text(raw_dir):
        return JSONResponse(
            status_code=400,
            content={"code": _INVALID_BODY_CODE, "message": "dir is required."},
        )
    target = Path(raw_dir).expanduser().resolve()
    resolved_root = root.resolve()
    is_inside_root = target == resolved_root or Path(target.parent).resolve() == resolved_root
    # Why: is_dir 是阻塞 stat，挪线程判定，别占住唯一的事件循环。
    if not is_inside_root or not (await asyncio.to_thread(target.is_dir)):
        return JSONResponse(
            status_code=404,
            content={
                "code": PROJECT_NOT_FOUND_CODE,
                "message": f"Not a project inside {root}.",
            },
        )
    try:
        result = await switch_workspace(request.app, target)
    except ProjectError as error:
        return _project_error_response(error)
    return result


__all__ = [
    "PROJECTS_CREATE_STATUS_CODE",
    "PROJECTS_PATH",
    "PROJECTS_SWITCH_PATH",
    "create_project_route",
    "list_projects_route",
    "router",
    "switch_project_route",
]
