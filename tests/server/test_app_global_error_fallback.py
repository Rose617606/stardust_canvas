"""★ 全局兜底异常处理器的存在与形状（审查记录 B-5）。

## 这个文件为什么存在

路由级 catch 约定很好（231 条路由 / 159 处宽 catch 全带统一出口），但**没有
"最后一道"处理器**：任何 try 覆盖面之外的服务端异常都落到 Starlette 默认的
`PlainTextResponse("Internal Server Error")`——纯文本、无 `code`、无 JSON body。

对本仓自家契约（「错误体必带 code」，`src/server/app.py` 的 `_unhandled_exception_fallback`、`upload_import.py` 模块 docstring 的「错误体是**本仓库约定** `{code, message}`」）这是
破坏；对 agent 调用者这是死路：无码可读、无从决定重试还是放弃。已给可达实例：
`comfyui_workflows.py` `_copy_manifest_if_present` 的裸 `json.loads`——库目录里
一个坏 manifest 就能让 save_as/copy 整条裸 500。

## 判据为什么长这样

| 断言 | 红的原因 |
|---|---|
| `content-type` 是 JSON | 修复前是 `text/plain`（Starlette 默认） |
| body 有 `code` 键且为字符串 | 修复前 body 是纯文本 `"Internal Server Error"` |
| body 有 `message` 键 | 对齐 `error_response` 兜底形状 `{code, message}`（http_errors.py） |

## 测试路由的合法性说明

测试侧在 `create_app()` 之后 `add_api_route` 一条**纯测试用**的抛错路由——这不
违反清债约定（那条约定禁的是「夹具自装**生产** router 假装测到了
接线」）；本测试测的是全局 handler 的存在与形状，路由只是送异常进管子的探针，
不涉及任何生产接线。

## 验证方法

TestClient 必须 `raise_server_exceptions=False`——默认 True 会把服务端异常直接
抛给测试进程，根本走不到 handler，也就看不见响应体。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.testclient import TestClient

from server.app import create_app


async def _explode(_request: Request) -> Any:
    raise RuntimeError("boom-fallback-probe")


def test_漏网异常_必须拿到结构化JSON错误体而不是纯文本500(tmp_path: Path) -> None:
    app = create_app(tmp_path / "canvas.json")
    app.add_api_route("/api/test-raise-fallback", _explode, methods=["GET"])

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/api/test-raise-fallback")

    assert response.status_code == 500
    assert "application/json" in response.headers.get("content-type", ""), (
        f"漏网异常回的是非 JSON 体（B-5 回归）：{response.headers.get('content-type')!r}"
    )
    body = response.json()
    assert isinstance(body.get("code"), str) and body["code"], f"错误体缺 code：{body!r}"
    assert isinstance(body.get("message"), str), f"错误体缺 message：{body!r}"
