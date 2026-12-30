r"""诊断包（链E·可观测性第三笔 A7）。

## 本文件补的是什么

"出事时你手上有什么"的最后一格是**"把东西交出去"**。链A 把日志落到盘上、链E·第二笔
给每次请求发了号；本文件把它们连同环境事实打成一个 zip。**只做三件**：采集（白名单）、
打包（**标准库 `zipfile`，零新依赖**）、一个触发口（`POST /api/diagnostics/bundle`，
在 `server/routers/diagnostics.py`）。**不做**：前端按钮、上传、自动上报（出网）。
CLI 兜底＝直接调本模块：`collect_diagnostics(bundle_dir())`。

## 白名单就是本文件的安全边界

脱敏是**日志那一层**已经做完的事（`logging_setup.RedactionFilter`：`sk-`／`Bearer`／
`key=…` 一族在**入队之前**换成 `***`；**路径一层见下一节**）；本文件的职责是**别把没脱敏
的东西装进去**。
装五类：`logs/backend.log*`（密钥已由日志层在**入队之前**脱敏；**包内副本再补一遍路径**
——盘上原件不动，见「日志成员的路径脱敏」）／
`crashes/crash-*.json`（链E·第四笔的崩溃判定记录，**原样收**——它自己就是白名单形状：
只有时间／进程／版本，`crash_watch.py` 的七格，**不含任何用户内容**）／
`manifest.json`（本文件自己算出来的版本／进程／平台事实，外加**四格环境自检**
`environment`——`environment_report.build_environment_report()` 的结果，**值经出口脱敏后**转交）／
`config.json`（**只列白名单 env** 的键名与非敏感值；值里的路径同样脱敏）／`README.txt`（里面有什么、
**里面没有什么**）。
**绝不装**：画布内容与素材（`canvas.json`、资产中心库、任何用户文件）、未白名单的
环境变量、任何内存／进程转储。

## 导出前脱敏（P1「崩溃后拿得到一手信息」缺口）

白名单决定"装什么"，这一段决定"装进去之前先去掉谁"：**manifest 里的绝对路径**
（`logDir` 与 `environment` 里的 `ffmpeg.path` 一类）、**config.json 的白名单值**里的
家目录／用户名，一律换 `%USERPROFILE%`／`%APPDATA%` 一类占位；`environment` 里所有
字符串再走一遍既有 `redact_urls_in_text`（URL userinfo／query、`token=…` 一族），
键名可疑的字段整段遮成 `***`。**只换值、不增删 manifest 的键**——形状仍是 14 键。

## 日志成员的路径脱敏（P1 残项）

**盘上的日志不动，包里的副本洗路径**：`logging_setup.RedactionFilter` 在**入队之前**
洗的是密钥（`sk-`／`Bearer`／`key=…`），它**不管**用户名路径；日志里 `C:\Users\alice\…`
这类内容会随包交给支持。本文件在**导出时**对 `logs/` 成员补一遍**路径层**
（`redact_paths_in_text`：家目录根 → `%USERPROFILE%`／`%TEMP%` 一类占位，
`C:\Users\<名>\`／`/home/<名>/`／当前用户名任意段 → `<user>`；盘符、层级、扩展名保留）。

三条边界写死在这里：

* **只加工包内副本**：磁盘上的 `backend.log*` 一个字节不动——一手证据仍在盘上；
  包里那份是"可交出去的副本"，README 也这么写。
* **只洗路径**：URL 凭据与 token 不在这里二次加工（入队前已洗；再加一遍只会多一层
  证据加工面）；`crashes/` 仍**字节级原样**收——它自己就是白名单七格
  （`crash_watch.py`），不含用户内容。
* **字节保真**：日志按 UTF-8（`logging_setup.LOG_FILE_ENCODING`）用
  `surrogateescape` 解码／回编码——除被替换的路径段外字节级不变，非法字节也不会
  让诊断包打不出来（更不会被静默替换）。zip 成员的时间戳／属性按源文件保留。

**UNC 不动**（判断）：`\\server\share` 的 server/share 是机器／共享标识，不是本地
用户名；manifest/config 侧那是 `redact_urls_in_text` 的活，日志侧本文件只做路径。
当前用户名作为段出现在 UNC 里时，仍会被"当前用户名任意路径段"那条兜底规则洗掉。

**已知边界**：用户名带空格且**后面没有分隔符**（如行尾 `C:\Users\John Doe`）时只能
按单 token 洗到 `John`——允许空格跨过散文会把 `C:\Users\alice because …` 整句吃掉；
当前用户的家目录根是**整段**替换，所以本机带空格用户名在正常路径里不受此限。
日志成员按**单文件整体**读入内存（支持包量级；单日日志真到上百 MB 时再改流式）。

**脱敏失败＝不出包**：日志读取／路径脱敏抛错先记 error，半包由写包那条 except 清掉，
原样往上抛——与 manifest/config 的失败面同一条。

**manifest/config 的脱敏失败＝不出包**：`_redact_text` 抛错先记 error 再原样往上抛，
`collect_diagnostics` 在**打开 zip 之前**完成 manifest/config 的脱敏与序列化 ⇒ 不会留下
一个未脱敏的半包。

## 落点与防穿越

`<resolve_log_dir() 的父级>/diagnostics/`（部署机上就是 `%APPDATA%\Stardust\diagnostics`，
与 `logs` 同级）。包名 `diagnostics-<UTC 时间戳（含微秒）>.zip`，撞名补 `-1`／`-2`
（**不覆盖**）。落点**只能是目标目录的直接子项**——`_bundle_path_within` 拿 `resolve()`
后的父目录比，这是"不许任意路径写"那一格的**代码面**闸（不是靠"名字是内部拼的"）。

## 事件循环（工程规范第 1 条）

采集是 I/O 重活（遍历日志目录、压缩、写盘）⇒ `collect_diagnostics` 是**同步**函数，
调用方必须 `asyncio.to_thread` 包着调（路由那一条就是这么做的；
`tests/server/test_diagnostics.py` 按线程 id 咬它）。

## 「服务启动时刻」是诚实标注的，不是编的

`manifest.json` 的 `serviceStartedAt` ＝**本模块的导入时刻**，并配一格
`serviceStartedAtSource: "module-import"` 说明来路：本进程里**没有**更早的可观测点
（生产入口 `entry.main` 第一件事是 `create_app`，而 `create_app` 走到路由注册段就 import
本模块）⇒ 它是"进程启动时刻"的一个**上界**（早于它的时刻无从观测）。不改名冒充精确值。

## 保留策略（「诊断包前端按钮」上线前置补的第二格）

落点 `diagnostics/` 不在日志轮转的管辖内（`logging_setup` 的 `TimedRotatingFileHandler`
只轮转、只清理 `backend.log*`），而按钮上线后用户会反复点 ⇒ **只留最新
`BUNDLE_KEEP_LIMIT`（10）份**：`prune_old_bundles` 在每次**成功写出新包之后**按 mtime
新→旧清理，超过上限的旧包 unlink 掉。三条边界写死在这里：

* 只碰 `dest_dir` **直接子项**里文件名匹配 `diagnostics-*.zip` 的**普通文件**（目录、
  别的名字一律不动）；`unlink` 移的是链接本身，不跟随符号链接。
* **先落新包、再清旧的**——新包写完那一刻它就是"最新"的一份，不会被自己清掉。
* **清理坏了不影响出包**：单个文件删不掉（权限／占用）只 warn；清理器自己抛异常也只
  warn（`collect_diagnostics` 兜住）——善后失败不许赔上"新包已经写好"这个事实。

## 记录在案的边界（工程规范第 4 条：记录必须带出口）

* **包名唯一不是原子占位**（同进程并发两枪有极小概率选到同一个名字，后写覆盖前者）：
  按"支持包"的量级**接受**；**触发条件**＝将来做成"定时／自动导出"（并发量上来）。
  判据与现状见 `_unique_bundle_path` 的 docstring。
"""

from __future__ import annotations

import importlib.metadata
import itertools
import json
import logging
import os
import platform
import re
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final, Sequence

from canvas.asset_center.paths import STARDUST_ASSET_CENTER_DIR_ENV, STARDUST_DATA_DIR_ENV
# 崩溃记录的**名字**归 `crash_watch.py` 管（它写、本文件收）——glob 走它的常量，不抄一份
# 字面量：抄了就会漂，而漂的那一天是"崩溃记录静默不进包"（`tests/server/test_crash_watch.py`
# 里那条生产者侧证人咬的就是这个）。
from server.crash_watch import CRASH_FILE_GLOB
from server.environment_report import build_environment_report, redact_urls_in_text
from server.logging_setup import (
    LOG_DIR_ENV,
    LOG_FILE_ENCODING,
    LOG_FILE_NAME,
    LOG_LEVEL_ENV,
    REDACTED,
    redact,
    resolve_log_dir,
)
from server.projects import PROJECTS_ROOT_ENV

logger = logging.getLogger(__name__)

# ── 落点与包名 ────────────────────────────────────────────────────────

DIAGNOSTICS_DIR_NAME: Final = "diagnostics"
BUNDLE_NAME_PREFIX: Final = "diagnostics"
# 时间戳带微秒：连打两次也几乎不会撞名（补号是第二层保险，见 `_unique_bundle_path`）。
BUNDLE_TIMESTAMP_FORMAT: Final = "%Y%m%d-%H%M%S-%f"
BUNDLE_EXTENSION: Final = ".zip"
# 补号上限：到这里还挑不出名字＝时钟或目录坏了，响亮地失败（不静默、更不覆盖）。
UNIQUE_NAME_ATTEMPTS: Final = 64
# 保留策略：只留最新 N 份（产品口径见模块 docstring「保留策略」；改这个数＝改产品口径）。
BUNDLE_KEEP_LIMIT: Final = 10
# 清理只认这个 glob（直接子项、非递归）：名字不像包的东西一律不碰。
BUNDLE_FILE_GLOB: Final = f"{BUNDLE_NAME_PREFIX}-*{BUNDLE_EXTENSION}"

# ── 包内成员名 ────────────────────────────────────────────────────────

MANIFEST_MEMBER: Final = "manifest.json"
CONFIG_MEMBER: Final = "config.json"
README_MEMBER: Final = "README.txt"
LOGS_MEMBER_DIR: Final = "logs"
CRASHES_MEMBER_DIR: Final = "crashes"
# 日志成员＝`backend.log` 与轮转出来的 `backend.log.<日期>`（轮转语义在 `logging_setup`）。
LOG_FILE_GLOB: Final = f"{LOG_FILE_NAME}*"
# 崩溃成员＝`crash-*.json`（名字与 glob 都在 `crash_watch.py` 里，这里只借来扫）。
# 三件固定成员（顺序即写入序）——写包与那条 info 日志都拿它算条数，抽出来免得两处各写一份。
FIXED_MEMBERS: Final = (MANIFEST_MEMBER, CONFIG_MEMBER, README_MEMBER)

# ── config.json 的白名单 ──────────────────────────────────────────────
#
# 只有这些 env 会被收（**路径／级别**一类，非敏感）。键名一律取自各自的规范常量，
# 不抄字面量（抄了就会漂：同一个 env 名在本仓已经出现过第二份字面量）。
WHITELISTED_ENV_KEYS: Final = (
    LOG_DIR_ENV,  # STARDUST_LOG_DIR
    LOG_LEVEL_ENV,  # STARDUST_LOG_LEVEL
    PROJECTS_ROOT_ENV,  # STARDUST_PROJECTS_DIR
    STARDUST_DATA_DIR_ENV,  # STARDUST_DATA_DIR
    STARDUST_ASSET_CENTER_DIR_ENV,  # STARDUST_ASSET_CENTER_DIR
)
# 可疑键名的判据（小写子串）。白名单是代码、而代码也会改错 ⇒ 这是**第二道**闸：
# 将来谁往白名单里加了一个 `..._TOKEN`，这一层当场把它挡回去并留痕。
SUSPICIOUS_ENV_KEY_PARTS: Final = ("token", "secret", "key", "password")
SUSPICIOUS_ENV_KEY_MESSAGE: Final = (
    "[diagnostics] refusing to collect the env key %r (its name looks sensitive; "
    "review the whitelist in server/diagnostics.py)"
)

# ── 导出前脱敏：路径与凭据 ────────────────────────────────────────────
#
# manifest／config 不走 `logging_setup.RedactionFilter`（那一层只守日志）⇒ URL 凭据
# 继续借 `environment_report.redact_urls_in_text`，路径由本文件补一层。判据：**排障要看
# "在哪一类目录"，但不该看到"是谁的机器"** ⇒ 家目录/用户名换占位，其余结构保留。
USER_HOME_PLACEHOLDER: Final = "%USERPROFILE%" if os.name == "nt" else "~"
USER_SEGMENT_PLACEHOLDER: Final = "<user>"
REDACTED_VALUE_PLACEHOLDER: Final = REDACTED
# env 名 → 占位。只收**用户家目录一类**（`Program Files` 那种安装根不含个人信息，不遮）。
# `%PUBLIC%` 必须在表里：否则通用 `...\Users\<名>\` 规则会把 "Public" 当成用户名。
PATH_ROOT_ENV_PLACEHOLDERS: Final = (
    ("TEMP", "%TEMP%"),
    ("TMP", "%TEMP%"),
    ("LOCALAPPDATA", "%LOCALAPPDATA%"),
    ("APPDATA", "%APPDATA%"),
    ("USERPROFILE", USER_HOME_PLACEHOLDER),
    ("HOME", USER_HOME_PLACEHOLDER),
    ("ONEDRIVE", "%ONEDRIVE%"),
    ("PUBLIC", "%PUBLIC%"),
)
# 根不在 env 里（另一个用户 / 另一块盘）时的兜底：只替换"用户名"那一段，保留目录结构。
# **用户名段允许空格，但只有后面紧跟分隔符时才启用**：错误文本里路径后面常跟散文
# （`C:\Users\alice because…`），无条件允许空格会把"alice because"整段当成用户名吃掉。
# 没有后续分隔符（行尾、引号前）就退回单 token 规则——宁可少洗一截空格名，
# 也不许吃掉散文；当前用户的家目录根在上表里是**整段**替换，带空格也不受影响。
_WINDOWS_USER_DIR_PATTERN: Final = re.compile(
    r"(?i)([A-Za-z]:[\\/]+(?:Users|Documents and Settings)[\\/]+)"
    r"(?:([^\\/\r\n:\s]+(?:[ ]+[^\\/\r\n:\s]+)*)(?=[\\/])|([^\s\\/]+))"
)
# POSIX 同理（macOS 的 `/Users/John Doe/` 允许空格；Linux `/home` 一般不收空格名）。
_POSIX_USER_DIR_PATTERN: Final = re.compile(
    r"(/(?:home|Users)/)"
    r"(?:([^/\r\n:\s]+(?:[ ]+[^/\r\n:\s]+)*)(?=/)|([^/\s]+))"
)
USERNAME_ENV_NAMES: Final = ("USERNAME", "USER", "LOGNAME")
PATH_ROOT_LOOKUP_FAILED_MESSAGE: Final = (
    "[diagnostics] could not resolve the home directory for path redaction: %s"
)
BUNDLE_REDACTION_FAILED_MESSAGE: Final = (
    "[diagnostics] redaction failed; refusing to write an unredacted bundle"
)
BUNDLE_PRECHECK_FAILED_MESSAGE: Final = (
    "[diagnostics] building the redacted manifest/config failed; no bundle was written"
)
# 日志成员解码用的错误处理器：合法 UTF-8 之外还有半截写入／二进制残渣时，按
# surrogateescape 原样往返——脱敏只换路径段，别的字节一个不许动（证据价值），
# 也不许因为一个坏字节让诊断包打不出来。
LOG_TEXT_DECODE_ERRORS: Final = "surrogateescape"
LOG_MEMBER_REDACTION_FAILED_MESSAGE: Final = (
    "[diagnostics] redacting the log member %s failed; refusing to write an unredacted bundle"
)

# README.txt：三行——这是什么／里面有什么／**里面没有什么**。
# ★ 链E·第四笔把 `crashes/` 挂进第二行（**仍三行**：这份 README 是给
#   用户看的，行数不该随手长）；第三行"里面没有"的承诺对新成员同样成立。
README_LINES: Final = (
    "这是 Stardust 网关的诊断包：排障时把运行信息一次性交给支持用。",
    "里面有：manifest.json（版本／环境／进程；本机路径已用 %USERPROFILE% 一类占位）、"
    "config.json（白名单环境变量；值同样脱敏）、"
    "logs/（已做密钥与路径脱敏的网关日志副本；盘上原件不动）、"
    "crashes/（上次异常退出的判定记录：只有时间／进程／版本）。",
    "里面没有：画布内容与素材文件，也没有任何密钥或凭据；本包只落在本机，不上传、不出网。",
)
README_TEXT: Final = "\n".join(README_LINES) + "\n"

# ── manifest.json 的版本来源（**拿不到就 null，不编**）──────────────────

# 应用版本＝本仓发行版元数据（`pyproject.toml` 的 name／version）；源码树上没装也拿得到。
APP_DISTRIBUTION: Final = "stardust-canvas"
UVICORN_DISTRIBUTION: Final = "uvicorn"
PYDANTIC_DISTRIBUTION: Final = "pydantic"

# 本进程可见的最初时刻（见模块 docstring 末节）；它决定了"服务跑了多久"。
SERVICE_STARTED_AT: Final = time.time()
SERVICE_STARTED_AT_SOURCE: Final = "module-import"

BUNDLE_FAILED_MESSAGE: Final = "[diagnostics] writing the bundle %s failed"
BUNDLE_CLEANUP_FAILED_MESSAGE: Final = (
    "[diagnostics] could not remove the partial bundle %s: %s"
)
BUNDLE_WRITTEN_MESSAGE: Final = "[diagnostics] bundle %s written (%d member(s))"
BUNDLE_PRUNED_MESSAGE: Final = "[diagnostics] pruned the old bundle %s"
BUNDLE_PRUNE_FAILED_MESSAGE: Final = (
    "[diagnostics] could not remove the old bundle %s: %s"
)
BUNDLE_PRUNE_STAT_FAILED_MESSAGE: Final = (
    "[diagnostics] could not stat the old bundle %s: %s"
)
BUNDLE_PRUNE_SKIPPED_MESSAGE: Final = (
    "[diagnostics] pruning the old bundles failed; the new bundle is unaffected: %s"
)
ENVIRONMENT_PROBE_FAILED_MESSAGE: Final = (
    "[diagnostics] the environment probe failed; manifest.environment carries the error: %s"
)


def utc_isoformat(timestamp: float) -> str:
    """epoch 秒 → ISO-8601（UTC，带偏移）——manifest 与出网体用同一种格式。"""
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def _package_version(distribution: str) -> str | None:
    """发行版版本；**查不到就 `None`**（装法异常时也在所不惜——宁可 null，不许编）。"""
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


def bundle_dir() -> Path:
    """默认落点：`resolve_log_dir()` 的**父级**下 `diagnostics/`（不落进 logs 里）。

    Why 落在日志目录的**旁边**而不是里面：日志链按 `backend.log*` 收文件、按天轮转，
    把 zip 混进去＝给轮转和排障都添噪音（"这个 `diagnostics-….zip` 是什么日志"）。
    """
    return resolve_log_dir().parent / DIAGNOSTICS_DIR_NAME


def _bundle_path_within(dest_dir: Path, stem: str) -> Path:
    """`<dest_dir>/<stem>.zip`；**结果必须是 dest_dir 的直接子项**，否则 `ValueError`。

    Why 有这一关（用例直接喂 `../` 咬它）：包名今天是内部常量拼的，但 `collect_diagnostics`
    的落点是**调用方给的**，将来还可能多一个 CLI ⇒ 拼路径这一格必须有代码面的闸，
    不能靠"名字是我们自己拼的"这个口头前提。
    """
    candidate = dest_dir / f"{stem}{BUNDLE_EXTENSION}"
    if candidate.resolve().parent != dest_dir.resolve():
        raise ValueError(f"bundle path {candidate} is not inside {dest_dir}")
    return candidate


def _unique_bundle_path(dest_dir: Path, timestamp: str) -> Path:
    """包名唯一（**不覆盖**）：`diagnostics-<时间戳>.zip`，撞了补 `-1`／`-2`…

    Why 两层：微秒时间戳让"连打两次"几乎不会撞；补号兜住"真撞上"（同一微秒、
    或同名文件已经躺在那里）。**不是**原子占位——同进程并发两枪仍有极小概率选到同一个
    名字，本文件按"支持包"的量级接受它（记录在案，不假装是锁）。
    """
    for attempt in itertools.count():
        if attempt >= UNIQUE_NAME_ATTEMPTS:
            raise FileExistsError(
                f"{UNIQUE_NAME_ATTEMPTS} bundle names are already taken in {dest_dir}"
            )
        suffix = "" if attempt == 0 else f"-{attempt}"
        candidate = _bundle_path_within(dest_dir, f"{BUNDLE_NAME_PREFIX}-{timestamp}{suffix}")
        if not candidate.exists():
            return candidate


def _is_suspicious_env_key(name: str) -> bool:
    """键名里带 `token`／`secret`／`key`／`password` 一律算可疑（小写子串判据）。"""
    lowered = name.lower()
    return any(part in lowered for part in SUSPICIOUS_ENV_KEY_PARTS)


def _normalized_path_root(value: str) -> str | None:
    """env 里的一个根 → 可匹配的绝对路径根；盘根（`C:\\`／`/`）与 UNC 共享根不收。

    Why 盘根不收：把 `C:\\` 换成 `%USERPROFILE%` 等于把整块盘都称作家目录，排障数据
    会失真；UNC 共享根同理——它的"共享名"不是用户名，且 `redact_urls_in_text` 已遮
    `\\\\server\\share` 前缀。
    """
    text = os.path.expanduser(value.strip().strip("\"'"))
    if not text:
        return None
    text = text.rstrip("\\/")
    if not text or not os.path.isabs(text):
        return None
    if os.name == "nt":
        anchor = Path(text).anchor.rstrip("\\/")
        if not anchor or text.lower() == anchor.lower():
            return None
    elif text == os.sep:
        return None
    return text


def _path_root_pattern(root: str) -> re.Pattern[str]:
    """把一个绝对路径根编译成"整段根 + 边界"正则（分隔符两种都认）。"""
    segments = [segment for segment in re.split(r"[\\/]+", root) if segment]
    if not segments:
        raise ValueError(f"empty path root: {root!r}")
    leading = r"[\\/]+" if root[:1] in ("\\", "/") else ""
    body = leading + r"[\\/]+".join(re.escape(segment) for segment in segments)
    flags = re.IGNORECASE if os.name == "nt" else 0
    return re.compile(rf"{body}(?=[\\/]|$)", flags)


def _path_roots() -> tuple[tuple[re.Pattern[str], str], ...]:
    """当前机器可识别的家目录根（长根在前，`%TEMP%` 先于 `%LOCALAPPDATA%`）。

    根来源＝白名单 env ＋ `Path.home()` 兜底；同一个根只留第一条（避免重复替换）。
    拿不到家目录只 warn、不炸（通用 `Users/<名>` 规则仍能兜住），但**不许静默**。
    """
    candidates: list[tuple[str, str]] = [
        (os.environ.get(name, ""), placeholder)
        for name, placeholder in PATH_ROOT_ENV_PLACEHOLDERS
    ]
    try:
        candidates.append((str(Path.home()), USER_HOME_PLACEHOLDER))
    except (OSError, RuntimeError) as error:
        logger.warning(PATH_ROOT_LOOKUP_FAILED_MESSAGE, error)
    roots: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw, placeholder in candidates:
        root = _normalized_path_root(raw)
        if root is None:
            continue
        key = root.lower() if os.name == "nt" else root
        if key in seen:
            continue
        seen.add(key)
        roots.append((root, placeholder))
    # 长根先替换：`%TEMP%` 在 `%LOCALAPPDATA%` 里面，先替换更具体的那一个。
    roots.sort(key=lambda item: len(item[0]), reverse=True)
    return tuple((_path_root_pattern(root), placeholder) for root, placeholder in roots)


def _path_roots_or_fail() -> tuple[tuple[re.Pattern[str], str], ...]:
    """`_path_roots()` 的外层版本：解析失败先记 error 再抛（调用方据此不出包）。"""
    try:
        return _path_roots()
    except Exception:  # noqa: BLE001 —— 脱敏失败＝不出包；日志之后照样原样抛
        logger.error(BUNDLE_REDACTION_FAILED_MESSAGE, exc_info=True)
        raise


def _current_usernames() -> tuple[str, ...]:
    """当前机器上可能出现在路径段里的用户名（env ＋ 家目录名），去重后全收。

    Why 不是只取第一个：Windows 上 `USERNAME` 与 `%USERPROFILE%` 的目录名**不一定同值**
    （域账号／改名后的配置目录核对会分叉，例：`USERNAME=Enterprise`、家目录名 `<user>`）
    ——只取一个就会漏掉另一条。拿不到家目录只 warn、不炸（通用 `Users/<名>` 规则仍兜底）。
    """
    names: list[str] = []
    for name in USERNAME_ENV_NAMES:
        value = os.environ.get(name, "").strip()
        if value and value not in names:
            names.append(value)
    try:
        home_name = Path.home().name
    except (OSError, RuntimeError) as error:
        logger.warning(PATH_ROOT_LOOKUP_FAILED_MESSAGE, error)
        home_name = ""
    if home_name and home_name not in names:
        names.append(home_name)
    return tuple(names)


def _redact_paths_with_roots(
    text: str, roots: Sequence[tuple[re.Pattern[str], str]]
) -> str:
    """路径脱敏的纯替换层：已知家目录根 → 占位；`Users/<名>` → `Users/<user>`。

    最后一道是"当前用户名出现在任意路径段"的兜底（如 `D:\\work\\alice\\...`）——
    只认**被分隔符夹住**的那一段，避免在散文里误伤同名普通词。
    """
    redacted = text
    for pattern, placeholder in roots:
        redacted = pattern.sub(placeholder, redacted)
    redacted = _WINDOWS_USER_DIR_PATTERN.sub(
        lambda match: f"{match.group(1)}{USER_SEGMENT_PLACEHOLDER}", redacted
    )
    redacted = _POSIX_USER_DIR_PATTERN.sub(
        lambda match: f"{match.group(1)}{USER_SEGMENT_PLACEHOLDER}", redacted
    )
    for username in _current_usernames():
        flags = re.IGNORECASE if os.name == "nt" else 0
        segment_pattern = re.compile(rf"([\\/]){re.escape(username)}(?=[\\/]|$)", flags)
        redacted = segment_pattern.sub(rf"\1{USER_SEGMENT_PLACEHOLDER}", redacted)
    return redacted


def redact_paths_in_text(text: str) -> str:
    """把文本里的家目录/用户名换成占位（URL 凭据仍归 `redact_urls_in_text`）。

    Why 与 URL 脱敏分开：两条出口要能按需组合（路径值只要路径那一遍；错误文本两遍
    都要），而 `environment_report` 不反向依赖本模块（依赖方向见 `crash_watch.py`
    对 `diagnostics → crash_watch` 的说明）。
    """
    return _redact_paths_with_roots(text, _path_roots_or_fail())


def _redact_log_member(member: str, source: Path) -> bytes:
    """把一份日志成员的**路径段**脱敏后返回字节（盘上原件不动）。

    Why 用 `surrogateescape`：日志是 UTF-8（`logging_setup.LOG_FILE_ENCODING`），但支持包
    必须能吞下半截写入／二进制残渣——按字节原样往返，除被替换的路径段外一个字节都不改
    （证据价值），也不让一个坏字节把诊断包打不出来。

    Why 只走路径层：密钥由 `RedactionFilter` 在入队前洗过；这里再洗 URL/token 只会多一层
    证据加工面（见模块 docstring「日志成员的路径脱敏」）。
    """
    try:
        blob = source.read_bytes()
        text = blob.decode(LOG_FILE_ENCODING, errors=LOG_TEXT_DECODE_ERRORS)
        redacted = redact_paths_in_text(text)
        return redacted.encode(LOG_FILE_ENCODING, errors=LOG_TEXT_DECODE_ERRORS)
    except Exception:  # noqa: BLE001 —— 脱敏失败＝不出包；日志之后照样原样抛
        logger.error(LOG_MEMBER_REDACTION_FAILED_MESSAGE, member, exc_info=True)
        raise


def _zip_info_for_member(member: str, source: Path) -> zipfile.ZipInfo:
    """按源文件的元数据造 ZipInfo（`writestr` 默认会把时间戳写成"现在"）。

    Why 保留 mtime／属性：日志成员换成脱敏后的字节之后，包内那份仍是"哪一天的日志"
    的证据；丢了时间戳等于丢了一半排障信息。压缩方式照旧用包级 `ZIP_DEFLATED`。
    """
    info = zipfile.ZipInfo.from_file(source, arcname=member)
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def _redact_text(
    text: str, roots: Sequence[tuple[re.Pattern[str], str]] | None = None
) -> str:
    """诊断包出口文本的统一脱敏：URL/凭据 → 日志过滤器同口径密钥规则 → 路径。

    **失败必须让出包失败**：先记 error（带栈）再原样抛出；调用方在打开 zip 之前完成
    manifest/config 的脱敏，所以不会写出未脱敏的半包。

    这里借 `logging_setup.redact` 只是**复用同一套密钥判据**（`sk-`／`Bearer`／
    `key=…`）；日志成员不走这一层——它们由 `_redact_log_member` 只做路径脱敏
    （模块 docstring「日志成员的路径脱敏」）。
    """
    try:
        redacted = redact(redact_urls_in_text(text))
        return _redact_paths_with_roots(redacted, _path_roots() if roots is None else roots)
    except Exception:  # noqa: BLE001 —— 脱敏失败＝不出包；日志之后照样原样抛
        logger.error(BUNDLE_REDACTION_FAILED_MESSAGE, exc_info=True)
        raise


def _redact_environment_value(
    value: Any, roots: Sequence[tuple[re.Pattern[str], str]]
) -> Any:
    """递归脱敏 environment 快照：字符串两遍脱敏，可疑键名的值整段遮。

    只换值、不增删键（manifest 的形状是契约：14 键与四格 environment 被用例钉住）。
    """
    if isinstance(value, dict):
        redacted: dict[Any, Any] = {}
        for key, item in value.items():
            if isinstance(key, str) and _is_suspicious_env_key(key):
                redacted[key] = REDACTED_VALUE_PLACEHOLDER
            else:
                redacted[key] = _redact_environment_value(item, roots)
        return redacted
    if isinstance(value, list):
        return [_redact_environment_value(item, roots) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_environment_value(item, roots) for item in value)
    if isinstance(value, str):
        return _redact_text(value, roots)
    return value


def build_env_whitelist() -> dict[str, str]:
    """config.json 的内容：白名单 env 的**键名 ＋ 非敏感值**（没设的键不写）。

    两道闸（见 `WHITELISTED_ENV_KEYS` 与 `_is_suspicious_env_key` 的 Why）：
    ① 键必须在白名单里；② 键名不得含可疑字样。被 ② 挡下的**留痕**（不静默）。
    值再过一遍出口脱敏（`_redact_text`）：这些键多是绝对路径，可能带家目录/用户名。
    """
    roots = _path_roots_or_fail()
    collected: dict[str, str] = {}
    for name in WHITELISTED_ENV_KEYS:
        if _is_suspicious_env_key(name):
            logger.warning(SUSPICIOUS_ENV_KEY_MESSAGE, name)
            continue
        value = os.environ.get(name)
        if value is not None:
            collected[name] = _redact_text(value, roots)
    return collected


def _log_files(log_dir: Path) -> list[Path]:
    """`backend.log*` 里**文件**（目录、断链一律不收）；目录不存在就是空表（不是错误）。"""
    if not log_dir.is_dir():
        return []
    return sorted(
        path for path in log_dir.glob(LOG_FILE_GLOB) if path.is_file()
    )


def _crash_files(log_dir: Path) -> list[Path]:
    """`crash-*.json` 里**文件**（目录、断链一律不收）；目录不存在就是空表（不是错误）。

    Why 收它们（链E·第四笔）：崩溃记录是"上一轮怎么没的"唯一证据，而它自己就是白名单形状
    （`crash_watch.py` 的七格：时间／进程／版本，不含任何用户内容）——排障时它比日志更先被看
    （日志断在半句话的地方，正是它给出那次运行的边界）。
    """
    if not log_dir.is_dir():
        return []
    return sorted(
        path for path in log_dir.glob(CRASH_FILE_GLOB) if path.is_file()
    )


def _environment_snapshot() -> dict[str, Any]:
    """manifest 的 `environment` 格：`build_environment_report()` 的四格结果（值脱敏后转交）。

    **探测失败不许带塌整个诊断包**：诊断包是"出事时最后能交出去的东西"，它自己不能因为
    探针坏了就打不出来 ⇒ 降级成 `{ok: False, error: <原始文本>}` 并留痕（带栈）。
    `build_environment_report` 内部已按探针逐项兜底；这一层兜的是它自己（或将来改动）
    真正抛出去的情况。

    探测成功时递归脱敏每个字符串（URL 凭据 + 路径/用户名）——结果里的 `ffmpeg.path`
    就是绝对路径，直接原样进 manifest 会带出用户家目录。
    """
    try:
        report = build_environment_report()
    except Exception as error:  # noqa: BLE001 —— 降级，不许带塌出包
        # Why 不用 exc_info：日志过滤器不洗 traceback，原始异常末行可能带凭据；
        # 降级文本要进 manifest.json（用户会主动发给支持），出网前必须先脱敏。
        # 体保持原有契约（`str(error)` 本身，**不加类型前缀**）——只做脱敏，不顺手改形状。
        redacted = _redact_text(str(error))
        logger.warning(
            ENVIRONMENT_PROBE_FAILED_MESSAGE,
            f"{type(error).__name__}: {redacted}",
            stack_info=True,
        )
        return {"ok": False, "error": redacted}
    roots = _path_roots_or_fail()
    redacted_report = _redact_environment_value(report, roots)
    if not isinstance(redacted_report, dict):
        # 形状契约被上游破坏：宁可响亮失败，也不把不可预期的结构塞进 manifest。
        raise TypeError("build_environment_report() must return a dict")
    return redacted_report


def build_manifest(log_dir: Path, log_members: Sequence[str]) -> dict[str, Any]:
    """manifest.json 的内容——**键集由本函数定义**（用例把它当契约钉住，别随手加减）。"""
    return {
        "generatedAt": utc_isoformat(time.time()),
        "appVersion": _package_version(APP_DISTRIBUTION),
        "pythonVersion": platform.python_version(),
        "uvicornVersion": _package_version(UVICORN_DISTRIBUTION),
        "pydanticVersion": _package_version(PYDANTIC_DISTRIBUTION),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "pid": os.getpid(),
        "serviceStartedAt": utc_isoformat(SERVICE_STARTED_AT),
        "serviceStartedAtSource": SERVICE_STARTED_AT_SOURCE,
        "logDir": _redact_text(str(log_dir)),
        "logsIncluded": bool(log_members),
        "logFiles": list(log_members),
        "environment": _environment_snapshot(),
    }


def prune_old_bundles(dest_dir: Path, *, keep: int = BUNDLE_KEEP_LIMIT) -> list[Path]:
    """只留 `dest_dir` 下最新 `keep` 个 `diagnostics-*.zip`，其余删掉；返回**真删掉**的路径。

    **清理是善后，不是出包的一部分**：单个文件删不掉（权限／被占用）只 warn，不抛——
    否则"旧包没清掉"会把"新包已经写好"这件事一起赔进去。

    * 只碰**直接子项**里文件名匹配 `diagnostics-*.zip` 的**普通文件**：别的名字与目录
      一律不动（`dest_dir` 可能是用户看得见的目录，误删比不删坏得多）；
    * `unlink` 移除的是链接本身，不跟随符号链接；
    * 按 **mtime** 新→旧排序（包名的补号后缀不保证字典序＝时间序，mtime 才是事实）；
      mtime 相同用文件名兜底，保证结果确定；
    * 遍历期间消失的文件（并发删除）跳过并留痕，不炸掉整轮清理。

    Why `keep` 默认值就是产品口径：调用点不传参，未来改口径只改 `BUNDLE_KEEP_LIMIT`。
    """
    if keep < 0:
        # 负数是程序员错误：静默钳成 0 或按切片语义都可能一次删光，响亮地拒绝。
        raise ValueError(f"keep must be >= 0, got {keep}")
    if not dest_dir.is_dir():
        return []
    candidates: list[tuple[float, Path]] = []
    for path in dest_dir.glob(BUNDLE_FILE_GLOB):
        if not path.is_file():
            continue
        try:
            candidates.append((path.stat().st_mtime, path))
        except OSError as error:  # 扫到一半被别的进程删了；跳过，不炸整轮清理
            logger.warning(BUNDLE_PRUNE_STAT_FAILED_MESSAGE, path, error)
    candidates.sort(key=lambda item: (item[0], item[1].name), reverse=True)
    removed: list[Path] = []
    for _, path in candidates[keep:]:
        try:
            path.unlink()
        except OSError as error:
            logger.warning(BUNDLE_PRUNE_FAILED_MESSAGE, path, error)
            continue
        logger.info(BUNDLE_PRUNED_MESSAGE, path)
        removed.append(path)
    return removed


def collect_diagnostics(dest_dir: Path) -> Path:
    """采集 → 打包 → 回**包的路径**。

    **同步、重活**（目录遍历 ＋ 压缩 ＋ 写盘）：调用方必须 `asyncio.to_thread` 包着调
    （事件循环规矩，见模块 docstring）。日志目录为空／不存在时照样出包——manifest 里的
    `logsIncluded`／`logFiles` 会把这一格如实写下来（"包在，日志缺"比"什么都没有"有用）。

    日志成员写进包之前只洗**路径**（`_redact_log_member`）：磁盘上的原件不动，崩溃记录
    字节级原样（边界见模块 docstring「日志成员的路径脱敏」）。

    写失败＝**不留下半成品**：记 error（带栈）→ 清掉那个半截文件（清不掉再记一条 warn）
    → 原样抛出（由调用方转成错误体）。"以为拿到证据、其实缺一半"比空手更坏。

    写成功后按保留策略清旧包（`prune_old_bundles`，**先落新包、再清旧的**）：清理的
    任何毛病只 warn、不影响本次返回——善后失败不许赔上"新包已经写好"这个事实。
    """
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    log_dir = resolve_log_dir()
    log_files = _log_files(log_dir)
    crash_files = _crash_files(log_dir)
    # 成员名 → 磁盘上那份的映射；成员名只用文件名（zip 里没有"盘上路径"这回事）。
    # 两类各占一个成员目录（`logs/`／`crashes/`），键不可能撞。
    log_members = {f"{LOGS_MEMBER_DIR}/{path.name}": path for path in log_files}
    members = dict(log_members)
    members.update({f"{CRASHES_MEMBER_DIR}/{path.name}": path for path in crash_files})
    # ★ manifest 那两格 `logsIncluded` / `logFiles` **只答日志那一类**（键名就是这么写的，
    #   链E·第四笔加 `crashes/` 之后两类第一次分家）——把崩溃记录混进 `logFiles` 会让
    #   "日志缺了没有"这个判断失真；成员总数由写包那行 info 与包内容自己说话。
    #
    # 脱敏与序列化放在**打开 zip 之前**：任何一步抛错都不留半包，更不会留下一个
    # "以为写好、其实未脱敏"的 zip（P1「导出前隐私脱敏」的失败面）。
    try:
        manifest = build_manifest(log_dir, sorted(log_members))
        manifest_text = json.dumps(manifest, ensure_ascii=False, indent=2)
        config_text = json.dumps(build_env_whitelist(), ensure_ascii=False, indent=2)
    except Exception:
        logger.error(BUNDLE_PRECHECK_FAILED_MESSAGE, exc_info=True)
        raise
    timestamp = datetime.now(timezone.utc).strftime(BUNDLE_TIMESTAMP_FORMAT)
    path = _unique_bundle_path(dest_dir, timestamp)
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(MANIFEST_MEMBER, manifest_text)
            archive.writestr(CONFIG_MEMBER, config_text)
            archive.writestr(README_MEMBER, README_TEXT)
            for member, source in members.items():
                if member in log_members:
                    # 日志成员：包内副本洗路径（盘上原件不动，见模块 docstring）。
                    archive.writestr(
                        _zip_info_for_member(member, source),
                        _redact_log_member(member, source),
                    )
                else:
                    # 崩溃记录：白名单七格，字节级原样收（一手证据边界）。
                    archive.write(source, arcname=member)
    except Exception:
        logger.error(BUNDLE_FAILED_MESSAGE, path, exc_info=True)
        try:
            path.unlink(missing_ok=True)
        except OSError as cleanup_error:  # noqa: BLE001 —— 清不掉也要说，别静默
            logger.warning(BUNDLE_CLEANUP_FAILED_MESSAGE, path, cleanup_error)
        raise
    # manifest ＋ config ＋ README 三件固定成员，加上收进来的日志。
    logger.info(BUNDLE_WRITTEN_MESSAGE, path, len(members) + len(FIXED_MEMBERS))
    # 先落新包、再清旧的：新包刚写完，它就是"最新"的一份，不会被自己清掉。
    # 清理器自己抛了也只 warn——善后失败不许赔上这次出包。
    try:
        prune_old_bundles(dest_dir)
    except Exception as error:  # noqa: BLE001 —— 清理坏了不影响出包
        logger.warning(BUNDLE_PRUNE_SKIPPED_MESSAGE, error, exc_info=True)
    return path


__all__ = [
    "APP_DISTRIBUTION",
    "BUNDLE_EXTENSION",
    "BUNDLE_KEEP_LIMIT",
    "BUNDLE_NAME_PREFIX",
    "CONFIG_MEMBER",
    "CRASHES_MEMBER_DIR",
    "DIAGNOSTICS_DIR_NAME",
    "FIXED_MEMBERS",
    "LOG_FILE_GLOB",
    "LOGS_MEMBER_DIR",
    "MANIFEST_MEMBER",
    "README_LINES",
    "README_MEMBER",
    "README_TEXT",
    "WHITELISTED_ENV_KEYS",
    "build_env_whitelist",
    "build_manifest",
    "bundle_dir",
    "collect_diagnostics",
    "prune_old_bundles",
    "redact_paths_in_text",
    "utc_isoformat",
]
