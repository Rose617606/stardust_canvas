# -*- coding: utf-8 -*-
"""图层拆分「图层数」：**前后端值域与选项必须同源**（P-372 契约哨兵）。

## 为什么要有这一条

图层拆分的 `layers` 有三份"界"：

- 前端 `web/src/edit/mediaEditOps.ts` 的 `LAYER_DECOMPOSE_LAYERS_MIN` /
  `LAYER_DECOMPOSE_LAYERS_MAX` / `LAYER_DECOMPOSE_LAYERS_DEFAULT` /
  `LAYER_DECOMPOSE_LAYERS_OPTIONS` —— 对话框只给 2/3/4/5 四档，构建层按 MIN/MAX 挡越界；
- 后端 `src/server/routers/media_edit.py` 的 `LAYER_DECOMPOSE_LAYERS_MIN: Final` /
  `LAYER_DECOMPOSE_LAYERS_MAX: Final` —— `_extract_layer_decompose_request` 按它拒收；
- 工作流文件 `comfyui-workflows/qwen_image_layered.json` 的节点 `118.layers` 现值
  ——"不给图层数"时模型实际收到的值。

三份各写各的：任一侧单独改界（比如前端放到 20480、后端还停在 16384），
**不会让任何一侧的单元测试变红**——前端测自己的界、后端测自己的界。而前端选项若
有一个后端不收，用户在 UI 里选得出来、提交只会换回 400。⇒ 本条把三份变成机器闸。

## 判据（写清"怎么红"）

1. **逐值对账**：前端 MIN/MAX 与后端 MIN/MAX 相等；DEFAULT 在选项里、落在后端域内；
   选项严格递增、全部落在域内；
2. **选项可用**：每个前端 option 调真校验器 `_extract_layer_decompose_request`
   都被接受，且 `body["layers"]` 逐值相等；
3. **越界被拒**：MIN−1／MAX+1／非整数（1.5、"3"）都被拒且判词含 `layers`；
4. **默认是工作流现值**：DEFAULT 等于工作流文件节点 `118.layers`（UI 声称
   "默认＝工作流现值"就必须是真的；不给图层数时作业参数不写该键，落到的就是它）；
5. **失锚必红**：任一侧常量缺失／改形状 ⇒ 解析器报问题；对账函数遇到不等值 ⇒ 报问题
   （本文件内有合成源码/合成数据的自检用例，不依赖外部改动）。

## 复用说明

现有契约件里没有可直接复用的**整数常量**通用解析助手：同族件里的解析助手均为
模块私有且各自只服务本文件；`test_canvas_wire_contract.py` 的只解析字符串常量。同族同形制的是
`test_layer_decompose_largest_size_domain.py`（锚定正则＋动态行号＋失锚即红），
本文件按同形制实现，只解析本族的四个常量与选项表，未复制该文件的任何代码。

## 边界

- 只读源码文本＋导入真后端模块；不启动 app、不发请求（那是 `tests/server` 与 seam 的活）；
- 前端选项表只认 `{ value: <整数>, label: "<非空>" }` 这一种对象形状；形状一变 ⇒ 红。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple

from server.routers import media_edit

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_OPS = REPO_ROOT / "web/src/edit/mediaEditOps.ts"
BACKEND_ROUTER = REPO_ROOT / "src/server/routers/media_edit.py"
WORKFLOW_FILE = REPO_ROOT / "comfyui-workflows/qwen_image_layered.json"

MIN_NAME = "LAYER_DECOMPOSE_LAYERS_MIN"
MAX_NAME = "LAYER_DECOMPOSE_LAYERS_MAX"
DEFAULT_NAME = "LAYER_DECOMPOSE_LAYERS_DEFAULT"
OPTIONS_NAME = "LAYER_DECOMPOSE_LAYERS_OPTIONS"
_REQUIRED_FRONTEND_NAMES = (MIN_NAME, MAX_NAME, DEFAULT_NAME)
_REQUIRED_BACKEND_NAMES = (MIN_NAME, MAX_NAME)

WORKFLOW_LAYERS_NODE_ID = "118"
WORKFLOW_LAYERS_INPUT_NAME = "layers"

# 锚定正则只咬"声明语句本体"：注释与散文里的 2–16384 这类数字不许被当成声明读到。
# 行尾锚堵住"同名常量在别处被再次赋值"的静默分叉（同 largest_size 那份的 Why）。
_FRONTEND_DECL = re.compile(
    rf"^export\s+const\s+({MIN_NAME}|{MAX_NAME}|{DEFAULT_NAME})\s*=\s*(\d+);[ \t\r]*$",
    re.MULTILINE,
)
_BACKEND_DECL = re.compile(
    rf"^({MIN_NAME}|{MAX_NAME})\s*:\s*Final\s*=\s*(\d+)[ \t\r]*$",
    re.MULTILINE,
)
_FRONTEND_OPTIONS = re.compile(
    rf"export const {OPTIONS_NAME}[^=]*=\s*\[(?P<body>.*?)\]\s*;\s*$",
    re.DOTALL | re.MULTILINE,
)
# 一个选项对象必须**完整**（value 整数＋非空 label 字符串）；不完整就不计数 ⇒ 失锚红。
_OPTION_ENTRY = re.compile(r'\{\s*value:\s*(\d+)\s*,\s*label:\s*"[^"]+"\s*\}')


class _Decl(NamedTuple):
    """一条声明：值 ＋ 声明所在行号（读源码时动态算出）。"""

    value: int
    line: int


def _line_of(source: str, offset: int) -> int:
    # Why 动态数换行而不是写死行号：被读文件上面加一行，下面的行号全漂。
    return source.count("\n", 0, offset) + 1


def _scan_decls(
    pattern: re.Pattern[str], source: str, side: str, required: tuple[str, ...]
) -> tuple[dict[str, _Decl], list[str]]:
    """按锚定正则提取边界常量；形状不对（0 个或多个同名声明）回问题清单。"""
    decls: dict[str, _Decl] = {}
    problems: list[str] = []
    for match in pattern.finditer(source):
        name, raw_value = match.group(1), int(match.group(2))
        if name in decls:
            problems.append(
                f"{side} 的 {name} 命中多次（首次第 {decls[name].line} 行，"
                f"又一次第 {_line_of(source, match.start())} 行）——同一侧一份界出现两处，"
                "先合并再对账"
            )
            continue
        decls[name] = _Decl(value=raw_value, line=_line_of(source, match.start()))
    for name in required:
        if name not in decls:
            problems.append(f"{side} 的 {name}：形状对不上锚定正则，解析不到")
    return decls, problems


def _scan_options(source: str, side: str) -> tuple[list[int], list[str]]:
    """提取前端选项表的值序列；解析不到/对象不完整回问题清单。"""
    match = _FRONTEND_OPTIONS.search(source)
    if match is None:
        return [], [f"{side} 的 {OPTIONS_NAME}：形状对不上锚定正则，解析不到"]
    body = match.group("body")
    values = [int(value) for value in _OPTION_ENTRY.findall(body)]
    problems: list[str] = []
    if not values:
        problems.append(f"{side} 的 {OPTIONS_NAME}：表里没有任何 {{ value, label }} 条目")
    # 每个 `{` 都该被完整对象的正则吃掉；数量对不上 ⇒ 有对象形状变了，别静默少算。
    if body.count("{") != len(values):
        problems.append(
            f"{side} 的 {OPTIONS_NAME}：有 {body.count('{')} 个对象，只解析出 "
            f"{len(values)} 个完整 {{ value: <整数>, label: \"…\" }} 条目——选项对象形状变了"
        )
    return values, problems


def _domain_problems(
    frontend: dict[str, _Decl],
    backend: dict[str, _Decl],
    options: list[int],
) -> list[str]:
    """两侧值域＋选项的一致性判据（纯函数；合成数据自检也走它）。"""
    problems: list[str] = []
    for name in _REQUIRED_BACKEND_NAMES:
        if name not in frontend or name not in backend:
            continue  # 缺项已由 _scan_decls 记问题，这里不重复。
        if frontend[name].value != backend[name].value:
            problems.append(
                f"{name}：前端 {frontend[name].value}"
                f"（{FRONTEND_OPS.name}:{frontend[name].line}）"
                f" ≠ 后端 {backend[name].value}"
                f"（{BACKEND_ROUTER.name}:{backend[name].line}）"
            )
    if DEFAULT_NAME in frontend:
        default = frontend[DEFAULT_NAME].value
        if default not in options:
            problems.append(
                f"{DEFAULT_NAME}={default} 不在 {OPTIONS_NAME} 的选项里——对话框缺省值选不了"
            )
        if MIN_NAME in frontend and default < frontend[MIN_NAME].value:
            problems.append(f"{DEFAULT_NAME}={default} 小于 {MIN_NAME}")
        if MAX_NAME in frontend and default > frontend[MAX_NAME].value:
            problems.append(f"{DEFAULT_NAME}={default} 大于 {MAX_NAME}")
    if options:
        if options != sorted(set(options)):
            problems.append(f"{OPTIONS_NAME} 必须严格递增且不重复：{options}")
        if MIN_NAME in frontend and min(options) < frontend[MIN_NAME].value:
            problems.append(
                f"{OPTIONS_NAME} 有选项 {min(options)} 小于前端 {MIN_NAME}="
                f"{frontend[MIN_NAME].value}"
            )
        if MAX_NAME in frontend and max(options) > frontend[MAX_NAME].value:
            problems.append(
                f"{OPTIONS_NAME} 有选项 {max(options)} 大于前端 {MAX_NAME}="
                f"{frontend[MAX_NAME].value}"
            )
    return problems


def _frontend_source() -> str:
    return FRONTEND_OPS.read_text(encoding="utf-8")


def _backend_source() -> str:
    return BACKEND_ROUTER.read_text(encoding="utf-8")


def _frontend_domain() -> tuple[dict[str, _Decl], list[int]]:
    decls, problems = _scan_decls(
        _FRONTEND_DECL, _frontend_source(), f"前端 {FRONTEND_OPS.name}", _REQUIRED_FRONTEND_NAMES
    )
    options, option_problems = _scan_options(_frontend_source(), f"前端 {FRONTEND_OPS.name}")
    assert not problems + option_problems, (
        "前端图层数常量/选项表失锚——先修解析或常量形状，不许静默跳过：\n  "
        + "\n  ".join(problems + option_problems)
    )
    return decls, options


def _backend_domain() -> dict[str, _Decl]:
    decls, problems = _scan_decls(
        _BACKEND_DECL, _backend_source(), f"后端 {BACKEND_ROUTER.name}", _REQUIRED_BACKEND_NAMES
    )
    assert not problems, (
        "后端图层数常量失锚——先修解析或常量形状，不许静默跳过：\n  " + "\n  ".join(problems)
    )
    return decls


def _workflow_layers_default() -> int:
    document = json.loads(WORKFLOW_FILE.read_text(encoding="utf-8"))
    node = document.get(WORKFLOW_LAYERS_NODE_ID)
    assert isinstance(node, dict), f"工作流文件缺节点 {WORKFLOW_LAYERS_NODE_ID}"
    inputs = node.get("inputs")
    assert isinstance(inputs, dict), f"工作流节点 {WORKFLOW_LAYERS_NODE_ID} 缺 inputs"
    value = inputs.get(WORKFLOW_LAYERS_INPUT_NAME)
    assert isinstance(value, int) and not isinstance(value, bool), (
        f"工作流节点 {WORKFLOW_LAYERS_NODE_ID}.{WORKFLOW_LAYERS_INPUT_NAME} 不是整数：{value!r}"
    )
    return value


ValidateLayerDecomposeRequest = Callable[
    [Mapping[str, Any]], tuple[dict[str, Any] | None, str | None]
]


def _validator() -> ValidateLayerDecomposeRequest:
    """真后端校验器（不是文本重写）：选项能否被接受以它为准。"""
    function = getattr(media_edit, "_extract_layer_decompose_request", None)
    assert function is not None, "后端缺 _extract_layer_decompose_request——契约锚点断了"
    return function


# ── 主判据 ──────────────────────────────────────────────────────────────


def test_图层数值域与选项前后端同源() -> None:
    frontend, options = _frontend_domain()
    backend = _backend_domain()

    problems = _domain_problems(frontend, backend, options)
    assert not problems, (
        "图层数的值域/选项前后端各存一份，任一侧单独改界另一侧不会自己红——现在对不上：\n  "
        + "\n  ".join(problems)
    )

    # 文本解析到的值必须与**导入的真常量**一致（防同名旧声明残留把对账锚到假值上）。
    assert media_edit.LAYER_DECOMPOSE_LAYERS_MIN == backend[MIN_NAME].value
    assert media_edit.LAYER_DECOMPOSE_LAYERS_MAX == backend[MAX_NAME].value


def test_前端默认图层数是工作流文件现值() -> None:
    """UI 声称"默认 2＝工作流现值" ⇒ 面板默认与工作流文件 118.layers 必须同值。

    Why 钉这一格：不给 `layers` 时服务层不写作业参数（见 `layer_decompose`），
    模型实际收到的就是工作流文件现值；默认档若漂了，界面显示 2、模型跑 3。
    """
    frontend, _ = _frontend_domain()
    assert frontend[DEFAULT_NAME].value == _workflow_layers_default(), (
        f"前端默认 {frontend[DEFAULT_NAME].value} ≠ 工作流 "
        f"{WORKFLOW_LAYERS_NODE_ID}.{WORKFLOW_LAYERS_INPUT_NAME}={_workflow_layers_default()}"
    )


def test_每个前端图层数选项都能被后端接受() -> None:
    _, options = _frontend_domain()
    validate = _validator()
    for value in options:
        body, message = validate({"image_path": "media/photo.png", "prompt": "拆人物和背景", "layers": value})
        assert message is None and body is not None, (
            f"前端可选的 layers={value} 被后端拒了（{message}）——UI 能选、请求 400"
        )
        assert body["layers"] == value


def test_不带图层数_校验体里是None_交给工作流现值() -> None:
    """反向：不给 ⇒ `body["layers"] is None`（服务层据此不写作业参数）。"""
    validate = _validator()
    body, message = validate({"image_path": "media/photo.png", "prompt": "拆人物和背景"})
    assert message is None and body is not None
    assert body["layers"] is None


def test_边界外一档与非整数都被拒() -> None:
    validate = _validator()
    frontend, _ = _frontend_domain()
    too_low = frontend[MIN_NAME].value - 1
    too_high = frontend[MAX_NAME].value + 1
    for bad in (too_low, too_high, 1.5, "3", True):
        body, message = validate({"image_path": "media/photo.png", "prompt": "拆人物和背景", "layers": bad})
        assert body is None, f"坏值 {bad!r} 竟然被接受了"
        assert message is not None and "layers" in message, f"坏值 {bad!r} 的判词不含 layers：{message!r}"


def test_整数值浮点按值语义接受并归一成整数() -> None:
    """`4.0` 在按值判整的判据里算整数；放行之外还须归一成 int（否则服务层静默丢掉）。"""
    validate = _validator()
    body, message = validate({"image_path": "media/photo.png", "prompt": "拆人物和背景", "layers": 4.0})
    assert message is None and body is not None
    assert body["layers"] == 4
    assert isinstance(body["layers"], int) and not isinstance(body["layers"], bool)


# ── 失锚自检（合成数据，不依赖外部改动）────────────────────────────────


def test_解析器_缺常量或改形状必须报问题() -> None:
    _, missing = _scan_decls(
        _FRONTEND_DECL, "export const LAYER_DECOMPOSE_LAYERS_MIN = 2;\n", "前端", _REQUIRED_FRONTEND_NAMES
    )
    assert any(MAX_NAME in problem for problem in missing)
    assert any(DEFAULT_NAME in problem for problem in missing)

    _, typed = _scan_decls(
        _BACKEND_DECL, "LAYER_DECOMPOSE_LAYERS_MIN: int = 2\n", "后端", _REQUIRED_BACKEND_NAMES
    )
    assert typed, "后端常量带类型注解（形状变了）时必须报失锚"


def test_选项表_形状变化必须报问题() -> None:
    values, problems = _scan_options(
        f'export const {OPTIONS_NAME}: readonly X[] = [\n'
        '  { value: 2, label: "2 层" },\n'
        '  { value: 3 },\n'
        "];\n",
        "前端",
    )
    assert values == [2]
    assert any("形状变了" in problem for problem in problems)


def test_对账函数_任一侧改界必须报问题() -> None:
    frontend = {
        MIN_NAME: _Decl(2, 1),
        MAX_NAME: _Decl(20480, 2),  # 一侧偷偷放宽
        DEFAULT_NAME: _Decl(2, 3),
    }
    backend = {MIN_NAME: _Decl(2, 10), MAX_NAME: _Decl(16384, 11)}
    problems = _domain_problems(frontend, backend, [2, 3, 4, 5])
    assert any(MAX_NAME in problem for problem in problems)
