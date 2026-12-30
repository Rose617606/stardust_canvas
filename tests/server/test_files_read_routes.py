r"""M1-a 十条文件读路由的判别（`src/server/routers/files_read.py`）。

## 断言覆盖

- 控制器层：状态码（两个 POST 为 201）、DTO 消息文案、错误码、体形状；
- 服务层语义另见 `tests/canvas/test_files_read_service.py`，本文件不重复。

## 每条断言"改坏了会怎么红"

路由把 `status_code=201` 抹掉 → `test_set_workspace_returns_201_and_writes_nothing`
的状态码断言红。DTO 消息改写 → `test_mention_search_dto_*` 族的文案断言红。
404 空体补了 `detail` → `test_local_file_error_grid` 的 `response.content == b""` 红。
`dir is/must be` 两个措辞写串 → scan-media / summary 两条错误格测试互斥红。

## 接线

`client` fixture 用 `create_app` 组装完整应用，因此本文件的用例也为接线背书
（`src/server/app.py` 上 `files_read_router` 的注册没了会红）。接线判别格另有两处：
`tests/server/test_app_router_wiring.py` 的族 + `tests/server/test_app.py` 那一族。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from canvas.vault_store import VaultStore
from server.app import create_app
from server.routers.files_read import router as files_read_router
from thumbnail_test_support import make_png_bytes, read_png_size

PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
    "00000049454e44ae426082"
)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir()
    # ★【存储换底 P6】先把索引库建出来（= "这个工作区开过一次"）：下面那份 `canvas.json`
    # 写的是 `{}`，按画布判定 (c)（"顶层不是 record、或 `nodes` 不是数组"）
    # **算历史画布**，而本夹具没有旧 `vault.json` ⇒ 开库前段闸会判
    # `historical-index-missing` **拒启**。本文件的用例测的是文件读路由，
    # 不是闸 ⇒ 让工作区处于"库已经在"的正常状态（闸走"库在"那一支、不看画布）。
    # （点开头的目录在列表/汇总里被跳过；mention-search 只跳过 `.stardust/`。）
    VaultStore.open(ws).close()
    (ws / "canvas.json").write_text("{}", encoding="utf-8")
    os.utime((ws / "canvas.json"), (10, 10))
    (ws / "top.png").write_bytes(PNG_BYTES)
    os.utime((ws / "top.png"), (100, 100))
    (ws / "cover.png").write_bytes(PNG_BYTES)
    os.utime((ws / "cover.png"), (200, 200))
    (ws / "folder").mkdir()
    (ws / "folder" / "inner.jpg").write_bytes(PNG_BYTES)
    os.utime((ws / "folder" / "inner.jpg"), (300, 300))
    (ws / "note.md").write_text("你好 world", encoding="utf-8")
    os.utime((ws / "note.md"), (50, 50))
    (ws / ".stardust" / "tables").mkdir(parents=True, exist_ok=True)
    (ws / ".stardust" / "tables" / "abc-1.htable").write_text("table", encoding="utf-8")
    (ws / ".old-internal").mkdir(exist_ok=True)
    (ws / ".old-internal" / "canvas.json").write_text("meta", encoding="utf-8")
    (ws / "bin.dat").write_bytes(b"\xff\xfe raw")
    os.utime((ws / "bin.dat"), (5, 5))
    return ws


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (outside_dir / "media.png").write_bytes(PNG_BYTES)
    os.utime((outside_dir / "media.png"), (500, 500))
    return outside_dir


@pytest.fixture
def client(workspace: Path):
    app = create_app(workspace / "canvas.json")
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


# ── GET / POST api/workspace ───────────────────────────────────────────


def test_get_workspace_returns_dir(client: TestClient, workspace: Path) -> None:
    response = client.get("/api/workspace")
    assert response.status_code == 200
    assert response.json() == {"dir": str(workspace)}


def test_set_workspace_returns_201_and_writes_nothing(
    client: TestClient, workspace: Path
) -> None:
    """无参数、不写任何状态；POST 无 @HttpCode → **201**。"""
    before = sorted(p.name for p in workspace.iterdir())
    response = client.post("/api/workspace")
    assert response.status_code == 201
    assert response.json() == {"ok": True, "dir": str(workspace)}
    assert sorted(p.name for p in workspace.iterdir()) == before  # 没改盘


# ── GET api/files ─────────────────────────────────────────────────────


def test_files_lists_files_and_folders(client: TestClient) -> None:
    response = client.get("/api/files")
    assert response.status_code == 200
    body = response.json()
    assert body["folders"] == ["folder"]
    by_name = {f["name"]: f for f in body["files"]}
    # canvas.json（".json"→"text"）与 note.md 都在 EXT_TYPE_MAP 里；bin.dat 不在。
    assert set(by_name) == {"top.png", "cover.png", "inner.jpg", "note.md", "canvas.json"}
    top = by_name["top.png"]
    assert top["type"] == "image"
    assert top["folder"] == ""
    assert top["path"] == "top.png"
    assert top["url"] == "/files/top.png"
    assert top["mtime"] == 100.0
    assert top["size"] == len(PNG_BYTES)
    inner = by_name["inner.jpg"]
    # P-40：出口统一 POSIX——`path` 与 `url` 两个字段都必须是 `/` 分隔，
    # 否则前端 `parentPathOf` 只按 `/` 切，嵌套文件会被摆到根。
    assert inner["path"] == "folder/inner.jpg"
    assert inner["url"] == "/files/folder/inner.jpg"
    assert by_name["canvas.json"]["type"] == "text"
    # 默认 mtime 降序。
    assert [f["name"] for f in body["files"]] == [
        "inner.jpg",
        "cover.png",
        "top.png",
        "note.md",
        "canvas.json",
    ]


def test_files_path_is_posix_under_windows_semantics(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-40：`os.path.relpath` 在 Windows 回反斜杠，出口必须先归一成 POSIX。

    用 monkeypatch 模拟 Windows 返回值（不依赖真 Windows 分支）：不论跑在哪个
    平台，`files[].path` 与 `files[].url` 都必须是 `/` 分隔——前端
    `fileTree.parentPathOf` 只按 `/` 切，否则嵌套文件会被摆到根。
    """
    import canvas.files_read_service as files_read_service

    real_relpath = os.path.relpath

    def windows_style_relpath(path: str, start: str = os.curdir) -> str:
        return real_relpath(path, start).replace("/", "\\")

    monkeypatch.setattr(files_read_service.os.path, "relpath", windows_style_relpath)

    response = client.get("/api/files")

    assert response.status_code == 200
    inner = next(item for item in response.json()["files"] if item["name"] == "inner.jpg")
    assert inner["path"] == "folder/inner.jpg"
    assert inner["url"] == "/files/folder/inner.jpg"


def test_files_type_filter_and_sort(client: TestClient) -> None:
    response = client.get("/api/files", params={"type": "text", "sort": "name"})
    assert [f["name"] for f in response.json()["files"]] == ["canvas.json", "note.md"]


def test_files_unknown_type_yields_empty_files(client: TestClient) -> None:
    response = client.get("/api/files", params={"type": "bogus"})
    assert response.status_code == 200
    assert response.json()["files"] == []
    assert response.json()["folders"] == ["folder"]


# ── GET api/files/scan-media ──────────────────────────────────────────


def test_scan_media_ok(client: TestClient, workspace: Path) -> None:
    # P-197：递归扫子目录。整棵树收齐后**全局排序**——image 同级按 mtime 降序，
    # 所以 folder/inner.jpg(300) 排在 cover.png(200)、top.png(100) 之前。
    response = client.get("/api/files/scan-media", params={"dir": str(workspace)})
    assert response.status_code == 200
    assert response.json() == {
        "files": [
            {
                "name": "inner.jpg",
                "absolutePath": str(workspace / "folder" / "inner.jpg"),
            },
            {"name": "cover.png", "absolutePath": str(workspace / "cover.png")},
            {"name": "top.png", "absolutePath": str(workspace / "top.png")},
        ]
    }  # limit 默认 3


def test_scan_media_include_mtime_zero_keeps_default_shape(
    client: TestClient, workspace: Path
) -> None:
    """P-408：只有严格的 `includeMtime=1` 才加 `mtimeMs`；`=0` 不许开。

    Why 单列 `=0`：实现是 `== "1"`，若被简化成 `bool(...)`，`"0"` 会变真、
    默认回体被污染，而现有用例只覆盖了 `=1` 与缺省，`=0` 不会响。
    """
    response = client.get(
        "/api/files/scan-media",
        params={"dir": str(workspace), "includeMtime": "0"},
    )
    assert response.status_code == 200
    files = response.json()["files"]
    assert files
    assert all(set(row) == {"name", "absolutePath"} for row in files)


def test_scan_media_limit_parse(client: TestClient, workspace: Path) -> None:
    # parseInt 语义："1x" → 1。递归后前 1 个是 mtime 最大的 inner.jpg。
    response = client.get(
        "/api/files/scan-media", params={"dir": str(workspace), "limit": "1x"}
    )
    assert [f["name"] for f in response.json()["files"]] == ["inner.jpg"]
    # 负数 = JS slice 去尾（parseInt("-1") 合法）：3 条里去掉最后 1 条。
    response = client.get(
        "/api/files/scan-media", params={"dir": str(workspace), "limit": "-1"}
    )
    assert [f["name"] for f in response.json()["files"]] == ["inner.jpg", "cover.png"]
    # NaN → 3（默认）。
    response = client.get(
        "/api/files/scan-media", params={"dir": str(workspace), "limit": "abc"}
    )
    assert len(response.json()["files"]) == 3


def test_scan_media_error_grid(client: TestClient, workspace: Path) -> None:
    # dir 缺席。
    response = client.get("/api/files/scan-media")
    assert response.status_code == 400
    assert response.json() == {
        "code": "DIR_QUERY_REQUIRED",
        "message": "dir query parameter is required",
    }
    # 相对路径。
    response = client.get("/api/files/scan-media", params={"dir": "relative"})
    assert response.status_code == 400
    assert response.json()["message"] == "dir must be an absolute path"
    # 不存在。
    response = client.get(
        "/api/files/scan-media", params={"dir": str(workspace / "nope")}
    )
    assert response.status_code == 400
    assert response.json()["message"] == (
        f"目录不存在：{workspace / 'nope'}"
    )
    # 是文件不是目录——**scan-media 的措辞**。
    response = client.get(
        "/api/files/scan-media", params={"dir": str(workspace / "top.png")}
    )
    assert response.status_code == 400
    assert response.json()["message"] == "dir is not a directory"


# ── GET api/files/workspace-summary ───────────────────────────────────


def test_workspace_summary_ok(client: TestClient, workspace: Path) -> None:
    response = client.get(
        "/api/files/workspace-summary", params={"dir": str(workspace)}
    )
    assert response.status_code == 200
    # canvas.json 是 "text"（`src/canvas/files_read_service.py` 的 `MEDIA_EXTENSIONS` 映射 ".json"）。
    assert response.json() == {
        "counts": {"image": 3, "video": 0, "audio": 0, "text": 2}
    }


def test_workspace_summary_file_error_message_differs(client: TestClient, workspace: Path) -> None:
    """与 scan-media 的措辞差一个词（"dir must be a directory" 对 "dir is not a directory"）。"""
    response = client.get(
        "/api/files/workspace-summary", params={"dir": str(workspace / "top.png")}
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "DIR_MUST_BE_DIRECTORY",
        "message": "dir must be a directory",
    }


# ── GET api/files/mention-search ──────────────────────────────────────


def test_mention_search_ok(client: TestClient, workspace: Path) -> None:
    response = client.get(
        "/api/files/mention-search", params={"workspace": str(workspace), "q": ""}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["truncated"] is False
    # mtime 降序；只跳过 `.stardust/`（`src/canvas/mention_search.py` 的 `ALWAYS_EXCLUDED_DIRS`）。
    assert [item["path"] for item in body["items"]] == [
        ".old-internal/canvas.json",
        "folder/inner.jpg",
        "cover.png",
        "top.png",
        "note.md",
        "canvas.json",
        "bin.dat",
    ]
    assert body["items"][0]["kind"] == "text"  # .json → text
    assert body["items"][1]["kind"] == "image"
    assert body["items"][-1]["kind"] == "other"  # .dat → detectFileType "file" → other


def test_mention_search_scored(client: TestClient, workspace: Path) -> None:
    response = client.get(
        "/api/files/mention-search",
        params={"workspace": str(workspace), "q": "note"},
    )
    body = response.json()
    assert [item["path"] for item in body["items"]] == ["note.md"]
    assert body["items"][0]["kind"] == "text"


def test_mention_search_dto_rejects_unknown_param(client: TestClient, workspace: Path) -> None:
    """DTO 只收白名单字段：未知参数 → 400。"""
    response = client.get(
        "/api/files/mention-search",
        params={"workspace": str(workspace), "foo": "1"},
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "property foo should not exist",
    }


def test_mention_search_dto_requires_workspace(client: TestClient) -> None:
    response = client.get("/api/files/mention-search")
    assert response.status_code == 400
    assert response.json()["message"] == "workspace must be a string"


@pytest.mark.parametrize(
    ("limit", "expected_message"),
    [
        ("abc", "limit must be an integer number"),
        ("5.5", "limit must be an integer number"),
        ("0", "limit must not be less than 1"),
        ("200", "limit must not be greater than 100"),
        ("", "limit must not be less than 1"),  # Number("") = 0
    ],
)
def test_mention_search_dto_limit_constraints(
    client: TestClient, workspace: Path, limit: str, expected_message: str
) -> None:
    response = client.get(
        "/api/files/mention-search",
        params={"workspace": str(workspace), "limit": limit},
    )
    assert response.status_code == 400
    assert response.json()["message"] == expected_message


def test_mention_search_dto_limit_js_number_conversions(
    client: TestClient, workspace: Path
) -> None:
    """@Type(() => Number) 是 JS `Number()`：`"1e2"` → 100、`"0x10"` → 16 都合法。"""
    response = client.get(
        "/api/files/mention-search",
        params={"workspace": str(workspace), "limit": "1e2", "q": ""},
    )
    assert response.status_code == 200
    assert len(response.json()["items"]) == 7


def test_mention_search_workspace_controller_checks(
    client: TestClient, workspace: Path
) -> None:
    response = client.get("/api/files/mention-search", params={"workspace": "relative"})
    assert response.status_code == 400
    assert response.json()["message"] == "workspace must be an absolute path"
    response = client.get(
        "/api/files/mention-search", params={"workspace": str(workspace / "nope")}
    )
    assert response.status_code == 400
    assert response.json()["message"] == f"工作区不存在：{workspace / 'nope'}"
    response = client.get(
        "/api/files/mention-search", params={"workspace": str(workspace / "top.png")}
    )
    assert response.status_code == 400
    assert response.json()["message"] == "workspace is not a directory"


# ── POST api/files/check-conflicts ────────────────────────────────────


def test_check_conflicts_201(client: TestClient, workspace: Path) -> None:
    response = client.post(
        "/api/files/check-conflicts",
        json={"items": [{"name": "top.png"}], "targetDir": str(workspace)},
    )
    assert response.status_code == 201  # POST 无 @HttpCode → 201
    assert response.json() == {
        "ok": True,
        "conflicts": [{"name": "top.png", "existingKind": "file"}],
    }


def test_check_conflicts_folder_kind_and_no_target(client: TestClient, workspace: Path) -> None:
    response = client.post(
        "/api/files/check-conflicts", json={"items": [{"name": "folder"}]}
    )
    assert response.status_code == 201
    assert response.json()["conflicts"] == [
        {"name": "folder", "existingKind": "folder"}
    ]  # targetDir 缺席 → 工作区根


def test_check_conflicts_dto_grid(client: TestClient) -> None:
    # items 缺席。
    response = client.post("/api/files/check-conflicts", json={})
    assert response.status_code == 400
    assert response.json()["message"] == "items must be an array"
    # 空 items。
    response = client.post("/api/files/check-conflicts", json={"items": []})
    assert response.json()["message"] == "items should not be empty"
    # 超 100（`src/server/routers/files_read.py` 的 `MAX_BATCH_PATHS=100`）。
    response = client.post(
        "/api/files/check-conflicts",
        json={"items": [{"name": f"n{i}"} for i in range(101)]},
    )
    assert response.json()["message"] == (
        "items must contain no more than 100 elements"
    )
    # 未知顶层键。
    response = client.post(
        "/api/files/check-conflicts", json={"items": [], "extra": 1}
    )
    assert response.json()["message"] == "property extra should not exist"
    # 嵌套：name 缺席（类型校验先于非空校验，非空校验先于格式校验）。
    response = client.post(
        "/api/files/check-conflicts", json={"items": [{"sourcePath": "x"}]}
    )
    assert response.json()["message"] == "items.0.name must be a string"
    # 嵌套：坏名字（格式校验的自定义 message）。
    response = client.post(
        "/api/files/check-conflicts", json={"items": [{"name": "a/b"}]}
    )
    assert response.json()["message"] == (
        "items.0.name must be a basename without path separators or NUL"
    )
    # kind 不在集合。
    response = client.post(
        "/api/files/check-conflicts", json={"items": [{"name": "a", "kind": "link"}]}
    )
    assert response.json()["message"] == (
        "items.0.kind must be one of the following values: file, folder"
    )
    # 嵌套未知键带父路径前缀。
    response = client.post(
        "/api/files/check-conflicts",
        json={"items": [{"name": "a", "zz": 1}]},
    )
    assert response.json()["message"] == "items.0.property zz should not exist"


def test_check_conflicts_traversal_target(client: TestClient) -> None:
    response = client.post(
        "/api/files/check-conflicts",
        json={"items": [{"name": "a"}], "targetDir": "../outside"},
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "PATH_TRAVERSAL",
        "message": "检测到路径越界",
    }


def test_check_conflicts_invalid_json(client: TestClient) -> None:
    response = client.post(
        "/api/files/check-conflicts",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_JSON"}


# ── GET api/files/dirs ────────────────────────────────────────────────


def test_files_dirs_snapshot(client: TestClient, workspace: Path) -> None:
    (workspace / "folder" / "deep").mkdir()
    response = client.get("/api/files/dirs")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["dirs"] == ["folder", "folder/deep"]
    assert "errors" not in body  # 无 EACCES 时键不出现


# ── GET api/files/content ─────────────────────────────────────────────


def test_content_reads_text(client: TestClient, workspace: Path) -> None:
    response = client.get("/api/files/content", params={"path": "note.md"})
    assert response.status_code == 200
    assert response.json() == {"content": "你好 world"}


def test_content_error_grid(client: TestClient, workspace: Path) -> None:
    # path 缺席。
    response = client.get("/api/files/content")
    assert response.status_code == 400
    assert response.json() == {
        "code": "PATH_QUERY_REQUIRED",
        "message": "path query parameter is required",
    }
    # 越界 → 服务层的 message（无 rel 尾巴）。
    response = client.get("/api/files/content", params={"path": "../outside"})
    assert response.status_code == 400
    assert response.json() == {
        "code": "PATH_TRAVERSAL",
        "message": "检测到路径越界",
    }
    # 内部目录白名单外 → 403。
    response = client.get("/api/files/content", params={"path": ".stardust/index.sqlite"})
    assert response.status_code == 403
    assert response.json()["code"] == "STARDUST_PATH_RESTRICTED"
    assert response.json()["message"].startswith(
        "工作区内部目录的访问受限：仅允许 "
        "tables/<id>.htable"
    )
    # 白名单内放行。
    response = client.get(
        "/api/files/content", params={"path": ".stardust/tables/abc-1.htable"}
    )
    assert response.status_code == 200
    assert response.json() == {"content": "table"}
    # 其它点目录按普通目录对待：不是内部路径，可读。
    response = client.get(
        "/api/files/content", params={"path": ".old-internal/canvas.json"}
    )
    assert response.status_code == 200
    assert response.json() == {"content": "meta"}
    # 不存在 → 404 **有体**（错误码 FILE_NOT_FOUND）。
    response = client.get("/api/files/content", params={"path": "nope.md"})
    assert response.status_code == 404
    assert response.json() == {
        "code": "FILE_NOT_FOUND",
        "message": "文件不存在：nope.md",
    }
    # 二进制 → 非法 UTF-8 换 U+FFFD（读取不抛错）。
    response = client.get("/api/files/content", params={"path": "bin.dat"})
    assert response.status_code == 200
    assert response.json() == {"content": "\ufffd\ufffd raw"}


# ── GET api/local-file ────────────────────────────────────────────────


def test_local_file_serves_bytes(client: TestClient, outside: Path) -> None:
    response = client.get("/api/local-file", params={"path": str(outside / "media.png")})
    assert response.status_code == 200
    assert response.content == PNG_BYTES
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "public, max-age=0"


def test_local_file_error_grid(client: TestClient, outside: Path) -> None:
    # path 缺席。
    response = client.get("/api/local-file")
    assert response.status_code == 400
    assert response.json() == {
        "code": "PATH_QUERY_REQUIRED",
        "message": "path query parameter is required",
    }
    # 相对路径。
    response = client.get("/api/local-file", params={"path": "relative.png"})
    assert response.status_code == 400
    assert response.json()["message"] == "path must be an absolute path"
    # 不存在 → 404 **空体**。
    response = client.get(
        "/api/local-file", params={"path": str(outside / "nope.png")}
    )
    assert response.status_code == 404
    assert response.content == b""
    # 是目录不是文件 → 404 空体。
    response = client.get("/api/local-file", params={"path": str(outside)})
    assert response.status_code == 404
    assert response.content == b""


def test_local_file_w_param_serves_thumbnail(
    client: TestClient, outside: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """`?w=` 缩略图分支：真图被缩，不再发「原字节 + 降级 warning」。

    `serve_local_file`（`src/server/routers/files_read.py`）对 `is_image_file`
    （`src/canvas/files_read_service.py`）命中的路径调 `_serve_image_thumbnail`
    （`src/server/routers/media_files.py`）→ `src/canvas/image_thumbnail_service.py`
    的 `ImageThumbnail.get`（只缩不放、失败才回原字节），不记 warning。

    `ImageThumbnail._generate` 按「高 × 目标宽 / 源宽」四舍五入算高、PNG 在
    保格式白名单里；出网经 `src/server/routers/media_files.py` 的 `_serve_static_file`
    （`Cache-Control: public, max-age=0`）。所以 400x200 的图要 `w=100` ⇒ 100x50 的
    PNG 字节。
    """
    (outside / "media.png").write_bytes(make_png_bytes(400, 200))
    with caplog.at_level("WARNING"):
        response = client.get(
            "/api/local-file",
            params={"path": str(outside / "media.png"), "w": "100"},
        )
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "public, max-age=0"
    assert response.content != (outside / "media.png").read_bytes()
    assert read_png_size(response.content) == (100, 50)
    assert not any(
        "thumbnail generation is not implemented" in record.message
        for record in caplog.records
    )


def test_local_file_non_media_w_is_silent(client: TestClient, outside: Path) -> None:
    """非媒体文件带合法 w：不进缩略图分支（图片/视频/音频判定都不中），原字节发出、不记 warning。"""
    (outside / "note.txt").write_text("hi", encoding="utf-8")
    response = client.get(
        "/api/local-file",
        params={"path": str(outside / "note.txt"), "w": "200"},
    )
    assert response.status_code == 200
    assert response.content == b"hi"
