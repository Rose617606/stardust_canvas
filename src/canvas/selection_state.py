"""渲染端推上来的两个**内存态**：当前选中、全屏文本编辑器开着谁。

`POST selection` / `POST text-edit-state` 两条 204 把值推进来，`GET selection`
把它连同节点摘要一起读出去。**进程重启就没了**——内存态不持久化，是既有行为，不是缺陷。

| 符号 | 职责 |
|---|---|
| 构造 / 四个字段 | 工作区路径、选中 id 表、编辑器态，另配各自的工作区基线 |
| `set_selection` | 写入选中 id 表（与现有内容相同则早退） |
| `get_selection` | 回当前选中 id 表的拷贝 |
| `set_text_edit_state` | 写入全屏文本编辑器态 |
| `get_text_edit_state` | 回编辑器态的拷贝，没有则 `None` |
| `current_text_edit_state` | 回编辑器态；工作区不匹配就清空 |
| `current_selection` | 回选中 id 表；工作区不匹配就清空 |
| `get_selection_detail` | 出网读面：id 表 + 节点摘要 + 可选的编辑器态 |
| `build_editing_state` | 编辑器态 + 那个节点的摘要 |

## 那一层"工作区换了就丢掉"（`baseDir` 守卫）

选择与文本编辑**两项**状态各配了一个 `*BaseDir`。**它挡的不是并发，是换工作区**：
同一份内存里两套 `storage.baseDir` 交替出现时，旧工作区推上来的选中如果留着，
新工作区一打开就会"选着一堆它没有的节点"。

本仓库是**一个 app 一个工作区**（`create_app(canvas_path)`），所以这个分支在
正常路径上永远为假、永远走不到。**仍保留**：它是这条状态机的定义的一部分
（`set_selection` 里"没变就早退"那一句**必须先过这道守卫**，否则一次换工作区后的
相同入参会被当成"没变"而跳过——状态复制不过去，基线也刷不新）。

## `get_selection` 与 `get_selection_detail` 是两条路

`get_selection` 只回 id 表——**当前没有路由调它**，是给同进程的服务用的。
真正出网的是 `get_selection_detail`。本模块两个都在（前者是后者的输入），
但只有后者接在路由上。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Mapping, Sequence

from canvas.read_surface import summarize_nodes_by_ids

logger = logging.getLogger(__name__)


class CanvasSelectionState:
    """一个工作区的选中态 + 全屏编辑器态。**同一个 app 一个实例**。"""

    def __init__(self, workspace_dir: Path) -> None:
        self._base_dir = Path(workspace_dir)
        self._selected_node_ids: list[str] = []
        self._selection_base_dir: Path | None = None
        self._text_edit_state: dict[str, str] | None = None
        self._text_edit_base_dir: Path | None = None

    # ── 选中 ──────────────────────────────────────────────────────

    def set_selection(self, node_ids: Sequence[str]) -> None:
        """写入当前选中的 id 表；与现有内容相同就早退。

        Why 相同就早退：渲染端每次选中变化都推一次，而拖动一个已选中的节点会
        反复推同一份 id 表；不早退的话每一帧都重建一次数组，
        而这里多一条：状态的"版本"会动，将来若有订阅者会被无意义地唤醒。

        Why 早退**必须先过 baseDir 守卫**：换过工作区之后，选中 id 表
        还留着旧工作区那份；新工作区推上来的 id 表恰好一样时，
        "相同 → 早退"会让**基线停在旧的**上，下一次换回来又走一遍同样的错。
        """
        if self._selection_base_dir == self._base_dir:
            previous = self._selected_node_ids
            if len(previous) == len(node_ids) and all(
                previous[index] == node_ids[index] for index in range(len(previous))
            ):
                return
        self._selected_node_ids = list(node_ids)
        self._selection_base_dir = self._base_dir

    def get_selection(self) -> list[str]:
        """当前选中 id 表的一份拷贝。"""
        return list(self.current_selection())

    def current_selection(self) -> list[str]:
        """回当前选中的 id 表；**工作区不匹配就清空**。

        Why 清空而不是"原样返回"：一个跨工作区的旧选中会让 `get_selection_detail`
        拿着新工作区里不存在的 id 去查摘要——查出来是空表，客户端看到的是
        "我选的东西全没了"，而它其实只是**选错了工作区**。
        """
        if self._selection_base_dir != self._base_dir:
            self._selected_node_ids = []
            self._selection_base_dir = None
        return self._selected_node_ids

    # ── 全屏文本编辑器 ────────────────────────────────────────────

    def set_text_edit_state(self, state: Mapping[str, Any], active: bool) -> None:
        """写入全屏文本编辑器态；开与关的判据不一样。

        - `active: true` → **无条件覆盖**（新开的编辑器赢，哪怕上一个还开着）；
        - `active: false` → **只在"关的就是当前这个"时清**。

        Why 后者要同时比 `nodeId` **与** `editSessionId`：渲染端可能在编辑器 A 关闭
        的瞬间才把那次 close 推上来，而此时用户已经打开了编辑器 B。不比就清，
        等于**一个过期的关闭事件把新开的编辑器状态抹掉**——`GET selection` 于是
        回"没人在编辑"，客户端收起面板，用户正在打的字就没了。
        """
        if active:
            self._text_edit_state = {
                "nodeId": state["nodeId"],
                "editSessionId": state["editSessionId"],
            }
            self._text_edit_base_dir = self._base_dir
            return
        current = self.current_text_edit_state()
        if (
            current is not None
            and current["nodeId"] == state["nodeId"]
            and current["editSessionId"] == state["editSessionId"]
        ):
            self._text_edit_state = None
            self._text_edit_base_dir = None

    def get_text_edit_state(self) -> dict[str, str] | None:
        """回编辑器态的一份拷贝，没有则 `None`。"""
        current = self.current_text_edit_state()
        return dict(current) if current is not None else None

    def current_text_edit_state(self) -> dict[str, str] | None:
        """回编辑器态；工作区不匹配就清空。"""
        if self._text_edit_base_dir != self._base_dir:
            self._text_edit_state = None
            self._text_edit_base_dir = None
        return self._text_edit_state

    # ── 出网 ──────────────────────────────────────────────────────

    def get_selection_detail(
        self,
        canvas: Mapping[str, Any],
        asset_by_id: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, Any]:
        """出网读面：`{nodeIds, nodes, editing?}`。

        三处行为：

        1. **`editing` 先算**（在两条 return 之前）——一次 `GET selection` 要把
           "谁在编辑"带上，哪怕当前一个节点都没选；
        2. **空选中那一格不查画布**（`len(selection) == 0` 直接回两个空表），
           它仍然带上 `editing`；
        3. **`nodes` 跟随 `presentIds`**：`nodeIds` 回的是 `result.presentIds`
           ——**画布上已经没有的 id 被剔掉**，而不是原样回一份调用方点名过的表。
           客户端于是知道"你选的那个节点没了"，不用自己比对两个列表。
        """
        selection = self.current_selection()
        editing = self.build_editing_state(canvas, asset_by_id)
        if len(selection) == 0:
            body: dict[str, Any] = {"nodeIds": [], "nodes": []}
            if editing is not None:
                body["editing"] = editing
            return body
        result = summarize_nodes_by_ids(canvas, asset_by_id, selection)
        body = {"nodeIds": result["presentIds"], "nodes": result["summaries"]}
        if editing is not None:
            body["editing"] = editing
        return body

    def build_editing_state(
        self,
        canvas: Mapping[str, Any],
        asset_by_id: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, Any] | None:
        """编辑器态 + 那个节点的摘要。

        `node` 那一键**只在节点还在画布上时出现**（摘要非空才放）。
        `try/catch` 保留：这次摘要是尽力而为的附带信息，
        查不出来不该把 `GET selection` 拉成 500。
        """
        state = self.current_text_edit_state()
        if state is None:
            return None
        editing: dict[str, Any] = {
            "nodeId": state["nodeId"],
            "editSessionId": state["editSessionId"],
        }
        try:
            result = summarize_nodes_by_ids(canvas, asset_by_id, [state["nodeId"]])
            if len(result["summaries"]) > 0:
                editing["node"] = result["summaries"][0]
        except Exception:  # noqa: BLE001 — 附带信息不该拖垮整条读
            logger.warning(
                "selection editing-state summary failed for node %s",
                state["nodeId"],
                exc_info=True,
            )
        return editing
