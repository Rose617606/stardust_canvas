"""★ 限额按路由（请求体解析器挂载表）——`src/server/app.py` 头闸的结构测试。

## 这个文件为什么存在：16MB 一刀切把 200MB 的路由挡死过

2026-09-22 之前的头闸是**全局一把 16MB**（`content-length` 一超就 413，不分路径
不分 content-type）。现行头闸不是全局一把尺：`src/server/app.py` 的
`_body_parser_mounts` 按路径挂 parser（**注册序**即生效序），垫底的默认是
**100KB**（`_DEFAULT_JSON_BODY_LIMIT_BYTES` = `102400`）；
`multipart/form-data` 不被任何 json/raw parser 认领——那一层对它**不设限**，
上限由各路由自己的读闸管（import 200MB、blobs 200MB、上传 500MB）。⇒ 旧头闸把
import 的 200MB、`/api/files/content` 的 256MB 全拦死在 16MB。本文件钉的就是
"不再拦死、且各按各的数"。

## 期望值与判据（逐条见各 docstring）

| 行为 | 本仓落点 |
|---|---|
| 17 个专用挂载（16 json + 1 raw，其中 1 个角色门），注册序即生效序 | `src/server/app.py` 的 `_body_parser_mounts` |
| ★ `/api/edit/text-edit` 是与图片编辑族同限的项目新增口 | `_body_parser_mounts`（E96-Ⅶ-18） |
| 全局垫底：json/urlencoded 默认 `102400`（100KB） | `_DEFAULT_JSON_BODY_LIMIT_BYTES` |
| 头半：头值存在且严格大于 limit 就地拒 | `_declared_body_size_exceeds_limit` |
| 读半：边收边数，分块传输在这里逃不掉 | `_read_body_within_limit` |
| 挂载匹配：段边界、默认不区分大小写 | `_mount_path_matches` |
| json 只认全等 `application/json`（没有 `+json` 后缀魔法） | `_effective_parser_limit` |
| content-type 剥参数：切 `;` + trim + 小写 | `_normalize_media_type` |

## 分层判据：两道 413 长得不一样，混测 = 白测

- **头闸**（本文件的主对象）：413 `{code: PAYLOAD_TOO_LARGE}` 两键——**本边界
  约定**（`src/server/app.py` 的 `_payload_too_large`；模块 docstring 也写明
  "413 是本边界的约定"）。
- **读闸**（各路由自己的）：canvas/files/upload 族同样两键；**资产中心是三键
  信封**（`code: file_too_large`，见 `src/canvas/asset_center/error_envelope.py` 的
  `STATUS_TO_DEFAULT_CODE`）——由此可以分辨一个 413 出自哪一层。
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

import server.app as server_app
from server.app import (
    _IMAGE_EDIT_JSON_LIMIT_BYTES,
    _BROWSER_AUTOMATION_JSON_LIMIT_BYTES,
    _CANVAS_TAG_BATCH_JSON_LIMIT_BYTES,
    _COMFYUI_DESIGN_JSON_LIMIT_BYTES,
    _COMFYUI_DESIGN_PROXY_ROUTE,
    _COMFYUI_WORKFLOWS_JSON_LIMIT_BYTES,
    _CONNECTORS_MCP_JSON_LIMIT_BYTES,
    _DEFAULT_JSON_BODY_LIMIT_BYTES,
    _FILES_CONTENT_JSON_LIMIT_BYTES,
    _GENERATE_JSON_LIMIT_BYTES,
    _HEIC_PREVIEW_RAW_LIMIT_BYTES,
    _LOGS_UPLOAD_JSON_LIMIT_BYTES,
    _ARCHIVE_IMPORT_JSON_LIMIT_BYTES,
    _body_parser_mounts,
    _effective_parser_limit,
    create_app,
)

# 头闸 413 的两键体（本边界约定，改形状 → 下面所有整体相等断言红）。
PAYLOAD_TOO_LARGE_BODY = {"code": "PAYLOAD_TOO_LARGE"}
# 旧头闸那把错尺：大于它、小于各路由真实上限的请求都曾被它误杀。
OLD_ONE_SIZE_LIMIT_BYTES = 16 * 1024 * 1024


def _real_app_client(tmp_path: Path) -> TestClient:
    """起**真 `create_app`**（不经夹具，走的就是 `src/server/app.py` 的
    `create_app` 里那条限额中间件）。工作区落在 `tmp_path`，不碰任何真目录。"""
    return TestClient(create_app(tmp_path / "canvas.json"))


def _pin_asset_center_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """资产中心一被请求就可能在盘上建真库真附件（2026-09-22 污染过
    `~/StardustCanvas/.asset-center` 一次）——根钉在 `tmp_path` 下，与 M6-f 同一纪律。"""
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "asset-center-root"))


# ── 单元：挂载表本身（不请求、不建 app）──────────────────────────────


def test_挂载表_注册序逐项固定(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """改坏：任何一项的路径写错 / 数值改错 → 逐项断言红。

    挂载表（`_body_parser_mounts`）注册序：14 项常驻 +
    `_COMFYUI_DESIGN_PROXY_ROUTE`（角色门，未设 env ⇒ 挂上——非 `"workspace"`
    都挂）+ `/api/connectors/mcp` 收尾 = 16 项；★ 本项目在图片编辑族之后加一格
    `/api/edit/text-edit`（E96-Ⅶ-18，与图片编辑族同限）⇒ 表 17 项。
    `/api/canvas` 那项是 `None` 哨兵 = 与 `MAX_REQUEST_BODY_BYTES` 同源
    （头闸/读闸同源是 `tests/server/test_app.py` 多条 monkeypatch 用例钉过的
    契约，不许就地写死）。
    """
    monkeypatch.delenv("STARDUST_GATEWAY_ROLE", raising=False)
    expected = (
        ("/api/files/content", "json", _FILES_CONTENT_JSON_LIMIT_BYTES),
        ("/api/assets/tags/batch", "json", _CANVAS_TAG_BATCH_JSON_LIMIT_BYTES),
        (
            "/api/assets/tags/mutations/batch",
            "json",
            _CANVAS_TAG_BATCH_JSON_LIMIT_BYTES,
        ),
        ("/api/logs/upload", "json", _LOGS_UPLOAD_JSON_LIMIT_BYTES),
        ("/api/projects/archive/import", "json", _ARCHIVE_IMPORT_JSON_LIMIT_BYTES),
        ("/api/edit/move-object", "json", _IMAGE_EDIT_JSON_LIMIT_BYTES),
        ("/api/edit/erase", "json", _IMAGE_EDIT_JSON_LIMIT_BYTES),
        ("/api/edit/redraw", "json", _IMAGE_EDIT_JSON_LIMIT_BYTES),
        ("/api/edit/outpaint", "json", _IMAGE_EDIT_JSON_LIMIT_BYTES),
        # ★ E96-Ⅶ-18 本项目新增口——与图片编辑族同限。
        ("/api/edit/text-edit", "json", _IMAGE_EDIT_JSON_LIMIT_BYTES),
        ("/api/media/heic-preview", "raw", _HEIC_PREVIEW_RAW_LIMIT_BYTES),
        ("/api/canvas", "json", None),
        ("/api/browser/automation", "json", _BROWSER_AUTOMATION_JSON_LIMIT_BYTES),
        ("/api/comfyui/workflows", "json", _COMFYUI_WORKFLOWS_JSON_LIMIT_BYTES),
        ("/api/generate", "json", _GENERATE_JSON_LIMIT_BYTES),
        (_COMFYUI_DESIGN_PROXY_ROUTE, "json", _COMFYUI_DESIGN_JSON_LIMIT_BYTES),
        ("/api/connectors/mcp", "json", _CONNECTORS_MCP_JSON_LIMIT_BYTES),
    )
    assert _body_parser_mounts() == expected


def test_角色门_workspace_不挂_其余角色都挂(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """改坏：角色门判反（`==`）或缺席 → 两条断言至少一条红。

    `_body_parser_mounts` 的角色门：只有 `STARDUST_GATEWAY_ROLE` 的字面值
    `"workspace"` 不挂；其它任何值（含未设）都挂。
    """
    monkeypatch.setenv("STARDUST_GATEWAY_ROLE", "workspace")
    prefixes_when_workspace = {prefix for prefix, _, _ in _body_parser_mounts()}
    assert _COMFYUI_DESIGN_PROXY_ROUTE not in prefixes_when_workspace

    monkeypatch.setenv("STARDUST_GATEWAY_ROLE", "edge")
    prefixes_when_edge = {prefix for prefix, _, _ in _body_parser_mounts()}
    assert _COMFYUI_DESIGN_PROXY_ROUTE in prefixes_when_edge


def test_头闸判定_传limit参_严格大于(monkeypatch: pytest.MonkeyPatch) -> None:
    """改坏：`>` 写成 `>=` / 传进来的 limit 被无视（回落默认 16MB）→ 后两条红。

    `_declared_body_size_exceeds_limit` 的比较是**严格大于**；limit 由挂载表
    传入，与模块默认（canvas 的 16MB）互不代管。
    """
    monkeypatch.setattr(server_app, "MAX_REQUEST_BODY_BYTES", 102400)
    assert server_app._declared_body_size_exceeds_limit("100", limit=1024) is False
    assert server_app._declared_body_size_exceeds_limit("1025", limit=1024) is True
    # 头缺失 → 头半放行（读半的事：两值都在时才比）。
    assert server_app._declared_body_size_exceeds_limit(None, limit=1024) is False


def test_解析器_逐格期望(monkeypatch: pytest.MonkeyPatch) -> None:
    """(路径, content-type) → 生效 limit 的整张小表。改坏任何一格 → 对应断言红。

    判据：`_mount_path_matches` 的段边界/大小写；`_effective_parser_limit` 里
    json 只认全等 `application/json`；raw 认一切合法媒体类型；默认兜底 100KB
    （`_DEFAULT_JSON_BODY_LIMIT_BYTES`）；无头/不合法头 → 没人认领
    （`_normalize_media_type` 回 `None`）。
    """
    monkeypatch.delenv("STARDUST_GATEWAY_ROLE", raising=False)
    one_mb = 1024 * 1024

    assert (
        _effective_parser_limit("/api/canvas", "application/json")
        == server_app.MAX_REQUEST_BODY_BYTES
    )
    # 子路径、尾斜杠、大小写——三种都被 `/api/canvas` 挂载认领。
    assert (
        _effective_parser_limit("/api/canvas/nodes/detail", "application/json")
        == server_app.MAX_REQUEST_BODY_BYTES
    )
    assert (
        _effective_parser_limit("/api/canvas/", "application/json")
        == server_app.MAX_REQUEST_BODY_BYTES
    )
    assert (
        _effective_parser_limit("/API/CANVAS", "application/json")
        == server_app.MAX_REQUEST_BODY_BYTES
    )
    # 段没结束：`/api/canvasx` 不归 canvas 挂载管 → 落 100KB 默认。
    assert (
        _effective_parser_limit("/api/canvasx", "application/json")
        == _DEFAULT_JSON_BODY_LIMIT_BYTES
    )
    # 1MB 专用挂载压过 100KB 默认（`_CANVAS_TAG_BATCH_JSON_LIMIT_BYTES`）。
    assert _effective_parser_limit("/api/assets/tags/batch", "application/json") == one_mb
    assert (
        _effective_parser_limit("/api/assets/tags/mutations/batch", "application/json")
        == one_mb
    )
    assert (
        _effective_parser_limit("/api/assets", "application/json")
        == _DEFAULT_JSON_BODY_LIMIT_BYTES
    )
    # multipart 没有任何 json/raw parser 认领 → 这一层不限（挂载表全是
    # json/raw，没有一项认 multipart）。
    assert (
        _effective_parser_limit(
            "/api/asset-center/import", "multipart/form-data; boundary=x"
        )
        is None
    )
    # canvas 挂载也不认 multipart——同一结论对"专用挂载的路径"成立。
    assert _effective_parser_limit("/api/canvas", "multipart/form-data") is None
    # 256MB 专用挂载（`_FILES_CONTENT_JSON_LIMIT_BYTES`）。
    assert (
        _effective_parser_limit("/api/files/content", "application/json")
        == _FILES_CONTENT_JSON_LIMIT_BYTES
    )
    assert (
        _effective_parser_limit("/api/files/content/nested", "application/json")
        == _FILES_CONTENT_JSON_LIMIT_BYTES
    )
    # raw 挂载：什么合法媒体类型都认。
    assert (
        _effective_parser_limit("/api/media/heic-preview", "application/octet-stream")
        == _HEIC_PREVIEW_RAW_LIMIT_BYTES
    )
    assert (
        _effective_parser_limit("/api/media/heic-preview", "application/json")
        == _HEIC_PREVIEW_RAW_LIMIT_BYTES
    )
    # 无头 / 垃圾头 → 没人认领。
    assert _effective_parser_limit("/api/canvas", None) is None
    assert _effective_parser_limit("/api/media/heic-preview", "not-a-media-type") is None
    # 参数剥掉、大小写折掉（`_normalize_media_type`）。
    assert (
        _effective_parser_limit("/api/anything", "application/json; charset=utf-8")
        == _DEFAULT_JSON_BODY_LIMIT_BYTES
    )
    assert (
        _effective_parser_limit("/api/anything", "APPLICATION/JSON")
        == _DEFAULT_JSON_BODY_LIMIT_BYTES
    )
    # `.trim()` 是 JS 的 ⇒ 用 `src/canvas/prune.py` 的 `trim_text` 不是
    # `str.strip()`：U+FEFF（BOM）前缀会被 JS trim 掉、Python 的 strip 不去——
    # 退回 str.strip() 这条就红。
    assert (
        _effective_parser_limit("/api/anything", chr(0xFEFF) + "application/json")
        == _DEFAULT_JSON_BODY_LIMIT_BYTES
    )
    # urlencoded 走全局默认（`_DEFAULT_JSON_BODY_LIMIT_BYTES`）。
    assert (
        _effective_parser_limit("/api/anything", "application/x-www-form-urlencoded")
        == _DEFAULT_JSON_BODY_LIMIT_BYTES
    )
    # `+json` 后缀**不**被认（`_effective_parser_limit` 的 json 匹配是两半全等）。
    assert _effective_parser_limit("/api/anything", "application/vnd.api+json") is None
    assert _effective_parser_limit("/api/anything", "text/plain") is None


# ── 端到端：真 create_app + 真请求（全部落 tmp_path）───────────────────


def test_import_multipart_17MB_不再被全局16MB拦(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """改坏：头闸退回"全局一把 16MB"→ 本用例红（413 两键，不是 400 三键）。

    `POST /api/asset-center/import` 的 200MB 上限在路由自己的读链；json/raw
    挂载一个都不认 multipart（`_body_parser_mounts` 全表）⇒ 17MB（>16MB 旧尺、
    <200MB 真实上限）必须**穿过头闸**、进到路由自己的读链里被处理。这里给的是
    坏 ZIP：路由回 400 `import_invalid_zip` 三键信封（M6-f；见
    `src/canvas/asset_center/zip_io.py` 的 `import_invalid_zip`），足以证明
    "过得了头闸"且"处理它的是路由"。
    """
    _pin_asset_center_root(tmp_path, monkeypatch)
    client = _real_app_client(tmp_path)
    broken_zip = b"PK\x03\x04" + b"\x00" * (OLD_ONE_SIZE_LIMIT_BYTES + 1)

    response = client.post("/api/asset-center/import", files={"file": ("x.zip", broken_zip)})

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "import_invalid_zip"
    assert response.json()["httpStatus"] == 400


def test_资产中心_json_超100KB_头闸就地413(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """改坏：默认兜底写成 16MB / 资产中心误入某个专用挂载 → 本用例红（非 413）。

    `/api/asset-center/*` 不在任何专用挂载上 → 全局 json 默认 100KB
    （`_DEFAULT_JSON_BODY_LIMIT_BYTES`）。content-length 101KB 的
    JSON 在**头半**就该被拒（`_declared_body_size_exceeds_limit`：不读 body
    直接 413），体是本边界两键约定。
    """
    _pin_asset_center_root(tmp_path, monkeypatch)
    client = _real_app_client(tmp_path)
    payload = '{"type": "custom", "name": "x", "attachments": [], "pad": "' + "x" * (
        _DEFAULT_JSON_BODY_LIMIT_BYTES + 1
    ) + '"}'

    response = client.post(
        "/api/asset-center/entities",
        content=payload,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json() == PAYLOAD_TOO_LARGE_BODY


def test_tags_batch_600KB_过得了100KB默认(
    tmp_path: Path,
) -> None:
    """改坏：1MB 专用挂载丢了 / 写成默认 100KB → 本用例红（413，不是 400）。

    600KB 在 (100KB, 1MB) 开区间里——**只有** `/api/assets/tags/batch` 的 1MB
    专用挂载（`_CANVAS_TAG_BATCH_JSON_LIMIT_BYTES`）能放它过。穿过头闸后由
    路由自己的 1MB 读闸收下，再被 DTO 闸以白名单外键拒成 400（`property pad
    should not exist`）。断言 400 = 证明它走完了整条链而不是死在任何一道闸上。
    """
    client = _real_app_client(tmp_path)
    payload = '{"pad": "' + "x" * (600 * 1024) + '"}'

    response = client.patch(
        "/api/assets/tags/batch",
        content=payload,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_REQUEST"
    assert response.json()["message"] == "property pad should not exist"


def test_files_content_json_17MB_过得了头闸(
    tmp_path: Path,
) -> None:
    """改坏：头闸退回 16MB 一刀切 → 本用例红（413，不是 400）。

    `/api/files/content` 挂的是 256MB 专用 parser
    （`_FILES_CONTENT_JSON_LIMIT_BYTES`）。17MB JSON 必须穿过头闸、进到路由的
    256MB 读闸，再被 DTO 闸拒成 400（`src/server/routers/file_writes.py` 的
    `CONTENT_MAX_BODY_BYTES` / `DEFAULT_MAX_BODY_BYTES` 双口径早已钉住读半——
    这里只测头半）。
    """
    client = _real_app_client(tmp_path)
    payload = '{"pad": "' + "x" * (OLD_ONE_SIZE_LIMIT_BYTES + 1) + '"}'

    response = client.put(
        "/api/files/content",
        content=payload,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_REQUEST"
    assert response.json()["message"] == "property pad should not exist"


def test_canvas子路径_头闸随模块常量(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """改坏：canvas 挂载就地写死 16MB（不读 `MAX_REQUEST_BODY_BYTES`）→ 本用例红。

    `tests/server/test_app.py` 的多条 monkeypatch 用例打的是 `/api/canvas` 本尊；
    这里打**子路径** `/api/canvas/nodes/detail`——钉的是挂载的**前缀匹配**也走
    同一个来源（`_mount_path_matches` 认 `/api/canvas/…` 全家）。
    """
    monkeypatch.setattr(server_app, "MAX_REQUEST_BODY_BYTES", 100)
    client = _real_app_client(tmp_path)

    response = client.post(
        "/api/canvas/nodes/detail",
        content=b"x" * 101,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json() == PAYLOAD_TOO_LARGE_BODY


def test_urlencoded_全局100KB(tmp_path: Path) -> None:
    """改坏：全局垫底丢了 / urlencoded 不认领 → 本用例红（非 413）。

    `/api/canvas` 的 json 挂载**不认** urlencoded（`_effective_parser_limit`
    的 json 匹配全等）→ 落到全局 urlencoded 默认，同为 100KB
    （`_DEFAULT_JSON_BODY_LIMIT_BYTES`）⇒ content-length 101KB 的
    表单体在头半被拒。
    """
    client = _real_app_client(tmp_path)

    response = client.post(
        "/api/canvas",
        content=b"x" * (_DEFAULT_JSON_BODY_LIMIT_BYTES + 1),
        headers={"content-type": "application/x-www-form-urlencoded"},
    )

    assert response.status_code == 413
    assert response.json() == PAYLOAD_TOO_LARGE_BODY


def test_分块无content_length_头闸放行_资产中心读闸收口(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """改坏：读闸口径换成头闸的（或读闸被拆掉）→ 本用例红。

    分块传输没有 content-length——头半看不见（`_declared_body_size_exceeds_limit`
    两值都在才比）⇒ 放行；收口的是**读半**的边收边数
    （`src/server/routers/asset_center.py` 的 `_read_body` 逐块累计、超
    `_BODY_LIMIT_BYTES` 即 413，分块并不被绕过）。资产中心读闸回的是它自己的
    **三键**信封（`file_too_large`，见 `src/canvas/asset_center/error_envelope.py` 的
    `STATUS_TO_DEFAULT_CODE`）——与头闸两键不同体，恰好用来分辨这道 413 出自
    哪一层。
    """
    _pin_asset_center_root(tmp_path, monkeypatch)
    client = _real_app_client(tmp_path)
    payload: Iterator[bytes] = iter(
        [b'{"pad": "' + b"x" * (150 * 1024) + b'"}']
    )

    response = client.post(
        "/api/asset-center/entities",
        content=payload,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json()["code"] == "file_too_large"
    assert response.json()["httpStatus"] == 413
