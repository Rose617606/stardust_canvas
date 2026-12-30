"""文本版本 8 条路由（`/api/files/versions/*`）。

服务行为的判据在服务层的测试里；这一层只钉**线上看得见的东西**：

| 钉什么 | 判据 |
|---|---|
| POST 三条是 **201**（save/restore/materialize）、GET/PATCH/DELETE 是 **200** | 建资源用 201，读写与删除用 200 |
| DELETE 未知 id → **200 `{ok:true}`** | 删除是幂等的：目标不存在也按成功返回 |
| 响应体键序 = 固定字段序 | 响应 JSON 的字节序参与断言，键序不许重排 |
| DTO 400 消息（未知键 / IsString / IsNotEmpty / IsInt / Min / IsIn / IsBoolean / MaxLength）+ `INVALID_REQUEST` | 字段校验与全局校验管道共同产出 400 消息 |
| body 上限 **100KB** → 413（不是 app 全局 16MB） | 这 8 条不享受应用级的放宽名单，按默认 body 上限处理 |
| list 两参数都缺/空 → 400 `assetId or path is required` | 假值判据：缺参（`None`）与空串都算没给 |
| list 重复参数 → 500 | 重复参数以数组进入查询绑定，非字符串实参使解析层抛错，由全局兜底成 500 |

夹具直接用 `create_app` 的产物，不自行 `include_router(router)`：
`app.py` 里 `text_versions_router` 的注册一旦消失，本文件会红（#32）。
"""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.routers.text_versions import router

VERSIONS_URL = "/api/files/versions"

INVALID_REQUEST = "INVALID_REQUEST"
INVALID_JSON = "INVALID_JSON"
INTERNAL_ERROR = "INTERNAL_ERROR"
PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
TEXT_VERSION_NOT_FOUND = "TEXT_VERSION_NOT_FOUND"
TEXT_VERSION_DOCUMENT_NOT_FOUND = "TEXT_VERSION_DOCUMENT_NOT_FOUND"
TEXT_VERSION_OBJECT_UNAVAILABLE = "TEXT_VERSION_OBJECT_UNAVAILABLE"
TEXT_VERSION_OBJECT_MISSING = "TEXT_VERSION_OBJECT_MISSING"
TEXT_VERSION_BUDGET_EXCEEDED = "TEXT_VERSION_BUDGET_EXCEEDED"
TEXT_VERSION_SNAPSHOT_UNSTABLE = "TEXT_VERSION_SNAPSHOT_UNSTABLE"
TEXT_VERSION_FILE_NOT_FOUND = "TEXT_VERSION_FILE_NOT_FOUND"
TEXT_VERSION_MATERIALIZE_COLLISION = "TEXT_VERSION_MATERIALIZE_COLLISION"
TEXT_VERSION_ENROLL_FAILED = "TEXT_VERSION_ENROLL_FAILED"
TEXT_VERSION_PATH_TRAVERSAL = "TEXT_VERSION_PATH_TRAVERSAL"

MAX_BODY_BYTES = 100 * 1024


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]


def _seed(client: TestClient, name: str = "doc.md", content: str = "# hello\n") -> dict[str, Any]:
    workspace = _workspace(client)
    abs_path = workspace / name
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    with open(abs_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
    outcome = client.app.state.canvas_service.vault.enroll_asset(str(abs_path))  # type: ignore[attr-defined]
    assert outcome.kind == "enrolled" and outcome.record is not None
    return outcome.record


def _save(client: TestClient, asset_id: str, **extra: Any) -> dict[str, Any]:
    response = client.post(VERSIONS_URL, json={"assetId": asset_id, **extra})
    assert response.status_code == 201, response.text
    return response.json()


# ── POST /api/files/versions（save）───────────────────────────────


def test_save_201_完整响应体与键序(client: TestClient) -> None:
    """改坏方向：status_code 改成 200 → 红；键序换位 → raw 字节断言红。"""
    asset = _seed(client)
    response = client.post(VERSIONS_URL, json={"assetId": asset["id"], "title": "t"})

    assert response.status_code == 201
    body = response.json()
    assert list(body.keys()) == ["ok", "version", "deduped", "prunedIds", "quota"]
    version = body["version"]
    assert list(version.keys()) == [
        "id", "assetId", "seq", "title", "note", "noteSource", "contentHash",
        "contentBytes", "storedBytes", "codec", "storageKind", "objectState",
        "origin", "relPath", "pinned", "createdAt",
    ]
    assert version["title"] == "t"
    assert version["origin"] == "manual"
    assert list(body["quota"].keys()) == [
        "documentStoredBytes", "workspaceStoredBytes", "workspaceQuotaExceeded", "maxPerDocument",
    ]
    # 磁盘字节：响应体 JSON 的键序就是 dict 序（json.dumps 默认不重排）
    raw_text = response.text
    assert raw_text.index('"ok"') < raw_text.index('"version"') < raw_text.index('"deduped"')


def test_save_未知键_400(client: TestClient) -> None:
    asset = _seed(client)
    response = client.post(VERSIONS_URL, json={"assetId": asset["id"], "foo": 1})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property foo should not exist",
    }


def test_save_origin键_不在白名单_400(client: TestClient) -> None:
    """改坏方向：把 origin 加进白名单 → 红（save 请求体不接受 origin 字段）。"""
    asset = _seed(client)
    response = client.post(VERSIONS_URL, json={"assetId": asset["id"], "origin": "restore"})

    assert response.status_code == 400
    assert response.json()["message"] == "property origin should not exist"


def test_save_title超长_400(client: TestClient) -> None:
    asset = _seed(client)
    response = client.post(VERSIONS_URL, json={"assetId": asset["id"], "title": "x" * 121})

    assert response.status_code == 400
    assert response.json()["message"] == "title must be shorter than or equal to 120 characters"


def test_save_noteSource非法_400(client: TestClient) -> None:
    asset = _seed(client)
    response = client.post(
        VERSIONS_URL, json={"assetId": asset["id"], "noteSource": "weird"}
    )

    assert response.status_code == 400
    assert response.json()["message"] == (
        "noteSource must be one of the following values: manual, ai"
    )


def test_save_空对象_404文档查不到(client: TestClient) -> None:
    """全字段可选 → `{}` 过闸 → 服务端 404（message 为 `Document not found (assetId: -, path: -)`）。"""
    response = client.post(VERSIONS_URL, json={})

    assert response.status_code == 404
    assert response.json() == {
        "code": TEXT_VERSION_DOCUMENT_NOT_FOUND,
        "message": "Document not found (assetId: -, path: -)",
    }


def test_save_坏JSON_400(client: TestClient) -> None:
    response = client.post(
        VERSIONS_URL, content=b"{bad", headers={"content-type": "application/json"}
    )

    assert response.status_code == 400
    assert response.json() == {"code": INVALID_JSON}


def test_save_body超100KB_413(client: TestClient) -> None:
    asset = _seed(client)
    big = "x" * (MAX_BODY_BYTES + 1)
    response = client.post(VERSIONS_URL, json={"assetId": asset["id"], "note": big})

    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE}


def test_save_按路径引用(client: TestClient) -> None:
    _seed(client, "sub/note.md")
    response = client.post(VERSIONS_URL, json={"path": "sub/note.md"})

    assert response.status_code == 201
    assert response.json()["version"]["relPath"] == "sub/note.md"


def test_save_文件不在盘上_404(client: TestClient) -> None:
    asset = _seed(client)
    _workspace(client).joinpath("doc.md").unlink()
    response = client.post(VERSIONS_URL, json={"assetId": asset["id"]})

    assert response.status_code == 404
    assert response.json()["code"] == TEXT_VERSION_FILE_NOT_FOUND
    assert response.json()["message"].startswith("文件不存在：")


# ── GET /api/files/versions（list）────────────────────────────────


def test_list_200_信封与基线(client: TestClient) -> None:
    """改坏方向：把 baseline 回填拆掉 → versions 空数组红。"""
    asset = _seed(client)
    response = client.get(VERSIONS_URL, params={"assetId": asset["id"]})

    assert response.status_code == 200
    body = response.json()
    assert list(body.keys()) == ["versions", "quota"]
    assert len(body["versions"]) == 1
    assert body["versions"][0]["origin"] == "initial"


def test_list_两参数都缺_400(client: TestClient) -> None:
    response = client.get(VERSIONS_URL)

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "assetId or path is required",
    }


def test_list_空串参数也400(client: TestClient) -> None:
    """空串按假值处理：两参数都为空即 400。"""
    response = client.get(VERSIONS_URL, params={"assetId": ""})

    assert response.status_code == 400


def test_list_未知查询参数被忽略(client: TestClient) -> None:
    """primitive 查询参数不套 DTO → 未知参数被忽略。"""
    asset = _seed(client)
    response = client.get(VERSIONS_URL, params={"assetId": asset["id"], "foo": "bar"})

    assert response.status_code == 200


def test_list_重复参数_500(client: TestClient) -> None:
    """重复参数以数组进入查询绑定 → 非字符串实参 → 解析层抛错 → 500。"""
    _seed(client)
    response = client.get(VERSIONS_URL, params=[("assetId", "a"), ("assetId", "b")])

    assert response.status_code == 500
    assert response.json()["code"] == INTERNAL_ERROR


def test_list_查不到的assetId_404(client: TestClient) -> None:
    response = client.get(VERSIONS_URL, params={"assetId": "missing"})

    assert response.status_code == 404
    assert response.json()["message"] == "Document not found (assetId: missing, path: -)"


# ── GET /api/files/versions/diff ──────────────────────────────────


def test_diff_200_键序(client: TestClient) -> None:
    asset = _seed(client, content="a\nb\nc\n")
    saved = _save(client, asset["id"])["version"]
    with open(_workspace(client) / "doc.md", "w", encoding="utf-8", newline="\n") as handle:
        handle.write("a\nb2\nc\n")

    response = client.get(
        f"{VERSIONS_URL}/diff", params={"from": saved["id"], "limit": 5}
    )

    assert response.status_code == 200
    body = response.json()
    assert list(body.keys()) == [
        "hunks", "offset", "total", "truncated", "coarse", "addedLines", "removedLines", "tier",
    ]
    assert body["addedLines"] == 1
    assert body["removedLines"] == 1
    assert body["tier"] == "S"
    assert list(body["hunks"][0].keys()) == ["oldStart", "oldCount", "newStart", "newCount", "lines"]


def test_diff_from缺失_400(client: TestClient) -> None:
    response = client.get(f"{VERSIONS_URL}/diff")

    assert response.status_code == 400
    assert response.json()["message"] == "from must be a string"


def test_diff_from空串_400(client: TestClient) -> None:
    response = client.get(f"{VERSIONS_URL}/diff", params={"from": ""})

    assert response.status_code == 400
    assert response.json()["message"] == "from should not be empty"


def test_diff_未知参数_400(client: TestClient) -> None:
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]
    response = client.get(
        f"{VERSIONS_URL}/diff", params={"from": saved["id"], "foo": "bar"}
    )

    assert response.status_code == 400
    assert response.json()["message"] == "property foo should not exist"


def test_diff_offset非整数_400(client: TestClient) -> None:
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]
    response = client.get(
        f"{VERSIONS_URL}/diff", params={"from": saved["id"], "offset": "abc"}
    )

    assert response.status_code == 400
    assert response.json()["message"] == "offset must be an integer number"


def test_diff_offset为负_400(client: TestClient) -> None:
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]
    response = client.get(
        f"{VERSIONS_URL}/diff", params={"from": saved["id"], "offset": "-1"}
    )

    assert response.status_code == 400
    assert response.json()["message"] == "offset must not be less than 0"


def test_diff_limit为0_400(client: TestClient) -> None:
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]
    response = client.get(
        f"{VERSIONS_URL}/diff", params={"from": saved["id"], "limit": "0"}
    )

    assert response.status_code == 400
    assert response.json()["message"] == "limit must not be less than 1"


def test_diff_offset空串_是0(client: TestClient) -> None:
    """空串 offset 按数字 0 处理——`?offset=` 合法且回 offset 0。"""
    asset = _seed(client, content="a\nb\nc\n")
    saved = _save(client, asset["id"])["version"]
    response = client.get(f"{VERSIONS_URL}/diff", params={"from": saved["id"], "offset": ""})

    assert response.status_code == 200
    assert response.json()["offset"] == 0


def test_diff_to空串_按缺省对当前(client: TestClient) -> None:
    """`to` 为空串视同未给——比对盘上的当前内容。"""
    asset = _seed(client, content="a\nb\nc\n")
    saved = _save(client, asset["id"])["version"]
    with open(_workspace(client) / "doc.md", "w", encoding="utf-8", newline="\n") as handle:
        handle.write("a\nb2\nc\n")

    response = client.get(f"{VERSIONS_URL}/diff", params={"from": saved["id"], "to": ""})

    assert response.status_code == 200
    assert response.json()["addedLines"] == 1


def test_diff_重复参数_400(client: TestClient) -> None:
    """重复 offset 以数组进入查询绑定 → 非数字 → 数字校验失败 → 400。"""
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]
    response = client.get(
        f"{VERSIONS_URL}/diff", params=[("from", saved["id"]), ("offset", "1"), ("offset", "2")]
    )

    assert response.status_code == 400
    assert response.json()["message"] == "offset must be an integer number"


# ── GET /api/files/versions/:id/content ───────────────────────────


def test_content_200_键序(client: TestClient) -> None:
    asset = _seed(client, content="hello world")
    saved = _save(client, asset["id"])["version"]

    response = client.get(f"{VERSIONS_URL}/{saved['id']}/content", params={"offset": 6, "limit": 5})

    assert response.status_code == 200
    body = response.json()
    assert list(body.keys()) == ["content", "offset", "length", "totalBytes", "eof", "tier"]
    assert body["content"] == "world"
    assert body["offset"] == 6
    assert body["length"] == 5
    assert body["eof"] is True
    assert body["tier"] == "S"


def test_content_未知参数_400(client: TestClient) -> None:
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]
    response = client.get(f"{VERSIONS_URL}/{saved['id']}/content", params={"foo": "1"})

    assert response.status_code == 400
    assert response.json()["message"] == "property foo should not exist"


def test_content_limit为0_400(client: TestClient) -> None:
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]
    response = client.get(f"{VERSIONS_URL}/{saved['id']}/content", params={"limit": "0"})

    assert response.status_code == 400
    assert response.json()["message"] == "limit must not be less than 1"


def test_content_查不到_404(client: TestClient) -> None:
    response = client.get(f"{VERSIONS_URL}/nope/content")

    assert response.status_code == 404
    assert response.json() == {
        "code": TEXT_VERSION_NOT_FOUND,
        "message": "文本版本不存在：nope",
    }


# ── POST /api/files/versions/:id/restore ──────────────────────────


def test_restore_201_带autoSnapshot(client: TestClient) -> None:
    """改坏方向：把自动快照拆掉 → autoSnapshot 键消失红。"""
    asset = _seed(client, content="v1\n")
    first = _save(client, asset["id"], title="one")["version"]
    with open(_workspace(client) / "doc.md", "w", encoding="utf-8", newline="\n") as handle:
        handle.write("v2\n")
    _save(client, asset["id"], title="two")

    response = client.post(
        f"{VERSIONS_URL}/{first['id']}/restore", json={"autoSnapshotNote": "note"}
    )

    assert response.status_code == 201
    body = response.json()
    assert list(body.keys()) == ["ok", "path", "autoSnapshot"]
    assert body["path"] == "doc.md"
    assert body["autoSnapshot"]["origin"] == "restore"
    assert body["autoSnapshot"]["note"] == "note"


def test_restore_未知键_400(client: TestClient) -> None:
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]
    response = client.post(f"{VERSIONS_URL}/{saved['id']}/restore", json={"foo": 1})

    assert response.status_code == 400
    assert response.json()["message"] == "property foo should not exist"


def test_restore_查不到_404(client: TestClient) -> None:
    response = client.post(f"{VERSIONS_URL}/nope/restore", json={})

    assert response.status_code == 404
    assert response.json()["message"] == "文本版本不存在：nope"


# ── POST /api/files/versions/:id/materialize ──────────────────────


def test_materialize_201_新文件(client: TestClient) -> None:
    asset = _seed(client, content="正文\n")
    saved = _save(client, asset["id"], title="定稿")["version"]

    response = client.post(f"{VERSIONS_URL}/{saved['id']}/materialize")

    assert response.status_code == 201
    body = response.json()
    assert list(body.keys()) == ["ok", "assetId", "path", "name"]
    assert body["path"] == "定稿.md"
    assert body["name"] == "定稿.md"
    assert (_workspace(client) / "定稿.md").read_text(encoding="utf-8") == "正文\n"


def test_materialize_body被忽略(client: TestClient) -> None:
    """materialize 不读取 body——未知键**不** 400。"""
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]
    response = client.post(f"{VERSIONS_URL}/{saved['id']}/materialize", json={"foo": 1})

    assert response.status_code == 201


def test_materialize_查不到_404(client: TestClient) -> None:
    response = client.post(f"{VERSIONS_URL}/nope/materialize")

    assert response.status_code == 404


# ── PATCH /api/files/versions/:id ─────────────────────────────────


def test_update_200_键序(client: TestClient) -> None:
    asset = _seed(client)
    saved = _save(client, asset["id"], title="t")["version"]

    response = client.patch(f"{VERSIONS_URL}/{saved['id']}", json={"title": "新名", "pinned": True})

    assert response.status_code == 200
    body = response.json()
    # 首条版本没有 baseVersionId（尚无更早版本可比）
    assert list(body.keys()) == [
        "id", "assetId", "seq", "title", "note", "noteSource", "contentHash",
        "contentBytes", "storedBytes", "codec", "storageKind", "objectState",
        "origin", "relPath", "pinned", "createdAt",
    ]
    assert body["title"] == "新名"
    assert body["pinned"] is True


def test_update_pinned非布尔_400(client: TestClient) -> None:
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]
    response = client.patch(f"{VERSIONS_URL}/{saved['id']}", json={"pinned": "yes"})

    assert response.status_code == 400
    assert response.json()["message"] == "pinned must be a boolean value"


def test_update_查不到_404(client: TestClient) -> None:
    response = client.patch(f"{VERSIONS_URL}/nope", json={"title": "x"})

    assert response.status_code == 404


# ── DELETE /api/files/versions/:id ────────────────────────────────


def test_delete_200_ok(client: TestClient) -> None:
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]

    response = client.delete(f"{VERSIONS_URL}/{saved['id']}")

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    # 行与对象都没了——`Vault.text_versions()` 是库内那一块的读口
    stored = client.app.state.canvas_service.vault.text_versions()  # type: ignore[attr-defined]
    assert saved["id"] not in stored


def test_delete_未知id_也200(client: TestClient) -> None:
    """改坏方向：让删除不存在的 id 抛错 → 红（未知 id 也按成功返回）。"""
    response = client.delete(f"{VERSIONS_URL}/nope")

    assert response.status_code == 200
    assert response.json() == {"ok": True}


# ── 对象缺失两格 ─────────────────────────────────────────────────


def test_content_对象文件被删_404_并标missing(client: TestClient) -> None:
    """改坏方向：去掉「读失败时标记对象缺失」这一步 → 第二次读仍是同一段错误码 → 红。"""
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]
    object_path = (
        _workspace(client) / ".stardust" / "text-versions" / "objects"
        / saved["contentHash"][:2] / f"{saved['contentHash']}.zst"
    )
    object_path.unlink()

    first = client.get(f"{VERSIONS_URL}/{saved['id']}/content")
    assert first.status_code == 404
    assert first.json()["code"] == TEXT_VERSION_OBJECT_MISSING
    assert first.json()["message"] == "版本内容对象在磁盘上缺失"

    second = client.get(f"{VERSIONS_URL}/{saved['id']}/content")
    assert second.status_code == 404
    assert second.json()["code"] == TEXT_VERSION_OBJECT_UNAVAILABLE
    assert second.json()["message"] == (
        "Version content is not available locally (state: missing)"
    )


# ── POST /api/files/versions/summarize ───────────────────────────


SUMMARIZE_URL = "/api/files/versions/summarize"


def test_summarize_201_回体三键与键序(client: TestClient) -> None:
    """改坏方向：status 改 200 / 键序换位 → 红（键序固定为
    title, note, wholeDocument；POST 建资源回 201）。"""
    asset = _seed(client)
    _save(client, asset["id"])
    _workspace(client).joinpath("doc.md").write_text(
        "line1\nline2 changed\nline3\n", encoding="utf-8", newline="\n"
    )
    saved = _save(client, asset["id"], title="补第三章", note="新增第三章")["version"]

    response = client.post(SUMMARIZE_URL, json={"versionId": saved["id"]})

    assert response.status_code == 201
    body = response.json()
    assert list(body.keys()) == ["title", "note", "wholeDocument"]
    assert body == {"title": "补第三章", "note": "新增第三章", "wholeDocument": False}
    raw_text = response.text
    assert raw_text.index('"title"') < raw_text.index('"note"') < raw_text.index('"wholeDocument"')


def test_summarize_versionId查无_404_逐字(client: TestClient) -> None:
    """改坏方向：message 换措辞 → 红（查无版本时的固定文案）。"""
    response = client.post(SUMMARIZE_URL, json={"versionId": "no-such-id"})

    assert response.status_code == 404
    assert response.json() == {
        "code": TEXT_VERSION_NOT_FOUND,
        "message": "文本版本不存在：no-such-id",
    }


def test_summarize_空body_404_resolve兜底(client: TestClient) -> None:
    """「至少一个」DTO 不拦——ref 全空 → 服务端解析 404 兜。
    改坏方向：DTO 加"至少一个"校验回 400 → 红。"""
    response = client.post(SUMMARIZE_URL, json={})

    assert response.status_code == 404
    assert response.json() == {
        "code": TEXT_VERSION_DOCUMENT_NOT_FOUND,
        "message": "Document not found (assetId: -, path: -)",
    }


def test_summarize_未知键_400(client: TestClient) -> None:
    asset = _seed(client)
    response = client.post(SUMMARIZE_URL, json={"assetId": asset["id"], "foo": 1})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property foo should not exist",
    }


def test_summarize_versionId空串_IsNotEmpty_400(client: TestClient) -> None:
    """`versionId` 带 IsNotEmpty：空串在 DTO 层就被拒。改坏方向：漏掉这条校验 →
    空串落进服务层 → 红。"""
    response = client.post(SUMMARIZE_URL, json={"versionId": ""})

    assert response.status_code == 400
    assert response.json()["message"] == "versionId should not be empty"


def test_summarize_assetId非串_400(client: TestClient) -> None:
    response = client.post(SUMMARIZE_URL, json={"assetId": 5})

    assert response.status_code == 400
    assert response.json()["message"] == "assetId must be a string"


def test_summarize_baseVersionId空串_不拦_201(client: TestClient) -> None:
    """`baseVersionId` **没有** IsNotEmpty——空串过闸，按未给处理：
    diff 支跳过，回 wholeDocument=true。改坏方向：给 baseVersionId 也加
    IsNotEmpty → 400 → 红。"""
    asset = _seed(client)
    saved = _save(client, asset["id"])["version"]

    response = client.post(
        SUMMARIZE_URL, json={"versionId": saved["id"], "baseVersionId": ""}
    )

    assert response.status_code == 201
    assert response.json()["wholeDocument"] is True


def test_summarize_统计兜底_逐字(client: TestClient) -> None:
    """diff 支的机械统计句固定为 `改动 +2 −1` / `＋2 行，−1 行，26 字节`。
    改坏方向：模板换字／±接反 → 红。"""
    asset = _seed(client, content="line1\nline2\n")
    _save(client, asset["id"])
    _workspace(client).joinpath("doc.md").write_text(
        "line1\nline2 changed\nline3\n", encoding="utf-8", newline="\n"
    )
    saved = _save(client, asset["id"])["version"]

    response = client.post(SUMMARIZE_URL, json={"versionId": saved["id"]})

    assert response.status_code == 201
    body = response.json()
    assert body["title"] == "改动 +2 −1"
    assert body["note"] == "＋2 行，−1 行，26 字节"
    assert body["wholeDocument"] is False


def test_summarize_按path引用_活文档支(client: TestClient) -> None:
    """不带 versionId、盘上无版本 → readCurrentHead 活文档支（按全文统计字节数）。
    改坏方向：字节数取头窗长 → 红。"""
    _seed(client, "doc.md", content="初" * 20000)  # 60000 字节 > 头窗 24576

    response = client.post(SUMMARIZE_URL, json={"path": "doc.md"})

    assert response.status_code == 201
    assert response.json() == {
        "title": "初始版本",
        "note": "全文 60000 字节",
        "wholeDocument": True,
    }


def test_summarize_声明截50_库里不动(client: TestClient) -> None:
    """回体截 50 CJK、行上存全文——截断只作用于 summarize 回体。
    改坏方向：截 60 / 连库里一起截 → 红。"""
    asset = _seed(client)
    _save(client, asset["id"])
    saved = _save(client, asset["id"], note="汉" * 45 + "ABC" + "字" * 10)["version"]

    response = client.post(SUMMARIZE_URL, json={"versionId": saved["id"]})

    assert response.status_code == 201
    assert response.json()["note"] == "汉" * 45 + "ABC" + "字" * 5
    stored = client.app.state.canvas_service.vault.text_versions()[saved["id"]]  # type: ignore[attr-defined]
    assert stored["note"] == "汉" * 45 + "ABC" + "字" * 10
