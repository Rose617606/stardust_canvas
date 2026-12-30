"""单写者画布服务的行为契约：锁、两道闸的串联顺序、冷加载的两条失败路。

**这一层的价值几乎全在"顺序"上，而顺序恰恰是"事后最终状态"测不出来的东西。**
一份被拒的候选即便先落了盘、再被拒，最终状态也可能是对的（后面总会被覆盖回去）。
所以本文件把每一步顺序都钉在**发生时的副作用**上，而不是终态：

| 顺序 | 钉住它的可观察副作用 | 顺序被挪掉会怎样 |
|---|---|---|
| 写发生在两道闸之后 | 被拒时权威文件一个字节都不动、且**新建工作区里文件根本没被创建** | 终态可能照样对，但被拒的候选已经覆盖过权威文件 |
| 第一道闸先于第二道闸 | 两闸都会拒时报的是**结构错** | 报错类型换一个，客户端修的方向就指错了 |
| 备份发生在写之前 | 恢复点里是**替换前**的字节 | 恢复点里装的是新内容，等于没有退路 |
| 备份失败中止保存 | 抛错 + 文件与缓存都还是旧的 | 吞掉失败就变成"既没有新画布也没有旧画布" |
| fence 准入在读盘之前 | 被 superseded 的保存**连盘都不读**（读被打了桩） | 过期快照仍会去读盘，读盘失败时还会把"该被忽略"变成一次报错 |
| 取锁 | 两段临界区**时间上不重叠**，且锁内**每一步**（fence / 读盘 / 合并 / 闸）的第二次入口都不落在第一次的窗口里 | 读盘、合并与闸二的判定都拿一个可能已被并发保存替换掉的 disk 算 |
| 留证失败 | 拒绝读（`OSError`），权威字节原样留在盘上 | 放行替换会把坏字节的唯一拷贝交给下一次保存覆盖 |
| 拒绝之后 | 同一实例还能继续写（整段序列带超时——泄漏的表现是挂住，不是报错） | 临界区里的两条 `raise` 漏了释放，唯一写者永久死锁 |

**为什么不拿"最终内容正确"当判据**：M3 已经证过一次——把原子写换成裸覆盖，
所有"事后文件内容正确"的用例照样绿。判据必须落在写入发生时。

`asyncio.to_thread` 那一条同理：只有"事件循环在阻塞 IO 期间还在推进"能测出它。
"""

import asyncio
import inspect
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from canvas import service as service_module
from canvas.backup import CanvasBackupStore
from canvas.constants import SLOW_LOCK_WAIT_WARN_MS, SLOW_SAVE_WARN_MS
from canvas.errors import (
    AssetNotFoundError,
    AssetNotPlaceableError,
    AssetNotTrackedError,
    CanvasDestructiveSaveRejectedError,
    CanvasInvalidSaveRejectedError,
    CanvasStaleVersionRejectedError,
    ProjectAssetAnchorUnavailableError,
    ValidationIssue,
)
from canvas.file_node import (
    CARD_MODE_SIZE_WARNING,
    VIEW_MODE_CARD,
    VIEW_MODE_PREVIEW,
    FileAssetNotPlaceableError,
    FileAssetNotTrackedError,
)
from canvas.media_node import MediaNodeDeps
from canvas.models import CanvasEdge, CanvasFile, CanvasNode, empty_canvas
from canvas.persistence import CanvasPersistence, PersistResult
from canvas.service import (
    AsyncMutex,
    Canvas,
    CanvasWriterFenceState,
    ReplaceCanvasResult,
    apply_read_defaults,
    canvas_version,
)
from canvas.vault_store import VaultStore


def _node(index: int) -> CanvasNode:
    return {
        "id": f"n{index}",
        "type": "image",
        "positions": {"freeform": {"x": float(index), "y": 0.0}},
    }


def _nodes(count: int) -> list[CanvasNode]:
    return [_node(index) for index in range(count)]


def _canvas(nodes: list[CanvasNode]) -> CanvasFile:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []}


def _canvas_with_edges(nodes: list[CanvasNode], edges: list[CanvasEdge]) -> CanvasFile:
    canvas = _canvas(nodes)
    canvas["edges"] = edges
    return canvas


def _edge(edge_id: str, source: str, target: str) -> CanvasEdge:
    """一条**没有类型**的边：读侧要给它补出 derivation，写盘路径不许补。"""
    return {"id": edge_id, "source": source, "target": target}


def _persisted(canvas_path: Path) -> CanvasFile:
    return json.loads(canvas_path.read_text(encoding="utf-8"))


def _backup_files(tmp_path: Path) -> list[Path]:
    return sorted((tmp_path / "canvas-backups").glob("*.json"))


def _quarantine_files(tmp_path: Path) -> list[Path]:
    return sorted((tmp_path / "canvas-backups" / "rejected").glob("*.json"))


def _big_delete_intent(removed: list[str]) -> dict[str, object]:
    """一份齐全的渲染端删除举证（含大删二次确认）。"""
    return {
        "version": 1,
        "operationId": "op-1",
        "removedNodeIds": removed,
        "highBlastConfirmed": True,
    }


async def _no_cache_check() -> None:
    """无操作版的"磁盘指纹校验"。

    Why 需要它（修复轮 1）：指纹校验会把**与磁盘对不上**的缓存整体丢掉，于是
    "直接把一个手造的状态塞进 `_cached`"这种接线用例必须先声明"这一格绕开校验"
    ——否则注入的状态会被当场清掉，用例钉的东西就悄悄换了（或者像这次一样变红）。
    """
    return None


def _spy_reads(monkeypatch: pytest.MonkeyPatch, service: Canvas) -> list[Path]:
    """把某个服务实例的读盘换成记账版；返回记录表。"""
    calls: list[Path] = []
    real_read = Canvas._read_bytes

    def spy(path: Path) -> bytes | None:
        calls.append(path)
        return real_read(path)

    monkeypatch.setattr(service, "_read_bytes", spy)
    return calls


@pytest.fixture
def canvas_path(tmp_path: Path) -> Path:
    """工作区根下的画布文件路径；夹具**顺手把索引库建出来**（= "这个工作区开过一次"）。

    ★【存储换底 P6 订正】为什么夹具要做这一步：开库前段闸在
    「**历史画布** ＋ 没有索引 ＋ 没有旧 `vault.json`」时判 `historical-index-missing`
    **拒启**（`recovery.py::preflight_index_files`）；而"历史画布"
    的定义宽到"`canvas.json` 不是 `{"nodes": [...]}`"（坏字节 / 目录 / `{}` 都算）。
    本文件的用例有一批**先往盘上摆一份坏画布、再建服务**，换底后
    它们会撞在闸上——而它们要测的是**画布层**对坏文件的处置，不是闸。
    ⇒ 夹具先把库开出来（工作区"开过一次"的正常状态），闸走"库在"那一支、不看画布。
    """
    VaultStore.open(tmp_path).close()
    return tmp_path / "canvas.json"


# ── 主路径 ──────────────────────────────────────────────────────


async def test_首次写入落盘_get_canvas_能读回(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(3)), source="renderer")
    assert len((await service.get_canvas())["nodes"]) == 3


async def test_无删除的保存直接放行(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(3)), source="renderer")
    result = await service.replace_canvas(canvas=_canvas(_nodes(4)), source="renderer")
    assert result.ok is True


async def test_50_到_20_且无举证_抛错且权威文件原封不动(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(50)), source="renderer")
    authority = canvas_path.read_text(encoding="utf-8")

    with pytest.raises(CanvasDestructiveSaveRejectedError):
        await service.replace_canvas(canvas=_canvas(_nodes(20)), source="renderer")

    assert canvas_path.read_text(encoding="utf-8") == authority


async def test_大删但逐_id_举证_放行且留下恢复点备份(canvas_path: Path, tmp_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(50)), source="renderer")

    removed = [n["id"] for n in _nodes(50)[20:]]
    result = await service.replace_canvas(
        canvas=_canvas(_nodes(20)),
        source="renderer",
        deletion_intent={
            "version": 1,
            "operationId": "op-1",
            "removedNodeIds": removed,
            "highBlastConfirmed": True,
        },
    )
    assert result.ok is True

    backups = list((tmp_path / "canvas-backups").glob("*.json"))
    assert len(backups) == 1


async def test_结构非法_抛_CanvasInvalidSaveRejectedError(canvas_path: Path):
    service = Canvas(canvas_path)
    duplicated = _canvas([_nodes(1)[0], _nodes(1)[0]])
    with pytest.raises(CanvasInvalidSaveRejectedError):
        await service.replace_canvas(canvas=duplicated, source="renderer")


async def test_读盘_IO_错误_拒绝_fallback_到空画布(canvas_path: Path):
    # Why: 退化成空画布会把既有数据覆盖掉。**只有文件不存在**才算空。
    # 这里把路径占成目录，读取时抛 IsADirectoryError（OSError 子类）。
    canvas_path.mkdir()
    with pytest.raises(OSError):
        await Canvas(canvas_path).get_canvas()


async def test_JSON_损坏的文件_坏字节被备份为_corrupt_随后放行写入(canvas_path: Path, tmp_path: Path):
    canvas_path.write_text("{ broken", encoding="utf-8")
    service = Canvas(canvas_path)

    result = await service.replace_canvas(canvas=_canvas(_nodes(3)), source="renderer")
    assert result.ok is True

    backups = [p.name for p in (tmp_path / "canvas-backups").glob("*.json")]
    assert any("-corrupt" in name for name in backups)


async def test_并发写被串行化(canvas_path: Path):
    # ⚠️ 这里不能写成 `_nodes(20) + _nodes(1)`：那会产出**第二个 n0**（id 重复），
    # 被第一道闸当场拒掉，这个用例根本跑不到"最终长度"那一步。语义不变，
    # 改成追加**新的 id**。
    #
    # 另外记一笔：这条用例的两次保存是递增的（21、22），所以它只在"先取锁的那一次是 21"
    # 时成立——去重与护栏都按顺序判。asyncio.Lock 的等待队列是 FIFO、gather 按参数顺序
    # 调度，所以是确定的；真正不依赖顺序的那条在下面（时间上不重叠）。
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(20)), source="renderer")

    await asyncio.gather(
        service.replace_canvas(canvas=_canvas(_nodes(20) + [_node(20)]), source="renderer"),
        service.replace_canvas(
            canvas=_canvas(_nodes(20) + [_node(20), _node(21)]), source="renderer"
        ),
    )

    final = await service.get_canvas()
    assert 20 <= len(final["nodes"]) <= 22


async def test_更旧的_revision_superseded_不写盘(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(3)), source="renderer", revision=100)

    calls: list[int] = []
    service.on_persisted(lambda: calls.append(1))

    result = await service.replace_canvas(
        canvas=_canvas(_nodes(4)), source="renderer", revision=100
    )
    assert result.superseded is True
    assert calls == []


def test_fence_准入_相同或更旧一律_superseded():
    fence = CanvasWriterFenceState()
    assert fence.admit(100).superseded is False
    fence.mark_persisted(100)
    assert fence.admit(100).superseded is True
    assert fence.admit(99).superseded is True
    assert fence.admit(101).superseded is False


def test_fence_已持久化序号挡住更旧的写入():
    """`mark_persisted` 要直接钉，不能只靠服务自己的调用序列。

    Why 服务那条路上它不可观测：`admit` 一定先于 `mark_persisted`，于是
    `persisted ≤ seen` 恒成立，`revision <= persisted` 那个析取式被 `<= seen` 完全覆盖
    ——"mark_persisted 是空操作"在服务层面测不出来。而它存在的理由恰恰是服务序列**之外**
    的场景（跨进程 / 重启后带旧序号回来），那一格里只有直接测这一对调用才分得出来。
    """
    fence = CanvasWriterFenceState()
    fence.mark_persisted(500)

    assert fence.admit(5).superseded is True
    assert fence.admit(500).superseded is True
    assert fence.admit(501).superseded is False


# ── 冷加载的三条失败路 ──────────────────────────────────────────


async def test_文件不存在才算空画布_不留坏字节备份(canvas_path: Path, tmp_path: Path):
    """「文件不存在」与「文件读不成画布」必须分开：前者什么都不用留，后者要留证。

    把两者混成一种的代价：要么每次全新工作区都留一份没意义的 corrupt 备份，
    要么坏文件被当成"本来就没有"而丢掉最后一点线索。
    """
    canvas = await Canvas(canvas_path).get_canvas()
    assert canvas["nodes"] == []
    assert canvas["edges"] == []
    assert not (tmp_path / "canvas-backups").exists()


async def test_坏字节留证失败则拒绝读_不放行替换(
    canvas_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """留证失败必须 **fail closed**——与隔离区那些 best-effort 刻意相反。

    Why 两者不同：隔离区的 IO 失败什么都没改变（权威文件从未被碰过），所以它可以是
    best-effort；这里"放行替换"意味着下一次保存会覆盖这些坏字节的**唯一一份拷贝**，
    丢了就再也拿不回来。读不了又存不了只是不方便（文件还在，用户看得见、能自己决定），
    不可逆比不方便严重。

    Why 桩返回 None：`copy_corrupt_aside` 的契约就是"读不出来返回 None，放不放行由调用方
    决定"——调忽略这个返回值，等于把一个已经交给上层的决定悄悄替它做了。

    Why 顺带断言日志里没有"已留一份"的说法：这句话如果在失败路径上也出现，读者会以为
    自己的数据还在——日志不该是让人对数据产生错误信念的地方。
    """
    canvas_path.write_text("{ broken", encoding="utf-8")
    monkeypatch.setattr(CanvasBackupStore, "copy_corrupt_aside", lambda self, path: None)

    with caplog.at_level(logging.WARNING, logger=service_module.logger.name):
        with pytest.raises(OSError):
            await Canvas(canvas_path).get_canvas()

    messages = [record.getMessage() for record in caplog.records]
    assert any("cannot be read as a canvas" in message for message in messages)
    # Why 不限定措辞：这一条路径上**任何**"字节保住了"的说法都是假的，钉死某一个短语
    # 只会让换一种写法的谎话溜过去（"preserving the bytes as-is" 就躲过了 "preserved as"）。
    assert not any("preserv" in message.lower() for message in messages)
    assert canvas_path.read_text(encoding="utf-8") == "{ broken"
    assert list((tmp_path / "canvas-backups").glob("*.json")) == []


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{ broken",
        "[]",
        '"hello"',
        "null",
        "42",
        '{"version": 1}',
        '{"nodes": {}, "edges": []}',
        '{"nodes": [], "edges": {}}',
        '{"nodes": [1], "edges": []}',
        '{"nodes": [], "edges": [2]}',
    ],
    ids=[
        "空文件",
        "半截_json",
        "顶层是数组",
        "顶层是字符串",
        "顶层是_null",
        "顶层是数字",
        "缺_nodes_和_edges",
        "nodes_不是数组",
        "edges_不是数组",
        "nodes_元素不是对象",
        "edges_元素不是对象",
    ],
)
async def test_JSON_合法但读不成画布_留证后放行而不崩(
    canvas_path: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture, text: str
):
    """容器闸：画布文件读不成画布（坏字节 / JSON 形状不对）→ 留证然后放行替换。

    Why 这条闸必须存在：`apply_read_defaults` 要读 `canvas["edges"]`，第一道闸要读
    `canvas["nodes"]`。一个 JSON 数组 / 字符串 / 缺键对象会让这两处抛
    TypeError / KeyError——本该是"文件坏了"，实际表现成一次 500，工作区卡死在
    "既读不了也存不了"，用户没有任何出路。

    Why 连**元素形状**一起钉（`nodes: [1]`）：容器闸只判"是不是数组"是不够的——
    数组里的非对象元素会一路走到 `prune._prune_node` 的 `node.get(...)`，同样是
    AttributeError，同样把"留证后放行"变成一次 500，而且**留证那一步根本没跑到**
    （坏字节的唯一拷贝还留在盘上，等下一次保存覆盖）。所以判据与第一道闸的
    `_object_entries` 必须同口径：数组，且元素都是对象。

    Why 第二条（日志）：`_load_canvas_unlocked` 承诺"读不成画布"这件事先写日志再动
    拷贝。崩在留证之前，这条日志不会出现——上面的断言会过，而读者永远不知道自己的
    文件坏过。所以三条副作用一起钉：日志、留证、放行替换。
    """
    canvas_path.write_text(text, encoding="utf-8")
    original = canvas_path.read_bytes()
    service = Canvas(canvas_path)

    with caplog.at_level(logging.ERROR, logger=service_module.logger.name):
        canvas = await service.get_canvas()
    assert canvas["nodes"] == []
    assert any(
        "cannot be read as a canvas" in record.getMessage() for record in caplog.records
    ), "读不成画布这件事必须留下日志——它是读者得知文件坏过的唯一线索"

    corrupt = list((tmp_path / "canvas-backups").glob("*-corrupt.json"))
    assert len(corrupt) == 1
    assert corrupt[0].read_bytes() == original

    result = await service.replace_canvas(canvas=_canvas(_nodes(3)), source="renderer")
    assert result.ok is True
    assert len(_persisted(canvas_path)["nodes"]) == 3


async def test_非_UTF8_的坏字节_同样留证后放行(
    canvas_path: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    """解码失败与 JSON 坏是同一类事：这个文件不是画布。

    Why 单独钉：把"读字节"写成"读文本"（`read_text(encoding="utf-8")`）时，
    UnicodeDecodeError 会在 json.loads 之前抛出去，而那一步的 except 抓不到它
    ——坏字节被升级成崩溃，而不是走留证后放行的路。

    Why 顺带断言日志里点名了留成的那份文件：与失败路径那条"不许声称已留一份"合起来，
    才是完整的一句话——**说留了，就真的是留了**。
    """
    raw = b"\xff\xfe\x00garbage"
    canvas_path.write_bytes(raw)
    service = Canvas(canvas_path)

    with caplog.at_level(logging.WARNING, logger=service_module.logger.name):
        assert (await service.get_canvas())["nodes"] == []

    corrupt = list((tmp_path / "canvas-backups").glob("*-corrupt.json"))
    assert len(corrupt) == 1
    assert corrupt[0].read_bytes() == raw
    assert any(
        corrupt[0].name in record.getMessage() for record in caplog.records
    ), "留成的那份文件必须被日志点名——否则读者只能靠猜"


async def test_缓存命中要求磁盘指纹仍然对得上(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """缓存命中的判据是"磁盘指纹（mtime, size）仍然对得上"，不是"缓存非空"。

    Why（修复轮 1）：缓存每次使用前都要先 `stat` 一次，
    对不上就整体失效重读——缓存的生命周期是"**磁盘没被别人动过**"，不是"进程还活着"。
    我们曾经只在 `self._cached is not None` 上判，于是**整个进程只读一次盘**：
    另一个网关实例 / 用户手改 / 编辑器改过的内容永远看不见，第二道闸还会拿一份过期
    基线去判"少没少节点"。

    两半都要钉：**没变**时不读盘（否则缓存毫无意义），**变了**时一定重读
    （否则就是上面那个缺陷）。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(3)), source="renderer")

    reader = Canvas(canvas_path)
    reads = _spy_reads(monkeypatch, reader)

    first = await reader.get_canvas()
    assert reads == [canvas_path], "冷加载没读盘"
    assert len(first["nodes"]) == 3

    # ① 文件没动 → 指纹对得上 → 命中缓存，不读盘
    assert await reader.get_canvas() == first
    assert reads == [canvas_path], "文件明明没变，却又读了一次盘"

    # ② 外部改写 → 指纹对不上 → 整体失效重读（大小也变了，两半指纹都不同）
    canvas_path.write_text(json.dumps(_canvas(_nodes(5))), encoding="utf-8")
    third = await reader.get_canvas()

    assert reads == [canvas_path, canvas_path], "指纹对不上却没有重读盘"
    assert len(third["nodes"]) == 5, "读到的是缓存里的过期快照"


async def test_写之后缓存同步成新画布(canvas_path: Path, monkeypatch: pytest.MonkeyPatch):
    """写完之后缓存**与指纹**都要同步成新画布（否则读回来的是写之前的旧状态）。

    Why 判据是"这次读一个字节都不读盘、拿到的却是新内容"：只看内容的话，一个
    "写后不更新缓存、读时靠指纹发现不一致再重读"的实现照样给对内容——但那次重读
    说明缓存被写坏了（每次保存后第一次读都白读一次盘），而它的指纹校验掩盖了这件事。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(3)), source="renderer")
    await service.replace_canvas(canvas=_canvas(_nodes(4)), source="renderer")

    reads = _spy_reads(monkeypatch, service)
    canvas = await service.get_canvas()

    assert reads == [], "写完之后读又去读盘了——缓存/指纹没跟着写更新"
    assert len(canvas["nodes"]) == 4


async def test_文件不存在_不装缓存(canvas_path: Path, monkeypatch: pytest.MonkeyPatch):
    """ENOENT 那条路**直接返回空画布**：它不进缓存。

    Why 可观察：装了缓存之后，同一个实例第二次 `get_canvas` 就不再读盘——而盘上
    此刻仍然什么都没有，任何**别的进程**刚建出来的画布都看不见。这条路每次
    都重新问一次磁盘。
    """
    reader = Canvas(canvas_path)
    reads = _spy_reads(monkeypatch, reader)

    assert (await reader.get_canvas())["nodes"] == []
    assert (await reader.get_canvas())["nodes"] == []

    assert reads == [canvas_path, canvas_path], "空工作区被缓存了"


async def test_文件不存在_不设去重基线_空画布保存真的落盘(canvas_path: Path):
    """ENOENT 那条路**不设去重基线**。

    去重基线的语义是"磁盘上已经就是这份内容"——文件根本不存在时这句话是假的。
    seed 进去的后果不是"多存了一次"而是**这次保存被整个去掉、盘上什么都没有**，
    而调用方拿到的是 `ok=True`：用户以为工程建好了，其实目录里还是空的。
    （随后会建出一份空画布 `{"version":1,"mode":"workflow","nodes":[],"edges":[]}`。）
    """
    service = Canvas(canvas_path)

    result = await service.replace_canvas(canvas=empty_canvas(), source="renderer")

    assert (result.ok, result.superseded, result.skipped) == (True, False, False), (
        "首写被判成『盘上已经就是这份内容』——基线在没有文件时被 seed 了"
    )
    assert canvas_path.exists(), "空工作区保存一张空画布：磁盘上什么都没建"
    assert _persisted(canvas_path) == empty_canvas()


# ── 顺序：写必须在两道闸之后 ────────────────────────────────────


async def test_结构非法_权威文件不被创建_候选进隔离区(canvas_path: Path, tmp_path: Path):
    """被拒的候选绝不许碰到盘——包括"盘上本来什么都没有"时也不许创建。

    只断言"抛了错"是不够的：把写提到闸之前，终态可能被后续保存掩盖过去。
    这里的判据是**文件在拒绝之后仍然不存在**。
    """
    service = Canvas(canvas_path)
    duplicated = _canvas([_nodes(1)[0], _nodes(1)[0]])

    with pytest.raises(CanvasInvalidSaveRejectedError):
        await service.replace_canvas(canvas=duplicated, source="renderer")

    assert not canvas_path.exists()
    quarantined = _quarantine_files(tmp_path)
    assert len(quarantined) == 1
    payload = json.loads(quarantined[0].read_text(encoding="utf-8"))
    assert [node["id"] for node in payload["nodes"]] == ["n0", "n0"]
    assert _backup_files(tmp_path) == []


async def test_被拒之后同一实例还能继续写(canvas_path: Path):
    """拒绝路径必须把锁放掉——漏了释放，唯一的写者就永久死锁，而"拒绝会抛错"照样绿。

    Why **整段**序列（含第一次成功保存）都放进 `wait_for`：锁泄漏的表现不是报错，是
    **永远等下去**。只在尾巴上加超时是不够的——泄漏一旦发生在临界区里的任何一个 `raise`
    上，后面每一次取锁都会挂住，而挂住的套件不会变红，只会卡死。定时把它变成可读的失败。

    Why 两道闸各拒一次：两个 `raise` 点都在临界区里，只测其中一个的话，另一个的释放
    仍然是没人看守的。拒完再成功写一次，才算证明锁回到了可用状态。
    """

    async def scenario() -> ReplaceCanvasResult:
        service = Canvas(canvas_path)
        await service.replace_canvas(canvas=_canvas(_nodes(50)), source="renderer")

        with pytest.raises(CanvasInvalidSaveRejectedError):
            await service.replace_canvas(
                canvas=_canvas([_nodes(1)[0], _nodes(1)[0]]), source="renderer"
            )
        with pytest.raises(CanvasDestructiveSaveRejectedError):
            await service.replace_canvas(canvas=_canvas(_nodes(20)), source="renderer")

        return await service.replace_canvas(
            canvas=_canvas(_nodes(50) + [_node(50)]), source="renderer"
        )

    result = await asyncio.wait_for(scenario(), timeout=5.0)

    assert result.ok is True
    assert len(_persisted(canvas_path)["nodes"]) == 51


async def test_第一道闸先于第二道闸(canvas_path: Path):
    """两闸都会拒时报结构错——报错类型决定客户端往哪个方向修。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(50)), source="renderer")

    # 既删了 30 个节点（第二道闸要拒），又有重复 id（第一道闸要拒）
    incoming = _canvas([_nodes(20)[0]] + _nodes(20))
    assert len(incoming["nodes"]) == 21

    with pytest.raises(CanvasInvalidSaveRejectedError):
        await service.replace_canvas(canvas=incoming, source="renderer")


async def test_50_到_20_被拒_隔离区留的是候选而不是权威(canvas_path: Path, tmp_path: Path):
    """两个目录语义相反，而且「文件存在」证明不了「内容是哪一份」。

    隔离区装**被拒的候选**（取证），恢复点装**被替换前的好状态**。装反比没有更坏：
    一份装错内容的"恢复点"在恢复的人眼里就是一份合法的旧状态。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(50)), source="renderer")

    with pytest.raises(CanvasDestructiveSaveRejectedError):
        await service.replace_canvas(canvas=_canvas(_nodes(20)), source="renderer")

    quarantined = _quarantine_files(tmp_path)
    assert len(quarantined) == 1
    payload = json.loads(quarantined[0].read_text(encoding="utf-8"))
    assert len(payload["nodes"]) == 20  # 候选
    assert len(_persisted(canvas_path)["nodes"]) == 50  # 权威
    # 名字里两个数都要对：入站 20、权威 50
    assert "nodes20from50" in quarantined[0].name
    # 拒绝不产生恢复点——恢复点是"即将覆盖时"才留的东西
    assert _backup_files(tmp_path) == []


# ── 顺序：合并 → 两道闸 → 备份 → 写 ─────────────────────────────


def _n0(data: dict) -> dict:
    return {
        "id": "n0",
        "type": "image",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "data": data,
    }


async def test_服务端拥有字段_渲染端既不能回滚也不能新造_内部写者才是作者(canvas_path: Path):
    """第 4 步：服务端拥有字段的权威在磁盘；**渲染端不是它们的作者**。

    修复轮 3 订正两处：

    1. 原来这条走的是"磁盘已经写过 n0、入站改它"的路径，而且**第一次保存就带
       `generationAttemptId`**。服务端拥有字段的认主以磁盘为准：磁盘上
       没有这个节点时，这些键会被**整个从入站删掉**——渲染端第一次就带服务端字段这件事
       本来就该被剥掉（那些字段由 gateway 自己的内部写入产生）。
    2. 原来 sanitize 对**所有来源**都跑。清洗（`sanitize_server_owner_data`，
       `canvas/shrink_guard.py`）只挂在渲染端路径上；内部写者走落盘路径，
       **不经过它**——因为它们正是这些字段的作者，对它们做"以磁盘为准"的合并等于
       把服务端刚写的值回滚成磁盘旧值。
    """
    service = Canvas(canvas_path)

    # ① 渲染端第一次保存就带服务端字段 —— 磁盘上没有这个节点 → 认不出来 → 全剥。
    await service.replace_canvas(canvas=_canvas([_n0({"generationAttemptId": "x", "keep": 1})]),
                                 source="renderer")
    assert _persisted(canvas_path)["nodes"][0]["data"] == {"keep": 1}

    # ② 内部写者（这些字段的作者）不经过 sanitize，能把自己的字段写下去。
    await service.replace_canvas(canvas=_canvas([_n0({"generationAttemptId": "attempt-1", "keep": 1})]),
                                 source="internal")
    assert _persisted(canvas_path)["nodes"][0]["data"] == {
        "generationAttemptId": "attempt-1",
        "keep": 1,
    }

    # ③ 渲染端的旧快照既回滚不了它，也新造不出别的服务端字段。
    await service.replace_canvas(canvas=_canvas([_n0({"refundStatus": "refunded", "keep": 1})]),
                                 source="renderer")
    data = _persisted(canvas_path)["nodes"][0]["data"]
    assert data == {"generationAttemptId": "attempt-1", "keep": 1}
    assert "refundStatus" not in data


async def test_已确认大删_恢复点里是替换前的字节(canvas_path: Path, tmp_path: Path):
    """第 7 步必须在写之前：恢复点装的是**被替换的那一份**。

    顺序颠倒（先写再生备份）时"备份文件存在"依然成立——只有按字节比对能发现
    里面装的是新内容，也就是一个没有退路的恢复点。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(50)), source="renderer")
    authority = canvas_path.read_bytes()

    removed = [n["id"] for n in _nodes(50)[20:]]
    await service.replace_canvas(
        canvas=_canvas(_nodes(20)),
        source="renderer",
        deletion_intent=_big_delete_intent(removed),
    )

    backups = _backup_files(tmp_path)
    assert len(backups) == 1
    assert backups[0].read_bytes() == authority
    assert canvas_path.read_bytes() != authority


async def test_备份失败则中止保存_文件与缓存都还是旧的(
    canvas_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """备份写不出来就**中止保存**——拿到新画布却丢掉退路，是拿两样换一样。

    把失败吞掉（记条日志继续写）会让这条用例红：文件变成 20 个节点、读回来也是 20。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(50)), source="renderer")
    authority = canvas_path.read_bytes()

    def broken_backup(self: CanvasBackupStore, target: Path, suffix: str) -> str:
        raise OSError("backup volume is full")

    monkeypatch.setattr(CanvasBackupStore, "create_safety_backup", broken_backup)

    removed = [n["id"] for n in _nodes(50)[20:]]
    with pytest.raises(OSError):
        await service.replace_canvas(
            canvas=_canvas(_nodes(20)),
            source="renderer",
            deletion_intent=_big_delete_intent(removed),
        )

    assert canvas_path.read_bytes() == authority
    assert len((await service.get_canvas())["nodes"]) == 50
    assert _backup_files(tmp_path) == []


async def test_内部写者_带_systemMutationIntent_大删放行(canvas_path: Path, tmp_path: Path):
    """source 与 systemMutationIntent 必须真的传进第二道闸（不传则内部写者被拒）。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(50)), source="renderer")

    removed = [n["id"] for n in _nodes(50)[20:]]
    result = await service.replace_canvas(
        canvas=_canvas(_nodes(20)),
        source="internal",
        system_mutation_intent={
            "operationId": "sys-1",
            "reason": "explicit-node-delete",
            "removedNodeIds": removed,
            "allowHighBlast": True,
        },
    )
    assert result.ok is True
    assert len(_backup_files(tmp_path)) == 1


async def test_内部写者_缺_systemMutationIntent_大删被拒(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(50)), source="renderer")

    with pytest.raises(CanvasDestructiveSaveRejectedError):
        await service.replace_canvas(canvas=_canvas(_nodes(20)), source="internal")


async def test_落盘走持久化层_只剥仍有权威存储的投影字段(canvas_path: Path):
    """第 8 步是"耐久落盘"而不是"把对象 dump 出去"：投影字段由 prune 剥掉。

    ★ P-283/P-286（2026-10-26）之后判据分叉：
    - `prompt` **不进资产行、也没有回填**（本版无资产库 meta 层）⇒ 剪了就是用户丢数据，
      所以它必须原样落盘；
    - `width` 仍属资产投影（资产行 metadata 是尺寸权威，`cold_load` 的
      `sweep_node_sizes_on_load` 回读校正 `node.size`）⇒ 照旧剥。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(
        canvas=_canvas(
            [
                {
                    "id": "n0",
                    "type": "image",
                    "assetId": "a-0",
                    "positions": {"freeform": {"x": 0.0, "y": 0.0}},
                    "data": {"prompt": "a cat", "width": 1024, "kept": "yes"},
                }
            ]
        ),
        source="renderer",
    )

    data = _persisted(canvas_path)["nodes"][0]["data"]
    assert data["prompt"] == "a cat"
    assert "width" not in data
    assert data["kept"] == "yes"


async def test_内容未变_判为未变且不通知(canvas_path: Path):
    """去重靠持久化层，服务负责把它如实报出来（skipped）且不当成一次新的落盘。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(3)), source="renderer")

    calls: list[int] = []
    service.on_persisted(lambda: calls.append(1))

    result = await service.replace_canvas(canvas=_canvas(_nodes(3)), source="renderer")

    assert (result.ok, result.superseded, result.skipped) == (True, False, True)
    assert calls == []


async def test_持久化回调发生在落盘之后(canvas_path: Path):
    """回调的语义是"内容已经在盘上了"——在写之前触发等于通知一个还没发生的持久化。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(3)), source="renderer")

    seen: list[int] = []
    service.on_persisted(lambda: seen.append(len(_persisted(canvas_path)["nodes"])))

    await service.replace_canvas(canvas=_canvas(_nodes(4)), source="renderer")
    assert seen == [4]


# ── 顺序：fence 准入在读盘之前 ──────────────────────────────────


async def test_被_superseded_的保存不读盘(canvas_path: Path, monkeypatch: pytest.MonkeyPatch):
    """fence 准入是"过期快照到此为止"，所以它必须排在读盘之前。

    Why 判据是"读盘有没有被调用"：把准入挪到冷加载之后，结果**照样**是 superseded、
    盘也照样一个字没动——唯一的区别是它先去读了一次盘。而读盘失败属于"拒绝 fallback"
    的那一类，于是本该被安静忽略的过期请求会变成一次报错。

    Why 手工把序号推到 100：这条路径需要"缓存是冷的、序号已用过"的实例，而任何一次
    真实保存都会同时把缓存加热（第一次实现就是踩了这个坑——桩根本没被碰到）。
    用公开的 `CanvasWriterFenceState` 推进序号，构造的是"客户端重发同一个 revision"
    这个真实场景。

    Why 末尾要反证一次：不证明"桩真的会被调用"，上面那句断言在桩失效时同样是绿的。
    """
    service = Canvas(canvas_path)
    service._fence.admit(100)

    def must_not_read(path: Path) -> bytes | None:
        raise AssertionError("被 superseded 的保存不该读盘")

    monkeypatch.setattr(service, "_read_bytes", must_not_read)

    result = await service.replace_canvas(
        canvas=_canvas(_nodes(3)), source="renderer", revision=100
    )

    assert (result.ok, result.superseded, result.skipped) == (True, True, True)
    assert not canvas_path.exists()

    # 反证：同一个桩打在冷的服务上一定会被触发（否则上面只是"桩没生效"）
    fresh = Canvas(canvas_path)
    monkeypatch.setattr(fresh, "_read_bytes", must_not_read)
    with pytest.raises(AssertionError):
        await fresh.get_canvas()


async def test_读取失败时_replace_canvas_也拒绝_fallback(canvas_path: Path):
    """写路径上的读盘失败同样不许退化成空画布——那正是"覆盖既有数据"的入口。"""
    canvas_path.mkdir()

    with pytest.raises(OSError):
        await Canvas(canvas_path).replace_canvas(
            canvas=_canvas(_nodes(3)), source="renderer"
        )

    assert list(canvas_path.iterdir()) == []


def test_fence_缺_revision_一律放行_且不吃掉后续序号():
    fence = CanvasWriterFenceState()
    assert fence.admit(None).superseded is False
    fence.mark_persisted(None)
    assert fence.admit(None).superseded is False
    assert fence.admit(1).superseded is False


# ── 并发：锁真的在串行化 ────────────────────────────────────────


async def test_并发写被串行化_两段临界区不重叠(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """判据是**两段临界区时间上不重叠**，而且临界区必须**从锁内的第一步（fence 准入）开始**。

    Why 只量落盘是不够的：那只能证明"锁包住了写"。一个把锁缩到只包 `persistence.write`
    的实现会全绿——而闸二的举证与爆炸半径判定、以及合并用的 disk 基线，就都在**锁外**
    拿一个可能已被并发保存替换掉的 disk 算出来了：这次保存被准许的是它已经不再修改的那个
    状态。**本模块自己那条"取锁等待 >1s 记警告"的红线恰好会诱导这种重构**（"缩短持锁
    时间"听起来总是好事）。

    Why 锁内**每一步**都量：伤害话有两半（闸二的判定 + 合并的基线），而且最容易被人挪出
    锁外的恰恰是"看起来不要紧"的那几步——读盘（"不过是读个文件"）、合并（"改几个字段"）、
    甚至 fence 准入（"拿它挡掉过期保存，何必先取锁"）。fence / 读盘 / 合并 / 闸 各记一个
    入口时刻，任何一处被挪到锁外都能从**最早被破坏的那一点**上看出来。

    Why 四处各自承重、而不是"量最早那一处就够了"：fence 是锁内的第一步，所以"锁从后面
    某个位置才开始"这一类窄化总是先撞在它身上（实测五种边界都是这样）——但那只在
    **fence 仍是第一步**时成立。把读盘提到 fence 前面（或"取锁→放锁→再取锁"的重排）时，
    fence 还在锁内、读盘已经在锁外，那时只有读盘那一条会红（实测）。所以四点都留。

    每一条都是 **happens-after 关系**（第二次根本进不来，直到第一次释放锁），不是两个
    独立时钟比大小，所以不会 flake。

    Why 同步 sleep：`sanitize_server_owner_data` 与 `validate_canvas_file` 都是在协程里
    **直接**调的（不走 to_thread），它们睡的时候事件循环是停的；随后落盘走 to_thread，
    事件循环重新空出来——于是窄化锁时，第二次保存的入口正好落进第一次保存的窗口里。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_nodes(20)), source="renderer")

    fence_entries: list[float] = []
    read_entries: list[float] = []
    merge_entries: list[float] = []
    gates_entries: list[float] = []
    write_intervals: list[tuple[float, float]] = []

    real_admit = CanvasWriterFenceState.admit
    # Why 打在 `_load_canvas_unlocked` 上而不是公开的 `get_canvas` 上（Task 8 改）：
    # 写路径在锁内直接调不取锁的那一份（`get_canvas` 自己也取锁，锁不可重入），
    # 所以只有前者出现在这次保存的临界区里。量的是**同一个步骤**（读盘）。
    real_get_canvas = service._load_canvas_unlocked
    real_merge = service_module.sanitize_server_owner_data
    real_validate = service_module.validate_canvas_file

    def slow_admit(
        fence: CanvasWriterFenceState, revision: int | None
    ) -> CanvasWriterFenceState.Admission:
        fence_entries.append(time.monotonic())
        return real_admit(fence, revision)

    async def slow_read() -> CanvasFile:
        read_entries.append(time.monotonic())
        return await real_get_canvas()

    def slow_merge(incoming: CanvasFile, disk: CanvasFile) -> CanvasFile:
        merge_entries.append(time.monotonic())
        time.sleep(0.05)
        return real_merge(incoming, disk)

    def slow_gates(
        incoming: CanvasFile, previous: CanvasFile | None = None
    ) -> list[ValidationIssue]:
        gates_entries.append(time.monotonic())
        time.sleep(0.05)
        return real_validate(incoming, previous)

    def slow_write(
        self: CanvasPersistence, target: Path, canvas: CanvasFile, *, source: str | None = None
    ) -> PersistResult:
        start = time.monotonic()
        time.sleep(0.1)
        write_intervals.append((start, time.monotonic()))
        return PersistResult(skipped=False, hash=str(len(canvas["nodes"])))

    monkeypatch.setattr(CanvasWriterFenceState, "admit", slow_admit)
    monkeypatch.setattr(service, "_load_canvas_unlocked", slow_read)
    monkeypatch.setattr(service_module, "sanitize_server_owner_data", slow_merge)
    monkeypatch.setattr(service_module, "validate_canvas_file", slow_gates)
    monkeypatch.setattr(CanvasPersistence, "write", slow_write)

    shifted = _nodes(21)
    shifted[0] = {**shifted[0], "positions": {"freeform": {"x": 99.0, "y": 0.0}}}
    await asyncio.gather(
        service.replace_canvas(canvas=_canvas(_nodes(21)), source="renderer"),
        service.replace_canvas(canvas=_canvas(shifted), source="renderer"),
    )

    assert len(write_intervals) == 2
    second_write_start, _second_write_exit = write_intervals[1]
    first_write_exit = write_intervals[0][1]

    assert second_write_start >= first_write_exit, "两段落盘重叠了——锁没有生效"

    for step, entries in (
        ("fence 准入", fence_entries),
        ("读盘", read_entries),
        ("服务端保留式合并", merge_entries),
        ("第一道闸", gates_entries),
    ):
        assert len(entries) == 2, f"{step} 应当被记录两次"
        first_entry, second_entry = entries
        assert second_entry >= first_write_exit, (
            f"第二次保存的{step}落进了第一次保存的 [入口, 落盘出口] 窗口里——"
            f"临界区没有从锁内的第一步开始串行"
            f"（第一次{step} {first_entry:.3f} → 落盘出口 {first_write_exit:.3f}，"
            f"第二次{step} {second_entry:.3f}）"
        )


async def test_落盘不阻塞事件循环(canvas_path: Path, monkeypatch: pytest.MonkeyPatch):
    """同步 IO 必须走 asyncio.to_thread。

    Why 用"循环是否还在推进"当判据：直接调用阻塞 IO 时，事件循环在整个 IO 期间停摆，
    但对调用方来说这次保存照样成功——只有旁观者（另一个协程）能看见区别。
    """
    ticks = 0

    def blocking_write(
        self: CanvasPersistence, target: Path, canvas: CanvasFile, *, source: str | None = None
    ) -> PersistResult:
        time.sleep(0.2)
        return PersistResult(skipped=False, hash="stub")

    monkeypatch.setattr(CanvasPersistence, "write", blocking_write)

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    ticker_task = asyncio.create_task(ticker())
    try:
        await Canvas(canvas_path).replace_canvas(
            canvas=_canvas(_nodes(3)), source="renderer"
        )
    finally:
        ticker_task.cancel()

    assert ticks >= 3, "落盘期间事件循环停摆了——同步 IO 没有走 to_thread"


# ── 读侧默认（指针 c）───────────────────────────────────────────


def test_读侧默认_缺_type_或_null_补_derivation_空串不补():
    """缺键或 null 才补 `derivation`——这是 **nullish** 语义。

    `== ""` 两个方向都错——既不补缺键，又会改掉空串。两条都要钉。
    """
    canvas = _canvas_with_edges(
        [],
        [
            {"id": "e0", "source": "n0", "target": "n1"},
            {"id": "e1", "source": "n1", "target": "n2", "type": None},
            {"id": "e2", "source": "n2", "target": "n3", "type": ""},
            {"id": "e3", "source": "n3", "target": "n4", "type": "legacy"},
        ],
    )
    apply_read_defaults(canvas)
    assert [edge.get("type") for edge in canvas["edges"]] == [
        "derivation",
        "derivation",
        "",
        "legacy",
    ]


def test_读侧默认_对坏形状不抛异常():
    """读侧归一化是全函数：坏形状由冷加载的容器闸 / 第一道闸去拒，不在这里抛。"""
    for broken in ([], "oops", {"version": 1}, {"edges": {}}, {"edges": ["oops"]}, {"edges": None}):
        assert apply_read_defaults(broken) == broken


async def test_读侧默认_缓存与冷加载同形_且不写进文件(canvas_path: Path):
    """读侧默认是**读**的行为：它不能落到盘上，缓存命中也必须和冷加载同形。

    **修复轮 5 订正**：原来这条靠"写一份 `type` 缺键的边"造场景，而边的
    `type` 字段在写侧是**必填**的——那份保存本来就该 409。读侧默认存在的理由很直接：
    读侧默认按 derivation 推导——说明**历史上存在无 type 的边**。
    所以场景改成在磁盘上直接造一份这样的历史文件，再读它。

    **接线订正**：节点必须带 assetId——冷加载链对"asset-backed 却缺 assetId"的节点
    会做 id 迁移（`node_needs_migration`，`canvas/cold_load.py`），迁移触发写盘回写，
    而这份历史画布的无 type 边会撞上写路径同样必填的 `type` 校验——这份画布走 GET
    同样会失败。用 asset-backed 节点避开迁移角，钉的才是"读侧默认"这件事本身。
    """
    asset_backed_nodes = [
        {**_node(index), "assetId": f"asset-{index}"} for index in range(3)
    ]
    legacy = {**_canvas_with_edges(asset_backed_nodes, [_edge("e0", "n0", "n1")])}
    assert "type" not in legacy["edges"][0]
    canvas_path.write_text(json.dumps(legacy), encoding="utf-8")

    service = Canvas(canvas_path)
    cold = await service.get_canvas()
    assert cold["edges"][0]["type"] == "derivation"

    # 缓存命中（同一个实例再读一次）与冷加载同形——同一份磁盘状态不该有两种形状。
    cached = await service.get_canvas()
    assert cached == cold

    # 而且读不改盘：磁盘上那条边仍然没有 type。
    assert "type" not in json.loads(canvas_path.read_text(encoding="utf-8"))["edges"][0]


# ── 防御性读取（指针 a）─────────────────────────────────────────


async def test_磁盘画布读不出形状_拒绝而不是崩(
    canvas_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """第二道闸的容器闸判定"磁盘读不出来"时，服务不许再用 `disk["nodes"]` 去读它。

    Why 这条要单独钉：那道闸返回的是**一次干净的拒绝**（reason 借的是
    missing_deletion_evidence），服务若在拼错误/取证时对同一个坏对象取键，
    干净的 409 就变成 500——第一道闸与隔离区各为同一件事补过一次。

    经文件走不到这里（冷加载的容器闸先把坏文件变成空画布），所以直接把坏形状放进
    缓存：钉的是**接线**——闸说不出来时，服务仍给出它承诺的那个结果。

    ⚠️ 修复轮 1 加了指纹校验之后，注入时必须**同时**把它绕开：那份手造的坏形状与
    磁盘指纹对不上（这里的路径下压根没有文件），会被校验当场丢掉。绕开是显式的，
    因为这条用例测的本来就不是"缓存该不该信"，而是"信了之后下游怎么走"。
    """
    service = Canvas(canvas_path)
    monkeypatch.setattr(service, "_drop_cache_if_disk_changed", _no_cache_check)
    monkeypatch.setattr(service, "_cached", [])

    with pytest.raises(CanvasInvalidSaveRejectedError) as error:
        await service.replace_canvas(canvas=_canvas(_nodes(3)), source="renderer")

    assert [issue.code for issue in error.value.issues] == ["invalid-canvas-shape"]
    assert not canvas_path.exists()
    quarantined = _quarantine_files(tmp_path)
    assert len(quarantined) == 1
    # 权威侧节点数读不出来 → 名字里写 unknown，不写 0（0 是一个真实状态）
    assert "fromunknown" in quarantined[0].name


# ── 性能红线：两个常量各自的消费者 ──────────────────────────────


async def test_取锁等待超过红线记一条警告(caplog: pytest.LogCaptureFixture):
    mutex = AsyncMutex()
    entered = asyncio.Event()

    async def holder() -> None:
        async with mutex.acquire():
            entered.set()
            await asyncio.sleep(0.05)

    async def waiter() -> None:
        await entered.wait()
        async with mutex.acquire(slow_warn_ms=0):
            pass

    with caplog.at_level(logging.WARNING, logger=service_module.logger.name):
        await asyncio.gather(holder(), waiter())

    assert any("lock wait" in record.getMessage() for record in caplog.records)


async def test_保存耗时超过红线记一条警告(
    canvas_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    """把模块里的阈值改成 0，警告就该出现——这证明比较用的是**导入的常量**而不是字面量。"""
    monkeypatch.setattr(service_module, "SLOW_SAVE_WARN_MS", 0)
    # Why 假时钟：Windows 的 3.12 `time.monotonic()` 分辨率 15.625ms，保存常在同一
    # 刻度内结束，elapsed=0 会让 `> 0` 不成立而假红。每次调用推进 1 秒，保证耗时
    # 确定大于阈值；断言仍钉“导入的常量被消费”，不依赖机器速度。
    clock = [0.0]

    def _tick() -> float:
        clock[0] += 1.0
        return clock[0]

    monkeypatch.setattr(service_module.time, "monotonic", _tick)

    with caplog.at_level(logging.WARNING, logger=service_module.logger.name):
        await Canvas(canvas_path).replace_canvas(
            canvas=_canvas(_nodes(3)), source="renderer"
        )

    assert any("canvas save took" in record.getMessage() for record in caplog.records)


def test_两条红线取自常量模块_不就地重声明():
    """接线钉子：就地写 1000 / 3000 会让"常量唯一定义处"这句注释变成假话。"""
    assert service_module.SLOW_LOCK_WAIT_WARN_MS is SLOW_LOCK_WAIT_WARN_MS
    assert service_module.SLOW_SAVE_WARN_MS is SLOW_SAVE_WARN_MS
    default = inspect.signature(AsyncMutex.acquire).parameters["slow_warn_ms"].default
    assert default is SLOW_LOCK_WAIT_WARN_MS


# ── 并发读（Task 8 定：HTTP 边界让"并发 GET"成为现实）────────────


async def test_读与写串行_过期快照不会装成缓存与去重基线(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """跨越一次保存的读，不许把**过期快照**装成缓存与去重基线。

    Why 这个决定归 Task 8：读本身在 `asyncio.to_thread(read_bytes)` 处让出事件循环，
    一次并发保存可以趁这段时间完成落盘并更新缓存；读恢复后会把**它读到的旧字节**
    装成缓存（此后 GET 一直返回旧内容，而盘上是新内容），并用旧内容当持久化去重
    基线（"与磁盘相同"的那次保存反被去重掉）。并发 GET 是本任务的 HTTP 边界才
    出现的，所以决定在那里下、钉子在这儿。

    判据三条，任一条红都说明读没有被串行化：
      ① 读还在进行时，保存**不许**跑完（取锁）；
      ② 交错结束后缓存里是**新**画布；
      ③ 交错结束后"与磁盘相同"的保存被判为 skipped（去重基线没被旧内容顶掉）。

    Why 用线程事件构造交错而不是 sleep：事件是确定的 happens-before（读一定停在保存
    之前），sleep 只能"大概"重叠。被 gated 的读返回的是**保存前抓下来的字节**
    ——真实的危害正是"字节读得早、协程恢复得晚"：读者看到的版本由**字节**决定，而不是
    由它恢复的时间决定。

    **接线订正**：节点必须带 assetId（见 test_读侧默认 的同一条 Why）——冷加载链对
    asset-backed 却缺 assetId 的节点做 id 迁移并写盘回写，会让"过期快照 vs 迁移后
    磁盘"在第二道闸上表现为一次干净拒绝（既定行为），钉的就不是"串行"这件事了。
    """

    def _asset_backed(count: int) -> CanvasFile:
        return _canvas(
            [{**_node(index), "assetId": f"asset-{index}"} for index in range(count)]
        )

    canvas_path.write_text(json.dumps(_asset_backed(3)), encoding="utf-8")

    service = Canvas(canvas_path)  # 冷缓存、冷基线
    stale_bytes = canvas_path.read_bytes()
    read_started = threading.Event()
    release_read = threading.Event()
    real_read = Canvas._read_bytes
    read_calls = 0

    def gated_read(path: Path) -> bytes | None:
        nonlocal read_calls
        read_calls += 1
        if read_calls == 1:
            read_started.set()
            release_read.wait(timeout=5)
            return stale_bytes
        return real_read(path)

    monkeypatch.setattr(service, "_read_bytes", gated_read)

    read_task = asyncio.create_task(service.get_canvas())
    assert await asyncio.to_thread(read_started.wait, 5), "读没有开始"
    save_task = asyncio.create_task(
        service.replace_canvas(canvas=_asset_backed(9), source="renderer")
    )
    try:
        done, _pending = await asyncio.wait({save_task}, timeout=0.5)
        save_finished_while_reading = bool(done)
    finally:
        release_read.set()
        await asyncio.wait_for(read_task, timeout=5)
        await asyncio.wait_for(save_task, timeout=5)

    assert save_finished_while_reading is False, "读还在进行时保存就跑完了——读没有被串行化"

    cached = await service.get_canvas()
    assert [node["id"] for node in cached["nodes"]] == [f"n{i}" for i in range(9)], (
        "缓存里是过期快照——并发读把旧画布装回了缓存"
    )

    unchanged = await service.replace_canvas(
        canvas=_asset_backed(9), source="renderer"
    )
    assert (unchanged.superseded, unchanged.skipped) == (False, True), (
        "去重基线被旧内容顶掉了——与磁盘相同的保存被判成了变了"
    )


# ── 拆子图：服务方法（T4）────────────────────────────────────────
#
# 拆的六步：认主图与组 → 认目标 → 逐个拆 → 补参考边 → 落盘 → 回名单。
# 落盘那一步走内部非破坏性写入，而它的**全部语义**就是"这次内部写入不带
# `systemMutationIntent`"——所以这里钉的是"走 internal、且不带 intent"，
# 不是"实现了一整套写入分级"。
#
# 广播（`canvas:updated`）与 `markServerDetach` 在本仓库都没有落点：
# 本仓库没有事件总线与渲染端，两者都不接。

MAIN_NODE_ID = "main"
SPLIT_NODE_ID = "sub1"
GROUP_ID = "asset-g1"
REFERENCE_SOURCE_ID = "src"
# 拆出来的第一张落点：主图 x + (index + 1) × (这一张的宽 + 24)。见 `split_absolute_position`。
FIRST_DETACHED_X = 0 + 1 * (100 + 24)


def _split_source_canvas() -> CanvasFile:
    """一张最小的多图组画布：主图 + 一个带参考 id 的槽位成员 + 参考来源节点。

    Why 成员带 `size` 与 `referenceImageIds` 两样：前者定落点（无它要走兜底落位），
    后者定"拆完该多一条边"——那正是本任务判据里"补出来的边没有丢"的那条边。
    """
    return {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            {
                "id": MAIN_NODE_ID,
                "type": "image",
                "groupId": GROUP_ID,
                "positions": {"freeform": {"x": 0, "y": 0}},
            },
            {
                "id": SPLIT_NODE_ID,
                "type": "image",
                "groupId": GROUP_ID,
                "round": 1,
                "size": {"width": 100, "height": 80},
                "positions": {},
                "data": {"referenceImageIds": [REFERENCE_SOURCE_ID]},
            },
            {
                "id": REFERENCE_SOURCE_ID,
                "type": "image",
                "positions": {"freeform": {"x": 0, "y": 500}},
            },
        ],
        "edges": [],
    }


async def _service_with_split_source(canvas_path: Path) -> Canvas:
    """建一个服务实例，并把多图组画布先落一盘（拆的输入必须是磁盘上的那份）。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_split_source_canvas(), source="renderer")
    return service


def _spy_replace_canvas(
    monkeypatch: pytest.MonkeyPatch, service: Canvas
) -> list[dict]:
    """记账版 `replace_canvas`；返回每次调用的入参表。"""
    calls: list[dict] = []
    real_replace = service.replace_canvas

    async def spy(**kwargs: object) -> ReplaceCanvasResult:
        calls.append(kwargs)
        return await real_replace(**kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(service, "replace_canvas", spy)
    return calls


async def test_拆子图_落盘并回拆出来的名单(canvas_path: Path):
    service = await _service_with_split_source(canvas_path)

    result = await service.split_sub_images(MAIN_NODE_ID, [SPLIT_NODE_ID])

    # 返回 `{splitNodeIds, removed}`——多一个字段都是合约差异。
    assert result == {"splitNodeIds": [SPLIT_NODE_ID], "removed": 1}
    detached = next(
        node for node in _persisted(canvas_path)["nodes"] if node["id"] == SPLIT_NODE_ID
    )
    assert "groupId" not in detached, "拆出来的节点还留在组里"
    assert "round" not in detached, "拆出来的节点还留着轮次"
    assert detached["meta"] == {"hidden": False}, "隐藏位必须是显式置假，不是删键"
    assert detached["positions"] == {"freeform": {"x": FIRST_DETACHED_X, "y": 0}}


async def test_拆子图_补出来的参考边进了画布文件(canvas_path: Path):
    """本任务的判据：**拆出来的边没有丢**。

    Why 这条必须在服务层钉：补出来的边只活在那个循环的局部变量里，
    最后一并进 `replace_canvas` 的那份画布——中间任何一处漏掉，画布上就少一条血缘，
    而节点本身看起来一切正常。
    """
    service = await _service_with_split_source(canvas_path)

    await service.split_sub_images(MAIN_NODE_ID, [SPLIT_NODE_ID])

    assert [
        (edge["source"], edge["target"]) for edge in _persisted(canvas_path)["edges"]
    ] == [(REFERENCE_SOURCE_ID, SPLIT_NODE_ID)]


async def test_拆子图_一个都没匹配上时不碰画布(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """早退那条路**不写盘**，返回空名单。

    Why 判据是"`replace_canvas` 一次都没被调用"而不是"文件字节没变"：字节没变
    也可能是"写了一次、被持久化层判为没变而跳过"。两者在排障时指向完全不同的原因。
    """
    service = await _service_with_split_source(canvas_path)
    writes = _spy_replace_canvas(monkeypatch, service)
    before = canvas_path.read_bytes()

    result = await service.split_sub_images(MAIN_NODE_ID, ["画布上没有这个图"])

    assert result == {"splitNodeIds": [], "removed": 0}
    assert writes == [], "没拆出任何东西却还是写了一次盘"
    assert canvas_path.read_bytes() == before


async def test_拆子图_主图不在时同样不写盘(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """`!main` 那条早退。

    Why 单独一条：没有这一步，`members` 会退化成"整张画布上 groupId 都是空"的所有节点，
    一次点击拆掉半张画布——这是**唯一**一条会把画布改坏的早退。
    """
    service = await _service_with_split_source(canvas_path)
    writes = _spy_replace_canvas(monkeypatch, service)

    result = await service.split_sub_images("画布上没有这个节点", [SPLIT_NODE_ID])

    assert result == {"splitNodeIds": [], "removed": 0}
    assert writes == []


async def test_拆子图_走内部写者且不带_systemMutationIntent(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """落盘走的就是内部非破坏性写入那条路。

    Why 钉入参而不是钉结果：那条路的全部语义就是"这次内部写入**不带** `systemMutationIntent`"，
    所以"它不在"这件事在行为上唯一的痕迹就是入参。拆子图不动节点集合，
    两道闸本来就会放行——拿"写成功了"当判据，这条语义拿掉也照样绿。
    """
    service = await _service_with_split_source(canvas_path)
    writes = _spy_replace_canvas(monkeypatch, service)

    await service.split_sub_images(MAIN_NODE_ID, [SPLIT_NODE_ID])

    assert len(writes) == 1
    assert writes[0]["source"] == "internal"
    assert writes[0].get("system_mutation_intent") is None
    assert writes[0].get("deletion_intent") is None


# ── 媒体节点：服务方法 ─────────────────────────────────────────
#
# 服务方法分三层：控制器薄转发 → 查资产 + 类型闸 + 去重 → 建节点。
#
# 落盘不传任何 options——于是 `source` 落到默认的内部写者、
# `systemMutationIntent` 缺席。
#
# 事件总线（`canvas:updated`）在本仓库没有落点：没有广播可接。

MEDIA_ASSET_ID = "asset-media-1"
MEDIA_ASSET_PATH = "media/one.png"


def _media_asset(**overrides: object) -> dict[str, object]:
    asset: dict[str, object] = {
        "id": MEDIA_ASSET_ID,
        "type": "image",
        "name": "一张图",
        "path": MEDIA_ASSET_PATH,
        "metadata": {"width": 1024, "height": 768},
    }
    asset.update(overrides)
    return asset


def _media_deps(**overrides: object) -> MediaNodeDeps:
    return MediaNodeDeps(asset_by_path={MEDIA_ASSET_PATH: _media_asset(**overrides)})


async def _empty_media_service(canvas_path: Path) -> Canvas:
    """空画布 + 空 vault。**空 vault 就是真的 vault 还没落地**（见 `media_node_deps`）。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=empty_canvas(), source="renderer")
    return service


async def test_媒体节点_资产没入过库时拒绝(canvas_path: Path):
    service = await _empty_media_service(canvas_path)

    with pytest.raises(AssetNotTrackedError) as raised:
        await service.create_media_node(MEDIA_ASSET_PATH, deps=MediaNodeDeps())

    assert MEDIA_ASSET_PATH in str(raised.value)


async def test_媒体节点_反斜杠路径归一之后才去查资产(canvas_path: Path):
    """路径归一（`to_posix_relative`）排在按路径查资产（`get_by_path`）**之前**。

    Why 这条必须有：vault 的 `path` 列只存 POSIX，`WHERE path = ?` 是精确匹配
    ——不做这一步，Windows 客户端拖进来的路径会**静默地**匹配不上，
    报出来的却是"这个资产没入过库"（一个指错方向的诊断）。
    """
    service = await _empty_media_service(canvas_path)

    result = await service.create_media_node("media\\one.png", deps=_media_deps())

    assert result["assetId"] == MEDIA_ASSET_ID


async def test_媒体节点_类型不是三种媒体之一时拒绝(canvas_path: Path):
    """资产类型不是 image / video / audio 三者之一时拒绝——**白名单**。"""
    service = await _empty_media_service(canvas_path)

    for bad_type in ("text", "table", "file", "placeholder"):
        with pytest.raises(AssetNotPlaceableError):
            await service.create_media_node(
                MEDIA_ASSET_PATH, deps=_media_deps(type=bad_type)
            )


# ── 资产库接缝：三个 deps 工厂回的是真库 ───────────────────
#
# 上面那些用例喂的是 `_media_deps()` 只手搭的表；这两条问的是**工厂本身**——
# 它此前恒回空包，于是每一条摆放路由都只能 404。判据落在"不传 deps 时也查得到"。


async def test_媒体节点_资产行来自工作区的_vault(canvas_path: Path):
    """`media_node_deps()` 回的是 `<workspace>/vault.json` 里的行。"""
    from canvas.vault import Vault

    workspace = canvas_path.parent
    (workspace / "media").mkdir(parents=True, exist_ok=True)
    target = workspace / "media" / "one.png"
    target.write_bytes(b"\x89PNG\r\n\x1a\n")
    enrolled = Vault(workspace).enroll_asset(str(target))
    assert enrolled.kind == "enrolled"

    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=empty_canvas(), source="renderer")
    # **不传 deps**：走的就是 `media_node_deps()`。
    result = await service.create_media_node(MEDIA_ASSET_PATH)

    assert result["assetId"] == enrolled.record["id"]
    assert result["assetType"] == "image"


async def test_媒体节点的两张表来自同一时刻(canvas_path: Path, monkeypatch: pytest.MonkeyPatch):
    """`media_node_deps()` 的两张表必须是**同一次快照**。

    Why 这条要有：两张表各是一次整表取数。两次取数之间若落进一次写入，
    `asset_by_id` 会有某一行而 `asset_by_path` 没有——按路径查的那条路
    （`media-node` / `file-node`）于是回一个 404「这个资产没入过库」，
    **而资产其实就在库里**。反过来（表里没有、id 表里有）一样是错的。

    ★【2026-09-25 换底改写】打桩点从"第一次整表深拷贝之后立刻写一笔"改到今天这个接缝
    ——两张表由 `AssetRepo.snapshot()` 的**一条 SELECT** 建出来，
    没有"逐张深拷贝"那一步了。
    判据不变：**取表只许取一次**，且取完之后落进来的
    写入**不许**进这份快照。
    """
    service = Canvas(canvas_path)
    vault = service._vault
    vault.create_text_asset("一", "笔记")

    calls: list[int] = []
    repo_class = type(vault._repo)  # noqa: SLF001 — 打桩点就是这一层
    real_snapshot = repo_class.snapshot

    def snapshot_then_write(repo_self: Any) -> Any:
        calls.append(1)
        result = real_snapshot(repo_self)
        if len(calls) == 1:
            # 同一份 vault：写入落在"取表之后"才有意义（换个实例写的是另一个库连接，
            # 但这份快照早就定死了）。
            vault.create_text_asset("二", "第二篇")
        return result

    monkeypatch.setattr(repo_class, "snapshot", snapshot_then_write)
    deps = service.media_node_deps()

    assert calls == [1], "两张表必须**一次**取回来（零冗余：一条 SELECT 建两视图）"
    assert set(deps.asset_by_id) == {row["id"] for row in deps.asset_by_path.values()}
    # 取表之后写进去的那一行**不许**出现在这份快照里（它是"那一刻"的视图）。
    assert "第二篇.md" not in deps.asset_by_path
    assert "笔记.md" in deps.asset_by_path


async def test_媒体节点_库里的缺失资产仍然回_404(canvas_path: Path):
    """空库是**正常状态**，不是缺陷：查不到的行就抛 NotFound。

    这一条钉住换实现时最容易走偏的方向——把"库里没有这一行"做成了异常之外的东西
    （空行、占位资产）。
    """
    service = await _empty_media_service(canvas_path)

    with pytest.raises(AssetNotTrackedError):
        await service.create_media_node(MEDIA_ASSET_PATH)


async def test_节点详情_资产行来自工作区的_vault(canvas_path: Path):
    """`detail_deps()` 回的是同一个库。"""
    from canvas.read_surface import get_node_details
    from canvas.vault import Vault

    workspace = canvas_path.parent
    vault = Vault(workspace)
    asset = vault.create_text_asset("正文", "笔记", metadata={"prompt": "写点什么"})

    service = Canvas(canvas_path)
    canvas = {
        "version": 1,
        "mode": "workflow",
        "nodes": [{"id": "n1", "type": "text", "assetId": asset["id"], "data": {}}],
        "edges": [],
    }
    detail = get_node_details(canvas, ["n1"], deps=service.detail_deps())["nodes"][0]

    assert detail["name"] == "笔记.md"
    assert detail["prompt"] == "写点什么"
    assert detail["textContent"] == "正文"


async def test_媒体节点_锚点路径明确报错(canvas_path: Path):
    service = await _empty_media_service(canvas_path)

    with pytest.raises(ProjectAssetAnchorUnavailableError):
        await service.create_media_node(".stardust/project-assets/a.png", deps=_media_deps())


async def test_媒体节点_返回形状只有四个键(canvas_path: Path):
    """返回形状只有四个键 `{nodeId, assetId, assetType, reused}`
    ——多一个键都是合约差异。"""
    service = await _empty_media_service(canvas_path)

    result = await service.create_media_node(MEDIA_ASSET_PATH, deps=_media_deps())

    assert set(result) == {"nodeId", "assetId", "assetType", "reused"}
    assert result["assetId"] == MEDIA_ASSET_ID
    assert result["assetType"] == "image"
    assert result["reused"] is False


async def test_媒体节点_新节点进了画布文件(canvas_path: Path):
    service = await _empty_media_service(canvas_path)

    result = await service.create_media_node(MEDIA_ASSET_PATH, deps=_media_deps())

    nodes = _persisted(canvas_path)["nodes"]
    assert [node["id"] for node in nodes] == [result["nodeId"]]
    assert nodes[0]["assetId"] == MEDIA_ASSET_ID
    assert nodes[0]["type"] == "image"
    # 落位键写死 `workflow`，与画布是什么模式无关。
    assert list(nodes[0]["positions"]) == ["workflow"]


async def test_媒体节点_落盘走内部写者且不带_systemMutationIntent(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = await _empty_media_service(canvas_path)
    writes = _spy_replace_canvas(monkeypatch, service)

    await service.create_media_node(MEDIA_ASSET_PATH, deps=_media_deps())

    assert len(writes) == 1
    assert writes[0]["source"] == "internal"
    assert writes[0].get("system_mutation_intent") is None
    assert writes[0].get("deletion_intent") is None


async def test_媒体节点_默认幂等_第二次回同一个节点且一个字节都不写(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """去重那一格：非重复调用回**已有的主节点**、`reused: true`。

    Why 判据是"`replace_canvas` 一次都没被调用"而不是"画布没变"：这次什么都不用做，
    连一次"写下去再被判为没变"都不该发生——两者在排障时指向完全不同的原因。
    """
    service = await _empty_media_service(canvas_path)
    first = await service.create_media_node(MEDIA_ASSET_PATH, deps=_media_deps())
    writes = _spy_replace_canvas(monkeypatch, service)

    second = await service.create_media_node(MEDIA_ASSET_PATH, deps=_media_deps())

    assert second == {
        "nodeId": first["nodeId"],
        "assetId": MEDIA_ASSET_ID,
        "assetType": "image",
        "reused": True,
    }
    assert writes == []
    assert len(_persisted(canvas_path)["nodes"]) == 1


async def test_媒体节点_allowDuplicate_为真时叠一张克隆节点卡(canvas_path: Path):
    """`allowDuplicate` 跳过整个去重块——第二张落在画布上是**克隆节点**
    （`meta.cloneOf` 指回第一张）。"""
    service = await _empty_media_service(canvas_path)
    first = await service.create_media_node(MEDIA_ASSET_PATH, deps=_media_deps())

    second = await service.create_media_node(
        MEDIA_ASSET_PATH, allow_duplicate=True, deps=_media_deps()
    )

    assert second["reused"] is False
    nodes = _persisted(canvas_path)["nodes"]
    assert len(nodes) == 2
    clone = next(node for node in nodes if node["id"] == second["nodeId"])
    assert clone["meta"] == {"cloneOf": first["nodeId"]}


async def test_媒体节点_去重命中时仍然把派生边补上并落盘(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """去重命中那一格**不建节点**，但调用方要的那几条链接照样要补
    （`ensure_derivation_edges`，`canvas/media_asset_record.py`）。"""
    service = await _empty_media_service(canvas_path)
    source: CanvasNode = {
        "id": "src",
        "type": "image",
        "positions": {"freeform": {"x": 0, "y": 0}},
    }
    await service.replace_canvas(
        canvas={"version": 1, "mode": "freeform", "nodes": [source], "edges": []},
        source="renderer",
    )
    first = await service.create_media_node(MEDIA_ASSET_PATH, deps=_media_deps())
    assert _persisted(canvas_path)["edges"] == []

    second = await service.create_media_node(
        MEDIA_ASSET_PATH, source_node_ids=["src"], deps=_media_deps()
    )

    assert second["reused"] is True
    assert second["nodeId"] == first["nodeId"]
    assert [
        (edge["source"], edge["target"]) for edge in _persisted(canvas_path)["edges"]
    ] == [("src", first["nodeId"])]


async def test_媒体节点_去重命中且来源为空表时一条边都不补_也不写盘(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """空来源表仍会被当成"给了来源"（判断只看键在不在，不看表长），
    所以它会一路进 `ensure_derivation_edges`，再被归一化成"没有来源"而早退。

    判据落在"没写盘"上：这一格的结果与"跳过整段"相同，但**判据不同**——
    哪天 `ensure_derivation_edges` 的早退变了，这里就是那条静默的分叉。
    """
    service = await _empty_media_service(canvas_path)
    await service.create_media_node(MEDIA_ASSET_PATH, deps=_media_deps())
    writes = _spy_replace_canvas(monkeypatch, service)

    result = await service.create_media_node(
        MEDIA_ASSET_PATH, source_node_ids=[], deps=_media_deps()
    )

    assert result["reused"] is True
    assert writes == []


async def test_媒体节点_新节点带来源时边一起进画布(canvas_path: Path):
    service = await _empty_media_service(canvas_path)
    source: CanvasNode = {
        "id": "src",
        "type": "image",
        "positions": {"freeform": {"x": 0, "y": 0}},
        "size": {"width": 350, "height": 350},
    }
    await service.replace_canvas(
        canvas={"version": 1, "mode": "freeform", "nodes": [source], "edges": []},
        source="renderer",
    )

    result = await service.create_media_node(
        MEDIA_ASSET_PATH, source_node_ids=["src"], deps=_media_deps()
    )

    persisted = _persisted(canvas_path)
    assert [edge["id"] for edge in persisted["edges"]] == [f"src->{result['nodeId']}"]
    assert persisted["edges"][0]["type"] == "derivation"
    assert isinstance(persisted["edges"][0]["data"]["time"], str)
    assert persisted["edges"][0]["data"]["time"].endswith("Z")


async def test_媒体节点_资产行认不出_id_时按没入过库处理(canvas_path: Path):
    """vault 行**是外部输入**：它的 `id` 不是可用的字符串时，按"这条路径上没有
    可摆放的资产"处理（而不是把一个坏 id 写进画布）。"""
    service = await _empty_media_service(canvas_path)

    with pytest.raises(AssetNotTrackedError):
        await service.create_media_node(MEDIA_ASSET_PATH, deps=_media_deps(id=None))
    with pytest.raises(AssetNotTrackedError):
        await service.create_media_node(MEDIA_ASSET_PATH, deps=_media_deps(id=""))


# ── file-node：服务方法 ─────────────────────────────────────────
#
# 服务方法分三段：控制器薄转发 → 查资产 + 类型闸 + 去重 + 原地升级 → 建节点。
#
# 与 media-node 的两处结构性差别：这一条自己算样式与尺寸，
# 且**去重命中之后还有一段"原地升级形状"**。

FILE_ASSET_ID = "asset-file-1"
FILE_ASSET_PATH = "docs/report.pdf"


def _file_asset_row(**overrides: object) -> dict[str, object]:
    asset: dict[str, object] = {
        "id": FILE_ASSET_ID,
        "type": "file",
        "name": "一份材料",
        "path": FILE_ASSET_PATH,
        "metadata": {},
    }
    asset.update(overrides)
    return asset


def _file_deps(**overrides: object) -> MediaNodeDeps:
    return MediaNodeDeps(asset_by_path={FILE_ASSET_PATH: _file_asset_row(**overrides)})


def _deps_for(path: str) -> MediaNodeDeps:
    return MediaNodeDeps(asset_by_path={path: _file_asset_row(path=path)})


async def _empty_file_service(canvas_path: Path) -> Canvas:
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=empty_canvas(), source="renderer")
    return service


async def test_文件节点_资产没入过库时拒绝(canvas_path: Path):
    service = await _empty_file_service(canvas_path)

    with pytest.raises(FileAssetNotTrackedError) as raised:
        await service.create_file_node(FILE_ASSET_PATH, deps=MediaNodeDeps())

    assert FILE_ASSET_PATH in str(raised.value)


async def test_文件节点_类型不是_file_时拒绝(canvas_path: Path):
    """资产类型不是 `file` 时拒绝——与 media-node 正好相反的白名单。"""
    service = await _empty_file_service(canvas_path)

    for bad_type in ("image", "video", "audio", "text", "table"):
        with pytest.raises(FileAssetNotPlaceableError):
            await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps(type=bad_type))


async def test_文件节点_锚点路径明确报错(canvas_path: Path):
    service = await _empty_file_service(canvas_path)

    with pytest.raises(ProjectAssetAnchorUnavailableError):
        await service.create_file_node(".stardust/project-assets/a.pdf", deps=_file_deps())


async def test_文件节点_反斜杠路径归一之后才去查资产(canvas_path: Path):
    service = await _empty_file_service(canvas_path)

    result = await service.create_file_node("docs\\report.pdf", deps=_file_deps())

    assert result["assetId"] == FILE_ASSET_ID
    assert result["fileType"] == "pdf"


async def test_文件节点_返回形状六个键_没有告警(canvas_path: Path):
    """三段回出去的键：`{nodeId, assetId, fileType, viewMode, size, reused}` + 可选 `warnings`
    ——多一个键都是合约差异。"""
    service = await _empty_file_service(canvas_path)

    result = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())

    assert set(result) == {"nodeId", "assetId", "fileType", "viewMode", "size", "reused"}
    assert result["assetId"] == FILE_ASSET_ID
    assert result["fileType"] == "pdf"
    assert result["viewMode"] == VIEW_MODE_CARD
    assert result["size"] == {"width": 350, "height": 76}
    assert result["reused"] is False


async def test_文件节点_没有扩展名时_fileType_回_file(canvas_path: Path):
    """`fileType` 取扩展名，取不到时回 `"file"`——空串也退让。"""
    service = await _empty_file_service(canvas_path)

    result = await service.create_file_node("docs/README", deps=_deps_for("docs/README"))

    assert result["fileType"] == "file"


async def test_文件节点_没有告警时_warnings_这个键根本不出现(canvas_path: Path):
    """只有告警表非空时才带 `warnings` 键——缺键 ≠ 空表。"""
    service = await _empty_file_service(canvas_path)

    result = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())

    assert "warnings" not in result


async def test_文件节点_txt_默认卡片_尺寸固定_350x76(canvas_path: Path):
    service = await _empty_file_service(canvas_path)

    result = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())

    node = next(n for n in _persisted(canvas_path)["nodes"] if n["id"] == result["nodeId"])
    assert node["type"] == "file"
    assert node["data"]["viewMode"] == "card"
    assert node["size"] == {"width": 350, "height": 76}


async def test_文件节点_html_默认预览_尺寸_820x480(canvas_path: Path):
    """HTML 资产默认预览、其余默认卡片 → preview 分支。"""
    service = await _empty_file_service(canvas_path)

    result = await service.create_file_node("page.html", deps=_deps_for("page.html"))

    assert result["viewMode"] == VIEW_MODE_PREVIEW
    assert result["size"] == {"width": 820, "height": 480}


async def test_文件节点_给了宽高就强制预览(canvas_path: Path):
    """给了宽或高就强制预览——这条判据排在 HTML 判据之前。"""
    service = await _empty_file_service(canvas_path)

    result = await service.create_file_node(FILE_ASSET_PATH, width=900, deps=_file_deps())

    assert result["viewMode"] == VIEW_MODE_PREVIEW
    assert result["size"] == {"width": 900, "height": 480}


async def test_文件节点_显式卡片加宽度_尺寸仍是卡片_并且回告警(canvas_path: Path):
    """card 分支：尺寸照旧 + 一条会回话的告警。"""
    service = await _empty_file_service(canvas_path)

    result = await service.create_file_node(
        FILE_ASSET_PATH, view_mode=VIEW_MODE_CARD, width=800, deps=_file_deps()
    )

    assert result["size"] == {"width": 350, "height": 76}
    assert result["warnings"] == [CARD_MODE_SIZE_WARNING]
    node = next(n for n in _persisted(canvas_path)["nodes"] if n["id"] == result["nodeId"])
    assert node["size"] == {"width": 350, "height": 76}


async def test_文件节点_第二次进来回同一个节点_形状用既有节点的(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """去重命中且调用方**没给**形状提示：回既有节点记下的视图模式与尺寸
    ——是**既有节点记的**形状，不是这次算出来的。"""
    service = await _empty_file_service(canvas_path)
    first = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())
    writes = _spy_replace_canvas(monkeypatch, service)

    second = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())

    assert second == {
        "nodeId": first["nodeId"],
        "assetId": FILE_ASSET_ID,
        "fileType": "pdf",
        "viewMode": VIEW_MODE_CARD,
        "size": {"width": 350, "height": 76},
        "reused": True,
    }
    assert writes == []
    assert len(_persisted(canvas_path)["nodes"]) == 1


async def test_文件节点_带形状提示且形状不同_原地升级不新建节点(canvas_path: Path):
    """`size` 与 `data.viewMode` 改在**同一个节点**上，不追加。"""
    service = await _empty_file_service(canvas_path)
    first = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())

    second = await service.create_file_node(
        FILE_ASSET_PATH,
        view_mode=VIEW_MODE_PREVIEW,
        width=1000,
        height=700,
        deps=_file_deps(),
    )

    assert second["nodeId"] == first["nodeId"]
    assert second["reused"] is True
    assert second["viewMode"] == VIEW_MODE_PREVIEW
    assert second["size"] == {"width": 1000, "height": 700}
    nodes = _persisted(canvas_path)["nodes"]
    assert len(nodes) == 1
    assert nodes[0]["size"] == {"width": 1000, "height": 700}
    assert nodes[0]["data"]["viewMode"] == "preview"


async def test_文件节点_升级保留_data_里的其它字段(canvas_path: Path):
    """升级只改 `viewMode`、保留 `data` 里的其它字段——不是整个换掉 data。"""
    service = await _empty_file_service(canvas_path)
    await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())

    await service.create_file_node(
        FILE_ASSET_PATH, view_mode=VIEW_MODE_PREVIEW, deps=_file_deps()
    )

    data = _persisted(canvas_path)["nodes"][0]["data"]
    assert data["name"] == "一份材料"
    assert data["path"] == FILE_ASSET_PATH
    assert data["viewMode"] == "preview"


async def test_文件节点_升级走的是内部非破坏性写入_不带意图(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """升级走的是内部非破坏性写入。

    那条路的全部语义就是"这次内部写入**不带** `systemMutationIntent`"
    ——所以判据只能是入参。
    """
    service = await _empty_file_service(canvas_path)
    await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())
    writes = _spy_replace_canvas(monkeypatch, service)

    await service.create_file_node(
        FILE_ASSET_PATH, view_mode=VIEW_MODE_PREVIEW, deps=_file_deps()
    )

    assert len(writes) == 1
    assert writes[0]["source"] == "internal"
    assert writes[0].get("system_mutation_intent") is None


async def test_文件节点_形状提示与现有形状一样时不写盘(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """形状没有变化时落进 else 那一格，回既定形状、一个字节都不写。"""
    service = await _empty_file_service(canvas_path)
    first = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())
    writes = _spy_replace_canvas(monkeypatch, service)

    second = await service.create_file_node(
        FILE_ASSET_PATH, view_mode=VIEW_MODE_CARD, deps=_file_deps()
    )

    assert second["nodeId"] == first["nodeId"]
    assert second["viewMode"] == VIEW_MODE_CARD
    assert writes == []


async def test_文件节点_升级失败时掉出去新建节点_而不是回退(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """⚠️ 这一格只看名字看不出来：升级结果为空时**不返回**，继续往下建新节点
    （升级那一步外面没有兜底）。

    现实触发条件是"读到画布"与"升级时重读画布"之间目标节点被别人删了。后果是同一个
    资产在画布上出现第二张——**这是既定的行为**，不是漏写（与原地填充
    找不到目标时改成新建一张，是同一种处置）。
    """
    service = await _empty_file_service(canvas_path)
    first = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())
    monkeypatch.setattr(service_module, "upgrade_file_node_shape", lambda *a, **k: None)

    second = await service.create_file_node(
        FILE_ASSET_PATH, view_mode=VIEW_MODE_PREVIEW, deps=_file_deps()
    )

    assert second["reused"] is False
    assert second["nodeId"] != first["nodeId"]
    assert second["viewMode"] == VIEW_MODE_PREVIEW
    assert len(_persisted(canvas_path)["nodes"]) == 2


async def test_文件节点_allowDuplicate_为真时叠第二张克隆节点卡(canvas_path: Path):
    """`allowDuplicate` 跳过整个去重块——第二张是克隆节点。"""
    service = await _empty_file_service(canvas_path)
    first = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())

    second = await service.create_file_node(
        FILE_ASSET_PATH, allow_duplicate=True, deps=_file_deps()
    )

    assert second["reused"] is False
    nodes = _persisted(canvas_path)["nodes"]
    assert len(nodes) == 2
    clone = next(node for node in nodes if node["id"] == second["nodeId"])
    assert clone["meta"] == {"cloneOf": first["nodeId"]}


async def test_文件节点_允许重复且给了_position_时不去重(canvas_path: Path):
    """`allowDuplicate` 与 `position` 两个都为真时整块跳过。

    Why 这一格要单独钉：`allowDuplicate` 与 `position` 在这里是**或**的关系，
    只要有一个为假就会进去。`allowDuplicate` 为真 + 给了 position 是**唯一**
    能跳过整块（既不去重、也不自己找空位）的组合。
    """
    service = await _empty_file_service(canvas_path)
    first = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())

    result = await service.create_file_node(
        FILE_ASSET_PATH,
        allow_duplicate=True,
        position={"x": 5, "y": 6},
        deps=_file_deps(),
    )

    assert result["reused"] is False
    assert result["nodeId"] != first["nodeId"]
    node = next(n for n in _persisted(canvas_path)["nodes"] if n["id"] == result["nodeId"])
    assert node["positions"]["workflow"] == {"x": 5, "y": 6}


async def test_文件节点_给了_position_但没允许重复时_照样去重(canvas_path: Path):
    """同一个 `if` 的另一半：`allowDuplicate` 为假时**块一定进去**，哪怕给了 position。

    于是去重命中，调用方给的那个坐标**被整个忽略**——回的是既有节点。
    """
    service = await _empty_file_service(canvas_path)
    first = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())

    result = await service.create_file_node(
        FILE_ASSET_PATH, position={"x": 5, "y": 6}, deps=_file_deps()
    )

    assert result["reused"] is True
    assert result["nodeId"] == first["nodeId"]
    assert len(_persisted(canvas_path)["nodes"]) == 1
    node = _persisted(canvas_path)["nodes"][0]
    assert node["positions"]["workflow"] != {"x": 5, "y": 6}


async def test_文件节点_没给_position_时落在画布空位上(canvas_path: Path):
    """找空位那一步（`find_free_position`）——占位用的是
    **解析出来的那个尺寸**（卡片 350x76 / 预览 820x480），不是资产比例算出来的。"""
    service = await _empty_file_service(canvas_path)

    result = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())

    node = next(n for n in _persisted(canvas_path)["nodes"] if n["id"] == result["nodeId"])
    assert node["positions"]["workflow"] == {"x": 0, "y": 0}


async def test_文件节点_去重命中时来源边照样补(canvas_path: Path):
    """给了来源表（键在就算数）——去重不建节点，链接照样要。"""
    service = await _empty_file_service(canvas_path)
    source: CanvasNode = {
        "id": "src",
        "type": "file",
        "positions": {"freeform": {"x": 0, "y": 0}},
    }
    await service.replace_canvas(
        canvas={"version": 1, "mode": "freeform", "nodes": [source], "edges": []},
        source="renderer",
    )
    first = await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps())

    second = await service.create_file_node(
        FILE_ASSET_PATH, source_node_ids=["src"], deps=_file_deps()
    )

    assert second["reused"] is True
    assert second["nodeId"] == first["nodeId"]
    assert [
        (edge["source"], edge["target"]) for edge in _persisted(canvas_path)["edges"]
    ] == [("src", first["nodeId"])]


async def test_文件节点_资产行认不出_id_时按没入过库处理(canvas_path: Path):
    """vault 行**是外部输入**：`id` 不是可用字符串时按"这条路径上没有可摆放的资产"处理。"""
    service = await _empty_file_service(canvas_path)

    with pytest.raises(FileAssetNotTrackedError):
        await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps(id=None))
    with pytest.raises(FileAssetNotTrackedError):
        await service.create_file_node(FILE_ASSET_PATH, deps=_file_deps(id=""))


# ── add-node：服务方法（遗留路由，仍在用）────────────────────────
#
# 控制器 → 服务方法两段：按资产 id 查，原样投影成节点。
#
# 它与 media-node / file-node 有四处结构性差别，四处都是这一条自己的契约：
#
# 1. **按资产 id 查**，不是按路径；
# 2. **没有类型白名单**——media-node 只收 image/video/audio、file-node 只收 file，
#    这一条把资产行原样投影（`media_type_to_node_type` 认不出来的落 `file`，
#    `canvas/asset_projection.py`）；
# 3. **没有幂等去重**——同一个资产再放一次就是第二张（去重是 media-node 那条
#    自己的行为）；
# 4. **多两格**：`replace_node_id` 原地填充、`target_node_id` 补一条新→目标的边。
#
# `origin: "user-add"` 只往 WS 广播的载荷里加一个字段（见 `build_media_node`
# 的 docstring），本仓库既没有事件总线也没有渲染端，所以它落不到任何地方。

ADD_ASSET_ID = "asset-add-1"
ADD_ASSET_PATH = "media/add-me.png"


def _add_asset(**overrides: object) -> dict[str, object]:
    asset: dict[str, object] = {
        "id": ADD_ASSET_ID,
        "type": "image",
        "name": "拖进来的图",
        "path": ADD_ASSET_PATH,
        "metadata": {"width": 1024, "height": 768},
    }
    asset.update(overrides)
    return asset


def _add_deps(**overrides: object) -> MediaNodeDeps:
    return MediaNodeDeps(asset_by_id={ADD_ASSET_ID: _add_asset(**overrides)})


async def _empty_add_service(canvas_path: Path) -> Canvas:
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=empty_canvas(), source="renderer")
    return service


async def test_加节点_资产没入过库时拒绝(canvas_path: Path):
    """查不到资产就抛 NotFound——空 vault 上的诚实行为。"""
    service = await _empty_add_service(canvas_path)

    with pytest.raises(AssetNotFoundError) as raised:
        await service.create_add_node(ADD_ASSET_ID, deps=MediaNodeDeps())

    assert ADD_ASSET_ID in str(raised.value)


async def test_加节点_按_id_查_路径那条查不到也不影响(canvas_path: Path):
    """按资产 id 查，不按路径。

    Why 单独一条：把它做成"按路径查"在"能摆上一个节点"这句话上完全看不出来
    （deps 里两条索引可以同时有值），差别要到资产的路径与 id 对不上时才现形。
    """
    service = await _empty_add_service(canvas_path)

    result = await service.create_add_node(ADD_ASSET_ID, deps=_add_deps())

    assert result["nodeId"]
    persisted = _persisted(canvas_path)
    assert persisted["nodes"][0]["assetId"] == ADD_ASSET_ID
    assert persisted["nodes"][0]["data"]["path"] == ADD_ASSET_PATH


async def test_加节点_回的是_ok_与_nodeId_两个键(canvas_path: Path):
    """只回 `{ok, nodeId}` 两个键——多一个键都是合约差异。"""
    service = await _empty_add_service(canvas_path)

    result = await service.create_add_node(ADD_ASSET_ID, deps=_add_deps())

    assert set(result) == {"ok", "nodeId"}
    assert result["ok"] is True
    assert isinstance(result["nodeId"], str) and result["nodeId"] != ""


async def test_加节点_新节点真的落进画布文件(canvas_path: Path):
    service = await _empty_add_service(canvas_path)

    result = await service.create_add_node(
        ADD_ASSET_ID, position={"x": 12, "y": 34}, deps=_add_deps()
    )

    persisted = _persisted(canvas_path)
    assert len(persisted["nodes"]) == 1
    assert persisted["nodes"][0]["id"] == result["nodeId"]
    assert persisted["nodes"][0]["positions"] == {"workflow": {"x": 12, "y": 34}}
    assert persisted["nodes"][0]["size"] == {"width": 350, "height": 263}


async def test_加节点_资产类型不在媒体三白名单里也照样放行(canvas_path: Path):
    """这一条**没有类型闸**——`text` / `table` / `file` 都会被投影成节点。

    与 media-node 的白名单正好相反。理由很直接：
    这一条是"用户把资产拖上画布"，拖上来的是什么由资产自己说了算。

    ⚠️ 注意 `table` 那一格：它不是"被拒"，而是被 `media_type_to_node_type` 投影成
    **`file` 节点**——那个分支表没有 `table` 分支。
    资产类型里确实有 `table`（另一条路由 `text-node` 才建得出 table 节点），
    这一格是既定行为，不是漏写。
    """
    service = await _empty_add_service(canvas_path)
    expected_node_types = {
        "image": "image",
        "video": "video",
        "audio": "audio",
        "text": "text",
        "file": "file",
        "table": "file",
    }

    for asset_type, expected in expected_node_types.items():
        result = await service.create_add_node(
            ADD_ASSET_ID, deps=_add_deps(type=asset_type)
        )
        node = _persisted(canvas_path)["nodes"][-1]
        assert node["id"] == result["nodeId"]
        assert node["type"] == expected, asset_type


async def test_加节点_认不出的资产类型落成_file_节点(canvas_path: Path):
    """`media_type_to_node_type` 的默认值是 `file`——不认识的东西
    当成"一个不认识的文件"比当成一张图片诚实。"""
    service = await _empty_add_service(canvas_path)

    await service.create_add_node(
        ADD_ASSET_ID, deps=_add_deps(type="community-plugin-thing")
    )

    assert _persisted(canvas_path)["nodes"][0]["type"] == "file"


async def test_加节点_同一个资产再放一次就是第二张(canvas_path: Path):
    """**没有幂等去重**：这一条每次都追加（新 id）。

    与 media-node 的 `allowDuplicate` 那一套是两条不同的契约
    ——用户从资源面板拖两次，画布上就该出现两张。
    """
    service = await _empty_add_service(canvas_path)

    first = await service.create_add_node(ADD_ASSET_ID, deps=_add_deps())
    second = await service.create_add_node(ADD_ASSET_ID, deps=_add_deps())

    assert first["nodeId"] != second["nodeId"]
    assert len(_persisted(canvas_path)["nodes"]) == 2


async def test_加节点_原地填充_落盘的是填好的那一张(canvas_path: Path):
    """`replace_node_id` 那一支落盘走同一个漏斗——
    **节点数不变**，换的是内容。"""
    service = await _empty_add_service(canvas_path)
    placeholder: CanvasNode = {
        "id": "ph-1",
        "type": "video",
        "positions": {"freeform": {"x": 100.0, "y": 200.0}},
        "data": {"status": "queued"},
        "isEmpty": True,
    }
    await service.replace_canvas(
        canvas={"version": 1, "mode": "freeform", "nodes": [placeholder], "edges": []},
        source="renderer",
    )

    result = await service.create_add_node(
        ADD_ASSET_ID, replace_node_id="ph-1", deps=_add_deps()
    )

    persisted = _persisted(canvas_path)
    assert len(persisted["nodes"]) == 1
    assert result["nodeId"] == "ph-1"
    assert persisted["nodes"][0]["assetId"] == ADD_ASSET_ID
    assert persisted["nodes"][0]["positions"] == {"freeform": {"x": 100.0, "y": 200.0}}
    assert "isEmpty" not in persisted["nodes"][0]


async def test_加节点_目标节点_补的边也在盘上(canvas_path: Path):
    service = await _empty_add_service(canvas_path)
    target: CanvasNode = {
        "id": "video-1",
        "type": "video",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
    }
    await service.replace_canvas(
        canvas={"version": 1, "mode": "freeform", "nodes": [target], "edges": []},
        source="renderer",
    )

    result = await service.create_add_node(
        ADD_ASSET_ID, target_node_id="video-1", deps=_add_deps()
    )

    assert [
        (edge["source"], edge["target"]) for edge in _persisted(canvas_path)["edges"]
    ] == [(result["nodeId"], "video-1")]


async def test_加节点_资产行读不出可用_id_时按没查到处理(
    canvas_path: Path, caplog: pytest.LogCaptureFixture
):
    """vault 行**是外部输入**——一个没有可用 id 的行摆不上画布（没有 id 的节点在
    血缘、详情、去重三条路上都是个洞）。与 `create_media_node` 用同一条判据。

    Why 记一条日志：这不是"用户拖了个不存在的东西"，而是**存储层给了个坏行**，
    两者的排障方向完全不同，不能都静默成同一个 404。
    """
    service = await _empty_add_service(canvas_path)

    with caplog.at_level(logging.WARNING):
        with pytest.raises(AssetNotFoundError):
            await service.create_add_node(ADD_ASSET_ID, deps=_add_deps(id=None))
        with pytest.raises(AssetNotFoundError):
            await service.create_add_node(ADD_ASSET_ID, deps=_add_deps(id=""))

    assert ADD_ASSET_ID in caplog.text
    assert _persisted(canvas_path)["nodes"] == []


async def test_加节点_查资产的键不是字符串时按没查到处理(canvas_path: Path):
    """按 id 查资产那一层是 SQL 参数——任何形状进来都只是查不到（不抛）。

    我们这边查的是字典，不可哈希的键（表 / 对象）会当场 `TypeError`：按
    "查不到"处理才与整个查询契约同形（路由那一层已挡着非字符串，这一格是给直接
    调用服务的人兜的）。
    """
    service = await _empty_add_service(canvas_path)

    for bad_key in (["a"], {"id": "a"}):
        with pytest.raises(AssetNotFoundError):
            await service.create_add_node(bad_key, deps=_add_deps())  # type: ignore[arg-type]


# ── 接线（保存主链：三个包的产出接进同一个漏斗）───────────────────────
#
# 落盘用例把适配器显式摆在调用点上，测不出"忘了接线"——
# 这一节就是接上线之后补的那一组"不显式调用"的端到端用例。
# 次序钉三条：归一化在结构闸之前、第二道闸在裁剪之后
# （且裁剪删掉的 id 自授权）、别名修复在哈希之前（assert 在 write 第一句）。


async def test_接线_写侧_别名修复_落盘带_cloneOf(canvas_path: Path):
    """写路径真的调了别名修复：两个非 Text 节点共用一个 assetId 的保存，
    盘上第二张被打上 `meta.cloneOf=<origin>`——不接这一句，这份画布**静默落盘**，
    渲染端重建只能物化一张卡。
    """
    shared_asset_nodes: list[CanvasNode] = [
        {"id": "n0", "type": "image", "assetId": "shared-asset",
         "positions": {"freeform": {"x": 0.0, "y": 0.0}}},
        {"id": "n1", "type": "image", "assetId": "shared-asset",
         "positions": {"freeform": {"x": 10.0, "y": 0.0}}},
    ]
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(shared_asset_nodes), source="renderer")

    persisted = _persisted(canvas_path)
    assert persisted["nodes"][1]["meta"]["cloneOf"] == "n0"
    assert "meta" not in persisted["nodes"][0]


async def test_接线_第二道闸看到的是裁剪后的画布(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """第二道闸在**裁剪之后**：闸收到的入站是剥过 data 的那一份。

    只挪闸不算数组会 409 的机制另有归宿（见 `_removed_ids` 与合并第二段），
    这一条钉的是"闸的位置"：它判的是**将来要落盘的那一份**，而不是原始候选。
    """
    service = Canvas(canvas_path)
    captured: dict[str, Any] = {}
    real_decide = service_module.decide_destructive_write

    def spy_decide(**kwargs: Any) -> Any:
        captured["incoming"] = kwargs["incoming"]
        return real_decide(**kwargs)

    monkeypatch.setattr(service_module, "decide_destructive_write", spy_decide)

    # 探针用 `width`：它仍属资产投影（P-283/P-286 之后 `prompt` 已停剪，不再能当探针）。
    node_with_width: CanvasNode = {
        "id": "n0",
        "type": "image",
        "assetId": "asset-0",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "data": {"width": 1024, "this must be pruned before the gate": True},
    }
    await service.replace_canvas(canvas=_canvas([node_with_width]), source="renderer")

    assert captured, "第二道闸没有被调用——接线断了"
    gated_node = captured["incoming"]["nodes"][0]
    assert "width" not in (gated_node.get("data") or {}), (
        "第二道闸拿到的是未裁剪的候选——闸被挪到裁剪之前了"
    )


async def test_接线_读侧_脏_positions_GET_回出归一化后的画布_且不写盘(canvas_path: Path):
    """读侧真的接了位置归一化（`canonicalize_positions`，`canvas/position_canonical.py`）：
    盘上的脏 positions 读回来是干净的。

    同时钉反向的一格：位置归一化**单改不写盘**——盘上字节保持脏的，
    直到渲染端下一次保存把它们写下去（写侧接线专治那个）。
    """
    dirty: CanvasFile = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            {
                "id": "n1",
                "type": "text",
                # 带 assetId 才能不触发 id 迁移（text 也是 asset-backed）——迁移会写盘回写，
                # 脏字节就没了。要钉的"位置归一化单改不写盘"前提是链里**没有别的变更**。
                "assetId": "asset-1",
                "positions": {"freeform": {"x": 1, "y": 2, "z": 9}, "bogusmode": {"x": 5, "y": 6}},
            }
        ],
        "edges": [],
    }
    canvas_path.write_text(json.dumps(dirty), encoding="utf-8")

    service = Canvas(canvas_path)
    cold = await service.get_canvas()
    assert cold["nodes"][0]["positions"] == {"freeform": {"x": 1, "y": 2}}

    # 缓存命中同形。
    assert (await service.get_canvas()) == cold

    # 读不改盘：脏字节还在（不触发 id 迁移，三条件写盘一条都不满足）。
    raw = canvas_path.read_bytes().decode("utf-8")
    assert "bogusmode" in raw and '"z"' in raw


async def test_接线_链内写盘_走同一个漏斗_且_id_迁移被基线意图授权(
    canvas_path: Path, tmp_path: Path
):
    """冷加载链的三条件写盘真的走得通：asset-backed 却缺 assetId 的节点触发
    id 迁移（`node_needs_migration`，`canvas/cold_load.py`），迁移写盘回写必须过第二道闸
    而不被自己的"删了旧 id"拦死（基线里的 `systemMutationIntent`
    授权——服务侧回调读字段）。

    这条同时钉四件事：链接进了读路径、链的 persist 走的是同一个漏斗、
    id 迁移别名进了注册表、基线授权没有 409 死端。
    """
    legacy: CanvasFile = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            {"id": "n0", "type": "image", "positions": {"freeform": {"x": 0.0, "y": 0.0}}}
        ],
        "edges": [],
    }
    canvas_path.write_text(json.dumps(legacy), encoding="utf-8")

    service = Canvas(canvas_path)
    cold = await service.get_canvas()

    assert cold["nodes"][0]["id"] != "n0", "链没有接进读路径——id 没有被迁移"
    assert service._migrated_node_id_aliases.get("n0") == cold["nodes"][0]["id"]

    persisted = _persisted(canvas_path)
    assert persisted["nodes"][0]["id"] == cold["nodes"][0]["id"], (
        "三条件写盘没有落盘——链的 persist 没有接上漏斗"
    )
    assert _quarantine_files(tmp_path) == [], "链内写盘被第二道闸误拒——基线授权没生效"
    # 冷加载收尾后基线从服务字段里消失——下一次 `replace_canvas` 落盘时读到的基线恒为空。
    assert service._cold_load_baseline.get("coldLoadPersistenceBaseline") is None


async def test_接线_链内写盘_persist回调从持有者读到_node_id_migration_授权(
    canvas_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """★ 服务那一侧的一半（链那一侧的行为另有测试钉住）：
    链内写盘**那一刻**，persist 回调真从服务字段读到 node-id-migration 授权——
    reason 与 allowHighBlast 都是 node-id-migration 的档，不是 storage-migration 降级（误拒向）。

    判据是"过闸时拿到的那份举证"：spy 钉在第二道闸上，抓到的 systemMutationIntent
    就是回调从持有者读出来的那一份合成结果。
    """
    legacy: CanvasFile = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            {"id": "n0", "type": "image", "positions": {"freeform": {"x": 0.0, "y": 0.0}}}
        ],
        "edges": [],
    }
    canvas_path.write_text(json.dumps(legacy), encoding="utf-8")

    service = Canvas(canvas_path)
    captured_intents: list[dict[str, Any]] = []
    real_decide = service_module.decide_destructive_write

    def spy_decide(**kwargs: Any) -> Any:
        if kwargs.get("system_mutation_intent") is not None:
            captured_intents.append(kwargs["system_mutation_intent"])
        return real_decide(**kwargs)

    monkeypatch.setattr(service_module, "decide_destructive_write", spy_decide)

    cold = await service.get_canvas()
    assert cold["nodes"][0]["id"] != "n0", "链没有触发 id 迁移，场景没摆对"

    assert len(captured_intents) == 1, "链内写盘没有经过第二道闸——persist 回调没接上漏斗"
    migration_intent = captured_intents[0]
    assert migration_intent.get("reason") == "node-id-migration", (
        "链内写盘拿到的不是 node-id-migration 授权——持有者没被读（或降级成 storage-migration）"
    )
    assert migration_intent.get("allowHighBlast") is True
    assert migration_intent.get("removedNodeIds") == ["n0"]
    assert migration_intent.get("removedEdgeIds") == []
    assert _quarantine_files(tmp_path) == [], "链内写盘被第二道闸误拒——授权没生效"


# ── 版本凭证（本仓库新增，#18／#21①）────────────────────────────
#
# 修的场景：陈旧页把整份旧文档写回，把服务端已删的节点"复活"（加侧无闸——
# `decide_destructive_write` 只算 disk∖incoming）。
# 机制：载入领凭证（`GET /api/canvas` 响应头）／整份保存带回（请求头）／不符即拒。
# 凭证＝`canvas_version`＝盘上内容的稳定哈希（`stable_canvas_hash`）。
# 下面每一条都钉在**发生时的副作用**上（权威字节 / 隔离区 / 返回值），不钉终态。


def _asset_nodes(count: int) -> list[CanvasNode]:
    """带 `assetId` 的图节点：**不让冷加载的 id 迁移动手**。

    Why：`cold_load.node_needs_migration` 会给"asset 支撑型却没有 assetId"的节点换
    uuid 并回填 assetId（`_nodes` 那种裸节点正是这样）。这一节的判据全是 **id 集合**
    （删一个、陈旧页写回三个），迁移一动手 id 就认不出来了。带 assetId ⇒ 不迁移。
    """
    return [
        {
            "id": f"n{index}",
            "type": "image",
            "assetId": f"asset-{index}",
            "positions": {"freeform": {"x": float(index), "y": 0.0}},
        }
        for index in range(count)
    ]


async def test_陈旧凭证_整份写回被拒_盘上不复活已删节点(canvas_path: Path, tmp_path: Path):
    """★ #18 的服务层形状：领凭证 → 别处（路由直删那条路）删节点 → 陈旧页整份写回 ⇒ 拒。

    这一向在过去**没有闸**：`decide_destructive_write` 只算"磁盘有、入站没有"
    （disk∖incoming），"入站有、磁盘没有"（复活那一向）从不进裁决。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_asset_nodes(3)), source="renderer")
    stale_version = canvas_version(await service.get_canvas())

    # 别处的删除走内部写者（`nodes/delete` 那条路）——盘上变成 2 节点。
    await service.delete_nodes(["n2"])
    assert [node["id"] for node in _persisted(canvas_path)["nodes"]] == ["n0", "n1"]

    with pytest.raises(CanvasStaleVersionRejectedError) as raised:
        await service.replace_canvas(
            canvas=_canvas(_asset_nodes(3)),
            source="renderer",
            base_version=stale_version,
            require_base_version=True,
        )

    assert raised.value.reason == "stale_version"
    # 判据一：权威文件一个字节都没动（陈旧页那第 3 个节点没有"复活"）。
    assert [node["id"] for node in _persisted(canvas_path)["nodes"]] == ["n0", "n1"]
    # 判据二：被拒的候选留证（走 `_quarantine_candidate` 那条路）。
    quarantined = _quarantine_files(tmp_path)
    assert len(quarantined) == 1
    assert len(json.loads(quarantined[0].read_text(encoding="utf-8"))["nodes"]) == 3
    # 判据三：拒绝路径把锁放掉了（漏了释放＝唯一写者永久死锁；见同节那条既有用例）。
    result = await service.replace_canvas(
        canvas=_canvas(_asset_nodes(2)),
        source="renderer",
        base_version=canvas_version(await service.get_canvas()),
        require_base_version=True,
    )
    assert result.ok is True


async def test_凭证相符_保存被受理_并换发新凭证(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_asset_nodes(3)), source="renderer")
    issued = canvas_version(await service.get_canvas())

    result = await service.replace_canvas(
        canvas=_canvas(_asset_nodes(4)),
        source="renderer",
        base_version=issued,
        require_base_version=True,
    )

    assert result.ok is True
    assert result.version is not None
    assert result.version != issued, "被受理的写必须换发新凭证"
    assert result.version == canvas_version(await service.get_canvas())


async def test_缺凭证_被拒_且权威文件不动(canvas_path: Path, tmp_path: Path):
    """**缺凭证一律拒**：跑历史版本前端的陈旧页根本不带凭证。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_asset_nodes(3)), source="renderer")
    authority = canvas_path.read_text(encoding="utf-8")

    with pytest.raises(CanvasStaleVersionRejectedError) as raised:
        await service.replace_canvas(
            canvas=_canvas(_asset_nodes(4)), source="renderer", require_base_version=True
        )

    assert raised.value.reason == "missing_version"
    assert canvas_path.read_text(encoding="utf-8") == authority


async def test_缺凭证但内容与盘上等价_同样拒(canvas_path: Path):
    """缺凭证**不看**内容等价——没带凭证就是没有资格写。

    （等价内容那条例外只对"凭证陈旧"开；给旧 bundle 页留活口，等于让它继续跑。）
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_asset_nodes(3)), source="renderer")

    with pytest.raises(CanvasStaleVersionRejectedError):
        await service.replace_canvas(
            canvas=_canvas(_asset_nodes(3)), source="renderer", require_base_version=True
        )


async def test_内部写者不带凭证_照旧放行(canvas_path: Path):
    """内部写者（agent / MCP / 路由直写口）不经渲染端那条路，凭证闸够不着它们。"""
    service = Canvas(canvas_path)

    result = await service.replace_canvas(canvas=_canvas(_asset_nodes(3)), source="internal")

    assert result.ok is True
    # 返回值仍然带"这次调用之后盘上那一版"的凭证（它是纯函数，不是"发过才有的东西"）。
    assert result.version == canvas_version(await service.get_canvas())


async def test_凭证不符但入站与盘上等价_放行_走既有_skipped(canvas_path: Path):
    """no-op 例外：等价内容＝无覆盖风险，不因凭证陈旧而拒（走既有 `skipped`）。

    ⚠️ 靠真实客户端走不到这一格（凭证就是内容哈希：内容等价 ⇒ 凭证等价）。它是裁决
    语义的一部分（"拒"的理由是**会覆盖**，不是"字面不等"），所以按服务层口径钉住。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_asset_nodes(3)), source="renderer")

    result = await service.replace_canvas(
        canvas=_canvas(_asset_nodes(3)),
        source="renderer",
        base_version="not-the-current-version",
        require_base_version=True,
    )

    assert result.ok is True
    assert result.skipped is True
    assert len(_persisted(canvas_path)["nodes"]) == 3


async def test_凭证是盘上内容的函数_跨实例稳定_且随被受理的写必变(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_asset_nodes(3)), source="renderer")
    first = canvas_version(await service.get_canvas())

    # 跨实例（＝跨重启）：同一个盘面必须给出同一张凭证——否则重启一次全端伪冲突。
    assert canvas_version(await Canvas(canvas_path).get_canvas()) == first

    await service.replace_canvas(canvas=_canvas(_asset_nodes(4)), source="renderer")
    second = canvas_version(await service.get_canvas())
    assert second != first

    # 内容未变（被 `skipped`）的保存不换凭证：盘上字节没动，凭证也不该动。
    await service.replace_canvas(canvas=_canvas(_asset_nodes(4)), source="renderer")
    assert canvas_version(await service.get_canvas()) == second


async def test_带了凭证就必须核_不看_require_开关(canvas_path: Path):
    """带了凭证＝声明了"我基于哪一版"——声明了就要核（没开开关也不许静默跳过）。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_asset_nodes(3)), source="renderer")

    with pytest.raises(CanvasStaleVersionRejectedError):
        await service.replace_canvas(
            canvas=_canvas(_asset_nodes(4)), source="renderer", base_version="whatever"
        )


async def test_fence去重那一支不带凭证(canvas_path: Path):
    """去重（`superseded`）连盘都没读 ⇒ 返回值里没有凭证（"不知道"不编数）。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(_asset_nodes(3)), source="renderer", revision=100)

    result = await service.replace_canvas(
        canvas=_canvas(_asset_nodes(4)), source="renderer", revision=100
    )

    assert result.superseded is True
    assert result.version is None


async def test_渲染端旧空卡保存_不清已落图节点的assetId(canvas_path: Path):
    """P-437：服务端拥有字段的节点级延伸——空 assetId 不得回退磁盘非空绑定。

    现场：旧快照里生成卡 `isEmpty:true`、无 assetId/path；落图后盘上同 id 有
    `assetId`/`path`；后续整份保存（凭证已刷新到当前）用旧快照，节点 id 仍在，
    第二道闸看不见，必须由 `sanitize_server_owner_data` 保住绑定。
    """
    service = Canvas(canvas_path)
    filled: CanvasNode = {
        "id": "card-1",
        "type": "image",
        "assetId": "asset-968c",
        "isEmpty": False,
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "data": {
            "name": "成片.png",
            "path": "output_files/968c/成片.png",
            "prompt": "画一只猫",
            "model_id": "flux3_klein_t2i",
        },
    }
    await service.replace_canvas(canvas=_canvas([filled]), source="internal")
    issued = canvas_version(await service.get_canvas())

    stale: CanvasNode = {
        "id": "card-1",
        "type": "image",
        "isEmpty": True,
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "data": {
            "name": "空白图片卡",
            "prompt": "画一只猫",
            "model_id": "flux3_klein_t2i",
        },
    }
    result = await service.replace_canvas(
        canvas=_canvas([stale]),
        source="renderer",
        base_version=issued,
        require_base_version=True,
    )
    assert result.ok is True
    node = _persisted(canvas_path)["nodes"][0]
    assert node["assetId"] == "asset-968c"
    assert node["isEmpty"] is False
    assert node["data"]["path"] == "output_files/968c/成片.png"
    assert node["data"]["name"] == "成片.png"
