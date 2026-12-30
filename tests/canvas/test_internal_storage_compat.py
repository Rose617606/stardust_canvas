"""工作区内部存储的单代语义：只认 `.stardust`。"""

from __future__ import annotations

from pathlib import Path

import pytest

from canvas import internal_storage as internal
# 包内私有接缝：只给存储包自用，不是公开导出面。
from canvas.vault_store.legacy_index import _open_index_read_only


def test_primary_directory_resolves(tmp_path: Path) -> None:
    (tmp_path / internal.PRIMARY_INTERNAL_DIR_NAME).mkdir()
    assert internal.resolve_internal_dir(tmp_path) == tmp_path / ".stardust"
    assert internal.resolve_internal_dir(tmp_path, for_write=True) == tmp_path / ".stardust"


def test_other_internal_directory_is_ordinary(tmp_path: Path) -> None:
    """其它目录（含历史版本留下的）按普通目录对待：不识别、不拒绝。"""
    (tmp_path / ".old-internal").mkdir()
    marker = tmp_path / ".old-internal" / "keep.bin"
    marker.write_bytes(b"old")
    assert internal.resolve_internal_dir(tmp_path) == tmp_path / ".stardust"
    assert internal.resolve_internal_dir(tmp_path, for_write=True) == tmp_path / ".stardust"
    assert internal.split_internal_relative_path(".old-internal/keep.bin") is None
    assert internal.is_internal_relative_path(".old-internal/keep.bin") is False
    # 判定不写盘：不造 `.stardust`，其它目录原样。
    assert not (tmp_path / ".stardust").exists()
    assert marker.read_bytes() == b"old"


def test_both_directories_use_stardust_and_ignore_other_internal_dirs(
    tmp_path: Path,
) -> None:
    (tmp_path / ".stardust" / "cache").mkdir(parents=True)
    (tmp_path / ".old-internal" / "cache").mkdir(parents=True)
    (tmp_path / ".old-internal" / "cache" / "old.bin").write_bytes(b"old")
    (tmp_path / ".old-internal" / "cache" / "new.bin").write_bytes(b"old-shadow")
    (tmp_path / ".stardust" / "cache" / "new.bin").write_bytes(b"new")

    assert internal.resolve_internal_dir(tmp_path) == tmp_path / ".stardust"
    assert internal.internal_subpath(tmp_path, "cache", "new.bin") == (
        tmp_path / ".stardust" / "cache" / "new.bin"
    )
    assert internal.internal_subpath(tmp_path, "cache", "new.bin").read_bytes() == b"new"
    # 其它目录里的同名文件不参与读视图。
    shadow = internal.internal_subpath(tmp_path, "cache", "old.bin")
    assert shadow == tmp_path / ".stardust" / "cache" / "old.bin"
    assert not shadow.exists()


def test_absent_directory_resolves_stardust(tmp_path: Path) -> None:
    assert internal.resolve_internal_dir(tmp_path) == tmp_path / ".stardust"
    assert not (tmp_path / ".stardust").exists()


def test_relative_helpers_are_single_generation() -> None:
    assert internal.WRITE_INTERNAL_DIR_NAME == internal.PRIMARY_INTERNAL_DIR_NAME
    assert internal.INTERNAL_DIR_NAMES == (".stardust",)
    assert internal.internal_relative_subpath("cache", "x.bin") == ".stardust/cache/x.bin"
    assert internal.internal_relative_subpaths("cache", "x.bin") == (
        ".stardust/cache/x.bin",
    )
    pattern = internal.internal_relative_path_regex(r"tables/[A-Za-z0-9_-]+\.htable")
    assert pattern.fullmatch(".stardust/tables/abc.htable") is not None
    assert pattern.fullmatch(".other/tables/abc.htable") is None
    assert internal.split_internal_relative_path(".stardust/texts/a.md") == (
        ".stardust",
        "texts/a.md",
    )
    assert internal.split_internal_relative_path(".stardust") == (".stardust", "")
    # 其它目录不是内部路径：不参与白名单/读回退。
    assert internal.split_internal_relative_path(".other/texts/a.md") is None
    assert internal.split_internal_relative_path("other/texts/a.md") is None
    assert internal.is_internal_relative_path(".stardust/anything") is True
    assert internal.is_internal_relative_path(".other/anything") is False
    assert internal.is_internal_relative_path("other/anything") is False


def test_env_reads_only_stardust_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STARDUST_DATA_DIR", "new")
    assert internal.env_value("STARDUST_DATA_DIR") == "new"

    monkeypatch.delenv("STARDUST_DATA_DIR")
    assert internal.env_value("STARDUST_DATA_DIR", default="fallback") == "fallback"
    assert internal.env_value("STARDUST_DATA_DIR") is None
    assert internal.env_value("UNRELATED", environ={"UNRELATED": "keep"}) == "keep"


def test_canvas_reference_parses_stardust_only() -> None:
    assert internal.canvas_reference_payload("stardust-ref:abc") == "abc"
    assert internal.canvas_reference_payload("bogus-ref:abc") is None
    assert internal.canvas_reference_payload("other:abc") is None
    assert internal.canvas_reference_payload(5) is None
    assert internal.build_canvas_reference_uri("abc") == "stardust-ref:abc"


def test_group_execution_accepts_stardust_only() -> None:
    from canvas.group_execution import (
        CANVAS_REFERENCE_PREFIX,
        is_canvas_reference_uri,
        parse_canvas_reference,
    )

    assert CANVAS_REFERENCE_PREFIX == "stardust-ref:"
    assert is_canvas_reference_uri("stardust-ref:abc") is True
    assert is_canvas_reference_uri("bogus-ref:abc") is False
    assert is_canvas_reference_uri("other:abc") is False
    payload = (
        "%7B%22source%22%3A%22project%22%2C%22id%22%3A%22asset-1%22%2C"
        "%22scope%22%3A%22scope-a%22%2C%22name%22%3A%22x.png%22%2C%22kind%22%3A%22image%22%7D"
    )
    assert parse_canvas_reference("stardust-ref:" + payload) is not None
    assert parse_canvas_reference("bogus-ref:" + payload) is None


def test_undo_meta_reads_stardust_name_only(tmp_path: Path) -> None:
    from canvas.undo import (
        META_JSON_NAME,
        META_JSON_NAMES,
        _read_original_path_from_meta,
    )

    assert META_JSON_NAME == ".stardust-meta.json"
    assert META_JSON_NAMES == frozenset({".stardust-meta.json"})
    entry = tmp_path / "entry"
    entry.mkdir()
    (entry / ".other-meta.json").write_text(
        '{"originalPath": "/old/path.txt"}', encoding="utf-8"
    )
    assert _read_original_path_from_meta(str(entry)) is None

    (entry / META_JSON_NAME).write_text(
        '{"originalPath": "/new/path.txt"}', encoding="utf-8"
    )
    assert _read_original_path_from_meta(str(entry)) == "/new/path.txt"


def test_upload_and_export_temp_prefixes_are_single_generation() -> None:
    from canvas.archive_bundler import EXPORT_TEMP_PREFIX, EXPORT_TEMP_PREFIXES
    from canvas.upload_commit import (
        UPLOAD_COMMIT_COPY_TEMP_PREFIX,
        UPLOAD_COMMIT_COPY_TEMP_PREFIXES,
        UPLOAD_STAGING_PREFIXES,
    )
    from canvas.vault_reconcile import make_ignore_matcher

    assert UPLOAD_COMMIT_COPY_TEMP_PREFIX == ".stardust-upload-commit-"
    assert UPLOAD_COMMIT_COPY_TEMP_PREFIXES == (".stardust-upload-commit-",)
    assert UPLOAD_STAGING_PREFIXES == (".stardust/.tmp/uploads/",)
    assert EXPORT_TEMP_PREFIX == ".stardust-export-"
    assert EXPORT_TEMP_PREFIXES == (".stardust-export-",)
    matcher = make_ignore_matcher([])
    assert matcher(".stardust-upload-commit-abc.tmp") is True
    assert matcher(".stardust-export-1-abc.part") is True
    # 其它前缀不被当成临时件识别。
    assert matcher(".other-upload-commit-abc.tmp") is False
    assert matcher(".other-export-1-abc.part") is False


def test_reconcile_ignores_stardust_only(tmp_path: Path) -> None:
    from canvas.vault_reconcile import make_ignore_matcher, read_workspace_ignore_file

    matcher = make_ignore_matcher([])
    assert matcher(".stardust/index.sqlite") is True
    # 其它目录按普通目录对待，不参与恒定排除。
    assert matcher(".old-internal/index.sqlite") is False
    assert matcher("user/notes.md") is False

    workspace = tmp_path / "ws"
    (workspace / ".stardust").mkdir(parents=True)
    (workspace / ".stardust" / "asset-ignore").write_text("*.tmp\n", encoding="utf-8")
    assert read_workspace_ignore_file(workspace) == ["**/*.tmp"]

    (workspace / ".stardust" / "asset-ignore").unlink()
    (workspace / ".old-internal").mkdir()
    (workspace / ".old-internal" / "asset-ignore").write_text(
        "*.bak\n", encoding="utf-8"
    )
    assert read_workspace_ignore_file(workspace) == []


def test_index_read_only_opener_raises(tmp_path: Path) -> None:
    existing = tmp_path / "index.sqlite"
    existing.write_bytes(b"not a database")
    with pytest.raises(RuntimeError):
        _open_index_read_only(existing, workspace_dir=tmp_path)
    with pytest.raises(RuntimeError):
        _open_index_read_only(tmp_path / "missing.sqlite", workspace_dir=tmp_path)
