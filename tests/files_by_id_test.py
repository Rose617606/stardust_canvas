r"""M8 静态文件的第二条（`src/server/routers/files_by_id.py`）。

`GET /files/id/{asset_id}` → 那个资产行的文件字节。

## 期望值的来源

**两类，逐条标在用例里**：

1. **本仓路由的真实应答** —— `TestClient` 打真路由，头/状态码/字节逐个断言。
2. **本仓路由的次序差分** —— `test_次序判别_两种包含次序是两种行为` 把两种次序**都摆出来**，
   输出确实不同（这是本文件那条哨兵的**代价说明**）。

## 为什么这条非得单独一个文件、还要谈次序

`media_files.py` 的 `/files/{requested_path:path}`（同族通配路由）里
`path` 转换器**吃斜杠**，所以它**也能匹配** `/files/id/<任何东西>`。
Starlette 按注册次序取第一个命中 ⇒ **本 router 必须排在 `media_files_router` 之前**。

只要注册次序把本 router 放在前面就安全；要额外小心，只是因为**两条路由现在住在两个文件里**。

## 本文件钉的四件事

1. **路由形状**：`(方法, 路径)` 一条不差 + **只读**；
2. **出网形状**：200 的真字节 / 404 的**空体**（两种身份分得开）、`Cache-Control`、Range；
3. **三格 404**：资产行查不到 / 行在盘上不在 / 行指向的不是普通文件；
4. **次序**：行为差分 + `app.py` 哨兵。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.app import create_app
from server.routers import files_by_id, media_files

# 跨目录借测试助手（同族先例：`tests/server/test_thumbnail_routes.py` 挂 tests/canvas）：
# 本文件住在 tests/ 根，`tests/server` 不在默认 sys.path 上。
sys.path.insert(0, str(Path(__file__).resolve().parent / "server"))

from thumbnail_test_support import make_png_bytes, read_png_size  # noqa: E402

# 1x1 PNG 的真字节（75 字节）。与 `test_media_files_routes.py` 同一份语料——
# `FileResponse` 按扩展名回 `image/png`（同族路由已覆盖）。
PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
    "00000049454e44ae426082"
)

# 正文那一格：内容一眼认得出，200 只有"路由接上了**且**字节真的出网"才出得来。
PAYLOAD = b"BY-ID-WIRED-0123456789"

# 同族通配路由住在 `media_files.router` 里（`@router.get("/files/{requested_path:path}")`）。
# 它在 `create_app()` 里是**其中一个** `_IncludedRouter`（本仓 FastAPI 的
# `include_router` **不把子路由摊平**进 `app.router.routes`）——所以锚点是那个对象，
# 不是路径串（**按符号找，不按行号**）。
WILDCARD_ROUTE_OWNER = media_files.router


def _insert_before_wildcard(app: FastAPI) -> None:
    """夹具：把本 router 那一条**插到**通配路由之前——**`app.py` 注册要做的正是这件事**。

    ⚠️ **为什么不能用 `app.include_router(...)` 排次序**：`create_app()` **已经**把
    `media_files_router` 挂进去了（`app.py` 的 `include_router(media_files_router)`），
    后 include 的永远排在它后面 ⇒ 插在它后面 = 被通配路由吃掉
    （`test_次序判别_两种包含次序是两种行为` **实测**了这件事：`200` → `404` 空体）。

    ⚠️ 锚点用的是 `_IncludedRouter.original_router is media_files.router`——
    **本仓的 FastAPI 把每个 `include_router` 收成一个 `_IncludedRouter` 对象**，
    子路由**不在** `app.router.routes` 里平铺，所以按路径串找会直接落进 `StopIteration`。
    """
    routes = app.router.routes
    index = next(
        position
        for position, route in enumerate(routes)
        if getattr(route, "original_router", None) is WILDCARD_ROUTE_OWNER
    )
    routes[index:index] = list(files_by_id.router.routes)


# 本 router 自己那一份 `_IncludedRouter`（接线后 `create_app()` 里就有）——
# 挪次序用（见 `_move_after_wildcard` 的 Why）。**按"孩子里有那条路径"认，
# 不按名字、不按行号**（同 `WILDCARD_ROUTE_OWNER` 那条规矩）。
def _is_files_by_id_wrapper(route: object) -> bool:
    original = getattr(route, "original_router", None)
    if original is None:
        return False
    return any(
        getattr(child, "path", None) == "/files/id/{asset_id}"
        for child in getattr(original, "routes", ())
    )


def _move_after_wildcard(app: FastAPI) -> None:
    """夹具：把本 router 那一份**从它当前位置摘掉、追加到路由表末尾**。

    **Why 不用 `app.include_router(...)`**：`create_app()` 现在**已经**把这一族挂在
    正确位置上了，再 include 一遍只是多一份**够不到**的副本——请求照样命中前面那份，
    回 200。要摆"错误次序"，必须把**已挂的那一份**挪走。

    **这就是"注册时排错位置"那件事的等价物**：Starlette 按注册次序取第一个命中，
    排在末尾 = 排在通配路由之后 = 被吃掉。
    """
    routes = app.router.routes
    wrapper = next(route for route in routes if _is_files_by_id_wrapper(route))
    routes.remove(wrapper)
    routes.append(wrapper)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """一个真工作区 + 一份真资产行（`vault.enroll_asset` 建的，`path` 是工作区相对路径）。"""
    ws = tmp_path / "workspace"
    (ws / "media").mkdir(parents=True)
    (ws / "media" / "photo.png").write_bytes(PNG_BYTES)
    (ws / "media" / "note.txt").write_text("plain text", encoding="utf-8")
    (ws / ".stardust").mkdir()
    (ws / ".stardust" / "secret.txt").write_text("dotfile", encoding="utf-8")
    return ws


def _enroll(app: FastAPI, absolute: Path, **kwargs: object) -> str:
    """给一份**真资产行**，返回它的 `assetId`。"""
    outcome = app.state.canvas_service.vault.enroll_asset(absolute, **kwargs)
    assert outcome.kind == "enrolled", outcome
    return str(outcome.record["id"])


@pytest.fixture
def client(workspace: Path):
    app = create_app(workspace / "canvas.json")
    _insert_before_wildcard(app)
    with TestClient(app) as test_client:
        yield test_client


# ════════════════════════════════════════════════════════════════════
# 1. 路由形状
# ════════════════════════════════════════════════════════════════════


def test_路由表就是那一条() -> None:
    """★ **判别格**：`(方法, 路径)` 完全相等 + **条数闸**。

    本路由暴露 `GET /files/id/{asset_id}`；资产 id 是**单段**（`[^/]+`）口径，所以这里
    用普通路径参数、**不是** `:path`——下面 `test_多段路径落到同族通配路由` 钉这件事。
    """
    operations = [
        (sorted(route.methods), route.path)  # type: ignore[attr-defined]
        for route in files_by_id.router.routes
    ]
    assert operations == [(["GET"], "/files/id/{asset_id}")]
    assert len(files_by_id.router.routes) == 1
    assert files_by_id.ASSET_FILE_ROUTE == "/files/id/{asset_id}"


def test_只认GET(client: TestClient, workspace: Path) -> None:
    """本 router 只有 GET——没有写方法。

    写方法必须 405：**这条不是"顺便"**——它是"读口子上不开写口子"那一条的直接判据
    （同族 `test_media_files_routes.py` 的 `test_route_is_read_only`）。
    """
    asset_id = _enroll(client.app, workspace / "media" / "note.txt")  # type: ignore[arg-type]
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        response = client.request(method, f"/files/id/{asset_id}")
        assert response.status_code == 405, f"{method}: {response.status_code}"


# ════════════════════════════════════════════════════════════════════
# 2. 出网形状（真字节）
# ════════════════════════════════════════════════════════════════════


def test_按资产id出真字节(client: TestClient, workspace: Path) -> None:
    """★ **判别格**：资产行 → `asset_resolve` 解出盘上路径（点文件按 `dotfiles: "allow"` 放行）
    → 200 + 那个文件的字节。

    内容类型按扩展名——同族路由的读数：`a.png` 回 `image/png`。
    """
    asset_id = _enroll(client.app, workspace / "media" / "photo.png")  # type: ignore[arg-type]
    response = client.get(f"/files/id/{asset_id}")
    assert response.status_code == 200, response.text
    assert response.content == PNG_BYTES
    assert response.headers["content-type"] == "image/png"
    assert response.headers["accept-ranges"] == "bytes"


def test_资产行指到点文件也放行(client: TestClient, workspace: Path) -> None:
    """点文件**放行**（`dotfiles: "allow"` 口径；该选项默认是 `"ignore"`）。

    这一格与同族通配路由**同一条口径**：它们共用同一个 `_serve_static_file`，
    所以"点文件放不放"只有一个答案。
    """
    asset_id = _enroll(client.app, workspace / ".stardust" / "secret.txt")  # type: ignore[arg-type]
    response = client.get(f"/files/id/{asset_id}")
    assert response.status_code == 200
    assert response.content == b"dotfile"


def test_cache_control与同族同值(client: TestClient, workspace: Path) -> None:
    """`maxAge` 缺省时写 `public, max-age=0`。

    Starlette 的 `FileResponse` **不写**这个头（同族路由实测过），所以是我们要补的；
    这里断言它与 `media_files.CACHE_CONTROL_VALUE` **是同一个常量**——
    "两条路由的出网形状恒等"这句话得有个判据。
    """
    asset_id = _enroll(client.app, workspace / "media" / "photo.png")  # type: ignore[arg-type]
    response = client.get(f"/files/id/{asset_id}")
    assert response.headers["cache-control"] == media_files.CACHE_CONTROL_VALUE
    assert files_by_id is not None  # 用一下 import，避免 lint 判未使用


def test_range请求回206(client: TestClient, workspace: Path) -> None:
    """`acceptRanges: true` 口径 → 206 + `Content-Range`。

    ★ 这一格证明"尾巴真的共用了"：Range / 条件请求全在 `_serve_static_file` 里，
    本 router 没有自己再实现一遍。
    """
    asset_id = _enroll(client.app, workspace / "media" / "photo.png")  # type: ignore[arg-type]
    response = client.get(f"/files/id/{asset_id}", headers={"Range": "bytes=0-7"})
    assert response.status_code == 206
    assert response.content == PNG_BYTES[:8]
    assert response.headers["content-range"] == f"bytes 0-7/{len(PNG_BYTES)}"


def test_条件请求命中回304(client: TestClient, workspace: Path) -> None:
    """第二次带 `If-None-Match` ⇒ 304。

    `ETag` 形如 `W/"<size16>-<mtime16>"`（`stattag` 口径），
    两次请求同一个未改动的文件必然命中。
    """
    asset_id = _enroll(client.app, workspace / "media" / "photo.png")  # type: ignore[arg-type]
    first = client.get(f"/files/id/{asset_id}")
    etag = first.headers["etag"]
    second = client.get(f"/files/id/{asset_id}", headers={"If-None-Match": etag})
    assert second.status_code == 304
    assert second.content == b""


# ════════════════════════════════════════════════════════════════════
# 3. 三个 404（都是**空体**）
# ════════════════════════════════════════════════════════════════════


def _assert_empty_404(response) -> None:
    assert response.status_code == 404, response.text
    assert response.content == b"", "解析不出资产路径——一个字节都不发"


def test_资产行查不到时空体404(client: TestClient) -> None:
    """解析不出资产路径时：记一条 warning（`Asset not found: <assetId>`）、回 **404 空体**。

    ⚠️ 别习惯性回 `{"detail": …}`：那是另一条通道，客户端会开始依赖它
    （同族路由的模块 docstring 里同一句话）。
    """
    _assert_empty_404(client.get("/files/id/not-an-asset-id"))


def test_行在盘上文件却不在时空体404(client: TestClient, workspace: Path) -> None:
    """`asset_resolve` 里 `os.path.exists(workspace_path)` 为假 ⇒ 回 `None`
    ⇒ 控制器第一格就 404。

    这正是"资产文件在盘上不在"那一支的入口。
    """
    asset_id = _enroll(client.app, workspace / "media" / "note.txt")  # type: ignore[arg-type]
    (workspace / "media" / "note.txt").unlink()
    _assert_empty_404(client.get(f"/files/id/{asset_id}"))


def test_资产行指向目录时空体404(client: TestClient, workspace: Path) -> None:
    r"""★ **判别格**：`asset_resolve` 判的是"盘上在不在"（`os.path.exists`，**不看类型**），
    所以**目录也算"解得到"**；真正拦住它的是下一句的 `isFile()` 检查。

    **怎么造出这一格**：`enroll_asset` **拒收目录**（`rejected / hash-failed`，
    `Permission denied`）——所以"行指向目录"只可能是**登记之后**盘上那个路径变成了目录。
    用例就照这条路走：先登记一个文件、再把它换成一个同名目录。

    这一格是**两条判据的分界**：把 `_stat_regular_file` 那一层去掉，
    目录就会被 `FileResponse` 拿去发（或抛 500），本用例会红。
    """
    asset_id = _enroll(client.app, workspace / "media" / "note.txt")  # type: ignore[arg-type]
    target = workspace / "media" / "note.txt"
    target.unlink()
    target.mkdir()
    _assert_empty_404(client.get(f"/files/id/{asset_id}"))


def test_空assetId那一格(client: TestClient) -> None:
    """`/files/id/` —— `id/{asset_id}` **不匹配**（少一段）⇒ 落到同族通配路由
    ⇒ 按工作区相对路径 `id/` 找 ⇒ 工作区里没有 `id` 这个路径 ⇒ **404 空体**。

    ⚠️ 这一格**故意不断言"是本 router 回的"**：两种次序下结论相同（都是 404 空体），
    所以它测的是**线上行为**、不是次序。次序由 `test_次序判别…` 那条负责。
    """
    _assert_empty_404(client.get("/files/id/"))


def test_多段路径落到同族通配路由(client: TestClient, workspace: Path) -> None:
    r"""`:asset_id` 是**单段**（`[^/]+`）⇒ `/files/id/a/b` **不匹配**
    `id/{asset_id}`，落到同族通配路由 ⇒ 把 `id/a/b` 当工作区相对路径
    ⇒ 查不到 ⇒ **404 空体**。

    ★ 这一条钉的是**"用的是同一族的段口径"**（FastAPI 的 `{asset_id}`
    同样不吃斜杠）：若谁把它改成 `{asset_id:path}`，`/files/id/media/photo.png`
    就会被当成 assetId=`media/photo.png` → 查库查不到 → 404（结论巧合相同），
    但 `/files/id/` 那一格与次序判别的语义会变。
    """
    response = client.get("/files/id/media/photo.png")
    _assert_empty_404(response)


# ════════════════════════════════════════════════════════════════════
# 4. 缩略图宽度链 `?w=` 与 panorama_preview
# ════════════════════════════════════════════════════════════════════


def test_w参数_真图出缩略图_非图回原字节(
    client: TestClient, workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """`?w=` 接真缩略图：真图被缩、非图回原字节。

    `serve_asset_file_by_id` 对 `is_image_file(str(resolved_path))` 为真时调
    `_serve_image_thumbnail` → `ImageThumbnail.get`（只缩不放，失败才回原字节）；
    非图（`.txt`）根本不进图像分支。

    尺寸口径：`_generate` 按 `js_round(高*宽/源宽)` 算高、`.png` 保格式；
    出网经 `_serve_static_file`（`Cache-Control: public, max-age=0`）。所以 400x200
    的图要 `w=100` ⇒ 100x50 的 PNG。
    """
    image_bytes = make_png_bytes(400, 200)
    (workspace / "media" / "photo.png").write_bytes(image_bytes)
    image_id = _enroll(client.app, workspace / "media" / "photo.png")  # type: ignore[arg-type]
    note_id = _enroll(client.app, workspace / "media" / "note.txt")  # type: ignore[arg-type]

    with caplog.at_level("WARNING"):
        response = client.get(f"/files/id/{image_id}?w=100")
        non_image = client.get(f"/files/id/{note_id}?w=100")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "public, max-age=0"
    assert response.content != image_bytes
    assert read_png_size(response.content) == (100, 50)

    assert non_image.status_code == 200
    assert non_image.content == b"plain text"

    assert not any("thumbnail" in record.message.lower() for record in caplog.records)


def test_panorama_preview_clean被忽略并记warning(
    client: TestClient, workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """`panorama_preview=clean` 的语义：改发旁挂的干净版
    （`<dir>/.stardust/panorama-previews/<basename>`）。

    本仓库没建那一套 ⇒ **发未处理的文件字节** + **记一条 warning**——与同族通配路由的口径**同一条**。
    """
    asset_id = _enroll(client.app, workspace / "media" / "photo.png")  # type: ignore[arg-type]
    with caplog.at_level("WARNING"):
        response = client.get(f"/files/id/{asset_id}?panorama_preview=clean")
    assert response.status_code == 200
    assert response.content == PNG_BYTES
    assert any("panorama" in record.message.lower() for record in caplog.records)


# ════════════════════════════════════════════════════════════════════
# 5. ★ 次序：行为差分 + 哨兵
# ════════════════════════════════════════════════════════════════════


def test_次序判别_两种包含次序是两种行为(tmp_path: Path) -> None:
    """★ **判别格**（本文件里最重的一条）：把**两种次序都摆出来**，证明差别是真的。

    | 次序 | `GET /files/id/<真 assetId>` |
    |---|---|
    | 本 router **在前**（要求的） | **200 + 资产字节** |
    | 本 router 在后 | 被 `serve_workspace_file` 接走，把 `id/<assetId>` 当工作区相对路径 ⇒ **404 空体** |

    ⚠️ 两个 app 都是 `create_app()` 起的**真** app（`media_files` 已在里面），
    差别只有一处：本 router 那一条在路由表里是在通配路由**之前**还是**之后**。
    这就是"次序要求"的**代价说明**——不是风格问题，是 200 与 404 的区别。

    ## ★ 接线之后，这一条的**摆法**（判据不变）

    `create_app()` 已经把本 router 挂在**正确**位置上了；再
    `wrong.include_router(files_by_id.router)` 一遍只是多一份**够不到**的副本——
    请求照样命中前面那份，回 **200**，摆不出"错误次序"。
    **所以 (b) 改成"把已经挂好的那一份挪到末尾"**——它才是"注册在
    `media_files_router` 之后"这件事在**同一张路由表**上的等价物。判据（404 + 空体）不变。

    (a) 那半不再插 `_insert_before_wildcard(correct)`：`create_app()` 本身就是正确次序，
    再插一份就是重复注册——(a) 钉的是**真接线的那一条**，比插出来的那一条更强。

    ⚠️ **`client` 夹具仍留着 `_insert_before_wildcard`**（本文件其余用例靠它）：
    接线后它插的那一份成了**够不到的重复副本**（前面那条更先命中）。**行为无变化**
    （那些用例跑的还是接线那条），夹具保持原样，避免牵动其余用例。
    """
    ws = tmp_path / "workspace"
    (ws / "media").mkdir(parents=True)
    payload = b"ORDERING-MATTERS-0123456789"
    (ws / "media" / "payload.bin").write_bytes(payload)

    # (a) 正确次序：**接线后的真 `create_app()` 自己就是这个次序**（不用再插）
    correct = create_app(ws / "canvas.json")
    asset_id = _enroll(correct, ws / "media" / "payload.bin")
    ok = TestClient(correct).get(f"/files/id/{asset_id}")
    assert ok.status_code == 200, ok.text
    assert ok.content == payload

    # (b) 错误次序：把本 router 那一份挪到路由表末尾（= 通配路由之后）
    wrong = create_app(ws / "canvas.json")
    asset_id_wrong = _enroll(wrong, ws / "media" / "payload.bin")
    _move_after_wildcard(wrong)
    shadowed = TestClient(wrong).get(f"/files/id/{asset_id_wrong}")
    assert shadowed.status_code == 404, (
        "错误次序下应该被通配路由吃掉——若这里回了 200，说明次序要求已经不成立，"
        "app.py 的那条接线约束该撤"
    )
    assert shadowed.content == b""


def test_接线次序哨兵_必须排在media_files之前() -> None:
    """★ **哨兵**：`app.py` 里一旦出现 `files_by_id_router`，本 router 的注册**必须**
    排在 `media_files_router` **之前**（`include_router` 调用的先后就是 Starlette 的
    匹配次序）。

    **它什么时候没牙**：`app.py` 里没有 `files_by_id_router` 时直接返回。
    **它什么时候红**：`app.include_router(files_by_id_router)` 出现在
    `media_files_router` 那一行之后。红的时候把 `server.routers.files_by_id` 的 `router`
    的 include 移到 `include_router(media_files_router)` 那一行**之前**。

    ⚠️ 这是**哨兵不是断言**——次序正确之后，它仍然会因为"两行都在"而绿（这是它该做的）；
    真要撤它，请随同 `asset_preview` / `canvas_references` 那两条同类"接线欠账"哨兵一起撤，
    别在本地删掉了事。
    """
    app_source = (
        Path(__file__).resolve().parent.parent / "src" / "server" / "app.py"
    ).read_text(encoding="utf-8")
    if "files_by_id_router" not in app_source:
        # 还没接线——这一支是**当前状态**，哨兵在这条分支上没有牙（见末尾「反向义务」）。
        return

    mine = app_source.index("files_by_id_router")
    wildcard = app_source.index("media_files_router")
    assert mine < wildcard, (
        "★ 次序错了：`files_by_id_router` 必须注册在 `media_files_router` 之前，"
        "否则 `/files/id/{assetId}` 会被 `/files/{path:path}` 吃掉（"
        "`test_次序判别_两种包含次序是两种行为` 实测了 200 → 404）。"
    )


# ════════════════════════════════════════════════════════════════════
# 反向义务（纪律 #24 后半）：**哪几条没牙**，说清楚
# ════════════════════════════════════════════════════════════════════
#
# | 用例 | 为什么加不出牙 |
# |---|---|
# | `test_接线次序哨兵_必须排在media_files之前` 的 `if "files_by_id_router" not in app_source: return` | ★ **没牙的是这一支**：`app.py` 里没有 `files_by_id_router` 时走的就是它。**有牙的是另一支**——`app.py` 一接上，`mine < wildcard` 就变成真判据（错的次序会红）。这条是"哨兵"，**不是"断言"**。 |
# | `test_多段路径落到同族通配路由` | **覆盖格不是判别格**：改成 `{asset_id:path}` 之后结论**巧合相同**（都是 404 空体）。它钉的是**线上行为**，钉不住"用的是哪一种段口径"——那一格的真判据在 `test_路由表就是那一条`（路径串完全相等）。 |
# | `test_cache_control与同族同值` 里的 `assert files_by_id is not None` | **纯装饰**：只是把 import 用掉。**明写在这儿**——说不出"我哪条没牙"的人等于说"我每条都有牙"。 |
# | `test_空assetId那一格` | **覆盖格**：两种次序下结论相同（都是 404 空体），它测不到次序。**故意如此**（见它的 docstring）。 |
# | 全部 `client` 夹具用例 | ★ **夹具自己插了路由**（`_insert_before_wildcard`）⇒ 它们**管不了 `app.py` 的接线**。这个坑有先例：`test_media_files_routes.py` 的模块 docstring 记着"把 `app.py` 那行注释掉，夹具撑腰的 22 条一条不红"。**接线的判别格是上面那条哨兵**——它读的是 `app.py` 源码。 |
