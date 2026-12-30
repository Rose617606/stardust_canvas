"""`canvas/files_read_service.py` 的服务级单测：值语义原语与文件读面行为。

`js_parse_int` / `encode_uri_component` 的期望值按 JavaScript 内建语义写死在本文件
（前导空白、前缀截断、radix 10、`encodeURIComponent` 的保留字符集）；
其余用例断言目录遍历、排序、过滤与内容读取的行为契约。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from canvas.files_read_service import (
    EXT_TYPE_MAP,
    StardustPathRestrictedError,
    PathTraversalDetectedError,
    ReadContentNotFoundError,
    check_conflicts,
    classify_kind,
    detect_file_type,
    encode_path,
    encode_uri_component,
    is_audio_file,
    is_heic_file,
    is_image_file,
    is_video_file,
    js_parse_int,
    list_dirs,
    list_files,
    read_content,
    scan_media_files,
    serve_file_url,
    summarize_workspace_media_files,
)

def _touch(path: Path, mtime_seconds: int) -> None:
    """建一个整秒 mtime 的文件，便于时间相关断言精确读回整秒值。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(path.name, encoding="utf-8")
    os.utime(path, (mtime_seconds, mtime_seconds))


# ── JS 原语：按 JavaScript 内建语义逐格钉 ───────────────────────────────


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12px", 12),        # 前缀截断
        ("  -3 ", -3),       # 前导空白跳过
        ("1.5", 1),          # 小数点在 radix 10 下截断
        ("0x10", 0),         # radix 10：x 不是十进制数字
        ("abc", None),       # NaN
        ("", None),
        ("+7", 7),
        ("9" * 20, int(1e20)),  # float64 收口
    ],
)
def test_js_parse_int_matches_real_js(text: str, expected: int | None) -> None:
    assert js_parse_int(text) == expected


def test_js_parse_int_array_coercion() -> None:
    """同名参数重复出现时值为数组：JS 先 `String(["3","5"])` = `"3,5"` 再解析 → 3。"""
    assert js_parse_int(["3", "5"]) == 3
    assert js_parse_int([]) is None  # String([]) = "" → NaN


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a b", "a%20b"),
        ("中文", "%E4%B8%AD%E6%96%87"),
        ("a/b", "a%2Fb"),
        ("~!*'()", "~!*'()"),  # encodeURIComponent 的保留字符
        ("-_.", "-_."),
        ("é", "%C3%A9"),
    ],
)
def test_encode_uri_component_matches_real_js(text: str, expected: str) -> None:
    assert encode_uri_component(text) == expected


def test_encode_path_and_serve_file_url() -> None:
    # encode_path 先按 "/" 切——每段各自 encodeURIComponent，"/" 本身**保留**。
    assert encode_path("a/b.png") == "a/b.png"
    assert encode_path("a b/c.png") == "a%20b/c.png"
    # Windows 反斜杠切不动 → 整个串一段。
    assert encode_path(r"a\b.png") == "a%5Cb.png"
    # serve_file_url = "/files/" 前缀 + encode_path 的结果。
    assert serve_file_url(r"a\b.png") == "/files/a%5Cb.png"
    assert serve_file_url("a/b.png") == "/files/a/b.png"


# ── safeResolve：越界拒绝与合法路径放行 ─────────────────────────────────

def test_files_safe_resolve_rejects_traversal() -> None:
    from canvas.files_read_service import _files_safe_resolve

    base = r"D:\workspace"
    for bad in ("..\\outside", "../outside", "C:\\Windows\\win.ini", "/etc/passwd"):
        with pytest.raises(PathTraversalDetectedError) as error:
            _files_safe_resolve(base, bad)
        # message 固定为 "检测到路径越界"，不带相对路径尾巴。
        assert str(error.value) == "检测到路径越界"


def test_files_safe_resolve_accepts_clean_paths() -> None:
    from canvas.files_read_service import _files_safe_resolve

    base = r"D:\workspace"
    assert _files_safe_resolve(base, "a/b.png").endswith(r"a\b.png")
    assert _files_safe_resolve(base, "") == os.path.normpath(base)
    # `..foo` 也被判越界：判据是相对路径以 `..` 开头，`..foo` 首两字符即命中。
    with pytest.raises(PathTraversalDetectedError):
        _files_safe_resolve(base, "..foo")


# ── listFiles：形状、默认排序与过滤 ─────────────────────────────────────


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    _touch(ws / "top.png", 100)
    _touch(ws / "note.md", 50)
    _touch(ws / "folder" / "inner.jpg", 300)
    _touch(ws / "folder" / "sub" / "deep.mp4", 200)
    _touch(ws / ".hidden.png", 999)
    _touch(ws / "folder" / ".dotted.png", 400)  # 递归遍历不跳过隐藏文件
    _touch(ws / "ignored.xyz", 10)  # 扩展名不在 EXT_TYPE_MAP → 不进 files
    return ws


def test_list_files_shape_and_default_sort(workspace: Path) -> None:
    result = list_files(str(workspace), None, None)
    assert result["folders"] == ["folder"]
    # 默认按 mtime 降序。
    assert [f["name"] for f in result["files"]] == [
        ".dotted.png",
        "inner.jpg",
        "deep.mp4",
        "top.png",
        "note.md",
    ]
    inner = result["files"][1]
    # P-40：出口归一为 POSIX（`_to_posix_relative`），相对路径分隔符恒为 "/"。
    assert inner["path"] == "folder/inner.jpg"
    assert inner["type"] == "image"
    assert inner["folder"] == "folder"
    assert inner["size"] == len("inner.jpg")
    # P-40：url 按 `/` 切段，反斜杠不会以 `%5C` 混进路径。
    assert inner["url"] == "/files/folder/inner.jpg"
    assert inner["mtime"] == 300.0
    top = [f for f in result["files"] if f["name"] == "top.png"][0]
    assert top["folder"] == ""


def test_list_files_name_sort_and_type_filter(workspace: Path) -> None:
    result = list_files(str(workspace), "video", "name")
    assert [f["name"] for f in result["files"]] == ["deep.mp4"]


def test_list_files_duplicate_type_param_filters_everything(workspace: Path) -> None:
    """type 数组恒真、与任何 fileType 不等 → 全部滤掉（重复参数为数组的形状）。"""
    result = list_files(str(workspace), ["image", "video"], None)
    assert result["files"] == []
    assert result["folders"] == ["folder"]


def test_list_files_sort_size_is_unsorted(workspace: Path) -> None:
    """sort 不是 time/name → 不额外排序（保持目录列举的自然顺序）。"""
    result = list_files(str(workspace), None, "size")
    assert "files" in result


def test_list_files_missing_base_creates_it(tmp_path: Path) -> None:
    """baseDir 先以递归建目录语义建出（已存在不报错）——幂等副作用。"""
    missing = tmp_path / "not-yet"
    result = list_files(str(missing), None, None)
    assert result == {"files": [], "folders": []}
    assert missing.is_dir()


# ── scanMedia / summarize：优先级、限制与计数 ────────────────────────────


@pytest.fixture
def media_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "media"
    _touch(directory / "a.png", 100)
    _touch(directory / "b.mp4", 300)
    _touch(directory / "c.wav", 200)
    _touch(directory / "d.mp4", 400)
    _touch(directory / "notes.txt", 500)  # text 不在 SCAN_MEDIA_EXTENSIONS
    _touch(directory / "noext", 600)
    return directory


def test_scan_media_priority_then_mtime(media_dir: Path) -> None:
    # 优先级 audio(0) < video(1) < image(2)；同级按 mtime 降序。
    result = scan_media_files(str(media_dir), 10)
    assert [f["name"] for f in result] == ["c.wav", "d.mp4", "b.mp4", "a.png"]
    assert result[0]["absolutePath"] == str(media_dir / "c.wav")


def test_scan_media_limit_default_and_edge(media_dir: Path) -> None:
    assert len(scan_media_files(str(media_dir))) == 3  # 默认 3
    assert len(scan_media_files(str(media_dir), 0)) == 0
    # 负数 = JS slice 去尾。
    assert [f["name"] for f in scan_media_files(str(media_dir), -1)] == [
        "c.wav",
        "d.mp4",
        "b.mp4",
    ]
    # P-197 递归后 slice 语义不变：去尾可越过长度、正数取头、超长取全。
    assert [f["name"] for f in scan_media_files(str(media_dir), -3)] == ["c.wav"]
    assert scan_media_files(str(media_dir), -10) == []
    assert [f["name"] for f in scan_media_files(str(media_dir), 2)] == ["c.wav", "d.mp4"]
    assert [f["name"] for f in scan_media_files(str(media_dir), 99)] == [
        "c.wav",
        "d.mp4",
        "b.mp4",
        "a.png",
    ]


def test_scan_media_missing_dir_returns_empty(tmp_path: Path) -> None:
    assert scan_media_files(str(tmp_path / "nope")) == []


def test_scan_media_mtime_is_opt_in(media_dir: Path) -> None:
    """P-408：`include_mtime=True` 时才附加 `mtimeMs`；默认输出不含该键。

    首页「最近作品」卡的时间列读 `mtimeMs`。默认形状保持不变：默认输出
    只有 `name`、`absolutePath` 两键，多一个键即破坏契约。
    """
    default_rows = scan_media_files(str(media_dir), 10)
    assert all("mtimeMs" not in row for row in default_rows)

    detailed_rows = scan_media_files(str(media_dir), 10, include_mtime=True)
    assert [row["mtimeMs"] for row in detailed_rows] == [200_000, 400_000, 300_000, 100_000]
    # 键序固定：name → absolutePath → mtimeMs。
    assert [list(row) for row in detailed_rows] == [
        ["name", "absolutePath", "mtimeMs"],
        ["name", "absolutePath", "mtimeMs"],
        ["name", "absolutePath", "mtimeMs"],
        ["name", "absolutePath", "mtimeMs"],
    ]


# ── scanMedia 递归（P-197）──────────────────────────────────────────────
#
# 契约：根＝0，最多下钻 SCAN_MEDIA_MAX_DEPTH 层；整棵树收齐后**全局排序**
# （audio→video→其余，mtime 降序，normcase 绝对路径 tie-break）；`.` 开头目录与
# `WORKSPACE_SUMMARY_IGNORED_DIRS` 整棵跳过、隐藏**文件**保留；链接不跟；
# 不可读子树跳过、根不可读回 []；一次 scandir、非媒体零 stat。


def test_scan_media_recurses_to_depth_limit(tmp_path: Path) -> None:
    """深度 8 的文件可见，深度 9 的目录不进入（根＝0，上限＝`SCAN_MEDIA_MAX_DEPTH`）。"""
    import canvas.files_read_service as module

    max_depth = module.SCAN_MEDIA_MAX_DEPTH
    assert max_depth == 8  # 契约值：根＝0，再下钻 8 层
    root = tmp_path / "deep"
    at_limit = root
    for level in range(1, max_depth + 1):  # d1..d8
        at_limit = at_limit / f"d{level}"
    _touch(at_limit / "at-limit.png", 600)

    beyond_limit = root
    for level in range(1, max_depth + 2):  # d1..d9
        beyond_limit = beyond_limit / f"d{level}"
    _touch(beyond_limit / "too-deep.png", 500)

    result = scan_media_files(str(root), 10)
    assert [f["name"] for f in result] == ["at-limit.png"]
    assert result[0]["absolutePath"] == str(at_limit / "at-limit.png")


def test_scan_media_global_sort_across_subtrees(tmp_path: Path) -> None:
    """排序是**全局**的：子目录里 mtime 更大的图片排在顶层图片之前，音频永远先。

    若实现退化成"逐层各排各的、再拼起来"，`new.png`（深度 2）会掉到顶层图片后面。
    """
    root = tmp_path / "media"
    _touch(root / "root.png", 100)
    _touch(root / "sub" / "old.wav", 50)
    _touch(root / "sub" / "later.mp4", 400)
    _touch(root / "deep" / "nested" / "new.png", 900)

    result = scan_media_files(str(root), 10)
    assert [f["name"] for f in result] == ["old.wav", "later.mp4", "new.png", "root.png"]
    # 回体形状不变：仍是 {name, absolutePath} 两项。
    assert set(result[0]) == {"name", "absolutePath"}


def test_scan_media_tie_break_is_normcase_absolute_path(tmp_path: Path) -> None:
    """同优先级同 mtime ⇒ `normcase` 绝对路径升序；两次列举必须同序。

    ★ 目录名故意取大小写混排（`Beta` / `alpha`）：目录列举的名序（Python 按码点，
    `B`<`a`）与 Windows `normcase` 小写后的序（`alpha`<`beta`）**相反**——去掉
    tie-break、靠稳定排序吃遍历序的实现在 Windows 上会在这条红。POSIX 上
    normcase 是恒等，这条退化为"两跑同序"。
    """
    root = tmp_path / "media"
    _touch(root / "Beta" / "same.png", 200)
    _touch(root / "alpha" / "same.png", 200)

    expected = sorted(
        [str(root / "Beta" / "same.png"), str(root / "alpha" / "same.png")],
        key=os.path.normcase,
    )
    first = scan_media_files(str(root), 10)
    second = scan_media_files(str(root), 10)
    assert [f["absolutePath"] for f in first] == expected
    assert [f["absolutePath"] for f in second] == expected


def test_scan_media_skips_dot_directories_but_keeps_hidden_files(tmp_path: Path) -> None:
    root = tmp_path / "media"
    _touch(root / ".hidden.png", 100)
    _touch(root / ".private" / "inner.png", 300)
    _touch(root / "visible.png", 50)

    assert [f["name"] for f in scan_media_files(str(root), 10)] == [
        ".hidden.png",
        "visible.png",
    ]


@pytest.mark.parametrize(
    "ignored",
    [".git", ".stardust", "cache", "node_modules", "thumbnails", "trash"],
)
def test_scan_media_skips_named_ignored_directories(tmp_path: Path, ignored: str) -> None:
    """`WORKSPACE_SUMMARY_IGNORED_DIRS` 整棵跳过（与 summary 同一份名单）。"""
    root = tmp_path / "media"
    _touch(root / "keep.png", 1)
    _touch(root / ignored / "buried.png", 999)

    assert [f["name"] for f in scan_media_files(str(root), 10)] == ["keep.png"]


def test_scan_media_does_not_follow_symlinked_directory(tmp_path: Path) -> None:
    root = tmp_path / "media"
    outside = tmp_path / "outside"
    _touch(root / "keep.png", 1)
    _touch(outside / "target.png", 999)
    try:
        (root / "link").symlink_to(outside, target_is_directory=True)
    except OSError as error:  # Windows 无权限时跳过，不伪装成通过。
        pytest.skip(f"本机不能建目录符号链接：{error}")

    assert [f["name"] for f in scan_media_files(str(root), 10)] == ["keep.png"]


@pytest.mark.skipif(os.name != "nt", reason="目录联结是 Windows 概念")
def test_scan_media_does_not_follow_directory_junction(tmp_path: Path) -> None:
    """Windows 目录联结在 Python 里**不算** symlink，靠 `is_junction` 单独断。"""
    root = tmp_path / "media"
    outside = tmp_path / "outside"
    _touch(root / "keep.png", 1)
    _touch(outside / "target.png", 999)
    junction = root / "junction"
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0 or not os.path.isjunction(junction):
        pytest.skip(f"本机不能建目录联结：{completed.stderr or completed.stdout}")

    assert [f["name"] for f in scan_media_files(str(root), 10)] == ["keep.png"]


def test_scan_media_skips_unreadable_subtree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import canvas.files_read_service as module

    root = tmp_path / "media"
    _touch(root / "keep.png", 1)
    _touch(root / "locked" / "inside.png", 999)
    real_scandir = os.scandir
    locked = os.path.normcase(os.path.normpath(str(root / "locked")))

    def scandir_with_denied(path: str):
        if os.path.normcase(os.path.normpath(str(path))) == locked:
            raise PermissionError(13, "denied")
        return real_scandir(path)

    monkeypatch.setattr(module.os, "scandir", scandir_with_denied)
    assert [f["name"] for f in scan_media_files(str(root), 10)] == ["keep.png"]


def test_scan_media_unreadable_root_returns_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import canvas.files_read_service as module

    def denied_scandir(path: str):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(module.os, "scandir", denied_scandir)
    assert scan_media_files(str(tmp_path / "root"), 10) == []


def test_scan_media_single_scandir_pass_and_no_path_stat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """每个目录**一次** scandir；mtime 走 `DirEntry.stat`，不按路径二次 `os.stat`。

    这条同时钉住"非媒体零 stat"：整趟下来 `os.stat` 一次都不该被调用——非媒体文件
    若被 stat 会先在这里现形；媒体文件也走 `DirEntry.stat`，不按路径 stat。
    """
    import canvas.files_read_service as module

    root = tmp_path / "media"
    _touch(root / "a.png", 100)
    _touch(root / "readme.txt", 200)
    _touch(root / "sub" / "b.mp4", 300)
    _touch(root / "sub" / "notes.md", 400)

    scandir_calls: list[str] = []
    stat_calls: list[str] = []
    real_scandir = os.scandir
    real_stat = os.stat

    def counted_scandir(path: str):
        scandir_calls.append(str(path))
        return real_scandir(path)

    def counted_stat(path, *args, **kwargs):
        stat_calls.append(str(path))
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(module.os, "scandir", counted_scandir)
    monkeypatch.setattr(module.os, "stat", counted_stat)

    result = scan_media_files(str(root), 10)

    assert [f["name"] for f in result] == ["b.mp4", "a.png"]
    assert len(scandir_calls) == 2  # 根 + sub，各一次
    assert stat_calls == []


def test_summarize_workspace_media(media_dir: Path) -> None:
    # node_modules 属 WORKSPACE_SUMMARY_IGNORED_DIRS，整棵跳过。
    (media_dir / "node_modules" / "inner").mkdir(parents=True)
    _touch(media_dir / "node_modules" / "inner" / "x.png", 1)
    result = summarize_workspace_media_files(str(media_dir))
    assert result == {"counts": {"image": 1, "video": 2, "audio": 1, "text": 1}}


# ── checkConflicts：冲突检测 ────────────────────────────────────────────


def test_check_conflicts_detects_file_and_folder(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    (ws / "target").mkdir(parents=True)
    _touch(ws / "target" / "exists.png", 1)
    (ws / "target" / "subdir").mkdir()
    result = check_conflicts(
        str(ws),
        [
            {"name": "exists.png", "sourcePath": r"C:\src\exists.png"},
            {"name": "subdir", "kind": "folder"},
            {"name": "fresh.png"},
            {"name": ""},
            {"name": ".."},
            {"name": "a/b"},
            {"name": "a\\b"},
            {"name": "a\0b"},
            {"name": "missing.png"},
        ],
        "target",
    )
    assert result == {
        "ok": True,
        "conflicts": [
            {"name": "exists.png", "sourcePath": r"C:\src\exists.png", "existingKind": "file"},
            {"name": "subdir", "existingKind": "folder"},
        ],
    }


def test_check_conflicts_empty_target_uses_base(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    _touch(ws / "top.png", 1)
    result = check_conflicts(str(ws), [{"name": "top.png"}], "")
    assert result["conflicts"] == [{"name": "top.png", "existingKind": "file"}]


def test_check_conflicts_traversal_target(tmp_path: Path) -> None:
    with pytest.raises(PathTraversalDetectedError):
        check_conflicts(str(tmp_path), [{"name": "x"}], "../outside")


# ── listDirs：目录树 ──────────────────────────────────────────────────


def test_list_dirs_tree(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    (ws / "a" / "b" / "c").mkdir(parents=True)
    (ws / ".hidden_dir").mkdir()
    (ws / "z").mkdir()
    _touch(ws / "a" / "file.png", 1)
    result = list_dirs(str(ws))
    assert result["ok"] is True
    assert result["dirs"] == ["a", "a/b", "a/b/c", "z"]


def test_list_dirs_eaccess_logs_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import canvas.files_read_service as module

    ws = tmp_path / "workspace"
    ws.mkdir()
    real_scandir = os.scandir

    def scandir_with_eacces(path: str):
        if os.path.normpath(path) == os.path.normpath(str(ws / "locked")):
            raise PermissionError(13, "denied")  # errno 13 = EACCES
        return real_scandir(path)

    (ws / "locked").mkdir()
    monkeypatch.setattr(module.os, "scandir", scandir_with_eacces)
    result = list_dirs(str(ws))
    # 目录**本身**在父级列举成功时就进 dirs（先入列、再递归）；
    # 它的子树因 EACCES 省略，并记入 errors。
    assert result["dirs"] == ["locked"]
    assert result["errors"] == [{"path": "locked", "code": "EACCES"}]


# ── readContent：读取、白名单与错误 ────────────────────


def test_read_content_happy(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    _touch(ws / "note.md", 1)
    (ws / "note.md").write_text("你好 world", encoding="utf-8")
    assert read_content(str(ws), "note.md") == "你好 world"


def test_read_content_missing_and_directory(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    with pytest.raises(ReadContentNotFoundError) as error:
        read_content(str(ws), "nope.md")
    assert str(error.value) == "文件不存在：nope.md"
    (ws / "adir").mkdir()
    with pytest.raises(ReadContentNotFoundError):
        read_content(str(ws), "adir")


def test_read_content_stardust_guard(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    (ws / ".stardust" / "tables").mkdir(parents=True)
    (ws / ".stardust" / "texts").mkdir()
    _touch(ws / ".stardust" / "tables" / "abc-1.htable", 1)
    _touch(ws / ".stardust" / "texts" / "t.md", 1)
    _touch(ws / ".stardust" / "canvas.json", 1)
    # 两个白名单形状放行。
    assert read_content(str(ws), ".stardust/tables/abc-1.htable") == "abc-1.htable"
    assert read_content(str(ws), r".stardust\tables\abc-1.htable") == "abc-1.htable"
    assert read_content(str(ws), ".stardust/texts/t.md") == "t.md"
    # 其余路径拒绝，message 直接回显入参路径。
    with pytest.raises(StardustPathRestrictedError) as error:
        read_content(str(ws), ".stardust/canvas.json")
    assert str(error.value) == (
        "工作区内部目录的访问受限：仅允许 "
        "tables/<id>.htable 与 texts/<name>.md（收到：.stardust/canvas.json）"
    )


def test_read_content_binary_gets_replacement_chars(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "bin.dat").write_bytes(b"\xff\xfe binary")
    # UTF-8 解码不抛错，非法字节序列替换为 U+FFFD。
    assert read_content(str(ws), "bin.dat") == "\ufffd\ufffd binary"


def test_read_content_traversal(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    with pytest.raises(PathTraversalDetectedError):
        read_content(str(ws), "../outside.txt")


# ── 文件类型判 ─────────────────────────────────────────────────────────


def test_file_type_checks() -> None:
    assert is_image_file("a.PNG") and is_image_file(r"C:\x\b.heic")
    assert is_video_file("a.mp4") and is_audio_file("b.M4A")
    assert not is_image_file("a.mp4")
    assert is_heic_file("photo.HEIF") and not is_heic_file("a.png")
    assert detect_file_type("noext") == "file"
    assert detect_file_type("x.htable") == "file"
    assert classify_kind("a.md") == "text"
    assert classify_kind("x.htable") == "other"  # detectFileType "file" → "other"
    assert classify_kind("a.png") == "image"
