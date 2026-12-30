"""资产事件源：原生文件系统事件 → 四道闸之后的画布事件。（存储第 2b 步第 1 包）

本模块只做**前置的那一半**：

| 段 | 本仓实现 |
|---|---|
| 库、选项与订阅 | `watchdog` 的 observer + `AssetWatcher.start` |
| 边界 + 忽略 + 哨兵 + runtime ignore 四道闸 | `handle_raw_event` 的闸链 |
| 忽略谓词（含哨兵后门） | `is_ignored_path` |
| 事件侧哨兵分类 | `classify_sentinel_event_path` |
| 路径归一 | `safe_realpath` |
| runtime ignore 集合 | `is_under_runtime_ignore` / `register_runtime_ignore_dir` |

## 四道闸的顺序（保持，不许改；顺序本身有测试钉着）

```
原生事件
  └─ ① 边界   safeRealpath → 相对工作区；空 / `..` 开头 / 绝对 → 拒（warn）
     └─ ② 忽略  恒定并入的忽略集（含本仓自己的两族；`.stardust/**` 也恒定并入）→ 丢
        └─ ③ 哨兵  basename 是 `pyvenv.cfg` ⇒ **免第 ④ 道**（不免第 ② 道）
           └─ ④ runtime ignore  注册过的虚拟环境目录 → 丢
              └─ ⑤ 已 dispose → 丢
                 └─ 交出去：AssetEvent
```

⚠️ ③ 免的**只是** ④：忽略集是用户可见的"别碰这个目录"的意愿，哨兵例外不翻它
（③ 的判定在 ④ 之前；两处同序）。

## **不做**什么（都是后面几包的事，这里只留接口）

- **不写任何库**：不碰 `vault`、不碰 `reconcile`、不判"这行在不在库里"。事件去哪儿、
  怎么落库是后续入册处理的事；本类的出口只有一个回调 `on_event`。
- **不配对改名**：`pendingRenames` + `(dev, ino)` 查表 + 5.5 s/5 s 两个窗口 = 后续改名处理那一环。
  本模块只把同目录改名的 `moved`（两端都在）如实交出去；跨目录移动内核本来就降级成
  `deleted` + `created`，那是后续删除+新建合并要面对的事实。
- **不做写完成闸**（等价 `awaitWriteFinish`）与**回声抑制**：都是 2b-3，挂点是同一个
  `on_event`。所以本模块看到的半截写入事件会照常交出去——**这是有意行为，不是漏洞**。
  去重同理：本模块**不按路径去重**。真跑一条 `mkdir(parents=True)` + 写子文件会给出
  `added gen/one.md` 一条 + `modified gen/one.md` **两条**（同一次写），所以"按路径去重、
  别按事件条数去重"这条留给 2b-3 的写完成闸。
- **不接启动全扫**（`boot_reconcile_async`，2a 已在）与**不接 server 生命周期**（2b-4）。
- **不做熔断与恢复**（可选包 2b-5）：`watchdog` 的 observer 出错时只会把异常打到
  `observer` 自己的 logger 上，本模块不接管。

## 本实现的取舍

- **`moved` 是本仓新增的一种 kind**（另三条入口是 `add`/`change`/`unlink`，改名
  靠两端路径配对推出来）。理由：`watchdog` 原生给同目录改名一条带两端的事件
  ，把它压成"删除 + 新建"再让下游反推是白扔信息。
  `moved` 过闸**只按源端**（`src`）；目标端在工作区外时 `dest` 留 `None`，**不**自己
  发明"降级成删除"——口径留给后续处理件。
- **目录事件要我们自己丢**：
  `watchdog` 把 `Dir*Event` 一起交出来（`event.is_directory`），所以这一刀在这里。
- **忽略是在 handler 里做的**：`watchdog` 没有"在源头挡住看不见"的等价选项
  ⇒ 我们一定看得见才知道要丢。**判定结果按同一套判据**（见下面那条注）。
- 两端盘符不同时，`os.path.relpath` 会抛 `ValueError` ——
  兜住并同样拒掉（回一条绝对路径，由第一道闸按"是绝对路径"拒），结果一致。
- **`\\\\?\\` 前缀要先剥掉**（`strip_windows_extended_prefix`）：CPython 的 `realpath` 会吐
  这个形式（真跑踩到一次）。不剥的话它会被第一道闸当成"另一个盘"拒掉——
  那是个静默漏子，细节在那个常量的注释里。
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from watchdog.events import (
    EVENT_TYPE_CREATED,
    EVENT_TYPE_DELETED,
    EVENT_TYPE_MODIFIED,
    EVENT_TYPE_MOVED,
    FileSystemEvent,
    FileSystemEventHandler,
)
from watchdog.observers import Observer
from watchdog.observers.api import BaseObserver

from .media_node import to_posix_relative
from .vault_reconcile import (
    CONDA_META_DIRNAME,
    PYVENV_SENTINEL_FILENAME,
    SENTINEL_CONDA_ENV,
    SENTINEL_PYTHON_VENV,
    load_ignore_patterns,
    make_ignore_matcher,
)

logger = logging.getLogger("canvas.asset_watcher")

# ── 归一化后的四种 kind（三个文件事件入口 + watchdog 的原生改名）──

KIND_ADDED: Final = "added"
KIND_MODIFIED: Final = "modified"
KIND_DELETED: Final = "deleted"
KIND_MOVED: Final = "moved"

# 原生事件类型 → 我们的 kind。**不用 isinstance 判**：`FileMovedEvent` 与 `DirMovedEvent`
# 都挂在 `FileSystemMovedEvent` 底下，而 `Dir*Event` 与 `File*Event` 是**平行**的两支
# （按 MRO）——按 `event_type` 这个字符串判，增删类都不受影响。
# `closed` / `opened` 故意不在表里：不知道是什么的事件，唯一安全的动作是当它没发生。
NATIVE_EVENT_TYPE_TO_KIND: Final[dict[str, str]] = {
    EVENT_TYPE_CREATED: KIND_ADDED,
    EVENT_TYPE_MODIFIED: KIND_MODIFIED,
    EVENT_TYPE_DELETED: KIND_DELETED,
    EVENT_TYPE_MOVED: KIND_MOVED,
}

# 相对路径里那个"父目录"记号（`..`）。判据是 `relative.startsWith("..")`，
# 副作用是工作区根下一个**名字以 `..` 开头**的目录也会被拒——这是刻意的，且拒的方向是
# 安全的那一侧（同一句判据在入册那一侧也保持，见 `vault.py` 的 `_enroll` 的路径判据）。
PARENT_SEGMENT: Final = ".."

# Windows 的"扩展长度路径"前缀。**本仓新增的一道清洗**（CPython 的 `realpath` 会吐
# 这个形式）：
#
# 真机踩到过一次——`C:\...\ws\canvas.json.tmp-<随机后缀>` 这种"正在被 `os.replace` 换掉的
# 临时名"上，`safe_realpath` 回了一串 `\\?\C:\...\ws\canvas.json.tmp-<随机后缀>`
# （原始记录见下方常量注释）。后果**不轻**：`os.path.relpath` 拿 `\\?\C:` 与 `C:`
# 一比就抛 `ValueError`（盘符不同），于是这条事件被判成"在工作区外"——**在第一道闸
# 上被静默丢掉**。临时件被丢不影响正确性（它本来就该被忽略族拦），但同一个漏子出现在
# 资产路径上就是"删了看不见"。
#
# Why 在**两侧**都清洗：`\\?\` 是合法的 Windows 路径形式，别处（原生 API、
# `GetFinalPathNameByHandle`、别的库）交出来的路径可能就带它。只清洗一侧 = 把
# "比得上比不上"押在对面不给这种输入上。
WINDOWS_EXTENDED_PREFIX: Final = "\\\\?\\"
WINDOWS_EXTENDED_UNC_PREFIX: Final = "\\\\?\\UNC\\"


def strip_windows_extended_prefix(path: str) -> str:
    """`\\\\?\\C:\\x` → `C:\\x`；`\\\\?\\UNC\\srv\\share` → `\\\\srv\\share`。其余原样。

    只剥前缀、不做别的规范化：调用方（`safe_realpath` 与第一道闸）各自还需要自己的
    归一，这一层只保证"同一条路径在两种写法下比得上"。
    """
    if path.startswith(WINDOWS_EXTENDED_UNC_PREFIX):
        return "\\\\" + path[len(WINDOWS_EXTENDED_UNC_PREFIX) :]
    if path.startswith(WINDOWS_EXTENDED_PREFIX):
        return path[len(WINDOWS_EXTENDED_PREFIX) :]
    return path


def safe_realpath(path: str | os.PathLike[str]) -> str:
    """`fs.realpath`，但**路径不存在时也尽量给出一串可用路径**。（`safeRealpath`）

    Why 不直接用 `os.path.realpath`：它**不抛**，尽力而归；而这里要的行为恰好相反——
    要"解不出来就退回原样"。三条分支：

    1. 解得出 → 用解出来的（符号链接、短名、junction 全在这一步落地）；
    2. 抛的是 `ENOENT` → **解父目录**再拼回 basename（事件到了文件已经没了是常态：
       临时件 4 ms 就没了、`unlink` 之后才轮到本仓处理）；
    3. 其余错误（`EACCES`/`ENOTDIR`/…）、以及父目录也解不出来 → 退回 `abspath`。

    第 2 条是这一整个函数存在的理由：**没有它，删除事件会退到 `abspath`**，于是同一份
    文件"活着时"与"删掉后"给出两条不同的相对路径——库里那行的 `path` 就再也对不上了。

    四个出口都多一道 `strip_windows_extended_prefix`：CPython 的 `realpath`
    会吐 `\\\\?\\` 形式（真跑踩到一次，见 `WINDOWS_EXTENDED_PREFIX` 的注释）。
    """
    absolute = strip_windows_extended_prefix(os.path.abspath(os.fspath(path)))
    try:
        return strip_windows_extended_prefix(os.path.realpath(absolute, strict=True))
    except FileNotFoundError:
        pass  # 只有"文件自己不在"才值得往父目录上试
    except (OSError, ValueError) as error:
        logger.debug("[AssetWatcher] realpath failed, using resolved path: %s (%s)", absolute, error)
        return absolute
    try:
        real_parent = strip_windows_extended_prefix(
            os.path.realpath(os.path.dirname(absolute), strict=True)
        )
    except (OSError, ValueError) as error:
        logger.debug(
            "[AssetWatcher] realpath of parent failed, using resolved path: %s (%s)", absolute, error
        )
        return absolute
    return os.path.join(real_parent, os.path.basename(absolute))


@dataclass(frozen=True)
class SentinelEventClass:
    """事件侧认出的哨兵：`{kind, envRoot}`。

    与 `detect_sentinel`（收目录、只回 kind）不是同一个函数：这边收的是**一条事件路径**，
    所以还得把"环境根"从路径里切出来——注册进 runtime ignore 的正是它。
    """

    kind: str
    env_root: str


def classify_sentinel_event_path(posix_relative: Any) -> SentinelEventClass | None:
    """这条事件路径是不是一个哨兵。（`classifySentinelEventPath`）

    认两种：

    | 类型 | 判据 | 环境根 |
    |---|---|---|
    | `python-venv` | basename 是 `pyvenv.cfg`（**文件**） | 它的父目录，且父目录不能是 `.` |
    | `conda-env` | 路径里出现 `conda-meta` **段**，且**不在第一段** | 那一段之前的所有段 |

    Why 父目录为 `.` 时回 `None`：`.stardust` 式的假想——工作区根自己不是"一个虚拟环境"，
    把根注册进 runtime ignore 等于把整个工作区静音。
    """
    if not isinstance(posix_relative, str) or not posix_relative:
        return None
    if os.path.basename(posix_relative) == PYVENV_SENTINEL_FILENAME:
        env_root = os.path.dirname(posix_relative)
        if env_root and env_root != ".":
            return SentinelEventClass(kind=SENTINEL_PYTHON_VENV, env_root=env_root)
        return None
    segments = posix_relative.split("/")
    conda_index = segments.index(CONDA_META_DIRNAME) if CONDA_META_DIRNAME in segments else -1
    if conda_index > 0:
        env_root = "/".join(segments[:conda_index])
        if env_root:
            return SentinelEventClass(kind=SENTINEL_CONDA_ENV, env_root=env_root)
    return None


@dataclass(frozen=True)
class AssetEvent:
    """归一化之后的一条资产事件：`(kind, posix_rel, abs, dest?)`。

    - `posix_relative` / `absolute_path`：**过完闸的源端**。两个值都要给——相对那一个
      是库的键（`vault` 的 `path` 列只存 posix 相对路径，`getByPath` 是精确匹配），
      绝对那一个是 stat 用的。让调用方自己换算 = 多一处换算就多一次算错的机会。
    - `dest_*`：只有 `moved` 才有，且**目标端也必须在工作区内**才给（否则留 `None`）。
    """

    kind: str
    posix_relative: str
    absolute_path: str
    dest_posix_relative: str | None = None
    dest_absolute_path: str | None = None


class _EventBridge(FileSystemEventHandler):
    """`watchdog` 的回调接口 → 本类的 `handle_raw_event`。

    薄到只剩一句：所有判断都在 `AssetWatcher` 里（回调层只做转发）。**这里不转发到 `on_event`**：出口在闸链尾巴上
    （`_emit`），这一层只负责"原生事件进来了"与"处理它别把 emitter 线程带崩"。
    """

    def __init__(self, watcher: AssetWatcher) -> None:
        self._watcher = watcher

    def on_any_event(self, event: FileSystemEvent) -> None:
        try:
            self._watcher.handle_raw_event(event)
        except Exception:  # noqa: BLE001 —— 回调里抛出去会打断 emitter 线程
            # 一条事件处理炸了不能把监听器带走。收成日志是这里的处置。
            logger.error(
                "[AssetWatcher] handling raised, event dropped: %s", getattr(event, "src_path", None),
                exc_info=True,
            )


class AssetWatcher:
    """工作区监听器：原生事件 → 四道闸 → `AssetEvent`。**不写任何库。**

    用法（2b-4 的接线形状）：

    ```python
    watcher = AssetWatcher(workspace_dir, on_event=lambda event: ...)
    watcher.start()      # 起线程（非阻塞）
    ...
    watcher.stop()       # 停 + 等在飞事件跑完
    ```
    """

    def __init__(
        self,
        workspace_dir: str | os.PathLike[str],
        on_event: Callable[[AssetEvent], None],
        *,
        ignore_patterns: Sequence[str] | None = None,
        observer_factory: Callable[[], BaseObserver] = Observer,
    ) -> None:
        """
        `ignore_patterns` 不给就按工作区现场加载（`load_ignore_patterns`：默认集 58 条 +
        `.stardust/asset-ignore` 覆盖），**再恒定并入**本仓自己的两族（`make_ignore_matcher`
        里做；★P7 更正：原写"三族"——第一族"索引文件自己"随换底退休，索引今天住
        `<ws>/.stardust/`，由同一支里的 `STARDUST_DIR_GLOB` 盖住，见 `vault_reconcile.py` 模块 docstring）。
        给这一个参数是给测试用的：拿一个空集就能把"哪些是恒定那一支"单独问出来。
        """
        self.workspace_dir = os.path.abspath(os.fspath(workspace_dir))
        # Why 先把工作区自己解一次 realpath 并**存下来**：事件路径每一步都要与它比
        # （启动时算一次）。每次都现算的话，
        # 工作区路径自己带符号链接时"比它自己"会前后不一致。
        self.real_workspace_dir = safe_realpath(self.workspace_dir)
        self._on_event = on_event
        self._observer_factory = observer_factory
        self._observer: BaseObserver | None = None
        self._disposed = False
        self._runtime_ignore_dirs: set[str] = set()
        patterns: Iterable[str] = (
            load_ignore_patterns(self.workspace_dir)
            if ignore_patterns is None
            else ignore_patterns
        )
        # 忽略集只编译一次（一个工作区几千个文件，每个事件都重编译是白烧 CPU）。
        self._is_ignored_path = make_ignore_matcher(list(patterns))

    # ── 生命周期 ─────────────────────────────────────────────────

    def start(self) -> None:
        """起监听（非阻塞）。`recursive=True` 覆盖整棵工作区。

        Why 用 `schedule` + `start` 而不是 `watchdog.observers.polling`：Windows 上
        `Observer` 就是 `WindowsApiObserver`（内核级 `ReadDirectoryChangesW`），
        不是轮询——真跑跨进程写进来照样看得见。轮询那一档只在网络盘上才
        需要考虑（网络盘未测）。
        """
        if self._observer is not None:
            return
        if self._disposed:
            raise RuntimeError("AssetWatcher.stop() 之后不能再 start（dispose 是终态）")
        observer = self._observer_factory()
        observer.schedule(_EventBridge(self), self.workspace_dir, recursive=True)
        observer.start()
        self._observer = observer

    def stop(self) -> None:
        """停监听并**等 emitter 线程跑完**。

        Why `join()` 就等于"等在飞事件"：`watchdog` 是在 emitter 线程里**同步**调
        我们的 handler 的，线程结束了 = 没有正在跑的 handler 了。

        ⚠️ **2b-4 更正**：这句话只对"事件直接进门"的接法成立。真链上，被写完成闸按住的
        事件是**从定时器线程**放行的（2b-3），`join()` 等不到它 ⇒ 这一层只是一半，另一半
        要在接线方做（`server/entry.py` 的 `WatcherSubscription._drain_in_flight`）。
        两件合起来才算完成停机的语义。

        Why 是**终态**：停过之后一切事件
        全丢。要重开就再造一个——比让一个停过的对象复活安全。
        """
        observer = self._observer
        self._disposed = True
        if observer is None:
            return
        self._observer = None
        observer.stop()
        observer.join()

    def is_alive(self) -> bool:
        """监听线程还在跑吗（`start` 过且 `stop` 过之后为 `False`）。"""
        observer = self._observer
        return observer is not None and observer.is_alive()

    # ── runtime ignore（哨兵目录）────────────────────────────────

    @property
    def runtime_ignore_dirs(self) -> frozenset[str]:
        """当前被 runtime ignore 盖住的目录（工作区相对 posix）。给了副本，改不动内部。"""
        return frozenset(self._runtime_ignore_dirs)

    def register_runtime_ignore_dir(self, posix_relative: Any) -> bool:
        """把一个目录记录进 runtime ignore。（`registerRuntimeIgnoreDir`）

        拒 falsy 与 `"."`：**收下 `"."` 等于把整个工作区静音**。带斜杠的名字也拒——
        不是目录名，收进去会把"精确或前缀"那条判据变成一条永远不命中的模式。
        回"这次是不是新记录的"，调用方拿它决定要不要打那一条 warn。
        """
        if not isinstance(posix_relative, str) or not posix_relative:
            return False
        if posix_relative == "." or posix_relative.endswith("/"):
            return False
        if posix_relative in self._runtime_ignore_dirs:
            return False
        self._runtime_ignore_dirs.add(posix_relative)
        return True

    def unregister_runtime_ignore_dir(self, posix_relative: Any) -> bool:
        """把一个目录移出 runtime ignore。（反注册）

        回"这次真的删掉了吗"——调用方拿它决定要不要打那条 "subsequent adds will resume
        normal enrollment"。**谁在什么时候调它**（`pyvenv.cfg` 被删）是后续处理件的 handler。
        """
        if not isinstance(posix_relative, str) or not posix_relative:
            return False
        if posix_relative not in self._runtime_ignore_dirs:
            return False
        self._runtime_ignore_dirs.discard(posix_relative)
        return True

    def is_under_runtime_ignore(self, posix_relative: Any) -> bool:
        """精确相等，或前缀 `dir + "/"`。（`isUnderRuntimeIgnore`）

        ⚠️ 前缀必须带那个斜杠：写成裸 `startswith(dir)` 会把 `toolkit2/` 当成
        `toolkit/` 的子目录吞掉。
        """
        if not isinstance(posix_relative, str) or not posix_relative:
            return False
        for directory in self._runtime_ignore_dirs:
            if posix_relative == directory:
                return True
            if posix_relative.startswith(directory + "/"):
                return True
        return False

    def is_ignored_path(self, posix_relative: Any) -> bool:
        """第二道闸的判据（**本仓自己的两族**与 `.stardust/**` 也在这条路上，见 `make_ignore_matcher`）。"""
        return self._is_ignored_path(posix_relative)

    # ── 事件入口 ─────────────────────────────────────────────────

    def handle_raw_event(self, event: FileSystemEvent) -> AssetEvent | None:
        """一条原生事件过四道闸，过不去就回 `None`。（`handleEvent`）

        公开是给测试与 2b-4 的注入面（生产路径由 watchdog 的 emitter 线程调）。
        返回 `None` 有五种原因：不是资产事件类型 / 是目录 / 在工作区外 / 被忽略 /
        在 runtime ignore 里——**都不抛**，一条事件的死活不该影响监听器本身。
        """
        kind = NATIVE_EVENT_TYPE_TO_KIND.get(getattr(event, "event_type", ""))
        if kind is None:
            logger.debug("[AssetWatcher] unknown event type dropped: %r", event)
            return None
        # ⚠️ 目录事件一律丢。放在**边界之前**是有意的：
        # 目录的路径既不该打 warn 也不该进忽略判定，它不是"被拒"，它是"不适用"。
        if event.is_directory:
            return None

        source_channel = self._channel(event.src_path, warn_outside=True)
        if source_channel is None:
            return None
        posix_relative, absolute_path = source_channel

        if self._is_ignored_path(posix_relative):
            return None

        is_sentinel_file = os.path.basename(posix_relative) == PYVENV_SENTINEL_FILENAME
        if not is_sentinel_file and self.is_under_runtime_ignore(posix_relative):
            return None

        if self._disposed:
            return None

        if kind != KIND_MOVED:
            return self._emit(AssetEvent(kind=kind, posix_relative=posix_relative, absolute_path=absolute_path))

        # 改名：目标端**只作为携带数据**，不参与闸门。
        # Why：四道闸全部作用于"一条事件路径"，而改名是两跳；拿两端一起判就得
        # 凭空发明一套"目标端被忽略/在工作区外时算不算整条事件被拒"的语义——本模块没有这
        # 一格，不造。目标端在工作区外或过不了闸时留 `None`。
        destination = self._channel(getattr(event, "dest_path", ""), warn_outside=False)
        return self._emit(
            AssetEvent(
                kind=kind,
                posix_relative=posix_relative,
                absolute_path=absolute_path,
                dest_posix_relative=None if destination is None else destination[0],
                dest_absolute_path=None if destination is None else destination[1],
            )
        )

    def _emit(self, event: AssetEvent) -> AssetEvent:
        """交出去：过完五道之后唯一的出口。

        Why 出口在闸链内部而不是让调用方拿返回值再转发：**"过闸"与"交出去"必须是一次
        动作**。分成两步的话，多一个调用方就多一次"忘了转发"的机会——而且那种漏是静默的
        （监听器活着、事件一条不到），最难查的一类。
        """
        self._on_event(event)
        return event

    # ── 内部：第一道闸与路径换算 ─────────────────────────────────

    def _channel(self, raw_path: Any, *, warn_outside: bool) -> tuple[str, str] | None:
        """一条原生路径 → `(posix 相对, 绝对)`；不在工作区里就回 `None`。

        `warn_outside` 只有**源端**才给 `True`：目标端在工作区外是合法情形（文件被移
        出去），那不是"拒了一条事件"，给它也打 warn 会变成噪声。
        非字符串 / 空串一律按"没有这条路径"处理——`watchdog` 的 `dest_path` 在没有目标
        端时**真跑就是空串**（不是 `None`，也不是抛异常）。
        """
        if not isinstance(raw_path, str) or not raw_path:
            return None
        real_event_path = safe_realpath(raw_path)
        try:
            relative = os.path.relpath(real_event_path, self.real_workspace_dir)
        except ValueError:
            # 只有 Windows 的跨盘符会走到这里：回一条绝对路径，
            # 接着被"是绝对路径"那条拒掉。同一个结果，两种表达方式。
            relative = real_event_path
        # Why 判一级 `..` 而不是解完再看：判据就是前缀（同一句判据在入册
        # 那一侧也保持，见 `vault.py` 的 `_enroll` 的路径判据）。Python 这边 `relpath` 在"就是工作区
        # 自己"时回 `"."`，另一侧回**空串**——两个都得拒。
        if not relative or relative == "." or relative.startswith(PARENT_SEGMENT) or os.path.isabs(relative):
            if warn_outside:
                logger.warning(
                    "[AssetWatcher] event outside workspace, rejected: %s (resolved=%s)",
                    raw_path,
                    real_event_path,
                )
            return None
        # 拼法借用入册那一侧同一条判据（`to_posix_relative`）：库的 `path` 列存的就是它，
        # 事件这一侧若自己拼一遍，同一个文件在两边可能差一个分隔符，`getByPath` 就静默查不到。
        return to_posix_relative(self.real_workspace_dir, real_event_path), real_event_path


__all__ = [
    "KIND_ADDED",
    "KIND_DELETED",
    "KIND_MODIFIED",
    "KIND_MOVED",
    "NATIVE_EVENT_TYPE_TO_KIND",
    "PARENT_SEGMENT",
    "WINDOWS_EXTENDED_PREFIX",
    "WINDOWS_EXTENDED_UNC_PREFIX",
    "AssetEvent",
    "AssetWatcher",
    "SentinelEventClass",
    "classify_sentinel_event_path",
    "safe_realpath",
    "strip_windows_extended_prefix",
]
