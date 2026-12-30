"""把一行资产投影成一个节点的 `data`。

这段代码短，但**三种不同的取值判据混在一起**，是最容易被压成一个判据的地方——
三个判据的差别各自都对应一种真实取值：

| 判据 | 用在 | 为什么 |
|---|---|---|
| JS 真值 | prompt / description / model / voiceId | 这几个字段是**文案**：空串等于没写，不该在节点上留一个空串 |
| 数组非空 | 三个参考 id 数组 | 空数组等于没引用；留一个 `[]` 会让"有没有参考图"这句话变成真 |
| 不为 `null`/`undefined` | width / height / duration | **`0` 是合法值**（一张 0 宽度的图仍然是一个事实），不能用真值判 |

压成一个判据的后果很具体：`width: 0` 被吞掉（图片尺寸缺失），
或者 `prompt: ""` 被存进节点（下游按"有提示词"分支走）。
"""

from typing import Any, Mapping

# 资产元数据里那些"是文案、空串算没写"的字段 → 节点 data 上的键名。
_TEXT_METADATA_KEYS: tuple[tuple[str, str], ...] = (
    ("prompt", "prompt"),
    ("description", "description"),
    ("model", "model"),
    ("voice_id", "voiceId"),
)

# 三个参考 id 数组：`("元数据键", "data 键")`。判据是"非空数组"。
_REFERENCE_METADATA_KEYS: tuple[tuple[str, str], ...] = (
    ("reference_images", "referenceImageIds"),
    ("reference_audios", "referenceAudioIds"),
    ("reference_videos", "referenceVideoIds"),
)

# 三个尺寸/时长：判据是 `!= null`——**`0` 也要抄过去**。
_NUMERIC_METADATA_KEYS: tuple[tuple[str, str], ...] = (
    ("width", "width"),
    ("height", "height"),
    ("duration", "duration"),
)


# 资产类型 → 节点类型。**`placeholder` / `group` / `sticker` 不在表里**——
# 它们不是从资产投影出来的（占位符是生成的槽位，组与贴纸没有资产行）。
_MEDIA_TYPE_TO_NODE_TYPE: Mapping[str, str] = {
    "image": "image",
    "video": "video",
    "audio": "audio",
    "text": "text",
    "file": "file",
}


def media_type_to_node_type(file_type: Any) -> str:
    """资产类型 → 节点类型。

    **默认落到 `file`**，不是 `image`。另有一处同类默认取 image，
    但这一处是 file——认不出来的东西当成"一个不认识的文件"，比当成一张图片诚实。

    Why 认不出来时**不抛错**：资产类型是开放集合（社区插件会加新的），
    抛错会让一个没见过的类型把整次拖拽变成 500。落成 file 至少能摆上画布。

    Why 先判 `isinstance(str)` 再查表：JS 的 `switch` 对**任何**值都只是落到 default，
    而 Python 的 `dict.get` 遇到**不可哈希**的键（dict / list）会当场抛 TypeError
    ——那正是"不抛错"这条承诺要挡的东西。（测试抓到的：`media_type_to_node_type({"a": 1})`
    直接 TypeError。）
    """
    if not isinstance(file_type, str):
        return "file"
    return _MEDIA_TYPE_TO_NODE_TYPE.get(file_type, "file")


def build_asset_node_data(
    asset: Mapping[str, Any], extra_data: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """一行资产 → 一个节点的 `data`。

    前两个键 `name` / `path` **无条件**写进去（哪怕它们是空串）——它们是节点指回资产的
    唯一凭据，缺了之后这个节点在画布上就是个没有来历的方块。
    """
    metadata = asset.get("metadata")
    metadata = metadata if isinstance(metadata, Mapping) else {}

    data: dict[str, Any] = {"name": asset.get("name"), "path": asset.get("path")}

    for metadata_key, data_key in _TEXT_METADATA_KEYS:
        value = metadata.get(metadata_key)
        # Why 真值：空串/None 都算"没写"。`0` 也落在这里——文案字段不该是数字。
        if value:
            data[data_key] = value

    for metadata_key, data_key in _REFERENCE_METADATA_KEYS:
        value = metadata.get(metadata_key)
        # Why 判长度而不是真值：空数组在 JS 里是**真**，按真值判会把它带过去。
        if isinstance(value, list) and len(value) > 0:
            data[data_key] = value

    for metadata_key, data_key in _NUMERIC_METADATA_KEYS:
        value = metadata.get(metadata_key)
        # Why `is not None` 而不是真值：**`0` 是合法尺寸**，不能用真假判。
        if value is not None:
            data[data_key] = value

    if extra_data:
        for key, value in extra_data.items():
            # Why 判 None 而不是真值：调用方给的就是权威值，`0` / `False` / `""`
            # 都可能是它想说的事。只挡"没给"。
            if value is not None:
                data[key] = value
    return data
