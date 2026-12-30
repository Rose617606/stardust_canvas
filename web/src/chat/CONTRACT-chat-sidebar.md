# 聊天框（右栏）契约 —— 测试点清单（测试先行）

> **对象**：WIP `4974496d`（`web/src/chat/AgentChatSidebar.tsx` / `chatMessages.ts` /
> `useAgentChat.ts`，及 `web/src/canvas/canvasSocket.ts` 的 `send` / `subscribe` 扩口）。
> **本文件是这一 lane 的行为契约**：测试只按本文件写；实现与它冲突时以本文件为准。
>
> **判据来源分三种，逐条标注**：
> - `【控制者】`＝本轮派单第 1 节的五条要求；
> - `【WIP】`＝WIP 已落地的符号/行为（只作为"现状锚"，不是行为依据）；
> - `【自定】`＝本契约先定下来的形态，写明理由。
>
> **帧契约的单一事实来源**＝《智能体聊天窗口帧协议契约》（内部设计文档）（下称"帧契约"）。
> 本文件只写**聊天窗这一侧**的消费/生产行为，不重抄帧字段表。

---

## 0. 测试环境与锚点

- runner：`node node_modules/vitest/vitest.mjs run --dir src <文件>`（`web/` 下；不用 `npx`）。
- 环境：jsdom + `@testing-library/react`；`node_modules` 为只读 junction（见交付报告）。
- **DOM 锚（本版自定义的测试锚）**：

| 锚 | 元素 |
|---|---|
| `canvas-chat-launcher` | 画布右上角触发钮 |
| `agent-chat-input` | 输入框（textarea） |
| `agent-chat-messages` | 消息滚动区（`role="log"`） |
| `agent-chat-user-message` | 用户文本行 |
| `agent-chat-assistant-message` | 助手文本行（流式时须带 `data-streaming="true"`） |
| `agent-chat-thinking` | 思考块（**默认折叠**，P-225） |
| `agent-chat-tool-step` | 工具步骤行（**默认折叠**，P-225） |
| `agent-chat-process-group` | 过程步骤组：**连续 ≥2 条**过程行收成一行摘要（**默认折叠**，P-225 第二刀）；`data-status` ∈ `running` / `error` / `done` |
| `agent-chat-process-group-failure` | 收起态摘要里的失败图标（`aria-hidden`；失败另有文字“失败 N”，不只靠颜色） |
| `agent-chat-error` | 错误块（`role="alert"`） |
| `agent-chat-cancelled` | 已停止行 |
| `agent-chat-file-added` | 文件行 |
| `agent-chat-busy` | 忙碌提示（`role="status"`） |
| `agent-chat-notice` | 非错误系统提示 |
| `agent-chat-connection` | 连接状态点 |

- 面板：`id="agent-chat-panel"`；触发钮 `aria-expanded` / `aria-controls="agent-chat-panel"`。
- 停止钮 `aria-label="停止"`；发送钮 `aria-label="发送消息"`；关闭钮 `aria-label="关闭"`。
- **收帧边界**＝`useAgentChat`（订阅 socket 的地方）。纯 reducer `reduceAgentChat` 保持纯函数：
  畸形帧只"不改变状态"，**日志由 hook 边界打**（`console.warn`，前缀 `[agent-chat]`）。
  非 chat 帧（`canvas_updated` / `pong` / …）属于别的 lane：**静默忽略，不告警**。
- 测试替身：假 `CanvasSocket`（`isConnected` / `send` / `subscribe` / `subscribeConnection`），
  不启动真 WS；这与 `vitest.setup.ts` 的垫片同一条理由。

### 0.1 "帧必含字段"的口径（不把三种帧压成一种）

【控制者】要求"上行/下行必含 `content`、`session_id`、`client_message_id`"。三种帧的
形状不同（帧契约 §2.1／§3.3／§3.4／§3.5／§4），逐帧落到本契约：

| 帧 | 必需字段（类型） | 依据 |
|---|---|---|
| 上行 `message` | `type:"message"`、`content:string`、`session_id:string`、`client_message_id:string`、`agent_type`（默认 `"general"`） | 帧契约 §2.1；`agent_type` 缺省时取 `"general"` |
| 下行 `message_received` / `message_accepted` / `message_started` | `client_message_id:string`、`session_id:string`、`timestamp:number`（整数毫秒；随帧存在，不参与上屏判定） | 帧契约 §3.3／§3.4 |
| 下行 `part_updated` | `part.id:string`（非空）、`part.type:string`（非空）、`session_id:string`；`part.type==="text"` 时 `part.text:string` | 网关 `_push_part_updated`（`{type:"part_updated", part, session_id}`）；`part` 形状＝opencode `TextPart` / `StepFinishPart`（SDK `types.gen.d.ts`） |
| 下行 `part_delta` | `partId:string`（非空）、`delta:string` | 帧契约 §4（`type: "part_delta",` / `partId,` / `delta`）；**这条帧没有 `session_id` / `client_message_id`**，不得强加 |
| 下行 `session_idle` | `session_id:string`；子会话带 `childSessionId:string` | 帧契约 §4（的消费）；子会话语义 逐字 `if (msg.type === "done" \|\| msg.type === "session_idle" && !msg.childSessionId) {` |
| 下行 `session_cancelled` / `done` | `session_id:string` | 网关 `_emit_cancel_end`：先 `broadcast({"type":"session_cancelled",...})`，再给发起连接 `{"type":"done",...}` |
| 下行 `error` | `content:string`（或 `error.user_message:string`）＋ `error.error_code:string` ＋ `error.retryable:boolean`；`session_id` **可缺** | 帧契约 §3.5 与 §3.1 的 ⚠️：`sendError` 有的调用**不传 `session_id`** |

"缺失/类型错 ⇒ 拒绝而不是静默"按上表逐帧执行：拒绝＝**状态不变**；可见＝hook 边界
`console.warn` 一条。**合法的异会话帧**（`session_id` 是别的会话）只丢弃、不告警。

### 0.2 测试直接引用的模块面（实现须保留）

| 模块 | 测试引用的符号 |
|---|---|
| `chatMessages.ts` | `CHAT_FRAME_TYPES`、`CHAT_MAX_CONTENT_LENGTH`、`CHAT_PENDING_REASON_AGENT_RUNNING`、`CHAT_PENDING_REASON_AWAITING_GATEWAY`、`CHAT_ACCEPTED_BY_PENDING_BRAIN`、`CHAT_CANCEL_ACK_TIMEOUT_MS`、`CHAT_CANCEL_PENDING_NOTICE`、`CHAT_CANCEL_COMPLETED_NOTICE`、`CHAT_CANCEL_TIMEOUT_NOTICE`、`createInitialChatState`、`createChatMessage`、`isAgentChatBusy`、`reduceAgentChat`；类型 `AgentChatState` / `ChatMessage` / `ChatMessageType` / `ChatMessageRole` |
| `useAgentChat.ts` | `useAgentChat`；类型 `AgentChatController` |
| `AgentChatSidebar.tsx` | `AgentChatSidebar`；**展示件 `ChatMessageRow`（须具名导出，见 §3 可测性要求）** |

这些符号是 WIP 已有的公开面；实现可以改内部结构，但这几条导出与语义须保留
（测试只按契约断言，不读内部字段）。

---

## 1. 右栏开合（【控制者】#1；形态【自定】＝用户 2026-10-23 拍板"右侧边栏、按钮弹出"）

> 开合形态＝画布右上角一颗按钮 + 右侧非模态抽屉；"关闭不丢会话/消息"见 CB-1.4。

**CB-1.1 初始关闭**
- Given 画布已挂载；When 未点触发钮；Then 面板不存在（`agent-chat-input` 查不到），
  触发钮 `aria-expanded="false"`，其余画布 UI 不受影响。
- 【控制者】#1；【WIP】`open` 初值 false（`useState(false)`）。

**CB-1.2 点击打开**
- Given 面板关闭；When 点 `canvas-chat-launcher`；Then 右侧面板出现
  （`#agent-chat-panel`，`data-slot="sheet-content"`），输入框可见，触发钮 `aria-expanded="true"`。
- 【WIP】`AgentChatSidebar` 的 `open` 状态与 `Sheet`（`side="right"`）。

**CB-1.3 关闭钮关闭**
- Given 面板打开；When 点 `aria-label="关闭"`；Then 面板内容移除，触发钮 `aria-expanded="false"`。
- 【WIP】`Sheet` 的 `onOpenChange={setOpen}` ＋ `SheetPrimitive.Close`（`components/ui/sheet.tsx`）。

**CB-1.4 关闭不丢消息、重开可续（同一会话）**
- Given 已发过一条消息 `A`；When 关闭再打开；Then `agent-chat-user-message` 仍显示 `A`；
  再发 `B` 时上行帧的 `session_id` 与 `A` 那次相同。
- 【WIP】hook 挂在 `AgentChatSidebar`（不随 `Sheet` 卸载）；`sessionId` 用 `useState` 固定。
- 【自定】关闭 UI 不换会话；本版只有内存态。

**CB-1.5 非模态**
- Given 面板打开；Then 没有遮罩（`[data-slot="sheet-overlay"]` 不存在），画布仍可交互
  （`modal={false}`；【自定】聊天窗要和画布同时用，压遮罩会让人误以为画布不可点）。

---

## 2. `message` 帧形状、拒收、回声/去重（【控制者】#2；口径见 §0.1）

**CB-2.1 上行 `message` 必需字段**
- Given 连接可用、输入 `"  你好  "`；When 发送；Then 恰好一帧：
  `type === "message"`，`content === "你好"`（首尾空白裁掉），`agent_type === "general"`，
  `session_id` 与 `client_message_id` 均为**非空字符串**。
- 帧形状：`type: "message"` / `content` / `agent_type: "general"` / `session_id` /
  `client_message_id`；`client_message_id` 由
  `requestedClientMessageId ?? crypto.randomUUID()` 生成。
- 【自定】首尾空白在发送口归一后再发（`content` 取裁切后的文本）。

**CB-2.2 `client_message_id` 逐发唯一、`session_id` 稳定**
- Given 连发两条（中间收到 `session_idle`）；Then 两个 `client_message_id` 不同、两个
  `session_id` 相同且非空。
- 【WIP】`createChatMessageId()`；`useState(createChatSessionId)`。

**CB-2.3 空/纯空白/超长不发送**
- Given 输入 `"   "`；When 发送；Then 返回 false、零帧、无错误气泡（由 UI 禁用兜底，不算异常）。
- Given 输入长度 > `CHAT_MAX_CONTENT_LENGTH`（100 000，帧契约 §2.2 闸③：
  发送前按 UTF-16 码元长度检查是否超上限）；When 发送；Then 返回 false、零帧，
  且 `console.warn` 一条（不能静默丢）。
- 【WIP】`CHAT_MAX_CONTENT_LENGTH = 100_000`。

**CB-2.4 下行 `message_accepted` 缺 `client_message_id` ⇒ 拒绝**
- Given 已发一条（busy＝`awaiting_gateway`）；When 收到
  `{type:"message_accepted", session_id, accepted_by:"opencode_http"}`；Then 状态不变
  （仍 `awaiting_gateway`），hook 边界 `console.warn` 一条。
- 依据：帧契约 §3.4 的守卫 `if (!clientMessageId || !session.runtimeSessionId) return;`
  （发送端构造该帧时必带 `clientMessageId`）——
  发送端不会发这种帧；收到即畸形。

**CB-2.5 下行 `message_accepted` 的 `client_message_id` 类型错 ⇒ 拒绝**
- Given 同上；When `client_message_id: 42`；Then 状态不变 + `console.warn`。

**CB-2.6 下行 receipt 缺 `session_id` ⇒ 拒绝**
- Given 已发一条；When `{type:"message_started", client_message_id:"<当前>"}`；Then 状态不变
  （不得转成 `agent_running`）+ `console.warn`。
- 另：`message_received` 缺 `client_message_id` 同样拒绝 + 告警。
- 依据：帧契约 §3.3 / §3.4 的两种收帧都带 `client_message_id` 与 `session_id`
  （`type: "message_received",` / `client_message_id: clientMessageId,` /
  `session_id: sessionId,`；同形）。

**CB-2.7 下行 `part_delta` 形状错 ⇒ 拒绝**
- Given 会话空闲；When `{type:"part_delta", partId:"p1"}`（缺 `delta`）或
  `{type:"part_delta", partId:123, delta:"x"}`；Then 不产生任何消息 + `console.warn`。
- 帧形状：`{type, partId, delta}`。

**CB-2.8 下行 `error` 无任何文本 ⇒ 拒绝**
- Given 会话空闲；When `{type:"error", error:{error_code:"X", retryable:false}}`（既无
  `content` 也无 `error.user_message`）；Then 不产生错误气泡 + `console.warn`。
- 依据：帧契约 §3.5 `sendError` 的 `content: userMessage,` 恒在。

**CB-2.9 非 chat 帧静默忽略**
- Given 面板打开；When 收到 `{type:"canvas_updated", ...}` 或 `{type:"pong"}`；Then 状态不变、
  **不告警**（画布广播也走同一 `subscribe`，把别人的帧当畸形刷日志＝噪音）。
- 【WIP】`canvasSocket.subscribe` 是"加法"第二消费者，收全量帧。

**CB-2.10 异会话帧丢弃**
- Given 当前 `session_id = S`；When 任意合法 chat 帧的 `session_id = "other"`；Then 状态不变、
  **不告警**（合法帧，只是不是这一条会话）。
- 【自定】本版单会话：`session_id` 不是本会话就丢，但**不把合法帧记成畸形**。

**CB-2.11 回声/去重**
- **11a** Given 已发一条（`client_message_id = C`）；When 收到 `message_received`（`C`）；
  Then 消息条数不变（receipt 从不上屏），仍只有一条用户气泡。
- **11b** When 同一条 `message_received` / `message_accepted` 各收两次；Then 仍只有一条用户气泡，
  `pendingReasons` 不重复累加。
- **11c** Given 已收到 `session_idle`（忙已清）；When 迟到的 `message_accepted`（`C`）到达；
  Then **不得复活 busy**（`pendingReasons` 仍为空）。
- **11d** Given 正在等 `C1`；When `message_accepted` 带 `C2`；Then 状态不变。
- receipt 帧（`message_received` / `message_accepted`）只改投递账本、不上屏。

**CB-2.12 `part_delta` 聚合与 `session_idle` 收口**
- Given 已发一条 `message`（`chat/sent` 开回合，`turnOpen=true`）；When 同 `partId` 两条
  delta `"你"`、`"好"`；Then 恰好一条助手消息 `"你好"`，
  `streaming === true`；When 根 `session_idle`；Then `streaming === false`、busy 清空。
- 【P-241 改写理由】增量只在打开回合内有效（CN-2）；空会话直接灌 delta 的旧用例不再成立。
- `part_delta` 把 `delta` 追加到该 `partId` 的流式文本；根 `session_idle` 清忙。

---

## 3. 消息行渲染（六类＋P-225 工具步骤）

**"六类"的口径**：按**渲染行**计——用户文本、助手文本（`text` 按 `role` 拆两类）、思考、
错误、已停止、文件。P-225 追加**工具步骤**为第七类（`tool_step`）；WIP 头注写的
"六种消息型"是旧口径（`text / thinking / error / cancelled / file_added`），以本节行清单为准。

**可测性要求（【自定】）**：`AgentChatSidebar.tsx` 必须**具名导出**展示件
`ChatMessageRow({ message, connected, busy, onRetry })`（纯展示，不碰 socket）。
理由：`thinking` / `file_added` 当前网关不推帧（帧契约 §4 只钉 `part_delta` / `session_idle`，
且两条都标"本包不建"），没有入口就无法在不改协议的前提下验这两类；导出行组件是
"模型与渲染都在"的最小验证面。未知类型降级也靠它验。

**CB-3.1 用户文本**
- Given `{role:"user", type:"text", content:"帮我画一只猫"}`；Then 渲染
  `agent-chat-user-message`，文本含原内容（右对齐气泡）。

**CB-3.2 助手文本（含流式锚）**
- Given `{role:"assistant", type:"text", content:"好的，正在画"}`；Then 渲染
  `agent-chat-assistant-message`，文本含内容；`streaming:true` 时该元素
  `data-streaming="true"`，`streaming:false` 时不带该值。
- 【自定】`data-streaming` 是给"还在长"这件事的判定锚（本版没有 Markdown 渲染层）。

**CB-3.3 思考块（P-225 改写：默认折叠）**
- Given `{type:"thinking", content:"先拆需求", streaming:true}`；Then `agent-chat-thinking`
  内按钮 `aria-expanded="false"`，文案"思考中…"，**内容不在 DOM**；When 点按钮；
  Then `aria-expanded="true"`、内容可见；When 同一消息 `streaming` 变 false（常态重渲染）；
  Then **保持用户展开态**（`aria-expanded="true"`），文案"已思考"。
- 【P-225 用户口径】「中间过程不要在 UI 里面显示 或者折叠」——旧行为“流式展开、结束
  自动收起”被推翻：默认一律折叠，展开与否只由用户点击决定。
- 组件：shadcn `Collapsible`（`components/ui/collapsible.tsx`），Radix 提供
  `button` + `aria-expanded` + Enter/Space 可达。

**CB-3.8 工具步骤（P-225 新增）**
- Given `{type:"tool_step", title:"bash", toolStatus:"completed", content:"输出：…"}`；
  Then `agent-chat-tool-step` 的触发件是原生 `button`、`aria-expanded="false"`，
  摘要行显示标题与状态，**详情不在 DOM**；When 点击；Then 详情可见；
  When 同一行快照更新（running → error/completed）；Then 保持用户展开态。
- 【P-225 用户口径】工具调用同属“中间过程”，默认折叠。
- 数据来源：OpenCode `ToolPart` 的 `tool` / `state.status` / `state.title` /
  `state.input` / `state.output` / `state.error`（网关 `part_updated` 透传）。

**CB-3.9 过程步骤组（P-225 第二刀：一次回复只留一行摘要）**
- Given 一次回复里**连续** 3 条过程行（reasoning / tool 的任意组合）＋最终回答；
  Then 只渲染 **1 个** `agent-chat-process-group`，收起态触发件 `aria-expanded="false"`，
  **三个步骤行都不在 DOM**；最终回答（`agent-chat-assistant-message`）仍在原位可见。
- **摘要文案（实现口径＝`chatProcessGroups.ts` 的 `summarizeProcessGroup`）**：整行为
  `[处理中：]N 个步骤（分句…）`，三条规则——
  ① 组内**仍有进行中步骤**时，行首带前缀「处理中：」（`PROCESS_GROUP_RUNNING_PREFIX`）；
  ② 括号内只列**非零**分类，顺序「已完成 x，失败 y，进行中 z」、以「，」分隔；
  计数为 0 的分类**不出现**（如「3 个步骤（已完成 2，失败 1）」）；
  ③ 全部步骤完成时括号内只有「全部完成」（`PROCESS_GROUP_ALL_DONE_TEXT`），不列数字。
- **组根 `data-status`**（取值集合见 §0 锚表：`running` / `error` / `done`）：
  有失败步骤 ⇒ `error`（失败优先于进行中：既有失败又有进行中时仍为 `error`，
  文案行首同时保留「处理中：」）；否则有进行中 ⇒ `running`；否则 ⇒ `done`。
- When 点组触发件；Then `aria-expanded="true"`，组内逐条渲染
  `agent-chat-thinking` / `agent-chat-tool-step`（每条自身仍默认折叠详情）。
- **失败必须可见**：收起态文案含「失败 N」、组根 `data-status="error"`，并带
  `agent-chat-process-group-failure` 图标（文字 + 图标，不只靠颜色）；失败不会被藏进展开态。
- **单条过程行不套组**（它本身已是一行）；正文 / 错误 / 已停止 / 文件行会打断分组，
  两段过程行各自成组，正文不改位。
- 组身份＝首条过程行 id：后续步骤追加不重置用户展开态。
- 依据＝用户 2026-10-24「agent的中间步骤不要显示了，太占对话框了」；形态【自定】。
  组件：shadcn `Collapsible`（`components/ui/collapsible.tsx`，官方 registry 源码为底）；
  版式参考 Ant Design `Collapse extra` / `ghost` / `custom` 的“标题 + 右端状态 + 旋转箭头”
  （只借结构，不引入 antd 组件）。

**CB-3.4 错误块**
- Given `{type:"error", content:"模型过载", error:{error_code:"MODEL_PROVIDER_ERROR",
  user_message:"模型过载", retryable:true}, retryPayload:"重试我"}`；Then `role="alert"` 的
  `agent-chat-error` 含"模型过载"与 `MODEL_PROVIDER_ERROR`、含"可重试"提示；有"重试"钮，
  点击回调收到 `"重试我"`。
- 反例：`retryable:false` 或 `retryPayload` 为空 ⇒ 无"重试"钮，文案"不可重试"。
- **手动钮，不自动重试**（出钮条件见 CB-5.3）。

**CB-3.5 已停止**
- Given `{type:"cancelled"}`；Then `agent-chat-cancelled`，文案"已停止"（Ban 图标 `aria-hidden`）。
- 【自定】文案固定为"已停止"。

**CB-3.6 文件**
- Given `{type:"file_added", content:"C:\\\\dir\\\\报告.pdf"}`；Then `agent-chat-file-added`
  显示 `报告.pdf`（只取 basename，不回显全路径）。行图标：回形针。

**CB-3.7 未知类型降级**
- Given `type:"system_note"`（模型外类型，强制断言）；Then 不渲染任何节点、不抛异常。

---

## 4. 停止（【控制者】#4）

**CB-4.1 停止钮只在忙时出现**
- Given 空闲；Then 显示发送钮（`aria-label="发送消息"`），没有停止钮；
- When 已发送、等待网关；Then 显示停止钮（`aria-label="停止"`），发送钮消失。

**CB-4.2 点停止发 `cancel`**
- Given busy（`awaiting_gateway`）；When 点停止；Then 恰好一帧：
  `{type:"cancel", session_id:<同一会话>, source:"message_stop_button", reason:"pending_reasons"}`。
- Given busy 的原因已变成 `agent_running`（先收到 `message_accepted`）；Then
  `reason:"agent_running"`。

**CB-4.3 点停止＝只表达请求（中间态，不写终态）**【P-241 改写】
- Given busy、尚未收到终态；When `stop()` 成功发出 `cancel` 帧；Then
  `cancelRequested=true`、`turnOpen` 仍真、`deltasClosed` 仍假、`pendingReasons` /
  `pendingClientMessageId` 保持；消息列表**零新增**；UI 显示 `正在停止…`，输入禁用、
  停止钮仍在（等待确认期间禁用）；同一 tick 再点停止：零新帧、返回 false。
- **Why 点击不写终态**：取消帧在网关串行收帧里可能排在 `message` 处理之后
  （`agent_gateway.py` 的 `_receive_loop` 串行 `await route_message`），点击瞬间服务端仍在
  产出；点击即关增量门会把迟到 delta 全部丢掉（P-241 的根因）。
- 【自定】本版内容权威是本地字符串累加，点击后仍须接收迟到增量；撤法＝回滚
  `chatMessages.ts` / `useAgentChat.ts` 的状态机。

**CB-4.4 增量门由首个终态关闭（不是由点击关闭）**【P-241 改写】
- Given 已成功发出 `cancel`、首个终态未到；When 迟到的 `part_delta` 到达；
  Then **照常追加**（助手文本单调不减；这是语义变更，不是放宽断言）。
- Given 首个终态已到（`session_cancelled` / `done` / 根 `session_idle` / `error`）；
  When 再收到 `part_delta`；Then 消息不再增长（直到下一次发送）。
- 例外：`part_updated` 是**全量快照**（服务端内容权威），不服从增量门，见 CB-4.10。
- 【控制者】#4“且不再追加增量”仍然成立——边界从“点击”移到“首个终态”。

**CB-4.5 `cancel` 发不出去**
- Given socket 发送返回 false；When 点停止；Then 错误气泡（`agent-chat-error`，文案含"停止请求"）、
  **保持 busy**（停止钮仍在）、不追加 `cancelled` 行、不置 `cancelRequested`（可再试）。
- 【WIP】`chat/cancel-failed` 的 `keepBusy: true`。

**CB-4.6 非忙点停止无效**
- Given 空闲；When 调 `stop()`；Then 返回 false、零帧。

**CB-4.7 完成赢 / 取消赢的判据** 【P-241 抓帧口径】
- 首个终态帧收口，只允许**一条**终态行（“已停止”与完成提示不得并存）。
- **结果与终态帧到达顺序无关**：本轮已见 `step-finish` ⇒ 即便 `session_cancelled` /
  `done`（abort 受理）先到，也按完成收口（不追加 `cancelled`，若停止中则留
  `notice="这一轮在停止生效前已经完成。"`）；未见 `step-finish` 时取消帧按取消收口。
- `session_cancelled` / `done`（未见 `step-finish`）首帧 ⇒ 取消收口：
  `markStreamingDone` + 恰好 1 条 `cancelled`、清忙、`deltasClosed=true`、`turnOpen=false`。
- 根 `session_idle` 首帧：
  - 非停止中（`cancelRequested=false`）⇒ 完成收口，**不追加** `cancelled`；
  - 停止中且本轮见过 `step-finish` ⇒ 完成赢：不追加 `cancelled`，
    `notice="这一轮在停止生效前已经完成。"`；
  - 停止中且**未**见 `step-finish` ⇒ 按取消收口（abort 诱导的 idle），不冒充完成。
- **`time.end` 不是完成判据**：抓帧 run3 的 text part 带 `time.end`，但回合实际被
  abort，且终止帧是 `session_cancelled` + `done` + `session_idle`、无 `step-finish`。
  完成证据只认 `step-finish` part 快照。
- **子会话 idle 不是根终态**：帧带非空 `childSessionId` ⇒ 忽略，不清忙、不收口。

**CB-4.8 重复 / 乱序终态：首帧赢、幂等**
- `session_cancelled` 两次、`session_cancelled` 后 `done`/`idle`、`idle` 后
  `session_cancelled`：只有首个终态改变状态；其**语义**由当时是否已见 `step-finish`
  决定（见 CB-4.7），不因后续帧改写；`turnOpen=false` 后的终态直接返回原状态；
  `cancelled` 行数始终 ≤ 1。

**CB-4.9 停止超时：本地安全阀**
- Given `cancelRequested=true`、`turnOpen=true`；When `CHAT_CANCEL_ACK_TIMEOUT_MS`
  （60 s）到期；Then 按取消收口（+1 `cancelled`），
  `notice="已停止（未收到服务端确认）"`、清忙、`console.warn` 记录会话与超时；
  不冒充完成；之后迟到的终态不再产生第二条终态行。
- Why 60 s：取消帧排队 10 s + abort 最坏 20 s + 首条消息建会话/等 SSE ~30 s；
  宁可多等，不可误判（误判会重新制造“UI 与会话不一致”）。

**CB-4.10 `part_updated` 全量快照** 【P-241 抓帧补】
- `part.type==="text"` 且 `role!=="user"`：按 `part.id` 替换同 part 文本；快照在
  取消/空闲态也接受（服务端内容权威，用于对齐 abort 截断点与导出全文）。
  它**不**写终态行、**不**复活忙态；终态后的快照不把行重新标成流式。
- `part.type==="step-finish"`：只记 `stepFinished=true`（回合完成证据），不建渲染行。
- `part.type==="reasoning"`：按 `part.id` 落一条 `thinking` 行（默认折叠）；后续同一
  part 的 `part_delta` 经 `AgentChatState.partKinds` 追加进该行，**不落成正文**。
- `part.type==="tool"`：按 `part.id` 落一条 `tool_step` 行（默认折叠；标题/状态/详情取
  `tool` / `state.*`）；工具的 `part_delta` 不上屏（详情以快照为权威）。
- **`part_delta` 的前置（P2-2 显式假设）**：同一 `partId` 的 `part_updated` 必须先到。
  依据＝网关 `_push_part_updated`：`part_delta` 只对**已存在**的 part 追加，没有创建帧的
  delta 一条都上不了屏。**未知 part 的 delta 一律丢弃，
  不猜成正文**——早到的 reasoning/tool 增量宁可丢，也不把内部推理泄漏成回答。
- 其他 part 型（step-start / snapshot / patch / …）本版不建渲染行。
- 空快照不截断已上屏内容（同正文规则）；终态后才到的过程行仍插在终态行之前。
- 残余：run2（服务端始终不发终态、也不发最终快照）时，UI 只能停在已收到的 delta，
  **无法与会话导出精确对齐**；60 s 兜底只关 UI 并标“未收到服务端确认”，不称等值。

---

## 5. busy / 错误态（【控制者】#5）

**CB-5.1 busy 锁输入与发送**
- Given 已发送、busy；Then 输入框 `disabled`，placeholder 含"agent 正在处理"，
  `send()` 返回 false 且零新帧；`agent-chat-busy`（`role="status"`）可见。
- busy 判据：`Boolean(agentRunning) || (pendingReasons?.length ?? 0) > 0`。

**CB-5.2 错误上屏且可恢复**
- Given busy；When 收到合法 `error` 帧（可带 `session_id`，也可不带——`sendError` 有的调用不传）；
  Then `agent-chat-error` 上屏、busy 清空、输入框恢复、随后可再次发送。
- 依据帧契约 §3.5；`session_idle` 也会清忙，但错误帧本身必须能把这一轮收口。

**CB-5.3 手动重试（不自动）**
- Given 可重试错误（`retryable:true`）且知道原始文案；When 错误出现但未点重试；Then 零新帧；
- When 点"重试"（或调 `retry(text)`）；Then 发一条新 `message` 帧：`content` 相同、
  `client_message_id` 是新的。
- 出钮条件：`retryable && onRetry` 同时为真；点击才 `onRetry()`。

**CB-5.4 未连接态**
- Given `socket.isConnected === false`；Then 输入框 placeholder 含"未连接"，发送钮
  `disabled`，`send()` 返回 false、零帧；When 连接状态变 true；Then 发送钮恢复可用。
- 【WIP】`subscribeConnection` 只报变化，初值取 `isConnected`。

**CB-5.5 发送失败**
- Given socket `send()` 返回 false；When 发送；Then **没有**用户气泡、出现错误气泡
  （文案含"没有发出去"）、`retryPayload` 保留原样、busy 清空。
- 发送失败不留乐观气泡。

**CB-5.6 `pending_brain` 受理（网关桩偏离②）**
- Given 已发送；When `message_accepted` 且 `accepted_by === "pending_brain"`；Then busy 清空、
  不出现助手文本、显示 `agent-chat-notice`，文案说明"这一轮不会产生回复"
  （不假装接通）。
- 依据：帧契约 §6.1 偏离②（服务端同名常量已随 2026-12-09 清理移除；本端保留兼容旧帧）；
  【WIP】`CHAT_PENDING_BRAIN_NOTICE`。

---

## 6. 本契约不覆盖（照实登记）

- 多会话 tab / 历史加载 / 会话切换：帧契约 §5 的 26 条未建；
- 附件、工具确认卡、模型/技能选择：帧契约 §6.2 第 6 条；
- `thinking` / `file_added` 的真实推帧入口：帧契约 §4 两帧都标"本包不建"，本版只验渲染；
- 无障碍全量审计（键盘 Tab 顺序、屏幕阅读器）：只验 `aria-*` / `role` 的契约点；
- 真机布局（宽度、滚动、遮挡）：属前端五件套的 playwright 面，不在本测试层。
