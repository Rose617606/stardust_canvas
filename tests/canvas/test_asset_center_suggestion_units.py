"""M6-e 建议草稿区单元测试（正常 + 边界 + 异常）。

每条断言在 docstring 里写「改坏了它会怎么红」——M6-b/d 各测试同此写法。

覆盖：建议服务四方法（创建「先插后读」、列读无库空集合、approve 事务原子性/
type 锁死/metadata 无回落/盘上 stat、reject 幂等）+ 两个新 DTO 的消息文案与
顺序。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from canvas.asset_center import dto_validation, repo
from canvas.asset_center.bundle import AssetCenterBundleOps
from canvas.asset_center.error_envelope import BadRequestError, NotFoundError
from canvas.asset_center.service import AssetCenter
from canvas.asset_center.suggestion_service import AssetCenterSuggestion


@pytest.fixture()
def bundle_service(tmp_path: Path, monkeypatch: Any) -> AssetCenterBundleOps:
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    return AssetCenterBundleOps()


def _service(bundle_service: AssetCenterBundleOps) -> AssetCenterSuggestion:
    return AssetCenterSuggestion(
        bundle_service, AssetCenter(bundle_service)
    )


def _seed_suggestions(bundle_service: AssetCenterBundleOps, rows: list[dict[str, Any]]) -> Any:
    bundle = bundle_service.get_bundle(require_write=True)
    for row in rows:
        bundle.store.db.execute(
            "INSERT INTO entity_suggestions (id, suggested_json, source, "
            "source_chat_id, source_agent_call_id, status, created_at, "
            "resolved_at, resolved_entity_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                row["suggestedJson"],
                row["source"],
                row.get("sourceChatId"),
                row.get("sourceAgentCallId"),
                row["status"],
                row.get("createdAt", 1000),
                row.get("resolvedAt"),
                row.get("resolvedEntityId"),
            ),
        )
    bundle.store.db.commit()
    return bundle


def _suggested(entity: dict[str, Any]) -> str:
    import json

    return json.dumps(entity, ensure_ascii=False, separators=(",", ":"))


def _write_blob(root: Path, relative: str, content: str = "BLOB-X") -> None:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


# ── create_suggestion ──────────────────────────────────────────


def test_create_suggestion_happy(bundle_service: AssetCenterBundleOps) -> None:
    """改坏：repo 里 INSERT 的 'pending' 字面量改成别的状态 → 出网 status 断言红
    （创建恒 pending：`EntitySuggestionRepo.create` 写入）。"""
    created = _service(bundle_service).create_suggestion(
        {"suggested": {"type": "custom", "name": "Alpha"}, "source": "chat"}
    )
    assert created["status"] == "pending"
    assert created["source"] == "chat"
    assert created["suggested"] == {"type": "custom", "name": "Alpha"}
    assert created["resolvedAt"] is None
    assert created["resolvedEntityId"] is None


def test_create_suggestion_stores_source_trace(bundle_service: AssetCenterBundleOps) -> None:
    """改坏：sourceChatId 的 `?? null` 语义删掉（把 None 传成别的）→ 出网键
    断言红；null 值必须**不出现** sourceChatId 键（按
    `!== null` 判据）。"""
    service = _service(bundle_service)
    with_trace = service.create_suggestion(
        {
            "suggested": {"type": "custom", "name": "A"},
            "source": "chat",
            "sourceChatId": "chat-9",
            "sourceAgentCallId": "call-7",
        }
    )
    assert with_trace["sourceChatId"] == "chat-9"
    assert with_trace["sourceAgentCallId"] == "call-7"
    without_trace = service.create_suggestion(
        {
            "suggested": {"type": "custom", "name": "B"},
            "source": "chat",
            "sourceChatId": None,
            "sourceAgentCallId": None,
        }
    )
    assert "sourceChatId" not in without_trace
    assert "sourceAgentCallId" not in without_trace


def test_create_suggestion_invalid_suggested_inserts_then_throws(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：把「先插后读」改成「先校验后插」→ 行数断言 0≠1 红；把读时校验
    吞掉 → 不抛错红。两个事实分开钉：抛 ValueError AND 行已在库里
    （`EntitySuggestionRepo.create` 的行为，不「修」）。"""
    service = _service(bundle_service)
    with pytest.raises(ValueError, match="Invalid suggested_json"):
        service.create_suggestion(
            {"suggested": {"type": "bogus"}, "source": "chat"}
        )
    bundle = bundle_service.get_bundle(require_write=True)
    rows = repo._rows(bundle.store.db, "SELECT * FROM entity_suggestions")
    assert len(rows) == 1
    assert rows[0]["status"] == "pending"


def test_create_suggestion_missing_bundle_defensive(
    bundle_service: AssetCenterBundleOps, monkeypatch: Any
) -> None:
    """改坏：删掉 requireWrite 后的 None 检查 → None.sug_repo
    AttributeError 而非 ValueError，红（防御性分支按此保留）。"""
    monkeypatch.setattr(
        bundle_service, "get_bundle", lambda require_write: None
    )
    with pytest.raises(ValueError, match="asset center bundle missing after requireWrite"):
        _service(bundle_service).create_suggestion(
            {"suggested": {"type": "custom", "name": "A"}, "source": "chat"}
        )


# ── list_pending_suggestions ───────────────────────────────────


def test_list_pending_no_db_returns_empty(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：None bundle 的早退删掉 → AttributeError 红（读端点
    不建库）。"""
    assert _service(bundle_service).list_pending_suggestions() == []


def test_list_pending_order_and_status_filter(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：SQL 的 ORDER BY created_at DESC 删掉 → 顺序红；WHERE
    status='pending' 删掉 → 非 pending 混入红。"""
    _seed_suggestions(
        bundle_service,
        [
            {"id": "s-old", "suggestedJson": _suggested({"type": "custom", "name": "Old"}), "source": "chat", "status": "pending", "createdAt": 1000},
            {"id": "s-new", "suggestedJson": _suggested({"type": "custom", "name": "New"}), "source": "chat", "status": "pending", "createdAt": 3000},
            {"id": "s-rejected", "suggestedJson": _suggested({"type": "custom", "name": "R"}), "source": "chat", "status": "rejected", "createdAt": 5000},
        ],
    )
    listed = _service(bundle_service).list_pending_suggestions()
    assert [row["id"] for row in listed] == ["s-new", "s-old"]


def test_list_pending_limit(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：service 把 limit 丢掉（恒传 {}）→ 3 行≠2 行红。"""
    _seed_suggestions(
        bundle_service,
        [
            {"id": "s1", "suggestedJson": _suggested({"type": "custom", "name": "A"}), "source": "chat", "status": "pending", "createdAt": 1000},
            {"id": "s2", "suggestedJson": _suggested({"type": "custom", "name": "B"}), "source": "chat", "status": "pending", "createdAt": 2000},
            {"id": "s3", "suggestedJson": _suggested({"type": "custom", "name": "C"}), "source": "chat", "status": "pending", "createdAt": 3000},
        ],
    )
    listed = _service(bundle_service).list_pending_suggestions(2)
    assert [row["id"] for row in listed] == ["s3", "s2"]


def test_list_pending_poison_row_raises(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：parse_suggested_entity_json 的抛错改成回 {} → 不抛红（毒行让整列
    抛错：invalid suggested_json 的 row 读时校验炸）。"""
    _seed_suggestions(
        bundle_service,
        [{"id": "s-bad", "suggestedJson": '{"type":"bogus"}', "source": "chat", "status": "pending", "createdAt": 1000}],
    )
    with pytest.raises(ValueError, match="Invalid suggested_json"):
        _service(bundle_service).list_pending_suggestions()


# ── approve_suggestion ─────────────────────────────────────────


def _seed_pending(bundle_service: AssetCenterBundleOps, suggested: dict[str, Any], sid: str = "sug-1") -> Any:
    return _seed_suggestions(
        bundle_service,
        [{"id": sid, "suggestedJson": _suggested(suggested), "source": "chat", "status": "pending", "createdAt": 1000}],
    )


def test_approve_happy_creates_entity_and_marks(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：事务里 sug_repo.approve 那行删掉 → suggestion.status 停在 pending
    红（实体建成 + 建议标记是同一事务的两个结果）。"""
    _seed_pending(bundle_service, {"type": "custom", "name": "Alpha"})
    result = _service(bundle_service).approve_suggestion("sug-1")
    entity = result["entity"]
    assert entity["type"] == "custom"
    assert entity["name"] == "Alpha"
    suggestion = result["suggestion"]
    assert suggestion["status"] == "approved"
    assert suggestion["resolvedEntityId"] == entity["id"]
    assert suggestion["resolvedAt"] is not None


def test_approve_type_locked(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：create_input 的 type 改成读 request → character≠custom 红
    （type 锁死取 suggested 的）。"""
    _seed_pending(bundle_service, {"type": "character", "name": "Alpha"})
    result = _service(bundle_service).approve_suggestion(
        "sug-1", {"type": "custom", "name": "Beta"}
    )
    assert result["entity"]["type"] == "character"
    assert result["entity"]["name"] == "Beta"


def test_approve_metadata_no_fallback(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：metadata 加 suggested 回落 → entity.metadata 从 {} 变成
    {"sug": 1} 红（条件只有 request 半边）。"""
    _seed_pending(bundle_service, {"type": "custom", "name": "Alpha", "metadata": {"sug": 1}})
    result = _service(bundle_service).approve_suggestion("sug-1")
    assert result["entity"]["metadata"] == {}


def test_approve_name_null_falls_back(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：name 的 `??` 回落删掉 → entity.name 变 None 红（DTO 放行 null，
    service 必须回落 suggested.name）。"""
    _seed_pending(bundle_service, {"type": "custom", "name": "Alpha"})
    result = _service(bundle_service).approve_suggestion("sug-1", {"name": None})
    assert result["entity"]["name"] == "Alpha"


def test_approve_attachment_byte_size_from_disk(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：byteSize 改成取建议里写的数 → 7≠14 红（stat 取盘上
    真实大小）。"""
    _seed_pending(
        bundle_service,
        {
            "type": "custom",
            "name": "Alpha",
            "attachmentRefs": [
                {"blobPath": "attachments/x.png", "kind": "image", "originalFilename": "pic.png", "byteSize": 7}
            ],
        },
    )
    bundle = bundle_service.get_bundle(require_write=True)
    _write_blob(Path(bundle.root_path), "attachments/x.png", "BLOB-CONTENT-1")
    result = _service(bundle_service).approve_suggestion("sug-1")
    attachments = bundle.att_repo.list_by_entity(result["entity"]["id"])
    assert len(attachments) == 1
    assert attachments[0]["byteSize"] == 14


def test_approve_missing_blob_400(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：stat 的异常吞掉（byteSize 置 0）→ 400 不抛、实体被建出来红
    （缺盘在事务外 400 拦下）。"""
    _seed_pending(
        bundle_service,
        {
            "type": "custom",
            "name": "Alpha",
            "attachmentRefs": [
                {"blobPath": "attachments/ghost.png", "kind": "image", "originalFilename": "g.png"}
            ],
        },
    )
    with pytest.raises(BadRequestError) as captured:
        _service(bundle_service).approve_suggestion("sug-1")
    assert captured.value.get_response()["code"] == "attachment_file_missing"
    assert "引用的文件 attachments/ghost.png 缺失" in captured.value.get_response()["message"]
    bundle = bundle_service.get_bundle(require_write=True)
    assert repo._rows(bundle.store.db, "SELECT * FROM entities") == []


def test_approve_not_pending_400(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：status 闸删掉 → 已采纳的建议被二次建实体，红。"""
    _seed_suggestions(
        bundle_service,
        [{"id": "sug-1", "suggestedJson": _suggested({"type": "custom", "name": "A"}), "source": "chat", "status": "approved", "createdAt": 1000, "resolvedAt": 2000}],
    )
    with pytest.raises(BadRequestError) as captured:
        _service(bundle_service).approve_suggestion("sug-1")
    assert captured.value.get_response()["code"] == "suggestion_not_pending"
    assert "status=approved" in captured.value.get_response()["message"]


def test_approve_not_found_404(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：404 的 code 改成 entity_not_found → 信封断言红（建议面自己的
    suggestion_not_found）。"""
    _seed_pending(bundle_service, {"type": "custom", "name": "A"})
    with pytest.raises(NotFoundError) as captured:
        _service(bundle_service).approve_suggestion("ghost")
    assert captured.value.get_response() == {
        "code": "suggestion_not_found",
        "message": "建议 ghost 不存在",
    }


def test_approve_transaction_atomicity(
    bundle_service: AssetCenterBundleOps, monkeypatch: Any
) -> None:
    """改坏：_transaction 包装删掉 → 建议标记失败后实体行残留，红
    （实体创建 + 建议标记同一事务，半截成功不可能）。"""
    _seed_pending(bundle_service, {"type": "custom", "name": "Alpha"})
    service = _service(bundle_service)
    bundle = bundle_service.get_bundle(require_write=True)
    original_approve = bundle.sug_repo.approve

    def _failing_approve(suggestion_id: str, resolved_entity_id: str) -> None:
        raise RuntimeError("approve boom")

    monkeypatch.setattr(bundle.sug_repo, "approve", _failing_approve)
    with pytest.raises(RuntimeError, match="approve boom"):
        service.approve_suggestion("sug-1")
    monkeypatch.setattr(bundle.sug_repo, "approve", original_approve)
    assert repo._rows(bundle.store.db, "SELECT * FROM entities") == []


def test_approve_suggestion_disappeared_raises(
    bundle_service: AssetCenterBundleOps, monkeypatch: Any
) -> None:
    """改坏：事务后的 None 检查删掉 → {entity, suggestion: None} 出网而非抛错，
    红（防御性分支）。"""
    _seed_pending(bundle_service, {"type": "custom", "name": "Alpha"})
    service = _service(bundle_service)
    bundle = bundle_service.get_bundle(require_write=True)
    original_get = bundle.sug_repo.get
    calls = {"count": 0}

    def _flaky_get(suggestion_id: str) -> Any:
        calls["count"] += 1
        if calls["count"] > 1:
            # 第一次 get（pending 闸）真读；事务后的 get 假消失
            return None
        return original_get(suggestion_id)

    monkeypatch.setattr(bundle.sug_repo, "get", _flaky_get)
    with pytest.raises(ValueError, match="suggestion disappeared after approve"):
        service.approve_suggestion("sug-1")


# ── reject_suggestion ──────────────────────────────────────────


def test_reject_happy(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：reject 调用删掉 → status 停在 pending 红。"""
    _seed_pending(bundle_service, {"type": "custom", "name": "Alpha"})
    rejected = _service(bundle_service).reject_suggestion("sug-1")
    assert rejected["status"] == "rejected"
    assert rejected["resolvedAt"] is not None


def test_reject_idempotent_rejected(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：**两层一起撤**（服务层早退 + `reject` 的 `WHERE status = 'pending'`）
    → resolvedAt 被重写红。⚠️ **只撤这一句早退不红**——SQL 守卫单独就在挡。
    幂等由 SQL 守卫承担
    （`WHERE status = 'pending'`），这一句早退是第二层。"""
    _seed_suggestions(
        bundle_service,
        [{"id": "sug-1", "suggestedJson": _suggested({"type": "custom", "name": "A"}), "source": "chat", "status": "rejected", "createdAt": 1000, "resolvedAt": 2000}],
    )
    again = _service(bundle_service).reject_suggestion("sug-1")
    assert again["status"] == "rejected"
    assert again["resolvedAt"] == 2000


def test_reject_approved_returns_as_is(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：approved 也被转成 rejected → status 断言红。⚠️ 触发它同样要
    **两层一起撤**（单撤早退或单撤 SQL 守卫都仍绿）——
    非 pending 一律按其现状返回、不改成 rejected，那两层各挡一半。"""
    bundle = bundle_service.get_bundle(require_write=True)
    # resolved_entity_id 对 entities(id) 有外键约束——
    # 种实体行才能种 approved 行
    bundle.store.db.execute(
        "INSERT INTO entities (id, type, name, description, schema_json, "
        "metadata_json, use_count, created_at, updated_at) VALUES (?, ?, ?, "
        "?, ?, ?, ?, ?, ?)",
        ("e-9", "custom", "Ref", "", "{}", "{}", 0, 1000, 1000),
    )
    _seed_suggestions(
        bundle_service,
        [{"id": "sug-1", "suggestedJson": _suggested({"type": "custom", "name": "A"}), "source": "chat", "status": "approved", "createdAt": 1000, "resolvedAt": 2000, "resolvedEntityId": "e-9"}],
    )
    unchanged = _service(bundle_service).reject_suggestion("sug-1")
    assert unchanged["status"] == "approved"
    assert unchanged["resolvedEntityId"] == "e-9"


def test_reject_not_found_404(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：404 的 message 模板改掉 → 文案断言红。"""
    _seed_pending(bundle_service, {"type": "custom", "name": "A"})
    with pytest.raises(NotFoundError) as captured:
        _service(bundle_service).reject_suggestion("ghost")
    assert captured.value.get_response()["code"] == "suggestion_not_found"


# ── 两个新 DTO ─────────────────────────────────────────────────


def test_create_suggestion_dto_empty_body_messages() -> None:
    """改坏：spec 里 suggested/source 的顺序换位 → 消息顺序红（属性按声明顺序
    出消息；IsIn 消息文案含白名单值）。"""
    with pytest.raises(dto_validation.DtoValidationError) as captured:
        dto_validation.validate_create_suggestion_dto({})
    assert captured.value.messages == [
        "suggested must be an object",
        "source must be one of the following values: chat, batch_ai_onboarding",
    ]


def test_create_suggestion_dto_null_suggested() -> None:
    """改坏：suggested 加 IsOptional 闸 → null 放行红（suggested
    必填无闸）。"""
    with pytest.raises(dto_validation.DtoValidationError) as captured:
        dto_validation.validate_create_suggestion_dto({"suggested": None, "source": "chat"})
    assert captured.value.messages == ["suggested must be an object"]


def test_create_suggestion_dto_junk_suggested_passes() -> None:
    """改坏：suggested 加嵌套校验 → 垃圾 suggested 被 400 红（DTO 只验
    IsObject——垃圾在读时/approve 时才炸，故「垃圾 suggested 过 DTO」为预期）。"""
    validated = dto_validation.validate_create_suggestion_dto(
        {"suggested": {"bogus": 1}, "source": "chat"}
    )
    assert validated["suggested"] == {"bogus": 1}


def test_create_suggestion_dto_array_body_whitelist_index() -> None:
    """改坏：白名单闸删掉 → 数组 body 的下标键静默通过红（whitelist 错误最先、
    下标键——M6-b 探针口径）。"""
    with pytest.raises(dto_validation.DtoValidationError) as captured:
        dto_validation.validate_create_suggestion_dto([{"suggested": {}, "source": "chat"}])
    assert captured.value.messages[0] == "property 0 should not exist"


def test_approve_suggestion_dto_type_whitelist() -> None:
    """改坏：approve spec 加 type 字段 → type 覆盖被放行红（type 锁死不可
    覆盖——DTO 根本不暴露 type）。"""
    with pytest.raises(dto_validation.DtoValidationError) as captured:
        dto_validation.validate_approve_suggestion_dto({"type": "custom"})
    assert captured.value.messages == ["property type should not exist"]


def test_approve_suggestion_dto_all_optional() -> None:
    """改坏：任一属性去 IsOptional 闸 → 空体 400 红（全可选）。"""
    assert dto_validation.validate_approve_suggestion_dto({}) == {}
    validated = dto_validation.validate_approve_suggestion_dto(
        {"name": "Beta", "description": "d", "schema": {"a": 1}, "metadata": {"m": 1}}
    )
    assert validated["name"] == "Beta"
