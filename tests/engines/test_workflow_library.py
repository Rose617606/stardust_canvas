r"""工作流库（`src/engines/workflow_library.py`）——契约测试。

## 硬规矩：一个真网络请求都不发

本模块**连网络都不碰**：它只读盘 ＋ 摆弄字典。所以这里既没有 `MockTransport`、
也没有任何端口——全部输入都写在 `tmp_path` 里，**不往仓库里写一个字节**，
也**不建**默认的 `comfyui-workflows` 目录（那条兜底只用常量断言，不落盘）。

★ 例外只有一条：`test_注入_真货单_h3_t2v的时长声明与键约定落同一处` **读**盘上真目录
`comfyui-workflows/` 里的 `h3_t2v.json` ＋ 货单——只读、零写（那条 `duration` 声明
本身就是要钉的东西）。

## 本文件钉住的行为

| 这一段 | 覆盖 |
|---|---|
| 契约（类名 / 字段名与顺序 / 方法名） | 第 1 节 |
| 目录约定与货单形状（`<id>.json` ＋ `<id>.manifest.json`） | 第 3 节 |
| 目录四级兜底（参数 → env `COMFYUI_WORKFLOW_DIR` → env `STARDUST_DATA_DIR` → 默认相对路径） | 第 2 节；实现在 `src/engines/workflow_library.py` 的 `_resolve_workflow_dir` |
| **界面格式必须拦**（云端直接 500） | 第 4 节 |
| 参数注入：货单驱动 / 键约定兜底 / **不许静默丢弃** | 第 8 节 |
| 越界红线：云端未必报错、**可能悄悄改尺寸** | 第 9 节 |
| 有声明才校验、没声明不发明边界 | 第 9 节 |
| 注入**不改动原对象** | 第 10 节 |
| 不做的事（不转换 / 不编辑 / 不解析界面格式 / 不碰队列 / 不留预留） | `WorkflowLibrary` 的公开方法面 |
"""

from __future__ import annotations

import copy
import dataclasses
import errno
import inspect
import json
import logging
import os
from pathlib import Path
from typing import Any

import pytest

import engines.workflow_library as workflow_library_module
from engines.workflow_library import (
    CREATED_WORKFLOW_FILE_MODE,
    DEFAULT_WORKFLOW_DIR_NAME,
    UI_FORMAT_MARKER_KEYS,
    WORKFLOW_DIR_ENV_VAR,
    LandingSpot,
    ParamSpec,
    Workflow,
    WorkflowLibrary,
    WorkflowLibraryError,
    WorkflowManifest,
    apply_random_seed,
)


# ── 夹具与素材 ──────────────────────────────────────────────────────────


# 一份**提交格式**本体：顶层就是 `{节点id: {class_type, inputs}}`。
# 节点 id 用字符串（JSON 对象的键本来就是字符串）。
_BASE_API: dict[str, Any] = {
    "3": {"class_type": "KSampler", "inputs": {"steps": 20, "seed": 7}},
    "5": {"class_type": "EmptyLatentImage", "inputs": {"size": "1280x720"}},
}

# 一份**界面格式**：顶层带 `nodes` / `links` 数组（还带 `last_node_id` 这类数字成员）。
_UI_FORMAT: dict[str, Any] = {
    "last_node_id": 5,
    "last_link_id": 1,
    "nodes": [{"id": 3, "type": "KSampler", "widgets_values": [20]}],
    "links": [[1, 3, 0, 5, 0, "IMAGE"]],
    "version": 0.4,
}


def _write_json(path: Path, payload: Any) -> Path:
    """把 payload 写成 UTF-8 的 JSON（工作流库一律 UTF-8）。"""
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _load(
    root: Path,
    *,
    workflow_id: str = "w",
    api: Any = _BASE_API,
    manifest: Any = None,
) -> Workflow:
    """在 `root` 下摆好这条工作流的文件，然后加载它（manifest 为 None 就不摆货单）。"""
    _write_json(root / f"{workflow_id}.json", api)
    if manifest is not None:
        _write_json(root / f"{workflow_id}.manifest.json", manifest)
    return WorkflowLibrary(root=root).load(workflow_id)


def _manifest(**params: Any) -> dict[str, Any]:
    """只带 params 的货单（title / media_type 缺省为 None）。"""
    return {"params": dict(params)}


# ── 1. 契约形状（名字与字段都不许改名）──────────────────────────────────


def test_契约_错误类型是ValueError的子类() -> None:
    """错误类型必须是 `ValueError` 的子类：`class WorkflowLibraryError(ValueError): ...`。"""
    assert issubclass(WorkflowLibraryError, ValueError)


def test_契约_字段名与顺序照简报() -> None:
    """字段名与顺序都是契约（位置参数构造靠它）。

    ★ `ParamSpec.spots` 是多元组：Director 的提示词两处同写 ⇒ 一个参数要能声明多个落点。
    """
    assert [field.name for field in dataclasses.fields(Workflow)] == [
        "workflow_id",
        "api",
        "manifest",
    ]
    assert [field.name for field in dataclasses.fields(WorkflowManifest)] == [
        "title",
        "media_type",
        "params",
        # P-53（2026-10-18）：死参数（落点不可达）的名字 → 用户可读原因。
        "ignored_params",
        # P-361（2026-10-29）：未显式给种子时，本次提交换一枚随机种子。
        "randomize_seed",
        # P-461-B（2026-11-08）：参数 schema 的世代（只收 int 1）。
        "param_schema_version",
        # B4b-1（2026-11-14）：主落点缺失时的回退映射（只兼容旧用户工作流）。
        "legacy_params",
    ]
    assert [field.name for field in dataclasses.fields(ParamSpec)] == [
        "spots",
        "minimum",
        "maximum",
        "allowed",
        # P-461-B：产品层参数说明（绑定仍只在 spots 里）。
        "schema",
    ]
    assert [field.name for field in dataclasses.fields(LandingSpot)] == [
        "node_id",
        "input_name",
        # 2026-10-17 fl2v 甲方案追加：`None`＝整个值照写；整数＝取第 N 项（0 基）。
        "item_index",
    ]


def test_契约_方法名与构造参数照简报() -> None:
    """构造参数与方法名：`__init__(root)` / `load(workflow_id)` / `inject(workflow, params)`。"""
    assert list(inspect.signature(WorkflowLibrary.__init__).parameters) == ["self", "root"]
    assert list(inspect.signature(WorkflowLibrary.load).parameters) == ["self", "workflow_id"]
    assert list(inspect.signature(WorkflowLibrary.inject).parameters) == [
        "self",
        "workflow",
        "params",
    ]


def test_契约_四个数据类都是冻结的() -> None:
    """四个数据类都是 `frozen=True`；`LandingSpot` 同此。"""
    with pytest.raises(dataclasses.FrozenInstanceError):
        ParamSpec(spots=(LandingSpot("3", "steps"),)).spots = ()  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        LandingSpot(node_id="3", input_name="steps").node_id = "5"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        WorkflowManifest(title=None, media_type=None, params={}).title = "x"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        Workflow(workflow_id="w", api={}, manifest=None).workflow_id = "v"  # type: ignore[misc]


def test_契约_ParamSpec的边界字段默认是None() -> None:
    """`minimum` / `maximum` / `allowed` 的默认值都是 `None`。"""
    spec = ParamSpec(spots=(LandingSpot("3", "steps"),))
    assert (spec.minimum, spec.maximum, spec.allowed) == (None, None, None)


def test_契约_ParamSpec的落点至少一个() -> None:
    """★ 零个落点＝这个参数**没有去处**——那正是本模块最不许发生的事（静默丢弃；
    `inject` 遇到它只会"什么都没写"却当成成功）。所以拒在构造这一层，不等注入时才现形。"""
    with pytest.raises(WorkflowLibraryError):
        ParamSpec(spots=())


# ── 2. 目录三级兜底（参数 → env → 默认）─────────────────────────────────


def test_目录_参数优先于env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """第 1 级：显式 root 压过两个 env（P-198 起 `STARDUST_DATA_DIR` 也在场）。"""
    from engines.workflow_library import STARDUST_DATA_DIR_ENV_VAR

    monkeypatch.setenv(WORKFLOW_DIR_ENV_VAR, str(tmp_path / "从env来"))
    monkeypatch.setenv(STARDUST_DATA_DIR_ENV_VAR, str(tmp_path / "数据根"))
    library = WorkflowLibrary(root=tmp_path / "从参数来")
    assert library.root == tmp_path / "从参数来"


def test_目录_没参数时读env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """第 2 级：`COMFYUI_WORKFLOW_DIR` 压过 `STARDUST_DATA_DIR` 派生（显式配置完全接管）。"""
    from engines.workflow_library import STARDUST_DATA_DIR_ENV_VAR

    monkeypatch.setenv(WORKFLOW_DIR_ENV_VAR, str(tmp_path / "从env来"))
    monkeypatch.setenv(STARDUST_DATA_DIR_ENV_VAR, str(tmp_path / "数据根"))
    assert WorkflowLibrary().root == tmp_path / "从env来"


def test_目录_没参数也没env时用默认的相对路径(monkeypatch: pytest.MonkeyPatch) -> None:
    """第 4 级：默认不是绝对路径、也不是包内路径——是**相对当前工作目录**的那一个。"""
    from engines.workflow_library import STARDUST_DATA_DIR_ENV_VAR

    monkeypatch.delenv(WORKFLOW_DIR_ENV_VAR, raising=False)
    monkeypatch.delenv(STARDUST_DATA_DIR_ENV_VAR, raising=False)
    assert WORKFLOW_DIR_ENV_VAR == "COMFYUI_WORKFLOW_DIR"
    assert STARDUST_DATA_DIR_ENV_VAR == "STARDUST_DATA_DIR"
    assert DEFAULT_WORKFLOW_DIR_NAME == "comfyui-workflows"
    assert WorkflowLibrary().root == Path("comfyui-workflows")


def test_目录_第3级_STARDUST_DATA_DIR下派生出comfyui_workflows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-198 第 3 级：没配显式 root 与 `COMFYUI_WORKFLOW_DIR` 时跟随数据根。

    Why 派生名仍叫 `comfyui-workflows`：与既有默认同名，只换父目录——用户"该把工作流
    放哪"的心智与错误文案都不用改（661 真栈：数据根搬走后流程库必须跟着走）。
    """
    from engines.workflow_library import STARDUST_DATA_DIR_ENV_VAR

    monkeypatch.delenv(WORKFLOW_DIR_ENV_VAR, raising=False)
    data_dir = tmp_path / "数据根"
    monkeypatch.setenv(STARDUST_DATA_DIR_ENV_VAR, str(data_dir))
    assert WorkflowLibrary().root == data_dir / DEFAULT_WORKFLOW_DIR_NAME


def test_目录_STARDUST_DATA_DIR是空串时按没配处理并告警(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """空/纯空白与另外两级的判据同源（`_is_blank`）：继续往下找并告警。"""
    from engines.workflow_library import STARDUST_DATA_DIR_ENV_VAR

    monkeypatch.delenv(WORKFLOW_DIR_ENV_VAR, raising=False)
    monkeypatch.setenv(STARDUST_DATA_DIR_ENV_VAR, "   ")
    with caplog.at_level(logging.WARNING):
        library = WorkflowLibrary()
    assert library.root == Path(DEFAULT_WORKFLOW_DIR_NAME)
    assert any(
        STARDUST_DATA_DIR_ENV_VAR in record.getMessage() and "空串" in record.getMessage()
        for record in caplog.records
    )


def test_目录_STARDUST_DATA_DIR派生目录不存在时_响亮报错且不回落cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-198 硬要求：派生了但目录不存在 ⇒ 报「目录不存在」，**不回落**到 CWD 的默认目录。

    反证摆法：CWD 里放一个合法的 `comfyui-workflows`（里面有 `from-cwd.json`）。若实现
    回落到默认相对路径，`list_workflows()` 会读到它、根本不会抛——所以这条用例的判据
    是"抛 + 文案指向派生路径"，不是"结果为空"。
    """
    from engines.workflow_library import STARDUST_DATA_DIR_ENV_VAR

    data_dir = tmp_path / "数据根"
    data_dir.mkdir()
    cwd = tmp_path / "cwd"
    cwd_library = cwd / DEFAULT_WORKFLOW_DIR_NAME
    cwd_library.mkdir(parents=True)
    _write_json(cwd_library / "from-cwd.json", _BASE_API)

    monkeypatch.delenv(WORKFLOW_DIR_ENV_VAR, raising=False)
    monkeypatch.setenv(STARDUST_DATA_DIR_ENV_VAR, str(data_dir))
    monkeypatch.chdir(cwd)

    library = WorkflowLibrary()
    expected = data_dir / DEFAULT_WORKFLOW_DIR_NAME
    assert library.root == expected

    with pytest.raises(WorkflowLibraryError) as caught:
        library.list_workflows()
    message = str(caught.value)
    assert "目录不存在" in message
    assert str(expected) in message

    with pytest.raises(WorkflowLibraryError) as caught_load:
        library.load("from-cwd")
    assert "目录不存在" in str(caught_load.value)


def test_目录_参数收字符串(tmp_path: Path) -> None:
    """签名是 `Path | str | None`——给字符串也要收。"""
    assert WorkflowLibrary(root=str(tmp_path)).root == tmp_path


def test_目录_env是空串或纯空白时按没配处理并告警(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """与 `src/engines/comfyui_client.py` 的 `_resolve_base_url` 判据相同：空/纯空白＝"配了但没填"，往下找并**打警告**。

    ★ 这一格必须**不给 root**——给了参数就轮不到 env 出场（参数在四级里最优先），
    那样测的是"参数优先"，不是这一格。"""
    from engines.workflow_library import STARDUST_DATA_DIR_ENV_VAR

    monkeypatch.setenv(WORKFLOW_DIR_ENV_VAR, "   ")
    monkeypatch.delenv(STARDUST_DATA_DIR_ENV_VAR, raising=False)
    with caplog.at_level(logging.WARNING):
        library = WorkflowLibrary()
    assert library.root == Path(DEFAULT_WORKFLOW_DIR_NAME)
    assert any("空串" in record.getMessage() for record in caplog.records)


def test_目录_参数是纯空白的Path时也按没配处理并告警(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """★ `Path(" ")` 与 `" "` 必须**同一种待遇**。

    签名是 `Path | str | None`，只认 str 的判空会让同一件事按传入类型分成两种行为——
    `root=" "` 往下找，而 `root=Path(" ")` 一路走到 `is_dir()` 失败、报出
    「工作流目录不存在： 」这种看上去像空白的文案。
    """
    from engines.workflow_library import STARDUST_DATA_DIR_ENV_VAR

    monkeypatch.delenv(WORKFLOW_DIR_ENV_VAR, raising=False)
    monkeypatch.delenv(STARDUST_DATA_DIR_ENV_VAR, raising=False)
    with caplog.at_level(logging.WARNING):
        library = WorkflowLibrary(root=Path(" "))
    assert library.root == Path(DEFAULT_WORKFLOW_DIR_NAME)
    assert any("空串" in record.getMessage() for record in caplog.records)


def test_目录_参数是Path点号时照收_不当成没配(tmp_path: Path) -> None:
    """边界记档：`Path("")` 在 pathlib 里**构造时就等于 `Path(".")`**——我方拿不到那个
    空串，只能当"当前目录"。所以"空白才按没配处理"这条不会把 `.` 误伤成没配。"""
    assert Path("") == Path(".")
    assert WorkflowLibrary(root=Path("")).root == Path(".")


# ── 3. 加载：正常与缺省 ────────────────────────────────────────────────


def test_加载_正常_工作流本体与货单都对(tmp_path: Path) -> None:
    """`<id>.json` 必需、`<id>.manifest.json` 可选；货单用 `title` / `media_type` / `params` 三个键。"""
    workflow = _load(
        tmp_path,
        workflow_id="h3_t2v",
        manifest={
            "title": "H3 样片段",
            "media_type": "video",
            "params": {
                "steps": {"node": "3", "input": "steps", "min": 1, "max": 50},
                "size": {"node": "5", "input": "size", "allowed": ["1280x720", "720x1280"]},
            },
        },
    )
    assert workflow.workflow_id == "h3_t2v"
    assert workflow.api == _BASE_API
    assert workflow.manifest is not None
    assert workflow.manifest.title == "H3 样片段"
    assert workflow.manifest.media_type == "video"
    # 货单的 min/max 落在 ParamSpec 的 minimum/maximum 上（两处名字不同是契约本身）
    assert workflow.manifest.params["steps"] == ParamSpec(
        spots=(LandingSpot("3", "steps"),), minimum=1, maximum=50
    )
    assert workflow.manifest.params["size"] == ParamSpec(
        spots=(LandingSpot("5", "size"),), allowed=("1280x720", "720x1280")
    )


def test_加载_无货单时manifest是None(tmp_path: Path) -> None:
    """货单可选：没有它就是 `None`，不是"一份空货单"。"""
    assert _load(tmp_path).manifest is None


def test_加载_货单在但没params键时是空映射(tmp_path: Path) -> None:
    """货单只管 `title` / `media_type` 也合法——此时没有任何声明，注入全走键约定。"""
    workflow = _load(tmp_path, manifest={"title": "只有标题"})
    assert workflow.manifest is not None
    assert workflow.manifest.title == "只有标题"
    assert workflow.manifest.media_type is None
    assert dict(workflow.manifest.params) == {}


def test_加载_title与media_type缺省时是None(tmp_path: Path) -> None:
    workflow = _load(tmp_path, manifest=_manifest())
    assert workflow.manifest is not None
    assert workflow.manifest.title is None
    assert workflow.manifest.media_type is None


# ── 4. 加载：界面格式必须拦（真踩过的坑）────────────────────────────────


def test_加载_界面格式带nodes与links_被拦_文案含提交格式(tmp_path: Path) -> None:
    """界面格式 POST 上去云端直接 500（把 `id`/`version` 当节点解析）。

    ⇒ 拦在**加载**这一层，文案要能让人看懂"这是界面格式，要的是提交格式"。
    """
    _write_json(tmp_path / "w.json", _UI_FORMAT)
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load("w")
    message = str(caught.value)
    assert "界面格式" in message
    assert "提交格式" in message


def test_加载_界面格式只有nodes也拦(tmp_path: Path) -> None:
    """`nodes` / `links` 各自独立就是判据——只带一个也够。"""
    _write_json(tmp_path / "w.json", {"nodes": [{"id": 3, "type": "KSampler"}]})
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load("w")
    assert "界面格式" in str(caught.value)


def test_加载_界面格式只有links也拦(tmp_path: Path) -> None:
    _write_json(tmp_path / "w.json", {"links": [[1, 3, 0, 5, 0, "IMAGE"]]})
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load("w")
    assert "界面格式" in str(caught.value)


def test_界面格式的判据就是这两个键_钉住字面值() -> None:
    """顶层**带 `nodes` / `links`** 的必须拦——键名本身就是合同，钉住。"""
    assert UI_FORMAT_MARKER_KEYS == ("nodes", "links")


# ★ 这一格专门把「认键」和「认形状」**两条路分开**。
# 合同是认键的，判据一旦退化成"只认形状"，真实界面导出照样拦得住（那边 `nodes` 是数组），
# 单测就全绿了。所以这里把这两个键的**值写成合法的节点对象**：形状那条路放它过，
# 只有认键那条路拦得住——顶层只要出现这两个键，值长什么样都不许过。
@pytest.mark.parametrize("marker", ["nodes", "links"])
def test_加载_顶层带nodes或links就拦_与那个值长什么样无关(tmp_path: Path, marker: str) -> None:
    api = {**_BASE_API, marker: {"class_type": "KSampler", "inputs": {"steps": 20}}}
    _write_json(tmp_path / "w.json", api)
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load("w")
    message = str(caught.value)
    assert "界面格式" in message
    assert marker in message


def test_加载_顶层是数组时_不是提交格式(tmp_path: Path) -> None:
    _write_json(tmp_path / "w.json", [{"class_type": "KSampler"}])
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load("w")
    assert "提交格式" in str(caught.value)


def test_加载_顶层是null时_不是提交格式(tmp_path: Path) -> None:
    _write_json(tmp_path / "w.json", None)
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load("w")
    assert "提交格式" in str(caught.value)


def test_加载_顶层有非节点成员时_不是提交格式(tmp_path: Path) -> None:
    """界面格式改用别的键名时（`last_node_id` 这类数字成员）也拦得住——正是那串数字
    （`id`/`version`）让服务端崩掉。"""
    _write_json(tmp_path / "w.json", {"last_node_id": 5, **_BASE_API})
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load("w")
    assert "提交格式" in str(caught.value)


def test_加载_节点缺class_type时_不是提交格式(tmp_path: Path) -> None:
    """提交格式里每个节点带 `class_type` / `inputs`；缺 `class_type` 就不是提交格式。"""
    _write_json(tmp_path / "w.json", {"3": {"inputs": {"steps": 20}}})
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load("w")
    message = str(caught.value)
    assert "提交格式" in message
    assert "class_type" in message
    # ★ 文案不许声称闸要求 `inputs`——它只查 `class_type`（文案与检查必须对齐：
    #   检查里没有 `inputs` 那半句）。
    assert "都要带" not in message


def test_加载_空对象的工作流照收(tmp_path: Path) -> None:
    """`{}` 是退化但**合法**的提交格式（零个节点）——我方不替服务端判它非法。
    真有问题会在注入那一步炸出来（参数找不到落点）。"""
    assert _load(tmp_path, api={}).api == {}


def test_加载_节点缺inputs照收_闸只查class_type(tmp_path: Path) -> None:
    """★ 本闸的职责是**挡界面格式**，不是完整格式校验
    ⇒ **不要求** `inputs` 必须存在（加了只会在将来误伤）。

    这一格钉的是**行为**（能加载），不是文案——文案与检查对齐后，两边说的是同一件事：
    闸只查 `class_type` 这一格。
    """
    api = {
        "3": {"class_type": "KSampler", "inputs": {"steps": 20}},
        "5": {"class_type": "EmptyLatentImage"},
    }
    assert _load(tmp_path, api=api).api == api


# ── 5. 加载：文件 / 目录 / 编码 ─────────────────────────────────────────


def test_加载_文件不存在_文案能看出是哪个id(tmp_path: Path) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load("h3_t2v")
    message = str(caught.value)
    assert "h3_t2v" in message
    assert str(tmp_path / "h3_t2v.json") in message


def test_加载_目录不存在时_文案指向目录(tmp_path: Path) -> None:
    """`目录不存在` 与 `文件不存在` 是两种错（配错盘 vs 这个 id 不在）——文案要分得开。"""
    missing = tmp_path / "根本没有这个目录"
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=missing).load("h3_t2v")
    message = str(caught.value)
    assert "目录" in message
    assert str(missing) in message


def test_加载_JSON坏了时_抛本模块的错(tmp_path: Path) -> None:
    (tmp_path / "w.json").write_text("{不是 JSON", encoding="utf-8")
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load("w")
    assert "JSON" in str(caught.value)


def test_加载_不是UTF8时_抛本模块的错(tmp_path: Path) -> None:
    """Windows 上记事本存 GBK 是高频事故——那会抛 `UnicodeDecodeError`，
    而它**不是** `WorkflowLibraryError`，调用方按本模块 catch 就漏了。所以要在这一层收住。"""
    (tmp_path / "w.json").write_bytes("中文".encode("gbk"))
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load("w")
    assert "UTF-8" in str(caught.value)


# ── 6. 加载：id 本身要挡（外部输入，防目录穿越）─────────────────────────


@pytest.mark.parametrize("bad_id", ["../越出目录", "子目录/w", "..\\windows分隔符", "C:w"])
def test_加载_id带路径分隔符或盘符时_被拦(tmp_path: Path, bad_id: str) -> None:
    """工程规范底线第 6 条（外部输入必须校验与清洗，防范注入）＋ "一个目录、每条
    工作流一个文件"的目录约定：id 只能是**文件名**，带分隔符就能越出工作流目录去读盘上任何东西。

    `C:w` 那一格是**盘符相对路径**——`root / "C:w.json"` 在 Windows 上会把 `root` 整个
    顶掉，只靠"查分隔符"的黑名单拦不住它。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load(bad_id)
    assert "workflow_id" in str(caught.value)


@pytest.mark.parametrize("bad_id", [".", "..", ""])
def test_加载_id是空串或点点时_被拦(tmp_path: Path, bad_id: str) -> None:
    with pytest.raises(WorkflowLibraryError):
        WorkflowLibrary(root=tmp_path).load(bad_id)


def test_加载_id不是字符串时_被拦(tmp_path: Path) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load(None)  # type: ignore[arg-type]
    assert "workflow_id" in str(caught.value)


# ── 7. 加载：货单形状（外部输入，逐格校验）──────────────────────────────


def test_货单不是对象时_抛错(tmp_path: Path) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest=["别的东西"])
    assert "货单" in str(caught.value)


def test_货单的params不是对象时_抛错(tmp_path: Path) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest={"params": ["steps"]})
    assert "params" in str(caught.value)


@pytest.mark.parametrize("raw", [{"input": "steps"}, {"node": "3"}, {"node": "", "input": "steps"}])
def test_货单的声明缺node或input时_抛错(tmp_path: Path, raw: dict[str, Any]) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest=_manifest(steps=raw))
    message = str(caught.value)
    assert "steps" in message
    assert "node" in message and "input" in message


def test_货单的声明有未知键时_抛错并点名(tmp_path: Path) -> None:
    """★ 这一格最值钱：`min` 写成 `minimum`（顺着 ParamSpec 的字段名写）是**极可能**的
    笔误，而漏读它的后果是**静默**的——边界没声明上 ⇒ 越界值一路提交到云端，而云端
    **可能悄悄改尺寸出片**。所以宁可不认这个键。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "minimum": 1}))
    message = str(caught.value)
    assert "minimum" in message
    assert "min" in message


def test_货单顶层有未知键时_抛错并点名(tmp_path: Path) -> None:
    """`params` 拼成 `param` 同理：漏读它 = 所有声明都不生效（全走键约定）。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest={"param": {"steps": {"node": "3", "input": "steps"}}})
    assert "param" in str(caught.value)


@pytest.mark.parametrize("bad_bound", ["1", True, [1], None])
def test_货单的min不是数字时_抛错(tmp_path: Path, bad_bound: Any) -> None:
    """`true` / `"1"` 都不是数字：JSON 里写错类型时，静默当成 1 比报错更糟。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "min": bad_bound}))
    message = str(caught.value)
    assert "min" in message
    assert "数字" in message


def test_货单的max不是数字时_抛错(tmp_path: Path) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "max": "50"}))
    assert "max" in str(caught.value)


@pytest.mark.parametrize("bad_allowed", ["1280x720", [1, 2], {"a": 1}])
def test_货单的allowed不是字符串数组时_抛错(tmp_path: Path, bad_allowed: Any) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest=_manifest(size={"node": "5", "input": "size", "allowed": bad_allowed}))
    assert "allowed" in str(caught.value)


@pytest.mark.parametrize("bad_title", [1, ["x"]])
def test_货单的title不是字符串时_抛错(tmp_path: Path, bad_title: Any) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest={"title": bad_title})
    assert "title" in str(caught.value)


def test_货单的media_type不是字符串时_抛错(tmp_path: Path) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest={"media_type": 3})
    assert "media_type" in str(caught.value)


def test_货单的media_type不被那三种值限死(tmp_path: Path) -> None:
    """`"image" | "video" | "audio"` 是**举例**（且可空）⇒ 只校验它是字符串，
    不当封闭枚举（紧了会挡掉将来合法的第四类）。"""
    workflow = _load(tmp_path, manifest={"media_type": "3d"})
    assert workflow.manifest is not None
    assert workflow.manifest.media_type == "3d"


def test_货单的声明里min与max可以只给一个(tmp_path: Path) -> None:
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "min": 1}))
    assert workflow.manifest is not None
    assert workflow.manifest.params["steps"].minimum == 1
    assert workflow.manifest.params["steps"].maximum is None


# ── 8. 注入：落点解析（货单驱动 / 键约定兜底 / 找不到就抛）──────────────


def test_注入_货单声明的落点正确(tmp_path: Path) -> None:
    workflow = _load(
        tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "min": 1, "max": 50})
    )
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": 30})
    assert out["3"]["inputs"]["steps"] == 30
    assert out["5"]["inputs"]["size"] == "1280x720"


def test_注入_无货单时按键约定落(tmp_path: Path) -> None:
    """键约定：参数名写成 `"<节点id>.<输入名>"`（例如 `"3.steps"`）。"""
    out = WorkflowLibrary(root=tmp_path).inject(_load(tmp_path), {"3.steps": 42})
    assert out["3"]["inputs"]["steps"] == 42


def test_注入_有货单但参数没声明时也走键约定(tmp_path: Path) -> None:
    """货单**没声明**的（或整条没有货单的）⇒ 按**键约定**落。"""
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps"}))
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"5.size": "720x1280"})
    assert out["5"]["inputs"]["size"] == "720x1280"


def test_注入_货单声明的落点优先于键约定(tmp_path: Path) -> None:
    """同一个参数名既可以声明、又能被键约定解析时，**声明赢**。
    这里把名字取成货单里的 `steps`，落点故意指向另一个节点，看它认哪个。"""
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "5", "input": "size"}))
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": "720x1280"})
    assert out["5"]["inputs"]["size"] == "720x1280"
    assert out["3"]["inputs"]["steps"] == 20


# 盘上那条**真货单**的目录（只读；本节其余用例全在 tmp_path 里造）。
_REAL_WORKFLOW_DIR = Path(__file__).resolve().parents[2] / "comfyui-workflows"


def test_注入_真货单_h3_t2v的时长声明与键约定落同一处() -> None:
    """盘上真货单（`comfyui-workflows/h3_t2v.manifest.json`）的 `duration` 声明：
    节点 `140:133`（`PrimitiveFloat`）的输入 `value`。

    为什么两条入口都要钉：A9 时长选择那条链写的是**键约定**
    `140:133.value`（`web/src/canvas/cardDuration.ts` 模块头的链路逐跳），而货单现在
    多了一条 `duration` **声明**。声明的匹配键是**参数名**（`inject` 里
    `manifest.params.get(name)`），所以两者是同一个落点的两条入口：
      - `{"duration": 10}` ⇒ **货单声明优先**（这个名字键约定也切不出两半）；
      - `{"140:133.value": "10"}` ⇒ 货单没声明这个名字 ⇒ **键约定兜底**，落同一处。

    改坏了它会怎么红（两侧都当场拔过）：少写这条声明 ⇒ `manifest.params["duration"]`
    当场 `KeyError`（用例红）；manifest 里 node/input 写错 ⇒ `inject` 抛"找不到落点"
    （那条文案由第 8 节的合成用例 `test_注入_货单声明了但节点不存在_抛错并点名参数` 钉着）。
    """
    library = WorkflowLibrary(root=_REAL_WORKFLOW_DIR)
    workflow = library.load("h3_t2v")

    manifest = workflow.manifest
    assert manifest is not None
    spec = manifest.params["duration"]
    assert [(spot.node_id, spot.input_name) for spot in spec.spots] == [("140:133", "value")]

    original_prompt = workflow.api["140:131"]["inputs"]["prompt"]
    declared = library.inject(workflow, {"duration": 10})
    assert declared["140:133"]["inputs"]["value"] == 10
    assert declared["140:131"]["inputs"]["prompt"] == original_prompt  # 别的格不动

    by_convention = library.inject(workflow, {"140:133.value": "10"})
    assert by_convention["140:133"]["inputs"]["value"] == "10"
    assert by_convention["140:131"]["inputs"]["prompt"] == original_prompt


def test_注入_同一落点两个键_后写赢() -> None:
    """同一落点同时出现 manifest 名与键约定名时，**后写的静默赢**。

    这是事实（不是本模块的设计选择）：`inject` 按 `params.items()` 的顺序逐条写
    同一落点（`workflow_library.py::WorkflowLibrary.inject` 的 `for name, value in
    params.items()`），两条都落 `140:133.value`，后一条覆盖前一条。

    ⇒ 前端必须保证**不同时产出两个键**：写 manifest 名 `duration` 时删掉旧键
    `140:133.value`（`web/src/canvas/cardParamCore.ts` 的 `mergeCardParam`
    `legacyParamKeys`）。本用例把那条约束背后的后端事实钉死。
    """
    library = WorkflowLibrary(root=_REAL_WORKFLOW_DIR)
    workflow = library.load("h3_t2v")

    out = library.inject(workflow, {"duration": "10", "140:133.value": "12"})
    assert out["140:133"]["inputs"]["value"] == "12"


def test_注入_货单声明了但节点不存在_抛错并点名参数(tmp_path: Path) -> None:
    """货单声明了落点、节点却不存在 ⇒ 抛错并点名参数。★ 不许静默丢弃。"""
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "99", "input": "steps"}))
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": 30})
    message = str(caught.value)
    assert "steps" in message
    assert "找不到落点" in message
    assert "99" in message


def test_注入_货单声明了但输入名不存在_抛错并列出已有输入(tmp_path: Path) -> None:
    """`step` 写成 `steps` 这种笔误，文案里把**现有的输入名**列出来才救得回来。"""
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "step"}))
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": 30})
    message = str(caught.value)
    assert "找不到落点" in message
    assert "seed" in message  # 节点 3 现有输入之一（列出来供人对照）


def test_注入_无货单且键里没有点_抛错(tmp_path: Path) -> None:
    """没货单、键又不含 `.` ⇒ 解析不出落点。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(_load(tmp_path), {"steps": 30})
    message = str(caught.value)
    assert "steps" in message
    assert "找不到落点" in message


@pytest.mark.parametrize("bad_key", [".steps", "3.", "3.steps.extra"])
def test_注入_键约定的两半必须都在(tmp_path: Path, bad_key: str) -> None:
    """`.steps` / `3.` 两半缺一不可；`3.steps.extra` 的输入名解析成 `steps.extra`
    （按**第一个**点切：节点 id 是服务端给的那一串，不许含点；输入名这一侧才是自由文本）。
    ⇒ 输入名 `steps.extra` 在节点 3 上不存在 ⇒ 抛。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(_load(tmp_path), {bad_key: 30})
    assert bad_key in str(caught.value)


def test_注入_键约定的节点不存在_抛错(tmp_path: Path) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(_load(tmp_path), {"99.steps": 30})
    message = str(caught.value)
    assert "99" in message
    assert "找不到落点" in message


def test_注入_键约定的输入名不存在_抛错(tmp_path: Path) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(_load(tmp_path), {"3.steps2": 30})
    message = str(caught.value)
    assert "steps2" in message
    assert "找不到落点" in message


def test_注入_参数名不是字符串时_抛错(tmp_path: Path) -> None:
    """`params` 是外部输入（画布/用户给的），键也照工程规范第 6 条校验。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(_load(tmp_path), {3: 30})  # type: ignore[dict-item]
    assert "参数名" in str(caught.value)


def test_注入_多参数里坏的那条被点名(tmp_path: Path) -> None:
    """一条坏不能只报"有个参数找不到落点"——要点出**是哪个**，否则还得自己二分。"""
    workflow = _load(
        tmp_path,
        manifest=_manifest(size={"node": "5", "input": "size", "allowed": ["1280x720"]}),
    )
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"3.steps": 30, "size": "9999x9999"})
    message = str(caught.value)
    assert "size" in message
    assert "9999x9999" in message


@pytest.mark.parametrize("bad_api", [["not", "a", "mapping"], "just-a-string", None, 3])
def test_注入_工作流本体不是对象时_抛本模块的错(tmp_path: Path, bad_api: Any) -> None:
    """**手搓** `Workflow` 且 `api` 不是 Mapping 时，`inject` 不许漏出
    裸 `AttributeError`（`copy.deepcopy` 照收，到 `_missing_landing_reason` 里
    `api.get(...)` 才炸）——公共 API 只该漏本模块自己的错
    （`WorkflowLibraryError` 同时是 `ValueError`）。

    ★ 判据就是"抛的是不是本模块的错"：裸 `AttributeError` 会把 `pytest.raises` 这条断言
    直接掀掉（这正是它现在红的相），不是靠文案措辞。
    """
    workflow = Workflow(workflow_id="hand-made", api=bad_api, manifest=None)
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"3.steps": 30})
    message = str(caught.value)
    # 文案要点出**是哪一格**坏了、以及**实际收到了什么**（否则人得自己猜）
    assert "api" in message
    assert type(bad_api).__name__ in message


def test_注入_工作流本体不是对象时_货单声明了也照样拦(tmp_path: Path) -> None:
    """★ 货单驱动那条路也走 `_missing_landing_reason`（`workflow_library.py` 的 `inject` 落点循环里）——
    所以这道理子必须拦在**两条路之前**（`inject` 开头），不能只堵键约定那条。"""
    manifest = WorkflowManifest(
        title=None,
        media_type=None,
        params={"steps": ParamSpec(spots=(LandingSpot(node_id="3", input_name="steps"),))},
    )
    workflow = Workflow(workflow_id="hand-made", api=3, manifest=manifest)
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": 30})
    assert "api" in str(caught.value)


@pytest.mark.parametrize("bad_params", [None, ["3.steps"], "3.steps=30", 3])
def test_注入_参数包不是对象时_抛本模块的错(tmp_path: Path, bad_params: Any) -> None:
    """`params` 不是对象时，`inject` 会在 `params.items()` 上漏出
    裸 `AttributeError`——`params` 是**外部输入**（画布载荷／用户给的，工程规范第 6 条），
    公共 API 只该漏本模块自己的错（`WorkflowLibraryError` 同时是 `ValueError`）。

    ★ 判据是"抛的是不是本模块的错"（`isinstance` 断言），不是文案措辞——裸
    `AttributeError` 会直接把 `pytest.raises` 这条断言掀掉，这正是它现在红的相。
    """
    workflow = Workflow(workflow_id="hand-made", api={"3": {"inputs": {"steps": 20}}}, manifest=None)
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, bad_params)
    message = str(caught.value)
    # 文案要点出**是哪一格**坏了、以及**实际收到了什么**（否则人得自己猜）
    assert "params" in message
    assert type(bad_params).__name__ in message


def test_注入_坏的是参数包就点名参数包(tmp_path: Path) -> None:
    """坏的那一格要点对：本体合法、`params` 坏 ⇒ 文案必须指 `params`
    （否则人照着文案去查工作流，查半天什么都查不到）。"""
    workflow = Workflow(workflow_id="hand-made", api={"3": {"inputs": {"steps": 20}}}, manifest=None)
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, "3.steps=30")
    assert "params" in str(caught.value)
    assert "api" not in str(caught.value)


# ── 9. 注入：边界预检（有声明才校验）────────────────────────────────────


def test_边界_低于min抛错(tmp_path: Path) -> None:
    """越界**在本地就抛**，不能指望云端拦。"""
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "min": 10}))
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": 9})
    assert "越界" in str(caught.value)


def test_边界_高于max抛错(tmp_path: Path) -> None:
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "max": 50}))
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": 51})
    assert "越界" in str(caught.value)


@pytest.mark.parametrize("value", [10, 50])
def test_边界_恰好等于上下限放行(tmp_path: Path, value: int) -> None:
    """闭区间——`min`/`max` 是"允许到"的意思，不是开区间。"""
    workflow = _load(
        tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "min": 10, "max": 50})
    )
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": value})
    assert out["3"]["inputs"]["steps"] == value


@pytest.mark.parametrize("value,bad", [(0, False), (-1, True)])
def test_边界_下限是0时也算声明了边界(tmp_path: Path, value: int, bad: bool) -> None:
    """★ 假值陷阱：`0` 是**有效**的边界。写成 `if spec.minimum:` 的实现在这里会漏判，
    而它漏掉的正是一整类参数（步数、起始帧、强度…下限常是 0）。"""
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "min": 0}))
    library = WorkflowLibrary(root=tmp_path)
    if bad:
        with pytest.raises(WorkflowLibraryError):
            library.inject(workflow, {"steps": value})
    else:
        assert library.inject(workflow, {"steps": value})["3"]["inputs"]["steps"] == value


@pytest.mark.parametrize("value,bad", [(0, False), (1, True)])
def test_边界_上限是0时也算声明了边界(tmp_path: Path, value: int, bad: bool) -> None:
    """假值陷阱的另一半：`0` 做上限同样成立。"""
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "max": 0}))
    library = WorkflowLibrary(root=tmp_path)
    if bad:
        with pytest.raises(WorkflowLibraryError):
            library.inject(workflow, {"steps": value})
    else:
        assert library.inject(workflow, {"steps": value})["3"]["inputs"]["steps"] == value


def test_边界_allowed不在表内时抛错(tmp_path: Path) -> None:
    workflow = _load(
        tmp_path,
        manifest=_manifest(size={"node": "5", "input": "size", "allowed": ["1280x720", "720x1280"]}),
    )
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"size": "1920x1080"})
    message = str(caught.value)
    assert "1920x1080" in message
    assert "取值表" in message


def test_边界_allowed在表内时放行(tmp_path: Path) -> None:
    workflow = _load(
        tmp_path,
        manifest=_manifest(size={"node": "5", "input": "size", "allowed": ["1280x720", "720x1280"]}),
    )
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"size": "720x1280"})
    assert out["5"]["inputs"]["size"] == "720x1280"


def test_边界_allowed是逐字比对_不做类型转换(tmp_path: Path) -> None:
    """`"30"` 与 `30` 不是一回事——不做隐式转换（那种"贴心"正是静默改值的温床）。"""
    workflow = _load(
        tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "allowed": ["30"]})
    )
    with pytest.raises(WorkflowLibraryError):
        WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": 30})


def test_边界_没声明边界的参数不校验(tmp_path: Path) -> None:
    """货单**没声明边界**的 ⇒ **不校验**（我们不知道边界，不发明）。"""
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps"}))
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": -99999})
    assert out["3"]["inputs"]["steps"] == -99999


def test_边界_整条工作流没货单时一个数都不校验(tmp_path: Path) -> None:
    out = WorkflowLibrary(root=tmp_path).inject(_load(tmp_path), {"3.steps": -99999})
    assert out["3"]["inputs"]["steps"] == -99999


def test_边界_声明了数值边界但值没法比大小_抛错(tmp_path: Path) -> None:
    """值不是数字（比如手滑给了字符串）时，`<` 会抛 `TypeError`——那是**没穿衣服的**
    异常，调用方按本模块 catch 就漏了。这里收成 `WorkflowLibraryError` 并说清原因。"""
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "min": 1}))
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": "三十"})
    message = str(caught.value)
    assert "steps" in message
    assert "没法比大小" in message


@pytest.mark.parametrize(
    ("value", "bad"),
    [
        ("10", False),
        ("50", False),
        ("25.5", False),
        ("9", True),
        ("51", True),
        ("9.9", True),
        ("50.1", True),
    ],
)
def test_边界_数字边界也吃数字字符串_闭区间(
    tmp_path: Path, value: str, bad: bool
) -> None:
    """★ D-08（2026-10-18）：manifest 写数字 `min/max` 时，**数字字符串值**不该炸。

    卡链把数字参数**一律以字符串**送进来（`web/src/canvas/cardParams.ts` 的"暗雷 #2"；
    `duration` / `layers` / `width` 都是这一形），而货单的 `min`/`max` 是数字。
    这里钉三件事：① 数字字符串按数值比大小；② 闭区间（等于上下限放行）；
    ③ 写回工作流的仍是**原字符串**（只影响比较，不改值）。
    """
    workflow = _load(
        tmp_path,
        manifest=_manifest(steps={"node": "3", "input": "steps", "min": 10, "max": 50}),
    )
    library = WorkflowLibrary(root=tmp_path)
    if bad:
        with pytest.raises(WorkflowLibraryError) as caught:
            library.inject(workflow, {"steps": value})
        assert "越界" in str(caught.value)
        return
    assert library.inject(workflow, {"steps": value})["3"]["inputs"]["steps"] == value


@pytest.mark.parametrize("text", ["三十", "nan", "inf", "-inf", "1e999"])
def test_边界_非数字或非有限字符串_仍然响亮报错(
    tmp_path: Path, text: str
) -> None:
    """D-08 只放行**有限**数字字符串；`nan`/`inf` 的 `<` 恒为假，放过去就是静默放行。"""
    workflow = _load(
        tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "min": 10})
    )
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": text})
    assert "没法比大小" in str(caught.value)


@pytest.mark.parametrize(
    ("minimum", "maximum", "value", "bad"),
    [
        ("10", "50", 25, False),  # 边界是数字字符串、值是数字
        ("10", "50", "25", False),  # 两边都是字符串
        ("10", None, 9, True),
        (None, "50", 51, True),
    ],
)
def test_边界_边界写成数字字符串也支持(
    tmp_path: Path, minimum: Any, maximum: Any, value: Any, bad: bool
) -> None:
    """手搓 `ParamSpec` 时边界可能是字符串（dataclass 不做运行时型别检查）——判据一致。

    manifest 那条路仍只收数字（`_optional_bound` 的闸不放松）；这里守的是
    `_require_within_bounds` 自身的防御面。
    """
    workflow = Workflow(
        workflow_id="manual",
        api={"3": {"class_type": "KSampler", "inputs": {"steps": 20}}},
        manifest=WorkflowManifest(
            title=None,
            media_type=None,
            params={
                "steps": ParamSpec(
                    spots=(LandingSpot("3", "steps"),),
                    minimum=minimum,  # type: ignore[arg-type]
                    maximum=maximum,  # type: ignore[arg-type]
                )
            },
        ),
    )
    library = WorkflowLibrary(root=tmp_path)
    if bad:
        with pytest.raises(WorkflowLibraryError) as caught:
            library.inject(workflow, {"steps": value})
        assert "越界" in str(caught.value)
        return
    assert library.inject(workflow, {"steps": value})["3"]["inputs"]["steps"] == value


def test_边界_非JSON面的数值类型仍按数字比较(tmp_path: Path) -> None:
    """直接拿值比 `<`，`Decimal`/`Fraction` 这类类型本来就能用——D-08 的
    归一化只该**加**数字字符串这一格，不许把原有的数值类型面收窄掉。"""
    from decimal import Decimal

    workflow = _load(
        tmp_path,
        manifest=_manifest(steps={"node": "3", "input": "steps", "min": 10, "max": 50}),
    )
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": Decimal("25.5")})
    assert out["3"]["inputs"]["steps"] == Decimal("25.5")


def test_边界_同一格同时声明数值边界与取值表时_数值过不了取值表(tmp_path: Path) -> None:
    """★ 这一格记的是**契约类型**带来的一个后果，不是实现选择：

    `allowed` 是**字符串**表，`min`/`max` 是**数字**边界；两者都声明时，
    一个数值型输入永远过不了 `allowed`——`30` 不等于 `"30"`（按字面值比对，不做隐式转换）。

    ⇒ 取值表给**字符串型**输入用（尺寸、模式），数值边界给**数字型**输入用（步数、时长）；
    同一格上都写不是"更保险"，是**必挂**。记在这里，免得将来有人按"多声明一层更稳"去写。

    ★ 待办：这条要改成**加载时就拒**（fail fast）＋明确文案；落那一件时，本条用例与
    `_require_within_bounds` 里那条取值表校验一起改。"""
    workflow = _load(
        tmp_path,
        manifest=_manifest(
            steps={"node": "3", "input": "steps", "min": 1, "max": 50, "allowed": ["30"]}
        ),
    )
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": 30})
    assert "取值表" in str(caught.value)


def test_边界_越界时原对象一点没动(tmp_path: Path) -> None:
    """越界抛在**写进去之前**（**提交前**报错、**注入前**先校验）——抛错路径上也
    不许留半个改动。"""
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps", "min": 10}))
    before = copy.deepcopy(workflow.api)
    with pytest.raises(WorkflowLibraryError):
        WorkflowLibrary(root=tmp_path).inject(workflow, {"steps": 9})
    assert workflow.api == before


# ── 10. 注入：不改动原对象（纯函数性）──────────────────────────────────


def test_注入_不改动原Workflow的api(tmp_path: Path) -> None:
    """注入**不改动原对象**：深拷而不是浅拷——浅拷只挡住"顶层换键"，
    `out["3"]["inputs"]["steps"] = x` 会**穿透**到原对象里去。"""
    workflow = _load(tmp_path)
    before = copy.deepcopy(workflow.api)
    WorkflowLibrary(root=tmp_path).inject(workflow, {"3.steps": 42})
    assert workflow.api == before
    assert workflow.api["3"]["inputs"]["steps"] == 20


def test_注入_返回的是新对象_连嵌套也不共享(tmp_path: Path) -> None:
    workflow = _load(tmp_path)
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"3.steps": 42})
    assert out is not workflow.api
    assert out["3"] is not workflow.api["3"]
    assert out["3"]["inputs"] is not workflow.api["3"]["inputs"]


def test_注入_空参数时返回等值的新对象(tmp_path: Path) -> None:
    workflow = _load(tmp_path)
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {})
    assert out == workflow.api
    assert out is not workflow.api


def test_注入_值也不与调用方共享可变对象(tmp_path: Path) -> None:
    """同一个不变式往下一层：值是 list（比如参考图文件名表）时，按引用落进去等于
    调用方事后改自己那份就把"已注入的工作流"也改了——那种串改查起来极难。"""
    filenames = ["a.png", "b.png"]
    out = WorkflowLibrary(root=tmp_path).inject(_load(tmp_path), {"3.seed": filenames})
    assert out["3"]["inputs"]["seed"] == filenames
    assert out["3"]["inputs"]["seed"] is not filenames


def test_注入_原workflow里的其它节点与键一个不动(tmp_path: Path) -> None:
    workflow = _load(tmp_path)
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"3.steps": 42})
    assert set(out) == set(workflow.api)
    assert out["5"] == workflow.api["5"]
    assert out["3"]["class_type"] == "KSampler"
    assert out["3"]["inputs"]["seed"] == 7


# ── 11. 多点落：一个逻辑参数多处同写 ──────────────────────────────────
#
# Director 工作流的**提示词有两份**（widget `global_prompt` 与 `timeline_data` 内的
# `global.prompt`），只改一份会造成两处不一致 → **注入时同写**，此不变式由测试守着。
#
# 参数要能声明多个落点，所以 `ParamSpec` 用 `spots`（≥1 个落点）承载这条不变式。
# 本节把多点落的**形状／注入／报错**三面都钉住。形状类用例（货单写法）与第 7 节同族，
# 集中放这里是为了"多点落"一眼可见。

# 一个**仿 Director 形状**的本体：提示词挂在同一节点的两个输入上
# （`global_prompt` ＋ `timeline_data` 并存）。
_DIRECTOR_API: dict[str, Any] = {
    "5": {
        "class_type": "MiniMaxH3Director",
        "inputs": {
            "global_prompt": "旧提示词",
            "timeline_data": "{}",
            "duration": 5,
        },
    },
    "9": {"class_type": "MiniMaxH3Director", "inputs": {"global_prompt": "旧提示词", "steps": 20}},
}


def test_多点落_单点写法归一到一元组(tmp_path: Path) -> None:
    """货单的**单点**写法照旧（`{"node","input"}`），只是在契约里归一成 1 元组——
    老货单不用改写。"""
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps"}))
    assert workflow.manifest is not None
    assert workflow.manifest.params["steps"].spots == (LandingSpot("3", "steps"),)


def test_多点落_spots写法收成多元组且保序(tmp_path: Path) -> None:
    """`spots` 写法的例子：`{"spots": [{"node":"1","input":"global_prompt"},
    {"node":"2","input":"timeline_data"}]}` ⇒ 2 元组，**顺序照货单写的**。"""
    workflow = _load(
        tmp_path,
        manifest=_manifest(
            prompt={
                "spots": [
                    {"node": "1", "input": "global_prompt"},
                    {"node": "2", "input": "timeline_data"},
                ]
            }
        ),
    )
    assert workflow.manifest is not None
    assert workflow.manifest.params["prompt"].spots == (
        LandingSpot("1", "global_prompt"),
        LandingSpot("2", "timeline_data"),
    )


def test_多点落_同节点两个输入也收(tmp_path: Path) -> None:
    """同节点两落点的形状：**同一个节点**的两个输入（`global_prompt` / `timeline_data`）。
    两点落在同一个节点上是合法输入，不是笔误。"""
    workflow = _load(
        tmp_path,
        api=_DIRECTOR_API,
        manifest=_manifest(
            prompt={
                "spots": [
                    {"node": "5", "input": "global_prompt"},
                    {"node": "5", "input": "timeline_data"},
                ]
            }
        ),
    )
    assert workflow.manifest is not None
    assert workflow.manifest.params["prompt"].spots == (
        LandingSpot("5", "global_prompt"),
        LandingSpot("5", "timeline_data"),
    )


def test_多点落_注入时一个值落到所有落点(tmp_path: Path) -> None:
    """★ 这条就是"两处同写"本身：用户改**一次**提示词，几处一起落 ⇒ 没有"只改了一份"
    这回事（即"两处同写"那条不变式）。别的输入（`duration`）一个不动。"""
    workflow = _load(
        tmp_path,
        api=_DIRECTOR_API,
        manifest=_manifest(
            prompt={
                "spots": [
                    {"node": "5", "input": "global_prompt"},
                    {"node": "5", "input": "timeline_data"},
                ]
            }
        ),
    )
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"prompt": "新提示词"})
    assert out["5"]["inputs"]["global_prompt"] == "新提示词"
    assert out["5"]["inputs"]["timeline_data"] == "新提示词"
    assert out["5"]["inputs"]["duration"] == 5
    assert out["9"]["inputs"]["global_prompt"] == "旧提示词"


def test_多点落_两个节点的例子也照写(tmp_path: Path) -> None:
    """跨节点同样成立（`node 1`/`node 2` 形状）。"""
    workflow = _load(
        tmp_path,
        api=_DIRECTOR_API,
        manifest=_manifest(
            prompt={
                "spots": [
                    {"node": "5", "input": "global_prompt"},
                    {"node": "9", "input": "global_prompt"},
                ]
            }
        ),
    )
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"prompt": "新提示词"})
    assert out["5"]["inputs"]["global_prompt"] == "新提示词"
    assert out["9"]["inputs"]["global_prompt"] == "新提示词"


def test_多点落_值深拷到每个落点_两处之间也不共享(tmp_path: Path) -> None:
    """同一条不变式（注入不改动原对象）往两处延伸：值不与调用方共享（上面已有），
    两个落点之间也**不共享**——否则改一处会把另一处也改了，等于自己制造失步。"""
    filenames = ["a.png", "b.png"]
    workflow = _load(
        tmp_path,
        api=_DIRECTOR_API,
        manifest=_manifest(
            prompt={
                "spots": [
                    {"node": "5", "input": "global_prompt"},
                    {"node": "5", "input": "timeline_data"},
                ]
            }
        ),
    )
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"prompt": filenames})
    first = out["5"]["inputs"]["global_prompt"]
    second = out["5"]["inputs"]["timeline_data"]
    assert first == second == filenames
    assert first is not filenames and second is not filenames
    assert first is not second


@pytest.mark.parametrize(
    ("spots", "expected_index"),
    [
        ([{"node": "5", "input": "global_prompt"}, {"node": "5", "input": "不存在"}], "第 2"),
        ([{"node": "5", "input": "不存在"}, {"node": "5", "input": "global_prompt"}], "第 1"),
        ([{"node": "5", "input": "global_prompt"}, {"node": "99", "input": "global_prompt"}], "第 2"),
    ],
)
def test_多点落_任一点找不到就抛_文案点出是哪个spot(
    tmp_path: Path, spots: list[dict[str, str]], expected_index: str
) -> None:
    """★ 多点下的样子：**任一点**找不到就抛，且文案要能看出是**哪个 spot**——
    否则两个点里坏了一个，人得自己猜。"""
    workflow = _load(
        tmp_path, api=_DIRECTOR_API, manifest=_manifest(prompt={"spots": spots})
    )
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"prompt": "新提示词"})
    message = str(caught.value)
    assert "找不到落点" in message
    assert expected_index in message
    assert "prompt" in message


def test_多点落_找不到落点时一个格子都没写(tmp_path: Path) -> None:
    """原子性：抛错路径上不许留半个改动（多点下更要紧——落了一处、另一处没落，
    正是"两处失步"）。"""
    workflow = _load(
        tmp_path,
        api=_DIRECTOR_API,
        manifest=_manifest(
            prompt={
                "spots": [
                    {"node": "5", "input": "global_prompt"},
                    {"node": "5", "input": "不存在"},
                ]
            }
        ),
    )
    before = copy.deepcopy(workflow.api)
    with pytest.raises(WorkflowLibraryError):
        WorkflowLibrary(root=tmp_path).inject(workflow, {"prompt": "新提示词"})
    assert workflow.api == before


def test_多点落_越界时几处都不写_文案带落点(tmp_path: Path) -> None:
    """边界只有**一份**（落在参数上，不是落在某个点上）：多点参数越界，整条都不写。
    这里两个点都是数值输入（`duration` / `steps`）——数值边界配数值输入（见第 9 节那条）。"""
    workflow = _load(
        tmp_path,
        api=_DIRECTOR_API,
        manifest=_manifest(
            length={
                "spots": [
                    {"node": "5", "input": "duration"},
                    {"node": "9", "input": "steps"},
                ],
                "min": 10,
            }
        ),
    )
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"length": 3})
    message = str(caught.value)
    assert "越界" in message
    assert "5" in message and "9" in message
    assert "length" in message


def test_多点落_没声明边界时不校验(tmp_path: Path) -> None:
    """多点下同样成立：没声明边界 ⇒ 不校验。"""
    workflow = _load(
        tmp_path,
        api=_DIRECTOR_API,
        manifest=_manifest(
            prompt={
                "spots": [
                    {"node": "5", "input": "global_prompt"},
                    {"node": "5", "input": "timeline_data"},
                ]
            }
        ),
    )
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"prompt": ""})
    assert out["5"]["inputs"]["global_prompt"] == ""


def test_多点落_spots是空数组时_抛错(tmp_path: Path) -> None:
    """★ 零个落点＝这个参数没有去处 ⇒ 静默丢弃的变种。拒，并说清原因。

    ★ 这一格钉的是**货单解析那一层**的锁（`_parse_spots` 的空数组检查）：断言里必须有
    「货单」，否则 `ParamSpec.__post_init__` 那道内层锁会把同一件事也拦下、用例照样绿——
    两道锁只验了一道。
    内层那道锁由第 1 节 `test_契约_ParamSpec的落点至少一个` 单独钉。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest=_manifest(prompt={"spots": []}))
    message = str(caught.value)
    assert "spots" in message
    assert "落点" in message
    assert "货单" in message


@pytest.mark.parametrize("bad_spots", ["5.global_prompt", {"node": "5"}, 3])
def test_多点落_spots不是数组时_抛错(tmp_path: Path, bad_spots: Any) -> None:
    """字符串最像陷阱：它可迭代，不收住会被切成一个字符一个"落点"（同 `allowed` 那条）。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest=_manifest(prompt={"spots": bad_spots}))
    assert "spots" in str(caught.value)


def test_多点落_spots写成字符串时_那句解释照旧(tmp_path: Path) -> None:
    """小件 1 的另一半：**字符串那半句解释是对的**（它可迭代，不收住会被切成一个字符一个
    "落点"）——改小件 1 只许把解释对准类型，不许顺手把这句有用的话删了。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest=_manifest(prompt={"spots": "5.global_prompt"}))
    message = str(caught.value)
    assert "别写成字符串" in message
    assert "字符串" in message


@pytest.mark.parametrize("bad_spots", [{"node": "5"}, 3, None])
def test_多点落_spots不是数组时_非字符串的解释别串台(
    tmp_path: Path, bad_spots: Any
) -> None:
    """`_parse_spots` 那句"别写成字符串：它可迭代，会被切成一个字符一个
    落点"**只对 `str` 成立**。对着 `{"node": "5"}` / `3` / `None` 说这句话，人会被领到错的
    方向上去查（结论对、解释偏）——解释要对上**实际收到的那种类型**。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest=_manifest(prompt={"spots": bad_spots}))
    message = str(caught.value)
    assert "别写成字符串" not in message
    assert type(bad_spots).__name__ in message


@pytest.mark.parametrize("bad_spot", ["5.global_prompt", ["node", "input"], 3, None])
def test_多点落_某一点不是对象时_抛错并带序号(tmp_path: Path, bad_spot: Any) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(
            tmp_path,
            manifest=_manifest(
                prompt={
                    "spots": [
                        {"node": "5", "input": "global_prompt"},
                        bad_spot,
                    ]
                }
            ),
        )
    message = str(caught.value)
    assert "第 2 个落点" in message


def test_多点落_某一点里有未知键时_抛错(tmp_path: Path) -> None:
    """点里也照"未知键一律拒"（第 7 节那条）：`spots` 里的 `min` 写错位置照样是静默的边界。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(
            tmp_path,
            manifest=_manifest(
                prompt={
                    "spots": [
                        {"node": "5", "input": "global_prompt"},
                        {"node": "5", "input": "timeline_data", "min": 1},
                    ]
                }
            ),
        )
    message = str(caught.value)
    assert "min" in message
    assert "第 2 个落点" in message


@pytest.mark.parametrize("bad_spot", [{"input": "global_prompt"}, {"node": "5"}, {"node": "", "input": "x"}])
def test_多点落_某一点缺node或input时_抛错并带序号(
    tmp_path: Path, bad_spot: dict[str, str]
) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest=_manifest(prompt={"spots": [bad_spot]}))
    message = str(caught.value)
    assert "第 1 个落点" in message
    assert "node" in message and "input" in message


def test_多点落_单点写法与spots混用被拒(tmp_path: Path) -> None:
    """两套写法混在一格里没有"合并"的语义（哪个算数？）⇒ 拒，并指出二选一。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(
            tmp_path,
            manifest=_manifest(
                prompt={
                    "node": "5",
                    "input": "global_prompt",
                    "spots": [{"node": "5", "input": "timeline_data"}],
                }
            ),
        )
    message = str(caught.value)
    assert "spots" in message
    assert "node" in message


# ── 写库：暂存件的权限位（D-09，2026-10-19）────────────────────────────


def test_暂存件按_0666_建名_发布后不继承_mkstemp_的_0600(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-09：暂存件建名时声明 `CREATED_WORKFLOW_FILE_MODE`（0o666），由内核套 umask。

    为什么钉 `os.open` 的第三个参数：主路 `os.link` 发布的是**同一个 inode**
    ——暂存件的权限就是发布后工作流的权限。`tempfile.mkstemp` 的 0600 会被原样
    带进库（POSIX），而工作流文件应遵循 `0666 & ~umask`。
    """
    root = tmp_path / "workflows"
    root.mkdir()
    opened: list[tuple[int, int]] = []
    real_open = os.open

    def spy_open(path: Any, flags: int, mode: int = 0o777) -> int:
        opened.append((flags, mode))
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", spy_open)
    workflow_id = WorkflowLibrary(root=root).save("w.json", b"{}")

    assert workflow_id == "w"
    declared = [entry for entry in opened if entry[1] == CREATED_WORKFLOW_FILE_MODE]
    assert declared, (
        f"暂存件没有按 CREATED_WORKFLOW_FILE_MODE（{CREATED_WORKFLOW_FILE_MODE:#o}）"
        f"建名——权限会退回 mkstemp 的 0600：{opened}"
    )
    flags, _ = declared[0]
    assert flags & os.O_CREAT and flags & os.O_EXCL, (
        "暂存件建名必须是 O_CREAT|O_EXCL（唯一性由内核保证，撞名不覆盖）："
        f"flags={flags:#x}"
    )


@pytest.mark.skipif(
    os.name == "nt",
    reason="Windows 没有 POSIX 权限位（chmod 只切只读位），D-09 分支只在 POSIX 生效",
)
def test_发布后的工作流权限等于_0666_与_umask(tmp_path: Path) -> None:
    """D-09：POSIX 上发布后权限 == `0o666 & ~umask`（link 继承暂存件 inode）。

    ★ 本机（Windows）只静态/单测模拟，未在 POSIX 实机验证——该分支在这里被 skip；
    Windows 无关，因为 Windows 不读 POSIX 权限位。
    """
    root = tmp_path / "workflows"
    root.mkdir()
    previous_umask = os.umask(0o027)
    try:
        workflow_id = WorkflowLibrary(root=root).save("w.json", b"{}")
        mode = (root / f"{workflow_id}.json").stat().st_mode & 0o777
    finally:
        os.umask(previous_umask)
    assert mode == 0o666 & ~0o027, (
        f"发布后权限是 {mode:#o}，应为 0o666 & ~0o027 = {0o666 & ~0o027:#o}"
    )


# ── P-361：randomize_seed（未给种子时本次提交换一枚）────────────────────


_MISSING = object()

#: 工作流本体里种子仍是占位值（0＝随机，官方模板同义）。
_SEED_API: dict[str, Any] = {
    "3": {"class_type": "KSampler", "inputs": {"seed": 0}}
}


def _random_seed_manifest(*, randomize_seed: Any = _MISSING, **params: Any) -> dict[str, Any]:
    """一份带 `seed` 落点的货单；`randomize_seed` 是**顶层键**，其余是 params。"""
    manifest = _manifest(
        prompt={"node": "3", "input": "prompt"},
        seed={"node": "3", "input": "seed"},
        **params,
    )
    if randomize_seed is not _MISSING:
        manifest["randomize_seed"] = randomize_seed
    return manifest


def test_货单_randomize_seed缺省为False(tmp_path: Path) -> None:
    """老货单不受影响：没写这个键＝不换种子（行为与今天一致）。"""
    workflow = _load(tmp_path, manifest=_random_seed_manifest())
    assert workflow.manifest is not None
    assert workflow.manifest.randomize_seed is False


def test_货单_randomize_seed为真且声明seed时收下(tmp_path: Path) -> None:
    """P-361 的正路：货单说“未给种子就随机”，且声明了 `seed` 落点。"""
    workflow = _load(tmp_path, manifest=_random_seed_manifest(randomize_seed=True))
    assert workflow.manifest is not None
    assert workflow.manifest.randomize_seed is True


def test_货单_randomize_seed为真且声明noise_seed时也收下(tmp_path: Path) -> None:
    """节点输入叫 `noise_seed`（RandomNoise）时，同一套语义照收。"""
    workflow = _load(
        tmp_path,
        manifest={
            "randomize_seed": True,
            "params": {"noise_seed": {"node": "3", "input": "noise_seed"}},
        },
    )
    assert workflow.manifest is not None
    assert workflow.manifest.randomize_seed is True


@pytest.mark.parametrize("bad_value", [1, 0, "true", None, [], {}])
def test_货单_randomize_seed不是布尔时_抛错(tmp_path: Path, bad_value: Any) -> None:
    """JSON 的 `1`/`0` 不是布尔：静默当真是“用户以为随机、其实固定”的静默失败。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, manifest=_random_seed_manifest(randomize_seed=bad_value))
    assert "randomize_seed" in str(caught.value)


def test_货单_randomize_seed为真但没有种子参数时_抛错(tmp_path: Path) -> None:
    """声明“要随机”却没有落点＝这个声明永远不生效——加载期就响亮拒。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(
            tmp_path,
            manifest={
                "randomize_seed": True,
                "params": {"prompt": {"node": "3", "input": "prompt"}},
            },
        )
    message = str(caught.value)
    assert "randomize_seed" in message
    assert "seed" in message


def test_货单_randomize_seed为真但seed与noise_seed并存时_抛错(tmp_path: Path) -> None:
    """两个种子参数都声明＝“换哪一个”没有答案；猜一个就是静默。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(
            tmp_path,
            manifest={
                "randomize_seed": True,
                "params": {
                    "seed": {"node": "3", "input": "seed"},
                    "noise_seed": {"node": "3", "input": "noise_seed"},
                },
            },
        )
    message = str(caught.value)
    assert "seed" in message
    assert "noise_seed" in message


def test_apply_random_seed_未给种子时写入一枚且在JS安全整数内(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """共享函数（生成引擎与本地编辑轨同用）：未给 ⇒ 写一枚；范围在 2^53 内。"""
    from engines import workflow_library as workflow_library_module

    workflow = _load(
        tmp_path, api=_SEED_API, manifest=_random_seed_manifest(randomize_seed=True)
    )
    monkeypatch.setattr(workflow_library_module.secrets, "randbelow", lambda upper: 7001)
    params: dict[str, Any] = {}

    applied = apply_random_seed(workflow, params)

    assert applied == ("seed", 7001)
    assert params == {"seed": 7001}


def test_apply_random_seed_调用方显式给了就一分不动(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """可复现那一半：显式种子优先，共享函数不许覆盖。"""
    from engines import workflow_library as workflow_library_module

    workflow = _load(tmp_path, manifest=_random_seed_manifest(randomize_seed=True))
    monkeypatch.setattr(
        workflow_library_module.secrets,
        "randbelow",
        lambda upper: (_ for _ in ()).throw(AssertionError("显式给了就不该换")),
    )
    params: dict[str, Any] = {"seed": 42}

    assert apply_random_seed(workflow, params) is None
    assert params == {"seed": 42}


def test_apply_random_seed_货单没声明就不动(tmp_path: Path) -> None:
    """炸半径：普通工作流（没写 randomize_seed）一个键都不补。"""
    workflow = _load(tmp_path, manifest=_random_seed_manifest())
    params: dict[str, Any] = {}

    assert apply_random_seed(workflow, params) is None
    assert params == {}


def test_apply_random_seed_工作流里已把种子钉成非占位值就尊重(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 第三种"显式"：编辑器 / `edit_comfyui_workflow` 把种子持久改成 9 以后，
    它就不是"未指定"——随机值不许覆盖用户钉死的种子（否则"我设了种子"变假话）。"""
    from engines import workflow_library as workflow_library_module

    workflow = _load(
        tmp_path,
        api={"3": {"class_type": "KSampler", "inputs": {"seed": 9}}},
        manifest=_random_seed_manifest(randomize_seed=True),
    )
    monkeypatch.setattr(
        workflow_library_module.secrets,
        "randbelow",
        lambda upper: (_ for _ in ()).throw(AssertionError("固定种子不许覆盖")),
    )
    params: dict[str, Any] = {}

    assert apply_random_seed(workflow, params) is None
    assert params == {}


# ══════════════════════════════════════════════════════════════════════
# P-461-B（2026-11-08）· 参数 schema：解析 / 版本 / 边界派生 / 真 H3 注入
# ══════════════════════════════════════════════════════════════════════


def _megapixels_schema(**overrides: Any) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "label": "清晰度（MP）",
        "control": "number",
        "min": 0.1,
        "max": 16,
        "step": 0.1,
        "integer": False,
        "default": 0.4,
        "options": None,
        "group": "resolution",
        "order": 20,
        "advanced": False,
        "unit": "MP",
        "help": "",
        "required": False,
        "visibleWhen": None,
        "verifiedMax": 0.4,
        "unverifiedHint": "未验证：可能显存不足/更慢",
    }
    schema.update(overrides)
    return schema


def _schema_manifest(spec: dict[str, Any], *, version: Any = 1) -> dict[str, Any]:
    """一份带 schema 的最小货单（版本默认 1）。"""
    return {
        "params": {
            "megapixels": {
                "node": "115",
                "input": "megapixels",
                "schema": spec,
            }
        },
        "param_schema_version": version,
    }


def _resolution_api() -> dict[str, Any]:
    return {
        "115": {
            "class_type": "ResolutionSelector",
            "inputs": {
                "aspect_ratio": "16:9 (Widescreen)",
                "megapixels": 0.4,
                "multiple": 32,
            },
        }
    }


def test_schema_解析进_ParamSpec_且缺省版本合法(tmp_path: Path) -> None:
    workflow = _load(
        tmp_path,
        api=_resolution_api(),
        manifest=_schema_manifest(_megapixels_schema()),
    )
    assert workflow.manifest is not None
    assert workflow.manifest.param_schema_version == 1
    spec = workflow.manifest.params["megapixels"]
    assert spec.schema is not None
    assert (spec.minimum, spec.maximum) == (0.1, 16)
    assert spec.allowed is None
    # 绑定仍只在 spots 里；schema 从不携带 node/input。
    assert [(spot.node_id, spot.input_name) for spot in spec.spots] == [
        ("115", "megapixels")
    ]


def test_没有_schema_的老货单不需要版本(tmp_path: Path) -> None:
    workflow = _load(tmp_path, manifest=_manifest(steps={"node": "3", "input": "steps"}))
    assert workflow.manifest is not None
    assert workflow.manifest.param_schema_version is None
    assert workflow.manifest.params["steps"].schema is None


def test_有_schema_但没版本_加载期拒收并点名文件(tmp_path: Path) -> None:
    """严格拒收，且错误要能直接指到盘上那份 manifest。

    文案必须同时含：manifest 文件名、缺失键、带 schema 的参数名——否则一条 500
    只告诉人"某个货单少了键"，回盘上还是得自己找。
    """
    manifest = _schema_manifest(_megapixels_schema())
    manifest.pop("param_schema_version")
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, api=_resolution_api(), manifest=manifest)
    message = str(caught.value)
    assert "w.manifest.json" in message, message
    assert "param_schema_version" in message, message
    assert "megapixels" in message, message
    assert "带了 schema" in message, message


def test_反向_有版本但没有_schema_允许(tmp_path: Path) -> None:
    """反向不是错误：老货单可以先声明 schema 世代、还没有任何参数 schema。

    与「有 schema 无版本」严格拒收成对：版本是 schema 的**前置条件**，不是孤儿键。
    """
    workflow = _load(
        tmp_path,
        manifest={"params": {}, "param_schema_version": 1},
    )
    assert workflow.manifest is not None
    assert workflow.manifest.param_schema_version == 1
    assert workflow.manifest.params == {}


@pytest.mark.parametrize("version", [2, True, "1", 1.0, None])
def test_schema_版本只收_int_1(tmp_path: Path, version: Any) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(
            tmp_path,
            api=_resolution_api(),
            manifest=_schema_manifest(_megapixels_schema(), version=version),
        )
    assert "param_schema_version" in str(caught.value)


def test_顶层未写边界时从_schema_派生_且_step_不进边界(tmp_path: Path) -> None:
    """执行边界只认 min/max；step 只是控件粒度。"""
    workflow = _load(
        tmp_path,
        api=_resolution_api(),
        manifest=_schema_manifest(_megapixels_schema()),
    )
    assert workflow.manifest is not None
    spec = workflow.manifest.params["megapixels"]
    assert (spec.minimum, spec.maximum) == (0.1, 16)
    library = WorkflowLibrary(root=tmp_path)
    for value in (0.4, 0.92, 2.07, 16, 0.1):
        injected = library.inject(workflow, {"megapixels": value})
        assert injected["115"]["inputs"]["megapixels"] == value


@pytest.mark.parametrize("value", [16.1, 0.05, "abc", True, None])
def test_越界与不可比较的值抛错且不夹取(tmp_path: Path, value: Any) -> None:
    workflow = _load(
        tmp_path,
        api=_resolution_api(),
        manifest=_schema_manifest(_megapixels_schema()),
    )
    library = WorkflowLibrary(root=tmp_path)
    with pytest.raises(WorkflowLibraryError):
        library.inject(workflow, {"megapixels": value})


def test_integer_声明为真时小数响亮失败_不取整(tmp_path: Path) -> None:
    """integer 为真的 number 只收整数，拒绝而非取整。"""
    api = {"3": {"class_type": "KSampler", "inputs": {"steps": 20}}}
    schema = {
        "label": "步数",
        "control": "number",
        "min": 1,
        "max": 100,
        "step": 1,
        "integer": True,
        "default": 20,
    }
    manifest = {
        "params": {"steps": {"node": "3", "input": "steps", "schema": schema}},
        "param_schema_version": 1,
    }
    workflow = _load(tmp_path, api=api, manifest=manifest)
    library = WorkflowLibrary(root=tmp_path)
    assert library.inject(workflow, {"steps": 2})["3"]["inputs"]["steps"] == 2
    assert library.inject(workflow, {"steps": 2.0})["3"]["inputs"]["steps"] == 2.0
    # 卡链把值一律送字符串；**十进制 ASCII 整数**写法照收，原值原样写回。
    assert library.inject(workflow, {"steps": "2"})["3"]["inputs"]["steps"] == "2"
    # 与视图 `parse_decimal_integer_text` 判据一致：Python `int()` 能解析的
    # `"+5"` / `" 5"` / `"1_0"`，以及 `"2.0"`，这里一律拒——界面/执行不许两套判据。
    for bad in (2.5, "2.5", "+5", " 5", "1_0", "2.0"):
        with pytest.raises(WorkflowLibraryError) as caught:
            library.inject(workflow, {"steps": bad})
        assert "整数" in str(caught.value)


def test_seed_schema_只收整数(tmp_path: Path) -> None:
    api = {"140:129": {"class_type": "RandomNoise", "inputs": {"noise_seed": 0}}}
    schema = {
        "label": "种子",
        "control": "seed",
        "min": 0,
        "max": 2**53 - 1,
        "step": 1,
        "default": 0,
    }
    manifest = {
        "params": {
            "seed": {"node": "140:129", "input": "noise_seed", "schema": schema}
        },
        "param_schema_version": 1,
    }
    workflow = _load(tmp_path, api=api, manifest=manifest)
    library = WorkflowLibrary(root=tmp_path)
    assert library.inject(workflow, {"seed": 42})["140:129"]["inputs"]["noise_seed"] == 42
    assert library.inject(workflow, {"seed": "42"})["140:129"]["inputs"]["noise_seed"] == "42"
    for bad in (1.5, "1.5", "+42", " 42", "1_0", "42.0"):
        with pytest.raises(WorkflowLibraryError) as caught:
            library.inject(workflow, {"seed": bad})
        assert "整数" in str(caught.value)


def test_visibleWhen_只影响界面可见性_不阻止执行注入(tmp_path: Path) -> None:
    """v1 边界：`visibleWhen` 只给界面做隐藏，**不参与执行校验**。

    条件不满足时界面会藏起控件，但调用方仍然可以提交那个参数——`inject` 只认
    `allowed`/`min`/`max`，不读 `visibleWhen`。这里把"不阻止提交"钉住，
    避免以后有人把可见性误当成后端权限闸。
    """
    api = {
        "n1": {"class_type": "Dummy", "inputs": {"ratio": "a"}},
        "n2": {"class_type": "Dummy", "inputs": {"mode": "x"}},
    }
    manifest = {
        "param_schema_version": 1,
        "params": {
            "ratio": {
                "node": "n1",
                "input": "ratio",
                "schema": {
                    "label": "比例",
                    "control": "enum",
                    "default": "a",
                    "options": [
                        {"value": "a", "label": "A"},
                        {"value": "b", "label": "B"},
                    ],
                    "order": 10,
                    "visibleWhen": {"param": "mode", "equals": "never"},
                },
            },
            "mode": {
                "node": "n2",
                "input": "mode",
                "schema": {
                    "label": "模式",
                    "control": "enum",
                    "default": "x",
                    "options": [
                        {"value": "x", "label": "X"},
                        {"value": "never", "label": "Never"},
                    ],
                    "order": 20,
                },
            },
        },
    }
    workflow = _load(tmp_path, api=api, manifest=manifest)
    library = WorkflowLibrary(root=tmp_path)
    # 条件当前不满足（mode=x ≠ never），`ratio` 在界面上会被隐藏；但注入照常成功。
    injected = library.inject(workflow, {"ratio": "b"})
    assert injected["n1"]["inputs"]["ratio"] == "b"


def test_顶层边界与_schema_一致时照收_不一致拒收(tmp_path: Path) -> None:
    manifest = _schema_manifest(_megapixels_schema())
    manifest["params"]["megapixels"]["min"] = 0.1
    manifest["params"]["megapixels"]["max"] = 16
    workflow = _load(tmp_path, api=_resolution_api(), manifest=manifest)
    assert workflow.manifest is not None
    assert workflow.manifest.params["megapixels"].maximum == 16

    mismatched = _schema_manifest(_megapixels_schema())
    mismatched["params"]["megapixels"]["max"] = 8
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, api=_resolution_api(), manifest=mismatched)
    assert "schema.max" in str(caught.value)


def test_枚举_allowed_缺省时从_options_派生_不一致拒收(tmp_path: Path) -> None:
    api = {"115": {"class_type": "ResolutionSelector", "inputs": {"aspect_ratio": "a"}}}
    schema = {
        "label": "宽高比",
        "control": "enum",
        "default": "a",
        "options": [
            {"value": "a", "label": "A"},
            {"value": "b", "label": "B"},
        ],
    }
    manifest = {
        "params": {
            "aspect_ratio": {
                "node": "115",
                "input": "aspect_ratio",
                "schema": schema,
            }
        },
        "param_schema_version": 1,
    }
    workflow = _load(tmp_path, api=api, manifest=manifest)
    assert workflow.manifest is not None
    assert workflow.manifest.params["aspect_ratio"].allowed == ("a", "b")

    mismatched = {
        "params": {
            "aspect_ratio": {
                "node": "115",
                "input": "aspect_ratio",
                "allowed": ["a"],
                "schema": schema,
            }
        },
        "param_schema_version": 1,
    }
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, api=api, manifest=mismatched)
    assert "allowed" in str(caught.value)


def test_schema_跨参数校验错误收成_WorkflowLibraryError(tmp_path: Path) -> None:
    schema = _megapixels_schema()
    schema["display"] = {
        "kind": "resolution",
        "aspectRatioParam": "missing",
        "multiple": 32,
    }
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(tmp_path, api=_resolution_api(), manifest=_schema_manifest(schema))
    assert "missing" in str(caught.value)


# 盘上真货单（只读）——P-461-B 的第一个真实消费者。
_REAL_H3_DIR = Path(__file__).resolve().parents[2] / "comfyui-workflows"


def test_真_H3_megapixels_边界由_schema_派生并真实注入() -> None:
    library = WorkflowLibrary(root=_REAL_H3_DIR)
    workflow = library.load("h3_t2v")
    assert workflow.manifest is not None
    spec = workflow.manifest.params["megapixels"]
    assert spec.schema is not None
    assert (spec.minimum, spec.maximum) == (0.1, 16)
    assert spec.allowed is None

    injected = library.inject(workflow, {"megapixels": 0.92})
    assert injected["115"]["inputs"]["megapixels"] == 0.92
    # 同一张工作流的其它输入一个都不许被动到。
    assert injected["115"]["inputs"]["aspect_ratio"] == "16:9 (Widescreen)"
    assert injected["115"]["inputs"]["multiple"] == 32

    for value in (0.4, 2.07, 16, 0.1):
        injected_value = library.inject(workflow, {"megapixels": value})
        assert injected_value["115"]["inputs"]["megapixels"] == value
    for value in (16.1, 0.05, "abc"):
        with pytest.raises(WorkflowLibraryError):
            library.inject(workflow, {"megapixels": value})


def test_真_H3_两卡的_megapixels_schema_一致() -> None:
    library = WorkflowLibrary(root=_REAL_H3_DIR)
    t2v = library.load("h3_t2v")
    r2v = library.load("h3_r2v")
    assert t2v.manifest is not None and r2v.manifest is not None
    assert (
        t2v.manifest.params["megapixels"].schema
        == r2v.manifest.params["megapixels"].schema
    )


# ══════════════════════════════════════════════════════════════════════
# B4b-1（2026-11-14）· `legacy_params`：主落点缺失时回退旧落点
# ══════════════════════════════════════════════════════════════════════
#
# 新货单把 `prompt` 指向 `raw.value`；旧用户改过的工作流文件没有 `raw` 节点。
# 货单声明 `legacy_params` 后，注入先走主落点，主落点不存在才回退旧落点
# （旧文件里的 `pos.text`）——不 500，也不把新文件写回旧落点。


# 新工作流：主落点 `raw.value` 与旧落点 `pos.text` 都在。
_FALLBACK_NEW_API: dict[str, Any] = {
    "raw": {"class_type": "PrimitiveString", "inputs": {"value": "raw 默认"}},
    "pos": {"class_type": "CLIPTextEncode", "inputs": {"text": "旧提示词"}},
}

# 旧用户工作流：只有旧落点，没有新主落点。
_FALLBACK_OLD_API: dict[str, Any] = {
    "pos": {"class_type": "CLIPTextEncode", "inputs": {"text": "旧提示词"}},
}

# 两者都没有：主/legacy 两段失败原因都要进错误体。
_FALLBACK_NEITHER_API: dict[str, Any] = {
    "other": {"class_type": "Dummy", "inputs": {"x": 1}},
}


def _legacy_manifest() -> dict[str, Any]:
    """主声明 `prompt → raw.value`；仅旧工作流缺失主落点时回退 `pos.text`。"""
    return {
        "params": {"prompt": {"node": "raw", "input": "value"}},
        "legacy_params": {"prompt": {"node": "pos", "input": "text"}},
    }


def test_legacy_新工作流走主落点_raw_不写旧落点(tmp_path: Path) -> None:
    """新文件有 `raw`：主声明赢，旧落点一个字节都不动。"""
    workflow = _load(tmp_path, api=_FALLBACK_NEW_API, manifest=_legacy_manifest())
    injected = WorkflowLibrary(root=tmp_path).inject(workflow, {"prompt": "新提示词"})
    assert injected["raw"]["inputs"]["value"] == "新提示词"
    assert injected["pos"]["inputs"]["text"] == "旧提示词"


def test_legacy_旧工作流缺raw时回退写pos_text并告警(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """旧文件没有 `raw`：回退写 `pos.text`，且 warning 说明主落点缺失与回退去向。"""
    workflow = _load(tmp_path, api=_FALLBACK_OLD_API, manifest=_legacy_manifest())
    with caplog.at_level(logging.WARNING):
        injected = WorkflowLibrary(root=tmp_path).inject(workflow, {"prompt": "旧用户提示词"})
    assert injected["pos"]["inputs"]["text"] == "旧用户提示词"
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
    ]
    assert any(
        "legacy_params" in message
        and "回退" in message
        and "raw" in message
        and "pos" in message
        for message in warnings
    ), warnings


def test_legacy_主落点与legacy都缺失时_合并两段原因(tmp_path: Path) -> None:
    """主落点、legacy 落点都不存在：响亮失败，错误体同时含两段原因。"""
    workflow = _load(tmp_path, api=_FALLBACK_NEITHER_API, manifest=_legacy_manifest())
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"prompt": "x"})
    message = str(caught.value)
    assert "主落点" in message
    assert "legacy_params" in message
    assert "raw" in message and "pos" in message


def test_legacy_货单没声明legacy_params时不回退_保持旧错误(tmp_path: Path) -> None:
    """控制组：没有 legacy 声明就是今天的行为——缺主落点直接抛，不回退。"""
    manifest = {"params": {"prompt": {"node": "raw", "input": "value"}}}
    workflow = _load(tmp_path, api=_FALLBACK_OLD_API, manifest=manifest)
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).inject(workflow, {"prompt": "x"})
    message = str(caught.value)
    assert "raw" in message
    assert "legacy_params" not in message
    assert "回退" not in message


@pytest.mark.parametrize(
    "legacy_params",
    [
        ["prompt"],
        "prompt",
        {"prompt": {"spots": []}},
        {"prompt": {}},
        {"prompt": {"node": "", "input": "text"}},
    ],
)
def test_legacy_形状非法或落点空时_加载期拒收(
    tmp_path: Path, legacy_params: Any
) -> None:
    """`legacy_params` 也是外部输入：非对象、零落点、缺 node/input 一律加载期拒。"""
    with pytest.raises(WorkflowLibraryError) as caught:
        _load(
            tmp_path,
            api=_FALLBACK_NEW_API,
            manifest={
                "params": {"prompt": {"node": "raw", "input": "value"}},
                "legacy_params": legacy_params,
            },
        )
    assert "legacy_params" in str(caught.value)


# ══════════════════════════════════════════════════════════════════════
# S2d-4（2026-12-05）· 写库失败清理面：回退正路 / 只删自己占的名 / 日志不吞错
# ══════════════════════════════════════════════════════════════════════
#
# 守的是 WorkflowLibrary.save 的失败清理三条合同（实现在 workflow_library.py 的
# 写库一节）：os.link 不可用（EXDEV）时回退 O_EXCL 原子占名；占名后写失败只删
# 自己刚占的那个名字；连清理都失败时只记 ERROR 日志、原异常照抛。
# 注意：os.link 的 patch 落在 os 模块对象上（engines.workflow_library.os 就是
# 全局 os 模块），monkeypatch 自动恢复；用例内只调本工具，不碰其它 I/O 路径。


def _raise_exdev(*_args: Any, **_kwargs: Any) -> None:
    """模拟跨卷硬链接：os.link 恒抛 OSError(EXDEV)，逼实现走 O_EXCL 回退路。"""
    raise OSError(errno.EXDEV, "cross-device")


def test_写库_硬链接因EXDEV不可用时_回退O_EXCL建名_同名再存退避到_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """合同 1：回退正路。首发拿原名，同名再存退避到 w-1，两份文件字节各自原样。"""
    root = tmp_path / "workflows"
    root.mkdir()
    raw = b'{"3": {"class_type": "KSampler", "inputs": {}}}'
    raw2 = b'{"3": {"class_type": "KSampler", "inputs": {"steps": 8}}}'

    monkeypatch.setattr(workflow_library_module.os, "link", _raise_exdev)
    assert workflow_library_module.os.link is _raise_exdev, (
        "monkeypatch 没生效：os.link 仍是原函数，本用例走的就不是回退路"
    )

    library = WorkflowLibrary(root=root)
    assert library.save("w.json", raw) == "w"
    assert (root / "w.json").read_bytes() == raw
    assert library.save("w.json", raw2) == "w-1"
    assert (root / "w.json").read_bytes() == raw
    assert (root / "w-1.json").read_bytes() == raw2


def test_写库_回退占名后写失败_只删自己占的名_旧文件一字节不动(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """合同 2：写失败 ⇒ 删 w-1.json（自己占的），同名旧文件 w.json 仍是 old-bytes。"""
    root = tmp_path / "workflows"
    root.mkdir()
    (root / "w.json").write_bytes(b"old-bytes")

    monkeypatch.setattr(workflow_library_module.os, "link", _raise_exdev)
    assert workflow_library_module.os.link is _raise_exdev

    real_write_bytes = Path.write_bytes
    claimed = root / "w-1.json"

    def guarded_write_bytes(self: Path, data: bytes) -> int:
        if self == claimed:
            raise OSError(errno.EIO, "input/output error")
        return real_write_bytes(self, data)

    monkeypatch.setattr(Path, "write_bytes", guarded_write_bytes)

    with pytest.raises(WorkflowLibraryError):
        WorkflowLibrary(root=root).save("w.json", b'{"new": true}')

    assert not (root / "w-1.json").exists()
    assert (root / "w.json").read_bytes() == b"old-bytes"


def test_写库_清理占名也失败_只记ERROR日志_原异常照抛(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """合同 3：unlink 再失败 ⇒ 日志两段原句、原 WorkflowLibraryError 照抛、旧文件不动。"""
    root = tmp_path / "workflows"
    root.mkdir()
    (root / "w.json").write_bytes(b"old-bytes")

    monkeypatch.setattr(workflow_library_module.os, "link", _raise_exdev)
    assert workflow_library_module.os.link is _raise_exdev

    claimed = root / "w-1.json"
    real_write_bytes = Path.write_bytes

    def guarded_write_bytes(self: Path, data: bytes) -> int:
        if self == claimed:
            raise OSError(errno.EIO, "input/output error")
        return real_write_bytes(self, data)

    monkeypatch.setattr(Path, "write_bytes", guarded_write_bytes)

    real_unlink = Path.unlink

    def guarded_unlink(self: Path, missing_ok: bool = False) -> None:
        if self == claimed:
            raise OSError(errno.EACCES, "permission denied")
        real_unlink(self, missing_ok)

    monkeypatch.setattr(Path, "unlink", guarded_unlink)

    with caplog.at_level(logging.ERROR):
        with pytest.raises(WorkflowLibraryError):
            WorkflowLibrary(root=root).save("w.json", b'{"new": true}')

    assert (root / "w.json").read_bytes() == b"old-bytes"
    assert "工作流库清不掉自己占的名字：" in caplog.text
    assert "旧文件未被改动。" in caplog.text

