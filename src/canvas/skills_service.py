r"""技能包服务层：遍历本地目录并加载技能包。

## 这一件是什么

技能包就是盘上的目录；本模块负责目录定位、`SKILL.md` 头与 `meta.yaml` 解析、
权限模型、目录树和文件内容读取。八条路由（`server/routers/skills.py`）里，
除了两条明确降级的，都直通此处。

**零 DB、零安装**：改了盘就改了技能，重新 `GET /api/skills` 即可。

## 组成

- 目录定位：配置目录与仓库根两种取值；
- 目录扫描：候选目录列举与目录映射；
- 技能文件：目录树、文件内容、路径闸；
- 技能元数据：`meta.yaml` 解析；
- 技能工具：名字校验、头解析、权限模型、详情归一；
- 内容语言归一：`en` 开头为 `en-US`，其余 `zh-CN`。

## 主动差异（各有测试钉住）

1. **`hubRoot` 只留基础态**：发布渠道变体（`-global-staging` 那一族）不采用，
 那是 Electron 发布渠道概念，本产品没有。
2. **遍历是同步串行**：本实现顺序读。可观察行为一字
 不差（发现的次序由 `dirs` 的次序定），差别只在墙钟时间；路由层用
 `asyncio.to_thread` 把它挪出事件循环。
3. **子智能体技能目录不建**：`allSubAgentSkillsDirs` / `getSubAgentSkillNames`
 的唯一消费者是已降级的运行时路径，因此这两个函数没有落点。
4. **默认 allow（用户定案）**：既有 `isSkillEnabled` 在权限表
 没有命中时回 `false`，且本仓库从未随包给出 `config/opencode-v2/base.json`；
 若照此执行，全新安装会把每个技能都显示成「已停用」，而 agent 侧却照样加载。
 用户定案「开关留着，都写了 allow（默认给），想关也很快」⇒ `read_base_permissions`
 在 base 缺失/空/读不出时给默认 allow（`{"*": "allow"}`），用户 override 仍可
 显式 `deny`。判定依据只有一条：`is_skill_enabled(name, read_permissions)`。

## 两处保持既有语义、别顺手修

- **`repo_root` 只需一次探测即可覆盖两种取值**：两个分支恒返回同一路径。
 本文件保持语义，省掉那次无用的探测。
- **`readSkillFileContent` 里 realpath 先于越界判定**：因此「越界但目标不存在」
 是 **404** 而非 400。反直觉但保持，有专门用例钉住。
"""

from __future__ import annotations

import base64
import datetime
import errno
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Callable, Final
from urllib.parse import unquote, urlsplit, urlunsplit

import yaml

from canvas.asset_center.paths import data_root
from canvas.durable_write import rename_with_retry
from canvas.value_semantics import trim_text, is_truthy

logger = logging.getLogger(__name__)

# ── 常量────────────────────────────────────────

SKILL_GUIDE_PROMPT_DEFAULTS: Final[Mapping[str, str]] = {
    # 两句话原样，`\uXXXX` 展开后就是下面这两个字符串。
    "zh": "请给我讲讲这个技能怎么用最合适。",
    "en": "Show me the best way to use this skill with a few examples.",
}

# ★ 尾部不用 `$`：Python 的 `$` 会在**尾随换行之前**也成立，而 JS 的
# `$`（无 `m` 标志）只认字符串末尾——`"a\n"` **不合法**。用 `\Z` 才对得上。
SKILL_NAME_RE: Final = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}\Z")

DEFAULT_SKILL_PACKAGE_VERSION: Final = "0.1.0"

# kebab（meta.yaml）→ camel（出网）的映射，**次序照字面量**。
META_YAML_FIELD_MAP: Final[Mapping[str, str]] = {
    "display-name-zh": "displayNameZh",
    "version": "version",
    "tag-en": "tagEn",
    "tag-cn": "tagCn",
    "summary-en": "summary",
    "summary-cn": "summaryZh",
    "desc-en": "descEn",
    "desc-cn": "descCn",
    "cover-object-key": "coverObjectKey",
    "showcase-object-key": "showcaseObjectKey",
    "source": "marketSource",
    "cover": "coverUrl",
    "cover-en": "coverUrlEn",
    "author-en": "authorEn",
    "author-cn": "authorCn",
}

# `recoverMetaYamlFields` 额外放行的四个键（它们不走 camel 映射，只进 `recovered`，
# 再交给 `applyDetailMetadata`）。
_RECOVER_EXTRA_KEYS: Final[frozenset[str]] = frozenset(
    {"how-to-use", "outputs", "showcase", "content-locale"}
)

STARDUST_ROOT_SEGMENTS: Final[tuple[str, ...]] = ("StardustCanvas",)
# 技能根单根化后的家目录名：`hub_root()` 恒返回它下面的这一层。
STARDUST_ROOT_DIR_NAME: Final = ".stardust"
ENV_OPENCODE_CONFIG_DIR: Final = "OPENCODE_CONFIG_DIR"

# ── `skill-files` 的常量────────────────────────────

MAX_SKILL_FILE_SIZE: Final = 500 * 1024
HIDDEN_ENTRIES: Final[frozenset[str]] = frozenset(
    {"__pycache__", "node_modules", ".git"}
)
MAX_TREE_DEPTH: Final = 10  # （`if (depth > 10) return []`）
_DEFAULT_MIME_TYPE: Final = "text/plain"
MIME_TYPES: Final[Mapping[str, str]] = {
    ".md": "text/markdown",
    ".yaml": "text/yaml",
    ".yml": "text/yaml",
    ".json": "application/json",
    ".ts": "text/typescript",
    ".js": "text/javascript",
    ".py": "text/x-python",
    ".sh": "text/x-shellscript",
    ".txt": "text/plain",
    ".css": "text/css",
    ".html": "text/html",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}

# ── 派生根（P-357 阶段 1b，本仓新增）────────────────────────────────────

# opencode 的 `skills.paths` 只喂**一个**目录：本仓按首见胜遍历的结果先落一份
# 「每个技能名只有一份」的副本。这样它的 `concurrency:"unbounded"` 遍历没有同名可抢
# （阶段 1 跑过同一份配置 5 跑 1 次 extras 胜）。
RESOLVED_SKILLS_DIR_NAME: Final = "resolved-skills"
RESOLVED_SKILLS_VERSION_PREFIX: Final = "skills-"
RESOLVED_SKILLS_STAGING_PREFIX: Final = ".staging-"
# 阶段 1b 只带正文：`skill` 工具只读 `SKILL.md` 正文；附件留阶段 3（见方法 docstring）。
RESOLVED_SKILL_ENTRY_FILE: Final = "SKILL.md"
RESOLVED_SKILL_META_FILE: Final = "meta.yaml"
# 版本目录名取内容摘要前 16 位十六进制（64 位空间，同名技能包不会撞）。
_RESOLVED_SKILLS_DIGEST_CHARS: Final = 16
# 摘要**首部**带格式版本：将来改了复制规则（如阶段 3 加附件）要自动换新目录，
# 不能因为"正文没变"继续复用旧格式的树。
_RESOLVED_SKILLS_FORMAT_VERSION: Final = b"resolved-skills-v1\0"
# 崩溃残留的 `.staging-*` 超过这个年龄才清：太小会误删**另一个进程**正在建的临时树
# （两个网关实例共用同一个应用数据目录时），太大则残留堆在盘上。
_RESOLVED_SKILLS_STAGING_STALE_SECONDS: Final = 3600

# ── 详情归一的 URL 白名单───────────────────────────

SKILL_SUBMISSION_MEDIA_HOST: Final = re.compile(
    r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]\.oss-[a-z0-9-]+\.aliyuncs\.com\Z"
)
SKILL_SUBMISSION_SHOWCASE_PATH: Final = re.compile(
    r"^/creator-plan/[1-9]\d*/[A-Za-z0-9._-]+/showcase-\d+\.(mp4|webm|mov)\Z"
)
_VIDEO_SUFFIX_RE: Final = re.compile(r"\.(mp4|webm|mov)\Z", re.I)
_HTTPS_DEFAULT_PORT: Final = 443  # WHATWG URL 把 https 的默认端口归一成空串


# ── YAML 解析器：**DEFAULT_SCHEMA（core ＋ timestamp ＋ merge）**，
# 不是 PyYAML 默认的 YAML 1.1 ─────────────────────────────────────────

# ★ 这一节的判据由用例 `test_parse_frontmatter_1_1的布尔词是字符串` 钉住：
# 目标语义按**无 options** 的 `yaml.load(...)` 走：js-yaml 的 `load` 内部
# 「显式 schema 优先，否则取 `DEFAULT_SCHEMA`」；后者是
# `CORE_SCHEMA` 再加 `timestamp` 与 `merge` 两条隐式规则。
# **不是 `CORE_SCHEMA` 本身**——差这半步就会错一格（见下面 timestamp 那条）。
# 而 PyYAML 的 `SafeLoader` 是 **YAML 1.1**。两份规范对同一段文本给出**不同的值**：

# | 文本 | YAML 1.1（PyYAML 默认） | js-yaml（DEFAULT_SCHEMA ⇒ 本文件） |
# |---|---|---|
# | `on` / `off` / `yes` / `no`（任意大小写） | **布尔** | **字符串** |
# | `08` | 字符串（不是合法八进制） | 十进制 **8** |
# | `0o17` | 报错（PyYAML 的构造器不认） | 八进制 15 |
# | `12:30` | **750**（六十进制） | 字符串（js-yaml 不认这一写法） |
# | `2024-01-01` | **datetime.date** | **Date 对象**（**两边都是日期**） |
# | `1_000` | 数字 1000 | **字符串**（js-yaml 的 int／float 正则**不收 `_`**） |

# 后果不是学术性的：`name: on` 在目标语义下是**名字 `"on"`**，在 PyYAML 默认档下会变成
# 布尔 `True`，再经 `_coerce_string` 出网就成 `"true"`——一个用例当场这么红的。

# ⚠️ **`timestamp` 要保留**：js-yaml 的 `DEFAULT_SCHEMA` 把它列入隐式解析
# （2026-09-30 ⇒ `Date`）。早先把它当"1.1 独有"摘掉了，
# 方向错了——**日期两边都该是日期对象**，只是它随后在 `_coerce_string` /
# `parse_meta_yaml` 那里因为「不是 string/number/boolean」被**丢键**。
_YAML_12_CORE_BOOL_RE: Final = re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$")
# ★ 不收 `_` 分隔符：js-yaml 的 `isDecCode` 只认 `0-9`——
# `1_000` 解析为**字符串**。
_YAML_12_CORE_INT_RE: Final = re.compile(
    r"^[-+]?(?:0b[01]+|0o[0-7]+|0x[0-9a-fA-F]+|[0-9]+)$"
)
# 同上，float 也不收 `_`。
_YAML_12_CORE_FLOAT_RE: Final = re.compile(
    r"^[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?$"
    r"|^[-+]?\.(?:inf|Inf|INF)$"
    r"|^\.(?:nan|NaN|NAN)$"
)
# 只摘 1.1 独有的三条。**`timestamp` 不在里面**——js-yaml 的 `DEFAULT_SCHEMA`
# 含 timestamp，所以那一条要**留 PyYAML 的**（两边的日期正则覆盖同一批形态）。
_YAML_11_ONLY_TAGS: Final = frozenset(
    {
        "tag:yaml.org,2002:bool",
        "tag:yaml.org,2002:int",
        "tag:yaml.org,2002:float",
    }
)


def _construct_yaml_12_int(loader: yaml.SafeLoader, node: yaml.Node) -> int:
    """1.2 core 的整数构造：`0b`/`0o`/`0x` 三前缀 ＋ 十进制（**前导零按十进制**）。

 Why 必须自己写：PyYAML 自带的构造器把 `0o17` 当成"前导零 ⇒ 八进制"去调
 `int("0o17", 8)` ⇒ **ValueError**；`08` 也会被它拒掉（1.1 里那不是合法八进制）。
 """
    value = loader.construct_scalar(node)
    sign = -1 if value.startswith("-") else 1
    body = value.lstrip("+-")
    if body.startswith("0b"):
        return sign * int(body[2:], 2)
    if body.startswith("0o"):
        return sign * int(body[2:], 8)
    if body.startswith("0x"):
        return sign * int(body[2:], 16)
    return sign * int(body, 10)


class _JsYamlLoader(yaml.SafeLoader):
    """按 js-yaml 的 `DEFAULT_SCHEMA` 解析的 `SafeLoader`（等价物）。"""


def _build_js_yaml_loader() -> type[yaml.SafeLoader]:
    """把 `SafeLoader` 里**1.1 独有的**三条隐式解析器换掉，装上 js-yaml 的三条。

 `null` 与 `timestamp` 两条**原样留着**：前者两份规范一致；后者是 js-yaml 的
 `DEFAULT_SCHEMA` **确实**含它。
 """
    resolvers: dict[str, list[tuple[str, re.Pattern[str]]]] = {}
    for first_char, entries in yaml.SafeLoader.yaml_implicit_resolvers.items():
        kept = [(tag, regexp) for tag, regexp in entries if tag not in _YAML_11_ONLY_TAGS]
        if kept:
            resolvers[first_char] = kept
    _JsYamlLoader.yaml_implicit_resolvers = resolvers
    _JsYamlLoader.add_implicit_resolver(
        "tag:yaml.org,2002:bool", _YAML_12_CORE_BOOL_RE, list("tTfF")
    )
    _JsYamlLoader.add_implicit_resolver(
        "tag:yaml.org,2002:int", _YAML_12_CORE_INT_RE, list("-+0123456789")
    )
    _JsYamlLoader.add_implicit_resolver(
        "tag:yaml.org,2002:float", _YAML_12_CORE_FLOAT_RE, list("-+0123456789.")
    )
    _JsYamlLoader.add_constructor("tag:yaml.org,2002:int", _construct_yaml_12_int)
    return _JsYamlLoader


JS_YAML_LOADER: Final[type[yaml.SafeLoader]] = _build_js_yaml_loader()


def load_yaml(content: str) -> Any:
    """`yaml.load`（js-yaml 的 `load`）——按 DEFAULT_SCHEMA 解析。

 抛不抛由调用方定：两处调用点都是"抛了就落宽松回填"。
 """
    return yaml.load(content, Loader=JS_YAML_LOADER)


# ── 异常（与三个上游异常类对应）─────────────────────────────────


class SkillNotFoundError(LookupError):
    """`技能 "..." 不存在`（对应 `NotFoundError` ⇒ **404**）。"""


class SkillFileNotFoundError(LookupError):
    """`文件 "..." 不存在`（同上 404， /）。"""


class SkillPathTraversalError(ValueError):
    """`Path traversal is not allowed`（⇒ **400**）。"""


class SkillPermissionsPersistError(OSError):
    """落盘失败（**故意抛**，不当场吞掉）。"""


class SkillMaterializeError(OSError):
    """派生根落盘失败（P-357 阶段 1b，本仓新增）。

 Why 单开一条而非让裸 `OSError` 上浮：路由层按"技能目录不可用"转 500，
 日志里要能一眼看出是哪一步（遍历无误、写入磁盘失败），不能让调用方从
 `PermissionError` 一类系统码去猜。
 """


# ── 目录定位（`skill-paths`）─────────────────────────


def hub_root(context: Mapping[str, Any] | None = None) -> str:
    """`hubRoot` **单根**：恒 `~/.stardust`（`expanduser` 语义，见 `_home_dir`）。

 ★ 单根化（调度者定案）：原 `NODE_ENV` 生产/开发支与 `region`/`channel`
 发布渠道支一并删除——后者是 Electron 发布渠道概念，本仓库没有；
 自证 `NODE_ENV` / `STARDUST_RELEASE_*` 全仓无生产者（只有消费方）。
 覆盖入口按原样：`STARDUST_SKILLS_DIR` / `STARDUST_SKILL_PERMISSIONS_FILE`。
 `context` 参数本文件不读（保留签名）。
 """
    del context
    return os.path.join(_home_dir(), STARDUST_ROOT_DIR_NAME)


def _home_dir() -> str:
    """`os.homedir`。"""
    return os.path.expanduser("~")


def installed_skills_dir() -> str:
    """`STARDUST_SKILLS_DIR` 有值就用它，否则 `hubRoot/skills`。"""
    env_dir = os.environ.get("STARDUST_SKILLS_DIR")
    if env_dir:
        return env_dir
    return os.path.join(hub_root(), "skills")


def user_permissions_file() -> str:
    """`STARDUST_SKILL_PERMISSIONS_FILE` 有值就用它，否则 `hubRoot/skill-permissions.json`。"""
    env_file = os.environ.get("STARDUST_SKILL_PERMISSIONS_FILE")
    if env_file:
        return env_file
    return os.path.join(hub_root(), "skill-permissions.json")


def user_skills_dir() -> str:
    """照旧：`~/StardustCanvas/skills`。

 ★ 调度者定案：**不改本仓路径**——不存在就空扫。
 """
    return os.path.join(_home_dir(), *STARDUST_ROOT_SEGMENTS, "skills")


def parse_extra_skills_dirs() -> list[str]:
    """`EXTRA_SKILLS_DIRS`：逗号分隔、空段跳过、`~` / `~/x` 展开、`abspath`、去重。

 ★ **这条 env 就是用户拍的「云盘/任意路径」的兑现点**——指到网盘同步目录即可。
 """
    raw = os.environ.get("EXTRA_SKILLS_DIRS")
    if not raw:
        return []
    out: list[str] = []
    for entry in raw.split(","):
        # `entry.trim`——JS 的 trim，用 `trim_text`（两边去的字符集双向不同）。
        trimmed = trim_text(entry)
        if not trimmed:
            continue
        if trimmed.startswith("~/"):
            expanded = os.path.join(_home_dir(), trimmed[2:])
        elif trimmed == "~":
            expanded = _home_dir()
        else:
            expanded = trimmed
        absolute = os.path.abspath(expanded)
        if absolute not in out:
            out.append(absolute)
    return out


def all_skills_dirs(context: Mapping[str, Any] | None = None) -> list[str]:
    """`[user, installed, ...extras]`，按原样去重。

 ★ **次序承重**：遍历是首见胜，所以同名技能谁在前面谁赢。
 """
    dirs = [user_skills_dir(), installed_skills_dir(), *parse_extra_skills_dirs()]
    seen: set[str] = set()
    out: list[str] = []
    for directory in dirs:
        if directory in seen:
            continue
        seen.add(directory)
        out.append(directory)
    return out


def repo_root(cwd: str | None = None) -> str:
    """`repoRoot`：找 `config/opencode-v2/base.json` 这个标记。

 ⚠️ 第二个 `existsSync` 是**死码**（两支持同值，恒 `return fromGatewayPkg`）
 ——照旧语义，省掉那次无用的探测。
 """
    base = cwd if cwd is not None else os.getcwd()
    marker = os.path.join("config", "opencode-v2", "base.json")
    if os.path.exists(os.path.join(base, marker)):
        return os.path.abspath(base)
    return os.path.abspath(os.path.join(base, "..", ".."))


def config_path() -> str:
    """`configPath`：env 优先，否则仓库根的 `base.json`。"""
    config_dir = os.environ.get(ENV_OPENCODE_CONFIG_DIR)
    if config_dir:
        return os.path.join(config_dir, "base.json")
    return os.path.join(repo_root(), "config", "opencode-v2", "base.json")


# ── 技能名（`skill-utils`）──────────────────────────


def _js_number_string(value: int | float) -> str:
    """`String(数字)`——**整数值的小数点要去掉**（`String(1.0) === "1"`）。

 Why 单开一条：Python `str(1.0)` 给 `"1.0"`、`str(True)` 给 `"True"`，而 JS 给
 `"1"`、`"true"`。这条分叉**出网可见**：frontmatter `tags: [1.0, true]` 应出
 `["1","true"]`，照 `str` 走会变成 `["1.0","True"]`。

 ⚠️ 已知分叉（已记录）：JS 在 `>= 1e21` 或 `< 1e-6` 时转指数写法，而
 Python 的 `repr` 在 `>= 1e16`／`< 1e-4` 就转、且指数补零（`1e-07` 对 `1e-7`）。
 这一处要数字**大／小到那个量级**才可见（技能包的元数据里没有这种值）。
 """
    if isinstance(value, bool):
        # 防御：`bool` 是 `int` 的子类，不先判它 `str(True)` 会给 `"True"`。
        # 正常路径到不了这里（`_js_string` 已经先分派过 bool），但这一条是**免费**的。
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if value != value:  # NaN
        return "NaN"
    if value == float("inf"):
        return "Infinity"
    if value == float("-inf"):
        return "-Infinity"
    if value == 0:
        return "0"  # JS `String(-0)` 也是 `"0"`
    if float(value).is_integer() and abs(value) < 1e21:
        return str(int(value))
    return repr(value)


# `Date.prototype.toString` 的英文名表——**规范硬写死的**，不随 locale 变
# （ECMA-262 的 `ToDateString`：三字母是固定的 "Sun".."Sat" / "Jan".."Dec"）。
_JS_WEEKDAY_ABBR: Final = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_JS_MONTH_ABBR: Final = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)


def _js_date_string(value: datetime.date) -> str:
    """`Date.prototype.toString`（ECMA-262：`ToDateString` ＋ `" "` ＋ `ToTimeString`）。

 ## 这一格定的行为

 日期并非我们凭空造的类型：读 `YAML_DATE_REGEXP`／`YAML_TIMESTAMP_REGEXP`、`constructYamlTimestamp`与
 `instanceOf: Date`可知——**没有时区的日期／时间戳统一按 `Date.UTC`
 造**，带偏移的才减去 `delta`。
 因此拿到的是一个 JS `Date`，而 `coerceList` 那句 `String(item)`
 走的就是 `Date.prototype.toString`。

 ## 哪一段原样、哪一段不原样

 规范把 `toString` 定成 `ToDateString(tv) + " " + ToTimeString(tv)`，其中——

 | 段 | 是否原样 | 依据 |
 |---|---|---|
 | `EEE MMM dd yyyy HH:mm:ss`（英文三字母、本地时区、补零） | **原样** | 规范硬写死（`ToZeroPaddedDecimalString`） |
 | `GMT±HHmm`（本地偏移） | **原样** | 规范硬写死格式；两边都读同一台机器的时区 |
 | `(TimeZoneName)` | ⚠️ **不原样** | 规范明写 implementation-defined——V8 取 ICU 长名，Python 取系统时区名 |

 **按 js-yaml 解析语义真跑核对**：
 `2024-01-01` ⇒ `Mon Jan 01 2024 08:00:00 GMT+0800 (中国标准时间)`；
 本文件 `_js_date_string` 在同一台机器上给**同一个串**（两边的时区名都取自系统 locale）。
 但**跨机器／跨 locale 时括号里那段会分叉**，已记录。

 ⚠️ `2024-02-31` 这种"正则命中但日历上不存在"的日期**到不了此处**：PyYAML 的
 timestamp 构造器会抛，整份落宽松回填（宽松侧不校验、`Date.UTC` 会滚到 3/2）
 ——记录为 **R2**（已记录），本文件不修。
 """
    if isinstance(value, datetime.datetime):
        # 无 tzinfo 的按 UTC 算——照 的 `Date.UTC(...)`。
        moment = (
            value
            if value.tzinfo is not None
            else value.replace(tzinfo=datetime.timezone.utc)
        )
    else:
        moment = datetime.datetime(
            value.year, value.month, value.day, tzinfo=datetime.timezone.utc
        )
    local = moment.astimezone()  # 无参 ＝ 本机时区（`toString` 用的是本地时间）
    offset = local.utcoffset() or datetime.timedelta(0)
    total_seconds = int(offset.total_seconds())
    sign = "+" if total_seconds >= 0 else "-"
    total_seconds = abs(total_seconds)
    return (
        f"{_JS_WEEKDAY_ABBR[local.weekday()]} "
        f"{_JS_MONTH_ABBR[local.month - 1]} "
        f"{local.day:02d} {local.year:04d} "
        f"{local.hour:02d}:{local.minute:02d}:{local.second:02d} "
        f"GMT{sign}{total_seconds // 3600:02d}{(total_seconds % 3600) // 60:02d} "
        f"({local.tzname() or ''})"
    )


def _js_string(value: Any) -> str:
    """`String(value)` 的强制字符串化——`RegExp.test` 先走这一跳。

 Why 要有它：`SKILL_NAME_RE.test(7)` 测的是 `"7"`（**合法**），而 Python 的
 `re` 收到非字符串会**抛**。不补这一跳，`POST /api/skills/upload-check` 带
 `{"name": 7}` 就是两个方向都分叉。可达的那几种逐个照旧：

 | 值 | JS `String(v)` | 这一份 |
 |---|---|---|
 | `7` | `"7"` | `"7"` |
 | `1.0` | `"1"` | `"1"`（见 `_js_number_string`） |
 | `true` | `"true"` | `"true"` |
 | `["a"]` | `"a"`（`join(",")`） | `"a"` |
 | `{}` | `"[object Object]"` | 同 |
 | `null` / `undefined` | `"null"` / `"undefined"` | 同 |
 | **日期对象** | `Date.prototype.toString` 长句 | `_js_date_string`（见那里的"哪一段原样"） |

 ★ **日期分支**：早先没有分派，直接落到函数末尾的 `return "null"`
 ——于是 `tags: [2024-01-01, x]` 出 `['null', 'x']`（一条窄回归；
 更早落 `str(value)` ⇒ `'2024-01-01'`，两个都不对）。现在按
 `Date.prototype.toString` 的形状出。
 """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return _js_number_string(value)
    if isinstance(value, datetime.date):  # `datetime` 是 `date` 的子类，这一句两个都收
        return _js_date_string(value)
    if isinstance(value, (list, tuple)):
        # `Array.prototype.join(",")`：null / undefined 元素成空串。
        return ",".join(
            "" if item is None else _js_string(item) for item in value
        )
    if isinstance(value, Mapping):
        return "[object Object]"
    return "null"


def is_valid_skill_name(name: Any) -> bool:
    """`/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$/`。

 ★ **中文名不合法**（正则只认 ASCII）——照旧，不是漏写。
 """
    if name is None:
        return False
    return SKILL_NAME_RE.match(_js_string(name)) is not None


# ── 权限模型────────────────────────────────────

SKILL_PERMISSION_ALLOW: Final = "allow"
SKILL_PERMISSION_DENY: Final = "deny"
SKILL_PERMISSION_WILDCARD: Final = "*"
# P-308：base.json 缺失/空/读不出时的**产品默认**。若给空表（⇒ `isSkillEnabled`
# 末尾回 false，全新安装页面全「已停用」而 agent 照样加载）。用户定案默认给。
DEFAULT_BASE_SKILL_PERMISSIONS: Final[Mapping[str, str]] = {
    SKILL_PERMISSION_WILDCARD: SKILL_PERMISSION_ALLOW,
}


def matches_pattern(skill_name: str, pattern: str) -> bool:
    """`*` 全通配；尾 `*` 前缀匹配；其余精确相等。"""
    if pattern == "*":
        return True
    if pattern.endswith("*"):
        return skill_name.startswith(pattern[:-1])
    return skill_name == pattern


def is_skill_enabled(skill_name: str, permissions: Mapping[str, Any]) -> bool:
    """三段判：①名字**精确**在表里 ⇒ 只看它（`=== "allow"`）
 ②否则取**最长**的匹配模式 ③再否则看 `*` ④都没有 ⇒ **关**。"""
    if skill_name in permissions:
        return permissions[skill_name] == "allow"
    best_match: str | None = None
    best_len = 0
    for pattern in permissions:
        if pattern == "*" or pattern == skill_name:
            continue
        if matches_pattern(skill_name, pattern) and len(pattern) > best_len:
            best_match = pattern
            best_len = len(pattern)
    if best_match is not None:
        return permissions[best_match] == "allow"
    if "*" in permissions:
        return permissions["*"] == "allow"
    return False


# ── 详情归一────────────────────────────────────


def _to_string_array(value: Any) -> list[str]:
    """只收**非空字符串**成员。"""
    if isinstance(value, (list, tuple)):
        return [item for item in value if isinstance(item, str) and item != ""]
    if isinstance(value, str) and value:
        return [value]
    return []


def _first_non_empty_string(value: Any) -> str:
    """数组取**第一个非空字符串**，字符串原样。"""
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, str) and item != "":
                return item
        return ""
    if isinstance(value, str):
        return value
    return ""


def reconcile_tag(tag_raw: Any, complete_raw: Any) -> dict[str, Any]:
    """`reconcileTag`：`complete-*` 有值 ⇒ 单值取 `tag-*`、
 列表取 complete；只给 `tag-*` ⇒ 列表就是它自己（**不是空表**）。"""
    complete = _to_string_array(complete_raw)
    single = _first_non_empty_string(tag_raw) or (complete[0] if complete else "") or ""
    if complete:
        return {"single": single, "list": complete}
    return {"single": single, "list": _to_string_array(tag_raw)}


def normalize_skill_content_locale(value: Any) -> str:
    """`normalizeSkillContentLocale`：`en` 开头 ⇒ `en-US`，
 其余（含非字符串）一律 `zh-CN`。"""
    if isinstance(value, str) and value.lower().startswith("en"):
        return "en-US"
    return "zh-CN"


def is_skill_showcase_url(value: Any) -> bool:
    """`isSkillShowcaseUrl`：https、不带身份/端口、
 主机必须是 OSS 投稿主机且路径合 `creator-plan` 形态。

 ⚠️ 两处按 WHATWG 语义对齐（`urlsplit` 不懂 URL 归一）：
 ① **默认端口**：`URL` 把 `https://h:443/` 的 `port` 归一成空串（❌ 不拒），
 而 `urlsplit.port` 给 `443` ⇒ 此处显式放行 `443`；
 ② **hostname 已小写**（两边一致，无需处理）。解不开的 URL ⇒ 假（解析异常时回 False）。
 """
    if not isinstance(value, str):
        return False
    try:
        parts = urlsplit(value)
        port = parts.port  # 非法端口在这里抛 ValueError ⇒ 落 catch
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    if parts.username or parts.password:
        return False
    if port is not None and port != _HTTPS_DEFAULT_PORT:
        return False
    hostname = parts.hostname
    if hostname is None:
        return False
    path = parts.path
    if (
        SKILL_SUBMISSION_MEDIA_HOST.match(hostname)
        and "-internal." not in hostname
        and SKILL_SUBMISSION_SHOWCASE_PATH.match(unquote(path))
    ):
        return True
    return False


def normalize_public_skill_showcase_url(value: Any) -> str | None:
    """`normalizePublicSkillShowcaseUrl`：白名单外 ⇒ `None`；
 非视频后缀 ⇒ `None`；OSS 主机的路径**解码**；`search` / `hash` 一律抹掉。"""
    if not is_skill_showcase_url(value):
        return None
    parts = urlsplit(value)
    path = parts.path
    if not _VIDEO_SUFFIX_RE.search(path):
        return None
    hostname = parts.hostname or ""
    if SKILL_SUBMISSION_MEDIA_HOST.match(hostname):
        path = unquote(path)
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def _metadata_record(value: Any) -> Mapping[str, Any] | None:
    """`skillMetadataRecord`：对象才认，数组/标量不算。"""
    if isinstance(value, Mapping):
        return value
    return None


def _pick(mapping: Mapping[str, Any], *keys: str) -> Any:
    """JS 的 `a ?? b ?? c`：取**第一个非 null / undefined** 的值（假值照收）。"""
    for key in keys:
        value = mapping.get(key)
        if value is not None:
            return value
    return None


def normalize_skill_detail_metadata(raw: Mapping[str, Any]) -> dict[str, Any]:
    """`normalizeSkillDetailMetadata`——市场详情弹窗那一族的归一。

 ★ 调度者定案：**全照旧**。理由是**出网形状优先**——
 `showcase` / `structuredInfo` / `contentLocale` 是 `GET /api/skills` 单条的键，
 弹窗那边做不做不影响这几个键该不该在。
 """
    result: dict[str, Any] = {}
    showcase = raw.get("showcase")
    if isinstance(showcase, (list, tuple)):
        media = [item for item in showcase if is_skill_showcase_url(item)]
        result["showcase"] = _dedupe(media)
    else:
        found = None
        for candidate in (showcase, raw.get("showcaseUrl"), raw.get("showcase_url")):
            if is_skill_showcase_url(candidate):
                found = candidate
                break
        if found is not None:
            result["showcase"] = [found]

    localized = _metadata_record(
        _pick(raw, "structuredInfo", "structured_info", "structured-info")
    )
    legacy_best = _pick(raw, "bestFor", "best_for", "best-for")
    legacy_how = _pick(raw, "howToUse", "how_to_use", "how-to-use")
    has_legacy_details = any(
        key in raw
        for key in (
            "bestFor",
            "best_for",
            "best-for",
            "howToUse",
            "how_to_use",
            "how-to-use",
            "outputs",
        )
    )
    legacy_locale = normalize_skill_content_locale(
        _pick(raw, "contentLocale", "content_locale", "content-locale")
    )

    info: dict[str, Any] = {}
    for locale in ("zh-CN", "en-US"):
        candidates = (
            (
                raw.get("summaryZh"),
                raw.get("summary_zh"),
                raw.get("summary_cn"),
                raw.get("summary-cn"),
                raw.get("summary"),
            )
            if locale == "zh-CN"
            else (raw.get("summary"), raw.get("summary_en"), raw.get("summary-en"))
        )
        legacy_summary = next(
            (
                item
                for item in candidates
                # `typeof value === "string" && value.trim`——JS 的 trim。
                if isinstance(item, str) and trim_text(item)
            ),
            None,
        )
        entry = _metadata_record(
            localized.get(locale) if localized is not None else None
        )
        if entry is None and localized is None and has_legacy_details and locale == legacy_locale:
            entry = {
                "summary": legacy_summary,
                "best_for": legacy_best,
                "how_to_use": legacy_how,
                "outputs": raw.get("outputs"),
            }
        if entry is None:
            continue
        summary = entry.get("summary")
        how = _pick(entry, "how_to_use", "how-to-use")
        best = _pick(entry, "best_for", "best-for")
        info[locale] = {
            # 四处 `.trim` 全是 JS 的（/ ×2 / /
            # 用 `trim_text`，别用 `str.strip`（去的是两批字符）。
            "summary": trim_text(summary) if isinstance(summary, str) else "",
            "best_for": (
                [
                    trim_text(item)
                    for item in best
                    if isinstance(item, str) and trim_text(item)
                ]
                if isinstance(best, (list, tuple))
                else []
            ),
            "how_to_use": trim_text(how) if isinstance(how, str) else "",
            "outputs": (
                trim_text(entry["outputs"])
                if isinstance(entry.get("outputs"), str)
                else ""
            ),
        }
    if localized is not None or info:
        result["structuredInfo"] = info
    return result


def _dedupe(values: Sequence[Any]) -> list[Any]:
    """`[...new Set(values)]`——**保首个出现次序**（Python 的 `dict` 同形）。"""
    return list(dict.fromkeys(values))


def apply_detail_metadata(source: Mapping[str, Any], out: dict[str, Any]) -> None:
    """`applyDetailMetadata`：`structuredInfo` 铺开、
 `showcase` 过一遍公开归一、`content-locale` 归一，最后**用结构化摘要回填**
 `summary` / `summaryZh`（有 `structuredInfo` 时它压过旧字段）。"""
    out.update(normalize_skill_detail_metadata(source))
    showcase = out.get("showcase")
    if showcase:  # JS 里空数组是**真值** ⇒ `showcase: []` 也走这一支（结果仍是 []）
        out["showcase"] = _dedupe(
            [normalize_public_skill_showcase_url(url) or url for url in showcase]
        )
    locale = _pick(source, "content-locale", "contentLocale", "content_locale")
    if isinstance(locale, str):
        out["contentLocale"] = normalize_skill_content_locale(locale)
    if out.get("structuredInfo") is not None:
        structured = out["structuredInfo"]
        out["summary"] = (structured.get("en-US") or {}).get("summary") or ""
        out["summaryZh"] = (structured.get("zh-CN") or {}).get("summary") or ""


# ── SKILL.md 头部解析────────────────────────────

_FRONTMATTER_RE: Final = re.compile(r"^---\s*\n([\s\S]*?)\n---")
# 逐行捞值。★ 值组写成 `[^\n\r  ]*` 而不是 `.`：JS 的 `.` **不匹配**行终止符，
# 所以 CRLF 文件最后那个 `\r` 会**整行匹配失败**——照旧这个边界。
_LENIENT_META_LINE_RE: Final = re.compile(
    r"^([a-z][a-z-]*)\s*:\s*([^\n\r  ]*)\Z"
)
_AGENT_TOOLS_KEY_RE: Final = re.compile(r"^allowed-tools-([a-zA-Z][a-zA-Z0-9_-]*)\Z")

_FRONTMATTER_STRING_MAP: Final[tuple[tuple[tuple[str, ...], str], ...]] = (
    (("name",), "name"),
    (("summary-en", "summary"), "summary"),
    (("summary-cn", "summary-zh"), "summaryZh"),
    (("creator",), "creator"),
    (("guide-prompt",), "guidePrompt"),
    (("guide-prompt-en",), "guidePromptEn"),
    (("display-name-zh",), "displayNameZh"),
    (("version",), "version"),
    (("hash",), "hash"),
    (("tag-en",), "tagEn"),
    (("tag-cn",), "tagCn"),
    (("desc-en",), "descEn"),
    (("desc-cn",), "descCn"),
)
# ⚠️ **宽松回填是另一张表、只有 9 键**（`lenientFallback` 的 stringMap，
# 它**没有** `guide-prompt` / `guide-prompt-en` / `desc-en` /
# `desc-cn` 四项。坏 YAML 里写了 `guide-prompt:` 时**捞不出来**（该格走默认句）。
# 复用上面那张 13 键表会多捞四处，所以单列这一张。
_LENIENT_STRING_MAP: Final[tuple[tuple[tuple[str, ...], str], ...]] = (
    (("name",), "name"),
    (("summary-en", "summary"), "summary"),
    (("summary-cn", "summary-zh"), "summaryZh"),
    (("creator",), "creator"),
    (("display-name-zh",), "displayNameZh"),
    (("version",), "version"),
    (("hash",), "hash"),
    (("tag-en",), "tagEn"),
    (("tag-cn",), "tagCn"),
)
_FRONTMATTER_LIST_MAP: Final[tuple[tuple[tuple[str, ...], str], ...]] = (
    (("allowed-tools", "tools"), "tools"),
    (("tags",), "tags"),
    (("tags-cn",), "tagsCn"),
    (("trigger-words",), "triggerWords"),
    (("agents",), "agents"),
)


def _coerce_string(value: Any) -> str | None:
    """`coerceString`：抹空后为空 ⇒ `None`（键**不出现**）。

 ★ 数／布尔走 `_js_string`（不是 Python `str`）：对应语义是 `String(v)`，
 所以 `1.0` ⇒ `"1"`、`true` ⇒ `"true"`。
 """
    if value is None:
        return None
    if isinstance(value, str):
        return trim_text(value) or None
    if isinstance(value, (bool, int, float)):
        return _js_string(value)
    return None


def _coerce_list(value: Any) -> list[str] | None:
    """`coerceList`：数组逐元素抹空去 EMPTY；字符串按
 **空白/逗号**切；其余 `None`。

 ★ 逐元素的 `String(item)` 同样走 `_js_string`
 ——`tags: [1.0, true]` 应出 `["1","true"]`。
 """
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        items = [
            trim_text("" if item is None else _js_string(item)) for item in value
        ]
        filtered = [item for item in items if item]
        return filtered or None
    if isinstance(value, str):
        if not trim_text(value):
            return None
        items = [part for part in re.split(r"[\s,]+", trim_text(value)) if part]
        return items or None
    return None


def _lenient_string_field(yaml_text: str, key: str) -> str | None:
    """`lenientStringField`：整段文本里按行找 `key:`。"""
    escaped = re.escape(key)
    match = re.search(
        rf"^{escaped}:\s*([^\n\r  ]*?)\s*$", yaml_text, re.MULTILINE
    )
    if match is None:
        return None
    raw = match.group(1)
    if not raw:
        return None
    value = trim_text(raw)
    if len(value) >= 2 and (
        (value.startswith('"') and value.endswith('"'))
        or (value.startswith("'") and value.endswith("'"))
    ):
        return value[1:-1] or None
    return value or None


def lenient_fallback(yaml_text: str) -> dict[str, Any]:
    """`lenientFallback`：yaml 解不开时按字段正则捞。

 ★ 用的是**它自己那张 9 键表**（`_LENIENT_STRING_MAP`），不是 frontmatter 那张
 13 键表——这一支的 stringMap 就是少四项的（见那张表上面的说明）。
 """
    result: dict[str, Any] = {}
    for keys, dst in _LENIENT_STRING_MAP:
        for key in keys:
            value = _lenient_string_field(yaml_text, key)
            if value is not None:
                result[dst] = value
                break
    return result


def parse_frontmatter(content: str) -> dict[str, Any]:
    """`parseFrontmatter`：`---` 头 → yaml → 原样段归一。

 ★ 解不开**不抛**：落 `lenientFallback`（原样段正则），捞不到就算没有。
 """
    match = _FRONTMATTER_RE.match(content)
    if match is None:
        return {}
    try:
        doc = load_yaml(match.group(1))
    except Exception:  # noqa: BLE001 — 坏 yaml 是常态（手写技能包），落宽松回填
        return lenient_fallback(match.group(1))
    if not isinstance(doc, Mapping):
        return {}
    result: dict[str, Any] = {}
    result.update(normalize_skill_detail_metadata(doc))
    for keys, dst in _FRONTMATTER_STRING_MAP:
        for key in keys:
            value = _coerce_string(doc.get(key))
            if value is not None:
                result[dst] = value
                break
    description = _coerce_string(doc.get("description"))
    if description is not None:
        result["description"] = description
    for keys, dst in _FRONTMATTER_LIST_MAP:
        for key in keys:
            items = _coerce_list(doc.get(key))
            if items is not None:
                result[dst] = items
                break
    en = reconcile_tag(doc.get("tag-en"), doc.get("complete-tags-en"))
    if en["single"]:
        result["tagEn"] = en["single"]
    if en["list"]:
        result["completeTagsEn"] = en["list"]
    cn = reconcile_tag(doc.get("tag-cn"), doc.get("complete-tags-cn"))
    if cn["single"]:
        result["tagCn"] = cn["single"]
    if cn["list"]:
        result["completeTagsCn"] = cn["list"]
    priority = doc.get("priority")
    if isinstance(priority, bool):
        pass  # JS 的 `typeof true === "boolean"` 两关都不收 ⇒ 键不出现
    elif isinstance(priority, (int, float)):
        result["priority"] = priority
    elif isinstance(priority, str):
        try:
            parsed = int(trim_text(priority), 10)
        except ValueError:
            parsed = None
        if parsed is not None:
            result["priority"] = parsed
    inject_mode = _coerce_string(doc.get("inject-mode"))
    if inject_mode in ("append", "prepend"):
        result["injectMode"] = inject_mode
    by_agent: dict[str, Any] = {}
    for key, value in doc.items():
        if not isinstance(key, str):
            continue
        agent = _AGENT_TOOLS_KEY_RE.match(key)
        if agent is None:
            continue
        tools = _coerce_list(value)
        if tools:
            by_agent[agent.group(1)] = tools
    if by_agent:
        result["toolsByAgent"] = by_agent
    return result


# ── meta.yaml 解析（`skill-meta`）───────────────────


def recover_meta_yaml_fields(content: str) -> dict[str, Any]:
    """`recoverMetaYamlFields`：yaml 解不开时逐行捞
 `META_YAML_FIELD_MAP` 那 17 个 kebab 键 ＋ 四个 detail 键。"""
    out: dict[str, Any] = {}
    recovered: dict[str, Any] = {}
    for raw_line in content.split("\n"):
        match = _LENIENT_META_LINE_RE.match(raw_line)
        if match is None:
            continue
        kebab = match.group(1)
        camel = META_YAML_FIELD_MAP.get(kebab)
        if camel is None and kebab not in _RECOVER_EXTRA_KEYS:
            continue
        value = trim_text(match.group(2))
        if not value:
            continue
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        if value:
            recovered[kebab] = value
            if camel is not None:
                out[camel] = value
    apply_detail_metadata(recovered, out)
    return out


def parse_meta_yaml(content: str | None) -> dict[str, Any]:
    """`parseMetaYaml`：解不开**不抛**，落逐行回填。"""
    if not content:
        return {}
    try:
        raw = load_yaml(content)
    except Exception:  # noqa: BLE001 — 坏 yaml 落宽松回填（与 frontmatter 同处置）
        raw = None
    if isinstance(raw, Mapping):
        out: dict[str, Any] = {}
        for kebab, camel in META_YAML_FIELD_MAP.items():
            value = raw.get(kebab)
            if isinstance(value, str) and len(value) > 0:
                out[camel] = value
        en = reconcile_tag(raw.get("tag-en"), raw.get("complete-tags-en"))
        if en["single"]:
            out["tagEn"] = en["single"]
        if en["list"]:
            out["completeTagsEn"] = en["list"]
        cn = reconcile_tag(raw.get("tag-cn"), raw.get("complete-tags-cn"))
        if cn["single"]:
            out["tagCn"] = cn["single"]
        if cn["list"]:
            out["completeTagsCn"] = cn["list"]
        apply_detail_metadata(raw, out)
        return out
    return recover_meta_yaml_fields(content)


def read_meta_yaml(skill_dir: str, on_error: Callable[[str], None] | None = None) -> dict[str, Any]:
    """`readMetaYamlAsync`：**只有 ENOENT 不报错**（其余记一笔）。"""
    meta_path = os.path.join(skill_dir, "meta.yaml")
    try:
        content = _read_text(meta_path)
    except OSError as error:
        if error.errno != errno.ENOENT and on_error is not None:
            on_error(f"Failed to read meta.yaml for {os.path.basename(skill_dir)}: {error}")
        return {}
    return parse_meta_yaml(content)


# ── 遍历（`skill-scan`）────────────────────────────


def _read_text(path: str) -> str:
    """按 UTF-8 读文件：解不开的字节换 U+FFFD、**不抛**（与
 `files_read_service.read_content` 同一种处置）。"""
    return Path(path).read_bytes().decode("utf-8", errors="replace")


def list_skill_candidates(directory: str) -> list[dict[str, str]]:
    """`listSkillCandidates`：目录**和符号链接**都收；读不到
 （不存在 / 不是目录）⇒ 空表，不抛。"""
    try:
        with os.scandir(directory) as scan:
            entries = list(scan)
    except OSError:
        return []
    return [
        {
            "dir": directory,
            "entryName": entry.name,
            "skillDir": os.path.join(directory, entry.name),
        }
        for entry in entries
        # JS `entry.isDirectory || entry.isSymbolicLink`：readdir 的 dtype 不穿链接，
        # 所以链接排在目录之外、由后半句捞回来。
        if entry.is_dir(follow_symlinks=False) or entry.is_symlink()
    ]


def map_skill_dirs(
    dirs: Sequence[str], mapper: Callable[[dict[str, str]], Any]
) -> list[Any]:
    """`mapSkillDirs`：逐目录、逐条目，`None` 丢掉。

 ★ 本仓在**目录内**顺序跑——结果集合与次序**一字不差**，
 差的只是墙钟时间（差异 2）。
 """
    results: list[Any] = []
    for directory in dirs:
        for candidate in list_skill_candidates(directory):
            mapped = mapper(candidate)
            if mapped is not None:
                results.append(mapped)
    return results


def find_in_skill_dirs(
    dirs: Sequence[str], mapper: Callable[[dict[str, str]], Any]
) -> Any:
    """`findInSkillDirs`：**首个非 `None`** 命中即回。"""
    for directory in dirs:
        for candidate in list_skill_candidates(directory):
            hit = mapper(candidate)
            if hit is not None:
                return hit
    return None


# ── 派生根（P-357 阶段 1b，本仓新增）──────────────────────────────────

# 同步重建的临界区。Why 要锁：路由经 `asyncio.to_thread` 执行，同一进程里两个
# `GET /api/skills/paths` 可能并发；而「建临时目录 → 原子换名 → 清理历史版本」必须是
# 一串不可交错的步骤，否则 B 的清理会把 A 刚发布的目录当历史版本删掉。
_materialize_lock: Final = threading.Lock()


def resolved_skills_base_dir() -> str:
    """派生根的**父目录**（返回值可能仍是相对路径，落盘前由调用方绝对化）。

 落点优先 `<STARDUST_DATA_DIR>/resolved-skills`——那是桌面壳注入的应用数据根
 （`<LOCALAPPDATA>\\<产品目录名>\\cache`，见 `desktop/main.js` 的 `roots.dataDir`；
 Python 侧同一条约定在 `canvas.asset_center.paths.data_root`）。没有它时退
 `hubRoot/resolved-skills`（`~/.stardust/resolved-skills`，与 `installed_skills_dir`
 同一族应用目录）——**两处都不在工作区/仓库里**。
 """
    data_dir = data_root()
    if data_dir is not None:
        return os.path.join(data_dir, RESOLVED_SKILLS_DIR_NAME)
    return os.path.join(hub_root(), RESOLVED_SKILLS_DIR_NAME)


def _read_optional_bytes(path: str) -> bytes | None:
    """读一个可选文件：不存在 ⇒ `None`（正常格）；其余读失败**记一笔**再当没有。"""
    try:
        return Path(path).read_bytes()
    except OSError as error:
        if error.errno != errno.ENOENT:
            logger.warning("Failed to read %s: %s", path, error)
        return None


def _collect_resolved_skill_payloads(
    entries: Sequence[Mapping[str, Any]],
) -> list[tuple[str, bytes, bytes | None]]:
    """把首见胜条目收敛成「待落盘的三元组」：`(技能名, SKILL.md 字节, meta.yaml 字节)`。

 - **技能名须过 `SKILL_NAME_RE`**：它要被直接当目录名拼进派生根。不挡的话
 frontmatter 里一句 `name: ../../x` 就能让写入磁盘逃出派生根（路径穿越）。
 这种技能 opencode 也加载不了（它要求目录名 == 小写连字符名），因此**跳过并告警**。
 - `SKILL.md` 读不出来（遍历后被删/改名）⇒ 跳过并告警（整条丢掉，与 `readSkillEntry` 同处置）。
 - `meta.yaml` 缺失 ⇒ 合法（`None`）；其余读失败记一笔、当没有。
 """
    payloads: list[tuple[str, bytes, bytes | None]] = []
    for entry in entries:
        name = str(entry["name"])
        if not is_valid_skill_name(name):
            logger.warning(
                'Skill "%s" (%s) 的名字不是合法技能名，无法物化到派生根，已跳过',
                name,
                entry["skillDir"],
            )
            continue
        skill_dir = str(entry["skillDir"])
        skill_md = _read_optional_bytes(
            os.path.join(skill_dir, RESOLVED_SKILL_ENTRY_FILE)
        )
        if skill_md is None:
            logger.warning(
                'Skill "%s" 的 SKILL.md 已不可读（扫描后被删/改名？），已跳过', name
            )
            continue
        meta_yaml = _read_optional_bytes(
            os.path.join(skill_dir, RESOLVED_SKILL_META_FILE)
        )
        payloads.append((name, skill_md, meta_yaml))
    return payloads


def _resolved_skills_version_name(
    payloads: Sequence[tuple[str, bytes, bytes | None]],
) -> str:
    """内容寻址的版本目录名：`skills-<摘要前 16 位>`。

 Why 内容寻址：同内容的重复请求**幂等**（路径不变、不重复写入磁盘）；内容一变
 版本名就变，新目录先完整建好再换名，旧目录从不被原地改写（原子性）。
 """
    digest = hashlib.sha256()
    digest.update(_RESOLVED_SKILLS_FORMAT_VERSION)
    for name, skill_md, meta_yaml in payloads:
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(skill_md).digest())
        # 区分「meta.yaml 不存在」与「存在但为空」——两者落盘结果不同。
        digest.update(b"\x01" if meta_yaml is not None else b"\x00")
        digest.update(hashlib.sha256(meta_yaml if meta_yaml is not None else b"").digest())
    return RESOLVED_SKILLS_VERSION_PREFIX + digest.hexdigest()[:_RESOLVED_SKILLS_DIGEST_CHARS]


def _publish_resolved_skills(
    base_dir: str,
    final_dir: str,
    payloads: Sequence[tuple[str, bytes, bytes | None]],
) -> None:
    """在临时目录里建完整棵树，再**单次换名**发布到 `final_dir`。

 Why 临时目录＋换名：读者（opencode）要么看不到 `final_dir`，要么看到一棵
 完整的新树；不存在"SKILL.md 写了一半"的中间态。`final_dir` 是内容寻址的
 （同内容同名），因此并发下另一个线程抢先发布同一版本时按"已就位"复用。
 失败须记日志并抛 `SkillMaterializeError`（不许悄悄交出半成品）。
 """
    staging_dir = os.path.join(
        base_dir,
        f"{RESOLVED_SKILLS_STAGING_PREFIX}{os.getpid()}-"
        f"{threading.get_ident()}-{uuid.uuid4().hex}",
    )
    try:
        os.makedirs(base_dir, exist_ok=True)
        os.makedirs(staging_dir)
        for name, skill_md, meta_yaml in payloads:
            skill_dir = os.path.join(staging_dir, name)
            os.makedirs(skill_dir)
            Path(os.path.join(skill_dir, RESOLVED_SKILL_ENTRY_FILE)).write_bytes(skill_md)
            if meta_yaml is not None:
                Path(os.path.join(skill_dir, RESOLVED_SKILL_META_FILE)).write_bytes(
                    meta_yaml
                )
        try:
            # 目录发布与 P-167 的文件替换同属一类 Windows 句柄占用：换名那一刻
            # 若杀毒/索引器/并发读者正拿着目标一侧的句柄，`os.replace` 会抛
            # EACCES/EBUSY 这类**瞬时**错误。走 `rename_with_retry`
            # （[80,200,500,1000]ms 有界退避）；重试走完仍失败才落到下面的
            # `except OSError`，由它判「并发已发布」还是向上抛。
            rename_with_retry(Path(staging_dir), Path(final_dir))
        except OSError:
            # 内容寻址下同名目录内容必同：只可能是并发线程已发布（Windows 上
            # 目录对目录的 `os.replace` 也不允许），按成功处理。
            if not os.path.isdir(final_dir):
                raise
            logger.info("派生根 %s 已由并发请求发布，复用", final_dir)
    except OSError as error:
        logger.error("技能派生根落盘失败（%s）：%s", final_dir, error)
        raise SkillMaterializeError(
            f"解析后的技能目录落盘失败：{error}"
        ) from error
    finally:
        if os.path.isdir(staging_dir):
            shutil.rmtree(staging_dir, ignore_errors=True)


def _resolved_version_mtime(path: str) -> float:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0.0


def _prune_resolved_skill_versions(base_dir: str, keep_dir: str) -> None:
    """清理：删残留 staging ＋ 除「本次」与「上一代」以外的版本目录。

 Why 留**一代**：版本目录从不原地改写，因此历史版本在新版发布后仍完整可读——
 在途读者（及桌面壳上一份配置）不会读到半份，也不会立刻撞上"目录没了"。
 更旧的版本和崩溃残留的 staging 在此处清掉（失败只告警，不影响本次发布）。
 """
    try:
        names = os.listdir(base_dir)
    except OSError as error:
        logger.warning("Failed to list resolved skills dir %s: %s", base_dir, error)
        return
    keep_name = os.path.basename(os.path.normpath(keep_dir))
    versions: list[str] = []
    now = time.time()
    for name in names:
        full_path = os.path.join(base_dir, name)
        if name.startswith(RESOLVED_SKILLS_STAGING_PREFIX):
            # 只清**过期**的崩溃残留：另一个进程可能正拿着同前缀的目录在建树。
            if now - _resolved_version_mtime(full_path) > _RESOLVED_SKILLS_STAGING_STALE_SECONDS:
                shutil.rmtree(full_path, ignore_errors=True)
            continue
        if name.startswith(RESOLVED_SKILLS_VERSION_PREFIX) and os.path.isdir(full_path):
            versions.append(name)
    others = [name for name in versions if name != keep_name]
    others.sort(
        key=lambda name: _resolved_version_mtime(os.path.join(base_dir, name)),
        reverse=True,
    )
    for name in others[1:]:
        try:
            shutil.rmtree(os.path.join(base_dir, name))
        except OSError as error:
            logger.warning(
                "Failed to prune old resolved skills dir %s: %s", name, error
            )


# ── 文件树与文件内容（`skill-files`）─────────────────


def extension_to_mime_type(extension: str) -> str:
    """`extensionToMimeType`：表外一律 `text/plain`。"""
    return MIME_TYPES.get(extension, _DEFAULT_MIME_TYPE)


def build_file_tree(dir_path: str, root_path: str, depth: int = 0) -> list[dict[str, Any]]:
    """`buildFileTree`：隐藏项不收、深度 > 10 停、
 **目录在前、各自名字序**（`localeCompare` → 本仓码点序，记录偏差同 LUT）。"""
    if depth > MAX_TREE_DEPTH:
        return []
    try:
        with os.scandir(dir_path) as scan:
            entries = list(scan)
    except OSError:
        return []
    nodes: list[dict[str, Any]] = []
    for entry in entries:
        if entry.name.startswith(".") or entry.name in HIDDEN_ENTRIES:
            continue
        full_path = os.path.join(dir_path, entry.name)
        relative_path = os.path.relpath(full_path, root_path)
        is_directory = entry.is_dir(follow_symlinks=False)
        if is_directory:
            nodes.append(
                {
                    "name": entry.name,
                    "path": relative_path,
                    "isDirectory": True,
                    "children": build_file_tree(full_path, root_path, depth + 1),
                }
            )
        else:
            try:
                size = entry.stat(follow_symlinks=True).st_size
            except OSError:
                size = 0
            nodes.append(
                {
                    "name": entry.name,
                    "path": relative_path,
                    "isDirectory": False,
                    "size": size,
                }
            )
    nodes.sort(key=lambda node: (not node["isDirectory"], node["name"]))
    return nodes


def read_skill_file_content(base_path: str, relative_path: str) -> dict[str, Any]:
    """`readSkillFileContent`。

 ★ 三处照旧的次序（别重排）：

 1. **realpath 先跑**（`strict=True` 与 `realpathSync` 一致 的"不存在就抛"）⇒
 越界但目标不存在 ⇒ **404**，并非 400；
 2. 越界判定在 realpath 此后（`realResolved` 须以 `base + sep` 起头，
 或**恰好等于** base）；
 3. **超大先于 MIME 判定** ⇒ 超限图片也回 `text/plain` ＋ `tooLarge`。
 """
    resolved = os.path.join(base_path, relative_path)
    try:
        real_resolved = os.path.realpath(resolved, strict=True)
        real_base = os.path.realpath(base_path, strict=True)
    except OSError:
        raise SkillFileNotFoundError(
            f'文件 "{relative_path}" 不存在'
        ) from None
    if not real_resolved.startswith(real_base + os.sep) and real_resolved != real_base:
        raise SkillPathTraversalError("Path traversal is not allowed")
    try:
        stat_result = os.stat(real_resolved)
    except OSError:
        raise SkillFileNotFoundError(f'文件 "{relative_path}" 不存在') from None
    if stat.S_ISDIR(stat_result.st_mode):
        raise SkillFileNotFoundError(f'文件 "{relative_path}" 不存在')
    if stat_result.st_size > MAX_SKILL_FILE_SIZE:
        return {"content": "", "mimeType": _DEFAULT_MIME_TYPE, "tooLarge": True}
    mime_type = extension_to_mime_type(os.path.splitext(resolved)[1].lower())
    if mime_type.startswith("image/"):
        return {
            "content": base64.b64encode(Path(real_resolved).read_bytes()).decode("ascii"),
            "mimeType": mime_type,
        }
    return {"content": _read_text(real_resolved), "mimeType": mime_type}


# ── 服务件（`Skills`）────────────────────


def _permissions_temporary_path(target: str) -> str:
    """权限文件原子写的临时名：pid ＋ 线程 id ＋ uuid，每次调用唯一。

 Why 不能只用 pid：`POST /api/skills/{name}/toggle` 经 `asyncio.to_thread`
 并发执行，同进程两个线程会撞同一个临时文件（后到的 `write_text` 报
 `PermissionError`）。保留 `<目标>.tmp.` 前缀，现有残留断言照旧盖得住。
 """
    return (
        f"{target}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}"
    )


class Skills:
    """技能清单 ＋ 权限 ＋ 文件读面的服务件。

 `skills_dirs` / `permissions_file` 是本仓留的**注入点**（构造器选项
 `SkillsServiceOptions`）：不给就走 env 驱动的
 `all_skills_dirs` / `user_permissions_file`——**生产形态一个字都没变**，
 变的只是用例不必去写真的 `~/StardustCanvas/skills`。
 """

    def __init__(
        self,
        *,
        skills_dirs: Sequence[str] | None = None,
        permissions_file: str | None = None,
        base_config_path: str | None = None,
    ) -> None:
        self.skills_dirs: list[str] = (
            list(skills_dirs) if skills_dirs is not None else all_skills_dirs()
        )
        self.permissions_file: str = (
            permissions_file if permissions_file is not None else user_permissions_file()
        )
        self.base_config_path: str = (
            base_config_path if base_config_path is not None else config_path()
        )
        # P-168：toggle 的「读-改-写＋落盘」必须是一个临界区；set_user_overrides
        # 是另一条写入口，同锁。RLock 因为 toggle 持锁后还会调 persist_overrides。
        self._lock = threading.RLock()
        # 构造期读一次盘——之后 `toggle` 那条路会再落盘。
        self.user_overrides: dict[str, Any] = self.read_permissions_file()
        if self.user_overrides:
            logger.info(
                "User skill overrides loaded from %s: %d entries",
                self.permissions_file,
                len(self.user_overrides),
            )

    # ── 权限 ───────────────────────────────────────────────────────────

    def set_user_overrides(self, overrides: Any) -> None:
        """`setUserOverrides`：**整份替换**，不落盘。

 ★ 自赋值**先于**那句日志：`Object.keys(undefined)` 会抛，
 而那一刻 `this.userOverrides` 已经换成了 `{}`。本文件照旧这个次序。
 """
        with self._lock:
            self.user_overrides = dict(_js_object_spread(overrides))
            logger.info(
                "User skill overrides set: %d entries",
                _object_keys_length(overrides),
            )

    def get_user_overrides(self) -> dict[str, Any]:
        """`getUserOverrides`：**浅拷贝**（不是交引用）。"""
        return dict(self.user_overrides)

    def read_permissions(self) -> dict[str, Any]:
        """`readPermissions`：base ＋ user，**后写的压前写的**。"""
        return {**self.read_base_permissions(), **self.user_overrides}

    def read_base_permissions(self) -> dict[str, Any]:
        """`readBasePermissions`＋ **P-308 默认 allow**。

 读 `base.json` 的 `agent["media-agent"].permission.skill`。文件缺失/
 读不出时若回 `{}`，`is_skill_enabled` 对空表回 `false` ⇒ 全新安装页面全
 「已停用」；但 agent 侧派生根从不读权限，照样全加载。用户定案
 「都写了 allow（默认给）」⇒ **base 缺失/空/读不出时给默认 allow**：

 - 缺文件 / JSON 坏 / 不是对象 / `skill` 不是对象 / `skill` 是空表
 ⇒ `{"*": "allow"}`（`DEFAULT_BASE_SKILL_PERMISSIONS`）；
 - `skill` 是**非空**表 ⇒ 照表用（用户显式写的 `deny` / 通配仍然生效）。

 ★ **不把"空表 ⇒ 返回全部路径"当作修法**：那会在用户第一次开一个技能时
 把其余技能从派生根里藏掉（派生目录与页面清单会分叉）。默认值只放在
 **权限表**这一层，派生根依旧只认 `is_skill_enabled`。
 """
        try:
            config = json.loads(Path(self.base_config_path).read_text(encoding="utf-8"))
        except Exception as error:  # noqa: BLE001 — 一把抓的 catch（读配置失败统一降级）
            logger.error("Failed to read config: %s", error)
            return dict(DEFAULT_BASE_SKILL_PERMISSIONS)
        if not isinstance(config, Mapping):
            logger.error("Failed to read config: not a JSON object")
            return dict(DEFAULT_BASE_SKILL_PERMISSIONS)
        agent = config.get("agent")
        media_agent = agent.get("media-agent") if isinstance(agent, Mapping) else None
        permission = (
            media_agent.get("permission") if isinstance(media_agent, Mapping) else None
        )
        skill = permission.get("skill") if isinstance(permission, Mapping) else None
        if not isinstance(skill, Mapping) or not skill:
            return dict(DEFAULT_BASE_SKILL_PERMISSIONS)
        return dict(skill)

    def read_permissions_file(self) -> dict[str, Any]:
        """`readPermissionsFile`：缺文件**静默**回 `{}`，
 其余读失败记一笔；不是对象也回 `{}`。"""
        try:
            parsed = json.loads(Path(self.permissions_file).read_text(encoding="utf-8"))
        except OSError as error:
            if error.errno != errno.ENOENT:
                logger.warning(
                    "Failed to read %s: %s", self.permissions_file, error
                )
            return {}
        except ValueError as error:  # JSON 坏
            logger.warning("Failed to read %s: %s", self.permissions_file, error)
            return {}
        if isinstance(parsed, Mapping):
            return dict(parsed)
        logger.warning("%s is not a JSON object, ignoring", self.permissions_file)
        return {}

    def persist_overrides(self) -> None:
        """`persistOverrides`：临时件 ＋ 改名**原子落盘**；
 失败**抛**（服务端会把它变成 500，客户端重试）。

 Why 用 `ensure_ascii=False`：`JSON.stringify` 写的是原字符，Python 默认转
 `\\uXXXX` ——落盘的字节会不同。

 ★ P-168：外层锁保证「读 base → 改内存 → 查清单」原子；写入磁盘由本方法同一把
 RLock 串行化；两者共同保证并发 toggle 不丢更新（Python 侧为就地更新，无旧快照
 覆盖路径）。
 ★ P-167：替换走 `rename_with_retry`——Windows 上目标被别的进程短暂占用
 时 `os.replace` 会抛 EACCES/EBUSY，有界退避能吃掉这类瞬时错误。
 ★ P-169：失败时清掉自己的临时件（与 comfyui 四处原子写同语义）。
 """
        target = self.permissions_file
        temporary: str | None = None
        with self._lock:
            try:
                os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
                temporary = _permissions_temporary_path(target)
                # `newline="\n"`：`writeFileSync` **不做换行翻译**，而 Python 的
                # 文本模式在 Windows 上会把 `\n` 写成 `\r\n`——落盘字节就不同了。
                with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(
                        json.dumps(self.user_overrides, indent=2, ensure_ascii=False)
                    )
                    handle.write("\n")
                os.chmod(temporary, 0o600)  # 对应 `{mode: 384}`（0o600）
                # `rename_with_retry` 而不是裸 `os.replace`：瞬时占用（Windows
                # WinError 5/32）按 [80,200,500,1000]ms 有界退避重试；仍失败才抛。
                rename_with_retry(Path(temporary), Path(target))
            except OSError as error:
                logger.error(
                    "Failed to persist user overrides to %s: %s", target, error
                )
                raise SkillPermissionsPersistError(
                    f"技能权限保存失败：{error}"
                ) from error
            finally:
                # P-169：成功时临时件已被 replace 移走，这里是 no-op；任何失败
                # （含非 OSError）都把自己那份临时件清掉，不留给下一次撞名。
                if temporary is not None:
                    try:
                        Path(temporary).unlink(missing_ok=True)
                    except OSError as cleanup_error:
                        logger.warning(
                            "Failed to remove temporary permissions file %s: %s",
                            temporary,
                            cleanup_error,
                        )

    # ── 遍历 ───────────────────────────────────────────────────────────

    def read_skill_entry(self, entry: Mapping[str, str]) -> dict[str, Any] | None:
        """`readSkillEntry`：读不出 `SKILL.md` ⇒ `None`；
 解析中途抛 ⇒ 记一笔 ＋ `None`（**整条丢掉**，不是给一条半成品）。"""
        skill_dir = entry["skillDir"]
        skill_path = os.path.join(skill_dir, "SKILL.md")
        try:
            content = _read_text(skill_path)
        except OSError as error:
            if error.errno not in (errno.ENOENT, errno.ENOTDIR):
                logger.warning("Failed to read skill %s: %s", entry["entryName"], error)
            return None
        try:
            fm_meta = parse_frontmatter(content)
            yaml_meta = read_meta_yaml(
                skill_dir,
                on_error=lambda message: logger.warning("%s", message),
            )
            meta = {
                **fm_meta,
                **yaml_meta,
                "version": yaml_meta.get("version") or DEFAULT_SKILL_PACKAGE_VERSION,
            }
            mtime = 0.0
            try:
                mtime = os.stat(skill_path).st_mtime_ns / 1_000_000
            except OSError:
                try:
                    mtime = os.stat(skill_dir).st_mtime_ns / 1_000_000
                except OSError:
                    mtime = 0.0
            return {
                "dir": entry["dir"],
                "entryName": entry["entryName"],
                "skillDir": skill_dir,
                "meta": meta,
                "mtime": mtime,
            }
        except Exception as error:  # noqa: BLE001 — 这一格整条吞掉（只记一笔）
            logger.warning("Failed to read skill %s: %s", entry["entryName"], error)
            return None

    def scan_resolved_skill_entries(self) -> list[dict[str, Any]]:
        """`scanAllSkills` 的**带目录**版本：首见胜去重，冲突记一笔。

 与 `scan_all_skills` 唯一的差别是多带 `skillDir`（派生根要按它复制）。
 两条路共用本函数，「首见胜那次遍历」因此只有一份实现——页面清单与
 agent 侧副本不可能各扫各的、各得一个胜者。

 ⚠️ 与运行时那边的**末见胜**相反；
 本文件只有这一条遍历路，所以不存在两边打架的问题。
 """
        user_dir = user_skills_dir()
        seen: dict[str, list[str]] = {}
        results: list[dict[str, Any]] = []
        for item in map_skill_dirs(self.skills_dirs, self.read_skill_entry):
            name = item["meta"].get("name") or item["entryName"]
            locations = seen.get(name)
            if locations is not None:
                locations.append(item["skillDir"])
                continue
            seen[name] = [item["skillDir"]]
            results.append(
                {
                    "name": name,
                    "skillDir": item["skillDir"],
                    "meta": item["meta"],
                    "source": "user" if item["dir"] == user_dir else "installed",
                    "mtime": item["mtime"],
                }
            )
        for name, paths in seen.items():
            if len(paths) > 1:
                logger.warning(
                    'Skill name conflict: "%s" exists in %d locations: %s. '
                    "Using first occurrence.",
                    name,
                    len(paths),
                    ", ".join(paths),
                )
        return results

    def scan_all_skills(self) -> list[dict[str, Any]]:
        """`scanAllSkills`：首见胜去重（投影掉 `skillDir`）。"""
        return [
            {
                "name": entry["name"],
                "meta": entry["meta"],
                "source": entry["source"],
                "mtime": entry["mtime"],
            }
            for entry in self.scan_resolved_skill_entries()
        ]

    def materialize_resolved_skills_dir(self) -> str:
        """把**首见胜**的技能集落成一个派生目录，返回其绝对路径（P-357 阶段 1b）。

 语义（与 `list_skills` 同一条遍历路：`scan_resolved_skill_entries`）：

 - `<派生根>/<技能名>/SKILL.md`（＋ `meta.yaml`，若存在）；**同名只留一份**
 （首见者：user → installed → extras）。
 - **只复制 `SKILL.md` 与 `meta.yaml`**：阶段 1 的 `skill` 工具只读正文；
 附件（图片/脚本等）是**阶段 3 待办**，本文件不复制——界面不得承诺附件可用。
 - **P-308：只把 `is_skill_enabled(name, read_permissions)` 为真的技能落进派生目录。**
 过滤发生在**内容摘要此前**（先筛 entries，再 `_collect_resolved_skill_payloads`，
 最后 `_resolved_skills_version_name`），因此停用一个技能会改变版本目录名；
 启用/停用后下一次 `/api/skills/paths` 返回新目录。页面清单仍列停用项（遍历不动）。
 - 名字不合 `SKILL_NAME_RE` 的技能跳过并告警（见 `_collect_resolved_skill_payloads`）。

 刷新策略：**每次调用重建**（技能很少，成本低）——内容寻址让"没变"幂等
 （同内容直接复用同一路径，不写入磁盘），"变了"自动换新版本目录。因此删掉/改名
 技能后，下一次请求返回的目录里不再有它（不会残留）。

 原子性：新版本先在 `.staging-*` 里建成完整一棵树，再单次换名发布；版本目录
 从不原地改写，读者只会看到**完整历史版本**或**完整新版**。历史版本目录保留一份
 （在途读者与桌面壳上一份配置仍可读），更旧的清掉。

 失败：记 error 日志并抛 `SkillMaterializeError`（路由转 500，不静默）。
 """
        # ★ P-308：权限过滤必须在**内容摘要之前**。先筛 entries，摘要只覆盖落盘的那些；
        # 于是「停用/启用」本身就是一次内容变化 ⇒ 版本目录名变、旧目录按"上一代"保留。
        # 遍历本身不筛：页面清单要能列出停用项（`list_skills` 另走 `scan_all_skills`）。
        permissions = self.read_permissions()
        enabled_entries = [
            entry
            for entry in self.scan_resolved_skill_entries()
            if is_skill_enabled(entry["name"], permissions)
        ]
        payloads = _collect_resolved_skill_payloads(enabled_entries)
        base_dir = os.path.abspath(resolved_skills_base_dir())
        final_dir = os.path.join(base_dir, _resolved_skills_version_name(payloads))
        with _materialize_lock:
            if not os.path.isdir(final_dir):
                _publish_resolved_skills(base_dir, final_dir, payloads)
            _prune_resolved_skill_versions(base_dir, final_dir)
        return final_dir

    def list_skills(self) -> list[dict[str, Any]]:
        """`listSkills`。

 ★ **键序是契约**（`JSON.stringify` 按字面量次序出网）：下面每一行 `row[...]`
 的书写次序**就是**线上次序，别按字母重排。可选键（`?? undefined`）只在有值时
 出现——**是键不出现，并非 `null`**。
 """
        permissions = self.read_permissions()
        rows: list[dict[str, Any]] = []
        for entry in self.scan_all_skills():
            meta = entry["meta"]
            row: dict[str, Any] = {
                "name": entry["name"],
                "summary": meta.get("summary") or "",
                "summaryZh": meta.get("summaryZh") or "",
                "description": meta.get("description") or "",
                "enabled": is_skill_enabled(entry["name"], permissions),
                "source": entry["source"],
                "tools": meta.get("tools") or [],
                "tags": meta.get("tags") or [],
                "tagsCn": meta.get("tagsCn") or [],
                "creator": meta.get("creator") or "",
                "triggerWords": meta.get("triggerWords") or [],
                "guidePrompt": meta.get("guidePrompt")
                or SKILL_GUIDE_PROMPT_DEFAULTS["zh"],
                "guidePromptEn": meta.get("guidePromptEn")
                or SKILL_GUIDE_PROMPT_DEFAULTS["en"],
                "displayNameZh": meta.get("displayNameZh") or "",
                "tagEn": meta.get("tagEn") or "",
                "tagCn": meta.get("tagCn") or "",
                "completeTagsEn": meta.get("completeTagsEn") or [],
                "completeTagsCn": meta.get("completeTagsCn") or [],
                "descEn": meta.get("descEn") or "",
                "descCn": meta.get("descCn") or "",
            }
            for optional_key, meta_key in (
                ("coverObjectKey", "coverObjectKey"),
                ("showcaseObjectKey", "showcaseObjectKey"),
                ("marketSource", "marketSource"),
                ("coverUrl", "coverUrl"),
                ("coverUrlEn", "coverUrlEn"),
                ("authorEn", "authorEn"),
                ("authorCn", "authorCn"),
                ("showcase", "showcase"),
                ("structuredInfo", "structuredInfo"),
                ("contentLocale", "contentLocale"),
            ):
                value = meta.get(meta_key)
                # `??` 只兜 null / undefined ⇒ 空数组、空串**照出**
                # （`showcase: []` 是真会出网的一种值）。
                if value is not None:
                    row[optional_key] = value
            row["version"] = meta.get("version") or DEFAULT_SKILL_PACKAGE_VERSION
            row["updatedAt"] = entry["mtime"]
            rows.append(row)
        return rows

    def refresh(self) -> list[dict[str, Any]]:
        """重新加载：丢掉构造期的目录快照 ⇒ 按 env 现状重取 ⇒ 重新遍历并回新清单。

 这是**主动取舍**的一格（P-16）：`POST /api/skills/reload` 若只 emit
 一条事件，真正的重扫会发生在渲染端收到 WS 此后；本仓库没有 WS 消费端，因此
 "重载"须在此处同步把活干完，否则按钮是空转（点了只回一句"已重新加载"）。

 Why 要重取 `skills_dirs`：构造器把目录表快照在实例上，
 此后 `EXTRA_SKILLS_DIRS` / `STARDUST_SKILLS_DIR` 的变化不会被看到——而"重载"
 的语义就是让**盘上与配置的现状**重新生效（云盘换路径是最常见的一种）。

 Why **不**重读权限文件：`user_overrides` 还有一条**只写内存**的推送路
 （`POST /api/skills/permissions`，由主进程开机推一份）
 ——从盘上重读会把那份内存覆盖冲掉。重载只换目录快照、只重扫。
 遍历失败照常抛出（路由统一转 500）：失败须出声，不许悄悄回 `{ok:true}`。
 """
        self.skills_dirs = all_skills_dirs()
        return self.list_skills()

    def list_runtime_skills(self) -> list[dict[str, Any]]:
        """`listRuntimeSkills`—— ★ **降级（调度者定案）**。

 「向 OpenCode 运行时取清单」那一整段（等运行时 URL、缓存末次好结果、
 重试、WS 后台刷新）本仓库**没有运行时**，
 因此恒走末路分支 `listRuntimeSkillFallback` 最后那一行
 `return this.listSkills`——出网形态＝本地那条。
 """
        return self.list_skills()

    # ── 技能文件 ───────────────────────────────────────────────────────

    def resolve_skill_path(self, name: str) -> str | None:
        """`resolveSkillPath`：三处目录里找**声明名**等于
 `name` 的那个（`SKILL.md` 读不出来时退回目录名）。"""

        def mapper(candidate: dict[str, str]) -> str | None:
            try:
                content = _read_text(os.path.join(candidate["skillDir"], "SKILL.md"))
            except OSError:
                return candidate["skillDir"] if candidate["entryName"] == name else None
            declared = parse_frontmatter(content).get("name") or candidate["entryName"]
            return candidate["skillDir"] if declared == name else None

        return find_in_skill_dirs(self.skills_dirs, mapper)

    def get_skill_files(self, name: str) -> dict[str, Any]:
        """`getSkillFiles`：`{skillName, skillPath, tree}`。"""
        skill_path = self.resolve_skill_path(name)
        if skill_path is None:
            raise SkillNotFoundError(f'技能 "{name}" 不存在')
        return {
            "skillName": name,
            "skillPath": skill_path,
            "tree": build_file_tree(skill_path, skill_path),
        }

    def get_skill_file_content(self, name: str, relative_path: str) -> dict[str, Any]:
        """`getSkillFileContent`。"""
        skill_path = self.resolve_skill_path(name)
        if skill_path is None:
            raise SkillNotFoundError(f'技能 "{name}" 不存在')
        return read_skill_file_content(skill_path, relative_path)

    # ── 开关 ───────────────────────────────────────────────────────────

    def toggle_skill(self, name: str, enabled: Any) -> dict[str, Any]:
        """`toggleSkill`：写内存覆盖，**最后**才落盘。

 | 分支 | 判据 | 动作 |
 |---|---|---|
 | 开 | base 已经允许它 | **删掉**覆盖（回落 base） |
 | 开 | base 不允许 | 写 `allow` |
 | 关 | base 有**非 `*`、非同名**的通配命中它，或 base 允许它 | 写 `deny` |
 | 关 | 都不是 | **删掉**覆盖 |

 ★ 三处照旧的次序（别重排）：

 1. **不校验名字格式**（对比两条 GET 的 `isValidSkillName`）——走查盘那条路；
 2. 内存先改、`listSkills` 找、**找不到就抛 404 且不落盘**；
 3. `persistOverrides` 是这一支的最后一句，**失败会抛**（→ 500，客户端重试）。

 ★ P-168：外层锁保证「读 base → 改内存 → 查清单」原子；落盘由
 persistOverrides 的同一把 RLock 串行化；两者共同保证并发 toggle 不丢更新
 （Python 侧为就地更新，无旧快照覆盖路径）。
 """
        with self._lock:
            base_permissions = self.read_base_permissions()
            if is_truthy(enabled):
                if is_skill_enabled(name, base_permissions):
                    self.user_overrides.pop(name, None)
                else:
                    self.user_overrides[name] = "allow"
            else:
                matched_by_wildcard = any(
                    pattern != "*"
                    and pattern != name
                    and matches_pattern(name, pattern)
                    for pattern in base_permissions
                )
                if matched_by_wildcard or is_skill_enabled(name, base_permissions):
                    self.user_overrides[name] = "deny"
                else:
                    self.user_overrides.pop(name, None)
            skill = next(
                (row for row in self.list_skills() if row["name"] == name), None
            )
            if skill is None:
                raise SkillNotFoundError(f'技能 "{name}" 不存在')
            self.persist_overrides()
            return skill


def _js_object_spread(value: Any) -> dict[str, Any]:
    """JS `{...value}`：`null` / `undefined` ⇒ `{}`；字符串/数组按下标成键。"""
    if value is None:
        return {}
    if isinstance(value, str):
        return {str(index): char for index, char in enumerate(value)}
    if isinstance(value, (list, tuple)):
        return {str(index): item for index, item in enumerate(value)}
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _object_keys_length(value: Any) -> int:
    """`Object.keys(value).length`——`null` / `undefined` **抛**。

 Why 要按原样这个"毛病"：`POST /api/skills/permissions` 收到一个没有
 `overrides` 的体时**就是 500**（并非 400、并非悄悄通过）。给它补一关类型校验
 会把一个真实的线上格改掉，那是两个方向都分叉。句子用的是
 `Object.keys(undefined)` 的引擎文案（出网时本仓库会在体里带上它，底线 7）。
 """
    if value is None:
        raise TypeError("Cannot convert undefined or null to object")
    if isinstance(value, (str, list, tuple, Mapping)):
        return len(value)
    return 0


# ── 进程级单例 ──────────────────────────────────────────────

_service_lock: Final = threading.Lock()
_service: list[Skills | None] = [None]


def get_service() -> Skills:
    """本进程那**唯一**一个服务件——进程级单例。

 Why 须是单例、不能每请求新造：`POST /api/skills/permissions` **只写内存**
 （与 `/api/auth/token` 那种"主进程开机推一份进来"同型），
 每请求新造的话那份覆盖活不过一次请求，而 `GET /api/skills` 的 `enabled`
 正要读它。`userOverrides` 的写入磁盘另有一条路（`toggle`）。
 """
    instance = _service[0]
    if instance is None:
        with _service_lock:
            instance = _service[0]
            if instance is None:
                instance = Skills()
                _service[0] = instance
    return instance


def reset_service_for_tests() -> None:
    """丢掉那个单例——**只给测试用**（下一个请求会按当时的 env 重新构造）。

 Why 测试需它：单例在**首次**构造时读环境（`HOME` / `EXTRA_SKILLS_DIRS` /
 `STARDUST_SKILL_PERMISSIONS_FILE`）。用例改了 env 却不重置它，就会读到上一个用例
 那一套目录——那种"假绿"正是夹具要消灭的。
 """
    with _service_lock:
        _service[0] = None


__all__ = [
    "DEFAULT_BASE_SKILL_PERMISSIONS",
    "DEFAULT_SKILL_PACKAGE_VERSION",
    "HIDDEN_ENTRIES",
    "MAX_SKILL_FILE_SIZE",
    "MAX_TREE_DEPTH",
    "META_YAML_FIELD_MAP",
    "MIME_TYPES",
    "RESOLVED_SKILLS_DIR_NAME",
    "RESOLVED_SKILLS_VERSION_PREFIX",
    "SKILL_GUIDE_PROMPT_DEFAULTS",
    "SKILL_NAME_RE",
    "SKILL_SUBMISSION_MEDIA_HOST",
    "SKILL_SUBMISSION_SHOWCASE_PATH",
    "SkillFileNotFoundError",
    "SkillMaterializeError",
    "SkillNotFoundError",
    "SkillPathTraversalError",
    "SkillPermissionsPersistError",
    "Skills",
    "all_skills_dirs",
    "apply_detail_metadata",
    "build_file_tree",
    "config_path",
    "extension_to_mime_type",
    "find_in_skill_dirs",
    "get_service",
    "hub_root",
    "installed_skills_dir",
    "is_skill_enabled",
    "is_skill_showcase_url",
    "is_valid_skill_name",
    "lenient_fallback",
    "list_skill_candidates",
    "map_skill_dirs",
    "matches_pattern",
    "normalize_public_skill_showcase_url",
    "normalize_skill_content_locale",
    "normalize_skill_detail_metadata",
    "parse_extra_skills_dirs",
    "parse_frontmatter",
    "parse_meta_yaml",
    "read_meta_yaml",
    "read_skill_file_content",
    "reconcile_tag",
    "recover_meta_yaml_fields",
    "repo_root",
    "reset_service_for_tests",
    "resolved_skills_base_dir",
    "user_permissions_file",
    "user_skills_dir",
]
