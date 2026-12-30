"""资产标签写两条路由（`PATCH /api/assets/:id/tags`、`PATCH /api/assets/tags/mutations/batch`）。

服务层判据在 `tests/canvas/test_asset_tags_service.py`；
这一层只钉**线上看得见的东西**：

| 钉什么 | 为什么 |
|---|---|
| 两条都是 **200**（PATCH 未显式覆盖状态码，按方法默认值 200） | PATCH 的方法默认值 |
| 单条回 `{ok: true, tagIds}`；批量回 `{ok: true, updatedAssets: [{id, tagIds}]}` | 两条写路由的响应契约 |
| DTO 400 各消息（未知键 / 非数组 / 元素非字符串 / 空表 / 超 500 / operation 枚举）+ 单条字符串 + `INVALID_REQUEST` | 单条与批量两个 DTO 的校验口径 + 全局校验管道 + 本边界错误体约定 |
| null / 字符串 / 数字 body → 400 `INVALID_JSON` | JSON 解析层先拒，非对象值不进 DTO 校验 |
| 数组 body → `property 0 should not exist` | 白名单把下标当键 |
| 404 资产 → `ASSET_NOT_FOUND`；404 标签 → `CANVAS_TAG_NOT_FOUND` | 两种 404 各带自己的错误码 |
| body 上限**两条各归各**：单条 100KB（不在放宽名单，走默认上限）、批量突变 **1MB**（专用解析器）→ 413 | 两条上限各自独立 |
| 改完标签后：行上的 `tagIds` 与名册都读得到 | 写路径同时更新行与名册 |
"""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app

UPDATE_ASSET_TAGS_URL = "/api/assets/{asset_id}/tags"
MUTATE_ASSET_TAGS_URL = "/api/assets/tags/mutations/batch"
# missing 状态机三件：三个 POST 路由的 URL 模板。
MERGE_CANDIDATE_URL = "/api/assets/{asset_id}/merge-candidate"
REMOVE_MISSING_URL = "/api/assets/{asset_id}/remove-missing"
LOCATE_URL = "/api/assets/{asset_id}/locate"

INVALID_REQUEST = "INVALID_REQUEST"
INVALID_JSON = "INVALID_JSON"
INTERNAL_ERROR = "INTERNAL_ERROR"
PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
ASSET_NOT_FOUND = "ASSET_NOT_FOUND"
CANVAS_TAG_NOT_FOUND = "CANVAS_TAG_NOT_FOUND"

# 请求体解析的默认上限 100 KB = 102400 字节。
MAX_BODY_BYTES = 100 * 1024


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]


def _seed_asset(client: TestClient, name: str, content: bytes) -> dict[str, Any]:
    """经真实入册路径放一行资产（enroll 是唯一写者路径）。"""
    workspace = _workspace(client)
    abs_path = workspace / name
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(content)
    outcome = client.app.state.canvas_service.vault.enroll_asset(str(abs_path))  # type: ignore[attr-defined]
    assert outcome.kind == "enrolled"
    assert outcome.record is not None
    return outcome.record


def _seed_registry(client: TestClient) -> None:
    """种一份带关键字标签的名册（写两条路由的写路径需要名册可读）。"""
    from canvas.tag_registry import seed_tag_registry

    registry = seed_tag_registry()
    registry["revision"] = 1
    registry["orderMode"] = "custom"
    registry["tags"] = [
        *registry["tags"],
        {"id": "keyword:money", "kind": "keyword", "name": "金钱"},
        {"id": "keyword:habit", "kind": "keyword", "name": "习惯"},
    ]
    client.app.state.canvas_service.vault.set_canvas_tags(registry)  # type: ignore[attr-defined]


def _update_url(asset_id: str) -> str:
    return UPDATE_ASSET_TAGS_URL.format(asset_id=asset_id)


def _merge_url(asset_id: str) -> str:
    return MERGE_CANDIDATE_URL.format(asset_id=asset_id)


def _remove_url(asset_id: str) -> str:
    return REMOVE_MISSING_URL.format(asset_id=asset_id)


def _locate_url(asset_id: str) -> str:
    return LOCATE_URL.format(asset_id=asset_id)


# ── PATCH /api/assets/:id/tags ─────────────────────────────────────


def test_单条贴标签_200_出网体逐键(client: TestClient) -> None:
    _seed_registry(client)
    record = _seed_asset(client, "a.md", "hi".encode("utf-8"))

    response = client.patch(_update_url(record["id"]), json={"tagIds": ["keyword:money"]})

    assert response.status_code == 200
    assert response.json() == {"ok": True, "tagIds": ["keyword:money"]}
    vault_row = client.app.state.canvas_service.vault.get(record["id"])  # type: ignore[attr-defined]
    assert vault_row["metadata"]["tagIds"] == ["keyword:money"]


def test_单条清空_200_metadata整键删掉(client: TestClient) -> None:
    _seed_registry(client)
    record = _seed_asset(client, "a.md", "hi".encode("utf-8"))
    vault = client.app.state.canvas_service.vault  # type: ignore[attr-defined]
    vault.commit_changes(
        [{**record, "metadata": {"tagIds": ["keyword:money"]}}], vault.canvas_tags()
    )

    response = client.patch(_update_url(record["id"]), json={"tagIds": []})

    assert response.status_code == 200
    assert response.json() == {"ok": True, "tagIds": []}
    vault_row = vault.get(record["id"])
    assert "tagIds" not in vault_row["metadata"]


def test_单条DTO_未知键_400(client: TestClient) -> None:
    _seed_registry(client)
    record = _seed_asset(client, "a.md", "hi".encode("utf-8"))

    response = client.patch(
        _update_url(record["id"]), json={"tagIds": [], "extra": 1}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property extra should not exist",
    }


def test_单条DTO_tagIds非数组_400(client: TestClient) -> None:
    _seed_registry(client)
    record = _seed_asset(client, "a.md", "hi".encode("utf-8"))

    response = client.patch(_update_url(record["id"]), json={"tagIds": "abc"})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "tagIds must be an array",
    }


def test_单条DTO_元素非字符串_400(client: TestClient) -> None:
    _seed_registry(client)
    record = _seed_asset(client, "a.md", "hi".encode("utf-8"))

    response = client.patch(_update_url(record["id"]), json={"tagIds": [1]})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "each value in tagIds must be a string",
    }


def test_单条_非对象body_400_INVALID_JSON(client: TestClient) -> None:
    """JSON 解析层的 strict 规则：首非空白字符不是 `{`/`[` 先拒。

    null / 字符串 / 数字 / 布尔四格都违规——尤其后三格：json.loads 能解析出非 None
    值，只有 strict 那一层能挡住（改坏会怎么红：删掉 `src/server/routers/asset_tags.py`
    的 `_decode_body` strict 分支 → 这三格掉进 DTO 闸回 `INVALID_REQUEST`，此处红）。
    """
    _seed_registry(client)
    record = _seed_asset(client, "a.md", "hi".encode("utf-8"))

    for raw in (b"null", b'"abc"', b"123", b"true"):
        response = client.patch(_update_url(record["id"]), content=raw)

        assert response.status_code == 400, raw
        assert response.json() == {"code": INVALID_JSON}, raw


def test_单条_数组body_400_property_0(client: TestClient) -> None:
    _seed_registry(client)
    record = _seed_asset(client, "a.md", "hi".encode("utf-8"))

    response = client.patch(_update_url(record["id"]), content=b'[1, 2]')

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property 0 should not exist",
    }


def test_单条_未知标签_400(client: TestClient) -> None:
    _seed_registry(client)
    record = _seed_asset(client, "a.md", "hi".encode("utf-8"))

    response = client.patch(
        _update_url(record["id"]), json={"tagIds": ["keyword:ghost"]}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "未知的标签 id：keyword:ghost",
    }


def test_单条_资产不存在_404(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        _update_url("asset-zzz"), json={"tagIds": ["keyword:money"]}
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": ASSET_NOT_FOUND,
        "message": "Asset not found: asset-zzz",
    }


def test_单条_body超100KB_413(client: TestClient) -> None:
    """单条 `:id/tags` **不在** 1MB 放宽名单里（放宽只挂批量突变那条），
    落全局默认上限 100KB。"""
    _seed_registry(client)
    record = _seed_asset(client, "a.md", "hi".encode("utf-8"))

    huge = ["keyword:money"] * 40000
    body = json.dumps({"tagIds": huge})
    assert len(body.encode("utf-8")) > MAX_BODY_BYTES

    response = client.patch(_update_url(record["id"]), content=body.encode("utf-8"))

    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE}


# ── PATCH /api/assets/tags/mutations/batch ─────────────────────────


def test_批量assign_200_出网体逐键(client: TestClient) -> None:
    _seed_registry(client)
    record_a = _seed_asset(client, "a.md", "hi".encode("utf-8"))
    record_b = _seed_asset(client, "b.md", "hi".encode("utf-8"))

    response = client.patch(
        MUTATE_ASSET_TAGS_URL,
        json={
            "assetIds": [record_a["id"], record_b["id"]],
            "tagId": "keyword:money",
            "operation": "assign",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "updatedAssets": [
            {"id": record_a["id"], "tagIds": ["keyword:money"]},
            {"id": record_b["id"], "tagIds": ["keyword:money"]},
        ],
    }


def test_批量remove_200_无变化也回一条(client: TestClient) -> None:
    _seed_registry(client)
    record = _seed_asset(client, "a.md", "hi".encode("utf-8"))

    response = client.patch(
        MUTATE_ASSET_TAGS_URL,
        json={"assetIds": [record["id"]], "tagId": "keyword:money", "operation": "remove"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "updatedAssets": [{"id": record["id"], "tagIds": []}],
    }


def test_批量DTO_未知键_400(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        MUTATE_ASSET_TAGS_URL,
        json={
            "assetIds": ["asset-a"],
            "tagId": "keyword:money",
            "operation": "assign",
            "extra": 1,
        },
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property extra should not exist",
    }


def test_批量DTO_空assetIds_400(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        MUTATE_ASSET_TAGS_URL,
        json={"assetIds": [], "tagId": "keyword:money", "operation": "assign"},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "assetIds should not be empty",
    }


def test_批量DTO_超500_400(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        MUTATE_ASSET_TAGS_URL,
        json={"assetIds": ["a"] * 501, "tagId": "keyword:money", "operation": "assign"},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "assetIds must contain no more than 500 elements",
    }


def test_批量DTO_operation非法_400(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        MUTATE_ASSET_TAGS_URL,
        json={"assetIds": ["asset-a"], "tagId": "keyword:money", "operation": "toggle"},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "operation must be one of the following values: assign, remove",
    }


def test_批量DTO_tagId空_400(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        MUTATE_ASSET_TAGS_URL,
        json={"assetIds": ["asset-a"], "tagId": "", "operation": "assign"},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "tagId should not be empty",
    }


def test_批量_标签不存在_404_CANVAS_TAG_NOT_FOUND(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        MUTATE_ASSET_TAGS_URL,
        json={"assetIds": ["asset-a"], "tagId": "keyword:ghost", "operation": "assign"},
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": CANVAS_TAG_NOT_FOUND,
        "message": "画布标签不存在：keyword:ghost",
    }


def test_批量_资产不存在_404_ASSET_NOT_FOUND(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        MUTATE_ASSET_TAGS_URL,
        json={"assetIds": ["asset-zzz"], "tagId": "keyword:money", "operation": "assign"},
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": ASSET_NOT_FOUND,
        "message": "Asset not found: asset-zzz",
    }


def test_批量_重复资产_400(client: TestClient) -> None:
    """重复检查在行查找**之后**逐条生效：资产必须存在才到得了这格。"""
    _seed_registry(client)
    record = _seed_asset(client, "a.md", "hi".encode("utf-8"))

    response = client.patch(
        MUTATE_ASSET_TAGS_URL,
        json={
            "assetIds": [record["id"], record["id"]],
            "tagId": "keyword:money",
            "operation": "assign",
        },
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": f"Duplicate asset id: {record['id']}",
    }


def test_批量_body超100KB不足1MB_穿过body闸(client: TestClient) -> None:
    """批量突变挂**专用 1MB 解析器**——(100KB, 1MB] 放行：穿过请求体闸走到业务
    （404 标签不存在），不是 413。

    改坏会怎么红：把批量读取上限换回 100KB 口径 → 本用例拿到 413 当场红。
    """
    _seed_registry(client)
    body = json.dumps(
        {
            # 500 条 × 400 字符 ≈ 200KB：良构 DTO、超 100KB、不足 1MB。
            "assetIds": ["x" * 400] * 500,
            "tagId": "keyword:ghost",
            "operation": "assign",
        }
    )
    assert len(body.encode("utf-8")) > MAX_BODY_BYTES
    assert len(body.encode("utf-8")) < 1024 * 1024

    response = client.patch(MUTATE_ASSET_TAGS_URL, content=body.encode("utf-8"))

    assert response.status_code == 404
    assert response.json() == {
        "code": CANVAS_TAG_NOT_FOUND,
        "message": "画布标签不存在：keyword:ghost",
    }


def test_批量_body超1MB_413(client: TestClient) -> None:
    _seed_registry(client)
    body = json.dumps(
        {"assetIds": ["x" * 2200] * 500, "tagId": "keyword:money", "operation": "assign"}
    )
    assert len(body.encode("utf-8")) > 1024 * 1024

    response = client.patch(MUTATE_ASSET_TAGS_URL, content=body.encode("utf-8"))

    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE}


# ── 落库：写后行与名册都读得到 ─────────────────────────────────────


def test_改完标签_库里那一行与名册都是新的(client: TestClient) -> None:
    """写后看一眼**库里的两半**：行上的 `tagIds` 与名册。

    索引落在 `<ws>/.stardust/index.sqlite`；中文不转义由文本列的
    `json.dumps(..., ensure_ascii=False)` 保证（`src/canvas/vault_store/repo.py`
    的 `_metadata_column_text` 等序列化口各有自己的用例）——这条路由的契约是
    "写完之后两半都读得到"。
    """
    _seed_registry(client)
    record = _seed_asset(client, "a.md", "hi".encode("utf-8"))

    response = client.patch(
        _update_url(record["id"]), json={"tagIds": ["keyword:money"]}
    )
    assert response.status_code == 200

    vault = client.app.state.canvas_service.vault  # type: ignore[attr-defined]
    assert vault.get(record["id"])["metadata"]["tagIds"] == ["keyword:money"]
    assert vault.canvas_tags() is not None
    assert any(tag["id"] == "keyword:money" for tag in vault.canvas_tags()["tags"])


# ── missing 状态机三件（POST /api/assets/:id/{merge-candidate,remove-missing,locate}）──
#
# 判据在 `tests/canvas/test_asset_missing.py`（服务层四支 + 真库）与
# `tests/canvas/test_vault_store_asset_repo.py`（存储口两条）。这一层钉的是**线上看得见的**：
# 201（不是 200/405）、`{ok:true}`、DTO 与解析层那几格、错误体两档（400 服务层消息 / locate 白名单 500）。


def _vault(client: TestClient) -> Any:
    return client.app.state.canvas_service.vault  # type: ignore[attr-defined]


def _seed_missing(client: TestClient, name: str, content: bytes) -> dict[str, Any]:
    """经真实入册路径放一行，再把它翻成 `missing`。"""
    record = _seed_asset(client, name, content)
    assert _vault(client).mark_missing(record["id"], 1_770_000_000_000) is True
    return record


def _outside_path(tmp_path: Path, name: str) -> Path:
    """工作区**外**的一个路径（`_workspace(client) == tmp_path`）。"""
    external_dir = tmp_path.parent / f"{tmp_path.name}-outside"
    external_dir.mkdir(parents=True, exist_ok=True)
    return external_dir / name


# ── POST /api/assets/:id/merge-candidate ───────────────────────────


def test_合并候选_201_候选行没了_missing行接管路径(client: TestClient) -> None:
    """正常：201 `{ok:true}`；候选行整行没了、missing 行接管它的路径。"""
    candidate = _seed_asset(client, "cand.png", b"same")
    missing = _seed_missing(client, "gone.png", b"same")

    response = client.post(_merge_url(missing["id"]), json={"candidateId": candidate["id"]})

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    vault = _vault(client)
    assert vault.get(candidate["id"]) is None
    merged = vault.get(missing["id"])
    assert merged["status"] == "active"
    assert merged["path"] == candidate["path"]


def test_合并候选_候选不在册_400_真句进体(client: TestClient) -> None:
    """服务层的第一句原样进 400 的体。"""
    missing = _seed_missing(client, "gone.png", b"x")

    response = client.post(_merge_url(missing["id"]), json={"candidateId": "ghost"})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "候选资产 ghost 不存在",
    }


def test_合并候选_不是missing态_400(client: TestClient) -> None:
    """missing 那一句**没有** `(got …)`（与候选那一句不同）。"""
    active = _seed_asset(client, "alive.png", b"x")

    response = client.post(_merge_url(active["id"]), json={"candidateId": active["id"]})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": f"asset {active['id']} is not in 'missing' state",
    }


def test_合并候选_DTO各格_400(client: TestClient) -> None:
    """`src/server/routers/asset_tags.py` 的 `MergeCandidateDto`：未知键 / 空串 / 非字符串 / 缺键。"""
    missing = _seed_missing(client, "gone.png", b"x")
    url = _merge_url(missing["id"])

    assert client.post(url, json={"candidateId": "a", "extra": 1}).json() == {
        "code": INVALID_REQUEST,
        "message": "property extra should not exist",
    }
    assert client.post(url, json={"candidateId": ""}).json() == {
        "code": INVALID_REQUEST,
        "message": "candidateId should not be empty",
    }
    assert client.post(url, json={"candidateId": 7}).json() == {
        "code": INVALID_REQUEST,
        "message": "candidateId must be a string",
    }
    assert client.post(url, json={}).json() == {
        "code": INVALID_REQUEST,
        "message": "candidateId should not be empty",
    }
    # 非对象 / 非数组的 body：JSON 解析层的 strict 规则先拒——`[1]` 不走这一格：
    # 数组是合法 JSON，它掉进白名单那条（见下一条用例）。
    for payload in ("null", "5", '"abc"'):
        assert client.post(url, content=payload.encode("utf-8")).json() == {
            "code": INVALID_JSON
        }


def test_合并候选_数组body_whitelist把下标当键(client: TestClient) -> None:
    """非空数组 body → `property 0 should not exist`（白名单把下标当键）。"""
    missing = _seed_missing(client, "gone.png", b"x")

    response = client.post(
        _merge_url(missing["id"]), content=json.dumps([{"candidateId": "a"}]).encode("utf-8")
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property 0 should not exist",
    }


def test_合并候选_body超100KB_413(client: TestClient) -> None:
    """100KB 全局默认上限：这条不在放宽名单里 ⇒ 413。"""
    missing = _seed_missing(client, "gone.png", b"x")
    body = json.dumps({"candidateId": "x" * (101 * 1024)}).encode("utf-8")

    response = client.post(_merge_url(missing["id"]), content=body)

    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE}


# ── POST /api/assets/:id/remove-missing ────────────────────────────


def test_移除死行_201_行从库里消失(client: TestClient) -> None:
    """正常：201 `{ok:true}`，死行没了。"""
    missing = _seed_missing(client, "gone.png", b"x")

    response = client.post(_remove_url(missing["id"]))

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert _vault(client).get(missing["id"]) is None


def test_移除死行_不在册也是201(client: TestClient) -> None:
    """不在册**静默成功**——与"删掉了"同形。"""
    response = client.post(_remove_url("ghost"))

    assert response.status_code == 201
    assert response.json() == {"ok": True}


def test_移除死行_active行_400_那一句带got(client: TestClient) -> None:
    """非 missing 态 → 400，消息**带** `(got active)`（与合并那条第一句不同）。"""
    active = _seed_asset(client, "alive.png", b"x")

    response = client.post(_remove_url(active["id"]))

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": f"asset {active['id']} is not in 'missing' state (got active)",
    }


def test_移除死行_body被丢掉但解析层照跑(client: TestClient) -> None:
    """这条**没有** DTO ⇒ 任何合法 JSON 都放行；但解析层那两步照跑：
    坏 JSON → 400 `INVALID_JSON`、超 100KB → 413（省掉读取这两格会退成 201）。"""
    missing = _seed_missing(client, "gone.png", b"x")

    assert client.post(_remove_url(missing["id"]), json={"whatever": [1, 2]}).status_code == 201

    bad = client.post(_remove_url(missing["id"]), content=b"{not json")
    assert bad.status_code == 400
    assert bad.json() == {"code": INVALID_JSON}

    huge = client.post(_remove_url(missing["id"]), content=b"x" * (100 * 1024 + 1))
    assert huge.status_code == 413
    assert huge.json() == {"code": PAYLOAD_TOO_LARGE}


# ── POST /api/assets/:id/locate ────────────────────────────────────


def test_定位_201_同一行改绑(client: TestClient) -> None:
    """正常（区内相对路径）：201、`id` 不变、行回 active。"""
    missing = _seed_missing(client, "gone.png", b"x")
    (_workspace(client) / "moved.png").write_bytes(b"x")

    response = client.post(_locate_url(missing["id"]), json={"newPath": "moved.png"})

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    row = _vault(client).get(missing["id"])
    assert row["id"] == missing["id"]
    assert row["status"] == "active"
    assert row["path"] == "moved.png"


def test_定位_穿越_400(client: TestClient) -> None:
    """穿越拒绝的消息原样进体。"""
    missing = _seed_missing(client, "gone.png", b"x")

    response = client.post(_locate_url(missing["id"]), json={"newPath": "../outside.png"})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "manual_locate：检测到路径越界，已拒绝：../outside.png",
    }


def test_定位_目标不存在_400_带机器名(client: TestClient) -> None:
    """`stat` 失败 ⇒ **400**（`ENOENT` 不在 500 白名单里），消息里有机器名。"""
    missing = _seed_missing(client, "gone.png", b"x")

    response = client.post(_locate_url(missing["id"]), json={"newPath": "nowhere.png"})

    assert response.status_code == 400
    payload = response.json()
    assert payload["code"] == INVALID_REQUEST
    assert payload["message"].startswith("manual_locate: cannot stat ")
    assert "ENOENT" in payload["message"]


def test_定位_区外源读不动_500_白名单(client: TestClient, tmp_path: Path) -> None:
    """★ 白名单那一档：消息里有 `EACCES` ⇒ **500**，且**服务层消息原样进体**。

    造法：区外的"源"是一个**目录** ⇒ 拷入时 `open(source, "rb")` 抛 `PermissionError`
    （`EACCES`）。
    ★ 这一格靠**双保险**：拷入失败那条消息里机器名写了**两遍**（括号一次 `({error_code})`、
    `err.message` 开头再一次）——只摘一处它**仍是 500**，
    **两处一起摘**才掉回 400、让本条红。
    ⚠️ 造法是 **Windows 形状**：Linux 上同一句抛的是 `IsADirectoryError(EISDIR)`，而 `EISDIR`
    不在白名单里 ⇒ 换平台本条会红（本仓只在 Windows 跑，记一笔，不算问题）。
    """
    missing = _seed_missing(client, "gone.png", b"x")
    source = _outside_path(tmp_path, "outside_dir")
    source.mkdir(exist_ok=True)

    response = client.post(_locate_url(missing["id"]), json={"newPath": str(source)})

    assert response.status_code == 500
    payload = response.json()
    assert payload["code"] == INTERNAL_ERROR
    assert payload["message"].startswith("locate_external：复制失败：")
    assert "EACCES" in payload["message"] or "EPERM" in payload["message"]


def test_定位_DTO各格_400(client: TestClient) -> None:
    """`src/server/routers/asset_tags.py` 的 `LocateMissingDto`：与合并那个 DTO 同形、键名不同。"""
    missing = _seed_missing(client, "gone.png", b"x")
    url = _locate_url(missing["id"])

    assert client.post(url, json={"newPath": "a.png", "extra": 1}).json() == {
        "code": INVALID_REQUEST,
        "message": "property extra should not exist",
    }
    assert client.post(url, json={"newPath": ""}).json() == {
        "code": INVALID_REQUEST,
        "message": "newPath should not be empty",
    }
    assert client.post(url, json={"newPath": 7}).json() == {
        "code": INVALID_REQUEST,
        "message": "newPath must be a string",
    }
