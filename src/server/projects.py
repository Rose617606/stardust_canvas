r"""项目注册表 ＋ 画布切换 —— 体验 #10「多项目／切画布」的后端面（链A·A14）。

## 形态对照（本文件只对到其中一层的一半）

完整形态是**三层**：

| 层 | 形态 | 落盘形态 |
|---|---|---|
| 分组 | **项目**（本地项目／共创项目两个 tab） | `<ProjectsRoot>/.projects/<名字>/` |
| 工作区 | **创作页**（＝一块画布） | `<ProjectsRoot>/<名字>/`，画布在它底下的 `.stardust/canvas.json` |
| 进程 | **一工作区一个网关进程**（壳按文件夹分配端口，最多同开 5 个） | — |

**本仓已有的那一半**：`server.entry.main(Path('<工作区目录>\canvas.json'))` ——
一进程一块画布，与"一工作区一网关"同形（部署形态那一节）。缺的是**壳**：
切画布由 Electron 壳切窗口完成（每个工作区自己的端口），本仓没有壳，
所以用户当天切画布的办法是**手工再起一个 8103**（体验 #10）。

**本文件的取舍（方案先行的结论）**：
本仓无壳 ⇒ 把壳层那一跳（"换一块画布"）**折进网关自己**：同一进程内把工作区
重绑到另一份画布目录（`switch_workspace`）。**术语上本文件只做到「创作页」那一层**
（＝一块画布的本地文件夹），「项目」那层分组不接（本仓产品形态里"一个项目＝
一块画布"，用户话术与 #10 判词都用"项目"指它——这是**有意的降一层**）。

## 切换的机械动作（复用 `entry.py` 那套已对称的 boot/dispose 函数族）

`entry.py` 的四件启动钩子与三件停摆函数本来就是**成对且幂等**的（它们的 contract
就是"绑一次/解一次"）⇒ 切换＝按同一套函数再跑一遍，次序照 `entry.main` 与
`shutdown_workspace` 的同一口径：

```
闸（在途任务） → 预检（试开目标、成功即关） → 停旧（停监听） → 就地换绑（service.rebind）
→ 作废 app.state 懒键 + 重挂 tags/executor → 起重（起监听 → boot 四件）
```

**Why「预检在前」**（净效果＝ `entry.main` 那条"起不来不降级"的同一句）：目标库建不起来
（恢复必需／迁移拒搬／schema 领先那五类）时，旧工作区**一个字节都没被碰过**、监听也还在——
进程仍是一台可用的单工作区网关。反过来先停旧的话，建新失败 = 进程被留在"监听已停"的
残骸上，而这是**一个 HTTP 请求**触发的，没有任何退路。

**★ Why 是"就地换"而不是"换一个新服务对象"**（本包真跑撞出来的，不是方案偏好）：
`create_app` 里18 处路由（17 条 handler ＋ `_count_canvas_nodes_for_assets`）（读画布/存画布/节点摘要/节点搜索/节点详情/资产计数）＋
`create_small_routes(service)` 那一族**闭包捕获**服务对象，`app.state.canvas_service`
只是**另一条**读法。换对象时两条读法会**分叉**——8123 实机探针第一版的形态是
"`GET /api/workspace` 已经报新格、`GET /api/canvas` 读的还是旧格"，而画布保存会**静默
写进旧工作区**（探针里那个标记节点就落在第一格）。⇒ `Canvas.rebind(canvas_path)`
（就地换，同一个对象），两条读法一起走。

**Why 换绑要作废一串 `app.state` 键**：那些服务都是**跟着工作区走**的（懒建，
读 `request.app.state.canvas_service` 建自己）。只换服务自己的库而留着它们 =
旧工作区的资产库/引用库继续服务新画布。清单与守卫见 `WORKSPACE_SCOPED_STATE_KEYS`。

## 两个时间戳（P7-6 追加；**两条源**，差异记录在此）

条目回体有 `createdAt` 与 `updatedAt` 两格，**各有各的源，不合并**：

- **`createdAt`＝建项目那一刻的 `Date.now`，主进程写下的存储值**
  （建时取输入值，缺省取当前时间）——本实现没有壳层记录库，
  最小等价物＝建项目时在本目录写一份 `.project.json` 边车（`PROJECT_META_FILE_NAME`）。
  **不从文件系统来、不 stat birthtime**。
  读回兜底＝**0**——非有限数/非数字 ⇒ 0，**浮点原样保留不截断**（这是刻意的，见
  `_finite_number_or`）；**存量项目不迁移**——读回时归一即可。
- **`updatedAt`＝画布文件 mtime**（毫秒；没有画布文件退目录 mtime）——见 `_entry_for`。
  本实现取 **mtime**（不是项目级动作 bump 的存储值）：**意图同、机制不同，两头各有源**
  ⇒ 记录差异，**不改成同源**。mtime 读不动＝updatedAt 缺失 ⇒
  退回 `createdAt`（同款兜底链）。

排序口径**不动**：后端默认序仍按 `updatedAt`（「最近创建」档是前端第三档）。

## 边界（本文件**不做**什么，记录而非沉默）

- **在途任务的粒度闸**：只在"有群组正在跑"时拒绝（`executor.running` 非空）——
  那是本进程**自己**在跑的活。上传/下载在途的闸不接：
  本仓上传是**单请求内跑完**的形态、没有可查的持久在途账 ⇒ 记录在案。
- **跨进程**：另一个网关进程正开着同一个工作区时本文件一无所知（准入记录属于壳的
  数据目录，本文件不读）⇒ 不接，记录。
- **项目那层分组**（`.projects/<名字>/`）与**共创项目（云）**：不接（云那半
  已判死）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Final

from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)

# ── 常量（一个数字都不许散在代码里）────────────────────────────────────

#: 项目根的环境变量。缺省＝**当前工作区的父目录**（"工作区是项目根下的一格"，
#: 与 `Projects/<创作页名字>/` 同形；不设它也能用，本机零配置）。
PROJECTS_ROOT_ENV: Final = "STARDUST_PROJECTS_DIR"

#: 一个项目（＝一块画布的工作区）里那份画布文件名。本实现在 `<ws>/canvas.json`
#: （不是 `<ws>/.stardust/canvas.json`，同一条差异也记在
#: `vault_store/recovery.py`）——本文件照**本实现**现口径，不在这里偷偷换。
CANVAS_FILE_NAME: Final = "canvas.json"

#: 画布原子写留下的临时文件模式（`<目标名>.tmp-<uuid8>`，见 `persistence.atomic_write_json`）。
CANVAS_TMP_FILE_GLOB: Final = f"{CANVAS_FILE_NAME}.tmp-*"

#: 临时文件超过这个年龄才允许清（10 分钟）。Why 不是"见 tmp 就删"：
#: 同目录的写者可能正在写，扫掉它就是抢别人的活。
STALE_CANVAS_TMP_MAX_AGE_SECONDS: Final = 10 * 60

#: 项目名字长上限。`PROJECT_DIR_NAME_MAX_CHARS = 20`。
PROJECT_NAME_MAX_CHARS: Final = 20

#: 项目元数据边车（与画布同目录的隐藏文件）。P7-6「创建时间」的落盘处：
#: createdAt 是**主进程写下的存储值**（建时取输入值，缺省取当前时间），
#: 本实现没有壳层记录库，最小等价物＝建项目那一刻在本目录写一个单键边车。
#: Why 不进 `canvas.json`：那份文件归画布服务所有（保存即整体覆写），塞进去
#: 第一次保存就会丢；Why 不放 `.stardust/`：那一层是引用重写扫过的范围
#: （`archive_bundler.rewrite_references` 扫 `.stardust/*.json` 一层覆写），
#: 项目元数据不该进它的范围。
PROJECT_META_FILE_NAME: Final = ".project.json"

#: 项目元数据里 createdAt 那一格的键名（对外契约，测试按同一字符串断言、不从实现 import）。
CREATED_AT_KEY: Final = "createdAt"

#: 读回兜底＝0：存储缺失/坏档/非有限数 ⇒ 0（候选值不是有限数就退 0）。
#: **存量项目不迁移**——读回时归一即可：不补写、不 stat 反推、不用 now 装门面。
CREATED_AT_MISSING_FALLBACK: Final = 0

#: 项目文件的原子替换锁（`.project.json` 与空画布共用）。**唯一临时名只解决
#: "撞同一个临时文件"**；Windows 上多个线程同时 `os.replace` 到**同一个目标**
#: 本身会以 WinError 5（拒绝访问）失败（P-120 核对：唯一名之后仍有 2-3 个线程
#: 抛错）⇒ 进程内把替换串行化。跨进程由工作区单实例锁保证同一工作区只有一个
#: 写者，不另做跨进程锁。
_PROJECT_FILE_REPLACE_LOCK: Final = threading.Lock()

#: 名字里不许出现的字符 —— 对应 `sanitizeFileName` 的字符类：
#: Windows 保留字符 ＋ C0 控制符。**是"换掉"不是"拒绝"**（换成空格再压）。
_ILLEGAL_NAME_CHARS = re.compile(r'[\\/:*?"<>|\u0000-\u001f]')

#: 与设备名冲突的 basename（`WINDOWS_RESERVED_BASENAME_PATTERN`）。
#: 这一类**整名作废**（不换字符、直接判无效）——`CON` 是打不开的目录名。
_RESERVED_BASENAME = re.compile(
    r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$", re.IGNORECASE
)

#: 跟着工作区走的 `app.state` 键（换工作区必须作废/重绑）。
#:
#: Why 是一张**手写**清单而不是"清空 app.state 除核心外的一切"：白名单会随
#: 别包新加的服务过期，而"清空一切"会把不是工作区带的键（将来任何进程级状态）
#: 一起扫掉。清单**有守卫**：`tests/server/test_projects.py` 会扫 `src/server/**`
#: 里每一处 `app.state.<名> =` 赋值，凡不在本表也不在 `_PROCESS_SCOPED_STATE_KEYS`
#: 里的一律判红 —— 新加一个"读 canvas_service 建自己"的服务却忘了记录，会当场红。
WORKSPACE_SCOPED_STATE_KEYS: Final[tuple[str, ...]] = (
    "canvas_service",
    "canvas_tags_service",
    "canvas_group_executor",
    "canvas_references_service",
    "dependencies_service",
    "text_version_service",
    "watermark_apply_service",
    "asset_center_service",
    "asset_center_bundle_service",
    "asset_center_upload_service",
    "asset_center_canvas_drop_service",
    "asset_center_suggestion_service",
    "asset_center_zip_io_service",
    # 恢复编排：引擎/账本/缓存都随执行器重建 ⇒ 恢复服务也必须跟着换（旧的那份已经 stop）。
    "generation_recovery",
    # 回执兜底那一路（冷加载钩子的出口），同样随工作区走。
    "receipt_recovery",
)

#: 不是"跟着工作区走"的 `app.state` 键（守卫的豁免表，逐条带理由）。
_PROCESS_SCOPED_STATE_KEYS: Final[dict[str, str]] = {
    # 第一条：聊天窗的 WS 网关——**不跟工作区走**（理由见下行）。
    # 它挂的是**连接**（socket 与工作区无关），本包的会话只存 `client_message_id`
    # /`content`/`timestamp` 三格、没有工作区数据；这一层也是**网关进程级**的
    # 单例。留这张表是给守卫一个**写理由的地方**——改这里，
    # 而不是放宽那条用例的判据。
    "agent_gateway": "进程级：挂连接、不读 canvas_service；网关进程级单例",
    # 恢复编排的开关：启动方决定（entry 传 True），切工作区**不该**把它关掉——它描述
    # "这个进程要不要跑恢复"，不描述"哪个工作区"。服务实例本身在下面的随工作区清单里。
    "generation_recovery_enabled": "进程级开关：切工作区不改变'本进程是否跑恢复'",
    # 托管 ComfyUI 的管家（由 entry.start_managed_runtime 在**网关启动时**
    # 建好并挂到 app.state；运行时路由懒建时也复用同一实例）。它管的是**本机 ComfyUI
    # 进程/安装**，构造函数不读工作区、不读 canvas_service；切工作区若重建，会把正在跑
    # 的 ComfyUI 进程的句柄丢掉。⇒ 进程级，不随工作区走。
    "comfyui_runtime_manager": "进程级：托管本机 ComfyUI 进程，构造不读工作区，切工作区不重建",
}

# ── 错误码（对外契约，与 `http_errors.py` 的 `{code, message}` 同形）──────

PROJECT_NAME_INVALID_CODE: Final = "PROJECT_NAME_INVALID"
PROJECT_NOT_FOUND_CODE: Final = "PROJECT_NOT_FOUND"
PROJECT_EXISTS_CODE: Final = "PROJECT_EXISTS"
PROJECT_SWITCH_BUSY_CODE: Final = "PROJECT_SWITCH_BUSY"
PROJECT_SWITCH_FAILED_CODE: Final = "PROJECT_SWITCH_FAILED"


class ProjectError(Exception):
    """项目面的一条业务错：带**机器码**（`{code, message}` 错误体的上半）。

    Why 自己带码而不是让路由按类型猜：本仓的错误体契约是"必带 code"
    （`server/http_errors.py`）——码是调用方（agent）分流用的，不是给人读的。
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ── 名字与根（纯函数，可单测）────────────────────────────────────────


def sanitize_project_name(seed: str) -> str:
    """把用户输入的名字归一成**一个安全的目录名段**（对应 `projectFolderName`
    那两步：先清洗文件名，再取跨平台安全的 basename）。

    Why 是"归一"而不是"校验失败就报错"：这两步的顺序就是这样——非法字符
    换成空格、压掉多余空白、掐到 20 字，**然后**才判"是不是空 / 是不是保留名"。
    用户打「任务: A」得到的是「任务 A」而不是一条报错。

    三处防御：
    - 非法字符 → 空格，连续空白压一个；
    - 掐到 20 字（按**码点**切，不是字节）；
    - 首尾的点与空格去掉、开头的点串去掉——`..` 是路径穿越，
      `.foo` 在 Windows 上打不开。
    """
    if not isinstance(seed, str):
        return ""
    # Why `trim_text` 而不是 `str.strip()`：下面四跳对应「替换非法字符 → 压空白 →
    # trim → 去开头的点串 → 再 trim」这一串归一——
    # `String.trim` 与 `str.strip` 去的字符**双向不同**（JS 多去 BOM `U+FEFF`、
    # Python 多去 `U+0085` 与 `U+001C-1F`），在这条路上后果是**目录名两两不同**
    # （K5 检查逮出来的五处之一，闸＝`tests/canvas/test_bare_strip_call_sites.py`）。
    cleaned = _ILLEGAL_NAME_CHARS.sub(" ", seed)
    cleaned = trim_text(re.sub(r"\s+", " ", cleaned))
    cleaned = trim_text(cleaned.lstrip("."))
    if not cleaned:
        return ""
    characters = list(cleaned)
    if len(characters) > PROJECT_NAME_MAX_CHARS:
        # 同族（取前 N 个字符再 trim）。
        cleaned = trim_text("".join(characters[:PROJECT_NAME_MAX_CHARS]))
    if not cleaned or _RESERVED_BASENAME.match(cleaned):
        return ""
    return cleaned


def resolve_projects_root(workspace_dir: Path) -> Path:
    """项目根：env `STARDUST_PROJECTS_DIR` 优先，缺省＝**当前工作区的父目录**。

    Why 缺省是这个：部署形态就是"一块画布 = 一个目录"（部署形态那一节），
    那么"多块画布"的自然形态就是**同一个父目录下的兄弟目录**——零配置即可用，
    与 `<ProjectsRoot>/<创作页>/` 同形。
    """
    # 同族（空值安全的 trim）。
    configured = trim_text(os.environ.get(PROJECTS_ROOT_ENV, ""))
    if configured:
        return Path(configured).expanduser()
    return Path(workspace_dir).parent


def _now_ms() -> int:
    """`Date.now` 的同位物（毫秒整）。createdAt 的值＝**建项目这一刻**，
    由写侧定下落盘——不从文件系统反推（不 stat
    birthtime），读侧也不许用 now 装门面。"""
    return int(time.time() * 1000)


def _finite_number_or(value: Any, fallback: int | float) -> int | float:
    """`finiteNumberOr` 的同形物：**有限数字原样收**，其余一律退兜底。

    ★ **不截断**（1.5 收 1.5）。判据很明确：`revision` 截断、对
    `createdAt`/`updatedAt` **不截断**——"时间戳不截断"是**刻意的**，
    不是漏写。本实现写侧恒写毫秒整数（`_now_ms`），浮点只可能出现在
    手改的边车里，读回照原样返回（与读端同形）。

    三处防御（都是 Python 侧才有的形状，逐条挡在兜底上）：
    - bool 单独排除——`True` 是 `int` 的实例，而布尔不是数字；
    - NaN/±Inf 退兜底（"finite"那一半）；
    - 超大整数（手改档能塞进任意精度 int）过 `math.isfinite` 会 **OverflowError**
      ——列表路由不该被一个时间戳炸成 500，退兜底（`isFinite` 判据同样退）。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    try:
        return value if math.isfinite(value) else fallback
    except (OverflowError, ValueError, TypeError):  # 任意精度 int / 怪类型
        return fallback


def _read_project_meta(directory: Path) -> dict[str, Any]:
    """读项目元数据边车；缺文件／坏 JSON／非 UTF-8／不是对象 ⇒ 空表。

    缺文件是**常态**（存量项目没有这份文件），不算异常、不记日志；**其余**
    OSError（权限、被锁）与非 UTF-8（`UnicodeDecodeError` 是 `ValueError`、
    **不是** `OSError`——不单独接住它会穿透出去把整张列表炸成 500）记一条 warn
    （禁止静默失败），但读回照走兜底——一个时间戳不该让列表炸掉。坏档同理。
    """
    meta_path = directory / PROJECT_META_FILE_NAME
    try:
        raw = meta_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as error:
        logger.warning("project meta %s is unreadable: %s", meta_path, error)
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        logger.warning("project meta %s is not valid JSON", meta_path)
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _stored_created_at(directory: Path) -> int | float:
    """读回落盘的 createdAt：缺／坏 ⇒ 0。

    ★ 不做 stat 兜底、不用 now 装门面：存量项目如实报 0（存量不迁移，
    读回归一）。**浮点原样保留不截断**（见 `_finite_number_or`）。
    """
    return _finite_number_or(
        _read_project_meta(directory).get(CREATED_AT_KEY), CREATED_AT_MISSING_FALLBACK
    )


def _atomic_write_text(target: Path, text: str) -> None:
    """把文本以「同目录临时文件 + `os.replace`」原子落到 `target`。

    ★ P-120：临时名必须**每次调用唯一**（pid＋线程 id＋uuid）。只用 pid 时，
    同一进程内两个线程写同一个目标会撞同一个临时文件（后到的 `write_text`
    当场 `PermissionError`，`os.replace` 也会互相抢）。
    ★ 唯一临时名只解决"撞临时文件"；Windows 上多个线程同时 `os.replace` 到
    **同一个目标**本身会以 WinError 5（拒绝访问）失败（核对唯一名之后仍有
    2-3 个线程抛错）⇒ 进程内把替换串行化。跨进程由工作区单实例锁保证同一
    工作区只有一个写者，不另做跨进程锁。
    ★ 失败时清掉自己那份临时文件；成功时它已被 replace 移走。
    """
    temporary = target.with_name(
        f"{target.name}.tmp-{os.getpid():x}-{threading.get_ident():x}-{uuid.uuid4().hex}"
    )
    try:
        temporary.write_text(text, encoding="utf-8")
        with _PROJECT_FILE_REPLACE_LOCK:
            os.replace(temporary, target)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError as cleanup_error:
            logger.warning(
                "failed to remove temporary file %s: %s", temporary, cleanup_error
            )


def _write_project_meta(directory: Path, created_at_ms: int) -> None:
    """把 createdAt 落盘（建项目那一刻写一次；此后不跟着画布保存走）。

    原子写走 `_atomic_write_text`（临时文件 + `os.replace`）：直接写可能留
    半份 JSON，而读侧对半份 JSON 的语义是"坏档兜底 0"——建项目不该制造那个现场。
    """
    _atomic_write_text(
        directory / PROJECT_META_FILE_NAME,
        json.dumps({CREATED_AT_KEY: created_at_ms}),
    )


def _modification_time_ms(directory: Path) -> int:
    """updatedAt 的现行口径（画布文件 mtime，毫秒；没有画布文件退目录 mtime）。

    **P7-6 不动这个口径**（本仓是 mtime，不是项目级动作 bump 的存储值——
    意图同机制不同，两头各有源，记录差异即可）。OSError 往上抛，
    由 `_entry_for` 接——mtime 读不动就是"updatedAt 缺失"的那一格。
    """
    canvas_path = directory / CANVAS_FILE_NAME
    stamp = canvas_path.stat().st_mtime if canvas_path.is_file() else directory.stat().st_mtime
    return int(stamp * 1000)


def _entry_for(directory: Path, root: Path, current: Path) -> dict[str, Any]:
    """把一个子目录读成一条项目条目
    （`{name, dir, canvasPath, isCurrent, createdAt, updatedAt}`）。

    两个时间戳两条源，各归各（不合并）：

    - `createdAt`＝**落盘存储值**（建项目那一刻写进 `.project.json`；读回缺/坏
      ⇒ 0）。不 stat、不现算 now。
    - `updatedAt`＝画布文件的 mtime（毫秒），没有画布文件时退目录 mtime——
      按「最近更新」排序（i18n `project.sort.updated`），本文件沿用
      同一语义；排序口径仍按它（「最近创建」档是前端第三档，P7-6 不动排序）。
    - mtime 读不动（目录被删/被锁的竞态）＝updatedAt 缺失 ⇒ 退回 createdAt
      （同款兜底）；存量项目 createdAt 也是 0 ⇒ 终点仍是 0，
      与 P7-6 之前的行为同形。
    """
    created_at = _stored_created_at(directory)
    try:
        updated_at = _modification_time_ms(directory)
    except OSError as error:  # 竞态：扫到一半目录被删/被锁
        logger.warning("project entry %s is unreadable: %s", directory, error)
        updated_at = created_at
    return {
        "name": directory.name,
        "dir": str(directory),
        "canvasPath": str(directory / CANVAS_FILE_NAME),
        "isCurrent": os.path.normcase(str(directory)) == os.path.normcase(str(current)),
        "createdAt": created_at,
        "updatedAt": updated_at,
        # 根目录直接列出来的那一格是不是本进程当前绑着的那一块（切走之后它仍在这张表里）
        "isRoot": os.path.normcase(str(directory)) == os.path.normcase(str(root)),
    }


def list_projects(root: Path, current_workspace: Path) -> list[dict[str, Any]]:
    """遍历项目根，列出**一格画布一条**的条目表（按最近更新倒序、同刻按名字）。

    Why 判据是"目录里有一份 `canvas.json`"：那就是本仓对"一块画布"的定义
    （`workspace_dir / CANVAS_FILE_NAME`）。**没有它的目录不是画布**——项目根底下
    常常还躺着别的东西（素材、备份），列进来只会让用户以为那些也能开。
    唯一例外：**当前工作区自己**永远在表里（它是进程绑着的那一块，哪怕盘上刚被清）。

    三处防御：根不存在 → 空表（不是异常：还没建过任何项目是正常态）；单个目录
    读不动 → 记一条 warn 后跳过（`.stardust` 一类的隐藏目录直接不看）。
    """
    entries: list[dict[str, Any]] = []
    if not root.is_dir():
        return entries
    try:
        children = list(os.scandir(root))
    except OSError as error:
        logger.warning("projects root %s is unreadable: %s", root, error)
        return entries
    seen_current = False
    for child in children:
        if child.name.startswith("."):
            continue
        try:
            is_directory = child.is_dir()
        except OSError as error:
            logger.warning("project entry %s is unreadable: %s", child.name, error)
            continue
        if not is_directory:
            continue
        directory = Path(child.path)
        entry = _entry_for(directory, root, current_workspace)
        if not (directory / CANVAS_FILE_NAME).is_file() and not entry["isCurrent"]:
            continue
        seen_current = seen_current or entry["isCurrent"]
        entries.append(entry)
    if not seen_current:
        current_dir = Path(current_workspace)
        fallback = _entry_for(current_dir, root, current_dir)
        fallback["isCurrent"] = True
        entries.append(fallback)
    entries.sort(key=lambda item: (-int(item["updatedAt"]), str(item["name"])))
    return entries


def create_project(root: Path, raw_name: str, *, current: Path) -> dict[str, Any]:
    """在项目根下建一格新画布目录，并**写一份空画布**（由仓库自己的 `empty_canvas()` 造）。

    Why 要写这一份（部署后验证逮出来的缺陷，**修正了本包第一版**）：
    列表的判据是"目录里有 `canvas.json`"（见 `list_projects` 的 Why），而空目录在
    "还没被打开过"时**恰好没有**这份文件 ⇒ **新建完的项目在列表里看不见**（8102 核对：
    建 `a14-probe-8102` ⇒ `GET /api/projects` 只回 6 条、它不在里面；切进去一次之后才出现）。
    用户面形态是"点了创建、界面什么都没发生"——正是"看起来成功"的坏形态。

    Why 用 `empty_canvas()` 而不是手写那份字面量：空画布**只有一份定义**（`canvas/models.py`
    的工厂就是服务在 ENOENT 时吐的那一个）——手写一份会把定义劈成两半
    （长得像的要先证明是同一个）。写盘用**临时名 + `os.replace`**：直接写
    有可能留半份 JSON，而半份 JSON 在这个仓里的语义是"坏画布、留证后替换"
    （`service._parse_canvas` 那一族）——建项目这一步不该制造一个需要修复的现场。

    名字走 `sanitize_project_name`（外部输入先清洗再处理）；清洗后为空、或目标
    已存在 ⇒ 抛带码的 `ProjectError`（**不静默改名**——用户打的字被悄悄换掉是
    "看起来成功"的坏形态）。

    P7-6 追加：建成的同一刻把 `createdAt` 写进 `.project.json` 边车
    （"建时存储值"语义，见模块 docstring「两个时间戳」）。
    """
    name = sanitize_project_name(raw_name)
    if not name:
        raise ProjectError(
            PROJECT_NAME_INVALID_CODE,
            f"Project name must contain at least one usable character (max {PROJECT_NAME_MAX_CHARS}).",
        )
    directory = Path(root) / name
    if directory.exists():
        raise ProjectError(PROJECT_EXISTS_CODE, f"名为 {name} 的项目已存在。")
    try:
        directory.mkdir(parents=True, exist_ok=True)
        _write_empty_canvas(directory / CANVAS_FILE_NAME)
        # createdAt 在**建项目这一刻**定值落盘（建时存储值语义）。
        # 排在空画布之后：两份都落成了这一格才算建成——meta 写失败也走
        # 同一条 ProjectError 通道（不静默：半格会让读回兜底出 0，那是坏形态）。
        _write_project_meta(directory, _now_ms())
    except OSError as error:
        logger.error("failed to create project %s: %s", directory, error, exc_info=True)
        raise ProjectError(PROJECT_SWITCH_FAILED_CODE, f"创建项目失败：{error}") from error
    logger.info("project created: %s", directory)
    # ★ 回体那一行的 `isCurrent` 拿的是**进程真绑着的那一格**（不是「刚建出来这一格」）——
    # P5 岗观察、本岗定案：第一版传的是 `directory` 自己 ⇒ 回体恒
    # `isCurrent: true`，而进程实际还绑在别处（列表侧那一格算得对）⇒ 同一个字段在
    # 两条面上两个意思。**`current` 收成必填关键字参数**（不给默认值）：少一个
    # 「忘了传」的分支，调用方只能显式回答「现在绑的是谁」。
    return _entry_for(directory, Path(root), Path(current))


def _write_empty_canvas(canvas_path: Path) -> None:
    """把仓库**唯一**那份空画布落到盘上（原子写见 `_atomic_write_text`）。

    Why 从 `canvas.models` 取工厂而不是在本模块里拼字典：那一份就是服务在"画布文件不在"
    时吐给调用方的同一个对象）——两处各写一份 = 两处会各自漂。
    """
    from canvas.models import empty_canvas

    _atomic_write_text(canvas_path, json.dumps(empty_canvas(), ensure_ascii=False, indent=2))


# ── 切换（本文件的机器核心）────────────────────────────────────────────


def _preflight_workspace_open(canvas_path: Path) -> None:
    """试开一次目标工作区，**马上关掉**：只为让"拒启闸"在动手之前就说话。

    Why 值得多开一次（对"一个 HTTP 请求触发的动作"是划算的）：真正那一次换绑发生在
    停监听**之后**（`Canvas.rebind` 里开新库那一步），它一旦抛，事件源已经停了
    ——进程没坏，但"旧工作区一个字节都没动"这条承诺就不完整了。预检把失败挪到
    **什么都还没停**的那一刻：抛出去的形状与真开时是同一族（恢复必需／迁移拒搬／
    schema 领先／整数溢出／服务那一段的人话），翻成码之前不看类型、只看"开不开得起来"。

    收尾用 `vault_store.close()`（公开面，与 `entry.shutdown_workspace_index` 同一个出口）：
    这不是"关掉目标工作区"——真开时还会再开一次（同一个库再开一次是常态，本仓的空转
    用例天天这么干）。
    """
    from canvas.service import Canvas

    try:
        probe = Canvas(Path(canvas_path))
        probe.vault_store.close()
    except Exception as error:  # noqa: BLE001 —— 五类拒启都从这一句出来，翻成带码的业务错
        logger.error("workspace switch refused by %s: %s", canvas_path, error, exc_info=True)
        raise ProjectError(
            PROJECT_SWITCH_FAILED_CODE, f"打开目标项目失败：{error}"
        ) from error


def _in_flight_group_ids(executor: Any) -> list[str]:
    """本进程里正在跑的群组 id（`CanvasGroupExecutor.running` 是一个**公开字段**）。

    没有执行器（测试里的极简 app）＝没有在跑的活。
    """
    running = getattr(executor, "running", None)
    if not isinstance(running, dict):
        return []
    return sorted(str(key) for key in running)


def _prune_stale_canvas_tmp_files(workspace_dir: Path) -> None:
    """清扫硬杀/断电留下的 `canvas.json.tmp-*`（P-127）。

    Why 只删 0 字节或超龄：`replace_durably` 的失败路径已经 unlink；能留在地上的
    只有崩溃那一瞬。口径是**非 0 字节且新鲜的 tmp 不删**（可能正被写），
    **0 字节的照删**（空文件不承载可写内容，按崩溃残件处理），超龄的也删。
    Why 不碰 `canvas.json`：清扫是旁路动作，画布本体一个字节都不该动。
    """
    now = time.time()
    try:
        candidates = list(workspace_dir.glob(CANVAS_TMP_FILE_GLOB))
    except OSError as error:
        logger.warning("canvas tmp cleanup: list failed for %s: %s", workspace_dir, error)
        return
    for path in candidates:
        try:
            if path.is_symlink() or not path.is_file():
                continue
            stat = path.stat()
            age = now - stat.st_mtime
            if stat.st_size != 0 and age <= STALE_CANVAS_TMP_MAX_AGE_SECONDS:
                continue
            path.unlink()
            logger.info(
                "canvas tmp cleanup: pruned %s (size=%d age=%.0fs)", path, stat.st_size, age
            )
        except FileNotFoundError:
            continue
        except OSError as error:
            logger.warning("canvas tmp cleanup: skip %s: %s", path, error)


async def switch_workspace(app: Any, target_dir: Path) -> dict[str, Any]:
    """把本进程绑着的工作区换到 `target_dir`（同进程内换一块画布）。

    次序与逐段的理由：见模块 docstring 那张图（**先建新（预检）、后停旧**是有意的）。

    失败面（每一支都有明确后果，不许静默）：
    - 目标就是当前那一块 ⇒ **空操作**（回 `changed: False`，不重建、不重启监听）；
    - 有群组在跑 ⇒ `ProjectError(PROJECT_SWITCH_BUSY)`，**一个字节都不动**；
    - 目标库建不起来 ⇒ `ProjectError(PROJECT_SWITCH_FAILED)`，**监听还在、旧工作区仍在服役**；
    - 换绑之后起监听失败 ⇒ 抛（此时库已经换好：这是**部分成功**，如实报，
      交给调用方决定——与 `entry.main` 里"起不来不降级"同口径）。
    """
    # 延迟 import：`server.entry` / `server.app` 都反向依赖本条链
    # （entry → app → routers → 本模块），模块级 import 会成环。
    from canvas.service import Canvas
    from server import entry

    target = Path(target_dir).resolve()
    canvas_path = target / CANVAS_FILE_NAME
    service = app.state.canvas_service
    current_dir = Path(service.workspace_dir).resolve()
    if target == current_dir:
        return {
            "ok": True,
            "changed": False,
            "dir": str(current_dir),
            "name": current_dir.name,
        }

    # ── 闸：本进程在跑的活 ───────────────────────────────────────────
    executor = getattr(app.state, "canvas_group_executor", None)
    busy = _in_flight_group_ids(executor)
    if busy:
        raise ProjectError(
            PROJECT_SWITCH_BUSY_CODE,
            "This project still has a running task; wait for it to finish before switching.",
        )

    # ── 目标工作区锁：被别人持有 ⇒ 拒绝换绑（旧工作区继续服役）─────────
    # 用户定案「工作区级锁为主」；`switch_workspace` 是**第三条路**
    #（不过 `entry.main`）⇒ 锁必须跟着换绑：先取新、后放旧（先建新后停旧）。
    from server.instance_guard import (
        WorkspaceInstanceBusyError,
        acquire_workspace_lock,
        current_workspace_lock,
        release_workspace_lock,
    )

    try:
        target_lock = acquire_workspace_lock(target)
    except WorkspaceInstanceBusyError as error:
        raise ProjectError(PROJECT_SWITCH_FAILED_CODE, str(error)) from error

    # 目标锁的**所有权转移点**：`service.rebind` 成功之前，任何异常（预检拒启、
    # 停监听失败、换绑抛错）都必须退回本次取到的目标锁；成功之后目标工作区已经
    # 接手，锁留在本进程（换绑后的失败是已记录的部分成功，不退——退了就无主）。
    target_lock_transferred = False
    try:
        # ── 预检（失败 ⇒ 旧工作区一个字节都没动；目标锁由 finally 当场退回）──
        from server.app import _build_group_executor

        _preflight_workspace_open(canvas_path)

        # P-127：预检通过、确实要切了，才动目标盘——被拒的切换必须「一个字节都不动」。
        # 只删 0 字节或超龄 tmp，不碰 canvas.json，也不碰正在写的新鲜 tmp。
        await asyncio.to_thread(_prune_stale_canvas_tmp_files, target)

        # ── 停恢复：必须在 rebind 之前（切换次序那一节）──────────────────
        # 在飞那一笔被取消（引擎的 finish 不 settle）⇒ 旧账本保持 `cloud_pending`，
        # 切回来时还能续跑；旧 handler 同时摘掉，避免切换窗口里冷加载把孤儿喂给停掉的服务。
        recovery = getattr(app.state, "generation_recovery", None)
        receipt_recovery = getattr(app.state, "receipt_recovery", None)
        if receipt_recovery is not None:
            await receipt_recovery.stop()
        if recovery is not None:
            await recovery.stop()
            service.set_receipt_orphan_handler(None)

        # ── 停旧：先断事件源（监听停掉之后，旧工作区不会再被写）──────────
        entry.dispose_workspace_watcher()

        # ── 就地换绑：**同一个服务对象**换到新画布（`Canvas.rebind`）──
        # Why 不换对象：`create_app` 里 **18 处**（17 条路由 handler ＋
        # `_count_canvas_nodes_for_assets`）＋ `create_small_routes` 一族**闭包捕获**
        # 了这一个对象，`app.state` 是另一条读法——换对象 = 一半消费者留在旧工作区
        # （真跑形态：`/api/workspace` 已是新格、`GET /api/canvas` 还在旧格）。
        service.rebind(canvas_path)
        target_lock_transferred = True
    finally:
        # 只退**本次获取**的那一把（重入时是 count-1，不影响别的持有者）；
        # 旧工作区的锁不在这里动——记在下面换绑成功之后。
        if not target_lock_transferred:
            release_workspace_lock(target_lock)

    # 旧工作区的锁随换绑释放（新锁已在手——先建新后停旧；旧工作区此刻起不再被本进程写）。
    old_lock = current_workspace_lock(current_dir)
    if old_lock is not None:
        release_workspace_lock(old_lock)

    # ── 换绑：先作废跟工作区走的键，再挂那两件按旧 vault 建出来的 ────
    # `canvas_tags_service` 要**先拿在手上**再作废：它和 `canvas_service` 同款——
    # `create_app` 里那**六条 tag 路由**（tag-registry／tags／tags/{id}／tags/order／
    # impact／DELETE）闭包捕获的是**这一个对象**，`app.state` 那个键没有消费者读
    # （K1：原来换绑一个新对象＝空转 ⇒ 六条路由攥着已关闭的库、
    # 切一刀就全断且切回也不恢复）⇒ 必须**就地换**（`CanvasTags.rebind`）。
    tags_service = getattr(app.state, "canvas_tags_service", None)
    for key in WORKSPACE_SCOPED_STATE_KEYS:
        if hasattr(app.state, key):
            delattr(app.state, key)
    app.state.canvas_service = service
    if tags_service is not None:
        tags_service.rebind(service.vault)
        app.state.canvas_tags_service = tags_service
    app.state.canvas_group_executor = _build_group_executor(app, service)
    # 旧执行器的 httpx 连接池要收掉（`_app_lifespan` 退场时走的是同一句）。
    # Why 是 await：`aclose()` 是协程；本函数本来就在事件循环里跑（路由）。
    await _close_old_executor(executor)

    # ── 起新恢复：新执行器/新账本/新缓存都已就位（切换次序：新执行器就位之后起新恢复）──
    if getattr(app.state, "generation_recovery_enabled", False):
        from server.app import build_generation_recovery, build_receipt_recovery

        new_recovery = build_generation_recovery(app, service)
        if new_recovery is not None:
            app.state.generation_recovery = new_recovery
            new_receipt = build_receipt_recovery(app, service, new_recovery)
            if new_receipt is not None:
                app.state.receipt_recovery = new_receipt
                new_receipt.start()
                service.set_receipt_orphan_handler(new_receipt.handle_receipt_orphans)
            await new_recovery.start()

    # ── 起重（次序照 `entry.main` 的启动序列）─────────────────────
    # `boot_workspace` 自己会做第四步（回收站绑新服务）与 ②③① 三件 —— 这里**不再**
    # 自己绑一遍（两种绑法 = 两条真值；同一个进程级单例只认 `boot_workspace` 那一个口）。
    # 索引那一件也**不**在这里做：换绑已经把旧库照关机口径收尾、新库已经在手，
    # 再调 `entry.shutdown_workspace_index()` 会把**新**库关掉（它读的是同一个对象）。
    entry.start_workspace_watcher(service)
    entry.boot_workspace(service)

    logger.info("workspace switched: %s → %s", current_dir, target)
    return {
        "ok": True,
        "changed": True,
        "dir": str(target),
        "name": target.name,
        "previousDir": str(current_dir),
    }


async def _close_old_executor(executor: Any) -> None:
    """收掉被换下去那个执行器的连接池（没有执行器＝空操作）。"""
    if executor is None:
        return
    from server.app import _close_generation_http_client

    await _close_generation_http_client(executor)


__all__ = [
    "CANVAS_FILE_NAME",
    "PROJECTS_ROOT_ENV",
    "PROJECT_EXISTS_CODE",
    "PROJECT_NAME_INVALID_CODE",
    "PROJECT_NOT_FOUND_CODE",
    "PROJECT_SWITCH_BUSY_CODE",
    "PROJECT_SWITCH_FAILED_CODE",
    "PROJECT_NAME_MAX_CHARS",
    "ProjectError",
    "WORKSPACE_SCOPED_STATE_KEYS",
    "create_project",
    "list_projects",
    "resolve_projects_root",
    "sanitize_project_name",
    "switch_workspace",
]
