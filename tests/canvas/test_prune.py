import pytest

from canvas.models import CanvasFile, CanvasNode
from canvas.prune import collect_ids, prune_canvas_file_for_persist


def _node(node_id: str, **extra: object) -> CanvasNode:
    base: dict[str, object] = {
        "id": node_id,
        "type": "image",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
    }
    base.update(extra)
    return base  # type: ignore[return-value]


def _canvas(nodes: list[CanvasNode], edges: list | None = None) -> CanvasFile:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": edges or []}


def test_有_assetId_时只剥仍有权威存储的投影字段():
    """P-283/P-286 后的判据：`model` 仍有资产行权威 ⇒ 剥；`prompt`／`params`／
    `referenceImageIds` 本版无权威存储 ⇒ **不剥**（见共享键表
    `src/canvas/asset_projected_data_keys.json`）。"""
    out = prune_canvas_file_for_persist(
        _canvas([
            _node(
                "n1",
                assetId="a1",
                data={
                    "name": "p.jpg",
                    "prompt": "一只猫",
                    "model": "MiniMax-H3",
                    "params": {"duration": "15"},
                    "referenceImageIds": ["a2"],
                },
            )
        ])
    )
    assert out["nodes"][0]["data"] == {
        "name": "p.jpg",
        "prompt": "一只猫",
        "params": {"duration": "15"},
        "referenceImageIds": ["a2"],
    }


def test_无权威存储的六个键_有_assetId_也不剥():
    """P-283/P-286 的正面判据：用户写的生成数据不许在保存时消失。

    六个键＝`prompt`／`model_id`／`params`／三个参考素材桶。依据：本版没有资产库
    meta 层（画布读回只吃画布文件），资产行 metadata 也没有 `reference_*` 的写者
    （`src/canvas/media_asset_record.py` 的 `reference_images` 不写）⇒ 剪了就是真丢。
    """
    data = {
        "name": "x.mp4",
        "prompt": "用户写的文案",
        "model_id": "h3_t2v",
        "params": {"duration": "10"},
        "referenceImageIds": ["img-1"],
        "referenceVideoIds": ["vid-1"],
        "referenceAudioIds": ["aud-1"],
    }
    out = prune_canvas_file_for_persist(_canvas([_node("n1", assetId="a1", data=dict(data))]))
    assert out["nodes"][0]["data"] == data


def test_无_assetId_的节点保留这些字段():
    out = prune_canvas_file_for_persist(
        _canvas([_node("n2", type="placeholder", data={"prompt": "一只猫", "model": "MiniMax-H3"})])
    )
    assert out["nodes"][0]["data"] == {"prompt": "一只猫", "model": "MiniMax-H3"}


def test_assetId_为假值时不算资产支撑_投影字段保留():
    # Why: 判定是 JS 真值语义——缺失 / null / 非字符串 / 空串都算"没有资产"。
    # 若被改成 `"assetId" in node` 或 `asset_id is not None`，空串与 null 的
    # 节点会被当成资产支撑而剥掉 prompt / model / params——可它根本没有资产行
    # 来接住这些字段，提示词就静默丢了。这正是本文件要防的那件事。
    # 覆盖图：本条钉 null / 非字符串 / 空串三态，"完全缺键"那一态由上面的
    # test_无_assetId_的节点保留这些字段 钉。（`type: null` 不在本条内。）
    out = prune_canvas_file_for_persist(
        _canvas([
            _node("n-empty", assetId="", data={"prompt": "猫", "model": "H3"}),
            _node("n-null", assetId=None, data={"prompt": "狗", "model": "H3"}),
            _node("n-nonstr", assetId=123, data={"prompt": "鸟", "model": "H3"}),
        ])
    )
    assert out["nodes"][0]["data"] == {"prompt": "猫", "model": "H3"}
    assert out["nodes"][1]["data"] == {"prompt": "狗", "model": "H3"}
    assert out["nodes"][2]["data"] == {"prompt": "鸟", "model": "H3"}


def test_剥掉瞬时键_有无_assetId_都剥():
    out = prune_canvas_file_for_persist(
        _canvas([_node("n3", type="text", assetId="a3", data={"textRevision": 7, "name": "x.md"})])
    )
    assert out["nodes"][0]["data"] == {"name": "x.md"}


def test_剥掉旧多图遗留键_含历史拼写错误_histroy():
    out = prune_canvas_file_for_persist(
        _canvas([_node("n4", data={"imageIds": ["a"], "histroy": [], "history": [], "keep": 1})])
    )
    assert out["nodes"][0]["data"] == {"keep": 1}


def test_剥掉冗余对应键_assetId_cloneOf():
    out = prune_canvas_file_for_persist(
        _canvas([_node("n5", data={"assetId": "a5", "cloneOf": "n0", "keep": 2})])
    )
    assert out["nodes"][0]["data"] == {"keep": 2}


def test_边的_data_只留_time():
    canvas = _canvas(
        [],
        edges=[
            {
                "id": "n1->n2",
                "source": "n1",
                "target": "n2",
                "type": "derivation",
                "data": {"time": "2026-09-20T00:00:00.000Z", "prompt": "猫", "model": "H3"},
            }
        ],
    )
    out = prune_canvas_file_for_persist(canvas)
    assert out["edges"][0]["data"] == {"time": "2026-09-20T00:00:00.000Z"}


def test_边无_time_时整个_data_键被移除():
    canvas = _canvas(
        [], edges=[{"id": "e1", "source": "a", "target": "b", "type": "derivation", "data": {"prompt": "猫"}}]
    )
    out = prune_canvas_file_for_persist(canvas)
    assert "data" not in out["edges"][0]


def test_写盘不动边的_type_空串缺键任意值均原样保留():
    # Why: 边类型的默认推导在**读侧**（缺失或 null 时落到 `derivation`）——
    # 写盘路径不改动它：不补缺键（`??` 才管的缺失/null）、不"修正"空串
    # （`??` 不触发空串）、不规范化别的类型。这条是防后人"顺手把写盘修好"
    # 的钉子；读侧补默认归 `src/canvas/service.py` 的 `apply_read_defaults`。
    canvas = _canvas(
        [],
        edges=[
            {"id": "e-empty", "source": "a", "target": "b", "type": ""},
            {"id": "e-missing", "source": "a", "target": "b"},
            {"id": "e-custom", "source": "a", "target": "b", "type": "custom-edge"},
        ],
    )
    out = prune_canvas_file_for_persist(canvas)
    assert out["edges"][0]["type"] == ""
    assert "type" not in out["edges"][1]
    assert out["edges"][2]["type"] == "custom-edge"


def test_meta_一个字节都不动_尤其不许剥_cloneOf():
    # Why 这条钉的是一条**反直觉**的规则：`meta.cloneOf` 与 `data.cloneOf`
    # **同名不同处**：
    #   · `node.data.cloneOf` = 冗余副本（该剥）
    #   · `node.meta.cloneOf` = **权威**：`src/canvas/protocol.py` 的
    #     `is_clone_node` 就读它
    # 剥掉之后 `src/canvas/protocol.py` 的 `build_asset_index` 会把克隆节点
    # 当成 origin 索引进资产表，同一个 assetId 被索引两遍、去重失效——
    # **不报错、不拒绝，静默改坏数据**。
    # 裁剪路径只处理 `data`，**没有一处改动 meta**。
    out = prune_canvas_file_for_persist(
        _canvas([_node("g1", type="group", meta={"zIndex": -100, "collapsed": False, "cloneOf": "g0"})])
    )
    assert out["nodes"][0]["meta"] == {"zIndex": -100, "collapsed": False, "cloneOf": "g0"}


def test_不修改入参_纯函数():
    source = _canvas([_node("n6", assetId="a6", data={"prompt": "猫"})])
    prune_canvas_file_for_persist(source)
    assert source["nodes"][0]["data"] == {"prompt": "猫"}


def test_顶层字段原样带过_version_mode_hiddenAssetIds():
    # Why: 输出是把入参铺开、只换掉 nodes / edges。version / mode /
    # hiddenAssetIds 必须原值带过去——若哪天有人改成"只用 nodes + edges 重建
    # 输出"，每张保存过的画布都会静默丢顶层字段，损坏不可恢复。
    source = _canvas([_node("n9")])
    source["hiddenAssetIds"] = ["a1", "a2"]
    out = prune_canvas_file_for_persist(source)
    assert out["version"] == source["version"]
    assert out["mode"] == source["mode"]
    assert out["hiddenAssetIds"] == ["a1", "a2"]


def test_无_data_的节点输出里不冒出_data_键():
    # Why: 画布是 JSON 文档，"字段缺失"不等于"值为 null"——没有 data 的节点
    # 裁完必须仍然没有 data 键，不能凭空补一个 {}，否则 round-trip 不再等价。
    out = prune_canvas_file_for_persist(_canvas([_node("n7"), _node("n8", meta={"zIndex": -100})]))
    assert "data" not in out["nodes"][0]
    assert "data" not in out["nodes"][1]
    assert out["nodes"][1]["meta"] == {"zIndex": -100}


# ── 错误态豁免、data 守卫、草稿裁剪与隐藏集清理 ────────────────────────


def test_error_状态下豁免三键_它们是指回云端记录的线索():
    # 生成失败时这三个键是唯一能追到那次云端调用的线索，
    # 剥掉就等于把排障的口自己堵上。
    out = prune_canvas_file_for_persist(
        _canvas([
            _node("n", assetId="a", data={
                "status": "error",
                "cloudTraceId": "t1", "cloudTaskId": "k1", "providerTaskId": "p1",
                "prompt": "猫", "model": "H3",
            })
        ])
    )
    assert out["nodes"][0]["data"] == {
        "status": "error",
        # `prompt` 是节点自有（P-283 停剪）；`model` 仍属资产投影，照剥。
        "prompt": "猫",
        "cloudTraceId": "t1", "cloudTaskId": "k1", "providerTaskId": "p1",
    }


def test_非_error_状态下三键照剥_豁免只管错误态():
    out = prune_canvas_file_for_persist(
        _canvas([_node("n", assetId="a", data={"status": "ready", "cloudTraceId": "t1"})])
    )
    assert out["nodes"][0]["data"] == {"status": "ready"}


def test_三态都算错误状态_recoverable_error_与_status_unknown():
    # 判据是 `src/canvas/constants.py` 的 `ERROR_STATUSES`：三态不是一态。
    for status in ("recoverable_error", "status_unknown"):
        out = prune_canvas_file_for_persist(
            _canvas([_node("n", assetId="a", data={"status": status, "cloudTaskId": "k1"})])
        )
        assert out["nodes"][0]["data"] == {"status": status, "cloudTaskId": "k1"}, status


def test_data_被剥空时整个键消失_不是空字典():
    # 剥完一个自有键都不剩 ⇒ 整个 data 键不落盘（不是空字典）。
    out = prune_canvas_file_for_persist(
        _canvas([_node("n", data={"textRevision": 1, "histroy": []})])
    )
    assert "data" not in out["nodes"][0]


def test_data_不是对象时丢掉不抛():
    # 非对象（null / 字符串 / 数字 / 布尔）一律丢弃，data 键随之消失。
    # 若直接 `.items()` 遍历这些值会抛异常——字段类型校验缺位时
    # `data: "字符串"` 是能走到这一步的，那是一条 500。
    # ⚠️ 数组**不在这一条里**：`typeof [] === "object"`，它过得了那道守卫，
    # 不是"非对象"——见下面「data 是非空数组」那一条。
    for bad in ("字符串", 42, True):
        out = prune_canvas_file_for_persist(_canvas([_node("n", data=bad)]))
        assert "data" not in out["nodes"][0], bad


def test_data_是非空数组时原样带过_它不是_非对象():
    # 数组过得了"对象"守卫，而它身上没有一张键表里的键、也没有 `popoverDraft`，
    # 于是走到"检查自有键"那一步——**下标键是自有键** ⇒ 返回数组本身，
    # 整条节点身份不变（画布算"没改过"）。
    # 若按 `isinstance(data, dict)` 判，会把数组也删掉（方向是"我们多删"，丢数据）。
    # 空数组那一态不在这里：它没有任何自有键 ⇒ 整个 data 键消失，
    # 归 test_空数组与空对象要走完裁剪并把键删掉 钉。
    out = prune_canvas_file_for_persist(_canvas([_node("n", data=[1, 2])]))
    assert out["nodes"][0]["data"] == [1, 2]


def test_假值_data_原样带过_连键都不删():
    # Why 这条是上一条的边界，两条结果**相反**，都得钉：**JS 假值**直接返回节点本身
    # ——`data: false` / `0` / `""` / `null` 会带着原值落盘；而 truthy 但不是对象的
    # （数组、字符串、数字）会走完裁剪，剥空之后整个键消失。
    for falsy in (False, 0, "", None):
        out = prune_canvas_file_for_persist(_canvas([_node("n", data=falsy)]))
        assert out["nodes"][0].get("data", "键被删了") == falsy, falsy


def test_空数组与空对象要走完裁剪并把键删掉():
    # Why 这条钉 JS 真值语义（见 `src/canvas/prune.py` 的 `is_truthy`）：
    # `[]` 与 `{}` 在 JS 里是**真**，假值判据不会跳过它们；走完裁剪后
    # 一个自有键都不剩，整个 data 键被删。若按 Python 的 `bool()` 写成
    # `if not node.get("data")` 会跳过，于是这两种节点永远带着
    # "data": [] / "data": {} 落盘。
    out = prune_canvas_file_for_persist(_canvas([_node("n", data=[]), _node("m", data={})]))
    assert "data" not in out["nodes"][0]
    assert "data" not in out["nodes"][1]


def test_边的_time_为_null_时保留该键():
    # 判据是"值不是 `undefined`"——`null` 也算"存在"。
    # 若拿 `is None` 当缺失，会把 {"time": null} 整个删掉，改掉一份真实的边数据。
    canvas = _canvas(
        [],
        edges=[{
            "id": "e1", "source": "a", "target": "b", "type": "derivation",
            "data": {"time": None, "prompt": "猫"},
        }],
    )
    out = prune_canvas_file_for_persist(canvas)
    assert out["edges"][0]["data"] == {"time": None}


def test_草稿_节点被藏且不在生成中时整块删掉():
    out = prune_canvas_file_for_persist(
        _canvas([
            _node("n", meta={"hidden": True}, data={
                "status": "ready",
                "popoverDraft": {"k": {"prompt": "草稿"}},
            })
        ])
    )
    assert out["nodes"][0]["data"] == {"status": "ready"}


def test_草稿_生成中时不许删_哪怕节点被藏了():
    # 七态保护集（`src/canvas/constants.py` 的 `DRAFT_PROTECTED_GENERATION_STATUSES`）。
    # 用户正等着这次生成，草稿删了就找不回来了。
    out = prune_canvas_file_for_persist(
        _canvas([
            _node("n", meta={"hidden": True}, data={
                "status": "generating",
                "popoverDraft": {"k": {"prompt": "草稿"}},
            })
        ])
    )
    assert out["nodes"][0]["data"]["popoverDraft"] == {"k": {"prompt": "草稿"}}


def test_草稿_prompt_与节点_prompt_相同时整条丢():
    # 草稿和节点写的一样，没有新信息。
    out = prune_canvas_file_for_persist(
        _canvas([
            _node("n", data={"prompt": "同一句", "popoverDraft": {"k": {"prompt": "同一句"}}})
        ])
    )
    assert "popoverDraft" not in out["nodes"][0]["data"]


def test_草稿_没有_prompt_但还脏着时留空壳():
    # 用户改了一半就切走 —— 得留个记号，但提示词本身不留。
    out = prune_canvas_file_for_persist(
        _canvas([
            _node("n", data={
                "popoverDraft": {"k": {"prompt": "", "promptJson": "{}", "dirty": True}}
            })
        ])
    )
    assert out["nodes"][0]["data"]["popoverDraft"] == {"k": {"dirty": True}}


def test_草稿_没有_prompt_又不脏_整条丢():
    out = prune_canvas_file_for_persist(
        _canvas([_node("n", data={"name": "x", "popoverDraft": {"k": {"prompt": "  "}}})])
    )
    assert out["nodes"][0]["data"] == {"name": "x"}


def test_草稿_promptJson_是纯文本且与_prompt_相同时只丢_promptJson():
    # 富文本里没有富内容、纯文本部分与 prompt 相同 → 纯冗余。
    plain = '{"type":"doc","content":[{"type":"paragraph","content":[{"type":"text","text":"同一句"}]}]}'
    out = prune_canvas_file_for_persist(
        _canvas([
            _node("n", data={
                "popoverDraft": {"k": {"prompt": "同一句", "promptJson": plain, "dirty": True}}
            })
        ])
    )
    assert out["nodes"][0]["data"]["popoverDraft"] == {"k": {"prompt": "同一句", "dirty": True}}


def test_草稿_promptJson_有富内容时保留():
    # 反向用例：块类型不是 doc / paragraph（这里是 heading）就算富内容，是真信息。
    rich = '{"type":"doc","content":[{"type":"heading","content":[{"type":"text","text":"同一句"}]}]}'
    out = prune_canvas_file_for_persist(
        _canvas([
            _node("n", data={"popoverDraft": {"k": {"prompt": "同一句", "promptJson": rich}}})
        ])
    )
    assert "promptJson" in out["nodes"][0]["data"]["popoverDraft"]["k"]


def test_草稿_内联的_marks_不算富内容_只认节点类型():
    # Why 钉一个**反直觉**的行为：`src/canvas/prune.py` 的 `_analyze_prompt_json`
    # 内层 `walk_inline` 只看 `node.type` 是不是 `"text"`——**不看 marks**。
    # 所以加粗 / 斜体 / 链接标记都不会让它判成"有富内容"，promptJson 照样被当冗余删掉。
    # 这是既定口径，不是 bug。
    marked = (
        '{"type":"doc","content":[{"type":"paragraph","content":'
        '[{"type":"text","text":"同一句","marks":[{"type":"bold"}]}]}]}'
    )
    out = prune_canvas_file_for_persist(
        _canvas([
            _node("n", data={"popoverDraft": {"k": {"prompt": "同一句", "promptJson": marked}}})
        ])
    )
    assert "promptJson" not in out["nodes"][0]["data"]["popoverDraft"]["k"]


def test_hiddenAssetIds_里已回到画布的资产被摘掉():
    source = _canvas([_node("n1", assetId="a1")])
    source["hiddenAssetIds"] = ["a1", "a2"]
    out = prune_canvas_file_for_persist(source)
    assert out["hiddenAssetIds"] == ["a2"]


def test_hiddenAssetIds_认_data_里的_assetId_所以必须排在节点裁剪之前():
    # `reconcile_hidden_asset_ids` 要读 `node.data.assetId`——而这个键**随后就会被裁掉**。
    # 顺序反了就永远读不到它，隐藏集永远清不干净。
    source = _canvas([_node("n1", data={"assetId": "a1"})])
    source["hiddenAssetIds"] = ["a1"]
    out = prune_canvas_file_for_persist(source)
    assert "hiddenAssetIds" not in out


def test_hiddenAssetIds_滤空后是删键不是留空数组():
    source = _canvas([_node("n1", assetId="a1")])
    source["hiddenAssetIds"] = ["a1"]
    out = prune_canvas_file_for_persist(source)
    assert "hiddenAssetIds" not in out


def test_什么都没变时返回入参本身():
    # 未改动时返回入参本身——调用方（哈希去重那条路）靠对象同一性判
    # "这次要不要碰磁盘"。
    source = _canvas([_node("n1", data={"keep": 1})])
    assert prune_canvas_file_for_persist(source) is source


def test_collect_ids():
    canvas = _canvas(
        [_node("n1"), _node("n2")],
        edges=[{"id": "e1", "source": "n1", "target": "n2", "type": "derivation"}],
    )
    node_ids, edge_ids = collect_ids(canvas)
    assert node_ids == {"n1", "n2"}
    assert edge_ids == {"e1"}


# ── 资产判据、隐藏集成员语义与草稿桶的边界态 ──────────────────────────
#
# 这一段钉的是几条静默失效的边界格——它们的共同点是
# "错了不报错，只让盘上多一个键或少一个键"。


def test_资产判据是_length_大于零_不是_非空字符串():
    # 判据是 `src/canvas/prune.py` 的 `_js_has_asset_id`（`assetId != null` 且
    # `assetId.length > 0`）。
    # 有资产（→ 投影键剥掉）的取值：`["a"]` / `{length:1}` / `{length:0.5}` /
    # `{length:"3"}` / `{length:true}`。
    # 不算有资产（→ 整条保留）的取值：`{}` / `{length:0}` / `{length:-1}` /
    # `{length:"abc"}` / `{length:null}` / `0` / `true`。
    # Why 值得单列：判据若窄一格（写成
    # `isinstance(asset_id, str) and asset_id != ""`），`assetId` 是非空数组 /
    # `{length:1}` 的节点会**该剥没剥**——投影键留在权威文件里。
    # ★ P-283 之后判别用的是 `model`（`prompt` 已停剪，不再能判别
    # `_js_has_asset_id`）。
    for asset_id in (["a"], {"length": 1}, {"length": 0.5}, {"length": "3"}, {"length": True}):
        out = prune_canvas_file_for_persist(
            _canvas([_node("n", assetId=asset_id, data={"model": "猫", "keep": 1})])
        )
        assert out["nodes"][0]["data"] == {"keep": 1}, asset_id
    for asset_id in ({}, {"length": 0}, {"length": -1}, {"length": "abc"}, {"length": None}, 0, True):
        out = prune_canvas_file_for_persist(
            _canvas([_node("n", assetId=asset_id, data={"model": "猫", "keep": 1})])
        )
        assert out["nodes"][0]["data"] == {"model": "猫", "keep": 1}, asset_id


def test_隐藏集判成员按_SameValueZero_布尔与数字是两项():
    # 隐藏集的成员判据是 `src/canvas/prune.py` 的 `_same_value_zero_key`
    # （JS `Set` 的 SameValueZero）：`false` 与 `0`（`true` 与 `1`）在里面是
    # **两项**。Python 的 `set` 按 `hash` + `==`，`False == 0` 成立 →
    # 判成"命中" → **多清一项**，那条资产又冒回画布上。
    # `id: 0` + `hiddenAssetIds: [false]` ⇒ 返回入参本身。
    for node_id, hidden in ((0, False), (1, True), (False, 0)):
        source = {
            "version": 1, "mode": "free", "nodes": [{"id": node_id}],
            "edges": [], "hiddenAssetIds": [hidden],
        }
        assert prune_canvas_file_for_persist(source) is source, (node_id, hidden)


def test_缺_id_的节点不被_hiddenAssetIds_里的_null_命中():
    # `{nodes:[{}], hiddenAssetIds:[null]}` ⇒ 返回入参本身；`{nodes:[{id:null}]}`
    # 那种才会命中（`null` 与 `null` 在 `Set` 里是一项）。
    # 理由：缺 id 时加进隐藏集的是 `undefined`，而 `undefined` 与 `null`
    # 不是同一个值——两个都翻成 Python 的 `None` 会让缺 id 的节点被误清。
    missing_id = {
        "version": 1, "mode": "free", "nodes": [{}], "edges": [], "hiddenAssetIds": [None],
    }
    assert prune_canvas_file_for_persist(missing_id) is missing_id
    null_id = {
        "version": 1, "mode": "free", "nodes": [{"id": None}], "edges": [],
        "hiddenAssetIds": [None],
    }
    assert "hiddenAssetIds" not in prune_canvas_file_for_persist(null_id)


def test_边不是数组时抛_不是静默当成空数组():
    # 边的处理形如 `(edges ?? []).map(...)`——`??` **只挡 null 与
    # undefined**，`0` / `false` / `""` 都过得去、随后在 `.map` 上抛 TypeError
    # （`0`/`false`/`""`/`{}`/`5`/`"ab"` 全抛），**整次保存失败**。
    # 若用 `or []` 兜底，会把这几个假值静默吞成空数组——把这种画布写到盘上。
    # `edges: null` 与缺键不抛（那是 `??` 管的两格）。
    for bad in (0, False, "", {}, 5, "ab"):
        with pytest.raises(TypeError):
            prune_canvas_file_for_persist(
                {"version": 1, "mode": "free", "nodes": [], "edges": bad}  # type: ignore[typeddict-item]
            )
    for fine in (None, []):
        assert prune_canvas_file_for_persist(
            {"version": 1, "mode": "free", "nodes": [], "edges": fine}  # type: ignore[typeddict-item]
        )


def test_节点是字符串时容忍_我们也不崩():
    # `{nodes:["x"]}` ⇒ 返回入参本身（`"x".data` / `"x".assetId` / `"x".id`
    # 全是 `undefined` ⇒ 假值判据为真 ⇒ 整条跳过，节点身份都不变）。
    # 若直接 `node.get(...)` 会当场 AttributeError——把一次本可完成的保存打断。
    # （`nodes: [null]` 是**另一个**格子：`null.data` 在 JS 里也抛，这条不覆盖它。）
    source = {"version": 1, "mode": "free", "nodes": ["x"], "edges": []}
    assert prune_canvas_file_for_persist(source) is source
    with_hidden = {
        "version": 1, "mode": "free", "nodes": ["x"], "edges": [], "hiddenAssetIds": ["a"],
    }
    assert prune_canvas_file_for_persist(with_hidden) is with_hidden


def test_草稿区是非空数组时整块删掉():
    # `{popoverDraft:["x"],keep:1}` ⇒ `{keep:1}`（整块 `popoverDraft` 删）。
    # 理由：守卫要求真值且 `typeof` 为 `"object"`——数组过得去，
    # 而数组的条目给到的是**下标键** `"0"`，那条草稿既没 `prompt`
    # 也不 `dirty` ⇒ 整块没有留的理由。
    out = prune_canvas_file_for_persist(
        _canvas([_node("n", data={"popoverDraft": ["x"], "keep": 1})])
    )
    assert out["nodes"][0]["data"] == {"keep": 1}


def test_草稿_promptJson_行内元素是数组时算富内容_不许删():
    # 行内那个 `[]` 的 `typeof` 是 `"object"` ⇒ 它的 `type` 不是 `"text"`
    # ⇒ **判成有富内容** ⇒ `promptJson` 留下。
    # 判据若窄一格（`isinstance(node, dict)`）会把这一条当纯冗余删掉——
    # 而它是富文本载荷。
    inline_array = (
        '{"type":"doc","content":[{"type":"paragraph","content":'
        '[{"type":"text","text":"同一句"},[]]}]}'
    )
    out = prune_canvas_file_for_persist(
        _canvas([
            _node("n", data={
                "popoverDraft": {"k": {"prompt": "同一句", "promptJson": inline_array}}
            })
        ])
    )
    assert "promptJson" in out["nodes"][0]["data"]["popoverDraft"]["k"]
