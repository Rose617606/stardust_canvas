r"""工作流库的「列清单」——盘上有哪几条工作流能开（任务 9）。

## 这一件为什么存在

画布上要能"开一个生成任务"（卡上带 `model_id`），而 `model_id`
得**从一堆工作流里挑**。盘上有什么、各叫什么名字——**现有接口没有一个答得出来**：
`WorkflowLibrary` 只有 `load`（点名要一条）与 `inject`（往一条里填参数）。
`list_workflows` 补"列"。

## 每一格的判据依据

| 契约格 | 依据 |
|---|---|
| 清单至少要有 工作流 id ＋ 显示名 | 任务 9 的清单契约 |
| 显示名那格 = 货单的 `title`，**可空** | `WorkflowManifest`（`title` / `media_type` 都可空） |
| 类型那格 `media_type` **不是闭集枚举** | 同一个 docstring 写着 `"image" \| "video" \| "audio"` 是**举例** |
| 目录约定 `<id>.json` 必需 ＋ `<id>.manifest.json` 可选 | 盘上文件名与 `WorkflowLibrary.load` 的读取规则 |
| 不做搜索 / 分组 / 缩略图 / 排序**参数** | 任务 9 的边界 |

## ★ 不变式：**列出来的每一条，都必须 `load()` 得动**

菜单上摆一条**永远选不中**的东西，比少摆一条更坏——它是**在菜单上撒谎**，而且撒谎
的方式是静默的（用户只会以为"这条坏了"，不会知道是盘上那个文件不对）。所以
`list_workflows` 对每个候选**真的走一遍 `load()`**（同一个格式闸、同一份货单解析），
有一条过不去就**响亮地报**（带上是哪一条），不静默少列。

## 输出顺序**按 id 排**——这不是"排序功能"

边界里那个"不做排序"说的是**不给调用方排序的参数/能力**。这里排的是**默认输出顺序**，
理由只有一条：`iterdir()` 的顺序**随文件系统而变**，不排的话同一份盘内容两次能给出
两种顺序，测试与 diff 都不可复现。没有排序参数、调用方也指定不了顺序。

## 边界（照实说，不假装全覆盖）

- **只认有本体的**：`<id>.manifest.json` 单独躺在盘上**不算一条工作流**（货单是"某条
  工作流的"声明，没有本体就没有它声明的那条工作流）。这不是丢弃——它本来就不是
  这一类的成员。
- **后缀按大小写敏感比较 `.json`**：Windows 上 `X.JSON` 靠大小写不敏感其实读得动，
  但本模块只认小写后缀，所以那种文件**不列**。少列一格**不会**让谁选不中
  （`load("X")` 那条路不受影响）；反过来把 `X.JSON` 当 id 列出去，在大小写敏感的盘上
  就是一条选不中的死项——两害相权取前者。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from engines.workflow_library import (
    WorkflowLibrary,
    WorkflowLibraryError,
    WorkflowSummary,
)


# ── 夹具与素材 ──────────────────────────────────────────────────────────


# 一份**提交格式**本体（两条节点，够走通格式闸）。
_API: dict[str, Any] = {
    "3": {"class_type": "KSampler", "inputs": {"steps": 20}},
    "5": {"class_type": "EmptyLatentImage", "inputs": {"size": "1280x720"}},
}

# 一份**界面格式**：顶层带 `nodes` / `links` 数组。
_UI_FORMAT: dict[str, Any] = {"nodes": [], "links": [], "version": 0.4}


def _write(root: Path, name: str, payload: Any) -> Path:
    """写一个 UTF-8 的 JSON 文件（本模块一律 UTF-8）。"""
    path = root / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _workflow(root: Path, workflow_id: str, *, manifest: Any = None) -> None:
    """盘上摆好一条工作流：`<id>.json` 必需，货单给了才摆。"""
    _write(root, f"{workflow_id}.json", _API)
    if manifest is not None:
        _write(root, f"{workflow_id}.manifest.json", manifest)


def _by_id(library: WorkflowLibrary) -> dict[str, WorkflowSummary]:
    """清单转成 `id → 那一条`，用例里按名字取，断言好读。"""
    return {item.workflow_id: item for item in library.list_workflows()}


# ── 1. 契约形状 ────────────────────────────────────────────────────────


def test_契约_清单元素是冻结的_字段名与顺序() -> None:
    """`WorkflowSummary` 的字段与顺序（位置参数构造靠它）。

    ★ P-461-B：`param_schema` 追加在最后；没有 schema 的行是 `None`（不是空信封）。
    """
    assert [field.name for field in dataclasses.fields(WorkflowSummary)] == [
        "workflow_id",
        "display_name",
        "media_type",
        "param_schema",
    ]
    with pytest.raises(dataclasses.FrozenInstanceError):
        WorkflowSummary(workflow_id="w", display_name="w", media_type=None).workflow_id = "v"  # type: ignore[misc]


def test_契约_返回的是元组不是列表(tmp_path: Path) -> None:
    """与本模块其余契约同一条口径（`ParamSpec.spots` 也是 `tuple`）：只读的容器不给改。"""
    _workflow(tmp_path, "w")
    result = WorkflowLibrary(root=tmp_path).list_workflows()
    assert isinstance(result, tuple)
    assert all(isinstance(item, WorkflowSummary) for item in result)


def test_契约_方法签名只有_self(tmp_path: Path) -> None:
    """`list_workflows()` **不收任何参数**——"不做搜索/分组/排序"这条边界就落在这里。

    有一个参数（哪怕叫 `query`）就等于开了一门"调用方可以要别的形状"的口子。
    """
    import inspect

    assert list(inspect.signature(WorkflowLibrary.list_workflows).parameters) == ["self"]


# ── 2. 列出来的每一格 ──────────────────────────────────────────────────


def test_列出来的每一条带_id_与显示名(tmp_path: Path) -> None:
    _workflow(tmp_path, "h3_t2v", manifest={"title": "图生视频", "params": {}})
    items = _by_id(WorkflowLibrary(root=tmp_path))
    assert set(items) == {"h3_t2v"}
    assert items["h3_t2v"].workflow_id == "h3_t2v"
    assert items["h3_t2v"].display_name == "图生视频"


def test_显示名取货单的_title(tmp_path: Path) -> None:
    _workflow(tmp_path, "w", manifest={"title": "首尾帧", "media_type": "video"})
    assert _by_id(WorkflowLibrary(root=tmp_path))["w"].display_name == "首尾帧"


def test_货单没给名字时显示名退回_id(tmp_path: Path) -> None:
    """★ 名字有退路：货单没给 `title` 时用 id 顶上。

    Why 不退成一个空串或 `None`：菜单上**必须有一行字**，而 `id` 是**我们自己**的
    标识（文件名就是它）——拿它当显示名不会说谎。反过来，类型那一格**没有**退路
    （见下一条）：编一个类型是在撒谎。
    """
    _workflow(tmp_path, "no_title", manifest={"media_type": "image"})
    assert _by_id(WorkflowLibrary(root=tmp_path))["no_title"].display_name == "no_title"


@pytest.mark.parametrize("title", ["", "   ", "\t\n"])
def test_货单的名字是空串或全空白时也退回_id(tmp_path: Path, title: str) -> None:
    """★ "给了个看不见的名字"与"没给名字"**同一格**。

    判据是 `trim_text`（不是 `strip()`）——与 `generation_task_card` 判 `model_id`
    同一条：拿一个看不见的值去摆在菜单上，与没给没有区别，而摆上去的结果是
    **菜单里一行空白**（点它还是点得到，但没人知道那是哪条）。
    """
    _workflow(tmp_path, "blank_name", manifest={"title": title})
    assert _by_id(WorkflowLibrary(root=tmp_path))["blank_name"].display_name == "blank_name"


def test_整条工作流没有货单时显示名也退回_id(tmp_path: Path) -> None:
    _workflow(tmp_path, "bare")
    item = _by_id(WorkflowLibrary(root=tmp_path))["bare"]
    assert (item.display_name, item.media_type) == ("bare", None)


def test_货单给了类型就带出来(tmp_path: Path) -> None:
    _workflow(tmp_path, "w", manifest={"title": "音频", "media_type": "audio"})
    assert _by_id(WorkflowLibrary(root=tmp_path))["w"].media_type == "audio"


def test_货单没给类型时是_None_不编一个(tmp_path: Path) -> None:
    """★ 这一格**没有**退路（与显示名那条刻意不对称）。

    "没有声明类型"与"类型是 image"是两件事。挑一个当缺省，等于给调用方一个
    **看着像真值**的谎——它据此把音频工作流摆进图片那一栏，且没有任何一处报错。
    """
    _workflow(tmp_path, "w", manifest={"title": "没写类型"})
    assert _by_id(WorkflowLibrary(root=tmp_path))["w"].media_type is None


@pytest.mark.parametrize("media_type", ["image", "video", "audio", "mesh", "3d"])
def test_类型那格不是闭集_照收(tmp_path: Path, media_type: str) -> None:
    """`WorkflowManifest` 的 docstring 写着那三种是**举例**——收紧了会挡掉将来的第四类。"""
    _workflow(tmp_path, "w", manifest={"media_type": media_type})
    assert _by_id(WorkflowLibrary(root=tmp_path))["w"].media_type == media_type


# ── 3. 盘上哪些文件算一条工作流 ─────────────────────────────────────────


def test_货单文件不额外占一条(tmp_path: Path) -> None:
    """`<id>.manifest.json` 也以 `.json` 结尾——不排掉的话一条工作流会占两行。"""
    _workflow(tmp_path, "w", manifest={"title": "一条", "params": {}})
    assert [item.workflow_id for item in WorkflowLibrary(root=tmp_path).list_workflows()] == ["w"]


def test_没有本体的货单不算一条工作流(tmp_path: Path) -> None:
    """边界：货单是"某条工作流的"声明，本体不在，它声明的那条工作流就不存在。"""
    _write(tmp_path, "orphan.manifest.json", {"title": "孤儿"})
    assert WorkflowLibrary(root=tmp_path).list_workflows() == ()


def test_非json的文件不进来(tmp_path: Path) -> None:
    _write(tmp_path, "README.txt", {"title": "不是工作流"})
    (tmp_path / "notes.md").write_text("随手记", encoding="utf-8")
    _workflow(tmp_path, "w")
    assert [item.workflow_id for item in WorkflowLibrary(root=tmp_path).list_workflows()] == ["w"]


def test_后缀大小写不同不算(tmp_path: Path) -> None:
    """边界（见模块头）：后缀按大小写敏感比较 `.json`。少列一格不会让谁选不中（`load` 不受影响），
    多列一格在大小写敏感的盘上就是一条死项。"""
    _write(tmp_path, "UPPER.JSON", _API)
    assert WorkflowLibrary(root=tmp_path).list_workflows() == ()


def test_目录名带json的也不算(tmp_path: Path) -> None:
    """`is_file()` 那一道：同名目录不是工作流文件。"""
    (tmp_path / "d.json").mkdir()
    _workflow(tmp_path, "w")
    assert [item.workflow_id for item in WorkflowLibrary(root=tmp_path).list_workflows()] == ["w"]


def test_空目录给空清单(tmp_path: Path) -> None:
    """盘上没有工作流是**一个合法状态**（不是错误）——空清单照回。"""
    assert WorkflowLibrary(root=tmp_path).list_workflows() == ()


def test_多条一起列_每条各带自己的名字(tmp_path: Path) -> None:
    _workflow(tmp_path, "a", manifest={"title": "甲", "media_type": "image"})
    _workflow(tmp_path, "b", manifest={"title": "乙", "media_type": "video"})
    _workflow(tmp_path, "c")
    items = _by_id(WorkflowLibrary(root=tmp_path))
    assert {key: (item.display_name, item.media_type) for key, item in items.items()} == {
        "a": ("甲", "image"),
        "b": ("乙", "video"),
        "c": ("c", None),
    }


def test_输出顺序按id排_可复现(tmp_path: Path) -> None:
    """★ 默认顺序**确定**（按 id）——`iterdir()` 的顺序随文件系统而变，不排不可复现。

    ⚠️ 这**不是**"排序功能"（边界里那条）：没有排序参数、调用方指定不了顺序，
    这里钉的是"同一份盘内容两次给同一份输出"。
    """
    for workflow_id in ("zeta", "alpha", "mid"):
        _workflow(tmp_path, workflow_id)
    library = WorkflowLibrary(root=tmp_path)
    ids = [item.workflow_id for item in library.list_workflows()]
    assert ids == ["alpha", "mid", "zeta"]
    assert ids == [item.workflow_id for item in library.list_workflows()]


# ── 4. ★ 不变式：列出来的每一条都 load 得动 ─────────────────────────────


def test_清单里每一条都_load得动(tmp_path: Path) -> None:
    """核心不变式（模块头那条）：列在菜单上的东西，`load()` 必须能拾起来。"""
    _workflow(tmp_path, "a", manifest={"title": "甲"})
    _workflow(tmp_path, "b")
    library = WorkflowLibrary(root=tmp_path)
    summaries = library.list_workflows()
    assert len(summaries) == 2
    for item in summaries:
        loaded = library.load(item.workflow_id)
        assert loaded.workflow_id == item.workflow_id
        # 名字与类型两格必须与加载到的那份货单**同源**（不是列的时候看了别处）。
        assert item.display_name == (
            item.workflow_id if loaded.manifest is None or loaded.manifest.title is None
            else loaded.manifest.title
        )
        assert item.media_type == (
            None if loaded.manifest is None else loaded.manifest.media_type
        )


def test_界面格式的本体让整条清单响亮地报_并点名id(tmp_path: Path) -> None:
    """盘上摆错导出格式（官方编辑器里存成界面格式）是**真会踩**的坑。

    这一格**不许**静默跳过：它一年也不会自己好，而"菜单里少了一条"是没人会去查的那种
    症状。报了才有人去把那条工作流换回提交格式。
    """
    _write(tmp_path, "good.json", _API)
    _write(tmp_path, "bad.json", _UI_FORMAT)
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).list_workflows()
    message = str(caught.value)
    assert "bad" in message
    assert "界面格式" in message


def test_货单坏掉时响亮地报_并点名id(tmp_path: Path) -> None:
    _workflow(tmp_path, "w", manifest={"titel": "拼错的键"})
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).list_workflows()
    message = str(caught.value)
    assert "w" in message
    assert "多余的键" in message


def test_文件名当不了_id_时响亮地报(tmp_path: Path) -> None:
    """`".json"` 这个文件名切出来的 id 是空串——`load("")` 会拒。

    列出去＝菜单上多一条永远选不中的死项，所以这一格是**报**，不是"悄悄不列"。
    """
    _write(tmp_path, ".json", _API)
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).list_workflows()
    assert "workflow_id" in str(caught.value)


def test_目录不存在时_文案指向目录(tmp_path: Path) -> None:
    """与 `load()` 同一句话（同一道三级兜底的说明）——两条路的错法必须长得一样。"""
    missing = tmp_path / "根本没有这个目录"
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=missing).list_workflows()
    message = str(caught.value)
    assert "目录" in message
    assert str(missing) in message


# ── 5. 列清单是**只读**的 ───────────────────────────────────────────────


def test_列清单不写盘(tmp_path: Path) -> None:
    """列清单一眼都不该写盘：它是菜单，不是维护入口。

    判据取**目录条目 + 每个文件的摘要**——只看"文件在不在"会漏掉"内容被改写了"。
    """
    _workflow(tmp_path, "a", manifest={"title": "甲"})
    _workflow(tmp_path, "b")
    before = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(tmp_path.iterdir())
    }
    WorkflowLibrary(root=tmp_path).list_workflows()
    after = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(tmp_path.iterdir())
    }
    assert after == before


# ── 6. P-461-B：summary 里的参数视图（有 / 无两态）────────────────────


def _schema_spec() -> dict[str, Any]:
    return {
        "label": "清晰度（MP）",
        "control": "number",
        "min": 0.1,
        "max": 16,
        "step": 0.1,
        "default": 0.4,
        "group": "resolution",
        "order": 20,
        "unit": "MP",
    }


def test_有_schema_的行走视图_没有_schema_的行不带键(tmp_path: Path) -> None:
    """硬约束 1：`paramSchema` 可选；无 schema 的行**不带空信封**。"""
    _workflow(
        tmp_path,
        "with_schema",
        manifest={
            "param_schema_version": 1,
            "params": {
                "megapixels": {
                    "node": "115",
                    "input": "megapixels",
                    "schema": _schema_spec(),
                }
            },
        },
    )
    _workflow(tmp_path, "without_schema", manifest={"title": "老货单"})
    items = _by_id(WorkflowLibrary(root=tmp_path))

    with_schema = items["with_schema"].param_schema
    assert with_schema is not None
    assert with_schema["version"] == 1
    assert with_schema["source"] == "manifest:with_schema"
    param = with_schema["params"]["megapixels"]
    assert param["label"] == "清晰度（MP）"
    assert (param["min"], param["max"], param["step"]) == (0.1, 16, 0.1)
    assert param["default"] == 0.4
    assert param["display"] is None
    assert "node" not in json.dumps(with_schema, ensure_ascii=False)
    assert "input" not in json.dumps(with_schema, ensure_ascii=False)

    assert items["without_schema"].param_schema is None


def test_没有货单的行也拿不到空信封(tmp_path: Path) -> None:
    _workflow(tmp_path, "bare")
    assert _by_id(WorkflowLibrary(root=tmp_path))["bare"].param_schema is None
