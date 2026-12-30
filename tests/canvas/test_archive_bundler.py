r"""项目归档打包器／解包器（被测件：`src/canvas/archive_bundler.py`）。

## 期望值从哪来

期望值逐条对应被测件的常量与函数：常量表、排除清单、错误文案与键序都钉在
`src/canvas/archive_bundler.py` 的同名常量上；导出／导入语义由
`export_project_to_zip`、`import_project_from_zip`、`extract_zip_safe`、
`extract_archive`、`sanitize_rel_posix_for_fs`、`rewrite_references`、
`post_vault_path_rewrite`、`rematerialize_aliases` 承担。

⚠️ 本文件只钉**服务层**（`src/canvas/archive_bundler.py`）；两条 zip 路由在
`src/server/routers/project_archive.py`，用例也在本文件。
⚠️ 被测件本身**不含任何 `sqlite3.connect`**：开库口一律经
`src/canvas/vault_archive.py` 与 `src/canvas/vault_store/path_rewrite.py`
（仓级 AST 闸 `tests/canvas/test_vault_store_handle_gate.py` 罩着 `src/canvas/**/*.py`）。
测试件不在扫描面上，所以本文件自己仍可直接开库对表。

## 服务层约定

- **无取消通道**：服务层没有取消调用方 ⇒ 导出没有取消路径。
- **无 HTTP 自调**：服务层直调 `src/canvas/vault_archive.py` 与
  `src/canvas/vault_store/path_rewrite.py` 的现成函数。
- **`destPath` / `destDir` 缺省**：缺省落点定为"工作区同级目录"。
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import stat as stat_module
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas import archive_bundler, internal_storage
from canvas.service import Canvas
from server.routers.project_archive import router as project_archive_router

logger = logging.getLogger("test.archive_bundler")

# 定死"此刻"：UTC 三位毫秒的 ISO 字符串形状。
FIXED_UTC = datetime(2026, 10, 1, 8, 12, 37, 123000, tzinfo=timezone.utc)

# ★ P-133：生成结果缓存的四件（主库 ＋ 三个伴生文件）。测试侧独立钉字面值，
# 不复用实现侧常量——实现与测试各自持有同一份契约，改错一边另一边才咬得出来。
GENERATION_CACHE_SUBPATHS = (
    ".stardust/generation-cache.sqlite",
    ".stardust/generation-cache.sqlite-wal",
    ".stardust/generation-cache.sqlite-shm",
    ".stardust/generation-cache.sqlite-journal",
)


# ══════════════════════════════════════════════════════════════════════
# 夹具与助手
# ══════════════════════════════════════════════════════════════════════


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """真工作区（`.stardust/index.sqlite` 真开库）——导出器要真快照。"""
    root = tmp_path / "ws"
    root.mkdir()
    Canvas(root / "canvas.json")  # 开库即建 .stardust/index.sqlite（真库，不是桩）
    return root


@pytest.fixture
def service(workspace: Path) -> Canvas:
    """与 `workspace` 同根的服务实例（不显式关，靠进程回收）。"""
    return Canvas(workspace / "canvas.json")


@pytest.fixture
def client(service: Canvas) -> Iterator[TestClient]:
    """裸 `FastAPI()` 自挂 router（接线归调度者；夹具只测路由体）。"""
    app = FastAPI()
    app.state.canvas_service = service
    app.include_router(project_archive_router)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def _make_junction(link: Path, target: Path) -> bool:
    """Windows 目录联结（不需要开发者模式）——`os.symlink` 在本机要提权。

    `_looks_like_symlink` 认 reparse tag（与 `src/canvas/upload_commit.py` 的
    `_is_symlink_stat` 同一判据），联结正好命中。
    建不出来（非 Windows／无 cmd）回 `False`，调用方 `pytest.skip`。
    """
    if os.name != "nt":
        return False
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0 and link.exists()


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@pytest.fixture
def poison_scandir(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """把指定目录的 `readdir` 弄成读不了——用来钉 **fail-closed** 那两格。

    Why 注入而不是改 ACL：Windows 上把目录设成不可读要动 ACL（还会被继承规则反咬），
    注入是**确定性**的、也只在这条用例内生效。被注入的是 `os.scandir` 本尊，
    `archive_bundler` 调的就是它——**不是给被测件开后门**。
    """
    real_scandir = os.scandir
    poison: dict[str, str] = {"path": ""}

    def _scandir(path: Any = ".", *args: Any, **kwargs: Any) -> Any:
        if poison["path"] and os.path.abspath(os.fspath(path)) == poison["path"]:
            raise PermissionError(13, "Access is denied", os.fspath(path))
        return real_scandir(path, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", _scandir)
    return poison


# ══════════════════════════════════════════════════════════════════════
# 常量表
# ══════════════════════════════════════════════════════════════════════


def test_常量表逐字固定() -> None:
    assert archive_bundler.ARCHIVE_MAGIC == "stardust-project"
    assert archive_bundler.MANIFEST_NAME == "manifest.json"
    assert archive_bundler.MANIFEST_VERSION == 2
    assert archive_bundler.ARCHIVE_FORMAT_DEDUP == 2
    assert archive_bundler.MAX_MANIFEST_BYTES == 1 * 1024 * 1024
    assert archive_bundler.OPENCODE_PAYLOAD_NAME == ".hub/opencode-export.json"
    assert archive_bundler.MAX_OPENCODE_PAYLOAD_BYTES == 256 * 1024 * 1024
    assert archive_bundler.ALIASES_NAME == ".hub/aliases.json"
    assert archive_bundler.MAX_ALIASES_BYTES == 4 * 1024 * 1024
    assert archive_bundler.DEDUP_MIN_BYTES == 256
    assert archive_bundler.SELF_HASH_MAX_BYTES == 32 * 1024 * 1024
    assert archive_bundler.EOCD_SIGNATURE == b"PK\x05\x06"
    assert archive_bundler.EOCD_SCAN_BYTES == 70 * 1024
    assert archive_bundler.DISK_SPACE_MARGIN_BYTES == 64 * 1024 * 1024
    assert archive_bundler.STAGING_STALE_MS == 24 * 60 * 60 * 1000
    assert archive_bundler.PROJECT_DIR_NAME_MAX_CHARS == 20
    assert archive_bundler.PROJECTS_STAGING_DIR_NAME == ".staging"
    assert archive_bundler.VAULT_SLOT_NAME == (
        f"{internal_storage.WRITE_INTERNAL_DIR_NAME}/index.sqlite"
    )


def _internal_dir(suffix: str) -> tuple[str, ...]:
    """内部相对片段在当前目录名下的写法（测试侧独立钉字面值）。"""
    return (f".stardust/{suffix}",)


def test_三张清单条目数与内容逐条() -> None:
    """`EXCLUDED_NAMES` 12 项、`EXCLUDED_SUBPATHS` 18 项（内部片段只在 `.stardust`
    下展开）、`EXPORT_LIVE_ONLY_SUBPATHS` 一项、`STORE_ONLY_EXTENSIONS` 28 项。"""
    assert archive_bundler.EXCLUDED_NAMES == frozenset(
        {
            "node_modules",
            ".git",
            ".DS_Store",
            ".cache",
            ".turbo",
            "dist",
            "build",
            "coverage",
            ".next",
            ".vite",
            "__pycache__",
            ".venv",
        }
    )
    assert archive_bundler.EXCLUDED_SUBPATHS == (
        ".opencode/cache",
        ".opencode/logs",
        *_internal_dir("cache"),
        *_internal_dir("logs"),
        *_internal_dir("index.sqlite-wal"),
        *_internal_dir("index.sqlite-shm"),
        *_internal_dir("index.sqlite-journal"),
        *_internal_dir("generation-cache.sqlite"),
        *_internal_dir("generation-cache.sqlite-wal"),
        *_internal_dir("generation-cache.sqlite-shm"),
        *_internal_dir("generation-cache.sqlite-journal"),
        *_internal_dir(".tmp"),
        *_internal_dir("text-versions/.tmp"),
        *_internal_dir(".thumbnails"),
        *_internal_dir(".video-streams"),
        *_internal_dir("trash"),
        "logs",
    )
    assert archive_bundler.EXPORT_LIVE_ONLY_SUBPATHS == _internal_dir("index.sqlite")
    assert archive_bundler.STORE_ONLY_EXTENSIONS == frozenset(
        {
            ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".heic", ".heif",
            ".mp4", ".m4v", ".mov", ".webm", ".mkv",
            ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac",
            ".zip", ".gz", ".zst", ".br", ".7z", ".rar", ".jar",
            ".woff", ".woff2",
        }
    )


# ══════════════════════════════════════════════════════════════════════
# 排除判据
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("rel_posix", "expected"),
    [
        ("", False),  # 空路径直接放行
        ("node_modules", True),
        ("a/node_modules/b.js", True),  # 逐段命中，不是前缀
        ("node_modulesx", False),  # 整段比对
        ("deep/.venv/lib/x", True),
        ("logs", True),  # 第 13 条子路径
        ("logs2", False),  # 必须带 `logs/` 前缀才算
        ("logs/opencode-trace-1.jsonl", True),
        ("other/logs", False),  # 子路径是相对项目根的**等值或前缀**
        (".stardust/.tmp/x", True),
        (".old-internal/.tmp/x", False),  # 其它目录不是特殊排除项
        (".stardust/text-versions/.tmp/a", True),
        (".old-internal/text-versions/.tmp/a", False),
        (".stardust/text-versions/objects/a.bin", False),  # 成品随包
        (".old-internal/text-versions/objects/a.bin", False),
        (".stardust/.tmp2/x", False),
        (".old-internal/.tmp2/x", False),
        (".stardust/index.sqlite-wal", True),
        (".old-internal/index.sqlite-wal", False),
        (".stardust/index.sqlite", False),  # 导入剪枝判据**不含**活库那条（判据分家）
        (".old-internal/index.sqlite", False),
        ("sub/.git/config", True),
    ],
)
def test_is_archive_junk_逐段与子路径(rel_posix: str, expected: bool) -> None:
    assert archive_bundler.is_archive_junk(rel_posix) is expected


@pytest.mark.parametrize(
    ("rel_posix", "expected"),
    [
        ("", False),
        (".stardust/index.sqlite", True),  # `EXPORT_LIVE_ONLY_SUBPATHS`
        (".old-internal/index.sqlite", False),  # 其它目录不是活库槽
        (".stardust/index.sqlite-wal", True),  # 走子路径那条，不是活库那条
        ("node_modules/a", True),
        ("canvas.json", False),
    ],
)
def test_is_excluded_多一条活库(rel_posix: str, expected: bool) -> None:
    assert archive_bundler.is_excluded(rel_posix) is expected


@pytest.mark.parametrize("rel_posix", GENERATION_CACHE_SUBPATHS)
def test_生成缓存四件_导出与导入同排(rel_posix: str) -> None:
    """★ P-133：生成结果缓存（主库 ＋ `-wal`/`-shm`/`-journal`）是派生件。

    导出判据 `is_excluded` 与导入剪枝判据 `is_archive_junk` 共用 `EXCLUDED_SUBPATHS`
    ⇒ 两个方向同时命中（旧包里带过的缓存，解包时也会被剪掉）。
    """
    assert archive_bundler.is_excluded(rel_posix) is True
    assert archive_bundler.is_archive_junk(rel_posix) is True


def test_matches_any_subpath_等值或前缀加斜杠() -> None:
    subpaths = ("a/b", "c")
    assert archive_bundler.matches_any_subpath("a/b", subpaths) is True
    assert archive_bundler.matches_any_subpath("a/b/c", subpaths) is True
    assert archive_bundler.matches_any_subpath("a/bc", subpaths) is False
    assert archive_bundler.matches_any_subpath("c", subpaths) is True
    assert archive_bundler.matches_any_subpath("", subpaths) is False


@pytest.mark.parametrize(
    ("rel_posix", "expected"),
    [
        ("a.png", True),
        ("a/b.MP4", True),  # 扩展名比较不分大小写
        ("a.woff2", True),
        ("a.txt", False),
        ("a", False),
        (".png", False),  # 点文件没有扩展名
        ("a.tar.gz", True),
        ("dir.with.dots/file", False),  # 扩展名只看最后一段
    ],
)
def test_should_store_uncompressed(rel_posix: str, expected: bool) -> None:
    assert archive_bundler.should_store_uncompressed(rel_posix) is expected


# ══════════════════════════════════════════════════════════════════════
# 收集与哈希
# ══════════════════════════════════════════════════════════════════════


def test_collect_files_递归序与排除与跳连接(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    _write(root / "keep.txt", b"k")
    _write(root / "sub" / "deep.txt", b"d")
    _write(root / ".stardust" / "keep.json", b"{}")
    _write(root / "node_modules" / "skip.js", b"s")
    _write(root / ".stardust" / "index.sqlite", b"live")
    _write(root / "logs" / "trace.jsonl", b"t")

    collected = archive_bundler.collect_files(str(root), logger)
    by_rel = {item["relPosix"]: item for item in collected}
    assert set(by_rel) == {"keep.txt", "sub/deep.txt", ".stardust/keep.json"}
    assert by_rel["keep.txt"]["size"] == 1
    assert by_rel["keep.txt"]["absPath"] == str(root / "keep.txt")

    # symlink／目录联结一律跳过＋ warn。
    link = root / "linkdir"
    if not _make_junction(link, root / "sub"):
        pytest.skip("本机建不出目录联结（非 Windows 或 cmd 不可用）")
    collected_with_link = archive_bundler.collect_files(str(root), logger)
    assert "linkdir" not in {
        item["relPosix"].split("/")[0] for item in collected_with_link
    }


def test_collect_files_读不了的子树_向上抛(
    tmp_path: Path, poison_scandir: dict[str, str]
) -> None:
    """★ **fail-closed**：读不了的子树必须抛（readdir 不吞错误）。

    静默跳过会产出一个"看着成功、实际少一棵"的包——在备份/迁移场景里那是最坏的失败。
    """
    root = tmp_path / "ws"
    _write(root / "keep.txt", b"k")
    _write(root / "locked" / "hidden.txt", b"h")
    poison_scandir["path"] = str(root / "locked")

    with pytest.raises(PermissionError):
        archive_bundler.collect_files(str(root), logger)


def test_streaming_hash_file_sha256_前十六(tmp_path: Path) -> None:
    target = tmp_path / "blob.bin"
    payload = b"a" * 4096 + b"b" * 4096
    target.write_bytes(payload)
    expected = hashlib.sha256(payload).hexdigest()[:16]
    assert archive_bundler.streaming_hash_file(str(target)) == expected
    assert len(expected) == 16


def test_zip_has_eocd_粗判(tmp_path: Path) -> None:
    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as archive:
        archive.writestr("a.txt", b"x")
    assert archive_bundler.zip_has_eocd(str(good)) is True

    junk = tmp_path / "junk.bin"
    junk.write_bytes(b"z" * 200)
    assert archive_bundler.zip_has_eocd(str(junk)) is False

    tiny = tmp_path / "tiny.bin"
    tiny.write_bytes(b"PK")
    assert archive_bundler.zip_has_eocd(str(tiny)) is False  # 不足 4 字节


# ══════════════════════════════════════════════════════════════════════
# 临时文件＋原子替换
# ══════════════════════════════════════════════════════════════════════


def test_publisher_prepare_造点part文件(tmp_path: Path) -> None:
    publisher = archive_bundler.StreamingFilePublisher(create_temp_id=lambda: "Ab-1_2/3")
    publication = publisher.prepare(str(tmp_path / "out.zip"))
    assert publication["destinationPath"] == str((tmp_path / "out.zip").resolve())
    temp_name = os.path.basename(publication["tempPath"])
    # `[^a-zA-Z0-9_-]` 清掉 `/`；上限 64 字符。
    assert temp_name == (
        f"{archive_bundler.EXPORT_TEMP_PREFIX}{os.getpid()}-Ab-1_23.part"
    )


def test_publisher_commit_验不过就删临时文件并归因_verify(tmp_path: Path) -> None:
    publisher = archive_bundler.StreamingFilePublisher()
    publication = publisher.prepare(str(tmp_path / "out.zip"))
    Path(publication["tempPath"]).write_bytes(b"x")

    def _boom(_temp_path: str) -> None:
        raise ValueError("missing EOCD")

    with pytest.raises(archive_bundler.FilePublishError) as caught:
        publisher.commit(publication, _boom)
    assert caught.value.reason == "verification_failed"
    assert caught.value.phase == "verify"
    assert not Path(publication["tempPath"]).exists()
    assert not Path(publication["destinationPath"]).exists()


def test_publisher_commit_成功即原子落位(tmp_path: Path) -> None:
    publisher = archive_bundler.StreamingFilePublisher()
    publication = publisher.prepare(str(tmp_path / "out.zip"))
    Path(publication["tempPath"]).write_bytes(b"payload")
    publisher.commit(publication, lambda _temp: None)
    assert Path(publication["destinationPath"]).read_bytes() == b"payload"
    assert not Path(publication["tempPath"]).exists()


def test_publisher_commit_目标已存在_拒绝且不覆盖(tmp_path: Path) -> None:
    """★ P-21：`os.replace` 会把已存在目标**静默盖掉**——commit 必须先拒绝。

    覆盖确认属于调用方对话框的职责；服务层没有对话框 ⇒ 直接拒绝
    （见模块头「服务层约定」）。
    """
    publisher = archive_bundler.StreamingFilePublisher()
    publication = publisher.prepare(str(tmp_path / "out.zip"))
    Path(publication["tempPath"]).write_bytes(b"new payload")
    destination = Path(publication["destinationPath"])
    destination.write_bytes(b"keep me")

    with pytest.raises(archive_bundler.FilePublishError) as caught:
        publisher.commit(publication, lambda _temp: None)

    assert caught.value.reason == "destination_exists"
    assert destination.read_bytes() == b"keep me", "已存在目标一个字节都不许动"
    assert not Path(publication["tempPath"]).exists(), "失败要把临时文件清掉"


def test_publisher_rollback_吞掉错误(tmp_path: Path) -> None:
    publisher = archive_bundler.StreamingFilePublisher()
    publication = publisher.prepare(str(tmp_path / "out.zip"))
    publisher.rollback(publication)  # 临时文件本来就不在，不许抛
    Path(publication["tempPath"]).write_bytes(b"x")
    publisher.rollback(publication)
    assert not Path(publication["tempPath"]).exists()


@pytest.mark.parametrize("bad", ["", None])
def test_publisher_空目的地_非法(bad: Any) -> None:
    publisher = archive_bundler.StreamingFilePublisher()
    with pytest.raises(archive_bundler.FilePublishError) as caught:
        publisher.prepare(bad)
    assert caught.value.reason == "invalid_destination"


def test_publisher_父不是目录_归因_parent_not_directory(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_bytes(b"x")
    publisher = archive_bundler.StreamingFilePublisher()
    with pytest.raises(archive_bundler.FilePublishError) as caught:
        publisher.prepare(str(blocker / "out.zip"))
    assert caught.value.reason == "parent_not_directory"


def test_publisher_临时名空_非法目的地(tmp_path: Path) -> None:
    publisher = archive_bundler.StreamingFilePublisher(create_temp_id=lambda: "///")
    with pytest.raises(archive_bundler.FilePublishError) as caught:
        publisher.prepare(str(tmp_path / "out.zip"))
    assert caught.value.reason == "invalid_destination"


# ══════════════════════════════════════════════════════════════════════
# 目的地守卫与默认落点
# ══════════════════════════════════════════════════════════════════════


def test_导出目的地禁落项目内(tmp_path: Path) -> None:
    project = tmp_path / "ws"
    project.mkdir()
    with pytest.raises(archive_bundler.ProjectExportDestinationError) as caught:
        archive_bundler.assert_project_export_destination(
            str(project), str(project / "out.zip")
        )
    assert str(caught.value) == "Export destination must be outside the project folder"
    assert caught.value.reason == "destination_inside_project"
    # 项目目录本身也算"在内"（相对路径为空串那一格）。
    with pytest.raises(archive_bundler.ProjectExportDestinationError):
        archive_bundler.assert_project_export_destination(str(project), str(project))
    # 兄弟目录放行。
    archive_bundler.assert_project_export_destination(
        str(project), str(tmp_path / "out.zip")
    )


def test_is_same_or_within_directory_不是字符串前缀(tmp_path: Path) -> None:
    base = tmp_path / "ws"
    base.mkdir()
    assert archive_bundler.is_same_or_within_directory(str(base), str(base)) is True
    assert archive_bundler.is_same_or_within_directory(str(base), str(base / "a")) is True
    # `ws2` 与 `ws` 是**兄弟**，前缀判据会误伤，`relative` 判据不会。
    sibling = tmp_path / "ws2"
    sibling.mkdir()
    assert archive_bundler.is_same_or_within_directory(str(base), str(sibling)) is False


def test_默认导出落点_工作区同级目录(tmp_path: Path) -> None:
    project = tmp_path / "ws"
    project.mkdir()
    resolved = archive_bundler.resolve_default_project_export_path(
        str(project), "MyProject-2026-10-01T08-12-37.zip"
    )
    assert resolved == str(tmp_path / "MyProject-2026-10-01T08-12-37.zip")


def test_默认导出文件名_时间戳换横线(tmp_path: Path) -> None:
    project = tmp_path / "MyProject"
    project.mkdir()
    name = archive_bundler.get_default_export_file_name(str(project), now=FIXED_UTC)
    assert name == "MyProject-2026-10-01T08-12-37.zip"


def test_默认导出文件名_根目录名兜底_project() -> None:
    # 根路径的 basename 是空串 ⇒ 回退到 "project"。
    name = archive_bundler.get_default_export_file_name(
        os.path.abspath(os.sep), now=FIXED_UTC
    )
    assert name == "project-2026-10-01T08-12-37.zip"


# ══════════════════════════════════════════════════════════════════════
# manifest 形状
# ══════════════════════════════════════════════════════════════════════


def test_build_manifest_9键与次序(tmp_path: Path) -> None:
    project = tmp_path / "MyProject"
    project.mkdir()
    manifest = archive_bundler.build_manifest(
        str(project),
        3,
        "1.2.3",
        archive_bundler.ARCHIVE_FORMAT_DEDUP,
        2,
        now=FIXED_UTC,
    )
    assert list(manifest) == [
        "magic",
        "manifestVersion",
        "name",
        "appVersion",
        "exportedAt",
        "sourceDirectory",
        "opencodeSessionCount",
        "archiveFormat",
        "dedupAliasCount",
    ]
    assert manifest["magic"] == "stardust-project"
    assert manifest["manifestVersion"] == 2
    assert manifest["name"] == "MyProject"
    assert manifest["appVersion"] == "1.2.3"
    assert manifest["exportedAt"] == "2026-10-01T08:12:37.123Z"
    assert manifest["sourceDirectory"] == str(project)
    assert manifest["opencodeSessionCount"] == 3
    assert manifest["archiveFormat"] == 2
    assert manifest["dedupAliasCount"] == 2


def test_build_manifest_根目录名兜底_project() -> None:
    manifest = archive_bundler.build_manifest(
        os.path.abspath(os.sep), 0, "x", 2, 0, now=FIXED_UTC
    )
    assert manifest["name"] == "project"


# ══════════════════════════════════════════════════════════════════════
# 导出器端到端
# ══════════════════════════════════════════════════════════════════════


def _seed_workspace(workspace: Path) -> None:
    """铺一个含"该进包／该排除／该去重"三类的真工作区。"""
    _write(workspace / "canvas.json", b'{"nodes":[]}')
    _write(workspace / "assets" / "hero.png", b"p" * 512)
    _write(workspace / ".stardust" / "extra.json", b"{}")
    _write(workspace / "node_modules" / "skip.js", b"x")
    _write(workspace / "logs" / "trace.jsonl", b"token")
    _write(workspace / ".stardust" / ".tmp" / "half.bin", b"x")
    # 两份内容相同的 512B 文件 ⇒ 去重命中，第二份只记 alias。
    twin = bytes(range(256)) * 2
    assert len(twin) == 512
    _write(workspace / "dup-a.bin", twin)
    _write(workspace / "sub" / "dup-b.bin", twin)


def test_导出端到端_排除去重清单与快照槽(
    workspace: Path, service: Canvas
) -> None:
    _seed_workspace(workspace)
    dest = workspace.parent / "out.zip"

    result = archive_bundler.export_project_to_zip(service, str(dest), "9.9.9", logger)

    assert set(result) == {"filePath", "size", "opencodeSessionCount", "dedupAliasCount"}
    assert result["filePath"] == str(dest)
    assert result["size"] == dest.stat().st_size
    assert result["opencodeSessionCount"] == 0  # 测试工作区没有 opencode 会话数据
    assert result["dedupAliasCount"] == 1
    assert list(workspace.parent.glob("*.part")) == []  # 临时文件已 commit

    with zipfile.ZipFile(dest) as archive:
        names = archive.namelist()
        infos = {info.filename: info for info in archive.infolist()}
        raw_manifest = archive.read("manifest.json").decode("utf-8")
        alias_raw = archive.read(archive_bundler.ALIASES_NAME).decode("utf-8")

    assert "canvas.json" in names
    assert "assets/hero.png" in names
    assert ".stardust/extra.json" in names
    # 去重命中不写第二份——**留哪一份取决于 readdir 序**，只钉"恰好一份"。
    kept = {name for name in names if name in {"dup-a.bin", "sub/dup-b.bin"}}
    assert len(kept) == 1
    assert "node_modules/skip.js" not in names
    assert "logs/trace.jsonl" not in names
    assert ".stardust/.tmp/half.bin" not in names
    assert archive_bundler.VAULT_SLOT_NAME in names  # 快照占活库那个槽

    # manifest 最后写。
    assert names[-1] == "manifest.json"
    # 28 种扩展名 store 不压；其余 DEFLATED。
    assert infos["assets/hero.png"].compress_type == zipfile.ZIP_STORED
    assert infos["canvas.json"].compress_type == zipfile.ZIP_DEFLATED

    # manifest 是缩进 2 空格的 JSON。
    assert raw_manifest.startswith('{\n  "magic": ')
    manifest = json.loads(raw_manifest)
    assert manifest["magic"] == "stardust-project"
    assert manifest["manifestVersion"] == 2
    assert manifest["name"] == workspace.name
    assert manifest["appVersion"] == "9.9.9"
    assert manifest["sourceDirectory"] == str(workspace)
    assert manifest["archiveFormat"] == 2
    assert manifest["dedupAliasCount"] == 1
    assert manifest["opencodeSessionCount"] == 0

    # aliases 是**紧凑** JSON。
    assert "\n" not in alias_raw
    assert " " not in alias_raw
    aliases = json.loads(alias_raw)
    assert aliases["version"] == 1
    assert len(aliases["entries"]) == 1
    alias = aliases["entries"][0]
    assert {alias["from"], alias["to"]} == {"dup-a.bin", "sub/dup-b.bin"}
    assert alias["to"] in kept and alias["from"] not in kept

    # 槽里装的是**快照**（真库、有表），不是活库那句字节。
    with zipfile.ZipFile(dest) as archive:
        payload = archive.read(archive_bundler.VAULT_SLOT_NAME)
    snapshot = workspace.parent / "snapshot-probe.sqlite"
    snapshot.write_bytes(payload)
    connection = sqlite3.connect(snapshot)
    try:
        assert connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 0
    finally:
        connection.close()
    snapshot.unlink()

    # 快照的删除责任在调用方——导出完 `.stardust/.tmp` 不留快照。
    leftovers = list((workspace / ".stardust" / ".tmp").glob("vault-snapshot-*"))
    assert leftovers == []


def test_导出端到端_排除生成缓存四件(
    workspace: Path, service: Canvas
) -> None:
    """★ P-133：生成结果缓存是派生件（7 天 TTL、可按任务重建）⇒ 主库与伴生三件
    **都不进包**；`.stardust` 下的正常文件与活库快照槽照旧进包（正控：排除的是四件，
    不是整个 `.stardust` 目录）。
    """
    _write(workspace / "canvas.json", b'{"nodes":[]}')
    for rel_posix in GENERATION_CACHE_SUBPATHS:
        _write(workspace / rel_posix, b"cache-bytes")
    _write(workspace / ".stardust" / "extra.json", b"{}")
    dest = workspace.parent / "generation-cache.zip"

    archive_bundler.export_project_to_zip(service, str(dest), "1", logger)

    with zipfile.ZipFile(dest) as archive:
        names = set(archive.namelist())

    assert names.isdisjoint(GENERATION_CACHE_SUBPATHS)
    # 正控：正常项目文件与活库快照槽都还在（快照占槽）。
    assert "canvas.json" in names
    assert ".stardust/extra.json" in names
    assert archive_bundler.VAULT_SLOT_NAME in names


def test_导出端到端_小文件不去重(workspace: Path, service: Canvas) -> None:
    """≤256B 一律照写（严格大于 `DEDUP_MIN_BYTES` 才去重）。"""
    _write(workspace / "canvas.json", b"{}")
    _write(workspace / "a.bin", b"x" * 256)
    _write(workspace / "b.bin", b"x" * 256)
    dest = workspace.parent / "small.zip"

    result = archive_bundler.export_project_to_zip(service, str(dest), "1", logger)
    assert result["dedupAliasCount"] == 0
    with zipfile.ZipFile(dest) as archive:
        assert "a.bin" in archive.namelist()
        assert "b.bin" in archive.namelist()
        assert archive_bundler.ALIASES_NAME not in archive.namelist()


def test_导出端到端_vault键优先于就地sha(
    workspace: Path, service: Canvas
) -> None:
    """vault 命中即用 vault 键——两份**内容不同**但都被 vault 指到同一个键时也去重。"""
    _write(workspace / "canvas.json", b"{}")
    _write(workspace / "one.bin", b"A" * 400)
    _write(workspace / "two.bin", b"B" * 400)

    rows = [
        {"status": "active", "path": "one.bin", "quick_hash": "deadbeef", "fileSize": 400},
        {"status": "active", "path": "two.bin", "quick_hash": "deadbeef", "fileSize": 400},
    ]

    class _Rows:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self._rows = rows

        def list_all(self) -> list[dict[str, Any]]:
            return self._rows

    service._vault = _Rows(rows)  # type: ignore[assignment]
    dest = workspace.parent / "vaultkey.zip"
    result = archive_bundler.export_project_to_zip(service, str(dest), "1", logger)

    assert result["dedupAliasCount"] == 1
    with zipfile.ZipFile(dest) as archive:
        kept = {name for name in archive.namelist() if name in {"one.bin", "two.bin"}}
    assert len(kept) == 1


def test_导出_目的地落工作区内_先抛且不落快照(
    workspace: Path, service: Canvas
) -> None:
    _write(workspace / "canvas.json", b"{}")
    with pytest.raises(archive_bundler.ProjectExportDestinationError):
        archive_bundler.export_project_to_zip(
            service, str(workspace / "inside.zip"), "1", logger
        )
    assert not (workspace / "inside.zip").exists()
    assert list((workspace / ".stardust" / ".tmp").glob("*")) == []


def test_导出_目标已存在_拒绝且不覆盖(
    workspace: Path, service: Canvas
) -> None:
    """★ P-21：显式落点已存在 ⇒ 服务层拒绝，目标原样、无临时残留、无快照残留。

    不静默覆盖是数据保护：导出的是整份备份，用户把旧归档留在那里是有意的；
    `os.replace` 一句就把旧备份换成新的，用户无从察觉。
    """
    _write(workspace / "canvas.json", b'{"nodes":[]}')
    dest = workspace.parent / "existing.zip"
    dest.write_bytes(b"old archive payload")

    with pytest.raises(archive_bundler.ProjectExportDestinationExistsError) as caught:
        archive_bundler.export_project_to_zip(service, str(dest), "1", logger)

    assert caught.value.reason == "destination_exists"
    assert dest.read_bytes() == b"old archive payload"
    assert list(workspace.parent.glob("*.part")) == []
    assert list((workspace / ".stardust" / ".tmp").glob("vault-snapshot-*")) == []


def test_导出_读不了的子树_整次回滚不落盘(
    workspace: Path, service: Canvas, poison_scandir: dict[str, str]
) -> None:
    """★ fail-closed 的**端到端后果**：收集炸 ⇒ 整次导出回滚，**包不落盘**、无残留。

    收集在导出的 try 里 ⇒ 抛出去就走 `StreamingFilePublisher` 的 `rollback`
    并删快照，目的地**永远不出现半成品**。
    """
    _write(workspace / "canvas.json", b"{}")
    _write(workspace / "locked" / "hidden.txt", b"h")
    poison_scandir["path"] = str(workspace / "locked")
    dest = workspace.parent / "poisoned.zip"

    with pytest.raises(PermissionError):
        archive_bundler.export_project_to_zip(service, str(dest), "1", logger)

    assert not dest.exists()  # 目的地没有产物
    assert list(workspace.parent.glob("*.part")) == []  # 临时文件已 rollback
    for prefix in archive_bundler.EXPORT_TEMP_PREFIXES:
        assert list(workspace.parent.glob(f"{prefix}*")) == []
    # 快照也清了。
    assert list((workspace / ".stardust" / ".tmp").glob("vault-snapshot-*")) == []


def test_导出_非目录抛_Not_a_directory(tmp_path: Path, service: Canvas) -> None:
    _write(tmp_path / "plain.txt", b"x")
    with pytest.raises(archive_bundler.ArchiveBundlerError) as caught:
        archive_bundler.export_project_to_zip(
            service,
            str(tmp_path / "out.zip"),
            "1",
            logger,
            source_dir=str(tmp_path / "plain.txt"),
        )
    assert str(caught.value) == f"Not a directory: {tmp_path / 'plain.txt'}"


# ══════════════════════════════════════════════════════════════════════
# preflight
# ══════════════════════════════════════════════════════════════════════


def _manifest_bytes(**overrides: Any) -> bytes:
    manifest: dict[str, Any] = {
        "magic": "stardust-project",
        "manifestVersion": 2,
        "name": "MyProject",
        "appVersion": "1.0.0",
        "exportedAt": "2026-10-01T00:00:00.000Z",
        "sourceDirectory": "D:\\somewhere\\MyProject",
        "opencodeSessionCount": 0,
        "archiveFormat": 2,
        "dedupAliasCount": 0,
    }
    manifest.update(overrides)
    return json.dumps(manifest, indent=2).encode("utf-8")


def test_preflight_量总量与条目数(tmp_path: Path) -> None:
    target = tmp_path / "a.zip"
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("manifest.json", _manifest_bytes())
        archive.writestr("canvas.json", b"12345")
    result = archive_bundler.preflight_scan_archive(str(target))
    assert result["entryCount"] == 2
    assert result["totalUncompressedBytes"] == len(_manifest_bytes()) + 5
    assert result["manifest"]["name"] == "MyProject"


def test_preflight_单层包裹也认(tmp_path: Path) -> None:
    r"""单层包裹的条目名也认（`/^[^/]+\/manifest\.json$/`）。"""
    target = tmp_path / "wrapped.zip"
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("MyProject/manifest.json", _manifest_bytes())
    assert (
        archive_bundler.preflight_scan_archive(str(target))["manifest"]["name"]
        == "MyProject"
    )


def test_preflight_缺_manifest_拒收(tmp_path: Path) -> None:
    target = tmp_path / "empty.zip"
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("canvas.json", b"{}")
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as caught:
        archive_bundler.preflight_scan_archive(str(target))
    assert str(caught.value) == "不是本产品的项目归档：缺少 manifest.json"


def test_preflight_坏zip_出人话(tmp_path: Path) -> None:
    target = tmp_path / "truncated.zip"
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("manifest.json", _manifest_bytes())
    data = target.read_bytes()
    target.write_bytes(data[: len(data) // 2])  # 砍掉中央目录
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as caught:
        archive_bundler.preflight_scan_archive(str(target))
    assert "不完整或已损坏" in str(caught.value)


def test_preflight_中央目录坏_原样透出(tmp_path: Path) -> None:
    """★ **只**把「end of central directory」那一族换人话，其余原样抛。

    CPython 的 `zipfile`：EOCD 找不到 ⇒ `File is not a zip file`（＝换人话）；
    中央目录魔术不对 ⇒ `Bad magic number for central directory`（**原样透出**，
    不套那句人话）。后半句的**文案**来自 CPython——引擎差异，不另做翻译。
    """
    target = tmp_path / "badcd.zip"
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("manifest.json", _manifest_bytes())
    data = bytearray(target.read_bytes())
    eocd = data.rfind(b"PK\x05\x06")
    central = data.rfind(b"PK\x01\x02", 0, eocd)
    assert central != -1
    data[central + 3] = 0x03  # 中央目录魔术 PK\x01\x02 → PK\x01\x03

    target.write_bytes(bytes(data))
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as caught:
        archive_bundler.preflight_scan_archive(str(target))
    assert str(caught.value) == "Bad magic number for central directory"
    assert "不完整或已损坏" not in str(caught.value)


def test_preflight_manifest_超限_拒收(tmp_path: Path) -> None:
    target = tmp_path / "big.zip"
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("manifest.json", b"x" * (archive_bundler.MAX_MANIFEST_BYTES + 1))
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as caught:
        archive_bundler.preflight_scan_archive(str(target))
    assert str(caught.value) == "清单文件过大，已拒绝解析"


# ══════════════════════════════════════════════════════════════════════
# manifest / payload / aliases 三件读法
# ══════════════════════════════════════════════════════════════════════


def test_read_manifest_三格错误文案(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()

    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as missing:
        archive_bundler.read_manifest(str(source))
    assert str(missing.value) == "不是本产品的项目归档：缺少 manifest.json"

    (source / "manifest.json").mkdir()
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as not_file:
        archive_bundler.read_manifest(str(source))
    assert str(not_file.value) == "manifest.json is not a regular file"

    (source / "manifest.json").rmdir()
    (source / "manifest.json").write_bytes(b"{not json")
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as bad_json:
        archive_bundler.read_manifest(str(source))
    assert str(bad_json.value) == "Manifest is not valid JSON"


def test_parse_manifest_三格拒收() -> None:
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as schema:
        archive_bundler.parse_manifest_raw(json.dumps({"magic": "x"}))
    assert str(schema.value) == "清单结构不匹配，不是本产品的项目归档"

    other_magic = json.loads(_manifest_bytes(magic="other"))
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as magic:
        archive_bundler.parse_manifest_raw(json.dumps(other_magic))
    assert str(magic.value) == "归档标识不匹配，不是本产品的项目归档"

    newer = json.loads(_manifest_bytes(manifestVersion=3))
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as version:
        archive_bundler.parse_manifest_raw(json.dumps(newer))
    assert (
        str(version.value)
        == "这个归档包由更新版本的应用生成（清单版本 v3），请先升级"
    )


def test_is_manifest_五键型别() -> None:
    assert archive_bundler.is_manifest(json.loads(_manifest_bytes())) is True
    assert archive_bundler.is_manifest(None) is False
    assert archive_bundler.is_manifest([]) is False
    assert archive_bundler.is_manifest(json.loads(_manifest_bytes(name=3))) is False
    assert (
        archive_bundler.is_manifest(json.loads(_manifest_bytes(manifestVersion="2")))
        is False
    )


def test_read_opencode_payload_缺件回_none(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    assert archive_bundler.read_opencode_payload(str(source)) is None


def test_read_opencode_payload_坏json与schema(tmp_path: Path) -> None:
    source = tmp_path / "src"
    (source / ".hub").mkdir(parents=True)
    target = source / ".hub" / "opencode-export.json"
    target.write_bytes(b"{oops")
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as bad:
        archive_bundler.read_opencode_payload(str(source))
    assert str(bad.value) == "Session payload is not valid JSON"

    target.write_bytes(json.dumps({"format": "opencode-sessions-v1"}).encode("utf-8"))
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as mismatch:
        archive_bundler.read_opencode_payload(str(source))
    assert str(mismatch.value) == "会话数据结构不匹配"


def test_is_opencode_payload_七键与首行() -> None:
    good = {
        "format": "opencode-sessions-v1",
        "sourceDirectory": "D:\\x",
        "sessionCount": 1,
        "sessions": [{"id": "s1", "directory": "D:\\x", "title": "t", "time_created": 1}],
        "messages": [{"id": "m", "session_id": "s1", "data": "{}", "time_created": 1}],
        "parts": [{"id": "p", "message_id": "m", "session_id": "s1", "data": "{}"}],
        "todos": [{"session_id": "s1", "content": "c", "position": 0}],
    }
    assert archive_bundler.is_opencode_payload(good) is True
    assert archive_bundler.is_opencode_payload({**good, "parts": []}) is True
    assert archive_bundler.is_opencode_payload({**good, "sessionCount": "1"}) is False
    assert archive_bundler.is_opencode_payload({**good, "sessions": [{"id": 1}]}) is False


def test_read_alias_manifest_三格(tmp_path: Path) -> None:
    source = tmp_path / "src"
    (source / ".hub").mkdir(parents=True)
    target = source / ".hub" / "aliases.json"
    assert archive_bundler.read_alias_manifest(str(source)) is None

    target.write_bytes(b"{oops")
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as bad:
        archive_bundler.read_alias_manifest(str(source))
    assert str(bad.value) == "Aliases manifest is not valid JSON"

    target.write_bytes(json.dumps({"version": 2, "entries": []}).encode("utf-8"))
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as mismatch:
        archive_bundler.read_alias_manifest(str(source))
    assert str(mismatch.value) == "别名清单结构不匹配"

    target.write_bytes(
        json.dumps({"version": 1, "entries": [{"from": "a", "to": ""}]}).encode("utf-8")
    )
    with pytest.raises(archive_bundler.InvalidProjectArchiveError) as empty:
        archive_bundler.read_alias_manifest(str(source))
    assert str(empty.value) == "别名清单结构不匹配"


def test_read_alias_manifest_正常(tmp_path: Path) -> None:
    source = tmp_path / "src"
    (source / ".hub").mkdir(parents=True)
    (source / ".hub" / "aliases.json").write_bytes(
        json.dumps({"version": 1, "entries": [{"from": "b.bin", "to": "a.bin"}]}).encode(
            "utf-8"
        )
    )
    assert archive_bundler.read_alias_manifest(str(source)) == {
        "version": 1,
        "entries": [{"from": "b.bin", "to": "a.bin"}],
    }


# ══════════════════════════════════════════════════════════════════════
# 安全解压
# ══════════════════════════════════════════════════════════════════════


def test_extract_zip_safe_正常落盘与目录项(tmp_path: Path) -> None:
    target = tmp_path / "extracted"
    target.mkdir()
    source = tmp_path / "in.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("dir/", b"")
        archive.writestr("dir/a.txt", b"hello")
        archive.writestr("b.txt", b"world")
    archive_bundler.extract_zip_safe(str(source), str(target), logger)
    assert (target / "dir" / "a.txt").read_bytes() == b"hello"
    assert (target / "b.txt").read_bytes() == b"world"


def test_extract_zip_safe_拒_zip_slip(tmp_path: Path) -> None:
    target = tmp_path / "extracted"
    target.mkdir()
    source = tmp_path / "slip.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("../evil.txt", b"pwned")
        archive.writestr("ok.txt", b"fine")
    skipped: list[tuple[str, str]] = []
    archive_bundler.extract_zip_safe(
        str(source), str(target), logger, on_skipped=lambda r, n: skipped.append((r, n))
    )
    assert skipped == [("zip-slip", "../evil.txt")]
    assert not (tmp_path / "evil.txt").exists()
    assert (target / "ok.txt").read_bytes() == b"fine"


def test_extract_zip_safe_拒绝对路径条目(tmp_path: Path) -> None:
    target = tmp_path / "extracted"
    target.mkdir()
    source = tmp_path / "abs.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("/etc/passwd", b"x")
    skipped: list[tuple[str, str]] = []
    archive_bundler.extract_zip_safe(
        str(source), str(target), logger, on_skipped=lambda r, n: skipped.append((r, n))
    )
    assert skipped == [("zip-slip", "/etc/passwd")]


def test_extract_zip_safe_拒_symlink_条目(tmp_path: Path) -> None:
    target = tmp_path / "extracted"
    target.mkdir()
    source = tmp_path / "link.zip"
    with zipfile.ZipFile(source, "w") as archive:
        info = zipfile.ZipInfo("link.txt")
        info.external_attr = (stat_module.S_IFLNK | 0o777) << 16
        archive.writestr(info, "target.txt")
        archive.writestr("real.txt", b"r")
    skipped: list[tuple[str, str]] = []
    archive_bundler.extract_zip_safe(
        str(source), str(target), logger, on_skipped=lambda r, n: skipped.append((r, n))
    )
    assert skipped == [("symlink", "link.txt")]
    assert not (target / "link.txt").exists()


def test_extract_zip_safe_跳_MACOSX(tmp_path: Path) -> None:
    target = tmp_path / "extracted"
    target.mkdir()
    source = tmp_path / "mac.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("__MACOSX/._a.txt", b"junk")
        archive.writestr("a.txt", b"a")
    archive_bundler.extract_zip_safe(str(source), str(target), logger)
    assert not (target / "__MACOSX").exists()
    assert (target / "a.txt").exists()


def test_extract_zip_safe_目标非空_拒(tmp_path: Path) -> None:
    target = tmp_path / "extracted"
    target.mkdir()
    (target / "already.txt").write_bytes(b"x")
    source = tmp_path / "in.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("a.txt", b"a")
    with pytest.raises(archive_bundler.ZipExtractionError) as caught:
        archive_bundler.extract_zip_safe(str(source), str(target), logger)
    assert "调用方独占的空目录" in str(caught.value)


def test_extract_zip_safe_同名条目_已存在即抛(tmp_path: Path) -> None:
    target = tmp_path / "extracted"
    target.mkdir()
    source = tmp_path / "dup.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("a.txt", b"a")
        archive.writestr("a.txt", b"b")
    with pytest.raises(FileExistsError):
        archive_bundler.extract_zip_safe(str(source), str(target), logger)


# ══════════════════════════════════════════════════════════════════════
# 消毒改名
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("value", "expected"),
    [("plain.txt", False), ("中文字", False), ("emoji😀", True), ("\U0001F600", True)],
)
def test_has_fs_hostile_codepoint(value: str, expected: bool) -> None:
    assert archive_bundler.has_fs_hostile_codepoint(value) is expected


def test_sanitize_rel_posix_for_fs_逐段消毒并加后缀() -> None:
    segment = "😀.txt"
    short = hashlib.sha1(segment.encode("utf-8")).hexdigest()[:8]
    assert (
        archive_bundler.sanitize_rel_posix_for_fs(f"dir/{segment}") == f"dir/_-{short}.txt"
    )
    # 无扩展名：直接加后缀（没有点号）。
    plain = "😀"
    plain_short = hashlib.sha1(plain.encode("utf-8")).hexdigest()[:8]
    assert archive_bundler.sanitize_rel_posix_for_fs(plain) == f"_-{plain_short}"
    # 干净段原样。
    assert archive_bundler.sanitize_rel_posix_for_fs("a/b.txt") == "a/b.txt"


def test_hard_ascii_fallback_只换最后一段() -> None:
    rel = "dir/😀.txt"
    short = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:12]
    assert archive_bundler.hard_ascii_fallback(rel) == f"dir/asset-{short}.txt"
    assert archive_bundler.hard_ascii_fallback("😀") == (
        f"asset-{hashlib.sha1('😀'.encode('utf-8')).hexdigest()[:12]}"
    )


def test_is_eilseq_error_两格() -> None:
    assert archive_bundler.is_eilseq_error(OSError(errno.EILSEQ, "illegal")) is True
    assert archive_bundler.is_eilseq_error(OSError(123, "Illegal byte sequence")) is True
    assert archive_bundler.is_eilseq_error(OSError(errno.ENOENT, "nope")) is False
    assert archive_bundler.is_eilseq_error(RuntimeError("x")) is False


def test_normalize_zip_entry_name_反斜杠与前导斜杠() -> None:
    assert archive_bundler.normalize_zip_entry_name("a\\b\\c.txt") == "a/b/c.txt"
    assert archive_bundler.normalize_zip_entry_name("///a.txt") == "a.txt"


def test_safe_join_under_越界回_none(tmp_path: Path) -> None:
    root = str(tmp_path.resolve())
    assert archive_bundler.safe_join_under(root, "a/b.txt") == os.path.join(
        root, "a", "b.txt"
    )
    assert archive_bundler.safe_join_under(root, "../x") is None
    assert archive_bundler.safe_join_under(root, "a/../../x") is None


def test_extract_archive_EILSEQ_清空重来并消毒(tmp_path: Path) -> None:
    """第一趟 EILSEQ ⇒ 清空 staging ⇒ 第二趟逐段消毒＋记 rewrite。"""
    staging = tmp_path / "extracted"
    staging.mkdir()
    hostile = "😀.txt"
    source = tmp_path / "hostile.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr(hostile, b"body")
        archive.writestr("clean.txt", b"clean")

    def _reject_hostile(target: str) -> Any:
        if archive_bundler.has_fs_hostile_codepoint(os.path.basename(target)):
            raise OSError(errno.EILSEQ, "Illegal byte sequence")
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        return open(target, "wb")

    def _first_pass_boom(*args: Any, **kwargs: Any) -> None:
        # 第一趟：先落一个半成品，再抛 EILSEQ——验"清空重来"。
        (staging / "half.txt").write_bytes(b"half")
        raise OSError(errno.EILSEQ, "Illegal byte sequence")

    events: list[dict[str, int]] = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(archive_bundler, "extract_zip_safe", _first_pass_boom)
        rewrites = archive_bundler.extract_archive(
            str(source),
            str(staging),
            logger,
            events.append,
            open_write_target=_reject_hostile,
        )

    short = hashlib.sha1(hostile.encode("utf-8")).hexdigest()[:8]
    assert rewrites == [{"from": hostile, "to": f"_-{short}.txt"}]
    # 第二趟的进度面也要报**真分母**：两条目、两条都被处理。
    assert [event["entriesProcessed"] for event in events] == [1, 2]
    assert {event["entriesTotal"] for event in events} == {2}
    assert not (staging / "half.txt").exists()  # 清空重来的证据
    assert (staging / "clean.txt").read_bytes() == b"clean"
    assert (staging / f"_-{short}.txt").read_bytes() == b"body"


def test_extract_archive_第一趟成功_无改名(tmp_path: Path) -> None:
    staging = tmp_path / "extracted"
    staging.mkdir()
    source = tmp_path / "plain.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("a.txt", b"a")
    assert archive_bundler.extract_archive(str(source), str(staging), logger) == []


def test_extract_archive_进度_分子分母都要报(tmp_path: Path) -> None:
    """进度事件 `{entriesProcessed, entriesTotal}`——**分母是真数**。

    两个口径一起钉：① 分母恒为**整包条目数**（不是 0、也不是"已处理数"）；
    ② 分子只数**被接受**的条目——`__MACOSX/` 那种被跳过的不触发 `onEntry`，
    所以 `processed(2) < total(3)` 是**既定口径**，不是漏报。
    """
    staging = tmp_path / "extracted"
    staging.mkdir()
    source = tmp_path / "progress.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("__MACOSX/junk.txt", b"junk")
        archive.writestr("a.txt", b"a")
        archive.writestr("b.txt", b"b")

    events: list[dict[str, int]] = []
    archive_bundler.extract_archive(str(source), str(staging), logger, events.append)

    assert [event["entriesProcessed"] for event in events] == [1, 2]
    assert {event["entriesTotal"] for event in events} == {3}


# ══════════════════════════════════════════════════════════════════════
# 内容根与 rebase
# ══════════════════════════════════════════════════════════════════════


def test_detect_content_root_单层包裹下钻(tmp_path: Path) -> None:
    staging = tmp_path / "extracted"
    wrapped = staging / "MyProject"
    wrapped.mkdir(parents=True)
    (wrapped / "manifest.json").write_bytes(_manifest_bytes())
    assert archive_bundler.detect_content_root(str(staging)) == str(wrapped)

    # 两个条目 ⇒ 不下钻。
    (staging / "extra.txt").write_bytes(b"x")
    assert archive_bundler.detect_content_root(str(staging)) == str(staging)


def test_detect_content_root_读不了_向上抛(
    tmp_path: Path, poison_scandir: dict[str, str]
) -> None:
    """★ **fail-closed**：读不了 ≠ 没有包裹层（`readdir` 不吞错误）。

    只有 `manifest` 那一句 stat 带 catch——它问的是"包裹层里有没有 manifest"，
    "没有"与"读不了"在这一格语义相同（都不下钻）。`readdir` 不是。
    """
    staging = tmp_path / "extracted"
    staging.mkdir()
    (staging / "only.txt").write_bytes(b"x")
    poison_scandir["path"] = str(staging)

    with pytest.raises(PermissionError):
        archive_bundler.detect_content_root(str(staging))


def test_detect_content_root_唯一条目但不是目录(tmp_path: Path) -> None:
    staging = tmp_path / "extracted"
    staging.mkdir()
    (staging / "only.txt").write_bytes(b"x")
    assert archive_bundler.detect_content_root(str(staging)) == str(staging)


def test_rebase_rewrites_剥前缀且两边都要带(tmp_path: Path) -> None:
    staging = tmp_path / "staging" / "extracted"
    source = staging / "MyProject"
    source.mkdir(parents=True)
    rewrites = [
        {"from": "MyProject/a.txt", "to": "MyProject/b.txt"},
        {"from": "outside.txt", "to": "MyProject/c.txt"},
    ]
    assert archive_bundler.rebase_rewrites(rewrites, str(staging), str(source)) == [
        {"from": "a.txt", "to": "b.txt"}
    ]
    # staging == source 时原样返回。
    assert archive_bundler.rebase_rewrites(rewrites, str(source), str(source)) == rewrites


# ══════════════════════════════════════════════════════════════════════
# 引用改写
# ══════════════════════════════════════════════════════════════════════


def test_rewrite_json_tree_跳过name键() -> None:
    full_map = {"old.png": "new.png"}
    tree = {
        "name": "old.png",  # 跳过
        "path": "old.png",  # 命中
        "nested": {"assetPath": "old.png", "list": ["old.png", "keep"]},
    }
    assert archive_bundler.rewrite_json_tree(tree, full_map) == 3
    assert tree["name"] == "old.png"
    assert tree["path"] == "new.png"
    assert tree["nested"]["assetPath"] == "new.png"
    assert tree["nested"]["list"] == ["new.png", "keep"]


def test_rewrite_json_tree_只全等不模糊() -> None:
    full_map = {"old.png": "new.png"}
    tree = {"path": "dir/old.png"}
    assert archive_bundler.rewrite_json_tree(tree, full_map) == 0
    assert tree["path"] == "dir/old.png"


def test_rewrite_references_只扫一层并压平格式(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    source = tmp_path / "src"
    (source / ".stardust").mkdir(parents=True)
    target = source / ".stardust" / "canvas.json"
    target.write_bytes(json.dumps({"path": "old.png"}, indent=4).encode("utf-8"))
    (source / ".stardust" / "broken.json").write_bytes(b"{oops")
    (source / ".stardust" / "note.txt").write_bytes(b"old.png")

    caplog.set_level(logging.DEBUG)
    total = archive_bundler.rewrite_references(
        str(source), [{"from": "old.png", "to": "new.png"}], logger
    )
    assert total == 1
    # ★ 覆写用**紧凑 JSON**——无缩进、键值间无空格。
    #   ⇒ 输入文件的 4 空格缩进会被压平，这是既定行为，不是 bug。
    assert target.read_bytes() == b'{"path":"new.png"}'
    # 坏 JSON 跳过但**留痕**（warning 带文件名）；非 .json 不碰、跳过记 debug。
    assert (source / ".stardust" / "broken.json").read_bytes() == b"{oops"
    assert (source / ".stardust" / "note.txt").read_bytes() == b"old.png"
    assert any(
        record.levelno == logging.WARNING and "broken.json" in record.getMessage()
        for record in caplog.records
    )
    assert any(
        record.levelno == logging.DEBUG and "note.txt" in record.getMessage()
        for record in caplog.records
    )


def test_rewrite_references_目录读不到也留痕(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """内部目录不存在：回 0（不让整包失败），但记 debug——不是静默吞错。"""
    caplog.set_level(logging.DEBUG)
    total = archive_bundler.rewrite_references(
        str(tmp_path), [{"from": "old.png", "to": "new.png"}], logger
    )
    assert total == 0
    assert any(
        record.levelno == logging.DEBUG and "cannot scan" in record.getMessage()
        for record in caplog.records
    )


def test_rewrite_references_无改名直接回零() -> None:
    assert archive_bundler.rewrite_references("nowhere", [], logger) == 0


def test_post_vault_path_rewrite_直调_O1_口(tmp_path: Path) -> None:
    """直调 `src/canvas/vault_archive.py` 的 `rewrite_vault_paths`。"""
    source = tmp_path / "src"
    (source / ".stardust").mkdir(parents=True)
    db_path = source / ".stardust" / "index.sqlite"
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("CREATE TABLE assets (path TEXT, candidate_path TEXT)")
        connection.execute("INSERT INTO assets VALUES ('old.png', 'old.png')")
        connection.commit()
    finally:
        connection.close()

    rewritten = archive_bundler.post_vault_path_rewrite(
        str(source), [{"from": "old.png", "to": "new.png"}], logger
    )
    assert rewritten == 1
    connection = sqlite3.connect(db_path)
    try:
        assert connection.execute(
            "SELECT path, candidate_path FROM assets"
        ).fetchone() == ("new.png", "new.png")
    finally:
        connection.close()


def test_post_vault_path_rewrite_缺库回零不问(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    assert (
        archive_bundler.post_vault_path_rewrite(
            str(source), [{"from": "a", "to": "b"}], logger
        )
        == 0
    )


# ══════════════════════════════════════════════════════════════════════
# 别名重化
# ══════════════════════════════════════════════════════════════════════


def test_rematerialize_aliases_硬链接优先(tmp_path: Path) -> None:
    source = tmp_path / "src"
    (source / "sub").mkdir(parents=True)
    (source / "a.bin").write_bytes(b"payload payload")
    manifest = {"version": 1, "entries": [{"from": "sub/b.bin", "to": "a.bin"}]}

    materialized = archive_bundler.rematerialize_aliases(str(source), manifest, logger)
    assert materialized == 1
    assert (source / "sub" / "b.bin").read_bytes() == b"payload payload"


def test_rematerialize_aliases_五格软跳(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "real.bin").write_bytes(b"x")
    (source / "present.bin").write_bytes(b"y")
    manifest = {
        "version": 1,
        "entries": [
            {"from": "../escape.bin", "to": "real.bin"},  # 路径逃逸
            {"from": "missing-target.bin", "to": "nope.bin"},  # 目标缺失
            {"from": "present.bin", "to": "real.bin"},  # 已存在
            {"from": "ok.bin", "to": "real.bin"},  # 正常
        ],
    }
    assert archive_bundler.rematerialize_aliases(str(source), manifest, logger) == 1
    assert (source / "ok.bin").read_bytes() == b"x"
    assert not (tmp_path / "escape.bin").exists()


def test_rematerialize_aliases_改名映射与补记(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "renamed.bin").write_bytes(b"z")
    manifest = {"version": 1, "entries": [{"from": "alias.bin", "to": "orig.bin"}]}
    rename_map = {"orig.bin": "renamed.bin"}
    recorded: list[tuple[str, str]] = []

    materialized = archive_bundler.rematerialize_aliases(
        str(source),
        manifest,
        logger,
        rename_map=rename_map,
        record_rewrite=lambda f, t: recorded.append((f, t)),
    )
    assert materialized == 1
    assert (source / "alias.bin").read_bytes() == b"z"
    assert recorded == []


def test_rematerialize_aliases_敌意码点补记(tmp_path: Path) -> None:
    """`from` 仍带敌意码点 ⇒ 就地消毒**并补记**进改名单。"""
    source = tmp_path / "src"
    source.mkdir()
    (source / "a.bin").write_bytes(b"h")
    hostile = "😀.bin"
    short = hashlib.sha1(hostile.encode("utf-8")).hexdigest()[:8]
    sanitized = f"_-{short}.bin"
    manifest = {"version": 1, "entries": [{"from": hostile, "to": "a.bin"}]}
    recorded: list[tuple[str, str]] = []

    materialized = archive_bundler.rematerialize_aliases(
        str(source),
        manifest,
        logger,
        rename_map={},
        record_rewrite=lambda f, t: recorded.append((f, t)),
    )
    assert materialized == 1
    assert recorded == [(hostile, sanitized)]
    assert (source / sanitized).read_bytes() == b"h"


# ══════════════════════════════════════════════════════════════════════
# 剪枝
# ══════════════════════════════════════════════════════════════════════


def test_prune_excluded_paths_不删活库槽(tmp_path: Path) -> None:
    """判据分家：导入剪枝走 `is_archive_junk`，**不含** `EXPORT_LIVE_ONLY_SUBPATHS`。"""
    root = tmp_path / "src"
    (root / ".stardust").mkdir(parents=True)
    (root / ".stardust" / "index.sqlite").write_bytes(b"snapshot")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "x.js").write_bytes(b"x")
    (root / "logs").mkdir()
    (root / "logs" / "trace.jsonl").write_bytes(b"t")
    (root / "keep.txt").write_bytes(b"k")

    pruned = archive_bundler.prune_excluded_paths(str(root), logger)
    assert pruned == 2
    assert (root / ".stardust" / "index.sqlite").read_bytes() == b"snapshot"
    assert not (root / "node_modules").exists()
    assert not (root / "logs").exists()
    assert (root / "keep.txt").exists()


def test_prune_excluded_paths_删生成缓存四件(tmp_path: Path) -> None:
    """★ P-133：导入剪枝用同一张 `EXCLUDED_SUBPATHS` ⇒ 旧包里带过的生成缓存四件
    在解包时一并删掉；活库快照槽与正常文件不受影响（判据分家）。
    """
    root = tmp_path / "src"
    (root / ".stardust").mkdir(parents=True)
    for rel_posix in GENERATION_CACHE_SUBPATHS:
        _write(root / rel_posix, b"cache-bytes")
    (root / ".stardust" / "index.sqlite").write_bytes(b"snapshot")
    (root / "canvas.json").write_bytes(b"{}")

    pruned = archive_bundler.prune_excluded_paths(str(root), logger)

    assert pruned == len(GENERATION_CACHE_SUBPATHS)
    for rel_posix in GENERATION_CACHE_SUBPATHS:
        assert not (root / rel_posix).exists()
    assert (root / ".stardust" / "index.sqlite").read_bytes() == b"snapshot"
    assert (root / "canvas.json").exists()


# ══════════════════════════════════════════════════════════════════════
# 命名
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  My Project  ", "My Project"),
        ("...name", "name"),  # 去前导 `.`
        ("name...", "name"),  # 去尾部 `.`
        ("name  ", "name"),
        ("CON", ""),  # Windows 保留名
        ("con.txt", ""),  # `(?:\..*)?$` 带扩展名也命中
        ("COM1", ""),
        ("CONSOLE", "CONSOLE"),  # `(?:\..*)?$` 只吃 "CON" 或 "CON.<任意>"，CONSOLE 不是保留名
        ("", ""),
        ("   ", ""),
        # ★ JS trim 的两个方向（`src/canvas/prune.py` 的 `trim_text`，机械闸
        #   `tests/canvas/test_bare_strip_call_sites.py` 罩着这一族）：
        #   方向 A —— JS **多去** `U+FEFF`（ZWNBSP／BOM）⇒ 该值 trim 后为空。
        ("\ufeff", ""),
        ("\ufeffProject\ufeff", "Project"),
        #   方向 B —— JS **不去** `U+0085`(NEL) 与 `U+001C`-`U+001F`，而 Python `strip()`
        #   会去掉它们 ⇒ 按 `.strip()` 走会把一个**有内容**的合法名当成空丢掉。
        ("\u0085", "\u0085"),
        ("\u001c", "\u001c"),
    ],
)
def test_normalize_portable_basename(raw: str, expected: str) -> None:
    assert archive_bundler.normalize_portable_basename(raw) == expected


def test_sanitize_prompt_to_name_禁字集与二十码点() -> None:
    assert (
        archive_bundler.sanitize_prompt_to_name("a/b:c*d?e\"f<g>h|i") == "a b c d e f g h i"
    )
    assert archive_bundler.sanitize_prompt_to_name("  a   b  ") == "a b"
    assert archive_bundler.sanitize_prompt_to_name("") == ""
    assert archive_bundler.sanitize_prompt_to_name("字" * 30) == "字" * 20
    # 数的是**码点**不是 UTF-16 码元：20 个 emoji 原样留（按码点切分）。
    assert archive_bundler.sanitize_prompt_to_name("😀" * 30) == "😀" * 20


def test_get_date_based_fallback_形状() -> None:
    # **本地**月/日，不是 UTC。
    assert archive_bundler.get_date_based_fallback(now=datetime(2026, 10, 1)) == "Project-1001"
    assert archive_bundler.get_date_based_fallback(now=datetime(2026, 3, 9)) == "Project-0309"


def test_generate_project_dir_name_撞名追加_N_无上限(tmp_path: Path) -> None:
    root = tmp_path / "Projects"
    root.mkdir()
    assert archive_bundler.generate_project_dir_name("MyProject", str(root)) == str(
        root / "MyProject"
    )

    (root / "MyProject").mkdir()
    assert archive_bundler.generate_project_dir_name("MyProject", str(root)) == str(
        root / "MyProject-2"
    )
    (root / "MyProject-2").mkdir()
    (root / "myproject-3").mkdir()  # 小写比较
    assert archive_bundler.generate_project_dir_name("MyProject", str(root)) == str(
        root / "MyProject-4"
    )


def test_generate_project_dir_name_空名走日期兜底(tmp_path: Path) -> None:
    root = tmp_path / "Projects"
    root.mkdir()
    name = archive_bundler.generate_project_dir_name("CON", str(root))
    assert Path(name).parent == root
    assert Path(name).name.startswith("Project-")


# ══════════════════════════════════════════════════════════════════════
# 磁盘闸与暂存清扫
# ══════════════════════════════════════════════════════════════════════


def test_assert_disk_space_不足即抛(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        archive_bundler, "_free_bytes_for_path", lambda _dir: 1024 * 1024 * 1024
    )
    with pytest.raises(archive_bundler.ArchiveDiskSpaceError) as caught:
        archive_bundler.assert_disk_space(str(tmp_path), 2 * 1024 * 1024 * 1024, logger)
    message = str(caught.value)
    assert "磁盘空间不足" in message
    assert "2.00 GiB" in message
    assert "1.00 GiB" in message


def test_assert_disk_space_够用放行(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        archive_bundler,
        "_free_bytes_for_path",
        lambda _dir: archive_bundler.DISK_SPACE_MARGIN_BYTES + 1,
    )
    archive_bundler.assert_disk_space(str(tmp_path), 0, logger)


def test_assert_disk_space_探盘失败降级跳过(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(_dir: str) -> int:
        raise OSError("no statvfs here")

    monkeypatch.setattr(archive_bundler, "_free_bytes_for_path", _boom)
    archive_bundler.assert_disk_space(str(tmp_path), 10**12, logger)  # 不抛


def test_sweep_stale_staging_按二十四小时(tmp_path: Path) -> None:
    staging = tmp_path / ".staging"
    stale = staging / "import-old"
    fresh = staging / "import-new"
    stale.mkdir(parents=True)
    fresh.mkdir()
    (stale / "x.txt").write_bytes(b"x")
    old_ms = 1_000_000_000_000
    os.utime(stale, (old_ms / 1000, old_ms / 1000))

    swept = archive_bundler.sweep_stale_staging(
        str(staging), logger, now_ms=old_ms + archive_bundler.STAGING_STALE_MS + 1
    )
    assert swept == 1
    assert not stale.exists()
    assert fresh.exists()


def test_sweep_stale_staging_目录不在_静默(tmp_path: Path) -> None:
    assert archive_bundler.sweep_stale_staging(str(tmp_path / "nope"), logger) == 0


# ══════════════════════════════════════════════════════════════════════
# 解包器端到端
# ══════════════════════════════════════════════════════════════════════


def _build_archive(
    target: Path,
    *,
    inner_files: dict[str, bytes] | None = None,
    extra: dict[str, bytes] | None = None,
    excluded: dict[str, bytes] | None = None,
    snapshot_rows: list[tuple[str, str]] | None = None,
) -> None:
    """造一个带真库＋manifest 的归档。`excluded` 里的条目**直接写进 zip**（绕过导出器）。"""
    payload = {"canvas.json": b'{"nodes":[]}'}
    payload.update(inner_files or {})
    with zipfile.ZipFile(target, "w") as archive:
        for name, data in payload.items():
            archive.writestr(name, data)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
        for name, data in (excluded or {}).items():
            archive.writestr(name, data)
        snapshot = Path(target).parent / "_snapshot.sqlite"
        connection = sqlite3.connect(snapshot)
        try:
            connection.execute("CREATE TABLE assets (path TEXT, candidate_path TEXT)")
            connection.executemany(
                "INSERT INTO assets VALUES (?, ?)", snapshot_rows or []
            )
            connection.commit()
        finally:
            connection.close()
        archive.write(snapshot, ".stardust/index.sqlite")
        snapshot.unlink()
        archive.writestr("manifest.json", _manifest_bytes())


def test_导入端到端_落位与清场(tmp_path: Path, service: Canvas) -> None:
    archive_path = tmp_path / "src.zip"
    _build_archive(
        archive_path,
        extra={".stardust/notes.json": b'{"path":"a.png"}'},
        excluded={"node_modules/x.js": b"x", "logs/trace.jsonl": b"t"},
    )
    dest = tmp_path / "landing"
    dest.mkdir()

    result = archive_bundler.import_project_from_zip(
        service, str(archive_path), logger, dest_dir=str(dest)
    )

    assert set(result) == {
        "targetDir",
        "name",
        "originalName",
        "opencodeSessionCount",
        "expectedOpencodeSessionCount",
        "opencodeImportError",
        "rematerializedAliasCount",
    }
    assert result["originalName"] == "MyProject"
    assert result["name"] == "MyProject"
    assert result["targetDir"] == str(dest / "MyProject")
    assert result["opencodeSessionCount"] == 0
    assert result["expectedOpencodeSessionCount"] == 0
    assert result["opencodeImportError"] is None
    assert result["rematerializedAliasCount"] == 0

    target = Path(result["targetDir"])
    assert (target / "canvas.json").read_bytes() == b'{"nodes":[]}'
    assert (target / ".stardust" / "notes.json").read_bytes() == b'{"path":"a.png"}'
    # 三件标记已删。
    assert not (target / "manifest.json").exists()
    assert not (target / ".hub").exists()
    # 剪枝生效（`node_modules` 与 `logs` 不是项目内容）。
    assert not (target / "node_modules").exists()
    assert not (target / "logs").exists()
    # 快照槽是随包那个真库、且**没被剪掉**。
    assert (target / ".stardust" / "index.sqlite").is_file()
    # 暂存清空。
    assert list((dest / archive_bundler.PROJECTS_STAGING_DIR_NAME).glob("*")) == []


def test_导入端到端_缺省落点_工作区同级目录(
    tmp_path: Path, workspace: Path, service: Canvas
) -> None:
    archive_path = tmp_path / "src.zip"
    _build_archive(archive_path)

    result = archive_bundler.import_project_from_zip(service, str(archive_path), logger)
    assert Path(result["targetDir"]).parent == workspace.parent
    assert Path(result["targetDir"]).name == "MyProject"


@pytest.mark.parametrize("inside", ["landing", ""], ids=["子目录", "工作区本身"])
def test_导入_destDir落工作区内_拒绝且不解包(
    tmp_path: Path, workspace: Path, service: Canvas, inside: str
) -> None:
    """★ P-22：`destDir` 落在工作区内 ⇒ 拒绝，连 `.staging` 都不许建。

    Why 是安全题：解包会往 `destDir` 写整棵归档内容（含用户命名的文件），
    落进工作区＝外部归档可以覆盖/污染当前项目——而 `destDir` 是调用方给的入参。
    """
    archive_path = tmp_path / "src.zip"
    _build_archive(archive_path)
    before = {entry.name for entry in workspace.iterdir()}
    dest_dir = workspace / inside if inside else workspace

    with pytest.raises(archive_bundler.ProjectImportDestinationError) as caught:
        archive_bundler.import_project_from_zip(
            service, str(archive_path), logger, dest_dir=str(dest_dir)
        )

    assert caught.value.reason == "destination_inside_workspace"
    assert {entry.name for entry in workspace.iterdir()} == before
    assert not (workspace / ".staging").exists()


def test_导入_destDir经目录联结绕回工作区_拒绝(
    tmp_path: Path, workspace: Path, service: Canvas
) -> None:
    """realpath 那道网：词法上在外的联结路径，解析后落回工作区同样拒。"""
    link = tmp_path / "ws-link"
    if not _make_junction(link, workspace):
        pytest.skip("本机建不出目录联结（非 Windows／无 cmd）")
    archive_path = tmp_path / "src.zip"
    _build_archive(archive_path)

    with pytest.raises(archive_bundler.ProjectImportDestinationError):
        archive_bundler.import_project_from_zip(
            service, str(archive_path), logger, dest_dir=str(link / "landing")
        )

    assert not (workspace / "landing").exists()


def test_导入_destDir本身是目录联结_拒绝(
    tmp_path: Path, workspace: Path, service: Canvas
) -> None:
    """★ P-22：`destDir` **本身**就是指向工作区的目录联结。

    Why 与上一条分开：父目录 realpath ＋ 拼 basename 的判定只解析父链；末段自己
    是联结时拼出来的仍是词法路径——词法在外、真身在里，守卫就漏了这一格。
    """
    link = tmp_path / "ws-link"
    if not _make_junction(link, workspace):
        pytest.skip("本机建不出目录联结（非 Windows／无 cmd）")
    archive_path = tmp_path / "src.zip"
    _build_archive(archive_path)
    before = {entry.name for entry in workspace.iterdir()}

    with pytest.raises(archive_bundler.ProjectImportDestinationError) as caught:
        archive_bundler.import_project_from_zip(
            service, str(archive_path), logger, dest_dir=str(link)
        )

    assert caught.value.reason == "destination_inside_workspace"
    assert {entry.name for entry in workspace.iterdir()} == before
    assert not (workspace / ".staging").exists()


def test_导入端到端_撞名追加_N(tmp_path: Path, service: Canvas) -> None:
    archive_path = tmp_path / "src.zip"
    _build_archive(archive_path)
    dest = tmp_path / "landing"
    dest.mkdir()
    (dest / "MyProject").mkdir()

    result = archive_bundler.import_project_from_zip(
        service, str(archive_path), logger, dest_dir=str(dest)
    )
    assert result["targetDir"] == str(dest / "MyProject-2")


def test_导入端到端_别名重化(tmp_path: Path, service: Canvas) -> None:
    archive_path = tmp_path / "src.zip"
    _build_archive(
        archive_path,
        inner_files={"dup-a.bin": b"payload payload"},
        extra={
            archive_bundler.ALIASES_NAME: json.dumps(
                {"version": 1, "entries": [{"from": "sub/dup-b.bin", "to": "dup-a.bin"}]}
            ).encode("utf-8")
        },
    )
    dest = tmp_path / "landing"
    dest.mkdir()

    result = archive_bundler.import_project_from_zip(
        service, str(archive_path), logger, dest_dir=str(dest)
    )
    assert result["rematerializedAliasCount"] == 1
    assert (Path(result["targetDir"]) / "sub" / "dup-b.bin").read_bytes() == (
        b"payload payload"
    )


def test_导入端到端_项目名覆盖(tmp_path: Path, service: Canvas) -> None:
    archive_path = tmp_path / "src.zip"
    _build_archive(archive_path)
    dest = tmp_path / "landing"
    dest.mkdir()
    result = archive_bundler.import_project_from_zip(
        service,
        str(archive_path),
        logger,
        dest_dir=str(dest),
        project_name_override="  改名后  ",
    )
    assert Path(result["targetDir"]).name == "改名后"
    assert result["originalName"] == "MyProject"


def test_导入端到端_覆盖名只含BOM_退回manifest名(
    tmp_path: Path, service: Canvas
) -> None:
    """★ 覆盖名走 **JS trim**：只含 `U+FEFF` 的覆盖名 trim 后为空
    ⇒ 退回 manifest 的 `name`；按 `.strip()` 会**产出一个不可见目录名**。
    """
    archive_path = tmp_path / "src.zip"
    _build_archive(archive_path)
    dest = tmp_path / "landing"
    dest.mkdir()

    result = archive_bundler.import_project_from_zip(
        service, str(archive_path), logger, dest_dir=str(dest), project_name_override="\ufeff"
    )
    assert Path(result["targetDir"]).name == "MyProject"


def test_导入端到端_快照库路径改写(tmp_path: Path, service: Canvas) -> None:
    """消毒改名后要顺带改暂存库里的 `path`／`candidate_path`。

    真链：归档里那份快照库有一条指向敌意文件名的行；解压出来的改名单经
    `rebase` 后喂给 `rewrite_references` 与 `post_vault_path_rewrite`（后者直调
    `src/canvas/vault_archive.py` 的 `rewrite_vault_paths`），落位后的库里两列
    都该是消毒名。
    """
    archive_path = tmp_path / "src.zip"
    _build_archive(archive_path, snapshot_rows=[("😀.txt", "😀.txt")])
    dest = tmp_path / "landing"
    dest.mkdir()

    seen: dict[str, Any] = {}
    real_rewrite = archive_bundler.rewrite_references
    real_extract = archive_bundler.extract_archive
    injected = {"from": "😀.txt", "to": "_-abc.txt"}

    def _spy(source_dir: str, rewrites: list[dict[str, str]], log: Any) -> int:
        seen["rewrites"] = list(rewrites)
        return real_rewrite(source_dir, rewrites, log)

    def _extract_then_add_rename(*args: Any, **kwargs: Any) -> list[dict[str, str]]:
        # 真解压照跑（文件要真在盘上），再补一条"本机吃了 EILSEQ 才会产出"的改名。
        return list(real_extract(*args, **kwargs)) + [injected]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(archive_bundler, "rewrite_references", _spy)
        patch.setattr(archive_bundler, "extract_archive", _extract_then_add_rename)
        result = archive_bundler.import_project_from_zip(
            service, str(archive_path), logger, dest_dir=str(dest)
        )

    assert seen["rewrites"] == [injected]
    connection = sqlite3.connect(Path(result["targetDir"]) / ".stardust" / "index.sqlite")
    try:
        assert connection.execute(
            "SELECT path, candidate_path FROM assets"
        ).fetchall() == [("_-abc.txt", "_-abc.txt")]
    finally:
        connection.close()


def test_导入端到端_归档缺_manifest_拒(tmp_path: Path, service: Canvas) -> None:
    archive_path = tmp_path / "src.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("canvas.json", b"{}")
    dest = tmp_path / "landing"
    dest.mkdir()
    with pytest.raises(archive_bundler.InvalidProjectArchiveError):
        archive_bundler.import_project_from_zip(
            service, str(archive_path), logger, dest_dir=str(dest)
        )
    assert list(dest.glob("MyProject*")) == []


def test_导入_圆转_导出再导入(tmp_path: Path, service: Canvas) -> None:
    """导出器产出的包能被解包器吃下（两器的接口自洽）。"""
    _seed_workspace(service.workspace_dir)
    exported = service.workspace_dir.parent / "round.zip"
    archive_bundler.export_project_to_zip(service, str(exported), "1.0.0", logger)

    dest = tmp_path / "landing"
    dest.mkdir()
    result = archive_bundler.import_project_from_zip(
        service, str(exported), logger, dest_dir=str(dest)
    )
    target = Path(result["targetDir"])
    assert (target / "canvas.json").is_file()
    assert (target / "assets" / "hero.png").read_bytes() == b"p" * 512
    assert (target / "sub" / "dup-b.bin").read_bytes() == bytes(range(256)) * 2


# ══════════════════════════════════════════════════════════════════════
# 路由两条（★ 本仓新增：服务层本身没有对应路由）
# ══════════════════════════════════════════════════════════════════════

EXPORT_ZIP_URL = "/api/projects/archive/export-zip"
IMPORT_ZIP_URL = "/api/projects/archive/import-zip"

INVALID_REQUEST = "INVALID_REQUEST"
INVALID_JSON = "INVALID_JSON"
PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"

# 新增路由"只收对象"那道闸（文案见 `src/server/routers/project_archive.py` 的
# `BODY_MUST_BE_OBJECT_MESSAGE`）。
BODY_MUST_BE_OBJECT = "body must be an object"

# 100kb 那一档（`ARCHIVE_JSON_LIMIT_BYTES`）——两条新增路由只带路径，不扛 payload。
ARCHIVE_JSON_LIMIT_BYTES = 100 * 1024


def test_路由表_七条且新两条是200() -> None:
    """五条恒 201（POST 创建语义）＋**新增两条恒 200**（见路由件 docstring）。"""
    table = {
        (route.path, tuple(sorted(route.methods)), route.status_code)  # type: ignore[attr-defined]
        for route in project_archive_router.routes
    }
    assert table == {
        ("/api/projects/archive/prepare-export", ("POST",), 201),
        ("/api/projects/archive/export", ("POST",), 201),
        ("/api/projects/archive/asset-hashes", ("POST",), 201),
        ("/api/projects/archive/import", ("POST",), 201),
        ("/api/projects/archive/rewrite-vault-paths", ("POST",), 201),
        (EXPORT_ZIP_URL, ("POST",), 200),
        (IMPORT_ZIP_URL, ("POST",), 200),
    }


def _empty_workspace(workspace: Path) -> None:
    _write(workspace / "canvas.json", b'{"nodes":[]}')
    _write(workspace / "assets" / "hero.png", b"p" * 512)


def test_export_zip_空体_落缺省点并回四键(
    client: TestClient, workspace: Path
) -> None:
    """`{}` ⇒ 200；缺省落点＝**工作区同级目录** ＋ `<项目名>-<时间戳>.zip`。"""
    _empty_workspace(workspace)
    response = client.post(EXPORT_ZIP_URL, json={})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"filePath", "size", "opencodeSessionCount", "dedupAliasCount"}
    produced = Path(body["filePath"])
    assert produced.parent == workspace.parent  # 同级目录，不在工作区内
    assert produced.name.startswith(f"{workspace.name}-")
    assert produced.name.endswith(".zip")
    assert body["size"] == produced.stat().st_size
    assert body["opencodeSessionCount"] == 0
    with zipfile.ZipFile(produced) as archive:
        assert "canvas.json" in archive.namelist()
        assert archive.namelist()[-1] == "manifest.json"


def test_export_zip_给_destPath_就用给的(client: TestClient, workspace: Path) -> None:
    _empty_workspace(workspace)
    dest = workspace.parent / "explicit.zip"
    response = client.post(EXPORT_ZIP_URL, json={"destPath": str(dest)})

    assert response.status_code == 200
    assert response.json()["filePath"] == str(dest)
    assert dest.is_file()


def test_export_zip_目的地落工作区内_400(client: TestClient, workspace: Path) -> None:
    """守卫那句文案固定；归 400——是入参问题，不是服务端故障。"""
    _empty_workspace(workspace)
    response = client.post(
        EXPORT_ZIP_URL, json={"destPath": str(workspace / "inside.zip")}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": (
            "项目归档导出到 zip 失败："
            "Export destination must be outside the project folder"
        ),
    }
    assert not (workspace / "inside.zip").exists()


def test_export_zip_目标已存在_400_不覆盖(
    client: TestClient, workspace: Path
) -> None:
    """★ P-21：路由把"目标已存在"归 400（入参问题），已有文件一个字节都不动。"""
    _empty_workspace(workspace)
    dest = workspace.parent / "taken.zip"
    dest.write_bytes(b"keep me")

    response = client.post(EXPORT_ZIP_URL, json={"destPath": str(dest)})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": (
            "项目归档导出到 zip 失败："
            f"导出目标已存在同名文件，不能覆盖：{dest}"
        ),
    }
    assert dest.read_bytes() == b"keep me"


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"destPath": 5}, "destPath must be a string"),
        ({"destPath": ""}, "destPath should not be empty"),
        ({"destPath": None}, None),  # null 放行 ⇒ 走缺省点
    ],
)
def test_export_zip_destPath_逐格(
    client: TestClient, workspace: Path, payload: dict[str, Any], message: str | None
) -> None:
    _empty_workspace(workspace)
    response = client.post(EXPORT_ZIP_URL, json=payload)
    if message is None:
        assert response.status_code == 200
        assert Path(response.json()["filePath"]).parent == workspace.parent
        return
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": message}


def test_export_zip_宽收_多余键忽略_数组体400(
    client: TestClient, workspace: Path
) -> None:
    """新增路由无 whitelist：多余键**忽略**（不是 `property x should not exist`）；
    但数组体挡在 `body must be an object`（否则 `list.get` 会炸成 500）。"""
    _empty_workspace(workspace)

    tolerant = client.post(EXPORT_ZIP_URL, json={"whatever": 1, "destPath": None})
    assert tolerant.status_code == 200

    array_body = client.post(EXPORT_ZIP_URL, json=[1, 2])
    assert array_body.status_code == 400
    assert array_body.json() == {"code": INVALID_REQUEST, "message": BODY_MUST_BE_OBJECT}


def test_export_zip_超100kb_413(client: TestClient, workspace: Path) -> None:
    """两条自创路由落 100kb 那一档（只带路径，不扛 payload，不切 256mb）。"""
    _empty_workspace(workspace)
    response = client.post(
        EXPORT_ZIP_URL, content=b"x" * (ARCHIVE_JSON_LIMIT_BYTES + 1)
    )
    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE}


def test_export_zip_坏JSON_400(client: TestClient, workspace: Path) -> None:
    _empty_workspace(workspace)
    response = client.post(
        EXPORT_ZIP_URL, content=b"{oops", headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_JSON}


def test_import_zip_落位并回七键(
    client: TestClient, workspace: Path, tmp_path: Path
) -> None:
    """`{zipPath, destDir}` ⇒ 200 且回体带 `targetDir`。"""
    archive_path = tmp_path / "src.zip"
    _build_archive(archive_path)
    dest = tmp_path / "landing"
    dest.mkdir()

    response = client.post(
        IMPORT_ZIP_URL, json={"zipPath": str(archive_path), "destDir": str(dest)}
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "targetDir",
        "name",
        "originalName",
        "opencodeSessionCount",
        "expectedOpencodeSessionCount",
        "opencodeImportError",
        "rematerializedAliasCount",
    }
    target = Path(body["targetDir"])
    assert target.parent == dest
    assert target.name == "MyProject"
    assert (target / "canvas.json").is_file()
    assert not (target / "manifest.json").exists()  # 三件标记已删
    # **不碰当前工作区**：解出来的目录与三件标记都不许落进工作区。
    workspace_names = {entry.name for entry in workspace.iterdir()}
    assert "MyProject" not in workspace_names
    assert "manifest.json" not in workspace_names
    assert ".staging" not in workspace_names


def test_导出导入往返_活库槽可写且数据文件在(
    workspace: Path, service: Canvas, tmp_path: Path
) -> None:
    """导出 → 导入 → 新工作区按活动目录开库且可写。"""
    _write(workspace / "canvas.json", b"{}")
    _write(workspace / "roundtrip.txt", b"hello")
    archive_path = tmp_path / "roundtrip.zip"
    archive_bundler.export_project_to_zip(service, str(archive_path), "1", logger)

    landing = tmp_path / "landing"
    landing.mkdir()
    result = archive_bundler.import_project_from_zip(
        service, str(archive_path), logger, dest_dir=str(landing)
    )
    target = Path(result["targetDir"])
    assert (target / "roundtrip.txt").read_bytes() == b"hello"

    active_slot = target / internal_storage.internal_relative_subpath("index.sqlite")
    assert active_slot.is_file()
    imported = Canvas(target / "canvas.json")
    try:
        assert Path(imported.vault_store.index_path) == active_slot
        with imported.vault_store.write_transaction():
            pass
    finally:
        imported.vault_store.close()


def test_import_zip_缺省_destDir_工作区同级(
    client: TestClient, workspace: Path, tmp_path: Path
) -> None:
    archive_path = tmp_path / "src.zip"
    _build_archive(archive_path)

    response = client.post(IMPORT_ZIP_URL, json={"zipPath": str(archive_path)})
    assert response.status_code == 200
    assert Path(response.json()["targetDir"]).parent == workspace.parent


def test_import_zip_destDir落工作区内_400_可识别码(
    client: TestClient, workspace: Path, tmp_path: Path
) -> None:
    """★ P-22：路由把"解包目录落工作区内"归 400，**码可识别**（前端据此给可读提示）。"""
    archive_path = tmp_path / "src.zip"
    _build_archive(archive_path)

    response = client.post(
        IMPORT_ZIP_URL,
        json={"zipPath": str(archive_path), "destDir": str(workspace / "landing")},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": "IMPORT_DEST_INSIDE_WORKSPACE",
        "message": (
            "项目归档从 zip 导入失败："
            "Import destination must be outside the workspace folder"
        ),
    }
    assert not (workspace / "landing").exists()
    assert not (workspace / ".staging").exists()


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({}, "zipPath should not be empty"),
        ({"zipPath": None}, "zipPath should not be empty"),
        ({"zipPath": ""}, "zipPath should not be empty"),
        # 数字过得了 `isNotEmpty`（非 null/undefined/空串）⇒ 第一条消息落在型别那一格。
        ({"zipPath": 5}, "zipPath must be a string"),
        ({"zipPath": "a.zip", "destDir": 5}, "destDir must be a string"),
        ({"zipPath": "a.zip", "destDir": ""}, "destDir should not be empty"),
    ],
)
def test_import_zip_字段逐格(
    client: TestClient, payload: dict[str, Any], message: str
) -> None:
    response = client.post(IMPORT_ZIP_URL, json=payload)
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": message}


def test_import_zip_数组体400(client: TestClient) -> None:
    response = client.post(IMPORT_ZIP_URL, json=["a.zip"])
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": BODY_MUST_BE_OBJECT}


def test_import_zip_非归档_400_文案逐字(client: TestClient, tmp_path: Path) -> None:
    """归档不合规 ⇒ 400（与五条那条 `/import` 同一判据），文案取服务层那句。"""
    archive_path = tmp_path / "not-a-hub.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("canvas.json", b"{}")

    response = client.post(IMPORT_ZIP_URL, json={"zipPath": str(archive_path)})
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": (
            "项目归档从 zip 导入失败："
            "不是本产品的项目归档：缺少 manifest.json"
        ),
    }


def test_import_zip_路径不存在_400(client: TestClient, tmp_path: Path) -> None:
    """路径不存在＝入参问题 ⇒ 400（不是 500）。"""
    response = client.post(IMPORT_ZIP_URL, json={"zipPath": str(tmp_path / "nope.zip")})
    assert response.status_code == 400
    payload = response.json()
    assert payload["code"] == INVALID_REQUEST
    assert payload["message"].startswith("项目归档从 zip 导入失败：")


def test_import_zip_宽收_多余键忽略(client: TestClient, tmp_path: Path) -> None:
    archive_path = tmp_path / "src.zip"
    _build_archive(archive_path)
    dest = tmp_path / "landing"
    dest.mkdir()
    response = client.post(
        IMPORT_ZIP_URL,
        json={"zipPath": str(archive_path), "destDir": str(dest), "extra": True},
    )
    assert response.status_code == 200


def test_两条路由_圆转(client: TestClient, workspace: Path) -> None:
    """路由层圆转：`export-zip` 产出的包能被 `import-zip` 吃下。"""
    _empty_workspace(workspace)
    exported = client.post(EXPORT_ZIP_URL, json={})
    assert exported.status_code == 200
    zip_path = exported.json()["filePath"]

    dest = Path(zip_path).parent / "round-landing"
    dest.mkdir()
    imported = client.post(
        IMPORT_ZIP_URL, json={"zipPath": zip_path, "destDir": str(dest)}
    )
    assert imported.status_code == 200
    target = Path(imported.json()["targetDir"])
    assert (target / "canvas.json").read_bytes() == b'{"nodes":[]}'
    assert (target / "assets" / "hero.png").read_bytes() == b"p" * 512


# ══════════════════════════════════════════════════════════════════════
# 错误码补充用例（500 两支 ＋ import 413 独立用例）
# ══════════════════════════════════════════════════════════════════════

# 500 的码（本地字面量钉出网值——不 import 被测常量）。
INTERNAL_ERROR = "INTERNAL_ERROR"


def test_export_zip_服务层失败_500(client: TestClient, workspace: Path) -> None:
    """其余（非目的地守卫）的服务层失败 ⇒ 500（错误码分派"其余 ⇒ 500"那一格）。

    造法：把 `<ws>/.stardust/.tmp` 先占成一个**文件** ⇒ 快照那一步必然炸。
    用哨兵格证 500 支在，不钉 Python 的报错文案。
    """
    _empty_workspace(workspace)
    (workspace / ".stardust" / ".tmp").write_text("not a directory", encoding="utf-8")

    response = client.post(EXPORT_ZIP_URL, json={})

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == INTERNAL_ERROR
    assert body["message"].startswith("项目归档导出到 zip 失败：")
    assert not list(workspace.parent.glob("*.zip"))  # 失败不落半成品


def test_import_zip_服务层失败_500(client: TestClient, tmp_path: Path) -> None:
    """其余（非归档不合规／路径不存在）的服务层失败 ⇒ 500（错误码分派"其余 ⇒ 500"那一格）。

    造法：`zipPath` 指一个**目录**——preflight 开档抛 OSError（既不是 `BadZipFile`
    也不是 `FileNotFoundError`）⇒ 落到路由的兜底 500 支。用哨兵格证支在，不钉平台
    报错文案（Windows 上是 PermissionError，文案不做匹配）。
    """
    directory = tmp_path / "not-an-archive"
    directory.mkdir()

    response = client.post(IMPORT_ZIP_URL, json={"zipPath": str(directory)})

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == INTERNAL_ERROR
    assert body["message"].startswith("项目归档从 zip 导入失败：")


def test_import_zip_超100kb_413(client: TestClient) -> None:
    """import 侧同挂 100kb 档（与 export 共用同一 reader）。"""
    response = client.post(
        IMPORT_ZIP_URL, content=b"x" * (ARCHIVE_JSON_LIMIT_BYTES + 1)
    )
    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE}
