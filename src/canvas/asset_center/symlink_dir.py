"""symlink-dir 链的同步实现——链接替换半面（路径归一、rimraf、覆盖改名、
链接创建与复用判定）。

对外符号：`better_path_resolve`、`rimraf`、`rename_overwrite`、
`temp_path` / `swap_rename`、`resolve_src_on_win_junction` /
`resolve_src_on_true_symlink`、`symlink_dir`、
`is_existing_symlink_up_to_date`、`force_symlink`。

**本实现的范围与取舍**：

- `createSymlinkSync` / `createTrueSymlinkSync` / `createJunctionSync` 同步三件
  **不建**——物化链零调用（全文件 grep：只有定义处），死代码照同一口径=空转（M6-c 对
  `UploadBlobQueryDto` 同一判据）。
- `renameOverwrite` 的 EPERM 重试退避用 `time.monotonic()` + 10ms 递增——
  **判据是同一量纲**（60s 上限、每轮 +10ms、封顶 100ms），不依赖墙钟计时器。
- `swapRename` 的 `rimraf(temp).catch(() => {})` 是**异步 fire-and-forget**——本
  模块是同步实现（整个 M6-d 服务层与 M6-b/c 同一口径），同步调用 + 吞错，可观测
  结果一致（临时目录清理成功与否都不出网）。
- junction 的 `readlink` 形状：Node 剥掉 `\\\\?\\` 前缀与尾分隔符，Python 原样回
  （探针核过两侧）——`_js_readlink` 剥成 Node 形状
  （`isExistingSymlinkUpToDate` 依赖它）；junction 指向盘根的剥尾边界未核。

**真机语义（探针，本机 Windows 11 / Python 3.14）**：

- `os.symlink(target_is_directory=True)` 无特权时抛 **winerror 1314**
  （ERROR_PRIVILEGE_NOT_HELD、errno 22）= Node 侧的 `EPERM`——兜底链的判据；
- `os.path.islink(junction)` = **False**（`isjunction` = True）；Node
  `lstat().isSymbolicLink()` 把 junction 折进 symlink——本模块判"链接"一律
  `islink or isjunction`；
- `shutil.rmtree` 对 junction **拒删**（"Cannot call rmtree on a symbolic link"）
  ——`_rm_once` 必须先把链接档在递归之外（Node `fs.rm(recursive)` 同一判据：只删链接
  不穿目标，探针确认目标完好）。
"""

from __future__ import annotations

import errno
import os
import secrets
import shutil
import time
from typing import Any, Callable, Mapping

from canvas.asset_center.helpers import js_path_resolve

# ERROR_PRIVILEGE_NOT_HELD：Node 在 Windows 上把真符号链接失败映射成 EPERM，
# Python 原样抛 winerror 1314（errno 22）——探针核过。
_WIN_ERROR_PRIVILEGE_NOT_HELD = 1314

# Node `fs.rm` 的 maxRetries 对这几类瞬态错误重试（传的 3）
_RM_RETRYABLE_CODES = ("EBUSY", "EMFILE", "ENFILE", "ENOTEMPTY", "EPERM")
_RM_RETRY_DELAY_SECONDS = 0.1

# errno → Node 错误码（renameOverwrite / forceSymlink / wireWorkspace 的 switch 判据）。
# 注意：**没有** "EACCESS"——上游把 EACCES 拼成了 EACCESS，
# 那一格是永假分支，保持"不匹配"而不是造一个永远不出现的码。
_ERRNO_TO_NODE_CODE: dict[int, str] = {
    errno.ENOENT: "ENOENT",
    errno.EEXIST: "EEXIST",
    errno.EISDIR: "EISDIR",
    errno.EPERM: "EPERM",
    errno.EACCES: "EACCES",
    errno.ENOTEMPTY: "ENOTEMPTY",
    errno.ENOTDIR: "ENOTDIR",
    errno.EXDEV: "EXDEV",
    errno.EBUSY: "EBUSY",
    errno.EMFILE: "EMFILE",
    errno.ENFILE: "ENFILE",
}

# 真符号链接失败的判据：Windows = winerror 1314（Node 的 EPERM）；POSIX = errno EPERM。
def _is_symlink_privilege_error(error: OSError) -> bool:
    return getattr(error, "winerror", None) == _WIN_ERROR_PRIVILEGE_NOT_HELD or (
        error.errno == errno.EPERM
    )


def _js_errno_code(error: BaseException) -> str | None:
    """OSError → Node 风格的 err.code（非 OSError 回 None = JS 的 `err.code` 是
    undefined——switch 落到 default 抛）。

    ⚠️ winerror 1314（ERROR_PRIVILEGE_NOT_HELD）单独映射：Node 在 Windows 上把
    真符号链接失败映射成 `EPERM`（探针核过），Python 原样抛 winerror 1314 而
    errno 是 22（EINVAL）——不单独映射的话这一格会落进 default 抛（行为不变、
    但码丢了）。
    """
    if isinstance(error, OSError):
        if getattr(error, "winerror", None) == _WIN_ERROR_PRIVILEGE_NOT_HELD:
            return "EPERM"
        return _ERRNO_TO_NODE_CODE.get(error.errno)
    return None


def _is_link_path(path: str) -> bool:
    """Node `lstat().isSymbolicLink()` 的对应物：**junction 也折进 symlink**
    （Python 的 islink 对 junction 是 False——探针核过）。"""
    return os.path.islink(path) or os.path.isjunction(path)


def _js_readlink(path: str) -> str:
    """Node `fs.readlink` 形状的 readlink：junction 剥 `\\\\?\\` 前缀与尾分隔符
    （Node/libuv 与 Python 的 readlink 形状不同——探针核过：Node 回
    `C:\\…\\pool`，Python 回 `\\?\\C:\\…\\pool\\`）。"""
    target = os.readlink(path)
    if os.path.isjunction(path):
        if target.startswith("\\\\?\\"):
            target = target[len("\\\\?\\") :]
        target = target.rstrip("\\/")
    return target


# ── better-path-resolve（winResolve）─────────────────────────────────


def better_path_resolve(path: str) -> str:
    """`winResolve`：盘符大写化 + 裸盘符原样回 + `path.resolve`。

    三个分支保持（IS_WINDOWS 恒真——本机/主战场是 Windows；POSIX 侧走
    `path.resolve`，见模块 docstring 的差异表）：

    1. `p[1] === ":"` 且首字符不是 A-Z → 首字符大写（"c:\\x" → "C:\\x"）；
    2. 整串以 ":" 结尾 → **原样回**（"c:" → "C:"，不 resolve 成每盘当前目录）；
    3. 其余走 `path.resolve`（`js_path_resolve`，M6-c 已建）。
    """
    if not isinstance(path, str):
        # 非字符串先折成字符串（ToString），再走 resolve
        return js_path_resolve(str(path))
    if len(path) > 1 and path[1] == ":":
        first = path[0]
        if not ("A" <= first <= "Z"):
            path = first.upper() + path[1:]
    if path.endswith(":"):
        return path
    return js_path_resolve(path)


# ── rimraf ──────────────────────────────────────────────────────


def _rm_once(path: str, recursive: bool, force: bool) -> None:
    """一次删除尝试（Node `fs.rm` 的内层语义）。

    Why 链接档在递归之外：Node 的 rimraf 对 symlink/junction **只删链接不穿目标**
    （lstat 判链接 → unlink；探针确认目标文件完好）；Python 的 `shutil.rmtree`
    3.14 对 junction 直接拒删（"Cannot call rmtree on a symbolic link"）。把两者
    混进同一个递归会删掉链接指向的真目录——那正是 removeMaterializeLink 注释
    警告的"穿 junction 删派生目录"事故。
    """
    if _is_link_path(path):
        try:
            os.unlink(path)
        except OSError as error:
            if force and _js_errno_code(error) == "ENOENT":
                return
            raise
        return
    if os.path.isdir(path):
        if recursive:
            # force：只吞"不存在"（Node force 只忽略 ENOENT，其余照抛）
            def _onexc(function: Any, target: str, excinfo: Any) -> Any:
                if _js_errno_code(excinfo[1]) == "ENOENT" and force:
                    return None
                raise excinfo[1]

            shutil.rmtree(path, onexc=_onexc)
            return
        os.rmdir(path)
        return
    try:
        os.unlink(path)
    except OSError as error:
        if force and _js_errno_code(error) == "ENOENT":
            return
        raise


def _rm(path: str, recursive: bool, force: bool, max_retries: int = 0) -> None:
    """Node `fs.rm(p, {recursive, force, maxRetries})` 的对应物（rimraf 与
    deleteEntityGlobal / removeMaterializeLink 共用）。"""
    attempt = 0
    while True:
        try:
            _rm_once(path, recursive, force)
            return
        except OSError as error:
            code = _js_errno_code(error)
            if force and code == "ENOENT":
                return
            if attempt < max_retries and code in _RM_RETRYABLE_CODES:
                attempt += 1
                time.sleep(_RM_RETRY_DELAY_SECONDS * attempt)
                continue
            raise


def rimraf(path: str) -> None:
    """`rimraf`：rm(recursive, force, maxRetries=3)，ENOENT 回空。"""
    try:
        _rm(path, recursive=True, force=True, max_retries=3)
    except OSError as error:
        if _js_errno_code(error) == "ENOENT":
            return
        raise


# ── rename-overwrite ─────────────────────────────────────────────


def temp_path(path: str) -> str:
    """`tempPath`：`<path>_<pid 十六进制>_<4 随机字节十六进制>`。"""
    return f"{path}_{os.getpid():x}_{secrets.token_hex(4)}"


def swap_rename(old_path: str, new_path: str) -> None:
    """`swapRename`：newPath 先挪去临时名，oldPath 占位；
    失败把临时名挪回来。"""
    temp = temp_path(new_path)
    os.rename(new_path, temp)
    try:
        os.rename(old_path, new_path)
    except OSError:
        try:
            os.rename(temp, new_path)
        except OSError:
            pass
        raise
    # 清理是 fire-and-forget：同步实现为"调用 + 吞错"，可观测结果一致
    # （清理失败也不出网）。
    try:
        rimraf(temp)
    except OSError:
        pass


def _copy2(source: str, target: str) -> None:
    """fs-extra `copy`（renameOverwrite 的 EXDEV 分支）：文件按字节拷、
    目录递归拷。"""
    if os.path.isdir(source) and not _is_link_path(source):
        shutil.copytree(source, target)
    else:
        shutil.copyfile(source, target)


def rename_overwrite(old_path: str, new_path: str, retry: int = 0) -> None:
    """`renameOverwrite`。

    Why 递归调用都带 `retry`（已自增过）：自增在 catch 第一行
    ——重试上限 3 次是**整条递归链**共用的预算，不是每层各自 3 次。
    """
    try:
        os.rename(old_path, new_path)
    except OSError as error:
        retry += 1
        if retry > 3:
            raise
        code = _js_errno_code(error)
        if code in ("ENOTEMPTY", "EEXIST", "ENOTDIR"):
            try:
                swap_rename(old_path, new_path)
            except OSError:
                rimraf(new_path)
                os.rename(old_path, new_path)
        elif code in ("EPERM", "EACCESS", "EBUSY"):
            # Windows 杀毒/占用：rimraf 掉目标后带退避重试。
            # "EACCESS" 是上游的拼写错误标签（真实码是 EACCES），保持永假。
            try:
                rimraf(new_path)
            except OSError:
                pass
            start = time.monotonic()
            backoff = 0.0
            last_error = error
            while (
                time.monotonic() - start < 60
                and _js_errno_code(last_error) in ("EPERM", "EACCESS", "EBUSY")
            ):
                time.sleep(backoff)
                try:
                    os.rename(old_path, new_path)
                    return
                except OSError as retry_error:
                    last_error = retry_error
                if backoff < 0.1:
                    backoff += 0.01
            raise last_error
        elif code == "ENOENT":
            # 目标目录还不存在：先确认 oldPath 真在（不在就抛原 ENOENT），建目录重试
            try:
                os.stat(old_path)
            except OSError as stat_error:
                if _js_errno_code(stat_error) == "ENOENT":
                    raise stat_error
            os.makedirs(os.path.dirname(new_path), exist_ok=True)
            rename_overwrite(old_path, new_path, retry)
        elif code == "EXDEV":
            # 跨卷 rename 不可用：清目标 → 拷 → 删源
            try:
                rimraf(new_path)
            except OSError as rimraf_error:
                if _js_errno_code(rimraf_error) != "ENOENT":
                    raise rimraf_error
            _copy2(old_path, new_path)
            rimraf(old_path)
        else:
            raise


# ── symlink-dir ───────────────────────────────────────────────────


def resolve_src_on_win_junction(source: str) -> str:
    """`resolveSrcOnWinJunction`：junction 目标 = 源 + 尾反斜杠。"""
    return f"{source}\\"


def resolve_src_on_true_symlink(source: str, destination: str) -> str:
    """`resolveSrcOnTrueSymlink`：真符号链接存**相对**目标。

    ⚠️ 跨盘边界：JS `path.relative` 跨盘回一个"看着相对"的串（`..\\D:\\x`），
    Python `os.path.relpath` 抛 ValueError。本机真 symlink 恒 1314 失败走 junction
    （绝对目标），此分支只在有特权的跨盘机器上可见——回落绝对源。
    """
    try:
        return os.path.relpath(source, os.path.dirname(destination))
    except ValueError:
        return source


def _create_true_symlink(target: str, path: str) -> None:
    """`createTrueSymlinkAsync`：fs.symlink(相对目标, path, "dir")。"""
    os.symlink(
        resolve_src_on_true_symlink(target, path), path, target_is_directory=True
    )


def _create_junction(target: str, path: str) -> None:
    """`createJunctionAsync`：fs.symlink(源+尾反斜杠, path,
    "junction")——Python 3.12+ 的 `_winapi.CreateJunction`（同一 Win32 调用族）。"""
    import _winapi

    _winapi.CreateJunction(resolve_src_on_win_junction(target), path)


# createSymlinkAsync 的自换记忆化：第一次成功（真 symlink 或
# junction）后**永久**换到那个变体，后续调用不再试探。
_symlink_variant: Callable[[str, str], None] | None = None


def _create_symlink(target: str, path: str) -> None:
    """`createSymlinkAsync`：真 symlink 失败（EPERM=winerror
    1314）→ junction 兜底；成功后自换记忆化。"""
    global _symlink_variant
    variant = _symlink_variant
    if variant is None:
        try:
            _create_true_symlink(target, path)
            variant = _create_true_symlink
        except OSError as error:
            if not _is_symlink_privilege_error(error):
                raise
            _create_junction(target, path)
            variant = _create_junction
        _symlink_variant = variant
        return
    variant(target, path)


def is_existing_symlink_up_to_date(
    wanted_target: str, path: str, link_string: str
) -> bool:
    """`isExistingSymlinkUpToDate`：相对链接目标先按链接所在
    目录折绝对，再比 `relative(wanted, existing) === ""`。"""
    existing_target = (
        link_string
        if os.path.isabs(link_string)
        else os.path.join(os.path.dirname(path), link_string)
    )
    try:
        # ntpath.relpath 大小写不敏感——与 Node win32 path.relative 同一判据（探针核过）。
        # 相等路径：Python 回 "."，JS 回 ""——两个都算 up-to-date。
        return os.path.relpath(wanted_target, existing_target) in ("", ".")
    except ValueError:
        # 跨盘：Python 抛 ValueError，JS 回非空串（≠ "" 即 not up-to-date）
        return False


def symlink_dir(target: str, path: str, options: Mapping[str, Any] | None = None) -> Any:
    """`symlinkDir`。"""
    path = better_path_resolve(path)
    target = better_path_resolve(target)
    if target == path:
        raise OSError(f"符号链接的路径与目标路径相同（{target}）")
    return force_symlink(target, path, options)


def force_symlink(
    target: str, path: str, options: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """`forceSymlink`。

    五条路（其中两条反直觉）：

    1. 建链接成功 → `{reused: false}`；
    2. 父目录缺失（ENOENT）→ 建父目录后**整段重来**；
    3. 已存在（EEXIST/EISDIR）→ readlink 成功：目标一致 → `{reused: true}`、
       不一致且 overwrite≠false → 删旧建新；readlink 失败：overwrite=false 抛原错、
       否则先把占位者改名 `.ignored_<名>`（renameOverwrite）再建——两条 warn 文案
       **带那个没闭合的 `{`**（文案就是这样生成的，保持）；
    4. `noJunction` 跳过 junction 兜底；
    5. 其余错误原样抛。
    """
    opts = dict(options or {})
    initial_error: OSError | None = None
    try:
        if opts.get("noJunction") is True:
            _create_true_symlink(target, path)
        else:
            _create_symlink(target, path)
        return {"reused": False}
    except OSError as error:
        code = _js_errno_code(error)
        if code == "ENOENT":
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
            except OSError as mkdir_error:
                raise OSError(
                    mkdir_error.errno,
                    f'Error while trying to symlink "{target}" to "{path}". The error '
                    f"happened while trying to create the parent directory for the "
                    f"symlink target. Details: {mkdir_error}",
                ) from mkdir_error
            return force_symlink(target, path, opts)
        if code in ("EEXIST", "EISDIR"):
            initial_error = error
        else:
            raise
    try:
        link_string = _js_readlink(path)
    except OSError as error:
        if opts.get("overwrite") is False:
            raise initial_error
        parent_dir = os.path.dirname(path)
        basename = os.path.basename(path)
        if opts.get("renameTried"):
            os.unlink(path)
            # `{` 没闭合是这条文案的既定形状，保持
            warning = (
                f'Symlink wanted name was occupied by directory or file. Old entity '
                f'removed: "{parent_dir}{os.sep}{{{basename}".'
            )
        else:
            ignored = f".ignored_{basename}"
            try:
                rename_overwrite(path, os.path.join(parent_dir, ignored))
            except OSError as error:
                if _js_errno_code(error) == "ENOENT":
                    raise initial_error
                raise
            # `{` 与 `}` 各只有一半是这条文案的既定形状，保持
            warning = (
                f'Symlink wanted name was occupied by directory or file. Old entity '
                f'moved: "{parent_dir}{os.sep}{{{basename} => {ignored}".'
            )
        result = force_symlink(target, path, {**opts, "renameTried": True})
        return {**result, "warn": warning}
    if is_existing_symlink_up_to_date(target, path, link_string):
        return {"reused": True}
    if opts.get("overwrite") is False:
        raise initial_error
    try:
        os.unlink(path)
    except OSError as error:
        if _js_errno_code(error) != "ENOENT":
            raise
    return force_symlink(target, path, opts)
