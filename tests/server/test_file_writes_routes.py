"""M1-b 文件写九条路由的**线上看得见**契约。

判据本体（撞名形状/回滚/入册分支/.stardust 闸/叉行形状）钉在更下层的
单元测试里：撞名与回滚逐一比对字段，DTO 与管道逐一比对约束；这一层只钉
**HTTP 面**：状态码（POST 无 `@HttpCode` → 201；PUT → 200；
adopt 按 errors → 200/207）、错误体 `{code, message}`、body 上限各归各
（content 256MB / 其余 100KB）、strict 解析层
（前导空白放行、异种空白拒）、写盘字节（编码/换行/
索引行形状）。

~~⚠️ fixture 里 `app.include_router(file_writes_router)` 是**测试侧临时接线**——
app.py 的正式接线由调度员统一做（本包边界不许碰 app.py）；接线落进 app.py 后
这一行与正式注册并存（同一 router 对象重复 include 由先注册的路由命中，测试照常绿）。~~

**【订正（债① 夹具收口）】——这段自己预告了它的下场**："测试照常绿"正是问题：
接线落进 app.py 之后，**这一行就成了掩盖断线的支点**（app.py 那一行被删，本文件一条不红）。
媒体那条路的读数作过同一形状的对照：夹具撑腰的 22 条在 app.py 断线时**一条不红**。
**现在夹具那行已删**（约束 #32）⇒ `app.py` 上 `file_writes_router` 那一行没了，本文件会红。
"""

import asyncio
import errno
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas import file_ops
from server.app import create_app
from server.routers.file_writes import router as file_writes_router

MKDIR_URL = "/api/files/mkdir"
RENAME_URL = "/api/files/rename"
FORK_RENAME_URL = "/api/files/fork-rename"
MOVE_URL = "/api/files/move"
COPY_URL = "/api/files/copy"
DUPLICATE_URL = "/api/files/duplicate"
DELETE_URL = "/api/files/delete"
CONTENT_URL = "/api/files/content"
ADOPT_URL = "/api/files/adopt"

# body 上限（默认 100KB = 102400 字节；content 走专用 256MB 口径）。
DEFAULT_MAX_BODY_BYTES = 100 * 1024


@pytest.fixture
def files_client(tmp_path: Path) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]


def _seed_file(client: TestClient, name: str, content: bytes = b"x") -> Path:
    abs_path = _workspace(client) / name
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(content)
    return abs_path


# ── mkdir ───────────────────────────────────────────────────────────


def test_mkdir_201_建目录(files_client: TestClient) -> None:
    response = files_client.post(MKDIR_URL, json={"path": "sub/dir"})

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert (_workspace(files_client) / "sub" / "dir").is_dir()


def test_mkdir_越界_400(files_client: TestClient) -> None:
    response = files_client.post(MKDIR_URL, json={"path": "..\\escape"})

    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_PATH", "message": "检测到路径越界"}


def test_mkdir_缺path_400_DTO消息(files_client: TestClient) -> None:
    response = files_client.post(MKDIR_URL, json={})

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "path should not be empty",
    }


def test_mkdir_未知键_400(files_client: TestClient) -> None:
    response = files_client.post(MKDIR_URL, json={"path": "x", "extra": 1})

    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "property extra should not exist",
    }


def test_mkdir_body超100KB_413(files_client: TestClient) -> None:
    response = files_client.post(
        MKDIR_URL,
        content=b'{"path": "' + b"a" * (DEFAULT_MAX_BODY_BYTES + 1) + b'"}',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json() == {"code": "PAYLOAD_TOO_LARGE"}


def test_mkdir_非对象body_strict_400_INVALID_JSON(files_client: TestClient) -> None:
    response = files_client.post(
        MKDIR_URL,
        content=b'"a string body"',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_JSON"}


def test_mkdir_前导空白_strict放行(files_client: TestClient) -> None:
    """`FIRST_CHAR_REGEXP` 先跳过 \x20 \x09 \x0a \x0d 四种空白再取首字符——
    前导空白不算 strict 违规。"""
    response = files_client.post(
        MKDIR_URL,
        content=b'  \t\n  {"path": "sub"}',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 201
    assert (_workspace(files_client) / "sub").is_dir()


def test_mkdir_exotic空白_strict判违规(files_client: TestClient) -> None:
    """\x0b 不在 FIRST_CHAR_REGEXP 的跳过名单里 → 首字符是 \x0b → strict 违规。"""
    response = files_client.post(
        MKDIR_URL,
        content=b'\x0b{"path": "sub"}',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_JSON"}


# ── mkdir：P-32 同名文件冲突（语义＝建目录失败、文件不被替换）────────


def test_mkdir_目标已存在同名文件_409结构化_文件不被替换(
    files_client: TestClient,
) -> None:
    """P-32：目录建在同名**文件**上不得把 `FileExistsError` 漏成 500。

    判据：目标路径是文件时，底层 `mkdir` 以 `EEXIST` 失败，**既不删除也不替换**
    该文件；本边界把这一格翻成结构化 409，错误体带 `code`。

    Why 409 而不是 500：裸 OS 错误漏出去会变成无 code 的 500；本边界契约要求
    「错误体必带 code」，409 让调用方直接按冲突分流。
    冲突被拒之后，目标仍是那个文件、内容一个字节不动（下一条断言钉住）。
    """
    occupied = _seed_file(files_client, "occupied.txt", b"original-content")

    response = files_client.post(MKDIR_URL, json={"path": "occupied.txt"})

    assert response.status_code == 409
    assert response.json() == {
        "code": "PATH_CONFLICT",
        "message": (
            'Cannot create directory "occupied.txt": '
            "a file with the same name already exists"
        ),
    }
    # 关键一格：冲突被拒之后目标仍是那个文件，内容一个字节不动。
    assert occupied.is_file()
    assert occupied.read_bytes() == b"original-content"


def test_mkdir_目标已存在同名目录_201_仍幂等(files_client: TestClient) -> None:
    """`recursive: true` 对**已存在目录**是成功 no-op（幂等）。"""
    (_workspace(files_client) / "sub").mkdir(parents=True)

    response = files_client.post(MKDIR_URL, json={"path": "sub"})

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert (_workspace(files_client) / "sub").is_dir()


async def test_mkdir_并发同名文件_两条都走冲突_不抛裸异常(tmp_path: Path) -> None:
    """并发同名（P-32 的竞态格）：两条 mkdir 同时压在同名文件上。

    判据不是"谁先谁后"——两边都必须落到同一格结构化冲突，盘上文件不动；
    不允许任一条漏出裸 `FileExistsError`（那正是 500 的来源）。
    """
    occupied = tmp_path / "race.txt"
    occupied.write_bytes(b"keep")

    outcomes = await asyncio.gather(
        file_ops.mkdir_op(tmp_path, "race.txt"),
        file_ops.mkdir_op(tmp_path, "race.txt"),
        return_exceptions=True,
    )

    assert all(isinstance(item, file_ops.FileOpPathConflictError) for item in outcomes)
    assert occupied.is_file()
    assert occupied.read_bytes() == b"keep"


def test_mkdir_权限失败_403结构化_不裸500(
    files_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """权限失败（EACCES/EPERM）走结构化 403，而不是裸 500。

    Why 不是 500：裸 OS 错误漏出去就是无 code 的 500；本边界契约要求
    「错误体必带 code」且"客户端该改的是输入/环境"这一类拒绝要能分流。权限墙
    是**可修**的（工作区目录 ACL），403 让调用方知道"不是服务端炸了"。
    """

    def _denied(_target: Path) -> None:
        raise PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr(file_ops, "_make_directories", _denied)

    response = files_client.post(MKDIR_URL, json={"path": "blocked"})

    assert response.status_code == 403
    assert response.json() == {
        "code": "FORBIDDEN",
        "message": '创建目录 "blocked" 时被系统拒绝（权限不足）',
    }


# ── rename ──────────────────────────────────────────────────────────


def test_rename_201_改名(files_client: TestClient) -> None:
    _seed_file(files_client, "a.md", b"hello")

    response = files_client.post(RENAME_URL, json={"path": "a.md", "new_name": "b.md"})

    assert response.status_code == 201
    assert response.json() == {"ok": True, "new_path": "b.md", "new_name": "b.md"}
    assert (_workspace(files_client) / "b.md").read_bytes() == b"hello"
    assert not (_workspace(files_client) / "a.md").exists()


def test_rename_源不在_404(files_client: TestClient) -> None:
    response = files_client.post(RENAME_URL, json={"path": "nope.md", "new_name": "b.md"})

    assert response.status_code == 404
    assert response.json() == {"code": "FILE_NOT_FOUND", "message": "文件不存在"}


def test_rename_纯空白新名_400_service闸(files_client: TestClient) -> None:
    """`" "` 过 DTO（IsNotEmpty 只挡空串），service 层 trim 后才是空 → 那句
    "new_name is required"（validateNewName）。"""
    _seed_file(files_client, "a.md")

    response = files_client.post(RENAME_URL, json={"path": "a.md", "new_name": "   "})

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "new_name is required",
    }


def test_rename_新名带分隔符_400(files_client: TestClient) -> None:
    _seed_file(files_client, "a.md")

    response = files_client.post(RENAME_URL, json={"path": "a.md", "new_name": "x/y"})

    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "new_name 中不能包含路径分隔符",
    }


def test_rename_目标占着_加括号序号(files_client: TestClient) -> None:
    _seed_file(files_client, "a.md")
    _seed_file(files_client, "b.md")

    response = files_client.post(RENAME_URL, json={"path": "a.md", "new_name": "b.md"})

    assert response.json()["new_path"] == "b(1).md"
    assert response.json()["new_name"] == "b(1).md"


def test_rename_画布节点同步改名(files_client: TestClient) -> None:
    """改了名的资产在画布上的节点 `data.name`/`data.path` 跟着动
    （renameAssetNodes）。"""
    service = files_client.app.state.canvas_service  # type: ignore[attr-defined]
    import asyncio

    created = asyncio.run(service.create_text_node(content="hello"))
    assert created["path"].endswith(".md")

    response = files_client.post(
        RENAME_URL, json={"path": created["path"], "new_name": "renamed.md"}
    )

    assert response.status_code == 201
    canvas = asyncio.run(service.get_canvas())
    node = next(n for n in canvas["nodes"] if n.get("assetId") == created["assetId"])
    assert node["data"]["name"] == "renamed.md"
    assert node["data"]["path"] == "renamed.md"


# ── fork-rename ─────────────────────────────────────────────────────


def test_fork_rename_201_兄弟行(files_client: TestClient) -> None:
    _seed_file(files_client, "a.md", b"blob")
    outcome = files_client.app.state.canvas_service.vault.enroll_asset(  # type: ignore[attr-defined]
        str(_workspace(files_client) / "a.md")
    )
    assert outcome.kind == "enrolled" and outcome.record is not None

    response = files_client.post(
        FORK_RENAME_URL, json={"path": "a.md", "new_name": "b.md"}
    )

    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True
    assert body["new_path"] == "b.md"
    assert body["new_name"] == "b.md"
    assert body["type"] == "text"
    assert body["new_id"] != outcome.record["id"]
    assert (_workspace(files_client) / "b.md").read_bytes() == b"blob"
    vault = files_client.app.state.canvas_service.vault  # type: ignore[attr-defined]
    forked = vault.get(body["new_id"])
    assert forked is not None
    assert forked["metadata"]["forkedFrom"] == outcome.record["id"]


def test_fork_rename_源无行_404(files_client: TestClient) -> None:
    _seed_file(files_client, "a.md")

    response = files_client.post(
        FORK_RENAME_URL, json={"path": "a.md", "new_name": "b.md"}
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": "ASSET_NOT_FOUND",
        "message": "找不到该路径对应的资产：a.md",
    }


def test_fork_rename_点名_500_store闸(files_client: TestClient) -> None:
    """`"."` 过 validateNewName，store 层的安全闸才挡 → 500。"""
    _seed_file(files_client, "a.md", b"blob")
    files_client.app.state.canvas_service.vault.enroll_asset(  # type: ignore[attr-defined]
        str(_workspace(files_client) / "a.md")
    )

    response = files_client.post(FORK_RENAME_URL, json={"path": "a.md", "new_name": "."})

    assert response.status_code == 500
    assert response.json() == {
        "code": "INTERNAL_ERROR",
        "message": "Asset fork filename must be a safe basename",
    }


# ── move / copy ─────────────────────────────────────────────────────


def test_move_201_搬移(files_client: TestClient) -> None:
    _seed_file(files_client, "a.md", b"x")
    (_workspace(files_client) / "sub").mkdir()

    response = files_client.post(MOVE_URL, json={"paths": ["a.md"], "target": "sub"})

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert (_workspace(files_client) / "sub" / "a.md").exists()
    assert not (_workspace(files_client) / "a.md").exists()


def test_move_目标目录不在_404(files_client: TestClient) -> None:
    _seed_file(files_client, "a.md")

    response = files_client.post(MOVE_URL, json={"paths": ["a.md"], "target": "nope"})

    assert response.status_code == 404
    assert response.json() == {
        "code": "FILE_NOT_FOUND",
        "message": "目标目录不存在",
    }


def test_move_根标记_201_落到工作区根(files_client: TestClient) -> None:
    """前端根区拖放发传输标记 `"."`（不是路径）——后端映射成工作区根。

    空串不能承担这个语义：MoveDto 的 `@IsNotEmpty` 会 400（下一条钉住）。
    标记值必须与 `web/src/files/fileTree.ts` 的 `WORKSPACE_ROOT_TARGET` 同值。
    """
    _seed_file(files_client, "sub/a.md", b"x")

    response = files_client.post(MOVE_URL, json={"paths": ["sub/a.md"], "target": "."})

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert (_workspace(files_client) / "a.md").exists()
    assert not (_workspace(files_client) / "sub" / "a.md").exists()


def test_move_target空串_400_DTO(files_client: TestClient) -> None:
    """根标记是 `"."`，不是空串——空串仍被 DTO 的 `@IsNotEmpty` 挡下。"""
    _seed_file(files_client, "a.md")

    response = files_client.post(MOVE_URL, json={"paths": ["a.md"], "target": ""})

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "target should not be empty",
    }


def test_move_第二条失败_回滚(files_client: TestClient) -> None:
    _seed_file(files_client, "a.md", b"keep")
    (_workspace(files_client) / "sub").mkdir()

    response = files_client.post(
        MOVE_URL, json={"paths": ["a.md", "ghost.md"], "target": "sub"}
    )

    assert response.status_code == 500
    assert (_workspace(files_client) / "a.md").exists()  # 回滚搬回
    assert not (_workspace(files_client) / "sub" / "a.md").exists()


def test_copy_201_复制不回滚(files_client: TestClient) -> None:
    _seed_file(files_client, "a.md", b"x")
    (_workspace(files_client) / "sub").mkdir()

    response = files_client.post(COPY_URL, json={"paths": ["a.md"], "target": "sub"})

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert (_workspace(files_client) / "a.md").exists()
    assert (_workspace(files_client) / "sub" / "a.md").exists()


def test_copy_目标目录不在_404(files_client: TestClient) -> None:
    _seed_file(files_client, "a.md")

    response = files_client.post(COPY_URL, json={"paths": ["a.md"], "target": "nope"})

    assert response.status_code == 404


# ── duplicate ───────────────────────────────────────────────────────


def test_duplicate_201_复制品并入册(files_client: TestClient) -> None:
    _seed_file(files_client, "a.md", b"hello")

    response = files_client.post(DUPLICATE_URL, json={"paths": ["a.md"]})

    assert response.status_code == 201
    duplicated = response.json()["duplicated"]
    assert len(duplicated) == 1
    assert duplicated[0]["src"] == "a.md"
    assert duplicated[0]["dst"] == "a_copy.md"
    assert "id" in duplicated[0]
    assert (_workspace(files_client) / "a_copy.md").read_bytes() == b"hello"


def test_duplicate_源不在_404(files_client: TestClient) -> None:
    response = files_client.post(DUPLICATE_URL, json={"paths": ["nope.md"]})

    assert response.status_code == 404
    assert response.json()["message"] == "文件不存在：nope.md"


def test_duplicate_目录_400(files_client: TestClient) -> None:
    (_workspace(files_client) / "sub").mkdir()

    response = files_client.post(DUPLICATE_URL, json={"paths": ["sub"]})

    assert response.status_code == 400
    assert response.json()["message"] == "Cannot duplicate non-file: sub"


def test_duplicate_空数组_400_DTO(files_client: TestClient) -> None:
    response = files_client.post(DUPLICATE_URL, json={"paths": []})

    assert response.status_code == 400
    assert response.json()["message"] == "paths should not be empty"


# ── delete ──────────────────────────────────────────────────────────


def test_delete_201_缓冲支_文件进stardust_trash行不清(files_client: TestClient) -> None:
    """★ 订正（撤销链 P-02 闭环，约束 #35 划掉不删）：

    ~~原断言＝「清行 + 删文件」（`test_delete_201_清行加删文件`）。~~
    现在两宿主（`trash_buffer` + `operation_stack`）都已接 ⇒ 走缓冲支：
    文件进 `<workspace>/.stardust/trash/<uuid>/`、**资产行不清**（撤销要靠行还在），
    10 秒后 `promote` 才送系统回收站。真撤销行为由
    `tests/server/test_file_ops_undo.py` 的 9 例守着。
    本测试另钉两格：缓冲落点与资产行保留（见下两条断言）。
    """
    _seed_file(files_client, "a.md", b"x")
    vault = files_client.app.state.canvas_service.vault  # type: ignore[attr-defined]
    outcome = vault.enroll_asset(str(_workspace(files_client) / "a.md"))
    assert outcome.kind == "enrolled" and outcome.record is not None

    response = files_client.post(DELETE_URL, json={"paths": ["a.md"]})

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert not (_workspace(files_client) / "a.md").exists()
    # 文件在缓冲里（能撤销的前提）
    trash_entries = list((_workspace(files_client) / ".stardust" / "trash").glob("*/a.md"))
    assert len(trash_entries) == 1, "缓冲支：文件必须进 .stardust/trash"
    # 行**还在**——缓冲支不清行（撤销要靠行还在）
    assert vault.get(outcome.record["id"]) is not None


def test_delete_不存在_201_force吞掉(files_client: TestClient) -> None:
    response = files_client.post(DELETE_URL, json={"paths": ["nope.md"]})

    assert response.status_code == 201
    assert response.json() == {"ok": True}


def test_delete_越界_400(files_client: TestClient) -> None:
    response = files_client.post(DELETE_URL, json={"paths": ["..\\x"]})

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_PATH"


# ── PUT content ─────────────────────────────────────────────────────


def test_content_200_写入并同步body(files_client: TestClient) -> None:
    response = files_client.put(
        CONTENT_URL, json={"path": "note.md", "content": "hello\nworld"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["path"] == "note.md"
    assert "assetId" in body  # .md 在 EXT_TYPE_MAP → 入册
    assert (_workspace(files_client) / "note.md").read_bytes() == b"hello\nworld"


def test_content_换行与编码_字节级(files_client: TestClient) -> None:
    """Node 写原字节：`\\n` 不翻成 `\\r\\n`、`\\r\\n` 不归一、无 BOM。"""
    files_client.put(CONTENT_URL, json={"path": "a.md", "content": "line1\nline2"})
    files_client.put(CONTENT_URL, json={"path": "b.md", "content": "crlf\r\nlf\n"})

    assert (_workspace(files_client) / "a.md").read_bytes() == b"line1\nline2"
    assert (_workspace(files_client) / "b.md").read_bytes() == b"crlf\r\nlf\n"
    assert not (_workspace(files_client) / "a.md").read_bytes().startswith(b"\xef\xbb\xbf")


def test_content_行落库_工作区不多出东西(files_client: TestClient) -> None:
    """★索引落地判据：不再读 `vault.json` 的字节（无 BOM / 缩进 / 键序）。

    索引在 `<ws>/.stardust/index.sqlite`，"那一份字节"不再存在 ⇒
    判据换成两件真的还成立的事：① 那一行**读得回来**（`path` 与锚点对）；② 这次
    写入**没在工作区里多出东西**（内容文件之外只有索引所在的 `.stardust/`）。
    """
    files_client.put(CONTENT_URL, json={"path": "note.md", "content": "x"})

    workspace = _workspace(files_client)
    vault = files_client.app.state.canvas_service.vault  # type: ignore[attr-defined]
    assert vault.get_by_path("note.md") is not None
    assert sorted(path.name for path in workspace.iterdir()) == [".stardust", "note.md"]


def test_content_unique_撞名_空格加序号(files_client: TestClient) -> None:
    _seed_file(files_client, "a.md")
    _seed_file(files_client, "a 2.md")

    response = files_client.put(
        CONTENT_URL, json={"path": "a.md", "content": "x", "unique": True}
    )

    assert response.status_code == 200
    assert response.json()["path"] == "a 3.md"
    assert (_workspace(files_client) / "a 3.md").read_bytes() == b"x"


def test_content_stardust内部_403(files_client: TestClient) -> None:
    response = files_client.put(
        CONTENT_URL, json={"path": ".stardust/secret.txt", "content": "x"}
    )

    assert response.status_code == 403
    assert response.json() == {
        "code": "FORBIDDEN",
        "message": (
            "工作区内部目录的访问受限：仅允许 "
            "tables/<id>.htable 与 texts/<name>.md"
            "（收到：.stardust/secret.txt）"
        ),
    }


def test_content_越界_400(files_client: TestClient) -> None:
    response = files_client.put(CONTENT_URL, json={"path": "..\\x.md", "content": "x"})

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_PATH"


def test_content_超100KB不413_专属256MB口径(files_client: TestClient) -> None:
    """content 走 256MB 专用 parser，100KB 默认兜底对它不适用。"""
    content = "x" * (DEFAULT_MAX_BODY_BYTES + 1024)

    response = files_client.put(
        CONTENT_URL, json={"path": "big.md", "content": content}
    )

    assert response.status_code == 200
    assert (_workspace(files_client) / "big.md").read_bytes() == content.encode("utf-8")


def test_content_content非字符串_400(files_client: TestClient) -> None:
    response = files_client.put(CONTENT_URL, json={"path": "a.md", "content": 5})

    assert response.status_code == 400
    assert response.json()["message"] == "content must be a string"


# ── adopt ───────────────────────────────────────────────────────────


def test_adopt_200_同目录登记并入册(files_client: TestClient) -> None:
    """我们的部署里 defaultBaseDir := 工作区（恒同目录）→ 不复制、直接登记 + 入册。"""
    _seed_file(files_client, "staged.md", b"x")
    target = str(_workspace(files_client))

    response = files_client.post(
        ADOPT_URL, json={"paths": ["staged.md"], "targetDir": target}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["paths"] == ["staged.md"]
    assert body["adopted"][0] == {
        "source": "staged.md",
        "destination": "staged.md",
        "attachment_id": body["adopted"][0]["attachment_id"],
    }
    assert body["errors"] == []
    assert "attachment_id" in body["adopted"][0]  # .md 在 EXT_TYPE_MAP → 入册
    vault = files_client.app.state.canvas_service.vault  # type: ignore[attr-defined]
    row = vault.get_by_path("staged.md")
    assert row is not None
    assert row["metadata"]["model"] == "user_uploaded"


def test_adopt_源不在_207(files_client: TestClient) -> None:
    target = str(_workspace(files_client))

    response = files_client.post(
        ADOPT_URL, json={"paths": ["ghost.md"], "targetDir": target}
    )

    assert response.status_code == 207
    body = response.json()
    assert body["paths"] == []
    assert body["adopted"] == []
    assert body["errors"][0]["code"] == "source_not_found"
    assert body["errors"][0]["source"] == "ghost.md"


def test_adopt_targetDir非绝对_400(files_client: TestClient) -> None:
    response = files_client.post(
        ADOPT_URL, json={"paths": ["a.md"], "targetDir": "relative/dir"}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "targetDir must be absolute: relative/dir",
    }


def test_adopt_targetDir非工作区_400(files_client: TestClient) -> None:
    response = files_client.post(
        ADOPT_URL,
        json={"paths": ["a.md"], "targetDir": str(_workspace(files_client).parent)},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "targetDir 必须和工作区锁定的基准目录一致",
    }


def test_adopt_幂等头坏_400(files_client: TestClient) -> None:
    target = str(_workspace(files_client))

    response = files_client.post(
        ADOPT_URL,
        json={"paths": ["a.md"], "targetDir": target},
        headers={"idempotency-key": "not-a-uuid"},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "idempotency-key must be a UUID",
    }


def test_adopt_service层UUID版本闸_400(files_client: TestClient) -> None:
    """控制器 isUUID（任意版本）放行 nil-UUID，service 的 v4 形状正则才挡
    → "Invalid file adoption operation id"。"""
    target = str(_workspace(files_client))

    response = files_client.post(
        ADOPT_URL,
        json={"paths": ["a.md"], "targetDir": target},
        headers={"idempotency-key": "00000000-0000-0000-0000-000000000000"},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "Invalid file adoption operation id",
    }


def test_adopt_越界源_400(files_client: TestClient) -> None:
    target = str(_workspace(files_client))

    response = files_client.post(
        ADOPT_URL, json={"paths": ["..\\x.md"], "targetDir": target}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "Invalid adopt source path: ..\\x.md",
    }


def test_adopt_目录当源_207_source_not_file(files_client: TestClient) -> None:
    (_workspace(files_client) / "sub").mkdir()
    target = str(_workspace(files_client))

    response = files_client.post(
        ADOPT_URL, json={"paths": ["sub"], "targetDir": target}
    )

    assert response.status_code == 207
    assert response.json()["errors"][0]["code"] == "source_not_file"
    assert response.json()["errors"][0]["message"] == "Adopt source must be a regular file"


def test_adopt_幂等重试_同一目标(files_client: TestClient) -> None:
    _seed_file(files_client, "staged.md", b"x")
    target = str(_workspace(files_client))
    key = "3f5c8b10-7d94-4a1c-9b2e-8f0a3d6c5e41"

    first = files_client.post(
        ADOPT_URL,
        json={"paths": ["staged.md"], "targetDir": target},
        headers={"idempotency-key": key},
    )
    second = files_client.post(
        ADOPT_URL,
        json={"paths": ["staged.md"], "targetDir": target},
        headers={"idempotency-key": key},
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["paths"] == first.json()["paths"] == ["staged.md"]
    ledger_dir = _workspace(files_client) / ".stardust" / "adopt-operations"
    assert (ledger_dir / f"{key}.json").exists()
