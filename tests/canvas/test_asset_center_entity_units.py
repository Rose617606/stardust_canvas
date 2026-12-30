"""M6-b 实体面单元测试（不依赖 node——这些是行为契约的独立证人；与端到端
验证互补）。

每条断言在 docstring 里写「改坏了它会怎么红」；一次性演示脚本（不入本仓）
对每个模块当场做了一次那个改坏（红→恢复→绿，输出贴在改坏记录里）。
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_center import error_envelope, helpers, repo
from canvas.asset_center.attachment_validator import (
    ATTACHMENT_KINDS,
    ENTITY_TYPES,
    extension_of,
    kind_for_filename,
    validate_attachment_count,
    validate_attachment_format,
)
from canvas.asset_center.bundle import AssetCenterBundleOps
from canvas.asset_center.error_envelope import (
    BadRequestError,
    NotFoundError,
    build_asset_center_error_body,
)
from canvas.asset_center.service import AssetCenter
from canvas.asset_center.upload_service import AssetCenterUpload
from canvas.group_execution import ServiceUnavailableError


@pytest.fixture()
def store(tmp_path: Path) -> Any:
    from canvas.asset_center.store import SqliteStore

    store = SqliteStore(str(tmp_path / "root" / "meta" / "asset-center.sqlite"))
    yield store
    store.close()


@pytest.fixture()
def bundle_service(tmp_path: Path, monkeypatch: Any) -> AssetCenterBundleOps:
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    return AssetCenterBundleOps()


def _entity(store: Any, **overrides: Any) -> dict[str, Any]:
    input_: dict[str, Any] = {"type": "custom", "name": "unit"}
    input_.update(overrides)
    return repo.EntityRepo(store.db).create(input_)


# ── repo ──────────────────────────────────────────────────────


def test_uuid_v7_format() -> None:
    """改坏：把 `_uuid_v7` 换成 uuid4 → `version == 7` 红（实体 id 规格是 UUIDv7）。"""
    parsed = uuid.UUID(repo._uuid_v7())
    assert parsed.version == 7


def test_create_commits_across_connections(tmp_path: Path) -> None:
    """改坏：`_run` 里删掉 commit → 第二个连接看不到行，红（跨连接可见性靠提交）。"""
    from canvas.asset_center.store import SqliteStore

    db_path = str(tmp_path / "root" / "meta" / "asset-center.sqlite")
    first = SqliteStore(db_path)
    repo.EntityRepo(first.db).create({"type": "custom", "name": "x"})
    first.close()
    second = SqliteStore(db_path)
    try:
        assert repo.EntityRepo(second.db).count() == 1
    finally:
        second.close()


def test_increment_use_count_missing_raises(store: Any) -> None:
    """改坏：把 0 行更新的抛错删掉 → 断言红（静默吞掉会让 UI 计数漂移）。"""
    with pytest.raises(ValueError, match="incrementUseCount：实体 ghost 不存在或已被删除"):
        repo.EntityRepo(store.db).increment_use_count("ghost")


def test_update_empty_patch_leaves_updated_at(store: Any) -> None:
    """改坏：空 patch 早退删掉 → updated_at 被 bump，断言红（空 patch 必须早退）。"""
    entity = _entity(store)
    repo.EntityRepo(store.db).update(entity["id"], {})
    after = repo.EntityRepo(store.db).get(entity["id"])
    assert after["updatedAt"] == entity["updatedAt"]


def test_row_to_entity_key_order(store: Any) -> None:
    """改坏：row_to_entity 里任一键换位 → 键序断言红（出网 JSON 键序是契约）。"""
    entity = _entity(store)
    assert list(entity.keys()) == [
        "id",
        "type",
        "name",
        "description",
        "schema",
        "metadata",
        "useCount",
        "createdAt",
        "updatedAt",
        "deletedAt",
        "recycledAt",
    ]


def test_row_to_entity_summary_key_order(store: Any) -> None:
    """改坏：summary 任一键换位 → 键序断言红（**列表端点唯一出网投影**的键序
    是契约——复核点名：此处原本无钉，键序换位时 81 条全绿而出网
    字节已变）。裸格 6 键（无 q 分支）+ 附件格 8 键（thumbnailUrl/primary 追尾）
    + 封面格 7 键（coverUrl 追尾）。"""
    ent_repo = repo.EntityRepo(store.db)
    att_repo = repo.EntityAttachmentRepo(store.db)
    _entity(store, type="prop", name="bare-prop")
    (bare,) = ent_repo.list({"type": "prop"})
    assert list(bare.keys()) == [
        "id",
        "name",
        "type",
        "description",
        "updatedAt",
        "useCount",
    ]
    full_entity = _entity(store, name="full-summary")
    att_repo.create(
        {
            "entityId": full_entity["id"],
            "kind": "image",
            "blobPath": "attachments/a1.png",
            "originalFilename": "a.png",
            "byteSize": 1,
            "ord": 0,
        }
    )
    (full,) = ent_repo.list({"q": "full-summary"})
    assert list(full.keys()) == [
        "id",
        "name",
        "type",
        "description",
        "updatedAt",
        "useCount",
        "thumbnailUrl",
        "primaryAttachmentKind",
    ]
    _entity(store, name="cover-summary", metadata={"coverBlobPath": "attachments/c.png"})
    (cover,) = ent_repo.list({"q": "cover-summary"})
    assert list(cover.keys()) == [
        "id",
        "name",
        "type",
        "description",
        "updatedAt",
        "useCount",
        "coverUrl",
    ]


def test_row_to_entity_summary_projection(store: Any) -> None:
    """改坏：cover/thumbnail/primaryKind 三个条件键的判据换成 `is not None` →
    NULL 时多出键，红（JS 是 truthy 判据）。"""
    ent_repo = repo.EntityRepo(store.db)
    att_repo = repo.EntityAttachmentRepo(store.db)
    entity = _entity(
        store, metadata={"coverBlobPath": "attachments/cover 1.png"}
    )
    att_repo.create(
        {
            "id": "a1",
            "entityId": entity["id"],
            "kind": "image",
            "blobPath": "attachments/a1.png",
            "originalFilename": "a.png",
            "byteSize": 1,
            "ord": 0,
        }
    )
    (summary,) = ent_repo.list({"limit": 5})
    assert summary["coverUrl"] == (
        f"/api/asset-center/entities/{entity['id']}/cover?v=attachments%2Fcover%201.png"
    )
    assert summary["thumbnailUrl"] == "/api/asset-center/attachments/a1/blob"
    assert summary["primaryAttachmentKind"] == "image"


def test_parse_json_object2_non_object_and_log(store: Any, caplog: Any) -> None:
    """改坏：解析失败分支吞掉日志 → caplog 断言红（失败日志必须带固定前缀与 value）。"""
    assert repo.parse_json_object2("[]") == {}
    assert repo.parse_json_object2("null") == {}
    assert repo.parse_json_object2(5) == {}
    assert repo.parse_json_object2("{not json") == {}
    assert '[asset-center.repo] parseJsonObject failed: ' in caplog.text
    assert 'value="{not json"' in caplog.text


def test_attachment_meta_caption_migration(store: Any) -> None:
    """改坏：user_desc 已存在时仍被 caption 覆盖 → 断言红（user_desc 只在缺失时填空）。"""
    att_repo = repo.EntityAttachmentRepo(store.db)
    entity = _entity(store)
    legacy = att_repo.create(
        {
            "entityId": entity["id"],
            "kind": "image",
            "blobPath": "attachments/x.png",
            "originalFilename": "x.png",
            "byteSize": 1,
            "meta": {"caption": "legacy text", "tags": ["t"]},
        }
    )
    assert legacy["meta"] == {"user_desc": "legacy text", "tags": ["t"]}
    kept = att_repo.create(
        {
            "entityId": entity["id"],
            "kind": "image",
            "blobPath": "attachments/y.png",
            "originalFilename": "y.png",
            "byteSize": 1,
            "meta": {"caption": "new", "user_desc": "keep"},
        }
    )
    assert kept["meta"]["user_desc"] == "keep"


def test_cascade_delete_attachments(store: Any) -> None:
    """改坏：store 里删掉 `foreign_keys = ON` → 级联失效，断言红（schema 的
    ON DELETE CASCADE 靠它生效）。"""
    entity = _entity(store)
    repo.EntityAttachmentRepo(store.db).create(
        {
            "entityId": entity["id"],
            "kind": "text",
            "blobPath": "attachments/a.txt",
            "originalFilename": "a.txt",
            "byteSize": 1,
        }
    )
    store.db.execute("DELETE FROM entities WHERE id = ?", (entity["id"],))
    store.db.commit()
    assert repo.EntityAttachmentRepo(store.db).list_by_entity(entity["id"]) == []


def test_sug_approve_double_noop(store: Any) -> None:
    """改坏：approve 的 `AND status = 'pending'` 删掉 → 双采纳重盖 resolvedAt，红。"""
    entity = _entity(store)
    sug_repo = repo.EntitySuggestionRepo(store.db)
    suggestion = sug_repo.create(
        {"suggested": {"type": "custom", "name": "idea"}, "source": "chat"}
    )
    sug_repo.approve(suggestion["id"], entity["id"])
    first = sug_repo.get(suggestion["id"])
    sug_repo.approve(suggestion["id"], entity["id"])
    second = sug_repo.get(suggestion["id"])
    assert first["resolvedAt"] == second["resolvedAt"]
    assert second["status"] == "approved"


def test_is_suggested_entity_null_schema_rejected() -> None:
    """改坏：is_optional_record 把 null 当缺席 → 断言红（JS 只认 undefined 缺席，
    schema 为 null 时必须判 False）。"""
    assert repo.is_suggested_entity({"type": "custom", "name": "x"}) is True
    assert repo.is_suggested_entity({"type": "custom", "name": "x", "schema": None}) is False
    assert (
        repo.is_suggested_entity(
            {
                "type": "custom",
                "name": "x",
                "attachmentRefs": [
                    {"blobPath": "b.png", "kind": "document", "originalFilename": "b.png"}
                ],
            }
        )
        is False
    )


# ── 校验器 / 小工具 ────────────────────────────────────────────


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("a.PNG", "png"),
        ("noext", ""),
        ("a.b.c", "c"),
        (".hidden", ""),
        ("trail.", ""),
    ],
)
def test_extension_of_cases(filename: str, expected: str) -> None:
    """改坏：`_js_extname` 换回 pathlib.Path.suffix → trail. 那格答案不同，红。"""
    assert extension_of(filename) == expected


def test_kind_for_filename_unknown_is_none() -> None:
    """改坏：kind_for_filename 把未知扩展映射到 text → 断言红（未知必须 None，
    上传面靠它拒绝）。"""
    assert kind_for_filename("a.unknownext") is None
    assert kind_for_filename("a.pdf") == "document"


def test_validate_attachment_format_unknown_kind_raises() -> None:
    """改坏：`_allowed` 换成 `.get(kind, [])` 兜底 → 断言红（未知 kind 必须抛 TypeError，
    DTO 白名单挡在路由之外）。"""
    with pytest.raises(TypeError):
        validate_attachment_format("bogus", "x.png")


def test_validate_attachment_count_always_ok() -> None:
    """改坏：照注释"补上" custom<=12 上限 → 断言红（max 恒为 Infinity，不设上限）。"""
    assert validate_attachment_count("custom", 999, 999) == {"ok": True}


def test_attachment_kinds_are_five() -> None:
    """改坏：ATTACHMENT_KINDS 少了 document → 断言红（schema CHECK 是 5 类）。"""
    assert ATTACHMENT_KINDS == ["image", "video", "audio", "text", "document"]
    assert ENTITY_TYPES == ["character", "scene", "style_pack", "prop", "custom"]


def test_content_type_specials() -> None:
    """改坏：MIME_TYPES_V3 里删 heic 或 jsonl 特判 → 断言红（表来自 mime-types@3.0.2
    真实执行路径 + jsonl 特判在查表前）。"""
    assert helpers.content_type_for_filename("a.jsonl") == "application/x-ndjson; charset=utf-8"
    assert helpers.content_type_for_filename("a.heic") == "image/heic"
    assert helpers.content_type_for_filename("a.unknownext") == "application/octet-stream"
    assert helpers.content_type_for_filename("noext") == "application/octet-stream"


def test_parse_attachment_id_from_blob_path() -> None:
    """改坏：basename 换 os.path（平台相关）→ 多段名那格答案可能漂，红。"""
    assert helpers.parse_attachment_id_from_blob_path("attachments/x.y.z.png") == "x.y.z"
    assert helpers.parse_attachment_id_from_blob_path("attachments/noext") == "noext"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("C:\\abs\\x.png", True),
        ("/abs/x.png", True),
        ("c:/x.png", True),
        ("relative/x.png", False),
        ("", False),
    ],
)
def test_js_is_absolute_win32(path: str, expected: bool) -> None:
    """改坏：换成 ntpath.isabs → '/abs/x.png' 判 False，红（JS win32 前导斜杠也算
    绝对）。"""
    assert helpers.js_is_absolute_win32(path) is expected


def test_js_path_resolve_drive_relative_segment(tmp_path: Path) -> None:
    """改坏：js_path_resolve 换 abspath → 中段 `C:` 行为漂，红（escape 判据：
    中段驱动器段是普通目录名——注意 Python 的 normpath 对「分三段 join」
    的中间产物另有处理，这里只钉最终字符串的字面尾段）。"""
    resolved = helpers.js_path_resolve(str(tmp_path), "attachments/C:/evil.png")
    assert resolved.endswith("\\attachments\\C:\\evil.png")
    assert resolved.startswith(os.path.normpath(str(tmp_path)))


# ── 错误信封 ──────────────────────────────────────────────────


def test_envelope_object_code_message() -> None:
    """改坏：信封少 httpStatus 键 → 断言红（三键是 asset-center 自带形状）。"""
    body = build_asset_center_error_body(
        NotFoundError({"code": "entity_not_found", "message": "Entity not found: x"})
    )
    assert body == {
        "code": "entity_not_found",
        "message": "Entity not found: x",
        "httpStatus": 404,
    }


def test_envelope_extra_fields_flatten() -> None:
    """改坏：额外字段平铺删掉 → 断言红（扁平字段保留、statusCode 剔除）。"""
    body = build_asset_center_error_body(
        BadRequestError(
            {"code": "x", "message": "m", "revision": 3, "statusCode": 400}
        )
    )
    assert body == {"code": "x", "message": "m", "httpStatus": 400, "revision": 3}


def test_envelope_array_message_join() -> None:
    """改坏：拼接换成 join(",") → 断言红（消息用 '; ' 拼接且只留字符串项）。"""
    body = build_asset_center_error_body(
        BadRequestError({"message": ["a", "b", 5, "c"]})
    )
    assert body == {"code": "invalid_request", "message": "a; b; c", "httpStatus": 400}


def test_envelope_non_http_500() -> None:
    """改坏：500 分支改成裸抛 → 断言红（filter 恒 500 internal_error）。"""
    body = build_asset_center_error_body(ValueError("boom"))
    assert body == {"code": "internal_error", "message": "内部错误", "httpStatus": 500}


def test_envelope_service_unavailable_503() -> None:
    """改坏：build_asset_center_error_body 里删 ServiceUnavailableError 分支 →
    bundle 的 503 走成 500，红。"""
    body = build_asset_center_error_body(
        ServiceUnavailableError(
            {"code": "asset_center_unavailable", "message": "ASSET_CENTER_UNAVAILABLE"}
        )
    )
    assert body == {
        "code": "asset_center_unavailable",
        "message": "ASSET_CENTER_UNAVAILABLE",
        "httpStatus": 503,
    }


# ── 服务层 ────────────────────────────────────────────────────


def test_create_entity_atomic_on_bad_attachment(bundle_service: Any, tmp_path: Path) -> None:
    """改坏：create_entity 的事务助手删掉 → 失败后残留半截行，断言红（建实体与
    写附件必须同一事务）。"""
    root = tmp_path / "root"
    (root / "attachments").mkdir(parents=True, exist_ok=True)
    (root / "attachments" / "ok.png").write_text("x", encoding="utf-8")
    service = AssetCenter(bundle_service)
    with pytest.raises(error_envelope.BadRequestError) as caught:
        service.create_entity(
            {
                "type": "custom",
                "name": "x",
                "attachments": [
                    {"blobPath": "attachments/ok.png", "kind": "image", "originalFilename": "ok.png", "byteSize": 1},
                    {"blobPath": "attachments/ghost.png", "kind": "image", "originalFilename": "ghost.png", "byteSize": 1},
                ],
            }
        )
    assert caught.value.get_response()["code"] == "attachment_file_missing"
    assert service.list_entities({}) == []


def test_update_entity_type_change_clears_schema(bundle_service: Any) -> None:
    """改坏：type 变更清 schema 的分支删掉 → schema 残留，断言红（type 变更必须清空 schema）。"""
    service = AssetCenter(bundle_service)
    entity = service.create_entity(
        {"type": "character", "name": "old", "schema": {"front": 1}}
    )
    updated = service.update_entity(entity["id"], {"type": "scene"})
    assert updated["type"] == "scene"
    assert updated["schema"] == {}


def test_update_entity_attachments_empty_clears(bundle_service: Any) -> None:
    """改坏：`attachments: []` 的清空语义删掉（当缺席）→ 断言红（空列表是蓄意清空，不是缺席）。"""
    service = AssetCenter(bundle_service)
    entity = service.create_entity({"type": "custom", "name": "x"})
    bundle = bundle_service.get_bundle(require_write=False)
    bundle.att_repo.create(
        {
            "entityId": entity["id"],
            "kind": "text",
            "blobPath": "attachments/a.txt",
            "originalFilename": "a.txt",
            "byteSize": 1,
        }
    )
    updated = service.update_entity(entity["id"], {"attachments": []})
    assert bundle.att_repo.list_by_entity(updated["id"]) == []


def test_get_entity_no_db_404(bundle_service: Any) -> None:
    """改坏：无库分支回空 dict 而不是 404 → 断言红（无库必须抛 entity_not_found）。"""
    service = AssetCenter(bundle_service)
    with pytest.raises(NotFoundError) as caught:
        service.get_entity("whatever")
    assert caught.value.get_response()["code"] == "entity_not_found"


def test_list_entities_no_db_empty(bundle_service: Any) -> None:
    """改坏：读端点对无库回 404 → 断言红（回空集合是契约，library-status 才分类）。"""
    assert AssetCenter(bundle_service).list_entities({}) == []


@pytest.mark.parametrize(
    "blob_path",
    ["", "C:\\abs\\x.png", "/abs/x.png", "other/x.png", "attachments/a\0b.png", "attachments/../x.png", 5],
)
def test_resolve_blob_path_rejections(bundle_service: Any, blob_path: Any) -> None:
    """改坏：resolve_blob_path 的任一形状判据删掉 → 对应格回放行，红。"""
    bundle = bundle_service.get_bundle(require_write=True)
    with pytest.raises(BadRequestError) as caught:
        AssetCenter(bundle_service).resolve_blob_path(bundle, blob_path)
    assert caught.value.get_response()["code"] == "blob_path_invalid"


# ── 上传服务 ──────────────────────────────────────────────────


def _upload_service(bundle_service: Any) -> AssetCenterUpload:
    return AssetCenterUpload(
        bundle_service, AssetCenter(bundle_service)
    )


def test_create_from_paths_happy(tmp_path: Path, bundle_service: Any) -> None:
    """改坏：拷贝用 shutil.copy（带元数据）换成 copyfile → 行为等价但方向错——
    判死点：blob 内容与源文件一致 + 行数 + ord 序列。"""
    source = tmp_path / "src" / "a.png"
    source.parent.mkdir(parents=True)
    source.write_text("PNG-BYTES", encoding="utf-8")
    service = _upload_service(bundle_service)
    entity = service.create_entity_from_paths(
        {"type": "custom", "name": "from disk", "files": [{"absolutePath": str(source)}]}
    )
    bundle = bundle_service.get_bundle(require_write=False)
    attachments = bundle.att_repo.list_by_entity(entity["id"])
    assert len(attachments) == 1
    assert attachments[0]["originalFilename"] == "a.png"
    assert attachments[0]["ord"] == 0
    assert attachments[0]["kind"] == "image"
    blob_file = tmp_path / "root" / attachments[0]["blobPath"]
    assert blob_file.read_text(encoding="utf-8") == "PNG-BYTES"


def test_create_from_paths_inside_vault_rejected(tmp_path: Path, bundle_service: Any) -> None:
    """改坏：vault 内源路径判据删掉 → 断言红（自引用拷贝会无限复制，必须拒绝）。"""
    root = tmp_path / "root"
    (root / "entities").mkdir(parents=True, exist_ok=True)
    sneaky = root / "entities" / "sneaky.png"
    sneaky.write_text("S", encoding="utf-8")
    with pytest.raises(BadRequestError) as caught:
        _upload_service(bundle_service).create_entity_from_paths(
            {"type": "custom", "name": "x", "files": [{"absolutePath": str(sneaky)}]}
        )
    assert "inside the asset-center vault" in str(caught.value)


def test_create_from_paths_file_too_large(monkeypatch: Any, tmp_path: Path, bundle_service: Any) -> None:
    """改坏：FILE_SIZE_CAP_BYTES 的校验删掉 → 断言红（200MB 上限 + toFixed(1) 文案）。"""
    from canvas.asset_center import upload_service as upload_module

    monkeypatch.setattr(upload_module, "FILE_SIZE_CAP_BYTES", 10)
    source = tmp_path / "big.png"
    source.write_bytes(b"x" * 11)
    with pytest.raises(BadRequestError) as caught:
        _upload_service(bundle_service).create_entity_from_paths(
            {"type": "custom", "name": "x", "files": [{"absolutePath": str(source)}]}
        )
    assert caught.value.get_response()["code"] == "file_too_large"
    # cap 文案里的 200 来自导入时算定的 `_FILE_SIZE_CAP_MB`（`FILE_SIZE_CAP_BYTES / 1024 / 1024`），
    # 不随测试里的字节上限 monkeypatch 变
    assert caught.value.get_response()["message"].endswith("MB（上限 200MB）")


def test_create_from_paths_cleanup_on_rollback(tmp_path: Path, bundle_service: Any) -> None:
    """改坏：事务失败后的 cleanup_copied_blobs 删掉 → 孤儿 blob 残留，断言红
    （事务回滚与已拷贝 blob 清理两段）。"""
    source = tmp_path / "src" / "a.png"
    source.parent.mkdir(parents=True)
    source.write_text("P", encoding="utf-8")
    with pytest.raises(Exception):  # CHECK 约束（type 非法）→ 事务回滚 + 清理
        _upload_service(bundle_service).create_entity_from_paths(
            {"type": "bogus", "name": "x", "files": [{"absolutePath": str(source)}]}
        )
    attachments_dir = tmp_path / "root" / "attachments"
    assert not attachments_dir.exists() or list(attachments_dir.iterdir()) == []


def test_create_from_paths_vault_enrichment_failure_warns(
    tmp_path: Path, bundle_service: Any, caplog: Any
) -> None:
    """改坏：vault 查询异常不吞 → 断言红（best-effort：失败只 warn）。"""
    source = tmp_path / "ws" / "a.png"
    source.parent.mkdir(parents=True)
    source.write_text("P", encoding="utf-8")

    class _BrokenAssets:
        def get_by_path(self, rel_path: str) -> Any:
            raise RuntimeError("vault down")

    service = AssetCenterUpload(
        bundle_service, AssetCenter(bundle_service), assets=_BrokenAssets()
    )
    entity = service.create_entity_from_paths(
        {
            "type": "custom",
            "name": "x",
            "workspaceRootForVault": str(tmp_path / "ws"),
            "files": [{"absolutePath": str(source)}],
        }
    )
    assert entity["id"]
    assert "vault lookup failed" in caplog.text


# ── 附件 blob 回收（D-03/D-12）─────────────────────────────────────────


def _write_blob(bundle: Any, name: str) -> str:
    """在资产中心根下造一个真 blob，回工作区相对路径。"""
    relative = f"attachments/{name}"
    absolute = Path(bundle.root_path) / relative
    absolute.parent.mkdir(parents=True, exist_ok=True)
    absolute.write_bytes(b"payload")
    return relative


def _attachment_row(blob_path: str, filename: str, kind: str = "text") -> dict[str, Any]:
    return {
        "kind": kind,
        "blobPath": blob_path,
        "originalFilename": filename,
        "byteSize": 7,
    }


def test_update_entity_移除附件_移除的blob被回收(bundle_service: Any) -> None:
    """改坏：不回收 → 移除后文件仍在盘上（D-03），断言红。"""
    service = AssetCenter(bundle_service)
    entity = service.create_entity({"type": "custom", "name": "x"})
    bundle = bundle_service.get_bundle(require_write=False)
    kept = _write_blob(bundle, "kept.txt")
    removed = _write_blob(bundle, "removed.txt")
    bundle.att_repo.create({"entityId": entity["id"], **_attachment_row(kept, "kept.txt")})
    bundle.att_repo.create(
        {"entityId": entity["id"], **_attachment_row(removed, "removed.txt")}
    )

    service.update_entity(
        entity["id"], {"attachments": [_attachment_row(kept, "kept.txt")]}
    )

    root = Path(bundle.root_path)
    assert (root / kept).exists(), "保留的附件不许动"
    assert not (root / removed).exists(), "移除的 blob 必须被回收"


def test_update_entity_移除的blob仍被其他行引用_不回收(bundle_service: Any) -> None:
    """改坏：不看引用就删 → 别处还挂着的文件被删掉，断言红。

    Why 引用行必须落在**另一个实体**：回收按 blobPath 求差集。若同一实体还留着
    一行同路径，该路径根本不在差集里，全表守卫永远不会被走到（历史版本就是这样
    假绿的）。只有被更新实体把该路径整条移除、而全表另有一行仍引用它，
    `list_all_blob_paths()` 的守卫才是唯一保住文件的东西。
    """
    service = AssetCenter(bundle_service)
    owner = service.create_entity({"type": "custom", "name": "owner"})
    other = service.create_entity({"type": "custom", "name": "other"})
    bundle = bundle_service.get_bundle(require_write=False)
    shared = _write_blob(bundle, "shared.txt")
    # 同一 blobPath 两行，分属两个实体（直接插、自定义 id；正常链路 id 从文件名反解、1:1）
    bundle.att_repo.create(
        {"id": "owner-row", "entityId": owner["id"], **_attachment_row(shared, "shared.txt")}
    )
    bundle.att_repo.create(
        {"id": "other-row", "entityId": other["id"], **_attachment_row(shared, "shared.txt")}
    )

    service.update_entity(owner["id"], {"attachments": []})

    assert (Path(bundle.root_path) / shared).exists(), "仍被其他实体引用的 blob 不许删"


def test_update_entity_移除封面附件_封面字段被清且取封面回无封面(
    bundle_service: Any,
) -> None:
    """P-118 契约：封面附件被移除时，封面字段必须同步清掉。

    改坏（当前实现）：只删附件行、metadata 保持不动 → 文件被回收后
    `coverBlobPath` 仍指着它，取封面回 `attachment_file_missing`（悬空引用）。
    """
    service = AssetCenter(bundle_service)
    entity = service.create_entity({"type": "custom", "name": "x"})
    bundle = bundle_service.get_bundle(require_write=False)
    cover = _write_blob(bundle, "cover.png")
    service.update_entity(
        entity["id"], {"metadata": {"note": "keep", "coverBlobPath": cover}}
    )
    bundle.att_repo.create(
        {"entityId": entity["id"], **_attachment_row(cover, "cover.png", kind="image")}
    )

    service.update_entity(entity["id"], {"attachments": []})

    refreshed = bundle.ent_repo.get(entity["id"])
    assert refreshed is not None
    assert refreshed["metadata"].get("coverBlobPath") is None, "封面字段必须被清"
    assert refreshed["metadata"].get("note") == "keep", "其它 metadata 键不许被一起清掉"
    with pytest.raises(NotFoundError) as excinfo:
        service.get_entity_cover_blob(entity["id"])
    assert excinfo.value.response["code"] == "attachment_not_found", (
        "清掉封面字段后应回「无封面」，不是 attachment_file_missing"
    )


def test_update_entity_移除封面附件_仍被其他行引用_文件不回收且封面字段清(
    bundle_service: Any,
) -> None:
    """P-118 与 D-12 的交叉格：封面字段要清，但文件仍被别人引用时不许回收。"""
    service = AssetCenter(bundle_service)
    owner = service.create_entity({"type": "custom", "name": "owner"})
    other = service.create_entity({"type": "custom", "name": "other"})
    bundle = bundle_service.get_bundle(require_write=False)
    shared = _write_blob(bundle, "shared-cover.png")
    service.update_entity(owner["id"], {"metadata": {"coverBlobPath": shared}})
    bundle.att_repo.create(
        {
            "id": "owner-cover-row",
            "entityId": owner["id"],
            **_attachment_row(shared, "shared-cover.png", kind="image"),
        }
    )
    bundle.att_repo.create(
        {
            "id": "other-cover-row",
            "entityId": other["id"],
            **_attachment_row(shared, "shared-cover.png", kind="image"),
        }
    )

    service.update_entity(owner["id"], {"attachments": []})

    refreshed = bundle.ent_repo.get(owner["id"])
    assert refreshed is not None
    assert refreshed["metadata"].get("coverBlobPath") is None, "封面字段必须被清"
    assert (Path(bundle.root_path) / shared).exists(), "仍被其他实体引用的文件不许回收"


def test_update_entity_仅封面字段引用的blob_移除别家附件_不回收(
    bundle_service: Any,
) -> None:
    """P-118①：封面字段独立于附件行时，也必须算“仍被引用”。

    Why 单列：`list_all_blob_paths` 若只查附件表，这种“A 只设了封面、没有附件行；
    B 的附件行指向同一 blob”的形态会把文件当孤儿回收，A 的封面随即 404。
    """
    service = AssetCenter(bundle_service)
    cover_owner = service.create_entity({"type": "custom", "name": "cover-owner"})
    attachment_owner = service.create_entity({"type": "custom", "name": "attachment-owner"})
    bundle = bundle_service.get_bundle(require_write=False)
    shared = _write_blob(bundle, "metadata-only-cover.png")
    service.update_entity(cover_owner["id"], {"metadata": {"coverBlobPath": shared}})
    # cover_owner 没有附件行；只有另一个实体的附件行指向同一 blob。
    bundle.att_repo.create(
        {"entityId": attachment_owner["id"], **_attachment_row(shared, "shared.png", kind="image")}
    )

    service.update_entity(attachment_owner["id"], {"attachments": []})

    assert (Path(bundle.root_path) / shared).exists(), (
        "仅被 metadata.coverBlobPath 引用的文件不许被附件回收删掉"
    )


def test_update_entity_回收失败_不影响patch成功(
    bundle_service: Any, monkeypatch: Any
) -> None:
    """改坏：回收抛错就往上抛 → PATCH 从成功变失败，断言红。"""
    import canvas.asset_center.service as service_module

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise OSError("locked")

    monkeypatch.setattr(service_module, "_rm", _boom)
    service = AssetCenter(bundle_service)
    entity = service.create_entity({"type": "custom", "name": "x"})
    bundle = bundle_service.get_bundle(require_write=False)
    removed = _write_blob(bundle, "locked.txt")
    bundle.att_repo.create(
        {"entityId": entity["id"], **_attachment_row(removed, "locked.txt")}
    )

    updated = service.update_entity(entity["id"], {"attachments": []})

    assert updated["id"] == entity["id"]
