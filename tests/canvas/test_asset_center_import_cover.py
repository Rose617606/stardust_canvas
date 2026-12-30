"""P-118b：导入覆盖（`zip_io.overwrite_entity_from_import`）绕过 `update_entity`。

契约：覆盖后旧封面若已随旧附件被删，`metadata.coverBlobPath` 必须被清；不许留下
“库还指着、盘上已经没了”的悬空封面。导入覆盖不走 `update_entity`，但共用同一判据：
旧封面不被本次附件承载即删键，现由该用例静态钉住该不变量。
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_center.bundle import AssetCenterBundleOps
from canvas.asset_center.service import AssetCenter
from canvas.asset_center.zip_io import AssetCenterZipIo, MANIFEST_VERSION

ENTITY_NAME = "import-cover"
OLD_COVER_REL = "attachments/old-cover.png"
NEW_ATTACHMENT_REL = "new.txt"
COVER_BYTES = b"COVER"


@pytest.fixture()
def bundle_service(tmp_path: Path, monkeypatch: Any) -> AssetCenterBundleOps:
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    return AssetCenterBundleOps()


def _zip_with_manifest(manifest: dict[str, Any], member: str, payload: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        archive.writestr(member, payload)
    return buffer.getvalue()


def _zip_with_cover(manifest: dict[str, Any], payload: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        archive.writestr("cover.png", payload)
    return buffer.getvalue()


def test_导入覆盖_旧封面随旧附件被删_coverBlobPath必须清(
    bundle_service: AssetCenterBundleOps,
) -> None:
    service = AssetCenter(bundle_service)
    zip_io = AssetCenterZipIo(bundle_service, service)
    entity = service.create_entity({"type": "custom", "name": ENTITY_NAME})
    bundle = bundle_service.get_bundle(require_write=False)

    old_cover = Path(bundle.root_path) / OLD_COVER_REL
    old_cover.parent.mkdir(parents=True, exist_ok=True)
    old_cover.write_bytes(b"old-cover")
    bundle.att_repo.create(
        {
            "entityId": entity["id"],
            "kind": "image",
            "blobPath": OLD_COVER_REL,
            "originalFilename": "old-cover.png",
            "byteSize": 9,
        }
    )
    service.update_entity(
        entity["id"],
        {"metadata": {"note": "keep", "coverBlobPath": OLD_COVER_REL}},
    )

    manifest = {
        "version": MANIFEST_VERSION,
        "id": entity["id"],
        "name": ENTITY_NAME,
        "description": "",
        "type": "custom",
        # ★ 故意不写 metadata：覆盖时 fields_patch 不带 metadata，其余旧值保留
        #（manifest 不带 metadata 时，旧封面不被新附件承载，必须被清掉）。
        "attachments": [
            {
                "path": NEW_ATTACHMENT_REL,
                "originalFilename": NEW_ATTACHMENT_REL,
                "kind": "text",
            }
        ],
    }
    result = zip_io.import_entity(
        _zip_with_manifest(manifest, NEW_ATTACHMENT_REL, b"new-payload"),
        mode="overwrite",
    )

    updated = result["entity"]
    assert updated["metadata"].get("coverBlobPath") is None, (
        "导入覆盖后旧封面已随旧附件被删，coverBlobPath 必须清空"
    )
    assert updated["metadata"].get("note") == "keep", "其它 metadata 键不许被一起清掉"
    assert not old_cover.exists(), "旧封面文件应随旧附件一起清掉"


def test_导入覆盖_manifest带cover_新封面保留_旧封面删(
    bundle_service: AssetCenterBundleOps,
) -> None:
    """P-118b retained 并集：manifest.cover 新写出的 cover.png 必须算“仍被承载”。

    Why 单列：覆盖导入的 cover 是**单独落盘**、不在附件行里；若 `retained` 只收
    新附件行，`_metadata_for_attachment_replace` 会把合法的新封面也当悬空删掉。
    """
    service = AssetCenter(bundle_service)
    zip_io = AssetCenterZipIo(bundle_service, service)
    entity = service.create_entity({"type": "custom", "name": ENTITY_NAME})
    bundle = bundle_service.get_bundle(require_write=False)

    old_cover = Path(bundle.root_path) / OLD_COVER_REL
    old_cover.parent.mkdir(parents=True, exist_ok=True)
    old_cover.write_bytes(b"old-cover")
    bundle.att_repo.create(
        {
            "entityId": entity["id"],
            "kind": "image",
            "blobPath": OLD_COVER_REL,
            "originalFilename": "old-cover.png",
            "byteSize": 9,
        }
    )
    service.update_entity(
        entity["id"],
        {"metadata": {"note": "keep", "coverBlobPath": OLD_COVER_REL}},
    )

    manifest = {
        "version": MANIFEST_VERSION,
        "id": entity["id"],
        "name": ENTITY_NAME,
        "description": "",
        "type": "custom",
        "attachments": [],
        "cover": {"path": "cover.png", "byteSize": len(COVER_BYTES)},
    }
    result = zip_io.import_entity(_zip_with_cover(manifest, COVER_BYTES), mode="overwrite")

    updated = result["entity"]
    new_cover = updated["metadata"].get("coverBlobPath")
    assert isinstance(new_cover, str) and new_cover != "", "manifest.cover 必须落成新封面路径"
    assert new_cover != OLD_COVER_REL
    new_cover_path = Path(bundle.root_path) / new_cover
    assert new_cover_path.is_file(), f"新封面文件不存在：{new_cover!r}"
    assert new_cover_path.read_bytes() == COVER_BYTES
    assert not old_cover.exists(), "旧封面文件应随旧附件一起清掉"

    # 无悬空：封面读取口能解析到同一份新文件。
    cover = service.get_entity_cover_blob(entity["id"])
    assert Path(cover["absPath"]) == new_cover_path
