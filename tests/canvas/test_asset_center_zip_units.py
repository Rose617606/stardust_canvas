"""导入导出单元测试（正常 + 边界 + 异常）。

每条断言在 docstring 里写「改坏了它会怎么红」。

覆盖两块：
- 导出：ZIP 布局、文件名清洗、manifest 全文相等、封面拆出、缺盘容忍、多实体套 ZIP；
- 导入：三种 mode、冲突体、附件/封面/manifest 的形状闸、版本闸、时间戳格式。

`read_zip_buffer_to_map` 与 `_build_zip` 两端都用 stdlib `zipfile`；
`zipfile` 引擎自身的行为不在本文件的覆盖范围内。
"""

from __future__ import annotations

import itertools
import json
import re
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_center import repo
from canvas.asset_center.bundle import AssetCenterBundleOps
from canvas.asset_center.error_envelope import (
    AssetCenterHttpError,
    BadRequestError,
    build_asset_center_error_body,
)
from canvas.asset_center.service import AssetCenter
from canvas.asset_center.zip_io import (
    ConflictError,
    AssetCenterZipIo,
    is_unsupported_manifest_version,
)

NOW_FIXED = 1726876800000


@pytest.fixture()
def bundle_service(tmp_path: Path, monkeypatch: Any) -> AssetCenterBundleOps:
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    return AssetCenterBundleOps()


@pytest.fixture()
def deterministic(monkeypatch: Any) -> None:
    """uuid / 时钟定死——两次导入的 blob 路径与时间戳才可比。"""
    counter = {"n": 0}

    def fake_uuid_v4() -> str:
        counter["n"] += 1
        return f"uuid-{counter['n']:04d}"

    monkeypatch.setattr(repo, "_uuid_v4", fake_uuid_v4)
    monkeypatch.setattr(repo, "_uuid_v7", fake_uuid_v4)
    monkeypatch.setattr(repo, "_now_ms", lambda: NOW_FIXED)


def _root(bundle_service: AssetCenterBundleOps) -> Path:
    return Path(bundle_service.resolve_root())


def _write_blob(root: Path, relative: str, payload: bytes = b"BLOB-X") -> None:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)


def _service(
    bundle_service: AssetCenterBundleOps, trash: Any = None
) -> AssetCenterZipIo:
    return AssetCenterZipIo(
        bundle_service, AssetCenter(bundle_service), trash_service=trash
    )


# ⚠️ blob 文件名必须是**全局唯一**的：`insert_attachments` 从文件名反解附件行 id
# （见 `canvas/asset_center/service.py` 的 `insert_attachments`），
# 两个实体各用一个 `blob-0` 会撞主键。
_BLOB_SEQ = itertools.count()


def _make_entity(
    bundle_service: AssetCenterBundleOps,
    name: str,
    files: list[tuple[str, str, bytes]] | None = None,
    type_: str = "custom",
    metadata: dict[str, Any] | None = None,
    cover: bytes | None = None,
) -> dict[str, Any]:
    """建一个带附件的实体。`files` 是 `[(kind, 文件名, 内容)]`。

    `cover` 给了就先落盘 `attachments/cover-<n>.png`（`create_entity` 经
    `canvas/asset_center/service.py` 的 `validate_cover_metadata` 校验
    `metadata.coverBlobPath` 在盘上真实存在）。
    """
    root = _root(bundle_service)
    attachments: list[dict[str, Any]] = []
    for index, (kind, filename, payload) in enumerate(files or []):
        extension = filename.rsplit(".", 1)[-1]
        blob_path = f"attachments/b{next(_BLOB_SEQ)}_{index}.{extension}"
        _write_blob(root, blob_path, payload)
        attachments.append(
            {
                "blobPath": blob_path,
                "kind": kind,
                "originalFilename": filename,
                "byteSize": len(payload),
            }
        )
    body: dict[str, Any] = {"type": type_, "name": name, "attachments": attachments}
    if cover is not None:
        cover_path = f"attachments/cover-{next(_BLOB_SEQ)}.png"
        _write_blob(root, cover_path, cover)
        body["metadata"] = {**(metadata or {}), "coverBlobPath": cover_path}
    elif metadata is not None:
        body["metadata"] = metadata
    return AssetCenter(bundle_service).create_entity(body)


def _attachments_of(
    bundle_service: AssetCenterBundleOps, entity_id: str
) -> list[dict[str, Any]]:
    """实体的附件行——`create_entity`/`import` 回的是**实体行**（不含 attachments，
    附件另走 `canvas/asset_center/service.py` 的 `resolve_entity_with_attachments` 取）。"""
    resolved = AssetCenter(bundle_service).resolve_entity_with_attachments(
        entity_id
    )
    assert resolved is not None
    return resolved["attachments"]


def _zip_entries(zip_buffer: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(BytesIO(zip_buffer)) as archive:
        return {info.filename: archive.read(info) for info in archive.infolist()}


def _zip_names(zip_buffer: bytes) -> list[str]:
    with zipfile.ZipFile(BytesIO(zip_buffer)) as archive:
        return [info.filename for info in archive.infolist()]


def _manifest_of(zip_buffer: bytes) -> dict[str, Any]:
    entries = _zip_entries(zip_buffer)
    (key,) = [name for name in entries if name.endswith("/manifest.json")]
    return json.loads(entries[key].decode("utf-8"))


# ── export_entity ──────────────────────────────────────────────


def test_export_entity_layout_and_manifest(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：条目名从 `<root>/attachments/<ord>_<name>` 改成别的 → 名字断言红；
    manifest 键序改掉 → 全文相等断言红（`json.dumps(…, indent=2)` 按插入序出键）。"""
    entity = _make_entity(
        bundle_service,
        "Alpha",
        [("image", "pic.png", b"PNG"), ("text", "note.txt", b"TXT!")],
    )
    result = _service(bundle_service).export_entity(entity["id"])

    assert result["filename"] == "Alpha-v1.zip"
    assert _zip_names(result["zipBuffer"]) == [
        "Alpha/attachments/0_pic.png",
        "Alpha/attachments/1_note.txt",
        "Alpha/manifest.json",
    ]
    entries = _zip_entries(result["zipBuffer"])
    assert entries["Alpha/attachments/0_pic.png"] == b"PNG"
    assert entries["Alpha/attachments/1_note.txt"] == b"TXT!"
    # 整份 manifest.json 全文相等比对（**含键序**与两空格缩进）
    assert entries["Alpha/manifest.json"].decode("utf-8") == json.dumps(
        {
            "version": "1.0",
            "id": entity["id"],
            "name": "Alpha",
            "description": "",
            "type": "custom",
            "createdAt": "2024-09-21T00:00:00.000Z",
            "updatedAt": "2024-09-21T00:00:00.000Z",
            "stats": {
                "assetCount": 2,
                "totalSize": 7,
                "byKind": {
                    "image": 1,
                    "video": 0,
                    "audio": 0,
                    "text": 1,
                    "document": 0,
                },
            },
            "metadata": {},
            "attachments": [
                {
                    "id": "a-000",
                    "path": "attachments/0_pic.png",
                    "originalFilename": "pic.png",
                    "kind": "image",
                    "byteSize": 3,
                    "ord": 0,
                    "meta": {},
                },
                {
                    "id": "a-001",
                    "path": "attachments/1_note.txt",
                    "originalFilename": "note.txt",
                    "kind": "text",
                    "byteSize": 4,
                    "ord": 1,
                    "meta": {},
                },
            ],
        },
        indent=2,
        ensure_ascii=False,
    )


def test_export_entity_sanitizes_name_and_filename(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：`sanitize_for_filename` 换回 `s[:100]` → 60 个 😀 会留 60 个
    （`sanitize_for_filename` 按 UTF-16 码元截到 100 个码元，😀 占两个码元
    → 留 50 个）→ 红。"""
    emoji = "😀" * 60
    entity = _make_entity(bundle_service, emoji, [("image", "a/b.png", b"X")])
    result = _service(bundle_service).export_entity(entity["id"])

    assert result["filename"] == f"{'😀' * 50}-v1.zip"
    # 文件名里的 `/` 被 sanitize 成 `_`（同一函数、fallback "file"）
    assert _zip_names(result["zipBuffer"]) == [
        f"{'😀' * 50}/attachments/0_a_b.png",
        f"{'😀' * 50}/manifest.json",
    ]


def test_export_entity_cover_is_split_out_of_metadata(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：`export_entity` 的 `portable_metadata` 里留着 `coverBlobPath` →
    manifest 的 `metadata` 断言红（导出时它被摘掉、另存 `cover.png` + `manifest.cover`）。"""
    entity = _make_entity(
        bundle_service,
        "Covered",
        [("image", "pic.png", b"PNG")],
        metadata={"tag": "x"},
        cover=b"COVER",
    )

    result = _service(bundle_service).export_entity(entity["id"])
    entries = _zip_entries(result["zipBuffer"])

    assert "Covered/cover.png" in entries
    assert entries["Covered/cover.png"] == b"COVER"
    manifest = _manifest_of(result["zipBuffer"])
    assert manifest["cover"] == {"path": "cover.png", "byteSize": 5}
    assert manifest["metadata"] == {"tag": "x"}


def test_export_entity_missing_blob_is_tolerated(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：缺盘时直接抛 → 本用例红（导出只记 warning、**照写进 manifest**，
    理由是"静默跳过会掩盖损坏"）。"""
    entity = _make_entity(
        bundle_service, "Ghost", [("image", "gone.png", b"X")]
    )
    _root(bundle_service).joinpath(
        _attachments_of(bundle_service, entity["id"])[0]["blobPath"]
    ).unlink()

    result = _service(bundle_service).export_entity(entity["id"])

    assert _zip_names(result["zipBuffer"]) == ["Ghost/manifest.json"]
    manifest = _manifest_of(result["zipBuffer"])
    assert manifest["stats"]["assetCount"] == 1
    assert manifest["stats"]["totalSize"] == 0
    assert manifest["attachments"][0]["path"] == "attachments/0_gone.png"


def test_export_entity_not_found_and_no_attachments(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：两句 404/400 的 `code` 换掉 → `code` 断言红。"""
    service = _service(bundle_service)
    with pytest.raises(AssetCenterHttpError) as missing:
        service.export_entity("ghost")
    assert missing.value.get_status() == 404
    assert missing.value.get_response()["code"] == "entity_not_found"

    entity = _make_entity(bundle_service, "Empty", [])
    with pytest.raises(BadRequestError) as bare:
        service.export_entity(entity["id"])
    assert bare.value.get_response() == {
        "code": "export_no_attachments",
        "message": (
            f"实体 {entity['id']} 没有任何附件，无法导出。"
            "请先添加附件再试。"
        ),
    }


# ── export_entities_batch ───────────────────────────────────────


def test_export_entities_batch_wraps_single_exports(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：外层条目改成"扁平多实体布局" → 名字断言红（**ZIP 套 ZIP**：
    内层每个都是一份完整的单实体导出，于是"解开 → 喂给多文件导入选择器"天然可用）。"""
    first = _make_entity(bundle_service, "Alice", [("image", "a.png", b"A")])
    second = _make_entity(bundle_service, "Bob", [("image", "b.png", b"B")])

    result = _service(bundle_service).export_entities_batch(
        [first["id"], second["id"]]
    )

    assert result["filename"] == "asset-export-2.zip"
    outer = _zip_entries(result["zipBuffer"])
    assert sorted(outer) == ["Alice-v1.zip", "Bob-v1.zip"]
    # 内层**确实是一份可再导入的单实体导出**（不是随便一段字节）
    inner = _manifest_of(outer["Alice-v1.zip"])
    assert inner["name"] == "Alice"
    assert inner["attachments"][0]["originalFilename"] == "a.png"


def test_export_entities_batch_skips_and_dedupes(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：不跳"没附件"的实体 → `included` 计数与文件名都变（单个实体导出
    失败时记 warning 并 continue）；不去重 → 两个同名实体的内层条目撞名
    （重名时按 `-2` 后缀递增）。"""
    first = _make_entity(bundle_service, "Echo", [("image", "a.png", b"A")])
    second = _make_entity(bundle_service, "Echo", [("image", "b.png", b"B")])
    empty = _make_entity(bundle_service, "Empty", [])

    result = _service(bundle_service).export_entities_batch(
        [first["id"], empty["id"], second["id"]]
    )

    assert result["filename"] == "asset-export-2.zip"
    assert sorted(_zip_entries(result["zipBuffer"])) == [
        "Echo-v1-2.zip",
        "Echo-v1.zip",
    ]


def test_export_entities_batch_empty_and_all_skipped(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：空选择返回空 ZIP 而不 400 → 红；
    "全被跳过"返回空 ZIP → 红。"""
    service = _service(bundle_service)
    with pytest.raises(BadRequestError) as empty:
        service.export_entities_batch([])
    assert empty.value.get_response() == {
        "code": "invalid_request",
        "message": "entityIds must be a non-empty array",
    }

    empty_entity = _make_entity(bundle_service, "Empty", [])
    with pytest.raises(BadRequestError) as skipped:
        service.export_entities_batch([empty_entity["id"]])
    assert skipped.value.get_response() == {
        "code": "export_no_attachments",
        "message": "所选实体都没有可导出的附件。",
    }


# ── import_entity ──────────────────────────────────────────────


def test_import_round_trip_create_new(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：导入不给附件补 `byteSize` → 断言红（导入写的是
    **ZIP 里那份字节的长度**，不是 manifest 上写的数）。"""
    source = _make_entity(
        bundle_service, "Round", [("image", "pic.png", b"PNG!")]
    )
    source_blob = _attachments_of(bundle_service, source["id"])[0]["blobPath"]
    exported = _service(bundle_service).export_entity(source["id"])
    # 把源实体删掉，导入才走"新实体"那条路（否则 create-new 会 409）
    AssetCenter(bundle_service).delete_entity_global(source["id"])

    result = _service(bundle_service).import_entity(
        exported["zipBuffer"], "create-new"
    )

    assert result["warnings"] == []
    imported = result["entity"]
    assert imported["name"] == "Round"
    assert imported["type"] == "custom"
    attachments = _attachments_of(bundle_service, imported["id"])
    assert [att["originalFilename"] for att in attachments] == ["pic.png"]
    # 新 blob 路径（没有 content-addressed 去重）
    assert attachments[0]["blobPath"] != source_blob
    assert attachments[0]["byteSize"] == 4


def test_import_create_new_conflict_409(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：冲突不抛只改名 → 409 断言红（`create-new` 撞 `manifest.id` 的
    **活动**实体就 ConflictError；软删过的不算）。"""
    entity = _make_entity(bundle_service, "Dup", [("image", "a.png", b"A")])
    exported = _service(bundle_service).export_entity(entity["id"])

    with pytest.raises(ConflictError) as conflict:
        _service(bundle_service).import_entity(exported["zipBuffer"], "create-new")

    body = build_asset_center_error_body(conflict.value)
    assert body["code"] == "import_entity_conflict"
    assert body["httpStatus"] == 409
    assert body["existingEntity"] == {
        "id": entity["id"],
        "name": "Dup",
        "type": "custom",
        "description": "",
        "updatedAt": NOW_FIXED,
        "useCount": 0,
    }
    assert body["importedManifest"] == {
        "id": entity["id"],
        "name": "Dup",
        "type": "custom",
    }


def test_import_conflict_with_cover_url_in_summary(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：`to_entity_summary` 无条件带 `coverUrl` → 断言红（这个方法
    条件展开：只有实体真有封面才出现这个键）。"""
    entity = _make_entity(
        bundle_service, "Pic", [("image", "a.png", b"A")], cover=b"C"
    )
    exported = _service(bundle_service).export_entity(entity["id"])

    with pytest.raises(ConflictError) as conflict:
        _service(bundle_service).import_entity(exported["zipBuffer"])
    summary = build_asset_center_error_body(conflict.value)["existingEntity"]
    assert summary["coverUrl"].startswith(
        f"/api/asset-center/entities/{entity['id']}/cover?v="
    )


def test_import_copy_mode_renames(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：`copy` 不忽略 `manifest.id` → 会走 409 而不是改名
    （copy 忽略 id，落到 `Echo` → `Echo_2` 的重名改名路）。"""
    entity = _make_entity(bundle_service, "Echo", [("image", "a.png", b"A")])
    exported = _service(bundle_service).export_entity(entity["id"])

    result = _service(bundle_service).import_entity(exported["zipBuffer"], "copy")

    assert result["entity"]["name"] == "Echo_2"
    assert result["entity"]["id"] != entity["id"]
    assert result["warnings"] == [
        {"code": "entity_renamed", "params": {"name": "Echo_2"}}
    ]


def test_import_overwrite_replaces_in_place(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：overwrite 改成"建新实体" → id 断言红（`canvas/asset_center/zip_io.py`
    的 `overwrite_entity_from_import` 就地替换，**同一个 id**、`updatedAt` 跟着走；
    旧 blob 进废纸篓/被删）。"""
    entity = _make_entity(bundle_service, "Same", [("image", "old.png", b"OLD")])
    old_blob = _root(bundle_service).joinpath(
        _attachments_of(bundle_service, entity["id"])[0]["blobPath"]
    )
    exported = _service(bundle_service).export_entity(entity["id"])
    assert old_blob.exists()

    result = _service(bundle_service).import_entity(exported["zipBuffer"], "overwrite")

    assert result["entity"]["id"] == entity["id"]
    assert result["entity"]["name"] == "Same"
    assert result["entity"]["createdAt"] == entity["createdAt"]
    assert [
        att["originalFilename"]
        for att in _attachments_of(bundle_service, entity["id"])
    ] == ["old.png"]
    # 旧 blob 已经被移走（`trash_service` 缺席 → `_rm` 回落）
    assert not old_blob.exists()


def test_import_overwrite_falls_back_when_id_absent(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：`manifest.id` 缺席时 overwrite 仍然去找行 → 红（overwrite 模式与
    `manifest.id` 两个条件都在，缺 id 就退化成 `create-new` + 改名）。"""
    archive = _manifest_zip(
        {"version": "1.0", "name": "Legacy", "type": "custom", "attachments": []}
    )
    result = _service(bundle_service).import_entity(archive, "overwrite")
    assert result["entity"]["name"] == "Legacy"


def test_import_mode_defaults_to_create_new(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：`mode=None` 不翻成 `create-new` → 撞 id 时不 409 反而建了副本。
    `canvas/asset_center/zip_io.py` 的 `import_entity` 只在 `mode` 缺省（None）时
    取默认值；路由层把"没给 query"翻成 None，所以这一格必须在服务层兜住。"""
    entity = _make_entity(bundle_service, "Dflt", [("image", "a.png", b"A")])
    exported = _service(bundle_service).export_entity(entity["id"])
    with pytest.raises(ConflictError):
        _service(bundle_service).import_entity(exported["zipBuffer"], None)


def test_resolve_unique_entity_name_increments_suffix(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：只试 `_2` 不往后走 → 红（后缀从 2 逐格试到 999）。

    ⚠️ **999 那一格的封顶在本仓库不可达**（不是"没实现"）：查重走
    `ent_repo.list({"q": desired, "limit": 200})`（`canvas/asset_center/zip_io.py`
    的 `_NAME_LOOKUP_LIMIT`），`existing` 最多 200 个名字 ⇒ 候选里**必然**有一个
    空位（最坏走到 `_200`）。"999 个同名"要真的撞上，得先有超过 200 个同名实体
    **同时落在那 200 行的窗口里**——`limit` 把它挡死了。只记录，不"顺手修"。
    """
    service = _service(bundle_service)
    bundle = bundle_service.get_bundle(require_write=True)
    assert service.resolve_unique_entity_name(bundle, "Fresh") == "Fresh"
    for suffix in (2, 3):
        bundle.ent_repo.create({"type": "custom", "name": f"Echo_{suffix}"})
    bundle.ent_repo.create({"type": "custom", "name": "Echo"})
    assert service.resolve_unique_entity_name(bundle, "Echo") == "Echo_4"


# ── 导入的坏输入（逐条 400）────────────────────────────────────


def _manifest_zip(
    manifest: Any,
    attachments: dict[str, bytes] | None = None,
    prefix: str = "",
    raw_manifest: bytes | None = None,
) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        payload = (
            raw_manifest
            if raw_manifest is not None
            else json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        )
        archive.writestr(f"{prefix}manifest.json", payload)
        for name, data in (attachments or {}).items():
            archive.writestr(f"{prefix}{name}", data)
    return buffer.getvalue()


_ASSET = {
    "version": "1.0",
    "name": "Imported",
    "type": "custom",
    "attachments": [
        {
            "path": "attachments/0_pic.png",
            "originalFilename": "pic.png",
            "kind": "image",
        }
    ],
}


def test_import_rejects_broken_archive(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：读 ZIP 的异常不翻 400 → 会漏成 500 `internal_error`
    （`canvas/asset_center/zip_io.py` 的 `import_entity` 把 `read_zip_buffer_to_map`
    的异常包成 `import_invalid_zip`）。

    ⚠️ 这一格**只断言 code 与 message 前缀**：message 里那截底层 `zipfile`
    的异常文案随库实现而变，本用例只钉 `Invalid ZIP: ` 这个前缀。
    """
    with pytest.raises(BadRequestError) as error:
        _service(bundle_service).import_entity(b"not a zip at all")
    assert error.value.get_response()["code"] == "import_invalid_zip"
    assert error.value.get_response()["message"].startswith("Invalid ZIP: ")


def test_import_rejects_zip_without_manifest(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：找不到 manifest 时不 400 → 红。"""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Alpha/readme.txt", b"x")
    with pytest.raises(BadRequestError) as error:
        _service(bundle_service).import_entity(buffer.getvalue())
    assert error.value.get_response() == {
        "code": "import_invalid_zip",
        "message": (
            "ZIP 包必须在根目录或唯一子目录下包含 "
            "manifest.json"
        ),
    }


@pytest.mark.parametrize(
    ("label", "raw", "code", "message_prefix"),
    [
        ("manifest 不是 JSON", b"{oops", "import_manifest_invalid", "Invalid manifest: not valid JSON ("),
        ("版本太高", b'{"version":"2.0","name":"X","type":"custom","attachments":[]}', "import_version_unsupported", "该资产由更新版本的应用导出（清单 v2.0），当前版本只支持 v1.0。"),
        ("版本不是字符串", b'{"version":7,"name":"X","type":"custom","attachments":[]}', "import_version_unsupported", "该资产由更新版本的应用导出（清单 v7）"),
        ("manifest 是数组", b"[]", "import_version_unsupported", "该资产由更新版本的应用导出（清单 vundefined）"),
        ("name 缺失", b'{"version":"1.0","type":"custom","attachments":[]}', "import_manifest_invalid", "Invalid manifest: missing or empty `name`"),
        ("name 是空白", b'{"version":"1.0","name":"   ","type":"custom","attachments":[]}', "import_manifest_invalid", "Invalid manifest: missing or empty `name`"),
        ("type 不在白名单", b'{"version":"1.0","name":"X","type":"bogus","attachments":[]}', "import_manifest_invalid", "清单中出现了未知的实体类型：bogus"),
        ("attachments 不是数组", b'{"version":"1.0","name":"X","type":"custom","attachments":{}}', "import_manifest_invalid", "Invalid manifest: `attachments` must be an array"),
    ],
)
def test_import_manifest_rejections(
    bundle_service: AssetCenterBundleOps,
    label: str,
    raw: bytes,
    code: str,
    message_prefix: str,
) -> None:
    """改坏：任何一条白名单/形状闸删掉 → 对应的 `code` 断言红。

    消息前缀的**取值**见 `canvas/asset_center/zip_io.py` 的 `import_entity`
    各分支；`vundefined` 那一格是 `canvas/asset_center/zip_helpers.py` 的
    `js_string(UNDEFINED)` 的字符串化结果。
    """
    payload = _manifest_zip(None, raw_manifest=raw)
    with pytest.raises(AssetCenterHttpError) as error:
        _service(bundle_service).import_entity(payload)
    response = error.value.get_response()
    assert response["code"] == code, label
    assert response["message"].startswith(message_prefix), response["message"]


def test_import_attachment_rejections(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """改坏：附件级三条闸（path / originalFilename / kind / format）任一删掉 → 红。"""
    service = _service(bundle_service)

    with pytest.raises(BadRequestError) as missing_path:
        service.import_entity(
            _manifest_zip({"version": "1.0", "name": "X", "type": "custom",
                           "attachments": [{"originalFilename": "a.png", "kind": "image"}]})
        )
    assert missing_path.value.get_response()["message"] == (
        "Invalid manifest: attachment entry missing `path`"
    )

    with pytest.raises(BadRequestError) as missing_filename:
        service.import_entity(
            _manifest_zip({"version": "1.0", "name": "X", "type": "custom",
                           "attachments": [{"path": "a.png", "kind": "image"}]})
        )
    assert missing_filename.value.get_response()["message"] == (
        "Invalid manifest: attachment entry missing `originalFilename`"
    )

    with pytest.raises(BadRequestError) as bad_kind:
        service.import_entity(
            _manifest_zip({"version": "1.0", "name": "X", "type": "custom",
                           "attachments": [{"path": "a.png", "originalFilename": "a.png",
                                            "kind": "bogus"}]})
        )
    assert bad_kind.value.get_response()["message"].startswith(
        'Invalid manifest: unknown attachment kind "bogus" (expected: image, video'
    )

    with pytest.raises(BadRequestError) as bad_format:
        service.import_entity(
            _manifest_zip({"version": "1.0", "name": "X", "type": "custom",
                           "attachments": [{"path": "a.mp4", "originalFilename": "a.mp4",
                                            "kind": "image"}]})
        )
    assert bad_format.value.get_response()["code"] == "attachment_format_unsupported"

    with pytest.raises(BadRequestError) as missing_file:
        service.import_entity(_manifest_zip(_ASSET))
    assert missing_file.value.get_response() == {
        "code": "attachment_file_missing",
        "message": "ZIP 中缺少附件文件：attachments/0_pic.png",
    }


def test_import_cover_rules(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：封面路径不校验 → 红（`cover.path` 必须等于 `cover.png`，
    且 ZIP 里必须真有那一条；导入时封面**总是**重写成新 blob 路径）。"""
    service = _service(bundle_service)

    with pytest.raises(BadRequestError) as bad_path:
        service.import_entity(
            _manifest_zip(
                {"version": "1.0", "name": "X", "type": "custom", "attachments": [],
                 "cover": {"path": "cover.jpg"}}
            )
        )
    assert bad_path.value.get_response()["message"] == (
        "Invalid manifest: cover path must be cover.png"
    )

    with pytest.raises(BadRequestError) as missing_cover:
        service.import_entity(
            _manifest_zip(
                {"version": "1.0", "name": "X", "type": "custom", "attachments": [],
                 "cover": {"path": "cover.png"}}
            )
        )
    assert missing_cover.value.get_response()["message"] == "ZIP 中缺少封面文件"

    ok = service.import_entity(
        _manifest_zip(
            {"version": "1.0", "name": "Covered", "type": "custom", "attachments": [],
             "cover": {"path": "cover.png"}},
            {"cover.png": b"COVER"},
        )
    )
    assert ok["entity"]["metadata"]["coverBlobPath"].startswith("attachments/uuid-")
    assert ok["entity"]["coverUrl"].startswith(
        f"/api/asset-center/entities/{ok['entity']['id']}/cover?v="
    )


def test_import_stale_cover_blob_path_is_stripped(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：不摘旧 `coverBlobPath` → 实体建出来 `coverUrl` 指向不存在的 blob
    （没有 `manifest.cover` 时，`canvas/asset_center/zip_io.py` 的 `import_entity`
    会摘掉旧的 `coverBlobPath`）。"""
    result = _service(bundle_service).import_entity(
        _manifest_zip(
            {"version": "1.0", "name": "Stale", "type": "custom", "attachments": [],
             "metadata": {"coverBlobPath": "attachments/gone.png", "tag": "keep"}}
        )
    )
    assert result["entity"]["metadata"] == {"tag": "keep"}
    assert "coverUrl" not in result["entity"]


def test_import_reads_manifest_from_subdirectory(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：只认根 manifest → 红（`<subdir>/manifest.json` **或** 根 manifest；
    `dirPrefix` 决定附件名怎么拼）。"""
    payload = _manifest_zip(_ASSET, {"attachments/0_pic.png": b"PIC"}, prefix="legacy/")
    result = _service(bundle_service).import_entity(payload)
    assert result["entity"]["name"] == "Imported"
    attachments = _attachments_of(bundle_service, result["entity"]["id"])
    assert attachments[0]["byteSize"] == 3
    assert attachments[0]["originalFilename"] == "pic.png"


def test_import_version_gate_matches_original_expression() -> None:
    """改坏：`is_unsupported_manifest_version` 的 NaN 判断或非字符串分支改掉 → 红。

    三支条件短路次序承重：非字符串先短路，后面的解析与比较才不会跑到。
    """
    assert is_unsupported_manifest_version("1.0") is False
    assert is_unsupported_manifest_version("2.0") is True
    assert is_unsupported_manifest_version(".5") is False  # split 后首段是空串 → 0
    assert is_unsupported_manifest_version(7) is True
    assert is_unsupported_manifest_version(None) is True
    assert is_unsupported_manifest_version([1]) is True


def test_export_import_manifest_timestamp_format(
    bundle_service: AssetCenterBundleOps, deterministic: None
) -> None:
    """改坏：`canvas/asset_center/zip_helpers.py` 的 `js_to_iso_string` 换
    `datetime.isoformat()` → 尾部会变 `+00:00` 且微秒六位 → 正则与字符串相等断言都红。"""
    entity = _make_entity(bundle_service, "Stamped", [("image", "a.png", b"A")])
    manifest = _manifest_of(
        _service(bundle_service).export_entity(entity["id"])["zipBuffer"]
    )
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", manifest["createdAt"]
    )
    assert manifest["createdAt"] == "2024-09-21T00:00:00.000Z"
