r"""W605（字符串里的非法转义序列）的机械闸——`ruff --select W605` 的**仓内**替身。

## 为什么需要它

不含 `r` 前缀的字符串里写一处非法转义（`\s`、`\.`、`\/` 这种），CPython 今天只是**放行＋警告**：

```
SyntaxWarning: "\s" is an invalid escape sequence. Such sequences will not work in the future.
```

但这句话是**留了期限的**——它自己就写着 "will not work in the future"：反斜杠后跟已定义转义
之外的字符，按 CPython 的规划迟早变 `SyntaxError`。到那天，今天能 import 的模块会**整片
import 不进来**（`tests/` 里则是"收集失败"，比 `src/` 还吵）。

而且它极度不显眼：不是 `NameError`、不是类型错，只是 warnings summary 里多一行——评审时没
人会为一行 docstring 停下来。**人眼守不住，全树遍历守得住。**

典型形态：docstring 里直接写 JS 正则（`/^\s+$/`、`replace(/^\./, "")`）或 Windows 路径
（`C:\`）——这类文本自带反斜杠，而 Python 字符串也有一张转义表。

## 闸的口径（判什么红、判什么不红）

**判据不是一份自写的转义规则表，而是 CPython 自己的判决**：把每个源文件 `compile()` 一遍，
捕获它发出的、消息里含 `invalid escape sequence` 的 `SyntaxWarning`。

Why 借 CPython 的判决而不是自写规则：W605 这一族**没有第二种权威**——`ruff` 的 W605 用的也是
这条警告。自写规则表（哪些算合法转义、反斜杠连写怎么算、`\x`/`\u` 是警告还是硬错）
等于把"闸对不对"变成"我对不对"，而且是**会过期**的对：CPython 加一种新转义，闸就开始误报。

**一律判红**：出现 ≥1 条该警告即红。**没有白名单**——这是"未来会变 SyntaxError"的坑，不是
风格问题；当前为零（见下），新出现的一律该修，不该记账。

一处**已知的粒度**（不影响判据，只影响失败信息有多细）：CPython 对**一个字符串 token** 至多
发**一条**警告，报在该串里第一处非法转义所在的**行**。边界两格：同一 token、同一行写两个不同
的非法转义 → 1 条；同一 token、跨两行各写一个 → 1 条。所以：

- **判据完整**——"警告数 = 0" ⟺ "没有任何字符串含非法转义"（有一条就够判红了）；
- **失败信息可能列不全**——报出来的坐标是"这个串里第一处"，不是该串全部。真红了就把那一段
  打开整段看，别只改报出来那一处。

## 范围（★ 遍历根 = **全树**）

- **扫**：仓库根目录下**一切** `*.py`——**含测试目录与临时工作区**。
  覆盖源码、测试、临时工作区、内部工具等子树；文件数随增删变化。
- **不扫**：`.venv/`、`__pycache__/`、`node_modules/`、`.pytest_cache/`、`.codegraph/`、`.git/`。
  这些目录里没有本仓写的源码（虚拟环境里那几千个第三方文件不是我们的账）。
- **Why 全树、不只 `src/`**：W605 是"未来会变 SyntaxError"的坑，**它对测试文件一视同仁**。
  只按源码目录计数会漏掉测试与临时工作区里的同类问题：同一个"有几处"，
  口径不同结论就不同（同仓注解闸 `tests/test_annotation_names_resolve.py` 的根固定为
  `_SRC_DIRECTORY`，它报的数只覆盖 `src/`）。
  ⇒ **报数必须带遍历根**，否则同一问题会得到两个数（问"几处"要先问"按什么范围数的"）。

## 遗留的边界（写在明处，不是漏了）

- 本闸只管**字符串字面量**。注释（`#` 后面）里写 `\s` 不归它管——注释不参与转义，也不会变
  `SyntaxError`。例：`src/canvas/text_asset_file.py` 的 `_JS_WHITESPACE_RE` 注释里写着 `\s` 与 `\x85`，
  **那是对的**（本闸对它一声不响，正是这条边界的活证据）。
- 本闸不查可执行语义、不查 import 能不能成功（那是 `test_annotation_names_resolve.py` 的活）。
- 临时工作区在多会话之间共用：那边新落的临时脚本若含非法转义，**本闸会红**。这是"遍历根 = 全树"
  的应有之义（W605 不因为是临时脚本就不炸），修法一样是加 `r` 或写双反斜杠。

## 当前状态

**非法转义为零**——改法只有两种：加 `r` 前缀，或写双反斜杠。
所以这条闸是**净新增防线**，没有"先记账后修"的过渡期。

想看全量遍历细节（遍历根、扫了几个文件、命中有哪些），直接跑本文件：
`./.venv/Scripts/python.exe tests/test_no_invalid_escape_sequences.py`
"""

import functools
import os
import pathlib
import sys
import tokenize
import warnings
from dataclasses import dataclass

_ROOT = pathlib.Path(__file__).resolve().parents[1]

# 遍历时跳过的目录**名**（不是路径片段）。这些目录里没有本仓写的源码。
_EXCLUDED_DIRECTORY_NAMES = frozenset(
    {".venv", "__pycache__", "node_modules", ".pytest_cache", ".codegraph", ".git"}
)

# CPython 那句警告里的稳定片段。整句在 3.12–3.14 长这样：
# `"\s" is an invalid escape sequence. Such sequences will not work in the future.
#  Did you mean "\\s"? A raw string is also an option.`
# 取中间这段：前面那段会随非法转义本身变、后面那段是版本间改过措辞的"劝告"。
_INVALID_ESCAPE_SEQUENCE_MARKER = "invalid escape sequence"

# 「扫到了东西」的下限，不是目标值。全树文件数远高于它，这里取一个明显更低的值：
# **它防的是遍历逻辑坏掉（或遍历根被悄悄收窄回 `src/`）之后主闸空转、一条都没扫
# 却全绿**——不是用来钉住文件数的。正常增删文件不该因为这个常数而红。
_MINIMUM_EXPECTED_FILE_COUNT = 250

# 自检探针用 `chr(92)` 拼反斜杠：本闸扫全树、**当然也扫它自己**，用字面反斜杠写探针就成了
# "闸自己踩 W605"的悖论（本文件的模块 docstring 因此写成 raw 字符串，也是同一个道理）。
_BACKSLASH = chr(92)


@dataclass(frozen=True)
class _EscapeSurvey:
    """一趟遍历的全部结果。三个桶分开存，是为了能分别定「判不判红」。"""

    file_count: int
    invalid_escape_sequences: tuple[str, ...]
    uncompilable_files: tuple[str, ...]


def _iter_source_files() -> tuple[pathlib.Path, ...]:
    """全树下一切 `*.py`，按路径排序。

    Why 用 `os.walk` 原地剪枝、而不是 `rglob` 事后过滤：`.venv/` 底下有几千个第三方文件，
    `rglob` 得先把它们全走一遍再丢掉；`os.walk` 能在下钻前就把那几个目录名从 `subdirectories`
    里删掉（改 `subdirectories[:]` 才是"剪枝"，重新赋值只是改了个局部名字）。
    """
    found: list[pathlib.Path] = []
    for directory, subdirectories, filenames in os.walk(_ROOT):
        subdirectories[:] = [
            name for name in subdirectories if name not in _EXCLUDED_DIRECTORY_NAMES
        ]
        for filename in filenames:
            if filename.endswith(".py"):
                found.append(pathlib.Path(directory) / filename)
    return tuple(sorted(found))


def _read_source(path: pathlib.Path) -> str:
    """按 CPython 自己的源文件解码规则读（UTF-8 BOM、`# -*- coding: … -*-` 都认）。

    Why 不直接 `read_text(encoding="utf-8")`：带 UTF-8 BOM 的文件那样读会把 BOM 留成
    U+FEFF 字符，`compile()` 当场判 `SyntaxError: invalid non-printable character U+FEFF`
    ——那是**读法的错**、不是文件的错（解释器 import 它时是好的）。本仓
    `tests/canvas/test_asset_center_suggestion_units.py` 就是带 BOM 的，不加处理会踩这一格。
    """
    with tokenize.open(path) as handle:
        return handle.read()


def _collect_invalid_escape_sequences(label: str, source: str) -> tuple[str, ...]:
    """把一段源码 `compile()` 一遍，捞出它发的非法转义警告，格式化成 `标签:行: 消息`。

    Why 用 `simplefilter("always")`：默认过滤器对"同一处"只发一次，而 `compile()` 的警告
    按（文件名，消息）去重过一个 registry——**闸安静下来**和**这段真没问题**在输出上分不出来，
    必须让每一趟都老实报。

    Why `label` 是调用方给的（而不是 `str(path)`）：它同时充当 `compile()` 的 filename 与
    失败信息里的前缀，给相对路径就能直接照着跳到文件，给探针名就是自检。
    """
    reported: list[str] = []
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        compile(source, label, "exec")
    for warning in captured:
        if (
            issubclass(warning.category, SyntaxWarning)
            and _INVALID_ESCAPE_SEQUENCE_MARKER in str(warning.message)
        ):
            reported.append(f"{label}:{warning.lineno}: {warning.message}")
    return tuple(reported)


@functools.lru_cache(maxsize=1)
def _survey_invalid_escape_sequences() -> _EscapeSurvey:
    """扫一遍全树。缓存一次：本进程里源码不会变，重复遍历只是白花时间。"""
    invalid: list[str] = []
    uncompilable: list[str] = []
    source_files = _iter_source_files()

    for path in source_files:
        label = path.relative_to(_ROOT).as_posix()
        try:
            source = _read_source(path)
            invalid.extend(_collect_invalid_escape_sequences(label, source))
        except SyntaxError as error:
            # 编译不过 = 本闸的盲区（这段里有没有非法转义，本轮看不见），另走一档报出来。
            uncompilable.append(f"{label}:{error.lineno}: SyntaxError: {error.msg}")
        except (OSError, UnicodeDecodeError, ValueError) as error:
            uncompilable.append(f"{label}: {type(error).__name__}: {error}")

    return _EscapeSurvey(
        file_count=len(source_files),
        invalid_escape_sequences=tuple(sorted(invalid)),
        uncompilable_files=tuple(sorted(uncompilable)),
    )


def test_全树没有非法转义序列():
    r"""主闸：仓库根目录下**一切** `*.py`（含测试目录、临时工作区）不许有 W605。

    改法只有两种，两种都要**零行为变化**（字符串求值出来的内容一个字节都不变）：

    - 给那个字符串加 `r` 前缀（**当且仅当**它里面没有别的合法转义时才等价）；
    - 或把那处反斜杠写成 `\\`（双反斜杠）——合法转义，值仍是"反斜杠＋那个字符"。

    两法的取舍看那一串里有没有合法转义：有（`\n`、`\x85`、`\\` 之类），**只能**用双反斜杠，
    否则加 `r` 会把这些转义一并改成字面量，**值就变了**（那就不是零行为了）。

    **别去 suppress 警告**——压掉等于把"将来会炸"藏起来。
    """
    survey = _survey_invalid_escape_sequences()
    assert survey.invalid_escape_sequences == (), (
        "这些字符串里有非法转义序列——今天只是 SyntaxWarning，将来会变 SyntaxError，"
        "届时整个模块 import 不进来。改法：加 `r` 前缀，或把反斜杠写成双反斜杠（两者都零行为变化）；"
        f"别 suppress：{list(survey.invalid_escape_sequences)}"
    )


def test_全树源码都编译得起来():
    """编译不了的文件 = **本闸的盲区**（它里面有没有非法转义，本闸看不见）。

    判据：闸自己的覆盖面破了，必须报出来而不是静默跳过。**这一条判的不是 W605**，是
    "闸还能不能看见"。
    """
    survey = _survey_invalid_escape_sequences()
    assert survey.uncompilable_files == (), (
        f"这些文件编译不过，本闸看不见它们里面有没有非法转义：{list(survey.uncompilable_files)}"
    )


def test_闸确实扫到了源码():
    """防「闸空转」：遍历逻辑坏掉、或遍历根被悄悄收窄回 `src/`，主闸会**假绿**。

    这是本条闸自己最可能的坏法——**它没查到东西的样子，和它没发现问题时无法区分**。
    """
    survey = _survey_invalid_escape_sequences()
    assert survey.file_count >= _MINIMUM_EXPECTED_FILE_COUNT, (
        f"只扫到 {survey.file_count} 个源文件（下限 {_MINIMUM_EXPECTED_FILE_COUNT}）"
        "——遍历逻辑坏了吗？扫描根被收窄回 `src/` 了吗？"
    )


def test_闸认得出好坏_探针四格():
    r"""**覆盖格**（不是判别格）：正反探针，钉住"这条闸还认得出非法转义"。

    Why 值得单独钉一条：本闸的判据**借的是 CPython 那句警告的措辞**。哪天它改了措辞、或
    运行环境的 warning 过滤器变了，**主闸会静默退化成一条永远绿的空闸**——而"永远绿"正是
    它最像"没问题"的坏法。这组探针是它的体温计：

    - 正面探针红不了 ⇒ 闸瞎了（**必须有人被叫醒**）；
    - 反面探针红起来 ⇒ 闸开始误报（本项目对"天天误报的闸"有判词：很快会被人加白名单绕过，
      等于没有）。
    """
    # 正面：docstring 里一个 `\s`——最常见的形状。必须报。
    assert _collect_invalid_escape_sequences("（正面探针）", f'"""{_BACKSLASH}s"""') != ()
    # 反面 ①：合法转义 `\n` 不算非法。
    assert _collect_invalid_escape_sequences("（反面探针·合法转义）", f'"""{_BACKSLASH}n"""') == ()
    # 反面 ②：raw 串里的 `\s` 是**两个普通字符**，不参与转义。
    assert _collect_invalid_escape_sequences("（反面探针·raw）", f'r"""{_BACKSLASH}s"""') == ()
    # 反面 ③：这一格钉的是**双反斜杠改法**——字符串值仍是 `\s`，但不再非法。
    assert (
        _collect_invalid_escape_sequences("（反面探针·双反斜杠）", f'"""{_BACKSLASH}{_BACKSLASH}s"""')
        == ()
    )


def test_闸的粒度是每串至多一条_判据不受影响():
    """**覆盖格**：把"CPython 一个字符串 token 至多报一条"这个已知粒度钉成断言。

    Why 要钉：判据是"警告数为 0"，粒度**不影响**它（≥1 条就已经红了）；但失败信息只列得出
    该串第一处非法转义。不把这条形状写死，早晚有人拿"警告条数"去当"非法转义个数"用，
    于是"改完还剩两条"这类说法会飘。边界两格：同行两个不同非法转义 → 1 条；跨两行各一个 → 1 条。
    """
    same_line_two_escapes = f'"""{_BACKSLASH}s 与 {_BACKSLASH}. 同行"""'
    assert len(_collect_invalid_escape_sequences("（粒度探针·同行两处）", same_line_two_escapes)) == 1
    two_lines_one_each = f'"""第一行 {_BACKSLASH}s\n第二行 {_BACKSLASH}."""'
    assert len(_collect_invalid_escape_sequences("（粒度探针·跨行两处）", two_lines_one_each)) == 1


def _print_summary() -> None:
    survey = _survey_invalid_escape_sequences()
    print(f"扫描根        : {_ROOT}")
    print(f"扫到源文件    : {survey.file_count}")
    print(f"编译不过(盲区): {len(survey.uncompilable_files)}")
    for description in survey.uncompilable_files:
        print(f"    {description}")
    print(f"非法转义(红)  : {len(survey.invalid_escape_sequences)}")
    for description in survey.invalid_escape_sequences:
        print(f"    {description}")


if __name__ == "__main__":
    _print_summary()
    sys.exit(0)
