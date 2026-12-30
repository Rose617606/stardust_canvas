# 契约：FLUX3「全图像」lane（擦除／扩图／去背切 FLUX3 Klein）

> 基线：worktree `pair-flux3all-20261023`，detached @ WIP `aba19713`（2026-10-23）。
> 本文件只写**测试点与判据**，不含实现。实现方按本契约把红样变绿；测试由本 lane 先落。
>
> 用户拍板（2026-10-23）：「FLUX3 image 承担所有图像功能测试」。
> 因此红绘／擦除／扩图／去背四条操作的**产品默认本地轨**都指向 `flux3_klein_*`。
>
> ★ **B4b-1／B4b-2（2026-11-14）**：四份 FLUX3 图像编辑工作流＋t2i 接入官方 prompt upsampler（t2i 无 image 口、无 `fmt`，`raw` 直连 up）。
> `prompt` 的**产品落点改为 `raw.value`**（官方 i2i 上采样器的用户请求输入），
> 上采样器输出接 `pos.text`（`["up", 0]`）。货单新增
> `legacy_params.prompt → pos.text`，只用于兼容没有 `raw` 节点的旧用户工作流。
> 本文所有「`pos.text`＝用户提示词」的旧判据均按此改为「`raw.value`＝用户提示词
> ＋`pos.text` 接上采样器」。

## B4b-1 上采样器链（四份工作流一致）

```
raw.value ──► fmt(f_string＝官方 i2i 模板) ──► up.prompt
sys.value ──► up.system_prompt
up_clip ────► up.clip
load_source ► up.image
up.generated_text ──► pos.text（正向编码）
```

判据：`sys.value` 是官方 i2i system prompt 逐字（2677 字，sha256 `95cec384…dd3bf`）；
`up.sampling_mode = "on"` 且采样子参数是**扁平点前缀键**（嵌套 dict 在 0.42.1 报
`missing sampling_mode`）；`raw.value` 默认：erase/redraw 空串；outpaint/remove_bg 保留旧固定指令（202/177 字）；`reference_latents`／`neg` 不动；
四份 manifest 的 `bbox`／`mask` 等 ignored 声明一字不动。

## 0. 判据来源与红线

> 引用主键＝「路径 ＋ 符号名」；行号只是 **WIP `aba19713` 基线**上的附注（会漂，别当主键）。

| 判据 | 出处（WIP `aba19713` 实读） |
|---|---|
| 三条默认映射 | `src/canvas/media_editor.py` 的 `OPERATION_SPECS`（`local_workflow=` 行：擦除／扩图／去背；基线附注 `:334`／`:361`／`:390`） |
| 擦除缺省提示词 | `src/canvas/media_editor.py` 的 `DEFAULT_ERASE_PROMPT`；`src/server/routers/media_edit.py` 的 `erase_image`（基线附注 `:3307-3314`） |
| 擦除 DTO 新增格 | `src/server/routers/media_edit.py` 的 `ERASE_FIELDS`（含 `"prompt"`）、`_extract_erase_request`（`_check_optional`）、`erase_route`（传参） |
| 适配器按货单判「吃不吃框」 | `src/canvas/media_editor_local.py` 的 `LocalMediaEditor.run`（提前读工作流＋`consumes_bbox=`）、`_prepare_job`（不映射、不虚报）、`_workflow_declares_param` |
| 货单声明 | `comfyui-workflows/flux3_klein_erase.manifest.json`／`flux3_klein_outpaint.manifest.json`／`flux3_klein_remove_bg.manifest.json`／`iopaint_erase.manifest.json` 的 `params` 与 `ignored_params` |
| 提交图模板 | `comfyui-workflows/flux3_klein_{erase,outpaint,remove_bg}.json`（节点 id 实读：`load_source`／`pos`／`sink_*`） |
| UI 入口 | `web/src/edit/RegionSelectOverlay.tsx` 的 `REGION_SELECT_ERASE_PROMPT_PLACEHOLDER`／`handleConfirm`；`web/src/edit/cardEdit.ts` 的 `buildEraseCardBody`；`web/src/edit/mediaEditApi.ts` 的 `ERASE_KEYS`／`pickWireBody`；`web/src/nodes/MediaNode.tsx` 的 `submitRegion` |
| 选路缝 | `src/canvas/media_editor_local.py` 的 `resolve_local_workflow`（env `MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES`） |

**红线（工程规范 5／7 条）**：

- 声明 `ignored_params` 的参数**不许**注入提交图（尤其死端 `sink_*` 节点）；
- 声明 `params` 的参数**必须有落点**（节点 id 与输入名都真实存在）；
- 不许把「收下但没生效」报成 `applied_params`；
- 任何新行为都要有稳定回体；失败要响亮、在出网之前（若属可预判的输入问题）。

## C1. 三条映射（outpaint／erase／remove_bg → FLUX3）

> ★ **2026-10-25 订正（纪律 #35 划掉不删）**：用户改拍「3.1 先用 SDXL 1.0
> Inpainting（求稳）」⇒ `outpaint` 的产品默认改为 `sdxl_inpaint_outpaint`
> （见 `tests/engines/test_sdxl_inpaint_outpaint_workflow.py` 与
> `tests/canvas/test_outpaint_sdxl_inpaint.py`）。本表扩图那一行只作**回退轨**
> 判据（`MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES` 覆盖后仍成立）；~~三条默认映射~~
> 现为**两条默认 ＋ 一条回退**。

| 操作 | WIP 目标工作流 id | 依据 | 与旧默认的差别 |
|---|---|---|---|
| `erase` | `flux3_klein_erase` | `OPERATION_SPECS` 的擦除行（基线附注 `:334`） | 旧 `iopaint_erase`（框→蒙版）；新为**无框纯指令**，框被 ignored |
| `outpaint` | ~~`flux3_klein_outpaint`~~ **回退轨**（2026-10-25 起默认＝`sdxl_inpaint_outpaint`） | `OPERATION_SPECS` 的扩图行 | 旧 `qwen_image_outpaint`；616 的「扩图再议」已被 2026-10-23 拍板覆盖；2026-10-25 再改 SDXL |
| `remove-background` | `flux3_klein_remove_bg` | `OPERATION_SPECS` 的去背行（基线附注 `:390`） | 旧 `birefnet_remove_bg`（带 alpha）；新为**白底 RGB、无 alpha** |
| `redraw` | `flux3_klein_redraw`（653P 已切，不在本 lane 新增） | `OPERATION_SPECS` 的重绘行（基线附注 `:347`） | 不变 |

**C1.1 Given** 读 `OPERATION_SPECS`，**When** 取上述四条操作的 `local_workflow`，**Then** 逐条等于上表；且四条 FLUX3 工作流＋货单能被 `WorkflowLibrary.load()` 真正读出来（不是只有名字）。

**C1.2 Given** 四条 FLUX3 货单，**When** 检查 `params`／`ignored_params`，**Then** 两栏不相交；`params` 每个落点（含 `spots` 的每一格）的节点 id 与输入名都真实存在于同名 `.json` 提交图。

**C1.3（登记，不测）** 扩图前端「先合成扩边画布」与 FLUX3 模板自带扩边语义可能叠加——WIP 注释已登记为「未验面」（`OPERATION_SPECS` 的扩图行注释），需要真 GPU 出片验证，本 lane 不造真机红。

## C2. 擦除 prompt 入口

### C2.1 路由字段（只增不改）

- 字段名：`prompt`。
- 必填性：**可选**。缺省（键不在／`undefined`／`null`）与纯空白（按 JS `String.prototype.trim()` 口径，含 `﻿`）都视为「没给」。
- 类型校验：给了就必须是字符串；非字符串 ⇒ 400，句为 `prompt must be a string`（本族 `@IsOptional() @IsString()` 同形）。
- 长度：**未定义上限**（契约无此格；本 lane 不发明）。登记为后续可选项：若产品要加，建议与移物同口径 `≤500`（`MOVE_OBJECT_PROMPT_MAX_LENGTH`）。
- 校验次序：`image_data_uri` → `bboxes` → `bbox` → `prompt` → `resolution` → `aspect_ratio` → `source_node_id` → `filename`（WIP 实读次序）。

**C2.2 Given** `POST /api/edit/erase` 带合法框与 `resolution`，**When** 不带 `prompt`（或带 `null`／`" \t﻿ "`），**Then** 201，且执行体收到的 `job.params["prompt"]` **逐字等于** `DEFAULT_ERASE_PROMPT`：

```
Erase the selected object and reconstruct the area from the surrounding background.
```

**C2.3 Given** 同上，**When** 带 `prompt: "擦掉左边的人"`，**Then** 201，`job.params["prompt"]` 原样等于该串（不做 trim 改写；仅空白串才回落到默认句）。

**C2.4 Given** 同上，**When** `prompt` 给数字／对象，**Then** 400，`message == "prompt must be a string"`，且执行体一次都不被调用。

**C2.5 Given** **没有任何有效框**（`bboxes` 键不在／只给退化框），**When** 走擦除路由，**Then** 按 `prompt` 分两支：

- `prompt` 非空 ⇒ **201**（P-294 无框纯文字擦除；FLUX3 货单不消费框），执行体收到的 `job.params` **不含** `bboxes`／`bbox`，只带 `prompt`；
- `prompt` 为空／纯空白 ⇒ 仍是 500 三键＋原句 `SeedreamErase requires at least one valid bbox`，执行体不被调用（Seedream 空框语义照旧）。

> 注：显式 `bboxes: []` 会被 DTO 的 `ArrayMinSize(1)` **先拒成 400**，不走 C2.5；产品路径是"**键不在**"（前端 `buildEraseCardBody` 空框时省略该键）。

### C2.2 回体（applied／ignored）

**Given** 产品默认轨（FLUX3 擦除），**When** 路由带框＋resolution＋aspect_ratio（带不带 prompt 均可），**Then** 201 回体：

- `applied_params == ["prompt"]`；
- `ignored_params` 恰含 `resolution`／`aspect_ratio`／`bboxes`（或 `bbox`），每条原因非空，且原因来自 `flux3_klein_erase.manifest.json`；
- **不出现** `prompt` 在 `ignored_params`；
- 提交图里 `raw.inputs.value` 等于实际使用的提示词，`pos.inputs.text == ["up", 0]`
  （B4b-1 上采样器输出）；`sink_bboxes`／`sink_bbox`／`sink_resolution`／`sink_aspect_ratio` 保持模板原值（`"[]"`／`""`／`"1K"`／`0.0`）。

**Given** 同一作业带**多个框**，**When** 产品默认轨是 FLUX3，**Then** 不抛错（无框版不消费框），框全部出现在 `ignored_params["bboxes"]`（或 `bbox`）里，提交图里没有任何框值。这是**有意行为**：适配器只在货单声明 `bbox` 落点时才做「单框→四落点／多框拒绝」（`media_editor_local.py:876-882`）。

### C2.3 UI 入口

**Given** 打开擦除框选层，**When** 渲染，**Then** 出现提示词输入格（`data-testid="region-select-prompt"`），placeholder 为擦除专用文案（`REGION_SELECT_ERASE_PROMPT_PLACEHOLDER`，P-294 起明说「可不框，用文字描述要擦的对象」）；重绘层仍是原 placeholder。

**Given** 擦除层已框 ≥1 处、提示词为空，**When** 看确认按钮，**Then** **可点**（有框时提示词可选；`regionConfirmBlocker` 的擦除分支不得因空 prompt 拦）。

**Given** 擦除层没有框、输入了非空提示词，**When** 看确认按钮，**Then** **可点**（P-294：框是可选增强，无框纯文字擦除）；点「擦除」交回的 payload 带 `kind:"erase"`、`prompt` 原句、空 `bboxes`、`resolution`／`aspectRatio`／`imageDataUri`。

**Given** 擦除层既没有框、提示词也为空，**When** 看确认按钮，**Then** **禁用**，判词同时给出「框出区域」与「用文字描述」两条路。

**Given** `buildEraseCardBody`，**When** `prompt` 为 `undefined`／`""`／纯空白，**Then** 请求体**不含** `prompt` 键；**When** 非空，**Then** 含 `prompt` 且原样（不 trim）。**When** `bboxes` 为空数组，**Then** 请求体**不含** `bboxes` 键（P-294 无框纯文字擦除）；有框时既有六格（`image_data_uri`／`bboxes`／`aspect_ratio`（有才带）／`resolution`／`source_node_id`／`filename`）逐字不变。

**Given** `mediaEditClient.eraseImage`，**When** body 带 `prompt`，**Then** 网络体含 `prompt`（白名单 `ERASE_KEYS` 收它）；空串按既有 `pickWireBody` 口径不发。

**Given** 卡片层 `MediaNode` 收到擦除层交回的 payload，**When** 发请求，**Then** `eraseImage` 收到的体含 `prompt`（可空时由 builder 省略）。

## C3. `ignored_params` 如实（声明 ↔ 上屏 ↔ 提交图）

### C3.1 擦除（`flux3_klein_erase`）

- 货单：`params` = `source`／`image_paths`／`prompt`／`seed`／`width`／`height`；`ignored_params` = `bboxes`／`bbox`／`resolution`／`aspect_ratio`。
- **Given** 作业带 `bboxes`（单或多）／`resolution`／`aspect_ratio`／`prompt`，**When** 走本地轨，**Then**：
  - 提交图**只**把 `prompt` 写进 `raw.value`（B4b-1 上采样器输入），`pos.text` 保持上采样器连线 `["up", 0]`；`bboxes`／`bbox`／`resolution`／`aspect_ratio` 一个都不写；
  - `sink_*` 四个死端节点保持模板值；
  - 回体 `ignored_params` 四名如实带原因；`applied_params` 恰为 `("prompt",)`。
- **输出尺寸（E96-Ⅵ-12）Given** 源图 W×H，**When** 走本地轨，**Then** `latent` 与 `model_sampling` 的 width／height 都＝按源图比例算出的尺寸（长边上限 2048、按 16 取整），不是模板的 512×512；横图／竖图方向不翻转。**And** 数据目录里仍是旧货单（无 width／height 落点）时，适配器按节点类名补写，结果相同。

### C3.2 扩图（`flux3_klein_outpaint`——★2026-10-25 起仅为回退轨）

> 2026-10-25：产品默认改 `sdxl_inpaint_outpaint`；本节判据只在选路缝显式覆盖到
> `flux3_klein_outpaint` 时成立（用例已如此改造）。

- 货单 `ignored_params` = `resolution`／`aspect_ratio`；`params` 含 `prompt`，但**扩图路由不发 prompt**（`outpaint_image` 只传 resolution／aspect_ratio）。
- **Given** 扩图作业带 resolution／aspect_ratio，**When** 走本地轨，**Then** 回体 `applied_params == ()`、`ignored_params` 恰为这两名；扩图路由不发 prompt ⇒ `raw.value` 保持旧扩边默认（202 字）、`pos.text` 接 `["up", 0]`；`sink_resolution`／`sink_aspect_ratio` 保持 `"1K"`／`0.0`；提交图里不出现 `"2K"` 等设置值。

### C3.3 去背（`flux3_klein_remove_bg`）

- 货单 `ignored_params` = `resolution`／`aspect_ratio`，但去背路由**一个参数都不发**（`remove_background` 的 `params={}`）。
- **Given** 去背作业，**When** 走本地轨，**Then** 回体 `applied_params == ()`、`ignored_params == {}`（没有声明就不会上屏，不许无中生有）；提交图是 FLUX3 图（有 `unet`，**没有** `bg_model`／`LoadBackgroundRemovalModel`）；去背路由不发 prompt ⇒ `raw.value` 保持旧去背默认（177 字）、`pos.text` 接上采样器输出；输出按普通图片入册（不消费 alpha——白底 RGB 是本 lane 已登记的口径变化）。

### C3.4 IOPaint 回退轨（`iopaint_erase`）

- 货单：`params` = `source`／`bbox`／`image_paths`；`ignored_params` = `resolution`／`aspect_ratio`／`prompt`（WIP 新加，`:37`）。
- **Given** 经选路缝显式回退到 IOPaint，**When** 单框擦除，**Then** 提交图四个 `bbox_*` 落点各拿整框；`sink_resolution` 保持 `"1K"`；回体 `applied_params == ["bboxes"]`；`resolution`／`aspect_ratio`／`prompt` 在 `ignored_params` 里且原因非空。

## C4. qwen／IOPaint 回退路径不回归

**C4.1（选路缝仍生效）Given** 只给某一操作设 `MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES`，**When** 解析其余操作，**Then** 其余操作仍返回各自的产品默认（含三条 FLUX3）；被覆盖的那条返回覆盖 id。

**C4.2（擦除回退：用户没给 prompt 时，回体必须与切轨前一致）**
**Given** 选路缝把擦除钉回 `iopaint_erase`，请求**不带** `prompt`，**When** 走真路由＋真货单，**Then** 回体应与 2026-10-23 之前**逐字一致**：

```
applied_params == ["bboxes"]
ignored_params == {"resolution": <IOPaint 原因>, "aspect_ratio": <IOPaint 原因>}
```

**不许**多出 `prompt` 一条：用户没给提示词，服务层补的默认句是**适配器/服务内部事项**，把它报成「你给的 prompt 未生效」既不是用户输入，也让回退路径的回体漂移。

> ★ 本条的现状（WIP）：**红**。`erase_image` 无条件把默认句塞进 `params`（基线附注 `:3307-3314`），IOPaint 货单又把它列为 ignored ⇒ 回体多出 `prompt`。实现方可选两条修法：
> ①服务层只在用户真给了 prompt 时才放这格（FLUX3 的默认句下沉到本地适配器）；
> ②给 `_inject` 一个「这次是适配器补的，不要当用户输入上屏」的口径。
> **改哪条都行**，判据是 C4.2 与本契约 C2.2；但注意：若走①，C2.2 那条**服务层**断言（`job.params["prompt"] == 默认句`）需同步改成适配器口径；端到端那条
> `test_C2_真路由FLUX3擦除_未给prompt_默认句真进raw_value`（B4b-1 起判据为
> `raw.value == DEFAULT_ERASE_PROMPT` ＋ `pos.text == ["up", 0]`）**两种修法都必须绿**。

**C4.3（擦除回退：用户给了 prompt 时如实）Given** 同上但请求带 `prompt`，**When** 走 IOPaint 轨，**Then** `prompt` 必须出现在 `ignored_params`（IOPaint 不读它），原因点名 IOPaint／FLUX3 的区别；`applied_params` 仍是 `["bboxes"]`。

**C4.4（多框回退闸）Given** 同 C4.3 但框 ≥2，**When** 走 IOPaint 轨，**Then** 出网前 `MediaEditUnsupportedError`（路由 500 三键，`user_message` 说「一次只支持 1 个框／切云轨」），ComfyUI 一个请求都收不到。

**C4.5（重绘／扩图回退）Given** 选路缝把重绘钉回 `qwen_image_edit`／把扩图钉回 `qwen_image_outpaint`，**When** 跑既有作业，**Then** 蒙版链／固定提示词／回体形状与 653P 之前一致（既有用例继续绿；本 lane 只加一条扩图回退的提交体钉子）。

## C5. 既有用例与新契约的冲突（实现方必须同步更新，不属本 lane 新增红样）

WIP 切默认后，下列旧钉点与新契约相反，**当前就是红的**。实现方改测试时应按本契约更新期望，不是改产品去迁就旧钉：

| 文件 | 旧钉点（测试名／夹具名） | 冲突 |
|---|---|---|
| `tests/canvas/test_media_editor.py` | `test_653P_图像线默认映射_重绘切flux3_其余三条不切`（基线附注 `:263-281`） | 擦除=iopaint／扩图=qwen／去背=birefnet 与 C1 全部相反 |
| `tests/canvas/test_media_editor_local.py` | `_editor()` 夹具（基线附注 `:526-535`） | 临时库只写 `birefnet_remove_bg`，作业靠产品默认；默认改成 `flux3_klein_remove_bg` ⇒ 14 条用例报「工作流取不到」。夹具需写 flux3 货单或显式经选路缝钉旧工作流 |
| `tests/canvas/test_media_editor_local.py` | `test_擦除单框_映射成bbox_四个落点都拿到框`／`test_擦除多框_本地轨明确失败_不是201假成功`（基线附注 `:1430-1465`） | 期望 IOPaint 口径；默认已是 FLUX3 ⇒ 需显式覆盖回 `iopaint_erase` 才能保留旧口径 |
| `tests/server/test_media_edit_local_workflow_override_seam.py` | `test_有效覆盖_真库真货单真路由_提交体换成覆盖工作流` 里对 `OPERATION_SPECS[...].local_workflow` 的断言（基线附注 `:195`） | 去背默认已改 `flux3_klein_remove_bg` |
| `tests/server/test_media_edit_p46_real_manifest_seam.py` | `test_擦除单框_真货单四落点拿到框_ignored分辨率不注入`（基线附注 `:218-224`） | 默认已 FLUX3：回体 `applied == ["prompt"]`、框不注入；旧测需改成显式覆盖回 IOPaint（或按新默认重写） |
| `web/src/edit/RegionSelectOverlay.test.tsx` | `擦除不画提示词那一格；重绘画（提示词是重绘独有的必填格）`（基线附注 `:187-193`） | C2.3：擦除现在**要画** |

## C6. 未验面／边界（如实登记）

1. **无真 GPU**：本 lane 全部零真网、零显卡；FLUX3 权重（gated）与出片质量不在判据内。
2. **扩图叠加**：前端合成扩边画布＋FLUX3 模板扩边的语义叠加未验（C1.3）。
3. **去背产物为白底 RGB 无 alpha**：UI 按普通图片入册/显示；「先白底再抠图」若要第二步，另立 lane。
4. **擦除的框仍被 API 要求、却被 FLUX3 忽略**：这是过渡期的有意状态；用户可见的唯一说明是回体 `ignored_params`（卡面由 `editDoneText` 上屏）。若产品要求在框选层**事前**提示「FLUX3 不消费框」，应另立 UI 条目——本契约不把它判为红。
5. **提示词长度无上限**：照 WIP 现状；加限需产品拍板（建议 ≤500，与移物同口径）。
6. **`DEFAULT_ERASE_PROMPT` 是英文中性句**：FLUX3 的 CLIP 编码可吃；中文提示词同样可用（C2.3）。

## C7. 红样清单（新增测试 → 契约号）

| 测试 | 契约 | 预期 |
|---|---|---|
| `tests/canvas/test_media_editor_flux3_all_image.py::test_C1_三条图像操作默认映射到FLUX3` | C1.1 | 绿（WIP 已实现） |
| `...::test_C1_四条FLUX3货单_声明互不重叠且落点真实存在` | C1.2 | 绿 |
| `...::test_C2_擦除缺省提示词_逐字` | C2.2 | 绿 |
| `...::test_C3_FLUX3擦除_提示词注入_框与分辨率比例不注入且如实ignored` | C3.1 | 绿 |
| `...::test_C3_FLUX3擦除_多框不拒_框如实ignored` | C2.2／C3.1 | 绿 |
| `...::test_C3_FLUX3擦除_单框bbox也如实ignored` | C2.2／C3.1 | 绿 |
| `...::test_C3_FLUX3扩图回退轨_分辨率比例ignored_提示词走上采样器` | C3.2 | 绿 |
| `...::test_C3_FLUX3去背_空参数无ignored_源图注入` | C3.3 | 绿 |
| `...::test_C4_选路缝_只换被覆盖的操作_其余仍走FLUX3默认` | C4.1 | 绿 |
| `...::test_C4_覆盖回IOPaint_擦除旧口径_框四落点_prompt如实ignored` | C3.4／C4.3 | 绿 |
| `...::test_C4_覆盖回qwen扩图_回体与提交体不回归` | C4.5 | 绿 |
| `...::test_C4_覆盖回IOPaint_多框出网前拒绝` | C4.4 | 绿 |
| `tests/server/test_media_edit_flux3_all_image.py::test_C2_擦除未给prompt_服务层补默认句` | C2.2 | 绿 |
| `...::test_C2_擦除显式prompt_原样落作业` | C2.3 | 绿 |
| `...::test_C2_擦除纯空白prompt_按没给补默认` | C2.2 | 绿 |
| `...::test_C2_擦除null_prompt_按没给补默认` | C2.2 | 绿 |
| `...::test_C2_擦除非字符串prompt_400` | C2.4 | 绿 |
| `...::test_C2_擦除无有效框_空prompt_仍500_域内闸` | C2.5（空 prompt 支） | 绿 |
| `...::test_C2_擦除无有效框_有prompt_201_无框参数` | C2.5（非空 prompt 支） | 绿 |
| `tests/server/test_media_edit_image_routes.py::test_erase_image_无框_有prompt_201_无框参数` | C2.5（非空 prompt 支） | 绿 |
| `...::test_C2_真路由FLUX3擦除_无框纯文字_201_提交图无框值` | C2.5（非空 prompt 支）／C3.1 | 绿 |
| `...::test_C2_真路由真货单_FLUX3擦除_回体与提交体如实` | C2.2／C3.1 | 绿 |
| `...::test_C2_真路由FLUX3擦除_未给prompt_默认句真进raw_value` | C2.2（端到端，机制无关） | 绿 |
| `...::test_C3_真路由FLUX3扩图_回体与提交体如实` | C3.2 | 绿 |
| `...::test_C3_真路由FLUX3去背_源图注入_不再走BiRefNet` | C3.3 | 绿 |
| `...::test_C4_覆盖回IOPaint_未给prompt_回体与切轨前一致` | **C4.2** | **红（功能/行为不符）** |
| `...::test_C4_覆盖回IOPaint_给了prompt_如实报ignored` | C4.3 | 绿 |
| `...::test_C4_覆盖回IOPaint_单框四落点_提交体旧口径` | C3.4／C4.3 | 绿 |
| `tests/server/test_media_edit_flux3_all_image.py::test_C4_覆盖回IOPaint_多框出网前拒绝` | C4.4 | 绿 |
| `web/src/edit/flux3AllImage.test.tsx`（6 条） | C2.3 | 绿 |
| `web/src/nodes/MediaNode.edit.test.tsx` 新增 1 条 | C2.3 | 绿 |
