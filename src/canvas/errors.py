"""画布写入路径的拒绝错误。

Why: 每个错误对应一个固定的 HTTP 状态码与业务码。
错误码字符串是**契约**，不变（映射见 server/app.py）。

⚠️ 两个 `CANVAS_*_SAVE_REJECTED` 码**不带 `_CODE` 后缀**——那是常量**变量名**的一部分，
不是值。把它们连后缀写成值会造成契约错误。
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    detail: str


class CanvasError(Exception):
    """画布写入路径所有拒绝错误的基类。"""


class CanvasInvalidSaveRejectedError(CanvasError):
    """第一道闸拒绝：结构非法。→ 409 CANVAS_INVALID_SAVE_REJECTED"""

    def __init__(self, issues: list[ValidationIssue]) -> None:
        self.issues = issues
        joined = ", ".join(i.code for i in issues)
        super().__init__(f"画布结构校验未通过：{joined}")


DestructiveRejectReason = Literal[
    "missing_deletion_evidence", "high_blast_confirmation_required"
]


class CanvasDestructiveSaveRejectedError(CanvasError):
    """第二道闸拒绝：删除未举证，或大删未确认。→ 409 CANVAS_DESTRUCTIVE_SAVE_REJECTED"""

    def __init__(
        self,
        current_count: int,
        incoming_count: int,
        missing_node_ids: list[str],
        missing_edge_ids: list[str],
        reason: DestructiveRejectReason,
    ) -> None:
        self.current_count = current_count
        self.incoming_count = incoming_count
        self.missing_node_ids = missing_node_ids
        self.missing_edge_ids = missing_edge_ids
        self.reason = reason
        super().__init__(
            f"破坏性画布保存被拒绝（{reason}）："
            f"{current_count} → {incoming_count}，"
            f"缺少删除证据的节点 {len(missing_node_ids)} 个、"
            f"边 {len(missing_edge_ids)} 条"
        )


StaleVersionRejectReason = Literal["stale_version", "missing_version"]

# 拒绝理由 → 出网文案。**两条 reason 两句话**（现场处置不同）：`stale_version` 是"这份图
# 不是基于盘上当前那一版"（别的写者改过盘），`missing_version` 是"这页根本不带凭证"
# （跑旧 bundle 的陈旧页——四卡那一笔的页族）。两句都带下一步（本边界的约定：
# 我们的错误消息要说清下一步，见 `AssetNotFoundError` 的同类说明）。
_STALE_VERSION_MESSAGE: dict[StaleVersionRejectReason, str] = {
    "stale_version": (
        "画布保存被拒绝：该请求所基于的基础版本已过期——这份文档载入之后，"
        "画布已被改动。请重新载入画布以完成对齐。"
    ),
    "missing_version": (
        "画布保存被拒绝：该请求没有携带基础版本凭证。"
        "请重新载入画布以获取当前版本。"
    ),
}


class CanvasStaleVersionRejectedError(CanvasError):
    """版本凭证不符（或没带）→ 409 `CANVAS_STALE_VERSION_REJECTED`。

    ⚠️ **本类是本仓新增的闸**：删除有闸（按 id 举证）、**加侧原本无闸**
    （`shrink_guard` 只算 disk∖incoming，"入站有、磁盘没有"从不进裁决）。
    此前收口时删掉的四张卡，被停在旧 bundle 上的页面整份写回、复活——这个闸就是为
    这一向补的。

    修法＝版本化乐观并发：页面**载入**画布时领一张凭证（＝盘上内容的稳定哈希，
    `service.canvas_version`，走 `GET /api/canvas` 的响应头），每次整份保存带回
    （`POST /api/canvas` 的请求头）。不符 ⇒ 拒——**绝不让陈旧整份写覆盖更新的
    服务端状态**。判定落在写漏斗里（`service._persist_pipeline` 的 ⑦′：两道闸之后、
    恢复点与落盘之前），拒绝时权威文件一个字节都不动，候选留证进隔离区。
    """

    def __init__(
        self,
        *,
        reason: StaleVersionRejectReason,
        provided_version: str | None,
        expected_version: str | None,
    ) -> None:
        self.reason = reason
        self.provided_version = provided_version
        self.expected_version = expected_version
        super().__init__(_STALE_VERSION_MESSAGE[reason])


class WorkspaceIdentityMismatchError(CanvasError):
    """跨进程身份不符。→ 409 WORKSPACE_IDENTITY_MISMATCH

    出网文案（契约，原样保留）：`message: "该画布写入方属于一个已失效的工作区运行时。"`

    ⚠️ 同一个码另有第二句话（中间件那条路："网关属于另一个工作区"）。本仓库没有那层
    中间件，路由层走不到它，所以这里只带栅栏这一句。将来若加中间件，**不要改本类**
    ——那是另一处抛点，由它自己的构造给出自己那句（同一个码两句话）。
    """

    def __init__(self) -> None:
        # Why 把出网文案写在这里而不是留空：本类之前不带 message，`str(error)` 于是
        # 是 `""`。任何走兜底 `{code, message}` 的路径都会**发一个空 message 出去**
        # ——客户端拿到 409 却不知道为什么。栅栏这一条只有一个抛点、只有一句话，
        # 让它自己带着，比在 HTTP 层再抄一遍少一处漂的机会。
        super().__init__("该画布写入方属于一个已失效的工作区运行时。")


class CanvasWriterFenceRequiredError(CanvasError):
    """跨进程身份缺失。→ 428 CANVAS_WRITER_FENCE_REQUIRED

    出网文案（契约，原样保留）：`message: "必须提供画布写入方的绑定与修订号。"`

    与上一条同理：之前 `str(error)` 是空串。它只在栅栏那一条路上抛，就一句话。
    """

    def __init__(self) -> None:
        super().__init__("必须提供画布写入方的绑定与修订号。")


class MediaNodeError(CanvasError):
    """把资产投影成节点（`media-node`）这一路的拒绝。"""


class AssetNotTrackedError(MediaNodeError):
    """这个路径上没有已入 vault 的资产。

    → 404。本边界的约定是「错误体必带码」，所以补一个（与 `INVALID_REQUEST` 同类）；
    出网文案按本边界的要求说清下一步。
    """

    def __init__(self, path: str) -> None:
        self.path = path
        super().__init__(
            f'该路径上没有已入册的资产："{path}"。请先把该媒体导入或生成到'
            "工作区资产库中，再重试。"
        )


class AssetNotFoundError(MediaNodeError):
    """按 **id** 查 vault 查不到那一行。

    → 404，与 `AssetNotTrackedError` **同码不同词**：那一条说的是"这个**路径**上没有
    入过库的资产"（`media-node` / `file-node` 按路径查），这一条说的是"这个 **id**
    没有对应的资产行"（`add-node` 按 id 查）。两者是不同的诊断——
    客户端给的是 id 还是路径，修的方向完全不同。

    消息以 `找不到该资产："<id>"` 开头并补一句下一步说明（本边界的约定是错误体
    必带码且消息要说清下一步）。
    """

    def __init__(self, asset_id: object) -> None:
        self.asset_id = asset_id
        super().__init__(
            f'找不到该资产："{asset_id}"。资产库中没有这个 id 对应的行。'
        )


class AssetNotPlaceableError(MediaNodeError):
    """资产的类型不是能当画布媒体的三种。

    → 400。**不是形状错误**（形状是好的，类型不对），所以不借用 `INVALID_REQUEST`：
    客户端要改的是"换一个资产"，不是"把 JSON 写对"。
    """

    def __init__(self, asset_type: object) -> None:
        self.asset_type = asset_type
        super().__init__(
            f'类型为 "{asset_type}" 的资产不能作为画布媒体放置。'
            "原创文本或表格内容请使用 canvas_write_node，kind=text 或 kind=table。"
        )


class ProjectAssetAnchorUnavailableError(MediaNodeError):
    """入参是一条项目资产锚点路径，而物化那套东西本仓库还没有。

    → 500。本仓在这条路上无法把锚点快照成工作区资产，所以**响亮地失败**，
    而不是让它落到 vault 里查不到、报一个指错方向的 404（「这个资产没入过库」）。
    """

    def __init__(self, path: str) -> None:
        self.path = path
        super().__init__(
            f'暂不支持放置项目资产锚点："{path}"。'
            "该锚定资产无法快照到工作区中。"
        )
