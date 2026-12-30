"""M6-c 附件与 blob 单元测试：正常 + 边界 + 异常；每条断言在 docstring 里写
「改坏了它会怎么红」。

覆盖：decodeMulterFilename / 物化名三件套 / WorkspacePaths /
服务附件半面 / uploadBlob + appendAttachmentFromWorkspace / multipart 解析器
限额与 transformException 映射。
"""

from __future__ import annotations

import asyncio
import base64
import os
import stat
from pathlib import Path
from typing import Any, AsyncIterator

import pytest

from canvas.asset_center import helpers, multipart_upload, repo
from canvas.asset_center.bundle import AssetCenterBundleOps
from canvas.asset_center.error_envelope import (
    BadRequestError,
    NotFoundError,
    PayloadTooLargeError,
    build_asset_center_error_body,
)
from canvas.asset_center.materialized_names import (
    compute_materialized_names,
    sanitize_materialized_name,
    truncate_to_bytes,
)
from canvas.asset_center.service import AssetCenter
from canvas.asset_center.upload_service import AssetCenterUpload
from canvas.asset_center.workspace_path import WorkspacePaths

# ── decodeMulterFilename ─────────────────────────────────────


def test_decode_form_data_filename_ascii_identity() -> None:
    """改坏：对 ASCII 也做转换 → "a.png" 变乱码，红。"""
    assert helpers.decode_form_data_filename("a.png") == "a.png"


def test_decode_form_data_filename_mojibake_roundtrip() -> None:
    """改坏：截低 8 位丢掉 → 乱码名恢复不回来，红。"""
    # 乱码串 = "测试.png" 的 UTF-8 字节按 latin1 逐字节当码元（编辑器编码无关）
    mojibake = "".join(chr(byte) for byte in "测试.png".encode("utf-8"))
    assert helpers.decode_form_data_filename(mojibake) == "测试.png"


def test_decode_form_data_filename_high_codepoints_truncated() -> None:
    """改坏：不截低 8 位 → 高位码元原样保留，与按 latin1 解码的结果不符，红。"""
    # 测 = U+6D4B → 0x4B 'K'；试 = U+8BD5 → 0xD5（非法 UTF-8 → 替换符）
    assert helpers.decode_form_data_filename("测试") == "K\ufffd"


def test_decode_form_data_filename_invalid_bytes_replacement() -> None:
    """改坏：decode 用 strict → 非法字节抛异常而非替换符，红。"""
    assert helpers.decode_form_data_filename("\u00ff.png") == "\ufffd.png"


def test_decode_form_data_filename_empty() -> None:
    """改坏：空串特判抛错 → 红（空字节序列解码回空串）。"""
    assert helpers.decode_form_data_filename("") == ""


# ── 物化名三件套 ─────────────────────────────────────────────


def test_sanitize_materialized_name_invalid_chars() -> None:
    """改坏：字符类漏掉一个 → 该字符不过清洗，红。"""
    assert sanitize_materialized_name('a/b\\c:d*e?.png') == "a_b_c_d_e_.png"


def test_sanitize_materialized_name_trim_text_not_strip() -> None:
    """改坏：用 str.strip（会剥 U+00A0）→ 全角空格名两侧处理不同，红
    （JS trim 的空白集与 Python strip 不同，M6-a）。"""
    assert sanitize_materialized_name("  x  ") == "x"


def test_sanitize_materialized_name_empty_falls_back() -> None:
    """改坏：空名不兜 "file" → 物化名空串，红。"""
    assert sanitize_materialized_name("") == "file"
    assert sanitize_materialized_name("  ") == "file"


def test_sanitize_materialized_name_nfc() -> None:
    """改坏：NFC 归一删掉 → 分解型文件名两处形态不一致，红。"""
    assert sanitize_materialized_name("e\u0301.png") == "é.png"


def test_truncate_to_bytes_utf8_boundary() -> None:
    """改坏：按字符数截 → 中文名截断点不对（字节≠字符），红。"""
    value = "测" * 100  # 300 UTF-8 字节
    truncated = truncate_to_bytes(value, 255)
    assert len(truncated.encode("utf-8")) <= 255
    assert truncated == "测" * 85  # 85*3=255 整
    assert truncate_to_bytes("abc", 255) == "abc"


def test_compute_materialized_names_dedupe_and_order() -> None:
    """改坏：排序键去掉 ord → 平局时顺序按输入序，与 id 字典序不同，红。"""
    names = compute_materialized_names(
        [
            {"id": "b1", "ord": 0, "originalFilename": "x.png"},
            {"id": "a1", "ord": 0, "originalFilename": "x.png"},
            {"id": "a2", "ord": 1, "originalFilename": "x.PNG"},
        ]
    )
    assert names == {"a1": "x.png", "b1": "x-2.png", "a2": "x-3.PNG"}


def test_compute_materialized_names_no_extension() -> None:
    """改坏：无扩展名时 extname 空串处理错 → "-2" 拼接位置错，红。"""
    names = compute_materialized_names(
        [
            {"id": "a1", "ord": 0, "originalFilename": "file"},
            {"id": "a2", "ord": 1, "originalFilename": "file"},
        ]
    )
    assert names == {"a1": "file", "a2": "file-2"}


# ── WorkspacePaths ─────────────────────────────────────


def test_safe_resolve_normal_and_nested() -> None:
    """改坏：join 换成直接拼接（丢根）→ 相对路径不落根下，红。"""
    service = WorkspacePaths(r"C:\base")
    assert service.safe_resolve("a.png") == r"C:\base\a.png"
    assert service.safe_resolve("x/y.png") == r"C:\base\x\y.png"


def test_safe_resolve_traversal_rejected() -> None:
    """改坏：越界判定删掉 → ../evil 放行（路径逃逸），红。"""
    service = WorkspacePaths(r"C:\base")
    with pytest.raises(BadRequestError) as caught:
        service.safe_resolve("../evil.png")
    assert "检测到路径越界：../evil.png" in str(caught.value.response)


def test_safe_resolve_dotdot_prefix_false_positive() -> None:
    """改坏：startsWith("..") 改成"含 .. 子串" → "..foo.png" 与 "a/../b" 同判，
    红——前缀判据会把真叫 "..foo" 的文件**误伤**（M1 同一判据：一律拒）。"""
    service = WorkspacePaths(r"C:\base")
    with pytest.raises(BadRequestError) as caught:
        service.safe_resolve("..foo.png")
    assert "检测到路径越界：..foo.png" in str(caught.value.response)


def test_safe_resolve_allow_absolute_passthrough() -> None:
    """改坏：绝对路径也走 safe_resolve → 跨盘绝对路径被拒，红。"""
    service = WorkspacePaths(r"C:\base")
    assert service.safe_resolve_allow_absolute(r"D:\elsewhere\x.png") == r"D:\elsewhere\x.png"


def test_safe_resolve_allow_absolute_rooted_gets_cwd_drive() -> None:
    """改坏：js_path_resolve 的驱动补齐删掉 → "/foo" 回 "\\foo" 而不是
    "<盘>:\\foo"，红（node:path win32 resolve 语义）。"""
    service = WorkspacePaths(r"C:\base")
    drive = os.path.splitdrive(os.getcwd())[0]
    assert service.safe_resolve_allow_absolute("/foo") == f"{drive}\\foo"


# ── 服务附件半面 ─────────────────────────────────────────────


@pytest.fixture()
def seeded(tmp_path: Path, monkeypatch: Any) -> Any:
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    bundle_service = AssetCenterBundleOps()
    bundle = bundle_service.get_bundle(require_write=True)
    bundle.ent_repo.create({"type": "custom", "name": "Alpha"})
    return bundle_service, tmp_path / "root"


@pytest.fixture()
def seeded_cap(tmp_path: Path, monkeypatch: Any) -> Any:
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    bundle_service = AssetCenterBundleOps()
    bundle = bundle_service.get_bundle(require_write=True)
    bundle.ent_repo.create({"type": "custom", "name": "Alpha"})
    return bundle_service, tmp_path / "root"


def _make_attachment(bundle_service: Any, root: Path, **overrides: Any) -> dict[str, Any]:
    bundle = bundle_service.get_bundle(require_write=True)
    entity = bundle.ent_repo.list({})[0]
    (root / "attachments").mkdir(parents=True, exist_ok=True)
    (root / "attachments" / "a1.png").write_bytes(b"PNG-BYTES")
    input_: dict[str, Any] = {
        "id": "a1",
        "entityId": entity["id"],
        "kind": "image",
        "blobPath": "attachments/a1.png",
        "originalFilename": "photo.png",
        "byteSize": 9,
        "ord": 0,
    }
    input_.update(overrides)
    return bundle.att_repo.create(input_)


def test_get_attachment_blob_descriptor(seeded: Any) -> None:
    """改坏：contentType 字段名/取值改 → 描述符形状错，红。"""
    bundle_service, root = seeded
    _make_attachment(bundle_service, root)
    blob = AssetCenter(bundle_service).get_attachment_blob("a1")
    assert blob["contentType"] == "image/png"
    assert blob["filename"] == "photo.png"
    assert blob["kind"] == "image"
    assert blob["absPath"] == str(root / "attachments" / "a1.png")


def test_get_attachment_blob_unknown_404(seeded: Any) -> None:
    """改坏：404 的 code 写成 attachment_not_found 之外 → 信封码错，红。"""
    bundle_service, _ = seeded
    with pytest.raises(NotFoundError) as caught:
        AssetCenter(bundle_service).get_attachment_blob("ghost")
    body = build_asset_center_error_body(caught.value)
    assert body["code"] == "attachment_not_found"
    assert body["httpStatus"] == 404


# ── getUploadedBlob ───────────────────────────────────────────


def test_get_uploaded_blob_descriptor_two_keys(seeded: Any) -> None:
    """改坏：多回一个键（contentType/filename/kind）→ 形状与 `get_attachment_blob`
    混同，红。这一格**只有** `{absPath, rootPath}` 两键。"""
    bundle_service, root = seeded
    (root / "attachments").mkdir(parents=True, exist_ok=True)
    (root / "attachments" / "u1.bin").write_bytes(b"BLOB-BYTES")
    blob = AssetCenter(bundle_service).get_uploaded_blob("attachments/u1.bin")
    assert list(blob.keys()) == ["absPath", "rootPath"]
    assert blob["absPath"] == str(root / "attachments" / "u1.bin")
    assert blob["rootPath"] == str(root)


def test_get_uploaded_blob_bundle_missing_404(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：bundle 缺那格回 500 或别的码 → 红。bundle 检查在**解路径之前**，
    句子是不带路径的短句。"""
    root = tmp_path / "no-db-root"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(root))
    with pytest.raises(NotFoundError) as caught:
        AssetCenter(AssetCenterBundleOps()).get_uploaded_blob(
            "attachments/u1.bin"
        )
    assert build_asset_center_error_body(caught.value) == {
        "code": "attachment_file_missing",
        "message": "上传的文件不存在",
        "httpStatus": 404,
    }


def test_get_uploaded_blob_file_missing_404(seeded: Any) -> None:
    """改坏：盘缺那句漏掉 `: <blobPath>` 后缀或换成短句 → 两句混同，红
    （与上一格**同码不同句**）。"""
    bundle_service, _ = seeded
    with pytest.raises(NotFoundError) as caught:
        AssetCenter(bundle_service).get_uploaded_blob("attachments/nope.png")
    assert build_asset_center_error_body(caught.value) == {
        "code": "attachment_file_missing",
        "message": "上传的文件不存在：attachments/nope.png",
        "httpStatus": 404,
    }


def test_get_uploaded_blob_invalid_path_400(seeded: Any) -> None:
    """改坏：越界/不以 attachments/ 开头不拒 → 能读到库外文件，红
    （解析路径经五道字符串闸）。"""
    bundle_service, _ = seeded
    with pytest.raises(BadRequestError) as caught:
        AssetCenter(bundle_service).get_uploaded_blob("../escape.bin")
    assert build_asset_center_error_body(caught.value) == {
        "code": "blob_path_invalid",
        "message": "Invalid blob path: ../escape.bin",
        "httpStatus": 400,
    }


def test_get_uploaded_blob_bundle_check_runs_first(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """★ 顺序判据：**bundle 缺 + 坏路径** ⇒ 回 404「上传的文件不存在」，
    **不是** 400「Invalid blob path」。改坏：把解路径提到 bundle 检查之前 → 这一格红。"""
    root = tmp_path / "no-db-order"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(root))
    with pytest.raises(NotFoundError) as caught:
        AssetCenter(AssetCenterBundleOps()).get_uploaded_blob("../escape.bin")
    assert build_asset_center_error_body(caught.value)["httpStatus"] == 404


def test_get_attachment_detail_key_order(seeded: Any) -> None:
    """改坏：detail 键序重排 → json.dumps 字符串变（出网键序是契约），红。"""
    bundle_service, root = seeded
    _make_attachment(
        bundle_service, root, meta={"user_desc": "u", "prompt": "p"}
    )
    detail = AssetCenter(bundle_service).get_attachment_detail("a1")
    assert list(detail.keys()) == [
        "id", "filename", "path", "kind", "byteSize", "user_desc", "prompt",
    ]
    # path.join 不归一化段内斜杠（blobPath 是 posix 形状）
    assert detail["path"] == os.path.join(str(root), "attachments/a1.png")


def test_get_attachment_detail_no_meta_keys(seeded: Any) -> None:
    """改坏：无 meta 时仍给 user_desc 键（None 值）→ 多键，红（非
    undefined 才给）。"""
    bundle_service, root = seeded
    _make_attachment(bundle_service, root)
    detail = AssetCenter(bundle_service).get_attachment_detail("a1")
    assert list(detail.keys()) == ["id", "filename", "path", "kind", "byteSize"]


def test_lookup_attachment_materialized_path(seeded: Any) -> None:
    """改坏：正则加 ^ 锚 → 带盘符前缀的路径匹配失败，红（正则无锚）。"""
    bundle_service, root = seeded
    entity = bundle_service.get_bundle(require_write=False).ent_repo.list({})[0]
    _make_attachment(
        bundle_service, root, meta={"user_desc": "u", "prompt": "p"}
    )
    service = AssetCenter(bundle_service)
    result = service.lookup_attachment_by_materialized_path(
        f"C:/ws/.stardust/materialized-entities/{entity['id']}/photo.png"
    )
    assert result is not None
    assert result["entityId"] == entity["id"]
    assert result["attachment"]["id"] == "a1"


def test_lookup_attachment_backslash_normalization(seeded: Any) -> None:
    """改坏：先归一斜杠再匹配那行删掉 → 反斜杠路径不命中，红。"""
    bundle_service, root = seeded
    entity = bundle_service.get_bundle(require_write=False).ent_repo.list({})[0]
    _make_attachment(bundle_service, root)
    service = AssetCenter(bundle_service)
    result = service.lookup_attachment_by_materialized_path(
        f".stardust\\materialized-entities\\{entity['id']}\\photo.png"
    )
    assert result is not None


def test_lookup_attachment_misses_return_none(seeded: Any) -> None:
    """改坏：形状不匹配回 404 抛错 → 恒 200 契约破（未命中回 None），红。"""
    bundle_service, _ = seeded
    service = AssetCenter(bundle_service)
    assert service.lookup_attachment_by_materialized_path("assets/x.png") is None
    assert (
        service.lookup_attachment_by_materialized_path(
            ".stardust/materialized-entities/ghost/photo.png"
        )
        is None
    )


def test_patch_prompt_fills_only_when_empty(seeded: Any) -> None:
    """改坏：已有时覆盖 → 第二次调用后 prompt 变（已有值静默不动），红。"""
    bundle_service, root = seeded
    _make_attachment(bundle_service, root, meta={"prompt": "已有"})
    service = AssetCenter(bundle_service)
    updated = service.patch_attachment_prompt_if_empty("a1", "  新  ")
    assert updated["meta"]["prompt"] == "已有"


def test_patch_prompt_fills_and_trims(seeded: Any) -> None:
    """改坏：trim 用 str.strip → JS trim 与 Python strip 空白集不同（U+00A0），红。"""
    bundle_service, root = seeded
    _make_attachment(bundle_service, root)
    service = AssetCenter(bundle_service)
    updated = service.patch_attachment_prompt_if_empty("a1", "  新提示  ")
    assert updated["meta"]["prompt"] == "新提示"


def test_patch_prompt_blank_rejected(seeded: Any) -> None:
    """改坏：空白检查删掉 → 空 prompt 落库，红。"""
    bundle_service, root = seeded
    _make_attachment(bundle_service, root)
    with pytest.raises(BadRequestError) as caught:
        AssetCenter(bundle_service).patch_attachment_prompt_if_empty(
            "a1", "   "
        )
    assert "prompt body must be non-empty" in str(caught.value.response)


def test_patch_prompt_unknown_404_plain_string(seeded: Any) -> None:
    """改坏：404 用对象信封而非纯字符串 → code 变 entity_not_found 的
    message 形状不同，红（错误体是纯字符串）。"""
    bundle_service, _ = seeded
    with pytest.raises(NotFoundError) as caught:
        AssetCenter(bundle_service).patch_attachment_prompt_if_empty(
            "ghost", "x"
        )
    body = build_asset_center_error_body(caught.value)
    assert body == {
        "code": "entity_not_found",
        "message": "附件 ghost 不存在",
        "httpStatus": 404,
    }


def test_get_attachment_by_id_and_find_entity(seeded: Any) -> None:
    """改坏：读路径用 require_write=True → 无库时凭空建库，红
    （Why：只读路径永不建库）。"""
    bundle_service, root = seeded
    _make_attachment(bundle_service, root)
    service = AssetCenter(bundle_service)
    assert service.get_attachment_by_id("a1") is not None
    assert service.get_attachment_by_id("ghost") is None
    assert service.find_entity_by_id("ghost") is None
    entity = bundle_service.get_bundle(require_write=False).ent_repo.list({})[0]
    # get() 是全投影（row_to_entity），list() 是 summary 投影——形状不同，
    # find_entity_by_id 走 get 投影
    full_entity = bundle_service.get_bundle(require_write=False).ent_repo.get(
        entity["id"]
    )
    assert service.find_entity_by_id(entity["id"]) == full_entity


# ── uploadBlob ───────────────────────────────────────────────


def _tmp_file(root: Path, name: str, content: bytes) -> Any:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)

    class _MulterFile:
        fieldname = "file"
        originalname = "a.png"
        encoding = "7bit"
        mimetype = "application/octet-stream"
        size = len(content)
        filename = name

        def __init__(self) -> None:
            self.path = str(path)

    return _MulterFile(), path


def test_upload_blob_moves_into_pool_and_cleans_tmp(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """改坏：finally 的 tmp unlink 删掉 → 池外残留 tmp 文件，红。"""
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    bundle_service = AssetCenterBundleOps()
    bundle_service.get_bundle(require_write=True)
    file, tmp_path_file = _tmp_file(tmp_path, "incoming.bin", b"PNG-CONTENT")
    result = AssetCenterUpload(
        bundle_service, AssetCenter(bundle_service)
    ).upload_blob(file, None)
    assert result["kind"] == "image"
    assert result["originalFilename"] == "a.png"
    assert result["byteSize"] == len(b"PNG-CONTENT")
    blob_on_disk = tmp_path / "root" / result["blobPath"]
    assert blob_on_disk.read_bytes() == b"PNG-CONTENT"
    assert not tmp_path_file.exists()


def test_upload_blob_kind_uninferrable(seeded: Any) -> None:
    """改坏：kind 推不出时不抛 400 → 表外扩展进池，红。"""
    bundle_service, root = seeded
    file, _ = _tmp_file(root, "in.bin", b"X")
    file.originalname = "bogus.xyz"
    with pytest.raises(BadRequestError) as caught:
        AssetCenterUpload(
            bundle_service, AssetCenter(bundle_service)
        ).upload_blob(file, None)
    assert caught.value.response["code"] == "attachment_kind_uninferred"


def test_upload_blob_exdev_falls_back_to_copy(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：EXDEV 分支删掉 → 跨卷 rename 失败时上传整个挂掉，红
    （copyFile 回退）。"""
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    bundle_service = AssetCenterBundleOps()
    bundle_service.get_bundle(require_write=True)
    file, tmp_path_file = _tmp_file(tmp_path, "incoming.bin", b"DATA")
    service = AssetCenterUpload(
        bundle_service, AssetCenter(bundle_service)
    )

    import canvas.asset_center.upload_service as upload_module

    def fake_replace(source: str, target: str) -> None:
        # errno 18 = EXDEV、winerror 17 = ERROR_NOT_SAME_DEVICE（两判据都命中）
        raise OSError(18, "cross-device link", None, 17)

    monkeypatch.setattr(upload_module.os, "replace", fake_replace)
    result = service.upload_blob(file, None)
    blob_on_disk = tmp_path / "root" / result["blobPath"]
    assert blob_on_disk.read_bytes() == b"DATA"  # copyFile 回退后字节在池里
    assert not tmp_path_file.exists()  # finally 的 tmp 清理照跑


def test_upload_blob_tmp_missing_raises(seeded: Any) -> None:
    """改坏：rename 的 OSError 吞掉 → 缺 tmp 也"成功"，红（原样重新抛出）。"""
    bundle_service, root = seeded
    file, _ = _tmp_file(root, "incoming.bin", b"X")
    os.unlink(file.path)
    with pytest.raises(OSError):
        AssetCenterUpload(
            bundle_service, AssetCenter(bundle_service)
        ).upload_blob(file, None)


# ── appendAttachmentFromWorkspace ────────────────────────────


def _append_service(
    tmp_path: Path, monkeypatch: Any, **service_args: Any
) -> tuple[AssetCenterUpload, Path]:
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    bundle_service = AssetCenterBundleOps()
    bundle = bundle_service.get_bundle(require_write=True)
    bundle.ent_repo.create({"type": "custom", "name": "Alpha"})
    entity = bundle.ent_repo.list({})[0]
    workspace_dir = tmp_path / "ws"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    assets = service_args.pop("assets", _NoopAssetsForTest())
    workspace = service_args.pop(
        "workspace", WorkspacePaths(str(workspace_dir))
    )
    service = AssetCenterUpload(
        bundle_service,
        AssetCenter(bundle_service),
        assets=assets,
        workspace_path=workspace,
        **service_args,
    )
    return service, entity, workspace_dir, bundle_service


class _NoopAssetsForTest:
    def get_by_path(self, rel_path: str) -> None:
        return None


def test_append_from_workspace_absolute_path(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：copyfile 换成 rename → 工作区原件消失，红（Why：原件必须留原地）。"""
    service, entity, workspace_dir, _ = _append_service(tmp_path, monkeypatch)
    source = workspace_dir / "pic.png"
    source.write_bytes(b"SRC-PNG")
    attachment = service.append_attachment_from_workspace(
        entity["id"], {"absolutePath": str(source)}
    )
    assert attachment["kind"] == "image"
    assert attachment["originalFilename"] == "pic.png"
    assert source.exists()  # 原件保留
    root = tmp_path / "root"
    pool_file = root / attachment["blobPath"]
    assert pool_file.read_bytes() == b"SRC-PNG"


def test_append_from_workspace_vault_prompt_enrichment(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """改坏：vault 富化改成抛错即失败 → best-effort 契约破（warn 后继续），红。"""

    class _Vault:
        def get_by_path(self, rel_path: str) -> Any:
            return {"metadata": {"prompt": "生成提示词"}}

    service, entity, workspace_dir, _ = _append_service(
        tmp_path, monkeypatch, assets=_Vault()
    )
    source = workspace_dir / "pic.png"
    source.write_bytes(b"X")
    attachment = service.append_attachment_from_workspace(
        entity["id"], {"workspaceRelPath": "pic.png"}
    )
    assert attachment["meta"]["prompt"] == "生成提示词"


def test_append_from_workspace_vault_failure_warns(
    tmp_path: Path, monkeypatch: Any, caplog: Any
) -> None:
    """改坏：vault 异常不记 warn → 静默失败（禁止静默失败），红。"""

    class _BrokenVault:
        def get_by_path(self, rel_path: str) -> Any:
            raise ValueError("vault down")

    service, entity, workspace_dir, _ = _append_service(
        tmp_path, monkeypatch, assets=_BrokenVault()
    )
    source = workspace_dir / "pic.png"
    source.write_bytes(b"X")
    attachment = service.append_attachment_from_workspace(
        entity["id"], {"workspaceRelPath": "pic.png"}
    )
    assert "meta" not in attachment or "prompt" not in attachment["meta"]
    assert "vault lookup failed" in caplog.text


def test_append_from_workspace_traversal_rejected(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """改坏：越界分支吞掉 → 工作区外文件进池，红。"""
    service, entity, _, _ = _append_service(tmp_path, monkeypatch)
    with pytest.raises(BadRequestError) as caught:
        service.append_attachment_from_workspace(
            entity["id"], {"workspaceRelPath": "../outside.png"}
        )
    assert "Invalid workspaceRelPath: 检测到路径越界" in str(
        caught.value.response
    )


def test_append_from_workspace_neither_path_400(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：两参都缺时不抛 → 空体落不了源，红。"""
    service, entity, _, _ = _append_service(tmp_path, monkeypatch)
    with pytest.raises(BadRequestError) as caught:
        service.append_attachment_from_workspace(entity["id"], {})
    assert "Either absolutePath or workspaceRelPath is required" in str(
        caught.value.response
    )


def test_append_from_workspace_unknown_entity_404(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：404 文案少 entity id → 消息形状错，红。"""
    service, _, workspace_dir, _ = _append_service(tmp_path, monkeypatch)
    with pytest.raises(NotFoundError) as caught:
        service.append_attachment_from_workspace(
            "ghost", {"absolutePath": str(workspace_dir / "x.png")}
        )
    assert "实体 ghost 不存在" in str(caught.value.response)


def test_append_from_workspace_no_wiring_plain_error(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """改坏：未注入 workspacePath 时回 400 → 是纯 Error（500），红。"""
    service, entity, _, _ = _append_service(
        tmp_path, monkeypatch, workspace=None
    )
    with pytest.raises(ValueError) as caught:
        service.append_attachment_from_workspace(
            entity["id"], {"absolutePath": "C:/x.png"}
        )
    assert "requires a workspace path service and an asset-domain service" in str(caught.value)


def test_append_from_workspace_cap_is_infinity(seeded_cap: Any) -> None:
    """改坏：max_attachments_for_type 改成有限值 → 恒 Infinity 的语义破
    （恒回 Infinity——cap 校验是死代码），红。"""
    bundle_service, root = seeded_cap
    bundle = bundle_service.get_bundle(require_write=True)
    entity = bundle.ent_repo.list({})[0]
    for index in range(20):
        bundle.att_repo.create(
            {
                "id": f"cap{index}",
                "entityId": entity["id"],
                "kind": "image",
                "blobPath": f"attachments/cap{index}.png",
                "originalFilename": f"c{index}.png",
                "byteSize": 1,
                "ord": index,
            }
        )
    from canvas.asset_center.attachment_validator import (
        max_attachments_for_type,
        validate_attachment_count,
    )

    assert max_attachments_for_type("custom") == float("inf")
    assert validate_attachment_count("custom", 20, 1) == {"ok": True}


def test_create_entity_from_paths_relative_workspace_root_enriches(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """改坏：js_path_resolve 的「裸相对 → cwd 拼接」删掉 → 相对
    workspaceRootForVault 的富化静默失效（M6-c：裸相对须按 cwd 解析成绝对；
    直接返回裸相对 → startswith 恒假），红。"""
    seen_rel_paths: list[str] = []

    class _Vault:
        def get_by_path(self, rel_path: str) -> Any:
            seen_rel_paths.append(rel_path)
            return {"metadata": {"prompt": "PROMPT-FROM-VAULT"}}

    monkeypatch.chdir(tmp_path)  # cwd = 源文件所在根（相对路径按 cwd 解析）
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    bundle_service = AssetCenterBundleOps()
    bundle_service.get_bundle(require_write=True)
    source = tmp_path / "relvault" / "x.png"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"X")
    upload_service = AssetCenterUpload(
        bundle_service,
        AssetCenter(bundle_service),
        assets=_Vault(),
    )
    entity = upload_service.create_entity_from_paths(
        {
            "type": "custom",
            "name": "rel",
            "files": [{"absolutePath": str(source)}],
            "workspaceRootForVault": "relvault",
        }
    )
    bundle = bundle_service.get_bundle(require_write=False)
    attachment = bundle.att_repo.list_by_entity(entity["id"])[0]
    assert attachment["meta"]["prompt"] == "PROMPT-FROM-VAULT"
    assert seen_rel_paths == ["x.png"]  # wsRoot 绝对化后相对化出的路径


# ── multipart 解析器（限额 + transformException）────────────────


async def _chunks(body: bytes, size: int = 65536) -> AsyncIterator[bytes]:
    for offset in range(0, len(body), size):
        yield body[offset : offset + size]


def _run_parser(body: bytes, content_type: str, has_body: bool = True) -> Any:
    return asyncio.run(
        multipart_upload.parse_multipart_upload(
            content_type, has_body, _chunks(body)
        )
    )


def _multipart(parts: list[bytes], boundary: str = "----m6c") -> bytes:
    body = b""
    for part in parts:
        body += b"--" + boundary.encode() + b"\r\n" + part + b"\r\n"
    return body + b"--" + boundary.encode() + b"--\r\n"


def _file_part(name: str, filename: str, content: bytes) -> bytes:
    return (
        f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n".encode() + content
    )


def test_multipart_skip_non_multipart() -> None:
    """改坏：非 multipart 报错 → multipart 直接跳过（控制器 400），红。"""
    outcome = _run_parser(b'{"a":1}', "application/json")
    assert outcome.file is None and outcome.error is None


def test_multipart_boundary_not_found_maps_to_400() -> None:
    """改坏：boundary 缺失按 500 → transformException 的表漏一条，红。"""
    outcome = _run_parser(b"garbage", "multipart/form-data")
    assert outcome.error is not None
    exception = multipart_upload.upload_error_to_exception(outcome.error)
    assert isinstance(exception, BadRequestError)
    assert exception.response == "Multipart: Boundary not found"


def test_multipart_unexpected_file_field_400() -> None:
    """改坏：LIMIT_UNEXPECTED_FILE 不进 400 映射 → 断言红（C7 起并入 400 族，
    400 文案带 field 拼接）。"""
    body = _multipart([_file_part("other", "a.png", b"X")])
    outcome = _run_parser(body, "multipart/form-data; boundary=----m6c")
    assert outcome.error is not None
    assert outcome.error.message == "非预期的文件字段"
    assert outcome.error.field_name == "other"
    exception = multipart_upload.upload_error_to_exception(outcome.error)
    assert isinstance(exception, BadRequestError)
    assert exception.response == "非预期的文件字段 - other"


def test_multipart_two_files_400() -> None:
    """改坏：files 限额忘判 → 第二个文件也进池，红。"""
    body = _multipart([_file_part("file", "a.png", b"X"), _file_part("file", "b.png", b"Y")])
    outcome = _run_parser(body, "multipart/form-data; boundary=----m6c")
    assert outcome.error is not None
    assert outcome.error.code == "LIMIT_FILE_COUNT"
    exception = multipart_upload.upload_error_to_exception(outcome.error)
    assert isinstance(exception, BadRequestError)
    assert exception.response == "文件过多"
    # 第一个文件已完成落盘（file 与 error 同在）
    assert outcome.file is not None
    assert outcome.file.size == 1


def test_multipart_file_size_limit_413(monkeypatch: Any) -> None:
    """改坏：上限检查的 +1 算术错 → 恰好超限一格漏判，红（解析器的文件大小
    上限 = 用户上限 + 1）。"""
    monkeypatch.setattr(multipart_upload, "_MULTIPART_FILE_SIZE_LIMIT", 4 + 1)
    body = _multipart([_file_part("file", "v.mp4", b"ABCDE")])  # 5 字节 > 4
    outcome = _run_parser(body, "multipart/form-data; boundary=----m6c")
    assert outcome.error is not None
    assert outcome.error.code == "LIMIT_FILE_SIZE"
    exception = multipart_upload.upload_error_to_exception(outcome.error)
    assert isinstance(exception, PayloadTooLargeError)
    assert exception.response == "文件过大"
    # 与"恰好不超"的边界对照：4 字节不触发
    body_ok = _multipart([_file_part("file", "v.mp4", b"ABCD")])
    outcome_ok = _run_parser(body_ok, "multipart/form-data; boundary=----m6c")
    assert outcome_ok.error is None and outcome_ok.file is not None


def test_multipart_fields_limit_400() -> None:
    """改坏：fields 计数从 0 起而不是比较时机错 → 65 个字段不报错，红。"""
    body = _multipart(
        [
            f'Content-Disposition: form-data; name="f{i}"\r\n\r\nv'.encode()
            for i in range(65)
        ]
    )
    outcome = _run_parser(body, "multipart/form-data; boundary=----m6c")
    assert outcome.error is not None
    assert outcome.error.message == "字段过多"


def test_multipart_field_value_limit_400_with_field() -> None:
    """改坏：LIMIT_FIELD_VALUE 不带 field 名 → 400 文案少 " - note" 后缀，红。"""
    body = _multipart(
        [
            'Content-Disposition: form-data; name="note"\r\n\r\n'.encode()
            + b"v" * (1024 * 1024 + 1)
        ]
    )
    outcome = _run_parser(body, "multipart/form-data; boundary=----m6c")
    assert outcome.error is not None
    exception = multipart_upload.upload_error_to_exception(outcome.error)
    assert isinstance(exception, BadRequestError)
    assert exception.response == "字段值过长 - note"


def test_multipart_missing_epilogue_error() -> None:
    """改坏：EOF 没结语当正常收尾 → "表单意外结束" 这一格漏判，红。"""
    body = b"--" + b"----m6c" + b"\r\n" + _file_part("file", "x.png", b"zz") + b"\r\n"
    outcome = _run_parser(body, "multipart/form-data; boundary=----m6c")
    assert outcome.error is not None
    assert outcome.error.message == "表单意外结束"
    assert outcome.file is None  # multipart 中止时移除已上传文件
    exception = multipart_upload.upload_error_to_exception(outcome.error)
    assert isinstance(exception, BadRequestError)
    assert exception.response == "Multipart: 表单意外结束"


def test_multipart_malformed_header_400() -> None:
    """改坏：坏头不报错 → 畸形部件静默跳过，红。"""
    body = _multipart(
        [b"GARBAGE-NO-COLON\r\n\r\nzz", _file_part("file", "a.png", b"y")]
    )
    outcome = _run_parser(body, "multipart/form-data; boundary=----m6c")
    assert outcome.error is not None
    exception = multipart_upload.upload_error_to_exception(outcome.error)
    assert isinstance(exception, BadRequestError)
    assert exception.response == "Multipart: 部件头格式非法"


def test_multipart_unsupported_content_type_raw_500() -> None:
    """改坏：multipart/mixed 映射成 400 → 纯 Error 漏过 → 500，红。"""
    outcome = _run_parser(b"zz", "multipart/mixed; boundary=----m6c")
    assert outcome.error is not None
    assert outcome.error.message.startswith("Unsupported content type:")
    exception = multipart_upload.upload_error_to_exception(outcome.error)
    assert not isinstance(
        exception, (BadRequestError, PayloadTooLargeError)
    )


def test_multipart_utf8_filename_chain() -> None:
    """改坏：文件名不经 decodeFormDataName → %22 序列不恢复，红。"""
    body = _multipart([_file_part("file", "a%22b.png", b"zz")])
    outcome = _run_parser(body, "multipart/form-data; boundary=----m6c")
    assert outcome.file is not None
    assert outcome.file.originalname == 'a"b.png'


def test_multipart_has_body_false_skips() -> None:
    """改坏：hasBody 判据删掉 → 无 content-length 的请求也被解析，红
    （无体请求直接跳过）。"""
    body = _multipart([_file_part("file", "a.png", b"zz")])
    outcome = asyncio.run(
        multipart_upload.parse_multipart_upload(
            "multipart/form-data; boundary=----m6c", False, _chunks(body)
        )
    )
    assert outcome.file is None and outcome.error is None


def test_multipart_false_boundary_truncates_file() -> None:
    """改坏：假边界（模式后非 CRLF/--）不截断 → 文件字节数不为 2，红。"""
    body = _multipart(
        [
            'Content-Disposition: form-data; name="file"; filename="x.png"\r\n'
            'Content-Type: application/octet-stream\r\n\r\n'
            'AA\r\n------m6cXYZ\r\nBB'.encode()
        ]
    )
    outcome = _run_parser(body, "multipart/form-data; boundary=----m6c")
    assert outcome.file is not None
    assert outcome.file.size == 2  # 假边界处截断
