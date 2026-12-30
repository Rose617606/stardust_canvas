"""P-357 随包技能：三件原创技能的实物契约（红先行）。

## 本文件钉住什么

1. **实物齐全**：`bundled-skills/<name>/SKILL.md` ＋ `meta.yaml`，目录名＝frontmatter 的
   `name`；正文非空且含「何时用／前置检查／步骤／失败处理／边界」五段。
2. **走现有解析器**：`parse_frontmatter` ＋ `parse_meta_yaml` 能读出中文显示名、摘要、
   版本、中文标签；`Skills.scan_all_skills()` 能列出三件（不需要起服务）。
   ★ `trigger-words` **只**在 `SKILL.md` frontmatter 里被解析（`_FRONTMATTER_LIST_MAP`），
   `META_YAML_FIELD_MAP` 不收这个键——所以权威值写在 frontmatter，meta.yaml 不重复。
3. **原创边界**：正文不得出现第三方技能文本标识（OpenMontage／AGPL／hyperframes），
   且必须写清「原创」来源。
4. **工具名不是编的**：每件正文点名的 MCP 工具必须同时出现在**真实注册表**里
   （`register_all_tools` 挂到 `ToolRegistry`，不启服务、不起 Electron）。
5. **随包接线**：`build_desktop.ps1` 有 ④b 技能拷贝步骤；`desktop/backend.js` 在打包态
   用户未设 `STARDUST_SKILLS_DIR` 时默认注入 `<resources>/skills`，用户已设不覆盖，
   `EXTRA_SKILLS_DIRS` 继续透传；`main.js` 把打包技能目录真的传进去（防死端接线）。

## 红证

未写三件技能与接线时，本文件应当整片红：目录不存在、打包脚本无 `bundled-skills`、
`buildBackendEnv` 不认 `packagedSkillsDir`。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from canvas.skills_service import Skills, parse_frontmatter, parse_meta_yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BUNDLED_SKILLS_DIR = PROJECT_ROOT / "bundled-skills"
BUILD_SCRIPT = PROJECT_ROOT / "packaging" / "build_desktop.ps1"
BACKEND_JS = PROJECT_ROOT / "desktop" / "backend.js"
MAIN_JS = PROJECT_ROOT / "desktop" / "main.js"

SKILL_NAMES = ("video-ffmpeg", "comfyui-local", "subtitle-timing")
REQUIRED_META_FIELDS = ("displayNameZh", "summaryZh", "tagCn", "version")
REQUIRED_BODY_SECTIONS = ("何时用", "前置检查", "步骤", "失败处理", "边界")
MIN_BODY_CHARS = 600

#: 第三方技能文本标识。命中任何一枚即判定「抄了别人的技能文本」。
FORBIDDEN_THIRD_PARTY_MARKERS = ("openmontage", "agpl", "hyperframes")

#: 每件技能正文必须点名的 MCP 工具；测试还会核对它们真的在注册表里。
REQUIRED_TOOLS_BY_SKILL: dict[str, tuple[str, ...]] = {
    "video-ffmpeg": ("ffmpeg", "media_edit", "merge_videos", "asset_import"),
    "comfyui-local": (
        "run_comfyui_workflow",
        "workflow_preflight",
        "get_comfyui_run_status",
        "list_comfyui_workflow",
    ),
    "subtitle-timing": (
        "media_transcribe",
        "subtitle_format",
        "canvas_write_node",
        "ffmpeg",
    ),
}

BASE_BACKEND_OPTIONS: dict[str, str] = {
    "webDistDir": "C:/web",
    "logDir": "C:/logs",
    "projectsDir": "C:/projects",
    "dataDir": "C:/data",
    "nonce": "test-nonce",
    "userProfile": "C:/Users/test",
}

NODE_BACKEND_ENV_PROBE = """
const backend = require(process.argv[1]);
const payload = JSON.parse(process.argv[2]);
const env = backend.buildBackendEnv(payload.options, payload.baseEnv);
process.stdout.write(JSON.stringify(env));
"""


def _skill_dir(name: str) -> Path:
    return BUNDLED_SKILLS_DIR / name


def _read_skill_md(name: str) -> str:
    return (_skill_dir(name) / "SKILL.md").read_text(encoding="utf-8")


def _read_meta_yaml(name: str) -> str:
    return (_skill_dir(name) / "meta.yaml").read_text(encoding="utf-8")


def _body_after_frontmatter(content: str) -> str:
    match = re.match(r"^---\s*\n[\s\S]*?\n---\s*\n([\s\S]*)\Z", content)
    assert match is not None, "SKILL.md 必须以 `---` frontmatter 开头并在其后有正文"
    return match.group(1)


# ════════════════════════════════════════════════════════════════════
# 1. 三件技能的实物
# ════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_随包技能目录有两件必备文件(name: str) -> None:
    skill_dir = _skill_dir(name)
    assert skill_dir.is_dir(), f"缺少随包技能目录：{skill_dir}"
    assert (skill_dir / "SKILL.md").is_file(), f"缺少 {name}/SKILL.md"
    assert (skill_dir / "meta.yaml").is_file(), f"缺少 {name}/meta.yaml"


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_SKILL_MD_frontmatter与五段正文(name: str) -> None:
    content = _read_skill_md(name)
    assert content.startswith("---"), "SKILL.md 必须以 `---` frontmatter 开头"

    frontmatter = parse_frontmatter(content)
    assert frontmatter.get("name") == name, (
        f"frontmatter 的 name 必须与目录名一致：期望 {name!r}，"
        f"实际 {frontmatter.get('name')!r}"
    )

    body = _body_after_frontmatter(content)
    assert body.strip(), f"{name} 的正文为空"
    assert len(body.strip()) >= MIN_BODY_CHARS, (
        f"{name} 正文只有 {len(body.strip())} 字，低于 {MIN_BODY_CHARS} 字下限"
    )
    for section in REQUIRED_BODY_SECTIONS:
        assert re.search(rf"^##.*{re.escape(section)}", body, re.MULTILINE), (
            f"{name} 缺少二级标题「{section}」"
        )


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_meta_yaml走现有解析器且中文元数据非空(name: str) -> None:
    meta = parse_meta_yaml(_read_meta_yaml(name))
    for key in REQUIRED_META_FIELDS:
        assert meta.get(key), f"{name}/meta.yaml 的 {key} 解析为空"
    assert meta["version"] == "0.1.0"
    assert meta.get("authorCn") == "Stardust Canvas"
    assert meta.get("marketSource") == "original"
    assert meta.get("descCn"), f"{name}/meta.yaml 的 descCn 解析为空"

    # trigger-words 不在 META_YAML_FIELD_MAP，必须写在 frontmatter 才被解析。
    frontmatter = parse_frontmatter(_read_skill_md(name))
    assert frontmatter.get("triggerWords"), f"{name} 的 trigger-words 解析为空"


def test_技能扫描能列出三件且元数据贯通(tmp_path: Path) -> None:
    service = Skills(
        skills_dirs=[str(BUNDLED_SKILLS_DIR)],
        permissions_file=str(tmp_path / "skill-permissions.json"),
        base_config_path=str(tmp_path / "base.json"),
    )
    rows = service.scan_all_skills()
    assert {row["name"] for row in rows} == set(SKILL_NAMES)
    for row in rows:
        meta = row["meta"]
        assert meta.get("displayNameZh"), f"{row['name']} 扫描后无中文显示名"
        assert meta.get("summaryZh"), f"{row['name']} 扫描后无中文摘要"
        assert meta.get("tagCn"), f"{row['name']} 扫描后无中文标签"
        assert meta.get("triggerWords"), f"{row['name']} 扫描后无触发词"


# ════════════════════════════════════════════════════════════════════
# 2. 原创边界与工具名
# ════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_正文无第三方标识且有原创来源说明(name: str) -> None:
    content = _read_skill_md(name)
    lowered = content.lower()
    for marker in FORBIDDEN_THIRD_PARTY_MARKERS:
        assert marker not in lowered, f"{name} 正文出现第三方技能文本标识：{marker}"
    assert "原创" in content, f"{name} 正文没有「原创」来源说明"
    assert "Stardust Canvas" in content, f"{name} 正文没有写明原创作者 Stardust Canvas"


def _registered_tool_names() -> set[str]:
    """真实注册表里的工具名（不启服务、不起 Electron）。"""
    from mcp_server.registry import ToolRegistry
    from mcp_server.tools import register_all_tools

    registry = ToolRegistry()
    register_all_tools(registry, None, None)
    return set(registry.names())


def test_正文点名的MCP工具都真实存在() -> None:
    actual_tools = _registered_tool_names()
    for name, required_tools in REQUIRED_TOOLS_BY_SKILL.items():
        content = _read_skill_md(name)
        for tool in required_tools:
            assert tool in content, f"{name} 正文没有点名 MCP 工具 {tool}"
            assert tool in actual_tools, f"{name} 点名的 {tool} 不在真实 MCP 注册表里"


# ════════════════════════════════════════════════════════════════════
# 3. 随包接线
# ════════════════════════════════════════════════════════════════════


def test_打包脚本含随包技能拷贝步骤() -> None:
    script = BUILD_SCRIPT.read_text(encoding="utf-8")
    assert '$BundledSkillsSourceDirName = "bundled-skills"' in script
    assert '$BundledSkillsResourceDirName = "skills"' in script
    assert 'Write-Step "④b 随包技能' in script
    assert "Copy-DirectoryContents $BundledSkillsSource $BundledSkillsTarget" in script
    assert "Assert-PathExists $BundledSkillsTarget" in script


def _run_build_backend_env(
    options: dict[str, str], base_env: dict[str, str]
) -> dict[str, str]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，无法执行 desktop/backend.js 的纯函数契约")
    completed = subprocess.run(
        [
            node,
            "-e",
            NODE_BACKEND_ENV_PROBE,
            str(BACKEND_JS),
            json.dumps({"options": options, "baseEnv": base_env}, ensure_ascii=False),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert completed.returncode == 0, (
        f"node 执行 buildBackendEnv 失败：\nstdout={completed.stdout}\n"
        f"stderr={completed.stderr}"
    )
    return json.loads(completed.stdout)


def test_打包态默认注入STARDUST_SKILLS_DIR(tmp_path: Path) -> None:
    packaged_skills = str(tmp_path / "resources" / "skills")
    env = _run_build_backend_env(
        {**BASE_BACKEND_OPTIONS, "packagedSkillsDir": packaged_skills}, {}
    )
    assert env.get("STARDUST_SKILLS_DIR") == packaged_skills


def test_用户显式STARDUST_SKILLS_DIR不被覆盖(tmp_path: Path) -> None:
    packaged_skills = str(tmp_path / "resources" / "skills")
    user_skills = str(tmp_path / "user-skills")
    env = _run_build_backend_env(
        {**BASE_BACKEND_OPTIONS, "packagedSkillsDir": packaged_skills},
        {"STARDUST_SKILLS_DIR": user_skills},
    )
    assert env.get("STARDUST_SKILLS_DIR") == user_skills


def test_开发态不注入STARDUST_SKILLS_DIR() -> None:
    env = _run_build_backend_env(
        {**BASE_BACKEND_OPTIONS, "packagedSkillsDir": None}, {}
    )
    assert "STARDUST_SKILLS_DIR" not in env


def test_EXTRA_SKILLS_DIRS继续透传(tmp_path: Path) -> None:
    packaged_skills = str(tmp_path / "resources" / "skills")
    extra_skills = str(tmp_path / "extra-skills")
    env = _run_build_backend_env(
        {**BASE_BACKEND_OPTIONS, "packagedSkillsDir": packaged_skills},
        {"EXTRA_SKILLS_DIRS": extra_skills},
    )
    assert env.get("EXTRA_SKILLS_DIRS") == extra_skills


def test_main_js把随包技能目录传给buildBackendEnv() -> None:
    main = MAIN_JS.read_text(encoding="utf-8")
    assert "PACKAGED_SKILLS_DIR_NAME" in main
    assert re.search(r"packagedSkillsDir:\s*isPackaged", main), (
        "main.js 必须在打包态把 <resources>/skills 传给 buildBackendEnv"
    )
