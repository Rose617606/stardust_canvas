/** 模型目录面板（B6）—— 面上一枪要看到的东西：列表出、并发上限在、口径句在、占用能查。 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ModelCatalogPanel } from "./ModelCatalogPanel";
import type { ModelCatalogClient } from "./modelCatalogApi";

afterEach(cleanup);

function fakeClient(overrides: Partial<ModelCatalogClient> = {}): ModelCatalogClient {
  return {
    catalog: vi.fn(async () => ({
      imageModels: [{ id: "g-image-2", name: "图像 2" }],
      videoModels: [],
      audioModels: [],
      textModels: [],
      defaultTextModelId: "",
    })),
    catalogConfig: vi.fn(async () => ({
      imageModels: [],
      videoModels: [],
      audioModels: [],
      textModels: [],
      defaultTextModelId: "",
    })),
    imageModels: vi.fn(async () => [
      { id: "g-image-2", name: "图像 2" },
      { id: "nano-banana", name: "香蕉" },
    ]),
    videoModels: vi.fn(async () => [{ id: "h3_t2v", name: "H3 文生视频" }]),
    speechModels: vi.fn(async () => [{ id: "speech-2.8-hd", name: "语音 2.8 HD" }]),
    mentionModels: vi.fn(async () => [
      {
        id: "g-image-2",
        type: "image",
        display_name: "图像 2",
        model_name: "g-image-2",
        mention_name: "g-image-2",
        description: "",
        icon_url: "",
        visibility: "",
        series_id: "g-image-2",
      },
    ]),
    concurrencyLimits: vi.fn(async () => ({
      items: [{ model: "g-image-2", total_concurrency: 10 }],
    })),
    concurrencyUsage: vi.fn(async () => ({
      items: [{ model: "g-image-2", used_concurrency: 1 }],
    })),
    ...overrides,
  };
}

describe("ModelCatalogPanel", () => {
  it("挂载即拉三表与并发上限：条目上屏＋并发数在＋本地/云端口径句在", async () => {
    const client = fakeClient();
    render(<ModelCatalogPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("model-catalog-image-rows")).toBeInTheDocument());
    expect(screen.getByTestId("model-catalog-image-rows").textContent).toContain("图像 2");
    expect(screen.getByTestId("model-catalog-video-rows").textContent).toContain("H3 文生视频");
    expect(screen.getByTestId("model-catalog-speech-rows").textContent).toContain("语音 2.8 HD");
    await waitFor(() =>
      expect(screen.getByTestId("model-catalog-limits").textContent).toContain("g-image-2"),
    );
    expect(screen.getByTestId("model-catalog-limits").textContent).toContain("10");
    // 「本地/云端」口径句：云目录缺席的偏离按台账类四口径回写（本地为主＋云端 API 作补充）。
    expect(screen.getByTestId("model-catalog-cloud-note").textContent).toContain("云端");
  });

  it("提及表：列 mention_name 一行", async () => {
    const client = fakeClient();
    render(<ModelCatalogPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("model-catalog-mention-rows")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("model-catalog-mention-rows").textContent).toContain("g-image-2");
  });

  it("占用查询：填模型名（逗号分隔）→ 回 used_concurrency；失败亮原话（role=alert）", async () => {
    const client = fakeClient();
    render(<ModelCatalogPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("model-catalog-usage-input")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("model-catalog-usage-input"), {
      target: { value: "g-image-2, nano-banana" },
    });
    fireEvent.click(screen.getByTestId("model-catalog-usage-submit"));
    await waitFor(() =>
      expect(screen.getByTestId("model-catalog-usage-note").textContent).toContain("1"),
    );
    expect(client.concurrencyUsage).toHaveBeenCalledWith(["g-image-2", "nano-banana"]);

    const failing = fakeClient({
      concurrencyUsage: vi.fn(async () => {
        throw new Error("并发占用查询失败：网关连不上");
      }),
    });
    cleanup();
    render(<ModelCatalogPanel client={failing} />);
    await waitFor(() => expect(screen.getByTestId("model-catalog-usage-input")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("model-catalog-usage-input"), {
      target: { value: "g-image-2" },
    });
    fireEvent.click(screen.getByTestId("model-catalog-usage-submit"));
    await waitFor(() =>
      expect(screen.getByTestId("model-catalog-usage-note").getAttribute("role")).toBe("alert"),
    );
    expect(screen.getByTestId("model-catalog-usage-note").textContent).toContain("网关连不上");
  });
});
