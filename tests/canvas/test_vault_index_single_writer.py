"""索引只有一个写者：文件写族那三件不许自己改 `Vault` 的索引（未闭合清单 #67 / F1；P5）。

**要防的事故**：`file_ops` 里那三段（fork 的兄弟行 / 改名重绑 / 清行）若各自直接读写
`vault._rows_by_id` / `vault._rows_by_path` 并调 `vault._persist_index()`——整段落在
`Vault._index_lock` **之外**——「取快照 → 整份赋回」的写法就会把两次写之间**已经回报
成功**的那次入册整行抹掉。

---

★ **本文件守的判据**：**这三件复合动作必须落在同一个串行点里**，回报成功的那一笔不许被
并发的另一笔抹掉。构造手法用今天真有的那两个接缝：

| # | 钉什么 | 怎么钉 | 改坏了怎么红 |
|---|---|---|---|
| 1 | 一次回报成功的入册，不许被并发的改名重绑抹掉 | 在改名的**写事务里**停住（把 `VaultStore.write_transaction` 包一层的暂停替身，暂停发生在拿到锁与 `BEGIN IMMEDIATE` **之后**），让另一个线程同时入册；放行后两笔都必须在库里 | 复合动作不落在这个串行点上 → 入册当场跑完（`finished_during_pause` 变真）／丢行 → 红 |
| 2 | 三条写路各走**同一个写事务** | 包一层会计数的 `write_transaction`，逐条量"这次动作开了几次写事务"（应为 1） | 谁绕开写事务直接执行语句（或另开一条连接）→ 计数变 0/2 → 红 |
| 3 | 这三件不再碰索引的私有口 | AST 扫 `file_ops.py`：`_rows_by_id` / `_rows_by_path` / `_persist_index` / `_insert_row` / `_persist_row` / `_index_lock` 一个都不许出现 | 谁把 `vault._rows_by_path = ...` 写回 `file_ops.py` → 红 |

第 1 条为什么必须**并发**才测得出来：单线程下"没人插得进来"永远为真——只有在改名的
临界区里被切走的那一刻才现形。
"""

from __future__ import annotations

import ast
import contextlib
import threading
from pathlib import Path
from typing import Any, Callable, Iterator

from canvas import file_ops
from canvas.vault import Vault

# 会合窗口：够长到"另一个线程本来跑得完"，够短到不拖测试。
_RENDEZVOUS_SECONDS = 1.0
# ★ **暂停窗口必须明显长于 `_RENDEZVOUS_SECONDS`**：
# `release.wait` **先起跑**、入册的 `enroller.join` **后起跑** ⇒ 两个窗口**等长**时
# 暂停必然先过期，此后比拼的是调度，"测量那一刻临界区还在"就无从谈起。
# 拉长之后，"测量那一刻临界区还在"由**构造**保证，不再靠运气；替身另记一条
# `timed_out`，万一机器慢到暂停也过期，失败信息会直接说出来（不再假装测到了）。
_PAUSE_SECONDS = 30.0
# 线程收尾的兜底上限（正常路径都是毫秒级）。
_JOIN_SECONDS = 10.0
# 改名的新路径。
_PAUSE_NEW_PATH = "c.md"

# 索引的私有口：文件写族不该再出现的名字（第 3 条）。
_INDEX_PRIVATE_NAMES = frozenset(
    {
        "_rows_by_id",
        "_rows_by_path",
        "_persist_index",
        "_insert_row",
        "_persist_row",
        "_index_lock",
    }
)

# ★ 把"两个窗口不许再等长"从**注释**升级成**约束**：
# 两个窗口等长时暂停必然先过期，判据就被"窗口过期了没有"带偏，测不到真正的穿透；
# 注释写得再好也拦不住下一次改参数的人。这里钉住比例（暂停至少是 join 的 2 倍），
# 谁改小了当场红——不必再靠人记得。
assert _PAUSE_SECONDS > 2 * _RENDEZVOUS_SECONDS, (
    "暂停窗口必须明显长于入册那一次的 join 窗口：两者等长时暂停必然先过期，"
    "用例判的就成了窗口过期了没有（见本轮注释与 2026-09-26 计划记录的两份复看）"
)


@contextlib.contextmanager
def _pausing_write_transaction(
    store: Any,
    reached: threading.Event,
    release: threading.Event,
    timed_out: list[bool] | None = None,
) -> Iterator[None]:
    """把 `VaultStore.write_transaction` 换成"**进去之后**第一次先停一下"。

    ★ 停的位置是承重的：替身先调真实现（拿到 `RLock` + `BEGIN IMMEDIATE`），
    **然后**才停 —— 于是这一停发生在写事务**里面**，正是"已经进临界区"的那一刻。
    停在外面（进事务之前）就什么都测不到了。

    ★ **`timed_out` 是"测量有效吗"的仪器**：`release.wait` 超时返回
    `False` ⇒ 记一笔。调用方据此断言"测量那一刻暂停还在"——把"窗口过期了没有"
    与"入册穿过了临界区没有"这两件事**分开**（混成一件时，窗口一过期，
    判据就凭调度乱叫）。
    """
    real_transaction = store.write_transaction

    @contextlib.contextmanager
    def pausing_transaction() -> Iterator[None]:
        with real_transaction():
            if not reached.is_set():
                reached.set()
                if not release.wait(timeout=_PAUSE_SECONDS) and timed_out is not None:
                    timed_out.append(True)
            yield None

    store.write_transaction = pausing_transaction


def _seed_vault(workspace: Path, names: tuple[str, ...]) -> Vault:
    """建一份工作区 + 入册指定的几个文件（入册本身是已核正常路径）。"""
    vault = Vault(workspace, sleep=lambda _seconds: None)
    for name in names:
        (workspace / name).write_bytes(name.encode("utf-8"))
    for name in names:
        assert vault.enroll_asset(str(workspace / name)).kind == "enrolled"
    return vault


def test_改名期间完成的入册不被整行抹掉(tmp_path: Path) -> None:
    """改名的临界区里，另一条线程的入册**进不来**，放行后**两笔都在**。

    停的位置是新实现真有的那个接缝：`VaultStore.write_transaction`
    （拿到锁与事务之后才停）。

    ★ **两个窗口不同长**：暂停窗口 `_PAUSE_SECONDS`（30s）远大于入册那一次的
    `join` 窗口（`_RENDEZVOUS_SECONDS` 1s）⇒ "测量那一刻临界区还在"由**构造**保证；
    替身另记 `timed_out`，机器慢到暂停也过期时**先**失败在"这一次测量无效"上
    （不再凭调度乱叫"入册穿透了临界区"）。
    """
    vault = _seed_vault(tmp_path, ("a.md", "b.md"))
    (tmp_path / "x.md").write_bytes(b"x")  # 待入册的那个文件（入册前先落在盘上）
    reached = threading.Event()
    release = threading.Event()
    timed_out: list[bool] = []
    # 打桩点就是 store 这一层
    _pausing_write_transaction(vault._store, reached, release, timed_out)  # noqa: SLF001

    rename_errors: list[BaseException] = []

    def rename() -> None:
        try:
            vault.move_row_to_path("a.md", _PAUSE_NEW_PATH)
        except BaseException as error:  # noqa: BLE001 — 线程里的异常要带回主线程
            rename_errors.append(error)

    renamer = threading.Thread(target=rename, name="rename")
    renamer.start()
    assert reached.wait(timeout=_JOIN_SECONDS), (
        "没停在写事务里——索引写法变了，这条钉要跟着改"
    )

    enroll_outcomes: list[Any] = []
    enroller = threading.Thread(
        target=lambda: enroll_outcomes.append(vault.enroll_asset(str(tmp_path / "x.md"))),
        name="enroll-x",
    )
    enroller.start()
    enroller.join(timeout=_RENDEZVOUS_SECONDS)
    finished_during_pause = not enroller.is_alive()

    release.set()
    renamer.join(timeout=_JOIN_SECONDS)
    enroller.join(timeout=_JOIN_SECONDS)
    # ★ **"这一次测量有效吗"排在四条断言的最前面**：暂停若已过期，
    # 下面几条测的就成了"窗口过期了没有"——极端慢机上会先红在"入册线程没收尾"
    # 上、把仪器盖住（那正是这一族问题的病根）。先报"测量无效"，别让它冒充穿透。
    assert timed_out == [], (
        "暂停窗口先过期了（机器太慢或负载太高）⇒ **这一次测量无效**："
        "请调大 _PAUSE_SECONDS 后重跑，别把它读成入册穿透了临界区"
    )
    assert not renamer.is_alive(), "改名线程没收尾"
    assert not enroller.is_alive(), "入册线程没收尾"
    assert rename_errors == []
    assert enroll_outcomes[0].kind == "enrolled"  # 这一格就是"已经回报成功"

    # 现象本体先断言：回报成功的那一行必须还在；另起一个实例从库里读回来（不是问内存）。
    assert vault.get_by_path("x.md") is not None, "入册的行没了"
    stored = sorted(row["path"] for row in Vault(tmp_path).list())
    assert "x.md" in stored, "库里那行也没了"
    assert _PAUSE_NEW_PATH in stored, "改名那一笔也没了"
    # 再看机制：改名那一段没走完，入册就插不进去。
    assert finished_during_pause is False, "入册在改名暂停期间就跑完了——复合动作不在串行点上"


def test_三条写路各走同一个写事务(tmp_path: Path) -> None:
    """三条复合写路**各自**只开一次写事务（fork / 改名重绑 / 清行）。

    "落索引那一刻"落在**写事务**里（`BEGIN IMMEDIATE` + 同一把 `RLock`），
    观测口是 `VaultStore.write_transaction` 的调用计数：
    每一次动作恰好一次（一次动作 = 一个事务），绕开它就直接破"要么都成、要么都不成"。
    """
    vault = _seed_vault(tmp_path, ("a.md",))
    store = vault._store  # noqa: SLF001 — 观测口
    real_transaction = store.write_transaction
    opens: list[int] = []

    @contextlib.contextmanager
    def counting_transaction() -> Iterator[None]:
        opens.append(1)
        with real_transaction():
            yield None

    store.write_transaction = counting_transaction

    def opens_for(action: Callable[[], object]) -> list[int]:
        opens.clear()
        action()
        return list(opens)

    # 顺序要让每一步的文件都在盘上：先 fork（源文件 a.md 还在）、再改名（只重绑行，
    # 不动文件）、最后清行（只碰索引）。
    source_id = vault.get_by_path("a.md")["id"]
    fork_opens = opens_for(lambda: file_ops._vault_fork(vault, source_id, "d.md"))
    rename_opens = opens_for(lambda: vault.move_row_to_path("a.md", _PAUSE_NEW_PATH))
    delete_opens = opens_for(lambda: file_ops._vault_delete_by_path(vault, _PAUSE_NEW_PATH))

    assert len(fork_opens) == 1, f"fork 不是一次写事务: {fork_opens}"
    assert len(rename_opens) == 1, f"改名重绑不是一次写事务: {rename_opens}"
    assert len(delete_opens) == 1, f"清行不是一次写事务: {delete_opens}"


def test_文件写族不再碰索引的私有口() -> None:
    source_path = Path(file_ops.__file__ or "file_ops.py")
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    offenders = sorted(
        f"{node.attr}（第 {node.lineno} 行）"
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr in _INDEX_PRIVATE_NAMES
    )

    assert offenders == [], f"{source_path.name} 又直接碰了索引的私有口: {offenders}"
