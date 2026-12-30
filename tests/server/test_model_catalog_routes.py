r"""模型目录口的线上契约：八条路由的外层形状、条数与取值。

| 代号 | 路由 | 外层形状 |
|---|---|---|
| **E-02** | `GET /api/models` | 对象 5 键 |
| **E-03** | `GET /api/v1/models/config` | 与 E-02 同一响应（字节级相同） |
| **E-04** | `GET /api/models/image` | 裸数组（当前区域可见条目，减四键，按显示序） |
| **E-05** | `GET /api/models/video` | 裸数组（当前区域可见条目，减四键，保持表序） |
| **E-06** | `GET /api/mention-models` | 裸数组（9 键条目，按 image → video → audio 分池） |
| **E-07** | `GET /api/v1/models/concurrency/limits` | `{items: [{model, total_concurrency}]}` |
| **E-08** | `POST /api/v1/models/concurrency/usage` | `{items: [{model, used_concurrency}]}`，201 |
| — | `GET /api/models/speech` | 裸数组（名册条目原样，不减键） |

`GET /api/models/music` 已撤除、不留：路由与谓词都从实现里摘掉，本文件里这条路由
只留常量 `MUSIC_MODELS_URL`（撤件守卫的靶子）与那条守卫本身
（`test_音乐目录已撤_路由表没有它_真_app_回_404`）。

## 期望值从哪来

期望值由本地名册四表（`src/canvas/model_registries.py` 的 `IMAGE_MODELS` /
`VIDEO_MODELS` / `AUDIO_MODELS` / `TEXT_MODELS`）与本仓常量算出，不调用被测函数
复述实现；出网的形状（减哪些键、拼哪些键、按什么排）逐条钉在用例里。

## 夹具与接线

`app.include_router(...)` 在夹具里：本文件只装本包 router。真 `create_app()` 上的
接线另有两条零夹具守卫（并发两条一条、语音一条），见本文件末节。
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.generation_sweep import GENERATION_QUEUE_DIR, GENERATION_QUEUE_FILE
from canvas.group_execution import MAX_LAYER_CONCURRENCY
from canvas.model_registries import (
    AUDIO_MODELS,
    IMAGE_MODELS,
    TEXT_MODELS,
    VIDEO_MODELS,
)
from canvas.placeholder_lifecycle import (
    IMAGE_MODEL_DISPLAY_ORDER,
    is_visible_in_region,
)
from server.app import create_app
from server.routers.model_catalog import (
    LOCAL_TOTAL_CONCURRENCY,
    SPEECH_MODELS_PATH,
    is_speech_model,
    speech_model_entries,
    router as model_catalog_router,
)

MODELS_URL = "/api/models"
MODELS_CONFIG_URL = "/api/v1/models/config"
IMAGE_MODELS_URL = "/api/models/image"
VIDEO_MODELS_URL = "/api/models/video"
MENTION_MODELS_URL = "/api/mention-models"

# 五条基础读表路径（不带查询串、不带路径参数）。
FIVE_PATHS = (
    MODELS_URL,
    MODELS_CONFIG_URL,
    IMAGE_MODELS_URL,
    VIDEO_MODELS_URL,
    MENTION_MODELS_URL,
)

# 两条并发口：GET 上限 ／ POST 占用（同一个 router）。
CONCURRENCY_LIMITS_URL = "/api/v1/models/concurrency/limits"
CONCURRENCY_USAGE_URL = "/api/v1/models/concurrency/usage"
CONCURRENCY_PATHS = (CONCURRENCY_LIMITS_URL, CONCURRENCY_USAGE_URL)
SEVEN_PATHS = FIVE_PATHS + CONCURRENCY_PATHS

# 语音目录路径。音乐目录已撤除、不留——`MUSIC_MODELS_URL` 只作撤件守卫的靶子，
# 实现里没有这条路径。
MUSIC_MODELS_URL = "/api/models/music"
SPEECH_MODELS_URL = "/api/models/speech"
DERIVED_AUDIO_PATHS = (SPEECH_MODELS_URL,)
EIGHT_PATHS = SEVEN_PATHS + DERIVED_AUDIO_PATHS

# 递归 null 扫描跑的路径：五条基础口 ＋ 语音口（语音口出的也是名册条目，一并扫）。
NULL_SCAN_PATHS = FIVE_PATHS + DERIVED_AUDIO_PATHS

# 图片/视频目录出网前删掉的四个键。
STRIPPED_KEYS = ("region", "seriesId", "publicToken", "selectionAliases")

# 提及目录条目的九个键，次序即响应里的键序。
MENTION_ENTRY_KEYS = [
    "id",
    "type",
    "display_name",
    "model_name",
    "mention_name",
    "description",
    "icon_url",
    "visibility",
    "series_id",
]

# 模型目录外层对象的五个键，次序即响应里的键序。
CATALOG_KEYS = [
    "imageModels",
    "videoModels",
    "audioModels",
    "textModels",
    "defaultTextModelId",
]

# 本地图片表在当前区域（domestic）可见的条目 id，按表序：
# 无 region 的 gpt-image-2 / midjourney-8.2 ＋ domestic 的 doubao-seedream / qwen-image；
# flux-2-pro 与 ideogram-v3 是 overseas，不出。显示序表里没有这些 id ⇒ 稳定排序不改序。
IMAGE_DOMESTIC_IDS = [
    "gpt-image-2",
    "midjourney-8.2",
    "doubao-seedream-4-5",
    "qwen-image",
]

VIDEO_DOMESTIC_IDS = [
    "MiniMax-H3",
    "MiniMax-H3-Max",
    "MiniMax-H3-Max-Turbo",
    "kling-video-o1",
    "kling-v3-omni-video",
    "seedance2.0",
    "wan2.5-i2v",
]

# 带 `hideInModelPicker` 标记的只有这一条：视频目录（E-05）出、提及目录（E-06）不出。
HIDDEN_IN_PICKER_IDS = ("wan2.5-i2v",)


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    """真 `create_app`，并在夹具里装上本包 router。"""
    app = create_app(tmp_path / "canvas.json")
    app.include_router(model_catalog_router)
    with TestClient(app) as test_client:
        yield test_client


def get_json(client: TestClient, url: str) -> Any:
    response = client.get(url)
    assert response.status_code == 200, (url, response.status_code, response.text)
    return response.json()


def entry_of(entries: list[dict[str, Any]], entry_id: str) -> dict[str, Any]:
    for entry in entries:
        if entry.get("id") == entry_id:
            return entry
    raise AssertionError(f"没有 id == {entry_id!r} 的条目（实际有 {[e.get('id') for e in entries]}）")


def registry_entry(table: list[dict[str, Any]], entry_id: str) -> dict[str, Any]:
    """名册表里那一条原样（比对"减了哪些键"时的基准——它不是被测接口的输出）。"""
    for entry in table:
        if entry.get("id") == entry_id:
            return entry
    raise AssertionError(f"名册里没有 id == {entry_id!r}")


# ── 一、注册形状（路径 / 方法 / 条数）────────────────────────────────


def test_八条路径与方法固定() -> None:
    """八条路径都是不带参数的完整路径（不带查询串、不带路径参数）。

    五条读表路径：`api/models`、`api/v1/models/config`、`api/models/image`、
    `api/models/video`、`api/mention-models`；两条并发口；一条语音口
    `api/models/speech`。
    """
    routes = list(model_catalog_router.routes)
    # 八条路径：五条读表 ＋ 两条并发口（GET 上限 / POST 占用）＋ 一条语音口。
    # 语音口与五条读表共用同一个 router 对象，免动 `app.py`。
    # 撤件守卫见本文件末节。
    assert sorted(route.path for route in routes) == sorted(EIGHT_PATHS)
    by_path = {route.path: route.methods for route in routes}
    assert all(by_path[path] == {"GET"} for path in FIVE_PATHS)
    assert by_path[CONCURRENCY_LIMITS_URL] == {"GET"}
    assert by_path[CONCURRENCY_USAGE_URL] == {"POST"}
    assert by_path[SPEECH_MODELS_URL] == {"GET"}
    # 八条全落在本文件里（一条都没借别的模块的处理器）。
    assert {route.endpoint.__module__ for route in routes} == {
        "server.routers.model_catalog"
    }


def test_五条都没有查询参数() -> None:
    """五条都没有查询串、没有路径参数（路由对象上的 query_params / path_params 全空）。"""
    for route in model_catalog_router.routes:
        assert route.dependant.query_params == [], route.path
        assert route.dependant.path_params == [], route.path


def test_五条都回_200(client: TestClient) -> None:
    """五条都是 GET，也没有显式状态码覆盖 ⇒ 全回 200。"""
    for url in FIVE_PATHS:
        response = client.get(url)
        assert response.status_code == 200, (url, response.status_code, response.text)


# ── 二、A 组：E-04 图片目录 ──────────────────────────────────────────


def test_图片目录_裸数组与单区域条目(client: TestClient) -> None:
    """E-04：裸数组；只出当前区域（`"domestic"`）可见的条目，减四键、按显示序排。

    可见条目 = domestic 2 条 ＋ 无 region 2 条 = **4 条**；overseas 的条目一条都不出。
    """
    body = get_json(client, IMAGE_MODELS_URL)
    assert isinstance(body, list), type(body)
    assert [entry["id"] for entry in body] == IMAGE_DOMESTIC_IDS


def test_图片目录_按显示序排序_合成表() -> None:
    """显示序：`IMAGE_MODEL_DISPLAY_ORDER` 里的 id 排最前，其余保持表序。

    真表当前没有 id 落在显示序表里（`IMAGE_MODEL_DISPLAY_ORDER` 只给 `g-image-2`
    排 0），出网读数上不可观测「有没有排序」——所以这条用**合成表**钉住排序那一步：
    把 `g-image-2` 放在表尾，它必须被排到最前。
    """
    from server.routers.model_catalog import image_models_for_region

    table = [{"id": "other"}, {"id": "g-image-2"}]
    result = image_models_for_region(table, "domestic")
    assert [entry["id"] for entry in result] == ["g-image-2", "other"]


def test_图片目录_条目等于本地表减四键(client: TestClient) -> None:
    """出网条目 = 本地名册条目减四个键：`region` / `seriesId` / `publicToken` /
    `selectionAliases`；`estimatedGenerationSeconds` 不在名单里 ⇒ 留着。

    `gpt-image-2` 占其中三个（`seriesId` / `publicToken` / `selectionAliases`），
    `region` 那一格由 `doubao-seedream-4-5` 单独验。
    """
    body = get_json(client, IMAGE_MODELS_URL)
    source = registry_entry(IMAGE_MODELS, "gpt-image-2")
    assert set(source) & set(STRIPPED_KEYS) == {
        "seriesId",
        "publicToken",
        "selectionAliases",
    }
    assert set(registry_entry(IMAGE_MODELS, "doubao-seedream-4-5")) & set(
        STRIPPED_KEYS
    ) == {"region", "seriesId"}

    expected = {
        key: value for key, value in source.items() if key not in STRIPPED_KEYS
    }
    assert entry_of(body, "gpt-image-2") == expected
    # 键序也照原表（`{...rest}` 不解构之外的键一个都不重排）。
    assert list(entry_of(body, "gpt-image-2")) == list(expected)


def test_图片目录_全表都没有那四个键也没有促销键(client: TestClient) -> None:
    """逐条检查：四个键一个都不出；本接口不返回促销信息，`promotion` 键也不出现。"""
    body = get_json(client, IMAGE_MODELS_URL)
    assert body
    for entry in body:
        assert not (set(entry) & set(STRIPPED_KEYS)), entry["id"]
        assert "promotion" not in entry, entry["id"]


# ── 三、A 组：E-05 视频目录 ──────────────────────────────────────────


def test_视频目录_裸数组与表序(client: TestClient) -> None:
    """E-05：裸数组；只出当前区域（`"domestic"`）可见的条目，减四键后按表序给出，
    **不排序**（与 E-04 的结构差异就在这一步）。

    可见条目 = 7 条 domestic / 无 region 条目；
    一条 overseas（`veo-3.1-generate-001`）不出。
    """
    body = get_json(client, VIDEO_MODELS_URL)
    assert isinstance(body, list), type(body)
    assert [entry["id"] for entry in body] == VIDEO_DOMESTIC_IDS


def test_视频目录_那一步排序在视频表上本来就不动序() -> None:
    """**边界**：E-05 与 E-04 的差异是"有没有排序那一步"，但它在视频表上不可观测——
    显示序表里只有 `g-image-2`，视频表 19 条没有这个 id ⇒ 全表同权，稳定排序不改序。

    ⇒ 这条差异在出网读数上不可观测；本文件能钉住的只有"出网序 == 名册表序"
    （上一条用例），钉不住"有没有调用那一步"。这条把那个边界钉在**数据**上：
    哪天有视频 id 进了那张表，它就红——那时"排不排"变成可观测，得回来补用例。
    """
    assert {entry["id"] for entry in VIDEO_MODELS} & set(IMAGE_MODEL_DISPLAY_ORDER) == set()


def test_视频目录_四个_void_0_键缺席(client: TestClient) -> None:
    """★ `MiniMax-H3-Max-Turbo` 的那四个键：值为 `None` 的键出网时**整个消失**，
    不许以 `null` 出现。

    本地名册把这四个键落成 `None`（全库正好这 4 处，另有
    `tests/canvas/test_model_registries.py` 的四条用例钉住）——出网序列化会把值为
    `None` 的键丢掉（`drop_undefined_keys`），所以这一格要看的是「**键在不在**」，
    不是「值是不是 `None`」。
    """
    body = get_json(client, VIDEO_MODELS_URL)
    turbo = entry_of(body, "MiniMax-H3-Max-Turbo")
    source = registry_entry(VIDEO_MODELS, "MiniMax-H3-Max-Turbo")
    # 基准面：名册那条**确实**带着这四个键（值 None）——否则这条用例是空转的。
    assert {k: v for k, v in source.items() if v is None} == {
        "max_video_refs": None,
        "max_audio_refs": None,
        "max_video_audio_refs": None,
        "referenceMediaLimits": None,
    }
    for key in ("max_video_refs", "max_audio_refs", "max_video_audio_refs", "referenceMediaLimits"):
        assert key not in turbo, (key, turbo[key])
    # 反面：同一条上没被 `void 0` 掉的键照旧在（免得"整条被清空"也能过）。
    assert turbo["max_refs"] == source["max_refs"] == 2
    assert "params" in turbo


def test_六条响应里一个_null_都没有(client: TestClient) -> None:
    """**同语义通查**：六条响应体里**任何一层**都不许出现 `null`。

    出网序列化把值为 `None` 的键整个丢掉（`drop_undefined_keys`），但值 `null` 本身
    仍可出现——这条递归到每一层验它没有。查的范围：E-02/E-03 的四组数组、
    E-04/E-05/E-06 与语音口四个裸数组（`NULL_SCAN_PATHS`），**递归到每一层**
    （`params` / `subtitle` / `referenceMediaLimits` 这些嵌套对象也算），
    另外带上 `defaultTextModelId` 那一格字符串。
    """
    nulls: list[str] = []

    def walk(node: Any, where: str) -> None:
        if node is None:
            nulls.append(where)
        elif isinstance(node, dict):
            for key, value in node.items():
                walk(value, f"{where}.{key}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{where}[{index}]")

    for url in NULL_SCAN_PATHS:
        walk(get_json(client, url), url)
    # 反面（免得"路径表被清空"也照绿）：扫描面里真的含那两条新口。
    assert set(DERIVED_AUDIO_PATHS) <= set(NULL_SCAN_PATHS)
    assert nulls == [], nulls


def test_视频目录_条目也减四键(client: TestClient) -> None:
    """`kling-video-o1` 带 `publicToken: "kling_o1"` 与 `seriesId` ⇒ 出网前被删。"""
    body = get_json(client, VIDEO_MODELS_URL)
    source = registry_entry(VIDEO_MODELS, "kling-video-o1")
    expected = {
        key: value for key, value in source.items() if key not in STRIPPED_KEYS
    }
    assert entry_of(body, "kling-video-o1") == expected


# ── 四、A 组：E-06 提及目录（与 E-05 的过滤差是重点）────────────────


def test_提及目录_三池顺序与条数(client: TestClient) -> None:
    """E-06：池顺序 **image → video → audio**；各池内部**保持表序**、池间不排序、
    **不减键**。

    当前区域口径下：4 ＋ (7 − 1 条 `hideInModelPicker`) ＋ 5 = **15 条**。
    """
    body = get_json(client, MENTION_MODELS_URL)
    assert isinstance(body, list), type(body)
    assert len(body) == 15
    assert [entry["type"] for entry in body] == ["image"] * 4 + ["video"] * 6 + ["audio"] * 5
    assert body[0]["id"] == "gpt-image-2"        # ★ image 池**不排**（排序只在 E-04 那条链上）
    assert body[4]["id"] == "MiniMax-H3"         # 第一条 video
    assert body[10]["id"] == "MiniMax-H3 Audio"  # 第一条 audio


def test_提及目录_条目恰好九键且按字面量次序(client: TestClient) -> None:
    """条目现拼九个键，次序固定（见 `MENTION_ENTRY_KEYS`）；
    `description` / `icon_url` / `visibility` 三个键本地表没有对应字段 ⇒ 恒为空串。"""
    body = get_json(client, MENTION_MODELS_URL)
    for entry in body:
        assert list(entry) == MENTION_ENTRY_KEYS, entry["id"]
    for entry in body:
        assert entry["description"] == "" and entry["icon_url"] == "" and entry["visibility"] == ""


def test_提及目录_三格取值链(client: TestClient) -> None:
    """各键的取值链（键缺省时依次回退）：

    | 键 | 取值 | 命中样本 |
    |---|---|---|
    | `display_name` | `name` | 恒有 |
    | `model_name` | `model_name ?? id` | `midjourney-8.2` 无 `model_name` ⇒ 取 `id` |
    | `mention_name` | `publicToken ?? model_name ?? id` | `kling-video-o1` 有 `publicToken` |
    | `series_id` | `seriesId ?? id` | 恒有 |

    ★ `mention_name` 取的是 **`publicToken`**（本地表里没有 `mention_name` 那个键）。
    """
    body = get_json(client, MENTION_MODELS_URL)
    beta = entry_of(body, "kling-video-o1")
    assert beta["display_name"] == "Kling O1"
    assert beta["model_name"] == "kling-video-o1"
    assert beta["mention_name"] == "kling_o1"
    assert beta["series_id"] == "kling"
    assert beta["type"] == "video"

    midjourney = entry_of(body, "midjourney-8.2")
    assert midjourney["model_name"] == "midjourney-8.2"
    assert midjourney["mention_name"] == "midjourney-8.2"
    assert midjourney["series_id"] == "midjourney"

    banana = entry_of(body, "gpt-image-2")
    assert banana["mention_name"] == "gpt_image_2"  # publicToken 那半支
    assert banana["type"] == "image"

    audio = entry_of(body, "speech-2.8-hd")
    assert audio["model_name"] == "speech-2.8-hd"  # 无 publicToken、无 model_name ⇒ 落 id
    assert audio["series_id"] == "official-speech"


def test_提及目录_与视频目录的过滤差_隐藏条(client: TestClient) -> None:
    """E-06 比 E-05 **多一道** `hideInModelPicker` 过滤：该标记为真者不出。

    本地表里的那一条（见 `HIDDEN_IN_PICKER_IDS`）⇒ E-05 出 7 条时它**在**，
    E-06 里它**不在**。
    """
    video_body = get_json(client, VIDEO_MODELS_URL)
    mention_body = get_json(client, MENTION_MODELS_URL)
    video_ids = [entry["id"] for entry in video_body]
    mention_ids = [entry["id"] for entry in mention_body]
    for hidden in HIDDEN_IN_PICKER_IDS:
        assert hidden in video_ids, hidden
        assert hidden not in mention_ids, hidden
    # 差正好是那条隐藏（E-06 的 video 段 = E-05 减一条隐藏）。
    assert len(video_ids) - 1 == len([i for i in mention_ids if i in set(video_ids)])


def test_提及目录_不动区域键也不合并促销(client: TestClient) -> None:
    """E-06 现拼九键、不搬名册条目的可选键，也**不合并促销**——九键里没有
    `region` / `promotion` / `hideInModelPicker`，这条验那几样一个都没漏进来。"""
    body = get_json(client, MENTION_MODELS_URL)
    for entry in body:
        assert "region" not in entry
        assert "promotion" not in entry
        assert "hideInModelPicker" not in entry


# ── 五、B 组：E-02 / E-03 目录（两条同一响应）───────────────────────


def test_目录_外层恰好五键且键序照字面量(client: TestClient) -> None:
    """外层一个对象、**恰好五个键**，次序固定（见 `CATALOG_KEYS`）。"""
    body = get_json(client, MODELS_URL)
    assert isinstance(body, dict), type(body)
    assert list(body) == CATALOG_KEYS


def test_目录_四个数组就是本地四表(client: TestClient) -> None:
    """四张本地名册表喂四个数组——**不过 region 过滤、不排序**（四个数组保持表序）。"""
    body = get_json(client, MODELS_URL)
    assert [entry["id"] for entry in body["imageModels"]] == [m["id"] for m in IMAGE_MODELS]
    assert [entry["id"] for entry in body["videoModels"]] == [m["id"] for m in VIDEO_MODELS]
    assert [entry["id"] for entry in body["audioModels"]] == [m["id"] for m in AUDIO_MODELS]
    assert [entry["id"] for entry in body["textModels"]] == [m["id"] for m in TEXT_MODELS]
    assert len(body["imageModels"]) == 6
    assert len(body["videoModels"]) == 8
    assert len(body["audioModels"]) == 5
    assert len(body["textModels"]) == 5


def test_目录_defaultTextModelId_取文本表首项(client: TestClient) -> None:
    """`defaultTextModelId` 取**文本表首项的 `id`**（文本表非空时就是这一支）。"""
    body = get_json(client, MODELS_URL)
    assert body["defaultTextModelId"] == TEXT_MODELS[0]["id"] == "gpt-5.1"


def test_目录_媒体条目形状(client: TestClient) -> None:
    """媒体条目的键集与键序固定，取值四路：

    1. **同名键原样带出**（`id` / `name` / `backend` / `model_name` / `pricingId` /
       `max_refs` / `region` / `params` …——两张表的键名多处相同）；
    2. **派生四格**：`type`（等于所在桶名：image / video / audio）、
       `display_name` / `mention_name` / `series_id`（取法同 E-06 的取值链）；
    3. **默认值四格**：`description` / `icon_url` / `visibility` 是 `""`、`hot` 是
       `false`——这四格在响应里**恒在**（不是可选键）；
    4. **缺席**：`tool_names` 与一切本地表里没有的键；名册条目里值是 `None` 的键也按缺席
       （见上文 void 0 那条用例）。
    """
    body = get_json(client, MODELS_URL)
    banana = entry_of(body["imageModels"], "gpt-image-2")
    assert list(banana) == [
        "id",
        "name",
        "backend",
        "model_name",
        "max_refs",
        "params",
        "type",
        "display_name",
        "description",
        "visibility",
        "icon_url",
        "series_id",
        "hot",          # 默认值 false——该键在输出里**恒在**
        "mention_name",
    ]
    assert banana["hot"] is False
    assert banana["type"] == "image"
    assert banana["display_name"] == banana["name"] == "GPT Image 2"
    assert banana["mention_name"] == "gpt_image_2"
    assert banana["series_id"] == "openai"
    assert banana["description"] == "" and banana["visibility"] == "" and banana["icon_url"] == ""
    assert banana["params"] == registry_entry(IMAGE_MODELS, "gpt-image-2")["params"]

    # 按桶给 `type`（三个媒体桶各自的桶名）——同一桶内 `type` 必须一致。
    for media_type, entries in (
        ("image", body["imageModels"]),
        ("video", body["videoModels"]),
        ("audio", body["audioModels"]),
    ):
        assert {entry["type"] for entry in entries} == {media_type}


def test_目录_文本条目只出云_schema_的键(client: TestClient) -> None:
    """文本条目的键集：`id` / `name` / `provider` 与可选的
    `params` / `promptMaxLength` / `supportsVideo` / `supportsAudio` / `region` /
    `subtitle`——**没有 `model_name`、没有 `backend`**，而 `TEXT_MODELS`
    每条都带这两个键 ⇒ 出网时它们**缺席**（输出按白名单键集裁剪）。"""
    body = get_json(client, MODELS_URL)
    gpt = entry_of(body["textModels"], "gpt-5.1")
    assert list(gpt) == ["id", "name", "provider", "region", "subtitle"]
    assert gpt["subtitle"] == {"label": "flagship", "latency": "5-10s"}
    for entry in body["textModels"]:
        assert "model_name" not in entry
        assert "backend" not in entry
        # `hot` 是**媒体**条目的键，文本条目没有它 ⇒ 不出。
        assert "hot" not in entry
        assert set(entry) <= {"id", "name", "provider", "params", "promptMaxLength",
                              "supportsVideo", "supportsAudio", "region", "subtitle"}


def test_目录_两条路径逐字同响应(client: TestClient) -> None:
    """E-02 与 E-03 由同一个处理函数服务（两个门、同一份返回）
    ⇒ 两条响应**字节级相同**，形状与数据一条不差。"""
    first = client.get(MODELS_URL)
    second = client.get(MODELS_CONFIG_URL)
    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert json.loads(first.text) == json.loads(second.text)
    assert list(json.loads(second.text)) == CATALOG_KEYS


def test_五条都没有促销键(client: TestClient) -> None:
    """促销信息不合并：`promotion` 这个键在五条路径的**任何一个条目**上都不出现。"""
    for url in FIVE_PATHS:
        body = get_json(client, url)
        entries = body if isinstance(body, list) else [
            *body["imageModels"], *body["videoModels"], *body["audioModels"], *body["textModels"]
        ]
        assert entries
        for entry in entries:
            assert "promotion" not in entry, (url, entry.get("id"))


# ════════════════════════════════════════════════════════════════════
# E-07 并发上限 ／ E-08 并发占用
# ════════════════════════════════════════════════════════════════════
#
# 两条都是本地数据源：E-07 读名册 ＋ 本链上限，E-08 读队列表。期望值分三路：
#   ① 出口形状与状态码 —— 钉在用例里；
#   ② 名字与条数 —— 由**本地名册三表**按 `is_visible_in_region` 的当前区域口径算；
#   ③ 那个 10 —— 取本仓 `MAX_LAYER_CONCURRENCY`。


def media_roster_ids() -> list[str]:
    """当前区域口径下媒体三表（image → video → audio）的 id，按表序拼。

    ★ **不复用被测的那个函数**：期望值从表算（`is_visible_in_region` 的判据），
    不走 `concurrency_limit_items()`——否则断言只是在复述实现。
    """
    ids: list[str] = []
    for table in (IMAGE_MODELS, VIDEO_MODELS, AUDIO_MODELS):
        for entry in table:
            if is_visible_in_region(entry, "domestic"):
                ids.append(entry["id"])
    return ids


@pytest.fixture
def concurrency_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """队列表的根：**必须**在 `create_app` 之前指进 tmp（缺省是 `~/StardustCanvas`）。"""
    root = tmp_path / "hub"
    monkeypatch.setenv("STARDUST_DATA_DIR", str(root))
    return root


@pytest.fixture
def concurrency_client(tmp_path: Path, concurrency_root: Path) -> TestClient:
    app = create_app(tmp_path / "concurrency-canvas.json")
    app.include_router(model_catalog_router)
    with TestClient(app) as test_client:
        yield test_client


def write_concurrency_queue(
    concurrency_root: Path, records: list[dict[str, Any]]
) -> Path:
    """直接写那份队列表（与 `test_generation_queue_routes.write_queue` 同形）。"""
    path = concurrency_root / GENERATION_QUEUE_DIR / GENERATION_QUEUE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"schemaVersion": 1, "records": records}), encoding="utf-8"
    )
    return path


def concurrency_queue_record(
    *,
    model: str,
    record_id: str = "q-1",
    status: str = "running",
    media_type: str = "video",
) -> dict[str, Any]:
    """一条合 `is_queue_file_record` 判据的队列记录，逐格给真值。"""
    return {
        "id": record_id,
        "model": model,
        "backend": "comfyui",
        "mediaType": media_type,
        "source": "canvas_group",
        "status": status,
        "enqueuedAt": 1_700_000_000_000,
        "updatedAt": 1_700_000_000_001,
        "processId": os.getpid(),
    }


# ── E-07 · GET api/v1/models/concurrency/limits（200）───────────────


def test_并发两条_真_create_app_上就挂着(concurrency_root: Path, tmp_path: Path) -> None:
    """★ 接线证据（不碰哨兵表）：**夹具一行 `include_router` 都不加**，直接打真 app。

    前提是 `src/server/app.py` 里那行 `app.include_router(model_catalog_router)` 还在
    ——两条路由随之生效。哨兵族按路径白名单收，看不见这两条，这条补上。
    """
    app = create_app(tmp_path / "wired-canvas.json")
    with TestClient(app) as client:
        assert client.get(CONCURRENCY_LIMITS_URL).status_code == 200
        assert client.post(CONCURRENCY_USAGE_URL, json={"models": []}).status_code == 201


def test_并发上限_200_外层恰好_items_一键(concurrency_client: TestClient) -> None:
    """外层是 `{items: […]}`，**没有第二个键**。"""
    response = concurrency_client.get(CONCURRENCY_LIMITS_URL)
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body) == ["items"]
    assert isinstance(body["items"], list) and body["items"]


def test_并发上限_条目恰好两键且键序固定(concurrency_client: TestClient) -> None:
    """每条 `{model, total_concurrency}`，键序固定。"""
    items = concurrency_client.get(CONCURRENCY_LIMITS_URL).json()["items"]
    for item in items:
        assert list(item) == ["model", "total_concurrency"], item


def test_并发上限_条目等于单区域媒体名册(concurrency_client: TestClient) -> None:
    """名册出条目（当前区域口径，与 E-04/E-05 同一个可见性判据）——条数、次序、id 逐条相等。"""
    items = concurrency_client.get(CONCURRENCY_LIMITS_URL).json()["items"]
    assert [item["model"] for item in items] == media_roster_ids()
    # 媒体三表当前无重名（表内、表间都无）——重复项会让"按名回问"一处名字两个答案。
    models = [item["model"] for item in items]
    assert len(set(models)) == len(models)


def test_并发上限_那个数是本仓链上限(concurrency_client: TestClient) -> None:
    """`total_concurrency` ＝ `MAX_LAYER_CONCURRENCY` ＝ `LOCAL_TOTAL_CONCURRENCY`，
    且**每一条同值**。
    """
    items = concurrency_client.get(CONCURRENCY_LIMITS_URL).json()["items"]
    assert {item["total_concurrency"] for item in items} == {MAX_LAYER_CONCURRENCY}
    assert {item["total_concurrency"] for item in items} == {LOCAL_TOTAL_CONCURRENCY}


def test_并发上限_值不是布尔也不是字符串(concurrency_client: TestClient) -> None:
    """`total_concurrency` 必须是数字——布尔在 Python 里是 `int` 的子类，别让 `True` 混过去。"""
    items = concurrency_client.get(CONCURRENCY_LIMITS_URL).json()["items"]
    for item in items:
        assert isinstance(item["total_concurrency"], int)
        assert not isinstance(item["total_concurrency"], bool)


# ── E-08 · POST api/v1/models/concurrency/usage（201）───────────────


def test_并发占用_201_与空体(concurrency_client: TestClient) -> None:
    """★ **201**（POST 的默认成功码）；零长度 body 按 `{}` 解析 ⇒ `models` 缺席
    ⇒ `items: []`。"""
    response = concurrency_client.post(CONCURRENCY_USAGE_URL)
    assert response.status_code == 201, response.text
    assert response.json() == {"items": []}


def test_并发占用_models_不是数组一律按空(concurrency_client: TestClient) -> None:
    """`models` 不是数组（或缺失）一律按空表——四种非数组。"""
    for payload in ({}, {"models": "x"}, {"models": 5}, {"models": {"a": 1}}, {"models": None}):
        response = concurrency_client.post(CONCURRENCY_USAGE_URL, json=payload)
        assert response.status_code == 201, (payload, response.text)
        assert response.json() == {"items": []}


def test_并发占用_标量_body_按解析层_strict_回_400(
    concurrency_client: TestClient,
) -> None:
    """★ **标量体在解析层就 400**：JSON 解析器按 strict 模式，首非空白字符必须是
    `{` 或 `[`；`null` / `5` / `"x"` / `true` 这类标量体到不了处理函数，
    回 400 `INVALID_JSON`——**不许**当"没给 `models`"回 201。
    """
    for raw in (b"null", b"5", b'"x"', b"true"):
        response = concurrency_client.post(
            CONCURRENCY_USAGE_URL,
            content=raw,
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 400, (raw, response.text)
        assert response.json()["code"] == "INVALID_JSON"


def test_并发占用_数组_body_放行回_201(concurrency_client: TestClient) -> None:
    """strict 只拒"首非空白字符不是 `{`/`[`"——**数组体过得了 parser**：数组上没有
    `models` ⇒ 按 `[]` ⇒ 201 ＋ `items: []`。补 strict 时别把这一格也拒了。
    """
    response = concurrency_client.post(
        CONCURRENCY_USAGE_URL,
        content=b"[1]",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 201, response.text
    assert response.json() == {"items": []}


def test_并发占用_未知键不报_400(concurrency_client: TestClient) -> None:
    """请求体没有 DTO 白名单 ⇒ **多余键照收**、不报 400。"""
    response = concurrency_client.post(
        CONCURRENCY_USAGE_URL, json={"models": ["a"], "foo": 1, "toString": 2}
    )
    assert response.status_code == 201, response.text
    assert response.json() == {"items": [{"model": "a", "used_concurrency": 0}]}


def test_并发占用_名字按_trim_text_去重(concurrency_client: TestClient) -> None:
    """`normalize_model_list`：trim ＋ 跳空 ＋ 去重，**保持首现次序**。"""
    response = concurrency_client.post(
        CONCURRENCY_USAGE_URL, json={"models": [" b ", "a", "b", "", "   ", "a"]}
    )
    assert response.status_code == 201, response.text
    assert [item["model"] for item in response.json()["items"]] == ["b", "a"]


def test_并发占用_计的是队列表里同名的条数(
    concurrency_client: TestClient, concurrency_root: Path
) -> None:
    """占用 ＝ 队列表里同名记录中 `queued` ＋ `running` 的条数；未知名 **0**。"""
    write_concurrency_queue(
        concurrency_root,
        [
            concurrency_queue_record(model="h3_t2v", record_id="q-1"),
            concurrency_queue_record(model="h3_t2v", record_id="q-2", status="queued"),
            concurrency_queue_record(model="other", record_id="q-3"),
        ],
    )
    response = concurrency_client.post(
        CONCURRENCY_USAGE_URL, json={"models": ["h3_t2v", "没这个名字"]}
    )
    assert response.status_code == 201, response.text
    assert response.json() == {
        "items": [
            {"model": "h3_t2v", "used_concurrency": 2},
            {"model": "没这个名字", "used_concurrency": 0},
        ]
    }


def test_并发占用_不合判据的记录不算(
    concurrency_client: TestClient, concurrency_root: Path
) -> None:
    """`read_queue_records` 只收合 `is_queue_file_record` 的记录——坏记录静默不计。

    这里那条坏记录缺 `processId`（该字段要求是数字）。
    """
    write_concurrency_queue(
        concurrency_root,
        [
            concurrency_queue_record(model="h3_t2v", record_id="q-1"),
            {"id": "q-坏", "model": "h3_t2v", "status": "running"},
        ],
    )
    body = concurrency_client.post(
        CONCURRENCY_USAGE_URL, json={"models": ["h3_t2v"]}
    ).json()
    assert body == {"items": [{"model": "h3_t2v", "used_concurrency": 1}]}


def test_并发占用_队列表不在也算零(
    concurrency_client: TestClient, concurrency_root: Path
) -> None:
    """盘上没有那份文件 ⇒ `read_queue_records` 回空表（不抛）⇒ 全 0。"""
    body = concurrency_client.post(
        CONCURRENCY_USAGE_URL, json={"models": ["h3_t2v"]}
    ).json()
    assert body == {"items": [{"model": "h3_t2v", "used_concurrency": 0}]}


def test_并发占用_元素不是字符串回_500(concurrency_client: TestClient) -> None:
    """非字符串元素在 trim 那一步 TypeError ⇒ 500，错误体带 `code`（本仓 500 的统一形状）。"""
    response = concurrency_client.post(CONCURRENCY_USAGE_URL, json={"models": [5]})
    assert response.status_code == 500, response.text
    assert response.json()["code"] == "INTERNAL_ERROR"


def test_并发占用_没接账本时回_500(tmp_path: Path) -> None:
    """这台 app 上没有 `canvas_group_executor.generate_engine.ledger` ⇒ 500（响亮，
    不是静默回 0——静默回 0 会让"账本没接上"看起来像"没有任务在跑"）。"""
    bare = create_app(tmp_path / "bare-canvas.json")
    del bare.state.canvas_group_executor
    bare.include_router(model_catalog_router)
    with TestClient(bare) as client:
        response = client.post(CONCURRENCY_USAGE_URL, json={"models": ["h3_t2v"]})
    assert response.status_code == 500, response.text
    assert response.json()["code"] == "INTERNAL_ERROR"


# ── 六、语音目录 ─────────────────────────────────────────────────────
#
# 语音目录与上面五条/两条共用**同一个** router 对象：裸数组、200、保持名册表序。
#
# 音乐目录已撤除、不留：路由与谓词一并摘掉，本文件里**这条路由**只留两处——
# ① 常量 `MUSIC_MODELS_URL`（作"它确实没了"那条断言的靶子）；
# ② 撤件守卫 `test_音乐目录已撤_路由表没有它_真_app_回_404`。
#
# 语音谓词：`backend` ∈ {`minimax_tts`, `seedaudio`} 或（`minimax_v3` 且
# `audioExtension` 为真）。`&&` 优先级高于 `||`，读作后一项整体。
#
# ★ 与 E-04/E-05 的**两处结构差**：
#   1. **不减键、不过 region 过滤**：出网条目带着 `seriesId` 等原始键
#      （E-04/E-05 的响应里没有它们）；
#   2. **不排序**（显示序只在 E-04 那条链上）。
# 促销那一半：本仓不合并促销 ⇒ 与既有五条同一口径：**不合并、`promotion` 键不出**。

# 撤件后**不再**有 `MUSIC_MODEL_IDS`：音乐那两条（`music-3.0`／`elevenlabs-music-v2`）
# 只作反面样本出现。
SPEECH_MODEL_IDS = ["MiniMax-H3 Audio", "speech-2.8-hd", "seed-audio-1.0"]


def test_语音路径常量照装饰器逐字() -> None:
    """线上路径是 `/api/models/speech`：常量 `SPEECH_MODELS_PATH` 与
    `SPEECH_MODELS_URL` 都等于它（带前导 `/`）。"""
    assert SPEECH_MODELS_PATH == SPEECH_MODELS_URL == "/api/models/speech"


def test_语音目录_裸数组三条与表序(client: TestClient) -> None:
    """`SPEECH_MODELS` 三条：`MiniMax-H3 Audio`（`minimax_v3` ＋ `audioExtension`）、
    `speech-2.8-hd`（`minimax_tts`）、`seed-audio-1.0`（`seedaudio`）——表序照旧。"""
    response = client.get(SPEECH_MODELS_URL)
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, list), type(body)
    assert [entry["id"] for entry in body] == SPEECH_MODEL_IDS


def test_语音目录_条目是原表原样_不减四键(client: TestClient) -> None:
    """★ 与 E-04/E-05 的结构差：这一条**不减四键**——出网条目就是名册条目本身。

    判据：出网条目 == 名册原条目**逐键相同**（含键序），且四键之一的 `seriesId`
    **真在**响应里（E-04/E-05 的响应里没有它）。
    """
    for url in DERIVED_AUDIO_PATHS:
        body = get_json(client, url)
        for entry_id in [entry["id"] for entry in body]:
            source = registry_entry(AUDIO_MODELS, entry_id)
            assert entry_of(body, entry_id) == source, (url, entry_id)
            assert list(entry_of(body, entry_id)) == list(source), (url, entry_id)
    speech = entry_of(get_json(client, SPEECH_MODELS_URL), "speech-2.8-hd")
    assert speech["seriesId"] == "official-speech"
    # 四键里这一条**真在**（E-04/E-05 的响应里没有它）；另外三键音频表里本来就没有。
    assert set(speech) & set(STRIPPED_KEYS) == {"seriesId"}


def test_语音目录_没有促销键(client: TestClient) -> None:
    """促销不合并 ⇒ `promotion` 键不出：每一条目上都不许多出这个键。"""
    for url in DERIVED_AUDIO_PATHS:
        body = get_json(client, url)
        assert body, url
        for entry in body:
            assert "promotion" not in entry, (url, entry["id"])


def test_语音目录_不把音乐那两条拉进来(client: TestClient) -> None:
    """谓词不越界：音乐那两条（`backend` ∈ {`minimax_music`, `elevenlabs_music`}）**不在**
    语音表里。音乐路由已撤，但**名册里那两条还在**（`AUDIO_MODELS` 仍是 5 条），
    所以这一格测的是**语音谓词**的边界，不依赖那条路由。
    """
    music_ids = {"music-3.0", "elevenlabs-music-v2"}
    speech_ids = {entry["id"] for entry in get_json(client, SPEECH_MODELS_URL)}
    assert music_ids & speech_ids == set()
    # 基准面：那两条**确实**还在名册里（否则这条用例是空转的）。
    assert music_ids <= {entry["id"] for entry in AUDIO_MODELS}
    assert len(AUDIO_MODELS) == 5


def test_语音谓词_那格_and_与_audioExtension_两件都要() -> None:
    """谓词读作 `(tts) || (seedaudio) || (v3 && audioExtension 为真)`：
    **光有 `minimax_v3` 进不来**。

    ★ 必须用合成表钉：真表 `AUDIO_MODELS` 里那条 `MiniMax-H3 Audio` 正好带
    `audioExtension` ⇒ 谓词把 `&&` 写成 `||`（或漏掉后半格）也照样绿。
    """
    assert is_speech_model({"id": "x", "backend": "minimax_tts"}) is True
    assert is_speech_model({"id": "x", "backend": "seedaudio"}) is True
    assert is_speech_model({"id": "x", "backend": "minimax_v3"}) is False
    assert (
        is_speech_model({"id": "x", "backend": "minimax_v3", "audioExtension": {"a": 1}})
        is True
    )
    # 反向：音乐那两个后端**不在**语音谓词里（撤件后这条路由没了，但谓词边界照钉）。
    assert is_speech_model({"id": "x", "backend": "minimax_music"}) is False
    assert is_speech_model({"id": "x", "backend": "elevenlabs_music"}) is False


def test_语音谓词_audioExtension_那格照_JS_真值() -> None:
    """`audioExtension` 的判据是 **JS 真值**，不是 Python 的 `bool()`：空对象 / 空数组
    在 JS 里是**真**（`canvas/prune.py` 的 `is_truthy`）。按 `bool()` 写，`{}` 会被
    当成假 ⇒ 同一份数据两个读数。
    """
    for truthy in ({}, [], "x", "   ", 1):  # 空对象/空数组/空白串：JS 全是**真**
        assert (
            is_speech_model({"id": "x", "backend": "minimax_v3", "audioExtension": truthy})
            is True
        ), truthy
    for falsy in (None, False, 0, ""):
        assert (
            is_speech_model({"id": "x", "backend": "minimax_v3", "audioExtension": falsy})
            is False
        ), falsy


def test_语音派生表_空表与非对象条目(caplog: pytest.LogCaptureFixture) -> None:
    """边界与防御（照 `region_visible_entries` 的同一处置）：

    - 空表 ⇒ 空数组（不是异常、不是 `None`）；
    - 表里混进非对象条目 ⇒ **跳过并留痕**——不整条 500（名册被改脏不该拖垮整条口），
      也不假装没看见（工程规范第 7 条：禁止静默失败）。

    ⚠️ 谓词本身不负责这一层（它读 `entry.get`）：判据的顺序必须是
    **先 `isinstance(…, Mapping)` 再喂谓词**，否则 `None` 进谓词就是 AttributeError。
    """
    assert speech_model_entries([]) == []
    dirty: list[Any] = [None, "x", 5, {"id": "ok", "backend": "minimax_tts"}]
    with caplog.at_level(logging.WARNING):
        entries = speech_model_entries(dirty)
    assert [entry["id"] for entry in entries] == ["ok"]
    assert len(caplog.records) == 3, [record.message for record in caplog.records]


def test_语音派生表_void_0_键缺席() -> None:
    """★ 出网前 `drop_undefined_keys` 的**牙齿**：值为 `None` 的键**整个消失**，
    不是以 `null` 出现。

    Why 只能用**合成表**钉：真表 `AUDIO_MODELS` 五条当前**零处** `None` ⇒ 拿真表
    怎么写都测不到这一步。没有这一条时，把 `derived_audio_entries` 里的
    `drop_undefined_keys(entry)` 换成 `dict(entry)`，**一条用例都不红**——
    那这一行就是没牙的口径装饰。

    反向那半也钉（免得"整条被清空"也能过）：`0` / `""` / `False` 在 JS 里**照出**，
    一个都不许掉。
    """
    source = {
        "id": "x",
        "backend": "minimax_tts",
        "model_name": None,  # 值为 None ⇒ 出网时该键消失
        "max_refs": 0,
        "promptLabel": "",
        "hidden": False,
    }
    # 基准面：合成条目**确实**带着那个 `None` 键——否则这条用例是空转的。
    assert "model_name" in source and source["model_name"] is None
    assert speech_model_entries([source]) == [
        {
            "id": "x",
            "backend": "minimax_tts",
            "max_refs": 0,
            "promptLabel": "",
            "hidden": False,
        }
    ]


def test_语音读表_真_create_app_上就挂着(tmp_path: Path) -> None:
    """★ **接线回归守卫**（与 E-07/E-08 那条同形；**不碰哨兵表**）：夹具一行
    `include_router` 都不加，直接打真 app——能过的前提就是 `src/server/app.py` 里
    那行 `app.include_router(model_catalog_router)` 还在。

    Why 非要另补这一条：哨兵族按**路径白名单**收（`router_wiring_support` 的
    `_assert_family_registered` 只挑 `expected_paths` 里的路由）⇒ **它看不见这条新路径**
    ——那条少了、或 `app.py` 那一行没了，它照样绿。本守卫把这条钉在**同一处挂点**上，
    判据与哨兵族同源（真 `create_app()`、零夹具接线、只读路由）。

    ⚠️ 可证的是**正向**：同一个 `create_app()` 上这条回 200 且 id 序逐条对上
    （若那一行不在，`create_app()` 上根本没有这条路径 ⇒ 404）。
    """
    app = create_app(tmp_path / "wired-canvas.json")
    with TestClient(app) as client:
        speech = client.get(SPEECH_MODELS_URL)
    assert speech.status_code == 200, speech.text
    assert [entry["id"] for entry in speech.json()] == SPEECH_MODEL_IDS


def test_音乐目录已撤_路由表没有它_真_app_回_404(tmp_path: Path) -> None:
    """★ **撤件回归守卫**：不做音乐场景、**不留**。

    两层判据合在一条里，两层都要红：若有人把音乐那条路由加回去，本用例必红。

    1. **路由表**：`model_catalog_router.routes` 里没有 `/api/models/music`；
    2. **真 `create_app()`（零夹具接线）**：打一枪回 **404**，且体是**框架**那条
       `{"detail": "Not Found"}`——不是业务 404（两种 404 的判别见
       `tests/server/test_app_router_wiring.py` 模块头那张两身份表）。

    ★ 反面（免得"把整族撤了"也照绿）：**同一次** `create_app()` 上
    `GET /api/models/speech` 仍然 **200**、仍是那三条——撤的是音乐那一条，
    **不是**语音那一条。
    """
    assert MUSIC_MODELS_URL not in {route.path for route in model_catalog_router.routes}
    app = create_app(tmp_path / "withdrawn-canvas.json")
    with TestClient(app) as client:
        music = client.get(MUSIC_MODELS_URL)
        speech = client.get(SPEECH_MODELS_URL)
    assert music.status_code == 404, (music.status_code, music.text)
    assert music.json() == {"detail": "Not Found"}
    assert speech.status_code == 200, speech.text
    assert [entry["id"] for entry in speech.json()] == SPEECH_MODEL_IDS
