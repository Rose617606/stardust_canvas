"""技能包服务层（`src/canvas/skills_service.py`）的用例集。

覆盖 `Skills` 与目录定位、名字校验、权限模型、frontmatter／meta.yaml 解析、
详情归一、文件树与文件内容读取各助手函数。

## 夹具管什么、不管什么

全套用例把 `HOME`／`USERPROFILE` 指到 `tmp_path`，于是三个技能目录**全部落进 tmp**：
用户件 `~/StardustCanvas/skills`、安装位 `hub_root()/skills`（恒 `~/.stardust/skills`）、
权限文件 `~/.stardust/skill-permissions.json`。**没有一个用例碰真 HOME**。
"""

from __future__ import annotations

import datetime
import errno
import json
import os
import re
from pathlib import Path

import pytest

from canvas import durable_write, skills_service
from canvas.skills_service import (
    DEFAULT_SKILL_PACKAGE_VERSION,
    SKILL_GUIDE_PROMPT_DEFAULTS,
    Skills,
    SkillFileNotFoundError,
    SkillMaterializeError,
    SkillPathTraversalError,
    _js_string,
    all_skills_dirs,
    build_file_tree,
    hub_root,
    installed_skills_dir,
    is_skill_enabled,
    is_valid_skill_name,
    matches_pattern,
    parse_frontmatter,
    parse_meta_yaml,
    read_skill_file_content,
    resolved_skills_base_dir,
    user_permissions_file,
    user_skills_dir,
)

# ── 产品固定文案与上限常量 ──────────────────────────────────────────────

GUIDE_PROMPT_ZH = "请给我讲讲这个技能怎么用最合适。"
GUIDE_PROMPT_EN = "Show me the best way to use this skill with a few examples."
DEFAULT_VERSION = "0.1.0"
MAX_FILE_SIZE = 500 * 1024


# ── 夹具 ────────────────────────────────────────────────────────────────


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把「家目录」指到 tmp，并清掉五个相关 env（每个用例从零开始）。

    清 env 是必须的：三个目录里有两个由 env 决定（`STARDUST_SKILLS_DIR`、
    `EXTRA_SKILLS_DIRS`），机器上真设过它们的话，用例会读到盘上真目录。
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for name in (
        "NODE_ENV",
        "STARDUST_SKILLS_DIR",
        "EXTRA_SKILLS_DIRS",
        "STARDUST_SKILL_PERMISSIONS_FILE",
        "OPENCODE_CONFIG_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
    skills_service.reset_service_for_tests()
    yield tmp_path
    skills_service.reset_service_for_tests()


def _write_skill(
    base: Path,
    dir_name: str,
    *,
    frontmatter: str = "",
    meta_yaml: str | None = None,
    extra_files: dict[str, bytes] | None = None,
) -> Path:
    """在 `base/<dir_name>/` 造一个技能包：`SKILL.md` ＋ 可选 `meta.yaml` ＋ 可选其它文件。"""
    skill_dir = base / dir_name
    skill_dir.mkdir(parents=True, exist_ok=True)
    body = f"---\n{frontmatter}\n---\n\n# {dir_name}\n" if frontmatter else "# no frontmatter\n"
    # ★ 一律 `write_bytes`（LF）：`write_text` 在 Windows 上写 CRLF，见
    # `test_read_skill_file_content_文本` 的说明。
    (skill_dir / "SKILL.md").write_bytes(body.encode("utf-8"))
    if meta_yaml is not None:
        (skill_dir / "meta.yaml").write_bytes(meta_yaml.encode("utf-8"))
    for name, payload in (extra_files or {}).items():
        target = skill_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    return skill_dir


# ════════════════════════════════════════════════════════════════════
# 1. 目录定位（`hub_root` / `user_skills_dir` / `installed_skills_dir` / `all_skills_dirs`）
# ════════════════════════════════════════════════════════════════════


def test_hub_root_恒为stardust(home: Path) -> None:
    """`hub_root()` **单根**：恒 `~/.stardust`（不再有 `NODE_ENV` 生产/开发支）。

    ★ 发布渠道变体（`-global-staging` 那一族）**不采用**：
    那是 Electron 发布渠道概念，本产品没有。
    """
    assert hub_root() == str(home / ".stardust")


def test_hub_root_NODE_ENV被忽略(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`NODE_ENV` 不再影响根：`production`／`development`／`test` 都回同一个 `~/.stardust`。"""
    for value in ("production", "development", "test"):
        monkeypatch.setenv("NODE_ENV", value)
        assert hub_root() == str(home / ".stardust")


def test_user_skills_dir_是StardustCanvas_skills(home: Path) -> None:
    """用户件目录固定为 `~/StardustCanvas/skills`（`STARDUST_ROOT_SEGMENTS`）。"""
    assert user_skills_dir() == str(home / "StardustCanvas" / "skills")


def test_installed_skills_dir_env_可覆盖(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`STARDUST_SKILLS_DIR` 有值就用它，否则 `hub_root()/skills`。"""
    assert installed_skills_dir() == str(home / ".stardust" / "skills")
    monkeypatch.setenv("STARDUST_SKILLS_DIR", str(home / "somewhere"))
    assert installed_skills_dir() == str(home / "somewhere")


def test_all_skills_dirs_次序_用户_安装_额外(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """次序＝`[user, installed, ...extras]`——**次序承重**：扫描是首见胜。"""
    extras = home / "cloud-drive" / "hooks"
    monkeypatch.setenv("EXTRA_SKILLS_DIRS", str(extras))
    assert all_skills_dirs() == [
        str(home / "StardustCanvas" / "skills"),
        str(home / ".stardust" / "skills"),
        str(extras),
    ]


def test_extra_skills_dirs_逗号分隔_波浪号展开_去重(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`EXTRA_SKILLS_DIRS`：逗号分隔、空段跳过、`~/` 展成家目录、去重。

    ★ 这条 env 支持「云盘/任意路径」。
    """
    monkeypatch.setenv(
        "EXTRA_SKILLS_DIRS",
        f"~/dav/技能包 , , {home / 'dav' / '技能包'},/abs/x",
    )
    dirs = all_skills_dirs()
    assert dirs[2:] == [str(home / "dav" / "技能包"), os.path.abspath("/abs/x")]


def test_extra_skills_dirs_未设_只有两处(home: Path) -> None:
    """没设 env ⇒ 只有用户件与安装位两处。"""
    assert len(all_skills_dirs()) == 2


def test_user_permissions_file_env_可覆盖(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`STARDUST_SKILL_PERMISSIONS_FILE` 有值就用它，否则 `hub_root()/skill-permissions.json`。"""
    assert user_permissions_file() == str(home / ".stardust" / "skill-permissions.json")
    monkeypatch.setenv("STARDUST_SKILL_PERMISSIONS_FILE", str(home / "perms.json"))
    assert user_permissions_file() == str(home / "perms.json")


# ════════════════════════════════════════════════════════════════════
# 2. 技能名（`is_valid_skill_name` / `SKILL_NAME_RE`）
# ════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "name",
    ["a", "A1", "my-hook", "my_hook", "a.b-c_9", "a" * 64],
)
def test_技能名_合法格(name: str) -> None:
    """`/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$/`——首字符必是字母数字，总长 1..64。"""
    assert is_valid_skill_name(name) is True


@pytest.mark.parametrize(
    "name",
    ["", "-a", ".a", "_a", "a" * 65, "a/b", "a\\b", "a b", "技能", "a\nb", "../x"],
)
def test_技能名_非法格(name: str) -> None:
    """★ **中文名直接非法**（正则只认 ASCII）——这是有意为之，不是漏写。"""
    assert is_valid_skill_name(name) is False


# ════════════════════════════════════════════════════════════════════
# 3. 权限模型（`matches_pattern` / `is_skill_enabled`）
# ════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("name", "pattern", "expected"),
    [
        ("a", "*", True),
        ("a", "a", True),
        ("a", "b", False),
        ("abc", "ab*", True),  # 尾星＝前缀匹配
        ("abc", "bc*", False),
        ("*", "*", True),
        ("ab*", "ab*", True),
    ],
)
def test_matches_pattern(name: str, pattern: str, expected: bool) -> None:
    """`*` 全通配；尾 `*` 前缀匹配；其余精确相等。"""
    assert matches_pattern(name, pattern) is expected


@pytest.mark.parametrize(
    ("permissions", "expected"),
    [
        ({}, False),  # 空表 ⇒ 关
        ({"*": "allow"}, True),
        ({"*": "deny"}, False),
        ({"ab": "allow"}, True),  # 精确键
        ({"ab": "deny"}, False),
        ({"ab*": "allow"}, True),
        ({"a*": "deny", "ab*": "allow"}, True),  # 最长模式胜
        ({"a*": "allow", "ab*": "deny"}, False),
        ({"ab": "deny", "ab*": "allow"}, False),  # 精确键优先于任何模式
        ({"ab": "allow", "a*": "deny"}, True),
        ({"b*": "allow"}, False),
        # ★ 反直觉格：`a` 是**模式**表里的一个**精确**键，它对 `ab` **不生效**
        # （`matches_pattern("ab", "a")` 走的是最后那句精确相等 ⇒ 假）。
        ({"a": "allow"}, False),
    ],
)
def test_is_skill_enabled_优先级(permissions: dict[str, str], expected: bool) -> None:
    """三段判：①名字**精确**在表里 ⇒ 只看它 ②最长匹配模式
    ③`*` 通配 ④都没有 ⇒ 关。被测名是 `ab`（所以 `{"a": ...}` 那条不生效）。"""
    assert is_skill_enabled("ab", permissions) is expected


@pytest.mark.parametrize(
    ("permissions", "expected"),
    [
        ({"a": "allow"}, True),
        ({"a": "deny"}, False),
        ({"a": "deny", "a*": "allow"}, False),  # 名字本身命中精确键 ⇒ 模式不参与
        ({"a": "allow", "a*": "deny"}, True),
        ({"a*": "allow"}, True),
    ],
)
def test_is_skill_enabled_精确键优先(
    permissions: dict[str, str], expected: bool
) -> None:
    """被测名是 `a`：`name in permissions` 那一支**短路**，后面的模式一律不看。"""
    assert is_skill_enabled("a", permissions) is expected


# ════════════════════════════════════════════════════════════════════
# 4. frontmatter / meta.yaml 解析
# ════════════════════════════════════════════════════════════════════


def test_parse_frontmatter_主字段() -> None:
    """`name` / `summary-en` / `summary-cn` / `creator` / `version` / `tags` 那一族
    （`_FRONTMATTER_STRING_MAP` / `_FRONTMATTER_LIST_MAP`）。"""
    meta = parse_frontmatter(
        "---\n"
        "name: my-skill\n"
        "summary-en: EN summary\n"
        "summary-cn: 中文摘要\n"
        "creator: 老张\n"
        "version: 2.3.4\n"
        "tags: [a, b]\n"
        "trigger-words: 起手 收尾\n"
        "---\n正文\n"
    )
    assert meta["name"] == "my-skill"
    assert meta["summary"] == "EN summary"
    assert meta["summaryZh"] == "中文摘要"
    assert meta["creator"] == "老张"
    assert meta["version"] == "2.3.4"
    assert meta["tags"] == ["a", "b"]
    # 字符串的列表字段按空白/逗号 split（`_coerce_list`）
    assert meta["triggerWords"] == ["起手", "收尾"]


def test_parse_frontmatter_没有头部_空表() -> None:
    """没有 `---` 头 ⇒ `{}`。"""
    assert parse_frontmatter("# 只有正文\n") == {}


def test_parse_frontmatter_坏YAML_走宽松回填() -> None:
    """`load_yaml` 抛 ⇒ `lenient_fallback` 按字段正则捞。"""
    meta = parse_frontmatter('---\nname: ok\n  坏缩进: [\n---\n')
    assert meta["name"] == "ok"


def test_parse_frontmatter_坏YAML_宽松回填_去引号() -> None:
    """宽松回填把成对引号剥掉。"""
    meta = parse_frontmatter('---\nname: "quoted"\n  ][\n---\n')
    assert meta["name"] == "quoted"


def test_parse_frontmatter_坏YAML_宽松回填只认9键() -> None:
    """★ `lenient_fallback` 自己的字段表（`_LENIENT_STRING_MAP`）**只有 9 键**
    ——**没有** `guide-prompt`／`guide-prompt-en`／
    `desc-en`／`desc-cn`。坏 YAML 里写了这四项也**捞不出来**。

    ⚠️ 坏 YAML 用的是 `  坏: [` 这一行（":" 之后跟值 ⇒ PyYAML 报
    `mapping values are not allowed here`）。**别拿 `  ][]` 那种缩进行当"坏 YAML"**：
    它在 YAML 里是**合法的多行纯量续行**，`tag-en: t` 会被折成 `"t ][]"`——那是
    合法 YAML 会得到的值，不是坏 YAML。
    """
    meta = parse_frontmatter(
        "---\nname: n\nguide-prompt: 捞我\ndesc-cn: 也捞我\n  坏: [\n---\n"
    )
    assert meta["name"] == "n"  # 9 键内的正常回填
    assert "guidePrompt" not in meta
    assert "descCn" not in meta


def test_parse_frontmatter_坏YAML_宽松回填9键逐格() -> None:
    """9 键逐格：能回填的恰好是 name／summary／summaryZh／creator／displayNameZh／
    version／hash／tagEn／tagCn（`_LENIENT_STRING_MAP`）——**一条不多一条不少**。"""
    meta = parse_frontmatter(
        "---\n"
        "name: n\nsummary-en: EN\nsummary-cn: 中\ncreator: 老张\n"
        "display-name-zh: 显示名\nversion: 1.2.3\nhash: h1\n"
        "tag-en: t\ntag-cn: 甲\n"
        "  坏: [\n"
        "---\n"
    )
    assert meta == {
        "name": "n",
        "summary": "EN",
        "summaryZh": "中",
        "creator": "老张",
        "displayNameZh": "显示名",
        "version": "1.2.3",
        "hash": "h1",
        "tagEn": "t",
        "tagCn": "甲",
    }


def test_parse_frontmatter_tag与completeTags_归并() -> None:
    """`reconcile_tag`：`complete-tags-*` 有值 ⇒ 单值取 `tag-*`，列表取 complete；
    只给 `tag-*` ⇒ 列表＝它自己。"""
    both = parse_frontmatter(
        "---\ntag-en: one\ntag-cn: 甲\ncomplete-tags-en: [one, two]\n"
        "complete-tags-cn: [甲, 乙]\n---\n"
    )
    assert (both["tagEn"], both["completeTagsEn"]) == ("one", ["one", "two"])
    assert (both["tagCn"], both["completeTagsCn"]) == ("甲", ["甲", "乙"])
    only = parse_frontmatter("---\ntag-en: solo\n---\n")
    assert (only["tagEn"], only["completeTagsEn"]) == ("solo", ["solo"])


def test_parse_frontmatter_empty_字符串不入表() -> None:
    """`_coerce_string` 抹空后为空回 `None` ⇒ **键不出现**（不是空串）。"""
    meta = parse_frontmatter("---\nname:   \nsummary-en: \"\"\n---\n")
    assert "name" not in meta
    assert "summary" not in meta


def test_parse_frontmatter_1_1的布尔词是字符串() -> None:
    """★ **YAML 规范分叉的一格**：目标语义按 **js-yaml**（YAML **1.2 core**
    schema）走，而 PyYAML 默认是 **1.1**——两份规范对同一段文本给**不同的值**。

    这一条钉的正是差集里最要命的一格：`on` / `off` / `yes` / `no` 在 1.2 core 里是
    **字符串**，在 1.1 里是**布尔**。`name: on` 若按 1.1 解，出网的名字会变成 `"true"`
    ——按 1.2 core 解则是 `"on"`。
    """
    meta = parse_frontmatter(
        "---\nname: on\nsummary-en: off\ncreator: yes\nversion: no\n---\n"
    )
    assert meta["name"] == "on"
    assert meta["summary"] == "off"
    assert meta["creator"] == "yes"
    assert meta["version"] == "no"


def test_parse_frontmatter_数字与日期_逐格() -> None:
    """同一份规范差的另外几格（都被这一层钉住）：

    | 文本 | YAML 1.1（PyYAML 默认） | js-yaml（DEFAULT_SCHEMA） |
    |---|---|---|
    | `08` | 字符串 | 十进制 `8` |
    | `12:30` | `750`（六十进制） | 字符串（js-yaml 不认六十进制） |
    | `2024-01-01` | `datetime.date` | **Date 对象**——两边都是日期 |

    ★ `hash: 2024-01-01` **键不出现**：日期对象不是字符串／数字／布尔，
    `_coerce_string` 回 `None`。
    """
    meta = parse_frontmatter(
        "---\nname: n\ncreator: 08\nguide-prompt: 12:30\nhash: 2024-01-01\n---\n"
    )
    assert meta["creator"] == "8"
    assert meta["guidePrompt"] == "12:30"
    assert "hash" not in meta  # 日期 ⇒ 不是 string/number/boolean ⇒ 丢键


def test_parse_meta_yaml_日期丢键() -> None:
    """★ 日期丢键的出网可见面：`meta.yaml` 的 `cover: 2024-01-01` 解出 Date ⇒
    字段映射只收字符串 ⇒ **`coverUrl` 键不出现**。"""
    meta = parse_meta_yaml("cover: 2024-01-01\n")
    assert "coverUrl" not in meta


def test_parse_frontmatter_带时间的日期也丢键() -> None:
    """同一个解析器管的另外两种日期形态：`2026-09-30T12:00:00Z` 与
    `2026-9-3 1:02:03` 在 js-yaml（DEFAULT_SCHEMA）里都是 `Date`。"""
    meta = parse_frontmatter(
        "---\nname: n\nhash: 2026-09-30T12:00:00Z\ncreator: 2026-9-3 1:02:03\n---\n"
    )
    assert "hash" not in meta
    assert "creator" not in meta


def test_parse_frontmatter_下划线数字是字符串() -> None:
    """★ js-yaml 的 int／float 正则**不收 `_`** ⇒ `1_000` / `1_000.5` / `1_0e5`
    都按**字符串**出（不是数字）。
    """
    meta = parse_frontmatter(
        "---\nname: n\nhash: 1_000\ncreator: 1_000.5\nversion: 1_0e5\n---\n"
    )
    assert meta["hash"] == "1_000"
    assert meta["creator"] == "1_000.5"
    assert meta["version"] == "1_0e5"


def test_parse_frontmatter_数字与布尔的字符串化照JS() -> None:
    """★ `_coerce_string`／`_coerce_list` 用的是 JS `String(v)` 的语义——
    `1.0` ⇒ `"1"`、`true` ⇒ `"true"`；Python `str()` 会给 `"1.0"`／`"True"`。

    这一格**出网可见**（`tags` 字段）。
    """
    meta = parse_frontmatter("---\nname: n\ntags: [1.0, true, 2.50]\ncreator: 1.0\n---\n")
    assert meta["tags"] == ["1", "true", "2.5"]
    assert meta["creator"] == "1"


# ── 日期进了 list 字段（`String(Date)`）──────────────────────────────
#
# `tags: [2024-01-01, x]` 的正确形状是 `String(Date)` 的长句；两个错版本
# 分别给 `['2024-01-01', 'x']`（走 `str(item)`，`4a1006ba`）与
# `['null', 'x']`（`_js_string` 无日期分派、落到末尾 `"null"`，`00a8d51d`）。
#
# ⚠️ 断言写成**规范固定段 + 形状**，不硬写时区：`GMT±HHmm` 与本机时区有关、
# 括号里那个时区名**规范明写 implementation-defined**——写死会在别的机器上假红。

_JS_DATE_STRING_RE = re.compile(
    r"^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) "
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) "
    r"\d{2} \d{4} \d{2}:\d{2}:\d{2} GMT[+-]\d{4} \([^()]*\)$"
)


def test_列表里的日期_出JS的Date长句() -> None:
    """`String(Date)` 是 `Date.prototype.toString()` 的长句
    （ECMA-262：`ToDateString` ＋ `" "` ＋ `ToTimeString`），**不是** `"null"`、
    也**不是** `"2024-01-01"`。

    为什么走得到这里：YAML 的 `2024-01-01` 被 js-yaml 解成 **`Date`**，
    而 `_coerce_list` 逐元素走 `String(v)` 语义——日期单独成值时走的是"丢键"主路
    （不是字符串／数字／布尔 ⇒ `_coerce_string` 回 `None`），只有**进列表**才落到这一格。

    输出形状示例（`2024-01-01`，UTC+8）：`Mon Jan 01 2024 08:00:00 GMT+0800 (中国标准时间)`。
    """
    meta = parse_frontmatter("---\nname: n\ntags: [2024-01-01, x]\n---\n")
    first = meta["tags"][0]
    assert meta["tags"][1] == "x"
    assert first not in {"null", "2024-01-01"}  # 两个错版本各钉一下
    assert _JS_DATE_STRING_RE.match(first), first
    # 逐段与"那个 UTC 瞬间的本机时间"对齐（不依赖硬写的时区）
    local = datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc).astimezone()
    assert first.startswith(
        f"{('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')[local.weekday()]} "
        f"{('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')[local.month - 1]} "
        f"{local.day:02d} {local.year:04d} "
        f"{local.hour:02d}:{local.minute:02d}:{local.second:02d} "
    )


def _expected_local_js_date_prefix(utc_moment: datetime.datetime) -> str:
    """`String(Date)` 长句的前半段（星期..秒），按**本机时区**算。

    Why：`toString()` 输出的是**本地时间**（ECMA-262 `ToTimeString`），
    而测试机的时区不固定（开发机 PST、CI 可能 UTC、用户机 UTC+8）。把
    `Jan 05` 这种本地读数写死＝拿"在哪台机器跑"当赌注（P-420）。
    以 UTC 瞬间为锚、逐段算本地表示，同一断言在任何时区都成立。
    """
    local = utc_moment.astimezone()
    return (
        f"{('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')[local.weekday()]} "
        f"{('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')[local.month - 1]} "
        f"{local.day:02d} {local.year:04d} "
        f"{local.hour:02d}:{local.minute:02d}:{local.second:02d} "
    )


def test_列表里的日期_带时区与补零() -> None:
    """同一解析器的另两个形态：

    - `2024-01-05` ⇒ 日**补零**（本机 PST 是 `Jan 04`、UTC+8 是 `Jan 05`——
      补零的是**本地日**，落在哪一天取决于跑测试的时区）；
    - `2024-9-3 1:02:03`（**无时区**的时间戳）⇒ 按 UTC 解（`delta` 为 null）。

    期望值一律按「UTC 瞬间 → 本机本地表示」逐段算，不写死时区（P-420）。
    """
    utc = datetime.timezone.utc
    padded = parse_frontmatter("---\nname: n\ntags: [2024-01-05]\n---\n")["tags"][0]
    assert _JS_DATE_STRING_RE.match(padded), padded
    # 该瞬间在现实时区里落 Jan 04/05 —— 都是个位数日，补零一定被走到
    assert padded.startswith(
        _expected_local_js_date_prefix(datetime.datetime(2024, 1, 5, tzinfo=utc))
    )
    naive = parse_frontmatter("---\nname: n\ntags: [2024-9-3 1:02:03]\n---\n")["tags"][
        0
    ]
    assert naive.startswith(
        _expected_local_js_date_prefix(datetime.datetime(2024, 9, 3, 1, 2, 3, tzinfo=utc))
    )


def test_日期的时区名那一段_登记为不逐字() -> None:
    """★ 括号里那段是**规范明写的 implementation-defined**：不同引擎取的名不同
    （ICU 长名 vs 系统时区名）。本机两边**恰好同**（都读系统中文 locale），
    但**跨机器会分叉**。这一条只钉"括号在、非空"，不钉内容。
    """
    text = _js_string(datetime.date(2024, 1, 1))
    assert text.endswith(")")
    assert "(" in text and text.index("(") > text.index("GMT")


def test_parse_meta_yaml_1_1的布尔词是字符串() -> None:
    """同一条分叉在 `meta.yaml` 那条路上也要钉（`parse_meta_yaml` 是另一个解析入口）。"""
    meta = parse_meta_yaml("display-name-zh: on\nversion: off\n")
    assert meta["displayNameZh"] == "on"
    assert meta["version"] == "off"


def test_parse_meta_yaml_字段映射() -> None:
    """`META_YAML_FIELD_MAP` 那条 kebab→camel 映射。"""
    meta = parse_meta_yaml(
        "display-name-zh: 我的技能\n"
        "version: 1.2.3\n"
        "tag-en: hooks\n"
        "tag-cn: 钩子\n"
        "summary-en: EN\n"
        "summary-cn: 中\n"
        "desc-en: DEN\n"
        "desc-cn: D中\n"
        "cover-object-key: k/1\n"
        "showcase-object-key: k/2\n"
        "source: market\n"
        "cover: https://example.com/a/1.png\n"
        "author-en: Ann\n"
        "author-cn: 安\n"
    )
    assert meta["displayNameZh"] == "我的技能"
    assert meta["version"] == "1.2.3"
    assert meta["tagEn"] == "hooks"
    assert meta["tagCn"] == "钩子"
    assert meta["summary"] == "EN"
    assert meta["summaryZh"] == "中"
    assert meta["descEn"] == "DEN"
    assert meta["descCn"] == "D中"
    assert meta["coverObjectKey"] == "k/1"
    assert meta["showcaseObjectKey"] == "k/2"
    assert meta["marketSource"] == "market"
    assert meta["coverUrl"] == "https://example.com/a/1.png"
    assert meta["authorEn"] == "Ann"
    assert meta["authorCn"] == "安"


def test_parse_meta_yaml_空串不入表() -> None:
    """只收**非空字符串**。"""
    assert parse_meta_yaml("display-name-zh: \"\"\n") == {}


def test_parse_meta_yaml_坏YAML_走宽松回填() -> None:
    """`load_yaml` 抛 ⇒ `recover_meta_yaml_fields`（`META_YAML_FIELD_MAP` 那 17 个 kebab 键
    ＋ 四个 detail 键）。"""
    meta = parse_meta_yaml("display-name-zh: 捞回来的\n  坏: [\n")
    assert meta["displayNameZh"] == "捞回来的"


def test_parse_meta_yaml_空内容_空表() -> None:
    assert parse_meta_yaml("") == {}


def test_detail归一_showcase白名单() -> None:
    """`normalize_skill_detail_metadata`：`showcase` 只留**通过白名单**的 URL，并去重
    （`is_skill_showcase_url`：https、无用户名/密码/端口、主机属 OSS 投稿主机且路径合
    `creator-plan` 形态）。"""
    kept = (
        "https://skill-assets.oss-cn-hangzhou.aliyuncs.com"
        "/creator-plan/1/demo/showcase-1.mp4"
    )
    other = "https://evil.example.com/x.png"
    meta = parse_frontmatter(
        f"---\nname: s\nshowcase: [{kept}, {other}, {kept}]\n---\n"
    )
    assert meta["showcase"] == [kept]


def test_detail归一_structuredInfo_双语() -> None:
    """`structuredInfo` 逐 locale 铺开成 `{summary, best_for, how_to_use, outputs}`。"""
    meta = parse_meta_yaml(
        "structured-info:\n"
        "  zh-CN:\n"
        "    summary: 中文一句\n"
        "    best_for: [甲, 乙]\n"
        "    how_to_use: 这么用\n"
        "    outputs: 文本\n"
        "  en-US:\n"
        "    summary: EN one\n"
    )
    info = meta["structuredInfo"]
    assert info["zh-CN"] == {
        "summary": "中文一句",
        "best_for": ["甲", "乙"],
        "how_to_use": "这么用",
        "outputs": "文本",
    }
    assert info["en-US"] == {
        "summary": "EN one",
        "best_for": [],
        "how_to_use": "",
        "outputs": "",
    }


def test_detail归一_contentLocale_按前缀判() -> None:
    """`normalize_skill_content_locale`：`en` 开头 ⇒ `en-US`，其余一律 `zh-CN`。"""
    assert parse_meta_yaml("content-locale: en-GB\n")["contentLocale"] == "en-US"
    assert parse_meta_yaml("content-locale: fr\n")["contentLocale"] == "zh-CN"


def test_detail归一_structuredInfo_回填summary() -> None:
    """`apply_detail_metadata`：有 `structuredInfo` 时 `summary` / `summaryZh` 被它**覆盖**
    ——以详情的双语为准，不以后台那对旧字段为准。"""
    meta = parse_meta_yaml(
        "summary-en: 旧的 EN\nsummary-cn: 旧的 中\n"
        "structured-info:\n  en-US:\n    summary: 新的 EN\n  zh-CN:\n    summary: 新的 中\n"
    )
    assert meta["summary"] == "新的 EN"
    assert meta["summaryZh"] == "新的 中"


# ════════════════════════════════════════════════════════════════════
# 5. 文件树与文件内容（`build_file_tree` / `read_skill_file_content`）
# ════════════════════════════════════════════════════════════════════


def test_build_file_tree_形状_目录在前_各自名字序(tmp_path: Path) -> None:
    """目录在前、各自按名字序（`localeCompare` 由码点序近似）；
    目录节点 `{name, path, isDirectory, children}`、文件节点 `{name, path, isDirectory, size}`。"""
    root = tmp_path / "skill"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "inner.md").write_text("x", encoding="utf-8")
    (root / "b.txt").write_bytes(b"12345")
    (root / "a.md").write_text("a", encoding="utf-8")
    tree = build_file_tree(str(root), str(root))
    assert [node["name"] for node in tree] == ["sub", "a.md", "b.txt"]
    assert list(tree[0].keys()) == ["name", "path", "isDirectory", "children"]
    assert tree[0]["isDirectory"] is True
    assert Path(tree[0]["path"]) == Path("sub")
    assert [node["name"] for node in tree[0]["children"]] == ["inner.md"]
    assert list(tree[1].keys()) == ["name", "path", "isDirectory", "size"]
    assert tree[1]["isDirectory"] is False
    assert tree[2]["size"] == 5


def test_build_file_tree_隐藏项不收(tmp_path: Path) -> None:
    """前导点 ＋ `__pycache__` / `node_modules` / `.git` 一律不收。"""
    root = tmp_path / "skill"
    root.mkdir()
    for name in ("__pycache__", "node_modules", ".git", ".hidden"):
        (root / name).mkdir()
    (root / ".env").write_text("x", encoding="utf-8")
    (root / "keep.md").write_text("x", encoding="utf-8")
    tree = build_file_tree(str(root), str(root))
    assert [node["name"] for node in tree] == ["keep.md"]


def test_read_skill_file_content_文本(tmp_path: Path) -> None:
    """`{content, mimeType}`——文本按 utf-8 解。

    ★ 用 `write_bytes` 落 **LF**：utf-8 读取**不做换行翻译**，
    `write_text` 在 Windows 上写的是 CRLF，会让这条用例测到另一种输入。
    """
    (tmp_path / "a.md").write_bytes(b"# title\n")
    assert read_skill_file_content(str(tmp_path), "a.md") == {
        "content": "# title\n",
        "mimeType": "text/markdown",
    }


def test_read_skill_file_content_CRLF原样出(tmp_path: Path) -> None:
    """CRLF 文件**原样**出（不翻译成 LF）。"""
    (tmp_path / "a.txt").write_bytes(b"one\r\ntwo\r\n")
    assert read_skill_file_content(str(tmp_path), "a.txt")["content"] == "one\r\ntwo\r\n"


@pytest.mark.parametrize(
    ("name", "mime"),
    [
        ("a.md", "text/markdown"),
        ("a.yaml", "text/yaml"),
        ("a.yml", "text/yaml"),
        ("a.json", "application/json"),
        ("a.py", "text/x-python"),
        ("a.sh", "text/x-shellscript"),
        ("a.txt", "text/plain"),
        ("a.unknown", "text/plain"),  # 表外一律 text/plain
    ],
)
def test_read_skill_file_content_mime表(tmp_path: Path, name: str, mime: str) -> None:
    """扩展名 → MIME（小写化后查 `MIME_TYPES`）。"""
    (tmp_path / name).write_text("x", encoding="utf-8")
    assert read_skill_file_content(str(tmp_path), name)["mimeType"] == mime


def test_read_skill_file_content_图片走base64(tmp_path: Path) -> None:
    """`image/*` ⇒ 内容按 base64 出。"""
    raw = bytes(range(64))
    (tmp_path / "a.png").write_bytes(raw)
    body = read_skill_file_content(str(tmp_path), "a.png")
    assert body["mimeType"] == "image/png"
    import base64

    assert body["content"] == base64.b64encode(raw).decode("ascii")


def test_read_skill_file_content_超500KB_tooLarge(tmp_path: Path) -> None:
    """`> 500 * 1024` ⇒ `{content:"", mimeType:"text/plain", tooLarge:true}`——**先于**
    MIME 判定，所以超限图片也走这一格。"""
    (tmp_path / "big.png").write_bytes(b"\0" * (MAX_FILE_SIZE + 1))
    assert read_skill_file_content(str(tmp_path), "big.png") == {
        "content": "",
        "mimeType": "text/plain",
        "tooLarge": True,
    }


def test_read_skill_file_content_正好500KB_不超(tmp_path: Path) -> None:
    """判据是**严格大于**（`>`）——正好 500KB 照读。"""
    (tmp_path / "edge.txt").write_text("x" * MAX_FILE_SIZE, encoding="utf-8")
    body = read_skill_file_content(str(tmp_path), "edge.txt")
    assert "tooLarge" not in body
    assert len(body["content"]) == MAX_FILE_SIZE


def test_read_skill_file_content_文件不在_404(tmp_path: Path) -> None:
    """`realpath(strict=True)` 抛 ⇒ `文件 "..." 不存在`。"""
    with pytest.raises(SkillFileNotFoundError) as caught:
        read_skill_file_content(str(tmp_path), "ghost.md")
    assert str(caught.value) == '文件 "ghost.md" 不存在'


def test_read_skill_file_content_目录_404(tmp_path: Path) -> None:
    """指到目录 ⇒ 同一句 `文件 "..." 不存在`。"""
    (tmp_path / "sub").mkdir()
    with pytest.raises(SkillFileNotFoundError) as caught:
        read_skill_file_content(str(tmp_path), "sub")
    assert str(caught.value) == '文件 "sub" 不存在'


@pytest.mark.parametrize("relative", ["../outside.md", "sub/../../outside.md"])
def test_read_skill_file_content_越界_400(tmp_path: Path, relative: str) -> None:
    """realpath 后不在 base 之下 ⇒ `Path traversal is not allowed`。

    ★ 次序**不可重排**：realpath 先抛（不存在 ⇒ 404），越界判定在它之后——
    所以越界目标**必须真实存在**才走得到 400 这一格。
    """
    outside = tmp_path / "outside.md"
    outside.write_text("secret", encoding="utf-8")
    base = tmp_path / "skill"
    base.mkdir()
    with pytest.raises(SkillPathTraversalError) as caught:
        read_skill_file_content(str(base), relative)
    assert str(caught.value) == "Path traversal is not allowed"


def test_read_skill_file_content_越界但目标不存在_404不是400(tmp_path: Path) -> None:
    """★ 反直觉格：越界目标**不存在** ⇒ realpath 先抛 ⇒ **404**，不是 400
    （`read_skill_file_content` 里 realpath 在越界判定之前）。"""
    base = tmp_path / "skill"
    base.mkdir()
    with pytest.raises(SkillFileNotFoundError):
        read_skill_file_content(str(base), "../nope.md")


# ════════════════════════════════════════════════════════════════════
# 6. 服务件：扫描与权限文件
# ════════════════════════════════════════════════════════════════════


def _permissions_file(tmp_path: Path) -> str:
    """把权限文件钉进 `tmp_path`——**不钉就读真的用户级文件**。

    Why 必须钉：`Skills(permissions_file=None)` 会落到
    `user_permissions_file()` ⇒ `hub_root()/skill-permissions.json`，那是
    **仓外**的 `~/.stardust/skill-permissions.json`，用户真在应用里点过
    「允许」它就带内容——用例会被盘上的旧状态带红。钉进 tmp 之后，
    这类用例的读数只由用例自己写的东西决定。
    """
    return str(tmp_path / "skill-permissions.json")


def _service(tmp_path: Path) -> Skills:
    return Skills(
        skills_dirs=[str(tmp_path / "scan")],
        permissions_file=_permissions_file(tmp_path),
    )


def test_service_扫描_首见胜_source按目录判(tmp_path: Path) -> None:
    """同名两处 ⇒ 先出现的那个留下（`seen` 首次写入）。"""
    first = tmp_path / "scan"
    second = tmp_path / "scan2"
    _write_skill(first, "dup", frontmatter="name: dup\nsummary-en: 先\n")
    _write_skill(second, "dup", frontmatter="name: dup\nsummary-en: 后\n")
    service = Skills(
        skills_dirs=[str(first), str(second)],
        permissions_file=_permissions_file(tmp_path),
    )
    rows = service.list_skills()
    assert len(rows) == 1
    assert rows[0]["summary"] == "先"


def test_service_扫描_source按目录判user(home: Path, tmp_path: Path) -> None:
    """`source` 按目录判：等于 `user_skills_dir()` 记 `user`，其余一律 `installed`
    ——**额外目录也算 installed**（只比用户目录那一个等号）。"""
    user_dir = Path(user_skills_dir())
    _write_skill(user_dir, "u", frontmatter="name: u\n")
    extra = tmp_path / "cloud"
    _write_skill(extra, "e", frontmatter="name: e\n")
    service = Skills(skills_dirs=[str(user_dir), str(extra)])
    rows = {row["name"]: row for row in service.list_skills()}
    assert rows["u"]["source"] == "user"
    assert rows["e"]["source"] == "installed"


def test_service_扫描_目录名与frontmatter名不一致_以frontmatter为准(tmp_path: Path) -> None:
    """`name` 取 `meta.name`，缺失时退回目录名（`entryName`）。"""
    _write_skill(tmp_path / "scan", "dir-name", frontmatter="name: real-name\n")
    rows = _service(tmp_path).list_skills()
    assert [row["name"] for row in rows] == ["real-name"]


def test_service_扫描_无SKILL_md_不收(tmp_path: Path) -> None:
    """目录里没有可读的 `SKILL.md` ⇒ 跳过（`read_skill_entry` 回 `None`）。"""
    root = tmp_path / "scan"
    (root / "not-a-skill").mkdir(parents=True)
    (root / "a-file.txt").write_text("x", encoding="utf-8")
    assert _service(tmp_path).list_skills() == []


def test_service_扫描_目录不存在_空表(tmp_path: Path) -> None:
    """目录不存在 ⇒ 空表不抛（`os.scandir` 的 `OSError` 被吞掉回空）。"""
    assert (
        Skills(
            skills_dirs=[str(tmp_path / "ghost")],
            permissions_file=_permissions_file(tmp_path),
        ).list_skills()
        == []
    )


def test_service_扫描_meta_yaml_覆盖frontmatter(tmp_path: Path) -> None:
    """frontmatter 与 meta.yaml 合并——**meta.yaml 后写、压过 frontmatter**。"""
    _write_skill(
        tmp_path / "scan",
        "s",
        frontmatter="name: s\nsummary-en: 旧的\ncreator: 老张\n",
        meta_yaml="summary-en: 新的\n",
    )
    row = _service(tmp_path).list_skills()[0]
    assert row["summary"] == "新的"
    assert row["creator"] == "老张"  # frontmatter 独有的键留着（合并不是替换）


def test_service_版本_缺省_0_1_0(tmp_path: Path) -> None:
    """`meta.yaml` 的 `version` 为空 ⇒ 用 `DEFAULT_SKILL_PACKAGE_VERSION`（`0.1.0`）。"""
    _write_skill(tmp_path / "scan", "s", frontmatter="name: s\n")
    assert _service(tmp_path).list_skills()[0]["version"] == DEFAULT_VERSION


def test_service_updatedAt_是SKILL_md的毫秒数(tmp_path: Path) -> None:
    """`updatedAt` ＝ `SKILL.md` 的修改时间毫秒数。"""
    skill_dir = _write_skill(tmp_path / "scan", "s", frontmatter="name: s\n")
    row = _service(tmp_path).list_skills()[0]
    assert row["updatedAt"] == pytest.approx(
        (skill_dir / "SKILL.md").stat().st_mtime_ns / 1_000_000
    )


def test_service_权限文件_读盘_非法JSON当没有(home: Path, tmp_path: Path) -> None:
    """权限文件：读不到 / 不是对象 ⇒ `{}`。"""
    target = Path(user_permissions_file())
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("not json", encoding="utf-8")
    assert Skills(skills_dirs=[str(tmp_path / "scan")]).get_user_overrides() == {}
    target.write_text(json.dumps(["a"]), encoding="utf-8")
    assert Skills(skills_dirs=[str(tmp_path / "scan")]).get_user_overrides() == {}


def test_service_默认allow_列表enabled为真(tmp_path: Path) -> None:
    """★ P-308：`base.json` 缺失、无 override ⇒ 页面 `enabled` 为真。

    空表若按 `is_skill_enabled` 末段判会回 `false`，而 agent 侧派生根照样全加载
    ——页面与真实加载面相反。**默认 allow** 让两面一致。
    """
    _write_skill(tmp_path / "scan", "s", frontmatter="name: s\n")
    rows = _service(tmp_path).list_skills()
    assert [(row["name"], row["enabled"]) for row in rows] == [("s", True)]


def test_service_权限文件_读盘_决定enabled(home: Path, tmp_path: Path) -> None:
    """合并表＝base 叠上 user override（后者压前者），`enabled` 由它算。"""
    _write_skill(tmp_path / "scan", "s", frontmatter="name: s\n")
    target = Path(user_permissions_file())
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"s": "allow"}), encoding="utf-8")
    assert Skills(skills_dirs=[str(tmp_path / "scan")]).list_skills()[0]["enabled"] is True


def test_service_base权限_缺失时默认allow(tmp_path: Path) -> None:
    """★ **P-308**：`base.json` 缺失 ⇒ **默认 allow**。

    空表若按 `is_skill_enabled` 判会回 `false` ⇒ 全新安装页面全「已停用」，
    但 agent 侧派生根从不读权限、照样全加载。现口径是「默认给 allow，想关也很快」：
    base 缺失/空时给 `{"*": "allow"}`，用户 override 仍可显式 `deny`。

    ★ 本仓库**不自建 base.json**——默认值是代码里的
    `DEFAULT_BASE_SKILL_PERMISSIONS`，不是随包文件。

    ★ 第二格断的是 **base ＋ user 两半的合并结果**：base 那半靠"本仓库没有 base.json"，
    user 那半靠**权限文件钉在 tmp**（`_permissions_file`）——不钉就去读仓外那份真
    用户文件，用户允许/拒绝过任何技能这一格就红。
    """
    service = Skills(
        skills_dirs=[str(tmp_path / "scan")],
        permissions_file=_permissions_file(tmp_path),
    )
    assert service.read_base_permissions() == {"*": "allow"}
    assert service.read_permissions() == {"*": "allow"}
    # 默认 allow 的**唯一判据**：`is_skill_enabled`。
    assert is_skill_enabled("any-skill", service.read_permissions()) is True


def test_service_base权限_非空表照表用(tmp_path: Path) -> None:
    """P-308：只有 base **缺失/空**才给默认 allow；非空表照表用（显式 deny 不被覆盖）。

    这条同时钉住「默认值只放在权限表这一层」：用户写下的 `{"*": "deny"}` /
    `{"s": "deny"}` 仍按 `is_skill_enabled` 三段判生效。
    """
    base_config = tmp_path / "base.json"
    base_config.write_text(
        json.dumps(
            {
                "agent": {
                    "media-agent": {
                        "permission": {"skill": {"*": "deny", "allowed": "allow"}}
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    service = Skills(
        skills_dirs=[str(tmp_path / "scan")],
        permissions_file=_permissions_file(tmp_path),
        base_config_path=str(base_config),
    )
    assert service.read_base_permissions() == {"*": "deny", "allowed": "allow"}
    assert is_skill_enabled("allowed", service.read_permissions()) is True
    assert is_skill_enabled("other", service.read_permissions()) is False


def test_service_base权限_空skill表也默认allow(tmp_path: Path) -> None:
    """P-308：`base.json` 存在但 `permission.skill` 是空表 ⇒ 同一句默认 allow。

    Why 断这一格：空表与缺文件在 `is_skill_enabled` 眼里同样是"没有信息"；
    产品口径是"没有任何显式限制就给"，不是"文件存在就按空表拒绝"。
    """
    base_config = tmp_path / "base.json"
    base_config.write_text(
        json.dumps({"agent": {"media-agent": {"permission": {"skill": {}}}}}),
        encoding="utf-8",
    )
    service = Skills(
        skills_dirs=[str(tmp_path / "scan")],
        permissions_file=_permissions_file(tmp_path),
        base_config_path=str(base_config),
    )
    assert service.read_base_permissions() == {"*": "allow"}


def test_service_persist_原子写_两空格缩进_尾换行_字节级(tmp_path: Path) -> None:
    """两空格缩进的 JSON ＋ 尾换行，落 `STARDUST_SKILL_PERMISSIONS_FILE`。

    ★ 断言的是**字节**：写文件不做换行翻译，Python 文本模式在
    Windows 上会把 `\\n` 写成 `\\r\\n`——要比的是盘上那串字节。
    """
    target = tmp_path / "perms.json"
    service = Skills(
        skills_dirs=[str(tmp_path / "scan")], permissions_file=str(target)
    )
    service.set_user_overrides({"a": "allow"})
    service.persist_overrides()
    assert target.read_bytes() == b'{\n  "a": "allow"\n}\n'
    assert not list(tmp_path.glob("perms.json.tmp*"))  # 临时件已改名，无残留


def test_service_persist_非ASCII原字符落盘(tmp_path: Path) -> None:
    """非 ASCII 字符按原样落盘（不转 `\\uXXXX`）⇒ `ensure_ascii=False`。"""
    target = tmp_path / "perms.json"
    service = Skills(
        skills_dirs=[str(tmp_path / "scan")], permissions_file=str(target)
    )
    service.set_user_overrides({"老张": "allow"})
    service.persist_overrides()
    assert target.read_bytes() == '{\n  "老张": "allow"\n}\n'.encode("utf-8")


def test_service_默认目录_走env(tmp_path: Path) -> None:
    """不给 `skills_dirs` ⇒ 走 `all_skills_dirs()`（env 驱动）——生产形态。

    `permissions_file` 仍钉进 tmp：本格断的是**目录**，没有理由顺手把仓外的
    那份用户权限文件读进来（构造器一读就是一次真盘 I/O）。
    """
    service = Skills(permissions_file=_permissions_file(tmp_path))
    assert service.skills_dirs == all_skills_dirs()


def test_service_refresh_重读目录快照并回新清单(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ P-16：`skills_dirs` 是**构造期快照**——env 改了指到
    新目录，不刷新永远看不见（云盘换路径就是这一格）。

    `refresh()` 的契约：丢掉目录快照、按 env 现状重取、重新扫描并回新清单。
    """
    first = tmp_path / "scan-a"
    _write_skill(first, "a", frontmatter="name: a\n")
    monkeypatch.setenv("EXTRA_SKILLS_DIRS", str(first))
    service = Skills(permissions_file=_permissions_file(tmp_path))
    assert [row["name"] for row in service.list_skills()] == ["a"]

    late = tmp_path / "scan-b"
    _write_skill(late, "b", frontmatter="name: b\n")
    monkeypatch.setenv("EXTRA_SKILLS_DIRS", str(late))

    # 刷新前：仍是构造期快照，看不到 env 的现状。
    assert [row["name"] for row in service.list_skills()] == ["a"]
    # 刷新后：env 现状生效，并回新清单。
    assert [row["name"] for row in service.refresh()] == ["b"]
    assert service.skills_dirs == all_skills_dirs()


# ════════════════════════════════════════════════════════════════════
# 派生根发布：目录换名的瞬时占用重试（与 P-167 文件替换同族）
# ════════════════════════════════════════════════════════════════════


def _path_under(path: os.PathLike[str] | str, root: Path) -> bool:
    """`path` 是否落在 `root` 之下（fake `os.replace` 用它缩小作用面）。

    Why 要缩：`skills_service.os` 就是全局 `os` 模块，patch 的是**所有**调用方；
    只对「本用例 tmp 下的路径」动手、其余原样委托，红/绿才不取决于无关路径。
    """
    candidate = os.path.normcase(os.path.abspath(os.fspath(path)))
    root_text = os.path.normcase(os.path.abspath(str(root)))
    try:
        return os.path.commonpath([candidate, root_text]) == root_text
    except ValueError:  # Windows 不同盘符
        return False


def _materialize_service(tmp_path: Path) -> Skills:
    """最小技能集（tmp 下）＋ 权限与 base 配置都钉进 tmp 的服务件。"""
    return Skills(
        skills_dirs=[str(tmp_path / "scan")],
        permissions_file=str(tmp_path / "skill-permissions.json"),
        base_config_path=str(tmp_path / "missing-base.json"),
    )


def test_materialize_目录换名瞬时占用_重试后发布成功(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """首发布撞上瞬时占用（WinError 5 → `PermissionError(EACCES)`）×2，第三次放行。

    根因（回归红分诊片 G）：`_publish_resolved_skills` 的目录换名走裸
    `os.replace`，pytest 进程下一次瞬时句柄占用就让 `GET /api/skills/paths`
    500；P-167 早已为文件替换接上 `rename_with_retry`，目录发布必须同规格。
    """
    monkeypatch.delenv("STARDUST_DATA_DIR", raising=False)
    # 退避归零：本格断「重试后放行」，不断退避时长（时长由 durable_write 用例钉）。
    monkeypatch.setattr(durable_write, "FILE_OPERATION_RETRY_DELAYS_MS", (0, 0, 0, 0))

    skill_dir = _write_skill(
        tmp_path / "scan",
        "demo",
        frontmatter="name: demo\n",
        meta_yaml="version: 2.0.0\n",
    )
    original_skill_md = (skill_dir / "SKILL.md").read_bytes()

    real_replace = os.replace
    calls = {"count": 0}

    def fake_replace(
        source: os.PathLike[str] | str, destination: os.PathLike[str] | str
    ) -> None:
        if not (_path_under(source, tmp_path) or _path_under(destination, tmp_path)):
            real_replace(source, destination)
            return
        calls["count"] += 1
        if calls["count"] <= 2:
            raise PermissionError(
                errno.EACCES, "fake: transient sharing violation", str(destination)
            )
        real_replace(source, destination)

    monkeypatch.setattr(skills_service.os, "replace", fake_replace)

    published = Path(_materialize_service(tmp_path).materialize_resolved_skills_dir())

    assert published.is_dir()
    assert (published / "demo" / "SKILL.md").read_bytes() == original_skill_md
    assert (published / "demo" / "meta.yaml").read_bytes() == b"version: 2.0.0\n"
    assert list(published.parent.glob(".staging-*")) == []
    assert calls["count"] == 3  # 前两次拒绝 ＋ 第三次放行


def test_materialize_目录换名持续占用_抛错且不留半成品(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """换名恒被占用 ⇒ 有界重试走完后抛 `SkillMaterializeError`，staging 清干净、
    不留下任何版本目录（不静默交出半成品）。"""
    monkeypatch.delenv("STARDUST_DATA_DIR", raising=False)
    monkeypatch.setattr(durable_write, "FILE_OPERATION_RETRY_DELAYS_MS", (0, 0, 0, 0))

    _write_skill(tmp_path / "scan", "demo", frontmatter="name: demo\n")

    real_replace = os.replace
    calls = {"count": 0}

    def fake_replace(
        source: os.PathLike[str] | str, destination: os.PathLike[str] | str
    ) -> None:
        if not (_path_under(source, tmp_path) or _path_under(destination, tmp_path)):
            real_replace(source, destination)
            return
        calls["count"] += 1
        raise PermissionError(
            errno.EACCES, "fake: persistent sharing violation", str(destination)
        )

    monkeypatch.setattr(skills_service.os, "replace", fake_replace)

    with pytest.raises(SkillMaterializeError):
        _materialize_service(tmp_path).materialize_resolved_skills_dir()

    base = Path(resolved_skills_base_dir())
    assert base.is_dir()
    assert list(base.glob(".staging-*")) == []
    assert [path for path in base.iterdir() if path.name.startswith("skills-")] == []
    assert calls["count"] == 5  # 首试 ＋ 四档退避各一次
