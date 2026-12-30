r"""服务层：`canvas.video_playback_service` —— 视频回放源解析与 `maxHeight` 缺省。

## 两组期望值，两种依据

| 用例组 | 期望值依据 |
|---|---|
| `maxHeight` 那一组 | 24 格输入/输出对照表（`playback_max_height_cases.py` 的 `MATRIX`） |
| `source` → 路径/异常 那一组 | 三段分派控制流 + 判据层 `pathname` 的对照表 |

第二组的 `source` 进 `resolve_playback_source` 之后走哪一支，由
`pathname.startsWith(...)` 决定，而 `pathname` 本身是 `canvas/url_path_norm.py`
的输出——那一层的 166 行期望值见 `tests/canvas/test_url_path_norm.py`。
所以这里每一行的 `source` 都先对得上一条 `pathname`，再按 `if/else` 落到
该落的支路。

## 这一层**不做**的判据（别在这儿测）

stat / 扩展名 / ffmpeg / 缓存：那些在 `get_video_playback_for_absolute_path`
里处理，本层一行都不重复。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from canvas.video_playback_service import (
    ASSET_NOT_FOUND_MESSAGE,
    DEFAULT_MAX_HEIGHT,
    INVALID_ASSET_ID_MESSAGE,
    INVALID_SOURCE_MESSAGE,
    MALFORMED_ASSET_ID_MESSAGE,
    MALFORMED_PATH_MESSAGE,
    NOT_LOCAL_ROUTE_MESSAGE,
    PATH_TRAVERSAL_MESSAGE,
    PlaybackAssetNotFoundError,
    PlaybackInvalidAssetIdError,
    PlaybackInvalidSourceError,
    PlaybackMalformedAssetIdError,
    PlaybackMalformedPathError,
    PlaybackNotLocalRouteError,
    PlaybackPathTraversalError,
    parse_playback_max_height,
    resolve_playback_source,
)
from playback_max_height_cases import ORACLE_NODE_VERSION, MATRIX

# ── 夹具 ────────────────────────────────────────────────────────────

# 一个"资产库"桩：本层只用得上 `get(asset_id)`（`asset_resolve` 的唯一调用，
# `src/canvas/vault.py` 的 `asset_resolve`）。真 vault 的行为由它自己的测试覆盖；
# 这里借真 vault 只会把两件事的失败搅在一起。
ASSET_RECORDS: dict[str, str] = {
    "known-1": "media/clip.mp4",
    "中文": "media/中文.mp4",
    # 行在库里、盘上**没有**这个文件 ⇒ `asset_resolve` 回 None（它最后一步会查
    # 文件是否存在）——这是"找不到该资产"的第二种来路。
    "vanished": "media/gone.mp4",
}


class _StubVault:
    """`AssetsService` 的最小面：`get(id)` 回行或 `None`。"""

    def get(self, asset_id: Any) -> dict[str, Any] | None:
        relative = ASSET_RECORDS.get(asset_id)
        if relative is None:
            return None
        return {"id": asset_id, "path": relative}


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """真工作区（`resolve_playback_source` 不 stat，但 `asset_resolve` 会 `exists`）。"""
    ws = tmp_path / "workspace"
    (ws / "media").mkdir(parents=True)
    (ws / "media" / "clip.mp4").write_bytes(b"x")
    (ws / "media" / "中文.mp4").write_bytes(b"x")
    return ws


@pytest.fixture
def vault() -> _StubVault:
    return _StubVault()


# ── `maxHeight`：24 行对照表 ─────────────────────────────────────────


def test_输出表版本与媒体2那条同源() -> None:
    """这个断言钉住期望表所用的 node 版本；版本一变，整张表都要重跑。"""
    assert ORACLE_NODE_VERSION == "v24.12.0"


@pytest.mark.parametrize(("raw_value", "expected_requested", "expected"), MATRIX)
def test_maxHeight实跑表逐行对位(
    raw_value: Any, expected_requested: str, expected: int
) -> None:
    """24 格输入/输出对照（见模块 docstring）。

    ★ 这一组里**载荷性的一格是缺省**：这条路由是 **1080**，视频流那条是 **480**。
    两处缺省长得几乎一样，填错一个数字就是"同一段视频换个 URL 出来的清晰度不同"，
    而且不会报任何错。
    """
    assert parse_playback_max_height(raw_value) == expected


def test_maxHeight缺省就是1080_不是视频流那条的480() -> None:
    """把"两条路由的缺省不同"这件事单独钉一条 —— 它是本包最容易被填错的一格。"""
    from canvas.video_stream_service import parse_max_height

    assert DEFAULT_MAX_HEIGHT == 1080
    assert parse_playback_max_height(None) == 1080
    assert parse_playback_max_height("") == 1080
    assert parse_playback_max_height("abc") == 1080
    # 对照：同一个"没给"，视频流那条回 480。两条路由的判据**故意不同**。
    assert parse_max_height(None) == 480


@pytest.mark.parametrize(("raw_value", "expected_requested", "expected"), MATRIX)
def test_maxHeight的中间串也对得上(
    raw_value: Any, expected_requested: str, expected: int
) -> None:
    """钉住 `Number.parseInt(...)` 那一步的**中间结果**，不只钉最终值。

    Why 值得：两处错误有可能互相抵消（比如 `parseInt` 多认了一位、夹取又把差值抹平）。
    `expected_requested` 是 `requested` 转成字符串后的样子（`"NaN"` / `"Infinity"`
    是 JS 的两个特殊值，不是我们的字面量）。

    两处 **JS ↔ Python 的对应**（都是既定约定，不是这里新定的）：

    - JS `NaN`（`parseInt` 读不出数字）→ `js_parse_int` 回 `None`；
    - JS `Infinity`（数字串长到溢出 float64）→ `js_parse_int` 抛 `OverflowError`
      （它在最后一步做 `int(float(...))`）。`parse_playback_max_height` 把那一下
      接住当 `None`，于是同样落到 1080。

    ★ 还有**第五种**要分开：`maxHeightStr ? … : 1080` 那一支**根本没调 `parseInt`**
    （假值直接拿缺省）。所以这三格（`None` / `""` / `""`）的 `requested` 是 `"1080"`
    却不是"解析出来的 1080"——它们是**另一条支路**，这里也必须分开断言。

    ⚠️ 而 **`[]` 不算假值**：JS 里 `[]` 恒为真 ⇒ 走 `parseInt` 那条 ⇒
    `String([])` 是 `""` ⇒ **NaN** ⇒ 1080。Python 的 `not []` 为真，用 `not raw_value`
    当这条判据会把 `[]` 归错支（结果值凑巧都是 1080，**中间串不同**）。
    所以下面判"假值"用的是 `is None or == ""`，**不是** `not raw_value`。
    """
    from canvas.files_read_service import js_parse_int

    if raw_value is None or raw_value == "":
        # 三元的假值支：没进 `parseInt`，`requested` 直接是缺省。
        assert expected_requested == "1080"
        assert expected == DEFAULT_MAX_HEIGHT
        return
    if expected_requested == "NaN":
        assert js_parse_int(raw_value) is None
        return
    if expected_requested == "Infinity":
        with pytest.raises(OverflowError):
            js_parse_int(raw_value)
        return
    assert js_parse_int(raw_value) == int(expected_requested)


# ── `source` → 路径 / 异常：三段分派 ────────────────────────────────
#
# 每一行：`(source, 期望, 期望载荷)`。`期望` 是下面这几个字面量之一；
# 载荷对 `"path"` 是**工作区相对路径**（用 `/` 分段，测试里拼成绝对路径），
# 对 `"asset"` 是资产 id。其余四种期望没有载荷。

PATH = "path"
ASSET = "asset"
INVALID_SOURCE = "invalid_source"
MALFORMED_ASSET_ID = "malformed_asset_id"
INVALID_ASSET_ID = "invalid_asset_id"
ASSET_NOT_FOUND = "asset_not_found"
MALFORMED_PATH = "malformed_path"
TRAVERSAL = "traversal"
NOT_LOCAL = "not_local"

SOURCE_CASES: list[tuple[Any, str, str | None]] = [
    # ── 第一支：`/files/` → 工作区 ─────────────────────────────────────
    ("/files/a.mp4", PATH, "a.mp4"),
    ("/files/media/clip.mp4", PATH, "media/clip.mp4"),
    ("/files/a.mp4#frag", PATH, "a.mp4"),
    ("/files/a.mp4?q=1", PATH, "a.mp4"),
    ("/files/./a.mp4", PATH, "a.mp4"),
    ("/files/%zz.mp4", MALFORMED_PATH, None),
    ("/files/a%20b.mp4", PATH, "a b.mp4"),
    ("/files/中文.mp4", PATH, "中文.mp4"),
    ("/files/%E4%B8%AD%E6%96%87.mp4", PATH, "中文.mp4"),
    ("/files/sub//double.mp4", PATH, "sub/double.mp4"),
    ("/files/", PATH, ""),
    # 绝对 URL / 协议相对 / 反斜杠 / 相对无斜杠 —— 都靠判据层收敛到同一个 pathname
    ("http://localhost:3000/files/media/clip.mp4", PATH, "media/clip.mp4"),
    ("https://stardust.local/files/a.mp4?v=1", PATH, "a.mp4"),
    ("//example.com/files/a.mp4", PATH, "a.mp4"),
    ("\\files\\a.mp4", PATH, "a.mp4"),
    ("files/a.mp4", PATH, "a.mp4"),
    # ★ 一位之差的两条路（相邻两格）：`http` 与 base 的 scheme 相同 ⇒ 走 relative
    ("http:files/a.mp4", PATH, "a.mp4"),
    ("https:files/a.mp4", NOT_LOCAL, None),
    # ★ 点段**在判据层就被消解掉**，于是越出了 `/files/` 前缀 ⇒ 400「不是本地文件路由」。
    #   ⚠️ 这一格与"路径穿越被拒"是**两件事**：这里根本没走到 `safeResolve`。
    ("/files/../a.mp4", NOT_LOCAL, None),
    ("/files/x/../../a.mp4", NOT_LOCAL, None),
    ("/files/%2e%2e/a.mp4", NOT_LOCAL, None),
    # ★ 而 `%2F` **不是**分隔符（判据层原样留着）⇒ 解码后才变成 `../..` ⇒ 真走到
    #   `safeResolve` 被拒。两条 400 的 message 因此**不同**（见下面两条用例的断言）。
    ("/files/..%2F..%2Fx.mp4", TRAVERSAL, None),
    ("/files/..%2F..%2F..%2Fetc", TRAVERSAL, None),
    ("/files", NOT_LOCAL, None),
    ("/FILES/a.mp4", NOT_LOCAL, None),

    # ── 第二支：`/files/id/` → 资产库 ──────────────────────────────────
    ("/files/id/known-1", ASSET, "known-1"),
    ("http://localhost:3000/files/id/known-1", ASSET, "known-1"),
    ("/files/id/%E4%B8%AD%E6%96%87", ASSET, "中文"),
    ("/files/id/missing", ASSET_NOT_FOUND, None),
    ("/files/id/vanished", ASSET_NOT_FOUND, None),
    ("/files/id/a%2Fb", INVALID_ASSET_ID, None),
    ("/files/id/", INVALID_ASSET_ID, None),
    ("/files/id/known-1/", INVALID_ASSET_ID, None),
    ("/files/id/%zz", MALFORMED_ASSET_ID, None),
    # ★ 少一个斜杠就不进资产支（`startsWith("/files/id/")` 为假）⇒ 落到工作区分支，
    #   去工作区找一个叫 `id` 的东西。
    ("/files/id", PATH, "id"),
    # ★ 前缀**大小写敏感**：`/Files/id/…` 两条支都不进。
    ("/Files/id/known-1", NOT_LOCAL, None),

    # ── 第三支：其余 → 400 ─────────────────────────────────────────
    ("a.mp4", NOT_LOCAL, None),
    ("", NOT_LOCAL, None),
    ("/", NOT_LOCAL, None),
    ("/api/thumbnail/a.mp4", NOT_LOCAL, None),
    ("c:/videos/./a.mp4", NOT_LOCAL, None),
    ("c:\\videos\\a.mp4", NOT_LOCAL, None),

    # ── `new URL` 抛 ⇒ 400 `Invalid video playback source` ──
    ("//", INVALID_SOURCE, None),
    ("http://", INVALID_SOURCE, None),
    ("http://[", INVALID_SOURCE, None),
    ("http://exa mple.com/files/a.mp4", INVALID_SOURCE, None),
    ("http://example.com:abc/files/a.mp4", INVALID_SOURCE, None),
    ("http://[::1/files/a.mp4", INVALID_SOURCE, None),
    ("//us er/files/a.mp4", INVALID_SOURCE, None),
]

EXPECTED_ERROR: dict[str, type[Exception]] = {
    INVALID_SOURCE: PlaybackInvalidSourceError,
    MALFORMED_ASSET_ID: PlaybackMalformedAssetIdError,
    INVALID_ASSET_ID: PlaybackInvalidAssetIdError,
    ASSET_NOT_FOUND: PlaybackAssetNotFoundError,
    MALFORMED_PATH: PlaybackMalformedPathError,
    TRAVERSAL: PlaybackPathTraversalError,
    NOT_LOCAL: PlaybackNotLocalRouteError,
}


def _expected_outcome(
    workspace: Path, expectation: str, payload: str | None
) -> tuple[str, Any]:
    """把表里那两列翻成"期望的绝对路径或期望的异常类型"。"""
    if expectation == PATH:
        assert payload is not None
        return ("path", os.path.normpath(str(workspace / payload)))
    if expectation == ASSET:
        assert payload is not None
        return ("path", os.path.normpath(str(workspace / ASSET_RECORDS[payload])))
    return ("raises", EXPECTED_ERROR[expectation])


@pytest.mark.parametrize(("source", "expectation", "payload"), SOURCE_CASES)
def test_source三段分派逐行对位(
    workspace: Path, vault: _StubVault, source: Any, expectation: str, payload: str | None
) -> None:
    """见模块 docstring：期望值 = `pathname` 对照表 + 三段分派 `if/else` 的控制流。

    ⚠️ 断言的是**绝对路径**（`os.path.normpath(join(工作区, 相对))`），不是"没抛"。
    `safeResolve` 回的是词法归一后的绝对路径（`path.resolve` 的对应物），所以
    `/files/sub//double.mp4` 那行的两个斜杠在**这一层**才收成一个——判据层（URL）
    是按段拼的，不管重复分隔符。
    """
    kind, wanted = _expected_outcome(workspace, expectation, payload)
    if kind == "path":
        assert resolve_playback_source(source, str(workspace), vault) == wanted
        return
    with pytest.raises(wanted):
        resolve_playback_source(source, str(workspace), vault)


def test_表里每种结局都有行() -> None:
    """防"表被删瘦了还全绿"：八个出口每个都得有行，且总数不许少。"""
    seen = {expectation for _, expectation, _ in SOURCE_CASES}
    assert seen == {
        PATH,
        ASSET,
        INVALID_SOURCE,
        MALFORMED_ASSET_ID,
        INVALID_ASSET_ID,
        ASSET_NOT_FOUND,
        MALFORMED_PATH,
        TRAVERSAL,
        NOT_LOCAL,
    }
    assert len(SOURCE_CASES) == 49


# ── 六句 message ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("error_type", "message"),
    [
        (PlaybackInvalidSourceError, INVALID_SOURCE_MESSAGE),
        (PlaybackMalformedAssetIdError, MALFORMED_ASSET_ID_MESSAGE),
        (PlaybackInvalidAssetIdError, INVALID_ASSET_ID_MESSAGE),
        (PlaybackAssetNotFoundError, ASSET_NOT_FOUND_MESSAGE),
        (PlaybackMalformedPathError, MALFORMED_PATH_MESSAGE),
        (PlaybackPathTraversalError, PATH_TRAVERSAL_MESSAGE),
        (PlaybackNotLocalRouteError, NOT_LOCAL_ROUTE_MESSAGE),
    ],
)
def test_七句message逐字固定(error_type: type[Exception], message: str) -> None:
    """出网那句话是**用户唯一看得见的东西**，必须与常量定义完全一致。

    ⚠️ `PathTraversal` 那句来自 `FilesService.safeResolve`，
    与 `/files/`、`/api/thumbnail`、`/api/asset/video-stream` 三条路**同一句**——
    这里断言的是"四条路同一句"，不是各写各的。
    """
    assert str(error_type()) == message


def test_路径穿越与不是本地路由是两句不同的话() -> None:
    """★ 两条 400 长得很像、**必须**分开：`/files/../a.mp4` 与 `/files/..%2F..%2Fx.mp4`。

    - 前者在**判据层**就被点段规则消解成 `/a.mp4`，没走到 `safeResolve` ⇒
      `视频回放源必须使用本地文件路由`；
    - 后者判据层原样留着（`%2F` 不是分隔符），解码后才变成 `../../x.mp4` ⇒
      `检测到路径越界`。

    两句都在这条路由上**真实可达**，合并成一句就丢了"是 URL 写法不对、
    还是路径越界"这个区分。
    """
    workspace = Path.cwd()  # 不 stat，随便给一个存在的目录当 base 即可
    with pytest.raises(PlaybackNotLocalRouteError):
        resolve_playback_source("/files/../a.mp4", str(workspace), _StubVault())
    with pytest.raises(PlaybackPathTraversalError):
        resolve_playback_source("/files/..%2F..%2Fx.mp4", str(workspace), _StubVault())


def test_资产404与盘上404是两句不同的话() -> None:
    """`找不到该资产` vs `File not found`。

    前者在**本层**（资产库查不到，盘上有没有都不知道）；后者在
    `get_video_playback_for_absolute_path`（路径已经定下来了、盘上没有）。
    两条都是 404，句子不同 ⇒ 测试也分两层断言（后者的那一句由 route 测试钉住）。
    """
    assert ASSET_NOT_FOUND_MESSAGE == "找不到该资产"
    assert ASSET_NOT_FOUND_MESSAGE != "File not found"


def test_资产行的文件在盘上没了也算not_found() -> None:
    """`asset_resolve` 的**第二步**：库里有行、盘上还要查一次文件是否存在。

    Why 单拎一条：库里那一行**在**（`get` 回得出来），只是盘上没这个文件。
    漏掉这一步就会把路径交出去，然后在下一层变成 "File not found" ——
    两条 404 的 `code` 不同（`ASSET_NOT_FOUND` / `FILE_NOT_FOUND`），
    前端靠它区分"资产没了"与"文件没了"。
    """
    workspace = Path.cwd()
    with pytest.raises(PlaybackAssetNotFoundError):
        resolve_playback_source("/files/id/vanished", str(workspace), _StubVault())


def test_重复source按JS数组语义拼成一条再做前缀判(workspace: Path) -> None:
    """`?source=/files/a.mp4&source=/files/b.mp4` → 上游服务给**数组** → `new URL` 先 ToString。

    此时 `["/files/a.mp4","/files/b.mp4"]`
    → pathname `/files/a.mp4,/files/b.mp4` → **过得了** `/files/` 前缀判
    → 解码成 `a.mp4,/files/b.mp4` → `safeResolve` 合法（是个正常文件名）
    → 交给下一层去 stat（那里才是 404）。

    ⚠️ 这一格**不是**"输入非法"，这条路径就是这么一路走到底的：把数组当字符串拼起来
    再当路径用。写成 Python 形状（`['/files/a.mp4', …]`）会在前缀那一关掉进
    "不是本地文件路由"，两条 400/404 完全不同。
    """
    resolved = resolve_playback_source(
        ["/files/a.mp4", "/files/b.mp4"], str(workspace), _StubVault()
    )
    assert resolved == os.path.normpath(str(workspace / "a.mp4,/files/b.mp4"))
