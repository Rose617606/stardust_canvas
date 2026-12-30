r"""工作流库 —— 生成层第一段的第二件：**把工作流读进来、确认能发、把参数填进去**。

## 分工：这一层不管网络

`comfyui_client.py` 管"跟 ComfyUI 说话"（发活/轮询/取货/传图/叫停）；本模块管它**上游**
那三件纯本地的事：① 从盘上读出工作流文件 ② 确认它是**能直接发的那种格式**
③ 把调用方给的参数填到该填的格子里。**一个网络请求都不发**（不发请求，也不监听端口）。

★ 第 ④ 件：**列出盘上有哪几条**（`list_workflows`）——画布上那个"开一个生成任务"的
菜单要它：卡片上那个 `model_id` 得从一堆工作流里挑，而在这之前没有任何一条口答得上来
"盘上有什么"。

## 契约要点

- **契约类型**：`Workflow` / `ParamSpec` / `WorkflowManifest` / `WorkflowLibraryError` /
  `WorkflowLibrary` 的名字与字段由本模块定义，调用方按这些名字读写。
- **目录约定**：`<id>.json` 必需 ＋ `<id>.manifest.json` 可选；货单的形状见
  `WorkflowManifest`。
- **目录四级兜底**：构造参数 → env `COMFYUI_WORKFLOW_DIR` → env `STARDUST_DATA_DIR`
  （派生 `<STARDUST_DATA_DIR>/comfyui-workflows`）→ 默认 `comfyui-workflows`。
  数据根搬走后流程库必须跟着走（见 `_resolve_workflow_dir`）。
- **界面格式必须拦**（云端直接 500）：顶层带 `nodes` / `links` 数组的体一律拒收，
  只收提交格式（见 `_require_submission_format`）。
- **参数注入**：货单驱动 → 键约定兜底 → 找不到落点就抛，**不许静默丢弃**
  （见 `WorkflowLibrary.inject`）。
- **一个逻辑参数可以有多处同写**：`ParamSpec.spots` 声明全部落点，注入时一次写全；
  只改一份会造成两处不一致。
- **越界红线**：云端未必报错、可能悄悄改尺寸出片——边界必须在本地先拦
  （见 `_require_within_bounds`）。
- **有声明才校验、没声明不发明边界**。
- **注入不改动原对象**（返回新对象）。
- **列清单**：至少 工作流 id ＋ 显示名；不做搜索/分组/缩略图/排序**参数**。

## 本模块**不做**什么

不做格式转换（**转换在备货环节**，在官方编辑器里点导出）、不做工作流编辑、
不解析界面格式（**只拦不转**）、不碰队列管理、不留"以后可能需要"的钩子。
"""

from __future__ import annotations

import copy
import json
import logging
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, NoReturn

# 显示名那格的判据要它：货单给了个**看不见的名字**（空串 / 全空白）时按"没给"处理。
# Why 用 JS 的 `trim` 而不是 Python 的 `strip()`：两者认的空白字符**不是同一套**
# （`trim` 认 U+FEFF、不认 U+001C-001F 与 U+0085），差一格就是"货单说什么算什么"
# 这件事在两处各判各的。本仓另有一条机械闸扫 `src/` 里的裸 `.strip()`
# （`tests/canvas/test_bare_strip_call_sites.py`）。
from canvas.value_semantics import trim_text
from canvas.param_schema import (
    CONTROL_ENUM,
    CONTROL_NUMBER,
    CONTROL_SEED,
    PARAM_SCHEMA_VERSION,
    ParamSchema,
    ParamSchemaError,
    build_param_schema_view,
    parse_decimal_integer_text,
    parse_param_schema_block,
    validate_param_schema_group,
)

logger = logging.getLogger(__name__)


# ── 目录（三级兜底：参数 → env → 默认）──────────────────────────────────

# 默认目录名与 env 名都是**本模块定的**。
DEFAULT_WORKFLOW_DIR_NAME: Final = "comfyui-workflows"
WORKFLOW_DIR_ENV_VAR: Final = "COMFYUI_WORKFLOW_DIR"
# 数据根 env（与 `comfyui_backend/constants.py`、`canvas/asset_center/paths.py`
# 的同值常量同一枚）。P-198：流程库没配 `COMFYUI_WORKFLOW_DIR` 时跟随它，
# 否则隔离栈/桌面壳把数据根搬走、流程库还读进程 CWD，就会串到共享库。
STARDUST_DATA_DIR_ENV_VAR: Final = "STARDUST_DATA_DIR"

# ── 每条工作流的两个文件名 ────────────────────────────────────────────

WORKFLOW_FILE_SUFFIX: Final = ".json"
MANIFEST_FILE_SUFFIX: Final = ".manifest.json"

# ── 提交格式的形状（节点 id 直挂顶层、每节点带 class_type/inputs）────────

NODE_KEY_CLASS_TYPE: Final = "class_type"
NODE_KEY_INPUTS: Final = "inputs"

# 界面格式的判据：顶层带 `nodes` / `links` **数组**。
#
# Why 认这两个键就够：界面格式（浏览器里存的 / 官方给的那份）顶层必有它们，而提交格式的
# 顶层**只有**节点（键是服务端给的节点 id）。**两个都要查**——只带一个也是界面格式。
UI_FORMAT_MARKER_KEYS: Final = ("nodes", "links")

SUBMISSION_FORMAT_SHAPE_HINT: Final = '顶层形如 {"<节点id>": {"class_type": ..., "inputs": {...}}}'

# ── 货单的键 ──────────────────────────────────────────────────────────

MANIFEST_KEY_TITLE: Final = "title"
MANIFEST_KEY_MEDIA_TYPE: Final = "media_type"
MANIFEST_KEY_PARAMS: Final = "params"
# P-53：**收下也不生效**的参数（名字 → 用户可读原因），与 `params` 不相交。
MANIFEST_KEY_IGNORED_PARAMS: Final = "ignored_params"
# P-361：未显式给种子时，本次提交由引擎换一枚随机种子。
# Why 放在货单（不是按工作流 id 写死）："这条工作流要不要每次换种子"是**这条工作流的
# 产品语义**，写进它自己的货单，别的生成工作流不会被顺带改掉（炸半径＝零）。
MANIFEST_KEY_RANDOMIZE_SEED: Final = "randomize_seed"
# P-461-B：参数的**产品层 schema** 是版本化契约。顶层声明版本，
# 参数条目里的 `schema` 块才允许出现；只收 int 1（其他值加载期拒收）。
MANIFEST_KEY_PARAM_SCHEMA_VERSION: Final = "param_schema_version"
# B4b-1：**主落点缺失时的回退映射**（参数名 → 旧落点声明）。
# 只兼容旧用户改过的工作流文件（新 manifest 指向 `raw.value`，旧文件里只有
# `pos.text`）；不是第二条主声明，注入时先按 `params` 解析，主落点不存在才按它。
MANIFEST_KEY_FALLBACK_PARAMS: Final = "legacy_params"
MANIFEST_KEYS: Final = (
    MANIFEST_KEY_TITLE,
    MANIFEST_KEY_MEDIA_TYPE,
    MANIFEST_KEY_PARAMS,
    MANIFEST_KEY_IGNORED_PARAMS,
    MANIFEST_KEY_RANDOMIZE_SEED,
    MANIFEST_KEY_PARAM_SCHEMA_VERSION,
    MANIFEST_KEY_FALLBACK_PARAMS,
)

#: 种子参数的两个常见名字：`KSampler.seed` 与 `RandomNoise.noise_seed`。
#: `randomize_seed` 为真时，货单**恰好**声明其中一个——两个都声明＝"换哪一个"没有答案。
RANDOMIZABLE_SEED_PARAM_NAMES: Final = ("seed", "noise_seed")

#: 随机种子的上界（不含）。ComfyUI 的种子是 INT64，但前端 / agent 会把值当 JS number
#: 回显与比较；超过 2^53 的整数在 JS 里静默丢精度——日志、回执与工作流里那一格可能
#: 对不上，反而毁掉"出片可归因"。窄在 JS 安全整数里，代价只是少一半取值。
RANDOM_SEED_UPPER_BOUND: Final = 2**53

#: 工作流文件里的种子值等于它 ⇒ 视为"未指定"（每次提交换一枚）。
#: 0 与官方 ComfyUI 模板的 `KSampler [0, "randomize", ...]` 同一约定；用户把种子
#: **持久改成别的值**（编辑器／`edit_comfyui_workflow`）⇒ 尊重那个值，不再随机。
#: Why 必须有这一格：否则"在图上把种子钉死"这个用户动作会被静默覆盖——“我明明设了
#: 种子，怎么每次还不一样”。
RANDOM_SEED_PLACEHOLDER: Final = 0

# 一个参数的声明（键名与 ParamSpec 的字段名**故意不同**：`min`/`max` 对 `minimum`/`maximum`）。
# ★ 正因为两套名字不一样，"照 dataclass 的字段名去写 JSON" 是个**高频笔误**——所以
# 未知键一律拒收（见 `_reject_unknown_keys`），不许静默跳过。
SPEC_KEY_NODE: Final = "node"
SPEC_KEY_INPUT: Final = "input"
SPEC_KEY_SPOTS: Final = "spots"
SPEC_KEY_MIN: Final = "min"
SPEC_KEY_MAX: Final = "max"
SPEC_KEY_ALLOWED: Final = "allowed"
# 「取第 N 项」（fl2v）：列表参数的某个落点只吃**一项**时，
# 用它声明取哪一项。**0 基**——它就是 Python 列表下标，也是仓内既有顺序
# `image_paths[0]`＝首帧、`image_paths[1]`＝尾帧（生成工具模块
# 的 `_video_image_paths` 按「首帧、尾帧、参考图」拼桶）。
SPEC_KEY_INDEX: Final = "index"
# P-461-B：参数的产品层说明（标签/控件/范围/默认/分组/顺序…）。它与绑定同级，
# **绑定留在 manifest，schema 块剥掉绑定后随 API 视图出行**（见 `canvas.param_schema`）。
SPEC_KEY_SCHEMA: Final = "schema"
SPEC_KEYS: Final = (
    SPEC_KEY_NODE,
    SPEC_KEY_INPUT,
    SPEC_KEY_SPOTS,
    SPEC_KEY_MIN,
    SPEC_KEY_MAX,
    SPEC_KEY_ALLOWED,
    SPEC_KEY_INDEX,
    SPEC_KEY_SCHEMA,
)

# 单个**落点**里只认这三个键（`spots` 数组的每一格走同一道闸）。
SPOT_KEYS: Final = (SPEC_KEY_NODE, SPEC_KEY_INPUT, SPEC_KEY_INDEX)

# 一个**落点**的形状（单点写法与 `spots` 数组里的每一格共用这一句）。
LANDING_SHAPE_HINT: Final = (
    '{"node": "<节点id>", "input": "<输入名>"}'
    '（列表参数只取一项时可加 "index": <0 基下标>）'
)

# 声明的两种写法（单点与多点）——单点照旧、老货单不用改写。
SPEC_SHAPE_HINT: Final = (
    f"声明要写成 {LANDING_SHAPE_HINT}（可选 min / max / allowed / index）；"
    f'一个逻辑参数要落多处时改写成 {{"{SPEC_KEY_SPOTS}": [{LANDING_SHAPE_HINT}, …]}}'
    "（每格同样形如前者）"
)

# ── 键约定（参数名写成 `"<节点id>.<输入名>"`）───────────────────────────

# 按**第一个**点切：节点 id 是服务端生成的那一串（不含点），输入名这一侧才可能是自由文本。
LANDING_SEPARATOR: Final = "."

# ── workflow_id 的闸（外部输入，防目录穿越）────────────────────────────

# 这三样正是让 `目录 / 名字` **跑出目录**的全部形态（pathlib 的拼接语义）：
# `/` 与反斜杠是分隔符；`:` 是 Windows 的盘符（`root / "C:w.json"` 会把 root 整个顶掉）。
# 所以这不是"抽样几个坏字符"，而是一张**完备**的黑名单——id 从这里出去只能是个文件名。
# （UNC 路径 `文件服务器共享` 也带反斜杠，一并挡在这里。）
PATH_SEPARATOR_CHARS: Final = ("/", "\\", ":")
RESERVED_WORKFLOW_IDS: Final = (".", "..")


@dataclass(frozen=True)
class LandingSpot:
    """一个**落点**：某个节点的某个输入（`ParamSpec.spots` 的元素）。

    ★ 为什么一个逻辑参数要有多个落点：提示词可能同时出现在工作流的多处（例如 widget
    输入与内嵌 JSON 字符串里的字段各有一份），只改一份会造成两处不一致 → **注入时
    同写**，此不变式由测试守着。

    ⇒ 一个**逻辑参数**（用户眼里"那个提示词"）要能声明**多个落点**，注入时一次写全；
    若按"一个参数名一个落点"建模，这条不变式在本模块无处安放，失步就要靠调用方自己
    记得写两次。

    ⚠ 边界照实说：本模块落的是**具名输入**（`inputs[<输入名>]`）。第二份若嵌在
    `timeline_data`（一个 JSON 字符串）**内部**，那是"值里再嵌值"，本契约表达不了
    ——那需要另一套机制。

    ## `item_index`：列表参数只取一项（fl2v）

    `None` ⇒ 行为不变：整个值原样落到这个输入。
    整数 ⇒ **取第 N 项**（**0 基**），且这个落点变成**可选**：

    - 值是列表/元组 ⇒ 取 `value[N]`；越界 ⇒ **跳过这个落点**（不写、不抛）；
    - 值是标量（引擎对单元素列表会解包成字符串，`comfyui_engine._reference_params`）
      ⇒ 只有 `N == 0` 收它，`N > 0` 视为没有这一项；
    - 跳过时**摘掉所有指向本落点节点的连线**（提交格式里 `[node_id, output]`）——
      Why 必须摘：工作流里 `LoadImage` 是静态接在官方节点可选图口上的；不摘的话
      "没有这一项"会退化成"拿 LoadImage 的占位图当真关键帧"，静默改掉出片内容
      （文生视频会变成从占位图开始的图生视频）。节点本体留在 prompt 里无害：
      ComfyUI `execution.py` 的 `validate_prompt`／`validate_inputs` 只从输出节点
      递归校验**可达**节点，孤立节点既不校验也不执行。

    ★ 参数**完全没传**时，带 `item_index` 的落点同样按"没有这一项"处理（摘连线）
    ——否则 t2v 会被静态连线污染。这是本字段唯一的"参数缺席也动手"面。
    """

    node_id: str
    input_name: str
    item_index: int | None = None


@dataclass(frozen=True)
class ParamSpec:
    """货单里对一个参数的声明（落点见 `LandingSpot`）。

    - `spots`：**至少 1 个**落点（`tuple` 而不是 `list`：本契约的实例是冻结的，容器也
      不该让人改）。**零个落点直接在构造时拒**——零落点＝这个参数没有去处，那正是
      "静默丢弃"的变种。
    - `minimum` / `maximum`：**闭区间**（"允许到"）；两个都可以只给一个，都不给就是不校验；
    - `allowed`：取值表，**按字面**比对——`"30"` 与 `30` 不是一回事，本模块不做隐式类型转换
      （那种"贴心"正是静默改值的温床）。

    ★ 边界是**参数级**的（`minimum` 等与 `spots` 并列），不是"每个落点一套"：一个逻辑
    参数就是一个值，值只有一个边界。多点时它同时约束所有落点上的那次写入。

    - `schema`（P-461-B）：产品层参数说明。它**不是**绑定——`node`/`input` 只在上面的
      `spots` 里；`schema` 只描述"界面上这一格长什么样"。解析时若 schema 声明了
      数值边界/枚举值集而顶层没写，边界会**从 schema 派生**（见 `_parse_param_spec`）；
      两边都写且不一致则在加载期拒收。
    """

    spots: tuple[LandingSpot, ...]
    minimum: float | None = None
    maximum: float | None = None
    allowed: tuple[str, ...] | None = None
    schema: ParamSchema | None = None

    def __post_init__(self) -> None:
        # Why 在构造这一层拦（而不是只靠货单解析）：`inject` 遇到零落点会"一个格子都没写"
        # 却当场返回成功——那是本模块最不许发生的静默。手搓的 ParamSpec
        # 同样走这道闸，别指望调用方记得。
        if not self.spots:
            _fail(
                f"ParamSpec {self!r} 一个落点都没有——参数没有去处就等于静默丢弃"
                "；至少给一个 LandingSpot，别让它落空。"
            )


@dataclass(frozen=True)
class WorkflowManifest:
    """一条工作流的货单，即 `<id>.manifest.json` 读出来的东西。

    - `title` / `media_type`：可空。★ 该字段的契约注释里写的
      `"image" | "video" | "audio"` 是**举例**，盘上找不到"只有这三种"的出处 ⇒
      本模块只校验它是字符串，**不当封闭枚举**（收紧了会挡掉将来合法的第四类）。
    - `params`：参数名 → 落点与边界。**货单里声明了、但调用方没传的参数，本模块不管**
      ——注入只处理传进来的那些。
    - `ignored_params`（P-53）：名字 → **用户可读原因**；收下但**不生效**（适配器过滤，
      随回体上屏）。与 `params` **不相交**、原因**非空白**，加载期硬校验。
    - `randomize_seed`（P-361）：未显式给种子时，本次提交由**引擎**换一枚随机种子。
      为真时货单必须**恰好**声明 `seed` / `noise_seed` 中的一个（见
      `RANDOMIZABLE_SEED_PARAM_NAMES`）；调用方显式给的那个值永远优先（可复现）。
    - `param_schema_version`（P-461-B）：参数 schema 的世代（当前只收 int 1）。
      参数条目带 `schema` 时必须声明它；没有 schema 的老货单不需要这一格。
    - `legacy_params`（B4b-1）：**主落点缺失时的回退映射**（参数名 → 旧落点声明）。
      只兼容旧用户改过的工作流文件（新 manifest 指向 `raw.value`，旧文件里没有
      `raw`、只有 `pos.text`）；**不是第二条主声明**：注入先按 `params` 解析，只有
      主落点在工作流里不存在时才按这里同名声明再解析一次。键名可与 `params`
      重叠（典型是 `prompt`），也**不参与** `ignored_params` 的相交检查。
    """

    title: str | None
    media_type: str | None
    params: Mapping[str, ParamSpec]
    ignored_params: Mapping[str, str] = field(default_factory=dict)
    randomize_seed: bool = False
    param_schema_version: int | None = None
    legacy_params: Mapping[str, ParamSpec] = field(default_factory=dict)


@dataclass(frozen=True)
class Workflow:
    """一条加载好的工作流。

    - `api`：**提交格式**的本体（未注入前）。⚠ 这里还没挡住"调用方自己拿它去改"；
      "不改动原对象"这条不变式落在 `WorkflowLibrary.inject` 上（它返回新对象）。
    - ★ `frozen=True` 只到"字段不可重新赋值"这一层：`api` / `params` 是可变容器
      （契约就要求 `dict` / `Mapping`），要改内容请另造一个实例。
    """

    workflow_id: str
    api: dict[str, Any]
    manifest: WorkflowManifest | None


@dataclass(frozen=True)
class WorkflowSummary:
    """清单里的一行：**这条工作流叫什么、是什么类型**。

    - `workflow_id`：文件名里那一半——也正是 `load()` 要的那个参数；
    - `display_name`：货单的 `title`。**没声明就退回 `workflow_id`**：菜单上必须有一行
      字，而 id 是**本仓自己**的标识（文件名就是它），拿它顶上不说谎。空串 / 全空白
      与"没声明"**同一格**（判据 `trim_text`，与 `generation_task_card` 判 `model_id`
      同一条：看不见的名字不往菜单上摆）。
    - `media_type`：货单的同名列，**没声明就是 `None`，不编一个**。

    ★ 后两格**刻意不对称**：名字缺了有个"不说谎的替代品"，类型缺了没有——随便挑一种
    当缺省，等于给调用方一个**看着像真值**的谎（它据此把音频工作流摆进图片那一栏，
    而整条链上没有一处会报错）。所以"没有"就照实说 `None`。

    - `param_schema`（P-461-B）：这一行的 `paramSchema` 信封（`{version, source, params}`），
      **只有带 schema 的行才有**；没有就是 `None`（API 行也不带这个键——前端按 presence
      判断，空信封与"没有"不是一回事）。
    """

    workflow_id: str
    display_name: str
    media_type: str | None
    param_schema: Mapping[str, Any] | None = None


def randomized_seed_param_name(manifest: WorkflowManifest | None) -> str | None:
    """货单要求"未给种子就随机"时，返回那个参数名；否则 `None`。

    加载期已保证 `randomize_seed=True` ⇒ 恰好声明一个种子参数；这里再防御一次：
    手搓的 `WorkflowManifest` 也可能为真而参数不全——此时返回 `None`（引擎不换），
    绝不在两个候选里猜一个。
    """
    if manifest is None or not manifest.randomize_seed:
        return None
    names = [name for name in RANDOMIZABLE_SEED_PARAM_NAMES if name in manifest.params]
    return names[0] if len(names) == 1 else None


def apply_random_seed(workflow: Workflow, params: dict[str, Any]) -> tuple[str, int] | None:
    """P-361：货单要求随机、调用方又没给种子 ⇒ 往 `params` 写一枚随机种子。

    返回 `(参数名, 种子)`；没做事回 `None`（货单没要求 / 调用方显式给了）。

    ★ 为什么单独成函数、不塞进 `inject`：它是纯函数（同一输入同一输出），
    随机源一进去就不可复现；而"本次提交"才是该换种子的边界。两个提交入口
    （`engines.comfyui_engine` 的生成链、`canvas.media_editor_local` 的编辑链）
    都调这一个函数，语义不会在两条路上漂。调用方只负责按自己的上下文记日志。
    """
    seed_name = randomized_seed_param_name(workflow.manifest)
    if seed_name is None:
        return None
    spec = workflow.manifest.params[seed_name]
    # ★ 显式给种子有**两种写法**：货单名（`seed`）与键约定名（`140:129.noise_seed`）。
    # 后者不查的话，随机种子会追加在字典尾部、注入时**后写赢**——调用方明明给了种子
    # 却被静默覆盖（"可复现"那一半当场失效）。两种都按"显式给了"办。
    explicit_names = {seed_name}
    for spot in spec.spots:
        explicit_names.add(f"{spot.node_id}{LANDING_SEPARATOR}{spot.input_name}")
    if any(name in params for name in explicit_names):
        return None
    # ★ 第三种"显式"：工作流文件里那一格**已被持久改成非占位值**（编辑器 /
    # `edit_comfyui_workflow`）。那不是"未指定"，不许拿随机值覆盖用户钉死的种子。
    # 只有所有落点都仍是占位值（0）时才换——与官方模板 `[0, "randomize", …]` 同义。
    current_values = _declared_input_values(workflow, spec)
    if not current_values or any(
        isinstance(value, bool)
        or not isinstance(value, int)
        or value != RANDOM_SEED_PLACEHOLDER
        for value in current_values
    ):
        return None
    seed = secrets.randbelow(RANDOM_SEED_UPPER_BOUND)
    params[seed_name] = seed
    return seed_name, seed


def _declared_input_values(workflow: Workflow, spec: ParamSpec) -> list[Any]:
    """按货单落点读工作流本体里的当前值（读不到/不是对象 ⇒ 少一项）。"""
    values: list[Any] = []
    for spot in spec.spots:
        node = workflow.api.get(spot.node_id) if isinstance(workflow.api, Mapping) else None
        inputs = node.get(NODE_KEY_INPUTS) if isinstance(node, Mapping) else None
        if isinstance(inputs, Mapping) and spot.input_name in inputs:
            values.append(inputs[spot.input_name])
    return values


class WorkflowLibraryError(ValueError):
    """本模块一切"本仓判定的失败"的基类——调用方 catch 这一个就够。

    同时是 `ValueError`：这些失败确实是"值不对"（格式不对 / 找不到落点 / 越界），
    按哪种语义 catch 都拦得住。
    """


class WorkflowLibrary:
    """工作流库：一个目录，每条工作流最多两个文件。

    - `<workflow_id>.json`：**提交格式**的本体（必需）；
    - `<workflow_id>.manifest.json`：货单（可选）。

    根目录四级兜底：构造参数 → env `COMFYUI_WORKFLOW_DIR` → env `STARDUST_DATA_DIR`
    （派生 `<STARDUST_DATA_DIR>/comfyui-workflows`）→ 默认 `comfyui-workflows`。
    ★ 默认那一格是**相对路径**（"相对当前工作目录"）——所以本模块
    **不把它 `resolve()` 成绝对路径**：路径保持"调用方给的那个"，错误文案里原样回显，
    用户才对得上自己配的东西。代价是相对路径的使用时才认当时的工作目录（记在案）。
    ★ `STARDUST_DATA_DIR` 派生出的路径也不 resolve（P-198）：它若给相对值，同样按当前
    工作目录算；绝对性由桌面壳/`runtime_paths` 在各自的边界上保证。
    """

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = _resolve_workflow_dir(root)

    # ── 读 ──────────────────────────────────────────────────────────────

    def load(self, workflow_id: str) -> Workflow:
        """读一条工作流，并**在加载时**就把它挡在"不能发的格式"之外。

        ★ 为什么格式的闸放在**加载**而不是提交前：界面格式 POST 上去云端**直接 500**
        （服务端把 `id`/`version` 这些数字当节点
        解析，`TypeError`）——那是远在另一台机器上、且长得不像"本仓文件不对"的错。
        在这里拦，错因当场可见。
        """
        _require_workflow_id(workflow_id)
        _require_workflow_dir(self.root)
        subject = f"工作流 {workflow_id!r}"
        api = _read_json_object(self.root / f"{workflow_id}{WORKFLOW_FILE_SUFFIX}", subject=subject)
        _require_submission_format(api, subject=subject)
        return Workflow(
            workflow_id=workflow_id,
            api=api,
            manifest=self._load_manifest(workflow_id),
        )

    def list_workflows(self) -> tuple[WorkflowSummary, ...]:
        """盘上有哪几条工作流 —— `(WorkflowSummary, …)`，**按 id 排**。

        ## ★ 本文件立的不变式：列出来的每一条，都必须 `load()` 得动

        每一条候选**真的走一遍 `load()`**（同一道格式闸、同一份货单解析），而不是只看
        文件名。Why 值得多读一遍盘：菜单上摆一条**永远选不中**的东西，比少摆一条更坏
        ——它是在菜单上撒谎，而且撒得静默（用户只会以为"这条坏了"，不会知道是盘上那个
        文件导错了格式）。**盘上摆错格式是真会踩的坑**（界面格式 POST 上去
        云端直接 500），所以这一格宁可**响亮地报**，也不静默少列一条。

        ## 顺序按 id 排 —— 这**不是**"排序功能"

        边界里那个"不做排序"说的是**不给调用方排序的能力**（没有排序参数、也指定不了
        顺序，见方法签名只有 `self`）。这里排的是**默认输出顺序**，理由只有一条：
        `iterdir()` 的顺序**随文件系统而变**，不排的话同一份盘内容两次能给出两种顺序，
        测试与 diff 都不可复现。

        ## 盘上哪些文件算一条工作流

        `<id>.json`（且**不是** `<id>.manifest.json`）且是**文件**。两条已记录的边界
        （见测试模块头）：**没有本体的货单不算一条**；后缀**按字面**比 `.json`
        （大小写不同不列——少列一格不会让谁选不中，多列一格在大小写敏感的盘上就是死项）。

        盘上一条都没有是**合法状态**，回空元组（不是错误）。
        """
        _require_workflow_dir(self.root)
        return tuple(_summarize(self.load(name)) for name in sorted(_workflow_ids(self.root)))

    def _load_manifest(self, workflow_id: str) -> WorkflowManifest | None:
        """货单可选：文件不在就是 `None`（不是"一份空货单"——两者在注入时语义相同，
        但 `None` 明说了"这条工作流没有声明"。）"""
        path = self.root / f"{workflow_id}{MANIFEST_FILE_SUFFIX}"
        if not path.is_file():
            return None
        subject = f"工作流 {workflow_id!r} 的货单"
        return _parse_manifest(
            _read_json_object(path, subject=subject),
            subject=subject,
            manifest_path=path,
        )

    # ── 注入 ────────────────────────────────────────────────────────────

    def inject(self, workflow: Workflow, params: Mapping[str, Any]) -> dict[str, Any]:
        """把 `params` 填进 `workflow.api` 的对应落点，**返回新对象**（原对象一点不动）。

        落点怎么找：

        1. 货单**声明了**这个名字 ⇒ 按声明的落点落（`spots`，**可能不止一个**——
           "两处同写"：一个值写进全部落点）；
        2. 货单**没声明**（或整条工作流没有货单）⇒ 按**键约定**落：名字写成
           `"<节点id>.<输入名>"`（例：`"3.steps"`）；
        3. ★ 两条路都找不到落点 ⇒ **抛错**，绝不静默丢弃。多点时**任一点**找不到就抛
           （否则落了一半、另一半没落，正是"两处失步"本身）。

        Why 这一条是硬的：丢一个参数的后果是"用户以为改了、其实没改"，而这行代码的下一站
        是真机器——错要到出片了才看得出来。落点还必须是**已经存在**的输入名：往一个不存在
        的输入上写值，服务端要么忽略、要么报个跟参数毫无关系的错，两种都属于同一个静默。

        ★ 就地改副本、边算边写，不需要"先全验一遍再写"的两趟：所有写入都发生在**副本**上，
        中途抛错时副本被丢弃，调用方拿不到半个结果——原子性由此而来（多点下更要紧：
        落了一处、另一处没落就是失步）。

        ## 列表参数「取第 N 项」（`LandingSpot.item_index`，fl2v）

        落点声明了 `index` ⇒ 只从列表值里取第 N 项（**0 基**）写进去：

        | 值 | `index: 0` | `index: 1` |
        |---|---|---|
        | `["a.png", "b.png"]` | `a.png` | `b.png` |
        | `"a.png"`（引擎对单元素列表的解包形状） | `a.png` | 没有这一项 |
        | `[]` / `None` / 参数没传 | 没有这一项 | 没有这一项 |

        "没有这一项"＝**跳过该落点并摘掉指向它的连线**（不是报错、不是写占位值）——
        可选图口必须"要么接上、要么不接"。若一个参数**全部**落点都带 `index`，而列表
        比声明的下标还长 ⇒ 多出来的项没有去处，**响亮失败**（不许静默丢）。
        """
        # `workflow` 可能是**手搓的**（不走 `load`），`api` 就不是提交格式；
        # 拦在开头，否则后面 `_missing_landing_reason` 里 `api.get(...)` 会漏出裸
        # `AttributeError`——公共 API 只该漏本模块自己的错（`WorkflowLibraryError`）。
        # ★ 放在两条落点路之前：货单驱动那条路也走同一个 `api.get`。
        if not isinstance(workflow.api, Mapping):
            _fail(
                f"工作流 {workflow.workflow_id!r} 的本体不是对象（实际是 "
                f"{type(workflow.api).__name__}）——`Workflow.api` 是**提交格式**的键值表"
                f"（`{{节点id: {{{NODE_KEY_CLASS_TYPE}, {NODE_KEY_INPUTS}}}}}`）"
            )
        # `params` 也先过一道形状关，否则下面 `params.items()` 会漏出裸 `AttributeError`。
        # 它同样是**外部输入**（画布载荷 / 用户给的）——"先校验再处理"（工程规范底线第 6 条）。
        # 与上一条各自独立：两条都说得出坏的是哪一格。
        if not isinstance(params, Mapping):
            _fail(
                f"注入参数必须是对象（实际是 {type(params).__name__}）——`params` 是外部输入，"
                "它的键就是落点名（`<节点id>.<输入名>` 或货单声明的名字），"
                "不是键值表就没有落点可言（工程规范底线第 6 条）"
            )
        result = copy.deepcopy(workflow.api)
        manifest_params: Mapping[str, ParamSpec] = (
            {} if workflow.manifest is None else workflow.manifest.params
        )
        # B4b-1：旧用户工作流的回退落点（仅主落点缺失时用，见 WorkflowManifest）。
        legacy_params: Mapping[str, ParamSpec] = (
            {} if workflow.manifest is None else workflow.manifest.legacy_params
        )
        for name, value in params.items():
            if not isinstance(name, str) or not name:
                _fail(
                    f"参数名必须是非空字符串：{name!r}——params 是外部输入（画布/用户给的），"
                    "键也要校验（工程规范底线第 6 条）"
                )
            spec = manifest_params.get(name)
            legacy_spec = legacy_params.get(name)
            landings, landing_spec = _resolve_landings_with_legacy_fallback(
                name, spec, legacy_spec, result, workflow_id=workflow.workflow_id
            )
            # ★ 值边界仍以**主声明**为准（legacy 只换落点、不代替主声明）；
            # 只有主声明整个缺席（spec=None，按键约定）时才用 legacy 的声明兜底。
            _require_within_bounds(
                name,
                value,
                spec if spec is not None else landing_spec,
                landings=landings,
            )
            # index 语义跟着**实际落点**走：回退时按 legacy 的 spots 判"多出来的项"。
            _reject_extra_indexed_items(
                name, value, landing_spec, workflow_id=workflow.workflow_id
            )
            # Why 值也深拷（不是直接塞）：值是 list 时（比如参考图文件名表），按引用落进去
            # 等于调用方事后改自己那份就把"已注入的工作流"也改了——那是最难查的一类串改。
            # ★ 每个落点各拷一份（不是拷一次写两处）：两处共享同一个容器等于自己造失步，
            # 改一处会把另一处也改了。
            for spot in landings:
                present, item = _select_indexed_item(spot, value)
                if not present:
                    # 可选落点没有这一项 ⇒ 不写值，并摘掉它的静态连线（见 LandingSpot）。
                    _drop_links_to_node(result, spot.node_id)
                    continue
                result[spot.node_id][NODE_KEY_INPUTS][spot.input_name] = copy.deepcopy(item)

        # ★ 参数**完全没传**时，带 `item_index` 的落点也要摘连线：静态接在
        # `MiniMaxH3ImageToVideo.first_frame` / `last_frame` 上的占位图不许在 t2v 时生效。
        # 不带 `item_index` 的落点保持老语义（参数没传就一个格子都不写）。
        for name, spec in manifest_params.items():
            if name in params:
                continue
            for spot in spec.spots:
                if spot.item_index is not None:
                    _drop_links_to_node(result, spot.node_id)
        return result

    # ── 写 ──────────────────────────────────────────────────────────────

    def save(self, filename: str, raw: bytes) -> str | None:
        """把一份工作流字节**原样**落进库；重名自动退避；回最终 `workflow_id`。

        ## 契约（D-01；与导入路由的出口表同一份）

        两个写者同时导入 `w.json` ⇒ **两发都成功**：第一发拿 `w`，第二发自动退避到
        `w-1`（再撞就 `-2`…）；两个文件各自原样，**先落的文件字节不被后写者改动**。
        本方法不造「冲突」出口（没有 409/423 那种格子）。

        ## 原子性：内容先写临时名，再 `link` 发布（硬链接语义）

        内容先落在一个**同目录的临时名**上（读者看不见它），然后用 `os.link` 把它
        挂到候选名：`link` 在建不出来的那一刻（EEXIST）就是「这个名字被占了」，
        内核保证同一个名字只有一个赢家——所以两个写者不可能落到同一个文件上。
        跨卷/不支持硬链接的盘回退 `O_EXCL` 建名（同样原子）。

        ★ 为什么不是「先占名、后写内容」：占名之后、内容写完之前，并发读者（本路由
        写完自己那份后立刻 `list_workflows()`）会读到对端刚建好的空占位／半截文件，
        JSON 解码当场炸——D-01 复跑 10 跑 4 红。把「名字出现」与「内容完整」并成
        一个原子事件（link 发布），读者要么看不到这个名字、要么看到完整内容。

        ## 写失败只删自己的东西

        临时名写失败 ⇒ 删临时名；回退路径（`O_EXCL`）里内容写失败 ⇒ 删自己占的
        那个候选名，再删临时名。**赢家/旧文件从来没被打开过**，一个字节都不会变。

        ## 调用面

        本方法是**同步**的：`async def` 里必须经 `asyncio.to_thread` 调进来
        （CLAUDE.md 第 1 条：事件循环上禁同步 I/O）。上传上限 5 MB
        （`MAX_WORKFLOW_BYTES`），线程承载没有压力。

        ## 返回与失败

        - 退避成功：落盘的 `workflow_id`（**不含** `.json`）；
        - `w`…`w-9999` 全被占满：`None`——路由据此回 400
          `too many workflow files with the same name`；
        - 文件名/id 不合规：`WorkflowIdError`（路由映射成 400 改名提示）；
        - 目录或写盘失败：`WorkflowLibraryError`（路由映射成 500）。
        """
        if not isinstance(filename, str) or not filename:
            _fail(f"文件名必须是非空字符串：{filename!r}")
        if not filename.lower().endswith(WORKFLOW_FILE_SUFFIX):
            _fail(
                f"文件名必须以 {WORKFLOW_FILE_SUFFIX} 结尾：{filename!r}"
                "——工作流库按这个后缀认文件，别的名字落进去也列不出来"
                "（`WORKFLOW_FILE_SUFFIX` 是唯一判据）。"
            )
        if not isinstance(raw, (bytes, bytearray, memoryview)):
            _fail(
                f"工作流内容必须是字节串，实际是 {type(raw).__name__}"
                "——本方法原样落上传字节，不做编码转换（转码在备货环节）。"
            )
        # `filename[: -len(".json")]` 与路由原来的切法一致：**先校验词干**再建名，
        # 不让一个带盘符/分隔符的名字走到盘上（`:` 在 Windows 是盘符，见
        # `PATH_SEPARATOR_CHARS`）。校验失败抛 `WorkflowIdError`，路由据此回 400。
        stem = filename[: -len(WORKFLOW_FILE_SUFFIX)]
        _require_workflow_id(stem)
        _require_workflow_dir(self.root)

        # ★ 先把完整内容写到**同目录的临时名**（读者看不见这个名字），再用 `link`
        # 把已经完整的 inode 原子发布到候选名。为什么不是「先占名、后写内容」：
        # 占名之后、内容写完之前，并发读者（本路由写完后立刻 `list_workflows()`）
        # 会读到空占位／半截文件，JSON 解码当场炸（D-01 复跑：10 跑 4 红）。
        staged = _stage_workflow_content(self.root, raw)
        try:
            return _claim_unique_workflow_file(self.root, stem, staged, raw)
        finally:
            _discard_staged_content(staged)


# ── 目录 ────────────────────────────────────────────────────────────────


def _is_blank(value: Path | str) -> bool:
    """**整个值**是空串 / 纯空白 ⇒ 视为"没配"。

    Why 把 `Path` 也纳进来（不是只认 `str`）：签名是 `Path | str | None`，只认 str 会让
    同一件事按传入类型分成两种行为——`root=" "` 按没配处理并告警，而 `root=Path(" ")`
    一路走到 `is_dir()` 失败，报出「工作流目录不存在： 」这种看上去像空白的文案。
    判据统一成一条，文案才对得上行为。

    ★ 判的是**整个值**是不是空白，**不做 strip**：路径首尾的空格同样是路径本身的一部分
    （`" /tmp/x "` 与 `"/tmp/x"` 不是一个目录）。本仓另有一条机械闸扫 `src/` 的裸
    `.strip()`（`tests/canvas/test_bare_strip_call_sites.py`），这里本来也不需要它。

    ⚠ 边界：`Path("")` 在 pathlib 里**构造时就等于 `Path(".")`**——本仓拿不到那个空串，
    只能当"当前目录"（要表达"没配"请传 `None` 或空串的 `str`）。所以这条不会把 `.` 误伤。
    """
    text = value if isinstance(value, str) else str(value)
    return not text or text.isspace()


def _resolve_workflow_dir(explicit: Path | str | None) -> Path:
    """根目录四级兜底：参数 → env `COMFYUI_WORKFLOW_DIR` → env `STARDUST_DATA_DIR`
    → 默认 `comfyui-workflows`。

    与 `comfyui_client.py` 的 `_resolve_base_url` 同一判据：
    空串 / 纯空白**按"没配"处理**并打警告——它几乎总是"配置项存在但没填"的产物，
    当成"配到了当前目录"会读到一个跟配置毫无关系的目录。★ 三个候选走**同一条判据**
    （`_is_blank`），不因传入类型而分岔。

    ## P-198：为什么 `STARDUST_DATA_DIR` 排在 `COMFYUI_WORKFLOW_DIR` 之后、默认之前

    `STARDUST_DATA_DIR` 是桌面壳与隔离栈共同的**数据根**（`comfyui_backend.runtime_paths`
    的安装根、`canvas.asset_center.paths` 的资产中心都从它派生）。流程库不跟它，
    就会出现"数据根搬了、流程库还读进程 CWD"的串位——661 真栈跑过：隔离根设了
    `STARDUST_DATA_DIR`，流程库仍读到仓库共享的 5 条工作流。
    - **显式配置优先**：`COMFYUI_WORKFLOW_DIR` 一旦非空就完全接管，测试/部署仍可把
      库指到任意盘；`STARDUST_DATA_DIR` 只是它的下级回落。
    - **派生路径仍叫 `comfyui-workflows`**：与既有默认同名，只换父目录，用户"该把
      工作流放哪"的心智与错误文案都不用改。
    - **不替 `runtime_paths` 做绝对性校验**：本模块只管"目录在哪"；`STARDUST_DATA_DIR`
      若给相对值，派生结果也按当前工作目录算（记录在案，不静默改写用户给的值）。
    """
    candidates: tuple[tuple[Path | str | None, str], ...] = (
        (explicit, "参数 root"),
        (os.environ.get(WORKFLOW_DIR_ENV_VAR), f"环境变量 {WORKFLOW_DIR_ENV_VAR}"),
    )
    for value, origin in candidates:
        if value is None:
            continue
        if _is_blank(value):
            logger.warning("%s 是空串/纯空白，按「没配」处理，继续往下找", origin)
            continue
        return Path(value)
    data_dir = os.environ.get(STARDUST_DATA_DIR_ENV_VAR)
    if data_dir is not None:
        if _is_blank(data_dir):
            logger.warning(
                "环境变量 %s 是空串/纯空白，按「没配」处理，继续往下找",
                STARDUST_DATA_DIR_ENV_VAR,
            )
        else:
            return Path(data_dir) / DEFAULT_WORKFLOW_DIR_NAME
    return Path(DEFAULT_WORKFLOW_DIR_NAME)


def _require_workflow_dir(root: Path) -> None:
    """目录不在就抛——`load` 与 `list_workflows` **共用这一句**。

    Why 共用：这两条路都会在目录配错时撞上它，而"配错盘"与"这个 id 不在"是两种错
    （后者见 `_read_json_object` 的文案）。两处各写一份，迟早一份说"目录不存在"、
    另一份漏掉三级兜底那半句——用户就对不上自己配的东西了（第 4 条）。
    """
    if not root.is_dir():
        _fail(
            f"工作流目录不存在：{root}——根目录来自 参数 root → 环境变量 "
            f"{WORKFLOW_DIR_ENV_VAR} → 环境变量 {STARDUST_DATA_DIR_ENV_VAR} 下的 "
            f"{DEFAULT_WORKFLOW_DIR_NAME} → 默认 {DEFAULT_WORKFLOW_DIR_NAME}"
            "（相对路径按当前工作目录算）；先建目录并放入工作流文件，或显式传 root=。"
        )


# ── 列清单 ──────────────────────────────────────────────────────────────


def _workflow_ids(root: Path) -> list[str]:
    """目录里那些**当得了工作流 id** 的名字（`<id>.json`，排除货单文件）。

    判据只三条，按**先排货单、再判文件**的次序（`.manifest.json` 也以 `.json` 结尾，
    放后面会被当成一条 id 为 `x.manifest` 的工作流）：

    1. 以 `.json` 结尾（**按字面**，大小写敏感——理由见 `list_workflows` 的 docstring）；
    2. **不**以 `.manifest.json` 结尾；
    3. 是**文件**（`is_file()`：同名目录不是工作流文件）。

    空串（`".json"` 这个文件名切出来的）**不在这里挡**：那属于 `workflow_id` 本身的
    合法性，`load()` 那道闸说了算，而这一条路的要求恰恰是"列出来的都 load 得动"
    ——让它在那里响亮地报，而不是在这里静默地少一条。
    """
    try:
        entries = sorted(root.iterdir())
    except OSError as exc:
        _fail(f"工作流目录读不出来：{root}（{exc}）——检查目录权限，或者那个路径还在不在。")
    return [
        path.name[: -len(WORKFLOW_FILE_SUFFIX)]
        for path in entries
        if path.name.endswith(WORKFLOW_FILE_SUFFIX)
        and not path.name.endswith(MANIFEST_FILE_SUFFIX)
        and path.is_file()
    ]


def _summarize(workflow: Workflow) -> WorkflowSummary:
    """一条加载好的工作流 → 清单里的那一行（两格的取舍见 `WorkflowSummary`）。"""
    manifest = workflow.manifest
    title = None if manifest is None else manifest.title
    param_schema: Mapping[str, Any] | None = None
    if manifest is not None:
        schemas = {
            name: spec.schema
            for name, spec in manifest.params.items()
            if spec.schema is not None
        }
        # ★ 没有 schema 就不造空信封（硬约束 1）：前端按 `paramSchema` 的存在与否
        # 决定走新渲染器还是旧白名单；空信封会让它误以为"这条声明了参数，只是没有"。
        if schemas:
            param_schema = build_param_schema_view(
                schemas,
                source=f"manifest:{workflow.workflow_id}",
                randomize_seed_param=randomized_seed_param_name(manifest),
            ).to_api_dict()
    return WorkflowSummary(
        workflow_id=workflow.workflow_id,
        # 空串 / 全空白与"没声明"同一格：看不见的名字不往菜单上摆（判据见 `trim_text` 的引入处）。
        display_name=(
            title if title is not None and trim_text(title) != "" else workflow.workflow_id
        ),
        media_type=None if manifest is None else manifest.media_type,
        param_schema=param_schema,
    )


# ── 读盘 ────────────────────────────────────────────────────────────────


def _read_json_object(path: Path, *, subject: str) -> dict[str, Any]:
    """读一个 JSON 对象出来；三种读不成的情形各给一句能照着办的话。

    Why 把 `UnicodeDecodeError` 也收在这一层：Windows 上用记事本存 GBK 是高频事故，
    而它**不是** `ValueError` 那一支里的 `WorkflowLibraryError`——不收住的话，调用方
    按本模块 catch 会漏掉它，看到的是一个跟"工作流库"毫无关系的裸异常。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        message = f"{subject} 不是 UTF-8 文本：{path}（{exc}）——工作流库一律按 UTF-8 读写"
        logger.error(message)
        raise WorkflowLibraryError(message) from exc
    except OSError as exc:
        message = f"{subject} 读不出来：{path}（{exc}）"
        logger.error(message)
        raise WorkflowLibraryError(message) from exc

    try:
        payload = json.loads(text)
    except ValueError as exc:
        message = f"{subject} 不是合法 JSON：{path}（{exc}）"
        logger.error(message)
        raise WorkflowLibraryError(message) from exc

    if not isinstance(payload, dict):
        _fail(f"{subject} 的顶层不是 JSON 对象（实际是 {type(payload).__name__}）：{path}")
    return payload


def _require_workflow_id(workflow_id: str) -> None:
    """`workflow_id` 的闸：它最终会被拼成文件名，所以只能是**文件名**。

    Why 值得单列一道闸（工程规范底线第 6 条：外部输入必须校验与清洗，防范注入）：
    id 是从画布 / 用户那一侧进来的，`"../../某处的配置"` 这种写法能读到工作流目录**以外**
    的任何 JSON；而本模块的约定就是"一个目录、每条工作流一个文件"——文件名里出现分隔符
    本来就说明调用方给错了东西。
    """
    if not isinstance(workflow_id, str) or not workflow_id:
        _fail_workflow_id(f"workflow_id 必须是非空字符串：{workflow_id!r}")
    offenders = [char for char in PATH_SEPARATOR_CHARS if char in workflow_id]
    if offenders:
        _fail_workflow_id(
            f"workflow_id 只能是文件名，不能带路径分隔符或盘符：{workflow_id!r}"
            f"（含有 {offenders}）——带路径的 id 会越出工作流目录去读盘上别的东西。"
            "需要分类就再建一个目录、再造一个 WorkflowLibrary，别让 id 带路径。"
        )
    if workflow_id in RESERVED_WORKFLOW_IDS:
        _fail_workflow_id(
            f"workflow_id 不能是 {workflow_id!r}——把它拼成 "
            f"{workflow_id!r}{WORKFLOW_FILE_SUFFIX} 落不到一个真文件上。"
        )


# ── 提交格式的闸（界面格式必须拦）──────────────────────────────────────


def _require_submission_format(payload: Mapping[str, Any], *, subject: str) -> None:
    """不是提交格式就抛——**只拦不转**（转换在备货环节）。

    ★ 本闸只查两格：① 顶层没有界面格式的标记键；② 每个顶层成员是带非空
    `class_type` 的节点对象。**不查** `inputs` 在不在——闸的职责是挡界面格式，不是做
    完整格式校验（现有语料里每个节点都带 `inputs`，加了那条只会在将来误伤）；
    `inputs` 若非对象，会在**落点解析**那一步按"这个节点没有可用的 inputs"报出来
    （见 `_missing_landing_reason`）。
    """
    markers = [key for key in UI_FORMAT_MARKER_KEYS if key in payload]
    if markers:
        _fail(
            f"{subject} 是界面格式（顶层带 {markers} 这样的数组），不是提交格式；"
            f"云端 /prompt 只吃提交格式（{SUBMISSION_FORMAT_SHAPE_HINT}），"
            "界面格式 POST 上去服务器直接 500（服务端把 id/version "
            "这些数字当节点解析，TypeError）。本模块不做转换——请在官方编辑器里导出提交格式"
            "再入库。"
        )
    for node_id, node in payload.items():
        if not isinstance(node, Mapping):
            _fail(
                f"{subject} 的顶层成员 {node_id!r} 不是节点对象（实际是 {type(node).__name__}），"
                f"不是提交格式——{SUBMISSION_FORMAT_SHAPE_HINT}。"
                "带 last_node_id / version 这类数字成员的，是界面格式。"
            )
        class_type = node.get(NODE_KEY_CLASS_TYPE)
        if not isinstance(class_type, str) or not class_type:
            _fail(
                f"{subject} 的节点 {node_id!r} 没带可用的 {NODE_KEY_CLASS_TYPE}"
                f"（实际是 {class_type!r}），不是提交格式——"
                f"本闸只查这一格：每个节点都要有非空的 {NODE_KEY_CLASS_TYPE}"
                f"（{NODE_KEY_INPUTS} 缺了照收：挡界面格式才是这道闸的正事）。"
            )


# ── 货单 ────────────────────────────────────────────────────────────────


def _parse_manifest(
    payload: Mapping[str, Any],
    *,
    subject: str,
    manifest_path: Path | None = None,
) -> WorkflowManifest:
    """货单 JSON → `WorkflowManifest`；每一格都是外部输入，逐格校验（规范第 6 条）。

    `manifest_path` 只用于"schema 缺版本"这类**要人回盘上改文件**的错误：文案里
    必须点名是哪份 manifest，否则一条 500 只告诉人"某个货单少了键"。
    """
    _reject_unknown_keys(payload, MANIFEST_KEYS, subject=subject)
    title = _optional_text(payload, MANIFEST_KEY_TITLE, subject=subject)
    media_type = _optional_text(payload, MANIFEST_KEY_MEDIA_TYPE, subject=subject)
    param_schema_version = _optional_param_schema_version(payload, subject=subject)

    specs: dict[str, ParamSpec] = {}
    # ★ "键不在"与"键是 null"分开处理：不写就是没有（合法的缺省），写了 null 是**写错了**
    # ——同 min/max 的口径。静默把 null 当"没声明"会让一份手写货单的 bug 一路溜到云端。
    if MANIFEST_KEY_PARAMS in payload:
        raw_params = payload[MANIFEST_KEY_PARAMS]
        if not isinstance(raw_params, Mapping):
            _fail(
                f"{subject} 的 {MANIFEST_KEY_PARAMS} 必须是对象（参数名 → 声明），"
                f"实际是 {type(raw_params).__name__}"
            )
        # 声明下标是 schema `order` 的缺省值（JSON 对象保插入序）。
        specs = {
            name: _parse_param_spec(
                name, raw, subject=subject, declaration_order=index
            )
            for index, (name, raw) in enumerate(raw_params.items())
        }
    legacy_specs: dict[str, ParamSpec] = {}
    if MANIFEST_KEY_FALLBACK_PARAMS in payload:
        raw_legacy = payload[MANIFEST_KEY_FALLBACK_PARAMS]
        if not isinstance(raw_legacy, Mapping):
            _fail(
                f"{subject} 的 {MANIFEST_KEY_FALLBACK_PARAMS} 必须是对象"
                f"（参数名 → 回退落点声明），实际是 {type(raw_legacy).__name__}"
            )
        # 与 `params` 同一道逐格校验（零落点 / 缺 node/input / 未知键照常拒），
        # 但 subject 里点名 legacy_params：错误要能直接告诉人改货单哪一段。
        legacy_subject = f"{subject} 的 {MANIFEST_KEY_FALLBACK_PARAMS}"
        legacy_specs = {
            name: _parse_param_spec(
                name, raw, subject=legacy_subject, declaration_order=index
            )
            for index, (name, raw) in enumerate(raw_legacy.items())
        }
    schema_names = [name for name, spec in specs.items() if spec.schema is not None]
    if schema_names and param_schema_version is None:
        # Why 必须有版本：schema 块是**契约**，不是随手可加的注释。没有版本号，
        # 将来加字段时读方无从判断"这是老字段缺席还是新字段不适用"。
        # ★ 文案必须点名**哪份文件**：这条是 500，人得回盘上改那份 manifest。
        location = f"（{manifest_path}）" if manifest_path is not None else ""
        _fail(
            f"{subject}{location} 的参数 {schema_names} 带了 schema，但顶层缺 "
            f"{MANIFEST_KEY_PARAM_SCHEMA_VERSION}——参数 schema 是版本化契约，"
            f"必须声明 {MANIFEST_KEY_PARAM_SCHEMA_VERSION}: {PARAM_SCHEMA_VERSION}。"
        )
    if schema_names:
        try:
            validate_param_schema_group(
                {
                    name: spec.schema
                    for name, spec in specs.items()
                    if spec.schema is not None
                },
                subject=subject,
            )
        except ParamSchemaError as error:
            # 本模块的公共失败面只漏 `WorkflowLibraryError`（与 `inject` 同一条规矩）。
            _fail(str(error))
    ignored = _parse_ignored_params(payload, subject=subject)
    # ★ 加载期就拦相交：同一个名字既声明"生效"又声明"被忽略"，没有哪个算数的答案——
    # 让它活到注入期，表现会是"有时生效、有时不生效"的薛定谔参数（静默的另一种形状）。
    overlap = sorted(set(specs) & set(ignored))
    if overlap:
        _fail(
            f"{subject} 的 {MANIFEST_KEY_IGNORED_PARAMS} 与 {MANIFEST_KEY_PARAMS} 相交："
            f"{overlap}——同一个参数不能既声明生效又声明忽略，二选一。"
        )
    randomize_seed = _optional_bool(
        payload, MANIFEST_KEY_RANDOMIZE_SEED, subject=subject
    )
    if randomize_seed:
        # Why 加载期就拦："要随机"却找不到（或找到两个）种子参数，这个声明要么永远不
        # 生效、要么每次猜一个——两种都是静默（用户以为换了一版，其实还是同一张）。
        seed_names = [name for name in RANDOMIZABLE_SEED_PARAM_NAMES if name in specs]
        if len(seed_names) != 1:
            _fail(
                f"{subject} 声明了 {MANIFEST_KEY_RANDOMIZE_SEED}，但种子参数必须**恰好**"
                f"是 {list(RANDOMIZABLE_SEED_PARAM_NAMES)} 中的一个（实际：{seed_names}）"
                f"——{MANIFEST_KEY_PARAMS} 里补一个声明该参数，或多出来的删掉。"
                "否则“未给种子就随机”这个声明没有去处（静默不生效）。"
            )
    return WorkflowManifest(
        title=title,
        media_type=media_type,
        params=specs,
        ignored_params=ignored,
        randomize_seed=randomize_seed,
        param_schema_version=param_schema_version,
        legacy_params=legacy_specs,
    )


def _optional_param_schema_version(
    payload: Mapping[str, Any], *, subject: str
) -> int | None:
    """顶层 `param_schema_version`：键不在 ⇒ `None`；在就只收 **int 1**。

    Why 布尔/浮点/字符串都拒：`true == 1` 在 Python 里成立，`1.0 == 1` 也成立——
    不挡的话 `"param_schema_version": true` 会静默按 v1 解释一份完全不同的契约。
    """
    if MANIFEST_KEY_PARAM_SCHEMA_VERSION not in payload:
        return None
    value = payload[MANIFEST_KEY_PARAM_SCHEMA_VERSION]
    if isinstance(value, bool) or not isinstance(value, int) or value != PARAM_SCHEMA_VERSION:
        _fail(
            f"{subject} 的 {MANIFEST_KEY_PARAM_SCHEMA_VERSION} 只收整数 "
            f"{PARAM_SCHEMA_VERSION}（实际 {value!r}）——参数 schema 是版本化契约；"
            "新版本要先有读取方，不能按旧规则解释新契约。"
        )
    return value


def _parse_ignored_params(payload: Mapping[str, Any], *, subject: str) -> dict[str, str]:
    """`ignored_params`：名字 → **用户可读原因**；每格都是外部输入，逐格校验。

    - 键不在 ⇒ 空映射（老货单不受影响）；
    - 键在就必须是对象；
    - 名字必须是非空字符串；
    - 原因必须是**非空白字符串**——它是上屏给用户看的那句话，空串等于没解释
      （判据用 `trim_text`：与"显示名"那一格同一套空白定义，别另立一把尺）。
    """
    if MANIFEST_KEY_IGNORED_PARAMS not in payload:
        return {}
    raw = payload[MANIFEST_KEY_IGNORED_PARAMS]
    if not isinstance(raw, Mapping):
        _fail(
            f"{subject} 的 {MANIFEST_KEY_IGNORED_PARAMS} 必须是对象"
            f"（参数名 → 用户可读原因），实际是 {type(raw).__name__}"
        )
    reasons: dict[str, str] = {}
    for name, reason in raw.items():
        if not isinstance(name, str) or not name:
            _fail(
                f"{subject} 的 {MANIFEST_KEY_IGNORED_PARAMS} 里有非字符串/空名字：{name!r}"
                "——键是参数名，必须是非空字符串。"
            )
        if not isinstance(reason, str) or trim_text(reason) == "":
            _fail(
                f"{subject} 的 {MANIFEST_KEY_IGNORED_PARAMS}[{name!r}] 原因必须是"
                f"**非空字符串**，实际是 {reason!r}——这句话要原样上屏给用户看，"
                "空着等于没解释。"
            )
        reasons[name] = reason
    return reasons


def _parse_param_spec(
    name: Any, raw: Any, *, subject: str, declaration_order: int
) -> ParamSpec:
    """货单里一个参数的声明 → `ParamSpec`。

    P-461-B：`schema` 块与绑定同级。schema 里的 `min`/`max`（number/seed）与
    `options`（enum）是**执行边界的第二个来路**——顶层没写就取 schema；两边都写
    且不一致就加载期拒收（同一件事两个答案＝静默）。`step` 只作控件粒度，
    **不参与执行边界**（0.92 / 2.07 不是 0.1 的整数倍，但它们是合法值）。
    """
    where = f"{subject} 的参数 {name!r}"
    if not isinstance(raw, Mapping):
        _fail(
            f"{where} 的声明必须是对象，实际是 {type(raw).__name__}——{SPEC_SHAPE_HINT}"
        )
    _reject_unknown_keys(raw, SPEC_KEYS, subject=where)
    schema: ParamSchema | None = None
    if SPEC_KEY_SCHEMA in raw:
        try:
            schema = parse_param_schema_block(
                raw[SPEC_KEY_SCHEMA],
                where=f"{where} 的 {SPEC_KEY_SCHEMA}",
                declaration_order=declaration_order,
            )
        except ParamSchemaError as error:
            _fail(str(error))
    minimum = _optional_bound(raw, SPEC_KEY_MIN, where=where)
    maximum = _optional_bound(raw, SPEC_KEY_MAX, where=where)
    allowed = _optional_allowed(raw, where=where)
    if schema is not None:
        minimum, maximum = _merge_numeric_bounds(
            minimum, maximum, schema=schema, where=where
        )
        allowed = _merge_allowed(allowed, schema=schema, where=where)
    return ParamSpec(
        spots=_parse_spots(raw, where=where),
        minimum=minimum,
        maximum=maximum,
        allowed=allowed,
        schema=schema,
    )


def _merge_numeric_bounds(
    minimum: float | None,
    maximum: float | None,
    *,
    schema: ParamSchema,
    where: str,
) -> tuple[float | None, float | None]:
    """顶层边界与 schema 边界的合并：缺一个取 schema，两个不一样就拒收。

    Why 只对 number/seed 做：enum 的执行边界是 `options` 值集，数值上下限对它没有
    意义；其他控件（boolean/text/media/未知）更不该有数值边界。
    """
    if schema.control not in (CONTROL_NUMBER, CONTROL_SEED):
        if minimum is not None or maximum is not None:
            _fail(
                f"{where} 的 control={schema.control!r} 不适用数值边界 min/max——"
                "schema 与顶层各写一份边界只该出现在 number/seed 上。"
            )
        return minimum, maximum
    declared_minimum = schema.minimum
    declared_maximum = schema.maximum
    if minimum is None:
        minimum = declared_minimum
    elif declared_minimum is not None and minimum != declared_minimum:
        _fail(
            f"{where} 的 min={minimum!r}（顶层）与 schema.min="
            f"{declared_minimum!r} 不一致——同一件事两个答案，加载期拒收。"
        )
    if maximum is None:
        maximum = declared_maximum
    elif declared_maximum is not None and maximum != declared_maximum:
        _fail(
            f"{where} 的 max={maximum!r}（顶层）与 schema.max="
            f"{declared_maximum!r} 不一致——同一件事两个答案，加载期拒收。"
        )
    return minimum, maximum


def _merge_allowed(
    allowed: tuple[str, ...] | None, *, schema: ParamSchema, where: str
) -> tuple[str, ...] | None:
    """顶层 `allowed` 与 schema `options` 的合并：缺一个取 schema，两个不一样就拒收。

    比较用**集合**：两处声明的顺序可以不同（展示顺序归 `options`，执行只关心值集），
    但值集本身必须一致——否则"界面能选的档"与"后端放行的档"会漂开。
    """
    if schema.options is None:
        return allowed
    derived = tuple(option.value for option in schema.options)
    if allowed is None:
        return derived
    if set(allowed) != set(derived):
        _fail(
            f"{where} 的 allowed={list(allowed)} 与 schema.options 的 value 集 "
            f"{list(derived)} 不一致——界面能选的档与后端放行的档必须是同一套。"
        )
    return allowed


def _parse_spots(raw: Mapping[str, Any], *, where: str) -> tuple[LandingSpot, ...]:
    """落点的两种写法都收：

    - 单点 `{"node": …, "input": …}` ⇒ 归一成 1 元组（**老货单不用改写**）；
    - 多点 `{"spots": [{"node": …, "input": …}, …]}` ⇒ 照写的顺序收成元组。

    ★ 两套写法**混用**要拒：同一格里既有 `node`/`input` 又有 `spots`，"哪个算数"没有答案
    ——合并还是覆盖都得靠猜，而猜错就是静默（本模块的老对头）。
    """
    if SPEC_KEY_SPOTS in raw:
        # `index` 也是**落点级**的键：跟 `spots` 并列写会被静默忽略（每个落点各带各的
        # 下标），所以它与 node/input 同属"混用"那一格，一并拒。
        mixed = [
            key for key in (SPEC_KEY_NODE, SPEC_KEY_INPUT, SPEC_KEY_INDEX) if key in raw
        ]
        if mixed:
            _fail(
                f"{where} 把两套写法混在一格里了（{mixed} ＋ {SPEC_KEY_SPOTS}）——"
                f"单点写 {LANDING_SHAPE_HINT}，多点写 "
                f'{{"{SPEC_KEY_SPOTS}": [{LANDING_SHAPE_HINT}, …]}}，二选一。'
            )
        raw_spots = raw[SPEC_KEY_SPOTS]
        if not isinstance(raw_spots, (list, tuple)):
            # `str` 本来就不是 list/tuple，所以这一格只判"是不是数组"；字符串的
            # 专属解释放在下面，不混进通用文案。死代码不留。
            if isinstance(raw_spots, str):
                # 这句解释**只对字符串成立**（它可迭代，不收住会被切成一个字符一个"落点"）；
                # 对 dict / int / None 说这句就是把人往错的方向领。解释按**实际收到的
                # 那种类型**分岔。
                _fail(
                    f"{where} 的 {SPEC_KEY_SPOTS} 必须是落点数组（至少 1 个），"
                    f"实际是字符串 {raw_spots!r}——别写成字符串：它可迭代，"
                    "会被切成一个字符一个落点。"
                )
            _fail(
                f"{where} 的 {SPEC_KEY_SPOTS} 必须是落点数组（至少 1 个），"
                f"实际是 {type(raw_spots).__name__}：{raw_spots!r}"
                f"——数组里每个元素是一处落点 {LANDING_SHAPE_HINT}。"
            )
        if not raw_spots:
            _fail(
                f"{where} 的 {SPEC_KEY_SPOTS} 是空的——一个参数至少要有一个落点，"
                "否则它没有去处＝静默丢弃。"
            )
        return tuple(
            _parse_spot(item, where=f"{where} 的第 {index} 个落点")
            for index, item in enumerate(raw_spots, start=1)
        )
    return (
        LandingSpot(
            node_id=_required_text(raw, SPEC_KEY_NODE, where=where),
            input_name=_required_text(raw, SPEC_KEY_INPUT, where=where),
            item_index=_optional_index(raw, where=where),
        ),
    )


def _parse_spot(item: Any, *, where: str) -> LandingSpot:
    """`spots` 数组里的一格 → `LandingSpot`（逐格校验，位置要写进文案里）。"""
    if not isinstance(item, Mapping):
        _fail(f"{where} 必须是对象 {LANDING_SHAPE_HINT}，实际是 {type(item).__name__}")
    _reject_unknown_keys(item, SPOT_KEYS, subject=where)
    return LandingSpot(
        node_id=_required_text(item, SPEC_KEY_NODE, where=where),
        input_name=_required_text(item, SPEC_KEY_INPUT, where=where),
        item_index=_optional_index(item, where=where),
    )


def _optional_index(mapping: Mapping[str, Any], *, where: str) -> int | None:
    """可空的「取第 N 项」下标：键不在就是 `None`（整个值照写）；在就必须是 0 基整数。

    Why 布尔/浮点要单独挡：JSON 的 `true` 到了 Python 是 `True`（`isinstance(True, int)`
    成立），`1.0` 也是数字——不挡的话 `"index": true` 会静默变成下标 1，`1.0` 会被
    拿去索引列表时抛一个跟货单毫无关系的 `TypeError`。两种都属于同一个静默。
    """
    if SPEC_KEY_INDEX not in mapping:
        return None
    value = mapping[SPEC_KEY_INDEX]
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(
            f"{where} 的 {SPEC_KEY_INDEX} 必须是 0 基整数下标，实际是 {value!r}"
            "——它是列表下标（第 0 项＝第一张），布尔与浮点都不收。"
        )
    if value < 0:
        _fail(
            f"{where} 的 {SPEC_KEY_INDEX} 不能是负数：{value!r}"
            "——本规则只认 0 基非负下标（第 0 项＝第一张）。"
        )
    return value


def _reject_unknown_keys(mapping: Mapping[str, Any], allowed: tuple[str, ...], *, subject: str) -> None:
    """不认识键就抛，**不许静默跳过**。

    Why 这条不是洁癖：`min` 写成 `minimum`（顺着 `ParamSpec` 的字段名写）或 `params`
    写成 `param`，都是极易发生的笔误，而漏读它们的后果是**静默**的——边界没声明上 ⇒
    越界值一路提交到云端，而云端**未必报错、可能悄悄改尺寸出片**。当场报错，
    笔误就活不过一秒。
    """
    unknown = [key for key in mapping if key not in allowed]
    if unknown:
        _fail(
            f"{subject} 里有多余的键 {unknown}——这个位置只认 {list(allowed)}。"
            "（漏读一个声明的后果是静默的：边界没声明上，越界的值云端可能悄悄改尺寸出片。）"
        )


def _optional_text(payload: Mapping[str, Any], key: str, *, subject: str) -> str | None:
    """可空的字符串字段：键不在就是 `None`；在就必须是字符串。"""
    if key not in payload:
        return None
    value = payload[key]
    if not isinstance(value, str):
        _fail(f"{subject} 的 {key} 必须是字符串，实际是 {value!r}")
    return value


def _optional_bool(payload: Mapping[str, Any], key: str, *, subject: str) -> bool:
    """可空的布尔字段：键不在就是 `False`；在就必须是**真布尔**。

    Why 不收 JSON 的 `1` / `0`：它们在 Python 里是 int，静默当成 `True` / `False`
    会让"用户以为每次换种子、其实一直固定"这种缺陷重新长出来——那正是 P-361 本身。
    """
    if key not in payload:
        return False
    value = payload[key]
    if not isinstance(value, bool):
        _fail(
            f"{subject} 的 {key} 必须是布尔（true / false），实际是 {value!r}"
            "——JSON 的 1 / 0 不是布尔，会被静默读成相反语义。"
        )
    return value


def _required_text(mapping: Mapping[str, Any], key: str, *, where: str) -> str:
    """必填的非空字符串字段（`node` / `input`）。"""
    if key not in mapping:
        _fail(f"{where} 缺 {key}——{SPEC_SHAPE_HINT}")
    value = mapping[key]
    if not isinstance(value, str) or not value:
        _fail(f"{where} 的 {key} 必须是非空字符串，实际是 {value!r}——{SPEC_SHAPE_HINT}")
    return value


def _optional_bound(mapping: Mapping[str, Any], key: str, *, where: str) -> float | None:
    """可空的数值边界：键不在就是"没声明"；在就必须是**数字**。

    Why 布尔要单独挡：JSON 的 `true` 到了 Python 是 `True`，而 `isinstance(True, int)`
    在 Python 里是成立的——不挡的话 `"min": true` 会静默变成下限 1。
    """
    if key not in mapping:
        return None
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(
            f"{where} 的 {key} 必须是数字，实际是 {value!r}——布尔不算数字"
            "（JSON 里 true/false 写成数字才是有意的边界）；不要这个边界就整个键别写。"
        )
    return value


def _optional_allowed(mapping: Mapping[str, Any], *, where: str) -> tuple[str, ...] | None:
    """可空的取值表：必须是**字符串数组**。

    Why 单独挡字符串：JSON 里 `"allowed": "1280x720"` 看着像"就一个值"，但字符串是可迭代的
    ——不挡的话它会被切成一个字符一个字符的"取值表"，然后所有值都判越界，错得离谱又难查。
    """
    if SPEC_KEY_ALLOWED not in mapping:
        return None
    raw = mapping[SPEC_KEY_ALLOWED]
    if not isinstance(raw, (list, tuple)) or isinstance(raw, str):
        _fail(f"{where} 的 {SPEC_KEY_ALLOWED} 必须是字符串数组，实际是 {raw!r}")
    values = tuple(raw)
    if not all(isinstance(item, str) for item in values):
        _fail(f"{where} 的 {SPEC_KEY_ALLOWED} 里必须全是字符串，实际是 {values!r}")
    return values


# ── 落点与边界 ──────────────────────────────────────────────────────────


def _resolve_landings_with_legacy_fallback(
    name: str,
    spec: ParamSpec | None,
    legacy_spec: ParamSpec | None,
    api: Mapping[str, Any],
    *,
    workflow_id: str,
) -> tuple[tuple[LandingSpot, ...], ParamSpec | None]:
    """主落点优先；主落点不存在且货单声明了同名 `legacy_params` 时回退一次。

    返回 `(落点, 实际承载落点的声明)`：主落点成功时第二格是 `spec`（可能为
    `None`——键约定）；回退成功时是 `legacy_spec`。★ 回退只换**落点**，不代替
    主声明：值的边界/取值表仍由调用方按主 `spec` 校验（见 `inject`）。

    两段都失败 ⇒ 把**主落点原因**与 **legacy 落点原因**合并再抛——只报后者会
    让人以为货单只声明了 legacy，回盘上改错地方。
    """
    try:
        return (
            _resolve_landings(name, spec, api, workflow_id=workflow_id),
            spec,
        )
    except WorkflowLibraryError as primary_error:
        if legacy_spec is None:
            raise
        try:
            landings = _resolve_landings(
                name, legacy_spec, api, workflow_id=workflow_id
            )
        except WorkflowLibraryError as legacy_error:
            _fail(
                f"参数 {name!r} 的主落点与 {MANIFEST_KEY_FALLBACK_PARAMS} 回退都找不到："
                f"主落点原因：{primary_error}；"
                f"{MANIFEST_KEY_FALLBACK_PARAMS} 落点原因：{legacy_error}"
            )
        logger.warning(
            "参数 %r 的主落点缺失（%s）；按货单 %s 回退到 %s"
            "——旧用户工作流的兼容路径，新工作流不该走到这里。",
            name,
            primary_error,
            MANIFEST_KEY_FALLBACK_PARAMS,
            "、".join(
                f"节点 {spot.node_id!r} 的输入 {spot.input_name!r}"
                for spot in landings
            ),
        )
        return landings, legacy_spec


def _resolve_landings(
    name: str, spec: ParamSpec | None, api: Mapping[str, Any], *, workflow_id: str
) -> tuple[LandingSpot, ...]:
    """参数名 → **全部**落点；**任一个**找不到就抛（不许静默丢弃）。

    ★ 多点（"两处同写"）下错误文案要能看出**是哪个 spot** 没找到：两个落点
    坏了一个，人得一眼知道是哪个，否则就得自己猜（文案里带 `第 i/n 个落点`）。
    """
    if spec is not None:
        spots = spec.spots
        if len(spots) == 1:
            how = f"货单声明它落在节点 {spots[0].node_id!r} 的输入 {spots[0].input_name!r} 上"
        else:
            how = f"货单声明它落在 {len(spots)} 处：" + "、".join(
                f"节点 {spot.node_id!r} 的输入 {spot.input_name!r}" for spot in spots
            )
    else:
        node_id, input_name = _split_landing_key(name)
        spots = (LandingSpot(node_id, input_name),)
        how = f"货单没声明它，按键约定解析成 节点 {node_id!r} 的输入 {input_name!r}"
    for index, spot in enumerate(spots, start=1):
        reason = _missing_landing_reason(api, spot.node_id, spot.input_name)
        if reason is not None:
            which = "" if len(spots) == 1 else f"（第 {index}/{len(spots)} 个落点）"
            _fail(
                f"参数 {name!r} 找不到落点{which}：{how}；{reason}"
                f"——参数注入不许静默丢弃：丢一个参数，"
                f"用户以为改了、其实没改。工作流 {workflow_id!r} 的节点：{sorted(str(k) for k in api)}"
            )
    return spots


def _split_landing_key(name: str) -> tuple[str, str]:
    """键约定：`"<节点id>.<输入名>"` → 两半；切不出来就抛。

    按**第一个**点切（`str.partition`）：节点 id 是服务端生成的那一串（不含点），
    输入名这一侧才可能是自由文本——所以点留给输入名那一半。

    ★ 不做 trim：这个名字就是**约定本身**，宽松解析（去空格之类）只会把拼错的名字
    "救"成一个看起来生效、实际落到别处的写入。
    """
    node_id, separator, input_name = name.partition(LANDING_SEPARATOR)
    if not separator or not node_id or not input_name:
        _fail(
            f"参数 {name!r} 找不到落点：货单没声明它，键约定要求参数名写成"
            '「<节点id>.<输入名>」（例：3.steps），而这个名字切不出两半'
            "——参数注入不许静默丢弃。"
        )
    return node_id, input_name


def _missing_landing_reason(api: Mapping[str, Any], node_id: str, input_name: str) -> str | None:
    """落点缺在哪，说清楚；**落点成立才返回 `None`**。

    要求输入名**本来就存在**：往一个不存在的输入上写值是同一个静默的另一半——服务端
    要么忽略它、要么报个跟参数名毫无关系的错。列出现有输入名，`step` / `steps` 这类
    笔误才能一眼看出来。
    """
    node = api.get(node_id)
    if node is None:
        return f"工作流里没有节点 {node_id!r}"
    if not isinstance(node, Mapping):
        return f"节点 {node_id!r} 不是对象（实际是 {type(node).__name__}）"
    inputs = node.get(NODE_KEY_INPUTS)
    if not isinstance(inputs, Mapping):
        return f"节点 {node_id!r} 没有可用的 {NODE_KEY_INPUTS}（实际是 {type(inputs).__name__}）"
    if input_name not in inputs:
        return (
            f"节点 {node_id!r} 的 {NODE_KEY_INPUTS} 里没有 {input_name!r}"
            f"（现有输入：{sorted(str(key) for key in inputs)}）"
        )
    return None


# ── 第 N 项（列表参数只取一项；fl2v）────────────────────────────────


def _select_indexed_item(spot: LandingSpot, value: Any) -> tuple[bool, Any]:
    """落点要的值：`(有没有这一项, 值)`。

    - `item_index is None` ⇒ 整个值原样（老语义，一个字节都不改）；
    - 列表/元组 ⇒ 取第 N 项（**0 基**）；越界 ⇒ 没有这一项；
    - 标量 ⇒ 只当"只有第 0 项"：引擎对单元素列表会解包成字符串
      （`comfyui_engine._reference_params`），所以 `"a.png"` 必须是合法的第 0 项；
    - `None` ⇒ 没有这一项（防御：外部载荷给了个 null 时不许把它写进 LoadImage）。

    ★ 不把字符串当序列：`value[0]` 会取到第一个字符，那是把文件名拆成字母的静默错。
    """
    if spot.item_index is None:
        return True, value
    if value is None:
        return False, None
    if isinstance(value, (list, tuple)):
        if spot.item_index < len(value):
            return True, value[spot.item_index]
        return False, None
    if spot.item_index == 0:
        return True, value
    return False, None


def _reject_extra_indexed_items(
    name: str, value: Any, spec: ParamSpec | None, *, workflow_id: str
) -> None:
    """**全部**落点都带 `item_index` 时，列表比声明的下标还长 ⇒ 响亮失败。

    Why：多出来的项没有任何落点，静默丢掉就是"用户给了图、实际没用上"。
    （若同一声明里还有**不带** `item_index` 的落点，它收整个列表，就没有"多出来"可言。）
    """
    if spec is None or not spec.spots:
        return
    if any(spot.item_index is None for spot in spec.spots):
        return
    indexes = [spot.item_index for spot in spec.spots if spot.item_index is not None]
    if not isinstance(value, (list, tuple)):
        return
    declared = max(indexes) + 1
    if len(value) <= declared:
        return
    _fail(
        f"参数 {name!r} 带了 {len(value)} 项，而货单只声明了前 {declared} 项的去处"
        f"（下标 0…{max(indexes)}）——多出来的 {len(value) - declared} 项没有落点，"
        f"不许静默丢弃。工作流 {workflow_id!r} 的这份货单要么补落点，要么调用方少给几项。"
    )


def _drop_links_to_node(api: dict[str, Any], source_node_id: str) -> None:
    """摘掉所有指向 `source_node_id` 的连线（提交格式里形如 `[节点id, 输出序号]`）。

    Why 只摘连线、不删节点：保留工作流快照的其余部分（货单落点仍指向那个
    `LoadImage.image`，下次带图时还能再写）；孤立节点在 ComfyUI 里既不校验也不执行
    ——`execution.py` 的 `validate_prompt` 只从输出节点递归 `validate_inputs`。
    """
    for node in api.values():
        if not isinstance(node, Mapping):
            continue
        inputs = node.get(NODE_KEY_INPUTS)
        if not isinstance(inputs, Mapping):
            continue
        for input_name, value in list(inputs.items()):
            if (
                isinstance(value, list)
                and len(value) == 2
                and value[0] == source_node_id
            ):
                del inputs[input_name]


# 字符串转不成有限数字时的哨兵（`None` 不行：值本身可能就是 None，而 None 也走同一句报错）。
_NOT_A_NUMBER: Final = object()


def _comparison_operand(candidate: Any) -> Any:
    """比较用操作数：数字字符串 → 有限数字；**其余类型原样返回**（交给 `<` 判）。

    返回 `_NOT_A_NUMBER` 只表示"这是个字符串、但不是有限数字"（NaN/Infinity 同样拒收）。

    Why 收数字字符串（D-08）：卡链把数字参数**一律以字符串**送进来
    （`web/src/canvas/cardParams.ts` 的"暗雷 #2"：`duration` / `layers` / `width`
    都是这一形），而货单的 `min`/`max` 是数字。不收这一格，manifest 一写边界，
    整次生成就会被判成 `workflow-unusable`——于是边界只能活在 UI 本地，服务端
    形同虚设。这里只把**比较用的那份**转成数字；注入值本身原样保留（见
    `inject` 的写回），所以不是"静默改值"。

    Why 非字符串原样返回：直接拿值和边界比 `<`（`Decimal`/`Fraction` 这类
    非 JSON 面的数值类型也能工作）；把类型面收成 int/float 反而是一次回归。
    真的比不了（`None`／list 等）由调用方的 `TypeError` 兜成同一句
    `WorkflowLibraryError`。

    先试 `int()` 再试 `float()`：整数串走整数（大数不丢精度），小数/指数走浮点。
    """
    if isinstance(candidate, str):
        try:
            number: int | float = int(candidate)
        except ValueError:
            try:
                number = float(candidate)
            except ValueError:
                return _NOT_A_NUMBER
        if isinstance(number, float) and (
            # 不用 `math.isfinite`：三条判据等价且不引新依赖。
            number != number  # NaN
            or number == float("inf")
            or number == float("-inf")
        ):
            return _NOT_A_NUMBER
        return number
    if isinstance(candidate, float) and (
        candidate != candidate or candidate == float("inf") or candidate == float("-inf")
    ):
        # NaN/Infinity 的 `<`/`>` 恒为假——放过去等于所有边界都不设防，按"比不了"拒。
        return _NOT_A_NUMBER
    return candidate


def _require_integral_value(value: Any, *, where: str) -> None:
    """integer/seed 的值必须是整数**值**，且字符串写法与视图同一把尺。

    Why 不直接用 `int(text)` 判：Python 的 `int()` 认 `"+5"`、`" 5"`、`"1_0"`
    这些写法，而视图侧 `parse_decimal_integer_text` 不认——两把尺不一致时，
    "界面能显示、提交却被拒"（或反过来）会在真机上才暴露。这里只认：
    整数（非布尔）、无小数部分的有限浮点、或**十进制 ASCII 整数字符串**。
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return
    if (
        isinstance(value, float)
        and value == value
        and value not in (float("inf"), float("-inf"))
        and value.is_integer()
    ):
        return
    if isinstance(value, str) and parse_decimal_integer_text(value) is not None:
        return
    _fail(
        f"{where} 的值 {value!r} 不是整数——schema 声明了 integer（或这是 seed 控件）；"
        "字符串只认十进制 ASCII 整数（如 \"5\"），拒绝 \"+5\" / \" 5\" / \"1_0\" / \"5.0\"；"
        "本模块不静默取整/夹取。"
    )


def _require_within_bounds(
    name: str, value: Any, spec: ParamSpec | None, *, landings: tuple[LandingSpot, ...]
) -> None:
    """有声明才校验；越界**在写进去之前**就抛。

    ★ 为什么不能指望云端拦：**尺寸越界时云端未必报错，可能悄悄改尺寸出片**
    ——那是"不报错的错"，等发现时片子已经出来了。所以边界得在本地先拦。

    货单**没声明边界**的 ⇒ **不校验**（我们不知道边界，不发明）。

    ★ **数字字符串照数字比较**（D-08）：卡链把数字参数一律送成字符串，
    而货单的 `min`/`max` 是数字（`_optional_bound` 只收数字，这一格不放松）——
    比较时把两边都归一到数字，**注入值本身原样保留**（不静默改值）。

    多点时边界只有一份（它是**参数级**的，见 `ParamSpec`）——文案把落点全列出来，
    人才能对上"是哪个参数、落在哪几处"。
    """
    if spec is None:
        return
    where = f"参数 {name!r}（落点 " + "、".join(
        f"节点 {spot.node_id!r} 的输入 {spot.input_name!r}" for spot in landings
    ) + "）"

    if spec.allowed is not None and value not in spec.allowed:
        _fail(
            f"{where} 的值 {value!r} 不在货单声明的取值表里：{'、'.join(spec.allowed)}"
            "——云端未必报错、可能悄悄改尺寸出片，所以本地先拦。"
        )
    if spec.minimum is None and spec.maximum is None:
        return
    if isinstance(value, bool):
        # Why 单独挡：`isinstance(True, int)` 在 Python 里成立，`True < 0.1` 也照常算——
        # 不挡的话 `"megapixels": true` 会静默写进节点。布尔不是数字（JSON 的 true/false
        # 是另一套语义），声明了数值边界的参数收到它必须响亮失败。
        _fail(
            f"{where} 的值 {value!r} 是布尔——声明了数值边界，布尔不是数字"
            "（JSON 里 true/false 与 1/0 不是同一件事）。"
        )
    # P-461-B 硬约束 4：后端只认 min/max ＋ integer；step 不是值网格。
    # integer 为真（或 seed 控件本身）时，非整数值响亮失败——不取整、不夹取。
    if spec.schema is not None and (
        spec.schema.control == CONTROL_SEED
        or (spec.schema.control == CONTROL_NUMBER and spec.schema.integer)
    ):
        _require_integral_value(value, where=where)

    comparable_value = _comparison_operand(value)
    comparable_minimum = (
        None if spec.minimum is None else _comparison_operand(spec.minimum)
    )
    comparable_maximum = (
        None if spec.maximum is None else _comparison_operand(spec.maximum)
    )
    uncomparable = (
        comparable_value is _NOT_A_NUMBER
        or (spec.minimum is not None and comparable_minimum is _NOT_A_NUMBER)
        or (spec.maximum is not None and comparable_maximum is _NOT_A_NUMBER)
    )
    below = above = False
    if not uncomparable:
        try:
            below = spec.minimum is not None and comparable_value < comparable_minimum
            above = spec.maximum is not None and comparable_value > comparable_maximum
        except TypeError:
            # 值/边界有一边根本不是可比较的数字（`None`／list／dict…）——比较会
            # 在这里抛裸 TypeError；收成 WorkflowLibraryError（D-08 的"响亮"那半）。
            uncomparable = True
    if uncomparable:
        # 这是**没穿衣服的**异常（`<` 比较抛的裸 TypeError），调用方按本模块
        # catch 会漏掉。收成 WorkflowLibraryError 并说清是"声明了边界、值却不是
        # 有限数字"（D-08：数字字符串算数字）。
        message = (
            f"{where} 的值 {value!r} 没法比大小（货单声明 min={spec.minimum!r}, "
            f"max={spec.maximum!r}）：声明了数值边界，值和边界都必须能当有限数字用"
            "（本模块不做隐式类型转换——数字字符串按数字比较，其余一律拒）。"
        )
        logger.error(message)
        raise WorkflowLibraryError(message)

    # 闭区间（"允许到"）：等于上下限放行——与 `allowed` 那条等号语义一致。
    if below or above:
        _fail(
            f"{where} 的值 {value!r} 越界：货单声明 min={spec.minimum!r}, max={spec.maximum!r}"
            "——云端未必报错、可能悄悄改尺寸出片，所以本地先拦。"
        )


# ── 抛错 ────────────────────────────────────────────────────────────────


def _fail(message: str) -> NoReturn:
    """按本模块惯例：**先记日志再抛**（工程规范第 7 条：禁止静默失败）。

    Why 收成一个函数：本模块的失败面不小（格式 / 落点 / 边界 / 货单形状），
    每一处都手写一遍"logger.error + raise"迟早会漏一处——漏掉的那处就是静默失败。
    """
    logger.error(message)
    raise WorkflowLibraryError(message)


def _fail_workflow_id(message: str) -> NoReturn:
    """与 `_fail` 同一条规矩，只是异常换成「改个名就能解决」的那一格。

    Why 另起一个函数而不是给 `_fail` 加参数：`_require_workflow_id` 的三处失败
    都是「id 只能当文件名」这一件事，调用点写同一个名字才看得出它们同族。
    """
    logger.error(message)
    raise WorkflowIdError(message)


# ══════════════════════════════════════════════════════════════════════
# 写库：原子建名 ＋ 写内容（D-01）
# ══════════════════════════════════════════════════════════════════════
#
# 这一节是 `WorkflowLibrary.save` 的实现面，落在文件**末尾**：`save` 方法本身
# 只能落在类尾，配套的建名／暂存函数随之集中在这里。
#
# ## 原子性从哪来
#
# 用 `os.link` 拿「建不出来就是重名」的语义；退避循环见
# `_claim_unique_workflow_file` 与 `MAX_UNIQUE_WORKFLOW_INDEX`。**内容先就位**：
#
#   Path.write_bytes(临时名)   ← 完整内容先写到同目录的临时名（读者看不见）
#   os.link(临时名, 候选名)    ← 主路：同卷硬链接，EEXIST＝这个名字被占了
#   os.open(候选名, O_EXCL)    ← 回退：盘不支持硬链接时，先占名后写内容
#
# ★ 为什么不能「先占名、后写内容」：占名之后、内容写完之前，并发读者会看到
# 空文件/半截文件。D-01 跑过（两进程同导，且路由写完自己那份后立刻
# `list_workflows()`）：10 跑 4 红，错在 JSON 解码读到对端的空占位。link 发布
# 把「名字出现」与「内容完整」并成一个原子事件——读者要么看不到这个名字、
# 要么看到完整内容。
#
# **不先 `Path.exists()` 看一眼**：看一眼与写下去之间别人也能看同一眼，两个写者
# 会同时选中同一个名字——那正是 D-01 的丢文件窗口。`link`/`O_EXCL` 是内核级的
# 「建不出来就是重名」，只有一个赢家。

import errno  # noqa: E402  — 本节新增件一律落在文件末尾（见本节头）
import secrets  # noqa: E402


class WorkflowIdError(WorkflowLibraryError):
    """`workflow_id` 过不了「只能是文件名」那道闸（D-01 补的子类）。

    Why 单立这一格：`save` 会把「改个名就能解决」与「盘写不进去」两种失败一起交给
    路由，而路由该回不同的码（400 改名提示 vs 500 内部错）。共用基类时路由只能按
    文案猜；子类让那条分岔有一个**说得出口的判据**（对文件名问题回 400）。

    ★ 定义在文件末尾而不是基类旁边：本类在被调用前早就装载完毕，放末尾不影响任何
    运行时解析。
    """


# 重名退避的上界：候选名从原名起，依次 `<词干>-1` … `<词干>-9999`。
# ★ 本常量是**唯一一份**（D-08）：路由层已改为从这里 import，
# 不再自持同名副本——建名只有 `_claim_unique_workflow_file` 这一条路。
MAX_UNIQUE_WORKFLOW_INDEX: Final = 9999

# 新建文件的权限位（实际权限还会被进程 umask 收；Windows 忽略该参数）。
CREATED_WORKFLOW_FILE_MODE: Final = 0o666

# `os.link` 撞上这些错误时视为「这个盘不支持硬链接 / 不同卷」⇒ 退到 O_EXCL：
# - `EXDEV`：跨卷（Windows 的 WinError 17「不是同一个磁盘」也映射到它）；
# - `ENOTSUP` / `EOPNOTSUPP`：文件系统不支持硬链接；
# - `EPERM` / `EACCES`：部分网络盘/容器把硬链接权限关掉；
# - `EINVAL`：部分 FUSE/FAT 对 link 回「参数无效」。
# 除此之外的 `OSError`（磁盘满、目录不存在…）**不**回退：回退也救不了，照实报。
_HARDLINK_UNSUPPORTED_ERRNOS: Final = frozenset(
    {
        errno.EXDEV,
        errno.ENOTSUP,
        getattr(errno, "EOPNOTSUPP", errno.ENOTSUP),
        errno.EPERM,
        errno.EACCES,
        errno.EINVAL,
    }
)

# 写盘临时名的前后缀。★ 名字里**不许**出现 `.tmp`／`.part` 一族：D-01 的接缝
# 红测把这类名字判成「写盘临时件没清干净」
# （`tests/seam/test_d01_workflow_library_import_race.py` 的 `_TEMP_NAME_MARKERS`）；
# 它同时要求目录里**恰好**只剩 `w.json` 与 `w-1.json`，所以临时件必须清掉。
WORKFLOW_STAGING_PREFIX: Final = ".import-"
WORKFLOW_STAGING_SUFFIX: Final = ".pending"

# 暂存名随机段的字节数：64 位足以让并发写者各拿各的名字；真正的唯一性判据仍是
# `O_EXCL`（撞名只会重试，不会覆盖）。
WORKFLOW_STAGING_RANDOM_BYTES: Final = 8

# 连续撞名的重试上限：连撞 16 次说明盘上有人在摆同名文件，响亮失败而不是死循环。
WORKFLOW_STAGING_ATTEMPTS: Final = 16


def _create_staging_file(root: Path) -> Path:
    """在库目录里原子建一个**唯一**的暂存名；回它的路径（内容随后再写）。

    ★ Why 不用 `tempfile.mkstemp`（D-09）：`mkstemp` 在 POSIX 上按
    `0600` 建文件（安全默认）。主路 `os.link` 发布的是**同一个 inode**，权限会
    一起带走 ⇒ 导入进库的工作流变成「只有属主可读」，与常规文件创建语义
    `0666 & ~umask` 不符（Windows 没有 POSIX 权限位，不受影响）。

    ★ 这里用 `os.open(..., O_CREAT|O_EXCL|O_WRONLY, CREATED_WORKFLOW_FILE_MODE)`：
    权限由**内核按进程 umask** 落成 `0666 & ~umask`，与「先读 umask 再 chmod」
    等价，但**不用临时把进程级 umask 置 0**——`os.umask()` 是全局状态，那种读法
    跨线程有窗口（本模块会被 `asyncio.to_thread` 的多个线程并发调用）。
    `O_EXCL` 同时承担唯一性：撞名就换一个随机段重试，绝不覆盖先到者。
    """
    for _ in range(WORKFLOW_STAGING_ATTEMPTS):
        staged = root / (
            f"{WORKFLOW_STAGING_PREFIX}{secrets.token_hex(WORKFLOW_STAGING_RANDOM_BYTES)}"
            f"{WORKFLOW_STAGING_SUFFIX}"
        )
        try:
            descriptor = os.open(
                staged,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                CREATED_WORKFLOW_FILE_MODE,
            )
        except FileExistsError:
            continue  # 随机段撞上了盘上已有的名字 ⇒ 换一个再来
        except OSError as error:
            _fail(
                f"工作流库建不了写盘临时文件：{root}（{error}）——"
                "目录写不进去，这一发没有落盘。"
            )
        os.close(descriptor)
        return staged
    _fail(
        f"工作流库连续 {WORKFLOW_STAGING_ATTEMPTS} 次没抢到唯一暂存名：{root}"
        "——随机段有 64 位仍全撞上，盘上是不是有人摆了一批 "
        f"{WORKFLOW_STAGING_PREFIX}*{WORKFLOW_STAGING_SUFFIX}？"
    )


def _stage_workflow_content(root: Path, raw: bytes) -> Path:
    """把完整内容写到一个**同目录的临时名**上；发布之前读者看不见它。

    Why 临时名必须每个写者各一个：并发写者共用一个名字会让后建者把先建者的
    内容当成自己的；`_create_staging_file` 的随机段＋`O_EXCL` 保证唯一。

    ★ 走 `Path.write_bytes` 而不是 `os.write(fd)`：D-01 的接缝红测把栅栏打在
    `Path.write_bytes` 上（`self.parent == workflow_dir` 时报到），这是测试与实现
    之间**记录过的**落盘锚点（见该文件模块头注"确定性"一节）。
    """
    staged = _create_staging_file(root)
    try:
        staged.write_bytes(raw)
    except OSError as error:
        _discard_staged_content(staged)
        message = (
            f"工作流写盘失败：{staged}（{error}）——这一发没落成；"
            "临时文件会被清掉，目录里已有的工作流一个字节都没动。"
        )
        logger.error(message, exc_info=True)
        raise WorkflowLibraryError(message) from error
    return staged


def _discard_staged_content(staged: Path) -> None:
    """清掉写盘临时名（发布成功后它只是脚手架；失败时它是半截内容）。"""
    try:
        staged.unlink()
    except FileNotFoundError:
        return
    except OSError as error:
        logger.error(
            "工作流库清不掉写盘临时文件：%s（%s）——盘上会多一个临时件，请人工删除。",
            staged,
            error,
            exc_info=True,
        )


def _claim_unique_workflow_file(
    root: Path, stem: str, staged: Path, raw: bytes
) -> str | None:
    """把**已经写好的临时件**原子发布到一个没被用的名字；走满上界回 `None`。

    返回落盘的 `workflow_id`；此时内容已经完整（硬链接与临时件指向同一个
    inode，「名字出现」与「内容完整」是同一个原子事件）。候选次序：
    第 0 次是原名，第 n 次是 `<词干>-<n>`。

    ★ 主路与回退都**不调 `Path.exists()`**：
    - 主路 `os.link(staged, 候选)`：同一文件系统的硬链接，`FileExistsError` 即重名；
    - 回退 `os.open(候选, O_CREAT|O_EXCL|O_WRONLY)`：盘不支持硬链接时，先原子
      占名、再把内容写进去（这条路上并发读者可能看到半截——只在不支持硬链接的
      盘发生；主路没有这个窗口）。
    """
    hardlink_available = True
    for index in range(MAX_UNIQUE_WORKFLOW_INDEX + 1):
        workflow_id = stem if index == 0 else f"{stem}-{index}"
        path = root / f"{workflow_id}{WORKFLOW_FILE_SUFFIX}"
        if hardlink_available:
            try:
                os.link(staged, path)
                return workflow_id
            except FileExistsError:
                continue  # 这个名字被占了（赢家可能是别的进程）⇒ 退避下一个
            except OSError as error:
                if error.errno not in _HARDLINK_UNSUPPORTED_ERRNOS:
                    _fail(
                        f"工作流库原子建名失败：{path}（{error}）——"
                        "这一发没有落盘，目录里已有的文件一个字节都没动。"
                    )
                logger.warning(
                    "工作流库这个位置不支持硬链接（%s）——改走 O_EXCL 原子建名：%s",
                    error,
                    root,
                )
                hardlink_available = False
        try:
            descriptor = os.open(
                path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                CREATED_WORKFLOW_FILE_MODE,
            )
        except FileExistsError:
            continue
        except OSError as error:
            _fail(
                f"工作流库原子建名失败：{path}（{error}）——"
                "这一发没有落盘，目录里已有的文件一个字节都没动。"
            )
        os.close(descriptor)
        try:
            _write_claimed_workflow(path, raw)
        except BaseException:
            # ★ 只删自己刚占的那个名字；赢家/旧文件从来没被打开过。
            _discard_claimed_workflow(path)
            raise
        return workflow_id
    return None


def _write_claimed_workflow(path: Path, raw: bytes) -> None:
    """把内容写进**已经占住**的名字；失败收成本模块的异常（清理归 `save` 的调用点）。

    ★ 走 `Path.write_bytes` 而不是 `os.write(fd)`：D-01 的接缝红测把栅栏打在
    `Path.write_bytes` 上（"算完候选、落盘之前"那个窗口），这是测试与实现之间
    **记录过的**落盘锚点（见该文件模块头注"确定性"一节）。
    """
    try:
        path.write_bytes(raw)
    except OSError as error:
        message = (
            f"工作流写盘失败：{path}（{error}）——这一发没落成；"
            "自己占的那个名字会被清掉，同名的旧文件一个字节都没动。"
        )
        logger.error(message, exc_info=True)
        raise WorkflowLibraryError(message) from error


def _discard_claimed_workflow(path: Path) -> None:
    """写失败清理：**只删自己占住的那个名字**，赢家/旧文件一律不碰（D-01）。

    Why 用 unlink 而不是 truncate/覆盖：这个名字在写失败时还是空占位（内容没写
    进去或只写了半截）；删掉它，目录回到"这一发从未来过"的状态。旧文件从来没被
    打开过，所以"旧文件字节不变"是结构上成立的，不靠再检查一次。
    """
    try:
        path.unlink()
    except FileNotFoundError:
        return  # 自己刚建的，正常不会走到；真不在＝没有东西可删
    except OSError as error:
        logger.error(
            "工作流库清不掉自己占的名字：%s（%s）——盘上会留下半截文件，"
            "请人工删除；旧文件未被改动。",
            path,
            error,
            exc_info=True,
        )
