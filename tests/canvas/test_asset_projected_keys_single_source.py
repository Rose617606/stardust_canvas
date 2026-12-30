"""写盘裁剪键表的**跨语言单一出处**闸（P-283/P-286）。

## 为什么需要这一份

这张表以前在前后端各写一份（`web/src/canvas/persistFile.ts` 的数组 ＋
`src/canvas/constants.py` 的元组），P-260 已经栽过"两处各算一套"；P-283/P-286
则是"照**上游**注释剪"的直接后果。现在**唯一事实依据**是同目录的
`asset_projected_data_keys.json`：

- 后端在 import 期读它（`src/canvas/constants.py` 的 `ASSET_PROJECTED_DATA_KEYS`）；
- 前端在构建期 import 它（`web/src/canvas/persistFile.ts` 的
  `ASSET_PROJECTED_DATA_KEYS`）。

这一条钉三件事：
1. 后端派生集合 = JSON 的 `prune=true` 键（不是另写的字面量）；
2. 前端源码仍从共享 JSON 派生（有人把列表抄回 TS 里 ⇒ 红）；
3. 打包面两处都带上它（`pyproject.toml` 的 package-data、Nuitka 的
   `--include-data-files`）——漏了就是"装包后 import 期 RuntimeError"。

## 不钉什么

不能在 Python 里 import TS 去比两份值——那正是"两处各算"的另一种形态。前端
自己按同一份 JSON 派生，由 `web/src/canvas/persistFile.test.ts` 的
"单一来源"用例钉住；这里只钉"两端确实都以这份 JSON 为唯一输入"。
"""

import json
from pathlib import Path

from canvas import constants as C

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SHARED_KEYS_PATH = PROJECT_ROOT / "src" / "canvas" / "asset_projected_data_keys.json"
FRONTEND_PERSIST_PATH = PROJECT_ROOT / "web" / "src" / "canvas" / "persistFile.ts"
PYPROJECT_PATH = PROJECT_ROOT / "pyproject.toml"
BUILD_SCRIPT_PATH = PROJECT_ROOT / "packaging" / "build_backend.ps1"

# **上游** `ASSET_PROJECTED_DATA_KEYS` 的 18 个键。少一个/多一个
# 都说明共享表没覆盖完整——不是"顺手删掉一个没用到的键"。
ORIGINAL_KEYS = (
    "prompt",
    "description",
    "model",
    "model_id",
    "params",
    "backend",
    "source_tool",
    "cloudTraceId",
    "cloudTaskId",
    "providerTaskId",
    "time",
    "width",
    "height",
    "referenceImageIds",
    "referenceVideoIds",
    "referenceAudioIds",
    "voiceId",
    "lyrics",
)

# P-283/P-286 停剪的键（本版无权威存储）。这六个一旦回到剪枝集合，
# 用户写的提示词/参数或参考素材就会在保存时消失。
STOP_PRUNING_KEYS = (
    "prompt",
    "model_id",
    "params",
    "referenceImageIds",
    "referenceVideoIds",
    "referenceAudioIds",
)


def _shared_table() -> dict:
    return json.loads(SHARED_KEYS_PATH.read_text(encoding="utf-8"))


def test_共享键表存在且覆盖全部_18_个键():
    table = _shared_table()
    entries = table["keys"]
    assert [entry["key"] for entry in entries] == list(ORIGINAL_KEYS)


def test_每条都有四列判定且键不重复():
    entries = _shared_table()["keys"]
    keys = [entry["key"] for entry in entries]
    assert len(set(keys)) == len(keys), "键表里有重复键"
    for entry in entries:
        assert isinstance(entry["prune"], bool), entry
        for field in ("authority", "basis", "action"):
            assert isinstance(entry[field], str) and entry[field].strip(), (
                f"{entry['key']} 缺 {field}（四列判定表必须随代码留档）"
            )


def test_后端剪枝集合等于共享表的_prune_true_键():
    entries = _shared_table()["keys"]
    expected = tuple(entry["key"] for entry in entries if entry["prune"] is True)
    assert C.ASSET_PROJECTED_DATA_KEYS == expected


def test_本批停剪的六个键不在剪枝集合里():
    for key in STOP_PRUNING_KEYS:
        assert key not in C.ASSET_PROJECTED_DATA_KEYS, (
            f"{key} 又回到剪枝表了——P-283/P-286 会复发（本版无资产库 meta 层）"
        )


def test_判定为照剪的键留在剪枝集合里():
    # 防"一刀切删整张表"：这些键在共享表里的处置是照剪（有权威/无回填但零消费者/
    # 有重建路径），必须仍然 prune。
    for key in ("description", "model", "backend", "source_tool", "time", "width", "height", "voiceId", "lyrics"):
        assert key in C.ASSET_PROJECTED_DATA_KEYS, f"{key} 被误删出剪枝表"


def test_前端从共享_JSON_派生而不是另写一份列表():
    source = FRONTEND_PERSIST_PATH.read_text(encoding="utf-8")
    assert 'from "../../../src/canvas/asset_projected_data_keys.json"' in source, (
        "前端没有 import 共享键表——单一来源断了"
    )
    assert "assetProjectedKeyTable.keys" in source
    # 旧形态（字面量数组）一旦回来，说明有人把列表抄回了 TS。
    assert "const ASSET_PROJECTED_DATA_KEYS = [" not in source


def test_wheel_的_package_data_带上共享_JSON():
    pyproject = PYPROJECT_PATH.read_text(encoding="utf-8")
    assert "asset_projected_data_keys.json" in pyproject, (
        "pyproject.toml 的 package-data 漏了共享键表——干净安装后 import 期 RuntimeError"
    )


def test_Nuitka_打包带上共享_JSON():
    build_script = BUILD_SCRIPT_PATH.read_text(encoding="utf-8")
    assert "asset_projected_data_keys.json=canvas/asset_projected_data_keys.json" in build_script, (
        "build_backend.ps1 漏了 --include-data-files——打包后的 gateway 启动即 RuntimeError"
    )
