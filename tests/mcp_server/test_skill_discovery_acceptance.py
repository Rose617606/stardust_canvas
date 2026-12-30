r"""P-308 验收：任意合规 MCP agent（非 opencode）连上后能列出/取到技能。

## 这一份守什么

| 用例 | 改坏它会发生什么 |
|---|---|
| `assistant.json` 的 prompt 用 `skill` 工具加载技能 | 本仓随包的 agent 又去读 `SKILL.md`（`read` 已关）⇒ 技能永远加载不了 |
| `server/discover` 的 `instructions` 写明三目录＋`SKILL.md`＋权限口径 | 其他 agent 拿不到告知面，或按旧「default deny / next skill load」做 ⇒ 技能加载不了/开关不生效 |
| 按 `instructions` 去盘上列/读 | 写了路径但目录/文件格式对不上 ⇒ agent 照做也取不到 |
| 两处告知面按消费者分工 | opencode 侧退回文件发现法（读不到）或通用侧被改成工具名（不存在） |

## 口径（P-308；P-357）

**不做 MCP 工具，也不做 per-agent 注册**。两个消费者分工不同：

- **opencode 产品 agent**（`opencode/assistant.json` 的 `agent.media-agent.prompt`）：
  运行时自带的 `skill` 工具负责加载（P-357 开了 `tools.skill`，`skills.paths` 由桌面壳
  注入）。prompt 只教**用工具**，不再教读目录/`SKILL.md`——`read` 工具是关的。
- **其他任意 MCP agent**（`server/discover` 的 `instructions`，2026-07-28
  `DiscoverResult.instructions`：*"This can be used by clients to improve an LLM's
  understanding ... e.g., by including it in a system prompt"*）：没有 `skill` 工具，
  继续按目录路径自行发现/读取。

## 为什么这里不重跑运输层

`instructions` 的**两代送达**（legacy `initialize` / modern 真 stdio `server/discover`）
已由 `test_manual_tool.py` 的两条用例钉住。本文件的第三条用例只验**"拿到那段话之后，
按它写的目录与文件格式真能列/读"**——这是"能被多个主流 agent 消费"的可执行判据。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from mcp_server.manual import SERVER_INSTRUCTIONS, find_repo_root

#: **通用 MCP agent** 告知面必须出现的硬词（P-308）。opencode 侧不再要求同词：
#: 它走 `skill` 工具，文件发现法在那边是死路（`read` 工具已关）。
SKILL_NOTICE_TOKENS = (
    "~/StardustCanvas/skills",
    "STARDUST_SKILLS_DIR",
    "EXTRA_SKILLS_DIRS",
    "SKILL.md",
    "skill-permissions.json",
)

#: 一条最小技能（目录名 + SKILL.md frontmatter；照 `skills_service` 的遍历口径）。
_SKILL_MD = (
    "---\n"
    "name: paper-collage\n"
    "summary-cn: 纸片拼贴讲解\n"
    "display-name-zh: 纸片拼贴\n"
    "---\n"
    "\n"
    "# 纸片拼贴\n"
    "把素材切成纸片再拼贴。\n"
)


def _repo_root() -> Path:
    root = find_repo_root()
    if root is None:  # pragma: no cover - only outside a checkout
        pytest.skip("不在仓库 checkout 里：找不到同时含 src/、web/ 与 pyproject.toml 的层")
    return root


def _assistant_config() -> dict[str, object]:
    path = _repo_root() / "opencode" / "assistant.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _assistant_prompt() -> str:
    config = _assistant_config()
    agent = config.get("agent")
    media_agent = agent.get("media-agent") if isinstance(agent, dict) else None
    prompt = media_agent.get("prompt") if isinstance(media_agent, dict) else None
    assert isinstance(prompt, str) and prompt.strip(), "assistant.json 缺 media-agent.prompt"
    return prompt


# ── ① 本仓 agent 的告知面 ────────────────────────────────────────────────


def test_assistant_prompt用skill工具加载技能() -> None:
    """P-357 新口径：opencode 侧只教**用工具**，不教读文件/目录。

    Why 这么严：`tools` 里 `read` 已关，教模型「读 SKILL.md」等于教一条走不通的路
    ——旧 prompt 就是这么写的，技能因此加载不了。
    """
    prompt = _assistant_prompt()
    assert "`skill` 工具" in prompt, "必须明确写出用 `skill` 工具加载技能"
    assert "技能是说明文件" in prompt, "保留「技能是说明文件、不是可执行程序」的定性"
    assert "没有这个技能" in prompt, "工具找不到时必须直说"
    # 文件发现法在 opencode 侧已死：目录名、权限表、SKILL.md 一个都不许再教。
    assert "SKILL.md" not in prompt
    assert "frontmatter" not in prompt
    for token in SKILL_NOTICE_TOKENS:
        assert token not in prompt, f"opencode 侧不该再出现文件发现法硬词：{token}"


def test_assistant_config保留P226关键键() -> None:
    """改 prompt 不许把随箱脑的配置弄坏（desktop fail-closed 依赖这三格）。"""
    config = _assistant_config()
    assert config["default_agent"] == "media-agent"
    agent = config["agent"]
    assert isinstance(agent, dict)
    media_agent = agent["media-agent"]
    assert isinstance(media_agent, dict)
    # P-357 有意边界变更：唯一重开的是 skill（技能加载通道）；键序承重。
    assert media_agent["tools"] == {"*": False, "skill": True}
    assert list(media_agent["tools"]) == ["*", "skill"]
    for disabled in ("build", "plan", "explore", "general"):
        assert agent[disabled] == {"disable": True}


# ── ② 其他 MCP agent 的告知面 ────────────────────────────────────────────


def test_server_instructions写明同一套技能告知面() -> None:
    """P-308 告知面：五个硬词齐全 ＋ **权限口径是 default allow、开关要重启应用生效**。

    ★ 修正说明依据（用户拍板「都写了 allow（默认给），想关也很快」）：
    `canvas/skills_service.read_base_permissions` 在 base 缺失/空时回
    `{"*": "allow"}`；opencode 1.18.18 的 `Skill.state`/`Config.state` 是实例级缓存，
    `skills.paths` 只在实例初始化时读 ⇒ 开关要重启应用（Agent 随应用重启）才生效。
    旧文案 `default deny` / `next skill load` 与新实现相反，必须不出现。
    """
    for token in SKILL_NOTICE_TOKENS:
        assert token in SERVER_INSTRUCTIONS, f"instructions 缺 {token}"
    assert "默认允许" in SERVER_INSTRUCTIONS
    assert "重启应用" in SERVER_INSTRUCTIONS
    assert "重启 agent" in SERVER_INSTRUCTIONS
    assert "default deny" not in SERVER_INSTRUCTIONS
    assert "next skill load" not in SERVER_INSTRUCTIONS


def test_两处告知面按消费者分工() -> None:
    """P-357 取代「两处同词」：opencode 有 `skill` 工具、通用 MCP agent 只有文件。

    漂移的判据变成**分工**：通用侧五个硬词齐全；opencode 侧一个都不出现，
    且必须出现工具用法——任一侧被改成另一侧的形状都会红。
    """
    prompt = _assistant_prompt()
    for token in SKILL_NOTICE_TOKENS:
        assert token in SERVER_INSTRUCTIONS, f"通用 MCP instructions 缺 {token}"
        assert token not in prompt, f"opencode prompt 不该再教文件发现法：{token}"
    assert "`skill` 工具" in prompt
    assert "SKILL.md" in SERVER_INSTRUCTIONS


# ── ③ 验收：按 instructions 真能列出并读取 ───────────────────────────────


def test_非opencode_MCP_agent能按instructions列出并读取技能(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """扮演一个**非 opencode** 的 MCP agent：拿 `instructions`，按它写的发现法读盘。

    发现法取自 `instructions`：
    - 根目录之一由 `STARDUST_SKILLS_DIR` 指定；
    - 每个技能＝根目录下的一个子目录，入口文件固定 `SKILL.md`。
    """
    skills_root = tmp_path / "skills"
    skill_dir = skills_root / "paper-collage"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(_SKILL_MD, encoding="utf-8")

    assert "STARDUST_SKILLS_DIR" in SERVER_INSTRUCTIONS
    assert "SKILL.md" in SERVER_INSTRUCTIONS

    # agent 用它自己的进程环境解析 instructions 里的出处名（这里是测试替身的环境）。
    monkeypatch.setenv("STARDUST_SKILLS_DIR", str(skills_root))
    roots = [Path(os.environ["STARDUST_SKILLS_DIR"])]
    skills = [
        candidate
        for root in roots
        if root.is_dir()
        for candidate in root.iterdir()
        if candidate.is_dir() and (candidate / "SKILL.md").is_file()
    ]
    assert [path.name for path in skills] == ["paper-collage"]

    content = skills[0].joinpath("SKILL.md").read_text(encoding="utf-8")
    assert "name: paper-collage" in content
    assert "纸片拼贴" in content
