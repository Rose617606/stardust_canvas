r"""上传与导入路由（`src/server/routers/upload_import.py`）——七条路由。

## 本文件钉住的契约

- **出口体逐键**：`{ok, path, relative, id}` 族的键序、状态码族、DTO 消息文本、
  100KB body 闸、错误体 `{code, message}` 约定、落盘后的真实字节；
- **服务层提交链**：暂存文件的提交、重放、中止、收尾各状态与 journal/ledger 的落盘
  行为，由服务层用例单独覆盖；本文件覆盖路由层的入口与出口。

## 接线

`client` fixture 走 `create_app`，路由表由 `src/server/app.py` 装配。
接线另由 `tests/server/test_app_router_wiring.py` 的
`test_create_app_registers_upload_import_route` 守着；`src/server/app.py` 里
`upload_import_router` 的注册一旦消失，本文件同样会红。
"""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app

from canvas.service import Canvas
from canvas.upload_commit import (
    UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED,
    UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED_MESSAGE,
    UPLOAD_STAGING_PREFIX,
    store_uploaded_file,
)

import server.routers.upload_import as upload_import_router_module
from server.routers.upload_import import router as upload_import_router

UPLOAD_URL = "/api/upload"
COMMIT_URL = "/api/upload/commit"
ABORT_URL = "/api/upload/commit/abort"
FINALIZE_URL = "/api/upload/commit/finalize"
STAGING_DELETE_URL = "/api/upload/staging/delete"
IMPORT_EXTERNAL_URL = "/api/files/import-external"
IMPORT_URL_URL = "/api/files/import-url"

INVALID_REQUEST = "INVALID_REQUEST"
INVALID_JSON = "INVALID_JSON"
PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
INTERNAL_ERROR = "INTERNAL_ERROR"
PATH_TRAVERSAL_CODE = "PATH_TRAVERSAL"

PNG_BYTES = bytes.fromhex(
    "89504e470d0a0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
    "00000049454e44ae426082"
)

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # 工作区 = tmp/ws（源文件放 tmp 下**区外**，别撞 uniquePath 的盘+表判据）。
    # 目录必须先存在：基目录解析对不存在的根也抛。
    (tmp_path / "ws").mkdir()
    app = create_app(tmp_path / "ws" / "canvas.json")
    # `output_files` 默认目录对进程 cwd 解析——测试把它钉进 tmp，不碰仓库。
    monkeypatch.setattr(
        upload_import_router_module, "_default_base_dir", lambda: str(tmp_path / "output_files")
    )
    with TestClient(app) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]


def _vault(client: TestClient) -> Any:
    return client.app.state.canvas_service.vault  # type: ignore[attr-defined]


def _staged_upload(
    client: TestClient, name: str = "doc.png", content: bytes = b"staged-bytes"
) -> str:
    """经服务层落一个暂存文件，回它的工作区相对路径。"""
    service: Canvas = client.app.state.canvas_service  # type: ignore[attr-defined]
    result = store_uploaded_file(
        content,
        name,
        folder=None,
        use_default_dir=False,
        staging=True,
        workspace_dir=str(service.workspace_dir),
        default_base_dir=str(service.workspace_dir),
        vault=service.vault,
    )
    assert result["staged"] is True
    return result["path"]


def _operation_id() -> str:
    return str(uuid.uuid4())


# ── POST /api/upload ──────────────────────────────────────────────────


def test_upload_200_落盘字节与回执逐键(client: TestClient) -> None:
    response = client.post(
        UPLOAD_URL,
        files={"file": ("photo.png", PNG_BYTES, "image/png")},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True
    assert body["path"] == "photo.png"
    assert body["relative"] == "photo.png"
    # 入册成功 → 回执里带 id（入册回执的键形状）
    asset_id = body["id"]
    assert isinstance(asset_id, str) and asset_id
    # 落盘之后看字节
    assert (_workspace(client) / "photo.png").read_bytes() == PNG_BYTES
    # 行已入册，metadata.model 为 "user_uploaded"（上传入册的固定值）
    row = _vault(client).get(asset_id)
    assert row is not None
    assert row["metadata"].get("model") == "user_uploaded"


def test_upload_表外扩展名_不入册也不带id(client: TestClient) -> None:
    response = client.post(
        UPLOAD_URL,
        files={"file": ("data.xyz", b"nope", "application/octet-stream")},
    )
    assert response.status_code == 201
    assert response.json() == {"ok": True, "path": "data.xyz", "relative": "data.xyz"}
    assert (_workspace(client) / "data.xyz").read_bytes() == b"nope"
    assert _vault(client).get_by_path("data.xyz") is None


def test_upload_同名文件_加序号(client: TestClient) -> None:
    (_workspace(client) / "dup.png").write_bytes(b"first")
    response = client.post(UPLOAD_URL, files={"file": ("dup.png", b"second", "image/png")})
    assert response.status_code == 201
    assert response.json()["path"] == "dup(1).png"
    assert (_workspace(client) / "dup(1).png").read_bytes() == b"second"
    assert (_workspace(client) / "dup.png").read_bytes() == b"first"


def test_upload_useDefaultDir_true_落默认目录(client: TestClient, tmp_path: Path) -> None:
    response = client.post(
        UPLOAD_URL,
        files={"file": ("out.xyz", b"x", "application/octet-stream")},
        data={"useDefaultDir": "true"},
    )
    assert response.status_code == 201
    assert response.json()["path"] == "out.xyz"
    assert (tmp_path / "output_files" / "out.xyz").read_bytes() == b"x"


def test_upload_useDefaultDir_非true字符串_不算(client: TestClient) -> None:
    """`useDefaultDir === "true"` 是**严格字符串比较**——`"1"` 不算。"""
    response = client.post(
        UPLOAD_URL,
        files={"file": ("out2.xyz", b"x", "application/octet-stream")},
        data={"useDefaultDir": "1"},
    )
    assert response.status_code == 201
    assert response.json()["path"] == "out2.xyz"
    assert (_workspace(client) / "out2.xyz").exists()


def test_upload_folder_子目录(client: TestClient) -> None:
    response = client.post(
        UPLOAD_URL,
        files={"file": ("in-sub.xyz", b"x", "application/octet-stream")},
        data={"folder": "media/sub"},
    )
    assert response.status_code == 201
    assert response.json()["path"] == "media/sub/in-sub.xyz"
    assert (_workspace(client) / "media" / "sub" / "in-sub.xyz").read_bytes() == b"x"


def test_upload_folder_越界_400(client: TestClient) -> None:
    response = client.post(
        UPLOAD_URL,
        files={"file": ("a.xyz", b"x", "application/octet-stream")},
        data={"folder": "../escape"},
    )
    assert response.status_code == 400
    # 路径越界时的固定文案
    assert response.json() == {"code": PATH_TRAVERSAL_CODE, "message": "Path traversal detected"}


def test_upload_staging_true_落暂存目录(client: TestClient) -> None:
    response = client.post(
        UPLOAD_URL,
        files={"file": ("s.png", PNG_BYTES, "image/png")},
        data={"staging": "true"},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True
    assert body["staged"] is True
    assert "id" not in body  # 暂存不入册
    assert re.fullmatch(
        r"\.stardust/\.tmp/uploads/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/s\.png",
        body["path"],
    ), body["path"]
    assert (_workspace(client) / Path(body["path"])).read_bytes() == PNG_BYTES
    assert _vault(client).get_by_path(body["path"]) is None


def test_upload_staging_配folder_folder赢(client: TestClient) -> None:
    """`useStaging = staging && !folder && !useDefaultDir`——folder 在场就不暂存。"""
    response = client.post(
        UPLOAD_URL,
        files={"file": ("f.xyz", b"x", "application/octet-stream")},
        data={"staging": "true", "folder": "sub"},
    )
    assert response.status_code == 201
    body = response.json()
    assert "staged" not in body
    assert body["path"] == "sub/f.xyz"


def test_upload_危险文件名清洗(client: TestClient) -> None:
    """`[/\\:\0]` → `_`、前导点 → `_`——文件名清洗的固定规则。"""
    response = client.post(
        UPLOAD_URL,
        files={"file": ("..\\evil:name.xyz", b"x", "application/octet-stream")},
    )
    assert response.status_code == 201
    assert response.json()["path"] == "__evil_name.xyz"
    assert (_workspace(client) / "__evil_name.xyz").read_bytes() == b"x"


def test_upload_缺file_500(client: TestClient) -> None:
    """缺 file 字段 → 500，体为 `{code: INTERNAL_ERROR, message: "服务器内部错误"}`。"""
    response = client.post(UPLOAD_URL, data={"folder": "sub"})
    assert response.status_code == 500
    assert response.json() == {"code": INTERNAL_ERROR, "message": "服务器内部错误"}


def test_upload_超500MB闸_413(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """闸的**存在**对应 `UPLOAD_FILE_LIMIT_BYTES`（默认 500MB）——测试把常数压小来打闸。

    超限回 **413**，message 为 "文件过大"；体形状按仓库 `{code, message}` 约定。
    常量与文案的说明见 `src/server/routers/upload_import.py` 的
    `UPLOAD_FILE_LIMIT_BYTES` 与 `UPLOAD_FILE_TOO_LARGE_MESSAGE` 注释。
    """
    monkeypatch.setattr(upload_import_router_module, "UPLOAD_FILE_LIMIT_BYTES", 10)
    response = client.post(
        UPLOAD_URL, files={"file": ("big.xyz", b"x" * 11, "application/octet-stream")}
    )
    assert response.status_code == 413
    assert response.json() == {
        "code": PAYLOAD_TOO_LARGE,
        "message": "文件过大",
    }
    # 恰好压在闸上：10 字节 → 200
    response = client.post(
        UPLOAD_URL, files={"file": ("exact.xyz", b"x" * 10, "application/octet-stream")}
    )
    assert response.status_code == 201
    assert response.json()["path"] == "exact.xyz"


# ── POST /api/upload/commit ───────────────────────────────────────────


def _commit(client: TestClient, paths: list[str], operation_id: str, **extra: Any) -> Any:
    return client.post(COMMIT_URL, json={"paths": paths, "operationId": operation_id, **extra})


def test_commit_整链_落盘_回执_入册(client: TestClient) -> None:
    staged = _staged_upload(client, "note.txt", b"hello commit")
    operation_id = _operation_id()
    response = _commit(client, [staged], operation_id)
    assert response.status_code == 201
    body = response.json()
    assert body["committed"] == [{"from": staged, "to": "note.txt"}]
    # .txt 入册 → attachment_refs（回执里带附件引用）
    refs = body["attachment_refs"]
    assert len(refs) == 1
    assert refs[0]["path"] == "note.txt"
    assert refs[0]["attachment_source"] == "asset_vault"
    assert isinstance(refs[0]["attachment_id"], str)
    # 落盘之后看字节
    assert (_workspace(client) / "note.txt").read_bytes() == b"hello commit"
    # 暂存源仍在（finalize 才清）
    assert (_workspace(client) / Path(staged)).exists()


def test_commit_同名目标_加序号_暂存源不动(client: TestClient) -> None:
    (_workspace(client) / "dup2.png").write_bytes(b"existing")
    staged = _staged_upload(client, "dup2.png", b"mine")
    response = _commit(client, [staged], _operation_id())
    assert response.status_code == 201
    assert response.json()["committed"] == [{"from": staged, "to": "dup2(1).png"}]
    assert (_workspace(client) / "dup2(1).png").read_bytes() == b"mine"
    assert (_workspace(client) / "dup2.png").read_bytes() == b"existing"


def test_commit_上下文路径_落chat_context(client: TestClient) -> None:
    staged = _staged_upload(client, "ctx.png", b"c")
    response = _commit(client, [staged], _operation_id(), contextPaths=[staged])
    assert response.status_code == 201
    assert response.json()["committed"] == [{"from": staged, "to": ".stardust/chat-context/ctx.png"}]
    assert (_workspace(client) / ".stardust" / "chat-context" / "ctx.png").read_bytes() == b"c"


def test_commit_非暂存路径_原样透传(client: TestClient) -> None:
    (_workspace(client) / "images").mkdir()
    (_workspace(client) / "images" / "a.png").write_bytes(b"a")
    response = _commit(client, ["images/a.png"], _operation_id())
    assert response.status_code == 201
    # 透传路径不重发布：from == to
    assert response.json()["committed"] == [{"from": "images/a.png", "to": "images/a.png"}]


def test_commit_同operationId重放_同回执(client: TestClient) -> None:
    """ledger 重放：第二次返回同一份 committed，不重发。"""
    staged = _staged_upload(client, "replay.png", b"r")
    operation_id = _operation_id()
    first = _commit(client, [staged], operation_id).json()
    second = _commit(client, [staged], operation_id).json()
    assert second == first


def test_commit_缺operationId_带暂存路径_400(client: TestClient) -> None:
    """路由层先过 isUUID——operationId 缺失时**先**报这一句，
    服务层的"required for staged files"在 HTTP 面上不可达（校验次序先于服务层）。"""
    staged = _staged_upload(client, "x.png", b"x")
    response = client.post(COMMIT_URL, json={"paths": [staged]})
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "operationId must be a UUID"}


def test_commit_paths非数组_400(client: TestClient) -> None:
    response = client.post(COMMIT_URL, json={"paths": "a.png", "operationId": _operation_id()})
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "paths must be an array"}


def test_commit_operationId非UUID_400(client: TestClient) -> None:
    response = _commit(client, ["a.png"], "not-a-uuid")
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "operationId must be a UUID"}


def test_commit_operationId版本位越界_400(client: TestClient) -> None:
    """isUUID 过、服务侧 pattern 拒——版本位必须 [1-8]。"""
    response = _commit(client, ["a.png"], "aaaaaaaa-aaaa-0aaa-8aaa-aaaaaaaaaaaa")
    assert response.status_code == 400
    assert response.json() == {
        "code": "UPLOAD_COMMIT_INVALID_OPERATION_ID",
        "message": "Invalid upload commit operation id",
    }


def test_commit_重复路径_400(client: TestClient) -> None:
    response = _commit(client, ["a.png", "a.png"], _operation_id())
    assert response.status_code == 400
    assert response.json() == {
        "code": "UPLOAD_COMMIT_BATCH_MISMATCH",
        "message": "Upload commit paths must be unique",
    }


def test_commit_上下文路径不在paths里_400(client: TestClient) -> None:
    response = _commit(client, ["a.png"], _operation_id(), contextPaths=["b.png"])
    assert response.status_code == 400
    assert response.json() == {
        "code": "UPLOAD_COMMIT_BATCH_MISMATCH",
        "message": "Upload commit context paths must be included in paths",
    }


def test_commit_超20条_400(client: TestClient) -> None:
    response = _commit(client, [f"p{i}" for i in range(21)], _operation_id())
    assert response.status_code == 400
    assert response.json() == {
        "code": "UPLOAD_COMMIT_PATH_INVALID",
        "message": "Too many upload commit paths (max 20)",
    }


def test_commit_暂存路径越界_400(client: TestClient) -> None:
    """暂存根不在 → 先报"暂存目录不可用"——先种一条让根存在。"""
    _staged_upload(client, "seed3.png", b"x")
    response = _commit(client, [".stardust/.tmp/uploads/../escape.png"], _operation_id())
    assert response.status_code == 400
    assert response.json()["message"].startswith("Invalid upload staging path: ")


def test_commit_暂存文件不存在_400(client: TestClient) -> None:
    """世代目录在、文件不在 → "Not a regular staged file"；世代目录都不在时先
    报 "Invalid upload staging path"——两格都要造。"""
    _staged_upload(client, "seed.png", b"x")
    generation = (
        _workspace(client) / ".stardust" / ".tmp" / "uploads"
        / "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    )
    generation.mkdir(parents=True, exist_ok=True)
    missing = ".stardust/.tmp/uploads/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/nope.png"
    response = _commit(client, [missing], _operation_id())
    assert response.status_code == 400
    assert response.json() == {
        "code": "UPLOAD_COMMIT_PATH_INVALID",
        "message": f"Not a regular staged file: {missing}",
    }
    # 世代目录不存在那一格
    response = _commit(
        client, [".stardust/.tmp/uploads/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb/nope.png"],
        _operation_id(),
    )
    assert response.status_code == 400
    assert response.json()["message"].startswith("Invalid upload staging path: ")


def test_commit_body超100KB_413(client: TestClient) -> None:
    payload = json.dumps({"paths": ["a"], "extra": "x" * (101 * 1024)})
    response = client.post(
        COMMIT_URL, content=payload, headers={"content-type": "application/json"}
    )
    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE}


def test_commit_body非法JSON_400(client: TestClient) -> None:
    response = client.post(
        COMMIT_URL, content="{nope", headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_JSON}


def test_commit_安全发布不支持_422_四键体(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """硬链接抛 EACCES → 422 四键错误体（statusCode/error/message/error_code），
    journal 记终态码。"""
    import canvas.upload_commit as service_module

    staged = _staged_upload(client, "eac.png", b"x")
    operation_id = _operation_id()

    def link_raises(source: str, destination: str) -> None:
        del source, destination
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(service_module, "_create_upload_commit_hard_link", link_raises)
    response = _commit(client, [staged], operation_id)
    assert response.status_code == 422
    assert response.json() == {
        "statusCode": 422,
        "error": "Unprocessable Entity",
        "message": UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED_MESSAGE,
        "error_code": UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED,
    }


def test_commit_422后_abort清journal_200(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """journal 带终态码 → abort 直接删 journal 收工。"""
    import canvas.upload_commit as service_module

    staged = _staged_upload(client, "eac2.png", b"x")
    operation_id = _operation_id()

    def link_raises(source: str, destination: str) -> None:
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(service_module, "_create_upload_commit_hard_link", link_raises)
    response = _commit(client, [staged], operation_id)
    assert response.status_code == 422

    abort_response = client.post(ABORT_URL, json={"operationId": operation_id, "paths": [staged]})
    assert abort_response.status_code == 201
    assert abort_response.json() == {"ok": True}


# ── POST /api/upload/commit/abort ─────────────────────────────────────


def test_abort_无状态_200空操作(client: TestClient) -> None:
    response = client.post(
        ABORT_URL, json={"operationId": _operation_id(), "paths": ["a.png"]}
    )
    assert response.status_code == 201
    assert response.json() == {"ok": True}


def test_abort_已发布_409不可回滚(client: TestClient) -> None:
    staged = _staged_upload(client, "pub.png", b"x")
    operation_id = _operation_id()
    assert _commit(client, [staged], operation_id).status_code == 201
    # abort 收的是**发布后的**路径（"to" 那一侧）
    response = client.post(ABORT_URL, json={"operationId": operation_id, "paths": ["pub.png"]})
    assert response.status_code == 409
    assert response.json() == {
        "code": "UPLOAD_COMMIT_ROLLBACK_UNSAFE",
        "message": "Published upload cannot be safely rolled back; retry the same request",
    }


def test_abort_路径与发布不符_400(client: TestClient) -> None:
    staged = _staged_upload(client, "pub2.png", b"x")
    operation_id = _operation_id()
    assert _commit(client, [staged], operation_id).status_code == 201
    response = client.post(
        ABORT_URL, json={"operationId": operation_id, "paths": ["other.png"]}
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "UPLOAD_COMMIT_BATCH_MISMATCH",
        "message": "Abort paths do not match the upload commit operation",
    }


def test_abort_operationId非UUID_400(client: TestClient) -> None:
    response = client.post(ABORT_URL, json={"operationId": "zzz", "paths": ["a.png"]})
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "operationId must be a UUID"}


def test_abort_paths非数组_400(client: TestClient) -> None:
    response = client.post(ABORT_URL, json={"operationId": _operation_id(), "paths": "a.png"})
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "paths must be an array"}


# ── POST /api/upload/commit/finalize ──────────────────────────────────


def test_finalize_清暂存源与状态文件(client: TestClient) -> None:
    staged = _staged_upload(client, "fin.png", b"x")
    operation_id = _operation_id()
    assert _commit(client, [staged], operation_id).status_code == 201
    assert (_workspace(client) / Path(staged)).exists()
    response = client.post(FINALIZE_URL, json={"operationId": operation_id})
    assert response.status_code == 201
    assert response.json() == {"ok": True}
    # 暂存源已清、世代目录已收
    assert not (_workspace(client) / Path(staged)).exists()
    assert not (_workspace(client) / Path(staged).parent).exists()
    # ledger 与 journal 都删了
    ledger_dir = _workspace(client) / ".stardust" / "upload-commit-operations"
    journal_dir = _workspace(client) / ".stardust" / ".tmp" / "upload-commit-journals"
    assert not (ledger_dir / f"{operation_id}.json").exists()
    assert not (journal_dir / f"{operation_id}.json").exists()


def test_finalize_无状态_200(client: TestClient) -> None:
    response = client.post(FINALIZE_URL, json={"operationId": _operation_id()})
    assert response.status_code == 201
    assert response.json() == {"ok": True}


def test_finalize_operationId非法_400(client: TestClient) -> None:
    response = client.post(FINALIZE_URL, json={"operationId": "zzz"})
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "operationId must be a UUID"}


# ── POST /api/upload/staging/delete ───────────────────────────────────


def test_staging_delete_删文件与世代目录(client: TestClient) -> None:
    staged = _staged_upload(client, "del.png", b"x")
    response = client.post(STAGING_DELETE_URL, json={"paths": [staged]})
    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert not (_workspace(client) / Path(staged)).exists()
    assert not (_workspace(client) / Path(staged).parent).exists()


def test_staging_delete_路径属于活跃提交_409(client: TestClient) -> None:
    staged = _staged_upload(client, "own.png", b"x")
    operation_id = _operation_id()
    assert _commit(client, [staged], operation_id).status_code == 201  # journal+ledger 里记着它
    response = client.post(STAGING_DELETE_URL, json={"paths": [staged]})
    assert response.status_code == 409
    assert response.json() == {
        "code": "UPLOAD_COMMIT_STAGING_OWNED",
        "message": "Staged upload belongs to an active commit operation",
    }


def test_staging_delete_空数组_200(client: TestClient) -> None:
    response = client.post(STAGING_DELETE_URL, json={"paths": []})
    assert response.status_code == 201
    assert response.json() == {"ok": True}


def test_staging_delete_paths非数组_400(client: TestClient) -> None:
    response = client.post(STAGING_DELETE_URL, json={"paths": "a.png"})
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "paths must be an array"}


def test_staging_delete_越界路径_400(client: TestClient) -> None:
    """暂存根不在时直接空操作——先种一条让根存在。"""
    _staged_upload(client, "seed2.png", b"x")
    response = client.post(
        STAGING_DELETE_URL, json={"paths": [".stardust/.tmp/uploads/../../secret"]}
    )
    assert response.status_code == 400
    assert response.json()["message"].startswith("Invalid upload staging path: ")


# ── POST /api/files/import-external ───────────────────────────────────


def test_import_external_200_复制入册回执(client: TestClient, tmp_path: Path) -> None:
    source = tmp_path / "outside.png"
    source.write_bytes(PNG_BYTES)
    response = client.post(IMPORT_EXTERNAL_URL, json={"paths": [str(source)]})
    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True
    imported = body["imported"]
    assert len(imported) == 1
    assert imported[0]["path"] == "outside.png"
    assert imported[0]["type"] == "image"
    assert "errors" not in body
    # 落盘之后看字节
    assert (_workspace(client) / "outside.png").read_bytes() == PNG_BYTES
    # 行已入册，metadata.model 为空串（外部导入的入册形状：{model: ""}）
    row = _vault(client).get(imported[0]["id"])
    assert row is not None
    assert row["metadata"].get("model") == ""


def test_import_external_json回执type_按AssetStore表(client: TestClient, tmp_path: Path) -> None:
    """回执 type = `src/canvas/media_file_types.py` 的 `asset_store_infer_type`
    ——`.json` 是 **file** 不是 text（按扩展名表归类）。"""
    source = tmp_path / "conf.json"
    source.write_text("{}", encoding="utf-8")
    response = client.post(IMPORT_EXTERNAL_URL, json={"paths": [str(source)]})
    assert response.status_code == 201
    assert response.json()["imported"][0]["type"] == "file"


def test_import_external_逐条失败不炸批(client: TestClient, tmp_path: Path) -> None:
    good = tmp_path / "good.png"
    good.write_bytes(PNG_BYTES)
    directory = tmp_path / "adir"
    directory.mkdir()
    response = client.post(
        IMPORT_EXTERNAL_URL,
        json={"paths": [str(good), "relative/path.png", str(directory), str(tmp_path / "nope.png")]},
    )
    assert response.status_code == 201
    body = response.json()
    assert [entry["path"] for entry in body["imported"]] == ["good.png"]
    errors = body["errors"]
    assert {"path": "relative/path.png", "error": "Path must be absolute"} in errors
    assert {"path": str(directory), "error": "不支持导入目录"} in errors
    assert any(entry["path"] == str(tmp_path / "nope.png") for entry in errors)


def test_import_external_同名_加序号(client: TestClient, tmp_path: Path) -> None:
    (_workspace(client) / "same.png").write_bytes(b"first")
    source = tmp_path / "same.png"
    source.write_bytes(b"second")
    response = client.post(IMPORT_EXTERNAL_URL, json={"paths": [str(source)]})
    assert response.status_code == 201
    assert response.json()["imported"][0]["path"] == "same(1).png"
    assert (_workspace(client) / "same(1).png").read_bytes() == b"second"


def test_import_external_paths缺失_400(client: TestClient) -> None:
    assert client.post(IMPORT_EXTERNAL_URL, json={}).status_code == 400
    response = client.post(IMPORT_EXTERNAL_URL, json={})
    assert response.json() == {"code": INVALID_REQUEST, "message": "paths must be an array"}


def test_import_external_paths空_400(client: TestClient) -> None:
    response = client.post(IMPORT_EXTERNAL_URL, json={"paths": []})
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "paths should not be empty"}


def test_import_external_paths超100_400(client: TestClient) -> None:
    response = client.post(IMPORT_EXTERNAL_URL, json={"paths": [f"C:/p{i}" for i in range(101)]})
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "paths must contain no more than 100 elements",
    }


def test_import_external_paths非字符串项_400(client: TestClient) -> None:
    response = client.post(IMPORT_EXTERNAL_URL, json={"paths": ["ok", 5]})
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "each value in paths must be a string",
    }


def test_import_external_未知键_400(client: TestClient) -> None:
    """未知键先于字段校验说话（白名单外的键先拒）。"""
    response = client.post(
        IMPORT_EXTERNAL_URL, json={"paths": ["C:/a.png"], "extra": 1}
    )
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "property extra should not exist"}


def test_import_external_null体_400_INVALID_JSON(client: TestClient) -> None:
    """JSON 体严格模式：null / 字符串 / 数字先拒。"""
    response = client.post(
        IMPORT_EXTERNAL_URL, content="null", headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_JSON}


# ── POST /api/files/import-url ────────────────────────────────────────


def _seed_existing_row(client: TestClient, rel_path: str) -> dict[str, Any]:
    abs_path = _workspace(client) / rel_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(b"x")
    outcome = _vault(client).enroll_asset(str(abs_path))
    assert outcome.kind == "enrolled"
    return outcome.record  # type: ignore[return-value]


def test_import_url_公网IP_下载入册(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx as httpx_module

    import canvas.files_import as import_module

    calls: list[str] = []

    class FakeResponse:
        status_code = 200
        reason_phrase = "OK"
        content = b"downloaded-bytes"

    class FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def get(self, url: str, timeout: Any = None) -> FakeResponse:
            calls.append(url)
            return FakeResponse()

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

    monkeypatch.setattr(import_module.httpx, "Client", FakeClient)
    response = client.post(IMPORT_URL_URL, json={"urls": ["https://8.8.8.8/photo.png"]})
    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True
    imported = body["imported"]
    assert imported[0]["url"] == "https://8.8.8.8/photo.png"
    assert imported[0]["path"] == "images/photo.png"
    assert imported[0]["type"] == "image"
    assert "errors" not in body
    assert calls == ["https://8.8.8.8/photo.png"]
    assert (_workspace(client) / "images" / "photo.png").read_bytes() == b"downloaded-bytes"
    row = _vault(client).get(imported[0]["id"])
    assert row is not None
    assert row["metadata"].get("model") == "imported"


def test_import_url_私网拒_errors不炸批(client: TestClient) -> None:
    response = client.post(
        IMPORT_URL_URL, json={"urls": ["http://127.0.0.1/x.png", "http://10.0.0.1/y.png"]}
    )
    assert response.status_code == 201
    body = response.json()
    assert body["imported"] == []
    errors = body["errors"]
    assert len(errors) == 2
    assert all(
        entry["error"].startswith("SSRF 策略拒绝了该 URL（private-address）：")
        for entry in errors
    )


def test_import_url_非http协议_errors(client: TestClient) -> None:
    response = client.post(IMPORT_URL_URL, json={"urls": ["file:///etc/passwd"]})
    assert response.status_code == 201
    assert response.json()["errors"][0]["error"].startswith(
        "SSRF 策略拒绝了该 URL（scheme-not-allowed）："
    )


def test_import_url_幂等_已有行不下载(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import canvas.files_import as import_module

    existing = _seed_existing_row(client, "images/known.png")
    calls: list[str] = []

    class FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def get(self, url: str, timeout: Any = None) -> Any:
            calls.append(url)
            raise AssertionError("幂等命中不该下载")

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

    monkeypatch.setattr(import_module.httpx, "Client", FakeClient)
    response = client.post(IMPORT_URL_URL, json={"urls": ["https://8.8.8.8/known.png"]})
    assert response.status_code == 201
    imported = response.json()["imported"]
    assert imported[0]["id"] == existing["id"]
    assert imported[0]["path"] == "images/known.png"
    assert calls == []


def test_import_url_HTTP失败_errors(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import canvas.files_import as import_module

    class FakeResponse:
        status_code = 404
        reason_phrase = "Not Found"
        content = b""

    class FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def get(self, url: str, timeout: Any = None) -> FakeResponse:
            return FakeResponse()

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

    monkeypatch.setattr(import_module.httpx, "Client", FakeClient)
    response = client.post(IMPORT_URL_URL, json={"urls": ["https://8.8.8.8/miss.png"]})
    assert response.status_code == 201
    assert response.json()["errors"][0]["error"] == "HTTP 404 Not Found"


def test_import_url_DTO各格(client: TestClient) -> None:
    assert client.post(IMPORT_URL_URL, json={}).json() == {
        "code": INVALID_REQUEST, "message": "urls must be an array"
    }
    assert client.post(IMPORT_URL_URL, json={"urls": []}).json() == {
        "code": INVALID_REQUEST, "message": "urls should not be empty"
    }
    assert client.post(IMPORT_URL_URL, json={"urls": [f"https://8.8.8.8/{i}.png" for i in range(101)]}).json() == {
        "code": INVALID_REQUEST, "message": "urls must contain no more than 100 elements"
    }
    assert client.post(IMPORT_URL_URL, json={"urls": ["https://8.8.8.8/a.png", 7]}).json() == {
        "code": INVALID_REQUEST, "message": "each value in urls must be a string"
    }
    assert client.post(IMPORT_URL_URL, json={"urls": ["https://8.8.8.8/a.png"], "other": 1}).json() == {
        "code": INVALID_REQUEST, "message": "property other should not exist"
    }


def test_import_url_body超100KB_413(client: TestClient) -> None:
    payload = json.dumps({"urls": ["https://8.8.8.8/a.png"], "pad": "x" * (101 * 1024)})
    response = client.post(
        IMPORT_URL_URL, content=payload, headers={"content-type": "application/json"}
    )
    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE}