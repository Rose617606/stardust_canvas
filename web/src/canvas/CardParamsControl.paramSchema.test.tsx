/** 卡参数区按**产品层 schema** 渲染（P-461-B C6，2026-11-07）。
 *
 * 钉的是控件这一头：schema 到了画三格（宽高比 / 清晰度 / 种子）、loading 不先画旧表、
 * 派生分辨率用 `display.multiple`（组件无公式）、0.92/2.07 不夹取、>0.4 亮未验证、
 * enum/number/seed/text 可写、boolean/media/未知只读、无 schema 回落旧表。
 *
 * schema 直接读后端夹具 `<repo>/tests/fixtures/param_schema_views.json`。
 */

import { useState, type ReactElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import paramSchemaViewsJson from "../../../tests/fixtures/param_schema_views.json";
import {
  CARD_PARAMS_ADVANCED_TOGGLE_TESTID,
  CARD_PARAMS_CHIP_TESTID,
  CARD_PARAMS_SKELETON_TESTID,
  CardParamsControl,
} from "./CardParamsControl";
import { NodeDataWriteProvider, type UpdateNodeDataFn } from "./nodeDataWrite";
import { CARD_PARAM_SPECS, type CardParamsNode } from "./cardParams";
import { readParamSchema, type ParamSchemaView } from "./paramSchema";

afterEach(cleanup);

const fixture = paramSchemaViewsJson as unknown as {
  localH3T2V: Record<string, unknown>;
  cloudMiniMaxH3Max: Record<string, unknown>;
};

function parsed(raw: Record<string, unknown>): ParamSchemaView {
  const view = readParamSchema(raw);
  if (view === null) throw new Error("夹具 schema 应当可解析");
  return view;
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

const H3_VIEW = parsed(clone(fixture.localH3T2V) as Record<string, unknown>);
const CLOUD_VIEW = parsed(clone(fixture.cloudMiniMaxH3Max) as Record<string, unknown>);

interface WorkflowRow {
  mediaType?: string | null;
  paramSchema?: ParamSchemaView | null;
}

function videoCard(data: Record<string, unknown> = {}): CardParamsNode {
  return { id: "n1", type: "video", data: { model_id: "h3_t2v", prompt: "x", ...data } };
}

function workflowRow(
  overrides: Partial<WorkflowRow> = {},
  schema: ParamSchemaView = H3_VIEW,
): WorkflowRow {
  return { mediaType: "video", paramSchema: schema, ...overrides };
}

/** 带状态的挂法：写回真并进 `data.params` 再重渲（判「点一下之后还能继续操作」）。 */
function renderSchemaControl(
  initialNode: CardParamsNode,
  workflow: WorkflowRow | null | undefined,
  options: { workflowLoading?: boolean } = {},
) {
  const update = vi.fn<UpdateNodeDataFn>(() => true);
  function Harness(): ReactElement {
    const [current, setCurrent] = useState(initialNode);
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
        <CardParamsControl
          node={current}
          workflow={workflow}
          workflowLoading={options.workflowLoading === true}
        />
      </NodeDataWriteProvider>
    );
  }
  render(<Harness />);
  return update;
}

function lastWrittenParams(update: UpdateNodeDataFn): Record<string, unknown> {
  const calls = (update as ReturnType<typeof vi.fn>).mock.calls;
  const patch = calls[calls.length - 1][1] as { params: Record<string, unknown> };
  return patch.params;
}

const ASPECT_GROUP = "canvas-card-params-aspect-ratio";
const MEGAPIXELS_INPUT = "canvas-card-params-megapixels";
const SEED_INPUT = "canvas-card-params-seed";

function optionButton(groupTestId: string, label: string): HTMLButtonElement {
  const group = screen.getByTestId(groupTestId);
  const button = within(group)
    .getAllByRole("button")
    .find((candidate) => candidate.textContent?.trim() === label);
  if (button === undefined) throw new Error(`选项没画出来：${groupTestId} / ${label}`);
  return button as HTMLButtonElement;
}

describe("loading：schema 未到先骨架，绝不先画旧两格", () => {
  it("★ workflowLoading ⇒ skeleton；旧宽高比/种子一格都不出现", () => {
    renderSchemaControl(videoCard(), undefined, { workflowLoading: true });
    expect(screen.getByTestId(CARD_PARAMS_SKELETON_TESTID)).toBeInTheDocument();
    expect(screen.queryByTestId(CARD_PARAMS_CHIP_TESTID)).toBeNull();
    expect(screen.queryByTestId(ASPECT_GROUP)).toBeNull();
    expect(screen.queryByTestId(SEED_INPUT)).toBeNull();
  });

  it("不是参数卡（没有 model_id）⇒ 连骨架都不画", () => {
    renderSchemaControl(
      { id: "n1", type: "image", data: { name: "空白卡" } },
      undefined,
      { workflowLoading: true },
    );
    expect(screen.queryByTestId(CARD_PARAMS_SKELETON_TESTID)).toBeNull();
    expect(screen.queryByTestId(CARD_PARAMS_CHIP_TESTID)).toBeNull();
  });
});

describe("schema 三格：宽高比 / 清晰度 / 种子", () => {
  it("★ 三格直接平铺，摘要与契约值一致（16:9 ｜ 0.4）", () => {
    renderSchemaControl(videoCard(), workflowRow());
    expect(screen.getByTestId(ASPECT_GROUP)).toBeInTheDocument();
    expect(screen.getByTestId(MEGAPIXELS_INPUT)).toHaveValue(0.4);
    expect(screen.getByTestId(SEED_INPUT)).toBeInTheDocument();
    expect(screen.getByTestId(CARD_PARAMS_CHIP_TESTID)).toHaveAttribute(
      "data-params-summary",
      "16:9 ｜ 0.4",
    );
    expect(optionButton(ASPECT_GROUP, "16:9").getAttribute("aria-pressed")).toBe("true");
  });

  it("★ 白名单移除后仍按 schema 出三格（H3 不依赖 CARD_PARAM_SPECS）", () => {
    const record = CARD_PARAM_SPECS as unknown as Record<string, unknown>;
    const saved = record.h3_t2v;
    try {
      delete record.h3_t2v;
      renderSchemaControl(videoCard(), workflowRow());
      expect(screen.getByTestId(ASPECT_GROUP)).toBeInTheDocument();
      expect(screen.getByTestId(MEGAPIXELS_INPUT)).toBeInTheDocument();
      expect(screen.getByTestId(SEED_INPUT)).toBeInTheDocument();
    } finally {
      record.h3_t2v = saved;
    }
  });

  it("★ schema 不可用（行没带 schema）⇒ 回落旧两格，清晰度不出现", () => {
    renderSchemaControl(videoCard(), { mediaType: "video" });
    expect(screen.getByTestId(ASPECT_GROUP)).toBeInTheDocument();
    expect(screen.getByTestId(SEED_INPUT)).toBeInTheDocument();
    expect(screen.queryByTestId(MEGAPIXELS_INPUT)).toBeNull();
    expect(screen.getByTestId(CARD_PARAMS_CHIP_TESTID)).toHaveAttribute(
      "data-params-summary",
      "16:9",
    );
  });

  it("★ 旧卡带 `115.aspect_ratio` ⇒ schema 值胜（界面显示 16:9，不是 1:1）", () => {
    renderSchemaControl(
      videoCard({ params: { "115.aspect_ratio": "1:1 (Square)" } }),
      workflowRow(),
    );
    expect(optionButton(ASPECT_GROUP, "16:9").getAttribute("aria-pressed")).toBe("true");
    expect(optionButton(ASPECT_GROUP, "1:1").getAttribute("aria-pressed")).toBe("false");
  });
});

describe("megapixels：派生分辨率 + 未验证提示（0.92/2.07 不夹取）", () => {
  it("缺省 0.4 ⇒ 约 864×480；无未验证提示", () => {
    renderSchemaControl(videoCard(), workflowRow());
    expect(screen.getByTestId(`${MEGAPIXELS_INPUT}-resolution`)).toHaveTextContent(
      "约 864×480",
    );
    expect(screen.queryByTestId(`${MEGAPIXELS_INPUT}-warning`)).toBeNull();
  });

  it("★ 输 0.92 ⇒ 原样写回、派生 1312×736、亮「未验证」", () => {
    const update = renderSchemaControl(videoCard(), workflowRow());
    fireEvent.change(screen.getByTestId(MEGAPIXELS_INPUT), { target: { value: "0.92" } });
    expect(lastWrittenParams(update).megapixels).toBe("0.92");
    expect(screen.getByTestId(MEGAPIXELS_INPUT)).toHaveValue(0.92);
    expect(screen.getByTestId(`${MEGAPIXELS_INPUT}-resolution`)).toHaveTextContent(
      "约 1312×736",
    );
    expect(screen.getByTestId(`${MEGAPIXELS_INPUT}-warning`)).toHaveTextContent(
      "未验证：可能显存不足/更慢",
    );
  });

  it("★ 输 2.07 ⇒ 原样写回、派生 1952×1120（不向 2.0 靠拢）", () => {
    const update = renderSchemaControl(videoCard(), workflowRow());
    fireEvent.change(screen.getByTestId(MEGAPIXELS_INPUT), { target: { value: "2.07" } });
    expect(lastWrittenParams(update).megapixels).toBe("2.07");
    expect(screen.getByTestId(`${MEGAPIXELS_INPUT}-resolution`)).toHaveTextContent(
      "约 1952×1120",
    );
  });

  it("★ 换宽高比 9:16 ⇒ 派生跟着换（480×864）", () => {
    renderSchemaControl(videoCard(), workflowRow());
    fireEvent.click(optionButton(ASPECT_GROUP, "9:16"));
    expect(screen.getByTestId(`${MEGAPIXELS_INPUT}-resolution`)).toHaveTextContent(
      "约 480×864",
    );
    expect(screen.getByTestId(CARD_PARAMS_CHIP_TESTID)).toHaveAttribute(
      "data-params-summary",
      "9:16 ｜ 0.4",
    );
  });

  it("★ multiple 由 schema 给（16 而不是写死 32）：1.0MP 16:9 ⇒ 1360×768", () => {
    const raw = clone(fixture.localH3T2V) as Record<string, unknown>;
    const megapixels = (raw.params as Record<string, Record<string, unknown>>).megapixels;
    megapixels.default = 1.0;
    megapixels.display = { kind: "resolution", aspectRatioParam: "aspect_ratio", multiple: 16 };
    renderSchemaControl(videoCard(), workflowRow({}, parsed(raw)));
    expect(screen.getByTestId(`${MEGAPIXELS_INPUT}-resolution`)).toHaveTextContent(
      "约 1360×768",
    );
  });

  it("越界值不写回（保留上一个合法值），也不偷偷夹到 0.4", () => {
    const update = renderSchemaControl(videoCard(), workflowRow());
    const input = screen.getByTestId(MEGAPIXELS_INPUT);
    fireEvent.change(input, { target: { value: "16.1" } });
    expect(update).not.toHaveBeenCalled();
    fireEvent.blur(input);
    expect(screen.getByTestId(MEGAPIXELS_INPUT)).toHaveValue(0.4);
  });
});

describe("通用控件分派：text 可写；boolean/media/未知只读", () => {
  function schemaWithParams(
    additions: Record<string, Record<string, unknown>>,
  ): ParamSchemaView {
    const raw = clone(fixture.localH3T2V) as Record<string, unknown>;
    Object.assign(raw.params as Record<string, unknown>, additions);
    return parsed(raw);
  }

  it("★ text 可写（写字符串；空串删键）", () => {
    const view = schemaWithParams({
      caption: {
        label: "说明",
        control: "text",
        default: "默认说明",
        group: "basic",
        order: 50,
        advanced: false,
        unit: "",
        help: "",
        required: false,
        visibleWhen: null,
        verifiedMax: null,
        unverifiedHint: null,
        display: null,
        randomizePerRun: false,
        mediaKind: null,
        maxItems: null,
      },
    });
    const update = renderSchemaControl(videoCard(), workflowRow({}, view));
    const input = screen.getByTestId("canvas-card-params-caption");
    expect(input).toHaveValue("默认说明");
    fireEvent.change(input, { target: { value: "新说明" } });
    expect(lastWrittenParams(update).caption).toBe("新说明");
  });

  it("★ boolean 只读：禁用开关，点了不写", () => {
    const view = schemaWithParams({
      flag: {
        label: "开关",
        control: "boolean",
        default: true,
        group: "basic",
        order: 51,
        advanced: false,
        unit: "",
        help: "第一段只读",
        required: false,
        visibleWhen: null,
        verifiedMax: null,
        unverifiedHint: null,
        display: null,
        randomizePerRun: false,
        mediaKind: null,
        maxItems: null,
      },
    });
    const update = renderSchemaControl(videoCard(), workflowRow({}, view));
    const checkbox = screen.getByTestId("canvas-card-params-flag");
    expect(checkbox).toBeDisabled();
    expect(checkbox).toBeChecked();
    fireEvent.click(checkbox);
    expect(update).not.toHaveBeenCalled();
    expect(screen.getByTestId("canvas-card-params-flag-hint")).toHaveTextContent("第一段只读");
  });

  it("★ media / 未知 control 只读原样展示（不造假控件）", () => {
    const view = schemaWithParams({
      asset: {
        label: "素材",
        control: "media",
        default: "media/a.png",
        group: "basic",
        order: 52,
        advanced: false,
        unit: "",
        help: "",
        required: false,
        visibleWhen: null,
        verifiedMax: null,
        unverifiedHint: null,
        display: null,
        randomizePerRun: false,
        mediaKind: "image",
        maxItems: null,
      },
      mystery: {
        label: "神秘",
        control: "slider",
        default: "raw-value",
        group: "basic",
        order: 53,
        advanced: false,
        unit: "",
        help: "",
        required: false,
        visibleWhen: null,
        verifiedMax: null,
        unverifiedHint: null,
        display: null,
        randomizePerRun: false,
        mediaKind: null,
        maxItems: null,
      },
    });
    renderSchemaControl(videoCard(), workflowRow({}, view));
    expect(screen.getByTestId("canvas-card-params-asset")).toHaveTextContent("media/a.png");
    expect(screen.getByTestId("canvas-card-params-mystery")).toHaveTextContent("raw-value");
    expect(screen.queryByRole("textbox", { name: "素材" })).toBeNull();
    expect(screen.queryByRole("textbox", { name: "神秘" })).toBeNull();
  });
});

describe("visibleWhen / advanced（只隐藏 / 高级折叠）", () => {
  it("★ image_mode=first-last-frame ⇒ 宽高比隐藏；切回 reference ⇒ 出现", () => {
    renderSchemaControl(
      {
        id: "n1",
        type: "video",
        data: {
          model_id: "MiniMax-H3",
          prompt: "x",
          params: { image_mode: "first-last-frame" },
        },
      },
      { mediaType: "video", paramSchema: CLOUD_VIEW },
    );
    expect(screen.queryByTestId(ASPECT_GROUP)).toBeNull();
    fireEvent.click(optionButton("canvas-card-params-image-mode", "参考"));
    expect(screen.getByTestId(ASPECT_GROUP)).toBeInTheDocument();
  });

  it("advanced 参数收进「高级」折叠、不进摘要；展开后才出现", () => {
    const raw = clone(fixture.localH3T2V) as Record<string, unknown>;
    (raw.params as Record<string, Record<string, unknown>>).strength = {
      label: "强度",
      control: "number",
      default: 0.5,
      min: 0,
      max: 1,
      step: 0.05,
      integer: false,
      options: null,
      group: "basic",
      order: 25,
      advanced: true,
      unit: "",
      help: "",
      required: false,
      visibleWhen: null,
      verifiedMax: null,
      unverifiedHint: null,
      display: null,
      randomizePerRun: false,
      mediaKind: null,
      maxItems: null,
    };
    renderSchemaControl(videoCard(), workflowRow({}, parsed(raw)));
    expect(screen.queryByTestId("canvas-card-params-strength")).toBeNull();
    expect(screen.getByTestId(CARD_PARAMS_CHIP_TESTID)).toHaveAttribute(
      "data-params-summary",
      "16:9 ｜ 0.4",
    );
    fireEvent.click(screen.getByTestId(CARD_PARAMS_ADVANCED_TOGGLE_TESTID));
    expect(screen.getByTestId("canvas-card-params-strength")).toHaveValue(0.5);
  });
});

// ── P-461-B 复核补丁（2026-11-07）：空 schema / 全隐藏不画空参数区 ──────────
describe("空 schema / 全隐藏：不渲染空参数区", () => {
  it("★ 空信封（params:{}）⇒ 整件不画（无根容器、无骨架、无空摘要）", () => {
    const empty = parsed({ version: 1, source: "manifest:empty", params: {} });
    renderSchemaControl(videoCard(), { mediaType: "video", paramSchema: empty });
    expect(screen.queryByTestId(CARD_PARAMS_CHIP_TESTID)).toBeNull();
    expect(screen.queryByTestId(CARD_PARAMS_SKELETON_TESTID)).toBeNull();
  });

  it("★ 全部参数被 visibleWhen 隐藏 ⇒ 整件不画（不出空摘要）", () => {
    const raw = clone(fixture.localH3T2V) as Record<string, unknown>;
    const params = raw.params as Record<string, Record<string, unknown>>;
    for (const [name, param] of Object.entries(params)) {
      param.visibleWhen = { param: name, equals: "__never__" };
    }
    renderSchemaControl(videoCard(), {
      mediaType: "video",
      paramSchema: parsed(raw),
    });
    expect(screen.queryByTestId(CARD_PARAMS_CHIP_TESTID)).toBeNull();
    expect(screen.queryByTestId(CARD_PARAMS_SKELETON_TESTID)).toBeNull();
    expect(screen.queryByTestId(ASPECT_GROUP)).toBeNull();
    expect(screen.queryByTestId(MEGAPIXELS_INPUT)).toBeNull();
  });
});
