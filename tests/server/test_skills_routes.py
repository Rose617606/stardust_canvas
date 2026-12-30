"""技能包路由（`src/server/routers/skills.py`）——八条核心路由 ＋ `/api/skills/paths`。

## 契约的钉法

错误句子与响应形状**写死在本文件里**，不从被测模块 import——句子是契约，import 就钉不住了。
路由表以 `src/server/routers/skills.py` 的 `router` 为准（`test_八条路由全在` 逐条核对）。

## 两条降级契约

1. **`upload-check` 降级**：只做本地校验（名字校验 ⇒ `{ok:true}`），**云上传半边不做**。
2. **`runtime` 降级**：恒走 `Skills.list_runtime_skills()`（＝本地扫描，
   与 `list_skills()` 同一份清单），运行时取件半边（等 URL / LKG / 重试 / WS 刷新）不做。

## 错误体的口径

本仓错误体是 `{code, message}`；`message` 是本文件钉住的句子，`code` 是
`src/server/routers/skills.py` 的 `SKILL_*_CODE` 常量。

## 夹具管什么、不管什么

`client` fixture **自己 `include_router`**（接线归 `app.py`，本件不碰），
所以它管的是**路由体**：八条核心路由的状态码、出网形状、错误格。
`HOME`／`USERPROFILE` 指到 `tmp_path`，三处技能目录与权限文件全部落进 tmp。
⚠️ 它管不了 `app.py` 的接线——接线落地后按
`test_app_router_wiring_audio_peaks.py` 的样式单独钉一条。
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas import skills_service
from server.routers import skills
from tests.server.router_wiring_support import _iter_registered_routes

# ── 契约句子（写死在本文件）──────────────────────────────

INVALID_NAME_MESSAGE = "技能名称无效"  # 名字格式不合法
PATH_REQUIRED_MESSAGE = "缺少 path 查询参数"  # 缺 path 参数
SKILL_NOT_FOUND_TEMPLATE = '技能 "{name}" 不存在'  # 技能目录找不到
FILE_NOT_FOUND_TEMPLATE = '文件 "{path}" 不存在'  # 文件找不到
PATH_TRAVERSAL_MESSAGE = "Path traversal is not allowed"  # 越出技能目录

GUIDE_PROMPT_ZH = "请给我讲讲这个技能怎么用最合适。"  # guidePrompt 中文默认
GUIDE_PROMPT_EN = "Show me the best way to use this skill with a few examples."  # guidePrompt 英文默认
DEFAULT_VERSION = "0.1.0"  # 版本默认值
MAX_FILE_SIZE = 500 * 1024  # 单文件 500 KB 上限

# `GET /api/skills` 单条的**键序**（`Skills.list_skills` 组装 `row` 的次序）。
LIST_KEYS_REQUIRED = (
    "name",
    "summary",
    "summaryZh",
    "description",
    "enabled",
    "source",
    "tools",
    "tags",
    "tagsCn",
    "creator",
    "triggerWords",
    "guidePrompt",
    "guidePromptEn",
    "displayNameZh",
    "tagEn",
    "tagCn",
    "completeTagsEn",
    "completeTagsCn",
    "descEn",
    "descCn",
    "version",
    "updatedAt",
)
# 这十个是 `?? entry.meta.x` 那种**可能取不到**的键：`JSON.stringify` **丢掉
# undefined** ⇒ 键不出现（不是 `null`，也不是空串）。
LIST_KEYS_OPTIONAL = (
    "coverObjectKey",
    "showcaseObjectKey",
    "marketSource",
    "coverUrl",
    "coverUrlEn",
    "authorEn",
    "authorCn",
    "showcase",
    "structuredInfo",
    "contentLocale",
)


# ── 夹具 ────────────────────────────────────────────────────────────────


class _Tree:
    """三处目录的 tmp 版：用户件 / 安装位 / 额外（云盘）。"""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.user_dir = Path(skills_service.user_skills_dir())
        self.installed_dir = Path(skills_service.installed_skills_dir())
        self.extra_dir = home / "cloud-drive" / "技能包"
        self.permissions_file = Path(skills_service.user_permissions_file())

    def put(
        self,
        base: Path,
        dir_name: str,
        *,
        frontmatter: str = "",
        meta_yaml: str | None = None,
        extra_files: dict[str, bytes] | None = None,
    ) -> Path:
        skill_dir = base / dir_name
        skill_dir.mkdir(parents=True, exist_ok=True)
        body = (
            f"---\n{frontmatter}\n---\n\n# {dir_name}\n"
            if frontmatter
            else "# no frontmatter\n"
        )
        # ★ 一律 `write_bytes`（LF）：`write_text` 在 Windows 上写 CRLF，
        # 会让"文件内容"那几条用例测到另一种输入。
        (skill_dir / "SKILL.md").write_bytes(body.encode("utf-8"))
        if meta_yaml is not None:
            (skill_dir / "meta.yaml").write_bytes(meta_yaml.encode("utf-8"))
        for name, payload in (extra_files or {}).items():
            target = skill_dir / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
        return skill_dir

    def put_extra(self, dir_name: str, **kwargs: Any) -> Path:
        return self.put(self.extra_dir, dir_name, **kwargs)

    def write_permissions(self, overrides: dict[str, str]) -> None:
        self.permissions_file.parent.mkdir(parents=True, exist_ok=True)
        self.permissions_file.write_text(json.dumps(overrides), encoding="utf-8")

    def read_permissions(self) -> dict[str, str]:
        return json.loads(self.permissions_file.read_text(encoding="utf-8"))


class _Recorder:
    """记录型总线——接收 `emit` 的载荷并留在表里。

    Why 自己带一个而不是拿 `NullEventBus`：那条默认实现**有意把载荷丢掉**，
    而这一族用例要钉的正是**载荷本身**（形状＋键序＋条件展开）。
    """

    def __init__(self, sink: list[dict[str, Any]]) -> None:
        self.sink = sink

    def emit(self, event: str, payload: Any) -> None:
        assert event == "skills:reload"  # 事件名固定
        self.sink.append(payload)


@pytest.fixture()
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Tree:
    """把「家目录」指到 tmp，并把下面这几条 env 清干净（每个用例从零开始）。"""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for name in (
        "NODE_ENV",
        "STARDUST_SKILLS_DIR",
        "EXTRA_SKILLS_DIRS",
        "STARDUST_SKILL_PERMISSIONS_FILE",
        "OPENCODE_CONFIG_DIR",
        # P-357 阶段 1b：派生根跟随 `STARDUST_DATA_DIR`；机器上真设过它会让用例写到 tmp 外。
        "STARDUST_DATA_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
    built = _Tree(tmp_path)
    monkeypatch.setenv("EXTRA_SKILLS_DIRS", str(built.extra_dir))
    skills_service.reset_service_for_tests()
    yield built
    skills_service.reset_service_for_tests()


@pytest.fixture()
def client(tree: _Tree) -> TestClient:
    """自挂路由的最小 app——本件不碰 `app.py`（接线后置）。"""
    app = FastAPI()
    app.include_router(skills.router)
    return TestClient(app)


@pytest.fixture()
def emitted() -> list[dict[str, Any]]:
    """装一枚记录型总线，产出「收到过哪些载荷」这张表（用例结束后复位成默认）。"""
    sink: list[dict[str, Any]] = []
    skills.set_event_bus(_Recorder(sink))
    yield sink
    skills.set_event_bus(None)


# ════════════════════════════════════════════════════════════════════
# F-1：GET /api/skills
# ════════════════════════════════════════════════════════════════════


def test_list_回裸数组_键序逐格(client: TestClient, tree: _Tree) -> None:
    """★ 体是**裸数组**（路由直通 `Skills.list_skills`，没有包壳）。

    单条的键序照 `list_skills` 组装 `row` 的次序；可选键**不出现**。
    """
    tree.put_extra("s", frontmatter="name: s\n")
    response = client.get("/api/skills")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list) and len(body) == 1
    entry = body[0]
    assert list(entry.keys()) == list(LIST_KEYS_REQUIRED)
    for key in LIST_KEYS_OPTIONAL:
        assert key not in entry


def test_list_缺省值逐格(client: TestClient, tree: _Tree) -> None:
    """没有 frontmatter 时的逐键缺省值。"""
    tree.put_extra("bare")
    (entry,) = client.get("/api/skills").json()
    assert entry["name"] == "bare"  # meta.name ?? entryName
    assert entry["summary"] == ""
    assert entry["summaryZh"] == ""
    assert entry["description"] == ""
    # ★ P-308：base.json 缺失 ⇒ 默认 allow（不是「空表 ⇒ 关」）。依据见
    # `Skills.read_base_permissions`。
    assert entry["enabled"] is True
    assert entry["source"] == "installed"  # 额外目录也算 installed
    assert entry["tools"] == []
    assert entry["tags"] == []
    assert entry["tagsCn"] == []
    assert entry["creator"] == ""
    assert entry["triggerWords"] == []
    assert entry["guidePrompt"] == GUIDE_PROMPT_ZH
    assert entry["guidePromptEn"] == GUIDE_PROMPT_EN
    assert entry["displayNameZh"] == ""
    assert entry["tagEn"] == ""
    assert entry["tagCn"] == ""
    assert entry["completeTagsEn"] == []
    assert entry["completeTagsCn"] == []
    assert entry["descEn"] == ""
    assert entry["descCn"] == ""
    assert entry["version"] == DEFAULT_VERSION


def test_list_可选键_有值才出(client: TestClient, tree: _Tree) -> None:
    """有值的可选键**出现在原来的位置上**——它们夹在 `descCn` 与 `version` 之间，
    不是挪到末尾。"""
    tree.put_extra(
        "rich",
        frontmatter="name: rich\n",
        meta_yaml=(
            "cover-object-key: k/1\n"
            "showcase-object-key: k/2\n"
            "source: market\n"
            "cover: https://example.com/a/1.png\n"
            "cover-en: https://example.com/a/2.png\n"
            "author-en: Ann\n"
            "author-cn: 安\n"
            "content-locale: en\n"
        ),
    )
    (entry,) = client.get("/api/skills").json()
    middle = [
        key
        for key in LIST_KEYS_OPTIONAL
        if key not in {"showcase", "structuredInfo"}
    ]
    assert list(entry.keys()) == [
        *LIST_KEYS_REQUIRED[:20],
        *middle,
        "version",
        "updatedAt",
    ]
    assert entry["coverObjectKey"] == "k/1"
    assert entry["coverUrl"] == "https://example.com/a/1.png"
    assert entry["authorCn"] == "安"
    assert entry["contentLocale"] == "en-US"


def test_list_用户目录_source为user(client: TestClient, tree: _Tree) -> None:
    """`source` 的判据：目录等于 `user_skills_dir()` ⇒ `"user"`，否则 `"installed"`。"""
    tree.put(tree.user_dir, "u", frontmatter="name: u\n")
    (entry,) = client.get("/api/skills").json()
    assert (entry["name"], entry["source"]) == ("u", "user")


def test_list_首见胜_用户件压过云盘件(client: TestClient, tree: _Tree) -> None:
    """发现次序 `[user, installed, ...extras]`（`all_skills_dirs`）＋ 首见胜——
    同名时**用户件赢**，云盘那份整条不出现。"""
    tree.put(tree.user_dir, "dup", frontmatter="name: dup\nsummary-en: 家\n")
    tree.put_extra("dup", frontmatter="name: dup\nsummary-en: 云\n")
    rows = client.get("/api/skills").json()
    assert len(rows) == 1
    assert (rows[0]["summary"], rows[0]["source"]) == ("家", "user")


def test_list_云盘路径生效(client: TestClient, tree: _Tree) -> None:
    """★ `EXTRA_SKILLS_DIRS` 就是用户拍的「云盘/任意路径」的兑现点——它扫得到。"""
    tree.put_extra("from-cloud", frontmatter="name: from-cloud\n")
    assert [row["name"] for row in client.get("/api/skills").json()] == ["from-cloud"]


def test_list_无技能_空数组(client: TestClient) -> None:
    """一个技能都没有 ⇒ `[]`（不是 404、不是 `{skills:[]}`）。"""
    response = client.get("/api/skills")
    assert response.status_code == 200
    assert response.json() == []


def test_list_enabled_由权限表决定(client: TestClient, tree: _Tree) -> None:
    """`enabled` ＝ `is_skill_enabled(name, {**base, **user_overrides})`
    （`Skills.read_permissions` 的合并结果）。"""
    tree.put_extra("on", frontmatter="name: on\n")
    tree.put_extra("off", frontmatter="name: off\n")
    tree.write_permissions({"on": "allow", "off": "deny"})
    skills_service.reset_service_for_tests()
    rows = {row["name"]: row["enabled"] for row in client.get("/api/skills").json()}
    assert rows == {"on": True, "off": False}


def test_list_updatedAt_毫秒(client: TestClient, tree: _Tree) -> None:
    """`updatedAt` ＝ `SKILL.md` 的毫秒级 mtime（浮点，`stat().st_mtime_ns / 1_000_000`）。"""
    skill_dir = tree.put_extra("s", frontmatter="name: s\n")
    (entry,) = client.get("/api/skills").json()
    assert entry["updatedAt"] == pytest.approx(
        (skill_dir / "SKILL.md").stat().st_mtime_ns / 1_000_000
    )


def test_list_frontmatter与meta_yaml_合并(client: TestClient, tree: _Tree) -> None:
    """`{**fm_meta, **yaml_meta}`：meta.yaml 压过 frontmatter，没写的键留着。"""
    tree.put_extra(
        "s",
        frontmatter="name: s\nsummary-cn: front 的中文\ncreator: 老张\n",
        meta_yaml="summary-cn: meta 的中文\n",
    )
    (entry,) = client.get("/api/skills").json()
    assert entry["summaryZh"] == "meta 的中文"
    assert entry["creator"] == "老张"


# ════════════════════════════════════════════════════════════════════
# F-2：GET /api/skills/runtime —— 降级＝恒走本地（降级契约 2）
# ════════════════════════════════════════════════════════════════════


def test_runtime_恒走本地_与list逐字节同形(client: TestClient, tree: _Tree) -> None:
    """★ **降级契约**：`Skills.list_runtime_skills()` 就是 `list_skills()`——
    没有运行时可取，所以出网与第 1 条**字节级完全相同**。"""
    tree.put_extra("a", frontmatter="name: a\n")
    tree.put_extra("b", frontmatter="name: b\n", meta_yaml="version: 9.9.9\n")
    assert client.get("/api/skills/runtime").status_code == 200
    assert client.get("/api/skills/runtime").content == client.get("/api/skills").content


def test_runtime_路由经服务层的list_runtime_skills(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ **路由必须经服务层**：`/api/skills/runtime` 走
    `Skills.list_runtime_skills`，不直调 `list_skills`。

    Why 要有这一条：若路由直调 `list_skills`，`list_runtime_skills` 就成了
    **零调用、零用例的死码**——把它改成回 `[]` 都不会红。这一条把"降级写在服务层"
    钉住了：谁把路由改回直调，它会红。
    """
    service = skills_service.get_service()
    monkeypatch.setattr(service, "list_runtime_skills", lambda: [{"name": "sentinel"}])
    assert client.get("/api/skills/runtime").json() == [{"name": "sentinel"}]


# ════════════════════════════════════════════════════════════════════
# F-3：POST /api/skills/{name}/toggle
# ════════════════════════════════════════════════════════════════════


def _write_base_skill_permissions(
    tree: _Tree,
    monkeypatch: pytest.MonkeyPatch,
    skill: dict[str, str],
) -> None:
    """把一份显式 `base.json` 钉进 `OPENCODE_CONFIG_DIR`（`config_path()` 的同一条 env）。

    Why 要单独造：P-308 之后 base 缺失/空是**默认 allow**；要走到「base 不许 ⇒
    开启写 allow」那一支，必须有显式 base 表。造完必须重置服务单例（构造期读盘）。
    """
    config_dir = tree.home / "opencode-config"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "base.json").write_text(
        json.dumps(
            {"agent": {"media-agent": {"permission": {"skill": skill}}}}
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(config_dir))
    skills_service.reset_service_for_tests()


def test_toggle_开启_200_四键_落盘(
    client: TestClient, tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """开（base 显式不许）⇒ 写 `allow` ⇒ 回 `{ok, skill, userOverrides, restartRequired}`
    （前三个键序固定，`restartRequired` 在最后），并**落盘**。
    状态码是 200。

    ★ `restartRequired`：opencode 的 `Skill.state`/`Config.state` 是实例级缓存，
    `skills.paths` 只在实例初始化时读 ⇒ 回执必须明说 `restartRequired:true`，不许只回 `ok`。
    """
    _write_base_skill_permissions(tree, monkeypatch, {"*": "deny"})
    tree.put_extra("s", frontmatter="name: s\n")
    response = client.post("/api/skills/s/toggle", json={"enabled": True})
    assert response.status_code == 200
    body = response.json()
    assert list(body.keys()) == ["ok", "skill", "userOverrides", "restartRequired"]
    assert body["ok"] is True
    assert body["skill"]["name"] == "s"
    assert body["skill"]["enabled"] is True
    assert body["userOverrides"] == {"s": "allow"}
    assert body["restartRequired"] is True
    assert tree.read_permissions() == {"s": "allow"}


def test_toggle_默认allow下关闭再开启_写deny再清覆盖(
    client: TestClient, tree: _Tree
) -> None:
    """★ 开关主路径（默认 allow）：关 ⇒ 显式写 `deny`；开 ⇒ 清掉覆盖回落 allow。

    Why 关要写 `deny` 而不是删覆盖：默认 allow 下「删覆盖」等于重新打开。
    """
    tree.put_extra("s", frontmatter="name: s\n")
    assert client.get("/api/skills").json()[0]["enabled"] is True  # 默认给

    closed = client.post("/api/skills/s/toggle", json={"enabled": False})
    assert closed.status_code == 200
    assert closed.json()["userOverrides"] == {"s": "deny"}
    assert closed.json()["skill"]["enabled"] is False
    assert tree.read_permissions() == {"s": "deny"}

    opened = client.post("/api/skills/s/toggle", json={"enabled": True})
    assert opened.status_code == 200
    assert opened.json()["userOverrides"] == {}
    assert opened.json()["skill"]["enabled"] is True
    assert tree.read_permissions() == {}


def test_toggle_开着再开_幂等(client: TestClient, tree: _Tree) -> None:
    """默认 allow 下连着开两次：第一次就无需覆盖，第二次仍是空覆盖、结果不变。"""
    tree.put_extra("s", frontmatter="name: s\n")
    first = client.post("/api/skills/s/toggle", json={"enabled": True})
    second = client.post("/api/skills/s/toggle", json={"enabled": True})
    assert first.json()["userOverrides"] == {}
    assert second.json()["userOverrides"] == {}
    assert second.json()["skill"]["enabled"] is True


def test_toggle_不存在的技能_404且不落盘(client: TestClient, tree: _Tree) -> None:
    """★ 反直觉的次序：先改内存、再 `list_skills()` 找、找不到才抛 404 ⇒ **盘上不落**
    （`persist_overrides` 在找不到之后才调用）。"""
    response = client.post("/api/skills/ghost/toggle", json={"enabled": True})
    assert response.status_code == 404
    assert response.json()["message"] == SKILL_NOT_FOUND_TEMPLATE.format(name="ghost")
    assert not tree.permissions_file.exists()


def test_toggle_body缺enabled_走关闭支(client: TestClient, tree: _Tree) -> None:
    """`body.enabled` 取不到 ⇒ JS 假值 ⇒ **关闭支**。"""
    tree.put_extra("s", frontmatter="name: s\n")
    client.post("/api/skills/s/toggle", json={"enabled": True})
    response = client.post("/api/skills/s/toggle", json={})
    assert response.status_code == 200
    assert response.json()["skill"]["enabled"] is False


def test_toggle_名字不校验格式(client: TestClient, tree: _Tree) -> None:
    """★ toggle **没有** `is_valid_skill_name` 那一关（对比两条 GET 的路由层检查）
    ——非法名走到的是「找不到」404，不是「名字非法」400。"""
    response = client.post("/api/skills/-bad/toggle", json={"enabled": True})
    assert response.status_code == 404
    assert response.json()["message"] == SKILL_NOT_FOUND_TEMPLATE.format(name="-bad")


# ════════════════════════════════════════════════════════════════════
# F-4：POST /api/skills/permissions
# ════════════════════════════════════════════════════════════════════


def test_permissions_只改内存_不落盘(client: TestClient, tree: _Tree) -> None:
    """★ 这条路由**只设内存**（主进程开机时推一份进来），一个字节都不写盘。"""
    tree.put_extra("s", frontmatter="name: s\n")
    response = client.post("/api/skills/permissions", json={"overrides": {"s": "allow"}})
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert client.get("/api/skills").json()[0]["enabled"] is True  # 内存生效
    assert not tree.permissions_file.exists()  # 盘上没有


def test_permissions_覆盖式替换_不是合并(client: TestClient, tree: _Tree) -> None:
    """`set_user_overrides`——**整份替换**，不合并。

    这里先写 `deny` 再换空表：若把旧 `deny` 合并回来，`enabled` 会停在
    false；整份替换成功则回落到默认 allow（true）。这样才真的钉住"替换"语义。
    """
    tree.put_extra("s", frontmatter="name: s\n")
    client.post("/api/skills/permissions", json={"overrides": {"s": "deny"}})
    assert client.get("/api/skills").json()[0]["enabled"] is False
    client.post("/api/skills/permissions", json={"overrides": {}})
    assert client.get("/api/skills").json()[0]["enabled"] is True


def test_permissions_缺overrides_500(client: TestClient) -> None:
    """★ 反直觉格：`Object.keys(overrides).length` 在 `overrides` 是 `undefined` 时**抛**
    ⇒ 500。不是 400——没有 DTO、没有校验。"""
    response = client.post("/api/skills/permissions", json={})
    assert response.status_code == 500


def test_permissions_200(client: TestClient) -> None:
    """状态码是 200。"""
    response = client.post("/api/skills/permissions", json={"overrides": {}})
    assert response.status_code == 200
    assert response.json() == {"ok": True}


# ════════════════════════════════════════════════════════════════════
# F-5：GET /api/skills/{name}/files
# ════════════════════════════════════════════════════════════════════


def test_files_三键_树形状(client: TestClient, tree: _Tree) -> None:
    """回 `{skillName, skillPath, tree}`（键序固定）——`skillPath` 是**绝对路径**
    （就这样出网）。"""
    skill_dir = tree.put_extra(
        "s",
        frontmatter="name: s\n",
        extra_files={"sub/inner.md": b"# in\n", "top.txt": b"hello"},
    )
    response = client.get("/api/skills/s/files")
    assert response.status_code == 200
    body = response.json()
    assert list(body.keys()) == ["skillName", "skillPath", "tree"]
    assert body["skillName"] == "s"
    assert os.path.normcase(body["skillPath"]) == os.path.normcase(str(skill_dir))
    assert [node["name"] for node in body["tree"]] == ["sub", "SKILL.md", "top.txt"]
    sub = body["tree"][0]
    assert Path(sub["path"]) == Path("sub")  # 分隔符随 OS（`os.path.relpath` 的产物）
    assert sub["isDirectory"] is True
    assert list(sub["children"][0].keys()) == ["name", "path", "isDirectory", "size"]
    assert body["tree"][2]["size"] == 5


def test_files_按frontmatter名解析_目录名不同(client: TestClient, tree: _Tree) -> None:
    """`Skills.resolve_skill_path`：比的是
    `parse_frontmatter(content).get("name") or entryName`——所以 URL 里用它**声明的**名字。"""
    skill_dir = tree.put_extra("dir-name", frontmatter="name: declared-name\n")
    response = client.get("/api/skills/declared-name/files")
    assert response.status_code == 200
    assert os.path.normcase(response.json()["skillPath"]) == os.path.normcase(
        str(skill_dir)
    )


def test_files_目录名兜底_无frontmatter名(client: TestClient, tree: _Tree) -> None:
    """`SKILL.md` 没有 `name` ⇒ 用**目录名**（`?? entryName`）。"""
    tree.put_extra("plain")
    assert client.get("/api/skills/plain/files").status_code == 200


def test_files_找不到_404(client: TestClient) -> None:
    """三处目录都没有 ⇒ 404 `技能 "..." 不存在`。"""
    response = client.get("/api/skills/ghost/files")
    assert response.status_code == 404
    assert response.json()["message"] == SKILL_NOT_FOUND_TEMPLATE.format(name="ghost")


@pytest.mark.parametrize("name", ["a" * 65, "-bad", "bad%20name", ".dot", "_under"])
def test_files_名字非法_400(client: TestClient, name: str) -> None:
    """★ `is_valid_skill_name` 那一关在**路由层**，先于查盘 ⇒ 400
    `技能名称无效`。"""
    response = client.get(f"/api/skills/{name}/files")
    assert response.status_code == 400
    assert response.json()["message"] == INVALID_NAME_MESSAGE


# ════════════════════════════════════════════════════════════════════
# F-6：GET /api/skills/{name}/file-content
# ════════════════════════════════════════════════════════════════════


def test_file_content_文本(client: TestClient, tree: _Tree) -> None:
    """回 `{content, mimeType}`（键序固定）。"""
    tree.put_extra("s", frontmatter="name: s\n", extra_files={"sub/in.md": b"# in\n"})
    response = client.get("/api/skills/s/file-content", params={"path": "sub/in.md"})
    assert response.status_code == 200
    assert response.json() == {"content": "# in\n", "mimeType": "text/markdown"}


def test_file_content_图片_base64(client: TestClient, tree: _Tree) -> None:
    """图片走 base64。"""
    raw = bytes(range(32))
    tree.put_extra("s", frontmatter="name: s\n", extra_files={"pic.png": raw})
    body = client.get("/api/skills/s/file-content", params={"path": "pic.png"}).json()
    assert body == {
        "content": base64.b64encode(raw).decode("ascii"),
        "mimeType": "image/png",
    }


def test_file_content_超限_tooLarge三键(client: TestClient, tree: _Tree) -> None:
    """超 500KB ⇒ `{content:"", mimeType:"text/plain", tooLarge:true}`。"""
    tree.put_extra(
        "s", frontmatter="name: s\n", extra_files={"big.txt": b"\0" * (MAX_FILE_SIZE + 1)}
    )
    body = client.get("/api/skills/s/file-content", params={"path": "big.txt"}).json()
    assert body == {"content": "", "mimeType": "text/plain", "tooLarge": True}


@pytest.mark.parametrize("params", [None, {"path": ""}])
def test_file_content_缺path_400(
    client: TestClient, tree: _Tree, params: dict[str, str] | None
) -> None:
    """`!filePath` ⇒ 400（**JS 假值**：没给与空串同一支）。"""
    tree.put_extra("s", frontmatter="name: s\n")
    response = client.get("/api/skills/s/file-content", params=params)
    assert response.status_code == 400
    assert response.json()["message"] == PATH_REQUIRED_MESSAGE


def test_file_content_文件不在_404(client: TestClient, tree: _Tree) -> None:
    """404 `文件 "..." 不存在`。"""
    tree.put_extra("s", frontmatter="name: s\n")
    response = client.get("/api/skills/s/file-content", params={"path": "ghost.md"})
    assert response.status_code == 404
    assert response.json()["message"] == FILE_NOT_FOUND_TEMPLATE.format(path="ghost.md")


def test_file_content_目录_404(client: TestClient, tree: _Tree) -> None:
    """指到目录 ⇒ 同一句 404。"""
    tree.put_extra("s", frontmatter="name: s\n", extra_files={"sub/x.md": b"x"})
    response = client.get("/api/skills/s/file-content", params={"path": "sub"})
    assert response.status_code == 404
    assert response.json()["message"] == FILE_NOT_FOUND_TEMPLATE.format(path="sub")


def test_file_content_越界到兄弟技能_400(client: TestClient, tree: _Tree) -> None:
    """★ 越出技能目录 ⇒ 400 `Path traversal is not allowed`。
    这里的目标**真实存在**（兄弟技能包），所以真的走得到越界那一关。"""
    tree.put_extra("s", frontmatter="name: s\n")
    tree.put_extra("s2", frontmatter="name: s2\n")
    response = client.get(
        "/api/skills/s/file-content", params={"path": "../s2/SKILL.md"}
    )
    assert response.status_code == 400
    assert response.json()["message"] == PATH_TRAVERSAL_MESSAGE


def test_file_content_越界但目标不存在_404不是400(client: TestClient, tree: _Tree) -> None:
    """★ 反直觉的次序：越界目标**不存在** ⇒ `realpath(..., strict=True)` 先抛 ⇒
    **404**，不是 400。"""
    tree.put_extra("s", frontmatter="name: s\n")
    response = client.get("/api/skills/s/file-content", params={"path": "../nope.md"})
    assert response.status_code == 404
    assert response.json()["message"] == FILE_NOT_FOUND_TEMPLATE.format(path="../nope.md")


def test_file_content_名字非法_400(client: TestClient) -> None:
    """路由层的名字校验那一关。"""
    response = client.get("/api/skills/-bad/file-content", params={"path": "x"})
    assert response.status_code == 400
    assert response.json()["message"] == INVALID_NAME_MESSAGE


def test_file_content_技能不存在_404(client: TestClient) -> None:
    """先解析技能目录 ⇒ 找不到就 404，还没轮到 path 那一关。"""
    response = client.get("/api/skills/ghost/file-content", params={"path": "x.md"})
    assert response.status_code == 404
    assert response.json()["message"] == SKILL_NOT_FOUND_TEMPLATE.format(name="ghost")


# ════════════════════════════════════════════════════════════════════
# F-7：POST /api/skills/reload
# ════════════════════════════════════════════════════════════════════


def test_reload_空体_只有type(
    client: TestClient, emitted: list[dict[str, Any]]
) -> None:
    """空 body ⇒ 载荷**只有一个键**（两个条件展开都不成立）。"""
    client.post("/api/skills/reload", json={})
    assert emitted == [{"type": "skills_reload"}]


def test_reload_带skills与autoUpdate(
    client: TestClient, emitted: list[dict[str, Any]]
) -> None:
    """两键齐 ⇒ `{type, unloadedSkills, autoUpdate}`——**键序**固定。"""
    client.post("/api/skills/reload", json={"skills": ["a", "b"], "autoUpdate": True})
    assert len(emitted) == 1
    assert list(emitted[0].keys()) == ["type", "unloadedSkills", "autoUpdate"]
    assert emitted[0]["unloadedSkills"] == ["a", "b"]
    assert emitted[0]["autoUpdate"] is True


def test_reload_空skills_不出unloadedSkills(
    client: TestClient, emitted: list[dict[str, Any]]
) -> None:
    """判据是 `body?.skills?.length`（**长度真值**）⇒ `[]` 与缺键同一支，键都不出现。"""
    client.post("/api/skills/reload", json={"skills": []})
    assert emitted == [{"type": "skills_reload"}]


def test_reload_autoUpdate假_不出该键(
    client: TestClient, emitted: list[dict[str, Any]]
) -> None:
    """`body?.autoUpdate` 为假（`false` / 缺键）⇒ 键不出现。"""
    client.post("/api/skills/reload", json={"autoUpdate": False})
    client.post("/api/skills/reload", json={"skills": ["a"]})
    assert emitted == [
        {"type": "skills_reload"},
        {"type": "skills_reload", "unloadedSkills": ["a"]},
    ]


def test_reload_200_ok_true(client: TestClient, emitted: list[dict[str, Any]]) -> None:
    """`{ok:true}` ＋ 状态码 200。"""
    response = client.post("/api/skills/reload", json={})
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_reload_非对象体_不发垃圾载荷(
    client: TestClient, emitted: list[dict[str, Any]]
) -> None:
    """体**是合法 JSON 但不是对象**（`["a"]`）⇒ 两处可选链全取不到 ⇒ 只发 `type`
    （`body?.skills` / `body?.autoUpdate`）。**不是**把整个体塞进载荷。

    ⚠️ 与"解不开的 JSON"不同：那一格在进入路由之前就 400（见下面那条）。
    """
    client.post("/api/skills/reload", json=["a"])
    assert emitted == [{"type": "skills_reload"}]


# ── P-16：重载必须真的重扫（不是只 emit 一条没人收的事件）────────────────


def test_reload_盘上新放技能_重载后进清单(
    client: TestClient, tree: _Tree, emitted: list[dict[str, Any]]
) -> None:
    """★ API 侧：先拿到清单（服务件在此刻构造），再往**已扫描的目录**
    里放一个新技能包；点重载后清单必须出现它。

    这一格今天就走 `GET /api/skills` 的每次重扫；钉住它是为了让"重载后清单
    反映盘上现状"这条契约在服务件将来加缓存时不会无声退化。
    """
    tree.put_extra("first", frontmatter="name: first\n")
    assert [row["name"] for row in client.get("/api/skills").json()] == ["first"]

    tree.put_extra("late", frontmatter="name: late\n")
    response = client.post("/api/skills/reload", json={})
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert {row["name"] for row in client.get("/api/skills").json()} == {"first", "late"}


def test_reload_刷新目录快照_env新目录里的技能上屏(
    client: TestClient, tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ **缓存失效**那一格：`skills_dirs` 是构造期快照，
    `EXTRA_SKILLS_DIRS` 改了以后不重载永远看不见（云盘换路径就是这一格）。

    先 GET 一次把单例构造出来（快照＝旧 extra 目录），再把 env 指到新目录；
    重载后清单应只反映 env 的现状。
    """
    tree.put_extra("early", frontmatter="name: early\n")
    assert [row["name"] for row in client.get("/api/skills").json()] == ["early"]

    late_dir = tree.home / "late-drive"
    tree.put(late_dir, "late", frontmatter="name: late\n")
    monkeypatch.setenv("EXTRA_SKILLS_DIRS", str(late_dir))

    response = client.post("/api/skills/reload", json={})
    assert response.status_code == 200
    assert [row["name"] for row in client.get("/api/skills").json()] == ["late"]


def test_reload_不改权限文件(
    client: TestClient, tree: _Tree, emitted: list[dict[str, Any]]
) -> None:
    """P-16 的负断言保留：重载**可以读**权限文件，但一个字节都不许写。"""
    tree.put_extra("s", frontmatter="name: s\n")
    tree.write_permissions({"s": "allow"})
    before = tree.permissions_file.read_bytes()

    assert client.post("/api/skills/reload", json={}).status_code == 200
    assert tree.permissions_file.read_bytes() == before


def test_reload_扫描抛错_500错误面_旧清单不清(
    client: TestClient, tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """防御：重扫抛错 ⇒ 500 `{code:"SKILL_INTERNAL", message}`（不静默、不假装 200）；
    失败不破坏已有状态——恢复后旧清单原样可读。"""
    tree.put_extra("keeper", frontmatter="name: keeper\n")
    before = client.get("/api/skills").json()
    assert [row["name"] for row in before] == ["keeper"]

    original = skills_service.all_skills_dirs

    def boom() -> list[str]:
        raise RuntimeError("skills root unreadable")

    # 不用 `monkeypatch.undo()`：`tree` fixture 与本用例共用同一个 monkeypatch 实例，
    # 整份 undo 会连 HOME/EXTRA_SKILLS_DIRS 一起回滚——只回滚这一处。
    monkeypatch.setattr(skills_service, "all_skills_dirs", boom)
    response = client.post("/api/skills/reload", json={})
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "SKILL_INTERNAL"
    assert "skills root unreadable" in body["message"]

    monkeypatch.setattr(skills_service, "all_skills_dirs", original)
    assert client.get("/api/skills").json() == before


def test_reload_重扫抛错_不emit_也不回ok(
    client: TestClient,
    tree: _Tree,
    emitted: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """★ **失败不 emit** 不能只有代码依据，必须有断言。

    链路判据三条：①500 ＋ `{code:"SKILL_INTERNAL", message}`；②事件总线上
    **0 次 emit**（`emitted == []`——`_Recorder.emit` 只在被调用时 append）；
    ③回执里**没有 `ok` 键**（不假装成功）。
    """
    tree.put_extra("keeper", frontmatter="name: keeper\n")
    service = skills_service.get_service()
    assert client.get("/api/skills").status_code == 200  # 单例已构造，下面打的就是它

    def boom() -> list[dict[str, Any]]:
        raise RuntimeError("rescan exploded")

    monkeypatch.setattr(service, "refresh", boom)

    response = client.post("/api/skills/reload", json={})

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "SKILL_INTERNAL"
    assert "rescan exploded" in body["message"]
    assert body != {"ok": True}
    assert "ok" not in body
    assert emitted == [], f"重扫失败仍 emit 了 {emitted!r}"


# ── 畸形 JSON：到不了路由处理器────────────────────────────

# 解不开的体：在进入路由处理器**之前**就 400。
_MALFORMED_JSON = {"content": b"{not json", "headers": {"content-type": "application/json"}}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/api/skills/x/toggle"),
        ("post", "/api/skills/permissions"),
        ("post", "/api/skills/reload"),
        ("post", "/api/skills/upload-check"),
    ],
)
def test_畸形JSON_四条POST都400(
    client: TestClient, tree: _Tree, method: str, path: str
) -> None:
    """★ 体解不开 ⇒ **400**：JSON 体在进入路由处理器之前统一解析，解不开就拦成 400，
    处理器收不到（`src/server/routers/skills.py` 的 `_read_body_object`）。

    ⚠️ 本仓另有一处同形实现（`workflow_draft_params._read_body_object`）把"解不开"
    与"不是对象"**都**收成 `{}`——那里无害（两个键都必填 ⇒ 照样 400）；本族**有害**：
    `toggle` 会走关闭支并**把权限文件写出来**。所以本件不跟那一条。

    句子与码是本仓的；状态码是 400。
    """
    response = getattr(client, method)(path, **_MALFORMED_JSON)
    assert response.status_code == 400
    assert response.json()["code"] == "SKILL_INVALID_BODY"


def test_畸形JSON_toggle不落盘(client: TestClient, tree: _Tree) -> None:
    """★ **要害**那一格：畸形体打 `toggle` ⇒ 400，且**盘上什么都不多出来**。

    Why 专门钉：把"解不开"当成空体（`{}`）会让畸形请求走进关闭支——对已存在的
    技能就会**把权限文件写出来**，一个畸形请求把盘改了。
    """
    response = client.post("/api/skills/x/toggle", **_MALFORMED_JSON)
    assert response.status_code == 400
    assert not tree.permissions_file.exists()


@pytest.mark.parametrize("raw", [b"5", b'"x"', b"true", b"null", b"  7"])
def test_标量体_strict违约_400(
    client: TestClient, tree: _Tree, raw: bytes
) -> None:
    """★ `json()` **默认 strict**——首字符（跳 `\\x20\\x09\\x0a\\x0d` 后）不是 `{`
    或 `[` 就是**语法错 400**（`src/server/routers/skills.py` 的 `_read_body_object`）。

    所以 `5` / `"x"` / `true` / `null` / 前导空格的 `  7` 都是**到不了路由处理器**的
    （若把它们当"进处理器但取不到键" ⇒ 会回 200，两个方向都分叉）。

    ⚠️ 体用**原始字节**给：httpx 的 `json=None` 会被当成"没给 json"而送出**空体**
    ——那是另一格（空体 ⇒ `{}`）。
    """
    response = client.post(
        "/api/skills/reload", content=raw, headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json()["code"] == "SKILL_INVALID_BODY"


def test_空体_不是400_回空对象(
    client: TestClient, emitted: list[dict[str, Any]]
) -> None:
    """★ **空体 ⇒ `{}`，不是 400**（`_read_body_object` 的第一行判据）。

    Why 要专门钉：这一格最容易顺手改坏——把"读不出 JSON"一律当畸形，
    会让**一个不带体的 POST**（客户端最常见的写法之一）从 200 变 400。
    """
    response = client.post(
        "/api/skills/reload", content=b"", headers={"content-type": "application/json"}
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert emitted == [{"type": "skills_reload"}]


def test_空体_upload_check_400_是名字那关(
    client: TestClient, tree: _Tree
) -> None:
    """空体在另一条路由上的落点：`{}` ⇒ `!body?.name` ⇒ 400，**码是名字那条**
    （不是 `SKILL_INVALID_BODY`）——反证"空体没走畸形那一格"。"""
    response = client.post(
        "/api/skills/upload-check",
        content=b"",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "SKILL_INVALID_NAME"


def test_空体_toggle_走关闭支且不落盘(client: TestClient, tree: _Tree) -> None:
    """空体打 `toggle` ⇒ `{}` ⇒ 关闭支 ⇒ **找不到技能 ⇒ 404 且盘上不落**
    （这一条同时说明"空体"与"畸形体"是两格：畸形体停在 400，空体走到了服务层）。"""
    response = client.post(
        "/api/skills/x/toggle", content=b"", headers={"content-type": "application/json"}
    )
    assert response.status_code == 404
    assert response.json()["message"] == SKILL_NOT_FOUND_TEMPLATE.format(name="x")
    assert not tree.permissions_file.exists()


def test_体超100KB_413(client: TestClient, tree: _Tree) -> None:
    """★ 体超 **102400 字节** ⇒ **413**（`_read_body_object` 的
    `_MAX_JSON_BODY_BYTES`；`json()` 的 `limit` 未传时就是 `102400`）。

    合法 JSON 也一样被拦——闸在**读体**那一层（`entity.too.large`），
    与体解不解得开无关。
    """
    oversized = b'{"pad":"' + b"x" * 102400 + b'"}'
    response = client.post(
        "/api/skills/reload",
        content=oversized,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json()["code"] == "SKILL_BODY_TOO_LARGE"


def test_体正好100KB_放行(client: TestClient, emitted: list[dict[str, Any]]) -> None:
    """判据是**超过** 102400 才拦 ⇒ 正好 102400 字节照收（`limit` 的语义是
    "上限"，等于上限不算超）。"""
    body = b'{"pad":"' + b"x" * (102400 - len(b'{"pad":"') - len(b'"}')) + b'"}'
    assert len(body) == 102400
    response = client.post(
        "/api/skills/reload", content=body, headers={"content-type": "application/json"}
    )
    assert response.status_code == 200
    assert emitted == [{"type": "skills_reload"}]


def test_skills_reload消费端未建_哨兵() -> None:
    """★ **哨兵**：`skills_reload` 这个事件类型在本仓 `src/` 里
    只该被**本模块**引用——WS 消费端**未建**。

    扫 `src/**/*.py`，断言引用该字面量的文件集合恰好是 `{server/routers/skills.py}`。
    **它守的是什么**：哪天有人把 WS 广播接回来，**这一条会红**并打印新的文件集合
    ——那就是该来撤掉这条哨兵的时刻。
    """
    source_root = Path(__file__).resolve().parent.parent.parent / "src"
    referencing = {
        path.relative_to(source_root).as_posix()
        for path in source_root.rglob("*.py")
        if "skills_reload" in path.read_text(encoding="utf-8")
    }
    assert referencing == {"server/routers/skills.py"}, (
        "引用 skills_reload 的文件集合变了——若 WS 广播已接回来，这条哨兵该撤"
        f"（并划掉登记里「消费端未建」）。当前集合：{sorted(referencing)}"
    )


# ════════════════════════════════════════════════════════════════════
# F-8：POST /api/skills/upload-check —— 降级（降级契约 1）
# ════════════════════════════════════════════════════════════════════


def test_upload_check_合法名_200_ok_true(client: TestClient, tree: _Tree) -> None:
    """★ **降级契约**：只做本地校验——校验名字、回 `{ok:true}`；
    **云上传半边不做**（打 zip／sha256／presign／OSS PUT／confirm／
    写 `~/.hub/skill-sync.json` 全不做）。所以盘上**什么都不该多出来**。"""
    before = sorted(path.name for path in tree.home.rglob("*"))
    response = client.post("/api/skills/upload-check", json={"name": "my-skill"})
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert sorted(path.name for path in tree.home.rglob("*")) == before
    assert not (tree.home / ".stardust" / "skill-sync.json").exists()


@pytest.mark.parametrize("payload", [{}, {"name": ""}, {"name": None}, {"name": 0}])
def test_upload_check_名字取不到_400(
    client: TestClient, payload: dict[str, Any]
) -> None:
    """`!body?.name` ⇒ 400（JS **假值**：缺键、空串、`null`、`0` 同一支）。"""
    response = client.post("/api/skills/upload-check", json=payload)
    assert response.status_code == 400
    assert response.json()["message"] == INVALID_NAME_MESSAGE


@pytest.mark.parametrize("name", ["-bad", "a" * 65, "bad name", "重命名", {"a": 1}])
def test_upload_check_名字不合法_400(
    client: TestClient, name: Any
) -> None:
    """名字取到了但过不了正则 ⇒ 400。字典那种 `String({})` 是
    `[object Object]`，同样不合法。"""
    response = client.post("/api/skills/upload-check", json={"name": name})
    assert response.status_code == 400
    assert response.json()["message"] == INVALID_NAME_MESSAGE


def test_upload_check_数字名_被字符串化后合法(client: TestClient) -> None:
    """★ `RegExp.test(7)` 测的是 `String(7) === "7"` ⇒ **合法**。
    Python 的 `re` 对非字符串**抛**，所以本件显式走过那一跳字符串化才与 JS 同形。"""
    response = client.post("/api/skills/upload-check", json={"name": 7})
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_upload_check_超长数字名_400(client: TestClient) -> None:
    """同一格的另一半：字符串化后仍不合法 ⇒ 400（长度超 64）。"""
    response = client.post("/api/skills/upload-check", json={"name": 10**64})
    assert response.status_code == 400
    assert response.json()["message"] == INVALID_NAME_MESSAGE


def test_upload_check_200不是201(client: TestClient) -> None:
    """状态码是 200。"""
    assert client.post("/api/skills/upload-check", json={"name": "x"}).status_code == 200


# ════════════════════════════════════════════════════════════════════
# P-357：GET /api/skills/paths（桌面壳 skills.paths 的单一真相）
#
# 阶段 1b（2026-10-29）：`skills.paths` 不再暴露三个原始目录，而是**一个派生目录**——
# 我方按 `list_skills()` 的首见胜结果，每个技能名只落一份 `SKILL.md`（＋ `meta.yaml`）。
# opencode 的 `concurrency:"unbounded"` 因此没有同名可抢（阶段 1 实测 5 跑 1 次 extras 胜）。
# ════════════════════════════════════════════════════════════════════

# 派生布局的契约字面量（写死在本文件，不从被测模块 import——布局是契约）。
RESOLVED_SKILLS_DIR_NAME = "resolved-skills"
RESOLVED_SKILLS_VERSION_PREFIX = "skills-"


def _derived_root(client: TestClient) -> Path:
    """取那**唯一**一个派生目录（出网必须是单元素裸数组 + 绝对路径）。"""
    response = client.get("/api/skills/paths")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list) and len(body) == 1, body
    assert isinstance(body[0], str) and os.path.isabs(body[0]), body
    root = Path(body[0])
    assert root.is_dir(), f"派生目录必须已就绪：{root}"
    return root


def test_skills_paths_单元素派生根_每个技能一份(client: TestClient, tree: _Tree) -> None:
    """出网＝单元素裸数组（绝对路径），目录里每个技能一份 `SKILL.md`。

    Why 不再返回三个原始目录：opencode 以 `concurrency:"unbounded"` 扫描，同名技能
    不保证首见胜（阶段 1 实测 5 跑 1 次 extras 胜）；派生目录里同名只剩一份，确定性
    由我方扫描（`Skills.scan_resolved_skill_entries` 的首见胜）保证。
    """
    tree.put(tree.user_dir, "u", frontmatter="name: u\n")
    tree.put_extra("a", frontmatter="name: a\n")
    root = _derived_root(client)
    assert root.name.startswith(RESOLVED_SKILLS_VERSION_PREFIX), root
    assert root.parent.name == RESOLVED_SKILLS_DIR_NAME, root
    assert sorted(entry.name for entry in root.iterdir()) == ["a", "u"]
    for name in ("a", "u"):
        assert (root / name / "SKILL.md").read_bytes().startswith(b"---\n")


def test_skills_paths_无技能_空派生目录(client: TestClient) -> None:
    """一个技能都没有时仍交出**已就绪的空目录**（opencode 扫它得空表，不是 404）。"""
    root = _derived_root(client)
    assert list(root.iterdir()) == []


def test_skills_paths_默认allow_技能全进派生目录(
    client: TestClient, tree: _Tree
) -> None:
    """★ P-308：base.json 缺失、无 override ⇒ 派生目录包含技能（默认给）。

    早期实现这条路径不读 `read_permissions()`，所以这里是"碰巧包含"；新契约要求
    **由 `is_skill_enabled` 决定**。这一条与 `test_skills_paths_显式deny...` 成对，
    前者证默认放行、后者证显式关掉真的挡住。
    """
    tree.put_extra("a", frontmatter="name: a\n")
    tree.put_extra("b", frontmatter="name: b\n")
    root = _derived_root(client)
    assert sorted(entry.name for entry in root.iterdir()) == ["a", "b"]


def test_skills_paths_显式deny_不进派生目录_版本名变化(
    client: TestClient, tree: _Tree
) -> None:
    """★ P-308 的核心：用户显式 `deny` ⇒ 派生目录不含它，且**版本目录名变化**。

    过滤必须发生在内容摘要之前：先筛 entries 再算 `_resolved_skills_version_name`，
    否则"停用"不改变摘要、opencode 会继续拿旧目录。页面仍列停用项（扫描不动）。
    """
    tree.put_extra("keep", frontmatter="name: keep\n")
    tree.put_extra("drop", frontmatter="name: drop\n")
    first = _derived_root(client)
    assert sorted(entry.name for entry in first.iterdir()) == ["drop", "keep"]

    tree.write_permissions({"drop": "deny"})
    skills_service.reset_service_for_tests()  # 权限文件在服务件构造期读一次
    second = _derived_root(client)
    assert second != first, "停用技能必须改变内容寻址的版本目录名"
    assert [entry.name for entry in second.iterdir()] == ["keep"]
    assert not (second / "drop").exists()

    rows = {row["name"]: row["enabled"] for row in client.get("/api/skills").json()}
    assert rows == {"keep": True, "drop": False}, "停用项仍要出现在页面清单里"


def test_skills_paths_关掉一个不藏其余_默认allow不fail_open(
    client: TestClient, tree: _Tree
) -> None:
    """★ P-308 的反向守卫：空 base 上关掉一个技能，**不许**把其余技能一起藏掉。

    Why 专门钉：最容易写错的"修法"是"base 空表 ⇒ 返回全部路径"的 fail-open——
    一旦用户第一次关一个技能、写了 override，其余技能就会从派生根里消失。正确口径
    是**默认值放进权限表**（`{"*": "allow"}`），派生根仍逐个按 `is_skill_enabled` 筛。
    """
    tree.put_extra("keep", frontmatter="name: keep\n")
    tree.put_extra("drop", frontmatter="name: drop\n")
    assert sorted(entry.name for entry in _derived_root(client).iterdir()) == [
        "drop",
        "keep",
    ]

    closed = client.post("/api/skills/drop/toggle", json={"enabled": False})
    assert closed.status_code == 200
    root = _derived_root(client)
    assert [entry.name for entry in root.iterdir()] == ["keep"], "只该少掉被关的那个"
    rows = {row["name"]: row["enabled"] for row in client.get("/api/skills").json()}
    assert rows == {"keep": True, "drop": False}


def test_skills_paths_toggle关闭再开启_目录与版本名跟着变(
    client: TestClient, tree: _Tree
) -> None:
    """★ P-308：toggle off ⇒ 派生目录立刻少它并换版本名；toggle on ⇒ 回来。

    "立刻"指**后端的下一次 `/api/skills/paths`**；已运行的 opencode 由实例级缓存
    持有旧清单，`toggle` 回执的 `restartRequired:true` 说明要重启应用（Agent 随应用
    重启）才真正生效——本用例不假装那一步是即时的。
    """
    tree.put_extra("s", frontmatter="name: s\n")
    first = _derived_root(client)
    assert [entry.name for entry in first.iterdir()] == ["s"]

    closed = client.post("/api/skills/s/toggle", json={"enabled": False})
    assert closed.status_code == 200
    assert closed.json()["restartRequired"] is True
    second = _derived_root(client)
    assert second != first
    assert list(second.iterdir()) == []
    assert client.get("/api/skills").json()[0]["enabled"] is False

    opened = client.post("/api/skills/s/toggle", json={"enabled": True})
    assert opened.status_code == 200
    third = _derived_root(client)
    assert third != second
    assert [entry.name for entry in third.iterdir()] == ["s"]
    assert client.get("/api/skills").json()[0]["enabled"] is True


def test_skills_paths_同名只留首见那份_内容逐字节(client: TestClient, tree: _Tree) -> None:
    """同名技能放 user ＋ extras：派生目录里**只有一份**，内容＝首见那份（user）。"""
    user_dir = tree.put(
        tree.user_dir, "dup", frontmatter="name: dup\nsummary-en: 家\n"
    )
    tree.put_extra("dup", frontmatter="name: dup\nsummary-en: 云\n")
    root = _derived_root(client)
    assert [entry.name for entry in root.iterdir()] == ["dup"]
    assert (root / "dup" / "SKILL.md").read_bytes() == (
        user_dir / "SKILL.md"
    ).read_bytes()


def test_skills_paths_只复制SKILL与meta_yaml_不复制附件(
    client: TestClient, tree: _Tree
) -> None:
    """阶段 1b 只带正文（`skill` 工具只读正文）；附件是阶段 3 的事。"""
    tree.put_extra(
        "with-meta",
        frontmatter="name: with-meta\n",
        meta_yaml="summary-en: meta\n",
        extra_files={"attachments/pic.png": b"\x89PNG"},
    )
    root = _derived_root(client)
    copied = sorted(entry.name for entry in (root / "with-meta").iterdir())
    assert copied == ["SKILL.md", "meta.yaml"]
    assert (root / "with-meta" / "meta.yaml").read_bytes() == b"summary-en: meta\n"


def test_skills_paths_刷新_改正文后下一次请求是新版(client: TestClient, tree: _Tree) -> None:
    """刷新策略＝每次请求重建（内容寻址）：改了 `SKILL.md`，下一次请求拿到新内容。

    同内容再来一次必须**原地不动**（幂等：路径不变、不重复落盘）。
    """
    skill_dir = tree.put_extra("live", frontmatter="name: live\ndescription: v1\n")
    first = _derived_root(client)
    assert "v1" in (first / "live" / "SKILL.md").read_text(encoding="utf-8")
    assert _derived_root(client) == first, "内容没变时派生路径必须稳定（幂等）"

    (skill_dir / "SKILL.md").write_bytes(
        b"---\nname: live\ndescription: v2\n---\n\n# live v2\n"
    )
    second = _derived_root(client)
    assert second != first
    assert "v2" in (second / "live" / "SKILL.md").read_text(encoding="utf-8")
    # 原子发布：旧派生根在换指针后**仍可读**（给在途读者一代宽限）。
    assert "v1" in (first / "live" / "SKILL.md").read_text(encoding="utf-8")


def test_skills_paths_删除技能后下一请求不再出现(
    client: TestClient, tree: _Tree
) -> None:
    """删掉/改名技能目录 ⇒ 下一次请求的派生目录里不再有它（不残留已删技能）。"""
    tree.put_extra("keep", frontmatter="name: keep\n")
    gone_dir = tree.put_extra("gone", frontmatter="name: gone\n")
    first = _derived_root(client)
    assert (first / "gone").is_dir()

    shutil.rmtree(gone_dir)
    second = _derived_root(client)
    assert second != first
    assert (second / "keep").is_dir()
    assert not (second / "gone").exists(), "已删技能不许残留在本次派生根里"


def test_skills_paths_发布原子_旧根并发读不缺不半(
    client: TestClient, tree: _Tree
) -> None:
    """替换过程中读者只看到**完整的旧根**或**完整的新根**：旧根并发读不缺文件、不读到半份。

    手法：先拿旧根，起一个读者线程反复整读旧根的 `SKILL.md`，同时改正文触发一次
    重建（内容寻址 ⇒ 新版本先完全建好、再原子换目录名；旧根不被原地改写）。
    """
    skill_dir = tree.put_extra("live", frontmatter="name: live\ndescription: v1\n")
    old_root = _derived_root(client)
    expected_old = (old_root / "live" / "SKILL.md").read_bytes()

    stop = threading.Event()
    failures: list[str] = []

    def reader() -> None:
        while not stop.is_set():
            try:
                payload = (old_root / "live" / "SKILL.md").read_bytes()
            except OSError as error:
                failures.append(f"旧根缺文件：{error}")
                return
            if payload != expected_old:
                failures.append("旧根读到半份或被原地改写")
                return

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    try:
        (skill_dir / "SKILL.md").write_bytes(
            b"---\nname: live\ndescription: v2\n---\n\n# live v2\n"
        )
        new_root = _derived_root(client)
    finally:
        stop.set()
        thread.join(timeout=10)

    assert not thread.is_alive()
    assert failures == []
    assert new_root != old_root
    assert (new_root / "live" / "SKILL.md").read_bytes() == (
        b"---\nname: live\ndescription: v2\n---\n\n# live v2\n"
    )


def test_skills_paths_缺SKILL与坏frontmatter_与list_skills同口径(
    client: TestClient, tree: _Tree
) -> None:
    """`SKILL.md` 缺失 ⇒ 整条丢掉（`Skills.read_skill_entry` 回 `None`）；坏 YAML ⇒
    宽松回填后仍在。派生目录必须与 `GET /api/skills` 的名单一致。"""
    (tree.extra_dir / "no-skill-md").mkdir(parents=True)  # 有目录没有 SKILL.md
    tree.put_extra("bad-yaml", frontmatter="tags: [unclosed\n")
    names = [row["name"] for row in client.get("/api/skills").json()]
    assert names == ["bad-yaml"]
    root = _derived_root(client)
    assert [entry.name for entry in root.iterdir()] == ["bad-yaml"]


def test_skills_paths_非法技能名跳过_不越界落盘(
    client: TestClient, tree: _Tree
) -> None:
    """frontmatter 声明的名字不走 `SKILL_NAME_RE` 时**跳过并记日志**。

    Why 必须有这一关：派生目录名直接用技能名拼路径；`../../x` 这种声明若不挡，
    落盘会逃出派生根。opencode 侧也要求「目录名 == 小写连字符名」，这种技能本来
    就加载不了（页面仍照原样列出它——清单形状是另一条契约）。
    """
    tree.put_extra("evil", frontmatter='name: "../escape"\n')
    tree.put_extra("good", frontmatter="name: good\n")
    root = _derived_root(client)
    assert [entry.name for entry in root.iterdir()] == ["good"]
    assert not (root.parent / "escape").exists()


def test_skills_paths_落在STARDUST_DATA_DIR下(
    client: TestClient, tree: _Tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """有 `STARDUST_DATA_DIR` 时派生根落在 `<data>/.resolved-skills`（应用数据目录）。

    没有它时退 `hub_root()/.resolved-skills`（见 `test_skills_paths_单元素派生根`）。
    """
    data_dir = tmp_path / "data-root"
    monkeypatch.setenv("STARDUST_DATA_DIR", str(data_dir))
    tree.put_extra("s", frontmatter="name: s\n")
    root = _derived_root(client)
    assert root.parent == data_dir / RESOLVED_SKILLS_DIR_NAME


def test_skills_paths_相对STARDUST_DATA_DIR也绝对化(
    client: TestClient, tree: _Tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`STARDUST_DATA_DIR` 允许相对值；出网必须是绝对路径（桌面壳会拒相对路径）。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STARDUST_DATA_DIR", "relative-data-root")
    root = _derived_root(client)
    assert os.path.isabs(str(root))
    assert root.parent == tmp_path / "relative-data-root" / RESOLVED_SKILLS_DIR_NAME


def test_skills_paths_落盘失败_500错误面(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """失败不静默：500 ＋ `{code:"SKILL_INTERNAL", message}`。"""

    class _BoomService:
        def materialize_resolved_skills_dir(self) -> str:
            raise RuntimeError("skills materialize failed")

    monkeypatch.setattr(skills, "get_service", lambda: _BoomService())
    response = client.get("/api/skills/paths")
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "SKILL_INTERNAL"
    assert "skills materialize failed" in body["message"]


def test_skills_paths路由在位(client: TestClient) -> None:
    """新接口必须挂在同一族 router 上（`_iter_registered_routes` 同款原因）。"""
    registered = {
        (method, route.path)
        for route in _iter_registered_routes(client.app.routes)
        for method in getattr(route, "methods", ())
    }
    assert ("GET", "/api/skills/paths") in registered


# ════════════════════════════════════════════════════════════════════
# 路由表
# ════════════════════════════════════════════════════════════════════


def test_八条路由全在(client: TestClient) -> None:
    """八条 `(方法, 路径)` 逐条在 `src/server/routers/skills.py` 的 `router` 上。

    ⚠️ 必须走 `_iter_registered_routes`（本版本 FastAPI 把 `include_router` 进来的
    路由包在 `_IncludedRouter` 里，`app.routes` 顶层**没有 `.path`**）——直接扫顶层
    一条都数不到。依据见 `tests/server/router_wiring_support.py` 的
    `_iter_registered_routes`。
    """
    registered = {
        (method, route.path)
        for route in _iter_registered_routes(client.app.routes)
        # ⚠️ `getattr(..., ())`（2026-10-15，与 `/ws` 那条 websocket 路由同批）：
        # `APIWebSocketRoute` 没有 `.methods`，裸取会以 `AttributeError` 红掉——本判据
        # 是 `<=` 逐条在位，websocket 路径不在下面那张表里，贡献空集不改变结论。
        for method in getattr(route, "methods", ())
    }
    assert {
        ("GET", "/api/skills"),
        ("GET", "/api/skills/runtime"),
        ("POST", "/api/skills/{name}/toggle"),
        ("POST", "/api/skills/permissions"),
        ("GET", "/api/skills/{name}/files"),
        ("GET", "/api/skills/{name}/file-content"),
        ("POST", "/api/skills/reload"),
        ("POST", "/api/skills/upload-check"),
    } <= registered


def test_固定段不被通配吃掉(client: TestClient) -> None:
    """★ 前向保险：`/api/skills/runtime`、`/api/skills/reload`、`/api/skills/paths`
    是**固定段**，不能被任何 `{name}` 形态的通配抢走（本族今天**实测不撞**——三条
    通配都是三段，这三条是两段；哨兵钉的是"将来有人加一条两段通配时它会红"）。"""
    runtime = client.get("/api/skills/runtime")
    assert runtime.status_code == 200
    assert isinstance(runtime.json(), list)  # 不是 404/422
    paths = client.get("/api/skills/paths")  # P-357 新增的固定段
    assert paths.status_code == 200
    assert isinstance(paths.json(), list)
    reloaded = client.post("/api/skills/reload", json={})
    assert reloaded.status_code == 200
    assert reloaded.json() == {"ok": True}
