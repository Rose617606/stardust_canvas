r"""手册面两件：`instructions` 短指引 ＋ `read_manual` 工具（账 537 · §9.5 #25）。

## 这一份守什么

| 用例组 | 改坏它会发生什么 |
|---|---|
| `instructions` | 客户端连上时**收不到**那句指引 ⇒ agent 不知道手册在哪取（整件设计落空） |
| 目录表 | 目录表与盘上脱钩 ⇒ agent 按表去取，逐条撞"文件不存在" |
| 读一条 | 读到的不是原句（被摘要过、被截断）⇒ 手册就不再是"本仓已有的文档" |
| 三道闸 | `..` 逃逸 / 绝对路径 ⇒ 手册工具变成任意文件读 |
| 协议往返 | 工具没挂上 / schema 写坏 ⇒ 工具调用帧直接失败 |

**证据口径**：`read_manual` 的两次调用走 `harness.mcp_against_real_canvas`
（真网关 ＋ 真服务器 ＋ 真客户端）；`instructions` 有**两条世代各一条**——legacy 走
内存流的 `initialize`，modern 走**真 stdio 子进程**发 `server/discover`。不是直接
import 函数调一次："函数是对的"与"客户端拿得到"是两回事。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from mcp.client.session import ClientSession

import mcp_server.manual as manual_module
from mcp_server.manual import (
    MANUAL_MAX_FILE_BYTES,
    MANUAL_ROOTS,
    MANUAL_TOOL_NAME,
    SERVER_INSTRUCTIONS,
    find_repo_root,
    manual_index,
    read_manual_entry,
    resolve_manual_path,
)
from mcp_server.tools.manual import MANUAL_INPUT_SCHEMA
from mcp_server.validation import SUPPORTED_KEYWORDS
from tests.mcp_server.harness import mcp_against_real_canvas

#: `instructions` 的长度上限（**短指引**是用户 2026-10-14 的逐字口径，不是风格偏好）。
#: 规范那边只说 "guidance"、没说多长；这一格是**我方**给自己设的哨兵——短指引一旦长成
#: 手册（早先版本那份实测 93,370 B），"塞不进所以按需取"的前提就没了。
#:
#: ★ P-308（2026-10-27）：加入技能告知面（三目录＋`SKILL.md`＋权限表）后 400 → 800。
#: 仍是短指引（几百字符，不是手册）；上限只防"长成手册"，不是逐字配额。
INSTRUCTIONS_MAX_CHARS = 800

#: 实测最大的那份手册文件（早先版本包内 `agent-profiles/workflows/mv/reference/style-system.md`
#: 46,308 B）。上限必须大于它，否则"手册里的某一条读不全"就成了常事。
_LARGEST_MANUAL_FILE_BYTES = 46_308

#: modern 世代的最小请求信封（`specification/2026-07-28/basic/index.md` 的
#: "Per-request protocol fields"：`protocolVersion` 与 `clientCapabilities` **必填**）。
_DISCOVER_REQUEST: dict[str, object] = {
    "jsonrpc": "2.0",
    "id": "discover-1",
    "method": "server/discover",
    "params": {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "manual-probe", "version": "1.0"},
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    },
}


def _repo_root_or_skip() -> Path:
    """手册读的是**本仓的文档** ⇒ 没有仓就跑不了（不是失败）。"""
    root = find_repo_root()
    if root is None:
        pytest.skip("不在仓库 checkout 里：找不到同时含 src/、web/ 与 pyproject.toml 的层")
    return root


# ── ① `instructions` 短指引 ────────────────────────────────────────────────


def test_instructions是短指引且指名手册工具() -> None:
    """改坏它：指引长成手册 / 忘了写工具名 —— "连上即声明"那一步就白做。"""
    assert MANUAL_TOOL_NAME in SERVER_INSTRUCTIONS
    assert len(SERVER_INSTRUCTIONS) <= INSTRUCTIONS_MAX_CHARS, (
        f"instructions 长到 {len(SERVER_INSTRUCTIONS)} 字符，超了自设上限 "
        f"{INSTRUCTIONS_MAX_CHARS}：它是短指引，正文在 read_manual 里"
    )
    # 2026-07-28 的 `DiscoverResult.instructions` 逐字：*"should not duplicate information
    # already in tool descriptions"* ⇒ 句数封顶，别把工具说明抄第二遍。
    # P-308：第三句是技能告知面（目录＋文件格式＋权限表），不是工具说明的复述。
    assert SERVER_INSTRUCTIONS.count(". ") <= 2


async def test_legacy_initialize带instructions_短指引(tmp_path: Path) -> None:
    """legacy 那半边：走真协议的 `initialize` 也要收到同一句。"""
    _repo_root_or_skip()
    async with mcp_against_real_canvas(tmp_path) as session:
        initialized = session.initialize_result
    assert initialized is not None
    assert initialized.instructions == SERVER_INSTRUCTIONS


def test_modern_discover带instructions_短指引(tmp_path: Path) -> None:
    """modern 那半边：**真 stdio 子进程**发一行 `server/discover`，看回帧里有没有那一句。

    Why 起子进程而不复用内存流：这一条验的正是"**客户端连上时**拿得到"——运输层
    （stdio + 换行分帧 + stdout 只跑协议）也在射程里。内存流那条不覆盖运输层。
    """
    root = _repo_root_or_skip()
    completed = subprocess.run(
        [sys.executable, "-m", "mcp_server"],
        input=json.dumps(_DISCOVER_REQUEST) + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=root,
        timeout=60,
    )
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    assert lines, f"stdio 上没有回帧；stderr={completed.stderr[-800:]}"
    result = json.loads(lines[0])["result"]
    assert result["instructions"] == SERVER_INSTRUCTIONS
    # 顺手钉住 modern 的必做面：版本表与 serverInfo（2026-07-28 起 `server/discover` 是 MUST）
    assert result["supportedVersions"] == ["2026-07-28"]
    assert result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "stardust-canvas"


# ── ② 目录表 ──────────────────────────────────────────────────────────────


async def test_read_manual不带参回目录表且每条都在盘上(tmp_path: Path) -> None:
    """**目录表不许撒谎**：表里 `available` 为真的每一条，第二次调用必须真能读到。

    改坏它：目录表写了一个仓里没有的路径 —— agent 照表去取、撞空。
    """
    _repo_root_or_skip()
    payload = await _call_manual(tmp_path, {})
    entries = payload["manual"]
    assert [entry["path"] for entry in entries] == [root.path for root in MANUAL_ROOTS]
    for entry in entries:
        assert entry["available"] is True, entry["path"]
        assert entry["title"] and entry["summary"]
        # 顺着表去取：每一条都要真读到（文件回 text、目录回 entries）
        followed = await _call_manual(tmp_path, {"path": entry["path"]})
        assert followed["path"] == entry["path"]
        assert followed["kind"] in {"file", "directory"}


# ── ③ 读一条 ──────────────────────────────────────────────────────────────


async def test_read_manual读文件逐字等于盘上那份(tmp_path: Path) -> None:
    """读到的必须是**原样全文**（README 逐字），不是摘要、不是截断。"""
    root = _repo_root_or_skip()
    target = "README.md"
    payload = await _call_manual(tmp_path, {"path": target})
    assert payload["kind"] == "file"
    raw = (root / target).read_bytes()
    on_disk = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    assert payload["text"] == on_disk
    assert payload["bytes"] == len(raw)
    assert "Stardust Canvas" in payload["text"]


async def test_read_manual读目录回清单且认得出货单(tmp_path: Path) -> None:
    """目录要能列（`comfyui-workflows/` 的货单靠这一支往下走）。"""
    _repo_root_or_skip()
    payload = await _call_manual(tmp_path, {"path": "comfyui-workflows"})
    assert payload["kind"] == "directory"
    names = [entry["name"] for entry in payload["entries"]]
    assert "h3_t2v.json" in names
    assert "h3_t2v.manifest.json" in names
    assert all(entry["kind"] in {"file", "directory"} for entry in payload["entries"])


async def test_私有材料不在目录表且稳定不可用(tmp_path: Path) -> None:
    """开源版只暴露 README 与工作流；私有研究/工程材料请求统一回稳定拒绝。"""
    _repo_root_or_skip()
    payload = await _call_manual(tmp_path, {})
    assert [entry["path"] for entry in payload["manual"]] == [
        "README.md",
        "comfyui-workflows",
    ]
    for private_path in (
        "private-notes/sample-notes/agent-profiles/agents/README.md",
        "private-notes/coordinate-prefixes.md",
        "CLAUDE.md",
    ):
        target, problem = resolve_manual_path(private_path)
        assert target is None
        assert problem and "outside the manual" in problem
        assert "原文" not in problem and "原" "版" not in problem


@pytest.mark.parametrize(
    "requested",
    (
        "private-notes/sample-notes/source-docs/agent-profiles",
        "private-notes/sample-notes/source-docs/agent-profiles/agents/README.md",
        "private-notes/original-coordinate-cases.md",
    ),
)
def test_真实敏感路径不能用真名直接读(
    requested: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """公开路径映射后，agent 也不能绕过显示名直接拿盘上真实名字访问。"""
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(manual_module, "find_repo_root", lambda: root)
    target, problem = resolve_manual_path(requested)
    assert target is None
    assert problem and "outside the manual" in problem
    assert "原文" not in problem and "原" "版" not in problem


def test_仓库根按结构识别_不依赖目录名(tmp_path: Path) -> None:
    """仓库目录改名后仍能定位：判据是 src/＋web/＋pyproject.toml，不是目录名。"""
    root = tmp_path / "renamed-repo"
    (root / "src").mkdir(parents=True)
    (root / "web").mkdir()
    (root / "pyproject.toml").write_text("name='stardust-canvas'\n", encoding="utf-8")
    start = root / "src" / "mcp_server" / "manual.py"
    start.parent.mkdir(parents=True)
    start.write_text("", encoding="utf-8")
    assert find_repo_root(start) == root


def test_显示路径映射与中性标题_不依赖仓库标记(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """临时仓库里验证公开显示路径映射；标题/摘要不得夹带内部叫法。"""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "README.md").write_text("public readme", encoding="utf-8")
    (root / "comfyui-workflows").mkdir(parents=True)
    (root / "comfyui-workflows" / "h3_t2v.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(manual_module, "find_repo_root", lambda: root)

    entries = manual_index()
    assert [entry["path"] for entry in entries] == [root.path for root in MANUAL_ROOTS]
    assert all(entry["available"] for entry in entries)
    for entry in entries:
        for text in (entry["title"], entry["summary"]):
            assert not any(
                word in text for word in ("原" "版", "逐字副本", "单一事实来源", "原文")
            ), text

    display = "README.md"
    target, problem = resolve_manual_path(display)
    assert problem is None and target is not None
    assert target.read_text(encoding="utf-8") == "public readme"
    payload, problem = read_manual_entry(display)
    assert problem is None and payload is not None
    assert payload["path"] == display
    assert payload["text"] == "public readme"

    private = "private-notes/sample-notes/source-docs/agent-profiles/agents/README.md"
    target, problem = resolve_manual_path(private)
    assert target is None
    assert problem and "outside the manual" in problem
    assert "原文" not in problem

    target, problem = resolve_manual_path("README.md\x00")
    assert target is None and problem, "null 字节必须是干净拒绝，不是意外异常"

    messy = "./README.md"
    payload, problem = read_manual_entry(messy)
    assert problem is None and payload is not None
    assert payload["path"] == display, "回体 path 必须是规范化后的显示路径"


def test_读取失败的错误文案只含显示路径(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OSError 原串可能带真实盘路径，不能拼进 agent 可见错误。"""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "README.md").write_text("readme", encoding="utf-8")
    (root / "comfyui-workflows").mkdir(parents=True)
    monkeypatch.setattr(manual_module, "find_repo_root", lambda: root)

    leaky = OSError(r"E:\secret\原文\agent-profiles\README.md")
    monkeypatch.setattr(Path, "iterdir", lambda _self: (_ for _ in ()).throw(leaky))
    payload, problem = read_manual_entry("comfyui-workflows")
    assert payload is None and problem is not None
    assert "comfyui-workflows" in problem
    assert "E:\\" not in problem and "原文" not in problem

    monkeypatch.setattr(Path, "read_text", lambda _self, **_kwargs: (_ for _ in ()).throw(leaky))
    payload, problem = read_manual_entry("README.md")
    assert payload is None and problem is not None
    assert "README.md" in problem
    assert "E:\\" not in problem and "原文" not in problem


async def test_read_manual坏path回可读失败而不是炸会话(tmp_path: Path) -> None:
    """失败面照本包统一形状：`isError` 结果 ＋ `Error: ` 前缀，**会话不断**。"""
    _repo_root_or_skip()
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(MANUAL_TOOL_NAME, {"path": "../../../etc/passwd"})
    assert result.is_error is True
    assert result.content[0].text.startswith("Error: ")


# ── ④ 三道闸（外部输入必须校验） ──────────────────────────────────────────


@pytest.mark.parametrize(
    "requested",
    (
        pytest.param("../../../etc/passwd", id="相对逃逸"),
        pytest.param("docs/../../etc/passwd", id="中途折返"),
        pytest.param("stardust-canvas/../../../Windows/win.ini", id="多层逃逸"),
    ),
)
def test_越界的path一律拒(requested: str) -> None:
    """改坏它：手册工具变成**任意文件读**（agent 能拿它读走仓外任何东西）。"""
    _repo_root_or_skip()
    target, problem = resolve_manual_path(requested)
    assert target is None
    assert problem and "outside the manual" in problem


@pytest.mark.parametrize(
    "requested",
    (
        pytest.param("C:/Windows/win.ini", id="盘符绝对路径"),
        pytest.param("/etc/passwd", id="POSIX 绝对路径"),
        pytest.param("  ", id="全空白"),
    ),
)
def test_绝对路径与空串一律拒(requested: str) -> None:
    """同上第二条口子：绝对路径 / 空值不许进。"""
    _repo_root_or_skip()
    target, problem = resolve_manual_path(requested)
    assert target is None and problem


def test_仓内但不属手册的路径也拒() -> None:
    """**白名单而不是黑名单**：仓里别处的文件（内部文档目录）不在手册里就是不在。"""
    _repo_root_or_skip()
    target, problem = resolve_manual_path("private-notes/sample-product-notes.md")
    assert target is None
    assert problem and "outside the manual" in problem


def test_目录也在白名单之内才放行() -> None:
    """反向：手册内的目录**要放行**（不放行的话目录清单那一支永远走不到）。"""
    _repo_root_or_skip()
    target, problem = resolve_manual_path("comfyui-workflows")
    assert problem is None and target is not None and target.is_dir()


def test_当前的手册都在上限之内() -> None:
    """上限是**判据**不是摆设：它必须大于手册里最大的那一份，否则大条目永远读不到。"""
    _repo_root_or_skip()
    payload, problem = read_manual_entry("README.md")
    assert problem is None and payload is not None
    assert MANUAL_MAX_FILE_BYTES > _LARGEST_MANUAL_FILE_BYTES


# ── ⑤ schema 与 36 件契约面的边界 ───────────────────────────────────────────────


def test_手册schema只用校验器认的关键字() -> None:
    """改坏它：schema 冒出校验器没实现的关键字 —— 规则只写在说明书上、服务端不执行。"""

    seen: set[str] = set()

    def _walk(node: object) -> None:
        # 走法照 `test_registry_and_validation.py::test_schema只用得到校验器认的关键字`
        # （⚠️ `properties` 里的**键是属性名不是关键字**，不排掉会把 `path` 本身报出来）。
        if isinstance(node, dict):
            seen.update(key for key in node if key != "properties")
            properties = node.get("properties")
            if isinstance(properties, dict):
                for value in properties.values():
                    _walk(value)
            items = node.get("items")
            if isinstance(items, dict):
                _walk(items)
        elif isinstance(node, list):
            for entry in node:
                _walk(entry)

    _walk(MANUAL_INPUT_SCHEMA)
    assert seen - SUPPORTED_KEYWORDS == set()
    assert MANUAL_INPUT_SCHEMA["type"] == "object"


def test_手册不混入36件契约表() -> None:
    """36 件描述表与 schema 表定义契约面；read_manual 是服务器新增件，不得混入，其描述由 manual.py 自持。"""
    from mcp_server import schemas
    from mcp_server.descriptions import DESCRIPTIONS

    assert MANUAL_TOOL_NAME not in DESCRIPTIONS
    assert MANUAL_TOOL_NAME not in schemas.INPUT_SCHEMAS


# ── 共用：走真协议调一次 `read_manual` ────────────────────────────────────


async def _call_manual(tmp_path: Path, arguments: dict[str, object]) -> dict[str, object]:
    """走真协议帧调一次 `read_manual`，回 `structuredContent`。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(MANUAL_TOOL_NAME, arguments)
    assert result.is_error is not True, result.content
    assert isinstance(result.structured_content, dict)
    return result.structured_content


__all__: list[str] = []
