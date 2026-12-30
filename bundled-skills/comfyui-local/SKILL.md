---
name: comfyui-local
description: 在本地 ComfyUI 上按货单选择工作流、预检、提交并观察生成结果。
summary-cn: 本地 ComfyUI 工作流的选择、预检、提交与状态观察
display-name-zh: 本地生成（ComfyUI）
tag-cn: 本地生成
tag-en: comfyui
version: "0.1.0"
trigger-words: 本地生成, ComfyUI 工作流, 跑工作流, 生成图片, 生成视频, 模型包
creator: Stardust Canvas
source: original
---

# 本地生成（ComfyUI）

本技能教 agent 走本地 ComfyUI 主链：先读运行时与模型包状态，再从工作流货单里选件，预检通过后提交，最后按批次状态观察结果。所有参数以货单声明为准，不造未声明参数。

## 一、何时用

- 用户要在本地 ComfyUI 上生成图片或视频，并使用画布工作流库里的策展工作流。
- 用户要确认某个工作流能不能跑、缺哪些输入或模型。
- 用户要查看一条已提交批次的运行状态。
- 用户要确认本地运行时或模型包是否就绪。

不适用：云端生成、直接调用模型 API、任意自定义节点脚本、或工作流库里不存在的工作流。

## 二、前置检查

1. **运行时**：先调 `comfyui_runtime`，`action` 固定 `status`。读快照确认是否已安装、是否在运行。只读工具不会安装或启动任何东西。
2. **模型包**：再调 `model_packs`，`action` 固定 `status`。快照里会列出缺失文件与当前安装／取消操作；缺模型时不要提交生成。
3. **选工作流**：调 `list_comfyui_workflow`（无参数）拿到货单清单，用**精确的** `workflow_id` 或标题定位，不要凭记忆编 id。
4. **读声明**：调 `get_comfyui_workflow`，传 `workflow_id`，并把 `include_graph` 与 `include_parameters` 都设为 true。节点 id、输入名、可调参数与默认值以这次返回的货单为准。
5. **用户意图**：确认数量、尺寸、时长、是否替换画布源节点；货单没有声明的参数不要自己加。

## 三、步骤

### 1. 状态就绪确认

- `comfyui_runtime` 返回未安装或未运行：如实告诉用户，并说明安装／启动需要用户确认；不要在未就绪时提交任务。
- `model_packs` 返回缺件：把缺失文件名列给用户；安装模型包同样需要确认。

### 2. 选件与读货单

- `list_comfyui_workflow` → 选一条，记录 `workflow_id`。
- `get_comfyui_workflow` → 读 `include_parameters: true` 的声明面，确认：
  - 有哪些可执行节点、每个节点的输入名；
  - 哪些参数可改、取值范围是什么；
  - 哪些输入是媒体文件、哪些是标量。

### 3. 预检

调 `workflow_preflight`，传 `workflow_id` 与本次要用的 `input_values`；需要替换素材时用 `repair_operations` 在临时副本上验证候选输入。读返回的 `ready`、`issues`、`model_dependencies` 与生效值。

`ready: false` 是**有效的预检结果**（找到了缺失输入），不是工具报错；必须把 `issues` 原样交给用户处理，不能绕过预检直接提交。

### 4. 提交

预检通过后调 `run_comfyui_workflow`：

- 用 `workflow_id` 或 `source_node_id` 定位，两者最多给一个；id 只用来自己从货单清单里挑出来的精确值。
- `input_values` 用**精确的可执行节点 id 与输入名**逐项给值，不要按节点类型猜语义。
- `input_bindings` 只接受来自用户附件、确认界面或画布节点详情里的**真实工作区路径**，不要编路径。
- `overrides` 只对兼容的 KSampler 工作流使用；新工作流优先用 `input_values`。
- `count` 是一次生成数量；`review_mode` 只影响确认界面展示。
- 该工具需要用户确认；等用户批准后再提交。
- 工具会等到批次终态并回执；记住回执里的批次 id（`task_id`）。

### 5. 观察与交付

- 已提交的批次需要继续观察时，用 `get_comfyui_run_status`，`batch_id` 传提交回执里的 `task_id`，`max_wait_seconds` 按需要设置。
- 产物落点与画布节点 id 以回执为准；向用户回报成品路径、节点 id、批次终态与失败的输出项。
- 不要重复提交同一批次来“催快”；重复提交会占用同一张显卡并可能产生重复产物。

## 四、失败处理

- **运行时未就绪**：明确说“本地 ComfyUI 未安装／未运行”，不要用云端结果冒充本地结果。
- **模型包缺失**：列出快照里的缺失文件与模型包名；安装或取消都要用户确认。
- **预检 `ready: false`**：把 `issues` 与 `model_dependencies` 原文交给用户；不要改工作流硬跑。
- **提交被确认门拦下**：说明需要用户批准，不要尝试绕过确认。
- **批次失败或超时**：保留回执原文；先看批次终态与输出项，不要盲目重提。
- **批次不存在**：`get_comfyui_run_status` 报找不到时，先查画布与服务器日志，不要立刻重提。
- **任何失败都要报错误原文**，不静默、不把失败说成成功。

## 五、边界

- 参数只认货单声明：节点 id、输入名、取值范围来自 `get_comfyui_workflow` 的当前返回，不造未声明参数。
- 不并发提交多条批次抢同一张显卡；同一运行时一次跑一条主链。
- 不下载、不替换模型文件；模型缺失只通过模型包工具走确认安装。
- 不修改已存工作流；需要改参数时用本次运行的 `input_values`，不要在未确认的情况下改库。
- 不处理云端轨；云端生成不在本技能范围。
- 长任务先说明等待时间；`run_comfyui_workflow` 会等整批跑完，期间不要重复发。
- 不承诺未在回执里出现的产物；交付前核对批次终态与画布节点。

## 来源

本技能由 Stardust Canvas 原创编写（source: original），只借用通用技能目录结构，不包含任何第三方技能文本。
