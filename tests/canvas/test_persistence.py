"""哈希去重与原子写的行为契约。

两条机制方向相反，各自钉各自的，且互不替代：

- **去重**（`stable_canvas_hash` + skipWrite）减少"写多少次"
- **原子写**（tmp → fsync → replace）决定"真的要写的那一次写坏了会不会全丢"

去重一点都不降低风险——每一次真的落盘都承担完整的风险。

**"事后文件内容正确"不足以钉住任何一条**：

- 去重被整个删掉、每次照写一遍同样的内容，事后读到的字节看不出区别。只有
  mtime 一条能区分（粒度与平台相关，弱），所以本文件把"跳过"钉在**写盘调用次数**上。
- 原子写被换成裸覆盖，"写完之后文件是对的"照样成立。所以另外钉住"rename 的源已经是
  完整内容、且与目标同目录"与"失败时目标文件一个字不动"。
"""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from canvas import durable_write
from canvas import persistence as persistence_module
from canvas.models import CanvasFile, CanvasNode
from canvas.persistence import CanvasPersistence, atomic_write_json, stable_canvas_hash


def _canvas(prompt: str) -> CanvasFile:
    return {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            {
                "id": "n1",
                "type": "placeholder",
                "positions": {"freeform": {"x": 0.0, "y": 0.0}},
                "data": {"prompt": prompt},
            }
        ],
        "edges": [],
    }


def _asset_canvas(model: str) -> CanvasFile:
    """带 assetId 的节点：`data.model` 仍属资产投影（prune 会剥），
    用它造"内存不同、落盘相同"的两份画布。

    ★ P-283 之后 `prompt` 已停剪（本版无资产库 meta 层），不能再当这个探针。
    """
    return {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            {
                "id": "n1",
                "type": "image",
                "positions": {"freeform": {"x": 0.0, "y": 0.0}},
                "assetId": "a1",
                "data": {"name": "x.jpg", "model": model},
            }
        ],
        "edges": [],
    }


def _data_canvas(data: dict[str, Any]) -> CanvasFile:
    """data 任意填（placeholder 节点不带资产，data 按传入值直接进哈希）。"""
    node: CanvasNode = {
        "id": "n1",
        "type": "placeholder",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "data": data,
    }
    return {"version": 1, "mode": "freeform", "nodes": [node], "edges": []}


def _entries(directory: Path) -> list[str]:
    """目录里的全部条目名——临时文件也算，用来钉"没留半截产物"。"""
    return sorted(path.name for path in directory.iterdir())


def _os_spy(real_os: Any, **overrides: Any) -> Any:
    """一个 os 的替身：没被覆盖的属性直接转发到真 os。

    Why 用 staticmethod 挂上去：直接 setattr 一个函数到类上会走描述符协议，属性访问
    时被绑成方法、多塞一个 self 进来——测试就会以生产代码"多传了一个参数"的样子红掉
    （掩盖掉真正要验的行为）。
    """

    class _Spy:
        def __getattr__(self, name: str) -> Any:
            return getattr(real_os, name)

    for name, replacement in overrides.items():
        setattr(_Spy, name, staticmethod(replacement))
    return _Spy()


# 这几条用例钉的是落盘骨架（fsync / 替换 / 目录 fsync）——落盘骨架住在
# durable_write，画布这条路经 atomic_write_json 走进去。所以打桩打在**执行系统调用的
# 那个模块**上：打在 persistence 上会变成空打桩（桩看不见任何调用，断言在空表上成立）。
# 用 SimpleNamespace 当 sys 的替身而不是改全局 sys.platform：全局改会影响 pytest 自己。


# ── 哈希：键序无关 ──────────────────────────────────────────────


def test_键序不同但内容相同_哈希相同():
    a: CanvasFile = {"version": 1, "mode": "freeform", "nodes": [], "edges": [], "hiddenAssetIds": []}
    b: CanvasFile = {"hiddenAssetIds": [], "edges": [], "nodes": [], "mode": "freeform", "version": 1}
    assert stable_canvas_hash(a) == stable_canvas_hash(b)


def test_内容不同_哈希不同():
    assert stable_canvas_hash(_canvas("猫")) != stable_canvas_hash(_canvas("狗"))


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ({"a": {"b": 1}}, {"a": 1}),
        ({"a": [1, 2]}, {"a": [2, 1]}),
        ({"a": 1}, {"a": "1"}),
        ({"a": True}, {"a": 1}),
    ],
)
def test_结构差异也算内容差异(left: dict[str, Any], right: dict[str, Any]):
    """规范化只抹平键序，不能顺手抹平结构。

    Why: 判重若把 `1` 与 `"1"`（或列表顺序）看成一样，两次不同的保存会合并成一次
    ——"内容没变所以不写"，而变的那部分永远落不了盘。这是静默丢改动。
    """
    assert stable_canvas_hash(_data_canvas(left)) != stable_canvas_hash(_data_canvas(right))


def test_嵌套的键序不同_哈希仍相同():
    """键序无关必须**逐层**成立，不是只排顶层。

    Why: 只排顶层（或忘了给内层排序）时，同一份画布从不同客户端上报——顶层键序一致、
    节点内部的键序不同——就会被判成"变了"，每次保存都白写一遍。而顶层的键序往往恰好
    是稳定的，所以这种缺陷在真实流量里很难被注意到。
    """
    left = _data_canvas({"b": {"y": 1, "x": 2}, "a": 3})
    right = _data_canvas({"a": 3, "b": {"x": 2, "y": 1}})
    # 字典相等不看键序，所以要拿 JSON 文本证明两份画布确实不同：下面的相等只能来自
    # 逐层规范化，而不是两份东西本来就一样。
    assert json.dumps(left) != json.dumps(right)
    assert stable_canvas_hash(left) == stable_canvas_hash(right)


def test_哈希区分_值为_null_的键_与缺键():
    """整份文档保真：`{"a": null}` 与 `{}` 是**两份不同的文档**，必须哈希不同。

    Why：递归规范化一旦跳过值为 None 的键 → 两者哈希相同 → 一次"把某个键从缺失
    改成显式 null"的保存会被判成"没变" → **改动永远不落盘，而且一声不响**
    （调用方只拿到 skipped=True）。

    "字段缺失 ≠ 值为 null"是本项目的立身约束——画布内部用 dict 而不是 Pydantic，正是
    为了不让两者被抹平；哈希不该是唯一还在折叠它的那个地方。
    """
    assert stable_canvas_hash(_data_canvas({"a": None})) != stable_canvas_hash(_data_canvas({}))


def test_哈希算在_prune_之后():
    """哈希的口径必须是**要落盘的那份形状**（prune 之后），不是内存里的原始画布。

    Why: 磁盘上装的是裁剪后的画布。若拿未裁剪的内存画布去算哈希，同一个磁盘状态会
    对应两个不同的哈希——客户端每次上报一个被剥掉的投影字段（如 model），都会被判成
    "内容变了"而重写一遍；反之，裁剪前后口径混用还可能把真正的改动判成"没变"。
    """
    cat = _asset_canvas("猫")
    dog = _asset_canvas("狗")
    # 先确认两份内存画布**确实不同**，否则下面相等只能说明测试自己写错了。
    assert cat != dog
    assert stable_canvas_hash(cat) == stable_canvas_hash(dog)


# ── 原子写 ─────────────────────────────────────────────────────


def test_原子写_不留_tmp_且为两空格缩进(tmp_path: Path):
    target = tmp_path / "canvas.json"
    atomic_write_json(target, {"a": 1})
    assert target.read_text(encoding="utf-8") == '{\n  "a": 1\n}'
    assert [p.name for p in tmp_path.iterdir()] == ["canvas.json"]


def test_原子写_目标已存在时被整体替换(tmp_path: Path):
    target = tmp_path / "canvas.json"
    target.write_text("OLD", encoding="utf-8")
    atomic_write_json(target, {"b": 2})
    assert json.loads(target.read_text(encoding="utf-8")) == {"b": 2}


def test_原子写_非_ASCII_原样落盘(tmp_path: Path):
    """ensure_ascii=False：中文直接写成 UTF-8 字节，不是 \\uXXXX 转义串。

    Why: 两种写法 json.loads 都读得回来，所以"能读回"钉不住它；而转义会把一份中文
    画布的体积吹成数倍（画布是每次保存都要整体写的文件）。
    """
    target = tmp_path / "canvas.json"
    atomic_write_json(target, {"名": "猫"})
    text = target.read_text(encoding="utf-8")
    assert "猫" in text and "\\u" not in text
    assert json.loads(text) == {"名": "猫"}


def test_原子写_落盘字节就是序列化出来的那一串(tmp_path: Path):
    """二进制写：落盘的字节必须与序列化结果完全一致（行尾也是 LF）。

    Why: 文本模式在 Windows 上会把 "\\n" 翻译成 "\\r\\n"——那时"磁盘上是什么"就不再
    等于"我们序列化出来的那一串"；画布文件的落盘行尾在所有平台上一律是 LF。
    `read_text()` 会把 CRLF 归一化回 LF，所以只有比**字节**才看得见这个差别。
    """
    target = tmp_path / "canvas.json"
    atomic_write_json(target, {"a": [1, 2]})
    assert target.read_bytes() == b'{\n  "a": [\n    1,\n    2\n  ]\n}'


def test_原子写_NaN_与正负无穷落盘是_null(tmp_path: Path):
    """非有限数落盘必须写成 `null`，**盘上不许出现 `NaN` / `Infinity` 字面量**。

    Why 钉的是**字节**而不是返回值：这一条的后果全在盘上——`json.dumps` 的默认
    `allow_nan=True` 会写出字面量 `NaN`，那是**非法 JSON**，JS 的 `JSON.parse` 当场
    抛 `SyntaxError`，而我们的画布文件正是要被渲染端读回去的权威文件。
    断言返回值（"函数没抛"）在改前改后都成立，钉不住任何东西。

    Why 这三格真的到得了：组框在成员节点的 `size` 为 `{}` / `[]` / `0` / `""` 时
    算包围盒，`Math.max(-Inf, undefined)` = `NaN`，而那个组框不是只活在内存里——
    它会被直接写进画布文件（D8）。
    """
    target = tmp_path / "canvas.json"
    atomic_write_json(
        target,
        {
            "version": 1,
            "nan": float("nan"),
            "inf": float("inf"),
            "negInf": float("-inf"),
            "nested": {"positions": {"workflow": {"x": float("nan"), "y": 3}}},
            "list": [1, float("nan")],
        },
    )
    text = target.read_text(encoding="utf-8")
    assert "NaN" not in text
    assert "Infinity" not in text
    # 三格 + 嵌在容器里的两格，全都是 null。
    assert text.count("null") == 5
    # 且这份文件**真能被严格 JSON 解析回来**（`parse_constant` 一旦被调用就说明
    # 盘上还有 NaN/Infinity 字面量）。
    parsed = json.loads(
        text,
        parse_constant=lambda name: pytest.fail(f"盘上还有非有限数字面量：{name}"),
    )
    assert parsed["nan"] is None and parsed["inf"] is None and parsed["negInf"] is None
    assert parsed["nested"]["positions"]["workflow"] == {"x": None, "y": 3}
    assert parsed["list"] == [1, None]


def test_原子写_非有限数的字节形状与有限数一致(tmp_path: Path):
    """`null` 那一格的**缩进与位置**也照 `JSON.stringify(…, null, 2)`。

    Why 单列一条：只比"文本里有 null"的话，写成 `{"nan": null}` 与
    `{\n  "nan": null\n}` 都算过——而画布文件是按完整字节校验的，缩进错了就是两份不同的文件。
    """
    target = tmp_path / "canvas.json"
    atomic_write_json(target, {"nan": float("nan")})
    assert target.read_bytes() == b'{\n  "nan": null\n}'


def test_哈希规范化里非有限数也是_null():
    """`stable_canvas_hash` 的规范化串按 `_sort_keys_deep` 的口径生成。

    哈希不出网、不落盘，所以这一条**不改变任何可观察行为**——它钉的是哈希口径与
    落盘 JSON 口径一致：`NaN` 在规范化串里同样渲染成 `null`。
    """
    with_nan = {"version": 1, "nodes": [{"id": "n1", "positions": {"freeform": {"x": float("nan")}}}]}
    with_null = {"version": 1, "nodes": [{"id": "n1", "positions": {"freeform": {"x": None}}}]}
    assert stable_canvas_hash(with_nan) == stable_canvas_hash(with_null)
    assert persistence_module._sort_keys_deep({"x": float("inf")}) == '{"x":null}'


def test_写入路径不是普通文件时拒绝(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """临时文件路径若被预置成符号链接，写下去就落到了别处，而目录里会留下一个像目标的链接。

    Why 用打桩而不是真造链接：造符号链接在 Windows 上要开发者模式（本机会 skip）。打桩
    走的是同一条分支——骨架在替换之前校验"仍是普通文件且非符号链接"（这条校验对
    每个写者都生效，不只是备份的复制路径）。
    """
    target = tmp_path / "canvas.json"
    target.write_text("OLD", encoding="utf-8")
    monkeypatch.setattr(Path, "is_symlink", lambda self: True)

    with pytest.raises(OSError):
        atomic_write_json(target, {"b": 2})

    assert target.read_text(encoding="utf-8") == "OLD"
    assert _entries(tmp_path) == ["canvas.json"]


def test_原子写_rename_的源是完整内容且与目标同目录(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """钉住 rename 这一步的两个前提，而不是"写完文件是对的"。

    Why: `os.replace` 只在**同一文件系统**内是原子的——临时文件若写到系统临时目录，
    跨设备的 rename 会失败或退化成非原子操作。而"源文件此时已经是完整内容"是
    "读者永远读不到半截"的另一个前提：源还没写完就 rename，读者拿到的是半截文件。
    """
    target = tmp_path / "canvas.json"
    target.write_text("OLD", encoding="utf-8")
    seen: list[tuple[str, bool, str]] = []
    real_os = durable_write.os

    def _replace(source: object, destination: object) -> None:
        source_path = Path(source)  # type: ignore[arg-type]
        seen.append(
            (
                source_path.name,
                source_path.parent == Path(destination).parent,  # type: ignore[arg-type]
                source_path.read_text(encoding="utf-8"),
            )
        )
        real_os.replace(source, destination)  # type: ignore[arg-type]

    monkeypatch.setattr(durable_write, "os", _os_spy(real_os, replace=_replace))

    atomic_write_json(target, {"b": 2})

    assert len(seen) == 1, "落盘必须经 rename 就位，而不是直接往目标文件里写"
    name, same_directory, content = seen[0]
    assert same_directory is True
    assert name.startswith("canvas.json.tmp-")
    assert json.loads(content) == {"b": 2}


def test_原子写_先把内容_fsync_再_rename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """rename 是"新版本从此刻起可见"的那个动作，它前面必须有一次 fsync。

    Why 钉顺序而不是"调过 fsync"：fsync 若排在 rename 之后，断一次电就会留下一个
    名字对、内容空/半截的 canvas.json——画布就是用户的全部工作产物，这不是小故障。
    """
    calls: list[str] = []
    real_os = durable_write.os

    def _fsync(fd: int) -> None:
        calls.append("fsync")
        real_os.fsync(fd)

    def _replace(source: object, destination: object) -> None:
        calls.append("replace")
        real_os.replace(source, destination)  # type: ignore[arg-type]

    monkeypatch.setattr(durable_write, "os", _os_spy(real_os, fsync=_fsync, replace=_replace))

    atomic_write_json(tmp_path / "canvas.json", {"a": 1})

    assert "replace" in calls
    assert "fsync" in calls[: calls.index("replace")]


def test_原子写_fsync_失败就不_rename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """fsync 失败 = "这段内容不确定落盘了"，此时**不能**让新版本可见。"""
    target = tmp_path / "canvas.json"
    target.write_text("OLD", encoding="utf-8")
    real_os = durable_write.os

    def _fsync(fd: int) -> None:
        raise OSError("fsync failed")

    monkeypatch.setattr(durable_write, "os", _os_spy(real_os, fsync=_fsync))

    with pytest.raises(OSError):
        atomic_write_json(target, {"b": 2})

    assert target.read_text(encoding="utf-8") == "OLD"
    assert _entries(tmp_path) == ["canvas.json"]


@pytest.mark.parametrize(
    "failure",
    [OSError("disk full"), KeyboardInterrupt()],
    ids=["写盘报错", "被中途打断"],
)
def test_原子写_写到一半失败_目标文件一个字不动(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: BaseException
):
    """故障注入：临时文件里已经落了半截内容，目标文件必须仍是完整的历史版本。

    这是原子写唯一真正要证明的事——"读者永远读不到半截"。裸覆盖也能让"写完之后文件
    是对的"成立，只有这条会红。

    Why 连 KeyboardInterrupt 一起验：清理捕的是 BaseException 而不是 OSError。服务被
    Ctrl-C 打断是常态而不是边角，半截临时文件照样得收掉——不然工作区里会积下一堆
    看着像画布的垃圾。
    """
    target = tmp_path / "canvas.json"
    target.write_text("OLD", encoding="utf-8")
    real_open = open
    opened: list[Path] = []

    class _HalfWritten:
        """写一半就把自己撑爆的伪文件句柄（模拟写满/中断）。"""

        def __init__(self, path: Path, mode: str = "wb", **kwargs: object) -> None:
            opened.append(path)
            self._handle = real_open(path, mode)

        def write(self, data: bytes) -> int:
            self._handle.write(data[: max(1, len(data) // 2)])
            self._handle.flush()
            raise failure

        def __enter__(self) -> "_HalfWritten":
            return self

        def __exit__(self, *exc_info: object) -> bool:
            self._handle.close()
            return False

    monkeypatch.setattr(durable_write, "open", _HalfWritten, raising=False)

    with pytest.raises(type(failure)):
        atomic_write_json(target, {"b": 2})

    assert target.read_text(encoding="utf-8") == "OLD"
    assert _entries(tmp_path) == ["canvas.json"]
    assert len(opened) == 1 and not opened[0].exists(), "失败的半截临时文件必须收掉"


def test_目录_fsync_在_windows_上不发这次调用(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Windows 打不开目录（`os.open(dir, O_RDONLY)` 抛 PermissionError 13）。

    守卫必须是**提前返回**而不是靠 except 兜住：这里钉的是"这次系统调用根本没发出去"，
    否则每次保存都白撞一次必然失败的打开。
    """
    monkeypatch.setattr(durable_write, "sys", SimpleNamespace(platform="win32"))
    real_os = durable_write.os
    opened: list[object] = []

    def _open(path: object, flags: int, *args: object, **kwargs: object) -> int:
        opened.append(path)
        return real_os.open(path, flags, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(durable_write, "os", _os_spy(real_os, open=_open))

    atomic_write_json(tmp_path / "canvas.json", {"a": 1})

    assert opened == []


def test_目录_fsync_在非_windows_上确实执行(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """守卫不能退化成"永远跳过"——那会把 Linux 上的目录 fsync 静默做没。

    目录 fsync 保证的是"这次替换发生过"（否则崩溃后可能回退到上一个版本）。
    """
    monkeypatch.setattr(durable_write, "sys", SimpleNamespace(platform="linux"))
    real_os = durable_write.os
    dir_fd = 987654
    fsynced: list[int] = []
    closed: list[int] = []

    def _open(path: object, flags: int, *args: object, **kwargs: object) -> int:
        return dir_fd

    def _fsync(fd: int) -> None:
        fsynced.append(fd)
        if fd != dir_fd:
            real_os.fsync(fd)

    def _close(fd: int) -> None:
        closed.append(fd)

    monkeypatch.setattr(
        durable_write, "os", _os_spy(real_os, open=_open, fsync=_fsync, close=_close)
    )

    atomic_write_json(tmp_path / "canvas.json", {"a": 1})

    assert dir_fd in fsynced
    assert closed == [dir_fd], "目录 fd 打开后必须关掉"


def test_目录打不开时保存照常成功(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """平台限制绝不能把一次正常保存变成崩溃。

    Why 用 linux 的 platform 桩喂 Windows 上真实发生的那个异常：本机平台守卫会提前
    返回，走不到这条分支；但守卫挪走/失效时（或真跑在 Linux 上而目录不可读），
    抛出来的就是这个 PermissionError。
    """
    monkeypatch.setattr(durable_write, "sys", SimpleNamespace(platform="linux"))
    real_os = durable_write.os

    def _open(path: object, flags: int, *args: object, **kwargs: object) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(durable_write, "os", _os_spy(real_os, open=_open))

    target = tmp_path / "canvas.json"
    atomic_write_json(target, {"a": 1})

    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}


def test_目录_fsync_本身失败也吞掉(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """目录 fsync 抛错（如 EIO）同样不能让保存失败。

    Why: 这一步只是"让替换这件事更耐久"，它的失败不会让文件内容变得不完整。
    为它把一次保存整体中止，是拿可用性换一个更小的风险——用户会看到"存不进去"，
    而磁盘上明明已经有一份完整的旧内容 + 一份写好的新内容。
    """
    monkeypatch.setattr(durable_write, "sys", SimpleNamespace(platform="linux"))
    real_os = durable_write.os
    dir_fd = 987654

    def _open(path: object, flags: int, *args: object, **kwargs: object) -> int:
        return dir_fd

    def _fsync(fd: int) -> None:
        if fd == dir_fd:
            raise OSError("directory fsync failed")
        real_os.fsync(fd)

    monkeypatch.setattr(
        durable_write, "os", _os_spy(real_os, open=_open, fsync=_fsync, close=lambda fd: None)
    )

    target = tmp_path / "canvas.json"
    atomic_write_json(target, {"a": 1})

    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}


def test_目录_fd_关闭失败也吞掉(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """目录 fd 的 close 抛错（同样是 EIO / ENOSPC 一类）不能让这次保存失败。

    Why 单钉这一条：它是 `fsync_directory` 里**唯一**没有护栏的调用，而它抛的时候
    `os.replace` 已经落地了——异常顺着清理路径直接抛给调用方，于是这次保存被报成
    "失败"，可磁盘上明明就是刚写好的新版本。调用方去重试、去查磁盘，方向全是错的；
    这正是本函数 docstring 承诺"这一步的失败一律吞掉"要挡住的那件事。

    Why close 只对目录 fd 抛：内容句柄由 `with` 收尾，让桩对它一视同仁会把测试变成
    "所有 close 都炸"，验的就不是这条契约了。
    """
    monkeypatch.setattr(durable_write, "sys", SimpleNamespace(platform="linux"))
    real_os = durable_write.os
    dir_fd = 987654

    def _open(path: object, flags: int, *args: object, **kwargs: object) -> int:
        return dir_fd

    def _fsync(fd: int) -> None:
        if fd != dir_fd:
            real_os.fsync(fd)

    def _close(fd: int) -> None:
        if fd == dir_fd:
            raise OSError("closing the directory fd failed")
        real_os.close(fd)

    monkeypatch.setattr(
        durable_write, "os", _os_spy(real_os, open=_open, fsync=_fsync, close=_close)
    )

    target = tmp_path / "canvas.json"
    atomic_write_json(target, {"a": 1})

    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}


@pytest.mark.parametrize(
    "tmp_name",
    ["../escape.json", "sub/escape.json", "sub\\escape.json", "..", "", "a/../b.json"],
    ids=["上一级", "子目录", "反斜杠子目录", "就是上一级", "空名字", "绕一圈"],
)
def test_临时文件名必须是裸文件名(tmp_path: Path, tmp_name: str):
    """`tmp_name` 是调用方给的**名字**，位置由骨架定——这是模块 docstring 的承诺。

    Why 必须校验：名字被拼到目标目录上，而"同目录"正是 `os.replace` 原子性的前提
    （换个目录就不是同一文件系统，rename 会失败或退化成非原子）。带分隔符 / `..` /
    留空的名字当场推翻这条保证——写盘最需要它的那一刻（失败要收尾、要留证）它已经
    不成立了。当前三个调用方都传生成出来的名字，所以这是给**第四个写者**立的规矩。

    Why 断言拒绝发生在动盘之前：临时文件本身就是"半截产物"的形状，拒绝路径上再留一个
    ——哪怕是空目录——就是用一次新的污染换掉一次干净的拒绝。
    """
    target = tmp_path / "canvas.json"
    target.write_text("OLD", encoding="utf-8")

    with pytest.raises(ValueError):
        durable_write.replace_durably(
            target, lambda handle: handle.write(b"NEW"), tmp_name=tmp_name
        )

    assert _entries(tmp_path) == ["canvas.json"]
    assert target.read_text(encoding="utf-8") == "OLD"


# ── CanvasPersistence：去重 ────────────────────────────────────


def test_首次写入落盘(tmp_path: Path):
    target = tmp_path / "canvas.json"
    result = CanvasPersistence().write(target, _canvas("猫"))
    assert result.skipped is False
    assert json.loads(target.read_text(encoding="utf-8"))["version"] == 1


def test_落盘前建出缺失的父目录(tmp_path: Path):
    """首次保存进一个全新工作区：目标目录还不存在。

    Why: 保存入口在落盘前必须先建出目标目录（`fs.mkdir(dirname, {recursive:true})`）。
    漏掉这一步的话，"第一次保存"直接 FileNotFoundError——这不是边角，
    而是新工作区的第一件事。
    """
    target = tmp_path / "workspace" / "nested" / "canvas.json"

    CanvasPersistence().write(target, _canvas("猫"))

    assert json.loads(target.read_text(encoding="utf-8"))["version"] == 1


def test_内容未变_skipWrite_不碰磁盘(tmp_path: Path):
    target = tmp_path / "canvas.json"
    persistence = CanvasPersistence()
    persistence.write(target, _canvas("猫"))

    before = target.stat().st_mtime_ns
    second = persistence.write(target, _canvas("猫"))
    assert second.skipped is True
    assert target.stat().st_mtime_ns == before


def test_内容未变时_根本没调用写盘(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """把"跳过"与"写了一份内容相同的副本"分开。

    Why: 上一条用例（mtime）在两种行为下都可能绿——只要文件系统的 mtime 粒度够粗，
    或者替换后属性与旧文件相同。**去重的全部意义就是这一次没有写**，所以直接数调用次数。
    """
    target = tmp_path / "canvas.json"
    writes: list[Path] = []
    real_write = persistence_module.atomic_write_json

    def _counting_write(path: Path, payload: Any) -> None:
        writes.append(Path(path))
        real_write(path, payload)

    monkeypatch.setattr(persistence_module, "atomic_write_json", _counting_write)

    persistence = CanvasPersistence()
    first = persistence.write(target, _canvas("猫"))
    second = persistence.write(target, _canvas("猫"))
    third = persistence.write(target, _canvas("狗"))

    assert len(writes) == 2, "两次同内容保存只该落一次盘"
    assert [first.skipped, second.skipped, third.skipped] == [False, True, False]
    assert first.hash == second.hash == stable_canvas_hash(_canvas("猫"))
    assert third.hash == stable_canvas_hash(_canvas("狗"))


def test_内容变了_正常写(tmp_path: Path):
    target = tmp_path / "canvas.json"
    persistence = CanvasPersistence()
    persistence.write(target, _canvas("猫"))
    assert persistence.write(target, _canvas("狗")).skipped is False


def test_写盘前自动_prune(tmp_path: Path):
    target = tmp_path / "canvas.json"
    with_asset: CanvasFile = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            {
                "id": "n1",
                "type": "image",
                "positions": {"freeform": {"x": 0.0, "y": 0.0}},
                "assetId": "a1",
                "data": {"name": "x.jpg", "model": "猫"},
            }
        ],
        "edges": [],
    }
    CanvasPersistence().write(target, with_asset)
    on_disk = json.loads(target.read_text(encoding="utf-8"))
    assert on_disk["nodes"][0]["data"] == {"name": "x.jpg"}


def test_写盘不改动内存里的画布(tmp_path: Path):
    """裁剪必须发生在一份副本上：调用方手里的画布还要继续用。

    Why: prune 若原地改（如 `data.pop("prompt")`），这次保存之后内存里的画布就与用户
    实际编辑的内容不一致了——后续保存上报的是被自己削过的状态，而磁盘和内存谁对谁也
    说不清。
    """
    target = tmp_path / "canvas.json"
    canvas = _asset_canvas("猫")
    CanvasPersistence().write(target, canvas)

    node_data = canvas["nodes"][0]["data"]
    assert node_data == {"name": "x.jpg", "model": "猫"}


def test_新实例的首写一定落盘(tmp_path: Path):
    """基线属于实例，不是进程全局。

    Why: 若把上次哈希做成模块级共享状态，第二个实例（或文件被别的写者换掉/删掉之后
    新建的服务对象）会拿"我以为磁盘上是什么"替磁盘做决定——只要内容恰好等于上一个
    实例记下的哈希，**这次保存就永远不落盘**，而磁盘上可能什么都没有。
    """
    target = tmp_path / "canvas.json"
    CanvasPersistence().write(target, _canvas("猫"))

    assert CanvasPersistence().write(target, _canvas("猫")).skipped is False


def test_冷加载对齐基线之后同内容不重写(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """`seed_hash` 是冷加载之后对齐基线用的：首写不该被当成"变了"。

    这条同时钉住 `seed_hash` 与 `write` **按同一个口径**（都基于 prune 后的形状）：
    两处口径若不同，对齐出来的基线永远匹配不上，去重直接失效。
    """
    target = tmp_path / "canvas.json"
    canvas = _asset_canvas("猫")
    CanvasPersistence().write(target, canvas)

    fresh = CanvasPersistence()
    fresh.seed_hash(canvas)

    before = target.stat().st_mtime_ns
    assert fresh.write(target, canvas).skipped is True
    assert target.stat().st_mtime_ns == before


def test_写失败之后重试同内容_仍然会写(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """基线只在**写成功之后**更新。

    Why: 若在写盘之前就记下哈希，一次 IO 失败（磁盘满、权限、被锁）之后，重试同一份
    内容会被判成"没变"而跳过——磁盘上永远停在历史版本，而且一声不响。用户会以为存住了，
    直到重启才发现在丢工作。这是本项目最贵的失败形态：静默 + 丢改动。
    """
    target = tmp_path / "canvas.json"
    persistence = CanvasPersistence()
    attempts: list[Path] = []
    real_write = persistence_module.atomic_write_json

    def _failing_write(path: Path, payload: Any) -> None:
        attempts.append(Path(path))
        raise OSError("disk full")

    monkeypatch.setattr(persistence_module, "atomic_write_json", _failing_write)
    with pytest.raises(OSError):
        persistence.write(target, _canvas("猫"))

    monkeypatch.setattr(persistence_module, "atomic_write_json", real_write)
    retry = persistence.write(target, _canvas("猫"))

    assert len(attempts) == 1
    assert retry.skipped is False, "上一次没写成功，这一次不能算「没变」"
    assert json.loads(target.read_text(encoding="utf-8"))["version"] == 1


def test_seed_hash_只对齐基线_不碰磁盘(tmp_path: Path):
    """seed_hash 是纯内存操作：它对齐的是"上次落盘的哈希"，不负责写。"""
    target = tmp_path / "canvas.json"
    CanvasPersistence().seed_hash(_canvas("猫"))
    assert not target.exists()
    assert _entries(tmp_path) == []
