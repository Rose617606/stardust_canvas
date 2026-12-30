r"""comfyui 工作流清单 / 详情两条路由的**路由体**（被测件：`server/routers/comfyui_workflows.py`）。

| 路由 | 状态码 | 行为 |
|---|---|---|
| `GET /api/comfyui/workflows` | 200 | 查询参数 `agent_only`；控制器 `list` |
| `GET /api/comfyui/workflows/{workflow_id}` | 200 / 404 / 500 | 路径参数 `workflow_id` ＋ 查询参数 `include_graph`；控制器 `get` |

## 期望形状（每一条都由本文件用例钉住）

| 期望形状 | 说明 |
|---|---|
| 外层 `{"workflows": [...]}`、无分页信封 | 清单路由只回这一个键 |
| 每条的七个键与**键序**：`id, name, title, source, node_count, node_types, agent_enabled` | 键序即线上顺序 |
| `id` ＝ `name` | 我方无子目录概念、id 用裸名 ⇒ 两者恒同值 |
| `title` ＝ 货单 `title`，缺了退回 id | 本仓库层判据只有一处（`WorkflowSummary.display_name`，`engines/workflow_library.py`）——本路由**不另判** |
| `source` 恒 `"user"` | 本件只面向本机用户工作流；另一值 `"template"` 依赖精选体系，本件不做 |
| `node_count` ＝ 提交格式的**键数** | 我方运行库只有提交格式，等价映射是顶层节点数 |
| `node_types` ＝ 各节点 `class_type` **去重＋排序** | `Array.from(new Set(...)).sort()` 的等价映射取 `class_type`。**排序是 `.sort()`（码元序），不是 `localeCompare`** |
| `node_types` 的**码元序**（两条） | `.sort()` 不带比较器 ⇒ `String(x)` 的 UTF-16 码元序；本仓同类实现见 `canvas/node_views.py` 的 `js_sort_key_for_node_id`。第二对：`B`(0x0042) / `ā`(0x0101)——**实跑 node 24.12.0** 核过 `['ā','B'].sort()` → `["B","ā"]`（码元序），而 `utf-16-le` 会给出反序；星平面那一对（`😀A`/`￿B`）在 be/le 下**同序**，单靠它杀不掉 `le` |
| 孤代理 `class_type` 照 200 出网、且转义成 `\ud800` | 实跑 node：`JSON.stringify({node_types:["\ud800"]})` → `{"node_types":["\ud800"]}`（ES2019 well-formed，小写十六进制）；JS 字符串允许孤代理、`Set`/`.sort()` 照排（这一格是推断：网关侧未实跑） |
| 按 `title` **升序** | `.sort((a, b2) => a.title.localeCompare(b2.title))` |
| `agent_only` 只有**完全一致**的 `"true"` 才过滤 | `agentOnly === "true"` |
| `agent_enabled` 恒 `true` | 名单文件读侧 ENOENT ⇒ 空 Set ⇒ 全 true；我方无名单文件，恒取该格 |
| 空清单 ＝ **200** ＋ `{"workflows": []}` | 空目录就是 `readdir` 回空数组 ⇒ `workflows: []`（不是 404）；我方库层把"盘上一条都没有"定为**合法状态**（`workflow_library.py` 的库层判据） |
| 404 的**码与句** | `{code:"WORKFLOW_NOT_FOUND", message:"工作流不存在"}`（本边界定死）。三个失败面（非法 id / 文件不在 / JSON 坏）**归一**且**不回路径** |
| 500 的码 `INTERNAL_ERROR` | 本仓兜底映射：`WorkflowLibraryError` 是 `ValueError`、不在 `map_error_to_http` 的表里 ⇒ 末行 `return 500, "INTERNAL_ERROR"`（`src/server/app.py` 的 `map_error_to_http`） |
| 详情 `?include_graph=true` **也不带图** | `...includeGraph ? { graph } : {}` 的行为存在；我方不实现该参数 ⇒ 恒等于 false |

## 这一层管什么、不管什么

- **管**：两条路由的线上形状（状态码、键与键序、排序、过滤、404/500 面）。
- **不管**：`app.py` 的接线——本件**一个字都不许碰 `app.py`**，注册归「接线包」。
  所以 `client` 夹具是**裸 `FastAPI()` ＋ `include_router(被测模块那个真 router 对象)`**：
  同类做法见 `tests/health_probe_test.py`（同一处境："接线归接线包，本包不许碰 app.py"）、
`tests/server/test_assets_reconcile_route.py` 的 `_new_app`。
  ★ 这里的 `router` **就是**被测模块里那一个（接线包将来 `include_router` 的也是它），
  不是另建的替身——夹具不替被测装"被被测的路由"。

## 夹具不替被测撑腰

`client` 只做两件事：建一个**空壳 app**、把被测那个 router 对象挂上去。**没有**假服务、
**没有**假 `WorkflowLibrary`、**没有**替被测判过的入参。工作流目录走 `COMFYUI_WORKFLOW_DIR`
env（三级兜底里"部署时配在哪"那一格，与 `tests/server/test_workflow_list_route.py`
同一个理由），被测路由每次请求自己构造库、自己读盘。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.routers import comfyui_workflows
from server.routers.comfyui_workflows import (
    router as comfyui_workflows_router,
)
from server.routers.workflow_draft_params import _source_sha256 as expected_source_sha256

# ── 两条路径：**字面量**，不从被测模块 import ─────────────────────────────
#
# ★ 与 `ROW_KEYS` 同一条纪律：期望值一律**写死**，
# 从被测模块 import 常量就等于"常量写错时测试跟着它走"——24 条照绿。
# 请求全部打这两个字面量；被测模块那两个常量由下面 `test_两条路径的常量就是这两个字面量` 单独钉。
WORKFLOWS_URL = "/api/comfyui/workflows"
# 详情那条的**请求用**路径前缀（路径模板里的 `{workflow_id}` 由用例自己拼）。
DETAIL_URL_PREFIX = WORKFLOWS_URL + "/"
# 契约里的路径模板（含路径参数名）——`workflows/:workflowId`。
WORKFLOW_DETAIL_LITERAL = "/api/comfyui/workflows/{workflow_id}"

WORKFLOWS_JSON_NAME = "comfyui-workflows"

# 一份**提交格式**本体（顶层键是节点 id、每节点带非空 `class_type`）。
_API: dict[str, Any] = {"3": {"class_type": "KSampler", "inputs": {"steps": 20}}}
# 一份**界面格式**：顶层带 `nodes` / `links` 数组（库层会响亮地拒）。
_UI_FORMAT: dict[str, Any] = {"nodes": [], "links": [], "version": 0.4}

# 每条的七个键与键序——**字面量**，不从被测模块 import（那样改常量测试会跟着走）。
ROW_KEYS: list[str] = [
    "id",
    "name",
    "title",
    "source",
    "node_count",
    "node_types",
    "agent_enabled",
]


@pytest.fixture
def client() -> Iterator[TestClient]:
    """裸 `FastAPI()` ＋ 被测模块那个真 router（见模块头）。

    ⚠️ **不是 `create_app`**：两条路由不碰 `app.state`、不碰画布、不建工作区——这正是
    它们的特征（"纯读本机工作流库"）。用 `create_app` 会把这件特征盖住，也会把
    "接线到底生效没有"混进来（那是接线包的判别格）。
    """
    app = FastAPI()
    app.include_router(comfyui_workflows_router)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def workflow_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """工作流目录指向 `tmp_path` 下一个**空**目录——不碰仓库里任何一个字节。

    走 env（`COMFYUI_WORKFLOW_DIR`）而不是给路由塞参数：三级兜底里那一格就是"部署时配在哪"，
    而路由每次请求才构造那个库（它无状态），请求那一刻读得到这个 env。
    """
    root = tmp_path / WORKFLOWS_JSON_NAME
    root.mkdir()
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(root))
    return root


def _put(root: Path, name: str, payload: Any) -> None:
    (root / name).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _workflow(root: Path, workflow_id: str, *, api: Any = None, manifest: Any = None) -> None:
    _put(root, f"{workflow_id}.json", _API if api is None else api)
    if manifest is not None:
        _put(root, f"{workflow_id}.manifest.json", manifest)


def _rows(response: Any) -> list[dict[str, Any]]:
    body = response.json()
    assert set(body) == {"workflows"}, body
    return body["workflows"]


def _one_row(client: TestClient, workflow_dir: Path, **kwargs: Any) -> dict[str, Any]:
    """种一条、列一次、回那一行（省掉每格一次 `_workflow` ＋ `_rows`）。"""
    _workflow(workflow_dir, kwargs.pop("workflow_id", "w"), **kwargs)
    rows = _rows(client.get(WORKFLOWS_URL))
    assert len(rows) == 1, rows
    return rows[0]


# ══════════════════════════════════════════════════════════════════════
# 一、清单：200 与响应体
# ══════════════════════════════════════════════════════════════════════


def test_空库回_200_与空数组(client: TestClient, workflow_dir: Path) -> None:
    """盘上一条都没有是**合法状态**：200 ＋ `{"workflows": []}`（不是 404、不是错误）。

    ★ 整份体比一次（不只是比 `workflows` 那一格）：多一个信封键也算红。
    """
    response = client.get(WORKFLOWS_URL)
    assert response.status_code == 200, response.text
    assert response.json() == {"workflows": []}


def test_一条的七个键与键序(client: TestClient, workflow_dir: Path) -> None:
    """键序也是契约（与 `http_errors.error_body` 那条同一条口径）：字典保插入序、
    `JSONResponse` 不重排，所以写下的顺序就是线上的顺序。"""
    row = _one_row(client, workflow_dir)
    assert list(row) == ROW_KEYS


def test_一条的取值逐键(client: TestClient, workflow_dir: Path) -> None:
    """九个格子一次全钉：`id`/`name` 同值、`title` 来自货单、`source` 恒 `"user"`、
    `node_count` 数顶层节点、`node_types` 去重后排序、`agent_enabled` 恒 `true`。

    本体的三个节点里 `KSampler` 重复一次——去重不是"恰好没重复"，是**真的**去掉了。
    """
    _workflow(
        workflow_dir,
        "h3_t2v",
        api={
            "7": {"class_type": "KSampler", "inputs": {"steps": 20}},
            "3": {"class_type": "LoadImage", "inputs": {}},
            "9": {"class_type": "KSampler", "inputs": {}},
        },
        manifest={"title": "首尾帧", "media_type": "video"},
    )
    assert _rows(client.get(WORKFLOWS_URL)) == [
        {
            "id": "h3_t2v",
            "name": "h3_t2v",
            "title": "首尾帧",
            "source": "user",
            "node_count": 3,
            "node_types": ["KSampler", "LoadImage"],
            "agent_enabled": True,
        }
    ]


def test_没货单时_title_退回_id(client: TestClient, workflow_dir: Path) -> None:
    """货单可选（`<id>.manifest.json` 不在就是没有）——名字退回 id，**不编一个**。"""
    assert _one_row(client, workflow_dir, workflow_id="bare")["title"] == "bare"


def test_货单给了空白_title_也退回_id(client: TestClient, workflow_dir: Path) -> None:
    """空串 / 全空白与"没声明"**同一格**（判据 `trim_text`，库层那一处）。

    本路由**不另判一遍**：这一格是"判据只有一处"的判别——谁在路由里补一道
    `title.strip() or id`，两条判据迟早分岔。
    """
    assert (
        _one_row(client, workflow_dir, workflow_id="bare", manifest={"title": "   "})["title"]
        == "bare"
    )


def test_空提交格式_零节点也列得出(client: TestClient, workflow_dir: Path) -> None:
    """`{}` 是**合法**提交格式（库层那道闸只查"顶层没有界面格式标记键 ＋ 每个顶层成员带
    `class_type`"，零个成员的循环不跑）。

    ⇒ `node_count` 是 `0`、`node_types` 是 `[]`——**键在、值是空**，不是整个键缺席
    （清单里 `node_types` 恒带；它是空数组时键也在）。
    """
    row = _one_row(client, workflow_dir, workflow_id="empty", api={})
    assert row["node_count"] == 0
    assert row["node_types"] == []


def test_节点类型按_JS_码元序排(client: TestClient, workflow_dir: Path) -> None:
    """★ 排序口径是 **JS 默认 `.sort()`（UTF-16 码元序）**，不是 Python 的码点序。

    `.sort()` 不带比较器；本仓同类实现见 `canvas/node_views.py` 的 `js_sort_key_for_node_id`
    记着实跑证据：JS 把 `c-😀` 排在 `c-￿` **之前**（`0xD83D < 0xFFFF`），而 Python 的
    码点序把 `😀`（`0x1F600`）排在 `￿` **之后**——两序在这一格上**恰好相反**。
    谁把 `_js_sort_key` 换成裸 `sorted()`，这条就红。
    """
    row = _one_row(
        client,
        workflow_dir,
        api={
            "1": {"class_type": "😀A", "inputs": {}},
            "2": {"class_type": "￿B", "inputs": {}},
        },
    )
    assert row["node_types"] == ["😀A", "￿B"]


def test_节点类型的排序键必须是大端码元序(client: TestClient, workflow_dir: Path) -> None:
    """★ **这条用例补的牙**（曾实测：把 `utf-16-be` 改成 `utf-16-le` 时同类用例全绿）。

    为什么上面那一对杀不掉 `le`：`😀A`（首码元 `0xD83D`）与 `￿B`（`0xFFFF`）在 be 与 le 两种
    编码下**首字节就决出**（`0x3D` vs `0xFF`），两序同结论。要有牙得用一对"两种编码下**反序**"的：
    `B`（`0x0042`）/ `ā`（`0x0101`）——be 的字节是 `00 42` / `01 01` ⇒ **B 在前**（= JS 码元序），
    le 的字节是 `42 00` / `01 01` ⇒ **ā 在前**（反了）。

    期望值：`.sort()` 默认比较（码元序）＋**实跑 node 24.12.0**：
    `['ā','B'].sort()` → `["B","ā"]`。
    """
    row = _one_row(
        client,
        workflow_dir,
        api={
            "1": {"class_type": "ā", "inputs": {}},
            "2": {"class_type": "B", "inputs": {}},
        },
    )
    assert row["node_types"] == ["B", "ā"]


def test_孤代理的_class_type_不把整张清单打成_500(
    client: TestClient, workflow_dir: Path
) -> None:
    """★ **孤代理 `class_type` 曾让清单 500**（本用例钉的回归）。

    构造（同一手法）：**文件字节里写 JSON 转义 `\\ud800`**（不能走 `_put`——Python 侧
    带孤代理的 `str` 根本编不出 UTF-8）。它过得了库层那道闸（非空字符串），却在路由层炸：
    老实现的 `_js_sort_key` 用 `encode("utf-16-be")`，孤代理编不出来 ⇒ `UnicodeEncodeError` ⇒
    500，而 `message` 是 **Python 编解码器原样文案**（内部实现泄漏）。

    期望行为：JS 字符串**允许**孤代理，`Set` / `.sort()` 照排 ⇒ 200
    （这一格是推断：网关侧未实跑）。线上字节形态也是实跑 node 核的：
    `JSON.stringify({node_types:["\\ud800"]})` → `{"node_types":["\\ud800"]}`（ES2019 well-formed，
    小写十六进制转义）。清单与详情**两条**都要活。
    """
    (workflow_dir / "surrogate.json").write_text(
        '{"1": {"class_type": "\\ud800", "inputs": {}}}', encoding="utf-8"
    )
    response = client.get(WORKFLOWS_URL)
    assert response.status_code == 200, response.text
    rows = _rows(response)
    assert [row["id"] for row in rows] == ["surrogate"]
    assert rows[0]["node_types"] == ["\ud800"]
    # 出网的字节形态照 JS：孤代理转义成 \ud800（不是原样塞进 body——那编不出合法 UTF-8）
    assert '"\\ud800"' in response.text
    detail = client.get(DETAIL_URL_PREFIX + "surrogate")
    assert detail.status_code == 200, detail.text
    assert detail.json() == rows[0]
    # 好那条不受连累（坏那条坏了，好那条仍要 200）
    _workflow(workflow_dir, "good")
    good = client.get(DETAIL_URL_PREFIX + "good")
    assert good.status_code == 200, good.text
    assert good.json()["node_types"] == ["KSampler"]


def test_现阶段没有大小闸_超大工作流照样整份读进来(
    client: TestClient, workflow_dir: Path
) -> None:
    """★ **钉子，不是契约**：这里有两道大小闸的对照事实，本实现**一格没有**。

    三个大小闸的数是：`MAX_WORKFLOW_BYTES = 5 * 1024 * 1024`、
    `MAX_INDEX_BYTES = 16 * 1024 * 1024`、`MAX_AGENT_ACCESS_BYTES = 1024 * 1024`。
    对照行为：清单里超 5 MB 那条**静默降级**（
    `if (content.byteLength > MAX_WORKFLOW_BYTES) return summary;`）、详情里**404**。

    我方为什么没做：读盘发生在库层（`list_workflows()` / `load()` 里面），路由层要加闸只有两条路
    ——**读完之后**再判（内存已经花掉，闸就没意义）或**自己重扫一遍目录**（那是第二套判据，
    而目录扫描的判据已经不少）。两条都不做，改请库层给口子（已登记）。

    ⚠️ **这条断言的是"现状没有闸"**：库层真加了口子之后**它会红，红得对**——那时把它改成
    "超限那条不出现（清单）/ 404（详情）"。
    """
    oversized = 5 * 1024 * 1024 + 1  # = MAX_WORKFLOW_BYTES + 1
    _put(
        workflow_dir,
        "big.json",
        {"1": {"class_type": "Big", "inputs": {"blob": "x" * oversized}}},
    )
    assert (workflow_dir / "big.json").stat().st_size > oversized
    response = client.get(WORKFLOWS_URL)
    assert response.status_code == 200, response.text  # ← 现状：无闸（库层加了口子后这一行会红）
    assert [row["id"] for row in _rows(response)] == ["big"]


def test_多条一起列_按_title_升序(client: TestClient, workflow_dir: Path) -> None:
    """按 `title` 升序（`a.title.localeCompare(b.title)`）。

    ★ 三个 id 与三个 title 的次序**故意相反**：按 id 排（库层的默认输出顺序）与按 title 排
    在这一份盘上给出**两种次序**，所以"忘了排序"会红。
    ⚠️ 期望值只用**两种排序法结论相同**的标题（ASCII 纯字母）：`localeCompare` 是 ICU 排序，
    我方用 Python 默认序（已登记）——拿中文/混排当期望值就成了"从自己的实现反推"。
    """
    _workflow(workflow_dir, "z_id", manifest={"title": "Alpha"})
    _workflow(workflow_dir, "m_id", manifest={"title": "Beta"})
    _workflow(workflow_dir, "a_id", manifest={"title": "Gamma"})
    assert [row["id"] for row in _rows(client.get(WORKFLOWS_URL))] == ["z_id", "m_id", "a_id"]


# ══════════════════════════════════════════════════════════════════════
# 二、清单：agent_only 与 agent_enabled
# ══════════════════════════════════════════════════════════════════════


def test_agent_enabled_恒_true(client: TestClient, workflow_dir: Path) -> None:
    """取"读侧 ENOENT ⇒ 空 Set ⇒ 全 true"那一格：我方无名单文件。

    判据用 `is True`（不是真值判断）：`agent_enabled` 是布尔字段，
    哪天有人写成 `1` / `"true"`，这一格也要红。
    """
    _workflow(workflow_dir, "a")
    _workflow(workflow_dir, "b")
    rows = _rows(client.get(WORKFLOWS_URL))
    assert len(rows) == 2
    assert all(row["agent_enabled"] is True for row in rows)


@pytest.mark.parametrize(
    "query",
    [
        {"agent_only": "true"},
        {"agent_only": "1"},
        {"agent_only": "True"},
        {},
    ],
    ids=["true", "1", "True", "缺省"],
)
def test_agent_only_只认逐字_true(
    client: TestClient, workflow_dir: Path, query: dict[str, str]
) -> None:
    """`agentOnly === "true"`——按**字符完全一致**比：`"1"` / `"True"` / 空串 / 缺省
    一律当假，照原样全列。

    ★ 照实说这四格的**牙口**（实测过，不是推的）：我方 `agent_enabled` 恒 `true` ⇒ 过滤
    **恒无操作**，所以这四格**分不出**"实现了过滤"与"删掉了过滤"，**也分不出**"条件写反"
    （两种都仍然会全列）。它们真正能分出的只有
    一件事：**`true` 那一格不许把行扔了**（把过滤写成"过滤掉 agent_enabled 为真的条目"，
    `?agent_only=true` 会回空集，当场红）。
    字符级语义本身由下面那条"关掉两条"的用例守着。
    """
    _workflow(workflow_dir, "a")
    _workflow(workflow_dir, "b")
    response = client.get(WORKFLOWS_URL, params=query)
    assert response.status_code == 200, response.text
    assert [row["id"] for row in _rows(response)] == ["a", "b"]


def test_agent_only_的逐字语义_两条都关掉之后才有观察面(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """★ 这条用**关掉两条**的方式取得可观察面：这条原先是"人为把 `AGENT_ENABLED` 常量翻成
    `False`"——因为当时 `agent_enabled` 恒 `true`，那一支**没有观察面**（原 docstring
    自己写着"上面那四格既杀不掉删掉过滤、也杀不掉条件写反"，M4 实测不红）。

    名单真落地之后不必再翻常量：**把两条都关掉**就得到同一份可观察面，
    而且走的是生产路径（写口 → 文件 → 读侧），不是 monkeypatch 一个常量。

    | 请求 | 期望 |
    |---|---|
    | `?agent_only=true` | **一行都不剩**（字符完全一致命中 ⇒ 两条都被滤掉） |
    | `?agent_only=True` | 两行都在（**大小写敏感**：`"True"` 不算 true） |
    | `?agent_only=1` | 两行都在 |
    | 缺省 | 两行都在 |

    实测这条能杀掉"删掉过滤"与"条件写反"两种突变。
    """
    _workflow(workflow_dir, "a")
    _workflow(workflow_dir, "b")
    for workflow_id in ("a", "b"):
        assert (
            client.patch(_agent_access_url(workflow_id), json={"enabled": False}).status_code
            == 200
        )
    assert _rows(client.get(WORKFLOWS_URL, params={"agent_only": "true"})) == []
    assert [
        row["id"] for row in _rows(client.get(WORKFLOWS_URL, params={"agent_only": "True"}))
    ] == ["a", "b"]
    assert [
        row["id"] for row in _rows(client.get(WORKFLOWS_URL, params={"agent_only": "1"}))
    ] == ["a", "b"]
    assert [row["id"] for row in _rows(client.get(WORKFLOWS_URL))] == ["a", "b"]


# ══════════════════════════════════════════════════════════════════════
# 三、详情：200 与 404 / 500
# ══════════════════════════════════════════════════════════════════════


def test_详情与清单条逐键同形(client: TestClient, workflow_dir: Path) -> None:
    """详情回的**就是清单里那一条**（同名同形的七个键）——同一个盘、
    同一份判据。比"两份都对"更强的一条：两边**逐键逐值相等**，连键序也比。
    """
    _workflow(
        workflow_dir,
        "h3_t2v",
        api={
            "7": {"class_type": "KSampler", "inputs": {"steps": 20}},
            "3": {"class_type": "LoadImage", "inputs": {}},
            "9": {"class_type": "KSampler", "inputs": {}},
        },
        manifest={"title": "首尾帧", "media_type": "video"},
    )
    row = _rows(client.get(WORKFLOWS_URL))[0]
    response = client.get(DETAIL_URL_PREFIX + row["id"])
    assert response.status_code == 200, response.text
    assert list(response.json()) == ROW_KEYS
    assert response.json() == row


def test_详情_带_include_graph_也不带图(client: TestClient, workflow_dir: Path) -> None:
    """裁剪：`?include_graph=true` 会把整张**界面格式图**挂上去
    （`...includeGraph ? { graph } : {}`）；我方运行库只有提交格式、
    不实现这个参数 ⇒ 带它也**没有 `graph` 键**（不是 `null`）。
    """
    _workflow(workflow_dir, "w", manifest={"title": "首尾帧"})
    row = _rows(client.get(WORKFLOWS_URL))[0]
    response = client.get(DETAIL_URL_PREFIX + "w", params={"include_graph": "true"})
    assert response.status_code == 200, response.text
    assert "graph" not in response.json()
    assert response.json() == row


def test_详情_不存在的_id_回_404_带码(client: TestClient, workflow_dir: Path) -> None:
    """`{code, message}` 是本边界约定（与 `server/routers/asset_surface.py` 的 `_not_found` 同形）。

    消息是**归一句**：另一处失败面抛的是 Node 的
    `ENOENT: no such file or directory, stat '<绝对路径>'`——**路径会出网**，
    我方不回路径（安全底线，已登记）。
    """
    _workflow(workflow_dir, "exists")
    response = client.get(DETAIL_URL_PREFIX + "nope")
    assert response.status_code == 404, response.text
    assert response.json() == {"code": "WORKFLOW_NOT_FOUND", "message": "工作流不存在"}


def test_详情_带盘符的非法_id_也回_404(client: TestClient, workflow_dir: Path) -> None:
    """id 非法与"不存在"**同一格**（都是"它不在库列出的 id 里"）——404，不是 500。

    ★ 盘上特意**放了一条 `C.json`**：证明这一格的 404 不是"文件不在"，而是"`C:` 不是
    一个合法的 id"（库层的 `PATH_SEPARATOR_CHARS` 含 `:`）。
    走 `%3A` 是为了让这一格**真的进到处理函数**（解码后 `C:`）而不是被路由层先截掉。
    """
    _workflow(workflow_dir, "C")
    response = client.get(DETAIL_URL_PREFIX + "C%3A")
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "WORKFLOW_NOT_FOUND"
    # ★ 不把路径/盘符回显给客户端。
    assert "C:" not in response.json()["message"]


def test_详情_目录不存在回_500_带码(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """目录配错是**服务端**的事（客户端改入参改不动它）⇒ 500 ＋ 本仓兜底码。

    与清单那条**同一处置**（`tests/server/test_workflow_list_route.py` 钉的是清单）：
    `WorkflowLibraryError` 是 `ValueError`、不在 `map_error_to_http` 的表里
    （`src/server/app.py` 的 `map_error_to_http` 末行）。`message` 是库层文案——它带着那个目录，照着就能改。
    """
    missing = tmp_path / "根本没有这个目录"
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(missing))
    response = client.get(DETAIL_URL_PREFIX + "anything")
    assert response.status_code == 500, response.text
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert str(missing) in body["message"]


def test_清单_目录不存在回_500_带码(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """目录配错时**不回空清单**：空清单与"没有目录"在菜单上长得一模一样，
    而那句谎会把人引向"我是不是没放文件"（`src/server/routers/generation.py` 的 `list_workflows_route` 同一条口径）。
    """
    missing = tmp_path / "根本没有这个目录"
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(missing))
    response = client.get(WORKFLOWS_URL)
    assert response.status_code == 500, response.text
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert str(missing) in body["message"]


def test_详情_同目录里有一条坏文件时整条路也回_500(
    client: TestClient, workflow_dir: Path
) -> None:
    """★ **登记在案的行为**（不是意外）：详情先走库的 `list_workflows()` 找那一行
    （Why：`title` 的判据只有库层一处，见 `_row` 的注释），而库的清单是**全有或全无**
    ——"列出来的每条都必须 load 得动"（`workflow_library.py` 的不变式），坏一条
    **响亮地报**。

    ⇒ 目录里任何一条坏文件（这里是一条界面格式）都会让**别的**工作流的详情也 500。
    这条用例把这份代价**钉在明处**：要改成"只读那一条"就得另给库层一个按 id 取摘要的口子
    （已登记："需要 `workflow_library.py` 加 …"），而不是在路由里重判一遍 title。
    """
    _workflow(workflow_dir, "good")
    _put(workflow_dir, "bad.json", _UI_FORMAT)
    response = client.get(DETAIL_URL_PREFIX + "good")
    assert response.status_code == 500, response.text
    assert response.json()["code"] == "INTERNAL_ERROR"


# ══════════════════════════════════════════════════════════════════════
# 四、这两条路由自己的形状（真 router 对象 / 纯读 / 方法）
# ══════════════════════════════════════════════════════════════════════


def test_两条路径的常量就是这两个字面量() -> None:
    """★ **这条用例补的牙**（曾实测：把常量改成 `/api/comfyui/workflowz` 时同类用例全绿）。

    Why 单列一条：全部请求都打**字面量**（`WORKFLOWS_URL` / `WORKFLOW_DETAIL_LITERAL`），
    所以常量写错时请求会打到别的路径上——那些用例**会**红；但"红在哪里"要有一条**说得准**
    的用例：就是这一条（契约第一格 = 路径本身，字符级可比）。

    期望值：前缀 `/api/comfyui` ＋ 两条 `GET workflows`
    / `GET workflows/:workflowId`。
    """
    assert comfyui_workflows.WORKFLOWS_PATH == "/api/comfyui/workflows"
    assert comfyui_workflows.WORKFLOW_DETAIL_PATH == "/api/comfyui/workflows/{workflow_id}"
    # 请求用的那两个字面量也是同一份（不是另抄一遍）
    assert WORKFLOWS_URL == "/api/comfyui/workflows"
    assert WORKFLOW_DETAIL_LITERAL == "/api/comfyui/workflows/{workflow_id}"


def test_路由表就是那两条() -> None:
    """只 import、不发请求：全部路由**挂在这个真 router 对象上**（接线包 import 的是同一个）。

    数法是本件全部路由的完整清单——多一条少一条都红，**那不是假红**，
    是"本件的 HTTP 面变了"（同类条数闸见 `tests/health_probe_test.py`）。
    改的只应是期望值那一格，判据一字不动。


























    """
    operations = sorted(
        (sorted(route.methods)[0], route.path) for route in comfyui_workflows_router.routes
    )
    assert operations == [
        ("DELETE", WORKFLOW_DETAIL_LITERAL),
        ("GET", NODE_WORKFLOWS_LITERAL),
        ("GET", "/api/comfyui/runs/{run_id}/status"),
        ("GET", WORKFLOWS_URL),
        ("GET", WORKFLOW_DETAIL_LITERAL),
        # ⚠️ 次序是**字符串序**：同为 `/workflows/{workflow_id}` 前缀时，段名短的在前，
        # `dependencies`(d) 排在 `export`(e) 之前。
        ("GET", DEPENDENCIES_LITERAL),
        ("GET", WORKFLOW_EXPORT_LITERAL),
        ("PATCH", AGENT_ACCESS_LITERAL),
        ("PATCH", WORKFLOW_METADATA_LITERAL),
        # 字符串序：`runs`(r) 排在 `workflows`(w) 之前；`/runs` 是 `/runs/{run_id}/…` 的前缀。
        ("POST", RUNS_REGISTER_LITERAL),
        ("POST", "/api/comfyui/runs/{run_id}/save-workflow"),
        ("POST", "/api/comfyui/workflows/edit"),
        ("POST", IMPORT_LITERAL),
        ("POST", PREFLIGHT_LITERAL),
        ("POST", "/api/comfyui/workflows/save-node-workflow"),
        # ⚠️ 次序是**字符串序**：`{`(0x7B) 排在 `i` / `p` / `s` 之后 ⇒ 带路径参数那两条垫底。
        ("POST", CLEAR_DELETED_BINDINGS_LITERAL),
        ("POST", OPEN_LITERAL),
        ("PUT", EDITABLE_LITERAL),
        ("PUT", EXECUTABLE_LITERAL),
    ]


def test_两条路都不碰_app_state_也不碰画布(
    client: TestClient, workflow_dir: Path
) -> None:
    """夹具是**裸 `FastAPI()`**：没有 `create_app` 挂的 `app.state.canvas_service`、
    没有工作区、没有 `canvas.json`。两条路在它上面照样答得出来 ⇒ 它们**只读本机工作流库**。

    Why 值得单列：哪天有人顺手接进 `Canvas`（"复用那个锁"之类），这条就红——
    而红的方向是对的：列清单/看一条不该被画布的状态拖住，也不该在画布坏了的时候跟着坏。
    """
    _workflow(workflow_dir, "w")
    assert client.get(WORKFLOWS_URL).status_code == 200
    assert client.get(DETAIL_URL_PREFIX + "w").status_code == 200


def test_清单这条是_GET_不是_POST(client: TestClient, workflow_dir: Path) -> None:
    """纯读的一条口——`POST` 该是 405（方法不对），而不是"悄悄当 GET 处理"。"""
    assert client.post(WORKFLOWS_URL, json={}).status_code == 405


# ══════════════════════════════════════════════════════════════════════
# 五、导出口（**我方自造**）
# ══════════════════════════════════════════════════════════════════════
#
# 形状是本节用例定死的——
# `GET /api/comfyui/workflows/{workflow_id}/export` ⇒ 200 ＋
# `Content-Type: application/json` ＋ `Content-Disposition: attachment; filename="<裸 id>.json"`
# ＋ **盘上那份文件的原始字节**；不存在 / id 非法 ⇒ 404（与详情**同码同文**）；其余失败 ⇒ 500。
#
# ★ 期望值仍然**不许从自己的实现反推**：
#   - 状态码、两个头：本节用例逐条钉住；
#   - 404 的码与句：同上（与详情同一格——第四节已经钉过一次，第五节钉的是"出口也走同一格"）；
#   - 非 ASCII 那一格：**本件自己定的**（按既有代码/标准定），
#     期望形状按 RFC 6266 4.3 节 ＋ RFC 5987（下面那条用例的 docstring 里给出全式）。

# 导出那条的**请求用**后缀（前缀与详情共用 `DETAIL_URL_PREFIX`）——字面量，不从被测模块 import。
EXPORT_URL_SUFFIX = "/export"
# 契约里的路径模板（含路径参数名）——留给"路径常量"与"路由表"那两条用例字符级比。
WORKFLOW_EXPORT_LITERAL = "/api/comfyui/workflows/{workflow_id}/export"


def _export_url(workflow_id: str) -> str:
    """`<详情前缀><裸 id>/export` —— 与详情那几处同一个拼法（`DETAIL_URL_PREFIX + …`）。"""
    return DETAIL_URL_PREFIX + workflow_id + EXPORT_URL_SUFFIX


def test_导出_200_三个头_且字节逐字节等于盘上那份(
    client: TestClient, workflow_dir: Path
) -> None:
    """★ 本卖点唯一不能出的错：**盘上那份文件的字节原样出去**。

    盘上那份**故意写成"再序列化一次就会变"的形状**（带缩进、带行尾换行）——谁把实现改成
    "读成对象再 `json.dumps` 一遍"，字节就与盘上那份不同，这条当场红。所以下面比的是
    **`read_bytes()`**（不是"解析后相等"）：缩进与那个行尾换行都是判别格，不是装饰。
    """
    raw = '{\n  "3": {"class_type": "KSampler", "inputs": {"steps": 20}}\n}\n'
    (workflow_dir / "w.json").write_text(raw, encoding="utf-8")
    response = client.get(_export_url("w"))
    assert response.status_code == 200, response.text
    # 两格：媒体类型与处置头（ASCII id ⇒ 原样就是那一个形状）。
    assert response.headers["content-type"] == "application/json"
    assert response.headers["content-disposition"] == 'attachment; filename="w.json"'
    # 字节面：**盘上那份**（缩进与行尾换行都还在）。
    assert response.content == (workflow_dir / "w.json").read_bytes()
    assert b"\n  " in response.content


def test_导出_不存在的_id_回_404_带码(client: TestClient, workflow_dir: Path) -> None:
    """与详情的 404 **同码同文**：同一件事同一形状——客户端该改的都是入参那个 id。

    `{code, message}` 是本边界约定（与 `server/routers/asset_surface.py` 的 `_not_found` 同形），
    消息是**归一句**（不回路径：详情那一格把 Node 的绝对路径出网了，见模块头那张表）。
    """
    _workflow(workflow_dir, "exists")
    response = client.get(_export_url("nope"))
    assert response.status_code == 404, response.text
    assert response.json() == {"code": "WORKFLOW_NOT_FOUND", "message": "工作流不存在"}


def test_导出_带盘符的非法_id_也回_404(client: TestClient, workflow_dir: Path) -> None:
    """id 非法与"不存在"**同一格**（判据同在库列出的 id 集合里，与详情那条同一套判据）。

    盘上特意**放一条 `C.json`**（与详情那条同一个手法）：`C:` 落 404 **不是**因为"文件不在"，
    而是因为它不是一个合法 id——`:` 是 Windows 的盘符，`root / "C:.json"` 会把整个工作流
    目录顶掉（`workflow_library.py` 的 `PATH_SEPARATOR_CHARS` 就是为它设的）。
    走 `%3A` 是为了让这一格**真的进到处理函数**（解码后 `C:`）而不是被路由层先截掉。
    """
    _workflow(workflow_dir, "C")
    response = client.get(_export_url("C%3A"))
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "WORKFLOW_NOT_FOUND"
    # ★ 不把路径/盘符回显给客户端（与详情同一条安全底线）。
    assert "C:" not in response.json()["message"]


def test_导出_目录不存在回_500_带码(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """目录配错是**服务端**的事（客户端改入参改不动它）⇒ 500 ＋ 本仓兜底码。

    与清单 / 详情那两条**同一处置**（第四节 `test_详情_目录不存在回_500_带码` 钉的是详情）：
    `WorkflowLibraryError` 是 `ValueError`、不在 `map_error_to_http` 的表里 ⇒ 末行
    `return 500, "INTERNAL_ERROR"`。`message` 是库层文案——它带着那个目录，照着就能改。
    """
    missing = tmp_path / "根本没有这个目录"
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(missing))
    response = client.get(_export_url("anything"))
    assert response.status_code == 500, response.text
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert str(missing) in body["message"]


def test_导出_同目录里有一条坏文件时整条路也回_500(
    client: TestClient, workflow_dir: Path
) -> None:
    """★ **登记在案的行为**（不是意外）：导出的存在性判据与详情**同源**——都问库
    `list_workflows()` 那份"列出来的每条都 load 得动"的清单（全有或全无）。

    ⇒ 同目录里**任何一条**坏文件（这里是一条界面格式）会让导出也 500。代价与详情那条
    **是同一份**（`test_详情_同目录里有一条坏文件时整条路也回_500` 已经把那一格钉在明处）；
    本条把**导出这一格**同样钉住：谁把实现改成"不查清单、直接读盘"，这条会红——那时
    "代价没了"这件事要有人**明写**，而不是悄悄发生。
    """
    _workflow(workflow_dir, "good")
    _put(workflow_dir, "bad.json", _UI_FORMAT)
    response = client.get(_export_url("good"))
    assert response.status_code == 500, response.text
    assert response.json()["code"] == "INTERNAL_ERROR"


@pytest.mark.parametrize(
    ("workflow_id", "expected"),
    [
        ("h3 v2", 'attachment; filename="h3 v2.json"'),
        (
            "首尾帧",
            "attachment; filename=\"___.json\"; "
            "filename*=UTF-8''%E9%A6%96%E5%B0%BE%E5%B8%A7.json",
        ),
    ],
    ids=["带空格（quoted-string 放得下）", "中文（要走 RFC 5987）"],
)
def test_导出的文件名_ASCII_走一段_出界才补RFC5987(
    client: TestClient, workflow_dir: Path, workflow_id: str, expected: str
) -> None:
    """★ **本件自己定的一格**：非 ASCII 文件名按既有代码/标准定形状。

    ## 为什么非定不可：裸拼中文名会让整条导出 **500**

    HTTP 头只能出 **latin-1** 的字节。把中文 id 原样拼进 `Content-Disposition`，
    Starlette 在编码那一步抛 `UnicodeEncodeError`（实测评据：临时路由上裸拼中文名 ⇒
    `500`；同一份体带下面那两段 ⇒ `200`）。而中文名的 id 在**完全合法的**盘面上就会出现
    ——库层只把 id 当文件名（`workflow_library.py` 的 `_require_workflow_id` 只挡
    分隔符 / 盘符 / `.` / `..`），中文名一路放行。

    ## 期望形状（RFC 6266 4.3 节 ＋ RFC 5987）

    | 文件名 | 出网 |
    |---|---|
    | 每个字符都放得进 quoted-string（可打印 ASCII，双引号与反斜杠除外） | `attachment; filename="<文件名>"`（**本节用例钉住的那一格**） |
    | 出界（非 ASCII / 双引号 / 反斜杠 / 控制字符） | `attachment; filename="<ASCII 兜底名>"; filename*=UTF-8''<百分号编码>` |

    上表第二行两段都要给：`filename*` 是标准出口（现代浏览器认它、拿到真名），
    `filename` 那一段给"只认它的消费者"一个能落地的 ASCII 名。本仓同类实现见
    `src/server/routers/asset_center.py` 的 `_content_disposition`（那份与现行实现同形，连"兜底名
    不过滤双引号"的坑一起）；本件是自造口，兜底规则取"每个出界字符换一个 `_`"——
    **不合并连续段**（合并只是好看，而兜底名本来就只是保险）。

    ⚠️ 上面那一行"带空格"的用例钉的是**分界线落在哪**：空格在 quoted-string 里合法 ⇒
    仍走一段（谁把判据写成"只要不是字母数字就补第二段"，这条红）。
    """
    _workflow(workflow_dir, workflow_id)
    response = client.get(_export_url(workflow_id))
    assert response.status_code == 200, response.text
    assert response.headers["content-disposition"] == expected
    assert response.headers["content-type"] == "application/json"


def test_导出口的路径常量就是那个字面量() -> None:
    """契约第一格 = 路径本身（与 `test_两条路径的常量就是这两个字面量` 同一条纪律）。

    Why 单列一条：全部导出请求都打**字面量**（`_export_url` 拼的是 `WORKFLOW_EXPORT_LITERAL`
    的同形串），常量写错时那些用例会红，但"红在哪里"要有一条**说得准**的：就是这一条。
    """
    assert comfyui_workflows.WORKFLOW_EXPORT_PATH == "/api/comfyui/workflows/{workflow_id}/export"
    assert WORKFLOW_EXPORT_LITERAL == "/api/comfyui/workflows/{workflow_id}/export"


# ══════════════════════════════════════════════════════════════════════
# 六、agent-access ／ metadata
# ══════════════════════════════════════════════════════════════════════
#
# 期望值（**不从自己的实现反推**）：
#
# | 格 | 行为 |
# |---|---|
# | 路径 | 前缀 `/api/comfyui` ＋ `PATCH workflows/:workflowId/agent-access`／`PATCH workflows/:workflowId/metadata` |
# | 成功码 **200** | 两条都没有显式状态码 ⇒ 走 PATCH 的默认 **200** |
# | `enabled` 非布尔 ⇒ 400 `enabled must be a boolean` | 控制器按原样文案判 |
# | 工作流不在 ⇒ 400 `workflow does not exist` | 服务层 `setAgentEnabled`（★ 是 **400 不是 404**） |
# | 回体 `{workflow_id, agent_enabled}`（键序） | 服务层 `return { workflow_id, agent_enabled }` |
# | `displayName` 空／非串／超 80 ⇒ 400 `displayName must be a non-empty string up to 80 characters` | `requireWorkflowMetadata`（原样文案） |
# | `shortDesc` 非串／超 300 ⇒ 400 `shortDesc must be a string up to 300 characters` | 同函数（原样文案） |
# | 改名后**清单与详情都跟着变** | `displayMetadataOverride` 展开在摘要**之后** ⇒ `title: metadata.displayName` |
# | 名单文件**不在** ⇒ 全部 `agent_enabled: true` | 读侧 `readAgentDisabledWorkflowIds` 的 ENOENT 那一格（`return new Set()`） |
# | 名单文件**坏** ⇒ 全部 `agent_enabled: false` | 读侧兜底 `return null;` ＋ 组装侧 `disabledWorkflowIds !== null && …` |

# 两条**请求用**后缀（前缀与详情共用 `DETAIL_URL_PREFIX`）——字面量，不从被测模块 import。
AGENT_ACCESS_URL_SUFFIX = "/agent-access"
METADATA_URL_SUFFIX = "/metadata"
# 契约里的路径模板（含路径参数名）。
AGENT_ACCESS_LITERAL = "/api/comfyui/workflows/{workflow_id}/agent-access"
WORKFLOW_METADATA_LITERAL = "/api/comfyui/workflows/{workflow_id}/metadata"

# 名单文件与显示覆盖文件的**文件名**——字面量。
AGENT_ACCESS_FILE_NAME = "agent-workflow-access.json"
WORKFLOW_METADATA_FILE_NAME = "workflow-metadata.json"


@pytest.fixture(autouse=True)
def hub_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """插件数据目录指向 `tmp_path`——**本文件全部用例自动生效**（含前面的清单/详情与导出口那几条）。

    ★ Why autouse 而不是只给新用例用：名单与覆盖文件落地之后，**清单/详情两条也会去读它们**
    （名单与覆盖文件会在清单/详情里被读）。不隔开的话它们读的是**本机上真实的**
    `~/.stardust/plugin-data/comfyui/`——同一份代码在别人机器上会给出另一种结果，
    而不隔开还不报错，只是读数悄悄变。三段兜底里"测试隔离"那一格。

    走 `STARDUST_PLUGIN_DATA_DIR` 而不是给路由塞参数：那是 `pluginDataDir` 自己的
    env 旋钮，被测路由每次请求现算路径。
    """
    root = tmp_path / "plugin-data"
    monkeypatch.setenv("STARDUST_PLUGIN_DATA_DIR", str(root))
    return root / "comfyui"


def _agent_access_url(workflow_id: str) -> str:
    return DETAIL_URL_PREFIX + workflow_id + AGENT_ACCESS_URL_SUFFIX


def _metadata_url(workflow_id: str) -> str:
    return DETAIL_URL_PREFIX + workflow_id + METADATA_URL_SUFFIX


def test_agent_access_关掉再打开_名单文件与清单都跟着变(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """★ 本件的核心一格：**写口与读侧串起来**（服务层 `setAgentEnabled`）。

    关掉 ⇒ ①回体 `{workflow_id, agent_enabled:false}`；②盘上名单文件写着这一条；
    ③**清单里那一条的 `agent_enabled` 变成 `false`**（读侧真读了名单，不是恒 true 的常量）。
    再打开 ⇒ 三格逐一同向翻回。

    最后那一问是本条的**牙**：谁把读侧写回常量 true，第 ③ 步当场红。
    """
    _workflow(workflow_dir, "w")
    response = client.patch(_agent_access_url("w"), json={"enabled": False})
    assert response.status_code == 200, response.text
    assert response.json() == {"workflow_id": "w", "agent_enabled": False}
    stored = json.loads((hub_data_dir / AGENT_ACCESS_FILE_NAME).read_text(encoding="utf-8"))
    assert stored == {"disabled_workflow_ids": ["w"]}
    assert _rows(client.get(WORKFLOWS_URL))[0]["agent_enabled"] is False

    response = client.patch(_agent_access_url("w"), json={"enabled": True})
    assert response.status_code == 200, response.text
    assert response.json() == {"workflow_id": "w", "agent_enabled": True}
    stored = json.loads((hub_data_dir / AGENT_ACCESS_FILE_NAME).read_text(encoding="utf-8"))
    assert stored == {"disabled_workflow_ids": []}
    assert _rows(client.get(WORKFLOWS_URL))[0]["agent_enabled"] is True


def test_agent_access_关掉之后_agent_only_真的把它滤掉(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """★ 这条才是 `agent_only` 那一支第一次**可观察**：名单真落地之后，字符完全一致的 `"true"` 会滤。

    早期 `agent_enabled` 恒 true ⇒ 过滤无观察面（那一族用例的 docstring 自己写着
    "分不出实现了过滤与删掉了过滤"）。本件把名单接上，这一格才有牙。
    """
    _workflow(workflow_dir, "a")
    _workflow(workflow_dir, "b")
    assert client.patch(_agent_access_url("b"), json={"enabled": False}).status_code == 200
    assert [
        row["id"] for row in _rows(client.get(WORKFLOWS_URL, params={"agent_only": "true"}))
    ] == ["a"]
    assert [row["id"] for row in _rows(client.get(WORKFLOWS_URL))] == ["a", "b"]


def test_agent_access_名单文件坏了_全部当成没开(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """★ 第二格：名单文件**读不成**（坏 JSON）⇒ 读侧 `return null`，
    组装侧 `disabledWorkflowIds !== null && …` 遂**全部 `agent_enabled:false`**。

    ★ 与"文件不在"**不是同一格**：不在 ⇒ 空 Set ⇒ 全 true。
    两份都钉，是因为"坏文件"与"没文件"在只钉一格的实现里长得一模一样。
    """
    _workflow(workflow_dir, "w")
    hub_data_dir.mkdir(parents=True, exist_ok=True)
    (hub_data_dir / AGENT_ACCESS_FILE_NAME).write_text("{ 不是 JSON", encoding="utf-8")
    assert _rows(client.get(WORKFLOWS_URL))[0]["agent_enabled"] is False


@pytest.mark.parametrize(
    "payload",
    [{"enabled": "false"}, {"enabled": 1}, {"enabled": None}, {}],
    ids=["串", "数", "null", "缺省"],
)
def test_agent_access_enabled_不是布尔回_400(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path, payload: Any
) -> None:
    """`typeof body?.enabled !== "boolean"`——按**字符完全一致**收串/数/null/缺省。

    期望值＝那句文案（一字不差）。我方体补 `code`（本边界约定，已登记）。
    """
    _workflow(workflow_dir, "w")
    response = client.patch(_agent_access_url("w"), json=payload)
    assert response.status_code == 400, (payload, response.text)
    assert response.json()["message"] == "enabled must be a boolean"


def test_agent_access_工作流不存在回_400_不是_404(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """★ 这一格**故意**不是 404：服务层抛的是 `BadRequestError("workflow does not exist")`
    ，由 上游服务折成 **400**。按这个口径落地，不"顺手改成更合理的 404"。
    """
    _workflow(workflow_dir, "exists")
    response = client.patch(_agent_access_url("nope"), json={"enabled": False})
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "workflow does not exist"


def test_metadata_改名_清单与详情都跟着变(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """服务层 `setMetadata` 回的是**改完那条工作流的详情**（最后一句
    `return this.getWorkflow(workflowId, false)`）⇒ 我方回七个键的那一行。

    ★ 牙在最后两问：覆盖文件真被**读侧**认（`displayMetadataOverride` 展开在摘要之后，
    `displayMetadataOverride` 展开在摘要之后）——谁只写不读，改名在清单上不现形，那两条当场红。
    """
    _workflow(workflow_dir, "w", manifest={"title": "旧名"})
    response = client.patch(
        _metadata_url("w"), json={"displayName": "新名", "shortDesc": "一句话"}
    )
    assert response.status_code == 200, response.text
    row = response.json()
    assert list(row) == ROW_KEYS
    assert row["title"] == "新名"
    assert _rows(client.get(WORKFLOWS_URL))[0]["title"] == "新名"
    assert client.get(DETAIL_URL_PREFIX + "w").json()["title"] == "新名"
    stored = json.loads((hub_data_dir / WORKFLOW_METADATA_FILE_NAME).read_text(encoding="utf-8"))
    assert stored == {"w": {"displayName": "新名", "shortDesc": "一句话"}}


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({}, "displayName must be a non-empty string up to 80 characters"),
        ({"displayName": ""}, "displayName must be a non-empty string up to 80 characters"),
        ({"displayName": "   "}, "displayName must be a non-empty string up to 80 characters"),
        ({"displayName": 7}, "displayName must be a non-empty string up to 80 characters"),
        (
            {"displayName": "x" * 81, "shortDesc": ""},
            "displayName must be a non-empty string up to 80 characters",
        ),
        ({"displayName": "ok"}, "shortDesc must be a string up to 300 characters"),
        (
            {"displayName": "ok", "shortDesc": 5},
            "shortDesc must be a string up to 300 characters",
        ),
        (
            {"displayName": "ok", "shortDesc": "x" * 301},
            "shortDesc must be a string up to 300 characters",
        ),
    ],
    ids=["缺省", "空串", "全空白", "非串", "81 字", "短描述缺省", "短描述非串", "短描述 301 字"],
)
def test_metadata_形状闸逐格(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path, payload: Any, expected: str
) -> None:
    """`requireWorkflowMetadata` 两句话**原样**。

    ★ 80 / 300 都是**上界含**：`> 80` 才拒 ⇒ 80 字要过。所以 81 与 301 各自是**越过去那一格**。
    ★ 全空白与空串**同一格**（判据 `!displayName.trim()`）——用 `trim_text` 不是
    `str.strip()`（两者认的空白不是同一套，见 `workflow_library.py` 那条同一处置）。
    """
    _workflow(workflow_dir, "w")
    response = client.patch(_metadata_url("w"), json=payload)
    assert response.status_code == 400, response.text
    assert response.json()["message"] == expected


def test_metadata_工作流不存在回_404(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """这一格是 `getWorkflow` 抛 ENOENT 被折成 **404 "工作流不存在"**
    ——**与 agent-access 那一格（400）不同**，两条各自按各自的口径落地。

    我方走详情那套判据（"不在库列出的 id 里"）⇒ 与详情同码同文。
    """
    _workflow(workflow_dir, "exists")
    response = client.patch(_metadata_url("nope"), json={"displayName": "新名", "shortDesc": ""})
    assert response.status_code == 404, response.text
    assert response.json() == {"code": "WORKFLOW_NOT_FOUND", "message": "工作流不存在"}


def test_小件两条的路径常量就是这两个字面量() -> None:
    """契约第一格 = 路径本身（与本文件另两条同一条纪律）。"""
    assert comfyui_workflows.AGENT_ACCESS_PATH == AGENT_ACCESS_LITERAL
    assert comfyui_workflows.WORKFLOW_METADATA_PATH == WORKFLOW_METADATA_LITERAL


# ══════════════════════════════════════════════════════════════════════
# 七、DELETE
# ══════════════════════════════════════════════════════════════════════
#
# ★ 它与详情**同一条路径**——`DELETE workflows/:workflowId`
# 与 `GET workflows/:workflowId` 本来就同段。所以请求里
# **路径一个字不加**，靠方法分流。
#
# | 格 | 出处 |
# |---|---|
# | 路径 | 前缀 `/api/comfyui` ＋ `DELETE workflows/:workflowId` |
# | 成功码 **200**（不是 204） | 无 `@HttpCode` ⇒ 上游服务对 DELETE 的默认 200 |
# | 回体 `{workflow_id, deleted: true}` | 键序即书写序 |
# | 不在盘上 ⇒ **400** `workflow does not exist` | unlink 撞 ENOENT |
# | 顺带清显示覆盖／名单 | 删除成功时一并清理 |


def test_删除_文件没了_清单没了_回体是那一句(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """三格一次钉：①盘上本体与货单都没了；②清单不再列它、详情回 404；③回体照那一句。"""
    _workflow(workflow_dir, "w", manifest={"title": "要删的"})
    _workflow(workflow_dir, "keep")
    assert (workflow_dir / "w.manifest.json").is_file()

    response = client.delete(DETAIL_URL_PREFIX + "w")
    assert response.status_code == 200, response.text
    assert response.json() == {"workflow_id": "w", "deleted": True}
    assert not (workflow_dir / "w.json").exists()
    assert not (workflow_dir / "w.manifest.json").exists(), "货单必须一起走（防孤儿货单）"
    assert [row["id"] for row in _rows(client.get(WORKFLOWS_URL))] == ["keep"]
    assert client.get(DETAIL_URL_PREFIX + "w").status_code == 404


def test_删除_带配方sidecar_顺带清_没sidecar的照常删(
    client: TestClient, workflow_dir: Path
) -> None:
    """扩容④给复制出的工作流落了配方 sidecar `<库根>/recipes/<id>.json`（只写不读）。

    只删本体＋货单，sidecar 就成了**没本体的配方孤儿**——不进任何清单、不会被任何
    后续动作带走，在盘上永远留着。与上面孤儿货单同一个理由（多删一个货单）。
    两格一次钉：①带 sidecar 的 ⇒ 两件＋sidecar 全走；②没 sidecar 的（大多数工作流，
    只有扩容④落过配方的才有）⇒ 照常删、无则跳过——现状不回归。
    """
    _workflow(workflow_dir, "w", manifest={"title": "带配方的"})
    _workflow(workflow_dir, "plain")
    recipes_dir = workflow_dir / "recipes"
    recipes_dir.mkdir()
    (recipes_dir / "w.json").write_text(
        json.dumps({"schemaVersion": 1, "sourceRunId": "video:t1"}), encoding="utf-8"
    )

    assert client.delete(DETAIL_URL_PREFIX + "w").status_code == 200
    assert not (workflow_dir / "w.json").exists()
    assert not (workflow_dir / "w.manifest.json").exists()
    assert not (recipes_dir / "w.json").exists(), "配方 sidecar 必须一起走（防孤儿配方）"

    assert client.delete(DETAIL_URL_PREFIX + "plain").status_code == 200, (
        "没有 sidecar 的工作流照常删——顺带清必须无则跳过"
    )


def test_删除_顺带把名单与显示覆盖里那一条也清掉(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """删除成功时顺带清两处引用（显示覆盖与名单）。

    ★ 不清的后果是**幽灵**：显示覆盖里留着一条已删工作流的改名字、名单里留着它的禁用位
    ——两者都不会被任何后续动作带走，而同一个 id 将来重新进货时**会继承**这些残留。
    """
    _workflow(workflow_dir, "w")
    _workflow(workflow_dir, "other")
    assert client.patch(_agent_access_url("w"), json={"enabled": False}).status_code == 200
    assert (
        client.patch(
            _metadata_url("w"), json={"displayName": "改过的名", "shortDesc": ""}
        ).status_code
        == 200
    )

    assert client.delete(DETAIL_URL_PREFIX + "w").status_code == 200

    assert json.loads((hub_data_dir / AGENT_ACCESS_FILE_NAME).read_text(encoding="utf-8")) == {
        "disabled_workflow_ids": []
    }
    assert json.loads(
        (hub_data_dir / WORKFLOW_METADATA_FILE_NAME).read_text(encoding="utf-8")
    ) == {}
    # `other` 的两格不受连累（删的是**那一条**，不是整表）。
    assert _rows(client.get(WORKFLOWS_URL))[0]["agent_enabled"] is True


def test_删除_不存在的_id_回_400_与_agent_access_同一句(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """unlink 撞 ENOENT ⇒ `BadRequestError("workflow does not exist")`
    ⇒ **400**。★ 与 agent-access 那一格同码同文，与 metadata 的 404 **不同**——三格各自按各自口径落地。"""
    _workflow(workflow_dir, "exists")
    response = client.delete(DETAIL_URL_PREFIX + "nope")
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "workflow does not exist"


def test_删除_带盘符的非法_id_回_400_且不碰盘(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """`C:` 不是合法 id（库层 `PATH_SEPARATOR_CHARS` 含 `:`）⇒ 不在清单里 ⇒ 400。

    ★ 走 `%3A` 是为了让这一格**真的进到处理函数**（解码后 `C:`）而不是被路由层先截掉。
    盘上特意放一条 `C.json`：证明这一格的 400 不是"文件不在"，而是"`C:` 不是合法 id"。
    """
    _workflow(workflow_dir, "C")
    response = client.delete(DETAIL_URL_PREFIX + "C%3A")
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "workflow does not exist"
    assert (workflow_dir / "C.json").exists(), "非法 id 一个字节都不该碰盘"


# ══════════════════════════════════════════════════════════════════════
# 八、import
# ══════════════════════════════════════════════════════════════════════
#
# | 格 | 行为 |
# |---|---|
# | 路径 | 前缀 `/api/comfyui` ＋ `POST workflows/import` |
# | 成功码 **200** | 显式 200（压掉 POST 的默认 201） |
# | 字段名 `file` | multipart 的 `file` 字段 |
# | 回体 `{workflow: {...}}` | 单键信封 |
# | `缺少文件` | 缺文件；`workflow file exceeds <N> bytes` 超限 |
# | `workflow filename must be a safe .json filename` | 文件名闸 |
# | 重名退避 `<词干>-1.json` | 重名自动退避 |
#
# ★★ **本类最醒目的取舍**：本件**只收提交格式**（界面格式硬要 `nodes`/`links`），
# 我方**只收提交格式**（"转换在备货环节"的既定口径，本件不翻账）。下面那条
# `test_导入_界面格式被拒` 就是这一条的**门**——它是本件最醒目的一格。

IMPORT_URL = "/api/comfyui/workflows/import"
IMPORT_LITERAL = "/api/comfyui/workflows/import"
IMPORT_SUCCESS_STATUS = 200
MAX_WORKFLOW_BYTES = 5 * 1024 * 1024


def _upload(name: str, content: bytes) -> dict[str, Any]:
    """multipart 的 `files=` 参数（字段名 `file`）。"""
    return {"file": (name, content, "application/json")}


def test_导入_提交格式_落盘_回信封_清单里也出现(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """四格一次钉：①**200**（不是 201）；②回体是 `{workflow: 七个键那一行}`；
    ③**盘上那份字节原样**（不是重新序列化）；④清单里立刻看得到它。"""
    raw = b'{\n  "3": {"class_type": "KSampler", "inputs": {"steps": 20}}\n}\n'
    response = client.post(IMPORT_URL, files=_upload("h3_t2v.json", raw))
    assert response.status_code == IMPORT_SUCCESS_STATUS, response.text
    body = response.json()
    assert set(body) == {"workflow"}
    assert list(body["workflow"]) == ROW_KEYS
    assert body["workflow"]["id"] == "h3_t2v"
    assert body["workflow"]["title"] == "h3_t2v"  # 没货单 ⇒ 退回 id
    assert body["workflow"]["node_types"] == ["KSampler"]
    assert (workflow_dir / "h3_t2v.json").read_bytes() == raw, "字节要原样（缩进与行尾都留着）"
    assert [row["id"] for row in _rows(client.get(WORKFLOWS_URL))] == ["h3_t2v"]


def test_导入_界面格式被拒_这是最醒目的那条偏离(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """★★ **本件收提交格式／拒界面格式**（本文件第八节头那一条，与派生字段同组）。

    界面格式硬要顶层 `nodes` 与 `links` 两个数组——**它不是本件的入库格式**，
    ——**它只收界面格式**，而"导出/保存"给出来的正是那个。我方库**反过来**专门拦它
    （`UI_FORMAT_MARKER_KEYS`，"界面格式必须拦"：POST 上去云端直接 500）。

    ⇒ 客户手动挡改完回流**必须走 ComfyUI 的「导出(API)」**。这条取舍**是口径**（"转换在备货环节"），
    不是漏做；期望值就是我方那句自写的文案（对方那句点名的正是
    我方拒收的格式，**不能用**）。
    """
    ui_format = json.dumps(
        {"nodes": [{"id": 3, "type": "KSampler"}], "links": [], "version": 0.4}
    ).encode("utf-8")
    response = client.post(IMPORT_URL, files=_upload("ui.json", ui_format))
    assert response.status_code == 400, response.text
    assert "submission-format" in response.json()["message"]
    assert not (workflow_dir / "ui.json").exists(), "被拒的件一个字节都不该落盘"


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("notjson.json", b"{ this is not json"),
        ("empty.json", b""),
        ("scalar.json", b"7"),
    ],
    ids=["坏 JSON", "0 字节", "标量"],
)
def test_导入_解不开或不是对象_回_400_且不落盘(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path, name: str, content: bytes
) -> None:
    """解不开与"格式不对"**同一句话**（`parseWorkflowGraph` 解不开回 null，
    下一跳 `requireComfyUiWorkflowGraph(null)` 抛同一句）。我方同理：解不开与不合格式走同一条出口。
    我方同理：解不开与不合格式走同一条出口。"""
    response = client.post(IMPORT_URL, files=_upload(name, content))
    assert response.status_code == 400, response.text
    assert not (workflow_dir / name).exists()


def test_导入_没带文件_回_400_file_is_required(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """`if (!file) throw …("缺少文件")`（原样文案）。

    ★ 次序：**没文件在最前**——所以"没文件 ＋ 别的毛病"回的是这一句。
    """
    response = client.post(IMPORT_URL, files={})
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "缺少文件"


def test_导入_超_5MB_回_400_带那个数(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """`workflow file exceeds ${MAX_WORKFLOW_BYTES} bytes`（原样文案，
    数就写在句子里——`MAX_WORKFLOW_BYTES = 5 * 1024 * 1024`）。

    ★ 闸在**文件名与格式之前**，所以这一格的件**不需要**是合法工作流。
    """
    blob = b'{"1": {"class_type": "Big", "inputs": {"blob": "' + b"x" * MAX_WORKFLOW_BYTES + b'"}}}'
    assert len(blob) > MAX_WORKFLOW_BYTES
    response = client.post(IMPORT_URL, files=_upload("big.json", blob))
    assert response.status_code == 400, response.text
    assert response.json()["message"] == f"workflow file exceeds {MAX_WORKFLOW_BYTES} bytes"
    assert not (workflow_dir / "big.json").exists()


@pytest.mark.parametrize(
    "name",
    [
        "evil.txt",
        ".hidden.json",
        "C:evil.json",
        "CON.json",
        "lpt1.json",
    ],
    ids=["不是 .json", "以点开头", "带盘符", "CON", "小写 lpt1"],
)
def test_导入_文件名不合规_回_400_那一句(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path, name: str
) -> None:
    """`requireWorkflowFilename`——文案原样。

    ★ 前后两条是**我方多查的**（`:` 在我方是**盘符**），并已登记：
    库层 `PATH_SEPARATOR_CHARS` 会拒 ⇒ 放它进去不是"这一条不好用"，是**整个清单 500**
    （库层不变式"列出来的每条都必须 load 得动"）。文案仍用同一句——客户端该做的都是改名。
    ★ `lpt1.json` 钉的是**大小写不敏感**：比较的是 `stem.toUpperCase()`。
    """
    payload = b'{"1": {"class_type": "KSampler", "inputs": {}}}'
    response = client.post(IMPORT_URL, files=_upload(name, payload))
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "workflow filename must be a safe .json filename"


def test_导入_重名自动退避_不覆盖已有那条(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path
) -> None:
    """`writeUniqueWorkflow`／`uniqueWorkflowFilename`：第 0 次用原名，
    第 n 次是 `<词干>-<n>.json`。

    ★ 牙在最后两问：**已有那条的字节一个都没变**（谁写成"覆盖"这条当场红），
    而新那条的名字**恰好**是 `w-1`。
    """
    original = b'{"1": {"class_type": "Old", "inputs": {}}}'
    incoming = b'{"1": {"class_type": "New", "inputs": {}}}'
    (workflow_dir / "w.json").write_bytes(original)
    response = client.post(IMPORT_URL, files=_upload("w.json", incoming))
    assert response.status_code == 200, response.text
    assert response.json()["workflow"]["id"] == "w-1"
    assert (workflow_dir / "w.json").read_bytes() == original
    assert (workflow_dir / "w-1.json").read_bytes() == incoming
    assert [row["id"] for row in _rows(client.get(WORKFLOWS_URL))] == ["w", "w-1"]


def test_导入_同名候选全占满_回_400_那句_too_many(
    client: TestClient,
    workflow_dir: Path,
    hub_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """库层候选名（原名、`-1` … `-N`）全被占满时，`save` 回 `None` ⇒ 400 那句逐字文案。

    ★ 上界是**库模块全局**（`engines/workflow_library.py` 的
    `MAX_UNIQUE_WORKFLOW_INDEX`，`_claim_unique_workflow_file` 调用时才读），
    压到 2 再占满 `w`/`w-1`/`w-2` 即可走满；不压上界要种上万个文件——
    踩的是同一格行为，代价差四个数量级。

    ★ 路由模块自己也绑了一份同名常量，但那份只被死代码 `_unique_workflow_id`
    引用；活路径是 `WorkflowLibrary.save` → 库层 `_claim_unique_workflow_file`，
    所以 monkeypatch 必须打在**库模块对象**上（打在路由模块上这条不会变）。
    """
    from engines import workflow_library

    monkeypatch.setattr(workflow_library, "MAX_UNIQUE_WORKFLOW_INDEX", 2)
    assert workflow_library.MAX_UNIQUE_WORKFLOW_INDEX == 2, (
        "monkeypatch 没落在库模块对象上——活路径读的是它"
    )
    for name in ("w.json", "w-1.json", "w-2.json"):
        (workflow_dir / name).write_bytes(b'{"1": {"class_type": "Old", "inputs": {}}}')

    response = client.post(
        IMPORT_URL,
        files=_upload("w.json", b'{"1": {"class_type": "New", "inputs": {}}}'),
    )
    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == "INVALID_WORKFLOW_UPLOAD"
    assert body["message"] == "同名工作流文件过多"
    assert not (workflow_dir / "w-3.json").exists(), "走满上界时一个新名字都不该出现"


def test_导入口的路径常量就是那个字面量() -> None:
    """契约第一格 = 路径本身。★ 请求全打**字面量**（本文件那条纪律）。"""
    assert comfyui_workflows.WORKFLOWS_IMPORT_PATH == IMPORT_LITERAL


# ══════════════════════════════════════════════════════════════════════
# 九、preflight——**只做 `workflow_id` 支**
# ══════════════════════════════════════════════════════════════════════
#
# 期望值（**不从自己的实现反推**）：
#
# | 格 | 行为 |
# |---|---|
# | 路径 | 前缀 `/api/comfyui` ＋ `POST workflows/preflight` |
# | 成功码 **200** | 显式 200（压掉 POST 的默认 201） |
# | 回体键与键序 | `ready, workflow_id, workflow_title, [source_node_id], source_sha256, issues, model_dependencies, input_values`（`source_node_id` 是**条件键**，本件那一支不做 ⇒ 恒不出现） |
# | 选择子那两格 | 本件有一道"恰一个选择子"闸（同码同文，见下），理由：我方没有画布绑定层 |
# | `Workflow is not enabled for Agent use` | 服务层（原样文案） |
# | `repair_operations` 五种形状与文案 | 见 `requireEditOperation` 一族 |
# | `input_values` 形状与文案 | 见 `requireRunInputValues` |
# | 三条断言与文案 | `assertRunInputValuesMatchDraftParameters`／`applyPreflightInputValues`／`assertNoModelRunInputValues` |
# | issues 那五格与键序 | `current_value` **只在非空时出现** |
# | `model_dependencies` 恒空 | 已裁定：读**界面格式图**的 `node.properties.models`，我方运行库只有提交格式 |
#
# ★ **本节新增的 import 落在本节之内**（不在文件顶部那个块里加行）：
# 其他测试文件里有几处**机器可核**的引用指到本文件
# （`include_router` 与夹具 docstring），往前面插行会把它们推走，
# 而那个文件不在本件允许清单里。同一条理由在本仓 router 侧也有同类处置（见
# `comfyui_workflows.py` 那一节的节头）。

import asyncio  # noqa: E402
import hashlib  # noqa: E402
from typing import Callable  # noqa: E402

import httpx  # noqa: E402

from engines.comfyui_client import ComfyUIClient  # noqa: E402
from engines.object_info_store import ObjectInfoStore  # noqa: E402
from server.routers import workflow_draft_params  # noqa: E402

PREFLIGHT_URL = "/api/comfyui/workflows/preflight"
# 契约里的路径模板（这条路径**没有**路径参数，所以"请求用"与"契约"同值）。
PREFLIGHT_LITERAL = "/api/comfyui/workflows/preflight"
PREFLIGHT_SUCCESS_STATUS = 200

# ── 绑定四件那三条的路径（**字面量**，同一条纪律）──────────────────
#
# 出处：前缀 `/api/comfyui` ＋ 三条路由
# `GET node-workflows/:sourceNodeId`、
# `POST workflows/:workflowId/clear-deleted-bindings`、
# `POST workflows/:workflowId/open`。
NODE_WORKFLOWS_LITERAL = "/api/comfyui/node-workflows/{source_node_id}"
CLEAR_DELETED_BINDINGS_LITERAL = (
    "/api/comfyui/workflows/{workflow_id}/clear-deleted-bindings"
)
OPEN_LITERAL = "/api/comfyui/workflows/{workflow_id}/open"

WORKSPACE_DIR_ENV_VAR = "COMFYUI_WORKSPACE_DIR"
AGENT_ACCESS_FILE = "agent-workflow-access.json"
DISABLED_IDS_KEY = "disabled_workflow_ids"

# ── 两份语料 ────────────────────────────────────────────────────────────
#
# 假执行机的说明书。★ 两处刻意的形状：
#
# ① `seed` 的 `min` / `max` 写成 **`0.0` / `100.0`**（不是 `0` / `100`）——
#    真执行机的 `/object_info` 是 Python `json.dumps` 出来的，那几格**就是** `0.0`；
#    而 JS 的 `String(0)` 是 `"0"`（不是 `"0.0"`）。这一对是那两句文案的牙。
# ② `LoadImage.image` 的定义是**文件清单**（`[["in.png","other.png"], {...}]`）——
#    执行机把它当"这台机器上有哪些可用素材",
#    值是清单里那一个才不算缺。
PREFLIGHT_OBJECT_INFO: dict[str, Any] = {
    "KSampler": {
        "input": {
            "required": {
                "seed": ["INT", {"default": 0, "min": 0.0, "max": 100.0, "step": 1}],
                "cfg": ["FLOAT", {"default": 8.0, "min": 0.0, "max": 30.0}],
                "sampler_name": [["euler", "dpmpp_2m"], {"default": "euler"}],
                "add_noise": ["BOOLEAN", {"default": True}],
                "positive_prompt": ["STRING", {"default": "", "multiline": True}],
                "ckpt_name": [["model_a.safetensors"], {"default": "model_a.safetensors"}],
                "image": ["IMAGE", {}],
            }
        }
    },
    "LoadImage": {
        "input": {"required": {"image": [["in.png", "other.png"], {"image_upload": True}]}}
    },
    "SaveImage": {
        "output_node": True,
        "input": {
            "required": {
                "images": ["IMAGE", {}],
                "filename_prefix": ["STRING", {"default": "ComfyUI"}],
            }
        },
    },
}

# 一份**提交格式**本体。可执行子图（从 `output_node === true` 那个往回爬）＝
# `{"7","3","4"}`——**每一个节点都在这一支上**，所以下面的断言不会被"节点不在子图上"吃掉。
PREFLIGHT_API: dict[str, Any] = {
    "3": {
        "class_type": "KSampler",
        "inputs": {
            "seed": 1,
            "cfg": 7.5,
            "sampler_name": "euler",
            "add_noise": True,
            "positive_prompt": "hi",
            "ckpt_name": "model_a.safetensors",
            "image": ["4", 0],
        },
    },
    "4": {"class_type": "LoadImage", "inputs": {"image": "in.png"}},
    "7": {"class_type": "SaveImage", "inputs": {"images": ["3", 0], "filename_prefix": "ComfyUI"}},
}

# 回体外层的键与键序（去掉条件键 `source_node_id`）——**字面量**。
PREFLIGHT_ROW_KEYS: list[str] = [
    "ready",
    "workflow_id",
    "workflow_title",
    "source_sha256",
    "issues",
    "model_dependencies",
    "input_values",
]

# issues 每项的键——`current_value` 是条件键，另算。
ISSUE_KEYS: list[str] = ["type", "node_id", "node_type", "parameter", "media_kind"]

# 回体里 `input_values` 每项的前三个键——`media_kind` 是条件键。
RUN_INPUT_KEYS: list[str] = ["node_id", "parameter", "value"]


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """工作区（说明书缓存落点 `<工作区>/.stardust/`）走 env——被测件自己的三级兜底。"""
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv(WORKSPACE_DIR_ENV_VAR, str(root))
    return root


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch, workspace: Path):
    """假执行机 ＋ 把它装进**被测件借的那一处接缝**。回话由用例改 `answer["handler"]`。

    ⚠️ patch 的是 **草稿参数那份工厂**（`workflow_draft_params.build_object_info_store`）——
    被测件就是 `from server.routers.workflow_draft_params import build_object_info_store`
    拿它的（函数内 import ⇒ 每次调用现取属性）⇒ 这一 patch 生效。
    ★ 这也顺带是"**说明书那一格只有一份取源**"的证据：谁绕过那个工厂自己 new 一个
    `ObjectInfoStore`，本夹具就当不了它的假执行机，那几条 `requests` 断言会立刻红。
    """
    requests: list[httpx.Request] = []
    answer: dict[str, Callable[[httpx.Request], httpx.Response]] = {
        "handler": lambda request: httpx.Response(200, json=PREFLIGHT_OBJECT_INFO),
    }
    opened: list[httpx.AsyncClient] = []

    def _factory() -> ObjectInfoStore:
        def _recording(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return answer["handler"](request)

        http = httpx.AsyncClient(transport=httpx.MockTransport(_recording))
        opened.append(http)
        return ObjectInfoStore(client=ComfyUIClient(http=http))

    monkeypatch.setattr(workflow_draft_params, "build_object_info_store", _factory)
    yield answer, requests
    for http in opened:
        asyncio.run(http.aclose())


def _preflight(client: TestClient, body: Any = None) -> dict[str, Any]:
    """发一发、断 200、把体交出来（省掉每条用例三行同样的断言）。"""
    response = client.post(PREFLIGHT_URL, json={"workflow_id": "w"} if body is None else body)
    assert response.status_code == PREFLIGHT_SUCCESS_STATUS, response.text
    return response.json()


def _rejected(client: TestClient, body: Any) -> Any:
    """发一发、断"不是 200"，交回响应（失败面那几条共用）。"""
    response = client.post(PREFLIGHT_URL, json=body)
    assert response.status_code != 200, response.text
    return response


def _disable_agent(hub_data_dir: Path, workflow_id: str) -> None:
    """按**生产路径的形状**写名单文件（`<pluginDataDir>/comfyui/agent-workflow-access.json`）。"""
    hub_data_dir.mkdir(parents=True, exist_ok=True)
    (hub_data_dir / AGENT_ACCESS_FILE).write_text(
        json.dumps({DISABLED_IDS_KEY: [workflow_id]}), encoding="utf-8"
    )


# ── 一、路径与成功面 ────────────────────────────────────────────────────


def test_preflight_路径常量就是那个字面量() -> None:
    """契约第一格 = 路径本身。★ 请求全打**字面量**（本文件那条纪律）。"""
    assert comfyui_workflows.WORKFLOWS_PREFLIGHT_PATH == PREFLIGHT_LITERAL
    assert PREFLIGHT_URL == "/api/comfyui/workflows/preflight"


def test_preflight_成功_200_外层键与键序(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """一次全绿的预检：**200** ＋ 恰好那七个键（顺序即书写序）。

    `ready: true` ＋ `issues: []` 是"这台机器上的素材齐了"那句话；
    `model_dependencies` 恒空是本件已裁定的取舍（已登记）——
    **它出现在体里**（不是"没这个键"），空得看得见。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    body = _preflight(client)
    assert list(body) == PREFLIGHT_ROW_KEYS, body
    assert body["ready"] is True
    assert body["workflow_id"] == "w"
    assert body["issues"] == []
    assert body["model_dependencies"] == []
    assert "source_node_id" not in body, "那一支本轮不做 ⇒ 条件键恒不出现"


def test_preflight_source_sha256_是提交格式本体的_sha256(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`sourceSha256 ?? sha256Json(detail.graph ?? {})` 那一档的**我方对象**。

    本体算的是界面格式图；我方运行库只有提交格式 ⇒ 同一条算法、**换成提交格式本体**
    （这一格已立过）。期望值在**用例里现算**（`JSON.stringify` ＝紧凑分隔），
    不从被测件取。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    expected = hashlib.sha256(
        json.dumps(PREFLIGHT_API, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    assert _preflight(client)["source_sha256"] == expected


def test_preflight_货单_title_当显示名_改名的取覆盖(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path, machine
) -> None:
    """`workflow_title` 取自 `getWorkflow`，而那一支末尾展开 `displayMetadataOverride`
    （`getWorkflow` 末尾展开 `displayMetadataOverride`）⇒ **改过名的取覆盖值**（与详情那条同一条判据）。"""
    _workflow(workflow_dir, "w", api=PREFLIGHT_API, manifest={"title": "货单名"})
    assert _preflight(client)["workflow_title"] == "货单名"

    hub_data_dir.mkdir(parents=True, exist_ok=True)
    (hub_data_dir / WORKFLOW_METADATA_FILE_NAME).write_text(
        json.dumps({"w": {"displayName": "改过的名", "shortDesc": ""}}), encoding="utf-8"
    )
    assert _preflight(client)["workflow_title"] == "改过的名"


def test_preflight_回体的_input_values_逐项与条件键(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`collectRunInputValues`：逐节点、逐输入，**三处不出现**。

    - `3.ckpt_name` —— 模型那几族参数（`isProtectedModelParameter`）跳过；
    - `3.image` / `7.images` —— 是**连线数组**，不是标量，跳过；
    - `4.image` —— 是媒体输入 ⇒ **多带一格 `media_kind`**。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    items = _preflight(client)["input_values"]
    collected = {(item["node_id"], item["parameter"]) for item in items}
    assert ("3", "ckpt_name") not in collected
    assert ("3", "image") not in collected
    assert ("7", "images") not in collected
    assert [item for item in items if item["node_id"] == "4"] == [
        {"node_id": "4", "parameter": "image", "value": "in.png", "media_kind": "image"}
    ]
    for item in items:
        assert list(item)[:3] == RUN_INPUT_KEYS, item


# ── 二、选择子那两格（本件的取舍，与草稿参数那套同码同文）────────────────────


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"workflow_id": "w", "source_node_id": "n"},
        {"workflow_id": 5},
        {"workflow_id": " "},
        {"workflow_id": "﻿"},
    ],
    ids=["两个都没给", "两个都给了", "不是字符串", "全空白", "只给 BOM"],
)
def test_preflight_不是恰一个就_400_与_A2_同码同文(
    client: TestClient, workflow_dir: Path, machine, body: Any
) -> None:
    """本件的取舍：控制器**没有**这道闸，两个键的命运交给
    画布解析；我方没有那条绑定层 ⇒ 照草稿参数那套判据，**同码同文**。

    ★ `"\\ufeff"` 那一格是**真 id 还是"没给"**的分水岭：JS 的 `trim` 认得 U+FEFF、
    Python 的 `strip` 不认 ⇒ 照 `str.strip()` 写，它会变成一个真 id 去查盘（回 404）。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    response = _rejected(client, body)
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_WORKFLOW_SELECTOR",
        "message": "Provide exactly one of workflow_id or source_node_id",
    }


# ── source_node_id 那一支 ─────────────────────────────────────


def _bound_node(node_id: str, workflow_id: str, **extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"pluginId": "comfyui", "currentWorkflowId": workflow_id}
    data.update(extra)
    return {
        "id": node_id,
        "type": "file",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "size": {"width": 820, "height": 480},
        "data": data,
    }


def _attach_canvas(client: TestClient, tmp_path: Path, nodes: list[dict[str, Any]]) -> None:
    """给这条用例那个**裸 app** 挂一个真 `Canvas`——这一支要读画布。

    Why 单列一个助手而不是改 `client` 夹具：那个夹具刻意**不挂画布**（模块头那条：
    这两条只读工作流库）。画布是这一支**新引入**的依赖，所以只给用它的用例挂，
    别的用例照旧证明"清单/详情不碰画布"。
    """
    from canvas.service import Canvas  # 本节专用，别进文件顶部
    from canvas.vault_store import VaultStore

    VaultStore.open(tmp_path).close()
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    client.app.state.canvas_service = Canvas(canvas_path)


# 回体键与键序——**走 source_node_id 那一支**时那一格在
# `workflow_title` 之后（两个 spread 的次序）。
SOURCE_PREFLIGHT_ROW_KEYS: list[str] = [
    "ready",
    "workflow_id",
    "workflow_title",
    "source_node_id",
    "source_sha256",
    "issues",
    "model_dependencies",
    "input_values",
]


def test_preflight_source_node_id_支_回体多那一格(
    client: TestClient, workflow_dir: Path, machine, tmp_path: Path
) -> None:
    """读三格闸解析出绑定工作流，`workflow_id` 换成**节点绑的那一个**。

    解析：`resolveRuntimeWorkflow` 解出 `{workflowId, sourceNodeId}`
    → 其余骨架一模一样 → 回体里多出条件键 `source_node_id`（就在 `workflow_title` 之后）。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    _attach_canvas(client, tmp_path, [_bound_node("n1", "w")])

    response = client.post(PREFLIGHT_URL, json={"source_node_id": "n1"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body) == SOURCE_PREFLIGHT_ROW_KEYS, body
    assert body["workflow_id"] == "w"
    assert body["source_node_id"] == "n1"
    assert body["source_sha256"] == hashlib.sha256(
        json.dumps(PREFLIGHT_API, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def test_preflight_source_node_id_支_跳过_agent_门(
    client: TestClient, workflow_dir: Path, machine, tmp_path: Path, hub_data_dir: Path
) -> None:
    """`if (!sourceNodeId && !await this.isAgentEnabled(workflowId))`。

    ★ 两格**互为对照**（同一个"关掉的工作流"、只差选择子）：走 `workflow_id` ⇒ 400
    那句 `Workflow is not enabled for Agent use`；走 `source_node_id` ⇒ **200**
    ——节点上的绑定等于"人已经把它摆上画布了"，不再问名单。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    _attach_canvas(client, tmp_path, [_bound_node("n1", "w")])
    _disable_agent(hub_data_dir, "w")

    rejected = client.post(PREFLIGHT_URL, json={"workflow_id": "w"})
    assert rejected.status_code == 400, rejected.text
    assert rejected.json()["message"] == "Workflow is not enabled for Agent use"

    accepted = client.post(PREFLIGHT_URL, json={"source_node_id": "n1"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["source_node_id"] == "n1"


def test_preflight_source_node_id_支_节点没绑_回_400_那一句(
    client: TestClient, workflow_dir: Path, machine, tmp_path: Path
) -> None:
    """三格闸不过 ⇒ 400 **原样文案**（与绑定查询同一句、同一个闸）。

    ★ 种子要挑一个**真不过闸**的：绑到别的工作流（`"other"`）那一格**过闸**
    ——闸只问"有没有非空 id"，它是不是在库里是下一步（404）的事。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    _attach_canvas(
        client, tmp_path, [{"id": "n1", "type": "file", "positions": {}, "data": {}}]
    )

    response = _rejected(client, {"source_node_id": "n1"})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_WORKFLOW_PREFLIGHT",
        "message": (
            "The selected canvas node is not bound to a local ComfyUI workflow"
        ),
    }


def test_preflight_source_node_id_支_两个都给_仍是那把恰一个闸(
    client: TestClient, workflow_dir: Path, machine, tmp_path: Path
) -> None:
    """已登记的取舍①（本件保留）：两个选择子都给 ⇒ 先落在「恰一个」那把闸上。

    另一处实现会在 `resolveRuntimeWorkflow` 里比"绑的和给的对不对得上"（
    那句 `The requested workflow does not match the selected canvas node binding`）
    ——我方**保留**这道闸，所以回的是另一句（口径已逐条登记）。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    _attach_canvas(client, tmp_path, [_bound_node("n1", "w")])

    response = _rejected(client, {"workflow_id": "w", "source_node_id": "n1"})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_WORKFLOW_SELECTOR",
        "message": "Provide exactly one of workflow_id or source_node_id",
    }


def test_preflight_空白的_source_node_id_当没给(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`typeof … === "string" ? …trim() : ""`：**空串 / 全空白都算"没给"**。

    ★ 与上一条**互为对照**：同一个键、只差一个字符，一边走"不支持"那条 400、
    一边照常 200。谁把 `source_node_id` 判成"给了"（比如用 `in body` 而不是 trim 之后
    的真值），这一条当场红——而红的方向是对的：`{"source_node_id": ""}` 在另一处实现那里
    同样落进"没有选择性"那一支。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    body = _preflight(client, {"workflow_id": "w", "source_node_id": " "})
    assert list(body) == PREFLIGHT_ROW_KEYS
    assert "source_node_id" not in body


# ── 三、失败面：404 / 500 / 503 ＋ agent 门 ─────────────────────────────


def test_preflight_工作流不在是_404_与_A1_同码同文(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """★ 与详情／草稿参数那套 **同码同文**（同一件事在另一处是 500 裸 `Error`）。

    ★ 次序也钉住：**先查工作流、再取说明书**——这一格一个请求都不该发
    （`requests == []` 就是那条次序的读数）。
    """
    _answer, requests = machine
    response = _rejected(client, {"workflow_id": "nope"})
    assert response.status_code == 404, response.text
    assert response.json() == {"code": "WORKFLOW_NOT_FOUND", "message": "工作流不存在"}
    assert requests == [], requests


def test_preflight_库层坏了是_500_INTERNAL_ERROR(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    (workflow_dir / "w.json").write_text("{ 坏 JSON", encoding="utf-8")
    response = _rejected(client, {"workflow_id": "w"})
    assert response.status_code == 500, response.text
    assert response.json()["code"] == "INTERNAL_ERROR"


def test_preflight_无缓存又拉不到是_503(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """无缓存且拉不到 ⇒ **明确失败**（与草稿参数那套同一条）。"""
    answer, requests = machine
    answer["handler"] = lambda request: httpx.Response(503, json={"error": "down"})
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    response = _rejected(client, {"workflow_id": "w"})
    assert response.status_code == 503, response.text
    assert response.json()["code"] == "OBJECT_INFO_UNAVAILABLE"
    assert len(requests) == 1, requests


def test_preflight_agent_关掉之后回_400_那一句(
    client: TestClient, workflow_dir: Path, hub_data_dir: Path, machine
) -> None:
    """那句 `Workflow is not enabled for Agent use`（原样文案）。

    ★ 它是 `workflow_id` 支**专属**的（`if (!sourceNodeId && !isAgentEnabled(...))`）——
    本件做的正是这一支，所以这道门**真有牙**：谁把 agent-access 建的那份名单文件接丢了，
    这条当场红。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    _disable_agent(hub_data_dir, "w")
    response = _rejected(client, {"workflow_id": "w"})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_WORKFLOW_PREFLIGHT",
        "message": "Workflow is not enabled for Agent use",
    }


# ── 四、`repair_operations` 的形状闸（`requireEditOperation` 那一族）──


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ([], "operations must contain from 1 to 100 edits"),
        ("x", "operations must contain from 1 to 100 edits"),
        ([5], "operations[0] must be an object"),
        ([None], "operations[0] must be an object"),
        ([[]], "operations[0] must be an object"),
        ([{"type": "nope"}], "Unsupported workflow edit operation: nope"),
        ([{}], "Unsupported workflow edit operation: undefined"),
        ([{"type": [1]}], "Unsupported workflow edit operation: 1"),
        (
            [{"type": "set_node_parameter", "node_id": "3", "parameter": "seed"}],
            "operations[0].value must be a scalar value",
        ),
        (
            [{"type": "set_node_parameter", "node_ref": "r", "node_id": "3",
              "parameter": "seed", "value": 1}],
            "operations[0] requires exactly one of node_id or node_ref",
        ),
        (
            [{"type": "set_node_parameter", "parameter": "seed", "value": 1}],
            "operations[0] requires exactly one of node_id or node_ref",
        ),
        (
            [{"type": "set_node_parameter", "node_id": "3", "parameter": "seed",
              "value": [1]}],
            "operations[0].value must be a scalar value",
        ),
        (
            [{"type": "set_node_parameter", "node_id": "3", "parameter": "s" * 201,
              "value": 1}],
            "operations[0].parameter is invalid",
        ),
        (
            [{"type": "set_node_parameter", "node_id": "3", "parameter": "seed",
              "value": "x" * 20001}],
            "operations[0].value is too long",
        ),
        ([{"type": "remove_node", "node_id": ""}], "operations[0].node_id is invalid"),
        (
            [{"type": "disconnect", "node_id": "3", "input": -1}],
            "operations[0].input is invalid",
        ),
        (
            [{"type": "connect", "from_node_id": "3", "from_output": 0,
              "to_node_ref": "b", "to_input": -2}],
            "operations[0].to_input is invalid",
        ),
        (
            [{"type": "add_node", "ref": "r", "node_type": "T", "position": [0]}],
            "operations[0].position is invalid",
        ),
        (
            [{"type": "add_node", "ref": "r", "node_type": "T", "parameters": []}],
            "operations[0].parameters is invalid",
        ),
        (
            [{"type": "add_node", "ref": "r", "node_type": "T", "parameters": {" ": 1}}],
            "operations[0].parameters key is invalid",
        ),
    ],
    ids=[
        "空数组", "不是数组", "成员不是对象", "成员是 null", "成员是数组",
        "未知操作类型", "缺 type", "type 是数组",
        "value 缺键", "node_id 与 node_ref 都给了", "两个都没给",
        "value 是数组", "parameter 超 200", "value 超 20000",
        "remove_node 的空 id", "disconnect 的负槽号", "connect 的负槽号",
        "position 长度不对", "parameters 不是对象", "parameters 的键全空白",
    ],
)
def test_preflight_repair_operations_形状闸逐格(
    client: TestClient, workflow_dir: Path, machine, value: Any, expected: str
) -> None:
    """★ `operations[${index}].…` 那一族**原样文案**。

    ★ **次序承重**（那一族最容易写错的一格）：`requireRepairOperations` **先**逐条过
    完整形状闸、**再**判"只支持 set_node_parameter"。所以 `[{"type":"add_node"}]`
    （缺 `ref`）回的是 `operations[0].ref is invalid`——下面单拎一条钉它。
    ★ `[{}]` 回 `Unsupported workflow edit operation: undefined`：`String(undefined)`
    的字面写法就是 `"undefined"`（不是空串、不是 `"null"`）。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    response = _rejected(client, {"workflow_id": "w", "repair_operations": value})
    assert response.status_code == 400, response.text
    assert response.json() == {"code": "INVALID_WORKFLOW_PREFLIGHT", "message": expected}


def test_preflight_repair_的超界数回那句_must_be_finite(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`Number.isFinite` 那一格，用**原始字节**送（`1e400` 走不了 `json=`）。

    ★ 为什么必须写原始体：`httpx` 的 `json=` 用**严格 JSON**（`inf` 直接抛
    `Out of range float values are not JSON compliant`），所以这一格只能在**线上字节**
    里造。而它正是那条判据的两个来源：
    ① `1e400` 这种**字面量**——前端 `JSON.parse` 读成 `Infinity`，我方 `json.loads`
       也读成 `inf` ⇒ `Number.isFinite` 假 ⇒ 抛；
    ② 400 位**整数**——前端读成 `Infinity`（双精度溢出），我方 `json.loads` 给的是
       **任意精度 `int`**，而 `math.isfinite(10**400)` 会抛 `OverflowError`
       ——不收住它，这一格就从"回那句 400"变成框架兜底的笼统 500。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    for literal in ("1e400", "1" + "0" * 400):
        raw = (
            '{"workflow_id": "w", "repair_operations": [{"type": "set_node_parameter",'
            ' "node_id": "3", "parameter": "seed", "value": ' + literal + "}]}"
        )
        response = client.post(
            PREFLIGHT_URL, content=raw.encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 400, (literal, response.text)
        assert response.json()["message"] == "operations[0].value must be finite", literal


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (
            {"type": "set_node_parameter", "node_id": "3", "parameter": "seed", "value": 1},
            {"type": "set_node_parameter", "node_id": "3", "parameter": "seed", "value": 1},
        ),
        (
            {"type": "set_node_parameter", "node_ref": "r", "parameter": "seed", "value": None},
            {"type": "set_node_parameter", "node_ref": "r", "parameter": "seed", "value": None},
        ),
        (
            {"type": "remove_node", "node_id": "3"},
            {"type": "remove_node", "node_id": "3"},
        ),
        (
            {"type": "disconnect", "node_id": "3", "input": 0},
            {"type": "disconnect", "node_id": "3", "input": 0},
        ),
        (
            {"type": "connect", "from_node_id": "3", "from_output": 0,
             "to_node_ref": "b", "to_input": "1"},
            {"type": "connect", "from_node_id": "3", "from_output": 0,
             "to_node_ref": "b", "to_input": "1"},
        ),
        (
            {"type": "add_node", "ref": " r ", "node_type": "T"},
            {"type": "add_node", "ref": "r", "node_type": "T"},
        ),
        (
            {"type": "add_node", "ref": "r", "node_type": "T", "title": " 标题 "},
            {"type": "add_node", "ref": "r", "node_type": "T", "title": "标题"},
        ),
        (
            {"type": "add_node", "ref": "r", "node_type": "T", "position": [1, 2.5]},
            {"type": "add_node", "ref": "r", "node_type": "T", "position": [1, 2.5]},
        ),
        (
            {"type": "add_node", "ref": "r", "node_type": "T", "parameters": {}},
            {"type": "add_node", "ref": "r", "node_type": "T", "parameters": {}},
        ),
    ],
    ids=[
        "set_node_parameter 按 node_id", "set_node_parameter 按 node_ref 且值为 null",
        "remove_node", "disconnect", "connect",
        "add_node 去空白", "add_node 带 title", "add_node 带 position",
        "add_node 的空 parameters 要留住",
    ],
)
def test_preflight_五种操作归一后的键与键序(value: Any, expected: Any) -> None:
    """★ `requireEditOperation` 的那 120 行**直接调函数**钉：归一后**键与键序**逐格。

    Why 走函数级而不是路由级：这一族在 preflight 上**只有 `set_node_parameter` 活得下来**
    （`requireRepairOperations` 把另外四档全拒了）——所以"另外四档归一得对不对"
    在路由那一层**观察不到**。但它们是真代码（编辑口要用），
    归一规则要对照准。

    三处最容易抄错的：
    - **三格可选键"没给"就真的不出现**。本仓 `is_truthy` 对 `UNDEFINED` 这个哨兵
      对象回**真**（`Boolean(undefined)` 在 JS 里是**假**）⇒ 只写 `is_truthy(x)` 会把
      `title` / `parameters` 原样带进去。这两格有用例钉（"add_node 去空白"那一格）。
    - **空的 `parameters: {}` 要留住**：JS 里 `{}` 是**真**值。
    - **`value: null` 收、`value` 缺键抛**：`null` 在标量那一档里。
    """
    assert comfyui_workflows._require_edit_operation(value, 0) == expected


def test_preflight_修形状错先于不支持类型错_次序承重(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`[{"type":"add_node"}]` ⇒ **形状错**（`ref is invalid`），不是"只支持 set_node_parameter"。

    把两句话换个个儿实现，只有这条会红。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    response = _rejected(
        client, {"workflow_id": "w", "repair_operations": [{"type": "add_node"}]}
    )
    assert response.json()["message"] == "operations[0].ref is invalid", response.text


@pytest.mark.parametrize(
    "value",
    [
        [{"type": "connect", "from_node_id": "3", "from_output": 0,
          "to_node_id": "4", "to_input": 0}],
        [{"type": "remove_node", "node_id": "3"}],
        [{"type": "disconnect", "node_id": "3", "input": 0}],
        [
            {"type": "add_node", "ref": "r", "node_type": "T"},
            {"type": "set_node_parameter", "node_id": "3", "parameter": "seed", "value": 1},
        ],
    ],
    ids=["connect", "remove_node", "disconnect", "混合里有一条不是"],
)
def test_preflight_repair_operations_只支持_set_node_parameter(
    client: TestClient, workflow_dir: Path, machine, value: Any
) -> None:
    """形状全对、类型不对 ⇒ 那句原样的 400。"""
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    response = _rejected(client, {"workflow_id": "w", "repair_operations": value})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_WORKFLOW_PREFLIGHT",
        "message": "repair_operations only supports set_node_parameter",
    }


def test_preflight_repair_真的落进了_output_issues_跟着变(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`applyPreflightRepairs`——**修完再检**：素材被补上 ⇒ 由红转绿。

    ★ 三问一起：①空值时报一条 `missing_input`；②同一条 `repair_operations` 把值补成
    清单里那一个 ⇒ `issues` 空、`ready` 翻真；③**回体的 `input_values` 里也是补后的值**
    （证明它落在同一份 output 上，不是各算各的）。
    """
    _workflow(
        workflow_dir, "w",
        api={"4": {"class_type": "LoadImage", "inputs": {"image": ""}},
             "7": {"class_type": "SaveImage", "inputs": {"images": ["4", 0]}}},
    )

    before = _preflight(client)
    assert before["ready"] is False
    assert before["issues"] == [
        {"type": "missing_input", "node_id": "4", "node_type": "LoadImage",
         "parameter": "image", "media_kind": "image"}
    ], before["issues"]

    repaired = _preflight(
        client,
        {
            "workflow_id": "w",
            "repair_operations": [
                {"type": "set_node_parameter", "node_id": "4", "parameter": "image",
                 "value": "other.png"}
            ],
        },
    )
    assert repaired["ready"] is True
    assert repaired["issues"] == []
    assert [item for item in repaired["input_values"] if item["node_id"] == "4"] == [
        {"node_id": "4", "parameter": "image", "value": "other.png", "media_kind": "image"}
    ]


@pytest.mark.parametrize(
    "operation",
    [
        {"type": "set_node_parameter", "node_id": "不存在", "parameter": "image",
         "value": "in.png"},
        {"type": "set_node_parameter", "node_id": "4", "parameter": "nope", "value": 1},
    ],
    ids=["节点不在", "参数不在"],
)
def test_preflight_repair_落不进_output_时静默跳过(
    client: TestClient, workflow_dir: Path, machine, operation: dict[str, Any]
) -> None:
    """`applyPreflightRepairs` 那一句 `if (inputs)`：**节点不在 / 参数不在都不报错**。

    ★ 保留这个"静默"是有意的：节点不在（空 id / 查不到）⇒ 这一条改动对 output 无影响。
    ★ **参数不在时不是"原样"**：那一句是**无条件赋值** `inputs[parameter] = value`
    ⇒ 这一格会被**补进** `inputs`（它还会进而出现在回体的 `input_values` 里）。

    ★ 牙在"**整发照常 200**"：谁把它写成抛错，这条当场红。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    body = _preflight(client, {"workflow_id": "w", "repair_operations": [operation]})
    assert list(body) == PREFLIGHT_ROW_KEYS


# ── 五、`input_values`：形状闸 ＋ 三条断言 ──────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ([], "input_values must contain from 1 to 100 values"),
        ("x", "input_values must contain from 1 to 100 values"),
        ([5], "input_values[0] must be an object"),
        ([{"parameter": "seed", "value": 1}], "input_values[0].node_id is invalid"),
        ([{"node_id": "", "parameter": "seed", "value": 1}],
         "input_values[0].node_id is invalid"),
        ([{"node_id": "3", "value": 1}], "input_values[0].parameter is invalid"),
        ([{"node_id": "3", "parameter": "seed"}], "input_values[0].value is invalid"),
        ([{"node_id": "3", "parameter": "seed", "value": [1]}],
         "input_values[0].value is invalid"),
        ([{"node_id": "3", "parameter": "seed", "value": "x" * 20001}],
         "input_values[0].value is too long"),
    ],
    ids=[
        "空数组", "不是数组", "成员不是对象", "缺 node_id", "node_id 是空串",
        "缺 parameter", "value 缺键", "value 是数组", "value 超 20000",
    ],
)
def test_preflight_input_values_形状闸逐格(
    client: TestClient, workflow_dir: Path, machine, value: Any, expected: str
) -> None:
    """`requireRunInputValues`——**原样文案**。

    ★ `value` 那一格与 `null` 分岔：**缺键**（`undefined`）⇒ 抛 `is invalid`；
    `null` ⇒ 收（它落在标量那一档）。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    response = _rejected(client, {"workflow_id": "w", "input_values": value})
    assert response.status_code == 400, response.text
    assert response.json() == {"code": "INVALID_WORKFLOW_PREFLIGHT", "message": expected}


def test_preflight_input_values_的超界数也回那句_must_be_finite(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """上面那条形状闸同一格的第二份（`input_values` 那一支），同样只能走**原始字节**。"""
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    raw = (
        '{"workflow_id": "w", "input_values": [{"node_id": "3", "parameter": "seed",'
        ' "value": ' + "1" + "0" * 400 + "}]}"
    )
    response = client.post(
        PREFLIGHT_URL, content=raw.encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "input_values[0].value must be finite"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (200, "ComfyUI input 3.seed must be at most 100"),
        (-1, "ComfyUI input 3.seed must be at least 0"),
        (1.5, "ComfyUI input 3.seed must be an integer"),
        ("5", "ComfyUI input 3.seed must be a finite number"),
        (True, "ComfyUI input 3.seed must be a finite number"),
    ],
    ids=["超上界", "低于下界", "不是整数", "是字符串", "是布尔"],
)
def test_preflight_input_values_数量档逐格(
    client: TestClient, workflow_dir: Path, machine, value: Any, expected: str
) -> None:
    """`control === "number"` 那一档——五小格。

    ⚠️ **边界值在消息里不带小数点**：说明书里 `min` / `max` 是 `0.0` / `100.0`，
    而 JS 的 `String(0)` 是 `"0"`。谁把那一格写成 Python 的 `str(0.0)`，
    这两条消息就变成 `0.0` 与 `100.0`。
    ★ `True` 那一格走的是 **JS 的 `typeof`**：Python 的 `bool` 是 `int` 的子类，
    照 `isinstance(value, int)` 写会让 `true` 变成"有限数"从而放行。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    response = _rejected(
        client,
        {"workflow_id": "w",
         "input_values": [{"node_id": "3", "parameter": "seed", "value": value}]},
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == expected


@pytest.mark.parametrize(
    ("parameter", "value", "expected", "expected_status"),
    [
        ("add_noise", "yes", "ComfyUI input 3.add_noise must be a boolean", 400),
        ("sampler_name", "nope",
         "ComfyUI input 3.sampler_name must be one of: euler, dpmpp_2m", 400),
        ("positive_prompt", 5, "ComfyUI input 3.positive_prompt must be a string", 400),
        ("nope", 1, "ComfyUI node 3 has no editable input named nope", 400),
        ("image", "in.png",
         "ComfyUI input 4.image is media and must use input_bindings", 400),
        ("ckpt_name", "model_a.safetensors",
         "ComfyUI model input 3.ckpt_name cannot be overridden at execution time", 500),
    ],
    ids=["布尔档", "枚举档", "文本档", "没有这个可调参数", "媒体要走 bindings", "模型参数"],
)
def test_preflight_input_values_其余三档与两条断言(
    client: TestClient, workflow_dir: Path, machine, parameter: str, value: Any,
    expected: str, expected_status: int,
) -> None:
    """`boolean` / `enum` / 兜底 text 三档 ＋ "没这个参数" ＋ "media" ＋ "模型参数"。

    ★ **最后一格的状态码是 500**（`assertNoModelRunInputValues` 抛的是**裸 `Error`**，
    ——与它前面那几条 400 **不是同一格**。谁把它顺手写成 400，这条当场红。
    ★ "media 要走 bindings" 那一格走的是 `4.image`：`LoadImage.image` 在草稿表里
    `control` 就是 `media`（媒体那一档排在**所有**判定之前）。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    node_id = "4" if parameter == "image" else "3"
    response = _rejected(
        client,
        {"workflow_id": "w",
         "input_values": [{"node_id": node_id, "parameter": parameter, "value": value}]},
    )
    assert response.status_code == expected_status, response.text
    assert response.json()["message"] == expected


def test_preflight_两条断言的次序_模型断言先于草稿断言(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`assertNoModelRunInputValues` **先于** `assertRunInputValuesMatchDraftParameters`。

    ★ 这条钉的是**两条断言的次序**：把两条对调，原有用例**全绿**。
    两条断言只有 `ckpt_name` 这一格能同时触发，而上面那条用例给的是**合法枚举值**
    ⇒ 先过草稿断言也照样在模型断言被拦下，两种顺序读数相同。用**不在清单里的值**才分得开：

    - 现序（模型断言在前）⇒ **500** `ComfyUI model input 3.ckpt_name cannot be overridden…`；
    - 换序（草稿断言在前）⇒ **400** `ComfyUI input 3.ckpt_name must be one of: model_a.safetensors`。

    ⇒ 谁把两句话对调，状态码与两句话都会变，这条当场红。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    response = _rejected(
        client,
        {"workflow_id": "w",
         "input_values": [{"node_id": "3", "parameter": "ckpt_name",
                           "value": "不在清单里的.safetensors"}]},
    )
    assert response.status_code == 500, response.text
    assert response.json()["message"] == (
        "ComfyUI model input 3.ckpt_name cannot be overridden at execution time"
    )


def test_preflight_input_values_落了笔_回体的值跟着变(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`applyPreflightInputValues` 真写进了那份 output。"""
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    body = _preflight(
        client,
        {"workflow_id": "w",
         "input_values": [{"node_id": "3", "parameter": "cfg", "value": 12.5}]},
    )
    assert body["ready"] is True
    cfg = next(item for item in body["input_values"] if item["parameter"] == "cfg")
    assert cfg["value"] == 12.5


def test_preflight_改连线那一格_先被草稿断言拦住(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """拿 `input_values` 去改一个**已经连线**的槽 ⇒ 回的是**上一条断言**那句。

    ★★ 这是本件实测出来的一个**次序事实**（不是推的），值得钉住：
    `3.image` 在提交格式里是连线数组 `["4", 0]`，而**草稿表本身就不收非标量**
    （`addParameter` 那句 `typeof` 过滤 ⇒ 草稿参数那套的 `_is_draft_scalar`）
    ⇒ `3.image` **根本不在** `draftParameters` 里 ⇒ 卡在
    `assertRunInputValuesMatchDraftParameters` 的第一句，**走不到**
    `applyPreflightInputValues` 那条"这一格是连线"。
    ⇒ 那句 `is connected and cannot be replaced by a scalar value`
    在**这条路由上到不了**（另一处实现同样不收连线的输入）。
    它按口径落地、并由下一条用例**直接调函数**钉住（运行口那一支要用它）。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    response = _rejected(
        client,
        {"workflow_id": "w",
         "input_values": [{"node_id": "3", "parameter": "image", "value": "x.png"}]},
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "ComfyUI node 3 has no editable input named image"


def test_preflight_applyPreflightInputValues_连线那一格_直接调函数() -> None:
    """`applyPreflightInputValues` 的四格，直接调函数钉。

    ★ 为什么绕过路由：上面那条说了——"这一格是连线"在**这条路由上到不了**
    （草稿断言先响）。但这一支是按口径落地的一部分（另一处实现同一个函数在别处也调），
    所以用函数级用例守住它：**节点不在** / **参数不在** / **是连线** / **正常落笔**。
    """
    four_kinds: dict[str, Any] = {
        "3": {"class_type": "KSampler", "inputs": {"seed": 1, "image": ["4", 0]}}
    }

    def _slice(node_id: str, parameter: str, value: Any = 1) -> dict[str, Any]:
        return {"node_id": node_id, "parameter": parameter, "value": value}

    with pytest.raises(Exception) as missing_node:
        comfyui_workflows._apply_preflight_input_values(four_kinds, [_slice("9", "seed")])
    assert "ComfyUI node 9 is not editable" in str(missing_node.value)

    with pytest.raises(Exception) as missing_input:
        comfyui_workflows._apply_preflight_input_values(four_kinds, [_slice("3", "nope")])
    assert "ComfyUI node 3 has no editable input named nope" in str(missing_input.value)

    with pytest.raises(Exception) as connected:
        comfyui_workflows._apply_preflight_input_values(
            four_kinds, [_slice("3", "image", "x.png")]
        )
    assert "ComfyUI input 3.image is connected and cannot be replaced by a scalar value" in str(
        connected.value
    )

    comfyui_workflows._apply_preflight_input_values(four_kinds, [_slice("3", "seed", 7)])
    assert four_kinds["3"]["inputs"]["seed"] == 7


def test_preflight_断言吃的是_A2_那份草稿装配(
    client: TestClient, workflow_dir: Path, machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★★ **前置依赖那条铁规矩的牙**：草稿表**复用草稿参数的装配**，不在本件重写一份。

    把那份函数换成一个**记账的替身**，断言它被调到、且拿到的正是那一条工作流的
    提交格式本体与那一份说明书。谁在 preflight 里自己数一遍参数（哪怕结果一样），
    这条立刻红。
    """
    seen: list[Any] = []
    original = workflow_draft_params.collect_draft_parameters

    def _spy(api: Any, object_info: Any):
        seen.append((api, object_info))
        return original(api, object_info)

    monkeypatch.setattr(workflow_draft_params, "collect_draft_parameters", _spy)
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    _preflight(client)
    assert len(seen) == 1, seen
    assert seen[0][0] == PREFLIGHT_API
    assert "KSampler" in seen[0][1]


# ── 六、issues：只看可执行子图、只看媒体输入 ────────────────────────────


def test_preflight_缺素材报一条_issue_键与键序(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """空值 ⇒ `missing_input`，且**不带 `current_value`**（`...currentValue ? … : {}`）。"""
    _workflow(
        workflow_dir, "w",
        api={"4": {"class_type": "LoadImage", "inputs": {"image": ""}},
             "7": {"class_type": "SaveImage", "inputs": {"images": ["4", 0]}}},
    )
    body = _preflight(client)
    assert body["ready"] is False
    assert body["issues"] == [
        {"type": "missing_input", "node_id": "4", "node_type": "LoadImage",
         "parameter": "image", "media_kind": "image"}
    ]
    assert list(body["issues"][0]) == ISSUE_KEYS


def test_preflight_有值但不在清单里_带_current_value(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """值非空但**不在说明书的枚举清单里** ⇒ 报，并带上那个值。"""
    _workflow(
        workflow_dir, "w",
        api={"4": {"class_type": "LoadImage", "inputs": {"image": "missing.png"}},
             "7": {"class_type": "SaveImage", "inputs": {"images": ["4", 0]}}},
    )
    issues = _preflight(client)["issues"]
    assert issues == [
        {"type": "missing_input", "node_id": "4", "node_type": "LoadImage",
         "parameter": "image", "media_kind": "image", "current_value": "missing.png"}
    ]
    assert list(issues[0]) == ISSUE_KEYS + ["current_value"]


def test_preflight_连线那一格不报(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`if (Array.isArray(rawValue)) continue`：被上游接上的素材位**不报**。"""
    _workflow(
        workflow_dir, "w",
        api={"4": {"class_type": "LoadImage", "inputs": {"image": ""}},
             "7": {"class_type": "SaveImage", "inputs": {"images": ["4", 0]}}},
    )
    assert _preflight(client)["issues"], "前提：空值本身是会报的"

    _workflow(
        workflow_dir, "w",
        api={"4": {"class_type": "LoadImage", "inputs": {"image": ["3", 0]}},
             "7": {"class_type": "SaveImage", "inputs": {"images": ["4", 0]}}},
    )
    assert _preflight(client)["issues"] == []


def test_preflight_只管可执行子图(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`collectExecutableNodeIds`：从 `output_node` 往回爬，
    **爬不到的节点根本不检查**——它的缺素材不该让整条路红。"""
    _workflow(
        workflow_dir, "w",
        api={
            "4": {"class_type": "LoadImage", "inputs": {"image": ""}},
            "5": {"class_type": "LoadImage", "inputs": {"image": ""}},
            "7": {"class_type": "SaveImage", "inputs": {"images": ["4", 0]}},
        },
    )
    issues = _preflight(client)["issues"]
    assert [issue["node_id"] for issue in issues] == ["4"], issues


def test_preflight_空串节点_id_那一格不往下爬(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`if (!nodeId) continue`：空串 id 是假值 ⇒ **不从它爬**。

    构造：顶层一个**空串 id** 的输出节点（`SaveImage`），它连着 `4` 号 `LoadImage`
    （素材为空）。空串那一格直接跳过往回爬 ⇒ 可执行子图＝`{""}` ⇒ `4` 不被检查、
    没有 issue。少抄那一句 ⇒ 会从空串节点爬到 `4` ⇒ 多报一条 `missing_input`。
    ★ 这一格可达：顶层键允许空串（库层那道闸只查"成员是带非空 `class_type` 的节点对象"）。
    """
    _workflow(
        workflow_dir, "w",
        api={"": {"class_type": "SaveImage", "inputs": {"images": ["4", 0]}},
             "4": {"class_type": "LoadImage", "inputs": {"image": ""}}},
    )
    body = _preflight(client)
    assert body["issues"] == [], body["issues"]
    assert body["ready"] is True, body


def test_preflight_一个输出节点都没有时全图都算(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`if (outputNodeIds.length === 0) return new Set(Object.keys(output))`。

    把 `output_node` 那一格从说明书里拿掉 ⇒ 两个素材位都该报
    （**不是**"一个输出节点都没有 ⇒ 什么都不检查"）。
    """
    answer, _requests = machine
    answer["handler"] = lambda request: httpx.Response(
        200, json={key: value for key, value in PREFLIGHT_OBJECT_INFO.items() if key != "SaveImage"}
    )
    _workflow(
        workflow_dir, "w",
        api={
            "4": {"class_type": "LoadImage", "inputs": {"image": ""}},
            "5": {"class_type": "LoadImage", "inputs": {"image": ""}},
        },
    )
    issues = _preflight(client)["issues"]
    assert sorted(issue["node_id"] for issue in issues) == ["4", "5"]


def test_preflight_只有媒体类节点才判_别的节点不判(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`comfyInputMediaKind` 第一句：**节点类型属别为空就 `undefined`**。

    同一个参数名 `image` 长在 `KSampler` 上 ⇒ **不判**（参数名那一支压根不走）。
    """
    _workflow(
        workflow_dir, "w",
        api={"3": {"class_type": "KSampler", "inputs": {"image": ""}},
             "7": {"class_type": "SaveImage", "inputs": {"images": ["3", 0]}}},
    )
    assert _preflight(client)["issues"] == []


def test_preflight_上传标那一路也算媒体(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """`options.image_upload === true` 那一支——**节点类型属别仍要先有**。

    节点类名含 `loadimage`、参数名**不在白名单里**，只靠上传标 ⇒ 也算媒体。
    """
    answer, _requests = machine
    answer["handler"] = lambda request: httpx.Response(
        200,
        json={
            "LoadImageCustom": {
                "output_node": True,
                "input": {"required": {"weird_slot": ["STRING", {"image_upload": True}]}},
            }
        },
    )
    _workflow(
        workflow_dir, "w",
        api={"4": {"class_type": "LoadImageCustom", "inputs": {"weird_slot": ""}}},
    )
    issues = _preflight(client)["issues"]
    assert issues == [
        {"type": "missing_input", "node_id": "4", "node_type": "LoadImageCustom",
         "parameter": "weird_slot", "media_kind": "image"}
    ]


def test_preflight_信任清单那一支_直接调函数() -> None:
    """`trustedMediaValues`——预检**不传**它（恒空），
    但签名留着：运行口那一支要用。所以这一支只能**直接调函数**钉。

    三问：①不传 ⇒ 报；②传了**恰好那一条**（node / parameter / value 三格都对）⇒ 不报；
    ③传了但值不匹配 ⇒ 照报。
    """
    output = {"4": {"class_type": "LoadImage", "inputs": {"image": "missing.png"}},
              "7": {"class_type": "SaveImage", "inputs": {"images": ["4", 0]}}}
    assert len(comfyui_workflows._inspect_executable_inputs(output, PREFLIGHT_OBJECT_INFO)) == 1

    trusted = [{"node_id": "4", "parameter": "image", "value": "missing.png"}]
    assert comfyui_workflows._inspect_executable_inputs(
        output, PREFLIGHT_OBJECT_INFO, trusted
    ) == []

    other = [{"node_id": "4", "parameter": "image", "value": "别的.png"}]
    assert len(
        comfyui_workflows._inspect_executable_inputs(output, PREFLIGHT_OBJECT_INFO, other)
    ) == 1


def test_preflight_说明书里没有这个节点_不炸(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """说明书缺节点类 ⇒ 那一支全落空，**整发照答 200**（与草稿参数那套的"退化"同一条口径）。"""
    _workflow(
        workflow_dir, "w",
        api={"9": {"class_type": "没人见过的类", "inputs": {"image": ""}},
             "7": {"class_type": "SaveImage", "inputs": {"images": ["9", 0]}}},
    )
    body = _preflight(client)
    assert body["ready"] is True
    assert body["issues"] == []


def test_preflight_回体里没有_source_node_id_也没有派生字段(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """本件那两条取舍的**门**：条件键与界面格式派生字段都**不出现**在体里。

    - `source_node_id`：那一支本轮不做（已登记），条件键恒缺；
    - `model_dependencies` **在**（恒空数组），但界面格式那一族别的键
      （`graph` / `link_count` / `groups` / `models` / `size_bytes` / `modified_at`）
      **一个都不加**——它们全是"界面格式图上算"的（已登记）。
    """
    _workflow(workflow_dir, "w", api=PREFLIGHT_API)
    body = _preflight(client)
    for absent in (
        "source_node_id",
        "graph",
        "link_count",
        "groups",
        "models",
        "size_bytes",
        "modified_at",
    ):
        assert absent not in body, absent


# ══════════════════════════════════════════════════════════════════════
# 七、runs 登记 ／ dependencies ／ executable ／ editable
#
# ══════════════════════════════════════════════════════════════════════
#
# 期望值（同一条原则：**不从自己的实现反推**）：
#
# | 格 | 行为 |
# |---|---|
# | runs 路由 `POST runs`＋显式 200＋`@Body()`（无 DTO） | 单发登记 |
# | runs 两键 string 闸与那一句 400 | 控制器＋服务层 trim 后空闸**同一句** |
# | runs 插件节点闸与那一句 400 | **只判 `data.pluginId`**，不判 `type` |
# | runs 收据形状（七键与键序） | 见 `RECEIPT_KEYS` |
# | runs 回体三键与键序 `{prompt_id, registered, summary}` | 见下 |
# | runs summary 两键与键序 `{queuedCount, runningCount}` | 见下 |
# | runs 收据表的容错读（`asReceipts`） | 五档 state 白名单、越界项丢 |
# | dependencies 路由 `GET workflows/:workflowId/dependencies` | 纯读 |
# | dependencies 回体 `{workflow_id, models}` | 见下 |
# | dependencies 纯函数四格（必填两格 / 可选三格 / 去重键 / 非数组跳过） | 见下 |
# | executable 路由 `PUT workflows/:workflowId/executable`（**无显式状态码** ⇒ PUT 默认 200） | 见下 |
# | executable 出口表（output 记录→非空、workflow 形态、16MB 闸） | 见下 |
# | executable 快照六键与键序 `{schema_version, workflow_id, updated_at, source_sha256, output, workflow}` | 见下 |
# | executable 回体 `{workflow_id, saved}` | 见下 |
# | editable 路由 `PUT workflows/:workflowId/editable` | 见下 |
# | editable 出口表（sha 形状 → CAS → output → workflow → node_refs → 5MB） | 见下 |
# | editable `normalizeNodeRefs` 三格（非对象 / >100 / 逐条 key,nodeId ≤200 且非空） | 见下 |
# | editable 回体 `{workflow_id, saved, node_refs}` | 见下 |
# | 四条都撞的那道角色门 ⇒ **我方不加**（同族既有口径） | `requireWorkspaceGateway`；四条各自调用点 |
#
# ★ 我方处境的三条**已登记取舍**：
#   ① runs 的收据落点：另一处落**画布插件存储 KV**（`storage.read/write`，键 `comfyui-run-receipts`）；
#      我方那套的唯一实例住在 `small_routes.create_router` 的闭包里（同一份文件只能一个写者，
#      `plugin_storage.py` 的类 docstring 白纸黑字）⇒ 本路由不建第二个实例，收据落**画布节点
#      `data`**（同一个写口 `patch_node_data`），键名沿用 `comfyui-run-receipts`；
#   ② runs 的**轮询那半不做**（另一处 `ensurePolling`／`pollLocked` 是本机网关进程里的定时器
#      ＋ `GET /history/<id>`＋取货落画布）——我方无该后台件，/history 轮询与产物落地归生成
#      管线；⇒ 本路由登记的收据恒停在 `queued`（与同族 `run_status` 那条"长轮询降级"同一口径）；
#   ③ dependencies 的 `models` 对我方语料**恒空**：`properties.models` 长在界面格式图上，我方运行库
#      只有提交格式（同一登记已在 preflight 那一节）；纯函数按原语义实现，
#      用界面格式语料单测它（见下面"纯函数逐格"那条）。

# 四条路径：**字面量**，不从被测模块 import（本文件第一段那条纪律）。
RUNS_REGISTER_LITERAL = "/api/comfyui/runs"
DEPENDENCIES_LITERAL = "/api/comfyui/workflows/{workflow_id}/dependencies"
EXECUTABLE_LITERAL = "/api/comfyui/workflows/{workflow_id}/executable"
EDITABLE_LITERAL = "/api/comfyui/workflows/{workflow_id}/editable"

# 收据与汇总在画布节点 `data` 上的键（`STORAGE_KEY` / patchData 的键）。
RECEIPTS_KEY = "comfyui-run-receipts"
SUMMARY_KEY = "comfyuiRunSummary"

# 收据那七格（键与键序原样）。
RECEIPT_KEYS = [
    "promptId",
    "sourceNodeId",
    "state",
    "createdAt",
    "updatedAt",
    "materializedOutputKeys",
    "materializedOutputs",
]

# 快照那六格（键与键序原样）。
SNAPSHOT_KEYS = [
    "schema_version",
    "workflow_id",
    "updated_at",
    "source_sha256",
    "output",
    "workflow",
]

def _canvas_client(tmp_path: Path, canvas_path: Path) -> TestClient:
    """裸 `FastAPI()` ＋ 真 router ＋ **真 `Canvas`**（runs 登记的判据在画布上）。

    与 `tests/server/test_comfyui_binding_routes.py` 同一个夹具形状、同一条理由
    （先把索引库开出来，免得"历史画布 ＋ 没有索引"把服务挡在拒启闸上）。
    """
    from canvas.service import Canvas
    from canvas.vault_store import VaultStore

    VaultStore.open(tmp_path).close()
    app = FastAPI()
    app.include_router(comfyui_workflows_router)
    app.state.canvas_service = Canvas(canvas_path)
    return TestClient(app, raise_server_exceptions=False)


def _seed_canvas(canvas_path: Path, nodes: list[dict[str, Any]]) -> None:
    """把画布直接写到盘上（服务冷加载它）——播种不经过被测那几条路。"""
    canvas_path.write_text(
        json.dumps(
            {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _comfy_node(node_id: str, **data: Any) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": "file",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "size": {"width": 820, "height": 480},
        "data": {"pluginId": "comfyui", **data},
    }


def _node_data_on_disk(canvas_path: Path, node_id: str) -> dict[str, Any]:
    canvas = json.loads(canvas_path.read_text(encoding="utf-8"))
    for node in canvas["nodes"]:
        if node["id"] == node_id:
            return node["data"]
    raise AssertionError(f"node {node_id!r} not on disk")


# ── `POST /api/comfyui/runs` ───────────────────────────────────────


def test_runs_路径常量就是那个字面量() -> None:
    assert comfyui_workflows.RUNS_REGISTER_PATH == "/api/comfyui/runs"
    assert RUNS_REGISTER_LITERAL == "/api/comfyui/runs"


def test_runs_登记成功_200_回体三键_收据与汇总都落了盘(
    tmp_path: Path,
) -> None:
    """一发正常的登记：200 ＋ `{prompt_id, registered, summary}`；画布节点 `data` 上多出
    收据（七键，`state="queued"`）与汇总（`{queuedCount: 1, runningCount: 0}`）。"""
    canvas_path = tmp_path / "canvas.json"
    _seed_canvas(canvas_path, [_comfy_node("node-a", currentWorkflowId="w")])
    with _canvas_client(tmp_path, canvas_path) as client:
        response = client.post(
            RUNS_REGISTER_LITERAL,
            json={"prompt_id": "p-1", "source_node_id": "node-a"},
        )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "prompt_id": "p-1",
        "registered": True,
        "summary": {"queuedCount": 1, "runningCount": 0},
    }
    data = _node_data_on_disk(canvas_path, "node-a")
    receipts = data[RECEIPTS_KEY]
    assert len(receipts) == 1, receipts
    assert list(receipts[0]) == RECEIPT_KEYS
    assert receipts[0]["promptId"] == "p-1"
    assert receipts[0]["sourceNodeId"] == "node-a"
    assert receipts[0]["state"] == "queued"
    assert isinstance(receipts[0]["createdAt"], int)
    assert receipts[0]["materializedOutputKeys"] == []
    assert receipts[0]["materializedOutputs"] == []
    assert data[SUMMARY_KEY] == {"queuedCount": 1, "runningCount": 0}


def test_runs_同_prompt_id_再登记不新建_别的收据照留(tmp_path: Path) -> None:
    """同 `promptId` 已有收据 ⇒ **不新建**（`if (!receipt)`）；
    `asReceipts` 的容错读也在这一条里钉：越界项（非对象 / 别的节点 / 没见过的 state）
    在读的时候就被丢掉，正经收据照留。"""
    canvas_path = tmp_path / "canvas.json"
    _seed_canvas(
        canvas_path,
        [
            _comfy_node(
                "node-a",
                **{
                    RECEIPTS_KEY: [
                        "junk",
                        {"promptId": "x", "sourceNodeId": "other", "state": "queued"},
                        {
                            "promptId": "x",
                            "sourceNodeId": "node-a",
                            "state": "no-such-state",
                        },
                        {
                            "promptId": "old",
                            "sourceNodeId": "node-a",
                            "state": "queued",
                            "createdAt": 1,
                            "updatedAt": 1,
                            "materializedOutputKeys": [],
                            "materializedOutputs": [],
                        },
                    ]
                },
            )
        ],
    )
    with _canvas_client(tmp_path, canvas_path) as client:
        first = client.post(
            RUNS_REGISTER_LITERAL, json={"prompt_id": "p-1", "source_node_id": "node-a"}
        )
        second = client.post(
            RUNS_REGISTER_LITERAL, json={"prompt_id": "p-1", "source_node_id": "node-a"}
        )
    assert first.status_code == 200 and second.status_code == 200
    assert second.json()["summary"] == {"queuedCount": 2, "runningCount": 0}
    receipts = _node_data_on_disk(canvas_path, "node-a")[RECEIPTS_KEY]
    assert [item["promptId"] for item in receipts] == ["old", "p-1"]


def test_runs_running_与_materializing_进_runningCount(tmp_path: Path) -> None:
    """`updateSummary` 的两支**都要有活体**：`running`／`materializing`
    进 `runningCount`、`queued` 进 `queuedCount`、`completed`／`failed` **两格都不进**。

    ★ 这条钉的是三档的覆盖：把 `running_count += 1` 改成 `queued_count += 1`，件内
    同类用例全绿——旧语料里根本没有任何 `state=running/materializing` 的收据，那一支零覆盖。
    这一条把三档都种上，改坏任一支都会红在 `summary` 那两个数上。
    """
    canvas_path = tmp_path / "canvas.json"

    def _receipt(prompt_id: str, state: str) -> dict[str, Any]:
        return {
            "promptId": prompt_id,
            "sourceNodeId": "node-a",
            "state": state,
            "createdAt": 1,
            "updatedAt": 1,
            "materializedOutputKeys": [],
            "materializedOutputs": [],
        }

    _seed_canvas(
        canvas_path,
        [
            _comfy_node(
                "node-a",
                **{
                    RECEIPTS_KEY: [
                        _receipt("run-1", "running"),
                        _receipt("mat-1", "materializing"),
                        _receipt("done-1", "completed"),
                        _receipt("dead-1", "failed"),
                    ]
                },
            )
        ],
    )
    with _canvas_client(tmp_path, canvas_path) as client:
        response = client.post(
            RUNS_REGISTER_LITERAL, json={"prompt_id": "p-new", "source_node_id": "node-a"}
        )
    assert response.status_code == 200, response.text
    # 新增那条是 queued ⇒ 1；running ＋ materializing ⇒ 2；completed／failed 两格都不进。
    assert response.json()["summary"] == {"queuedCount": 1, "runningCount": 2}


def test_runs_两键不过_400_逐字(tmp_path: Path) -> None:
    """`typeof !== "string"`（缺 / 数字 / null）与 trim 后空串**同一句** 400
    （控制器＋服务层，报文原样）。"""
    canvas_path = tmp_path / "canvas.json"
    _seed_canvas(canvas_path, [_comfy_node("node-a")])
    bad_bodies: list[dict[str, Any]] = [
        {},
        {"prompt_id": "p-1"},
        {"source_node_id": "node-a"},
        {"prompt_id": 1, "source_node_id": "node-a"},
        {"prompt_id": "p-1", "source_node_id": None},
        {"prompt_id": "   ", "source_node_id": "node-a"},
        {"prompt_id": "p-1", "source_node_id": "\t\n"},
    ]
    with _canvas_client(tmp_path, canvas_path) as client:
        for body in bad_bodies:
            response = client.post(RUNS_REGISTER_LITERAL, json=body)
            assert response.status_code == 400, (body, response.text)
            assert response.json() == {
                "code": "INVALID_RUN_REGISTRATION",
                "message": "必须提供 prompt_id 与 source_node_id",
            }, body
    assert RECEIPTS_KEY not in _node_data_on_disk(canvas_path, "node-a")


def test_runs_节点不是_comfyui_插件节点_400_逐字(tmp_path: Path) -> None:
    """查无这个 id、或 `data.pluginId !== "comfyui"` ⇒ **同一句** 400。

    ★ 那条闸**只判 `pluginId`**——所以"带 `pluginId: "comfyui"` 但**没绑工作流**"的节点
    照收（把 `_resolve_bound_node` 那套"三格闸"套过来就会红在这条上）。
    ★ 照实记一格：登记口不判 `node.type`；但**我方画布层的 id 迁移**把
    `type == "file" && data.pluginId` 的节点列为豁免（`canvas/cold_load.py` 的
    `node_needs_migration`（`type == "file" && data.pluginId` 豁免那一格））、
    别的类型会被换 uuid ⇒ "非 file 型的插件节点"在真实画布上**到不了**这条闸
    （不是没测，是那一格不可达）。
    """
    canvas_path = tmp_path / "canvas.json"
    _seed_canvas(
        canvas_path,
        [
            _comfy_node("no-plugin", **{"pluginId": None}),
            _comfy_node("other-plugin", pluginId="clip-studio"),
            _comfy_node("boundless"),
        ],
    )
    with _canvas_client(tmp_path, canvas_path) as client:
        for node_id in ("missing", "no-plugin", "other-plugin"):
            response = client.post(
                RUNS_REGISTER_LITERAL, json={"prompt_id": "p-1", "source_node_id": node_id}
            )
            assert response.status_code == 400, (node_id, response.text)
            assert response.json() == {
                "code": "INVALID_RUN_REGISTRATION",
                "message": "source_node_id is not a ComfyUI plugin node",
            }, node_id
        ok = client.post(
            RUNS_REGISTER_LITERAL, json={"prompt_id": "p-1", "source_node_id": "boundless"}
        )
    assert ok.status_code == 200, ok.text


def test_runs_画布服务没接上_500_不是静默(tmp_path: Path) -> None:
    """`app.state.canvas_service` 不在 ⇒ **响亮 500**（接线缺一件，不是客户端的事）。"""
    app = FastAPI()
    app.include_router(comfyui_workflows_router)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post(
            RUNS_REGISTER_LITERAL, json={"prompt_id": "p-1", "source_node_id": "node-a"}
        )
    assert response.status_code == 500, response.text
    assert response.json()["code"] == "INTERNAL_ERROR"


def test_runs_这条是_POST_登记口(tmp_path: Path) -> None:
    """`GET /api/comfyui/runs` 该是 405（同一路径上只有 POST 这一条）。"""
    canvas_path = tmp_path / "canvas.json"
    _seed_canvas(canvas_path, [])
    with _canvas_client(tmp_path, canvas_path) as client:
        assert client.get(RUNS_REGISTER_LITERAL).status_code == 405


# ── `GET /api/comfyui/workflows/{workflow_id}/dependencies` ────────


def test_dependencies_路径常量就是那个字面量() -> None:
    assert (
        comfyui_workflows.WORKFLOW_DEPENDENCIES_PATH
        == "/api/comfyui/workflows/{workflow_id}/dependencies"
    )
    assert DEPENDENCIES_LITERAL == "/api/comfyui/workflows/{workflow_id}/dependencies"


def test_dependencies_200_回体两键_键序与恒空(
    client: TestClient, workflow_dir: Path
) -> None:
    """回体 `{workflow_id, models}`；我方库只有提交格式
    ⇒ `models` **恒空数组**（已登记：`properties.models` 长在界面格式图上）。

    ★ 照实记一格：把路由那处的 `_extract_model_dependencies(workflow.api)`
    换成 `_extract_model_dependencies({})`，同类用例全绿——"路由把库内本体喂进去"这一跳
    **在 HTTP 面上不可观察**）：纯函数只认 `graph["nodes"]` 那个数组（既有语义），而**任何**
    能进我方的语料都被库层挡在门外——带顶层 `nodes` 键的体过不了 `_require_submission_format`
    （`workflow_library.py` 的界面格式标记闸，`UI_FORMAT_MARKER_KEYS` 就是 `("nodes","links")`）
    ⇒ 喂 `workflow.api` 与喂 `{}` 的**回体字节完全相同**。"种一条节点里带
    `properties.models` 的提交格式语料"**做不到**：`properties` 挂在节点上不等于挂在
    `graph["nodes"]` 上，纯函数看不见它（本件实测：那样种料回体仍是 `models: []`）。

    ⇒ 这一跳**没有断言能挡**（改坏不会红，实测坐实）；它靠谁挡：**算法本身**由
    `test_dependencies_纯函数逐格` 直接钉（那一层有牙），**接线这一跳**只有本件这一条
    读数登记——`workflow_dependencies_route`（现读 `:4849`）里的唯一调用点
    （`_extract_model_dependencies(workflow.api)`，现读 `:4880`）。要不要给它加牙
    （例如把纯函数扩成也认提交格式——那是**加行为**）＝留裁。
    """
    _workflow(workflow_dir, "w")
    response = client.get("/api/comfyui/workflows/w/dependencies")
    assert response.status_code == 200, response.text
    assert list(response.json()) == ["workflow_id", "models"]
    assert response.json() == {"workflow_id": "w", "models": []}


def test_dependencies_不在回_404_与_A1_同码同文(
    client: TestClient, workflow_dir: Path
) -> None:
    """id 不在库列出的清单里 ⇒ 与详情**同码同文**（本文件第一节那条口径）。"""
    _workflow(workflow_dir, "exists")
    response = client.get("/api/comfyui/workflows/nope/dependencies")
    assert response.status_code == 404, response.text
    assert response.json() == {"code": "WORKFLOW_NOT_FOUND", "message": "工作流不存在"}


def test_dependencies_纯函数逐格() -> None:
    """`extractWorkflowModelDependencies` **直接调函数**逐格钉：

    - 必填两格：`name` / `directory` 各自 `typeof string` ＋ trim 后非空，**缺一即跳过**；
    - 可选三格：`url` / `hash` / `hash_type` 各自 string ＋ trim 非空才带上（且值取 **trim 后**）；
    - 去重键＝`` `${directory}\\0${name}` ``（**先到的那个赢**，可选格不参与比较）；
    - `properties.models` 不是数组 ⇒ 跳过该节点；节点不是对象 ⇒ 跳过。
    """
    graph = {
        "nodes": [
            {
                "properties": {
                    "models": [
                        {"name": " a.safetensors ", "directory": "checkpoints"},
                        {"name": "a.safetensors", "directory": "checkpoints", "url": " u "},
                        {"name": "  ", "directory": "loras"},
                        {"name": "b.safetensors"},
                        {"directory": "loras"},
                        {"name": "c.pt", "directory": " loras ", "hash": " h ", "hash_type": " sha "},
                        {"name": "d.pt", "directory": "loras", "url": 7},
                        {"name": "e.pt", "directory": "loras", "hash": "   "},
                        "junk",
                    ]
                }
            },
            {"properties": {"models": "not-an-array"}},
            "not-a-record",
            {"properties": {"models": [{"name": "f.pt", "directory": "loras"}]}},
            {"models": [{"name": "g.pt", "directory": "loras"}]},
        ]
    }
    assert comfyui_workflows._extract_model_dependencies(graph) == [
        {"name": "a.safetensors", "directory": "checkpoints"},
        {"name": "c.pt", "directory": "loras", "hash": "h", "hash_type": "sha"},
        # `url` 不是 string（`7`）⇒ 只是**这一格**不带，条目本身照收
        # （`... ? {url} : {}`——可选格缺席不等于整条跳过）。
        {"name": "d.pt", "directory": "loras"},
        # `hash` 全是空白 ⇒ trim 后为空 ⇒ 同"没带"。
        {"name": "e.pt", "directory": "loras"},
        {"name": "f.pt", "directory": "loras"},
    ]
    # 非对象 / 缺 `nodes` 键 ⇒ 空表（`detail.graph ?? {}` 那一格）。
    assert comfyui_workflows._extract_model_dependencies({}) == []
    assert comfyui_workflows._extract_model_dependencies({"nodes": "nope"}) == []


# ── `PUT /api/comfyui/workflows/{workflow_id}/executable` ───────────


def test_executable_路径常量就是那个字面量() -> None:
    assert (
        comfyui_workflows.WORKFLOW_EXECUTABLE_PATH
        == "/api/comfyui/workflows/{workflow_id}/executable"
    )
    assert EXECUTABLE_LITERAL == "/api/comfyui/workflows/{workflow_id}/executable"


def test_executable_200_快照六键_键序_与落盘(
    client: TestClient, workflow_dir: Path
) -> None:
    """200 ＋ `{workflow_id, saved}`；快照落 `<库根>/executable/<id>.json`，六键与键序照
    快照六键与键序；`source_sha256` 取**库内当前版**的规范 JSON sha（我方唯一那套判据）。"""
    _workflow(workflow_dir, "w")
    output = {"3": {"class_type": "KSampler", "inputs": {"steps": 20}}}
    workflow_body = {"3": {"class_type": "KSampler", "inputs": {"steps": 20}}}
    response = client.put(
        "/api/comfyui/workflows/w/executable",
        json={"output": output, "workflow": workflow_body},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"workflow_id": "w", "saved": True}
    snapshot = json.loads((workflow_dir / "executable" / "w.json").read_text(encoding="utf-8"))
    assert list(snapshot) == SNAPSHOT_KEYS
    assert snapshot["schema_version"] == 1
    assert snapshot["workflow_id"] == "w"
    assert isinstance(snapshot["updated_at"], int)
    assert snapshot["source_sha256"] == expected_source_sha256(_API)
    assert len(snapshot["source_sha256"]) == 64
    assert snapshot["output"] == output
    assert snapshot["workflow"] == workflow_body


def test_executable_源_sha256_取库内那一份_不是请求体那一份(
    client: TestClient, workflow_dir: Path
) -> None:
    """快照的 `source_sha256` ＝**库内当前版**（对应的是 `sha256File(<工作流文件>)`，
    **不是**请求体里那份 `workflow`。

    ★ 这条钉的是取值来源：把 `_source_sha256(workflow.api)` 换成
    `_source_sha256(raw_graph)`，同类用例全绿——旧语料的请求体与盘上本体**同值**
    （都是 `_API`），两个量分不开）。这一条**故意让两者不同值**：盘上 `steps=20`、
    请求体 `steps=30` ⇒ 改坏就红在下面两句上。
    """
    _workflow(workflow_dir, "w")  # 盘上：_API（steps 20）
    request_workflow = {"3": {"class_type": "KSampler", "inputs": {"steps": 30}}}
    response = client.put(
        "/api/comfyui/workflows/w/executable",
        json={"output": {"3": {"class_type": "KSampler"}}, "workflow": request_workflow},
    )
    assert response.status_code == 200, response.text
    snapshot = json.loads((workflow_dir / "executable" / "w.json").read_text(encoding="utf-8"))
    # 快照的 `workflow` 那一格**是**请求体（既有语义），而 sha **是**盘上那份的。
    assert snapshot["workflow"] == request_workflow
    assert snapshot["source_sha256"] == expected_source_sha256(_API)
    assert snapshot["source_sha256"] != expected_source_sha256(request_workflow)


def test_executable_output_两格_400_逐字(
    client: TestClient, workflow_dir: Path
) -> None:
    """`requireRecord(request?.output,"output")` ⇒ `output must be a JSON object`；
    空表 ⇒ `output must contain at least one executable node`（两句都原样）。"""
    _workflow(workflow_dir, "w")
    for output, message in (
        (None, "output must be a JSON object"),
        ("x", "output must be a JSON object"),
        ({}, "output must contain at least one executable node"),
    ):
        response = client.put(
            "/api/comfyui/workflows/w/executable",
            json={"output": output, "workflow": _API},
        )
        assert response.status_code == 400, (output, response.text)
        assert response.json() == {
            "code": "INVALID_WORKFLOW_EXECUTABLE",
            "message": message,
        }, output
    assert not (workflow_dir / "executable").exists()


def test_executable_workflow_形状不过_400(
    client: TestClient, workflow_dir: Path
) -> None:
    """`workflow` 不是对象 ⇒ `workflow must be a JSON object`；不是提交格式（界面格式 /
    成员缺 `class_type`）⇒ 本边界那句（另一处查的是界面格式的 `nodes`/`links` 数组，
    我方那两格由库层闸代劳——登记）。"""
    _workflow(workflow_dir, "w")
    missing = client.put(
        "/api/comfyui/workflows/w/executable", json={"output": {"3": {}}}
    )
    assert missing.status_code == 400, missing.text
    assert missing.json()["message"] == "workflow must be a JSON object"
    for bad in ({"nodes": [], "links": []}, {"3": {"inputs": {}}}):
        response = client.put(
            "/api/comfyui/workflows/w/executable", json={"output": {"3": {}}, "workflow": bad}
        )
        assert response.status_code == 400, (bad, response.text)
        assert response.json()["code"] == "INVALID_WORKFLOW_EXECUTABLE"


def test_executable_工作流不在_400_Workflow_not_found(
    client: TestClient, workflow_dir: Path
) -> None:
    """源工作流必须在（`getWorkflow` 查无 ⇒ 控制器折 400）——**400 不是 404**。"""
    response = client.put(
        "/api/comfyui/workflows/nope/executable",
        json={"output": {"3": {}}, "workflow": _API},
    )
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_WORKFLOW_EXECUTABLE",
        "message": "工作流不存在",
    }


def test_executable_超_16MB_回_400_带那个数(
    client: TestClient, workflow_dir: Path
) -> None:
    """`Buffer.byteLength(JSON.stringify(snapshot)) > 16*1024*1024` ⇒ 400，句里带那个数。
    落盘那一步**一个字节都不写**。"""
    _workflow(workflow_dir, "w")
    huge = {"3": {"class_type": "KSampler", "inputs": {"pad": "x" * (17 * 1024 * 1024)}}}
    response = client.put(
        "/api/comfyui/workflows/w/executable",
        json={"output": {"3": {}}, "workflow": huge},
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "Executable snapshot exceeds 16777216 bytes"
    assert not (workflow_dir / "executable").exists()


# ── `PUT /api/comfyui/workflows/{workflow_id}/editable` ────────────


def test_editable_路径常量就是那个字面量() -> None:
    assert (
        comfyui_workflows.WORKFLOW_EDITABLE_PATH
        == "/api/comfyui/workflows/{workflow_id}/editable"
    )
    assert EDITABLE_LITERAL == "/api/comfyui/workflows/{workflow_id}/editable"


def _editable_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "expected_source_sha256": "",
        "output": {"3": {"class_type": "KSampler", "inputs": {"steps": 20}}},
        "workflow": {"3": {"class_type": "KSampler", "inputs": {"steps": 30}}},
    }
    body.update(overrides)
    return body


def test_editable_200_写回库内_回体三键(client: TestClient, workflow_dir: Path) -> None:
    """CAS 过了 ⇒ 用请求里那份 `workflow` **换掉库内本体**，回 `{workflow_id, saved, node_refs}`。"""
    _workflow(workflow_dir, "w")
    sha = expected_source_sha256(_API)
    new_api = {"3": {"class_type": "KSampler", "inputs": {"steps": 30}}}
    response = client.put(
        "/api/comfyui/workflows/w/editable",
        json=_editable_body(expected_source_sha256=sha, workflow=new_api, node_refs={"a": "3"}),
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "workflow_id": "w",
        "saved": True,
        "node_refs": {"a": "3"},
    }
    assert json.loads((workflow_dir / "w.json").read_text(encoding="utf-8")) == new_api


def test_editable_sha_形状不过_400_逐字(client: TestClient, workflow_dir: Path) -> None:
    """`typeof !== "string"` 或 `/^[a-f0-9]{64}$/` 不过 ⇒ 400 `expected_source_sha256 无效`
    ——**大小写敏感**（大写 hex 也不算），且这一闸先于 CAS 与 output。"""
    _workflow(workflow_dir, "w")
    for bad in (None, 1, "", "AB" * 32, "a" * 63, "g" * 64):
        body = _editable_body(output={}, workflow={}, expected_source_sha256=bad)
        response = client.put("/api/comfyui/workflows/w/editable", json=body)
        assert response.status_code == 400, (bad, response.text)
        assert response.json() == {
            "code": "INVALID_WORKFLOW_EDITABLE",
            "message": "expected_source_sha256 无效",
        }, bad


def test_editable_CAS_不符_400_逐字(client: TestClient, workflow_dir: Path) -> None:
    """sha 形状对、但与库内当前版对不上 ⇒ 400 那一句；
    **一个字节都不写**。"""
    _workflow(workflow_dir, "w")
    body = _editable_body(expected_source_sha256="0" * 64)
    response = client.put("/api/comfyui/workflows/w/editable", json=body)
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_WORKFLOW_EDITABLE",
        "message": (
            "The workflow changed while Agent was editing it. Read it again before saving"
        ),
    }
    assert json.loads((workflow_dir / "w.json").read_text(encoding="utf-8")) == _API


def test_editable_output_与_workflow_两族_400(client: TestClient, workflow_dir: Path) -> None:
    """CAS 之后的次序：output 记录 → 非空 → workflow 形态。"""
    _workflow(workflow_dir, "w")
    sha = expected_source_sha256(_API)
    response = client.put(
        "/api/comfyui/workflows/w/editable",
        json=_editable_body(expected_source_sha256=sha, output={}),
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "output must contain at least one executable node"
    response = client.put(
        "/api/comfyui/workflows/w/editable",
        json=_editable_body(expected_source_sha256=sha, workflow={"nodes": []}),
    )
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_WORKFLOW_EDITABLE"


def test_editable_node_refs_三族_400_逐字(client: TestClient, workflow_dir: Path) -> None:
    """`normalizeNodeRefs`：显式 `null`/非对象 ⇒ `node_refs must be a
    JSON object`；>100 条 ⇒ `node_refs 过大`；逐条 key/nodeId 非空且 ≤200
    ⇒ 否则 `node_refs 中存在无效条目`。"""
    _workflow(workflow_dir, "w")
    sha = expected_source_sha256(_API)
    for node_refs, message in (
        (None, "node_refs must be a JSON object"),
        (["a"], "node_refs must be a JSON object"),
        ({f"k{i}": "3" for i in range(101)}, "node_refs 过大"),
        ({"": "3"}, "node_refs 中存在无效条目"),
        ({"a": ""}, "node_refs 中存在无效条目"),
        ({"a": 3}, "node_refs 中存在无效条目"),
        ({"a": "x" * 201}, "node_refs 中存在无效条目"),
        ({"k" * 201: "3"}, "node_refs 中存在无效条目"),
    ):
        response = client.put(
            "/api/comfyui/workflows/w/editable",
            json=_editable_body(expected_source_sha256=sha, node_refs=node_refs),
        )
        assert response.status_code == 400, (node_refs, response.text)
        assert response.json()["message"] == message, node_refs


def test_editable_node_refs_缺键_归一成空表(client: TestClient, workflow_dir: Path) -> None:
    """`value === void 0` ⇒ `{}`——**缺键**与显式 `null` **不是**同一格。"""
    _workflow(workflow_dir, "w")
    sha = expected_source_sha256(_API)
    body = _editable_body(expected_source_sha256=sha)
    body.pop("node_refs", None)
    response = client.put("/api/comfyui/workflows/w/editable", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["node_refs"] == {}


def test_editable_超_5MB_回_400_带那个数(client: TestClient, workflow_dir: Path) -> None:
    """`JSON.stringify(workflow)` 的 UTF-8 字节 > 5*1024*1024 ⇒ 400，句里带那个数
    库内那份**不被换掉**。"""
    _workflow(workflow_dir, "w")
    sha = expected_source_sha256(_API)
    big = {"3": {"class_type": "KSampler", "inputs": {"pad": "x" * (5 * 1024 * 1024)}}}
    response = client.put(
        "/api/comfyui/workflows/w/editable",
        json=_editable_body(expected_source_sha256=sha, workflow=big),
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "Workflow exceeds 5242880 bytes"
    assert json.loads((workflow_dir / "w.json").read_text(encoding="utf-8")) == _API


def test_editable_工作流不在_400_workflow_does_not_exist(
    client: TestClient, workflow_dir: Path
) -> None:
    """源工作流不在 ⇒ 与同族的 `edit` **同码同文**（400 `workflow does not exist`）。"""
    response = client.put(
        "/api/comfyui/workflows/nope/editable",
        json=_editable_body(expected_source_sha256="0" * 64),
    )
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "WORKFLOW_DOES_NOT_EXIST",
        "message": "workflow does not exist",
    }


# ── 哨兵：孤代理体 ─────────────────────────────────────────────
#
# 现状（本机实测）：带孤代理的**合法 JSON 体**
# （手写 `\ud800` 转义；`httpx` 的 `json=` 发不出这种体——它自己 encode 时就抛
# `UnicodeEncodeError`，必须走 `content=`）⇒ 两条路由都是框架级 **500
# `Internal Server Error`**：`_serialized_utf8_bytes` 直接
# `json.dumps(..., ensure_ascii=False).encode("utf-8")`，这条调用在 try 之外。
#
# 期望是 ES2019 **well-formed** 的 `JSON.stringify`（孤代理转义成 `\ud800`）⇒
# 正常计字节、正常落盘（同文件既有处置同类做法：`workflow_draft_params.py` 的
# `backslashreplace`；本文件 `_json_response` 也走同一手）。
#
# **要不要改行为＝口径判断，本包不动行为**；写成
# **假设失效会红的哨兵**：
#   - **守什么**：这条缺口的存在（"孤代理体会 500"这个假设）；
#   - **谁在那一刻收掉**：把闸与写两处换成 well-formed 转义（`backslashreplace`
#     或等价）的人——那一刻这两条会 **XPASS**，`strict=True` 当场判红；
#   - **收掉时的判据**（按引用不按子串）：`_serialized_utf8_bytes` 与
#     `_write_json_atomically` 里 `json.dumps(...)` 的编码参数不再是严格 `utf-8`；
#     届时摘掉这两个标记、让下面 200 ＋ 转义落盘成为常驻硬钉子
#     （同族同类做法：`tests/server/test_app.py` 那组 `_原语_body_缺strict闸`）。
_孤代理体_两条路由今天会500 = pytest.mark.xfail(
    strict=True,
    reason=(
        "well-formed JSON.stringify 输入 ⇒ 200 ＋ 转义落盘；我方 _serialized_utf8_bytes "
        "严格 utf-8 编码、且在 try 之外 ⇒ 500（实测 2026-10-03 07:32:36）。"
        "改好后本标记会 XPASS，届时摘标记、让 200 成为常驻断言。"
    ),
)


def _lone_surrogate_body(*, include_sha: bool) -> bytes:
    """手写原始字节的体：`workflow` 里带孤代理转义 `\\ud800`（editable 版多带 CAS sha）。"""
    fields: dict[str, str] = {
        "output": '{"3":{"class_type":"KSampler"}}',
        "workflow": '{"3":{"class_type":"KSampler","inputs":{"title":"\\ud800"}}}',
    }
    if include_sha:
        fields["expected_source_sha256"] = json.dumps(expected_source_sha256(_API))
    return (
        "{" + ",".join(f"{json.dumps(key)}:{value}" for key, value in fields.items()) + "}"
    ).encode("utf-8")


@_孤代理体_两条路由今天会500
def test_孤代理体_executable_应_200_并转义落盘(
    client: TestClient, workflow_dir: Path
) -> None:
    """守什么/谁收/收时判据见上面那个 `xfail` 标记块（断言写的是 well-formed 转义口径）。"""
    _workflow(workflow_dir, "w")
    response = client.put(
        "/api/comfyui/workflows/w/executable",
        content=_lone_surrogate_body(include_sha=False),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 200, response.text
    snapshot = json.loads((workflow_dir / "executable" / "w.json").read_text(encoding="utf-8"))
    # 转义落盘 ⇒ 读回来是那个孤代理本身（JS 那一跳的往返语义）。
    assert snapshot["workflow"]["3"]["inputs"]["title"] == "\ud800"


@_孤代理体_两条路由今天会500
def test_孤代理体_editable_应_200_并转义落盘(
    client: TestClient, workflow_dir: Path
) -> None:
    """CAS 过期数先过（sha 取盘上那份）⇒ 走到尺寸闸那一格；其余同上。"""
    _workflow(workflow_dir, "w")
    response = client.put(
        "/api/comfyui/workflows/w/editable",
        content=_lone_surrogate_body(include_sha=True),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 200, response.text
    landed = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert landed["3"]["inputs"]["title"] == "\ud800"


# ══════════════════════════════════════════════════════════════════════
# 提示词同写：agent 改提示词 ⇒ 同写节点 `data.prompt`
#
# 判据三条：①只认**该 workflow 货单**（`<id>.manifest.json` 的 `params.prompt`）
# 声明的落点；②op 值必须是 str；③多条命中取**最后一条**。反例四格：非货单落点／无货单／
# 货单没声明 prompt／非 str 值。写只走**既有唯一写口** `Canvas.patch_node_data`
# （同模块同名的既有写路；不新造写路）；同写这一腿失败**只 warned 记日志**、
# 不改判"库文件已保存成功"的请求（不变量 c）。
# ══════════════════════════════════════════════════════════════════════

import logging  # noqa: E402 —— 本节自带的小件（本文件同类做法：段内 import，见 `import hashlib`）
from canvas.service import Canvas  # noqa: E402
from canvas.vault_store import VaultStore  # noqa: E402

EDIT_URL = "/api/comfyui/workflows/edit"

# 提示词工作流的提交格式：`140:131` 就是货单声明的那个落点（形状照 h3_t2v 那一族）。
_PROMPT_API: dict[str, Any] = {
    "140:131": {"class_type": "KSampler", "inputs": {"steps": 20, "prompt": "旧值"}},
}
# 货单：`params.prompt` 单点写法（与 `comfyui-workflows/h3_t2v.manifest.json` 同形）。
_PROMPT_MANIFEST: dict[str, Any] = {
    "title": "提示词工作流",
    "media_type": "video",
    "params": {"prompt": {"node": "140:131", "input": "prompt"}},
}


def _prompt_op(value: Any) -> dict[str, Any]:
    """货单落点上的 `set_node_parameter`（node_id/parameter 与货单声明完全对齐）。"""
    return {
        "type": "set_node_parameter",
        "node_id": "140:131",
        "parameter": "prompt",
        "value": value,
    }


def _seed_canvas(canvas_path: Path, nodes: list[dict[str, Any]]) -> None:
    """把画布写到盘上（服务冷加载它）——信封与绑定族同形（version/mode/edges）。"""
    canvas_path.write_text(
        json.dumps(
            {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _bound_node(node_id: str, workflow_id: str, **data: Any) -> dict[str, Any]:
    """绑定本地工作流的插件卡（读三格闸：`type=="file"`＋`pluginId=="comfyui"`＋`currentWorkflowId`）。"""
    return {
        "id": node_id,
        "type": "file",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "size": {"width": 820, "height": 480},
        "data": {"pluginId": "comfyui", "currentWorkflowId": workflow_id, **data},
    }


def _canvas_node_data(canvas_path: Path, node_id: str) -> dict[str, Any]:
    """盘上那份画布里该节点的 `data`（**盘**是权威——服务内存缓存不算证据）。"""
    doc = json.loads(canvas_path.read_text(encoding="utf-8"))
    node = next(entry for entry in doc["nodes"] if entry.get("id") == node_id)
    return node.get("data") or {}


@pytest.fixture
def canvas_path(tmp_path: Path) -> Path:
    return tmp_path / "canvas.json"


@pytest.fixture
def canvas_client(
    tmp_path: Path, canvas_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    """裸 `FastAPI()` ＋ 真 router ＋ 真 `Canvas`（`source_node_id` 支要它）。"""
    monkeypatch.setenv("STARDUST_PLUGIN_DATA_DIR", str(tmp_path / "plugin-data"))
    VaultStore.open(tmp_path).close()
    app = FastAPI()
    app.include_router(comfyui_workflows_router)
    app.state.canvas_service = Canvas(canvas_path)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_b5_正例_货单落点_同写卡面(
    canvas_client: TestClient, canvas_path: Path, workflow_dir: Path, machine: Any
) -> None:
    """★ 正例的内核：agent 经 `source_node_id` 改货单声明的提示词 ⇒
    ①库内文件该格变更；②**节点 `data.prompt` 同值**（卡面读的就是它）；③回体**零变化**。"""
    _workflow(workflow_dir, "w", api=_PROMPT_API, manifest=_PROMPT_MANIFEST)
    _seed_canvas(canvas_path, [_bound_node("node-1", "w")])
    response = canvas_client.post(
        EDIT_URL,
        json={"source_node_id": "node-1", "operations": [_prompt_op("新的一句")]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # 回体零变化：键与键序＝既有那一份（source_node_id 支六键）。
    assert list(body.keys()) == [
        "saved",
        "workflow_id",
        "source_node_id",
        "source_sha256",
        "operations_applied",
        "issues",
    ]
    assert body["issues"] == []
    on_disk = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert on_disk["140:131"]["inputs"]["prompt"] == "新的一句"
    assert _canvas_node_data(canvas_path, "node-1")["prompt"] == "新的一句"


def test_b5_反例_非货单落点不写_探针是str值(
    canvas_client: TestClient, canvas_path: Path, workflow_dir: Path, machine: Any
) -> None:
    """反例①：动的**不是**货单声明的落点 ⇒ 文件照改、**卡面一格不写**。

    ★ 探针是**非货单参数上的 str 值**（`negative_prompt="…"`）——这是**判据①（落点）的
    判别格**：摘掉"落点完全命中"那一跳，本用例必红（值够格、只差落点）。
    旧探针（`steps=33`，非 str）被 str 闸冗余解释、对判据①**零牙**——按新证据改钉
    （说得出"改坏了它会红"的才是牙）。"""
    _workflow(workflow_dir, "w", api=_PROMPT_API, manifest=_PROMPT_MANIFEST)
    _seed_canvas(canvas_path, [_bound_node("node-1", "w")])
    response = canvas_client.post(
        EDIT_URL,
        json={
            "source_node_id": "node-1",
            "operations": [
                {
                    "type": "set_node_parameter",
                    "node_id": "140:131",
                    "parameter": "negative_prompt",
                    "value": "这段不该进卡面（非货单落点）",
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    on_disk = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert on_disk["140:131"]["inputs"]["negative_prompt"] == "这段不该进卡面（非货单落点）"
    assert "prompt" not in _canvas_node_data(canvas_path, "node-1")


def test_b5_反例_无货单_不写卡面(
    canvas_client: TestClient, canvas_path: Path, workflow_dir: Path, machine: Any
) -> None:
    """反例②：工作流**没有货单** ⇒ 哪怕 op 打的正是 `140:131.prompt` 也不双写
    （判据只认"货单声明"——没有声明就没有落点可言）。"""
    _workflow(workflow_dir, "w", api=_PROMPT_API)  # manifest 不给
    _seed_canvas(canvas_path, [_bound_node("node-1", "w")])
    response = canvas_client.post(
        EDIT_URL,
        json={"source_node_id": "node-1", "operations": [_prompt_op("新的一句")]},
    )
    assert response.status_code == 200, response.text
    on_disk = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert on_disk["140:131"]["inputs"]["prompt"] == "新的一句"
    assert "prompt" not in _canvas_node_data(canvas_path, "node-1")


def test_b5_反例_货单未声明prompt_不写卡面(
    canvas_client: TestClient, canvas_path: Path, workflow_dir: Path, machine: Any
) -> None:
    """反例③：货单在、但 `params` 里**没有** `prompt` 声明 ⇒ 不双写。"""
    _workflow(workflow_dir, "w", api=_PROMPT_API, manifest={"title": "只有名字"})
    _seed_canvas(canvas_path, [_bound_node("node-1", "w")])
    response = canvas_client.post(
        EDIT_URL,
        json={"source_node_id": "node-1", "operations": [_prompt_op("新的一句")]},
    )
    assert response.status_code == 200, response.text
    assert "prompt" not in _canvas_node_data(canvas_path, "node-1")


def test_b5_多条命中_取最后一条(
    canvas_client: TestClient, canvas_path: Path, workflow_dir: Path, machine: Any
) -> None:
    """判据③：多条命中 ⇒ **最后一条**（与 ops 顺序应用同序：后写覆盖前写）。"""
    _workflow(workflow_dir, "w", api=_PROMPT_API, manifest=_PROMPT_MANIFEST)
    _seed_canvas(canvas_path, [_bound_node("node-1", "w")])
    response = canvas_client.post(
        EDIT_URL,
        json={
            "source_node_id": "node-1",
            "operations": [_prompt_op("第一句"), _prompt_op("第二句")],
        },
    )
    assert response.status_code == 200, response.text
    on_disk = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert on_disk["140:131"]["inputs"]["prompt"] == "第二句"
    assert _canvas_node_data(canvas_path, "node-1")["prompt"] == "第二句"


def test_b5_反例_非str值_不写卡面(
    canvas_client: TestClient, canvas_path: Path, workflow_dir: Path, machine: Any
) -> None:
    """判据②：值不是 str（`123`）⇒ 不双写（`data.prompt` 读侧只认字符串——
    把 `123` 写进那一格是另一种静默）。"""
    _workflow(workflow_dir, "w", api=_PROMPT_API, manifest=_PROMPT_MANIFEST)
    _seed_canvas(canvas_path, [_bound_node("node-1", "w")])
    response = canvas_client.post(
        EDIT_URL,
        json={"source_node_id": "node-1", "operations": [_prompt_op(123)]},
    )
    assert response.status_code == 200, response.text
    on_disk = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert on_disk["140:131"]["inputs"]["prompt"] == 123
    assert "prompt" not in _canvas_node_data(canvas_path, "node-1")


def test_b5_反例_最后一条非str_整体不写(
    canvas_client: TestClient, canvas_path: Path, workflow_dir: Path, machine: Any
) -> None:
    """判据②＋③交叉：先 str 后非 str ⇒ 最后一条非 str ⇒ **不写**（不拿更早那条 str 顶上——
    它与文件里最终落的值不是一回事）。"""
    _workflow(workflow_dir, "w", api=_PROMPT_API, manifest=_PROMPT_MANIFEST)
    _seed_canvas(canvas_path, [_bound_node("node-1", "w")])
    response = canvas_client.post(
        EDIT_URL,
        json={
            "source_node_id": "node-1",
            "operations": [_prompt_op("第一句"), _prompt_op(1)],
        },
    )
    assert response.status_code == 200, response.text
    on_disk = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert on_disk["140:131"]["inputs"]["prompt"] == 1
    assert "prompt" not in _canvas_node_data(canvas_path, "node-1")


def test_b5_workflow_id支_今天不双写_哨兵(
    canvas_client: TestClient, canvas_path: Path, workflow_dir: Path, machine: Any
) -> None:
    """**哨兵（登记缺口）**：`workflow_id` 支（不带 `source_node_id`）今天
    **不双写**。守什么＝"卡面与库文件同值"（目标不变量）在 workflow_id 支暂不成立；
    谁收＝将来开"workflow_id 支覆盖"的包（须先定 0/多绑定节点谁接口径，已登记）；
    收时判据＝把本用例改成断言卡面同值（另加"两个绑定节点"那一格）。"""
    _workflow(workflow_dir, "w", api=_PROMPT_API, manifest=_PROMPT_MANIFEST)
    _seed_canvas(canvas_path, [_bound_node("node-1", "w", prompt="卡面旧值")])
    response = canvas_client.post(
        EDIT_URL,
        json={"workflow_id": "w", "operations": [_prompt_op("换了")]},
    )
    assert response.status_code == 200, response.text
    on_disk = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert on_disk["140:131"]["inputs"]["prompt"] == "换了"
    assert _canvas_node_data(canvas_path, "node-1")["prompt"] == "卡面旧值"


def test_b5_patch腿失败_只警告_请求仍200(
    canvas_client: TestClient,
    canvas_path: Path,
    workflow_dir: Path,
    machine: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """不变量 c：同写这一腿失败（写口回 `False`／抛）⇒ **请求仍 200 `saved`**、库文件已写、
    **有 warning 日志**——工作流文件已保存成功，不因这一腿把整件事改判失败。"""
    _workflow(workflow_dir, "w", api=_PROMPT_API, manifest=_PROMPT_MANIFEST)
    _seed_canvas(canvas_path, [_bound_node("node-1", "w")])

    async def _refuse(node_id: str, plugin_id: str, patch: Any, **kwargs: Any) -> bool:
        return False

    monkeypatch.setattr(Canvas, "patch_node_data", _refuse)
    with caplog.at_level(logging.WARNING):
        response = canvas_client.post(
            EDIT_URL,
            json={"source_node_id": "node-1", "operations": [_prompt_op("新的一句")]},
        )
    assert response.status_code == 200, response.text
    assert response.json()["saved"] is True
    on_disk = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert on_disk["140:131"]["inputs"]["prompt"] == "新的一句"
    assert "prompt" not in _canvas_node_data(canvas_path, "node-1")
    assert any(
        "提示词同写" in record.getMessage() for record in caplog.records
    ), [record.getMessage() for record in caplog.records]

    async def _boom(node_id: str, plugin_id: str, patch: Any, **kwargs: Any) -> bool:
        raise RuntimeError("probe: patch leg exploded")

    caplog.clear()
    monkeypatch.setattr(Canvas, "patch_node_data", _boom)
    with caplog.at_level(logging.WARNING):
        response2 = canvas_client.post(
            EDIT_URL,
            json={"source_node_id": "node-1", "operations": [_prompt_op("又新的一句")]},
        )
    assert response2.status_code == 200, response2.text
    assert response2.json()["saved"] is True
    assert any("提示词同写" in record.getMessage() for record in caplog.records), [
        record.getMessage() for record in caplog.records
    ]


# ── 重名退避上界的**单一源头**在库层 ──────────────────────────────


def test_重名退避上界常量只有库层一份() -> None:
    """路由不再自持 `MAX_UNIQUE_WORKFLOW_INDEX` 副本，直接借库层那一份。

    Why 值得一条结构测试：同名同值常量的两份定义在**行为上永远一致**，
    行为测试（导入 200/`w-1`）看不见第二份——只有源码/身份断言能钉住"只有一份"。
    """
    import inspect as inspect_module

    from engines.workflow_library import (
        MAX_UNIQUE_WORKFLOW_INDEX as library_unique_limit,
    )

    source = inspect_module.getsource(comfyui_workflows)
    assert "MAX_UNIQUE_WORKFLOW_INDEX: Final" not in source, (
        "路由层又自持了一份 MAX_UNIQUE_WORKFLOW_INDEX 定义——D-08 的双权威回归了；"
        "请改成 from engines.workflow_library import MAX_UNIQUE_WORKFLOW_INDEX"
    )
    assert comfyui_workflows.MAX_UNIQUE_WORKFLOW_INDEX is library_unique_limit, (
        "路由层的 MAX_UNIQUE_WORKFLOW_INDEX 不是库层那一份——D-08 要求单一源头"
    )


# ── 阻塞 I/O：盘上读必须落在线程池，不得压事件循环 ──────────────────────


def test_名单与覆盖的盘读不在事件循环线程上(
    workflow_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """清单路由读名单/覆盖两份文件时，必须在线程池里跑（`asyncio.to_thread`）。

    Why 值得一条线程级测试：这两处读的是**盘**，压事件循环会让同一循环里的所有请求
    一起等。行为测试（200／字段）看不见"在哪条线程上读"，只有记 `threading.get_ident()`
    才钉得住：读时记录的 ident 必须**不等于**事件循环线程的 ident。

    ★ 事件循环线程的 ident 由同一个 app 里一条探针路由取：`TestClient` 把 ASGI 应用
    放在自己的 portal 线程跑事件循环，探针路由体就在那条线程上执行。
    """
    _workflow(workflow_dir, "w")

    read_idents: dict[str, int] = {}
    real_read_disabled = comfyui_workflows.read_agent_disabled_workflow_ids
    real_read_overrides = comfyui_workflows.read_workflow_display_metadata

    def _recording_read_disabled() -> frozenset[str] | None:
        read_idents["disabled"] = threading.get_ident()
        return real_read_disabled()

    def _recording_read_overrides() -> dict[str, dict[str, str]]:
        read_idents["overrides"] = threading.get_ident()
        return real_read_overrides()

    monkeypatch.setattr(
        comfyui_workflows, "read_agent_disabled_workflow_ids", _recording_read_disabled
    )
    monkeypatch.setattr(
        comfyui_workflows, "read_workflow_display_metadata", _recording_read_overrides
    )

    app = FastAPI()
    app.include_router(comfyui_workflows_router)

    @app.get("/__probe/loop-thread")
    async def _loop_thread_probe() -> dict[str, int]:
        return {"ident": threading.get_ident()}

    with TestClient(app, raise_server_exceptions=False) as test_client:
        loop_ident = test_client.get("/__probe/loop-thread").json()["ident"]
        response = test_client.get(WORKFLOWS_URL)
        assert response.status_code == 200, response.text

    assert set(read_idents) == {"disabled", "overrides"}, read_idents
    assert read_idents["disabled"] != loop_ident, (
        "名单读取跑在事件循环线程上——`asyncio.to_thread` 被拿掉了？"
    )
    assert read_idents["overrides"] != loop_ident, (
        "显示覆盖读取跑在事件循环线程上——`asyncio.to_thread` 被拿掉了？"
    )


# ── 并发牙：名单的读—改—写必须串行（否则后写覆盖先写） ──────────────


async def test_并发禁用两个工作流不会丢失更新(
    workflow_dir: Path, hub_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两个并发 PATCH 各改一个 id，最终名单必须**同时**含两条。

    Why 这条牙：读—改—写拆成多次 `to_thread` 时，两个请求可以同时读到旧表、
    各自写回，后写覆盖先写（丢失更新）。这里让「读」在返回前睡 50ms，把两个
    请求的读窗口强行叠在一起——没有线程锁时必丢一条。
    """
    import asyncio
    import time

    import httpx

    _workflow(workflow_dir, "a")
    _workflow(workflow_dir, "b")

    real_read = comfyui_workflows.read_agent_disabled_workflow_ids

    def _slow_read() -> frozenset[str] | None:
        snapshot = real_read()
        # 先取快照再等：两个请求都拿着同一份旧表，才谈得上"后写覆盖先写"。
        time.sleep(0.05)
        return snapshot

    monkeypatch.setattr(
        comfyui_workflows, "read_agent_disabled_workflow_ids", _slow_read
    )

    app = FastAPI()
    app.include_router(comfyui_workflows_router)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as async_client:
        responses = await asyncio.gather(
            async_client.patch(_agent_access_url("a"), json={"enabled": False}),
            async_client.patch(_agent_access_url("b"), json={"enabled": False}),
        )

    assert [response.status_code for response in responses] == [200, 200], [
        response.text for response in responses
    ]
    stored = json.loads(
        (hub_data_dir / AGENT_ACCESS_FILE_NAME).read_text(encoding="utf-8")
    )
    assert stored == {"disabled_workflow_ids": ["a", "b"]}
