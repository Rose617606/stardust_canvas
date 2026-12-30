"""media 文件服务（`src/server/routers/media_files.py`）的读侧行为。

## 本文件钉的格子

1. **越界必须拒**（这是本仓库第一处"按路径读文件"的口子）：`..`、绝对路径、
   前缀兄弟目录、**符号链接/联结逃逸**——逐个造输入证明它拦得住；
2. **出网形状**：200 的字节与内容类型、404 的**空体**、400 的 `{code, message}`；
3. **只读**：这条路由只认 GET/HEAD，写方法一律 405；
4. **缩略图**：`?w=` 对图片走缩略图，非图回原字节。

## 判据怎么来的

期望值由两部分构成：`src/server/routers/media_files.py` 的本仓实现
（`safe_resolve` / `decode_files_path` / `_serve_static_file` 等），以及
Starlette / FastAPI 的真实应答（头、状态码、路由层对 `..` 的处置）。
没有一条是"我觉得应该是"。

## 接线

路由由 `src/server/app.py` 的 `create_app` 用
`app.include_router(media_files_router)` 接入；本文件的 `client` 夹具直接调用
`create_app`，所以夹具撑腰的用例也覆盖接线。
`test_create_app_registers_files_route_and_serves_real_bytes` 不使用夹具、
自己起 `create_app()`，单独钉"注册 + 真字节出网"。

引用本文件的符号一律按名字搜，不写行号。
"""

import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from server.app import create_app
from server.routers import media_files
from server.routers.media_files import (
    CACHE_CONTROL_VALUE,
    INVALID_PATH_CODE,
    MALFORMED_URL_ENCODING_CODE,
    PATH_TRAVERSAL_MESSAGE,
    MALFORMED_URL_ENCODING_MESSAGE,
)
from thumbnail_test_support import make_png_bytes, read_png_size

# 1x1 PNG 的真字节（75 字节；`FileResponse` 回 `content-type: image/png`）。
PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
    "00000049454e44ae426082"
)

# POSIX 下"绝对路径"的那一格。`/etc/passwd` 在 Windows 上会被 `os.path.join`
# 当成"当前盘符的根"，两条分支都该被拒——这里两种都造。
POSIX_ABSOLUTE_PATH = "%2Fetc%2Fpasswd"
WINDOWS_ABSOLUTE_PATH = "C:%5CWindows%5Cwin.ini"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """一个真工作区：`<ws>/canvas.json` 的父目录就是工作区根（`Canvas.workspace_dir`）。"""
    ws = tmp_path / "workspace"
    (ws / "media" / "sub").mkdir(parents=True)
    (ws / "media" / "a.png").write_bytes(PNG_BYTES)
    (ws / "media" / "sub" / "deep.png").write_bytes(PNG_BYTES)
    (ws / "media" / "中文 名.png").write_bytes(PNG_BYTES)
    # 点文件：`serve_workspace_file` 不按 `.` 前缀过滤，所以 `.stardust/` 下要读得到。
    (ws / ".stardust").mkdir()
    (ws / ".stardust" / "note.txt").write_text("dotfile", encoding="utf-8")
    return ws


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """工作区**外**的一个兄弟目录——越界的靶子。"""
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (outside_dir / "secret.txt").write_text("TOP SECRET", encoding="utf-8")
    return outside_dir


@pytest.fixture
def client(workspace: Path):
    app = create_app(workspace / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


# ── 正常路径：真的把字节吐出来 ────────────────────────────────────────


def test_serves_workspace_relative_file_with_real_bytes(client: TestClient) -> None:
    """`GET /files/<工作区相对路径>` → 200 + 原字节 + 按扩展名的内容类型。

    内容类型由扩展名决定，认不出的扩展名回 `application/octet-stream`
    （a.png → `image/png`，`x.weirdext` → `application/octet-stream`）。
    """
    response = client.get("/files/media/a.png")
    assert response.status_code == 200
    assert response.content == PNG_BYTES
    assert response.headers["content-type"] == "image/png"
    assert response.headers["accept-ranges"] == "bytes"


def test_serves_nested_path(client: TestClient) -> None:
    """子目录要能进去（`{*path}` 是通配段）。"""
    response = client.get("/files/media/sub/deep.png")
    assert response.status_code == 200
    assert response.content == PNG_BYTES


def test_serves_percent_encoded_non_ascii_name(client: TestClient) -> None:
    """`%E4%B8%AD...` 要解成真文件名（`decode_files_path` → `safe_resolve`）。"""
    response = client.get("/files/media/%E4%B8%AD%E6%96%87%20%E5%90%8D.png")
    assert response.status_code == 200
    assert response.content == PNG_BYTES


def test_serves_dotfiles(client: TestClient) -> None:
    """点文件放行——路径判据不按 `.` 前缀过滤。"""
    response = client.get("/files/.stardust/note.txt")
    assert response.status_code == 200
    assert response.content == b"dotfile"


def test_cache_control_matches_express_send_default(client: TestClient) -> None:
    """没有显式缓存时长时，`Cache-Control` 固定为 `public, max-age=0`。

    ⚠️ Starlette 的 `FileResponse` **不写** `Cache-Control`，这一格由
    `src/server/routers/media_files.py` 的 `CACHE_CONTROL_VALUE` 补齐。
    """
    response = client.get("/files/media/a.png")
    assert response.headers["cache-control"] == CACHE_CONTROL_VALUE


def test_range_request_serves_partial_content(client: TestClient) -> None:
    """Range 请求 → 206：`Accept-Ranges: bytes`，回 `content-range` 指定的那一段。"""
    response = client.get("/files/media/a.png", headers={"Range": "bytes=0-7"})
    assert response.status_code == 206
    assert response.content == PNG_BYTES[:8]
    assert response.headers["content-range"] == f"bytes 0-7/{len(PNG_BYTES)}"


# ── 404：**空体**，不带 JSON 错误体 ───────────────────────────────


def test_missing_file_is_404_with_empty_body(client: TestClient) -> None:
    """stat 失败 → 404：**一个字节都没有**（`_not_found`）。

    别习惯性回 `{"detail": ...}`：那是另一条通道，客户端会开始依赖它。
    """
    response = client.get("/files/media/nope.png")
    assert response.status_code == 404
    assert response.content == b""


def test_directory_is_404_with_empty_body(client: TestClient) -> None:
    """目录**不是**文件 → 404（`_stat_regular_file` 只认普通文件）。"""
    response = client.get("/files/media")
    assert response.status_code == 404
    assert response.content == b""


def test_workspace_root_itself_is_404(client: TestClient) -> None:
    """空路径（`/files/`）解出 `""` → `safe_resolve` 回到工作区根 → 是个目录 → 404。"""
    response = client.get("/files/")
    assert response.status_code == 404
    assert response.content == b""


# ── ★ 越界：逐个输入证明拦得住 ────────────────────────────────────────


def _assert_invalid_path(response) -> None:
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": INVALID_PATH_CODE,
        "message": PATH_TRAVERSAL_MESSAGE,
    }


def test_encoded_dot_dot_is_rejected(client: TestClient, outside: Path) -> None:
    """`%2e%2e` 绕过路由层的规范化，**到得了处理函数**——所以判据必须在处理函数里。

    框架行为：`/files/%2e%2e/secret.txt` → Starlette 解出参数 `../secret.txt`；
    而**裸 `..`** 的 `/files/../secret.txt` 在路由层就是 404（Starlette 先规范化了路径，
    处理函数根本见不到）。

    判据：`safe_resolve` 的 `_relative_escapes` 用路径分量判
    `relative.startswith("..") || os.path.isabs(relative)`，命中即抛 `PathTraversalError`
    → 路由回 `{code: "INVALID_PATH", message: "无效路径"}`。
    """
    response = client.get("/files/%2e%2e/outside/secret.txt")
    _assert_invalid_path(response)
    # 牙齿的另一半：**字节没出网**。不是"状态码对了"，是"秘密没漏"。
    assert b"TOP SECRET" not in response.content


def test_encoded_traversal_with_encoded_slash_is_rejected(client: TestClient) -> None:
    """`..%2F` —— 斜杠本身也被转义的那种写法（解出 `../`）。"""
    _assert_invalid_path(client.get("/files/..%2Foutside/secret.txt"))


def test_posix_absolute_path_is_rejected(client: TestClient) -> None:
    r"""POSIX 绝对路径 `/etc/passwd`：`os.path.join` 会丢掉 base，归一后与工作区无关
    → 判据拒。Windows 上落到当前盘符根，同样拒。
    """
    _assert_invalid_path(client.get(f"/files/{POSIX_ABSOLUTE_PATH}"))


def test_windows_absolute_path_is_rejected(client: TestClient) -> None:
    """`C:\\Windows\\win.ini`：跨盘符时 `os.path.relpath` 抛 `ValueError` → 判据直接拒。"""
    _assert_invalid_path(client.get(f"/files/{WINDOWS_ABSOLUTE_PATH}"))


def test_sibling_directory_with_shared_prefix_is_rejected(client: TestClient) -> None:
    """前缀兄弟目录：`<tmp>/workspace-escape` 与工作区 `<tmp>/workspace` 共享前缀但**不在其内**。

    Why 单列这一格：一眼看去像"前缀比较就够"，而前缀比较会把 `workspace-escape`
    判成"在工作区里"。判据必须是**路径分量**比较，不是字符串前缀——
    这一条断言钉的就是"用的是哪一种"。
    """
    escape = client.app.state.canvas_service.workspace_dir.parent / "workspace-escape"
    escape.mkdir()
    (escape / "secret.txt").write_text("TOP SECRET", encoding="utf-8")
    response = client.get("/files/%2e%2e/workspace-escape/secret.txt")
    _assert_invalid_path(response)
    assert b"TOP SECRET" not in response.content


def test_工作区里真叫点点点foo的文件照常可取(client: TestClient) -> None:
    """`..foo` 是一个**合法文件名**，不是越界输入。

    判据按**路径片段**走：相对路径的第一段等于 `..` 才算越界；按字符串前缀
    （`startswith("..")`）判会把一个真叫 `..foo` 的文件当成越界、回 400。
    这一格钉的就是"用的是哪一种"：文件就在工作区里、字节必须出网。
    """
    target = client.app.state.canvas_service.workspace_dir / "..foo"
    target.write_text("DOT DOT FOO", encoding="utf-8")
    response = client.get("/files/..foo")
    assert response.status_code == 200, response.text
    assert response.content == b"DOT DOT FOO"


@pytest.mark.skipif(sys.platform != "win32", reason="联结是 Windows 的 reparse point")
def test_directory_junction_escape_is_rejected(client: TestClient, outside: Path) -> None:
    """★ **realpath 加固那一格**：工作区里放一个指向区外的**目录联结**，
    再走它读区外文件——词法路径完全合法（`escape/secret.txt` 就在工作区内），
    只有把 reparse point 解开才看得见它其实在区外。

    ⚠️ 这一格靠 `safe_resolve` 的第二层（`realpath` 包含判定）拦下；
    只有词法判据时它会被放行。

    Why 用联结而不是符号链接：本机 `os.symlink` 无特权（WinError 1314），
    而 `mklink /J` 不需要；且 `os.path.islink()` 对联结回 **False**、
    `os.path.realpath()` 才解得开——正好证明"查 islink"是不够的。
    """
    junction = client.app.state.canvas_service.workspace_dir / "escape"
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert created.returncode == 0, created.stderr or created.stdout
    assert not os.path.islink(junction), "联结不是 islink——所以判据必须走 realpath"

    response = client.get("/files/escape/secret.txt")
    _assert_invalid_path(response)
    assert b"TOP SECRET" not in response.content


def test_link_inside_workspace_is_still_served(client: TestClient) -> None:
    """加固**不能误伤**：指向工作区**内部**的联结照常放行。

    Why 单列这一格：`realpath` 那一层如果写成"必须是工作区根本身"，就会把
    一切正常的子路径也拒掉。这条钉的是"加固只拦真正出界的那一类"。
    """
    ws = client.app.state.canvas_service.workspace_dir
    inside = ws / "media" / "inner-link"
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(inside), str(ws / "media" / "sub")],
        capture_output=True,
        text=True,
        check=False,
    )
    if created.returncode != 0:
        pytest.skip(f"cannot create junction here: {created.stderr or created.stdout}")
    response = client.get("/files/media/inner-link/deep.png")
    assert response.status_code == 200
    assert response.content == PNG_BYTES


# ── 400 的另一族：坏转义 ─────────────────────────────────────────────


def test_malformed_percent_escape_is_rejected(client: TestClient) -> None:
    """`%zz` —— 坏转义回 400 `Malformed URL encoding`（`decode_files_path` 抛
    `MalformedUrlEncodingError`）。

    ⚠️ **这一格只有 raw_path 拦得住**：Starlette 已经把路径解过一遍，`%zz` 会
    原样出现在路径参数里（参数是 `%zz`），照它去 `stat` 会当成一个
    名叫 `%zz` 的文件、回 **404**——所以判据必须回到 `raw_path`。两条路的诊断方向不同。
    """
    response = client.get("/files/%zz")
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": MALFORMED_URL_ENCODING_CODE,
        "message": MALFORMED_URL_ENCODING_MESSAGE,
    }


def test_invalid_utf8_escape_is_rejected(client: TestClient) -> None:
    """`%FF` 不是合法 UTF-8 序列 → 与 `%zz` 同一句 400。

    Starlette 把 `%FF` 替换成 U+FFFD 交进路径参数（**信息已经丢了**），
    所以判据必须回到 `raw_path`。
    """
    response = client.get("/files/%FF")
    assert response.status_code == 400, response.text
    assert response.json()["code"] == MALFORMED_URL_ENCODING_CODE


def test_lone_percent_is_rejected(client: TestClient) -> None:
    """孤立 `%`：坏转义 → 400。半截 `%4` 同理。"""
    for raw in ("/files/%", "/files/%4"):
        response = client.get(raw)
        assert response.status_code == 400, f"{raw}: {response.text}"
        assert response.json()["code"] == MALFORMED_URL_ENCODING_CODE


def test_missing_prefix_is_rejected(client: TestClient) -> None:
    r"""`raw_path` 不以 `/files/` 开头 → 处理函数与路由对不上，**响亮地拒**而不是猜。

    Why 单列：前缀剥不掉时直接拿整条路径去解析，在 Windows 上会解成当前盘符根下的
    `\files\x`。这里改成显式抛 `ValueError`：这一格到不了（路由保证），
    到了就是内部不一致。
    """
    with pytest.raises(ValueError):
        media_files.decode_files_path(b"/other/a.png")


# ── 只读 ────────────────────────────────────────────────────────────


def test_route_is_read_only(client: TestClient) -> None:
    """这条路由只认 GET/HEAD：写方法一律 405，**不会**在读口子上开一个写口子。

    写方法不进 `serve_workspace_file` 的处理链，所以落不到文件读取分支。
    """
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        response = client.request(
            method,
            "/files/media/a.png",
            content=b"{}",
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 405, f"{method}: {response.status_code}"


# ── 缩略图宽度链（`w` 查询参数）────────────────────────────────────


def test_w参数_真图出缩略图_非图回原字节(
    client: TestClient, workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """`?w=` 走真缩略图：真图被缩、非图回原字节。

    判据：`serve_workspace_file` 对 `is_image_file(str(resolved))` 调
    `_serve_image_thumbnail` → `ImageThumbnail.get`（只缩不放，失败才回原字节）；
    `_warn_unsupported_query` 不对 `w` 记日志。

    尺寸链：`_generate` 按 `js_round(高*宽/源宽)` 算高、`.png` 保格式；
    出网经 `_serve_static_file`（`Cache-Control: public, max-age=0`）。所以 400x200
    的图要 `w=100` ⇒ 100x50 的 PNG；非图（`.txt`）根本不进图像分支。
    """
    image_bytes = make_png_bytes(400, 200)
    (workspace / "media" / "a.png").write_bytes(image_bytes)
    non_image_bytes = b"plain text"
    (workspace / "media" / "note.txt").write_bytes(non_image_bytes)

    with caplog.at_level("WARNING"):
        response = client.get("/files/media/a.png?w=100")
        non_image = client.get("/files/media/note.txt?w=100")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "public, max-age=0"
    assert response.content != image_bytes
    assert read_png_size(response.content) == (100, 50)

    assert non_image.status_code == 200
    assert non_image.content == non_image_bytes

    assert not any("thumbnail" in record.message.lower() for record in caplog.records)


def test_workspace_cache_tag_query_is_ignored(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """P-131：前端给媒体 URL 带 `?workspace=<当前工作区目录>` 当浏览器缓存键——
    服务端只认 `request.scope["raw_path"]`（`serve_workspace_file` 的
    `decode_files_path`），查询串不参与解析 ⇒ **200 且字节不变、不 404**。

    同时钉住"不落 warning"：`_warn_unsupported_query` 只对 `w` / `panorama_preview`
    记日志；缓存键不是"没实现的缩略图参数"，把它打进 warning 只会误导排障。
    """
    with caplog.at_level("WARNING"):
        response = client.get(
            "/files/media/a.png?workspace=D%3A%5Cws%5C%E7%AC%AC%E4%B8%80%E6%A0%BC"
        )
    assert response.status_code == 200
    assert response.content == PNG_BYTES
    assert response.headers["content-type"] == "image/png"
    assert not any(
        "workspace" in record.message.lower() for record in caplog.records
    )


# ── ★ 接线：`src/server/app.py` 的 `create_app` 注册这一个 `router` ──────
#
# ⚠️ **`client` 夹具直接调 `create_app`**，所以夹具撑腰的用例也覆盖接线；
# 这一条再单列一次，是为了让"注册 + 真字节出网"有一个不依赖夹具的独立判据
# （下面自己起 app，不经 `client`）。


def test_create_app_registers_files_route_and_serves_real_bytes(tmp_path: Path) -> None:
    """★ 在工作区里放一个真文件 → 走 `create_app()` → `/files/...` 回 **200 + 那个文件的真字节**。

    ## Why 判据非得长这样：`404` 在这条路上有**两种身份**

    | 情形 | 这一格回什么 |
    |---|---|
    | (a) `create_app` 那一行没写（路由根本没注册） | 也是 **404**（框架的 `{"detail":"Not Found"}`） |
    | (b) 注册了、但文件**真不在**工作区 | 也是 **404**（空体，`_not_found`） |

    **分不开这两者的用例是装饰**——所以这里不问"是不是 404"，而是：工作区里放一个
    内容一眼认得出的文件（`b"WIRED-..."`），请求它，**必须是 200 且字节完全一致**。
    200 只有"路由接上了 **且** 字节真的出网"才出得来。

    ## 它注册的是哪一样东西

    注册点在 `src/server/app.py` 的 `create_app`（`app.include_router(media_files_router)`）。
    `media_files.router` 是模块级对象，**不传 `service`**；
    服务由 `src/server/routers/media_files.py` 的 `_service` 从
    `request.app.state.canvas_service` 取。

    ## 服务是哪一个（不许另建）

    工作区 = 画布文件的父目录（`src/canvas/service.py` 的 `Canvas.workspace_dir`）。走 `create_app(<ws>/canvas.json)`
    拿到的那**唯一**一个 `Canvas` 就是上句那个 `app.state` 上的实例——
    本用例不另建服务（那会开出第二个写者、两份缓存，见
    `src/server/routers/media_files.py` 的模块 docstring「接线」一节）。

    ## 这一条的"牙"

    把 `src/server/app.py` 的 `create_app` 那一行 `include_router` **注释掉**再跑本用例 →
    `AssertionError: {"detail":"Not Found"}` / `assert 404 == 200`（红）；改回来即绿。
    """
    workspace = tmp_path / "workspace"
    (workspace / "media").mkdir(parents=True)
    payload = b"WIRED-MEDIA-FILE-0123456789"
    (workspace / "media" / "wired.bin").write_bytes(payload)

    # ⚠️ 这里**没有** `include_router(...)`：走的正是 `src/server/app.py` 里那一条注册路。
    client = TestClient(create_app(workspace / "canvas.json"))

    response = client.get("/files/media/wired.bin")

    assert response.status_code == 200, response.text
    assert response.content == payload


# ── ★ 线程约束：`_stat_regular_file` 不许跑在事件循环线程 ─────────────────
#
# Why 直接 await 路由（不走 `client` 夹具）：TestClient 自己起一个循环线程，
# 本文件里"当前线程"是测试线程，判据 `helper_ident != threading.get_ident()`
# 在那条路上不成立。pytest-asyncio 的循环线程 == 当前线程，判据才成立
# （同 `tests/server/test_memory_routes_threading.py` 的判法）。
#
# 牙：把 `await asyncio.to_thread(_stat_regular_file, resolved)` 改回
# `_stat_regular_file(resolved)` ⇒ 红（`recorded[0] == threading.get_ident()`）；
# 恢复后绿。


async def test_stat_跑在worker线程(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """改坏它：`_stat_regular_file` 直跑在事件循环线程 —— 慢盘/网络盘一次 stat 卡全站。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "hello.txt").write_bytes(b"hello")

    recorded: list[int] = []
    real_stat_regular_file = media_files._stat_regular_file

    def recorder(resolved: Path) -> os.stat_result | None:
        recorded.append(threading.get_ident())
        return real_stat_regular_file(resolved)

    monkeypatch.setattr(media_files, "_stat_regular_file", recorder)
    app = SimpleNamespace(
        state=SimpleNamespace(
            canvas_service=SimpleNamespace(workspace_dir=workspace)
        )
    )
    request = Request(
        {
            "type": "http",
            "app": app,
            "raw_path": b"/files/hello.txt",
            "query_string": b"",
            "headers": [],
        }
    )

    response = await media_files.serve_workspace_file(request)

    assert response.status_code == 200
    assert recorded, "_stat_regular_file 没被调到"
    assert recorded[0] != threading.get_ident(), (
        "_stat_regular_file 直跑在事件循环线程上（阻塞 I/O 回归）"
    )
