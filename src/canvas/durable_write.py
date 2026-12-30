"""把一份内容原子且耐久地落到磁盘上：写临时文件 → fsync → 替换就位。

Why 单独一个模块、而不是各写者各自实现：这条保证覆盖 **12 类落点**——经它落盘的
**目标件类别**。十二份各自实现就是十二份各自漂移，而**漂移的方向总是变弱**（漏掉一个
fsync 谁也不会发现）。本项目已经为"同一条规则两处口径"付过一次代价（备份区与隔离区
的语义漂移），所以骨架只留一份：写**什么**由调用方的 write_body 决定，写**得住**由这
一份实现保证。

## 口径 = 落点，不是"写者个数"

| 落点（目标件类别） | 调用点 |
|---|---|
| 画布本体（canvas JSON） | `src/canvas/persistence.py` 的 `atomic_write_json` |
| 备份区的隔离快照 | `src/canvas/backup.py` 的 `quarantine_rejected_snapshot` |
| 文本资产的正文文件 | `src/canvas/vault.py` 的 `Vault.create_text_asset` |
| 文本节点的正文文件 | `src/canvas/service.py` 的 `_write_text_file_atomically` |
| 插件存储（`plugin-storage.json`） | `src/canvas/plugin_storage.py` 的 `_persist` |
| 文件采用台账（adopt ledger） | `src/canvas/file_ops.py` 的 `_persist_adopt_operation_ledger` |
| 上传提交台账（journal + ledger） | `src/canvas/upload_commit.py` 的 `_atomic_write_json` |
| 工作流注册表（workflow registry JSON） | `src/canvas/workflow_registry.py` 的 `write` |
| 生成任务台账（generation ledger） | `src/engines/generation_ledger.py` 的 `_write` |
| 生成关机标记（shutdown marker） | `src/engines/generation_shutdown.py` 的 `_write_marker_atomically` |
| 对象信息缓存（object info cache） | `src/engines/object_info_store.py` 的 `_write_record` |
| 提交幂等台账（submit idempotency） | `src/server/routers/submit_idempotency.py` 的 `_write_records` |

资产库名册不在落点之列：它住在 `<ws>/.stardust/index.sqlite`（`vault_store/` 的资产表），
不走 `replace_durably`。

**数法**（按调用点重数；`src/` 每个落点文件恰 1 处调用）：对 `src/` 全量搜
`replace_durably(`，扣除本段文档行与本模块的 `def replace_durably` 行，得
**12 个静态调用点**、跨 12 个源文件：`backup.py` / `file_ops.py` / `persistence.py` /
`plugin_storage.py` / `service.py` / `upload_commit.py` / `vault.py` /
`workflow_registry.py` / `generation_ledger.py` / `generation_shutdown.py` /
`object_info_store.py` / `submit_idempotency.py`。
`tests/` 里另有 **4 处直调**：`tests/canvas/test_persistence.py`、
`tests/canvas/test_backup.py`（经局部别名）、`tests/canvas/test_asset_watcher.py`、
`tests/canvas/test_durable_write.py`；另有 3 处 monkeypatch 引用不算调用。★ 按
`replace_durably` 带词界的数法会漏掉 `test_backup.py` 那个别名——这就是调用点计数
「差 1」的出处。

⚠️ **「使用者」这个口径本身就不对**：它数的是"谁在用"，不是"落什么件"（`vault.py`
一个模块就落着两类件）。清点要按本节口径重数，别把一句提议当成清点结果。

为什么骨架里每一步都不能省：

- 临时文件与目标**同目录** → `os.replace` 才是同一文件系统内的原子操作；
- 替换前 fsync 内容 → 否则崩溃后可能留下"名字对、内容空/半截"的目标；
- 替换后 fsync 目录 → "这次替换发生过"也落盘（Windows 做不到，见 fsync_directory）；
- 失败收掉临时文件 → 残留会积成垃圾，且看起来像一份可用文件；
- 内容 fsync 与"必须是普通文件"的校验放在这里而不是写体里 → 写体没有机会漏
  （留证区之前就漏了 fsync）。
"""

import errno
import os
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

from .constants import (
    DURABLE_COPY_FILE_MODE,
    DURABLE_COPY_TEMP_PREFIX,
    FILE_OPERATION_RETRY_DELAYS_MS,
    TRANSIENT_FILE_OPERATION_ERROR_CODES,
)

# 写体只负责"内容是什么"：往给它的二进制句柄里写。fsync / 替换 / 清理由本模块保证。
#
# Why 二进制而不是文本句柄：文本模式在 Windows 上会把 "\n" 翻成 "\r\n"，落盘的字节
# 就不再是调用方序列化出来的那一串。
DurableWriteBody = Callable[[BinaryIO], None]

# 临时文件名里**不许出现**的目录成分。名字被拼在目标目录上，出现它们就等于把位置
# 交回给调用方——而"同目录"是 os.replace 原子性的前提。
_FORBIDDEN_TMP_NAMES: frozenset[str] = frozenset({".", ".."})
_TMP_NAME_SEPARATORS: tuple[str, ...] = ("/", "\\")


def _tmp_path_for(target_path: Path, tmp_name: str) -> Path:
    """把临时文件名拼到目标目录下，并确认它**没有跑出**这个目录。

    Why 必须校验：`tmp_name` 是调用方给的，而位置是本模块承诺定死的——"临时文件与目标
    同目录"是 `os.replace` 原子性的前提（换个目录就不是同一文件系统，rename 会失败或
    退化成非原子）。带分隔符（`../x`）、就是 `..`、留空、带盘符（Windows 上 `C:x` 会
    把路径整个重置）的名字都会推翻这条保证，而且是在写盘失败最需要它（收尾、留证）
    的那一刻。

    Why 名字三种判据之外还要看**拼出来的路径**：`Path("dir") / ".."` 的 parent 恰好
    **还是** `dir`（pathlib 不折叠 `..`），光看路径判不出这一种；反过来，光看名字里的
    分隔符与点号又判不出 Windows 的盘符重置（`C:x`）。两道都要。
    当前八个调用点传的都是拼出来的名字，这条是给下一个写者立的规矩。
    """
    if not isinstance(tmp_name, str) or tmp_name == "":
        raise ValueError(f"tmp_name must be a non-empty file name, got {tmp_name!r}")
    if any(separator in tmp_name for separator in _TMP_NAME_SEPARATORS):
        raise ValueError(f"tmp_name must not contain a path separator, got {tmp_name!r}")
    if tmp_name in _FORBIDDEN_TMP_NAMES:
        raise ValueError(f"tmp_name must be a real file name, got {tmp_name!r}")
    tmp_path = target_path.parent / tmp_name
    if tmp_path.parent != target_path.parent:
        raise ValueError(
            f"tmp_name must name a file inside {target_path.parent}, got {tmp_name!r}"
        )
    return tmp_path


def fsync_directory(directory: Path) -> None:
    """目录 fsync：让"这次替换发生过"也落到盘上。

    Why 平台守卫必须**提前返回**而不是靠 except 兜住：Windows 上 `os.open(dir, O_RDONLY)`
    真跑直接抛 `PermissionError 13`，Python 无法为目录 fsync。守卫在这里，每次写盘就少
    一次注定失败的打开。

    Why 这一步的失败一律吞掉：它只影响"替换这件事的耐久性"，不影响文件内容的完整性
    （替换本身是 OS 级原子操作）。为它把一次正常写盘变成崩溃，是拿可用性换一个更小的
    风险——残余风险：最坏回退到上一个完整版本，**绝不是损坏的文件**。
    """
    if sys.platform == "win32":
        return
    try:
        dir_fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        # Why 收尾也必须吞：close 会抛 EIO / ENOSPC 一类错误，而它抛的时候
        # `os.replace` **已经落地**了——异常顺着 replace_durably 的清理路径抛给调用方，
        # 于是这次保存被报成"失败"，可磁盘上就是刚写好的新版本。调用方会去重试、去查
        # 磁盘，方向全是错的。吞掉的是"这次替换的耐久性记录"，不是内容。
        try:
            os.close(dir_fd)
        except OSError:
            pass


# 把常量表里的错误码名字翻成 errno 数值。名字写错会当场炸在导入期——
# 这正是想要的：一份静默少一项的重试表，比没有重试更糟。
_TRANSIENT_ERRNOS: frozenset[int] = frozenset(
    getattr(errno, name) for name in TRANSIENT_FILE_OPERATION_ERROR_CODES
)


def _is_transient_file_error(error: BaseException) -> bool:
    """这次失败是"别人暂时占着"还是"真的写不进去"。

    Why 必须区分：EBUSY / EPERM / EACCES 在 Windows 上大多是杀毒、索引器、
    或另一个进程正拿着句柄——**等一会儿就好**。把它们和磁盘满、路径非法
    一视同仁地抛出去，就是以一次没必要的失败结束一次正常的保存。
    """
    return isinstance(error, OSError) and error.errno in _TRANSIENT_ERRNOS


def rename_with_retry(source_path: Path, destination_path: Path) -> None:
    """替换就位；碰到瞬时占用按 [80,200,500,1000]ms 退避重试。

    Why 这条是画布保存路上**唯一一个在 Windows 上真会丢保存**的地方：`os.replace`
    在目标被别的进程短暂占用时会直接 EBUSY/EACCES 抛出来。画布原子写与备份复制
    两条路径都走它。
    """
    delays = FILE_OPERATION_RETRY_DELAYS_MS
    last_error: BaseException | None = None
    for attempt in range(len(delays) + 1):
        try:
            os.replace(source_path, destination_path)
            return
        except OSError as error:
            if not _is_transient_file_error(error) or attempt >= len(delays):
                raise
            last_error = error
            time.sleep(delays[attempt] / 1000)
    raise last_error  # pragma: no cover - 循环必然 return 或 raise


def assert_file_does_not_exist(file_path: Path) -> None:
    """确认目标**不存在**；存在就抛。

    Why 备份复制要这条、而画布原子写不要：画布写是"覆盖我自己的文件"，覆盖正是
    目的；备份复制是"生成一份新的恢复点"，**覆盖掉一份已有的恢复点就是把退路烧了**。
    """
    try:
        os.lstat(file_path)
    except FileNotFoundError:
        return
    raise FileExistsError(f"持久化副本目标已存在：{file_path}")


def create_durable_copy_file(source_path: Path, destination_path: Path) -> None:
    """把 source 复制成一份**全新的** destination，中途不留半成品。

    与 `replace_durably` 的三处不同，各自都有理由：
    1. 目标**必须不存在**——前后各验一次（建临时文件前、替换前）。第二次是防"在
       我们复制这几百毫秒里，别人刚好写了一份"。
    2. 临时文件用 `O_EXCL` 独占创建 + `0600` 权限，不靠 umask。
    3. 临时文件名前缀 `.tmp-copy-`——备份区的清扫扫帚认这个前缀。

    **④处境不同（已记录）**：流式写入的实现在复制完要**重新打开**临时文件才能 fsync
    （流不暴露 fd，得专门为它准备一套打开重试）。Python 能一直拿着写完的那个 fd，
    所以这里在同一句柄上 fsync 再关闭——耐久语义完全相同，且少一次"重新打开一个
    刚写完的文件"（那在 Windows 上本身就可能瞬时失败）。这是语言能力差异，不是
    行为差异。
    """
    directory = destination_path.parent
    temp_path = directory / f"{DURABLE_COPY_TEMP_PREFIX}{uuid.uuid4()}"
    directory.mkdir(parents=True, exist_ok=True)
    try:
        assert_file_does_not_exist(destination_path)
        descriptor = os.open(
            temp_path,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            DURABLE_COPY_FILE_MODE,
        )
        try:
            with open(source_path, "rb") as source_handle, os.fdopen(
                descriptor, "wb", closefd=True
            ) as temp_handle:
                while chunk := source_handle.read(1024 * 1024):
                    temp_handle.write(chunk)
                temp_handle.flush()
                os.fsync(temp_handle.fileno())
        except BaseException:
            # fdopen 接管之后由它关闭；没接管成功的话这里补一刀。
            try:
                os.close(descriptor)
            except OSError:
                pass
            raise
        assert_file_does_not_exist(destination_path)
        rename_with_retry(temp_path, destination_path)
        fsync_directory(directory)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def replace_durably(target_path: Path, write_body: DurableWriteBody, *, tmp_name: str) -> None:
    """把 write_body 写的内容原子、耐久地落到 target_path 上。

    `tmp_name` 由调用方给：名字规则属于调用方（备份区的临时文件要能被前缀清扫认出来，
    画布的临时文件跟随目标名）。但**位置**是本函数定的——同目录是原子性的前提，不给
    调用方改错的机会。这句承诺由 `_tmp_path_for` 当场兑现：带分隔符 / `..` / 留空 /
    带盘符的名字一律 ValueError，而不是被拼出去、把临时文件写到别的目录里。

    失败（含 KeyboardInterrupt / SystemExit）一律先收掉临时文件再抛：半截的临时文件
    只会在目录里积垃圾，失败现场由异常本身带出去。
    """
    target_path = Path(target_path)
    # Why 校验排在动盘之前：名字不合法时不能留下任何痕迹（连建出来的空目录也算）——
    # 拒绝路径本身不该制造垃圾。外部入参先校验再处理。
    tmp_path = _tmp_path_for(target_path, tmp_name)
    # Why 先建父目录：不建的话，"新工作区的第一次保存"直接 FileNotFoundError——
    # 那不是边角，是最常见的第一次。
    target_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(tmp_path, "wb") as handle:
            write_body(handle)
            handle.flush()
            os.fsync(handle.fileno())

        # Why 写完再验一次：写入路径若被预置成符号链接，上面写的是别处，而目录里会留下
        # 一个"看着像目标"的链接。这条对每个写者都成立，所以在这里而不是在某个写体里。
        if not tmp_path.is_file() or tmp_path.is_symlink():
            raise OSError(f"durable write is not a regular file: {tmp_path}")

        # Why 走重试而不是裸 os.replace：见 rename_with_retry 的 Why。
        rename_with_retry(tmp_path, target_path)
        fsync_directory(target_path.parent)
    except BaseException:
        # Why 捕 BaseException 而不是 OSError：KeyboardInterrupt / SystemExit 同样会留下
        # 半截临时文件，而它们恰恰是"写盘被打断"的常见形态。
        tmp_path.unlink(missing_ok=True)
        raise
