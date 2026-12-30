r"""**手册**：这个服务器是干什么的、规矩写在哪 —— 目录 + 逐条读取。

## 为什么有这件

手册正文很大（量级几十 KB）。把它整份塞进 system prompt 既占上下文、又没法按需更新；
而**本仓塞不进**（脑不是本仓的，没有注入 system prompt 的钩子），所以改成
「**连上即声明 ＋ 按需来取**」：`server/discover` 的 `instructions` 放**短指引**
（`SERVER_INSTRUCTIONS`，本模块与目录表**同一处定义**——改工具名时两处不会脱钩），
正文由 **`read_manual`** 这个工具按需取。**本模块是那件工具的全部逻辑**。

## 手册正文 = **本仓已有的文档**，一行都不新写

用户口径：做成一个「读手册」的工具，agent 自己去取。
⇒ 目录表 `MANUAL_ROOTS` 里**只有路径、标题、一句话**——没有一份新写的正文。
`title` / `summary` 是**目录卡**（不给目录就没法"按需取"），不是手册内容。

## 与共享描述表的关系：这是**自造面**

其余 36 件契约工具的描述与入参 schema 共用两张集中记录的表（36 件契约描述表 `DESCRIPTIONS`、入参 schema
表 `schemas.py` 的 `INPUT_SCHEMAS`），由哨兵测试钉住逐条对应。
本文件**不在 36 件契约面里**：手册工具与 MCP 层 `instructions` 都是本层新增的告知面，所以它的
描述与 schema **不走**那两张表——那两张表只定义 36 件契约面，混进一件表外的工具就会
把契约面弄假。

## 读盘：调用方负责 to_thread

本模块的函数是**同步**的（`pathlib` 的 stat/read 都阻塞）。`CLAUDE.md` 第 1 条禁事件
循环上的同步 I/O ⇒ 调用方（手册工具模块）整体包 `asyncio.to_thread`。
"""

from __future__ import annotations

import os
import posixpath
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from canvas.value_semantics import trim_text

#: 手册工具名。`SERVER_INSTRUCTIONS` 与注册处都从这里取——改名只有这一处。
MANUAL_TOOL_NAME: Final = "read_manual"

#: 单份手册文件的大小上限。核对最大那份 46,308 B；64KB 之上不是手册
#: 而是语料——超了**响亮拒绝**并报实际大小，别把一整份塞进 agent 的上下文。
MANUAL_MAX_FILE_BYTES: Final = 64 * 1024

#: 从本文件往上找仓库根的天花板（`src/mcp_server/manual.py` → 仓根是第 3 层，
#: 留余量给将来挪包；找不到就停下报，不猜）。
_REPO_SEARCH_DEPTH: Final = 5

#: 仓库根的结构标记（**同时**存在才算数）。按目录/文件结构判断，不依赖仓库目录名；
#: 开源导出与私有工作仓、worktree 改名后都能定位。
_REPO_ROOT_MARKERS: Final[tuple[str, ...]] = ("src", "web", "pyproject.toml")


@dataclass(frozen=True)
class ManualRoot:
    """目录表的一行：一个可读的路径 ＋ 一句话说它是什么。

    `path` 是**对外显示路径**；`real_path` 只在模块内做盘上解析，绝不回给 agent。
    两者分开是为了让公开名字保持中性，而真实目录/文件可以原地不动。
    """

    path: str
    real_path: str
    title: str
    summary: str


#: 手册目录表。**只列开源版公开内容**：README 与工作流货单。
#: 内部研究文档、工程规矩等私有内容不在表内；请求这些路径统一回
#: `outside the manual`，不会暴露任何盘上真实路径。
MANUAL_ROOTS: Final[tuple[ManualRoot, ...]] = (
    ManualRoot(
        path="README.md",
        real_path="README.md",
        title="项目说明",
        summary=(
            "项目定位、能力、目录结构、开发/测试命令与旧内部目录说明；"
            "先读它再读具体工作流货单。"
        ),
    ),
    ManualRoot(
        path="comfyui-workflows",
        real_path="comfyui-workflows",
        title="ComfyUI 工作流与货单",
        summary=(
            "工作流的图（*.json）与货单（*.manifest.json）：货单声明「参数 → "
            "节点输入」的落点，形如 {\"params\": {\"prompt\": {\"node\": \"140:131\", "
            "\"input\": \"prompt\"}}}。读一份货单就是读这套的形。"
        ),
    ),
)

#: `server/discover` 的 `instructions`（**短指引**，用户口径「instructions 短指引」）。
#:
#: 规范要什么就写什么（`specification/2026-07-28/schema.md` 的 `DiscoverResult.instructions`：
#: *"Natural-language guidance describing the server and its features. This can be
#: used by clients to improve an LLM's understanding of available tools (e.g., by including
#: it in a system prompt). It should focus on information that helps the model use the
#: server effectively and should not duplicate information already in tool descriptions."*）
#: ⇒ 三句：**这是什么服务** ＋ **手册在哪取** ＋ **技能文件在哪**。工具各自怎么用**不写**
#: （那在工具描述里，规范点名不许重复）。
#:
#: ★ P-308：第三句是**技能告知面**。用户定案「不做 MCP
#: 工具、不做 per-agent 注册」——技能就是盘上的目录，由各 agent 按这段话自己发现/加载；
#: `opencode/assistant.json` 的 `media-agent.prompt` 是同一套事实的另一个告知面
#: （本仓随包脑）。两处**必须同词**（目录名／`SKILL.md`／`skill-permissions.json`），
#: 漂移由 `tests/mcp_server/test_skill_discovery_acceptance.py` 钉住。
#:
#: ★ 更正（P-308）：权限口径从 `default deny` 改成 **`default allow`**
#: （用户要求「都写了 allow（默认给），想关也很快」；实现见
#: `canvas/skills_service.read_base_permissions`）。opencode 1.18.18 的
#: `Skill.state`/`Config.state` 是实例级缓存、`skills.paths` 只在实例初始化时读，
#: 进程内没有热重载 ⇒ 开关要**重启应用**（Agent 随应用重启）才生效。告知面必须与
#: 这个真实边界一致，不许再写 `next skill load`。
SERVER_INSTRUCTIONS: Final = (
    "本仓库的画布工作区工具：画布节点与文本、ComfyUI 工作流、"
    "素材中心、图像/视频/音频生成以及媒体编辑。手册不在这里内联"
    "——不带参数调用 `"
    + MANUAL_TOOL_NAME
    + "` 即可取到目录表，再读取需要的条目。技能是普通目录，位于 "
    "`~/StardustCanvas/skills`、`$STARDUST_SKILLS_DIR`（默认 "
    "`<hubRoot>/skills`：`~/.stardust/skills`）与 `$EXTRA_SKILLS_DIRS`；"
    "每个技能是一个含 `SKILL.md` 入口（YAML frontmatter）的目录；"
    "只应加载 `<hubRoot>/skill-permissions.json` 允许的技能（默认允许；"
    "权限开关改动后需重启应用才生效，"
    "应用重启时也会重启 agent）。"
)


def find_repo_root(start: Path | None = None) -> Path | None:
    """从本文件（或测试给的起点）往上找仓库根；找不到回 `None`（**不猜**）。

    判据：某一层**同时**含 `src/`、`web/` 与 `pyproject.toml`——按结构判断，
    不依赖仓库目录名，所以改名、worktree、开源导出目录都能定位。
    """
    origin = (Path(start) if start is not None else Path(__file__)).resolve()
    for candidate in origin.parents[:_REPO_SEARCH_DEPTH]:
        if all(
            (candidate / marker).is_dir() or (candidate / marker).is_file()
            for marker in _REPO_ROOT_MARKERS
        ):
            return candidate
    return None


def manual_index() -> list[dict[str, Any]]:
    """目录表（给 `read_manual` 不带参那次调用）。

    `available` 是**现测**的（不缓存）：服务器可能被单独部署到仓外，那时每行都 False
    ——agent 一眼看出该停手，而不是逐条撞"文件不存在"。
    """
    root = find_repo_root()
    entries: list[dict[str, Any]] = []
    for entry in MANUAL_ROOTS:
        resolved = None if root is None else root / entry.real_path
        entries.append(
            {
                "path": entry.path,
                "title": entry.title,
                "summary": entry.summary,
                "available": resolved is not None and resolved.exists(),
            }
        )
    return entries


def _is_within(child: Path, parent: Path) -> bool:
    """`child` 是否在 `parent` 里（含相等）。`Path.is_relative_to` 的 3.9 兜底写法。"""
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return True


def _outside_manual_error() -> tuple[None, str]:
    """统一的越界拒绝：只列公开显示路径，不回显请求里的真实名字。"""
    listed = ", ".join(entry.path for entry in MANUAL_ROOTS)
    return None, f"path is outside the manual (manual roots: {listed})"


def _normalize_display_path(requested: str) -> str | None:
    """把请求逐段词法归一成公开显示路径；越界或非法形状回 `None`。"""
    if "\x00" in requested:
        return None
    normalized = posixpath.normpath(requested)
    if (
        normalized in (".", "..")
        or normalized.startswith("../")
        or posixpath.isabs(normalized)
    ):
        return None
    return normalized


def resolve_manual_path(requested: str) -> tuple[Path | None, str | None]:
    """把一个 `path` 参数解成盘上的真实路径。

    回 `(path, None)` 或 `(None, 一句可读的拒绝理由)`。

    三道闸（工程规范第 6 条：外部输入先校验再处理）：
    1. **必须是相对路径**——绝对路径一律拒（agent 不该用手册工具去读 `/etc/…`）；
    2. **必须用公开显示路径**——先按 `MANUAL_ROOTS` 的 `path` 前缀映射到 `real_path`；
       真实敏感路径直接命中 `real_path` 时拒绝，不许拿真名绕过；
    3. **规范化后必须落在映射后的真实根之内**，且必须是文件或目录。
    """
    # `trim_text` 而不是 `.strip()`：入参是**工具参数**（agent 那边给的东西），与
    # `audio_probe.py::_validated_audio_path` 同一处置；且 `src/` 里禁无参 `.strip()`
    # （机器闸 `tests/canvas/test_bare_strip_call_sites.py`）。
    if trim_text(requested) == "":
        return None, "path must be a non-empty repository-relative path"
    raw = Path(requested)
    if raw.is_absolute() or raw.drive or raw.root:
        return None, "path must be repository-relative"
    normalized = _normalize_display_path(requested)
    if normalized is None:
        return _outside_manual_error()
    root = find_repo_root()
    if root is None:
        return None, (
            "manual not available: this server is running outside its repository checkout "
            "(no directory above it contains `src/`, `web/`, and `pyproject.toml`)"
        )

    normalized_path = Path(normalized)
    # 真实敏感路径：即使调用方知道盘上的真名，也不能从这里直接读。
    # 先归一化再判，`a/../b` 这类词法绕法也逃不掉。
    for entry in MANUAL_ROOTS:
        if entry.real_path == entry.path:
            continue
        try:
            normalized_path.relative_to(Path(entry.real_path))
        except ValueError:
            continue
        return _outside_manual_error()

    matched: ManualRoot | None = None
    suffix: Path | None = None
    for entry in MANUAL_ROOTS:
        try:
            candidate = normalized_path.relative_to(Path(entry.path))
        except ValueError:
            continue
        matched = entry
        suffix = candidate
        break
    if matched is None or suffix is None:
        return _outside_manual_error()

    try:
        target = (root / matched.real_path / suffix).resolve()
    except (OSError, ValueError):
        return None, "path is not a valid repository-relative path"
    allowed = [(root / entry.real_path).resolve() for entry in MANUAL_ROOTS]
    if not any(_is_within(target, base) for base in allowed):
        return _outside_manual_error()
    if not target.exists():
        return None, f"manual entry not found: {normalized!r}"
    if not (target.is_file() or target.is_dir()):
        return None, f"manual entry is neither a file nor a directory: {normalized!r}"
    return target, None


def _file_size(path: Path) -> int:
    """字节数（读不到就当 0——大小只进报错文案与目录清单，不该让整次调用失败）。"""
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def read_manual_entry(requested: str) -> tuple[dict[str, Any] | None, str | None]:
    """读一条手册：文件回正文，目录回清单。

    回 `(payload, None)` 或 `(None, 一句可读的拒绝理由)`。
    **同步**：调用方负责 `asyncio.to_thread`（模块头那条纪律）。
    """
    target, problem = resolve_manual_path(requested)
    if problem is not None or target is None:
        return None, problem
    display = _normalize_display_path(requested)
    if display is None:
        return None, "path is outside the manual"

    if target.is_dir():
        try:
            children = sorted(target.iterdir(), key=lambda child: child.name)
        except OSError:
            return None, f"cannot list {display!r}"
        return (
            {
                "path": display,
                "kind": "directory",
                "entries": [
                    {
                        "name": child.name,
                        "kind": "directory" if child.is_dir() else "file",
                        "bytes": 0 if child.is_dir() else _file_size(child),
                    }
                    for child in children
                ],
            },
            None,
        )

    size = _file_size(target)
    if size > MANUAL_MAX_FILE_BYTES:
        return None, (
            f"manual entry is too large to return in one call: {display!r} is "
            f"{size} bytes (limit {MANUAL_MAX_FILE_BYTES})"
        )
    try:
        # `errors="replace"`：手册里混进非法字节时回可读文本，不是把整次调用炸掉
        # （UTF-8 解码的通行做法是替换而不是抛）。
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, f"cannot read {display!r}"
    return {"path": display, "kind": "file", "bytes": size, "text": text}, None


__all__ = [
    "MANUAL_MAX_FILE_BYTES",
    "MANUAL_ROOTS",
    "MANUAL_TOOL_NAME",
    "SERVER_INSTRUCTIONS",
    "ManualRoot",
    "find_repo_root",
    "manual_index",
    "read_manual_entry",
    "resolve_manual_path",
]
