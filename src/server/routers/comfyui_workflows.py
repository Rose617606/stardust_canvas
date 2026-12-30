r"""comfyui 工作流清单与详情两条只读路由。

- `GET /api/comfyui/workflows`：200/500；可选 `agent_only`；返回 `{"workflows": [...]}`。
- `GET /api/comfyui/workflows/{workflow_id}`：200/404/500。

两条都不做工作区鉴权/角色门：只读本机工作流目录，后端没起也能列、能看。

条目固定七个键：`id`、`name`、`title`、`source`、`node_count`、`node_types`、
`agent_enabled`；清单与详情共用同一行组装函数。详情 id 不在库内回 404
`WORKFLOW_NOT_FOUND`；其余库层失败回 500 `INTERNAL_ERROR`。

本模块不提供精选/模板、id 编码、界面格式图字段、agent 名单文件读取、显示元数据
覆盖——这些属于产品裁剪，不是漏做。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from typing import Any, Final

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import JSONResponse, Response

logger = logging.getLogger(__name__)

# 库层那三样是**判据**（id 的闸 / 提交格式的闸 / 本体后缀），本文件多处要用：
# 在模块层借过来，就不必每处再写一份字面量（第二套判据）。
from engines.workflow_library import (  # noqa: E402
    WORKFLOW_FILE_SUFFIX,
    WorkflowIdError, WorkflowLibraryError,
    _require_submission_format,
    _require_workflow_id,
)

# `class_type` 那个键名从库层借：它是**提交格式的契约**（`src/engines/workflow_library.py` 的 `NODE_KEY_CLASS_TYPE`），
# 在这里再写一份字面量就是第二处判据。
from engines.workflow_library import (
    NODE_KEY_CLASS_TYPE,
    Workflow,
    WorkflowLibrary,
    WorkflowSummary,
)
from server.http_errors import error_response

router = APIRouter()

# ── 两条路径──

WORKFLOWS_PATH: Final = "/api/comfyui/workflows"
WORKFLOW_DETAIL_PATH: Final = WORKFLOWS_PATH + "/{workflow_id}"

# 清单的外层信封键（`return { workflows };`）。
WORKFLOWS_ENVELOPE_KEY: Final = "workflows"

# ── 条目那七个键（顺序 = 清单契约的组装顺序，见模块 docstring）──

KEY_ID: Final = "id"
KEY_NAME: Final = "name"
KEY_TITLE: Final = "title"
KEY_SOURCE: Final = "source"
KEY_NODE_COUNT: Final = "node_count"
KEY_NODE_TYPES: Final = "node_types"
KEY_AGENT_ENABLED: Final = "agent_enabled"

# ── 几个恒值 ──

# `source` 恒为字面量 `"user"`；另一个取值 `"template"` 依赖精选体系，本系统没有那套体系。
SOURCE_USER: Final = "user"

# ★ `agent_enabled` 由 agent 名单文件算。
# 前文实现时它是一个写死的常量（原 `AGENT_ENABLED = True`），理由是"本仓没有名单文件
# 这套体系"——**名单体系把那份名单真建起来了**，于是那一格改成读名单，常量撤掉
# （变更决定：受权变更；读侧实现见本文件 本次改动那一节）。

# `agent_only` 只认**精确**的 `"true"`：`"1"` / `"True"` / 空串 / 缺省
# 一律当假。写成真值判断（`if agent_only:`）就有三种输入分岔。
AGENT_ONLY_TRUE: Final = "true"

# 详情那一格的 404：码与句是**已定死**的（实现约定）——文件不在 / 超限 / JSON 坏
# 在库层收成同一个出口，措辞归一句（见本模块对应记录）。
WORKFLOW_NOT_FOUND_CODE: Final = "WORKFLOW_NOT_FOUND"
WORKFLOW_NOT_FOUND_MESSAGE: Final = "工作流不存在"


def _json_response(status_code: int, payload: dict[str, Any]) -> Response:
    """一份 JSON 响应 —— 编码口径**对齐 JS 的 `JSON.stringify`**（仅孤代理那一格不同）。

    Why 不用 Starlette 的 `JSONResponse`：它 render 的是
    `json.dumps(content, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")`
    （见 starlette 的 `responses.py`）。`ensure_ascii=False` 会让**孤代理码位**
    （JSON 转义 `\\ud800` 读出的那个 `str`）原样进 body，而 `str.encode("utf-8")` **编不出孤代理**
    ⇒ 500，`message` 仍是 Python 编解码器的错误信息（内部实现泄漏）。

    脚本侧不会如此：ES2019 的 well-formed `JSON.stringify` 会把孤代理**转义**为 `\\ud800`
    （**真跑 node 24.12.0**：`JSON.stringify({node_types:["\\ud800"]})` → `{"node_types":["\\ud800"]}`）。

    因此这里只加一格：`errors="backslashreplace"`。UTF-8 编不出的**仅孤代理**（合法码位全都编得出），
    于是这一格恰好等于 JS 的转义行为，而**其余字节与 `JSONResponse` 字节级相同**
    （同一份 `json.dumps` 参数、同一个 `separators`、同一个 media type）。

    ⚠️ 两条"不做"：不把孤代理**洗掉**（换 U+FFFD / 删掉都属于**改值**——值应照 JS 原样过线，
    要改的只是编码这一环）；不改 `ensure_ascii`（那会把中文也转义掉，白白换掉每一份体的字节）。

    ⚠️ 边界：本模块**三条**出网口都走这里；但 500 那一路是共用件 `error_response`
    （它自建 `JSONResponse`，仍是严格 UTF-8）——若哪天 500 的 message 带孤代理，它会炸。
    那是共用件的事，本文件只记录不碰（已记录）。
    """
    body = json.dumps(
        payload, ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":")
    ).encode("utf-8", errors="backslashreplace")
    return Response(content=body, status_code=status_code, media_type="application/json")


def _not_found() -> Response:
    """404 的体：`{code, message}`（本边界约定，与 `server/routers/asset_surface.py` 的 `_not_found` 同形）。

    ★ Why 合成一句：库层把"文件不在 / 超限 / JSON 坏"三类失败都收成
    `WorkflowLibraryError`，路由层无法区分。分开写会让"文件不在"那一格带出
    **服务端的绝对路径**（客户端拿到的是盘上坐标，不是它该改的东西）。合成一句是实话：
    客户端**该改的都是入参那个 id**。
    """
    return _json_response(
        404, {"code": WORKFLOW_NOT_FOUND_CODE, "message": WORKFLOW_NOT_FOUND_MESSAGE}
    )


def _js_sort_key(text: str) -> bytes:
    """JS 默认 `.sort()` 的比较键：`String(x)` 的 **UTF-16 码元序**。

    Why 不能直接 `sorted(...)`：JS 默认比较按**码元**、Python 按**码点**，两者在星平面
    字符上**恰好相反**（`"😀"` 的码元首元 `0xD83D` < `0xFFFF`，码点却 `0x1F600 > 0xFFFF`）。
    先编成 `utf-16-be` 再比字节，字节序即码元序（用 `le` 会在大端里翻掉高低字节，真跑 node 核过：
    `['ā','B'].sort()` → `["B","ā"]`）。

    ★ Why `errors="surrogatepass"`（后续补记）：孤代理**是合法的 JS 字符串内容**（JSON 转义
    `\\ud800` 读出来就是它），而 `str.encode("utf-16-be")` 默认**拒编** ⇒ 一条这样的 `class_type`
    曾把**整张清单**打成 500（检查记录 N5：库层那道闸只查"非空字符串"，管不到能否编码）。
    `surrogatepass` 让孤代理按它的**码元**编进去（`\\ud800` → `d8 00`）——这正是 JS 的排序键，
    于是排序口径在这一格也按 UTF-16 码元序。★ 这一处并非"加个保险"，而是**补全排序契约**：
    排序键不检查字符能否编码，孤代理照样按码元参与。

    ★ 同样按 UTF-16 码元序编码的另两处：`canvas/node_views.py` 的
    `js_sort_key_for_node_id` 与 `canvas/prewrite_normalize.py` 的 `_utf16_key`。
    三处同一判据。
    """
    return text.encode("utf-16-be", errors="surrogatepass")


def _node_types(api: Mapping[str, Any]) -> list[str]:
    """提交格式的节点类型表：**去重 ＋ 按 JS 码元序排序**。

    判据＝去重后按默认比较排序；映射到提交格式即各节点的 `class_type`。

    ★ 无需逐个 `class_type` 再判：库层 `_require_submission_format` 已保证
    每个顶层成员都是带**非空字符串** `class_type` 的节点对象（`workflow_library.py`），
    本路由只从 `load()` 取数据 ⇒ 判据只有库层一处（在此补一道 `isinstance` 就是第二套判据）。
    """
    return sorted({node[NODE_KEY_CLASS_TYPE] for node in api.values()}, key=_js_sort_key)


def _row(
    summary: WorkflowSummary,
    workflow: Workflow,
    *,
    agent_enabled: bool,
    display_name: str | None = None,
) -> dict[str, Any]:
    """一条工作流 → 清单/详情共用的那一行（七个键，见模块 docstring）。

    ## 有两个键**不由本层计算**（本次改动回改，变更决定）

    | 形参 | 谁给 | 语义 |
    |---|---|---|
    | `agent_enabled` | 调用方读名单后传入（`read_agent_disabled_workflow_ids`） | 名单里禁用 ⇒ `false` |
    | `display_name` | 调用方读显示覆盖后传入；`None` ⇒ 退回货单 `title` | 覆盖优先，缺失退回货单 |

    ★ Why 由调用方传、不在此处现读：本函数在**列表**里逐行调用一次，就地读盘就是
    **循环里做 I/O**（工程规范底线第 8 条）。名单与覆盖各读一次、传进来。
    ★ 前文实现时这两格分别是"写死的常量"与"只用货单一处"——本文件把两套体系真建起来后
    收编（见本文件 本次改动那一节的头）。

    `summary` 与 `workflow` 是**同一份盘**的两次读：前者给 id/显示名（库层那份摘要、
    判据在 `_summarize`），后者给提交格式本体（节点数/类型需要它）。Why 不自行从
    `workflow.manifest` 再算一次显示名：那是**第二处判据**——`WorkflowSummary` 上
    写着"空串 / 全空白与没声明同一格（判据 `trim_text`）"，复制到这一层就会分岔。
    """
    api = workflow.api
    return {
        KEY_ID: summary.workflow_id,
        # 本系统无子路径概念（一律裸名）、id 不做编码 ⇒ 这两格恒同值。
        # 见本模块对应记录。
        KEY_NAME: summary.workflow_id,
        KEY_TITLE: summary.display_name if display_name is None else display_name,
        KEY_SOURCE: SOURCE_USER,
        # 节点数＝提交格式的顶层键数（运行库只存提交格式）。
        KEY_NODE_COUNT: len(api),
        KEY_NODE_TYPES: _node_types(api),
        KEY_AGENT_ENABLED: agent_enabled,
    }


@router.get(WORKFLOWS_PATH)
async def list_workflows_route(agent_only: str | None = None) -> Any:
    """盘上有哪几条工作流 —— `{"workflows": [{七个键}]}`。

    ## 参数 `agent_only`

    仅**精确**的 `"true"` 才过滤（`"1"` / `"True"` / 空串 / 缺省一律当假）；过滤发生在
    **排序之前**（先过滤、后排序）。名单体系接上之后这一支真的
    可观察：名单里禁用的 id 会从结果中消失。

    ## 排序按 `title` 升序

    本系统采用 Python 的码点序——`canvas/text_units.py` 里没有 collation 等价物
    （`__all__` 五个函数全是长度/切片/查找）。差异照实记录：货单 `title` 为中文时
    码点序按码位、不是按拼音 ⇒ 真实数据下菜单顺序与按语言习惯排序的结果不同
    （对照实测：`['b','a','B','A']` 经 `localeCompare` 回 `a,A,b,B`、码点序
    回 `A,B,a,b`）。裁剪已获准，但别把它当成"只在罕见字符上才分岔"。

    ## 失败面

    库层任何失败 → 500 ＋ `{code:"INTERNAL_ERROR", message}`（见模块 docstring）。
    盘上一条都没有是合法状态：200 ＋ `{"workflows": []}`（不是 404）。
    """
    try:
        library = WorkflowLibrary()
        # 名单与显示覆盖各读一次、传进每一行——循环里不做 I/O（工程规范底线）。
        # Why to_thread：两份都是盘上读，占住事件循环会让同循环的所有请求一起等。
        disabled_ids = await asyncio.to_thread(read_agent_disabled_workflow_ids)
        display_overrides = await asyncio.to_thread(read_workflow_display_metadata)
        rows: list[dict[str, Any]] = []
        for summary in library.list_workflows():
            rows.append(
                _row(
                    summary,
                    library.load(summary.workflow_id),
                    agent_enabled=_agent_enabled_for(summary.workflow_id, disabled_ids),
                    display_name=_display_name_for(
                        display_overrides, summary.workflow_id
                    ),
                )
            )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-list")
    if agent_only == AGENT_ONLY_TRUE:
        rows = [row for row in rows if row[KEY_AGENT_ENABLED]]
    rows.sort(key=lambda row: row[KEY_TITLE])
    return _json_response(200, {WORKFLOWS_ENVELOPE_KEY: rows})


@router.get(WORKFLOW_DETAIL_PATH)
async def get_workflow_route(workflow_id: str) -> Any:
    """一条工作流的详情 —— 回**与清单条同名同形的七个键**（平铺，不包壳）。

    ## 存在性判据：先问库的清单

    存在性不走"对文件 stat"：那条路会把"超 5MB"与"JSON 坏了"压成同一格 404，
    而两者的 message 并不相同；更糟的是 ENOENT 一类错误会把盘上绝对路径带出去。

    本仓库层只有一个异常类（`WorkflowLibraryError`），分不出"这个 id 不在"与"盘坏了"；
    而这两件事**必须分开**（前者客户端改入参、后者服务端去修）。因此这一格的存在性判据取
    **库自己列出的 id 集合**：不在其中 ⇒ 404，且**根本不去按 id 碰盘**——"id 非法"（含
    分隔符 / 盘符 / `.`）也一并落入 404，**绝对路径回显**这类错从源头就没有了。
    库层真失败（目录配错 / 别的文件坏了）仍是 500，不冒充 404。

    ⚠️ 代价照实记录：这一问会把整个工作流目录读一遍（库的清单是"列出来的每条都 load 得动"
    的全有或全无），同目录里任何一条坏文件会让这条详情也 500；`title` 的判据因此仍只有库层
    一处（不复制 `_summarize` 的 `trim_text` 口径）。

    ## 查询参数

    `include_graph` **不实现**：它挂的是界面格式图，本仓运行库只有提交格式
    ⇒ 带 `?include_graph=true` 也不会带 `graph` 键。★ 这是**行为差异**，不是"当 false 实现"：
    运行库里那张图根本不存在，该参数在本方语境里无意义。
    """
    library = WorkflowLibrary()
    try:
        summaries_by_id = {
            item.workflow_id: item for item in library.list_workflows()
        }
        summary = summaries_by_id.get(workflow_id)
        if summary is None:
            return _not_found()
        disabled_ids = await asyncio.to_thread(read_agent_disabled_workflow_ids)
        display_overrides = await asyncio.to_thread(read_workflow_display_metadata)
        return _json_response(
            200,
            _row(
                summary,
                library.load(workflow_id),
                agent_enabled=_agent_enabled_for(workflow_id, disabled_ids),
                display_name=_display_name_for(display_overrides, workflow_id),
            ),
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-detail")


# ══════════════════════════════════════════════════════════════════════
# 导出口 —— **本仓自造**（A6）：工作流库的第三条出网口
# （卖点已定死：「本仓新增：防锁定卖点」⇒ 形状不是抄的，是已定死的）
# ══════════════════════════════════════════════════════════════════════
#
# 卖点：**你的工作流随时带走**。回的是盘上那份文件的**原始字节**（不是解析后重序列化），
# 所以用户拿到的东西能**原样再导入**回自己的 ComfyUI。
#
# ## ★ 为什么整块长在文件末尾（详情路由之后、`__all__` 之前）
#
# 往文件上半部分插行会把 `tests/server/test_app_router_wiring.py` 里对
# `WORKFLOWS_PATH`、两条路由装饰器与两个处理函数的引用推走；那个文件不在本次改动
# 允许清单里，改不了。同款处置见 `generation_ledger.py`：新块也放在类尾。
# **代价照实记录**（已记录）：上面 module docstring 那张路由表仍是**两条**，本文件
# **不改它**（改它＝改文件头 ⇒ 同一批引用全漂）。留给能把引用一起改的收线件。
#
# ## 三个头与 404/500 的分界：逐条在 `export_workflow_route` 的 docstring 里。

EXPORT_PATH_SUFFIX: Final = "/export"
WORKFLOW_EXPORT_PATH: Final = WORKFLOW_DETAIL_PATH + EXPORT_PATH_SUFFIX

# 导出响应的三格恒值。★ `EXPORT_MEDIA_TYPE` 与 `_json_response` 里那个字面量
# 是同一个值——那一行是 前文 落的、本文件不许动，所以这里另立一个常量而不是去改它。
EXPORT_MEDIA_TYPE: Final = "application/json"
CONTENT_DISPOSITION_HEADER: Final = "Content-Disposition"
DISPOSITION_TYPE_ATTACHMENT: Final = "attachment"

# quoted-string（RFC 9110）装得下的字符：可打印 ASCII（0x20-0x7e）去掉双引号与反斜杠
# ——后面这两个在 quoted-string 里**得转义**，而转义写法各家解析器不一定认，索性当"装不下"。
QUOTED_STRING_SAFE_CHARACTERS: Final = frozenset(
    chr(code) for code in range(0x20, 0x7F)
) - {'"', "\\"}

# 兜底名里顶替"装不下的那个字符"的替身（见 `_content_disposition`）。
ASCII_FALLBACK_CHARACTER: Final = "_"


def _content_disposition(filename: str) -> str:
    """`Content-Disposition` 的值 —— 一段装得下就一段，出界才补 RFC 5987 的第二段。

    | 文件名 | 出网 |
    |---|---|
    | 每个字符都在 `QUOTED_STRING_SAFE_CHARACTERS` 里 | `attachment; filename="<文件名>"` |
    | 出界（非 ASCII / 双引号 / 反斜杠 / 控制字符） | `attachment; filename="<ASCII 兜底名>"; filename*=UTF-8''<百分号编码>` |

    ★ Why 出界那一格**非补第二段不可**：HTTP 头只能出 **latin-1** 的字节，中文文件名原样
    塞入会让 Starlette 在编码那一步抛 `UnicodeEncodeError` ⇒ **整条导出 500**
    （跑过：裸拼中文名的路由回 500，同一份体带上下面两段回 200）。RFC 5987 的 `filename*`
    正是这一格的标准出口（现代浏览器认它、能拿到真名）；`filename` 那段给"只认它的消费者"
    一个可落地的 ASCII 名。而中文 id 在**完全合法的**盘面上就会出现：库层只把 id 当文件名
    （`workflow_library.py` 的 `_require_workflow_id` 只挡分隔符 / 盘符 / `.` / `..`）。

    ★ 同仓另一处 `src/server/routers/asset_center.py` 的 `_content_disposition` **两段都给、无条件**，
    且兜底名不过滤双引号（两段都给的代价）。本路由是自造口，两处取法不同：
    ① 装得下时**只给一段**（已定死的形状）；② 兜底规则＝每个出界字符换
    一个 `_`、**不合并连续段**（合并只为好看，而兜底名本来就只是给只读 `filename` 的消费者的保险）。
    """
    if all(character in QUOTED_STRING_SAFE_CHARACTERS for character in filename):
        return f'{DISPOSITION_TYPE_ATTACHMENT}; filename="{filename}"'
    fallback = "".join(
        character if character in QUOTED_STRING_SAFE_CHARACTERS else ASCII_FALLBACK_CHARACTER
        for character in filename
    )
    # `quote(…, safe="")` 留白的只有 `A-Za-z0-9_.-~`——**都在 RFC 5987 的 `attr-char` 里**，
    # 所以出网那一段一定合规（多编码几个字符是允许的方向，少编码才是错的）。
    # ★ 这个 import 落在函数里：文件顶部那个 import 块一个字节都不许动（见本节头）。
    from urllib.parse import quote

    return (
        f'{DISPOSITION_TYPE_ATTACHMENT}; filename="{fallback}"; '
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )


@router.get(WORKFLOW_EXPORT_PATH)
async def export_workflow_route(workflow_id: str) -> Any:
    """把一条工作流的**提交格式文件原样导出下载**（本仓自造的新路由）。

    ## 响应（成功那一支）

    | 格 | 值 |
    |---|---|
    | 状态码 | **200** |
    | `Content-Type` | `application/json`（提交格式就是个 JSON 对象） |
    | `Content-Disposition` | `attachment; filename="<裸 id>.json"`（非 ASCII 那些的出网形状见 `_content_disposition`） |
    | body | 盘上那份文件的**原始字节**（`read_bytes()`——不是 `load()` 出来的对象再序列化） |

    ★ Why 用字节而非对象：这份文件的下一站是**用户自己的 ComfyUI**。字节完全相同，才谈得上
    "原样再导入"；重新序列化一次就多押一层赌注（缩进 / 键序 / 转义 / 孤代理……），而那是
    本卖点唯一不能出的错。★ 也正因如此，本路由**不走** `load()`：那是"读成对象"那条路。

    ## 存在性判据：库自己列出的 id 集合（与详情**同一条判据**）

    `workflow_id` 不直连文件系统：先问 `list_workflows()`（一份"每条都 load 得动"的清单），
    不在其中 ⇒ 404。两处后果照实说明：

    1. **非法 id（含分隔符 / 盘符）根本到不了盘**——`root / "C:.json"` 会把工作流目录整个
       顶掉（`workflow_library.py` 的 `PATH_SEPARATOR_CHARS` 就是为它设的）。
       路由层**不重判一遍**：那是第二套判据，而"A 与 B 分头判同一件事、迟早分岔"正是本文件
       反复消掉的东西。
    2. 同目录里**任何一条坏文件**会让这条导出也 **500**（库的清单是全有或全无，与详情同一份代价）。

    ★ "读不到＝404"在这里落成"**不在库列出的 id 里 ⇒ 404**"，**不是**
    "`read_bytes()` 抛错就 404"：目录配错那一格必须与"这条不在"分开（前者服务端去修、
    后者客户端改入参），而一次读失败分不出这两件事。已记录在案。

    ## 404 / 500

    - **404**：`{"code": "WORKFLOW_NOT_FOUND", "message": "工作流不存在"}`——
      与**详情路由同码同文**（同一件事同一形状）；
    - **500**：其余一切库层 / 盘面失败 ⇒ `{code, message}`（本仓兜底映射，走 `error_response`）。
      含"列完之后那条文件被删了"这种两次读之间盘面变了的情形——那时客户端应做的**不是**
      改 id（改了也还是它），所以**不冒充 404**。

    ## 本路由**不做**什么

    不打包 zip、不带货单 / 界面格式、不做多文件（v1 只导**提交格式单文件**，记录为后续增强）；
    不读 `app.state`、不碰画布（与同文件另两条同一条口径：**纯读本机工作流库**，后端没起也答得出来）。
    """
    # `<id>.json` 的后缀从库层借（`src/engines/workflow_library.py` 的 `WORKFLOW_FILE_SUFFIX`）
    # ——在这里再写一份字面量就是第二处判据（与顶部 `NODE_KEY_CLASS_TYPE` 那条同一个理由）。
    # ★ 这个 import 落在函数里：文件顶部那个 import 块一个字节都不许动（见本节头）。
    from engines.workflow_library import WORKFLOW_FILE_SUFFIX

    filename = f"{workflow_id}{WORKFLOW_FILE_SUFFIX}"
    library = WorkflowLibrary()
    try:
        listed = {item.workflow_id for item in library.list_workflows()}
        if workflow_id not in listed:
            return _not_found()
        # 库的**公开属性** `WorkflowLibrary.root`（见 `src/engines/workflow_library.py`）：本文件借它
        # 拼文件路径——库的公开面上没有"给我那份原始字节"的口子（已记录在案）。
        # Why to_thread：整份文件可能到 5 MB，同步读会把事件循环按住。
        content = await asyncio.to_thread((library.root / filename).read_bytes)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-export")
    return Response(
        content=content,
        status_code=200,
        media_type=EXPORT_MEDIA_TYPE,
        headers={CONTENT_DISPOSITION_HEADER: _content_disposition(filename)},
    )


# ══════════════════════════════════════════════════════════════════════
# 本次改动（一）：agent-access ／ metadata 两条读写路由
# ══════════════════════════════════════════════════════════════════════
#
# ## ★ 本文件**回改**了上面 前文 那两条的读侧（变更决定：受权变更）
#
# 前文实现时 `agent_enabled` 是一个**写死的常量**（原 `AGENT_ENABLED = True`）、
# `title` 的判据只有库层货单一处——两条都记录为"裁剪"，当时的说法是"本仓没有名单文件这套体系"。
# 本文件把这两套体系（名单 ＋ 显示覆盖）真建起来，于是那两句裁剪的理由**当场消失**：
#
# | 格 | 前文（旧） | 本文件（新） | 目标语义 |
# |---|---|---|---|
# | `agent_enabled` | 恒 `true` | 读 `agent-workflows-access.json` | 名单决定 |
# | `title` | 只用货单 `title` | 显示覆盖**优先**，缺了退回货单 | 覆盖展开在摘要**之后** |
#
# 两条都是把临时的裁剪收编进真体系，不是差异——逐条记录（对照会专门核它）。
#
# ## 两个存储的落点：插件数据目录公式
#
# 两份文件都住 `<pluginDataDir>/comfyui/`：
# `agent-workflow-access.json` 与 `workflow-metadata.json`；
# 而 `pluginDataDir(id)` ＝ `STARDUST_PLUGIN_DATA_DIR`（有值即用）否则
# `hubRoot()/plugin-data`，再拼 `id`。
#
# 本仓逐项落成：env 旋钮命名为 `STARDUST_PLUGIN_DATA_DIR`（测试隔离就靠它），
# `hubRoot()` 取**基础态**（`canvas/skills_service.py` 的 `hub_root`，与技能包同口径；
# 发布渠道变体（region/channel）那一支本仓判死——它是桌面壳概念）。
#
# ## 这一节**不做**什么
#
# - 不建"网关角色门"：工作区锁定判据在这里不适用——本仓没有网关角色那一层，
#   与 前文／另一条路由／后续实现 同一条口径；
# - 不做 `template:` 那一支（精选体系本仓无，前文 已裁）；
# - 不把 `shortDesc` 出网：本仓清单/详情那七格里**没有** `short_desc` 这一格（前文 定死），
#   ⇒ 这一格**存而不出**（已记录）。

COMFYUI_PLUGIN_ID: Final = "comfyui"
STARDUST_PLUGIN_DATA_DIR_ENV_VAR: Final = "STARDUST_PLUGIN_DATA_DIR"
PLUGIN_DATA_DIR_NAME: Final = "plugin-data"

# 两个文件名的形状已定死。
AGENT_ACCESS_FILE_NAME: Final = "agent-workflow-access.json"
WORKFLOW_METADATA_FILE_NAME: Final = "workflow-metadata.json"
# P-474 统一注册表：与上面两个旁文件**同目录**（`<pluginDataDir>/comfyui/`）。
# ★ 绝不能放进 `comfyui-workflows/`——`WorkflowLibrary.list_workflows` 会把该目录下
# 每个 `*.json`（除 `.manifest.json`）当工作流 `load()`，放进去整张清单会抛错。
WORKFLOW_REGISTRY_FILE_NAME: Final = "workflow-registry.json"
# P-474 首启 seed：桌面壳把随包注册表复制到 `<STARDUST_DATA_DIR>/comfyui/` 下的这个名字；
# 后端在用户文件（上面的 `workflow-registry.json`）不存在时读它并原子提拔。
# Why 先落到 seed 名而不是直接写 plugin-data：plugin-data 在 `hub_root()`（~/.stardust），
# 桌面壳没有那个路径的可靠锚点；`STARDUST_DATA_DIR` 是壳注入后端的同源数据根。
WORKFLOW_REGISTRY_SEED_FILE_NAME: Final = "workflow-registry.seed.json"
STARDUST_DATA_DIR_ENV_VAR: Final = "STARDUST_DATA_DIR"

# 两个大小闸：`MAX_AGENT_ACCESS_BYTES = 1024 * 1024`、
# `MAX_INDEX_BYTES = 16 * 1024 * 1024`。
MAX_AGENT_ACCESS_BYTES: Final = 1024 * 1024
MAX_INDEX_BYTES: Final = 16 * 1024 * 1024

# ── 两条路径──────────────────────────

AGENT_ACCESS_PATH: Final = WORKFLOW_DETAIL_PATH + "/agent-access"
WORKFLOW_METADATA_PATH: Final = WORKFLOW_DETAIL_PATH + "/metadata"

# ── 请求/响应键 ────────────────────────────────────────────────────────

KEY_ENABLED: Final = "enabled"
KEY_WORKFLOW_ID: Final = "workflow_id"
KEY_DISABLED_WORKFLOW_IDS: Final = "disabled_workflow_ids"
KEY_DISPLAY_NAME: Final = "displayName"
KEY_SHORT_DESC: Final = "shortDesc"

# ── 形状闸的域与文案（**精确**的契约值）────────────────────────────────────

DISPLAY_NAME_MAX_LENGTH: Final = 80
SHORT_DESC_MAX_LENGTH: Final = 300
ENABLED_MUST_BE_BOOLEAN_MESSAGE: Final = "enabled must be a boolean"
DISPLAY_NAME_INVALID_MESSAGE: Final = (
    "displayName must be a non-empty string up to 80 characters"
)
SHORT_DESC_INVALID_MESSAGE: Final = "shortDesc must be a string up to 300 characters"
WORKFLOW_DOES_NOT_EXIST_MESSAGE: Final = "workflow does not exist"

# ── 本边界的错误码（本仓补 `code`——已记录）──────────

INVALID_AGENT_ACCESS_CODE: Final = "INVALID_AGENT_ACCESS"
INVALID_WORKFLOW_METADATA_CODE: Final = "INVALID_WORKFLOW_METADATA"
WORKFLOW_DOES_NOT_EXIST_CODE: Final = "WORKFLOW_DOES_NOT_EXIST"


def _plugin_data_dir() -> "Path":
    """`pluginDataDir("comfyui")`。

    ★ env 旋钮名为 `STARDUST_PLUGIN_DATA_DIR`：测试隔离靠它，
    与 `COMFYUI_WORKFLOW_DIR` 走 env 的理由相同（路由每次请求现算路径）。
    """
    import os
    from pathlib import Path

    from canvas.skills_service import hub_root

    override = os.environ.get(STARDUST_PLUGIN_DATA_DIR_ENV_VAR)
    base = override if override else os.path.join(hub_root(), PLUGIN_DATA_DIR_NAME)
    return Path(base) / COMFYUI_PLUGIN_ID


def agent_access_file() -> "Path":
    """禁用名单文件：`<pluginDataDir>/comfyui/agent-workflow-access.json`。"""
    return _plugin_data_dir() / AGENT_ACCESS_FILE_NAME


def workflow_metadata_file() -> "Path":
    """显示覆盖表文件：`<pluginDataDir>/comfyui/workflow-metadata.json`。"""
    return _plugin_data_dir() / WORKFLOW_METADATA_FILE_NAME


def workflow_registry_file() -> "Path":
    """统一注册表（P-474）：`<pluginDataDir>/comfyui/workflow-registry.json`。

    Why 放在这里而不是工作流目录：见 `WORKFLOW_REGISTRY_FILE_NAME` 上面那两行——
    工作流目录里的每个 `*.json` 都会被 `WorkflowLibrary.load()` 当成本体。
    """
    return _plugin_data_dir() / WORKFLOW_REGISTRY_FILE_NAME


def workflow_registry_seed_file() -> "Path | None":
    """桌面首启落下的随包注册表种子：`<STARDUST_DATA_DIR>/comfyui/workflow-registry.seed.json`。

    `STARDUST_DATA_DIR` 未设/空串/全空白 ⇒ `None`（开发态没有桌面壳；回落纯目录遍历）。
    读面仅在用户文件不存在时才看它，并由 `RegistryStore` 原子提拔为用户文件。
    """
    import os
    from pathlib import Path

    raw = os.environ.get(STARDUST_DATA_DIR_ENV_VAR)
    if not isinstance(raw, str) or raw == "" or raw.isspace():
        return None
    return Path(raw) / COMFYUI_PLUGIN_ID / WORKFLOW_REGISTRY_SEED_FILE_NAME


def read_agent_disabled_workflow_ids() -> frozenset[str] | None:
    """禁用名单 —— `frozenset`，或 **`None`＝这份名单读不了**。

    ## 三格，逐格沿用（**三格的差别即契约**）

    | 盘上状态 | 处置 | 后果 |
    |---|---|---|
    | 文件**不在** | 空 `frozenset` | 全部 `agent_enabled: true` |
    | 文件**坏**（解不开 / 不是对象 / `disabled_workflow_ids` 不是字符串数组 / 超 `MAX_AGENT_ACCESS_BYTES`） | **`None`** | 全部 `agent_enabled: **false**` |
    | 读得动 | 它的 `frozenset` | 不在名单里 ⇒ `true` |

    ★ 中间那一格**不是错误处置，而是语义本身**："读不到名单"被当成"一条都没开"——
    比"全部打开"保守。因此本函数**不抛**，
    并把这一格的信息原样回给调用方（谁把它折成异常，谁就悄悄改了这一格的语义）。
    ★ 但**不静默**：读不了时记一条 warning（工程规范底线第 7 条）。
    """
    path = agent_access_file()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return frozenset()
    except OSError as error:
        logger.warning("Agent 名单读不了（%s）——按保守默认（全部没开）处置", error)
        return None
    if len(raw) > MAX_AGENT_ACCESS_BYTES:
        logger.warning("Agent 名单超过 %d 字节——按「全部没开」处置", MAX_AGENT_ACCESS_BYTES)
        return None
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as error:
        logger.warning("Agent 名单不是合法 JSON（%s）——按「全部没开」处置", error)
        return None
    if not isinstance(payload, dict):
        logger.warning("Agent 名单顶层不是对象——按「全部没开」处置")
        return None
    disabled = payload.get(KEY_DISABLED_WORKFLOW_IDS)
    if not isinstance(disabled, list) or not all(
        isinstance(item, str) for item in disabled
    ):
        logger.warning("Agent 名单的 disabled_workflow_ids 不是字符串数组——按「全部没开」处置")
        return None
    return frozenset(disabled)


def read_workflow_display_metadata() -> dict[str, dict[str, str]]:
    """显示覆盖表 —— `{workflow_id: {"displayName": …, "shortDesc": …}}`。

    三格：文件不在 ⇒ 空表；读得动 ⇒ 逐条过形状判据；其余（坏 JSON / 超
    `MAX_INDEX_BYTES` / 顶层不是对象）⇒ warn ＋ **降级为空表**，不抛。

    ★ **这一格是一处有意的取舍（已记录）**：读不了时**降级为空表**（＋warning），不抛。
    理由只有一条：覆盖文件挂的是**显示名**，抛出去会连**读得动的那些工作流**一起
    打成 503——一个坏掉的"改名字"文件不该让整个货架消失。取舍写在这里，不藏在代码里。
    """
    path = workflow_metadata_file()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as error:
        logger.warning("显示覆盖读不了（%s）——本次按「没有覆盖」处置", error)
        return {}
    if len(raw) > MAX_INDEX_BYTES:
        logger.warning("显示覆盖超过 %d 字节——本次按「没有覆盖」处置", MAX_INDEX_BYTES)
        return {}
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as error:
        logger.warning("显示覆盖不是合法 JSON（%s）——本次按「没有覆盖」处置", error)
        return {}
    if not isinstance(payload, dict):
        logger.warning("显示覆盖顶层不是对象——本次按「没有覆盖」处置")
        return {}
    overrides: dict[str, dict[str, str]] = {}
    for workflow_id, value in payload.items():
        if not isinstance(workflow_id, str) or not isinstance(value, dict):
            continue
        display_name = value.get(KEY_DISPLAY_NAME)
        short_desc = value.get(KEY_SHORT_DESC)
        if not isinstance(display_name, str) or not isinstance(short_desc, str):
            # 落盘时已过闸（`requireWorkflowMetadata` 同一份判据）；盘上被手改成别的形状
            # ⇒ 这一条**当没有覆盖**（不是把整表扔掉：坏的那一条不该连坐别的）。
            logger.warning("显示覆盖里 %r 那一条形状不对——该条按「没有覆盖」处置", workflow_id)
            continue
        overrides[workflow_id] = {KEY_DISPLAY_NAME: display_name, KEY_SHORT_DESC: short_desc}
    return overrides


def _agent_enabled_for(workflow_id: str, disabled: frozenset[str] | None) -> bool:
    """名单中的 id 一律视为不可用；`None`（名单读不了）同样是"全部不可用"。"""
    return disabled is not None and workflow_id not in disabled


def _display_name_for(overrides: Mapping[str, Mapping[str, str]], workflow_id: str) -> str | None:
    """覆盖表中登记的显示名；没有覆盖 ⇒ `None`（调用方退回货单 `title`）。

    覆盖**缺键**等同于没有覆盖，
    效果与"退回摘要那一格"相同。
    """
    entry = overrides.get(workflow_id)
    if entry is None:
        return None
    return entry.get(KEY_DISPLAY_NAME)


def _write_json_atomically(path: "Path", payload: Any) -> None:
    """原子落盘：临时名写同目录 → `os.replace`。

    同款处置见 `canvas/audio_peaks_service.py` 的 `_generate_audio_peaks`：临时名写同目录、
    `os.replace` 原子换名。为何不直接 `write_text` 到目标：读侧会在**任意时刻**被别处调用，
    半截文件正好落在"读不成"那一格（名单）／"降级为空表"那一格（覆盖）——一次正常的
    写会伪装成一次损坏。
    """
    import os
    import uuid

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


async def _read_request_body(request: Request) -> tuple[Mapping[str, Any], Any]:
    """body 由本边界解析层按三层收（空 ⇒ `{}`；标量/坏 JSON ⇒ 400；数组 ⇒ 当没给键）。

    与 `workflow_run.py` 的 `_read_body_object` **同一份判据表**。Why 不 import 那一份：
    它的 400 文案与日志句写死了"直跑口"，借过来会让本路由的请求在日志里报成另一条路。
    ★ 本仓既有三份同形解析器（`asset_tags.py` ／ `workflow_run.py` ／ 本处）——**第二处
    重复属于已记录的取舍**，真抽取要动另外两个文件（本次清单外）。
    """
    raw = await request.body()
    if not raw:
        return {}, None
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as error:
        logger.warning("comfyui 小件：请求体不是合法 JSON（%s）——按 400 处置", error)
        return {}, _json_response(
            400, {"code": INVALID_REQUEST_CODE, "message": INVALID_BODY_MESSAGE}
        )
    if isinstance(payload, list):
        return {}, None
    if not isinstance(payload, dict):
        return {}, _json_response(
            400, {"code": INVALID_REQUEST_CODE, "message": INVALID_BODY_MESSAGE}
        )
    return payload, None


# 本边界解析层那两句——与 `workflow_run.py` 的解析层同值（各自一份，见上面那条记录）。
INVALID_REQUEST_CODE: Final = "INVALID_REQUEST"
INVALID_BODY_MESSAGE: Final = "request body must be a JSON object"


@router.patch(AGENT_ACCESS_PATH)
async def set_agent_access_route(workflow_id: str, request: Request) -> Any:
    """`PATCH /api/comfyui/workflows/{workflow_id}/agent-access` 的出口约定。

    | 项 | 值 | 依据 |
    |---|---|---|
    | 成功码 | **200** | 装饰器只带 `Patch`，**没有** `@HttpCode` ⇒ 按方法默认：PATCH → 200 |
    | 入参 | 只读 `enabled`（其余宽收） | 控制器  只碰这一个键 |
    | 角色门 | **不加** | 工作区锁定判据不适用；本仓无网关角色层（前文／另一条路由／后续实现 同口径） |

    ## 四种出口

    | 情况 | 出口 | 依据 |
    |---|---|---|
    | `enabled` 不是布尔（含缺省 / `null` / 串 / 数） | **400** `enabled must be a boolean` | （精确） |
    | 这一条不在盘上 | **400** `workflow does not exist` | （★ 是 400，不是 404） |
    | 名单读不了（`None`） | 起点＝**全部禁用**，再落本次改动 |  `storedDisabledWorkflowIds ?? new Set(workflows.map(w => w.id))` |
    | 正常 | **200** ＋ `{workflow_id, agent_enabled}` | （键序固定） |
    """
    body, failure = await _read_request_body(request)
    if failure is not None:
        return failure

    enabled = body.get(KEY_ENABLED)
    if not isinstance(enabled, bool):
        return _json_response(
            400,
            {
                "code": INVALID_AGENT_ACCESS_CODE,
                "message": ENABLED_MUST_BE_BOOLEAN_MESSAGE,
            },
        )

    try:
        library = WorkflowLibrary()
        known = {summary.workflow_id for summary in library.list_workflows()}
        if workflow_id not in known:
            return _json_response(
                400,
                {
                    "code": WORKFLOW_DOES_NOT_EXIST_CODE,
                    "message": WORKFLOW_DOES_NOT_EXIST_MESSAGE,
                },
            )
        # 读—改—写整段交给工作线程里的同一把锁（见 `_set_agent_access`）：
        # 拆成多次 to_thread 会让两个并发请求各拿旧表、后写覆盖先写。
        await asyncio.to_thread(_set_agent_access, workflow_id, enabled, known)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-agent-access")

    return _json_response(
        200, {KEY_WORKFLOW_ID: workflow_id, KEY_AGENT_ENABLED: enabled}
    )


@router.patch(WORKFLOW_METADATA_PATH)
async def set_workflow_metadata_route(workflow_id: str, request: Request) -> Any:
    """`PATCH /api/comfyui/workflows/{workflow_id}/metadata`。

    | 项 | 值 | 依据 |
    |---|---|---|
    | 成功码 | **200** | 装饰器无 `@HttpCode`⇒ PATCH 默认 200 |
    | 入参 | 只读 `displayName` / `shortDesc` | `requireWorkflowMetadata` |
    | 回体 | **改完那条工作流的详情** | 服务最后一句 `return this.getWorkflow(workflowId, false)`⇒ 本仓＝前文 详情那七个键的那一行 |

    ## 形状闸（两句**精确**）

    | 情况 | 出口 |
    |---|---|
    | `displayName` 非串 / 全空白 / 超 80 | 400 `displayName must be a non-empty string up to 80 characters` |
    | `shortDesc` 非串 / 超 300 | 400 `shortDesc must be a string up to 300 characters` |
    | 这一条不在盘上 | **404** `{WORKFLOW_NOT_FOUND}` |

    ★ 上界**含**：只有 `> 80` 才拒 ⇒ 80 字必须过；长度按 **JS 的 `.length`**（UTF-16 码元数，
    `canvas/text_units.py`），不是 Python 的码点数——星平面字符上两者差一倍。
    ★ 全空白与空串**同一格**，判据用 `trim_text`。
    ★ 存的是 **`trim()` 之后**的值。
    """
    from canvas.text_units import utf16_length
    from canvas.value_semantics import trim_text

    body, failure = await _read_request_body(request)
    if failure is not None:
        return failure

    display_name = body.get(KEY_DISPLAY_NAME)
    if (
        not isinstance(display_name, str)
        or trim_text(display_name) == ""
        or utf16_length(display_name) > DISPLAY_NAME_MAX_LENGTH
    ):
        return _json_response(
            400,
            {"code": INVALID_WORKFLOW_METADATA_CODE, "message": DISPLAY_NAME_INVALID_MESSAGE},
        )
    short_desc = body.get(KEY_SHORT_DESC)
    if not isinstance(short_desc, str) or utf16_length(short_desc) > SHORT_DESC_MAX_LENGTH:
        return _json_response(
            400,
            {"code": INVALID_WORKFLOW_METADATA_CODE, "message": SHORT_DESC_INVALID_MESSAGE},
        )

    metadata = {KEY_DISPLAY_NAME: trim_text(display_name), KEY_SHORT_DESC: short_desc}

    try:
        library = WorkflowLibrary()
        summaries = {item.workflow_id: item for item in library.list_workflows()}
        summary = summaries.get(workflow_id)
        if summary is None:
            return _not_found()
        # 读—改—写（覆盖表）＋ 读名单整段收在工作线程的同一把锁里（见
        # `_set_workflow_metadata_entry`）：拆开就会让并发请求读到同一份旧表。
        disabled = await asyncio.to_thread(
            _set_workflow_metadata_entry, workflow_id, metadata
        )
        return _json_response(
            200,
            _row(
                summary,
                library.load(workflow_id),
                agent_enabled=_agent_enabled_for(workflow_id, disabled),
                display_name=metadata[KEY_DISPLAY_NAME],
            ),
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-metadata")


# ──  `DELETE /api/comfyui/workflows/{workflow_id}`────────
#
# ★ 它与 前文 详情**同一条路径**（只差方法）——这不是笔误：两条操作本来就同段。
# ⚠️ 因此加它会让 `tests/server/test_app_router_wiring.py`
# 的 前文 族哨兵**必红**（那一族按**路径**收，`router_wiring_support.py`）——
# 本文件已获授权改该文件那一处（加 `A1_COMFYUI_WORKFLOWS_OPERATIONS` 第三元组＋`A1_COMFYUI_WORKFLOWS_ROUTE_COUNT` 条数 2→3），
# **别的行零碰**；此受权变更已记录。

KEY_DELETED: Final = "deleted"


@router.delete(WORKFLOW_DETAIL_PATH)
async def delete_workflow_route(workflow_id: str) -> Any:
    """删掉一条工作流。

    | 项 | 值 | 依据 |
    |---|---|---|
    | 成功码 | **200** | 装饰器只带 `Delete`、无 `@HttpCode` ⇒ 按方法默认：DELETE → 200 |
    | 回体 | `{workflow_id, deleted: true}` | （键序已定死） |
    | 不在盘上 | **400** `workflow does not exist` | （unlink 撞 ENOENT ⇒ `BadRequestError`；★ 与  那一格**同码同文**，与  的 404 又不同——三格各自照旧） |

    ## 顺带清两处引用

    | 清什么 | 本仓 | 依据 |
    |---|---|---|
    | 显示覆盖里那一条 | 同（`overrides.delete` → 写回） |  |
    | 名单里那一条 | 同（在名单里才写回） |  |
    | 可执行快照 | **无此物**（本仓无隐藏编译器页，另一条路由/后续实现 已裁） |  |
    | 精选安装台账 | **无此物**（本仓无精选体系） |  |

    ★ **本文件会多删一个货单**：本仓一条工作流由 `<id>.json` 与
    `<id>.manifest.json` 两个文件组成（库层约定）。只删本体就会留下**没有本体的货单**
    ——库层把它当"不算一条"（`list_workflows` 只收 `<id>.json`），于是它既不出现在
    任何清单里、也不会被任何后续删除带走，**在盘上永远留着**。因此一并删除（记录）。

    ★ **配方 sidecar 同样一并删**：复制出的工作流在 `<库根>/recipes/<id>.json` 另落一份
    配方快照（落点见本文件配方 sidecar 那一节节头）。只删本体＋货单，sidecar 就成了
    **没本体的配方孤儿**——同样不进任何清单、不会被任何后续动作带走。一并删（无则跳过，
    与货单同款防御）。
    """
    try:
        library = WorkflowLibrary()
        known = {summary.workflow_id for summary in library.list_workflows()}
        if workflow_id not in known:
            return _json_response(
                400,
                {
                    "code": WORKFLOW_DOES_NOT_EXIST_CODE,
                    "message": WORKFLOW_DOES_NOT_EXIST_MESSAGE,
                },
            )
        # 三个文件的删除与两份 JSON 的读—改—写收进同一把锁（见
        # `_delete_workflow_files_and_references`）：拆开会让并发请求拿旧表互相覆盖。
        await asyncio.to_thread(
            _delete_workflow_files_and_references, library, workflow_id
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-delete")

    return _json_response(200, {KEY_WORKFLOW_ID: workflow_id, KEY_DELETED: True})


# ──  `POST /api/comfyui/workflows/import`────────────────
#
# ## ★★ 本类最醒目的一条：「只收提交格式，不收界面格式」——口径与影响逐条记录
#
# | 项 | 本仓 |
# |---|---|
# | 收什么 | **只收提交格式**（顶层节点 id → `{class_type, inputs}`）；界面格式（顶层 `nodes` 与 `links` 两个**数组**）一律 400 |
# | 存什么 | **原样存上传的字节**（原样写盘），但**先过库层提交格式闸** |
# | 转换 | 不转（**账227「转换在备货环节」既定口径**，本文件不翻账） |
# | 影响 | 客户手动挡改完回流**必须走 ComfyUI 的「导出(API)」**，不是「保存/导出」 |
#
# ★ 这一条与预检那一节的 `model_dependencies` 恒空是**同一件事的两面**（本仓运行库只有提交格式），
# 另行列成一组给用户过目。
#
# ## 能复用的都复用了

WORKFLOWS_IMPORT_PATH: Final = WORKFLOWS_PATH + "/import"
IMPORT_SUCCESS_STATUS_CODE: Final = 200
UPLOAD_FIELD_NAME: Final = "file"

# `MAX_WORKFLOW_BYTES = 5 * 1024 * 1024`；名字那道闸 `MAX_WORKFLOW_NAME_BYTES = 200`
#。
MAX_WORKFLOW_BYTES: Final = 5 * 1024 * 1024
MAX_WORKFLOW_NAME_BYTES: Final = 200

# 重名退避上界：**单一源头在库层**（D-08）——`WorkflowLibrary.save` 是唯一建名者，路由不自持副本。
from engines.workflow_library import MAX_UNIQUE_WORKFLOW_INDEX  # noqa: E402

# 四个文案是**精确**的契约值。
FILE_REQUIRED_MESSAGE: Final = "缺少文件"
FILE_INVALID_MESSAGE: Final = "workflow file is invalid"
FILENAME_INVALID_MESSAGE: Final = "workflow filename must be a safe .json filename"
TOO_MANY_WORKFLOW_FILES_MESSAGE: Final = "同名工作流文件过多"

# ★ **这一句按本仓收的格式写**（不是界面格式那句）——句式相同、点名的是提交格式：
# `workflow JSON must be a ComfyUI submission-format graph (top-level node ids, each with class_type)`。
# 精确已记录。
WORKFLOW_FORMAT_INVALID_MESSAGE: Final = (
    "workflow JSON must be a ComfyUI submission-format graph "
    "(top-level node ids, each with class_type)"
)

INVALID_WORKFLOW_UPLOAD_CODE: Final = "INVALID_WORKFLOW_UPLOAD"

# Windows 保留名：CON / PRN / AUX / NUL / COM1-9 / LPT1-9。
# 比的是**去掉 `.json` 后缀之后的词干**、**大写**。
WINDOWS_RESERVED_FILENAMES: Final = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{number}" for number in range(1, 10)}
    | {f"LPT{number}" for number in range(1, 10)}
)


def _require_workflow_filename(filename: str) -> str | None:
    """上传文件名的校验闸——不合规回 `None`。

    逐条复用那七个 `||` 的写法：空、超 200 **字节**（`Buffer.byteLength(…, "utf8")`）、含 `/`、
    含 `\\`、**以 `.` 开头**（`.json` 自己也落在这里）、含控制字符 `\\x00-\\x1f`、
    不以 `.json` 结尾（**大小写不敏感**）、词干撞 Windows 保留名。
    ★ 先去空白——判的是**trim 之后**那个串，
    与  的 `displayName` 共用同一处置。
    ★ 但**不 strip 之外的东西**：名字里的空格原样保留（`h3 v2.json` 合法）。
    """
    from canvas.value_semantics import trim_text

    normalized = trim_text(filename)
    if not normalized:
        return None
    stem = normalized[: -len(WORKFLOW_FILE_SUFFIX)] if normalized.lower().endswith(
        WORKFLOW_FILE_SUFFIX
    ) else normalized
    if (
        len(normalized.encode("utf-8")) > MAX_WORKFLOW_NAME_BYTES
        or "/" in normalized
        or "\\" in normalized
        or normalized.startswith(".")
        or any(ord(character) < 0x20 for character in normalized)
        or not normalized.lower().endswith(WORKFLOW_FILE_SUFFIX)
        or stem.upper() in WINDOWS_RESERVED_FILENAMES
    ):
        return None
    return normalized


def _unique_workflow_id(root: "Path", filename: str) -> str | None:
    """重名退避。

    第 0 次用原名；第 n 次为 `<词干>-<n>.json`；走满 9999 次回 `None`
    （调用方据此回 400 `同名工作流文件过多`）。
    ★ 重名判定采用"先查存在性再写"——单机单写者，且这里**没有第二个写者**
    （工作流目录只由本路由与人在盘上改），所以那点竞态窗口不承重（记录）。
    """
    stem = filename[: -len(WORKFLOW_FILE_SUFFIX)]
    for index in range(MAX_UNIQUE_WORKFLOW_INDEX + 1):
        candidate = (
            filename if index == 0 else f"{stem}-{index}{WORKFLOW_FILE_SUFFIX}"
        )
        if not (root / candidate).exists():
            return candidate[: -len(WORKFLOW_FILE_SUFFIX)]
    return None


@router.post(
    WORKFLOWS_IMPORT_PATH, status_code=IMPORT_SUCCESS_STATUS_CODE, response_model=None
)
async def import_workflow_route(file: UploadFile | None = File(default=None)) -> Any:
    """`POST /api/comfyui/workflows/import`——工作流进货口。

    | 项 | 值 |
    |---|---|
    | 成功码 | **200**（`HttpCode(200)` 把 POST 方法默认的 201 压掉） |
    | 形态 | `multipart/form-data`，字段名 **`file`**（`FileInterceptor("file")`） |
    | 回体 | `{"workflow": <七个键的那一行>}`（单键信封；行形状取本仓 `_row`） |

    ## 出口逐格

    | 情况 | 出口 |
    |---|---|
    | 没带文件 | **400** `缺少文件` |
    | 文件 0 字节 / 不是合法 JSON / 不是提交格式 | **400** ＋ 本文件那句 `WORKFLOW_FORMAT_INVALID_MESSAGE` |
    | 超 5 MB | **400** `workflow file exceeds 5242880 bytes` |
    | 文件名不合规 | **400** `workflow filename must be a safe .json filename` |
    | 重名 | 自动退避 `名字-1`、`名字-2`… |
    | 退避走满 9999 | **400** `同名工作流文件过多` |

    ★ **次序承重**（有用例钉）：没文件 → 大小 → 文件名 → 格式。因此"没文件 ＋ 超大"
    回的是**没文件**那一句。

    ★ 文件名来自 part 自己的 `filename=`（`UploadFile.filename`），不是 multipart 的普通
    字段。本仓 multipart 原生 UTF-8，latin1 转码那一跳**无对象**（记录，与 F1 同一条）。
    """

    def _invalid_upload(message: str) -> Response:
        return _json_response(
            400, {"code": INVALID_WORKFLOW_UPLOAD_CODE, "message": message}
        )

    if file is None or file.filename is None:
        return _invalid_upload(FILE_REQUIRED_MESSAGE)
    raw = await file.read()
    if len(raw) > MAX_WORKFLOW_BYTES:
        return _invalid_upload(f"workflow file exceeds {MAX_WORKFLOW_BYTES} bytes")

    filename = _require_workflow_filename(file.filename)
    if filename is None:
        return _invalid_upload(FILENAME_INVALID_MESSAGE)

    # 格式闸走**库层那一把**判据（不在路由里第二次数一遍 nodes/inputs）。
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as error:
        logger.warning("工作流进货：不是合法 JSON（%s）——按 400 处置", error)
        return _invalid_upload(WORKFLOW_FORMAT_INVALID_MESSAGE)
    try:
        _require_submission_format(payload, subject=f"工作流 {filename!r}")
    except Exception as error:  # noqa: BLE001 — 库层一切"本仓判定的失败"
        logger.warning("工作流进货：格式不符（%s）——按 400 处置", error)
        return _invalid_upload(WORKFLOW_FORMAT_INVALID_MESSAGE)

    try:
        library = WorkflowLibrary()
        # D-01：建名与写盘在库层一次做完（临时名 → link 原子发布）。不能拆成"先算名、
        # 后 write_bytes"：两进程会在两步之间同时选中同一个名字（丢文件窗口）。
        # 库层那把 id 判据（含 `:` 盘符）也在 `save` 里过；失败抛 `WorkflowIdError`，
        # 下面单独映射回「文件名不合规」那句（已记录）。
        workflow_id = await asyncio.to_thread(library.save, filename, raw)
    except WorkflowIdError as error:
        logger.warning("工作流进货：id 过不了库层那道闸（%s）——按 400 处置", error)
        return _invalid_upload(FILENAME_INVALID_MESSAGE)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-import")
    if workflow_id is None:
        return _invalid_upload(TOO_MANY_WORKFLOW_FILES_MESSAGE)

    summaries_by_id = {item.workflow_id: item for item in library.list_workflows()}
    summary = summaries_by_id.get(workflow_id)
    if summary is None:
        # 刚落的那份读不回来——**响亮地报**，不给一个查不到的 id（同样的处置见
        # `src/canvas/service.py` 的 `Canvas.create_generation_task_card` 的"没做成"那一格）。
        logger.error("工作流进货：刚落盘的 %r 读不回来", workflow_id)
        return error_response(
            RuntimeError(f"imported workflow {workflow_id!r} is not readable"),
            context="comfyui-workflow-import",
        )
    disabled_ids = await asyncio.to_thread(read_agent_disabled_workflow_ids)
    display_overrides = await asyncio.to_thread(read_workflow_display_metadata)
    return _json_response(
        200,
        {
            "workflow": _row(
                summary,
                library.load(workflow_id),
                agent_enabled=_agent_enabled_for(workflow_id, disabled_ids),
                display_name=_display_name_for(display_overrides, workflow_id),
            )
        },
    )


# ══════════════════════════════════════════════════════════════════════
# 本次改动（四）：preflight
# ══════════════════════════════════════════════════════════════════════
#
# | 项 | 值 | 依据 |
# |---|---|---|
# | 路径 | `POST /api/comfyui/workflows/preflight` | 前缀 `Controller)("api/comfyui")`＋ `Post)("workflows/preflight")` |
# | 成功码 | **200** | `HttpCode)(200)`把 POST 方法默认的 201 压掉 |
# | 入参 | 只读 `workflow_id` / `source_node_id` / `repair_operations` / `input_values` | 控制器 `preflight` |
# | 服务 | `preflightForWorkspace`，回体  | 同 |
# | 角色门 | **不加** | 网关角色判据在这里不适用；本仓没有网关角色那一层（前文／另一条路由／后续实现同一条口径） |
#
# ## ★ 本文件只做 `workflow_id` 支（拆件定案 = 本模块对应记录）
#
# 有两处"只有 `source_node_id` 支才走到"的东西，本文件**一格都不做**：
#
# ① 画布绑定解析——它要读画布上
#    `type==="file" && data.pluginId==="comfyui" && data.currentWorkflowId` 的节点
# 而本仓画布层**没有那个写口**（本模块对应记录 5-A 整组欠账的根因）；
# ② 有效节点工作流的合成（`sourceNodeId` 支）。
#
# ★ 但 `workflow_id` 那一格**不需要**它们：画布上
# 没有任何绑定节点时，解析结果就是**原样用给的那个 id**。本文件恒走这一支（已记录）。
#
# ## 三个已定案的差异（相关定案）
#
# ① **界面格式派生字段恒空**：`model_dependencies` 的提取读的是
# **界面格式图**的 `node.properties.models`；
#    本仓运行库只有提交格式 ⇒ 这一格**恒空数组**（与  的 `model_dependencies`
#    是同一件事的两面，见同一差异）。
# ② **「兼 /28 改图生效门」只留钩子**：/28 未落地，别造门——钩子点在下面
#    `preflight_route` 的编排里（`H-1` 那一行注释）。
# ③ **`source_node_id` 支不做**：收到它一律 400 ＋ 明确说不支持（与 另一条路由 **同码同文**），
#    欠账挂"等绑定层（件在飞）"那一组。
#
# ## 本节的 import：**一个都不许进文件顶部那个块**
#
# 见本文件 A6 那一节的节头：往文件上半部分插行，会把
# `tests/server/test_app_router_wiring.py` 与本文件那几处**机器可核**的引用推走
# （那个文件不在本文件允许清单里、改不了，引用闸会判红）。所以本节新增的 import
# 一律落在**本节之内**，分两种：
#
# - `canvas.*` 那几个**没有环** ⇒ 放模块层（本块在文件最末，不推任何已有行号）；
# - `server.routers.workflow_draft_params` 那一族**有环** ⇒ 只能落**函数里**。
#   环是既有的、不是本文件造的：对方模块层就写着
#   `from server.routers.comfyui_workflows import _json_response, _not_found`
#   （`workflow_draft_params.py`）。谁先把对方 import 进来，谁就会在
#   "自己那句 import 还没跑到"时被对方反向 import ⇒ 模块层放它必 `ImportError`。
#   函数里放则保证调用那一刻两个模块都已装载完毕。

import copy  # noqa: E402
import math  # noqa: E402
import re  # noqa: E402
from collections.abc import Sequence  # noqa: E402

# ★ `Path` 进模块命名空间，**本文件补的一处既有缺陷**（不是本节自己要用它）：
# 上面那五处 `-> "Path"` / `: "Path"` 注解（`_plugin_data_dir`／`agent_access_file`／
# `workflow_metadata_file`／`_write_json_atomically`／`_unique_workflow_id`）
# 都写在**函数体里 import `Path`** 的时候，于是注解里那个名字在**模块作用域**
# 从来没有被绑过 ⇒ `tests/test_annotation_names_resolve.py` 判红 5 条
# （"读注解才炸 `NameError`"那一档，正是它守的哑弹）。
# ★ Why 落在这里而不是文件顶部：顶部那个 import 块**一个字节都不许动**（见本节头）——
# 注解求值看的是"模块跑完之后的名字空间"，与 import 写在哪一行无关 ⇒ 补在这一样修好，
# 而一个已有行号都不动。函数体里那**一处**局部 `from pathlib import Path`
# （`_plugin_data_dir` 体内；另外两个带 `Path` 注解的函数只是调它）**留着不删**
# （删它会推走 579 行之后的一切引用，而它现在是**多余但无害**的一行）。
from pathlib import Path  # noqa: E402

from canvas.asset_center.zip_helpers import UNDEFINED, js_string  # noqa: E402
from canvas.text_units import utf16_length  # noqa: E402
from canvas.value_semantics import is_integer, is_truthy, trim_text  # noqa: E402

# `inputs` 这个键名与顶部那个 `NODE_KEY_CLASS_TYPE` 同源（都是**提交格式的契约**，
# 见 `src/engines/workflow_library.py` 的 `NODE_KEY_INPUTS`）——本节新用到的它，
# **照同一条判据从库层借**，
# 不在本节再写一份字面量。（顶部那个 import 块一个字节都不许动，见本节节头。）
from engines.workflow_library import NODE_KEY_INPUTS  # noqa: E402

# ── 本节自带的那个"业务拒绝" ────────────────────────────────────────────
#
# 这一族用**两种**状态码：形状/语义不过关是 400，
# 而"想改模型参数"那一格是 500。两者都带一句
# **精确**的 message，状态码是契约的一部分。所以这里用一个带 `status_code` 的
# 异常把两者收在一起，**不在两个地方各抛各的**（口径只有一处）。


class _PreflightError(Exception):
    """预检自己拒了这一发。`status_code` 与 `message` 是契约值，必须精确。"""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


BAD_REQUEST_STATUS: Final = 400
INTERNAL_ERROR_STATUS: Final = 500

# 500 那一格用的码：本仓兜底映射的同一个（`src/server/app.py` 的 `map_error_to_http` 的末行）。
INTERNAL_ERROR_CODE: Final = "INTERNAL_ERROR"

# 400 那一族的码——本边界补 `code`（错误体约定 `{code, message}`），
# 与同文件另几条同一条约定（见本模块对应记录 4）。
INVALID_WORKFLOW_PREFLIGHT_CODE: Final = "INVALID_WORKFLOW_PREFLIGHT"

WORKFLOWS_PREFLIGHT_PATH: Final = WORKFLOWS_PATH + "/preflight"
PREFLIGHT_SUCCESS_STATUS_CODE: Final = 200

# ── 请求体那四个键──────────────────────────────────

KEY_REPAIR_OPERATIONS: Final = "repair_operations"
KEY_INPUT_VALUES: Final = "input_values"
KEY_WORKFLOW_TITLE: Final = "workflow_title"
KEY_SOURCE_SHA256: Final = "source_sha256"
KEY_VALUE: Final = "value"

# ── 回体那几格────────────────

KEY_READY: Final = "ready"
KEY_ISSUES: Final = "issues"
KEY_MODEL_DEPENDENCIES: Final = "model_dependencies"

# ── issues 每项那几格──────────────────────────────

KEY_TYPE: Final = "type"
KEY_NODE_ID: Final = "node_id"
KEY_NODE_TYPE: Final = "node_type"
KEY_PARAMETER: Final = "parameter"
KEY_MEDIA_KIND: Final = "media_kind"
KEY_CURRENT_VALUE: Final = "current_value"
ISSUE_TYPE_MISSING_INPUT: Final = "missing_input"

# ── 五种改图操作的形状键──────────────────────────

OP_SET_NODE_PARAMETER: Final = "set_node_parameter"
OP_ADD_NODE: Final = "add_node"
OP_REMOVE_NODE: Final = "remove_node"
OP_CONNECT: Final = "connect"
OP_DISCONNECT: Final = "disconnect"

KEY_NODE_REF: Final = "node_ref"
KEY_REF: Final = "ref"
KEY_NODE_TYPE_FIELD: Final = "node_type"
KEY_TITLE: Final = "title"
KEY_POSITION: Final = "position"
KEY_PARAMETERS: Final = "parameters"
KEY_INPUT: Final = "input"
KEY_FROM_OUTPUT: Final = "from_output"
KEY_TO_INPUT: Final = "to_input"
KEY_FROM_NODE_ID: Final = "from_node_id"
KEY_FROM_NODE_REF: Final = "from_node_ref"
KEY_TO_NODE_ID: Final = "to_node_id"
KEY_TO_NODE_REF: Final = "to_node_ref"

# ── 对象清单里那两格────────────────────────────────

KEY_OUTPUT_NODE: Final = "output_node"

# ── 几条上限与文案（**精确**的契约值）───────────────────────────────────

# `requireEditOperations` / `requireRunInputValues` 的条数闸：1..100（**两端都含**）。
EDIT_OPERATIONS_MIN: Final = 1
EDIT_OPERATIONS_MAX: Final = 100
INPUT_VALUES_MIN: Final = 1
INPUT_VALUES_MAX: Final = 100

# 两处文本格的上界——**JS 的 `.length`**
# （UTF-16 码元数），不是 Python 的码点数，所以比之前一律过 `utf16_length`。
EDIT_TEXT_MAX_LENGTH: Final = 200
PARAMETER_VALUE_MAX_LENGTH: Final = 20000

EDIT_OPERATIONS_COUNT_MESSAGE: Final = "operations must contain from 1 to 100 edits"
REPAIR_OPERATIONS_TYPE_MESSAGE: Final = "repair_operations only supports set_node_parameter"
INPUT_VALUES_COUNT_MESSAGE: Final = "input_values must contain from 1 to 100 values"

# `"Workflow is not enabled for Agent use"`。
NOT_AGENT_ENABLED_MESSAGE: Final = "Workflow is not enabled for Agent use"

# `isProtectedModelParameter` 的那条正则，精确抄——**只有末尾的
# `$` 换成 `\Z`**（理由见 `_is_protected_model_parameter`）。
PROTECTED_MODEL_PARAMETER_PATTERN: Final = re.compile(
    r"^(?:model(?:_name|_id)?|ckpt(?:_name)?|checkpoint(?:_name)?|vae(?:_name)?"
    r"|unet(?:_name)?|clip(?:_name)?|lora(?:_name)?|diffusion_model(?:_name)?)\Z",
    re.IGNORECASE,
)


def _js_number(value: Any) -> bool:
    """`typeof value === "number"`（**布尔不算**）——判据本体只有一处，这里仅做转接。

    本仓那份实现住在 `workflow_draft_params._is_js_number`（另一条路由落地时立的）。**不要
    在这里再写一份** `not isinstance(value, bool) and isinstance(value, (int, float))`：
    那条 `bool` 例外是**踩出来**的（Python 里 `bool` 是 `int` 的子类、JS 里布尔的
    `typeof` 是 `"boolean"`），复制一份就是复制那个坑。
    """
    from server.routers.workflow_draft_params import _is_js_number

    return _is_js_number(value)


def _finite_js_number(value: Any) -> bool:
    """`Number.isFinite(value)`——上面那条 **＋** "不是 ±∞ / NaN"。

    ⚠️ **超界整数那一格**（与 `workflow_draft_params._finite_option` 同一处置）：
    JSON 数按**双精度**语义读时 `1e400` 即 `Infinity` ⇒ `Number.isFinite` 为假 ⇒ 抛；
    本仓 `json.loads` 给的是**任意精度 `int`**，
    而 `math.isfinite(10**400)` 会抛 `OverflowError`（`int too large to convert to
    float`）——不接住它，这一格就会从"回 400 那句"变成框架兜底的笼统 500。
    """
    if not _js_number(value):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _require_edit_operations(value: Any) -> list[dict[str, Any]]:
    """`requireEditOperations`——条数闸 **1..100**（两端都含）。"""
    if not isinstance(value, list) or not EDIT_OPERATIONS_MIN <= len(value) <= EDIT_OPERATIONS_MAX:
        raise _PreflightError(BAD_REQUEST_STATUS, EDIT_OPERATIONS_COUNT_MESSAGE)
    return [_require_edit_operation(entry, index) for index, entry in enumerate(value)]


def _require_repair_operations(value: Any) -> list[dict[str, Any]]:
    """`requireRepairOperations`——先过五种形状闸，再仅保留 `set_node_parameter`。

    ★ **次序承重**（对齐要点）：**先**做逐条形状归一（五档各自抛各自的形状错）
    **再**判类型。因此 `[{"type":"add_node"}]`
    （缺 `ref`）回的是 `operations[0].ref is invalid`，**不是**那句"只支持
    set_node_parameter"。这一条有用例钉。
    """
    operations = _require_edit_operations(value)
    if any(operation[KEY_TYPE] != OP_SET_NODE_PARAMETER for operation in operations):
        raise _PreflightError(BAD_REQUEST_STATUS, REPAIR_OPERATIONS_TYPE_MESSAGE)
    return operations


def _require_edit_operation(value: Any, index: int) -> dict[str, Any]:
    """`requireEditOperation`——**五种**操作的形状闸 ＋ 归一。

    ## 归一（并非"校验完原样返回"）

    五档各自**重建**一个新对象：交给服务层的是这一份，键与键序都是契约值。
    `set_node_parameter` 那一档还要做二选一收窄：`node_id` / `node_ref` **恰一个**，
    给了哪一格就只留哪一格（`...selector.nodeId ? {node_id} : {node_ref}`）。

    ## 三个 `void 0` 与 `null` 的分岔（**此处确有分岔**）

    | 格 | `undefined`（键不在） | `null`（键是 null） |
    |---|---|---|
    | `text(field, false)` | 回 `undefined`（合法的"没给"） | **抛** `is invalid` |
    | `parameterValue` / `input_values[i].value` | **抛** `must be a scalar value` | 收（标量里的 `null`） |
    | `position` / `parameters` | 跳过（合法缺省） | **抛** |

    ⇒ 取"键不在"要用 `record.get(field, UNDEFINED)`，**不能**用 `record.get(field)`
    （那会把 `undefined` 与 `null` 塌成一格，上面三行当场分岔）。
    """
    if not isinstance(value, Mapping):
        raise _PreflightError(BAD_REQUEST_STATUS, f"operations[{index}] must be an object")
    record = value
    operation_type = record.get(KEY_TYPE, UNDEFINED)

    def text(field: str, required: bool = True) -> Any:
        """`text`：非串 / trim 后为空 / 超过 200 码元 ⇒ 抛。"""
        field_value = record.get(field, UNDEFINED)
        if field_value is UNDEFINED and not required:
            return UNDEFINED
        if (
            not isinstance(field_value, str)
            or trim_text(field_value) == ""
            or utf16_length(field_value) > EDIT_TEXT_MAX_LENGTH
        ):
            raise _PreflightError(BAD_REQUEST_STATUS, f"operations[{index}].{field} is invalid")
        return trim_text(field_value)

    def slot(field: str) -> Any:
        """`slot`：**串**按"非空且 ≤200"，**非串**按"非负整数"。

        ⚠️ 那个 `&&` 的语义是**两道闸都不过才抛**：串那一支走到这里时 `Number.isInteger`
        必为假 ⇒ 右半边恒真 ⇒ 等价于"串只按串的判据判"；数那一支左边恒真 ⇒
        等价于"仅按非负整数判"。保留 `and`，不拆成两个 `if`。
        """
        field_value = record.get(field, UNDEFINED)
        if (
            not isinstance(field_value, str)
            or trim_text(field_value) == ""
            or utf16_length(field_value) > EDIT_TEXT_MAX_LENGTH
        ) and (not is_integer(field_value) or field_value < 0):
            raise _PreflightError(BAD_REQUEST_STATUS, f"operations[{index}].{field} is invalid")
        return trim_text(field_value) if isinstance(field_value, str) else field_value

    def node_selector(id_field: str, ref_field: str) -> tuple[Any, Any]:
        """`nodeSelector`：两格**恰一个**，多一个或少一个都抛。"""
        node_id = text(id_field, False)
        node_ref = text(ref_field, False)
        if (node_id is not UNDEFINED) + (node_ref is not UNDEFINED) != 1:
            raise _PreflightError(
                BAD_REQUEST_STATUS,
                f"operations[{index}] requires exactly one of {id_field} or {ref_field}",
            )
        return node_id, node_ref

    def parameter_value(field_value: Any, label: str) -> Any:
        """`parameterValue`：标量／串长 ≤ 20000 码元／有限数。"""
        if (
            field_value is not None
            and not isinstance(field_value, str)
            and not isinstance(field_value, bool)
            and not _js_number(field_value)
        ):
            raise _PreflightError(
                BAD_REQUEST_STATUS, f"operations[{index}].{label} must be a scalar value"
            )
        if (
            isinstance(field_value, str)
            and utf16_length(field_value) > PARAMETER_VALUE_MAX_LENGTH
        ):
            raise _PreflightError(BAD_REQUEST_STATUS, f"operations[{index}].{label} is too long")
        if _js_number(field_value) and not _finite_js_number(field_value):
            raise _PreflightError(BAD_REQUEST_STATUS, f"operations[{index}].{label} must be finite")
        return field_value

    if operation_type == OP_SET_NODE_PARAMETER:
        node_id, node_ref = node_selector(KEY_NODE_ID, KEY_NODE_REF)
        normalized: dict[str, Any] = {KEY_TYPE: operation_type}
        if node_id is not UNDEFINED:
            normalized[KEY_NODE_ID] = node_id
        else:
            normalized[KEY_NODE_REF] = node_ref
        normalized[KEY_PARAMETER] = text(KEY_PARAMETER)
        normalized[KEY_VALUE] = parameter_value(record.get(KEY_VALUE, UNDEFINED), KEY_VALUE)
        return normalized

    if operation_type == OP_ADD_NODE:
        parameters_value = record.get(KEY_PARAMETERS, UNDEFINED)
        parameters: Any = UNDEFINED
        if parameters_value is not UNDEFINED:
            if not isinstance(parameters_value, Mapping):
                raise _PreflightError(
                    BAD_REQUEST_STATUS, f"operations[{index}].parameters is invalid"
                )
            built: dict[str, Any] = {}
            for key, field_value in parameters_value.items():
                if trim_text(key) == "" or utf16_length(key) > EDIT_TEXT_MAX_LENGTH:
                    raise _PreflightError(
                        BAD_REQUEST_STATUS, f"operations[{index}].parameters key is invalid"
                    )
                built[key] = parameter_value(field_value, f"parameters.{key}")
            parameters = built
        position = record.get(KEY_POSITION, UNDEFINED)
        if position is not UNDEFINED and (
            not isinstance(position, list)
            or len(position) != 2
            or not all(_js_number(item) and _finite_js_number(item) for item in position)
        ):
            raise _PreflightError(BAD_REQUEST_STATUS, f"operations[{index}].position is invalid")
        title = text(KEY_TITLE, False)
        added: dict[str, Any] = {
            KEY_TYPE: operation_type,
            KEY_REF: text(KEY_REF),
            KEY_NODE_TYPE_FIELD: text(KEY_NODE_TYPE_FIELD),
        }
        # ⚠️ 这三格的判据是**"给没给"**（`is not UNDEFINED`），**不能**写成
        # `is_truthy(x)`：本仓那个 `is_truthy` 对 `UNDEFINED` 这个**哨兵对象**回**真**
        # （而 JS 的 `Boolean(undefined)` 是假）⇒ 两个"没给"的可选格会被原样写进去。
        # ★ 三格都**没有**再叠一层真值判，理由各有各的，照实说：
        # ① `title` 与 ② `position`：`text(…, False)` 回的不是 `UNDEFINED` 就是一个
        #    **非空**串、`position` 回的不是 `UNDEFINED` 就是一个长度 2 的数组
        #    ⇒ 存在判与真值判**等价**，留存在判就够（留两层不会更对，只会更像在掩事）。
        # ③ `parameters` 那一格才是**真需要想一下**的：JS 里 **`{}` 也是真值**，
        #    `...parameters ? { parameters } : {}`对空对象**会**带上这一格
        #    ——而 `parameters` 在这里只可能是 `UNDEFINED` 或一个 dict，
        #    所以"存在判"正好落成那句真值判（用例钉着 `parameters: {}` 要留住）。
        if title is not UNDEFINED:
            added[KEY_TITLE] = title
        if position is not UNDEFINED:
            added[KEY_POSITION] = position
        if parameters is not UNDEFINED:
            added[KEY_PARAMETERS] = parameters
        return added

    if operation_type == OP_REMOVE_NODE:
        return {KEY_TYPE: operation_type, KEY_NODE_ID: text(KEY_NODE_ID)}

    if operation_type == OP_CONNECT:
        from_node_id, from_node_ref = node_selector(KEY_FROM_NODE_ID, KEY_FROM_NODE_REF)
        to_node_id, to_node_ref = node_selector(KEY_TO_NODE_ID, KEY_TO_NODE_REF)
        connected: dict[str, Any] = {KEY_TYPE: operation_type}
        if from_node_id is not UNDEFINED:
            connected[KEY_FROM_NODE_ID] = from_node_id
        else:
            connected[KEY_FROM_NODE_REF] = from_node_ref
        connected[KEY_FROM_OUTPUT] = slot(KEY_FROM_OUTPUT)
        if to_node_id is not UNDEFINED:
            connected[KEY_TO_NODE_ID] = to_node_id
        else:
            connected[KEY_TO_NODE_REF] = to_node_ref
        connected[KEY_TO_INPUT] = slot(KEY_TO_INPUT)
        return connected

    if operation_type == OP_DISCONNECT:
        return {
            KEY_TYPE: operation_type,
            KEY_NODE_ID: text(KEY_NODE_ID),
            KEY_INPUT: slot(KEY_INPUT),
        }

    # `String(type2)`：`undefined` / `null` / 对象 / 数组各有各的字面写法，
    # 所以走本仓既有的实现（`canvas/asset_center/zip_helpers.py` 的
    # `js_string`，它连 `undefined` 那一格都对齐了）——**不在这里再写第四份**。
    raise _PreflightError(
        BAD_REQUEST_STATUS,
        "Unsupported workflow edit operation: "
        + ("undefined" if operation_type is UNDEFINED else js_string(operation_type)),
    )


def _require_run_input_values(value: Any) -> list[dict[str, Any]]:
    """`requireRunInputValues`——`input_values` 的形状闸。

    与上面的 `operations` 一族同形：条数 **1..100**，逐条归一成
    `{node_id, parameter, value}`（`node_id` / `parameter` 非串 ⇒ 当没给 ⇒ 抛；
    `value` **缺键**（`undefined`）⇒ 抛，`null` ⇒ 收）。

    ⚠️ **一处折叠（已记录，后续更正）**：函数头那句"值为 `undefined` ⇒ 原样回
    `undefined`"折进了**本路由调用点**的 `is_truthy(...)` 真值闸
    （调用点也在同一个条件 spread 里）⇒ 对 `preflight` 这一条路**行为逐格等价**
    （`null` / `0` / `""` 两边都不进函数；`[]` / `{}` 两边都进并抛条数或形状错）。
    ⚠️ 但**运行口 `run` 有第二个调用点**：那里 `undefined` 是**合法输入**
    （回 `undefined`，调用方再用 `?.length`）。⇒ 将来运行口若要复用本函数，
    **先把这一档补回函数内**，否则"合法缺省"会变成 400 条数错。
    """
    if not isinstance(value, list) or not INPUT_VALUES_MIN <= len(value) <= INPUT_VALUES_MAX:
        raise _PreflightError(BAD_REQUEST_STATUS, INPUT_VALUES_COUNT_MESSAGE)
    items: list[dict[str, Any]] = []
    for index, entry in enumerate(value):
        if not isinstance(entry, Mapping):
            raise _PreflightError(BAD_REQUEST_STATUS, f"input_values[{index}] must be an object")
        raw_node_id = entry.get(KEY_NODE_ID)
        raw_parameter = entry.get(KEY_PARAMETER)
        node_id = trim_text(raw_node_id) if isinstance(raw_node_id, str) else ""
        parameter = trim_text(raw_parameter) if isinstance(raw_parameter, str) else ""
        if node_id == "" or utf16_length(node_id) > EDIT_TEXT_MAX_LENGTH:
            raise _PreflightError(BAD_REQUEST_STATUS, f"input_values[{index}].node_id is invalid")
        if parameter == "" or utf16_length(parameter) > EDIT_TEXT_MAX_LENGTH:
            raise _PreflightError(BAD_REQUEST_STATUS, f"input_values[{index}].parameter is invalid")
        item_value = entry.get(KEY_VALUE, UNDEFINED)
        if (
            item_value is not None
            and not isinstance(item_value, str)
            and not isinstance(item_value, bool)
            and not _js_number(item_value)
        ):
            raise _PreflightError(BAD_REQUEST_STATUS, f"input_values[{index}].value is invalid")
        if (
            isinstance(item_value, str)
            and utf16_length(item_value) > PARAMETER_VALUE_MAX_LENGTH
        ):
            raise _PreflightError(BAD_REQUEST_STATUS, f"input_values[{index}].value is too long")
        if _js_number(item_value) and not _finite_js_number(item_value):
            raise _PreflightError(BAD_REQUEST_STATUS, f"input_values[{index}].value must be finite")
        items.append({KEY_NODE_ID: node_id, KEY_PARAMETER: parameter, KEY_VALUE: item_value})
    return items


def _is_protected_model_parameter(parameter: str) -> bool:
    """`isProtectedModelParameter`——模型那几族参数名。

    ⚠️ 正则末尾由 `$` 换成 `\\Z`：JS 的 `$`（不带 `m`）只认**串尾**，Python 的 `$`
    还认"末尾换行之前" ⇒ 保留 `$` 会让 `"ckpt_name\\n"` 在 Python 侧命中、
    在脚本侧不命中。同一处置见 `workflow_draft_params.py` 的 `PROMPT_PARAMETER_PATTERN`。
    `/i` 用 `re.IGNORECASE`（同族处置见 `canvas/placeholder_lifecycle.py` 的
    `is_informative_failure_message`（`str.lower()`））。
    """
    return PROTECTED_MODEL_PARAMETER_PATTERN.match(parameter) is not None


def _assert_no_model_run_input_values(values: Sequence[Mapping[str, Any]]) -> None:
    """`assertNoModelRunInputValues`。

    ★ **它抛的是裸 `Error`，不是 `BadRequestError`**——因此是 **500**，
    而这一族另外两条断言是 400。保留这个分岔（有用例钉）：
    "改模型"属于服务端不该放行的东西，不是客户端填错。
    """
    for item in values:
        if _is_protected_model_parameter(item[KEY_PARAMETER]):
            raise _PreflightError(
                INTERNAL_ERROR_STATUS,
                f"ComfyUI model input {item[KEY_NODE_ID]}.{item[KEY_PARAMETER]} "
                "cannot be overridden at execution time",
            )


def _assert_run_input_values_match_draft_parameters(
    values: Sequence[Mapping[str, Any]], draft_parameters: Sequence[Mapping[str, Any]]
) -> None:
    """`assertRunInputValuesMatchDraftParameters`——**第二套判据**的来路。

    ★★ 它吃的 `draftParameters` **就是 另一条路由 那一张表**（每项带 `control` / `min` / `max` /
    `integer` / `values`）⇒ 本文件**复用** `workflow_draft_params.collect_draft_parameters`
    的装配，**不在这里重写一份**（重写即第二套判据，两边迟早分岔）。
    本条与 另一条路由 的 `draft-parameters` 因此**恒同尺**：同一个工作流、同一个 `controls` 判据。

    四档（键序按控制类别逐档判）：
    `media` ⇒ 必须走 `input_bindings`；`number` ⇒ 有限数 ＋ min/max/integer 三格；
    `boolean` ⇒ 必须布尔；`enum` ⇒ 必须是 `values` 里那一个；其余 ⇒ 必须是字符串。
    """
    from server.routers.workflow_draft_params import (
        CONTROL_BOOLEAN,
        CONTROL_ENUM,
        CONTROL_MEDIA,
        CONTROL_NUMBER,
        KEY_CONTROL,
        KEY_INTEGER,
        KEY_MAX,
        KEY_MIN,
        KEY_VALUES,
    )

    parameters = {
        f"{parameter[KEY_NODE_ID]}\0{parameter[KEY_PARAMETER]}": parameter
        for parameter in draft_parameters
    }
    for item in values:
        node_id = item[KEY_NODE_ID]
        parameter_name = item[KEY_PARAMETER]
        item_value = item[KEY_VALUE]
        input_name = f"{node_id}.{parameter_name}"
        parameter = parameters.get(f"{node_id}\0{parameter_name}")
        if parameter is None:
            raise _PreflightError(
                BAD_REQUEST_STATUS,
                f"ComfyUI node {node_id} has no editable input named {parameter_name}",
            )
        control = parameter[KEY_CONTROL]
        if control == CONTROL_MEDIA:
            raise _PreflightError(
                BAD_REQUEST_STATUS,
                f"ComfyUI input {input_name} is media and must use input_bindings",
            )
        if control == CONTROL_NUMBER:
            if not _js_number(item_value) or not _finite_js_number(item_value):
                raise _PreflightError(
                    BAD_REQUEST_STATUS, f"ComfyUI input {input_name} must be a finite number"
                )
            # `parameter.min !== void 0`：草稿那一格**只在是有限数时才存在**（`workflow_draft_params` 的
            # `_finite_option`），所以"取不到"与"没给"同一判据。
            minimum = parameter.get(KEY_MIN)
            if minimum is not None and item_value < minimum:
                raise _PreflightError(
                    BAD_REQUEST_STATUS,
                    f"ComfyUI input {input_name} must be at least {js_string(minimum)}",
                )
            maximum = parameter.get(KEY_MAX)
            if maximum is not None and item_value > maximum:
                raise _PreflightError(
                    BAD_REQUEST_STATUS,
                    f"ComfyUI input {input_name} must be at most {js_string(maximum)}",
                )
            if parameter.get(KEY_INTEGER) and not is_integer(item_value):
                raise _PreflightError(
                    BAD_REQUEST_STATUS, f"ComfyUI input {input_name} must be an integer"
                )
            continue
        if control == CONTROL_BOOLEAN:
            if not isinstance(item_value, bool):
                raise _PreflightError(
                    BAD_REQUEST_STATUS, f"ComfyUI input {input_name} must be a boolean"
                )
            continue
        if control == CONTROL_ENUM:
            allowed = parameter.get(KEY_VALUES) or []
            if not isinstance(item_value, str) or item_value not in allowed:
                raise _PreflightError(
                    BAD_REQUEST_STATUS,
                    f"ComfyUI input {input_name} must be one of: {', '.join(allowed)}",
                )
            continue
        if not isinstance(item_value, str):
            raise _PreflightError(
                BAD_REQUEST_STATUS, f"ComfyUI input {input_name} must be a string"
            )


def _apply_preflight_input_values(
    output: dict[str, Any], values: Sequence[Mapping[str, Any]]
) -> None:
    """`applyPreflightInputValues`——把 `input_values` **写进**那份副本。

    ★ 与上面那条断言**不重复**：断言问"这个名字是否可调参数、值是否合 `control`"，
    这一条问"这个节点在**这份 output** 里能否落笔"（节点不在 / 参数不在 /
    该格是连线）。两问都要过，**次序已定死**（断言在前）。
    """
    from server.routers.workflow_draft_params import _as_record

    for item in values:
        node_id = item[KEY_NODE_ID]
        parameter_name = item[KEY_PARAMETER]
        node = _as_record(output.get(node_id))
        if node is None:
            raise _PreflightError(BAD_REQUEST_STATUS, f"ComfyUI node {node_id} is not editable")
        inputs = _as_record(node.get(NODE_KEY_INPUTS))
        if inputs is None or parameter_name not in inputs:
            raise _PreflightError(
                BAD_REQUEST_STATUS,
                f"ComfyUI node {node_id} has no editable input named {parameter_name}",
            )
        current = inputs[parameter_name]
        if isinstance(current, list) or (current is not None and isinstance(current, Mapping)):
            raise _PreflightError(
                BAD_REQUEST_STATUS,
                f"ComfyUI input {node_id}.{parameter_name} is connected "
                "and cannot be replaced by a scalar value",
            )
        inputs[parameter_name] = item[KEY_VALUE]


def _apply_preflight_repairs(
    saved_output: Mapping[str, Any], operations: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """`applyPreflightRepairs`——在**深拷贝**上落 `repair_operations`。

    `structuredClone(savedOutput)` ⇒ `copy.deepcopy`：不深拷的话 `inputs[...] = …`
    会写穿到调用方那份本体（`workflow.api`），而预检**不该有任何副作用**。

    ⚠️ 只认 `set_node_parameter`（`requireRepairOperations` 已把别的档挡掉），
    因此此处落笔只需 `node_id` / `parameter` / `value` 三格；节点不在 / `inputs`
    不是对象 ⇒ **静默跳过**——不"顺手"报错。
    """
    from server.routers.workflow_draft_params import _as_record

    output = copy.deepcopy(saved_output)
    for operation in operations:
        raw_node_id = operation.get(KEY_NODE_ID)
        node_id = trim_text(raw_node_id) if isinstance(raw_node_id, str) else ""
        if not node_id:
            continue
        node = _as_record(output.get(node_id))
        if node is None:
            continue
        inputs = _as_record(node.get(NODE_KEY_INPUTS))
        if inputs is not None:
            inputs[operation[KEY_PARAMETER]] = operation[KEY_VALUE]
    return output


def _collect_executable_node_ids(
    output: Mapping[str, Any], object_info: Mapping[str, Any]
) -> set[str]:
    """`collectExecutableNodeIds`——从输出节点**往回**爬出可执行子图。

    三步：① 找出 `object_info[class_type].output_node === true` 的节点（**严格等于
    `true`**，不是真值）；② 一个都没有 ⇒ **全图都算**（没有输出节点的工作流
    不该因此"什么都不检查"）；③ 从它们出发沿 `inputs` 里的连线数组做反向 BFS。

    `String(value[0])` 走 `js_string`：连线那一格在提交格式里是
    `[外部节点id, 输出槽]`，而 `String(4.0)` 在 JS 里是 `"4"`（本仓已有等价物，
    不在此处写一份"差不多"的）。

    ★ ③ 里那句 `if (!nodeId) continue`：节点 id 为**空串**时
    **跳过它自己**——空串在 JS 里是假值。它仍算"可执行节点"（在 `executable` 里），
    只是不再当**往下爬的起点**。这一格可达：提交格式的顶层键允许空串
    （库层那道闸只查"成员是带非空 `class_type` 的节点对象"，`workflow_library.py`）。
    """
    from server.routers.workflow_draft_params import _as_record

    output_node_ids: list[str] = []
    for node_id, raw_node in output.items():
        node = _as_record(raw_node)
        class_type = node.get(NODE_KEY_CLASS_TYPE) if node is not None else None
        node_info = _as_record(object_info.get(class_type if isinstance(class_type, str) else ""))
        if node_info is not None and node_info.get(KEY_OUTPUT_NODE) is True:
            output_node_ids.append(node_id)
    if not output_node_ids:
        return set(output.keys())
    executable: set[str] = set(output_node_ids)
    pending = list(output_node_ids)
    while pending:
        node_id = pending.pop()
        # `if (!nodeId) continue`：空串 id 是假值 ⇒ 不从它往下爬（它自己
        # 仍算可执行）。少这一句，可执行子图会多出它外部那一层 ⇒ `issues` 会多报。
        if not node_id:
            continue
        node = _as_record(output.get(node_id))
        inputs = _as_record(node.get(NODE_KEY_INPUTS)) if node is not None else None
        if inputs is None:
            continue
        for value in inputs.values():
            if not isinstance(value, list) or len(value) < 1:
                continue
            upstream_id = js_string(value[0])
            if upstream_id not in output or upstream_id in executable:
                continue
            executable.add(upstream_id)
            pending.append(upstream_id)
    return executable


def _inspect_executable_inputs(
    output: Mapping[str, Any],
    object_info: Mapping[str, Any],
    trusted_media_values: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """`inspectExecutableInputs`——预检的**正题**：开跑前报缺什么。

    只看"可执行子图上的节点 × 对象清单里的 `input.required`"：逐条输入判
    `comfyInputMediaKind`，**是媒体输入**且 ①当前值为空 或 ②既不在信任清单、
    又不在对象清单的枚举表 ⇒ 记一条 `issue`。

    ## issue 那几格与键序

    `{type:"missing_input", node_id, node_type, parameter, media_kind[, current_value]}`。
    `current_value` **仅在非空时出现**（`...currentValue ? {current_value} : {}`）。

    ## 两处"来自对方模块"的东西（**避开第二套判据**）

    | 借的 | 从哪 | 为什么 |
    |---|---|---|
    | `_as_record` | `workflow_draft_params.py` | 记录判据的唯一实现，另一条路由已在本仓立过 |
    | `_comfy_input_media_kind` | 同上 | **同一条判据**，此处重写一份就是第二套判据 |

    `trustedMediaValues` 那一格：预检**不传**⇒ 恒空，
    因此"信任清单"这一支在预检里恒不命中；接口保留是因为运行口那一支要用。

    ## 为什么值是数组就跳过

    `if (Array.isArray(rawValue)) continue`：提交格式里连线是数组，
    "这一格被外部接了" ⇒ 不属于"缺素材"，不该报。
    """
    from server.routers.workflow_draft_params import (
        KEY_INPUT as NODE_INPUT_INFO_KEY,
        KEY_OPTIONS as NODE_INPUT_OPTIONS_KEY,
        KEY_REQUIRED as NODE_INPUT_REQUIRED_KEY,
        _as_record,
        _comfy_input_media_kind,
    )

    issues: list[dict[str, Any]] = []
    executable_node_ids = _collect_executable_node_ids(output, object_info)
    trusted_media_inputs = {
        f"{value[KEY_NODE_ID]}\0{value[KEY_PARAMETER]}\0{js_string(value[KEY_VALUE])}"
        for value in trusted_media_values
    }
    for node_id, raw_node in output.items():
        if node_id not in executable_node_ids:
            continue
        node = _as_record(raw_node)
        class_type = node.get(NODE_KEY_CLASS_TYPE) if node is not None else None
        node_type = class_type if isinstance(class_type, str) else ""
        inputs = _as_record(node.get(NODE_KEY_INPUTS)) if node is not None else None
        node_info = _as_record(object_info.get(node_type))
        input_info = (
            _as_record(node_info.get(NODE_INPUT_INFO_KEY)) if node_info is not None else None
        )
        if not node_type or inputs is None or input_info is None:
            continue
        definitions = _as_record(input_info.get(NODE_INPUT_REQUIRED_KEY)) or {}
        for parameter, raw_definition in definitions.items():
            definition = raw_definition if isinstance(raw_definition, list) else []
            definition_config = _as_record(definition[1] if len(definition) > 1 else None)
            definition_options = (
                definition_config.get(NODE_INPUT_OPTIONS_KEY)
                if definition_config is not None
                else None
            )
            first = definition[0] if definition else None
            allowed_values = (
                first
                if isinstance(first, list)
                else definition_options
                if isinstance(definition_options, list)
                else []
            )
            allowed_values = [value for value in allowed_values if isinstance(value, str)]
            raw_value = inputs.get(parameter)
            if isinstance(raw_value, list):
                continue
            current_value = raw_value if isinstance(raw_value, str) else ""
            media_kind = _comfy_input_media_kind(node_type, parameter, definition_config or {})
            if media_kind is None:
                continue
            is_trusted_run_binding = (
                f"{node_id}\0{parameter}\0{current_value}" in trusted_media_inputs
            )
            if current_value == "" or (
                not is_trusted_run_binding and current_value not in allowed_values
            ):
                issue: dict[str, Any] = {
                    KEY_TYPE: ISSUE_TYPE_MISSING_INPUT,
                    KEY_NODE_ID: node_id,
                    KEY_NODE_TYPE: node_type,
                    KEY_PARAMETER: parameter,
                    KEY_MEDIA_KIND: media_kind,
                }
                if current_value:
                    issue[KEY_CURRENT_VALUE] = current_value
                issues.append(issue)
    return issues


def _collect_run_input_values(output: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`collectRunInputValues`——回体里那份"这次跑用的值"。

    逐节点、逐输入：① 模型那几族参数**跳过**（`isProtectedModelParameter`）；
    ② 不是标量（`null` / 串 / 数 / 布尔）的跳过（连线数组、对象都在这里出局）；
    ③ 是媒体输入就带上 `media_kind`。

    ⚠️ 此处调用的是**两参**的 `comfyInputMediaKind`
    ⇒ 上传标那一路不参与判定，只看"节点类型属别 ＋ 参数名白名单"。
    """
    from server.routers.workflow_draft_params import (
        _as_record,
        _comfy_input_media_kind,
        _is_draft_scalar,
    )

    collected: list[dict[str, Any]] = []
    for node_id, raw_node in output.items():
        node = _as_record(raw_node)
        inputs = _as_record(node.get(NODE_KEY_INPUTS)) if node is not None else None
        if inputs is None:
            continue
        class_type = node.get(NODE_KEY_CLASS_TYPE)
        for parameter, value in inputs.items():
            if _is_protected_model_parameter(parameter):
                continue
            # 与草稿那一族同一条"标量才要"的判据 ⇒ 复用 `_is_draft_scalar`，不再写一份同义的谓词。
            if not _is_draft_scalar(value):
                continue
            media_kind = (
                _comfy_input_media_kind(class_type, parameter, {})
                if isinstance(class_type, str)
                else None
            )
            item: dict[str, Any] = {
                KEY_NODE_ID: node_id,
                KEY_PARAMETER: parameter,
                KEY_VALUE: value,
            }
            if media_kind is not None:
                item[KEY_MEDIA_KIND] = media_kind
            collected.append(item)
    return collected


@router.post(
    WORKFLOWS_PREFLIGHT_PATH,
    status_code=PREFLIGHT_SUCCESS_STATUS_CODE,
    response_model=None,
)
async def preflight_route(request: Request) -> Any:
    """`POST /api/comfyui/workflows/preflight`——**预检**：开跑前先报缺什么。

    ## 出口逐格

    | 情况 | 出口 |
    |---|---|
    | body 不是「恰一个」选择子（0 个或 2 个） | **400** `INVALID_WORKFLOW_SELECTOR` ／ `Provide exactly one of workflow_id or source_node_id`（与另一条路由同码同文） |
    | 只给 `source_node_id` 且该节点没绑 comfyui 工作流 | **400** `The selected canvas node is not bound to a local ComfyUI workflow`（精确） |
    | `repair_operations` / `input_values` 形状不过 | **400** ＋ 精确契约句 |
    | 这条工作流没对 agent 开 | **400** `Workflow is not enabled for Agent use`（精确） |
    | 工作流不在库里 | **404** `{WORKFLOW_NOT_FOUND}`（与详情同码同文） |
    | 对象清单拿不到且无缓存可降级 | **503** `{OBJECT_INFO_UNAVAILABLE}` |
    | `input_values` 与草稿对不上 / 落不进 output | **400** ＋ 精确契约句 |
    | `input_values` 动了模型那几族参数 | **500** ＋ 精确契约句（与上面那条 400 不是同一格） |
    | 其余（库层 / 盘面 / 对象清单读取） | **500** `{INTERNAL_ERROR, message}`（本仓统一出口） |

    ## 两处已记录的差异

    ① **选择子那道「恰一个」闸**：0 个/2 个选择子先在这里 400（#4-source 落地后仍保留
    此闸：两个都给时先拒）。那两种走法各有各的回话，与本闸不同——记录。
    ② **`workflow_title` 走显示覆盖**：详情标题取工作流清单标题，而显示覆盖
    优先展开 ⇒ 改过名的取覆盖值。本仓照此（与 `_row` 同一条）。

    ## `source_node_id` 支（#4-source 落地后）

    读三格闸（`_resolve_bound_node`）→ `workflow_id` 换成**节点绑定的那一个** → **跳过
    agent 门** → 其余骨架完全相同。`detail`（界面格式图的产物）在本仓没有对应物 ⇒
    `workflow_title` 与 `source_sha256` 都照 `workflow_id` 支那两格（记录）。

    ## 编排次序

    选择子 → `repair_operations` / `input_values` 形状闸（先 repair 后 input）
    → agent 门 → 取工作流 → 取对象清单 → 草稿装配 → 落 repairs → 落 input_values
    （三条断言次序已定死）→ 扫 issues → 收 `input_values`。
    """
    from engines.object_info_store import ObjectInfoUnavailableError
    from server.routers.workflow_draft_params import (
        EXACTLY_ONE_CODE,
        EXACTLY_ONE_MESSAGE,
        KEY_SOURCE_NODE_ID,
        OBJECT_INFO_UNAVAILABLE_CODE,
        _source_sha256,
        build_object_info_store,
        collect_draft_parameters,
    )

    body, failure = await _read_request_body(request)
    if failure is not None:
        return failure

    workflow_id = _selector_text(body, KEY_WORKFLOW_ID)
    source_node_id = _selector_text(body, KEY_SOURCE_NODE_ID)
    if int(bool(workflow_id)) + int(bool(source_node_id)) != 1:
        return _bad_request(EXACTLY_ONE_CODE, EXACTLY_ONE_MESSAGE)

    if not workflow_id:
        # ── #4-source：读三格闸解析出绑定工作流
        try:
            workflow_id, _bound_node = await _resolve_bound_node(request, source_node_id)
        except _PreflightError as error:
            return _preflight_error_response(error)
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
            return error_response(error, context="comfyui-workflow-preflight-canvas")

    try:
        repair_operations = body.get(KEY_REPAIR_OPERATIONS)
        repaired_operations = (
            _require_repair_operations(repair_operations)
            if is_truthy(repair_operations)
            else []
        )
        input_values = body.get(KEY_INPUT_VALUES)
        run_input_values = (
            _require_run_input_values(input_values) if is_truthy(input_values) else []
        )

        # 次序：解析绑定工作流之后**先**判 agent 可见性，**再**取工作流。
        # ★ `source_node_id` 那一边**跳过这道门**（节点上的绑定不再问名单）：
        # 节点上的绑定是"人已经把它摆上画布了"，不再问名单。
        disabled_ids = await asyncio.to_thread(read_agent_disabled_workflow_ids)
        if not source_node_id and not _agent_enabled_for(workflow_id, disabled_ids):
            return _bad_request(INVALID_WORKFLOW_PREFLIGHT_CODE, NOT_AGENT_ENABLED_MESSAGE)

        library = WorkflowLibrary()
        summaries_by_id = {
            item.workflow_id: item for item in library.list_workflows()
        }
        summary = summaries_by_id.get(workflow_id)
        if summary is None:
            return _not_found()
        workflow = library.load(workflow_id)
    except _PreflightError as error:
        return _preflight_error_response(error)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-preflight")

    try:
        snapshot = await build_object_info_store().read()
    except ObjectInfoUnavailableError as error:
        logger.error("工作流预检：%s", error)
        return _json_response(
            503, {"code": OBJECT_INFO_UNAVAILABLE_CODE, "message": str(error)}
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-preflight-object-info")

    try:
        # ★ 草稿装配**复用**另一条路由那一份（`workflow_draft_params.collect_draft_parameters`）：
        # 下面那条断言吃的就是它，重写一份＝第二套判据。
        draft_items, _degraded = collect_draft_parameters(
            workflow.api, snapshot.object_info
        )
        output = _apply_preflight_repairs(workflow.api, repaired_operations)
        if run_input_values:
            _assert_no_model_run_input_values(run_input_values)
            _assert_run_input_values_match_draft_parameters(run_input_values, draft_items)
            _apply_preflight_input_values(output, run_input_values)
        issues = _inspect_executable_inputs(output, snapshot.object_info)
    except _PreflightError as error:
        return _preflight_error_response(error)

    display_overrides = await asyncio.to_thread(read_workflow_display_metadata)
    display_name = _display_name_for(display_overrides, workflow_id)
    # 键序已定死：`ready, workflow_id, workflow_title, [source_node_id],
    # source_sha256, issues, model_dependencies, input_values`。
    # `source_node_id` 是**条件键**：走那一支时才出现（值＝解析出来的那个节点 id）。
    result_body: dict[str, Any] = {
        KEY_READY: not issues,
        KEY_WORKFLOW_ID: summary.workflow_id,
        KEY_WORKFLOW_TITLE: summary.display_name if display_name is None else display_name,
    }
    if source_node_id:
        result_body[KEY_SOURCE_NODE_ID] = source_node_id
    result_body[KEY_SOURCE_SHA256] = _source_sha256(workflow.api)
    result_body[KEY_ISSUES] = issues
    # 定案①：界面格式派生字段恒空（本仓运行库只有提交格式，没有 `node.properties.models`）。
    result_body[KEY_MODEL_DEPENDENCIES] = []
    result_body[KEY_INPUT_VALUES] = _collect_run_input_values(output)
    return _json_response(PREFLIGHT_SUCCESS_STATUS_CODE, result_body)


def _selector_text(payload: Mapping[str, Any], key: str) -> str:
    """`typeof body?.x === "string" ? body.x.trim() : ""`。

    ★ `trim` 使用 `trim_text`：JS 与 Python 认的空白字符集**双向不同**（JS 多认 U+FEFF、
    不认 U+0085）——若照 `str.strip()` 走，`{"workflow_id": "\\ufeff"}` 会变成一个**真的**
    id 去查盘。与 另一条路由 的 `_body_text`（`workflow_draft_params.py`）同一条判据。
    """
    value = payload.get(key)
    if not isinstance(value, str):
        return ""
    return trim_text(value)


def _bad_request(code: str, message: str) -> Response:
    """本边界的 400 体：`{code, message}`（与同文件另几条共用同一形状）。"""
    return _json_response(BAD_REQUEST_STATUS, {"code": code, "message": message})


def _preflight_error_response(error: "_PreflightError") -> Response:
    """`_PreflightError` → 出网。**400 不记 error**（被拒是客户端该改入参，与
    `http_errors.error_response` 同一口径）；500 那一格属于服务端，响亮记一条。
    """
    if error.status_code >= INTERNAL_ERROR_STATUS:
        logger.error("工作流预检失败：%s", error.message)
        return _json_response(
            error.status_code, {"code": INTERNAL_ERROR_CODE, "message": error.message}
        )
    return _json_response(
        error.status_code, {"code": INVALID_WORKFLOW_PREFLIGHT_CODE, "message": error.message}
    )


# ══════════════════════════════════════════════════════════════════════════════
# G 包·绑定四件（#5 `node-workflows` ／ #8 `open` ／ #7 `clear-deleted-bindings`
#   ＋ #4 的 `source_node_id` 半边）—— 
#
# 共同前置＝**画布绑定层**（`service.patch_node_data` ／ `replace_canvas(mutate=)`）。
# 三条路由的语义与落点：
#
# | # | 路由 | 语义 |
# |---|---|---|
# | #5 | `GET /api/comfyui/node-workflows/{source_node_id}` | 画布节点绑定的那条工作流（详情） |
# | #8 | `POST /api/comfyui/workflows/{workflow_id}/open` | 造一个绑好的画布节点 |
# | #7 | `POST /api/comfyui/workflows/{workflow_id}/clear-deleted-bindings` | 清掉指向已删工作流的绑定 |
#
# ★ **本节的总差异**（与另一条路由那条同源；逐条记录）：
# 本仓运行库只有**提交格式**、没有界面格式图，也没有节点级插件槽（
# `pluginStorage` 的 `comfyui.workflow-draft.v1`）⇒
#   ① #5 的 detail 里那族**界面格式派生字段**按已记录偏组降级（`graph` / `groups` /
#      `models` / `short_desc` 恒不出现；`inputs` / `outputs` / `link_count` 取"空"）；
#   ② #5 的**草稿写盘半**没有对应物 ⇒ 不写（`draft_*` 那几格缺省）；
#   ③ #8 造的节点读**插件货单**（`_read_comfyui_manifest()`，按三个根 user > bundled >
#      installed 找 `<root>/comfyui/manifest.json`）：货单**在** ⇒ `name` / `path` /
#      `pluginVersion` / `pluginEntry` / `pluginDisplayMode` 五格与 width×height **照声明**
#      （已裁）；货单**不在** ⇒ 只写 `pluginId` ＋ 两个字面量、尺寸走
#      820×480 兜底（已记录的降级）。
# 三处都**不另设方案**——恢复路径另行记录（备货环节留存界面格式图 / 建插件槽）。
# ══════════════════════════════════════════════════════════════════════════════

import time  # noqa: E402 — 本节的 `Date.now()` 对应物（见 `_now_ms`）
import uuid  # noqa: E402 — 节点 id（按 UUID 生成）

from canvas.constants import CANVAS_MODE_WORKFLOW  # noqa: E402
from canvas.file_node import VIEW_MODE_PREVIEW, resolve_file_node_size  # noqa: E402
from canvas.incremental_layout import resolve_derived_or_free_position  # noqa: E402
from canvas.media_node import add_node  # noqa: E402

# ★ 这个哨兵**必须**是 `update_placeholder_data` 认的那一个（#7 用它表达"抹掉这个键"）。
# ⚠️ 本仓有**好几个**同形的 `undefined` 哨兵（`zip_helpers` / `prune` / `group_ops` …），
# 它们**互不相等**——拿错一个，合并时它就是一枚普通对象值，落盘那一步 `json.dumps`
# 当场炸（跑过：`Object of type _Undefined is not JSON serializable`，本文件开发中踩过）。
# 所以这里**只有一个取用点**，并给它一个不会与"键不在"那个哨兵看串的名字。
from canvas.placeholder_lifecycle import UNDEFINED as ERASE_KEY  # noqa: E402
from canvas.protocol import COMFYUI_PLUGIN_ID  # noqa: E402

# ── 三条路径──────────────

NODE_WORKFLOWS_PATH: Final = "/api/comfyui/node-workflows/{source_node_id}"
WORKFLOW_OPEN_PATH: Final = WORKFLOW_DETAIL_PATH + "/open"
WORKFLOW_CLEAR_DELETED_BINDINGS_PATH: Final = (
    WORKFLOW_DETAIL_PATH + "/clear-deleted-bindings"
)

# 三条都**恒 200**（`@HttpCode(200)`： /；#5 是 GET 默认 200，与
# 本模块 前文 两条同一条）。
BINDING_SUCCESS_STATUS_CODE: Final = 200

# ── 画布节点那几个字段名──
#
# ⚠️ `NODE_FIELD_TYPE` 是本**画布节点**的 `type`（值是 `"file"`）；本文件另一处的
# `KEY_NODE_TYPE`（= `"node_type"`）是 **issues 每项**的键——**两者不是一回事**，
# 名字分开正是为了别把它们看串。

NODE_FIELD_TYPE: Final = "type"
NODE_FIELD_DATA: Final = "data"
NODE_FIELD_POSITIONS: Final = "positions"
NODE_FIELD_SIZE: Final = "size"
NODE_FIELD_FILE_TYPE: Final = "file"

# 节点 data 里那几格绑定键。
KEY_PLUGIN_ID: Final = "pluginId"
KEY_CURRENT_WORKFLOW_ID: Final = "currentWorkflowId"
KEY_CURRENT_WORKFLOW_NAME: Final = "currentWorkflowName"
KEY_SOURCE_TEMPLATE_ID: Final = "sourceTemplateId"
KEY_SOURCE_TEMPLATE_NAME: Final = "sourceTemplateName"

# #7 清绑定那一补丁里**要抹掉**的七个键（给 `undefined` ⇒ `JSON.stringify` 丢键；
# 另有 `comfyuiDeletedWorkflowName` 是**条件格**，取不到时它是第 8 个可被丢的键）
# 与**要落地**的三个值。
KEY_COMFYUI_INPUT_BINDINGS: Final = "comfyuiInputBindings"
KEY_COMFYUI_INPUT_WORKFLOW_ID: Final = "comfyuiInputWorkflowId"
KEY_COMFYUI_WORKFLOW_DIRTY: Final = "comfyuiWorkflowDirty"
KEY_COMFYUI_WORKFLOW_ERROR: Final = "comfyuiWorkflowError"
KEY_COMFYUI_WORKFLOW_DELETED: Final = "comfyuiWorkflowDeleted"
KEY_COMFYUI_DELETED_WORKFLOW_NAME: Final = "comfyuiDeletedWorkflowName"
KEY_HAS_WORKFLOW_CONTENT: Final = "hasWorkflowContent"
KEY_COMFYUI_WORKFLOW_REVISION: Final = "comfyuiWorkflowRevision"

# #8 造的插件节点里那两格**不是货单派生的**字面量。
KEY_VIEW_MODE: Final = "viewMode"
KEY_MODEL: Final = "model"
MODEL_PLUGIN: Final = "plugin"

# ── #5 detail 里那几格──────────────

# ⚠️ `inputs` / `outputs` 是**详情里那一族**的键（界面格式接口面的产物）；
# 本文件顶部的 `NODE_KEY_INPUTS` 是**提交格式节点**的 `inputs`——名字分开。
KEY_WORKFLOW_INPUTS: Final = "inputs"
KEY_WORKFLOW_OUTPUTS: Final = "outputs"
KEY_LINK_COUNT: Final = "link_count"
KEY_EFFECTIVE_SOURCE: Final = "effective_source"
KEY_CURRENT_WORKFLOW_ID_FIELD: Final = "current_workflow_id"
KEY_SOURCE_TEMPLATE_ID_FIELD: Final = "source_template_id"
KEY_STATE: Final = "state"
KEY_HAS_UNSAVED_CHANGES: Final = "has_unsaved_changes"

# `effectiveSource` 全库只有一个取值
# ⇒ 保留这一个字面量。**语义要照实说**：它的意思是"这份详情的正文来自这个节点
# 的草稿"；本仓没有草稿槽，正文来自**节点绑定的那条工作流**（已记录）。
EFFECTIVE_SOURCE_NODE_DRAFT: Final = "node_draft"

# `state`：`decoded.source === "template" || draftDirty ? "draft" : "saved"`。
# 本仓无精选体系、无草稿 ⇒ 恒 `"saved"`（与 `has_unsaved_changes: false` 同一件事）。
STATE_SAVED: Final = "saved"

# ── 400 面的码与句 ──────────────────────────────────────────────────────
#
# 三句 message 全部是**精确**的契约值；`code` 是本边界补的（错误体约定 `{code, message}`，
# 见前文同一条约定）。

# `resolveRuntimeWorkflow` 的节点支。
NODE_NOT_BOUND_MESSAGE: Final = (
    "The selected canvas node is not bound to a local ComfyUI workflow"
)
# 三条 400 共用一个码（同族同码见 `workflow_draft_params` 的 `EXACTLY_ONE_CODE`）。
INVALID_NODE_WORKFLOW_CODE: Final = "INVALID_NODE_WORKFLOW"

# `#8` 控制器的四句。
OPEN_TARGET_INVALID_MESSAGE: Final = "target must be current or new"
OPEN_EDITOR_TYPE_MESSAGE: Final = "open_editor must be a boolean"
OPEN_POSITION_SHAPE_MESSAGE: Final = "position must be an object with numeric x / y"
OPEN_POSITION_FINITE_MESSAGE: Final = "position.x and position.y must be finite numbers"
OPEN_SESSION_ID_REQUIRED_MESSAGE: Final = "缺少 session_id"
INVALID_WORKFLOW_OPEN_CODE: Final = "INVALID_WORKFLOW_OPEN"

# 允许的两个 `target`。默认 `"new"`。
OPEN_TARGET_VALUES: Final = ("current", "new")
OPEN_TARGET_DEFAULT: Final = "new"

# `session_id` 那一格：**键在不在**决定走哪一支（`void 0` 才走 workspace 支；
# 显式 `null` 会被 `requireSessionId` 判下来 ⇒ 400），见 `_require_open_session`。
KEY_SESSION_ID: Final = "session_id"
KEY_TARGET: Final = "target"
KEY_OPEN_EDITOR: Final = "open_editor"

# #8 回体那几格＋ 四档 `status` 的字面量。
KEY_STATUS: Final = "status"
KEY_ERROR: Final = "error"
OPEN_STATUS_WORKFLOW_NOT_FOUND: Final = "workflow_not_found"
OPEN_STATUS_FAILED: Final = "failed"
OPEN_STATUS_OPENED: Final = "opened"

# `#7` 的那一句。
ONLY_DELETED_USER_WORKFLOWS_MESSAGE: Final = (
    "Only deleted user workflows can clear canvas bindings"
)
INVALID_CLEAR_DELETED_BINDINGS_CODE: Final = "INVALID_CLEAR_DELETED_BINDINGS"

# `#8` 失败那一格的错误前言。
OPEN_DRAFT_FAILED_PREFIX: Final = "初始化 ComfyUI 节点 Draft 失败："
# 本仓这一格的原因：本仓没有草稿那一跳，"写草稿时节点不见了"那种失败
# 不存在；失败只可能是绑定没写进去（见 `open_workflow_route` 里那条写回判据）。
OPEN_BINDING_FAILED_REASON: Final = (
    "ComfyUI canvas node binding did not take effect"
)


def _binding_error_response(error: "_PreflightError", code: str) -> Response:
    """`_PreflightError` → 出网（#5 那一族）：**400 用本路由自己的码，500 归一**。

    与 `_preflight_error_response` 同一口径（400 不记 error——被拒是客户端该改入参；
    500 属于服务端，响亮记一条），差别只在"400 用哪个码"：那一条按路由分，
    因此把码作为形参传入。
    """
    if error.status_code >= INTERNAL_ERROR_STATUS:
        logger.error("画布绑定路由失败：%s", error.message)
        return _json_response(
            error.status_code, {"code": INTERNAL_ERROR_CODE, "message": error.message}
        )
    return _json_response(
        error.status_code, {"code": code, "message": error.message}
    )


def _now_ms() -> int:
    """`Date.now()` 的对应物（毫秒整数）——本仓唯一的写法是 `int(time.time() * 1000)`。

    同款写法另见 `canvas/asset_center/repo.py` 的 `_now_ms`（"全模块唯一的时间入口"）、
    `canvas/asset_center/migrations.py` 与 `canvas/audio_peaks_service.py` 的 `_now_ms`。
    本文件真正用到它的仅有 `comfyuiWorkflowRevision` 那一格。
    """
    return int(time.time() * 1000)


def _canvas_service(request: Request) -> Any:
    """本工作区的 `Canvas`（`create_app` 挂在 `app.state.canvas_service` 上）。

    ★ Why 走 `app.state` 而不做模块级单例：画布服务**同时是内存缓存、写入序号记忆
    （fence）与单写者锁的载体**（`src/server/app.py` 的 `create_app` 的 Why），每个进程只有一份。
    本文件 前文 那两条刻意**不碰**它（它们只读工作流库），本节这几条**必须**碰它——
    绑定就住在画布节点的 `data` 上。

    拿不到 ⇒ 500（把名字写进日志）：这属于**接线没做**，不是客户端的事。
    同款写法见 `server/routers/generation.py`：那一族也读同一个挂点。
    """
    service = getattr(request.app.state, "canvas_service", None)
    if service is None:
        logger.error("画布绑定路由：app.state.canvas_service 没有挂上（接线缺一件）")
        raise _PreflightError(INTERNAL_ERROR_STATUS, "canvas service is not wired")
    return service


def _node_records(canvas: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """画布上**认得出是节点**的那些行（`canvas["nodes"]` 里非对象的直接跳过）。

    防御理由与 `patch_node_data` 那一处相同（`src/canvas/service.py` 的 `Canvas.patch_node_data` 的 `isinstance` 守卫）：
    画布是从磁盘读入的，一行被手改坏的数据不该让整条路 500。
    """
    nodes = canvas.get("nodes")
    if not isinstance(nodes, list):
        return []
    return [node for node in nodes if isinstance(node, Mapping)]


def _node_data(node: Mapping[str, Any]) -> Mapping[str, Any]:
    """节点的 `data` 那一格；不是对象则当空表。"""
    data = node.get(NODE_FIELD_DATA)
    return data if isinstance(data, Mapping) else {}


async def _resolve_bound_node(
    request: Request, source_node_id: str
) -> tuple[str, Mapping[str, Any]]:
    """读三格闸：`type === "file"` ＋ `data.pluginId === "comfyui"` ＋ 非空 `data.currentWorkflowId`。


    回 `(workflow_id, 画布节点)`；闸不过即抛
    `_PreflightError(400, "The selected canvas node is not bound to a local ComfyUI workflow")`
    ——**精确**的契约句，因为它是这条路上客户端唯一能改的事。

    ## 逐格判据

    | 判据 | 这里 |
    |---|---|
    | 节点存在且 id 全等 | `_node_records` ＋ id 相等 |
    | `data.pluginId` 是字符串且等于 `comfyui` | `isinstance(…, str)`（非字符串一律判不出来） |
    | 节点 `type` 是 `file` | `NODE_FIELD_FILE_TYPE` |
    | `data.currentWorkflowId` trim 后非空 | `trim_text`（不是 `strip()`：JS 多去 BOM） |

    ★ `_PreflightError` 是**同文件**那个带 `status_code` 的私有异常（预检那一节立的）——
    这里复用它而**不再造一个同形异常**：两张同形的"业务拒绝"类迟早一处改、一处不改。
    """
    service = _canvas_service(request)
    canvas = await service.get_canvas()
    node = next(
        (
            candidate
            for candidate in _node_records(canvas)
            if candidate.get(KEY_ID) == source_node_id
        ),
        None,
    )
    if node is None or node.get(NODE_FIELD_TYPE) != NODE_FIELD_FILE_TYPE:
        raise _PreflightError(BAD_REQUEST_STATUS, NODE_NOT_BOUND_MESSAGE)
    data = _node_data(node)
    if data.get(KEY_PLUGIN_ID) != COMFYUI_PLUGIN_ID:
        raise _PreflightError(BAD_REQUEST_STATUS, NODE_NOT_BOUND_MESSAGE)
    raw_workflow_id = data.get(KEY_CURRENT_WORKFLOW_ID)
    workflow_id = trim_text(raw_workflow_id) if isinstance(raw_workflow_id, str) else ""
    if not workflow_id:
        raise _PreflightError(BAD_REQUEST_STATUS, NODE_NOT_BOUND_MESSAGE)
    return workflow_id, node


def _source_template_id(data: Mapping[str, Any]) -> str | None:
    """那个可选的 `sourceTemplateId`。

    规则：节点 `data.sourceTemplateId` 是字符串 ⇒ 取 `trim_text` 后的值（空串照收）；
    否则若工作流 id 带 `template:` 前缀 ⇒ 回该 id；两者都没有 ⇒ `None`。

    ★ 第二档（`template:` 前缀）在本仓**恒假**：本仓 id 是裸名，没有 `user:` / `template:`
    那套编码（已记录的差异）⇒ 该形参**没有必要存在**（留一个恒不用的入参只会让
    读的人以为还有一条分支）。
    ★ 第一档的取值是 `.trim()` **不带非空判断**——空串照收；"空串不出现"由下游那句
    `...sourceTemplateId ? {…} : {}` 的真值判完成，别在这里提前合并（两处判据就分岔了）。
    """
    raw = data.get(KEY_SOURCE_TEMPLATE_ID)
    return trim_text(raw) if isinstance(raw, str) else None


@router.get(NODE_WORKFLOWS_PATH, response_model=None)
async def get_node_workflow_route(source_node_id: str, request: Request) -> Any:
    """`GET /api/comfyui/node-workflows/{source_node_id}`——**画布节点那条工作流**。

    回体**就是** `detail`（这条路由把解析出的节点工作流的 `.detail`
    直接返回）。

    ## 出口逐格

    | 情况 | 出口 |
    |---|---|
    | 节点不在 / 不是 `file` / 没绑 comfyui / `currentWorkflowId` 空 | **400** `INVALID_NODE_WORKFLOW` ＋ `The selected canvas node is not bound to a local ComfyUI workflow`（精确） |
    | 绑的那条不在库里 | **404** `{WORKFLOW_NOT_FOUND}`（与 前文／另一条路由 同码同文，见本模块对应记录 2） |
    | 画布读不了 / 库层其它失败 | **500** `{INTERNAL_ERROR, message}` |
    | 正路 | **200** ＋ 下面那张键表 |

    ## 键与键序

    ```
    id, name, title, source, [short_desc], node_count, node_types, inputs, outputs,
    link_count, [groups], [models], [graph], source_node_id, effective_source,
    source_sha256, current_workflow_id, [source_template_id], state,
    has_unsaved_changes, draft_updated_at
    ```

    ## ★ 本路由的降级（界面格式那一族：已记录偏组，不另设方案）

    | 格 | 本仓 | 说明 |
    |---|---|---|
    | `node_count` / `node_types` | **提交格式**的顶层键数 / `class_type` 去重排序（与 前文 的 `_row` 同一映射） | 界面图的节点数 / `node.type` 映射到这组提交格式字段 |
    | `inputs` / `outputs` | **恒空数组**（"空得看得见"——照预检那一节 `model_dependencies` 那一条口径） | 界面图接口面的对应物 |
    | `link_count` | **恒 0**（同上） | 界面图 `links.length` 的对应物 |
    | `short_desc` / `groups` / `models` / `graph` | **恒不出现**（没有这些数据时条件键本来就不展开） | 界面格式图专属字段 |
    | `draft_updated_at` | **缺省**：本仓没有草稿槽，编一个时间戳比缺一格更坏（已记录） | 草稿的 `updated_at` 无对应物 |
    | `state` / `has_unsaved_changes` | `draftDirty` 算出来 | `"saved"` / `false`——**这一格是实话**：库里的那条就是"已保存"的正文 |
    | `source_sha256` | `sha256Json(提交格式本体)`（另一条路由已立过的那一格） | 界面图 sha 的对应物换成本体 sha |
    | `name` | 解码出的**文件路径**（`user:` id 的 base64url 载荷） | 裸 id（本仓无 id 编码） |
    | `title` | 草稿里的名字 | 工作流清单标题 + 显示覆盖（与前文详情同一条判据） |

    ★ **不做的两件事**（都不是漏）：`include_graph=true` 那一支**不实现**（图都没有，
    见上表）；**不写草稿**（画布绑定与正文的 CAS 在本仓没有草稿槽位）。
    """
    from server.routers.workflow_draft_params import (  # 环，落函数里（见  节头）
        KEY_SOURCE_NODE_ID,
        _source_sha256,
    )

    try:
        workflow_id, node = await _resolve_bound_node(request, source_node_id)
    except _PreflightError as error:
        return _binding_error_response(error, INVALID_NODE_WORKFLOW_CODE)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-node-workflow-canvas")

    try:
        library = WorkflowLibrary()
        summaries = {item.workflow_id: item for item in library.list_workflows()}
        summary = summaries.get(workflow_id)
        if summary is None:
            return _not_found()
        workflow = library.load(workflow_id)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-node-workflow")

    data = _node_data(node)
    overrides = await asyncio.to_thread(read_workflow_display_metadata)
    display_name = _display_name_for(overrides, workflow_id)
    title = summary.display_name if display_name is None else display_name
    template_id = _source_template_id(data)

    detail: dict[str, Any] = {
        KEY_ID: summary.workflow_id,
        KEY_NAME: summary.workflow_id,
        KEY_TITLE: title,
        KEY_SOURCE: SOURCE_USER,
        KEY_NODE_COUNT: len(workflow.api),
        KEY_NODE_TYPES: _node_types(workflow.api),
        KEY_WORKFLOW_INPUTS: [],
        KEY_WORKFLOW_OUTPUTS: [],
        KEY_LINK_COUNT: 0,
        KEY_SOURCE_NODE_ID: source_node_id,
        KEY_EFFECTIVE_SOURCE: EFFECTIVE_SOURCE_NODE_DRAFT,
        KEY_SOURCE_SHA256: _source_sha256(workflow.api),
        KEY_CURRENT_WORKFLOW_ID_FIELD: summary.workflow_id,
    }
    if template_id:
        detail[KEY_SOURCE_TEMPLATE_ID_FIELD] = template_id
    detail[KEY_STATE] = STATE_SAVED
    detail[KEY_HAS_UNSAVED_CHANGES] = False
    return _json_response(BINDING_SUCCESS_STATUS_CODE, detail)


# ── #8：打开（造节点 ＋ 写绑定）───────────────────────────────────────────


def _require_open_target(payload: Mapping[str, Any]) -> str:
    """`requireOpenTarget`：`undefined` ⇒ `"new"`；只认两个字面量。

    ★ **判的是"键在不在"**（`value === void 0`）⇒ 取键要用 `.get(key, UNDEFINED)`：
    写成 `.get(key)` 会把 `null` 与"没给"塌成同一格，而 `null` 需要落到 400 那句。
    """
    value = payload.get(KEY_TARGET, UNDEFINED)
    if value is UNDEFINED:
        return OPEN_TARGET_DEFAULT
    if isinstance(value, str) and value in OPEN_TARGET_VALUES:
        return value
    raise _PreflightError(BAD_REQUEST_STATUS, OPEN_TARGET_INVALID_MESSAGE)


def _require_open_editor(payload: Mapping[str, Any]) -> bool:
    """`requireOptionalBoolean(body?.open_editor, "open_editor", false)`。

    `typeof value !== "boolean"` ⇒ Python 的 `isinstance(value, bool)`：JSON 的
    `true` / `false` 才算布尔，`1` / `"true"` / `null` 一律 400（**不**做真值转换）。
    """
    value = payload.get(KEY_OPEN_EDITOR, UNDEFINED)
    if value is UNDEFINED:
        return False
    if isinstance(value, bool):
        return value
    raise _PreflightError(BAD_REQUEST_STATUS, OPEN_EDITOR_TYPE_MESSAGE)


def _require_open_position(payload: Mapping[str, Any]) -> dict[str, float] | None:
    """`requireOptionalCanvasPosition`——两道闸，各配一句文案。

    ① 非对象 / 数组 / `null` ⇒ `position must be an object with numeric x / y`
    （`!value || typeof value !== "object" || Array.isArray(value)`——`null` 被 `!value`
    收进来，与"缺键"**并非**同一格）；② 两个分量不是有限数 ⇒
    `position.x and position.y must be finite numbers`（走 `_finite_js_number`：
    同一个 `Number.isFinite`，布尔不计入、超界整数按 `Infinity` 处理）。
    """
    value = payload.get(KEY_POSITION, UNDEFINED)
    if value is UNDEFINED:
        return None
    if not isinstance(value, Mapping):
        raise _PreflightError(BAD_REQUEST_STATUS, OPEN_POSITION_SHAPE_MESSAGE)
    x = value.get("x")
    y = value.get("y")
    if not _finite_js_number(x) or not _finite_js_number(y):
        raise _PreflightError(BAD_REQUEST_STATUS, OPEN_POSITION_FINITE_MESSAGE)
    return {"x": x, "y": y}


def _require_open_session(payload: Mapping[str, Any]) -> str | None:
    """`session_id` 这一格的处理。

    ★ **判的是"键在不在"**（`body?.session_id === void 0`）：键不在 ⇒ 回 `None`
    （走 workspace 支）；键在就按 `requireSessionId` 判——非字符串，或 `trim()` 之后为空
    一律 400 `缺少 session_id`。⇒ 显式 `null` **落在 400 那一支**（JS 里
    `null === undefined` 为假），不要将两者塌成一格。
    """
    value = payload.get(KEY_SESSION_ID, UNDEFINED)
    if value is UNDEFINED:
        return None
    if isinstance(value, str) and trim_text(value):
        return trim_text(value)
    raise _PreflightError(BAD_REQUEST_STATUS, OPEN_SESSION_ID_REQUIRED_MESSAGE)


# ── 插件货单（三个根 ＋ `findPlugin`／`instantiate` 的对应物）─────
#
# 根序：`allPluginsDirs()`＝ [user, bundled?, installed]，rank
# **user > bundled > installed**；`findPlugin(id)` 在遍历结果里按 `manifest.id === id`
# 找；`instantiate("comfyui", …)` 把货单的 name／version／entry／
# [displayMode]／[width]／[height] 交给 `addPluginNode`。
# ★ 本仓没有插件注册表（已记录差异）——这里只落地这条路上用得着的那一格：
# **按同一个根序**读 `<root>/comfyui/manifest.json`，读到就用它声明的值。
# 协议约定：**有声明就用声明**，不许拿兜底值顶声明值。

STARDUST_PLUGINS_DIR_ENV_VAR: Final = "STARDUST_PLUGINS_DIR"
STARDUST_BUNDLED_PLUGINS_DIR_ENV_VAR: Final = "STARDUST_BUNDLED_PLUGINS_DIR"
STARDUST_USER_LANG_ENV_VAR: Final = "STARDUST_USER_LANG"
INSTALLED_PLUGINS_DIR_NAME: Final = "plugins"
PLUGIN_MANIFEST_FILE_NAME: Final = "manifest.json"

# 货单里那几格的键名（随安装包分发的 `resources/plugins/comfyui/manifest.json` 用的就是这些键）。
MANIFEST_KEY_ID: Final = "id"
MANIFEST_KEY_NAME: Final = "name"
MANIFEST_KEY_VERSION: Final = "version"
MANIFEST_KEY_ENTRY: Final = "entry"
MANIFEST_KEY_DISPLAY_MODE: Final = "displayMode"
MANIFEST_KEY_WIDTH: Final = "width"
MANIFEST_KEY_HEIGHT: Final = "height"
LOCALE_ZH_CN: Final = "zh-CN"
LOCALE_EN_US: Final = "en-US"

# 货单派生那几格在节点 `data` 里的键名。
# `path` 与 `pluginEntry` 写的是**同一个值**——
# 两格都留：前者是文件节点查看器的扩展名提示，后者是插件的入口（各有各的读侧）。
KEY_PLUGIN_NAME: Final = "name"
KEY_PLUGIN_PATH: Final = "path"
KEY_PLUGIN_VERSION: Final = "pluginVersion"
KEY_PLUGIN_ENTRY: Final = "pluginEntry"
KEY_PLUGIN_DISPLAY_MODE: Final = "pluginDisplayMode"

# `PLUGIN_DISPLAY_MODES`：货单那一格的取值范围。
PLUGIN_DISPLAY_MODES: Final = ("inline", "launcher")


def _user_plugins_dir() -> Path:
    """`userPluginsDir()`：`~/StardustCanvas/plugins`。

    ★ 与 `skills_service.user_skills_dir()` 同一原则：**不改本仓路径**
    ——目录不存在即视为没有这一支（空扫）；本支**没有 env 旋钮**。
    """
    import os

    from canvas.skills_service import STARDUST_ROOT_SEGMENTS

    return Path(
        os.path.join(
            os.path.expanduser("~"), *STARDUST_ROOT_SEGMENTS, INSTALLED_PLUGINS_DIR_NAME
        )
    )


def _bundled_plugins_dir() -> Path | None:
    """`bundledPluginsDir()`：`STARDUST_BUNDLED_PLUGINS_DIR`，**trim 后非空**才算。

    ⚠️ 判空看 trim 后的串，但**返回的是未 trim 的原串**（既有那一行就是这么写的：
    `envDir && envDir.trim().length > 0 ? envDir : null`）——照旧，不"顺手修"。
    """
    import os

    raw = os.environ.get(STARDUST_BUNDLED_PLUGINS_DIR_ENV_VAR)
    if not raw or trim_text(raw) == "":
        return None
    return Path(raw)


def _installed_plugins_dir() -> Path:
    """`installedPluginsDir()`：`STARDUST_PLUGINS_DIR` 有值即采用，
    否则 `hubRoot()/plugins`（空串＝没给，与 JS 假值判同一条）。"""
    import os

    from canvas.skills_service import hub_root

    override = os.environ.get(STARDUST_PLUGINS_DIR_ENV_VAR)
    base = override if override else os.path.join(hub_root(), INSTALLED_PLUGINS_DIR_NAME)
    return Path(base)


def _plugin_roots() -> list[Path]:
    """`allPluginsDirs()`＝ `[user, bundled?, installed]`，**去重且保序**。

    去重按**字符串**比较——此处同样按 `str`。
    """
    roots: list[Path] = [_user_plugins_dir()]
    bundled = _bundled_plugins_dir()
    if bundled is not None:
        roots.append(bundled)
    roots.append(_installed_plugins_dir())
    seen: set[str] = set()
    unique: list[Path] = []
    for root in roots:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        unique.append(root)
    return unique


def _read_comfyui_manifest() -> dict[str, Any] | None:
    """`findPlugin("comfyui")` 的等价物。

    依 `_plugin_roots()` 的次序找 `<root>/comfyui/manifest.json`，
    **第一个可读且 `id === "comfyui"` 的**胜出——根序即 rank（同一 rank 内才比
    semver 分胜负，本仓一个根下只认这一份货单 ⇒ 该条用不上）。

    不可读 / 非 JSON 对象 / `id` 不符 ⇒ **视为没有这一支**（同一格）。
    ★ 除 ENOENT 外一律记一条 warning：这一格就是
    warn，**不静默**（规范 7）。
    """
    for root in _plugin_roots():
        manifest_path = root / COMFYUI_PLUGIN_ID / PLUGIN_MANIFEST_FILE_NAME
        try:
            raw = manifest_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            # ENOENT ⇒ 这个根下没有这份货单，**静默**换下一个根（同一格）。
            continue
        except (OSError, UnicodeDecodeError) as error:
            logger.warning("插件货单：读不了 %s：%s", manifest_path, error)
            continue
        try:
            manifest = json.loads(raw)
        except ValueError as error:
            logger.warning("插件货单：%s 不是合法 JSON：%s", manifest_path, error)
            continue
        if not isinstance(manifest, dict):
            logger.warning("插件货单：%s 不是 JSON 对象", manifest_path)
            continue
        if manifest.get(MANIFEST_KEY_ID) != COMFYUI_PLUGIN_ID:
            logger.warning(
                "插件货单：%s 的 %s 不是 %s（按 id 匹配、不是按名称；"
                "目录名与 id 不一致的那份不入列）",
                manifest_path,
                MANIFEST_KEY_ID,
                COMFYUI_PLUGIN_ID,
            )
            continue
        return manifest
    return None


def _manifest_text(manifest: Mapping[str, Any], key: str) -> str | None:
    """从货单取一个**非空字符串**格；非字符串 / 空串 ⇒ `None`（＝该格不出现）。

    ⚠️ **一处简化（记录）**：货单的 `version`（semver）与
    `entry`（非空、相对路径、`.html`）在完整校验里是**必填**，缺了整份货单判废；
    本仓按"**哪一格声明了就取哪一格**"落地——差异只可能出现在"半坏货单"上（本机没有这种东西）。
    """
    value = manifest.get(key)
    return value if isinstance(value, str) and value else None


def _manifest_display_mode(manifest: Mapping[str, Any]) -> str | None:
    """`displayMode` 那一格：取值必须落在 `PLUGIN_DISPLAY_MODES` 内
。"""
    value = manifest.get(MANIFEST_KEY_DISPLAY_MODE)
    return value if isinstance(value, str) and value in PLUGIN_DISPLAY_MODES else None


def _manifest_dimension(manifest: Mapping[str, Any], key: str) -> Any:
    """`addPluginNode` 那两个 `requestedWidth/Height` 的判据：
    **是数**（布尔不算，`typeof` 那一格）＋ 有限 ＋ **> 0**，否则回 `None`
    （`None` ⇒ `resolve_file_node_size` 走 `FILE_PREVIEW_SIZE` 兜底）。

    货单侧另有一道尺寸校验（非数 / 不有限 / ≤0 ⇒
    整份判废；超上限也判废，返回 `Math.round`）——本仓退化为"该格当未声明"（取整由
    `resolve_file_node_size` 里同一个 `Math.round` 完成），已记录。
    """
    value = manifest.get(key)
    if _js_number(value) and _finite_js_number(value) and value > 0:
        return value
    return None


def _pick_localized(field: Any, locale: str) -> str:
    """`pickLocalized(field, lang, empty="")`：locale → `en-US` →
    `zh-CN` → **第一个键**；都没有 ⇒ `""`。

    `Object.hasOwn` 那一格 → `in`（键在不在）；取不到字符串值的格跳过（防御——
    历史数据可能出现非串值，此处只认字符串）。
    """
    if isinstance(field, str):
        return field
    if not isinstance(field, Mapping):
        return ""
    for key in (locale, LOCALE_EN_US, LOCALE_ZH_CN):
        value = field.get(key)
        if isinstance(value, str):
            return value
    for value in field.values():
        if isinstance(value, str):
            return value
    return ""


def _manifest_locale() -> str:
    """`manifestLocaleForUserLang(getUserLang())`：
    `STARDUST_USER_LANG` 以 `zh` 开头（大小写不敏感）⇒ `zh-CN`，其余情况回 `en-US`。"""
    import os

    lang = os.environ.get(STARDUST_USER_LANG_ENV_VAR) or ""
    return LOCALE_ZH_CN if lang.lower().startswith("zh") else LOCALE_EN_US


def _manifest_display_name(manifest: Mapping[str, Any]) -> str:
    """`pickLocalized(manifest.name, locale) || manifest.id`——
    取不到名字那一格即退回 `id`（"comfyui"）。"""
    picked = _pick_localized(manifest.get(MANIFEST_KEY_NAME), _manifest_locale())
    return picked if picked else COMFYUI_PLUGIN_ID


def _plugin_node_size(manifest: Mapping[str, Any] | None) -> dict[str, int]:
    """`addPluginNode` 算出的那个 size。

    `requestedWidth/Height` ＝ **货单声明的** `width`/`height`（是数＋有限＋>0 才算），
    **未声明才**走它自己那一行的兜底 `FILE_PREVIEW_SIZE`，再各自 `max` 到下限
。这一整段正是 `resolve_file_node_size("preview", width=…,
    height=…)` 做的事（同一份下限表、同一个 `Math.round`）⇒ **借它**，不在本层重写。

    ★ 协议约定：**货单声明了就用声明的**（随安装包分发的那份声明 711×400）。
    """
    width = (
        _manifest_dimension(manifest, MANIFEST_KEY_WIDTH) if manifest is not None else None
    )
    height = (
        _manifest_dimension(manifest, MANIFEST_KEY_HEIGHT) if manifest is not None else None
    )
    size, _warnings = resolve_file_node_size(
        VIEW_MODE_PREVIEW, width=width, height=height
    )
    return size


def _build_comfyui_node(
    canvas: Mapping[str, Any],
    *,
    node_id: str,
    position: Mapping[str, Any] | None,
    manifest: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """造一个 comfyui 插件节点。

    节点形状：`id`、`type: "file"`、`positions`（只写 `CanvasMode.Workflow` 那一档）、
    `size`；`data` 为初始字段 ＋ 货单派生的那几格，再补 `viewMode: "preview"` /
    `model: "plugin"`。

    `manifest` ＝ `_read_comfyui_manifest()` 读到的那份（**请求期**读取，见路由那一处；
    造节点在画布锁内，勿在锁里做盘上 I/O）。

    ★ **货单在** ⇒ 货单派生那五格**照声明写**（键序：
    `name`（本地化选取，取不到退回 `id`）→ `path`(=entry) → `pluginId` → `pluginVersion`
    → `pluginEntry` → 条件键 `pluginDisplayMode`）；**货单不在** ⇒ 只写 `pluginId`
    ＋ 两个字面量（该格是已记录的降级：本仓没有插件注册表时**不要**拿 id 顶名字、
    那才是自造）。尺寸同理走 `_plugin_node_size(manifest)`。

    `positions` 的键**写死 `workflow`**
    ——与 `src/canvas/media_node.py` 的 `build_media_node` 里那句 `"positions": {CANVAS_MODE_WORKFLOW: resolved_position}`（在它上面那条注里）同一条，**不跟 `canvas.mode` 走**。
    """
    size = _plugin_node_size(manifest)
    resolved_position = (
        dict(position)
        if position is not None
        else resolve_derived_or_free_position(
            canvas, None, canvas.get("mode"), size, {"verticalStacking": True}
        )
    )
    # 货单派生的五格：键序与条件展开已定死。
    data: dict[str, Any] = {}
    if manifest is not None:
        entry = _manifest_text(manifest, MANIFEST_KEY_ENTRY)
        version = _manifest_text(manifest, MANIFEST_KEY_VERSION)
        display_mode = _manifest_display_mode(manifest)
        data[KEY_PLUGIN_NAME] = _manifest_display_name(manifest)
        if entry is not None:
            data[KEY_PLUGIN_PATH] = entry
        data[KEY_PLUGIN_ID] = COMFYUI_PLUGIN_ID
        if version is not None:
            data[KEY_PLUGIN_VERSION] = version
        if entry is not None:
            data[KEY_PLUGIN_ENTRY] = entry
        if display_mode is not None:
            data[KEY_PLUGIN_DISPLAY_MODE] = display_mode
    else:
        data[KEY_PLUGIN_ID] = COMFYUI_PLUGIN_ID
    data[KEY_VIEW_MODE] = VIEW_MODE_PREVIEW
    data[KEY_MODEL] = MODEL_PLUGIN
    return {
        "id": node_id,
        NODE_FIELD_TYPE: NODE_FIELD_FILE_TYPE,
        NODE_FIELD_POSITIONS: {CANVAS_MODE_WORKFLOW: resolved_position},
        NODE_FIELD_SIZE: size,
        NODE_FIELD_DATA: data,
    }


@router.post(
    WORKFLOW_OPEN_PATH,
    status_code=BINDING_SUCCESS_STATUS_CODE,
    response_model=None,
)
async def open_workflow_route(workflow_id: str, request: Request) -> Any:
    """`POST /api/comfyui/workflows/{workflow_id}/open`——**造一个绑好的节点**。

    ## 这条路由做什么

    先校验 `target` / `open_editor` / `position` / `session_id`
    → 取工作流 → 读 comfyui 货单 → 造一个 `file` 节点（货单声明派生其五格）
    ＋ `patch_node_data` 写绑定。本仓没有渲染端与 WS 递送。

    ## ★ 回体是**本仓自定**（WS 那一半不存在）

    四档 `status` 是 `workflow_not_found` / `unknown_plugin` / `failed` /
    `no_renderer` / `opened` / `queued`。本仓**只落地能到达的那几档**：

    | 档 | 本仓 | 备注 |
    |---|---|---|
    | `workflow_not_found` | **200** ＋ `{status, workflow_id, error:"工作流不存在"}` | 取工作流失败也回一条 status——★ `error` 按本模块既定口径**归一**成那句 404 文案，不带盘上路径（记录） |
    | `unknown_plugin` | **恒不触发** | 本仓没有插件注册表：comfyui 就是这套系统本身 |
    | `failed` | 200 ＋ `{status, workflow_id, node_id, error}` | 造节点 / 写绑定失败；`error` 带本边界那句前言，已回滚（删掉刚造的那个节点） |
    | `opened` | 200 ＋ `{status, workflow_id, node_id}` | 节点已造好且绑定已落盘（"节点在了"） |
    | `no_renderer` / `queued` | **恒不可达** | 两档都挂在 WS 递送与回执上；`request_id` / `delivered` 两格同理**缺省**（记录：本仓无 WS，见 后续实现 账 399 那条口径） |

    ## 本仓**不**做的三件（逐条记录）

    ① **不写草稿**（没有槽位）；② 不记 `target` / `open_editor` 的**效果**（它们只被校验
    形状，真正消费它们的是渲染端）；③ 不看 `detail.graph` 那一族界面格式的内容。

    ## 造节点那三步（与 `create_generation_task_card` 同一个形状）

    `replace_canvas(mutate=…)` 里 `add_node`（**改动作在锁内**，`mutate` 回新对象
    ——不就地改活对象，见 `replace_canvas` 的 docstring）→ `patch_node_data` 写绑定
    → 写不成回滚（`delete_nodes`）并回 `failed`。
    """
    try:
        payload: Mapping[str, Any] = {}
        try:
            raw = await request.json()
        except Exception as error:  # noqa: BLE001 — 不是 JSON 也是一种"体不成立"
            logger.warning("工作流打开：请求体不是 JSON（%s）——按「什么都没给」处理", error)
            raw = None
        if isinstance(raw, Mapping):
            payload = raw
        elif raw is not None:
            logger.warning(
                "工作流打开：请求体不是对象（实际是 %s）——按「什么都没给」处理",
                type(raw).__name__,
            )
        # 四个校验器都在原 body 上取键（`.get(key, UNDEFINED)`）——"键不在"与
        # "键是 null"的分岔就是它们的判据（见各自 docstring）。
        target = _require_open_target(payload)
        open_editor = _require_open_editor(payload)
        position = _require_open_position(payload)
        session_id = _require_open_session(payload)
    except _PreflightError as error:
        return _bad_request(INVALID_WORKFLOW_OPEN_CODE, error.message)

    # `target` / `open_editor` / `session_id` 三格只到"形状校验"这一步为止：
    # 消费它们的是渲染端的 WS 会话，本仓没有那一层（记录，见 docstring）。
    logger.debug(
        "工作流打开：workflow_id=%s target=%s open_editor=%s session=%s pos=%s",
        workflow_id,
        target,
        open_editor,
        session_id,
        position,
    )

    try:
        library = WorkflowLibrary()
        summaries = {item.workflow_id: item for item in library.list_workflows()}
        summary = summaries.get(workflow_id)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-open")

    if summary is None:
        # 取工作流失败也回一条 status（200），**不抛**。
        return _json_response(
            BINDING_SUCCESS_STATUS_CODE,
            {
                KEY_STATUS: OPEN_STATUS_WORKFLOW_NOT_FOUND,
                KEY_WORKFLOW_ID: workflow_id,
                KEY_ERROR: WORKFLOW_NOT_FOUND_MESSAGE,
            },
        )

    overrides = await asyncio.to_thread(read_workflow_display_metadata)
    display_name = _display_name_for(overrides, workflow_id)
    title = summary.display_name if display_name is None else display_name

    try:
        service = _canvas_service(request)
        node_id = str(uuid.uuid4())
        # comfyui 货单那一跳——**请求期**读一次
        # （读到就用它声明的 name／version／entry／displayMode／width／height）。
        # Why to_thread：货单可能跨三个插件根找，是盘上 I/O；画布锁内已在别处读好。
        manifest = await asyncio.to_thread(_read_comfyui_manifest)

        def mutate(disk: Any) -> Any:
            # Why 造节点排在锁内（而不是先 `get_canvas()` 再 `replace_canvas(canvas=…)`）：
            # 位置要按**磁盘那一份**算（`resolveDerivedOrFreePosition` 读现成的节点），
            # 而"读 → 算 → 写"跨两次取锁就有丢更新窗口（`replace_canvas` 的 docstring）。
            return add_node(
                disk,
                _build_comfyui_node(
                    disk, node_id=node_id, position=position, manifest=manifest
                ),
            )

        await service.replace_canvas(mutate=mutate, source="internal")

        # 绑定写＝本体。
        # `sourceTemplateId` / `sourceTemplateName` 两格：本仓没有精选体系 ⇒ 恒
        # 给 `undefined` 同义的"删键"（`detail.source === "template"` 这一支不存在）。
        bound = await service.patch_node_data(
            node_id,
            COMFYUI_PLUGIN_ID,
            {
                KEY_CURRENT_WORKFLOW_ID: workflow_id,
                KEY_CURRENT_WORKFLOW_NAME: title,
                KEY_SOURCE_TEMPLATE_ID: ERASE_KEY,
                KEY_SOURCE_TEMPLATE_NAME: ERASE_KEY,
            },
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-open-canvas")

    if not bound:
        # 造节点的链条炸了 ⇒ 回滚 ⇒ 回 failed。
        # 本仓这一跳唯一会失败的地方是"绑定没写进去"（节点不在 / pluginId 不是 comfyui）
        # ——回滚只有一条：把刚造的那个节点删掉，别在画布上留一个半成品。
        try:
            await service.delete_nodes([node_id])
        except Exception as rollback_error:  # noqa: BLE001 — 回滚失败只记不吞
            logger.warning(
                "工作流打开：回滚节点 %s 失败：%s", node_id, rollback_error
            )
        logger.error(
            "工作流打开：节点 %s 的 comfyui 绑定没写进去（workflow_id=%s）",
            node_id,
            workflow_id,
        )
        return _json_response(
            BINDING_SUCCESS_STATUS_CODE,
            {
                KEY_STATUS: OPEN_STATUS_FAILED,
                KEY_WORKFLOW_ID: workflow_id,
                KEY_NODE_ID: node_id,
                KEY_ERROR: OPEN_DRAFT_FAILED_PREFIX + OPEN_BINDING_FAILED_REASON,
            },
        )

    return _json_response(
        BINDING_SUCCESS_STATUS_CODE,
        {
            KEY_STATUS: OPEN_STATUS_OPENED,
            KEY_WORKFLOW_ID: workflow_id,
            KEY_NODE_ID: node_id,
        },
    )


# ── #7：清掉指向已删工作流的绑定 ──────────────────────────────────────────

# 回体那两格。
KEY_CLEARED_NODE_IDS: Final = "cleared_node_ids"


@router.post(
    WORKFLOW_CLEAR_DELETED_BINDINGS_PATH,
    status_code=BINDING_SUCCESS_STATUS_CODE,
    response_model=None,
)
async def clear_deleted_bindings_route(workflow_id: str, request: Request) -> Any:
    """`POST /api/comfyui/workflows/{workflow_id}/clear-deleted-bindings`。

    **防幽灵绑定**：某条工作流被删掉之后，画布上仍指向它的节点需要清干净
    （只清当前可见工作区的绑定；别的画布各自自愈）。

    ## 出口

    | 情况 | 出口 |
    |---|---|
    | id 不是合法的工作流 id（空 / 带路径分隔符 / 保留名） | **400** `INVALID_CLEAR_DELETED_BINDINGS` ＋ `Only deleted user workflows can clear canvas bindings`（精确） |
    | 画布读不了 / 写失败 | **500** `{INTERNAL_ERROR, message}` |
    | 正路（**含"一条也没清"**） | **200** ＋ `{workflow_id, cleared_node_ids: []}` |

    ★ **这一条不查"工作流在不在"**：它的用户就是"刚删掉的那条"（本路由只解 id、
    不碰盘）。因此别在此处加存在性闸——加了它**恰恰会在唯一该干的场景里回 404**。

    ## 逐格判据

    | 判据 | 这里 |
    |---|---|
    | id 解不出 / 不是 user 来源 ⇒ 400 | 本仓 id 是裸名 ⇒ 等价判据是库层那把 id 闸（`_require_workflow_id`：空 / 分隔符 / 保留名） |
    | 路径存在性预检（历史实现是裸 `Error` ⇒ 500） | **不另设**：本仓 id 已在上一道闸里过了一遍（记录） |
    | 三格筛节点：`type === "file"` ＋ `pluginId === "comfyui"` ＋ `currentWorkflowId === workflowId` | 同（**严格相等**：不做 trim） |
    | 逐个 `patchData(nodeId, "comfyui", {…})` | `_canvas_service(...).patch_node_data(...)`——**唯一那个写口**，不另开漏斗 |
    | `cleared_node_ids` ＝写回真的那些 id（保序） | 同序（本仓**串行**执行：每笔都要取画布那把唯一的锁，并发只是排队；记录） |
    """
    try:
        _require_workflow_id(workflow_id)
    except WorkflowLibraryError:
        # 这一格的契约句：`Only deleted user workflows can clear canvas bindings`——
        # **精确**保留。
        logger.info("清绑定：%r 不是合法的工作流 id", workflow_id)
        return _bad_request(
            INVALID_CLEAR_DELETED_BINDINGS_CODE, ONLY_DELETED_USER_WORKFLOWS_MESSAGE
        )

    try:
        service = _canvas_service(request)
        canvas = await service.get_canvas()
    except _PreflightError as error:
        return _preflight_error_response(error)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-clear-deleted-bindings-canvas")

    candidates: list[tuple[str, str | None]] = []
    for node in _node_records(canvas):
        if node.get(NODE_FIELD_TYPE) != NODE_FIELD_FILE_TYPE:
            continue
        data = _node_data(node)
        if data.get(KEY_PLUGIN_ID) != COMFYUI_PLUGIN_ID:
            continue
        if data.get(KEY_CURRENT_WORKFLOW_ID) != workflow_id:
            continue
        node_id = node.get(KEY_ID)
        if not isinstance(node_id, str):
            continue
        #  那一句：先判"是不是字符串"、再判"trim 之后还有没有东西"
        # ——空串与全空白都算"没给"（落到补丁里就是那个键不出现）。
        raw_name = data.get(KEY_CURRENT_WORKFLOW_NAME)
        trimmed_name = trim_text(raw_name) if isinstance(raw_name, str) else ""
        candidates.append((node_id, trimmed_name or None))

    cleared: list[str] = []
    for node_id, deleted_workflow_name in candidates:
        try:
            applied = await service.patch_node_data(
                node_id,
                COMFYUI_PLUGIN_ID,
                _deleted_binding_patch(deleted_workflow_name),
            )
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
            return error_response(error, context="comfyui-clear-deleted-bindings")
        if applied:
            cleared.append(node_id)

    return _json_response(
        BINDING_SUCCESS_STATUS_CODE,
        {KEY_WORKFLOW_ID: workflow_id, KEY_CLEARED_NODE_IDS: cleared},
    )


def _deleted_binding_patch(deleted_workflow_name: str | None) -> dict[str, Any]:
    """清绑定那一补丁。

    ★ **七个** `undefined` 的键落成 `ERASE_KEY` 哨兵（另加 `comfyuiDeletedWorkflowName`
    这一格**条件**成 `ERASE_KEY` ⇒ 共 8 个可被丢弃的键）：`update_placeholder_data` 对它的
    处置即**删键**（净效果与 JS 那边 `JSON.stringify` 丢弃 `undefined` 自有序键精确相同，
    `placeholder_lifecycle.py` 的 `_JsUndefined` 那条 Why）。写成 `None` 是**另一格**
    ——那会在盘上留下一个 `null`。
    """
    return {
        KEY_CURRENT_WORKFLOW_ID: ERASE_KEY,
        KEY_CURRENT_WORKFLOW_NAME: ERASE_KEY,
        KEY_SOURCE_TEMPLATE_ID: ERASE_KEY,
        KEY_SOURCE_TEMPLATE_NAME: ERASE_KEY,
        KEY_COMFYUI_INPUT_BINDINGS: ERASE_KEY,
        KEY_COMFYUI_INPUT_WORKFLOW_ID: ERASE_KEY,
        KEY_COMFYUI_WORKFLOW_DIRTY: False,
        KEY_COMFYUI_WORKFLOW_ERROR: ERASE_KEY,
        KEY_COMFYUI_WORKFLOW_DELETED: True,
        KEY_COMFYUI_DELETED_WORKFLOW_NAME: (
            ERASE_KEY if deleted_workflow_name is None else deleted_workflow_name
        ),
        KEY_HAS_WORKFLOW_CONTENT: False,
        KEY_COMFYUI_WORKFLOW_REVISION: _now_ms(),
    }


# ══════════════════════════════════════════════════════════════════════
# 扩容四条 —— status／edit／saveWorkflow／saveCompletedRun 四条路由
# ══════════════════════════════════════════════════════════════════════
#
# 四条共用一组装饰器块；四条 POST 全回 200，
# status 是 GET 默认 200。
#
# ## 四件共同定案（逐条照办）
#
# ① **不建 session 作用域路由**：`runtimeSessionId` 前缀丢弃（它只是 agent 运行会话 id、
#    这一层连形状都不校验），钥匙换本仓实体（`workflow_id`／
#    `run_id`＝账本 taskId）；`runtime_session` 没有对应实现（全仓 grep 零命中）。
# ② **角色门不加**（网关角色判据在这里不适用；本仓没有网关角色那一层，
#    一律不加）。
# ③ **成功码恒 200**（压掉框架对 POST 的 201 默认）。
# ④ **body 宽收＋逐键形状闸**（无 DTO 约定：标量 body ⇒ 400；
#    本文件 `_read_request_body` 与 `workflow_run.py` 的 `_read_body_object` 是同一张判据表）。
# ⑤ **错误体 `{code,message}`**（本边界约定）。
# ⑥ 四路由**全挂本模块既有 `router`**（前文 include 吃同一对象 ⇒ 免接线、不碰 `app.py`）。
#
# ## 本节的 import：**照前几节的同一条规矩**——不进文件顶部那个块
#
# 顶部 import 块一个字节都不动（推走机器可核引用＝别的文件的哨兵必红）。本节新增：
# - `engines.*` 与 `server.routers.generation_task_query` **无环** ⇒ 放模块层（本节在
#   `__all__` 之前，不推任何已有行号）。环检查：`generation_task_query` 只 import
#   `http_errors`／`canvas.*`／`engines.*`，没有一条回到本模块。
# - `workflow_draft_params` 那一族**有环**（它模块层就 import 本模块：
#   `from server.routers.comfyui_workflows import (`）⇒ 只落**函数里**（预检那一节立的同一条规矩）。

from engines.comfyui_engine import (  # noqa: E402
    MODEL_ID_KEY,
    PARAMS_KEY,
    REFERENCE_IMAGE_KEY,
)
from engines.generation_ledger import (  # noqa: E402
    RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
    REQUEST_REPLACE_NODE_ID_KEY,
    TERMINAL_STATUS_SUCCEEDED,
)
from engines.workflow_library import MANIFEST_FILE_SUFFIX  # noqa: E402
from server.routers.generation_task_query import (  # noqa: E402
    GenerationTaskQueryNotWiredError,
    _ledger as _generation_ledger_of,
    _output_root as _generation_output_root_of,
    find_active_record,
    landed_output_files,
    task_output_directory,
)

# ── 四条路径（session 前缀被定案丢弃；钥匙换本仓实体）──────────────────────

# ① 原 `GET :runtimeSessionId/comfyui-runs/:batchId/status`。
RUN_STATUS_PATH: Final = "/api/comfyui/runs/{run_id}/status"
# ② 原 `POST :runtimeSessionId/edit-comfyui-workflow`。
WORKFLOWS_EDIT_PATH: Final = WORKFLOWS_PATH + "/edit"
# ③ 原 `POST :runtimeSessionId/save-comfyui-workflow`。
WORKFLOWS_SAVE_NODE_PATH: Final = WORKFLOWS_PATH + "/save-node-workflow"
# ④ 原 `POST :runtimeSessionId/save-comfyui-run-workflow`。
RUN_SAVE_WORKFLOW_PATH: Final = "/api/comfyui/runs/{run_id}/save-workflow"

# 成功恒 **200**。
EXPANSION_SUCCESS_STATUS_CODE: Final = 200
SERVICE_UNAVAILABLE_STATUS: Final = 503
CONFLICT_STATUS: Final = 409

# ── 本节的错误码（码是本边界补的；message 是精确的契约值）──────────────────

EXPANSION_ENGINE_NOT_WIRED_CODE: Final = "ENGINE_NOT_WIRED"
COMFYUI_BATCH_NOT_FOUND_CODE: Final = "COMFYUI_BATCH_NOT_FOUND"
BATCH_NOT_FOUND_MESSAGE: Final = "ComfyUI 批次不存在"
INVALID_WORKFLOW_EDIT_CODE: Final = "INVALID_WORKFLOW_EDIT"
INVALID_WORKFLOW_SAVE_CODE: Final = "INVALID_WORKFLOW_SAVE"
INVALID_RUN_WORKFLOW_SAVE_CODE: Final = "INVALID_RUN_WORKFLOW_SAVE"
WORKFLOW_NAME_CONFLICT_CODE: Final = "workflow_name_conflict"

# ── ① status 的两根 query 与它们的域──────────────────

KEY_AFTER_REVISION: Final = "after_revision"
KEY_WAIT_MS: Final = "wait_ms"
# `MAX_SAFE_QUERY = Number.MAX_SAFE_INTEGER`＝ 2^53 − 1。
MAX_SAFE_QUERY: Final = 2**53 - 1
# `MAX_STATUS_WAIT_MS = 25e3`。
MAX_STATUS_WAIT_MS: Final = 25000

# `run` 级 status 词表里的四档（第五档 `materializing` 没有对应实现 ⇒ 恒不产出，记录）。
RUN_STATUS_SUCCEEDED: Final = "succeeded"
RUN_STATUS_RUNNING: Final = "running"
# 批级 status 的三个终态词。
BATCH_STATUS_SUCCEEDED: Final = "succeeded"

# ── ②③④ 共用的 body 键 ────────────────────────────────────────────────

KEY_OPERATIONS: Final = "operations"
KEY_INPUT_BINDINGS: Final = "input_bindings"
# ⚠️ `workflow_draft_params.KEY_SOURCE_NODE_ID` 是那边的模块常量、本模块只有函数级 import
# （有环，见本节头）——③ 的 body 键在节内自持一份字面量（同值同源，注释钉住）。
KEY_BODY_SOURCE_NODE_ID: Final = "source_node_id"
KEY_EXPECTED_SOURCE_SHA256: Final = "expected_source_sha256"
KEY_OVERWRITE_EXISTING: Final = "overwrite_existing"
KEY_MODE: Final = "mode"
KEY_NAME: Final = "name"
KEY_RUN_ID: Final = "run_id"
KEY_OUTPUT_NODE_ID: Final = "output_node_id"
KEY_WORKSPACE_PATH: Final = "workspace_path"
KEY_SAVED: Final = "saved"
KEY_OPERATIONS_APPLIED: Final = "operations_applied"
KEY_SOURCE_NODE_ID_RESPONSE: Final = "source_node_id"

# `input_bindings` 的条数域与三格上界。
INPUT_BINDINGS_MIN: Final = 1
INPUT_BINDINGS_MAX: Final = 100
INPUT_BINDINGS_PATH_MAX_LENGTH: Final = 2000
INPUT_BINDINGS_COUNT_MESSAGE: Final = "input_bindings must contain from 1 to 100 values"

# ── ③④ 的 mode 与 name ────────────────────────────────────────────────

MODE_SAVE: Final = "save"
MODE_SAVE_AS: Final = "save_as"
MODE_COPY: Final = "copy"
MODE_OVERWRITE: Final = "overwrite"
# JS `.length`（UTF-16 码元数）——与 `MAX_WORKFLOW_NAME_BYTES`（字节）是两套判据，别看串。
EXPANSION_NAME_MAX_LENGTH: Final = 200

SOURCE_NODE_ID_REQUIRED_MESSAGE: Final = "缺少 source_node_id"
MODE_SAVE_MESSAGE: Final = "mode must be save or save_as"
MODE_RUN_MESSAGE: Final = "mode must be copy or overwrite"
NAME_REQUIRED_SAVE_AS_MESSAGE: Final = "mode 为 save_as 时必须提供 name"
NAME_REQUIRED_COPY_MESSAGE: Final = "mode 为 copy 时必须提供 name"
NAME_TOO_LONG_MESSAGE: Final = "name must be at most 200 characters"
EDIT_SOURCE_CHANGED_MESSAGE: Final = "The canvas workflow changed before it could be edited"
SAVE_SOURCE_CHANGED_MESSAGE: Final = "The canvas workflow changed before it could be saved"
#  的 ConflictError 错误句拆成两半：前半截是码、后半截是 message（记录）。
RUN_NOT_COMPLETED_MESSAGE: Final = (
    "Completed ComfyUI run not found for this session and output selection"
)


def _workflow_name_conflict_message(filename: str) -> str:
    """`A workflow named "${filename}" already exists`（后半截，必须精确；
    这一格的 `filename` 带 `.json` 后缀，保留）。"""
    return f'A workflow named "{filename}" already exists'


# ── 配方 sidecar（④ 的落点；已记录）──────────────────────────
#
# 备注：配方节若写进 `manifest` 会撞上解析器——`<id>.manifest.json` 的解析器
# `workflow_library.py` 的 `_reject_unknown_keys` **拒收一切未知键**——配方节写进去，
# `load()` 必炸 ⇒ `list_workflows` 的不变式（"列出来的每一条都必须 load 得动"）整条崩。
# 库根平铺一个 `<id>.recipe.json` 也不行：`_workflow_ids` 把一切非 `.manifest.json` 的
# `<*.json>` 都当工作流候选。
# ⇒ 唯一两侧都不碰的落点＝**库根下的子目录**：`_workflow_ids` 走 `iterdir()` 非递归，
# 子目录里的文件清单看不见、load 也不会碰。

EXPANSION_RECIPE_DIR_NAME: Final = "recipes"
EXPANSION_RECIPE_SCHEMA_VERSION: Final = 1
RECIPE_KEY_SCHEMA_VERSION: Final = "schema_version"
RECIPE_KEY_SOURCE_RUN_ID: Final = "source_run_id"
RECIPE_KEY_SOURCE_WORKFLOW_ID: Final = "source_workflow_id"
RECIPE_KEY_SOURCE_SHA256: Final = "source_sha256"
RECIPE_KEY_PARAMS: Final = "params"
RECIPE_KEY_REFERENCE_IMAGE_PATHS: Final = "reference_image_paths"
RECIPE_KEY_SAVED_AT: Final = "saved_at"


class ExpansionNotWiredError(RuntimeError):
    """这台 app 上没接引擎／账本／落点根（④① 所需三样，缺一样都答不了）。"""


def _generation_parts(request: Request) -> tuple[Any, "Path"]:
    """引擎账本与落点根——**A4 同一处挂点**（`generation_task_query._ledger`／`_output_root`
    只借不抄：另建一份账本＝第二个写入方，`generation_queue.py` 模块头同一个理由）。"""
    try:
        return _generation_ledger_of(request), _generation_output_root_of(request)
    except GenerationTaskQueryNotWiredError as error:
        logger.error("comfyui 扩容口：%s", error)
        raise ExpansionNotWiredError(str(error)) from error


def _expansion_error_response(error: "_PreflightError", code: str) -> Response:
    """本节共用的业务拒绝出口：400 用各路由自己的码，≥500 归一（与
    `_preflight_error_response`／`_binding_error_response` 同一口径；400 不记 error）。"""
    if error.status_code >= INTERNAL_ERROR_STATUS:
        logger.error("comfyui 扩容口失败：%s", error.message)
        return _json_response(
            error.status_code, {"code": INTERNAL_ERROR_CODE, "message": error.message}
        )
    return _json_response(error.status_code, {"code": code, "message": error.message})


def _query_integer_gate(
    raw: str | None, field: str, minimum: int, maximum: int
) -> tuple[int | None, Response | None]:
    """`parseOptionalInteger`：`Number(raw)` → 安全整数 → 域闸。

    `Number` 对字符串的几格照旧：trim 后空串回 0（`Number("") === 0`）、小数点形
    （`"5."`）照收；**收不了的**（记录）：十六进制（`"0x10"`，JS 回 16）、下划线分隔
    （Python `float` 独有的坑，显式拒绝）、`"Infinity"` 字面量——三者在 JS 里各有各的值，
    本仓一律归入「不是整数」那一格（query 契约只发十进制整串，已记录）。
    """
    if raw is None:
        return None, None
    text = trim_text(raw)
    parsed: float | None = None
    if text == "":
        parsed = 0.0
    elif "_" not in text:
        try:
            candidate = float(text)
        except ValueError:
            candidate = None
        if candidate is not None and math.isfinite(candidate) and candidate.is_integer():
            parsed = candidate
    if parsed is None or int(parsed) < minimum or int(parsed) > maximum:
        return None, _json_response(
            BAD_REQUEST_STATUS,
            {
                "code": INVALID_REQUEST_CODE,
                "message": f"{field} must be an integer from {minimum} to {maximum}",
            },
        )
    return int(parsed), None


def _require_run_input_bindings(body: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    """`requireRunInputBindings`——**报文精确**，归一成三键条目。

    ⚠️ `undefined`（键不在）与 `null` 的分岔是契约：键不在 ⇒ `None`（放行）；
    显式 `null` ⇒ 不是数组 ⇒ 条数那一格 400。校验完即弃（定案：本仓无草稿层可落
    `persistDraftInputBindings` 的对应物——已记录）。
    """
    if KEY_INPUT_BINDINGS not in body:
        return None
    value = body[KEY_INPUT_BINDINGS]
    if not isinstance(value, list) or not INPUT_BINDINGS_MIN <= len(value) <= INPUT_BINDINGS_MAX:
        raise _PreflightError(BAD_REQUEST_STATUS, INPUT_BINDINGS_COUNT_MESSAGE)
    entries: list[dict[str, Any]] = []
    for index, entry in enumerate(value):
        if not isinstance(entry, Mapping):
            raise _PreflightError(
                BAD_REQUEST_STATUS, f"input_bindings[{index}] must be an object"
            )
        node_id = trim_text(entry[KEY_NODE_ID]) if isinstance(entry.get(KEY_NODE_ID), str) else ""
        parameter = (
            trim_text(entry[KEY_PARAMETER]) if isinstance(entry.get(KEY_PARAMETER), str) else ""
        )
        workspace_path = (
            trim_text(entry[KEY_WORKSPACE_PATH])
            if isinstance(entry.get(KEY_WORKSPACE_PATH), str)
            else ""
        )
        if not node_id or utf16_length(node_id) > EDIT_TEXT_MAX_LENGTH:
            raise _PreflightError(
                BAD_REQUEST_STATUS, f"input_bindings[{index}].node_id is invalid"
            )
        if not parameter or utf16_length(parameter) > EDIT_TEXT_MAX_LENGTH:
            raise _PreflightError(
                BAD_REQUEST_STATUS, f"input_bindings[{index}].parameter is invalid"
            )
        if not workspace_path or utf16_length(workspace_path) > INPUT_BINDINGS_PATH_MAX_LENGTH:
            raise _PreflightError(
                BAD_REQUEST_STATUS, f"input_bindings[{index}].workspace_path is invalid"
            )
        entries.append(
            {
                KEY_NODE_ID: node_id,
                KEY_PARAMETER: parameter,
                KEY_WORKSPACE_PATH: workspace_path,
            }
        )
    return entries


# ── ① `GET /api/comfyui/runs/{run_id}/status` ───────────────────────────


@router.get(RUN_STATUS_PATH, response_model=None)
async def run_status_route(
    request: Request,
    run_id: str,
    after_revision: str | None = None,
    wait_ms: str | None = None,
) -> Any:
    """单条 run 的进度——**数据源＝账本**（定案）。

    ## 出口逐格

    | 情况 | 出口 | 依据 |
    |---|---|---|
    | `after_revision` / `wait_ms` 不是域内整数 | **400** `{field} must be an integer from {min} to {max}` | `parseOptionalInteger` |
    | 账本里没有这条（taskId 全等） | **404** `ComfyUI 批次不存在` | 精确。★ batchId 不另设 UUID 形状闸——形状不过与查无**同一出口同一句** ⇒ 本仓并入查无一格，taskId 词表不锁 UUID（现有用例即非 UUID），记录 |
    | 引擎／账本没接 | **503** `ENGINE_NOT_WIRED` | `workflow_run.py` 的同名码同值（本模块不能模块层 import 那边——它会成环，只借值） |

    ## 降级与裁剪（逐条已记录）

    - **长轮询降级**：`after_revision`／`wait_ms` 校验照旧但**恒即回、不阻塞**，
      `timed_out` 恒不投。
    - **批面裁剪**：v1 恒 count=1 ⇒ `requested_count`/`submitted_count` 恒 1、`runs[]` 恒一条；
      `queued` 查无入口（队列表无 taskId 键）、`failed` 同样查无入口（失败终态即清账）
      ⇒ 两者恒 0；`materializing` 没有对应实现 ⇒ 恒 0。
    - **完成即查无**：成功即清账（`src/engines/comfyui_engine.py` 的 `_OUTCOME_CLEAR`）
      ⇒ 完全收口的 run 回 404——`succeeded` 只在 `local_materialization_pending`
      或产物已落地时可见。
    - `runs[].output_paths` 取 outputs 落点遍历的形状（**绝对路径**——历史输出是相对路径，
      同一口径，记录）；`output_node_ids` 恒空（receipt 才有 per-node 归属，记录）；
      `runs[].error` 没有对应实现 ⇒ 恒不投（账本只留 `lastErrorCode` 码、不留话）。
    - `has_temporary_inputs`／`requires_workflow_save` 公式照旧，
      overrides 的对应关系＝账本 request 的 `params` 键；`saveSuggested` 没有对应实现 ⇒ 后者恒同前者。
    - 批级 `error_code: "billing_insufficient_balance"`没有对应实现 ⇒ 恒不投。
    """
    after_revision_value, failure = _query_integer_gate(
        after_revision, KEY_AFTER_REVISION, 0, MAX_SAFE_QUERY
    )
    if failure is not None:
        return failure
    wait_ms_value, failure = _query_integer_gate(wait_ms, KEY_WAIT_MS, 0, MAX_STATUS_WAIT_MS)
    if failure is not None:
        return failure
    # 定案：长轮询降级——两个值**只校验不使用**。
    _ = after_revision_value, (wait_ms_value or 0)

    try:
        ledger, output_root = _generation_parts(request)
        records = await ledger.read_active_records()
    except ExpansionNotWiredError as error:
        return _json_response(
            SERVICE_UNAVAILABLE_STATUS,
            {"code": EXPANSION_ENGINE_NOT_WIRED_CODE, "message": str(error)},
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-run-status")

    record = find_active_record(records, run_id)
    # run 级状态：五档映射表（定案）。`local_materialization_pending`＝引擎判词"云端成了"
    # ⇒ succeeded；产物落地（A4 outputs 判据）同样是"成了"的盘面证据；其余（cloud_pending
    # 等）一律 running——保守侧：没证据说它停，就答它还在跑。
    outputs = landed_output_files(task_output_directory(output_root, run_id))
    if record is None:
        # ★  W-03 第一版（"记录没了但产物在 ⇒ 回成功"）**已撤回**。
        #   检查证伪了它的前提：**失败也会留残骸**——落点冲突与产物超限两支
        #   （`comfyui_engine.py` 的 `_await_and_collect`）都在**已落盘之后**才清账，
        #   既有测试 `tests/engines/test_comfyui_engine.py` 的
        #   `test_两条产物撞同一个落点时回失败不静默覆盖` 还精确断言"先落的那份还在"。
        #   ⇒ 那种回退会把这两类失败报成 200 succeeded。**判据必须换成带完成标记的。**
        return _json_response(
            404, {"code": COMFYUI_BATCH_NOT_FOUND_CODE, "message": BATCH_NOT_FOUND_MESSAGE}
        )
    raw_request = record.get("request")
    request_payload = raw_request if isinstance(raw_request, Mapping) else {}
    if record.get("recoveryPhase") == RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING or outputs:
        run_status = RUN_STATUS_SUCCEEDED
    else:
        run_status = RUN_STATUS_RUNNING
    succeeded_count = 1 if run_status == RUN_STATUS_SUCCEEDED else 0
    running_count = 1 if run_status == RUN_STATUS_RUNNING else 0
    # `terminal = batchSubmissionClosed && (succeeded+failed === submitted)`：
    # 后续实现 提交即闭 ⇒ 前半恒真（记录）。
    submitted_count = 1
    terminal = succeeded_count == submitted_count
    # 批级 status 公式照旧；本映射下可达的只有 succeeded／running 两格。
    if terminal:
        batch_status = BATCH_STATUS_SUCCEEDED
    else:
        batch_status = "running" if running_count > 0 else "queued"

    params = request_payload.get(PARAMS_KEY)
    has_temporary_inputs = isinstance(params, Mapping) and len(params) > 0
    raw_model_id = request_payload.get(MODEL_ID_KEY)
    workflow_id = raw_model_id if isinstance(raw_model_id, str) else ""
    raw_node_id = request_payload.get(REQUEST_REPLACE_NODE_ID_KEY)
    source_node_id = raw_node_id if isinstance(raw_node_id, str) else ""

    # `revision`＝记录 `updatedAt`（定案；不取各 receipt updatedAt 最大值）。
    raw_revision = record.get("updatedAt")
    revision = (
        raw_revision
        if isinstance(raw_revision, int) and not isinstance(raw_revision, bool)
        else 0
    )
    raw_started_at = record.get("startedAt")
    elapsed_ms = (
        max(0, _now_ms() - raw_started_at)
        if isinstance(raw_started_at, int) and not isinstance(raw_started_at, bool)
        else 0
    )

    run_entry: dict[str, Any] = {
        "prompt_id": run_id,
        "index": 0,
        "status": run_status,
        "output_paths": [str(path) for path in outputs],
        "output_node_ids": [],
    }
    raw_error_code = record.get("lastErrorCode")
    if isinstance(raw_error_code, str) and raw_error_code:
        run_entry["error_code"] = raw_error_code

    result: dict[str, Any] = {
        "batch_id": run_id,
        "workflow_id": workflow_id,
        "source_node_id": source_node_id,
        "status": batch_status,
        "terminal": terminal,
        "requested_count": 1,
        "submitted_count": submitted_count,
        "queued_count": 0,
        "running_count": running_count,
        "materializing_count": 0,
        "succeeded_count": succeeded_count,
        "failed_count": 0,
        "completed_count": succeeded_count,
        # `[workflow_title]` 条件键：库里查得到才出现。
    }
    if workflow_id:
        try:
            summaries = {
                summary.workflow_id: summary for summary in WorkflowLibrary().list_workflows()
            }
            summary = summaries.get(workflow_id)
        except Exception:  # noqa: BLE001 — 标题是装饰格：库读不动不拖垮整份状态
            summary = None
        if summary is not None:
            overrides = await asyncio.to_thread(read_workflow_display_metadata)
            display_name = _display_name_for(overrides, workflow_id)
            result["workflow_title"] = (
                summary.display_name if display_name is None else display_name
            )
    result["elapsed_ms"] = elapsed_ms
    result["revision"] = revision
    result["has_temporary_inputs"] = has_temporary_inputs
    # `saveSuggested` 没有对应实现 ⇒ 与 has_temporary_inputs 同值。
    result["requires_workflow_save"] = has_temporary_inputs
    result["runs"] = [run_entry]
    result["output_paths"] = list(run_entry["output_paths"])
    result["output_node_ids"] = []
    return _json_response(EXPANSION_SUCCESS_STATUS_CODE, result)


# ── ② `POST /api/comfyui/workflows/edit` ────────────────────────────────


def _resolve_edit_target(
    graph: Mapping[str, Any],
    node_refs: Mapping[str, str],
    operation: Mapping[str, Any],
    id_field: str,
    ref_field: str,
    index: int,
) -> str:
    """操作里的节点选择子：`node_id` 直接使用；`node_ref` 查同批 `add_node` 的记录表。

    ★ `node_ref` 是记录表里的解析键——本仓无编译桥 ⇒ 记录表就
    等于本次操作里 `add_node` 落下的那些 ref。解析不到 ⇒ 400（句式复用形状闸那一句，
    本边界补充，已记录）。
    """
    node_id = operation.get(id_field)
    if isinstance(node_id, str) and node_id:
        return node_id
    node_ref = operation.get(ref_field)
    if isinstance(node_ref, str) and node_ref:
        resolved = node_refs.get(node_ref)
        if resolved is not None:
            return resolved
    raise _PreflightError(
        BAD_REQUEST_STATUS, f"operations[{index}].{ref_field} is invalid"
    )


def _drop_dangling_links(graph: dict[str, Any], removed_node_id: str) -> None:
    """删节点后清掉指向它的悬空引用（定案：本仓无编译桥 ⇒ 补偿动作，记录）。

    提交格式里的连线＝`inputs` 值是 `[外部节点id, 输出槽]` 数组——首元全等被删 id 的
    那一格整个删掉（若留着，发活时云端会对一条不存在的外部报 400）。
    """
    for node in graph.values():
        if not isinstance(node, Mapping):
            continue
        inputs = node.get(NODE_KEY_INPUTS)
        if not isinstance(inputs, dict):
            continue
        dangling = [
            parameter
            for parameter, value in inputs.items()
            if isinstance(value, list) and value and value[0] == removed_node_id
        ]
        for parameter in dangling:
            del inputs[parameter]


def _apply_workflow_edit_operations(
    saved_api: Mapping[str, Any], operations: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """五种操作语义映射到**提交格式**（定案：编辑对象＝提交格式 JSON，判词定死）。

    | 操作 | 界面格式语料（编译桥） | 本仓（提交格式） |
    |---|---|---|
    | `set_node_parameter` | 改图节点参数 | `inputs[parameter] = value`（缺 `inputs` 就建——编辑是"搭"，比 preflight 那条"填"宽一格，记录） |
    | `remove_node` | 删图节点＋桥重编译 | 删节点＋**清悬空引用**（补偿动作，记录） |
    | `add_node` | 造图节点（含 position/title） | 落 `{class_type, inputs}`；`position`/`title` 收下忽略（界面格式概念没有对应实现，记录）；ref 即节点 id |
    | `connect` | 图连线 | `inputs[to_input] = [from_id, from_output]`（slot→提交格引用的映射由本仓定，记录；slot 的数形按 JS 对象键规则转成串） |
    | `disconnect` | 删图连线 | 删 `inputs[input]`；缺键 **no-op**（幂等半边，记录） |
    """
    graph = copy.deepcopy(saved_api)
    node_refs: dict[str, str] = {}
    for index, operation in enumerate(operations):
        operation_type = operation[KEY_TYPE]
        if operation_type == OP_SET_NODE_PARAMETER:
            node_id = _resolve_edit_target(
                graph, node_refs, operation, KEY_NODE_ID, KEY_NODE_REF, index
            )
            node = graph.get(node_id)
            if not isinstance(node, Mapping):
                raise _PreflightError(
                    BAD_REQUEST_STATUS, f"ComfyUI node {node_id} is not editable"
                )
            inputs = node.get(NODE_KEY_INPUTS)
            if not isinstance(inputs, dict):
                inputs = {}
                node[NODE_KEY_INPUTS] = inputs
            inputs[operation[KEY_PARAMETER]] = operation[KEY_VALUE]
            continue
        if operation_type == OP_REMOVE_NODE:
            node_id = operation[KEY_NODE_ID]
            if not isinstance(graph.get(node_id), Mapping):
                raise _PreflightError(
                    BAD_REQUEST_STATUS, f"ComfyUI node {node_id} is not editable"
                )
            del graph[node_id]
            _drop_dangling_links(graph, node_id)
            continue
        if operation_type == OP_ADD_NODE:
            ref = operation[KEY_REF]
            if isinstance(graph.get(ref), Mapping) or ref in node_refs:
                raise _PreflightError(BAD_REQUEST_STATUS, f"operations[{index}].ref is invalid")
            graph[ref] = {
                NODE_KEY_CLASS_TYPE: operation[KEY_NODE_TYPE_FIELD],
                NODE_KEY_INPUTS: dict(operation.get(KEY_PARAMETERS) or {}),
            }
            node_refs[ref] = ref
            continue
        if operation_type == OP_CONNECT:
            from_node_id = _resolve_edit_target(
                graph, node_refs, operation, KEY_FROM_NODE_ID, KEY_FROM_NODE_REF, index
            )
            to_node_id = _resolve_edit_target(
                graph, node_refs, operation, KEY_TO_NODE_ID, KEY_TO_NODE_REF, index
            )
            for member_id in (from_node_id, to_node_id):
                if not isinstance(graph.get(member_id), Mapping):
                    raise _PreflightError(
                        BAD_REQUEST_STATUS, f"ComfyUI node {member_id} is not editable"
                    )
            to_node = graph[to_node_id]
            inputs = to_node.get(NODE_KEY_INPUTS)
            if not isinstance(inputs, dict):
                inputs = {}
                to_node[NODE_KEY_INPUTS] = inputs
            # 提交格式的 `inputs` 键是 JSON 对象键＝串（JS 里 `inputs[5]` 也是 `"5"` 那一格）。
            inputs[str(operation[KEY_TO_INPUT])] = [from_node_id, operation[KEY_FROM_OUTPUT]]
            continue
        if operation_type == OP_DISCONNECT:
            node_id = operation[KEY_NODE_ID]
            node = graph.get(node_id)
            if not isinstance(node, Mapping):
                raise _PreflightError(
                    BAD_REQUEST_STATUS, f"ComfyUI node {node_id} is not editable"
                )
            inputs = node.get(NODE_KEY_INPUTS)
            if isinstance(inputs, dict):
                inputs.pop(str(operation[KEY_INPUT]), None)
            continue
        # 不可达（`_require_edit_operations` 已把五档外的全挡了）；留着是防御——闸将来改动时
        # 这里必须先红，不许静默落空。
        raise _PreflightError(
            BAD_REQUEST_STATUS,
            "Unsupported workflow edit operation: " + js_string(operation_type),
        )
    return graph


# ── B5 双写：agent 改提示词 ⇒ 同写节点 `data.prompt`（定案 #13）────────────
#
# Why 要有这一段：编辑在编译桥时代**永远落在节点上**（编译结果写成节点草稿，
# `writeNodeWorkflowDraft`）；本仓差异＝直改库内那份提交格式
# （见 `edit_workflow_route` docstring「与编译桥的结构差」）⇒ agent 写下的提示词
# 只在库文件里、卡面（读 `data.prompt`）看不见。定案 #8-②：写侧双写——让
# `data.prompt` 成为唯一权威展示。

# 货单里"提示词"那格的参数名（`<id>.manifest.json` 的 `params.<名>`；`h3_t2v` 实读＝`prompt`）。
PROMPT_MANIFEST_PARAM: Final = "prompt"


def _prompt_sync_value(
    manifest: Any, operations: Sequence[Mapping[str, Any]]
) -> str | None:
    """这次编辑里"agent 写下的提示词"的最终值；非提示词写就回 `None`（不双写）。

    判据三条（定案 #13-③，逐条写死、**不许放宽**）：

    1. 落点只认**该 workflow 货单声明的 `prompt`**（`manifest.params["prompt"].spots`，
       单点/多点两种写法都归一进 `spots`——与注入 `WorkflowLibrary.inject` 同一份权威）；
       货单缺失、或没声明 `prompt` ⇒ 不存在"提示词落点" ⇒ `None`；
    2. op 必须是 `set_node_parameter`、且 `(node_id, parameter)` **精确**命中某个落点；
    3. 多条命中取**最后一条**（与 `_apply_workflow_edit_operations` 的顺序应用同序），
       且该条的值必须是 **str**——非 str 不写（卡面那一格读侧只认字符串）。

    ⚠️ 记录：只认 `node_id` 寻址；`node_ref` 寻址（本次 `add_node` 的 ref）不算命中——
    货单落点是**已存在**的格，正常编辑都走 `node_id`（已记录）。
    """
    if manifest is None:
        return None
    spec = manifest.params.get(PROMPT_MANIFEST_PARAM)
    if spec is None:
        return None
    spots = {(spot.node_id, spot.input_name) for spot in spec.spots}
    last_value: Any = None
    for operation in operations:
        if operation.get(KEY_TYPE) != OP_SET_NODE_PARAMETER:
            continue
        if (operation.get(KEY_NODE_ID), operation.get(KEY_PARAMETER)) not in spots:
            continue
        last_value = operation.get(KEY_VALUE)
    return last_value if isinstance(last_value, str) else None


async def _sync_node_prompt(request: Request, node_id: str, value: str) -> None:
    """把提示词同写进节点 `data.prompt`——**只走唯一那个写口** `patch_node_data`。

    ⚠️ 这一腿**失败只 warn 记日志**、不改判请求（定案 #13-c）：工作流文件此刻已经
    写盘成功，"同写"是给卡面看的同步副本；把它升级成请求失败＝让一次**已经生效的编辑**
    回报失败，调用方重试还会拿陈旧 sha 兜圈子。库文件是权威，同步副本失败要**看得见**
    （日志），但不检查权威本身。
    """
    try:
        applied = await _canvas_service(request).patch_node_data(
            node_id, COMFYUI_PLUGIN_ID, {"prompt": value}
        )
    except Exception:  # noqa: BLE001 —— 这一腿的失败**不许**冒到请求层（定案 #13-c）
        logger.warning(
            "comfyui-workflow-edit：节点提示词同写失败（库文件已保存）node=%s",
            node_id,
            exc_info=True,
        )
        return
    if not applied:
        logger.warning(
            "comfyui-workflow-edit：节点提示词同写未获应用"
            "（节点没了或不是 comfyui 插件节点）node=%s",
            node_id,
        )


@router.post(
    WORKFLOWS_EDIT_PATH, status_code=EXPANSION_SUCCESS_STATUS_CODE, response_model=None
)
async def edit_workflow_route(request: Request) -> Any:
    """编辑一条工作流的提交格式（直改库内 JSON）。

    ## 逐格出口

    | 情况 | 出口 | 依据 |
   |---|---|---|
    | body 不是「恰一个」选择子 | **400** `Provide exactly one of workflow_id or source_node_id` | 精确（码照 `workflow_draft_params` 的 `EXACTLY_ONE_CODE`） |
    | `input_bindings` 形状不过 | **400** 精确 |  |
    | `operations` 缺/形状不过 | **400** 精确 | `_require_edit_operations` |
    | `workflow_id` 查无 | **400** `workflow does not exist` | 同族同码 |
    | `source_node_id` 未绑定 | **400** `The selected canvas node is not bound…` | 读三格闸 |
    | `expected_source_sha256` 不符 | **400** `The canvas workflow changed before it could be edited` | 精确；sha＝提交格式本体（同款处置） |
    | 对象清单拿不到 | **503** `OBJECT_INFO_UNAVAILABLE` | 同 （定案：回体带 issues；★ 503 时**一个字节不写**——object_info 在落盘之前取，记录的次序定案） |
    | 操作引用悬空（节点不在／ref 解析不到） | **400** | 本边界补（编辑直改库、没有编译桥在草稿上落——记录差异） |

    ## 与编译桥的结构差（已记录）

    编译桥那套改的是**界面格式图草稿**＋重编译＋CAS 写节点草稿；本仓无草稿层／无编译桥
    ⇒ **直改库内那份提交格式**（`workflow_id` 支与 `source_node_id` 支同一落点）。回体
    `{saved, workflow_id, [source_node_id], source_sha256, operations_applied, issues}`
    ——`node_refs`／`workflow` 两格不投（编译桥产物，没有对应实现），换 `issues`（定案）。
    ★ `workflow_id` 支的 agent 名单门备注定案清单未列 ⇒ 不做，记录。
    """
    from engines.object_info_store import ObjectInfoUnavailableError
    from server.routers.workflow_draft_params import (
        EXACTLY_ONE_CODE,
        EXACTLY_ONE_MESSAGE,
        KEY_SOURCE_NODE_ID,
        OBJECT_INFO_UNAVAILABLE_CODE,
        _source_sha256,
        build_object_info_store,
    )

    body, failure = await _read_request_body(request)
    if failure is not None:
        return failure
    workflow_id = _selector_text(body, KEY_WORKFLOW_ID)
    source_node_id = _selector_text(body, KEY_SOURCE_NODE_ID)
    if (1 if workflow_id else 0) + (1 if source_node_id else 0) != 1:
        return _bad_request(EXACTLY_ONE_CODE, EXACTLY_ONE_MESSAGE)
    try:
        # 次序：input_bindings 的闸在 operations 之前——
        # 两闸都坏时回的是 input_bindings 那一句。
        _require_run_input_bindings(body)
        operations = _require_edit_operations(body.get(KEY_OPERATIONS))
    except _PreflightError as error:
        return _expansion_error_response(error, INVALID_WORKFLOW_EDIT_CODE)

    if not workflow_id:
        try:
            workflow_id, _bound_node = await _resolve_bound_node(request, source_node_id)
        except _PreflightError as error:
            return _expansion_error_response(error, INVALID_WORKFLOW_EDIT_CODE)
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
            return error_response(error, context="comfyui-workflow-edit-canvas")

    try:
        library = WorkflowLibrary()
        known = {summary.workflow_id for summary in library.list_workflows()}
        if workflow_id not in known:
            return _json_response(
                400,
                {
                    "code": WORKFLOW_DOES_NOT_EXIST_CODE,
                    "message": WORKFLOW_DOES_NOT_EXIST_MESSAGE,
                },
            )
        workflow = library.load(workflow_id)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-edit")

    # `typeof body?.expected_source_sha256 === "string"` 才透传。
    expected_sha = body.get(KEY_EXPECTED_SOURCE_SHA256)
    current_sha = _source_sha256(workflow.api)
    if isinstance(expected_sha, str) and expected_sha != current_sha:
        return _json_response(
            400, {"code": INVALID_WORKFLOW_EDIT_CODE, "message": EDIT_SOURCE_CHANGED_MESSAGE}
        )

    try:
        edited = _apply_workflow_edit_operations(workflow.api, operations)
    except _PreflightError as error:
        return _expansion_error_response(error, INVALID_WORKFLOW_EDIT_CODE)

    try:
        snapshot = await build_object_info_store().read()
    except ObjectInfoUnavailableError as error:
        logger.error("工作流编辑：%s", error)
        return _json_response(
            SERVICE_UNAVAILABLE_STATUS,
            {"code": OBJECT_INFO_UNAVAILABLE_CODE, "message": str(error)},
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-edit-object-info")
    issues = _inspect_executable_inputs(edited, snapshot.object_info)

    try:
        # Why to_thread：整条工作流的原子落盘（临时文件＋os.replace）是盘上 I/O。
        await asyncio.to_thread(
            _write_json_atomically,
            library.root / f"{workflow_id}{WORKFLOW_FILE_SUFFIX}",
            edited,
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-edit-write")

    # ── B5 双写（定案 #13）：agent 把提示词写进工作流文件时，同写节点 `data.prompt` ──
    #
    # 目标＝卡面读的那一格（`MediaNode` 提示词块 / 人路口 `dispatch_node` 都读它）。
    # 判据三条（严）见 `_prompt_sync_value`；`workflow_id` 支没有节点上下文 ⇒ 不双写（记录）。
    # 回体**零变化**：这一段不加任何返回键（定案 #13-a）。
    if source_node_id:
        prompt_value = _prompt_sync_value(workflow.manifest, operations)
        if prompt_value is not None:
            await _sync_node_prompt(request, source_node_id, prompt_value)

    result: dict[str, Any] = {KEY_SAVED: True, KEY_WORKFLOW_ID: workflow_id}
    if source_node_id:
        result[KEY_SOURCE_NODE_ID_RESPONSE] = source_node_id
    result[KEY_SOURCE_SHA256] = _source_sha256(edited)
    result[KEY_OPERATIONS_APPLIED] = len(operations)
    result[KEY_ISSUES] = issues
    return _json_response(EXPANSION_SUCCESS_STATUS_CODE, result)


# ── ③④ 共用的两个库层小件 ──────────────────────────────────────────────


def _expansion_target_workflow_id(name: str) -> str | None:
    """`name` 到新工作流 id 的换算：文件名判据沿用 import 写通道那一把，库层另有 id 判据。

    本仓的 id 就是文件名（`:` 会当盘符、子目录又不存在）⇒ 判据不过即存不进——回 `None`，让调用方给 400
    （错误句取 import 现成那句 `workflow filename must be a safe .json filename`，
    由本边界补上，已记录）。
    """
    filename = _require_workflow_filename(f"{name}{WORKFLOW_FILE_SUFFIX}")
    if filename is None:
        return None
    candidate = filename[: -len(WORKFLOW_FILE_SUFFIX)]
    try:
        _require_workflow_id(candidate)
    except WorkflowLibraryError:
        return None
    return candidate


def _copy_manifest_if_present(library: WorkflowLibrary, source_id: str, target_id: str) -> None:
    """货单随副本一起复制（③ save_as／④ copy）：声明表（title 与参数落点）在新副本上照样成立
    ——节点 id 来自同一份提交格式，落点不会错位。没有货单就留空（不虚构一份）。"""
    source = library.root / f"{source_id}{MANIFEST_FILE_SUFFIX}"
    if not source.is_file():
        return
    payload = json.loads(source.read_text(encoding="utf-8"))
    _write_json_atomically(library.root / f"{target_id}{MANIFEST_FILE_SUFFIX}", payload)


def _write_recipe_sidecar(library_root: "Path", workflow_id: str, recipe: Mapping[str, Any]) -> None:
    """配方快照写到 `<库根>/recipes/<id>.json`（落点理由见本节开头那组注释）。"""
    _write_json_atomically(
        library_root / EXPANSION_RECIPE_DIR_NAME / f"{workflow_id}{WORKFLOW_FILE_SUFFIX}",
        dict(recipe),
    )


# ── ③ `POST /api/comfyui/workflows/save-node-workflow` ──────────────────


@router.post(
    WORKFLOWS_SAVE_NODE_PATH,
    status_code=EXPANSION_SUCCESS_STATUS_CODE,
    response_model=None,
)
async def save_node_workflow_route(request: Request) -> Any:
    """把画布节点上的工作流存下来。

    ## 出口清单（报文一字不差）

    | 情况 | 出口 | 依据 |
    |---|---|---|
    | `source_node_id` 空 | **400** `缺少 source_node_id` |  |
    | `mode` 不是 save/save_as | **400** `mode must be save or save_as` |  |
    | save_as 缺 `name` | **400** `mode 为 save_as 时必须提供 name` |  |
    | `name` 超 200（JS `.length`） | **400** `name must be at most 200 characters` | （**两种 mode 都查**——它在 save_as 分支之外） |
    | 节点未绑定 | **400** `The selected canvas node is not bound…` | 读三格闸 |
    | 绑定的工作流不在库里 | **404** `{WORKFLOW_NOT_FOUND}` | 与 preflight 的 source 支同一处置（记录） |
    | sha 不符 | **400** `The canvas workflow changed before it could be saved` | 精确（是 **saved**——与 ② 的 edited 两条各自保留） |
    | save_as 重名 | **409** `workflow_name_conflict` ＋ `A workflow named "x.json" already exists` | 同族同码（`_workflow_name_conflict_message`） |

    ## 本方做法（已记录）

    编译桥年代存的是「节点**图草稿**转正」（界面格式图＋编译产物一道存）；本仓没有图草稿，最接近的
    是 `workflow_draft_params` 的参数草稿路由——它**只算不落盘** ⇒：
    - `save`＝**幂等确认**：一个字节不写，回 `{saved, mode, workflow_id, source_node_id, source_sha256}`；
    - `save_as`＝**复制所绑工作流（提交格式）＋以新名入库**（走 import 写通道；货单一并复制；
      参数固化＝提交格式本身已带现值，不必额外动作——记录）。
    """
    from server.routers.workflow_draft_params import _source_sha256

    body, failure = await _read_request_body(request)
    if failure is not None:
        return failure
    source_node_id = _selector_text(body, KEY_BODY_SOURCE_NODE_ID)
    if not source_node_id:
        return _json_response(
            400,
            {"code": INVALID_WORKFLOW_SAVE_CODE, "message": SOURCE_NODE_ID_REQUIRED_MESSAGE},
        )
    mode = body.get(KEY_MODE)
    if mode is None:
        # `body?.mode ?? "save"`：`??` 把显式 `null` 与缺键一样看待。
        mode = MODE_SAVE
    if mode != MODE_SAVE and mode != MODE_SAVE_AS:
        return _json_response(
            400, {"code": INVALID_WORKFLOW_SAVE_CODE, "message": MODE_SAVE_MESSAGE}
        )
    name = _selector_text(body, KEY_NAME)
    if mode == MODE_SAVE_AS and not name:
        return _json_response(
            400,
            {"code": INVALID_WORKFLOW_SAVE_CODE, "message": NAME_REQUIRED_SAVE_AS_MESSAGE},
        )
    if utf16_length(name) > EXPANSION_NAME_MAX_LENGTH:
        return _json_response(
            400, {"code": INVALID_WORKFLOW_SAVE_CODE, "message": NAME_TOO_LONG_MESSAGE}
        )
    expected_sha = body.get(KEY_EXPECTED_SOURCE_SHA256)
    overwrite_existing = body.get(KEY_OVERWRITE_EXISTING)

    try:
        workflow_id, _bound_node = await _resolve_bound_node(request, source_node_id)
    except _PreflightError as error:
        return _expansion_error_response(error, INVALID_WORKFLOW_SAVE_CODE)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-save-node-canvas")

    try:
        library = WorkflowLibrary()
        known = {summary.workflow_id for summary in library.list_workflows()}
        if workflow_id not in known:
            return _not_found()
        workflow = library.load(workflow_id)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-save-node")

    current_sha = _source_sha256(workflow.api)
    if isinstance(expected_sha, str) and expected_sha != current_sha:
        return _json_response(
            400, {"code": INVALID_WORKFLOW_SAVE_CODE, "message": SAVE_SOURCE_CHANGED_MESSAGE}
        )

    if mode == MODE_SAVE:
        # 幂等确认（定案，见 docstring）：另一条路由 参数草稿不落盘 ⇒ 没有可"转正"的东西。
        return _json_response(
            EXPANSION_SUCCESS_STATUS_CODE,
            {
                KEY_SAVED: True,
                KEY_MODE: MODE_SAVE,
                KEY_WORKFLOW_ID: workflow_id,
                KEY_SOURCE_NODE_ID_RESPONSE: source_node_id,
                KEY_SOURCE_SHA256: current_sha,
            },
        )

    new_workflow_id = _expansion_target_workflow_id(name)
    if new_workflow_id is None:
        return _json_response(
            400,
            {
                "code": INVALID_WORKFLOW_SAVE_CODE,
                "message": FILENAME_INVALID_MESSAGE,
            },
        )
    if new_workflow_id in known and overwrite_existing is not True:
        return _json_response(
            CONFLICT_STATUS,
            {
                "code": WORKFLOW_NAME_CONFLICT_CODE,
                "message": _workflow_name_conflict_message(
                    f"{new_workflow_id}{WORKFLOW_FILE_SUFFIX}"
                ),
            },
        )
    # Why to_thread：本体与货单各是一次原子落盘，都是盘上 I/O。
    await asyncio.to_thread(
        _write_json_atomically,
        library.root / f"{new_workflow_id}{WORKFLOW_FILE_SUFFIX}",
        workflow.api,
    )
    await asyncio.to_thread(
        _copy_manifest_if_present, library, workflow_id, new_workflow_id
    )
    return _json_response(
        EXPANSION_SUCCESS_STATUS_CODE,
        {
            KEY_SAVED: True,
            KEY_MODE: MODE_SAVE_AS,
            KEY_WORKFLOW_ID: new_workflow_id,
            KEY_SOURCE_NODE_ID_RESPONSE: source_node_id,
            KEY_SOURCE_SHA256: current_sha,
        },
    )


# ── ④ `POST /api/comfyui/runs/{run_id}/save-workflow` ───────────────────


@router.post(
    RUN_SAVE_WORKFLOW_PATH,
    status_code=EXPANSION_SUCCESS_STATUS_CODE,
    response_model=None,
)
async def save_run_workflow_route(request: Request, run_id: str) -> Any:
    """把一次跑完的 run 存成工作流。

    ## 出口清单（报文一字不差）

    | 情况 | 出口 | 依据 |
    |---|---|---|
    | `mode` 不是 copy/overwrite | **400** `mode must be copy or overwrite` |  |
    | copy 缺 `name` | **400** `mode 为 copy 时必须提供 name` |  |
    | `name` 超 200 | **400** `name must be at most 200 characters` |  |
    | 查无完成现场 | **400** `Completed ComfyUI run not found for this session and output selection` |  精确（★ 400，不是 404） |
    | copy 重名 | **409** `workflow_name_conflict` ＋ 同③那句 | （`overwrite_existing === true` 放行） |
    | `output_node_id` 不在源图里 | **400** `ComfyUI node … is not editable` | 本边界补（receipts 过滤在本仓不存在——记录） |
    | 源工作流给不出 | **400** `workflow does not exist` | 同族同码（配方的"源提交格式（库内当前版）"不在 ⇒ 没有可存的东西） |

    ## 现场定位与裁剪（已记录）

    - **现场＝账本记录（在途优先，不在则回退终态历史）＋产物落地**（判据同 A4：
      在途按 `find_active_record` 的 taskId 全等，回退按 `read_generation_history`
      的 taskId 全等；产物按 A4 outputs 形状的落点遍历）。★ 选择子按
      `run_id XOR output_node_id` 取——本仓 `run_id` 在路径里 ⇒ 那道「恰一」闸无对象；
      `output_node_id` 收下校验存在性，**恒以 run 记录定现场**（无 receipts，记录）。
    - **成功清账后回退终态历史**（P-518）：成功收口即清账（`src/engines/comfyui_engine.py`
      的 `_OUTCOME_CLEAR`）⇒ 在途账本查无；而成功收口时
      `src/engines/generation_ledger.py` 的 `_archive_terminal_record` 已把在途记录副本
      （＋`finishedAt`／`terminalStatus`／`outputs`）写进终态历史——那是清账后**唯一**
      的记录留痕，故此处回退读它。只认 `terminalStatus == succeeded`（失败终态不算
      Completed）；盘上产物检查（`landed_output_files`）照旧不变，不拿历史 `outputs`
      佐证。
    - **配方快照**：源提交格式（库内当前版）＋固化的 overrides／参数／参考图绑定
      ＋工作流版本号＝source_sha256（提交格式本体 sha）。★ 落点：
      `<库根>/recipes/<id>.json` sidecar（货单解析器拒收未知键——落点理由见本节开头）。
    - **四道 409 只留 `workflow_name_conflict`**：`node_rebound`／`draft_changed`／
      `draft_base_changed`／`formal_workflow_changed` 都是草稿/图概念、本仓没有这一层 ⇒
      不做（记录）。**锁死不做图形锁**（定案）：不碰界面图 sha 体系。
    """
    body, failure = await _read_request_body(request)
    if failure is not None:
        return failure
    mode = body.get(KEY_MODE)
    if mode is None:
        mode = MODE_COPY
    if mode != MODE_COPY and mode != MODE_OVERWRITE:
        return _json_response(
            400, {"code": INVALID_RUN_WORKFLOW_SAVE_CODE, "message": MODE_RUN_MESSAGE}
        )
    name = _selector_text(body, KEY_NAME)
    if mode == MODE_COPY and not name:
        return _json_response(
            400,
            {"code": INVALID_RUN_WORKFLOW_SAVE_CODE, "message": NAME_REQUIRED_COPY_MESSAGE},
        )
    if utf16_length(name) > EXPANSION_NAME_MAX_LENGTH:
        return _json_response(
            400, {"code": INVALID_RUN_WORKFLOW_SAVE_CODE, "message": NAME_TOO_LONG_MESSAGE}
        )
    output_node_id = _selector_text(body, KEY_OUTPUT_NODE_ID)
    overwrite_existing = body.get(KEY_OVERWRITE_EXISTING)

    try:
        ledger, output_root = _generation_parts(request)
        records = await ledger.read_active_records()
        record = find_active_record(records, run_id)
        # Why 回退终态历史：成功收口会清在途记录，终态历史是清账后唯一的记录留痕；
        # 只认 succeeded（失败终态不算 Completed），产物是否落地仍由下面盘上检查判。
        if record is None:
            history = await ledger.read_generation_history(run_id)
            if history is not None and history.get("terminalStatus") == TERMINAL_STATUS_SUCCEEDED:
                record = history
    except ExpansionNotWiredError as error:
        return _json_response(
            SERVICE_UNAVAILABLE_STATUS,
            {"code": EXPANSION_ENGINE_NOT_WIRED_CODE, "message": str(error)},
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-run-save-ledger")

    outputs = landed_output_files(task_output_directory(output_root, run_id))
    if record is None or not outputs:
        return _json_response(
            400,
            {"code": INVALID_RUN_WORKFLOW_SAVE_CODE, "message": RUN_NOT_COMPLETED_MESSAGE},
        )
    raw_request = record.get("request")
    request_payload = raw_request if isinstance(raw_request, Mapping) else {}
    raw_source_id = request_payload.get(MODEL_ID_KEY)
    source_workflow_id = raw_source_id if isinstance(raw_source_id, str) else ""

    from server.routers.workflow_draft_params import _source_sha256

    try:
        library = WorkflowLibrary()
        known = {summary.workflow_id for summary in library.list_workflows()}
        if not source_workflow_id or source_workflow_id not in known:
            return _json_response(
                400,
                {
                    "code": WORKFLOW_DOES_NOT_EXIST_CODE,
                    "message": WORKFLOW_DOES_NOT_EXIST_MESSAGE,
                },
            )
        workflow = library.load(source_workflow_id)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-run-save-source")

    if output_node_id and output_node_id not in workflow.api:
        return _json_response(
            400,
            {
                "code": INVALID_RUN_WORKFLOW_SAVE_CODE,
                "message": f"ComfyUI node {output_node_id} is not editable",
            },
        )

    source_sha = _source_sha256(workflow.api)
    raw_params = request_payload.get(PARAMS_KEY)
    recipe_params: dict[str, Any] = dict(raw_params) if isinstance(raw_params, Mapping) else {}
    raw_image_paths = request_payload.get(REFERENCE_IMAGE_KEY)
    recipe_image_paths: list[Any] = (
        list(raw_image_paths) if isinstance(raw_image_paths, list) else []
    )

    if mode == MODE_OVERWRITE:
        target_workflow_id = source_workflow_id
        # 覆盖源工作流：本体内容不变（配方写 sidecar），照写一遍保持「覆盖」字面上的真。
        await asyncio.to_thread(
            _write_json_atomically,
            library.root / f"{target_workflow_id}{WORKFLOW_FILE_SUFFIX}",
            workflow.api,
        )
    else:
        target_workflow_id = _expansion_target_workflow_id(name)
        if target_workflow_id is None:
            return _json_response(
                400,
                {
                    "code": INVALID_RUN_WORKFLOW_SAVE_CODE,
                    "message": FILENAME_INVALID_MESSAGE,
                },
            )
        if target_workflow_id in known and overwrite_existing is not True:
            return _json_response(
                CONFLICT_STATUS,
                {
                    "code": WORKFLOW_NAME_CONFLICT_CODE,
                    "message": _workflow_name_conflict_message(
                        f"{target_workflow_id}{WORKFLOW_FILE_SUFFIX}"
                    ),
                },
            )
        await asyncio.to_thread(
            _write_json_atomically,
            library.root / f"{target_workflow_id}{WORKFLOW_FILE_SUFFIX}",
            workflow.api,
        )
        await asyncio.to_thread(
            _copy_manifest_if_present, library, source_workflow_id, target_workflow_id
        )

    # Why to_thread：配方 sidecar 也是一次原子落盘（盘上 I/O）。
    await asyncio.to_thread(
        _write_recipe_sidecar,
        library.root,
        target_workflow_id,
        {
            RECIPE_KEY_SCHEMA_VERSION: EXPANSION_RECIPE_SCHEMA_VERSION,
            RECIPE_KEY_SOURCE_RUN_ID: run_id,
            RECIPE_KEY_SOURCE_WORKFLOW_ID: source_workflow_id,
            RECIPE_KEY_SOURCE_SHA256: source_sha,
            RECIPE_KEY_PARAMS: recipe_params,
            RECIPE_KEY_REFERENCE_IMAGE_PATHS: recipe_image_paths,
            RECIPE_KEY_SAVED_AT: _now_ms(),
        },
    )
    return _json_response(
        EXPANSION_SUCCESS_STATUS_CODE,
        {
            KEY_SAVED: True,
            KEY_MODE: mode,
            "source_run_id": run_id,
            "source_workflow_id": source_workflow_id,
            KEY_WORKFLOW_ID: target_workflow_id,
        },
    )


# ══════════════════════════════════════════════════════════════════════════════
# 补口四条： `POST runs` ／  `dependencies` ／  `executable` ／  `editable`
# ══════════════════════════════════════════════════════════════════════════════
#
# | # | 路由 | 装饰器 | 控制器 | 服务 |
# |---|---|---|---|---|
# |  | `POST /api/comfyui/runs` | （`Post("runs")` ＋ `@HttpCode(200)` ＋ `@Body()`，**无 DTO**） | `registerRun`  | `ComfyUiRunTrackerService.register`  |
# |  | `GET /api/comfyui/workflows/:workflowId/dependencies` |  | `dependencies`  | `getWorkflowDependencies`  |
# |  | `PUT /api/comfyui/workflows/:workflowId/executable` | （**无 `@HttpCode`** ⇒ PUT 默认 200） | `saveExecutableSnapshot`  | `saveExecutableSnapshot`  |
# |  | `PUT /api/comfyui/workflows/:workflowId/editable` | （同上） | `saveEditedWorkflow`  | `saveEditedWorkflow`  |
#
# ## 四条共同定案（逐条同源）
#
# ① **角色门不加**：网关角色闸会让非 workspace 网关回 404
#    `ComfyUI workflow API is available on workspace gateways only`；
#    本仓没有网关角色那一层，一律不加。
# ② **成功码恒 200**：压掉框架对 POST 的 201；
#     是 GET 默认 200；另两条是 PUT（框架对 PUT 默认 200，都没有显式成功码）。
# ③ **错误体 `{code, message}`**（本边界约定）。
# ④ **四条全挂本模块既有 `router`**（`src/server/app.py` 的 `create_app` 里那句 `app.include_router(comfyui_workflows_router)` 吃同一对象 ⇒ **免动 `app.py`**）。
#
# ## ★ 三处已记录差异（验收时对这三格，别当遗漏）
#
# ① **收据落点换介质**：收据落**画布插件存储 KV** 的旧介质不再使用；
#    本仓那套的唯一实例住在
#    `small_routes.create_router` 的闭包里（`plugin_storage.py` 类 docstring 写明"同一个
#    工作区一个实例，否则内存副本互相覆盖"）⇒ 本路由**不建第二个实例**，收据落**画布节点
#    `data`**（经同一个写口 `service.patch_node_data`），键名沿用 `comfyui-run-receipts`；
#    `comfyuiRunSummary` 那一格本来就 patch 进节点 `data` ⇒ 同介质。
# ② **轮询那半不实现**：`register` 末尾那句"活跃状态就起轮询"
#    ＝网关进程里的定时器＋ `GET /history/<promptId>` 打
#    **本机** `127.0.0.1:18188`＋ `materializeOutputs` 取货落画布。
#    本仓无该进程内后台件；`/history` 轮询与产物落地归**生成管线**
#    （`engines/comfyui_engine.py`；同族 `run_status` 已记录的"长轮询降级"是同一口径）。
#    ⇒ 本路由记录的收据恒停在 `queued`（记录；不做第二个轮询者）。
#    ★ **后果逐条点出**：轮询那半是下面这些格的**唯一写者**
#    ——6 小时超时 ⇒ `state:"failed"` ＋ `lastError`、`/queue` 判 `running`、
#    `/history` 判 completed／failed ＋ `lastErrorCode`、
#    产物写回 `materializedOutputs`／`materializedOutputKeys`。
#    ⇒ 本路由落地后：**`runningCount` 恒 0**、五档白名单里**四档永远见不到**（只有 `queued` 会出现）、
#    `materializedOutputs`／`materializedOutputKeys` 恒空、超时转 failed／`lastError`／`lastErrorCode`
#    永不投。是否补齐属口径判断。
#    ★ **同一半还管着两条事件**：`notifyTerminal`
#    ＝`eventBus.emitAsync("task:completed")`、`wakeBatchWaiters`。
#    轮询只是触发者之一——`notifyTerminal` 另有**启动恢复**那处
#    （`resumedTerminalBatches` 循环，对终态收据补发）；`wakeBatchWaiters` 另有
#    `registerAgentBatch` 与 `updateReceipt` 两处。
#    ⇒ 不抄轮询，这两条事件永不发；而即便补上轮询也发不出去：
#    `notifyTerminal` 开头就要求收据带 `runtimeSessionId` 与 `workflowId`，
#    本路由新建的收据只有那七格（没有 `runtimeSessionId`／`workflowId`／`batchId`）。
#    本仓有事件总线接口（`canvas/event_bus.py` 的 `EventBus`、
#    `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.emit_task_completed`），
#    但当前没有消费者：`NullEventBus.emit` 直接丢弃（`del event, payload`），
#    且 `task:completed` 全仓**没有消费者**（只命中发点／注释／给 agent 的文案，零订阅零接收）。
# ③ **`models` 对本仓语料恒空**：`properties.models` 长在**界面格式图**上，
#    本仓运行库只有提交格式（同一记录已在 preflight 那一节）。纯函数**按界面格式语料语义实现**
#    （对那种语料逐格可核，测试直接喂那种语料），路由把库内本体喂进去 ⇒ 恒空数组。
# ④ **孤代理体会让两条尺寸闸 500**（记录；本机真跑两条路由各一发 ⇒ 都是框架级
#    `500 Internal Server Error`）：
#    `_serialized_utf8_bytes` 直接 `json.dumps(..., ensure_ascii=False).encode("utf-8")`，遇孤代理
#    抛 `UnicodeEncodeError`；这条调用**在 try 之外**（两条路由各一处）⇒ 出网的**不是**本边界的
#    `{code,message}`。ES2019 well-formed 的 `JSON.stringify` 则把孤代理转义成 `\ud800`
#    ⇒ 正常计字节、正常落盘；同款处置见 `workflow_draft_params.py` 的 `_source_sha256`
#    里的 `backslashreplace`。**按"暂不动行为"记录**（要不要改＝口径判断）；哨兵＝
#    `tests/server/test_comfyui_workflows_routes.py` 的 `_孤代理体_两条路由今天会500` 那个标记（用它的是
#    executable／editable 两条对应用例）。
#
# ## 本节的 import：**照前几节的同一条规矩**——不进文件顶部那个块
#
# 本节无新增模块级 import：`re` 在预检那一节已进模块命名空间，
# `trim_text`／`utf16_length`／`_write_json_atomically`／`_require_submission_format`
# 都在本文件既有节里；`_source_sha256` 那一族**有环** ⇒ 同款处置，落**函数里**。

# ── 四条路径──

RUNS_REGISTER_PATH: Final = "/api/comfyui/runs"
WORKFLOW_DEPENDENCIES_PATH: Final = WORKFLOW_DETAIL_PATH + "/dependencies"
WORKFLOW_EXECUTABLE_PATH: Final = WORKFLOW_DETAIL_PATH + "/executable"
WORKFLOW_EDITABLE_PATH: Final = WORKFLOW_DETAIL_PATH + "/editable"

# 四条一律 **200**（定案②）。
BACKFILL_SUCCESS_STATUS_CODE: Final = 200

# ── 错误码（码是本边界补的；message 是精确的契约值）──────────────────────

INVALID_RUN_REGISTRATION_CODE: Final = "INVALID_RUN_REGISTRATION"
INVALID_WORKFLOW_EXECUTABLE_CODE: Final = "INVALID_WORKFLOW_EXECUTABLE"
INVALID_WORKFLOW_EDITABLE_CODE: Final = "INVALID_WORKFLOW_EDITABLE"

PROMPT_ID_REQUIRED_MESSAGE: Final = "必须提供 prompt_id 与 source_node_id"
NOT_COMFYUI_PLUGIN_NODE_MESSAGE: Final = "source_node_id is not a ComfyUI plugin node"
OUTPUT_RECORD_MESSAGE: Final = "output must be a JSON object"
WORKFLOW_RECORD_MESSAGE: Final = "workflow must be a JSON object"
OUTPUT_EMPTY_MESSAGE: Final = "output must contain at least one executable node"
EXPECTED_SOURCE_SHA256_INVALID_MESSAGE: Final = "expected_source_sha256 无效"
EDITABLE_SOURCE_CHANGED_MESSAGE: Final = (
    "The workflow changed while Agent was editing it. Read it again before saving"
)
NODE_REFS_RECORD_MESSAGE: Final = "node_refs must be a JSON object"
NODE_REFS_TOO_LARGE_MESSAGE: Final = "node_refs 过大"
NODE_REFS_INVALID_ENTRY_MESSAGE: Final = "node_refs 中存在无效条目"

# 本仓映射那一格（界面格式的 `nodes`/`links` 数组闸在本仓不适用；
# 本仓快照里的 `workflow` 是**提交格式本体**，闸由库层那一条判据做——记录）。
WORKFLOW_NOT_SUBMISSION_MESSAGE: Final = (
    "workflow must be a submission-format object (each top-level member a node with class_type)"
)
# 收据写回没生效（画布上那个节点在读写之间消失了）——**响亮 500**，
# 不给一个"registered: true"的假回执（写回函数的布尔值必须检查，记录）。
RUN_REGISTRATION_FAILED_MESSAGE: Final = "ComfyUI run receipt did not take effect"

# ── 收据那两格 ──

COMFYUI_RUN_RECEIPTS_KEY: Final = "comfyui-run-receipts"
KEY_COMFYUI_RUN_SUMMARY: Final = "comfyuiRunSummary"
KEY_PROMPT_ID: Final = "prompt_id"
KEY_REGISTERED: Final = "registered"
KEY_SUMMARY: Final = "summary"
KEY_QUEUED_COUNT: Final = "queuedCount"
KEY_RUNNING_COUNT: Final = "runningCount"

# 收据本体那七格。
RECEIPT_KEY_PROMPT_ID: Final = "promptId"
RECEIPT_KEY_SOURCE_NODE_ID: Final = "sourceNodeId"
RECEIPT_KEY_STATE: Final = "state"
RECEIPT_KEY_CREATED_AT: Final = "createdAt"
RECEIPT_KEY_UPDATED_AT: Final = "updatedAt"
RECEIPT_KEY_MATERIALIZED_OUTPUT_KEYS: Final = "materializedOutputKeys"
RECEIPT_KEY_MATERIALIZED_OUTPUTS: Final = "materializedOutputs"

RECEIPT_STATE_QUEUED: Final = "queued"
# 五档 state 白名单。
RECEIPT_STATES: Final = ("queued", "running", "materializing", "completed", "failed")
# `asReceipts` 的两条上界/词表。
RECEIPT_MATERIALIZED_LIMIT: Final = 2000
RECEIPT_OUTPUT_KINDS: Final = ("image", "video", "audio", "file")

# ── 回体两格─────────────────────────────────

KEY_MODELS: Final = "models"

# ── 快照那几格与两条尺寸闸 ─────────────────────────────────

# `MAX_WORKFLOW_BYTES = 5 * 1024 * 1024`——本文件导入口那一节已定义同名常量，
# 这里不写第二份。`MAX_EXECUTABLE_SNAPSHOT_BYTES = 16 * 1024 * 1024`。
MAX_EXECUTABLE_SNAPSHOT_BYTES: Final = 16 * 1024 * 1024
EXECUTABLE_SNAPSHOT_SCHEMA_VERSION: Final = 1
# 快照落点：本仓没有独立的可执行工作流根
# ⇒ 落**库根下的子目录**（与配方 sidecar `recipes/` 同一套论证：`_workflow_ids` 走非递归
# `iterdir`，子目录里的文件清单看不见、`load()` 也不会碰它）。
EXECUTABLE_SNAPSHOT_DIR_NAME: Final = "executable"

SNAPSHOT_KEY_SCHEMA_VERSION: Final = "schema_version"
SNAPSHOT_KEY_UPDATED_AT: Final = "updated_at"
SNAPSHOT_KEY_OUTPUT: Final = "output"
SNAPSHOT_KEY_WORKFLOW: Final = "workflow"

# ── `expected_source_sha256` 的形状与 `node_refs` 的三格上界 ──────

# `/^[a-f0-9]{64}$/`——**小写** hex、恰 64 位（`fullmatch` 管两端）。
SHA256_HEX_PATTERN: Final = re.compile(r"[a-f0-9]{64}")
KEY_NODE_REFS: Final = "node_refs"
NODE_REFS_MAX_ENTRIES: Final = 100
# JS `.length`（UTF-16 码元数）——不是字节、也不是 Python 的码点数。
NODE_REFS_MAX_LENGTH: Final = 200


def _executable_snapshot_exceeds_message() -> str:
    """`Executable snapshot exceeds ${MAX_EXECUTABLE_SNAPSHOT_BYTES} bytes` 这一句。"""
    return f"Executable snapshot exceeds {MAX_EXECUTABLE_SNAPSHOT_BYTES} bytes"


def _workflow_exceeds_message() -> str:
    """`Workflow exceeds ${MAX_WORKFLOW_BYTES} bytes` 这一句。"""
    return f"Workflow exceeds {MAX_WORKFLOW_BYTES} bytes"


def _serialized_utf8_bytes(payload: Any) -> int:
    """`Buffer.byteLength(JSON.stringify(x), "utf8")` 的对应物（两条尺寸闸用）。

    ★ 两条口径记在节头：

    ① **分隔符**：`JSON.stringify` 不留空格，`_write_json_atomically` 则用
       `json.dumps(..., ensure_ascii=False)`（分隔符是 `", "` / `": "`）。量的是**即将落盘
       的那份文本**——一次序列化 → 一个数（闸与写两条路不许各算一份，那是第二套判据）。
       ⚠️ 节头旧话「差几十字节量级」**站不住**（后续更正）：节点越密差得越多——实测
       （07:31:59，20,000 节点语料）紧凑 **4,004,475 B** vs 默认 **4,504,474 B**
       ＝ **+12.49%**（每节点 **+25.00 B**）；另用 20k×11 键语料对照量到 +13.2%／+28 B。
       ⇒ 边界附近是**本仓更早拒**（更严），并非"差几十字节"。

    ② **孤代理** ⇒ 此处直接抛 `UnicodeEncodeError`（两条路由因而 500，节头 ④；well-formed
       的 `JSON.stringify` 会转义为 `\\ud800` 照算照落）。**今天不动行为**（留裁）。
    """
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _submission_payload_failure(
    graph: Mapping[str, Any], *, subject: str, code: str
) -> Response | None:
    """`workflow` 这一格必须是本仓库层认可的**提交格式**（本仓不认界面格式那种 `nodes`/`links` 数组）。

    过闸回 `None`；不过给 400（库层那道闸的具体错误只进日志，出网用本边界那句短话）。
    ／ 两处各有自己的错误码 ⇒ 把码当形参传（判据只留这一份）。
    """
    try:
        _require_submission_format(graph, subject=subject)
    except WorkflowLibraryError as error:
        logger.warning("comfyui 补口批③：%s 不是提交格式（%s）——按 400 处置", subject, error)
        return _bad_request(code, WORKFLOW_NOT_SUBMISSION_MESSAGE)
    return None


def _read_snapshot_fields(
    body: Mapping[str, Any], *, code: str, subject: str
) -> tuple[Mapping[str, Any] | None, Mapping[str, Any] | None, Response | None]:
    """／ 两格共用的 body：`output` 与 `workflow`（先后与四句判词都已定死）。

    先后：`output` 是记录 → `workflow` 是记录 →
    `output` 非空 → `workflow` 是提交格式（末一格的判据换成仓库层那一条，记录）。

    回 `(output, workflow, None)`；任一格不过 ⇒ `(None, None, 400 体)`。
    """
    raw_output = body.get(SNAPSHOT_KEY_OUTPUT)
    if not isinstance(raw_output, Mapping):
        return None, None, _bad_request(code, OUTPUT_RECORD_MESSAGE)
    raw_graph = body.get(SNAPSHOT_KEY_WORKFLOW)
    if not isinstance(raw_graph, Mapping):
        return None, None, _bad_request(code, WORKFLOW_RECORD_MESSAGE)
    if not raw_output:
        return None, None, _bad_request(code, OUTPUT_EMPTY_MESSAGE)
    failure = _submission_payload_failure(raw_graph, subject=subject, code=code)
    if failure is not None:
        return None, None, failure
    return raw_output, raw_graph, None


def _optional_text(record: Mapping[str, Any], key: str) -> str | None:
    """`typeof candidate?.x === "string" && candidate.x.trim() ? {x: candidate.x.trim()} : {}`。

    取 trim 后的非空串，否则 `None`（这一格不填）——`extractWorkflowModelDependencies`
    的 `url` / `hash` / `hash_type` 三个可选格都由这一条判据把关。
    """
    raw = record.get(key)
    if not isinstance(raw, str):
        return None
    trimmed = trim_text(raw)
    return trimmed or None


def _extract_model_dependencies(graph: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`extractWorkflowModelDependencies`——**每个格子都按原样复现**。

    - `graph.nodes` 不是数组 ⇒ 空表（`Array.isArray(graph.nodes) ? graph.nodes : []`）；
    - 每个节点读 `properties.models`，不是数组即跳过（节点不是对象也跳过）；
    - 每条模型：`name` / `directory` 都要 string ＋ trim 后非空，**缺一个就跳过**；
      可选 `url` / `hash` / `hash_type` 各自 string ＋ trim 非空才带上（值取 trim 后）；
    - 去重键 `` `${directory}\0${name}` ``，**先出现的那条赢**（`if (!result.has(key))`）。

    ★ 本仓运行库只有提交格式 ⇒ 路由那一格恒空（记录）；本函数对**界面格式**语料逐格可核，
    测试直接喂这种语料（复现到位与否，要能被测试证明）。
    """
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        nodes = []
    result: dict[str, dict[str, Any]] = {}
    for node in nodes:
        if not isinstance(node, Mapping):
            continue
        properties = node.get("properties")
        if not isinstance(properties, Mapping):
            continue
        models = properties.get(KEY_MODELS)
        if not isinstance(models, list):
            continue
        for model in models:
            candidate = model if isinstance(model, Mapping) else {}
            raw_name = candidate.get("name")
            name = trim_text(raw_name) if isinstance(raw_name, str) else ""
            raw_directory = candidate.get("directory")
            directory = trim_text(raw_directory) if isinstance(raw_directory, str) else ""
            if not name or not directory:
                continue
            dependency: dict[str, Any] = {"name": name, "directory": directory}
            for key in ("url", "hash", "hash_type"):
                value = _optional_text(candidate, key)
                if value is not None:
                    dependency[key] = value
            # JS 的模板串键：`${directory}\0${name}`——`\0` 让"目录里有 `\0`"这类碰撞
            # 同一条判据，不加也不减。
            dedupe_key = f"{directory}\0{name}"
            if dedupe_key not in result:
                result[dedupe_key] = dependency
    return list(result.values())


def _materialized_outputs(value: Any) -> list[dict[str, Any]]:
    """`asReceipts` 中 `materializedOutputs` 这一格——每条四个键，另可带 `nodeId`。"""
    if not isinstance(value, list):
        return []
    outputs: list[dict[str, Any]] = []
    for item in value:
        if (
            not isinstance(item, Mapping)
            or not isinstance(item.get("key"), str)
            or not isinstance(item.get("relativePath"), str)
            or not isinstance(item.get("filename"), str)
            or item.get("kind") not in RECEIPT_OUTPUT_KINDS
        ):
            continue
        output: dict[str, Any] = {
            "key": item["key"],
            "relativePath": item["relativePath"],
            "filename": item["filename"],
            "kind": item["kind"],
        }
        if isinstance(item.get("nodeId"), str):
            output["nodeId"] = item["nodeId"]
        outputs.append(output)
    return outputs


def _run_receipts(value: Any, node_id: str, now_ms: int) -> list[dict[str, Any]]:
    """`asReceipts(value, nodeId)`——容错读：坏条目**丢弃而不抛错**。

    逐条检查：是对象 ＋ `promptId`/`sourceNodeId` 都是 string ＋ `sourceNodeId` 与本节点全等
    ＋ `state` 落在五档白名单内；`createdAt`/`updatedAt` 若不为 number 则取当前时刻；
    两个 materialized 数组各按自身形状过滤（键表只留最后 2000 条）。

    ⚠️ 一处照实记录的窄差：`typeof === "number"` 语义收小数，此处判的是**整数**
    （同时把 `bool` 挡在门外——Python 里 `True` 也是 `int`，落进毫秒戳便成一次假数值）。
    要落到这一格，得"收据里带着 `1.5` 这种非整毫秒"，而我们自己写进去的只有 `_now_ms()`。
    """
    if not isinstance(value, list):
        return []
    receipts: list[dict[str, Any]] = []
    for item in value:
        if (
            not isinstance(item, Mapping)
            or not isinstance(item.get(RECEIPT_KEY_PROMPT_ID), str)
            or not isinstance(item.get(RECEIPT_KEY_SOURCE_NODE_ID), str)
        ):
            continue
        if item[RECEIPT_KEY_SOURCE_NODE_ID] != node_id:
            continue
        if item.get(RECEIPT_KEY_STATE) not in RECEIPT_STATES:
            continue
        raw_keys = item.get(RECEIPT_KEY_MATERIALIZED_OUTPUT_KEYS)
        receipt: dict[str, Any] = {
            RECEIPT_KEY_PROMPT_ID: item[RECEIPT_KEY_PROMPT_ID],
            RECEIPT_KEY_SOURCE_NODE_ID: item[RECEIPT_KEY_SOURCE_NODE_ID],
            RECEIPT_KEY_STATE: item[RECEIPT_KEY_STATE],
            RECEIPT_KEY_CREATED_AT: (
                item[RECEIPT_KEY_CREATED_AT]
                if isinstance(item.get(RECEIPT_KEY_CREATED_AT), int)
                and not isinstance(item.get(RECEIPT_KEY_CREATED_AT), bool)
                else now_ms
            ),
            RECEIPT_KEY_UPDATED_AT: (
                item[RECEIPT_KEY_UPDATED_AT]
                if isinstance(item.get(RECEIPT_KEY_UPDATED_AT), int)
                and not isinstance(item.get(RECEIPT_KEY_UPDATED_AT), bool)
                else now_ms
            ),
            RECEIPT_KEY_MATERIALIZED_OUTPUT_KEYS: (
                [key for key in raw_keys if isinstance(key, str)][-RECEIPT_MATERIALIZED_LIMIT:]
                if isinstance(raw_keys, list)
                else []
            ),
            RECEIPT_KEY_MATERIALIZED_OUTPUTS: _materialized_outputs(
                item.get(RECEIPT_KEY_MATERIALIZED_OUTPUTS)
            ),
        }
        receipts.append(receipt)
    return receipts


def _run_summary(receipts: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """`updateSummary` 的 reduce 归纳：running/materializing 记入 runningCount，
    queued 记入 queuedCount，其余（completed/failed）两边都不算。"""
    queued_count = 0
    running_count = 0
    for receipt in receipts:
        state = receipt.get(RECEIPT_KEY_STATE)
        if state == "running" or state == "materializing":
            running_count += 1
        elif state == RECEIPT_STATE_QUEUED:
            queued_count += 1
    return {KEY_QUEUED_COUNT: queued_count, KEY_RUNNING_COUNT: running_count}


def _normalize_node_refs(body: Mapping[str, Any]) -> tuple[dict[str, str] | None, str | None]:
    """`normalizeNodeRefs(request?.node_refs)` 的三个格子都已定死。

    ⚠️ `undefined`（**键缺失**）与显式 `null` 的分岔属于契约：键缺失 ⇒ `{}`；
    显式 `null` 交给 `requireRecord` ⇒ 400 `node_refs must be a JSON object`。
    逐条的长度按 **JS `.length`** 计（UTF-16 码元数，`utf16_length`）——既非字节、也非码点。
    """
    if KEY_NODE_REFS not in body:
        return {}, None
    value = body[KEY_NODE_REFS]
    if not isinstance(value, Mapping):
        return None, NODE_REFS_RECORD_MESSAGE
    if len(value) > NODE_REFS_MAX_ENTRIES:
        return None, NODE_REFS_TOO_LARGE_MESSAGE
    normalized: dict[str, str] = {}
    for key, node_id in value.items():
        if (
            not key
            or utf16_length(key) > NODE_REFS_MAX_LENGTH
            or not isinstance(node_id, str)
            or not node_id
            or utf16_length(node_id) > NODE_REFS_MAX_LENGTH
        ):
            return None, NODE_REFS_INVALID_ENTRY_MESSAGE
        normalized[key] = node_id
    return normalized, None


# ──  `POST /api/comfyui/runs` ──────────────────────────────────────


@router.post(
    RUNS_REGISTER_PATH, status_code=BACKFILL_SUCCESS_STATUS_CODE, response_model=None
)
async def register_run_route(request: Request) -> Any:
    """把一条已经发出去的 ComfyUI 跑批记录到画布节点上（`registerRun` 的对应实现）。

    ## 出口清单

    | 情况 | 出口 | 依据 |
    |---|---|---|
    | 两键有一不是 string | **400** `必须提供 prompt_id 与 source_node_id` |  精确 |
    | 两键 trim 后有空串 | **400** 同一句 | （服务层同一句话） |
    | `source_node_id` 查无 / `data.pluginId !== "comfyui"` | **400** `source_node_id is not a ComfyUI plugin node` | （**只判 pluginId，不判 `type`**） |
    | 画布服务没接线 | **500** `{INTERNAL_ERROR}` | 本边界（接线缺一件） |
    | 写回没生效 | **500** `{INTERNAL_ERROR}` | 本边界补（见常量那一段的记录） |

    ## 回体里三个键

    `{"prompt_id": <trim 后>, "registered": true, "summary": {"queuedCount": N, "runningCount": M}}`

    ## 记录语义（每条都已定死）

    - 同一 `promptId` 已有收据 ⇒ **不新建**——重发同一条不会多出第二条；
    - 收据七键及键序都已定死（`state` 恒为 `"queued"`；本文件不轮询，见节头记录②）；
    - `summary` 取**全表**的 reduce，而非这一条；
    - 收据表经 `asReceipts` 容错读取（坏条目丢弃），判据仍是同一格。
    """
    body, failure = await _read_request_body(request)
    if failure is not None:
        return failure
    raw_prompt_id = body.get(KEY_PROMPT_ID)
    raw_source_node_id = body.get(KEY_BODY_SOURCE_NODE_ID)
    # 控制器那一格是 `typeof !== "string"`；非字符串不 trim（`.trim()` 在非串上
    # 会抛错 ⇒ 折 400 同一句——这里并入同一格）。
    if not isinstance(raw_prompt_id, str) or not isinstance(raw_source_node_id, str):
        return _bad_request(INVALID_RUN_REGISTRATION_CODE, PROMPT_ID_REQUIRED_MESSAGE)
    prompt_id = trim_text(raw_prompt_id)
    source_node_id = trim_text(raw_source_node_id)
    if not prompt_id or not source_node_id:
        return _bad_request(INVALID_RUN_REGISTRATION_CODE, PROMPT_ID_REQUIRED_MESSAGE)

    try:
        service = _canvas_service(request)
        canvas = await service.get_canvas()
    except _PreflightError as error:
        return _expansion_error_response(error, INVALID_RUN_REGISTRATION_CODE)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-run-register-canvas")

    node = next(
        (
            candidate
            for candidate in _node_records(canvas)
            if candidate.get(KEY_ID) == source_node_id
        ),
        None,
    )
    data = _node_data(node) if node is not None else {}
    if node is None or data.get(KEY_PLUGIN_ID) != COMFYUI_PLUGIN_ID:
        return _bad_request(INVALID_RUN_REGISTRATION_CODE, NOT_COMFYUI_PLUGIN_NODE_MESSAGE)

    now_ms = _now_ms()
    receipts = _run_receipts(data.get(COMFYUI_RUN_RECEIPTS_KEY), source_node_id, now_ms)
    if not any(receipt[RECEIPT_KEY_PROMPT_ID] == prompt_id for receipt in receipts):
        receipts.append(
            {
                RECEIPT_KEY_PROMPT_ID: prompt_id,
                RECEIPT_KEY_SOURCE_NODE_ID: source_node_id,
                RECEIPT_KEY_STATE: RECEIPT_STATE_QUEUED,
                RECEIPT_KEY_CREATED_AT: now_ms,
                RECEIPT_KEY_UPDATED_AT: now_ms,
                RECEIPT_KEY_MATERIALIZED_OUTPUT_KEYS: [],
                RECEIPT_KEY_MATERIALIZED_OUTPUTS: [],
            }
        )
    summary = _run_summary(receipts)

    try:
        applied = await service.patch_node_data(
            source_node_id,
            COMFYUI_PLUGIN_ID,
            {COMFYUI_RUN_RECEIPTS_KEY: receipts, KEY_COMFYUI_RUN_SUMMARY: summary},
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-run-register-patch")
    if not applied:
        logger.error("comfyui run 登记：收据写回没生效（node=%s）", source_node_id)
        return _json_response(
            INTERNAL_ERROR_STATUS,
            {"code": INTERNAL_ERROR_CODE, "message": RUN_REGISTRATION_FAILED_MESSAGE},
        )
    return _json_response(
        BACKFILL_SUCCESS_STATUS_CODE,
        {KEY_PROMPT_ID: prompt_id, KEY_REGISTERED: True, KEY_SUMMARY: summary},
    )


# ──  `GET /api/comfyui/workflows/{workflow_id}/dependencies` ────────


@router.get(WORKFLOW_DEPENDENCIES_PATH, response_model=None)
async def workflow_dependencies_route(workflow_id: str) -> Any:
    """一条工作流所需的模型依赖。

    ## 出口清单

    | 情况 | 出口 | 依据 |
    |---|---|---|
    | 正常 | **200** `{workflow_id, models: [...]}` |  |
    | id 不在库列出的清单里 | **404** `{WORKFLOW_NOT_FOUND}` | 与 前文 详情**同码同文**（本文件第一节那条口径） |
    | 其余库层失败 | **500** `{INTERNAL_ERROR}` | 走本仓兜底映射（`src/server/app.py` 的 `map_error_to_http` 末行 `return 500, "INTERNAL_ERROR"`） |

    ★ 出口映射有一处取舍（记录）：不把**一切**非 HttpException 一律折
    **404**。本仓按本文件
    那条判据分档（"id 找不到"与"库层坏了"是两件事，`前文` 那段已裁），与 `preflight`
    同形，不另立第二套判据。

    ## `models` 对本仓语料恒为空（记录，见节头③）

    纯函数 `_extract_model_dependencies` 按界面格式语料语义实现；路由喂进去的是**库内本体**（提交格式）
    ——提交格式没有 `properties.models` ⇒ 空数组。这里是已记录差异，并非漏做。
    """
    try:
        library = WorkflowLibrary()
        known = {summary.workflow_id for summary in library.list_workflows()}
        if workflow_id not in known:
            return _not_found()
        workflow = library.load(workflow_id)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-dependencies")
    return _json_response(
        BACKFILL_SUCCESS_STATUS_CODE,
        {KEY_WORKFLOW_ID: workflow_id, KEY_MODELS: _extract_model_dependencies(workflow.api)},
    )


# ──  `PUT /api/comfyui/workflows/{workflow_id}/executable` ──────────


def _load_known_workflow(
    workflow_id: str,
) -> tuple[WorkflowLibrary | None, Workflow | None, Response | None]:
    """库里取一条：**回 `(library, workflow, None)`**（／ 共用）。

    三格出口与同族兄弟共用一条判据：**不在** ⇒ `(library, None, None)`，由调用方折成
    自己那句（ 给 400 `工作流不存在`、 给 400 `workflow does not exist`
    ——各有各的契约句）；库层其余失败 ⇒ `(None, None, 500 体)`。

    ★ Why 把 `library` 一并交出去：落点根必须用**同一个实例**算（`library.root`）——
    调用方若另建 `WorkflowLibrary()` 去拼路径，就成"查 id 一条判据、落盘另一把"。
    """
    try:
        library = WorkflowLibrary()
        known = {summary.workflow_id for summary in library.list_workflows()}
        if workflow_id not in known:
            return library, None, None
        return library, library.load(workflow_id), None
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return None, None, error_response(error, context="comfyui-workflow-backfill-load")


@router.put(
    WORKFLOW_EXECUTABLE_PATH,
    status_code=BACKFILL_SUCCESS_STATUS_CODE,
    response_model=None,
)
async def save_executable_snapshot_route(workflow_id: str, request: Request) -> Any:
    """把一条工作流的**可执行现场**固化成盘上的快照（`saveExecutableSnapshot` 的对应实现）。

    ## 出口清单（次序已定死）

    | # | 情况 | 出口 | 依据 |
    |---|---|---|---|
    | 1 | 源工作流不存在 | **400** `工作流不存在` | 取工作流抛错 ⇒ 折 400 |
    | 2 | `output` 非对象 | **400** `output must be a JSON object` | `requireRecord`  |
    | 3 | `workflow` 非对象 | **400** `workflow must be a JSON object` | 同上一格 |
    | 4 | `output` 空表 | **400** `output must contain at least one executable node` |  |
    | 5 | `workflow` 非提交格式 | **400**（本边界句） | 本仓采用库层那条提交格式判据（界面格式的 `nodes`/`links` 闸不适用）——记录 |
    | 6 | 快照序列化 > 16 MiB | **400** `Executable snapshot exceeds 16777216 bytes` |  |

    ## 快照的六个键

    `{schema_version: 1, workflow_id, updated_at, source_sha256, output, workflow}`

    ★ `source_sha256` 取**库内当前版**的规范 JSON sha（`_source_sha256`——本文件同一条判据，
    `edit` 那条回体用的即是它）。历史记录取的是**文件字节** sha，
    与本仓"同一条算法、不同被算对象"的记录同源（`workflow_draft_params.py`）。
    ★ 落点＝`<库根>/executable/<id>.json`（不存在独立的可执行工作流根；
    落点理由见常量那一段）。
    """
    body, failure = await _read_request_body(request)
    if failure is not None:
        return failure
    library, workflow, failure = _load_known_workflow(workflow_id)
    if failure is not None:
        return failure
    if workflow is None or library is None:
        return _bad_request(INVALID_WORKFLOW_EXECUTABLE_CODE, WORKFLOW_NOT_FOUND_MESSAGE)

    raw_output, raw_graph, failure = _read_snapshot_fields(
        body,
        code=INVALID_WORKFLOW_EXECUTABLE_CODE,
        subject="executable snapshot workflow",
    )
    if failure is not None:
        return failure
    assert raw_output is not None and raw_graph is not None

    from server.routers.workflow_draft_params import _source_sha256

    snapshot = {
        SNAPSHOT_KEY_SCHEMA_VERSION: EXECUTABLE_SNAPSHOT_SCHEMA_VERSION,
        KEY_WORKFLOW_ID: workflow_id,
        SNAPSHOT_KEY_UPDATED_AT: _now_ms(),
        KEY_SOURCE_SHA256: _source_sha256(workflow.api),
        SNAPSHOT_KEY_OUTPUT: raw_output,
        SNAPSHOT_KEY_WORKFLOW: raw_graph,
    }
    if _serialized_utf8_bytes(snapshot) > MAX_EXECUTABLE_SNAPSHOT_BYTES:
        return _bad_request(
            INVALID_WORKFLOW_EXECUTABLE_CODE, _executable_snapshot_exceeds_message()
        )
    try:
        # Why to_thread：快照可能到 16 MiB，原子落盘是盘上 I/O。
        await asyncio.to_thread(
            _write_json_atomically,
            library.root
            / EXECUTABLE_SNAPSHOT_DIR_NAME
            / f"{workflow_id}{WORKFLOW_FILE_SUFFIX}",
            snapshot,
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-executable-write")
    return _json_response(
        BACKFILL_SUCCESS_STATUS_CODE, {KEY_WORKFLOW_ID: workflow_id, KEY_SAVED: True}
    )


# ──  `PUT /api/comfyui/workflows/{workflow_id}/editable` ────────────


@router.put(
    WORKFLOW_EDITABLE_PATH,
    status_code=BACKFILL_SUCCESS_STATUS_CODE,
    response_model=None,
)
async def save_edited_workflow_route(workflow_id: str, request: Request) -> Any:
    """把 Agent 编辑过的工作流**写回库里那一份**（`saveEditedWorkflow` 的对应实现）。

    ## 出口清单（次序已定死）

    | # | 情况 | 出口 | 依据 |
    |---|---|---|---|
    | 1 | 源工作流不存在 | **400** `workflow does not exist` | 与同族 `edit` 同码同文（不把 `ENOENT` 这类系统错误回出去，**本仓不回系统错**——记录） |
    | 2 | `expected_source_sha256` 非 64 位小写 hex | **400** `expected_source_sha256 无效` |  |
    | 3 | 与库内当前版对不上（CAS） | **400** `The workflow changed while Agent was editing it. Read it again before saving` |  |
    | 4 | `output` 非对象 / 空表 | **400** 精确两句 |  |
    | 5 | `workflow` 非对象 / 非提交格式 | **400**（后一格是本边界句） |  ＋ 记录 |
    | 6 | `node_refs` 三格（非对象 / >100 / 逐条） | **400** 精确三句 | `normalizeNodeRefs`  |
    | 7 | 序列化 > 5 MiB | **400** `Workflow exceeds 5242880 bytes` |  |

    ## 回体里的三个键

    `{workflow_id, saved: true, node_refs}`——`node_refs` 是**归一后**的那份（缺键 ⇒ `{}`）。

    ## 与编译桥落点的结构差别（记录）

    - 落盘这一跳不再经**本机被托管的 ComfyUI** `/userdata/workflows/<file>`（`COMFY_ORIGIN2`
，需要时 `ensureBackend` 在本机拉起进程）；本仓**直写本地库目录**（甲案，
      与同族 `edit` 同一条"直改库"口径）——本仓那台 ComfyUI 在远端执行机上，走它要多一跳
      网络、且那条 `/userdata` 口本仓没有建。
    - CAS 的判据＝`_source_sha256`（规范 JSON sha，与 `edit`／`save-node-workflow` 同一把）。
      拿**文件字节** sha 去比对客户端宣称的 `source_sha256`（**规范 JSON** sha），
      会变成**两套判据**（文件不是 `JSON.stringify` 的字节时 CAS 永不通过）。本仓只有一把（记录）。
    - `output` 收下**存而不出**（不再进快照/编译产物；本仓这一口只换工作流本体，回体
      不带它）——与 `edit` 那条"回体不带 output"同一种处理。
    """
    body, failure = await _read_request_body(request)
    if failure is not None:
        return failure
    library, workflow, failure = _load_known_workflow(workflow_id)
    if failure is not None:
        return failure
    if workflow is None or library is None:
        # 与同族 `edit` **同码同文**（"工作流不在"是同一件事，两处各写一份码就是第二套判据）。
        return _bad_request(WORKFLOW_DOES_NOT_EXIST_CODE, WORKFLOW_DOES_NOT_EXIST_MESSAGE)

    expected_sha = body.get(KEY_EXPECTED_SOURCE_SHA256)
    if not isinstance(expected_sha, str) or SHA256_HEX_PATTERN.fullmatch(expected_sha) is None:
        return _bad_request(
            INVALID_WORKFLOW_EDITABLE_CODE, EXPECTED_SOURCE_SHA256_INVALID_MESSAGE
        )

    from server.routers.workflow_draft_params import _source_sha256

    if _source_sha256(workflow.api) != expected_sha:
        return _bad_request(INVALID_WORKFLOW_EDITABLE_CODE, EDITABLE_SOURCE_CHANGED_MESSAGE)

    _raw_output, raw_graph, failure = _read_snapshot_fields(
        body, code=INVALID_WORKFLOW_EDITABLE_CODE, subject="edited workflow"
    )
    if failure is not None:
        return failure
    assert raw_graph is not None

    node_refs, failure_message = _normalize_node_refs(body)
    if failure_message is not None:
        return _bad_request(INVALID_WORKFLOW_EDITABLE_CODE, failure_message)
    assert node_refs is not None

    if _serialized_utf8_bytes(raw_graph) > MAX_WORKFLOW_BYTES:
        return _bad_request(INVALID_WORKFLOW_EDITABLE_CODE, _workflow_exceeds_message())
    try:
        # Why to_thread：写回库里那一份是整份文件的原子落盘（盘上 I/O）。
        await asyncio.to_thread(
            _write_json_atomically,
            library.root / f"{workflow_id}{WORKFLOW_FILE_SUFFIX}",
            raw_graph,
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-editable-write")
    return _json_response(
        BACKFILL_SUCCESS_STATUS_CODE,
        {KEY_WORKFLOW_ID: workflow_id, KEY_SAVED: True, KEY_NODE_REFS: node_refs},
    )


# ══════════════════════════════════════════════════════════════════════
# 工作流存储的写侧临界区（名单 / 显示覆盖）—— 并发修复
# ══════════════════════════════════════════════════════════════════════
#
# 三条"读—改—写"路由（agent-access / metadata / delete）必须把整段收进同一个
# 工作线程里跑：拆成多次 `asyncio.to_thread` 时，两个并发请求会各拿一份旧表、
# 各自写回，后写把先写的改动整个覆盖掉（丢失更新）。
#
# Why 用 `threading.Lock` 而不是 `asyncio.Lock`：临界区整段在 `to_thread` 的
# 工作线程里执行，跨线程互斥只有线程锁做得到；锁也**不许**横跨 `await` 拿在
# 事件循环线程上（那会把整个循环锁死）。
#
# ★ 本段落在文件末尾：往上半部分插行会推走机器可核引用（见 A6 那节节头），
# 而函数名在调用那一刻才解析，定义在路由之后不影响运行。

import threading  # noqa: E402 — 顶部 import 块因引用闸冻结（同 A6 节头）

_WORKFLOW_STORE_LOCK: Final = threading.Lock()


def _set_agent_access(workflow_id: str, enabled: bool, known: set[str]) -> None:
    """`set_agent_access_route` 的读—改—写一整段（调用方已确认 id 在库内）。

    名单读不出来 ⇒ 起点取"全部禁用"（`??` 右支的语义），而非空名单；落盘前先排序
    ——文件可 diff。
    """
    with _WORKFLOW_STORE_LOCK:
        disabled = read_agent_disabled_workflow_ids()
        current = set(known) if disabled is None else set(disabled)
        if enabled:
            current.discard(workflow_id)
        else:
            current.add(workflow_id)
        _write_json_atomically(
            agent_access_file(), {KEY_DISABLED_WORKFLOW_IDS: sorted(current)}
        )


def _set_workflow_metadata_entry(
    workflow_id: str, metadata: Mapping[str, str]
) -> frozenset[str] | None:
    """`set_workflow_metadata_route` 的「读覆盖 → 改 → 写 → 读名单」一整段。

    把读名单放进同一次临界区，是为了让回体里的 `agent_enabled` 与刚写下的覆盖
    来自同一个"这一刻"（与拆分前顺序一致：先写覆盖、后读名单）。
    """
    with _WORKFLOW_STORE_LOCK:
        overrides = read_workflow_display_metadata()
        overrides[workflow_id] = dict(metadata)
        _write_json_atomically(workflow_metadata_file(), overrides)
        return read_agent_disabled_workflow_ids()


def _delete_workflow_files_and_references(
    library: WorkflowLibrary, workflow_id: str
) -> None:
    """`delete_workflow_route` 的删文件＋两份 JSON 读—改—写一整段。

    次序已定死：本体 → 货单（有才删）→ 配方 sidecar（有才删）→ 显示覆盖
    （有才写回）→ 名单（在名单里才写回）。哪一步抛错都原样交给 `to_thread`
    外的 `except Exception`，与拆分前同一条异常映射。
    """
    from engines.workflow_library import MANIFEST_FILE_SUFFIX

    with _WORKFLOW_STORE_LOCK:
        (library.root / f"{workflow_id}{WORKFLOW_FILE_SUFFIX}").unlink()
        manifest = library.root / f"{workflow_id}{MANIFEST_FILE_SUFFIX}"
        if manifest.is_file():
            manifest.unlink()
        # 配方 sidecar 与货单同款防御：有则一并走，没有就跳过（大多数工作流没有）。
        recipe_sidecar = (
            library.root
            / EXPANSION_RECIPE_DIR_NAME
            / f"{workflow_id}{WORKFLOW_FILE_SUFFIX}"
        )
        if recipe_sidecar.is_file():
            recipe_sidecar.unlink()
        overrides = read_workflow_display_metadata()
        if overrides.pop(workflow_id, None) is not None:
            _write_json_atomically(workflow_metadata_file(), overrides)
        disabled = read_agent_disabled_workflow_ids()
        if disabled is not None and workflow_id in disabled:
            remaining = set(disabled)
            remaining.discard(workflow_id)
            _write_json_atomically(
                agent_access_file(), {KEY_DISABLED_WORKFLOW_IDS: sorted(remaining)}
            )


__all__ = [
    "AGENT_ACCESS_FILE_NAME",
    "AGENT_ACCESS_PATH",
    "AGENT_ONLY_TRUE",
    "ASCII_FALLBACK_CHARACTER",
    "CONTENT_DISPOSITION_HEADER",
    "DISPOSITION_TYPE_ATTACHMENT",
    "EXPORT_MEDIA_TYPE",
    "KEY_AGENT_ENABLED",
    "KEY_ID",
    "KEY_NAME",
    "KEY_NODE_COUNT",
    "KEY_NODE_TYPES",
    "KEY_SOURCE",
    "KEY_TITLE",
    "QUOTED_STRING_SAFE_CHARACTERS",
    "SOURCE_USER",
    "WORKFLOW_METADATA_FILE_NAME",
    "WORKFLOW_METADATA_PATH",
    "WORKFLOW_REGISTRY_FILE_NAME",
    "WORKFLOW_REGISTRY_SEED_FILE_NAME",
    "WORKFLOWS_ENVELOPE_KEY",
    "WORKFLOW_DETAIL_PATH",
    "WORKFLOW_EXPORT_PATH",
    "WORKFLOW_NOT_FOUND_CODE",
    "WORKFLOW_NOT_FOUND_MESSAGE",
    "WORKFLOWS_PATH",
    "agent_access_file",
    "import_workflow_route",
    "delete_workflow_route",
    "export_workflow_route",
    "get_workflow_route",
    "list_workflows_route",
    "read_agent_disabled_workflow_ids",
    "read_workflow_display_metadata",
    "router",
    "set_agent_access_route",
    "set_workflow_metadata_route",
    "workflow_metadata_file",
    "workflow_registry_file",
    "workflow_registry_seed_file",
]
