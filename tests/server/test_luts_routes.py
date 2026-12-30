"""LUT 预设库四条路由（`src/server/routers/luts.py`）。

## 期望值的口径

- **预设资产**：测试在临时目录生成 `.cube` 文件，并用
  `monkeypatch.setattr(luts_module, "PRESETS_DIR", tmp_presets_dir)` 指进去；
  期望值从这份临时资产现读，不依赖随包目录是否存在。
- **对外文案**：下面的断言钉的是那几句对外句子（写死在本文件里，不从被测模块 import——
  句子是契约，import 就钉不住了）。

## 错误体的口径

本仓约定出 `{code, message}`：`message` 是对外契约句子，`code` 是错误分类码。

## 夹具管什么、不管什么

`client` fixture **自己 `include_router`**（这个文件不碰 `app.py`），
所以它管的是**路由体**：四条路由的状态码、出网形状、错误格。
工作区用 `tmp_path`（不碰真 `.stardust`）；预设用 tmp 目录 ＋ monkeypatch。
⚠️ 它管不了 `app.py` 的接线——接线单独按 `test_app_router_wiring_audio_peaks.py`
的样式钉一条。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.service import Canvas
from server.routers import luts

# ── 对外契约文案（写死在本文件；断言直接比对）──────────────────────────

NAME_REQUIRED_MESSAGE = "缺少 name 查询参数"
FILE_REQUIRED_MESSAGE = "缺少文件"
INVALID_NAME_MESSAGE = "LUT 名称无效"
NAME_TOO_LONG_MESSAGE = "LUT 名称过长（上限 200 字节）"
EXTENSION_REQUIRED_MESSAGE = "LUT name must end with .cube"
RESERVED_NAME_MESSAGE = "LUT name uses a reserved device name"
PRESET_IMMUTABLE_MESSAGE = "内置 LUT 预设不可删除"
FILE_TOO_LARGE_MESSAGE = "文件过大"  # multipart 文件超限 → 413

MAX_NAME_BYTES = 200  # 名字字节上限
MAX_IMPORT_BYTES = 32 * 1024 * 1024  # 导入文件上限（32 MiB）


# ── 夹具 ────────────────────────────────────────────────────────────────


class _Workspace:
    """tmp 工作区：`canvas.json` 的父目录就是工作区根（`Canvas.workspace_dir`）。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.luts_dir = root / ".stardust" / "luts"

    def put_lut(self, name: str, text: str) -> Path:
        """往 `<工作区>/.stardust/luts/` 放一个用户件。"""
        self.luts_dir.mkdir(parents=True, exist_ok=True)
        path = self.luts_dir / name
        path.write_bytes(text.encode("utf-8"))
        return path


@pytest.fixture()
def workspace(tmp_path: Path) -> _Workspace:
    return _Workspace(tmp_path)


@pytest.fixture()
def presets_dir(tmp_path: Path) -> Path:
    """临时内置预设目录：两个 `.cube` 文件，供列表/读取/删除用例共用。"""
    directory = tmp_path / "luts-presets"
    directory.mkdir()
    for name, text in (("warm.cube", "# warm\n"), ("cool.cube", "# cool\n")):
        (directory / name).write_bytes(text.encode("utf-8"))
    return directory


@pytest.fixture()
def client(
    workspace: _Workspace, presets_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    """自挂路由的最小 app：`_service(request)` 那一格照真接线走 `app.state.canvas_service`。"""
    monkeypatch.setattr(luts, "PRESETS_DIR", presets_dir)
    app = FastAPI()
    app.state.canvas_service = Canvas(workspace.root / "canvas.json")
    app.include_router(luts.router)
    return TestClient(app)


# ── 小工具 ──────────────────────────────────────────────────────────────


def _preset_names() -> list[str]:
    """盘上预设名（码点序）——从被 monkeypatch 的临时目录现读。"""
    return sorted(path.name for path in luts.PRESETS_DIR.glob("*.cube"))


# ── F-24：GET /api/luts ────────────────────────────────────────────────


def test_list_预设在前_工作区在后且无isPreset键(
    client: TestClient, workspace: _Workspace
) -> None:
    """排序＝预设排前、组内名字序；工作区项**没有 isPreset 键**
    （不是 false，是键都不在）。"""
    workspace.put_lut("mine.cube", "# mine\n")
    response = client.get("/api/luts")
    assert response.status_code == 200
    body = response.json()
    assert list(body.keys()) == ["luts"]  # 顶层只有 luts 键
    entries: list[dict[str, Any]] = body["luts"]
    preset_names = _preset_names()
    assert [entry["name"] for entry in entries] == [*preset_names, "mine.cube"]
    for entry in entries[:-1]:
        assert set(entry.keys()) == {"name", "sizeBytes", "mtime", "isPreset"}
        assert entry["isPreset"] is True
    last = entries[-1]
    assert set(last.keys()) == {"name", "sizeBytes", "mtime"}
    stat = (workspace.luts_dir / "mine.cube").stat()
    assert last["sizeBytes"] == stat.st_size
    # mtime 是**毫秒数**，与盘上 stat 对得上。
    assert last["mtime"] == pytest.approx(stat.st_mtime_ns / 1_000_000)


def test_list_预设逐项与盘上资产对齐(client: TestClient, presets_dir: Path) -> None:
    """临时目录里的每个预设都出现在清单里，sizeBytes 与盘上那一个文件一致。"""
    entries: list[dict[str, Any]] = client.get("/api/luts").json()["luts"]
    presets = [entry for entry in entries if entry.get("isPreset")]
    assert len(presets) == len(_preset_names()) == 2
    for entry in presets:
        path = presets_dir / str(entry["name"])
        assert path.is_file()
        assert entry["sizeBytes"] == path.stat().st_size


def test_list_同名_工作区覆盖预设并丢isPreset标记(
    client: TestClient, workspace: _Workspace
) -> None:
    """去重按插入顺序：预设先入、工作区后入 ⇒ 同名时工作区条目**覆盖**
    预设条目，连带**丢掉 isPreset 标记**。"""
    local_text = "# local override\n"
    workspace.put_lut("warm.cube", local_text)
    entries: list[dict[str, Any]] = client.get("/api/luts").json()["luts"]
    names = [entry["name"] for entry in entries]
    assert names.count("warm.cube") == 1
    entry = next(item for item in entries if item["name"] == "warm.cube")
    assert "isPreset" not in entry
    assert entry["sizeBytes"] == len(local_text.encode("utf-8"))


def test_list_组内码点序_非locale序(client: TestClient, workspace: _Workspace) -> None:
    """组内落**码点序**——数字 < 大写 < 小写（与按 locale 排序可能不同）。
    （⚠️ 选名避开同一目录里只差大小写的对——Windows 目录大小写不敏感，
    那种对放不进两个文件。）"""
    for name in ("0.cube", "B.cube", "a.cube"):
        workspace.put_lut(name, "# x\n")
    names: list[str] = [entry["name"] for entry in client.get("/api/luts").json()["luts"]]
    workspace_names = [name for name in names if name in {"0.cube", "B.cube", "a.cube"}]
    assert workspace_names == ["0.cube", "B.cube", "a.cube"]


def test_list_非cube与非普通文件不收(client: TestClient, workspace: _Workspace) -> None:
    """收录条件：普通文件且后缀为 `.cube`（大小写不敏感）：
    `.txt` 不收、目录改名 `.cube` 也不收；大写后缀命中但**保留原名**出网。"""
    workspace.luts_dir.mkdir(parents=True, exist_ok=True)
    (workspace.luts_dir / "note.txt").write_bytes(b"x")
    (workspace.luts_dir / "UPPER.CUBE").write_bytes(b"x")
    (workspace.luts_dir / "dir.cube").mkdir()
    names: list[str] = [entry["name"] for entry in client.get("/api/luts").json()["luts"]]
    assert "note.txt" not in names
    assert "dir.cube" not in names
    assert "UPPER.CUBE" in names


def test_预设目录不存在_优雅降级(
    workspace: _Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """随包预设目录缺失（或清空）时：列表只回工作区件、读取回 400，不崩。"""
    monkeypatch.setattr(luts, "PRESETS_DIR", tmp_path / "no-such-presets")
    app = FastAPI()
    app.state.canvas_service = Canvas(workspace.root / "canvas.json")
    app.include_router(luts.router)
    client = TestClient(app)

    workspace.put_lut("mine.cube", "# mine\n")
    entries = client.get("/api/luts").json()["luts"]
    assert [entry["name"] for entry in entries] == ["mine.cube"]
    assert client.get("/api/luts/content", params={"name": "ghost.cube"}).status_code == 400
    assert client.get("/api/luts/content", params={"name": "mine.cube"}).status_code == 200


# ── F-25：POST /api/luts/import ────────────────────────────────────────


def test_import_201_回name_落盘_stardust_luts(client: TestClient, workspace: _Workspace) -> None:
    """201 是实际行为：导入成功回 201（POST 的框架默认 CREATED）——不是笔误。"""
    response = client.post("/api/luts/import", files={"file": ("p.cube", b"# lut\n")})
    assert response.status_code == 201
    assert response.json() == {"name": "p.cube"}
    assert (workspace.luts_dir / "p.cube").read_bytes() == b"# lut\n"


def test_import_缺file_400(client: TestClient) -> None:
    """没带 `file` part ⇒ 400 `缺少文件`。"""
    response = client.post("/api/luts/import", files={"not_file": ("x.txt", b"")})
    assert response.status_code == 400
    assert response.json()["message"] == FILE_REQUIRED_MESSAGE


def test_import_中文名恢复落盘(client: TestClient, workspace: _Workspace) -> None:
    """文件名按 latin1→utf-8 解码：
    中文原名出网与落盘都是同一个中文名。"""
    response = client.post("/api/luts/import", files={"file": ("调色.cube", b"# c\n")})
    assert response.status_code == 201
    assert response.json() == {"name": "调色.cube"}
    assert (workspace.luts_dir / "调色.cube").read_bytes() == b"# c\n"


def test_import_重名自动加后缀不拒绝(client: TestClient, workspace: _Workspace) -> None:
    """重名自动加 `" (n)"` 后缀让位：重名**改名不拒绝**。"""
    first = client.post("/api/luts/import", files={"file": ("p.cube", b"1")})
    second = client.post("/api/luts/import", files={"file": ("p.cube", b"2")})
    third = client.post("/api/luts/import", files={"file": ("p.cube", b"3")})
    assert first.json() == {"name": "p.cube"}
    assert second.json() == {"name": "p (1).cube"}
    assert third.json() == {"name": "p (2).cube"}
    assert (workspace.luts_dir / "p.cube").read_bytes() == b"1"
    assert (workspace.luts_dir / "p (1).cube").read_bytes() == b"2"


@pytest.mark.parametrize(
    ("submitted", "final"),
    [
        ("a/b:c.cube", "a_b_c.cube"),  # 非法字符 → _
        ("palette", "palette.cube"),  # 无后缀补 .cube
        ("   ", "lut.cube"),  # 抹空 → 兜底名
        ("CON.cube", "_CON.cube"),  # 保留名前缀 _
    ],
)
def test_import_sanitize改格(
    client: TestClient, workspace: _Workspace, submitted: str, final: str
) -> None:
    """改名不拒绝的逐格。"""
    response = client.post("/api/luts/import", files={"file": (submitted, b"x")})
    assert response.status_code == 201
    assert response.json() == {"name": final}
    assert (workspace.luts_dir / final).exists()


def test_import_超200字节按字节截断(client: TestClient) -> None:
    """超 `MAX_NAME_BYTES` 按**字节**截 stem。期望值性质：
    截完 ≤200 字节、以 `.cube` 收尾、stem 是原名的**整字符**前缀（不切半个字）、
    且再多一个字就装不下（截到最满）。"""
    submitted = "调" * 100 + ".cube"  # 100×3＋5＝305 字节
    response = client.post("/api/luts/import", files={"file": (submitted, b"x")})
    assert response.status_code == 201
    final: str = response.json()["name"]
    assert "\ufffd" not in final  # 没把多字节字符切半
    assert final.endswith(".cube")
    stem = final[: -len(".cube")]
    assert len(final.encode("utf-8")) <= MAX_NAME_BYTES
    assert (len(stem) + 1) * 3 + len(".cube") > MAX_NAME_BYTES  # 再多一个字就超
    assert submitted.startswith(stem)  # 整字符前缀


def test_import_超32MiB_413_File_too_large(
    client: TestClient, workspace: _Workspace
) -> None:
    """超过 `MAX_IMPORT_BYTES`（32 MiB）⇒ **413** `文件过大`
    （multipart 的文件超限错误转成 413）。"""
    oversized = b"\0" * (MAX_IMPORT_BYTES + 1)
    response = client.post("/api/luts/import", files={"file": ("big.cube", oversized)})
    assert response.status_code == 413
    assert response.json()["message"] == FILE_TOO_LARGE_MESSAGE
    assert not (workspace.luts_dir / "big.cube").exists()  # 没落盘


# ── F-26：GET /api/luts/content ────────────────────────────────────────


def test_content_工作区命中_全文非base64(
    client: TestClient, workspace: _Workspace
) -> None:
    """回 `.cube` 的 **utf-8 全文**（不是 base64、不是二进制、不是路径）。"""
    workspace.put_lut("mine.cube", "# mine")
    response = client.get("/api/luts/content", params={"name": "mine.cube"})
    assert response.status_code == 200
    assert response.json() == {"content": "# mine"}


def test_content_预设命中_与盘上资产对齐(client: TestClient) -> None:
    """预设兜底；期望值＝盘上那份资产的现读全文。"""
    name = _preset_names()[0]
    response = client.get("/api/luts/content", params={"name": name})
    assert response.status_code == 200
    assert response.json()["content"] == (luts.PRESETS_DIR / name).read_bytes().decode(
        "utf-8", errors="replace"
    )


def test_content_工作区优先于预设(client: TestClient, workspace: _Workspace) -> None:
    """读时**工作区优先**：同名两处都有 ⇒ 回工作区那份。"""
    workspace.put_lut("warm.cube", "# local")
    response = client.get("/api/luts/content", params={"name": "warm.cube"})
    assert response.status_code == 200
    assert response.json()["content"] == "# local"


def test_content_都找不到_400不是404(client: TestClient) -> None:
    """★ 反直觉格：工作区＋预设都找不到回 **400**（不是 404）。"""
    response = client.get("/api/luts/content", params={"name": "ghost.cube"})
    assert response.status_code == 400
    assert response.json()["message"] == "LUT 不存在：ghost.cube"


@pytest.mark.parametrize("params", [None, {"name": ""}])
def test_content_缺name_400(client: TestClient, params: dict[str, str] | None) -> None:
    """缺 `name` 或空 `name` ⇒ 400（空串按假值处理）。"""
    response = client.get("/api/luts/content", params=params)
    assert response.status_code == 400
    assert response.json()["message"] == NAME_REQUIRED_MESSAGE


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("../escape.cube", INVALID_NAME_MESSAGE),  # 含 /
        (f"a{chr(92)}b.cube", INVALID_NAME_MESSAGE),  # 含 \
        (".hidden.cube", INVALID_NAME_MESSAGE),  # 前导点
        ("a\x01b.cube", INVALID_NAME_MESSAGE),  # C0 控制字节
        ("noext", EXTENSION_REQUIRED_MESSAGE),  # 不以 .cube 收尾
        ("CON.cube", RESERVED_NAME_MESSAGE),  # Windows 保留名
        ("com1.cube", RESERVED_NAME_MESSAGE),  # 大小写不敏感
        ("a" * 201 + ".cube", NAME_TOO_LONG_MESSAGE),  # 超 200 字节
    ],
)
def test_content_name五关_400(client: TestClient, name: str, message: str) -> None:
    """名字校验五关逐格：全走 400。"""
    response = client.get("/api/luts/content", params={"name": name})
    assert response.status_code == 400
    assert response.json()["message"] == message


# ── F-27：DELETE /api/luts/{name} ──────────────────────────────────────


def test_delete_成功_200_ok_true(client: TestClient, workspace: _Workspace) -> None:
    """删成功 ⇒ 200 `{"ok":true}`，没有 name、没有 deleted。"""
    workspace.put_lut("gone.cube", "# x")
    response = client.delete("/api/luts/gone.cube")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert not (workspace.luts_dir / "gone.cube").exists()


def test_delete_进撤销缓冲_可以撤销(workspace: _Workspace) -> None:
    """P-23：删除进 `.stardust/trash`，撤销后内容恢复。

    删除走 `src/canvas/undo.py` 的 `TrashBuffer`，逆操作压进 `operation_stack`，
    `POST /api/operations/undo` 能把它搬回原位。
    """
    from canvas import undo as undo_module
    from server.routers import undo as undo_routes

    undo_module.reset_for_tests()
    try:
        app = FastAPI()
        app.state.canvas_service = Canvas(workspace.root / "canvas.json")
        app.include_router(luts.router)
        app.include_router(undo_routes.router)
        client = TestClient(app)

        path = workspace.put_lut("revive.cube", "# x")
        assert client.delete("/api/luts/revive.cube").status_code == 200
        assert not path.exists(), "原位置要空出来"
        buffered = list((workspace.root / ".stardust" / "trash").glob("*/revive.cube"))
        assert len(buffered) == 1, "文件必须进 .stardust/trash（撤销的前提）"
        assert undo_module.operation_stack.size(str(workspace.root)) == 1

        undo_response = client.post("/api/operations/undo")
        assert undo_response.status_code == 201, undo_response.text
        assert path.read_bytes() == b"# x", "撤销 = 字节一模一样地回来"
    finally:
        undo_module.reset_for_tests()


def test_delete_幂等_不存在也200(client: TestClient) -> None:
    """删不存在的也 200 `{ok:true}`——幂等不报错。"""
    response = client.delete("/api/luts/ghost.cube")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_delete_内置预设_403(client: TestClient, workspace: _Workspace, presets_dir: Path) -> None:
    """删内置预设 ⇒ **403** `内置 LUT 预设不可删除`；
    预设目录只读、文件原地不动。"""
    name = _preset_names()[0]
    response = client.delete(f"/api/luts/{name}")
    assert response.status_code == 403
    assert response.json()["message"] == PRESET_IMMUTABLE_MESSAGE
    assert (presets_dir / name).is_file()
    assert not (workspace.luts_dir / name).exists()


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("x.txt", EXTENSION_REQUIRED_MESSAGE),
        ("NUL.cube", RESERVED_NAME_MESSAGE),
        (".x.cube", INVALID_NAME_MESSAGE),
        ("a" * 250 + ".cube", NAME_TOO_LONG_MESSAGE),
    ],
)
def test_delete_name校验_400(client: TestClient, name: str, message: str) -> None:
    """delete 同样过名字校验五关，失败 ⇒ 400。"""
    response = client.delete(f"/api/luts/{quote(name, safe='')}")
    assert response.status_code == 400
    assert response.json()["message"] == message


def test_delete_含反斜杠的名字_400(client: TestClient) -> None:
    """路径参数里 URL 编码的 `\\` 解回来后撞第二关 ⇒ 400，
    不是把文件名当 Windows 路径拆开。"""
    response = client.delete(f"/api/luts/{quote('a\\b.cube', safe='')}")
    assert response.status_code == 400
    assert response.json()["message"] == INVALID_NAME_MESSAGE
