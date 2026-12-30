/** 卡上「生成参数」——**平铺分段**（2026-10-30 第三轮，用户令）。
 *
 * 钉的是**控件这一头**：哪张卡上画、8 档/3 档是否直接可见可点、点一下往
 * `updateNodeData` 送什么、禁用档与写失败说不说实话。
 * 判据在 `cardParams.test.ts`；值进执行口之后的链路在 `cardGeneration.ts`。
 */

import { useState, type ReactElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { CARD_PARAMS_CHIP_TESTID, CardParamsControl } from "./CardParamsControl";
import { NodeDataWriteProvider, type UpdateNodeDataFn } from "./nodeDataWrite";
import {
  QWEN_IMAGE_LAYERED_SEED_DEFAULT,
  type CardParamsNode,
} from "./cardParams";
import { resolveCardGeneration } from "../generation/cardGeneration";
import { MEDIA_DETAIL_BODY_TESTID, MediaDetailDialog } from "../nodes/MediaDetailDialog";

afterEach(cleanup);

const ASPECT_RATIO_GROUP_TESTID = "canvas-card-params-aspect-ratio";
const MEGAPIXELS_GROUP_TESTID = "canvas-card-params-megapixels";

/** 视频任务卡（`model_id` 就是工作流 id）。 */
function videoCard(data: Record<string, unknown> = {}) {
  return { id: "n1", type: "video", data: { model_id: "h3_t2v", prompt: "x", ...data } };
}

function imageCard(modelId: string, data: Record<string, unknown> = {}) {
  return { id: "n1", type: "image", data: { model_id: modelId, prompt: "x", ...data } };
}

function flashvsrCard(data: Record<string, unknown> = {}) {
  return {
    id: "n1",
    type: "video",
    data: { model_id: "flashvsr_upscale", prompt: "x", ...data },
  };
}

function writtenParams(update: UpdateNodeDataFn): Record<string, unknown> {
  const calls = (update as ReturnType<typeof vi.fn>).mock.calls;
  const patch = calls[calls.length - 1][1] as { params: Record<string, unknown> };
  return patch.params;
}

function renderControl(
  node: { id: string; type?: string | null; data?: Record<string, unknown> | null } = videoCard(),
  updateNodeData: UpdateNodeDataFn = vi.fn(() => true),
) {
  render(
    <NodeDataWriteProvider value={updateNodeData}>
      <CardParamsControl node={node} />
    </NodeDataWriteProvider>,
  );
  return updateNodeData;
}

function optionButton(groupTestId: string, label: string): HTMLButtonElement {
  const group = screen.getByTestId(groupTestId);
  const button = within(group)
    .getAllByRole("button")
    .find((candidate) => candidate.textContent?.trim() === label);
  if (button === undefined) throw new Error(`选项没画出来：${groupTestId} / ${label}`);
  return button as HTMLButtonElement;
}

/** 按前缀取（4K 的可见标签带「（本地轨未验证）」注，见 `cardParams.ts`）。 */
function optionButtonByPrefix(groupTestId: string, prefix: string): HTMLButtonElement {
  const group = screen.getByTestId(groupTestId);
  const button = within(group)
    .getAllByRole("button")
    .find((candidate) => candidate.textContent?.trim().startsWith(prefix));
  if (button === undefined) throw new Error(`选项没画出来：${groupTestId} / ${prefix}`);
  return button as HTMLButtonElement;
}

// ── P-319（2026-11-05 用户拍 B 案）：seed／steps／cfg 的控件契约 ──────────────
//
// 卡面只展示；控件全在「详细编辑」页——seed 直接可见，steps／cfg 收「高级」折叠。
// 这些 testid 是**实现必须匹配**的契约（任务书给定），测试先按它写。
const SEED_INPUT_TESTID = "canvas-card-params-seed";
const SEED_RANDOMIZE_TESTID = "canvas-card-params-seed-randomize";
const SEED_RANDOM_TOGGLE_TESTID = "canvas-card-params-seed-random-toggle";
const ADVANCED_TOGGLE_TESTID = "canvas-card-params-advanced-toggle";
const STEPS_INPUT_TESTID = "canvas-card-params-steps";
const CFG_INPUT_TESTID = "canvas-card-params-cfg";

/** 带状态的挂法：把 `updateNodeData` 的 patch 真并回 `node.data` 再重渲。
 *
 * Why 不用 `renderControl` 的静态节点：随机开关／「高级」折叠这两格的状态可能写进
 * 文档（`data` / `data.params`），也可能留在组件本地。两种实现都合法，但「点一下之后
 * 还能继续操作」是契约。静态节点会把「实现把状态写回文档」误判成坏——那是挂法的问题。
 */
function renderStatefulControl(initialNode: CardParamsNode) {
  const update = vi.fn((_nodeId: string, _patch: Record<string, unknown>) => true);
  function Harness(): ReactElement {
    const [current, setCurrent] = useState<CardParamsNode>(initialNode);
    const handleUpdate: UpdateNodeDataFn = (nodeId, patch) => {
      const landed = update(nodeId, patch);
      if (landed) {
        setCurrent((previous) => ({
          ...previous,
          data: { ...(previous.data ?? {}), ...patch },
        }));
      }
      return landed;
    };
    return (
      <NodeDataWriteProvider value={handleUpdate}>
        <CardParamsControl node={current} />
      </NodeDataWriteProvider>
    );
  }
  render(<Harness />);
  return update;
}

/** 最近一次 `updateNodeData` 的 patch（C4 要逐键看「只写了 params」）。 */
function lastPatch(update: UpdateNodeDataFn): Record<string, unknown> {
  const calls = (update as ReturnType<typeof vi.fn>).mock.calls;
  return calls[calls.length - 1][1] as Record<string, unknown>;
}

/** 从卡节点构出**提交体里的** `params`（不是 ready 就当场抛——别让空表混过断言）。 */
function bodyParamsOf(node: {
  id: string;
  type?: string | null;
  data?: Record<string, unknown> | null;
}): Record<string, unknown> {
  const plan = resolveCardGeneration(node);
  if (plan.state !== "ready") throw new Error(`应当 ready，实际 ${plan.state}`);
  const params = plan.body.params;
  return typeof params === "object" && params !== null
    ? (params as Record<string, unknown>)
    : {};
}

/** 开关「开」的两种合法形态：`role="switch"` 的 `aria-checked` 或原生 checkbox 的 `checked`。 */
function isToggleOn(element: HTMLElement): boolean {
  if (element.getAttribute("aria-checked") === "true") return true;
  return element instanceof HTMLInputElement && element.checked;
}

describe("平铺：直接可见可点（不再有 chip 弹层）", () => {
  it("h3_t2v 视频任务卡 ⇒ 宽高比 8 档直接平铺，当前 16:9 选中", () => {
    renderControl();
    const group = screen.getByTestId(ASPECT_RATIO_GROUP_TESTID);
    const labels = within(group)
      .getAllByRole("button")
      .map((button) => button.textContent?.trim());
    expect(labels).toEqual(["1:1", "2:3", "3:2", "3:4", "4:3", "9:16", "16:9", "21:9"]);
    expect(optionButton(ASPECT_RATIO_GROUP_TESTID, "16:9").getAttribute("aria-pressed")).toBe(
      "true",
    );
  });

  it("点一下 9:16 ⇒ 立刻写回 data.params（manifest 名，值是整串）", () => {
    const update = renderControl();
    fireEvent.click(optionButton(ASPECT_RATIO_GROUP_TESTID, "9:16"));
    expect(update).toHaveBeenCalledWith("n1", {
      params: expect.objectContaining({ aspect_ratio: "9:16 (Portrait Widescreen)" }),
    });
  });

  it("★ 提交是合并：卡上原有的 duration / prompt 参数一个不丢", () => {
    const update = renderControl(videoCard({ params: { duration: "10", aspect_ratio: "16:9 (Widescreen)" } }));
    fireEvent.click(optionButton(ASPECT_RATIO_GROUP_TESTID, "4:3"));
    expect(writtenParams(update)).toMatchObject({
      duration: "10",
      aspect_ratio: "4:3 (Standard)",
    });
  });

  it("★ 双键清零：写 manifest 名时删掉键约定同落点 `115.aspect_ratio`", () => {
    const update = renderControl(videoCard({ params: { "115.aspect_ratio": "1:1 (Square)" } }));
    fireEvent.click(optionButton(ASPECT_RATIO_GROUP_TESTID, "16:9"));
    const params = writtenParams(update);
    expect(params["115.aspect_ratio"]).toBeUndefined();
    expect(params.aspect_ratio).toBe("16:9 (Widescreen)");
  });

  it("图片卡 / 别的工作流 / 产品卡 ⇒ 整块不画", () => {
    const cases = [
      { id: "n1", type: "image", data: { model_id: "h3_t2v", prompt: "x" } },
      { id: "n1", type: "video", data: { model_id: "other_flow", prompt: "x" } },
      { id: "n1", type: "video", data: { path: "a.mp4" } },
    ];
    for (const node of cases) {
      const { container } = render(
        <NodeDataWriteProvider value={vi.fn(() => true)}>
          <CardParamsControl node={node} />
        </NodeDataWriteProvider>,
      );
      expect(container.querySelector(`[data-testid="${CARD_PARAMS_CHIP_TESTID}"]`)).toBeNull();
      cleanup();
    }
  });

  it("没接写入口 ⇒ 整块不画（降级，不是撒谎）", () => {
    const { container } = render(<CardParamsControl node={videoCard()} />);
    expect(container.querySelector(`[data-testid="${CARD_PARAMS_CHIP_TESTID}"]`)).toBeNull();
  });

  it("写失败（节点没了 ⇒ updateNodeData 回 false）也不静默：出红字", () => {
    renderControl(videoCard(), vi.fn(() => false));
    fireEvent.click(optionButton(ASPECT_RATIO_GROUP_TESTID, "9:16"));
    expect(screen.getByRole("alert").textContent).toContain("没记上");
  });
});

describe("flux3_klein_t2i：尺寸 ＋ 分辨率（8 档 ＋ 1K/2K/4K）", () => {
  const FLUX_CARD = () => imageCard("flux3_klein_t2i");

  it("两组都平铺：宽高比 8 档、分辨率 3 档（4K 禁用）", () => {
    renderControl(FLUX_CARD());
    expect(within(screen.getByTestId(ASPECT_RATIO_GROUP_TESTID)).getAllByRole("button")).toHaveLength(8);
    const megapixels = within(screen.getByTestId(MEGAPIXELS_GROUP_TESTID)).getAllByRole("button");
    expect(megapixels.map((button) => button.textContent?.trim())).toEqual([
      "1K",
      "2K",
      "4K（本地轨未验证）",
    ]);
    expect(optionButtonByPrefix(MEGAPIXELS_GROUP_TESTID, "4K").disabled).toBe(true);
  });

  it("改分辨率 2K ⇒ 写字符串 `4.0`（不是数字 4），且不动卡上已有的宽高比", () => {
    const update = renderControl(
      imageCard("flux3_klein_t2i", { params: { aspect_ratio: "16:9 (Widescreen)" } }),
    );
    fireEvent.click(optionButton(MEGAPIXELS_GROUP_TESTID, "2K"));
    expect(writtenParams(update).megapixels).toBe("4.0");
    expect(writtenParams(update).aspect_ratio).toBe("16:9 (Widescreen)");
  });

  it("★ 4K 被禁 ⇒ 程序性点击也不写回（写侧同一把尺子）", () => {
    const update = renderControl(FLUX_CARD());
    const fourK = optionButtonByPrefix(MEGAPIXELS_GROUP_TESTID, "4K");
    // 绕过 disabled 的 dispatchEvent（自动化/脚本能这么干）也不许写。
    fourK.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(update).not.toHaveBeenCalled();
  });

  it("★ 同一帧连点两个参数 ⇒ 两次都写进同一份 params（不互相覆盖）", () => {
    // 2026-10-30 真机逮住：先点 9:16 再点 2K，第二次点击的闭包读到旧 data.params，
    // 会把第一次覆盖掉。写回基准改为 ref（与 CardImageSpotsControl 同法）。
    const update = renderControl(
      imageCard("flux3_klein_t2i", { params: { aspect_ratio: "16:9 (Widescreen)" } }),
    );
    fireEvent.click(optionButton(ASPECT_RATIO_GROUP_TESTID, "9:16"));
    fireEvent.click(optionButton(MEGAPIXELS_GROUP_TESTID, "2K"));
    const params = writtenParams(update);
    expect(params.aspect_ratio).toBe("9:16 (Portrait Widescreen)");
    expect(params.megapixels).toBe("4.0");
  });

  it("卡上存过被禁的 16.0（旧数据）⇒ 显示缺省 1K，不落在禁用档", () => {
    renderControl(imageCard("flux3_klein_t2i", { params: { megapixels: "16.0" } }));
    expect(optionButton(MEGAPIXELS_GROUP_TESTID, "1K").getAttribute("aria-pressed")).toBe("true");
    expect(optionButtonByPrefix(MEGAPIXELS_GROUP_TESTID, "4K").getAttribute("aria-pressed")).toBe(
      "false",
    );
  });
});

describe("数字参数（qwen / flashvsr）：边界只在 UI 本地", () => {
  it("qwen_image_layered ⇒ 两个 number 控件带 min/max/step", () => {
    renderControl(imageCard("qwen_image_layered"));
    const layers = screen.getByTestId("canvas-card-params-layers") as HTMLInputElement;
    expect(layers.type).toBe("number");
    expect(layers.min).toBe("0");
    expect(layers.max).toBe("16384");
    expect(screen.getByTestId("canvas-card-params-largest-size")).not.toBeNull();
  });

  it("★ E96-Ⅶ-16：尺寸参数叫「长边尺寸」＋一句解释，旧词「最长边」不再出现", () => {
    renderControl(imageCard("qwen_image_layered"));
    const params = screen.getByTestId(CARD_PARAMS_CHIP_TESTID);
    expect(params.textContent).toContain("长边尺寸");
    expect(params.textContent).not.toContain("最长边");
    expect(params.textContent).toContain("较长那条边的像素");
    expect(params.textContent).toContain("短边按原图比例");
  });

  it("flashvsr ⇒ 宽高两个 number；输入合法值写回字符串", () => {
    const update = renderControl(flashvsrCard());
    const width = screen.getByTestId("canvas-card-params-width") as HTMLInputElement;
    fireEvent.change(width, { target: { value: "640" } });
    expect(writtenParams(update).width).toBe("640");
  });

  it("非法数字（越界/小数）不写回", () => {
    const update = renderControl(flashvsrCard());
    const width = screen.getByTestId("canvas-card-params-width") as HTMLInputElement;
    fireEvent.change(width, { target: { value: "3" } });
    expect(update).not.toHaveBeenCalled();
  });
});

// ── P-319 A：未声明的参数不出现（组件这一头）────────────────────────────────
describe("P-319 A：未声明的参数不出现（组件这一头）", () => {
  it("A3 守卫：birefnet_remove_bg（货单无 seed/steps/cfg）⇒ 参数区与 seed 控件都不画", () => {
    const { container } = render(
      <NodeDataWriteProvider value={vi.fn(() => true)}>
        <CardParamsControl node={imageCard("birefnet_remove_bg")} />
      </NodeDataWriteProvider>,
    );
    expect(container.querySelector(`[data-testid="${CARD_PARAMS_CHIP_TESTID}"]`)).toBeNull();
    expect(screen.queryByTestId(SEED_INPUT_TESTID)).toBeNull();
  });

  it("A4：flux3_klein_t2i ⇒ seed 输入可见（非 h3，可编辑）", () => {
    renderControl(imageCard("flux3_klein_t2i"));
    const seed = screen.getByTestId(SEED_INPUT_TESTID) as HTMLInputElement;
    expect(seed.disabled).toBe(false);
  });

  it("A4/A2 守卫：flux3_klein_t2i 无「高级」入口、无 steps／cfg 控件", () => {
    renderControl(imageCard("flux3_klein_t2i"));
    expect(screen.queryByTestId(ADVANCED_TOGGLE_TESTID)).toBeNull();
    expect(screen.queryByTestId(STEPS_INPUT_TESTID)).toBeNull();
    expect(screen.queryByTestId(CFG_INPUT_TESTID)).toBeNull();
  });

  it("A2 守卫：h3_t2v 无「高级」／steps／cfg（seed 与随机开关见 C 组）", () => {
    renderControl();
    expect(screen.queryByTestId(ADVANCED_TOGGLE_TESTID)).toBeNull();
    expect(screen.queryByTestId(STEPS_INPUT_TESTID)).toBeNull();
    expect(screen.queryByTestId(CFG_INPUT_TESTID)).toBeNull();
  });
});

// ── P-319 B：改参数 ⇒ data.params 与提交体同值 ─────────────────────────────
describe("P-319 B：改参数 ⇒ data.params 与提交体同值", () => {
  it('B1：flashvsr steps=8 ⇒ params.steps="8"，body.params.steps="8"', () => {
    const update = renderStatefulControl(flashvsrCard());
    fireEvent.click(screen.getByTestId(ADVANCED_TOGGLE_TESTID));
    fireEvent.change(screen.getByTestId(STEPS_INPUT_TESTID), { target: { value: "8" } });
    const params = writtenParams(update);
    expect(params.steps).toBe("8");
    const bodyParams = bodyParamsOf({
      id: "n1",
      type: "video",
      data: { model_id: "flashvsr_upscale", prompt: "x", params },
    });
    expect(bodyParams.steps).toBe("8");
  });

  it('B2：qwen cfg=7.5（小数）⇒ params.cfg="7.5"，body 同值', () => {
    const update = renderStatefulControl(imageCard("qwen_image_layered"));
    fireEvent.click(screen.getByTestId(ADVANCED_TOGGLE_TESTID));
    fireEvent.change(screen.getByTestId(CFG_INPUT_TESTID), { target: { value: "7.5" } });
    const params = writtenParams(update);
    expect(params.cfg).toBe("7.5");
    const bodyParams = bodyParamsOf({
      id: "n1",
      type: "image",
      data: { model_id: "qwen_image_layered", prompt: "x", params },
    });
    expect(bodyParams.cfg).toBe("7.5");
  });

  it('B3：seed=42 ⇒ params.seed="42"，body.params.seed="42"', () => {
    const update = renderStatefulControl(imageCard("flux3_klein_t2i"));
    fireEvent.change(screen.getByTestId(SEED_INPUT_TESTID), { target: { value: "42" } });
    const params = writtenParams(update);
    expect(params.seed).toBe("42");
    const bodyParams = bodyParamsOf({
      id: "n1",
      type: "image",
      data: { model_id: "flux3_klein_t2i", prompt: "x", params },
    });
    expect(bodyParams.seed).toBe("42");
  });
});

// ── P-319 C：seed 复现与随机（硬判据）──────────────────────────────────────
describe("P-319 C：seed 复现与随机", () => {
  it("C1：非 h3 seed 可编辑；长整数原样写回字符串（不经 Number 丢精度）", () => {
    const update = renderStatefulControl(imageCard("flux3_klein_t2i"));
    const seed = screen.getByTestId(SEED_INPUT_TESTID) as HTMLInputElement;
    expect(seed.disabled).toBe(false);
    fireEvent.change(seed, { target: { value: "123456789012345" } });
    const params = writtenParams(update);
    expect(typeof params.seed).toBe("string");
    expect(params.seed).toBe("123456789012345");
    const bodyParams = bodyParamsOf({
      id: "n1",
      type: "image",
      data: { model_id: "flux3_klein_t2i", prompt: "x", params },
    });
    expect(bodyParams.seed).toBe("123456789012345");
  });

  it("C2：h3 默认「每轮随机」开 ⇒ 开关开、seed 禁用、文案可见；体里没有 seed", () => {
    renderStatefulControl(videoCard());
    const toggle = screen.getByTestId(SEED_RANDOM_TOGGLE_TESTID);
    expect(isToggleOn(toggle)).toBe(true);
    const seed = screen.getByTestId(SEED_INPUT_TESTID) as HTMLInputElement;
    expect(seed.disabled).toBe(true);
    // 文案可能同时挂在开关名与说明上 ⇒ 用 getAllByText（断言「可见」而不是「只有一处」）。
    expect(screen.getAllByText("每轮随机").length).toBeGreaterThan(0);
    const bodyParams = bodyParamsOf({
      id: "n1",
      type: "video",
      data: {
        model_id: "h3_t2v",
        prompt: "x",
        params: { aspect_ratio: "16:9 (Widescreen)" },
      },
    });
    // 随机开 ⇒ 提交体不得带 seed（让后端每轮只随机一次；两侧都随机＝静默换种子）。
    expect(bodyParams).not.toHaveProperty("seed");
    expect(bodyParams).not.toHaveProperty("noise_seed");
  });

  it('C3：h3 关闭随机 ⇒ seed 可编辑；设 42 ⇒ 体里 seed="42"', () => {
    const update = renderStatefulControl(videoCard());
    fireEvent.click(screen.getByTestId(SEED_RANDOM_TOGGLE_TESTID));
    const seed = screen.getByTestId(SEED_INPUT_TESTID) as HTMLInputElement;
    expect(seed.disabled).toBe(false);
    fireEvent.change(seed, { target: { value: "42" } });
    const params = writtenParams(update);
    expect(params.seed).toBe("42");
    const bodyParams = bodyParamsOf({
      id: "n1",
      type: "video",
      data: { model_id: "h3_t2v", prompt: "x", params },
    });
    expect(bodyParams.seed).toBe("42");
  });

  it("C4：「随机」按钮只写 data.params.seed（一次写回、只带 params、不碰别键）", () => {
    const update = renderStatefulControl(
      imageCard("flux3_klein_t2i", { params: { aspect_ratio: "16:9 (Widescreen)" } }),
    );
    fireEvent.click(screen.getByTestId(SEED_RANDOMIZE_TESTID));
    // 「不触发生成」在这一层能钉的形态：这条链没有生成回调 ⇒ 只允许**一次**写回，
    // 且 patch 只带 `params`（实现若顺手点了生成或写了别的键，这里红）。
    expect(update).toHaveBeenCalledTimes(1);
    const patch = lastPatch(update);
    expect(Object.keys(patch)).toEqual(["params"]);
    const params = patch.params as Record<string, unknown>;
    expect(typeof params.seed).toBe("string");
    expect(params.seed).toMatch(/^\d+$/);
    expect(params.aspect_ratio).toBe("16:9 (Widescreen)");
    // 同一 seed 连续两次构体 ⇒ 逐键相同（可复现）。
    const node = {
      id: "n1",
      type: "image",
      data: { model_id: "flux3_klein_t2i", prompt: "x", params },
    };
    const first = bodyParamsOf(node);
    const second = bodyParamsOf(node);
    expect(second).toEqual(first);
    expect(second.seed).toBe(params.seed);
  });
});

// ── P-319 D：「高级」折叠形态（steps／cfg 默认收起）──────────────────────────
describe("P-319 C5：清空 seed 输入 ⇒ 组件层也必须调 onChange", () => {
  it("qwen：删掉 seed 与旧键写回，输入框显示回工作流缺省值", () => {
    const update = renderStatefulControl(
      imageCard("qwen_image_layered", {
        params: { seed: "42", "3.seed": "42" },
      }),
    );
    const seed = screen.getByTestId(SEED_INPUT_TESTID) as HTMLInputElement;
    expect(seed.value).toBe("42");

    fireEvent.change(seed, { target: { value: "" } });

    expect(update).toHaveBeenCalled();
    const params = writtenParams(update);
    expect(params).not.toHaveProperty("seed");
    expect(params).not.toHaveProperty("3.seed");
    // 状态化宿主把空表并回节点；组件必须把输入框重置到该工作流的缺省 seed，
    // 不能停在用户刚清空的空串上。
    expect((screen.getByTestId(SEED_INPUT_TESTID) as HTMLInputElement).value).toBe(
      QWEN_IMAGE_LAYERED_SEED_DEFAULT,
    );
  });
});


describe("P-319 D：「高级」折叠形态", () => {
  it("D1：flashvsr 「高级」入口存在、默认收起（aria-expanded=false），steps／cfg 不在 DOM", () => {
    renderControl(flashvsrCard());
    const toggle = screen.getByTestId(ADVANCED_TOGGLE_TESTID);
    expect(toggle.textContent).toContain("高级");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    // jsdom 不读 Tailwind 的 hidden 类 ⇒ 用「不在 DOM」作为「不可见」的判据；
    // 实现必须条件渲染（收起时卸载），只靠 CSS 藏起来在本测里过不了。
    expect(screen.queryByTestId(STEPS_INPUT_TESTID)).toBeNull();
    expect(screen.queryByTestId(CFG_INPUT_TESTID)).toBeNull();
  });

  it("D2：点开 ⇒ aria-expanded=true、steps／cfg 可见可改；再点收起 ⇒ 又不在 DOM", () => {
    const update = renderStatefulControl(flashvsrCard());
    fireEvent.click(screen.getByTestId(ADVANCED_TOGGLE_TESTID));
    expect(screen.getByTestId(ADVANCED_TOGGLE_TESTID).getAttribute("aria-expanded")).toBe(
      "true",
    );
    const steps = screen.getByTestId(STEPS_INPUT_TESTID) as HTMLInputElement;
    expect(steps).toBeInTheDocument();
    expect(screen.getByTestId(CFG_INPUT_TESTID)).toBeInTheDocument();
    fireEvent.change(steps, { target: { value: "8" } });
    expect(writtenParams(update).steps).toBe("8");
    fireEvent.click(screen.getByTestId(ADVANCED_TOGGLE_TESTID));
    expect(screen.getByTestId(ADVANCED_TOGGLE_TESTID).getAttribute("aria-expanded")).toBe(
      "false",
    );
    expect(screen.queryByTestId(STEPS_INPUT_TESTID)).toBeNull();
    expect(screen.queryByTestId(CFG_INPUT_TESTID)).toBeNull();
  });
});

// ── P-319 宿主：控件在「详细编辑」窗内容里────────────────────────────────────
//
// 「卡面不出现」钉在 `nodes/MediaNode.test.tsx`（窗关着 ⇒ CardParamsControl 不挂载）；
// 这里钉另一半：同一件控件挂进 `MediaDetailDialog` 的 children 时，确实落在窗内容区。
describe("P-319 宿主：参数控件在「详细编辑」窗内容里", () => {
  it("MediaDetailDialog 承载参数区 ⇒ seed 控件在窗内容（MEDIA_DETAIL_BODY）里", () => {
    render(
      <NodeDataWriteProvider value={vi.fn(() => true)}>
        <MediaDetailDialog open onClose={vi.fn()}>
          <CardParamsControl node={imageCard("flux3_klein_t2i")} />
        </MediaDetailDialog>
      </NodeDataWriteProvider>,
    );
    const body = screen.getByTestId(MEDIA_DETAIL_BODY_TESTID);
    expect(within(body).getByTestId(SEED_INPUT_TESTID)).toBeInTheDocument();
  });
});
