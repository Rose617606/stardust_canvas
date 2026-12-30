r"""B3：把随包 ComfyUI（0.42.1）MiniMaxH3 的 `memory_usage_factor` 从 0.114 改为 1.0。

## 为什么必须打在构建输入源上

`comfy/supported_models.py` 是 ComfyUI 发行版自带的源码，不在依赖清单里——重装/
升级 ComfyUI 会整体覆盖。产品补丁只能落在 **0.3.9 独立 build-input** 的源码树上，
再交给 `build_vendor_bundle.py` 压进运行时 tar。出包后手改 tar 里的文件既不可复现，
也会在下次重打时丢失（B3 方案预锁，开发班表 2026-11-15 的 11-14 17:54 条，不入本仓）。
官方原值是 0.114，24G 卡跑 H3 会被这个低估的显存系数误导（P-499 / E100 知识单 §五）。

## 输入边界（为什么要有路径守卫）

0.3.8 及更早的 build-input 是**已发布、已验收**的输入；原地改它们会让旧包的重建
结果与验收读数对不上（等于偷偷改历史）。`packaging/dist` 是组装产物，更不许回头改。
所以本脚本只接受路径里同时带 `R3.1-0.3.9-<日期>` 与 `build-input` 的目录；守卫在
**读文件之前**跑，拒绝时零写入。

## 定位方式（为什么不改行号）

按 `class MiniMaxH3` 的类段定位，只替换段内 `memory_usage_factor` 的数值 token：
保留缩进、`=` 两侧空白、行尾注释与换行风格（CRLF/LF 逐字节保留）。ComfyUI 升版会
整体挪行，写死行号的补丁必然在下一次升版时打空或打错。缺类／缺字段／段内多处／
多处类一律非零退出且**不写文件**——「部分修改」比「不改」更危险：它看起来成功了。

## 验收

`--check` 只校验目录；`--archive <tar>` 用 `tarfile.open(..., "r|gz")` 流式按 member
读 `comfyui-backend/ComfyUI/comfy/supported_models.py` 并断言 1.0（不解整包、不落盘）。
出包后 `grep` 包内文件的验收面由 `--archive` 承担。

退出码：成功 0；任何失败 2（错误信息含文件／类／字段／实际值）。
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tarfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_MODELS_RELATIVE = Path("comfy") / "supported_models.py"
SUPPORTED_MODELS_ARCHIVE_MEMBER = "comfyui-backend/ComfyUI/comfy/supported_models.py"
TARGET_CLASS_NAME = "MiniMaxH3"
TARGET_FIELD_NAME = "memory_usage_factor"
TARGET_VALUE_LITERAL = "1.0"
STATUS_PATCHED = "已打补丁"
STATUS_ALREADY_COMPLIANT = "已符合"

EXIT_OK = 0
EXIT_FAILURE = 2

# 路径守卫：只认 0.3.9 独立 build-input。
BUILD_INPUT_DIR_NAME = "build-input"
REQUIRED_RELEASE_DIR_NAME = "R3.1-0.3.9-"
PRODUCT_DIST_PARENT_DIR_NAME = "packaging"
PRODUCT_DIST_DIR_NAME = "dist"
_RELEASE_DIR_PATTERN = re.compile(r"^r3\.1-0\.\d+\.\d+-", re.IGNORECASE)

_UTF8_BOM = b"\xef\xbb\xbf"
_CLASS_HEADER_PATTERN = re.compile(
    rf"^class\s+{re.escape(TARGET_CLASS_NAME)}\b"
)
# 字段行允许类型注解（Python 源里合法），但只认裸 `memory_usage_factor`；
# `self.memory_usage_factor = ...` 是实例级赋值，不属于类默认值，故意不匹配。
_FIELD_PATTERN = re.compile(
    rf"^(?P<indent>[ \t]*){re.escape(TARGET_FIELD_NAME)}"
    r"(?:\s*:\s*[^=\r\n]+)?\s*=\s*(?P<value>[^\s#]+)(?P<trailer>[^\r\n]*)$"
)


class PatchError(Exception):
    """补丁前置条件或目标结构不合格；CLI 捕获后 exit 2。"""


@dataclass(frozen=True)
class PatchResult:
    comfyui_dir: Path
    supported_models_path: Path
    previous_value: str
    changed: bool
    status: str
    field_line: int


@dataclass(frozen=True)
class ArchiveCheckResult:
    archive_path: Path
    member_name: str
    factor_text: str


@dataclass(frozen=True)
class _FactorLocation:
    line_index: int  # 0 基
    value_text: str
    value_start: int
    value_end: int


class _LayoutProblem(Exception):
    """类段定位失败的结构化原因；外层补上文件坐标转成 PatchError。"""

    def __init__(self, reason: str, actual: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.actual = actual


def _failure(path: Path, reason: str, actual: str) -> PatchError:
    """统一错误体：文件／类／字段／实际值四件都在，agent 与人都能直接定位。"""
    return PatchError(
        f"H3 内存补丁失败：文件={path}；类={TARGET_CLASS_NAME}；"
        f"字段={TARGET_FIELD_NAME}；实际值={actual}；原因={reason}"
    )


def _split_line_ending(line: str) -> tuple[str, str]:
    """拆出正文与行尾（\\r\\n 优先，其次 \\n / \\r）；替换只在正文内做。"""
    for ending in ("\r\n", "\n", "\r"):
        if line.endswith(ending):
            return line[: len(line) - len(ending)], ending
    return line, ""


def _validate_build_input_path(comfyui_dir: Path) -> None:
    """只许 0.3.9 独立 build-input；在读文件之前拒，拒绝时零写入。

    Why 不按「目录名含 0.3.8」这种黑名单写：新版本号会一直出现，黑名单永远漏。
    这里正向要求 `R3.1-0.3.9-*` 标记，并把任何其他 `R3.1-0.x.y-*` 标记视为
    旧/外来输入——路径里同时出现两者（例如 0.3.9 树里嵌了旧包副本）也拒。
    """
    try:
        resolved_parts = comfyui_dir.resolve().parts
    except OSError as exc:
        raise PatchError(f"H3 补丁路径守卫拒绝：无法解析路径 {comfyui_dir}：{exc}") from exc
    folded_parts = [part.casefold() for part in resolved_parts]

    for index in range(len(folded_parts) - 1):
        if (
            folded_parts[index] == PRODUCT_DIST_PARENT_DIR_NAME
            and folded_parts[index + 1] == PRODUCT_DIST_DIR_NAME
        ):
            raise PatchError(
                f"H3 补丁路径守卫拒绝：{comfyui_dir} 命中 packaging/dist"
                "（组装产物禁止原地改；补丁只能打构建输入源）"
            )

    release_dir_names = [
        part for part in resolved_parts if _RELEASE_DIR_PATTERN.match(part)
    ]
    if not release_dir_names:
        raise PatchError(
            f"H3 补丁路径守卫拒绝：{comfyui_dir} 不在 0.3.9 独立 build-input 下"
            f"（要求路径同时含 {REQUIRED_RELEASE_DIR_NAME}<日期> 与 "
            f"{BUILD_INPUT_DIR_NAME}）"
        )
    for release_dir_name in release_dir_names:
        # 用同一个常量做前缀判据，消息与判定不可能各说各话（防两枚 0.3.9 字面量漂移）。
        if not release_dir_name.casefold().startswith(
            REQUIRED_RELEASE_DIR_NAME.casefold()
        ):
            raise PatchError(
                f"H3 补丁路径守卫拒绝：{comfyui_dir} 命中旧/其他版本构建输入 "
                f"{release_dir_name}；B3 只许 0.3.9 独立 build-input"
                f"（{REQUIRED_RELEASE_DIR_NAME}<日期>）"
            )
    if BUILD_INPUT_DIR_NAME not in folded_parts:
        raise PatchError(
            f"H3 补丁路径守卫拒绝：{comfyui_dir} 不在 {BUILD_INPUT_DIR_NAME} 目录下"
            f"（要求路径同时含 {REQUIRED_RELEASE_DIR_NAME}<日期> 与 "
            f"{BUILD_INPUT_DIR_NAME}）"
        )


def _decode_source(payload: bytes, path: Path) -> tuple[str, bool]:
    """解 UTF-8 并记住有无 BOM；写回时按原样恢复，避免隐式改编码。"""
    has_bom = payload.startswith(_UTF8_BOM)
    body = payload[len(_UTF8_BOM) :] if has_bom else payload
    try:
        return body.decode("utf-8"), has_bom
    except UnicodeDecodeError as exc:
        raise _failure(path, f"不是 UTF-8 编码（{exc}）", "（无法解码）") from exc


def _locate_factor(lines: Sequence[str]) -> _FactorLocation:
    """按 `class MiniMaxH3` 类段定位唯一一处 `memory_usage_factor = <数值>`。

    类段终点＝下一条顶格语句（新类/新函数/顶格代码）；注释与空行不截断段。
    定位阶段只读取、不修改：任何多义都抛 _LayoutProblem，由调用方决定退出。
    """
    header_indexes = [
        index
        for index, line in enumerate(lines)
        if _CLASS_HEADER_PATTERN.match(_split_line_ending(line)[0])
    ]
    if not header_indexes:
        raise _LayoutProblem("找不到 class MiniMaxH3", "（类不存在）")
    if len(header_indexes) > 1:
        line_numbers = "、".join(str(index + 1) for index in header_indexes)
        raise _LayoutProblem(
            f"class MiniMaxH3 出现 {len(header_indexes)} 处"
            f"（第 {line_numbers} 行），无法唯一定位",
            "（多处类）",
        )

    segment_start = header_indexes[0]
    segment_end = len(lines)
    for index in range(segment_start + 1, len(lines)):
        body, _ending = _split_line_ending(lines[index])
        if body and not body[0].isspace() and not body.startswith("#"):
            segment_end = index
            break

    matches: list[_FactorLocation] = []
    for index in range(segment_start + 1, segment_end):
        body, _ending = _split_line_ending(lines[index])
        match = _FIELD_PATTERN.match(body)
        if match is None:
            continue
        matches.append(
            _FactorLocation(
                line_index=index,
                value_text=match.group("value"),
                value_start=match.start("value"),
                value_end=match.end("value"),
            )
        )
    if not matches:
        raise _LayoutProblem(
            f"类段内（第 {segment_start + 1}–{segment_end} 行）找不到 "
            f"{TARGET_FIELD_NAME}",
            "（字段不存在）",
        )
    if len(matches) > 1:
        line_numbers = "、".join(str(location.line_index + 1) for location in matches)
        raise _LayoutProblem(
            f"类段内 {TARGET_FIELD_NAME} 出现 {len(matches)} 处"
            f"（第 {line_numbers} 行），拒绝部分修改",
            matches[0].value_text,
        )
    return matches[0]


def _replace_value(line: str, location: _FactorLocation) -> str:
    """只换数值 token：缩进、`=` 空白、行尾注释与换行符原样保留。"""
    body, ending = _split_line_ending(line)
    patched_body = (
        body[: location.value_start]
        + TARGET_VALUE_LITERAL
        + body[location.value_end :]
    )
    return patched_body + ending


def _remove_temp_file(temp_path: Path) -> str | None:
    """尽力删除临时文件；返回失败描述（None＝已清理或本就不存在）。

    Why 不直接用 `unlink()`：写失败（只读盘/杀软锁）时清理本身也可能抛
    PermissionError；清理失败不能变成裸 traceback，也不能掩盖主错误——
    把它拼进主错误的原因里，人能看到「哪个临时文件没清掉」。
    """
    try:
        temp_path.unlink(missing_ok=True)
        return None
    except OSError as exc:
        return str(exc)


def _atomic_write(path: Path, payload: bytes, *, previous_value: str) -> None:
    """同目录临时文件 + os.replace：中途失败不会留下半截源文件。

    写失败（只读/杀软锁/磁盘满）统一包成 PatchError（CLI exit 2）：目标文件保持
    原样（写入只落在临时文件上），临时文件尽力清理。裸 OSError 上抛会越过 CLI
    的 PatchError 捕获，变成 exit 1＋traceback，违反「任何失败 exit 2」。
    """
    temp_path = path.with_name(f"{path.name}.h3patch.tmp")
    try:
        temp_path.write_bytes(payload)
        os.replace(temp_path, path)
    except OSError as exc:
        cleanup_problem = _remove_temp_file(temp_path)
        reason = f"写入失败（{exc}）；原文件保持原样"
        if cleanup_problem is not None:
            reason += f"；临时文件清理失败（{temp_path}）：{cleanup_problem}"
        raise _failure(path, reason, previous_value) from exc


def patch_comfyui_h3_memory(
    comfyui_dir: Path, *, check_only: bool = False
) -> PatchResult:
    """把 `<comfyui_dir>/comfy/supported_models.py` 的 H3 因子补成 1.0。

    check_only=True 时只校验：已是 1.0 返回「已符合」，否则抛 PatchError（零写入）。
    """
    comfyui_dir = Path(comfyui_dir)
    _validate_build_input_path(comfyui_dir)
    supported_models_path = comfyui_dir / SUPPORTED_MODELS_RELATIVE
    if not supported_models_path.is_file():
        raise _failure(supported_models_path, "文件不存在", "（文件不存在）")

    # 读失败（权限/杀软锁/瞬时 I/O）与写失败都必须落到 PatchError：CLI 只捕获它，
    # 裸 OSError 会变成 exit 1＋traceback，调用方拿不到「文件/类/字段/实际值」。
    try:
        payload = supported_models_path.read_bytes()
    except OSError as exc:
        raise _failure(
            supported_models_path, f"读取失败（{exc}）", "（无法读取，原文件未变）"
        ) from exc
    text, has_bom = _decode_source(payload, supported_models_path)
    lines = text.splitlines(keepends=True)
    try:
        location = _locate_factor(lines)
    except _LayoutProblem as problem:
        raise _failure(
            supported_models_path, problem.reason, problem.actual
        ) from problem

    field_line = location.line_index + 1
    if location.value_text == TARGET_VALUE_LITERAL:
        return PatchResult(
            comfyui_dir=comfyui_dir,
            supported_models_path=supported_models_path,
            previous_value=location.value_text,
            changed=False,
            status=STATUS_ALREADY_COMPLIANT,
            field_line=field_line,
        )
    if check_only:
        raise _failure(
            supported_models_path,
            f"--check 要求 {TARGET_FIELD_NAME} = {TARGET_VALUE_LITERAL}",
            location.value_text,
        )

    lines[location.line_index] = _replace_value(lines[location.line_index], location)
    patched_payload = "".join(lines).encode("utf-8")
    if has_bom:
        patched_payload = _UTF8_BOM + patched_payload
    _atomic_write(
        supported_models_path, patched_payload, previous_value=location.value_text
    )
    return PatchResult(
        comfyui_dir=comfyui_dir,
        supported_models_path=supported_models_path,
        previous_value=location.value_text,
        changed=True,
        status=STATUS_PATCHED,
        field_line=field_line,
    )


def _read_supported_models_member(
    archive: tarfile.TarFile, archive_path: Path
) -> bytes:
    """流式扫描到目标 member 即读即停；绝不 extractall，也不落盘。"""
    for member in archive:
        if member.name != SUPPORTED_MODELS_ARCHIVE_MEMBER:
            continue
        if not member.isfile():
            raise _failure(
                archive_path,
                f"member 不是普通文件：{SUPPORTED_MODELS_ARCHIVE_MEMBER}",
                "（member 类型错误）",
            )
        handle = archive.extractfile(member)
        payload = handle.read() if handle is not None else None
        if payload is None:
            raise _failure(
                archive_path,
                f"无法读取 member：{SUPPORTED_MODELS_ARCHIVE_MEMBER}",
                "（member 读取失败）",
            )
        return payload
    raise _failure(
        archive_path,
        f"tar 内找不到 member：{SUPPORTED_MODELS_ARCHIVE_MEMBER}",
        "（member 缺失）",
    )


def check_archive_h3_memory(archive_path: Path) -> ArchiveCheckResult:
    """从运行时 tar 里按 member 校验 H3 因子（出包后的 grep 验收面）。"""
    archive_path = Path(archive_path)
    if not archive_path.is_file():
        raise _failure(archive_path, "tar 文件不存在", "（文件不存在）")
    try:
        # 流式 "r|gz"：3.6GB 包也不会被整体索引/解压到临时目录。
        with tarfile.open(archive_path, "r|gz") as archive:
            payload = _read_supported_models_member(archive, archive_path)
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise _failure(archive_path, f"不是可读的 tar.gz（{exc}）", "（无法读取）") from exc

    text, _has_bom = _decode_source(payload, archive_path)
    lines = text.splitlines(keepends=True)
    try:
        location = _locate_factor(lines)
    except _LayoutProblem as problem:
        raise _failure(
            archive_path,
            f"{SUPPORTED_MODELS_ARCHIVE_MEMBER} 内 {problem.reason}",
            problem.actual,
        ) from problem
    if location.value_text != TARGET_VALUE_LITERAL:
        raise _failure(
            archive_path,
            f"{SUPPORTED_MODELS_ARCHIVE_MEMBER} 内 {TARGET_FIELD_NAME} 不是 "
            f"{TARGET_VALUE_LITERAL}",
            location.value_text,
        )
    return ArchiveCheckResult(
        archive_path=archive_path,
        member_name=SUPPORTED_MODELS_ARCHIVE_MEMBER,
        factor_text=location.value_text,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "把 ComfyUI MiniMaxH3 的 memory_usage_factor 补成 1.0"
            "（只许 0.3.9 独立 build-input；--archive 出包后验收）"
        )
    )
    parser.add_argument(
        "--comfyui-dir",
        type=Path,
        default=None,
        help="构建输入里的 ComfyUI 源码树（其下 comfy/supported_models.py）",
    )
    parser.add_argument("--check", action="store_true", help="只校验目录，不改文件")
    parser.add_argument(
        "--archive",
        type=Path,
        default=None,
        help="运行时 tar.gz：流式按 member 校验包内 supported_models.py",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.comfyui_dir is None and args.archive is None:
        parser.error("至少给 --comfyui-dir 或 --archive 之一")

    try:
        if args.comfyui_dir is not None:
            result = patch_comfyui_h3_memory(args.comfyui_dir, check_only=args.check)
            if result.changed:
                print(
                    f"[h3-patch] {STATUS_PATCHED}：{result.supported_models_path}:"
                    f"{result.field_line} {TARGET_CLASS_NAME}.{TARGET_FIELD_NAME}: "
                    f"{result.previous_value} → {TARGET_VALUE_LITERAL}"
                )
            else:
                print(
                    f"[h3-patch] {STATUS_ALREADY_COMPLIANT}："
                    f"{result.supported_models_path}:{result.field_line} "
                    f"{TARGET_CLASS_NAME}.{TARGET_FIELD_NAME} = "
                    f"{TARGET_VALUE_LITERAL}（未写文件）"
                )
        if args.archive is not None:
            archive_result = check_archive_h3_memory(args.archive)
            print(
                f"[h3-archive] {STATUS_ALREADY_COMPLIANT}：{archive_result.archive_path}"
                f"!{archive_result.member_name} {TARGET_CLASS_NAME}.{TARGET_FIELD_NAME}"
                f" = {archive_result.factor_text}"
            )
    except PatchError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_FAILURE
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
