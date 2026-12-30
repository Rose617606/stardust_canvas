r"""P-22 接缝：归档导入的 `destDir`／`.staging` 必须落在工作区外。

## 守卫现状（先读源码，再写判据）

- 服务层：`src/canvas/archive_bundler.py` 的
  `assert_import_destination_outside_workspace`——两道判据（`abspath` 词法 ＋
  `realpath` 防 symlink/目录联结绕过）；`import_project_from_zip` 在**任何写入之前**
  调用它（`preflight` 之后、`os.makedirs(landing_root)` 之前）。
- 路由层：`src/server/routers/project_archive.py` 的 `import_zip_route` 捕获
  `ProjectImportDestinationError` ⇒ **400**，码 `IMPORT_DEST_INSIDE_WORKSPACE`
  （前端按码给可读提示），消息前缀
  `项目归档从 zip 导入失败：`。
- 既有证人：`tests/canvas/test_archive_bundler.py` 的服务层/路由层三格
  （`test_导入_destDir落工作区内_拒绝且不解包`、两个目录联结格、
  `test_import_zip_destDir落工作区内_400_可识别码`）。

本测试补的是**整栈接缝**格：真 `create_app` ＋ `install_web_serving` ＋ 真
`TestClient`，而不是裸 `FastAPI()` 自挂 router——确认守卫在真入口装配下同样生效。

## 本测试钉什么

1. `destDir` 指向工作区内（工作区根本身／`<ws>/sub/..`）⇒ 400、不解包；
2. **P-22 追加向量**（committed 用例，不只留临时探针）：大小写、尾点、尾空格、
   8.3 短名、UNC、`\\?\` 扩展前缀、`..`、目录联结（destDir 本身／联结父目录）——
   全部按"工作区内"拒绝（400 ＋ 可识别码），且工作区文件面不变；
3. **P-22 真绕过（开发探针发现）**：`destDir` 本身在工作区外，但**预先把
   `<destDir>/.staging` 做成目录联结指回工作区**。修复前 `.staging` 守卫不存在 ⇒
   暂存/解包被重定向进工作区（可成功导入，red）；修复后应在
   `_make_temp_staging_dir` **之前**拒绝：400 ＋ `IMPORT_DEST_INSIDE_WORKSPACE`、
   零落盘（tripwire 证"暂存目录一次都没分配"＋工作区文件面不变）。
4. **realpath `OSError` fail-closed**：monkeypatch `os.path.realpath` 对目标抛
   `OSError` ⇒ 服务层 `ProjectImportDestinationError`、路由 400 ＋可识别码、零写入/
   零暂存。修复前旧口径 `return` 放行（"解析不了不等于在里面"）——那是 fail-open。

## 修复后应断的句子

- 同一个守卫必须同时罩住**落点** `landing_root` 与**暂存父** `landing_root/.staging`
  （两者都是"解包会往里写"的根）；
- `realpath` 解析失败 ⇒ **fail-closed**（无法证明"在外面"就拒绝），不许静默放行。

## 隔离

工作区、归档、联结都在 `tmp_path`；假归档是最小合法包（manifest ＋ canvas.json），
`preflight` 能过、守卫在落盘前接住。零真网、零云端。
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import subprocess
import zipfile
from pathlib import Path
from typing import Any, Final

import pytest
from fastapi.testclient import TestClient

from canvas import archive_bundler
from server.app import create_app
from server.entry import install_web_serving
from server.routers.project_archive import (
    IMPORT_DEST_INSIDE_WORKSPACE_CODE,
    IMPORT_ZIP_PATH,
)

# ── 常量（不许魔法串）──────────────────────────────────────────────────

ARCHIVE_MAGIC: Final = "stardust-project"
ARCHIVE_MANIFEST_VERSION: Final = 2
ARCHIVE_PROJECT_NAME: Final = "GuardProbe"
ARCHIVE_APP_VERSION: Final = "0.1.0"
ARCHIVE_EXPORTED_AT: Final = "2026-10-19T00:00:00.000Z"

EXPECTED_MESSAGE: Final = (
    "项目归档从 zip 导入失败："
    "Import destination must be outside the workspace folder"
)

ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_STARDUST_ASSET_CENTER_DIR: Final = "STARDUST_ASSET_CENTER_DIR"
ENV_STARDUST_WORKSPACE_INSTANCE_ID: Final = "STARDUST_WORKSPACE_INSTANCE_ID"
ENV_STARDUST_WORKSPACE_GENERATION: Final = "STARDUST_WORKSPACE_GENERATION"

STAGING_DIR_NAME: Final = ".staging"


# ── 最小合法归档（preflight 能过；守卫在落盘前接住）────────────────────


def _manifest_bytes() -> bytes:
    return json.dumps(
        {
            "magic": ARCHIVE_MAGIC,
            "manifestVersion": ARCHIVE_MANIFEST_VERSION,
            "name": ARCHIVE_PROJECT_NAME,
            "appVersion": ARCHIVE_APP_VERSION,
            "exportedAt": ARCHIVE_EXPORTED_AT,
            "sourceDirectory": "/src/GuardProbe",
            "opencodeSessionCount": 0,
            "archiveFormat": 2,
            "dedupAliasCount": 0,
        },
        ensure_ascii=False,
    ).encode("utf-8")


def _build_minimal_archive(target: Path) -> None:
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("canvas.json", b'{"nodes":[]}')
        archive.writestr("manifest.json", _manifest_bytes())


# ── Windows 路径形态的小工具 ────────────────────────────────────────────


def _make_junction(link: Path, target: Path) -> bool:
    """Windows 目录联结（不需要开发者模式）——`os.symlink` 在本机要提权。"""
    if os.name != "nt":
        return False
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0 and link.exists()


def _short_path(path: Path) -> str | None:
    """8.3 短名（`GetShortPathNameW`）；没有独立短名/非 Windows ⇒ None。"""
    if os.name != "nt":
        return None
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(  # type: ignore[attr-defined]
        str(path), buffer, len(buffer)
    )
    if length == 0:
        return None
    short = buffer.value
    return short if short and short != str(path) else None


def _unc_path(path: Path) -> str | None:
    """`C:\\x\\y` → `\\\\localhost\\C$\\x\\y`（本机管理共享形态的 UNC）。"""
    drive, tail = os.path.splitdrive(str(path))
    if len(drive) != 2 or drive[1] != ":" or not tail:
        return None
    return f"\\\\localhost\\{drive[0]}$" + tail


def _workspace_snapshot(workspace: Path) -> list[tuple[str, int]]:
    """工作区文件面（相对路径＋字节数；目录记 -1）——"零落盘"的对照底。"""
    entries: list[tuple[str, int]] = []
    for path in sorted(workspace.rglob("*")):
        relative = path.relative_to(workspace).as_posix()
        entries.append(
            (relative, path.stat().st_size if path.is_file() else -1)
        )
    return entries


# ── 真工作区 ＋ 真入口装配 ─────────────────────────────────────────────


class _Scene:
    def __init__(self, workspace: Path, app: Any) -> None:
        self.workspace = workspace
        self.app = app

    def client(self) -> TestClient:
        return TestClient(self.app)

    def import_zip(self, client: TestClient, zip_path: Path, dest_dir: str) -> Any:
        return client.post(
            IMPORT_ZIP_PATH,
            json={"zipPath": str(zip_path), "destDir": dest_dir},
        )


@pytest.fixture(autouse=True)
def hermetic_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉开发机上的残留配置；测试只吃自己给的那份输入。"""
    for name in (
        ENV_STARDUST_WORKSPACE_INSTANCE_ID,
        ENV_STARDUST_WORKSPACE_GENERATION,
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(ENV_STARDUST_DATA_DIR, str(tmp_path / "hub"))
    monkeypatch.setenv(ENV_STARDUST_ASSET_CENTER_DIR, str(tmp_path / "asset-center"))


@pytest.fixture
def scene(tmp_path: Path) -> _Scene:
    """真工作区＋真 `create_app`；`install_web_serving` 是 `entry.main` 的第二跳。"""
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True)
    (workspace / "canvas.json").write_text(
        json.dumps(
            {"version": 1, "mode": "workflow", "nodes": [], "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    app = create_app(workspace / "canvas.json")
    install_web_serving(app)
    return _Scene(workspace, app)


def _assert_rejected_without_writes(
    scene: _Scene,
    response: Any,
    *,
    before: list[tuple[str, int]],
    dest_dir: str,
) -> None:
    """共用判据：400＋可识别码；`.staging`/归档目录都没出现；工作区文件面不变。"""
    assert response.status_code == 400, (
        f"destDir={dest_dir!r} 应被拒绝（400），实际 {response.status_code}："
        f"{response.text}"
    )
    assert response.json() == {
        "code": IMPORT_DEST_INSIDE_WORKSPACE_CODE,
        "message": EXPECTED_MESSAGE,
    }, f"P-22 的 400 体变了：{response.json()!r}"

    assert not (scene.workspace / STAGING_DIR_NAME).exists(), (
        "守卫应在任何写入之前拒绝；工作区里出现 `.staging` 说明解包已经开始。"
    )
    assert not (scene.workspace / ARCHIVE_PROJECT_NAME).exists(), (
        "守卫拒绝后仍落了归档目录——解包没有被真正拦下。"
    )
    after = _workspace_snapshot(scene.workspace)
    assert after == before, (
        "守卫拒绝后工作区文件面变了（解包/暂存发生了写入）："
        f"before={before!r}, after={after!r}"
    )


# ── 1. destDir 落工作区内：400、不解包、工作区文件面不变 ────────────────


@pytest.mark.parametrize(
    "dest_dir_factory",
    [
        pytest.param(lambda ws: ws, id="workspace-root"),
        pytest.param(lambda ws: ws / "sub" / "..", id="lexical-loop-back-inside"),
    ],
)
def test_destDir落工作区内_400_不解包(
    scene: _Scene,
    tmp_path: Path,
    dest_dir_factory: Any,
) -> None:
    """真入口装配下复证 P-22 守卫：400＋可识别码，且**任何写入都没发生**。"""
    archive_path = tmp_path / "src.zip"
    _build_minimal_archive(archive_path)
    dest_dir = dest_dir_factory(scene.workspace)
    before = _workspace_snapshot(scene.workspace)

    with scene.client() as client:
        response = scene.import_zip(client, archive_path, str(dest_dir))

    _assert_rejected_without_writes(
        scene, response, before=before, dest_dir=str(dest_dir)
    )


# ── 2. 关键路径向量：全部按"工作区内"拒绝（Windows 专属形态在非 Windows 跳过）──


def _resolve_vector(vector: str, workspace: Path, tmp_path: Path) -> str:
    """把向量名解析成 destDir 字符串；形态不成立时 `pytest.skip`。"""
    if vector == "case":
        if os.name != "nt":
            pytest.skip("大小写不敏感是 Windows 语义")
        return str(workspace).upper()
    if vector == "trailing_dot":
        if os.name != "nt":
            pytest.skip("尾点归一化是 Win32 语义")
        return str(workspace) + "."
    if vector == "trailing_space":
        if os.name != "nt":
            pytest.skip("尾空格归一化是 Win32 语义")
        return str(workspace) + " "
    if vector == "short83":
        short = _short_path(workspace)
        if short is None:
            pytest.skip("本机没有独立 8.3 短名（或非 Windows）")
        return short
    if vector == "unc":
        unc = _unc_path(workspace)
        if unc is None:
            pytest.skip("拿不到本机 UNC 形态（非常规盘符路径）")
        return unc
    if vector == "extended":
        if os.name != "nt":
            pytest.skip("`\\\\?\\` 扩展前缀是 Win32 语义")
        return "\\\\?\\" + str(workspace)
    if vector == "dotdot":
        return str(tmp_path / "offstage" / ".." / workspace.name)
    if vector == "junction_self":
        link = tmp_path / "vector-junction-self"
        if not _make_junction(link, workspace):
            pytest.skip("本机建不出目录联结（或非 Windows）")
        return str(link)
    if vector == "junction_parent":
        link = tmp_path / "vector-junction-parent"
        if not _make_junction(link, workspace):
            pytest.skip("本机建不出目录联结（或非 Windows）")
        return str(link / "landing")
    raise AssertionError(f"未登记的向量：{vector!r}")


@pytest.mark.parametrize(
    "vector",
    [
        "case",
        "trailing_dot",
        "trailing_space",
        "short83",
        "unc",
        "extended",
        "dotdot",
        "junction_self",
        "junction_parent",
    ],
)
def test_destDir关键向量均被拒_400_不解包(
    scene: _Scene, tmp_path: Path, vector: str
) -> None:
    """大小写/尾点/尾空格/8.3/UNC/`\\\\?\\`/`..`/目录联结——逐个钉进 committed 用例。

    今天（守卫已有词法＋realpath 两道）应全绿；任何一个向量漏放，都是 P-22 的
    真绕过面。
    """
    archive_path = tmp_path / "src.zip"
    _build_minimal_archive(archive_path)
    dest_dir = _resolve_vector(vector, scene.workspace, tmp_path)
    before = _workspace_snapshot(scene.workspace)

    with scene.client() as client:
        response = scene.import_zip(client, archive_path, dest_dir)

    _assert_rejected_without_writes(
        scene, response, before=before, dest_dir=dest_dir
    )


# ── 3. P-22 真绕过：`<destDir>/.staging` 预置成指回工作区的目录联结 ──────


def test_staging目录联结指回工作区_400_零落盘(
    scene: _Scene,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """destDir 在外、但 `.staging` 被重定向进工作区——必须在分配暂存目录之前拒绝。

    修复前红点：`.staging` 守卫不存在 ⇒ `_make_temp_staging_dir` 被调用、暂存/解包
    写进工作区，导入成功回 200。
    修复后：400 `IMPORT_DEST_INSIDE_WORKSPACE`；`calls == []`（一次都没分配）；
    `dest/.staging` 下不新增任何条目；工作区文件面不变。
    """
    archive_path = tmp_path / "src.zip"
    _build_minimal_archive(archive_path)

    dest_dir = tmp_path / "landing"
    dest_dir.mkdir()
    staging_junction = dest_dir / STAGING_DIR_NAME
    if not _make_junction(staging_junction, scene.workspace):
        pytest.skip("本机建不出目录联结（或非 Windows）")

    # 联结目标就是工作区：`.staging` 下的条目面 ≈ 工作区文件面。
    links_before = sorted(entry.name for entry in staging_junction.iterdir())
    workspace_before = _workspace_snapshot(scene.workspace)

    # Tripwire：一旦分配暂存目录，就算"已经往 .staging 写了"（哪怕随后被 finally 清掉）。
    calls: list[str] = []
    real_make = archive_bundler._make_temp_staging_dir

    def _tripwire(staging_parent: str) -> str:
        calls.append(staging_parent)
        return real_make(staging_parent)

    monkeypatch.setattr(
        archive_bundler, "_make_temp_staging_dir", _tripwire
    )

    with scene.client() as client:
        response = scene.import_zip(client, archive_path, str(dest_dir))

    _assert_rejected_without_writes(
        scene, response, before=workspace_before, dest_dir=str(dest_dir)
    )
    assert calls == [], (
        "守卫应在 `_make_temp_staging_dir` **之前**拒绝；实际已分配暂存目录："
        f"{calls!r}（`.staging` 已把写入重定向进工作区）。"
    )
    links_after = sorted(entry.name for entry in staging_junction.iterdir())
    assert links_after == links_before, (
        "`<destDir>/.staging` 下新增了条目——解包经联结写进了工作区。"
        f"before={links_before!r}, after={links_after!r}"
    )
    assert not (dest_dir / ARCHIVE_PROJECT_NAME).exists(), (
        "守卫拒绝后归档仍落到了 destDir——解包没有被真正拦下。"
    )


# ── 4. realpath OSError：无法证明"在外面" ⇒ fail-closed 拒绝 ─────────────


def test_realpath解析失败_fail_closed_服务层拒绝且路由400_零写入(
    scene: _Scene,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`realpath` 对目标抛 `OSError` ⇒ 拒绝（不是"安全地放行"）。

    旧口径：解析不了 ⇒ `return`（放行）——那是 fail-open：guard 的判断被跳过，
    解包照常进行。修复后：`ProjectImportDestinationError`（服务层）/ 400
    `IMPORT_DEST_INSIDE_WORKSPACE`（路由），且零写入、零暂存。

    做法：`destDir` 在工作区外且已存在（走 `_resolve_canonical_destination` 的
    "目标自身 realpath" 分支）；monkeypatch `os.path.realpath` 只对**该目标**
    抛 `OSError`，其余路径（工作区、pytest 内部）一律委托真实现。
    """
    archive_path = tmp_path / "src.zip"
    _build_minimal_archive(archive_path)

    dest_dir = tmp_path / "landing"
    dest_dir.mkdir()
    before = _workspace_snapshot(scene.workspace)

    calls: list[str] = []
    real_make = archive_bundler._make_temp_staging_dir

    def _tripwire(staging_parent: str) -> str:
        calls.append(staging_parent)
        return real_make(staging_parent)

    monkeypatch.setattr(archive_bundler, "_make_temp_staging_dir", _tripwire)

    target = os.path.abspath(str(dest_dir))
    real_realpath = os.path.realpath

    def _failing_realpath(path: Any, *args: Any, **kwargs: Any) -> str:
        if os.path.normcase(os.fspath(path)) == os.path.normcase(target):
            raise OSError("simulated realpath failure")
        return real_realpath(path, *args, **kwargs)

    monkeypatch.setattr(os.path, "realpath", _failing_realpath)

    # ① 服务层：直接调用 ⇒ ProjectImportDestinationError。
    with pytest.raises(archive_bundler.ProjectImportDestinationError):
        archive_bundler.import_project_from_zip(
            scene.app.state.canvas_service,
            str(archive_path),
            logging.getLogger("test.p22.realpath"),
            dest_dir=str(dest_dir),
        )

    # ② 路由层：同一失败面 ⇒ 400 ＋可识别码。
    with scene.client() as client:
        response = scene.import_zip(client, archive_path, str(dest_dir))

    _assert_rejected_without_writes(
        scene, response, before=before, dest_dir=str(dest_dir)
    )
    assert calls == [], (
        "realpath 解析失败时仍分配了暂存目录——守卫没有 fail-closed："
        f"{calls!r}"
    )
    assert not (dest_dir / ARCHIVE_PROJECT_NAME).exists(), (
        "realpath 解析失败后归档仍落到了 destDir——fail-open 放行了。"
    )
