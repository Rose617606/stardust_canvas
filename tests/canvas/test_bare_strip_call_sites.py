"""`trim_text` 迁移面：`src/` 里那些无参 `.strip()` 的分布与后果。

这一份盯两件事：

1. **机械闸**（`test_src里不再有无参的strip调用`）：`src/**/*.py` 里不再有无参
   `.strip()`。这一族缺一个成员时，同一份输入会在 28 处各自悄悄分叉——靠人眼守不住，
   靠一条扫源码的测试守得住。
2. **行为格**：挑出后果能被公开函数观察到的那些，逐格钉住**两个方向**——
   方向 A（画布前端运行时多去 `U+FEFF`：我们判"有内容"、前端判"没有"）与
   方向 B（我们多去 `U+0085` / `U+001C`-`U+001F`：我们判"没有"、前端判"有内容"）。

相关用例在 docstring 里写清它守的是哪一半判据。

⚠️ 有一处**不是**显式 `.trim()`：`group_layout` 的 `Number.parseFloat`——
`parseFloat` 跳的也是 JS 的 StrWhiteSpace（同一集 25 个码位），所以它同族，
但那一处的修法不同（不是换函数名，是换正则的空白类）。见 `test_组内次序_...` 两例。
"""

import ast
from dataclasses import dataclass
from pathlib import Path

import pytest

from canvas.document_edit import attach_conflict_hints
from canvas.group_layout import extract_order_value
from canvas.node_size import parse_aspect_ratio
from canvas.node_views import NodeDetailDeps, build_node_summary, compose_node_detail
from canvas.protocol import (
    resolve_canvas_node_data_path,
    resolve_file_node_data_identity,
    snippet,
)
from canvas.prune import prune_canvas_file_for_persist
from canvas.read_surface import search_nodes
from canvas.table_node import build_table_node, next_table_node_data
from canvas.tag_registry import (
    CanvasTagRegistryCorruptedError,
    get_canvas_tag_known_names,
    parse_persisted_registry,
    validate_canvas_tag_name,
)
from canvas.tag_service import CanvasTags
from canvas.vault import Vault, ensure_md_name

_ROOT = Path(__file__).resolve().parents[2]
_SRC = _ROOT / "src"

# 允许留下 `.strip()` 的**白名单**（P-239：键从「行号」改为「稳定键」）。
#
# ## Why 不再用行号
# 行号是位置的函数：任何在旧行上方插入代码的提交都会把行号推走，于是「上层没有新增
# 裸 strip」也会让本闸变红（P-239 跑过：HEAD 上 26 条未收录全是行号漂移＋既有调用）。
# 这就是「修复对但验收信号不可持续」——闸该咬新调用，不该咬 diff 行数。
#
# ## 键的形状：`路径 :: 作用域 :: 表达式 [同名序号]`
# - 作用域＝模块/类/函数名链（`ModelPackManifest.select_packs`）；
# - 表达式＝`ast.unparse(Call)`（换行/缩进/引号风格不影响）；
# - 同名序号＝同一作用域内同表达式的第 N 处（0 起），防「复制一份就混过去」。
# 迁行、加空行不改键；换作用域、改表达式、或新增一处同名调用会变键。
#
# ## 判据
# 实际键不在本集合 ⇒ 红。白名单里多出来的键（某处调用被删）不红：删掉一处裸 strip
# 是改善，不该让闸误报。每一行注释写清它为什么是 Python 原生空白语义、不属于
# `String.prototype.trim()` 的空白集那一族；确属画布前端判据的应改 `trim_text`，不是往这里加。
_BARE_STRIP_ALLOWED: frozenset[str] = frozenset(
    {
        # ── src/comfyui_backend/downloader.py ──
        # Python 原生：sha256 回执比对；文件名／URL 的输入校验。
        "src/comfyui_backend/downloader.py :: _resolve_url :: download_url.strip() [0]",
        "src/comfyui_backend/downloader.py :: _validate_file_name :: file_name.strip() [0]",
        "src/comfyui_backend/downloader.py :: verify_file :: expected_sha256.strip() [0]",
        # ── src/comfyui_backend/manifest.py ──
        # Python 原生：manifest schema 校验收空白；平台键归一；`nvidia-smi` 命令输出解析。
        "src/comfyui_backend/manifest.py :: _require_non_empty_string :: value.strip() [0]",
        "src/comfyui_backend/manifest.py :: detect_gpu :: _safe_run(runner, NVIDIA_SMI_GPU_QUERY_COMMAND).strip() [0]",
        "src/comfyui_backend/manifest.py :: detect_gpu :: part.strip() [0]",
        "src/comfyui_backend/manifest.py :: platform_key :: machine.strip() [0]",
        "src/comfyui_backend/manifest.py :: resolve_bundle :: url.strip() [0]",
        # ── src/comfyui_backend/model_dirs.py ──
        # Python 原生：P-307 模型目录输入清洗／ComfyUI Desktop `config.json` 的 basePath／env 路径／子目录清单解析（本仓打包资产格式）。
        "src/comfyui_backend/model_dirs.py :: _category_subdirs :: relative.strip() [0]",
        "src/comfyui_backend/model_dirs.py :: _desktop_config_base :: base.strip() [0]",
        "src/comfyui_backend/model_dirs.py :: _env_path :: os.environ.get(name, '').strip() [0]",
        "src/comfyui_backend/model_dirs.py :: add_registered_directory :: directory.strip() [0]",
        "src/comfyui_backend/model_dirs.py :: register_directory_error :: directory.strip() [0]",
        "src/comfyui_backend/model_dirs.py :: remove_registered_directory :: directory.strip() [0]",
        # ── src/comfyui_backend/model_pack.py ──
        # Python 原生：pack id／manifest schema／裸文件名／env 覆盖／`model-paths.json` 的输入清洗（本仓打包资产格式）。
        "src/comfyui_backend/model_pack.py :: ModelPackManifest.select_packs :: raw.strip() [0]",
        "src/comfyui_backend/model_pack.py :: ModelPackManifest.select_packs :: raw.strip() [1]",
        "src/comfyui_backend/model_pack.py :: _require_text :: value.strip() [0]",
        "src/comfyui_backend/model_pack.py :: _require_text :: value.strip() [1]",
        "src/comfyui_backend/model_pack.py :: _validate_file_name :: file_name.strip() [0]",
        "src/comfyui_backend/model_pack.py :: default_manifest_path :: override.strip() [0]",
        "src/comfyui_backend/model_pack.py :: default_manifest_path :: override.strip() [1]",
        "src/comfyui_backend/model_pack.py :: load_manifest :: label_raw.strip() [0]",
        "src/comfyui_backend/model_pack.py :: load_manifest :: label_raw.strip() [1]",
        "src/comfyui_backend/model_pack.py :: resolve_models_root :: active_raw.strip() [0]",
        "src/comfyui_backend/model_pack.py :: resolve_models_root :: active_raw.strip() [1]",
        # ── src/comfyui_backend/runtime_paths.py ──
        # Python 原生：env 覆盖值「trim 后非空才算设了」（本仓部署注入约定）。
        "src/comfyui_backend/runtime_paths.py :: _env_value :: value.strip() [0]",
        # ── src/mcp_server/client.py ──
        # Python 原生：MCP 客户端的工作区路径／项目资产参数／HTTP 头与 content-type 校验（本仓协议面，对位实现无 MCP）。
        "src/mcp_server/client.py :: CanvasHttpClient._read_workspace_image_data_uri :: response.headers.get('content-type', '').partition(';')[0].strip() [0]",
        "src/mcp_server/client.py :: CanvasHttpClient._workspace_image_edit :: image_path.strip() [0]",
        "src/mcp_server/client.py :: CanvasHttpClient.edit_project_assets :: target.strip() [0]",
        "src/mcp_server/client.py :: _required_response_header :: value.strip() [0]",
        # ── MCP 工具 arguments ──
        # Python 原生：MCP 工具入参的非空校验与路径清洗（本仓协议面，对位实现无 MCP）。
        "src/mcp_server/tools/arguments.py :: required_text :: value.strip() [0]",
        # ── MCP 工具 asset_import ──
        # Python 原生：MCP 工具入参的非空校验与路径清洗（本仓协议面，对位实现无 MCP）。
        "src/mcp_server/tools/asset_import.py :: _string_list_argument :: entry.strip() [0]",
        # ── MCP 工具 model_packs ──
        # Python 原生：MCP 工具入参的非空校验与路径清洗（本仓协议面，对位实现无 MCP）。
        "src/mcp_server/tools/model_packs.py :: _valid_pack_ids :: item.strip() [0]",
        # ── MCP 工具 node ──
        # Python 原生：MCP 工具入参的非空校验与路径清洗（本仓协议面，对位实现无 MCP）。
        "src/mcp_server/tools/node.py :: _validate_params :: key.strip() [0]",
        # ── MCP 工具 project_asset_edit ──
        # Python 原生：MCP 工具入参的非空校验与路径清洗（本仓协议面，对位实现无 MCP）。
        "src/mcp_server/tools/project_asset_edit.py :: _valid_paths :: item.strip() [0]",
        # ── src/server/agent_gateway.py ──
        # Python 原生：`normalize_opencode_url` 的外部 URL 归一；脑侧建会话返回 `id` 的非空防御。对位实现既不 trim 也不校验，不属于 JS `String.trim()` 语义。
        "src/server/agent_gateway.py :: AgentGateway._ensure_runtime_session :: runtime_session_id.strip() [0]",
        "src/server/agent_gateway.py :: normalize_opencode_url :: raw.strip() [0]",
        # ── src/server/diagnostics.py ──
        # Python 原生：诊断包脱敏取 env 路径根与用户名前的去空白（本仓自定，对位实现无）。
        "src/server/diagnostics.py :: _current_usernames :: os.environ.get(name, '').strip() [0]",
        "src/server/diagnostics.py :: _normalized_path_root :: value.strip() [0]",
        # ── src/server/routers/comfyui_editor.py ──
        # Python 原生：`workflow_id` 外部入参的非空校验（本仓路由契约）。
        "src/server/routers/comfyui_editor.py :: open_in_comfyui :: workflow_id.strip() [0]",
        # ── src/server/routers/comfyui_models.py ──
        # Python 原生：`APPDATA` env／pack id 动作体／模型目录 `path` 的输入校验（本仓 API 契约）。
        "src/server/routers/comfyui_models.py :: _appdata_path :: os.environ.get('APPDATA', '').strip() [0]",
        "src/server/routers/comfyui_models.py :: _packs_from_body :: item.strip() [0]",
        "src/server/routers/comfyui_models.py :: _packs_from_body :: item.strip() [1]",
        "src/server/routers/comfyui_models.py :: update_model_directories :: path.strip() [0]",
        # ── src/server/routers/comfyui_runtime.py ──
        # Python 原生：自定义动作头比较与 `content-type` 媒体类型切分（HTTP 头解析）。
        "src/server/routers/comfyui_runtime.py :: _has_action_header :: value.strip() [0]",
        "src/server/routers/comfyui_runtime.py :: _is_json_content_type :: raw.split(';', 1)[0].strip() [0]",
        # ── src/server/routers/files_read.py ──
        # Python 原生：`local-video-thumbnail` 的绝对路径词法校验（本仓新增路由）。
        "src/server/routers/files_read.py :: _validate_absolute_local_path :: raw.strip() [0]",
        # ── src/server/routers/media_edit.py ──
        # Python 原生：超分预览路径／档位校验（本仓新增路由）。
        "src/server/routers/media_edit.py :: _validate_super_resolution_preview_path :: value.strip() [0]",
        "src/server/routers/media_edit.py :: super_resolution_preview_route :: resolution.strip() [0]",
        # ── src/server/routers/runtime.py ──
        # Python 原生：`opencode-url` 动作体 `url` 的输入闸（本仓 API 契约；对位实现不校验）。
        "src/server/routers/runtime.py :: set_opencode_url :: url.strip() [0]",
        # ── src/comfyui_backend/acceleration_check.py ──
        # Python 原生：对象是内嵌自检脚本的源码字面量（去掉脚本首行换行与缩进），
        # 不是用户/JS 文本——不属于 JS String.trim() 语义，收列于此。
        'src/comfyui_backend/acceleration_check.py :: build_self_check_script :: \'\\nimport json\\nresult = {"bsa": False, "sage": False, "triton": False, "detail": ""}\\ntry:\\n    import torch\\n    cuda_ok = bool(torch.cuda.is_available())\\nexcept Exception as exc:\\n    cuda_ok = False\\n    result["detail"] = "torch: " + str(exc)[:160]\\ntry:\\n    import block_sparse_attn  # noqa: F401\\n    result["bsa"] = True\\nexcept Exception as exc:\\n    result["detail"] += "; bsa: " + str(exc)[:160]\\ntry:\\n    from sageattention import sageattn  # noqa: F401\\n    if cuda_ok:\\n        q = torch.randn(1, 2, 8, 16, device="cuda", dtype=torch.float16)\\n        sageattn(q, q, q, is_causal=False)\\n    result["sage"] = bool(cuda_ok)\\n    if not cuda_ok:\\n        result["detail"] += "; sage: cuda unavailable"\\nexcept Exception as exc:\\n    result["detail"] += "; sage: " + str(exc)[:160]\\ntry:\\n    import triton  # noqa: F401\\n    result["triton"] = True\\nexcept Exception as exc:\\n    result["detail"] += "; triton: " + str(exc)[:160]\\nprint("ACCELERATION_SELF_CHECK:" + json.dumps(result, ensure_ascii=False))\\n\'.strip() [0]',
    }
)


@dataclass(frozen=True)
class _BareStripCall:
    path: str
    lineno: int
    scope: str
    expression: str
    occurrence: int

    @property
    def stable_key(self) -> str:
        return f"{self.path} :: {self.scope} :: {self.expression} [{self.occurrence}]"


def _scope_of(stack: tuple[str, ...]) -> str:
    return ".".join(stack) if stack else "<module>"


def _scan_source(source: str, label: str = "<memory>") -> list[_BareStripCall]:
    """遍历一段源码里的无参 `.strip()`；返回位置与稳定键所需的全部信息。"""
    tree = ast.parse(source)
    raw: list[tuple[int, str, str]] = []

    class _Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.stack: list[str] = []

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Call(self, node: ast.Call) -> None:
            if (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "strip"
                and not node.args
                and not node.keywords
            ):
                raw.append((
                    node.lineno,
                    _scope_of(tuple(self.stack)),
                    ast.unparse(node),
                ))
            self.generic_visit(node)

    _Visitor().visit(tree)
    counts: dict[tuple[str, str], int] = {}
    calls: list[_BareStripCall] = []
    for lineno, scope, expression in raw:
        occurrence = counts.get((scope, expression), 0)
        counts[(scope, expression)] = occurrence + 1
        calls.append(
            _BareStripCall(label, lineno, scope, expression, occurrence)
        )
    return calls


def _scan_src() -> list[_BareStripCall]:
    calls: list[_BareStripCall] = []
    for path in sorted(_SRC.rglob("*.py")):
        calls.extend(
            _scan_source(
                path.read_text(encoding="utf-8"),
                path.relative_to(_ROOT).as_posix(),
            )
        )
    return calls


def test_src里不再有无参的strip调用():
    """机械闸：全 `src/**/*.py` 的无参 `.strip()` 都已收录。

    P-239：白名单键是「路径 :: 作用域 :: 表达式 [序号]」而不是行号。
    行号随上方插入漂移，曾让本闸在「没有新增裸 strip」的提交上变红；稳定键不受
    迁行影响，而**新增**一处裸 strip（新作用域／新表达式／同名序号超收录）仍会红。
    改坏了怎么红：往 `src/` 任意函数里加一句 `x.strip()`，本用例红。

    带参的 `.strip("\n")` 不在范围（那不是空白语义），注释里的不算。
    """
    offenders = [
        f"{call.path}:{call.lineno} [{call.scope}] {call.expression}"
        f"（键：{call.stable_key}）"
        for call in _scan_src()
        if call.stable_key not in _BARE_STRIP_ALLOWED
    ]
    assert offenders == [], (
        "这些位置出现了未登记的裸 str.strip()——每一处都要核出它对应的 JS 字符串语义；"
        f"对应的是 JS 字符串语义就换 trim_text，确属 Python 原生则登记稳定键：{offenders}"
    )


def test_机械闸_稳定键不随行号漂移_新增裸strip才红():
    """P-239 的可持续性自检：同一处调用搬行不改键；新增一处裸 strip 立刻多一个键。"""
    base_source = "def f(value):\n    return value.strip()\n"
    moved_source = "\n\n\n# 行号漂移，不改语义\n" + base_source
    base_keys = [call.stable_key for call in _scan_source(base_source)]
    moved_keys = [call.stable_key for call in _scan_source(moved_source)]
    assert moved_keys == base_keys == ["<memory> :: f :: value.strip() [0]"]

    added_keys = [
        call.stable_key
        for call in _scan_source(
            base_source + "def g(value):\n    return value.strip()\n"
        )
    ]
    assert added_keys == [*base_keys, "<memory> :: g :: value.strip() [0]"]

# ── prune：草稿区（`draftPrompt.trim().length === 0`）────────────────


def _prune_canvas(nodes: list[dict]) -> dict:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []}


def test_草稿_prompt只含BOM时JS当没有提示词_要留空壳():
    """`draftPrompt.trim().length === 0` → 走"没有有效提示词"那一支。

    `"\\ufeff"` 在 JS 里 trim 成空 → 脏草稿只留 `{dirty:true}` 的空壳；
    照 `strip()` 走则判"有提示词" → **把 BOM 当提示词照字面落盘**。
    """
    out = prune_canvas_file_for_persist(
        _prune_canvas([{"id": "n", "type": "image", "positions": {},
                        "data": {"popoverDraft": {"k": {"prompt": "﻿", "dirty": True}}}}])
    )
    assert out["nodes"][0]["data"]["popoverDraft"] == {"k": {"dirty": True}}


def test_草稿_prompt只含NEL时JS当真提示词_不许被吞掉():
    """反方向：`U+0085` 不在 `trim_text` 的空白集里，所以这是一条有内容的草稿。"""
    out = prune_canvas_file_for_persist(
        _prune_canvas([{"id": "n", "type": "image", "positions": {},
                        "data": {"popoverDraft": {"k": {"prompt": "\u0085", "dirty": True}}}}])
    )
    assert out["nodes"][0]["data"]["popoverDraft"] == {"k": {"prompt": "\u0085", "dirty": True}}


# ── read_surface：搜索的 needle（`opts.query.trim()`）────────


def _file_node(node_id: str, name: str) -> dict:
    return {"id": node_id, "type": "file", "positions": {}, "data": {"name": name}}


def test_搜索_查询串只含BOM时JS判空查询直接回空():
    """`const query = opts.query.trim().toLowerCase();` → 空则 `{count:0}`。

    照 `strip()` 走则拿着 BOM 去搜——命中含 BOM 的内容时**返回与 `trim_text` 判据不同的结果**。
    """
    canvas = _prune_canvas([_file_node("f1", "x﻿y")])
    out = search_nodes(canvas, {}, query="﻿")
    assert out == {"count": 0, "matches": []}


def test_搜索_查询串只含NEL时JS当真查询_不许判成空():
    """反方向：`U+0085` 是真字符，`trim_text` 不吞它 → 真的去搜 → 命中。"""
    canvas = _prune_canvas([_file_node("f1", "x\u0085y")])
    out = search_nodes(canvas, {}, query="\u0085")
    assert out["count"] == 1


# ── node_size：宽高比（`ratio.trim().toLowerCase()`）─────────


def test_宽高比_BOM打头时JS认_我们也要认():
    """`"\\ufeff16:9"` 的 BOM 被 `trim_text` 去掉 → 真解析出 16:9（占位卡尺寸跟着变）。"""
    assert parse_aspect_ratio("﻿16:9") == {"w": 16.0, "h": 9.0}


def test_宽高比_NEL打头时JS不认_我们也不许认():
    """反方向：`U+0085` 不在 `trim_text` 的空白集里 → 正则不匹配 → `undefined`。"""
    assert parse_aspect_ratio("\u008516:9") is None


# ── protocol：路径闸 / 提示词摘要 / 文件身份──


def test_路径闸_BOM打头的路径JS会去掉BOM_我们也要去掉():
    """`value.trim().replace(/\\\\/g,"/")`——路径闸先 trim。

    `"\\ufeffa.md"` 经 `trim_text` 得 `"a.md"`（找得到文件）；照 `strip()` 走则得到一个
    带 BOM 的路径——**静默找不到**，不是报错。
    """
    assert resolve_canvas_node_data_path({"data": {"path": "﻿a.md"}}) == "a.md"


def test_路径闸_NEL打头的路径JS不去_我们也不许去():
    """反方向：`U+0085` 在 `trim_text` 眼里是路径的一部分，`a.md` 那一格不该被"救"回来。"""
    assert resolve_canvas_node_data_path({"data": {"path": "\u0085a.md"}}) == "\u0085a.md"


def test_提示词摘要_只含BOM时JS回没有摘要():
    """`snippet2` 里 `trimmed.length === 0 → void 0`。"""
    assert snippet("﻿") is None


def test_提示词摘要_只含NEL时JS回一个真摘要():
    """反方向。"""
    assert snippet("\u0085") == "\u0085"


def test_文件身份_名字只含BOM时JS当没有名字_键不出现():
    """`data.name.trim().length > 0 ? ... : void 0`——键**不出现**。

    留着键的后果：BOM 当名字进 LLM 详情与搜索匹配（`dataIdentity.name?.toLowerCase()`）。
    """
    identity = resolve_file_node_data_identity({"type": "file", "data": {"name": "﻿"}})
    assert "name" not in identity


def test_文件身份_名字只含NEL时JS当真名字():
    """反方向。"""
    identity = resolve_file_node_data_identity({"type": "file", "data": {"name": "\u0085"}})
    assert identity["name"] == "\u0085"


# ── node_views：摘要标签 / 详情持久化名────────────


def test_摘要_组标签只含BOM时JS不出_label_键():
    """`typeof raw2 === "string" && raw2.trim().length > 0`。"""
    summary = build_node_summary(
        {"id": "g1", "type": "group", "positions": {}, "data": {"label": "﻿"}}, {}
    )
    assert "label" not in summary


def test_摘要_组标签只含NEL时JS当真标签():
    """反方向。"""
    summary = build_node_summary(
        {"id": "g1", "type": "group", "positions": {}, "data": {"label": "\u0085"}}, {}
    )
    assert summary["label"] == "\u0085"


def test_详情_持久化名只含BOM时JS回落到路径基名():
    """`persistedNameValue.trim()` 判空 → 空则回落路径基名。

    照 `strip()` 走则 `detail.name` 是一个 BOM —— LLM 拿它当节点的名字。
    """
    detail = compose_node_detail(
        {
            "id": "f1",
            "type": "file",
            "positions": {},
            "data": {"name": "﻿", "path": "notes/real.md"},
        },
        incoming=[],
        outgoing=[],
        deps=NodeDetailDeps(),
    )
    assert detail["name"] == "real.md"


# ── table_node：建表与改表的标题──────────────────


def _empty_canvas() -> dict:
    return {"version": 1, "mode": "freeform", "nodes": [], "edges": []}


def test_建表_标题只含BOM时JS不写_title_键():
    """`const title = opts.title?.trim(); if (title) data2.title = title;`"""
    result = build_table_node(_empty_canvas(), table_path="t.json", title="﻿")
    assert "title" not in result["node"]["data"]


def test_改表_标题只含BOM时JS不许覆盖旧标题():
    """`updatedTitle` 为假 → **不动旧值**。

    `trim_text` 判空后不覆盖旧标题——"空白标题清不掉已有标题"。照 `strip()` 走则**用 BOM 把旧标题盖掉**。
    """
    node = {"id": "t1", "type": "table", "positions": {}, "data": {"tablePath": "t.json",
                                                                  "title": "旧标题"}}
    out = next_table_node_data(node, "t.json", "﻿", now_ms=1)
    assert out["title"] == "旧标题"


def test_改表_标题只含NEL时JS当真标题_覆盖旧值():
    """反方向：`U+0085` 是真内容 → 覆盖。"""
    node = {"id": "t1", "type": "table", "positions": {}, "data": {"tablePath": "t.json",
                                                                  "title": "旧标题"}}
    out = next_table_node_data(node, "t.json", "\u0085", now_ms=1)
    assert out["title"] == "\u0085"


# ── tag_registry / tag_service：标签名与名册──


def test_标签名校验_只含BOM时JS判_required():
    """`const trimmed = name.trim(); if (!trimmed) return "required";`

    照 `strip()` 走 → 判合格 → **建出一个名字是 BOM 的标签**。
    """
    assert validate_canvas_tag_name("﻿") == "required"


def test_标签名_只含NEL时JS当真名字_不算_required():
    """反方向：`U+0085` 是真字符，`trim_text` 留下它，所以"有名字"。"""
    assert validate_canvas_tag_name("\u0085") is None


def test_已知标签名_名字只含BOM时JS回退预置色兜底名():
    """`if (tag.name?.trim()) return [tag.name.trim()];` → 否则回退。

    照 `strip()` 走则回 `["\\ufeff"]`——影响唯一性判与展示。
    """
    assert get_canvas_tag_known_names({"id": "not-a-preset", "name": "﻿"}) == []


def test_名册_源里有一条_id_是纯BOM时JS判坏名册():
    """`!id.trim()` → `throw new Error("Invalid tag definition")` → 500。

    照 `strip()` 走则这一条**活下来**，名册被读成一份带 BOM 标签的正常名册。
    """
    raw = {
        "version": 2,
        "revision": 0,
        "orderMode": "default",
        "tags": [{"id": "﻿", "kind": "keyword", "name": "x"}],
    }
    with pytest.raises(CanvasTagRegistryCorruptedError):
        parse_persisted_registry(raw)


def _tag_service(workspace: Path) -> CanvasTags:
    return CanvasTags(Vault(workspace, sleep=lambda _seconds: None))


def test_建标签_名字只含BOM时JS_400_required(tmp_path: Path):
    """`const name = value.trim();` 之后 `validateCanvasTagName`。

    BOM-only → `trim_text` 判空、校验回 400；照 `strip()` 走则**落库一个名字是 BOM 的标签**。
    """
    from canvas.tag_registry import (
        CANVAS_TAG_NAME_REQUIRED_CODE,
        CanvasTagRequestRejectedError,
    )

    service = _tag_service(tmp_path)
    with pytest.raises(CanvasTagRequestRejectedError) as caught:
        service.create_tag(name="﻿", revision=0)
    assert caught.value.code == CANVAS_TAG_NAME_REQUIRED_CODE


def test_建标签_名字带NEL时JS原样存_不许被改成别的(tmp_path: Path):
    """反方向：`U+0085` 不该被吞——`trim_text` 留下它，存的就是 `"\\u0085abc"`。

    照 `strip()` 走则存成 `"abc"`：**同一次改名在两个实现里给出不同的答案**。
    """
    service = _tag_service(tmp_path)
    mutation = service.create_tag(name="\u0085abc", revision=0)
    assert mutation.tag is not None
    assert mutation.tag["name"] == "\u0085abc"


# ── vault：文本资产文件名────────────────────────────────


def test_文件名_名字只含BOM时JS回_untitled():
    """`const trimmed = name?.trim(); if (!trimmed) return "untitled.md";`

    照 `strip()` 走则得到 `"\\ufeff.md"`——**磁盘上多一个怪名文件**，按本名的后续查找全落空。
    """
    assert ensure_md_name("﻿") == "untitled.md"


def test_文件名_名字带NEL时JS保留它():
    """反方向。"""
    assert ensure_md_name("\u0085note") == "\u0085note.md"


# ── document_edit：冲突提示──────────────────────


def test_冲突提示_精确串只含BOM时不补提示():
    """`const trimmed = edit.exact.trim(); if (trimmed && trimmed !== edit.exact)`

    `"\\ufeffabc"` 经 `trim_text` 得 `"abc"` → **补一条提示**。早期实现 `trimmed == exact` → 不搜。
    这里只有一条断言：提示里**出现了** `"abc"` 那一处（`trim_text` 会补、早期实现不会）。
    """
    content = "abc\n"
    edits = [{"exact": "﻿abc"}]
    results = [{"status": "conflict", "reason": "not_found",
                "exact": "﻿abc"}]
    hinted = attach_conflict_hints(content, edits, results)
    assert hinted[0]["nearest"][0]["sourceExact"] == "abc"


def test_冲突提示_探针只含BOM时JS跳过不搜():
    """`const trimmedProbe = probe.trim(); if (!trimmedProbe) continue;`

    长精确串（>24）走头 20 / 尾 20 探针。`edit.exact` 是 20 个 BOM + 20 个字母时，
    头探针只含 BOM → `trim_text` 判空、跳过它；照 `strip()` 走则拿着一个 BOM 去搜。
    这一格只要求"不因为探针全空白而炸"，并钉住候选里不带空 `sourceExact`。
    """
    content = "x" * 5 + "\n"
    exact = "﻿" * 20 + "y" * 20
    edits = [{"exact": exact}]
    results = [{"status": "conflict", "reason": "not_found", "exact": exact}]
    hinted = attach_conflict_hints(content, edits, results)
    # 头探针（纯 BOM）被 trim_text 判空后 continue；尾探针是 20 个 y —— 也不在正文里。
    # 于是两个探针都不产生候选 → 这一行**没有 nearest 键**。
    assert "nearest" not in hinted[0]


# ── group_layout：组内次序（`Number.parseFloat`）────────────


def test_组内次序_序值_BOM打头时JS认_我们也要认():
    """`Number.parseFloat(String(raw2))`——`parseFloat` 跳 JS 空白（含 BOM）。

    `"\\ufeff12"` 去掉前导 BOM 后得 12（参与排序）；照现在的正则（Python `\\s` + `strip()`）得 `None`
    → **组内子节点次序不同**，分组几何跟着不同。
    """
    assert extract_order_value({"data": {"params": {"order": "﻿12"}}}) == 12


def test_组内次序_序值_NEL打头时JS不认_我们也不许认():
    """反方向：`U+0085` 不在 StrWhiteSpace 里 → `parseFloat` 是 NaN → `undefined`。

    这一格**不能靠换 `strip()` 修**：罪魁是正则里的 `\\s*`（Python 的 `\\s` 含 `U+0085`）。
    """
    assert extract_order_value({"data": {"params": {"order": "\u008512"}}}) is None
