"""资产行 → 节点 data 的投影。

**三种取值判据混在一段代码里**，这是最容易写成同一条判据的地方。每一类各有一组用例，
因为它们的差别各自都对应一种真实取值。
"""

from canvas.asset_projection import build_asset_node_data, media_type_to_node_type


def _asset(**metadata: object) -> dict:
    return {"id": "a1", "type": "image", "name": "图.png", "path": "assets/图.png",
            "metadata": metadata}


# ── 无条件写进去的两个 ──────────────────────────────────────────────


def test_名字与路径无条件写进去_哪怕是空串():
    # 它们是节点指回资产的唯一凭据——缺了之后这个节点在画布上就是个没有来历的方块。
    data = build_asset_node_data({"id": "a1", "name": "", "path": ""})
    assert data == {"name": "", "path": ""}


# ── 文案字段：真值判据 ──────────────────────────────────────────────


def test_文案字段_空串等于没写():
    data = build_asset_node_data(_asset(prompt="", description="   ", model="H3"))
    assert "prompt" not in data  # 空串被真值判据吞掉
    # 注意：`"   "` 是**非空串**，JS 真值为真 → 会被写进去。它不是"空"。
    assert data["description"] == "   "
    assert data["model"] == "H3"


def test_文案字段_缺键也不出现():
    data = build_asset_node_data({"id": "a1", "name": "x", "path": "p"})
    for key in ("prompt", "description", "model", "voiceId"):
        assert key not in data, key


def test_voice_id_在节点上叫_voiceId():
    # 元数据键是下划线风格，节点 data 上是驼峰——两个命名空间不一样，别混成一个。
    data = build_asset_node_data(_asset(voice_id="v1"))
    assert data["voiceId"] == "v1"
    assert "voice_id" not in data


# ── 参考 id 数组：非空数组判据 ──────────────────────────────────────


def test_空数组等于没引用():
    # 留一个 [] 会让"有没有参考图"这句话变成真。
    data = build_asset_node_data(_asset(reference_images=[]))
    assert "referenceImageIds" not in data


def test_非空数组沿用_并且换成节点上的键名():
    data = build_asset_node_data(
        _asset(reference_images=["a1", "a2"], reference_audios=["v1"], reference_videos=["m1"])
    )
    assert data["referenceImageIds"] == ["a1", "a2"]
    assert data["referenceAudioIds"] == ["v1"]
    assert data["referenceVideoIds"] == ["m1"]


def test_参考数组形状不对时不抄():
    for bad in ("a1", {"a": 1}, 3):
        data = build_asset_node_data(_asset(reference_images=bad))
        assert "referenceImageIds" not in data, bad


# ── 尺寸与时长：`!= null` 判据 ──────────────────────────────────────


def test_宽度为零也要抄过去():
    # Why 这条是三种判据里最容易写错的一处：`0` 是合法尺寸。
    # 用真值判断会把它吞掉——图片尺寸就此缺失。
    data = build_asset_node_data(_asset(width=0, height=0, duration=0))
    assert data["width"] == 0
    assert data["height"] == 0
    assert data["duration"] == 0


def test_尺寸缺失时不出现():
    data = build_asset_node_data(_asset())
    for key in ("width", "height", "duration"):
        assert key not in data, key


def test_显式_null_不抄():
    # `!= null` 同时排除 null 与 undefined——两者都算"没给"。
    data = build_asset_node_data(_asset(width=None, height=100))
    assert "width" not in data
    assert data["height"] == 100


# ── 额外数据 ────────────────────────────────────────────────────────


def test_额外数据覆盖同名字段():
    data = build_asset_node_data(_asset(prompt="原件"), extra_data={"prompt": "覆盖"})
    assert data["prompt"] == "覆盖"


def test_额外数据里为零或假值的照收():
    # 调用方给的就是权威值，0 / False / "" 都可能是它想说的事。只挡"没给"。
    data = build_asset_node_data(_asset(), extra_data={"displaySize": 0, "flag": False, "s": ""})
    assert data["displaySize"] == 0
    assert data["flag"] is False
    assert data["s"] == ""


def test_额外数据里为_None_的不抄():
    data = build_asset_node_data(_asset(), extra_data={"x": None, "y": 1})
    assert "x" not in data
    assert data["y"] == 1


def test_没有元数据也不炸():
    assert build_asset_node_data({"id": "a1", "name": "n", "path": "p"}) == {
        "name": "n",
        "path": "p",
    }


# ── 媒体类型 → 节点类型 ──────────────────────────────────────


def test_能认的五种():
    for kind in ("image", "video", "audio", "text", "file"):
        assert media_type_to_node_type(kind) == kind


def test_认不出来的落到_file_而不是_image():
    # Why 这条值得钉：**两个默认值不一样**——`defaultNodeSizeForType` 的默认
    # 是 image，而这一处是 file。把 image 那个默认套过来，就会让没见过的类型变成图片。
    # 认不出来时落成"文件"比落成"图片"诚实。
    for unknown in ("sticker", "table", "group", "placeholder", "weird", None, ""):
        assert media_type_to_node_type(unknown) == "file", unknown


def test_认不出来时不抛错():
    # 资产类型是开放集合（社区插件会加新的）——抛错会让一个没见过的类型
    # 把整次拖拽变成 500。落成 file 至少能摆上画布。
    assert media_type_to_node_type({"a": 1}) == "file"
