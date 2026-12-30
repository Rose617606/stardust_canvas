/** 模型包面板（0.2.0 第一纵切）—— 状态渲染、安装入参、错误上屏、隐私边界。
 *
 * 本件钉的面（对应产品源码 `ModelPackPanel.tsx` / `modelPackConstants.ts`）：
 * ① 七种已知状态都有人话标签＋描述（`missing` 即任务口径的 not_installed）；
 * ② 安装按钮分别传 `undefined`（全部）与 `["image"]`（选包）；
 * ③ 4xx/5xx 与坏响应都有**可见**错误文案，不静默；
 * ④ 上屏文本不出现 URL、绝对路径、内部 id；
 * ⑤ 有 downloaded/total 时按人话格式化，没有时不出现 NaN/undefined；
 * ⑥ 取消按钮：只在 status 确有**活跃 operation** 时出现；点击真调
 *    `ModelPackClient.cancel()`，受理后显示「等待取消」提示（不提前改状态）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ModelPackApiError, type ModelPackClient } from "./modelPackApi";
import {
  MODEL_PACK_CANCEL_ACCEPTED_HINT,
  MODEL_PACK_CANCEL_LABEL,
  MODEL_PACK_CANCEL_WAITING_LABEL,
  MODEL_PACK_CANCELLED_ERROR_CODE,
  MODEL_PACK_ERROR_GENERIC,
  MODEL_PACK_FILE_STATE_LABELS,
  MODEL_PACK_INSTALLED_LABEL,
  MODEL_PACK_LICENSE_MISSING,
  MODEL_PACK_LOAD_FAILED,
  MODEL_PACK_MODELS_ROOT_HINT,
  MODEL_PACK_PARTIAL_PROGRESS_LABEL,
  MODEL_PACK_PROGRESS_UNKNOWN,
  MODEL_PACK_REFRESH_FAILED,
  MODEL_PACK_REFRESH_LABEL,
  MODEL_PACK_STATE_DESCRIPTIONS,
  MODEL_PACK_STATE_LABELS,
  formatBytes,
  type ModelPack,
  type ModelPackErrorInfo,
  type ModelPackFile,
  type ModelPackOperation,
  type ModelPackState,
  type ModelPackStatus,
} from "./modelPackConstants";
import { ModelPackPanel } from "./ModelPackPanel";

const GIB = 1024 ** 3;

function makeFile(overrides: Partial<ModelPackFile> = {}): ModelPackFile {
  return {
    file: "qwen_image_vae.safetensors",
    targetSubdir: "vae",
    relativePath: "vae/qwen_image_vae.safetensors",
    sizeBytes: GIB,
    installed: false,
    bytesOnDisk: 0,
    partialBytes: 0,
    license: "Apache-2.0",
    sha256: null,
    error: null,
    ...overrides,
  };
}

function makePack(overrides: Partial<ModelPack> = {}): ModelPack {
  return {
    id: "image",
    kind: "image",
    label: "图像基础包",
    fileCount: 1,
    totalBytes: GIB,
    installedBytes: 0,
    missingBytes: GIB,
    installed: false,
    files: [makeFile()],
    ...overrides,
  };
}

function makeOperation(overrides: Partial<ModelPackOperation> = {}): ModelPackOperation {
  return {
    operationId: "op-1",
    kind: "model-install",
    phase: "downloading",
    progress: 0.25,
    packIds: ["image"],
    currentFile: "vae/qwen_image_vae.safetensors",
    filesTotal: 1,
    filesDone: 0,
    bytesTotal: GIB,
    bytesDone: GIB / 4,
    startedAt: "2026-10-22T00:00:00.000Z",
    finishedAt: null,
    error: null,
    ...overrides,
  };
}

/** 状态与包/文件的真实形态对齐：已装就是已装、部分就是部分、未知就是 null。 */
function makeStatus(
  state: ModelPackState,
  overrides: Partial<ModelPackStatus> = {},
): ModelPackStatus {
  const installed = state === "installed";
  const partial = state === "partial";
  const unknown = state === "unknown";
  const pack = makePack({
    installed: unknown ? null : installed,
    installedBytes: unknown ? null : installed ? GIB : partial ? GIB / 2 : 0,
    missingBytes: unknown ? null : installed ? 0 : GIB / 2,
    files: [
      makeFile({
        installed: unknown ? null : installed,
        bytesOnDisk: unknown ? null : installed ? GIB : partial ? GIB / 2 : 0,
        partialBytes: unknown ? null : partial ? GIB / 2 : 0,
      }),
    ],
  });
  return {
    schemaVersion: 1,
    state,
    packs: [pack],
    totalBytes: GIB,
    installedBytes: unknown ? null : installed ? GIB : partial ? GIB / 2 : 0,
    missingBytes: unknown ? null : installed ? 0 : GIB / 2,
    operation: state === "downloading" ? makeOperation() : null,
    error: null,
    updatedAt: "2026-10-22T00:00:00.000Z",
    ...overrides,
  };
}

function makeClient(overrides: Partial<ModelPackClient> = {}): ModelPackClient {
  return {
    getStatus: vi.fn(async () => makeStatus("missing")),
    install: vi.fn(async () => ({
      operationId: "op-1",
      state: "downloading" as const,
      accepted: true,
      operation: makeOperation(),
    })),
    cancel: vi.fn(async () => ({
      operationId: "op-cancel",
      state: "cancelled" as const,
      accepted: true,
      operation: null,
    })),
    ...overrides,
  };
}

afterEach(() => cleanup());

describe("ModelPackPanel：状态机渲染", () => {
  it.each([
    "missing",
    "partial",
    "downloading",
    "installed",
    "failed",
    "cancelled",
    "unknown",
  ] satisfies ModelPackState[])("状态 %s：标签与描述都是人话", async (state) => {
    const client = makeClient({ getStatus: vi.fn(async () => makeStatus(state)) });
    render(<ModelPackPanel client={client} />);
    const stateNode = await screen.findByTestId("model-pack-state");
    expect(stateNode).toHaveTextContent(MODEL_PACK_STATE_LABELS[state]);
    expect(
      screen.getByText(MODEL_PACK_STATE_DESCRIPTIONS[state]),
    ).toBeInTheDocument();
  });

  it("未知状态（客户端解析失败）：显示读取失败与原话，不静默空白", async () => {
    const client = makeClient({
      getStatus: vi.fn(async () => {
        throw new ModelPackApiError(
          200,
          undefined,
          "model pack status response: state is not a known model pack state",
        );
      }),
    });
    render(<ModelPackPanel client={client} />);
    expect(await screen.findByText(MODEL_PACK_LOAD_FAILED)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(/known model pack state/);
  });

  it("坏 JSON（客户端解析失败）：错误可见，不把面板留成空白", async () => {
    const client = makeClient({
      getStatus: vi.fn(async () => {
        throw new ModelPackApiError(
          200,
          undefined,
          "model pack status response: expected a JSON object",
        );
      }),
    });
    render(<ModelPackPanel client={client} />);
    expect(await screen.findByText(MODEL_PACK_LOAD_FAILED)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(/expected a JSON object/);
  });
});

describe("ModelPackPanel：安装入参", () => {
  it("「安装全部」→ install(undefined)；不自动发安装请求", async () => {
    const client = makeClient();
    render(<ModelPackPanel client={client} />);
    expect(client.install).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByTestId("model-pack-install-all"));
    await waitFor(() => expect(client.install).toHaveBeenCalledTimes(1));
    expect(client.install).toHaveBeenCalledWith(undefined);
  });

  it("「安装此包」→ install([\"image\"])", async () => {
    const client = makeClient();
    render(<ModelPackPanel client={client} />);
    fireEvent.click(await screen.findByTestId("model-pack-install-image"));
    await waitFor(() => expect(client.install).toHaveBeenCalledTimes(1));
    expect(client.install).toHaveBeenCalledWith(["image"]);
  });
});

describe("ModelPackPanel：错误上屏", () => {
  it("409 operation-in-progress：显示人话标题＋原码，不静默", async () => {
    const client = makeClient({
      install: vi.fn(async () => {
        throw new ModelPackApiError(
          409,
          "operation-in-progress",
          "另一个模型包安装正在进行",
          false,
          "downloading",
        );
      }),
    });
    render(<ModelPackPanel client={client} />);
    fireEvent.click(await screen.findByTestId("model-pack-install-all"));
    const card = await screen.findByTestId("model-pack-error");
    expect(card).toHaveTextContent("另一个模型包安装正在进行，请等它结束。");
    expect(card).toHaveTextContent("另一个模型包安装正在进行");
    expect(screen.getByTestId("model-pack-error-code")).toHaveTextContent(
      "operation-in-progress",
    );
  });

  it("500 坏响应：显示通用标题与 HTTP 兜底文案", async () => {
    const client = makeClient({
      install: vi.fn(async () => {
        throw new ModelPackApiError(
          500,
          "MODEL_PACK_INTERNAL_ERROR",
          "模型包请求失败（HTTP 500）",
          true,
        );
      }),
    });
    render(<ModelPackPanel client={client} />);
    fireEvent.click(await screen.findByTestId("model-pack-install-all"));
    const card = await screen.findByTestId("model-pack-error");
    expect(card).toHaveTextContent("模型包服务内部错误。");
    expect(card).toHaveTextContent("模型包请求失败（HTTP 500）");
    expect(screen.getByTestId("model-pack-error-retryable")).toHaveTextContent(
      "可以重试",
    );
  });

  it("未登记错误码：通用标题＋原码（不把整段 JSON 当文案）", async () => {
    const client = makeClient({
      install: vi.fn(async () => {
        throw new ModelPackApiError(418, "teapot", "网关回了一个没登记的错误");
      }),
    });
    render(<ModelPackPanel client={client} />);
    fireEvent.click(await screen.findByTestId("model-pack-install-all"));
    const card = await screen.findByTestId("model-pack-error");
    expect(card).toHaveTextContent(MODEL_PACK_ERROR_GENERIC);
    // UX-06（2026-11-02）：工程码不再直接露在卡面上——收进「查看详情」折叠（审计 §5.8）。
    const detail = screen.getByTestId("model-pack-error-detail");
    expect(detail.tagName).toBe("DETAILS");
    expect(detail).not.toHaveAttribute("open");
    expect(detail).toHaveTextContent("teapot");
    expect(screen.getByTestId("model-pack-error-code")).toHaveTextContent("teapot");
    expect(card).toHaveTextContent("网关回了一个没登记的错误");
    // H18：details 之外也不许出现错误码——取整张错误卡、减掉 details 子树再断。
    const outside = card.cloneNode(true) as HTMLElement;
    outside.querySelector('[data-testid="model-pack-error-detail"]')?.remove();
    expect(outside.textContent).not.toContain("teapot");
  });
});

describe("ModelPackPanel：隐私边界", () => {
  it("上屏文本不含 URL、绝对路径、内部 id；只显示可读名称/大小/状态", async () => {
    const relativePath = "vae/qwen_image_vae.safetensors";
    const absolutePath = "C:\\Users\\alice\\models\\vae\\qwen_image_vae.safetensors";
    const internalPackId = "internal-pack-id-42";
    const internalOperationId = "op-internal-secret";
    const client = makeClient({
      getStatus: vi.fn(async () =>
        makeStatus("downloading", {
          packs: [
            makePack({
              id: internalPackId,
              label: "图像基础包",
              files: [makeFile({ relativePath })],
            }),
          ],
          operation: makeOperation({
            operationId: internalOperationId,
            packIds: [internalPackId],
            currentFile: absolutePath,
          }),
        }),
      ),
    });
    render(<ModelPackPanel client={client} />);
    await screen.findByTestId("model-pack-operation");

    const text = screen.getByTestId("model-pack-panel").textContent ?? "";
    // 只显示用户可读名称/大小/状态
    expect(text).toContain("图像基础包");
    expect(text).toContain("Qwen-Image VAE");
    expect(text).toContain(formatBytes(GIB) ?? "");
    expect(text).toContain(MODEL_PACK_STATE_LABELS.downloading);
    // 不暴露内部信息
    expect(text).not.toContain("http://");
    expect(text).not.toContain("https://");
    expect(text).not.toContain("C:\\");
    expect(text).not.toContain(relativePath);
    expect(text).not.toContain(absolutePath);
    expect(text).not.toContain(internalPackId);
    expect(text).not.toContain(internalOperationId);
  });
});

describe("ModelPackPanel：进度与大小", () => {
  it("有 progress/bytes：显示人话百分比与 已下载 / 总量", async () => {
    const client = makeClient({
      getStatus: vi.fn(async () =>
        makeStatus("downloading", {
          operation: makeOperation({
            progress: 0.25,
            bytesDone: 2 * GIB,
            bytesTotal: 8 * GIB,
          }),
        }),
      ),
    });
    render(<ModelPackPanel client={client} />);
    const text = await screen.findByTestId("model-pack-progress-text");
    expect(text).toHaveTextContent("25%");
    expect(text).toHaveTextContent("2.0 GB / 8.0 GB");
    expect(screen.getByTestId("model-pack-progress")).toHaveAttribute(
      "aria-valuenow",
      "25",
    );
  });

  it("没有 progress/bytes：只显示「还没有回报百分比」，不出现 NaN/undefined/假 0%", async () => {
    const client = makeClient({
      getStatus: vi.fn(async () =>
        makeStatus("downloading", {
          operation: makeOperation({
            progress: null,
            bytesDone: null,
            bytesTotal: null,
            filesDone: null,
            filesTotal: null,
            currentFile: null,
          }),
        }),
      ),
    });
    render(<ModelPackPanel client={client} />);
    const text = await screen.findByTestId("model-pack-progress-text");
    expect(text).toHaveTextContent(MODEL_PACK_PROGRESS_UNKNOWN);
    expect(screen.getByTestId("model-pack-progress")).not.toHaveAttribute(
      "aria-valuenow",
    );
    const bodyText = screen.getByTestId("model-pack-panel").textContent ?? "";
    expect(bodyText).not.toContain("NaN");
    expect(bodyText).not.toContain("undefined");
    expect(bodyText).not.toContain("0%");
  });
});

describe("ModelPackPanel：取消能力", () => {
  it("★ 活跃 operation 显示取消按钮；点击调用 cancel()，受理后显示等待提示", async () => {
    const client = makeClient({
      getStatus: vi.fn(async () =>
        makeStatus("downloading", {
          operation: makeOperation({ finishedAt: null }),
        }),
      ),
    });
    render(<ModelPackPanel client={client} />);

    const button = await screen.findByTestId("model-pack-cancel");
    expect(button).toHaveTextContent(MODEL_PACK_CANCEL_LABEL);
    expect(client.cancel).not.toHaveBeenCalled();

    fireEvent.click(button);
    await waitFor(() => expect(client.cancel).toHaveBeenCalledTimes(1));

    // 202 只代表受理：面板不提前改成「已取消」，只显示等待提示。
    const notice = await screen.findByTestId("model-pack-cancel-accepted");
    expect(notice).toHaveTextContent(MODEL_PACK_CANCEL_ACCEPTED_HINT);
    await waitFor(() =>
      expect(screen.getByTestId("model-pack-cancel")).toHaveTextContent(
        MODEL_PACK_CANCEL_WAITING_LABEL,
      ),
    );
    expect(screen.getByTestId("model-pack-cancel")).toBeDisabled();
  });

  it("★ operation 已收口（finishedAt 非空）不显示取消按钮", async () => {
    const client = makeClient({
      getStatus: vi.fn(async () =>
        makeStatus("downloading", {
          operation: makeOperation({ finishedAt: "2026-10-22T00:10:00.000Z" }),
        }),
      ),
    });
    render(<ModelPackPanel client={client} />);

    await screen.findByTestId("model-pack-operation");
    expect(screen.queryByTestId("model-pack-cancel")).toBeNull();
    expect(client.cancel).not.toHaveBeenCalled();
  });

  it("★ 没有下载中（未安装、无 operation）不显示取消按钮", async () => {
    const client = makeClient();
    render(<ModelPackPanel client={client} />);

    await screen.findByTestId("model-pack-state");
    expect(screen.queryByTestId("model-pack-cancel")).toBeNull();
    expect(client.cancel).not.toHaveBeenCalled();
  });

  it("取消请求失败：错误可见（原码＋人话），不静默", async () => {
    const client = makeClient({
      getStatus: vi.fn(async () =>
        makeStatus("downloading", {
          operation: makeOperation({ finishedAt: null }),
        }),
      ),
      cancel: vi.fn(async () => {
        throw new ModelPackApiError(
          500,
          "MODEL_PACK_INTERNAL_ERROR",
          "模型包管家内部错误；日志里有完整现场。",
          true,
        );
      }),
    });
    render(<ModelPackPanel client={client} />);

    fireEvent.click(await screen.findByTestId("model-pack-cancel"));
    const card = await screen.findByTestId("model-pack-error");
    expect(card).toHaveTextContent("模型包服务内部错误。");
    expect(card).toHaveTextContent("模型包管家内部错误");
    expect(screen.getByTestId("model-pack-error-code")).toHaveTextContent(
      "MODEL_PACK_INTERNAL_ERROR",
    );
    expect(screen.getByTestId("model-pack-error-retryable")).toHaveTextContent(
      "可以重试",
    );
  });
});

// ── 取消不是失败：cancelled 收口不弹错误卡（★ 点名在面板单测里）──────────────
//
// 真后端取消收口时返回 `state=cancelled`，同时**仍带**一份错误载荷
// `{code:"cancelled", retryable:false, phase:"cancelled"}`（见
// `src/comfyui_backend/model_pack.py` 的 `ModelPackManager._cancel_locked`）。
// 前端契约：取消是**状态**不是失败——`state=cancelled` ＋ `error.code=cancelled`
// 时不弹红色错误卡；该豁免只认这个 code（别的错误码仍要弹，防"取消把真错误吞了"）。
//
// 与 `ModelPackPanel.cancelSeam.test.tsx` 同一条判据（那一件保留不删）：本组把
// 断言钉在点名的面板单测里——去掉 `ModelPackPanel.tsx` 的取消豁免 ⇒ 第一条红；
// 把豁免放宽成"cancelled 状态一律不弹" ⇒ 第二条控制项红。
describe("ModelPackPanel：取消不是失败（cancelled 不弹错误卡）", () => {
  const AT_ISO = "2026-10-22T00:10:00.000Z";
  const CANCELLED_ERROR: ModelPackErrorInfo = {
    code: MODEL_PACK_CANCELLED_ERROR_CODE,
    message: "下载已取消",
    retryable: false,
    phase: "cancelled",
    at: AT_ISO,
  };

  /** 后端取消收口的真形状：状态与错误体同时在场，operation 已收口。 */
  function cancelledStatus(overrides: Partial<ModelPackStatus> = {}): ModelPackStatus {
    return makeStatus("cancelled", {
      operation: makeOperation({ phase: "cancelled", finishedAt: AT_ISO }),
      error: CANCELLED_ERROR,
      ...overrides,
    });
  }

  it("★ state=cancelled + error.code=cancelled：显示「已取消」，错误卡与错误码一个都不出现", async () => {
    const client = makeClient({
      getStatus: vi.fn(async () => cancelledStatus()),
    });
    render(<ModelPackPanel client={client} />);

    const stateNode = await screen.findByTestId("model-pack-state");
    expect(stateNode).toHaveTextContent(MODEL_PACK_STATE_LABELS.cancelled);
    expect(
      screen.getByText(MODEL_PACK_STATE_DESCRIPTIONS.cancelled),
    ).toBeInTheDocument();

    // 取消是状态不是失败：错误卡（含错误码/可重试标注/重试按钮）一律不出现。
    expect(screen.queryByTestId("model-pack-error")).toBeNull();
    expect(screen.queryByTestId("model-pack-error-code")).toBeNull();
    expect(screen.queryByTestId("model-pack-error-retryable")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("对照：cancelled 状态但错误码不是 cancelled（download-failed）→ 仍弹错误卡", async () => {
    const failedError: ModelPackErrorInfo = {
      code: "download-failed",
      message: "模型下载失败；稍后重试。",
      retryable: true,
      phase: "failed",
      at: AT_ISO,
    };
    const client = makeClient({
      getStatus: vi.fn(async () => cancelledStatus({ error: failedError })),
    });
    render(<ModelPackPanel client={client} />);

    const card = await screen.findByTestId("model-pack-error");
    expect(card).toHaveTextContent("模型下载失败；稍后重试。");
    expect(screen.getByTestId("model-pack-error-code")).toHaveTextContent(
      "download-failed",
    );
  });
});

// ── C5：刷新状态（`model-pack-refresh`）──────────────────────────────────
describe("ModelPackPanel：刷新状态（C5）", () => {
  it("加载中刷新钮禁用；点刷新 ⇒ 再拉一次状态，新快照直接上屏", async () => {
    let resolveFirst: (status: ModelPackStatus) => void = () => {};
    const firstStatus = new Promise<ModelPackStatus>((resolve) => {
      resolveFirst = resolve;
    });
    const getStatus = vi
      .fn<ModelPackClient["getStatus"]>()
      .mockImplementationOnce(() => firstStatus)
      .mockImplementationOnce(async () => makeStatus("installed"));
    const client = makeClient({ getStatus });

    render(<ModelPackPanel client={client} />);
    const refresh = screen.getByTestId("model-pack-refresh");
    expect(refresh).toHaveTextContent(MODEL_PACK_REFRESH_LABEL);
    expect(refresh).toBeDisabled();

    resolveFirst(makeStatus("missing"));
    await screen.findByTestId("model-pack-state");
    await waitFor(() => expect(refresh).not.toBeDisabled());
    expect(getStatus).toHaveBeenCalledTimes(1);

    fireEvent.click(refresh);
    await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
    // 刷新不是"重新进加载态"：旧快照在位时直接换新快照。
    await waitFor(() =>
      expect(screen.getByTestId("model-pack-state")).toHaveTextContent(
        MODEL_PACK_STATE_LABELS.installed,
      ),
    );
    expect(screen.getByTestId("model-pack-install-all")).toHaveTextContent(
      MODEL_PACK_INSTALLED_LABEL,
    );
    expect(screen.getByTestId("model-pack-install-all")).toBeDisabled();
    expect(screen.queryByTestId("model-pack-loading")).toBeNull();
  });

  it("刷新失败 ⇒ 保留最后一份快照（不打回空白），顶部给「状态刷新失败」＋原话", async () => {
    const getStatus = vi
      .fn<ModelPackClient["getStatus"]>()
      .mockResolvedValueOnce(makeStatus("missing"))
      .mockRejectedValueOnce(
        new ModelPackApiError(500, "MODEL_PACK_INTERNAL_ERROR", "刷新时网关 500", true),
      );
    const client = makeClient({ getStatus });

    render(<ModelPackPanel client={client} />);
    await screen.findByTestId("model-pack-state");
    fireEvent.click(screen.getByTestId("model-pack-refresh"));

    const banner = await screen.findByTestId("model-pack-refresh-error");
    expect(banner).toHaveTextContent(MODEL_PACK_REFRESH_FAILED);
    expect(banner).toHaveTextContent("刷新时网关 500");
    // 旧快照还在：状态行照旧，而"读取失败"整卡不出现。
    expect(screen.getByTestId("model-pack-state")).toHaveTextContent(
      MODEL_PACK_STATE_LABELS.missing,
    );
    expect(screen.queryByTestId("model-pack-load-error")).toBeNull();
    expect(screen.getByTestId("model-pack-install-all")).toBeEnabled();
  });
});

// ── C11：文件行／许可证／文件摘要 ────────────────────────────────────────
describe("ModelPackPanel：文件行、许可证与文件摘要（C11）", () => {
  it("每件文件一行：状态人话、断点字节/百分比/进度条、文件级错误上屏", async () => {
    const pack = makePack({
      id: "image",
      label: "图像基础包",
      fileCount: 3,
      files: [
        makeFile({
          file: "qwen_image_vae.safetensors",
          installed: true,
          bytesOnDisk: GIB,
          sizeBytes: GIB,
          partialBytes: 0,
          license: "Apache-2.0",
        }),
        makeFile({
          file: "clip_l.safetensors",
          sizeBytes: 2 * GIB,
          partialBytes: GIB / 2,
          license: "MIT",
        }),
        makeFile({
          file: "t5_encoder.safetensors",
          sizeBytes: GIB,
          error: {
            code: "download-failed",
            message: "连接中断，稍后重试",
            retryable: true,
            phase: "failed",
            at: null,
          },
        }),
      ],
    });
    const client = makeClient({
      getStatus: vi.fn(async () => makeStatus("partial", { packs: [pack] })),
    });
    render(<ModelPackPanel client={client} />);

    // 每件文件一行，行序＝清单序（不是"总共只画了第一件"）。
    const rows = await screen.findAllByTestId(/^model-pack-file-image-\d+$/);
    expect(rows).toHaveLength(3);

    expect(screen.getByTestId("model-pack-file-name-image-0")).toHaveTextContent("Qwen-Image VAE");
    expect(screen.getByTestId("model-pack-file-state-image-0")).toHaveTextContent(
      MODEL_PACK_FILE_STATE_LABELS.installed,
    );
    // 已装的那件没有断点块。
    expect(screen.queryByTestId("model-pack-file-partial-image-0")).toBeNull();

    expect(screen.getByTestId("model-pack-file-state-image-1")).toHaveTextContent(
      MODEL_PACK_FILE_STATE_LABELS.partial,
    );
    const partial = screen.getByTestId("model-pack-file-partial-image-1");
    expect(partial.textContent).toContain(MODEL_PACK_PARTIAL_PROGRESS_LABEL);
    expect(partial.textContent).toContain(formatBytes(GIB / 2) ?? "");
    expect(partial.textContent).toContain(formatBytes(2 * GIB) ?? "");
    expect(partial.textContent).toContain("25%");
    const progress = screen.getByTestId("model-pack-file-progress-image-1");
    expect(progress).toHaveAttribute("aria-valuenow", "25");
    expect(progress).toHaveAttribute("aria-valuetext", partial.textContent);

    expect(screen.getByTestId("model-pack-file-state-image-2")).toHaveTextContent(
      MODEL_PACK_FILE_STATE_LABELS.missing,
    );
    const fileError = screen.getByTestId("model-pack-file-error-image-2");
    expect(fileError.textContent).toContain("模型下载失败；稍后重试。");
    expect(fileError.textContent).toContain("连接中断，稍后重试");
  });

  it("许可证：包内混证逐条列出；一件都没标 ⇒「未标注」", async () => {
    const mixedPack = makePack({
      id: "image",
      label: "图像基础包",
      fileCount: 2,
      files: [
        makeFile({ file: "a.safetensors", license: "Apache-2.0" }),
        makeFile({ file: "b.safetensors", license: "MIT" }),
      ],
    });
    const unlicensedPack = makePack({
      id: "video",
      kind: "video",
      label: "视频基础包",
      fileCount: 1,
      files: [makeFile({ file: "c.safetensors", license: "" })],
    });
    const client = makeClient({
      getStatus: vi.fn(async () =>
        makeStatus("partial", { packs: [mixedPack, unlicensedPack] }),
      ),
    });
    render(<ModelPackPanel client={client} />);

    expect(await screen.findByTestId("model-pack-license-image")).toHaveTextContent(
      "Apache-2.0、MIT",
    );
    expect(screen.getByTestId("model-pack-license-video")).toHaveTextContent(
      MODEL_PACK_LICENSE_MISSING,
    );
  });

  it("文件摘要：跨包合计「已安装/总数」，有断点再加件数；无断点不加后缀", async () => {
    const partialPack = makePack({
      id: "image",
      fileCount: 2,
      files: [
        makeFile({ file: "a.safetensors", installed: true, bytesOnDisk: GIB, partialBytes: 0 }),
        makeFile({ file: "b.safetensors", partialBytes: GIB / 2 }),
      ],
    });
    const missingPack = makePack({
      id: "video",
      kind: "video",
      label: "视频基础包",
      fileCount: 1,
      files: [makeFile({ file: "c.safetensors" })],
    });
    const client = makeClient({
      getStatus: vi.fn(async () =>
        makeStatus("partial", { packs: [partialPack, missingPack] }),
      ),
    });
    render(<ModelPackPanel client={client} />);

    expect(await screen.findByTestId("model-pack-file-summary")).toHaveTextContent(
      "已安装 1/3 件 · 1 件有断点",
    );
  });

  it("页头有「与模型目录同一个根」提示，不出现绝对路径", async () => {
    const client = makeClient({
      getStatus: vi.fn(async () => makeStatus("missing")),
    });
    render(<ModelPackPanel client={client} />);

    const hint = await screen.findByTestId("model-pack-root-hint");
    expect(hint).toHaveTextContent(MODEL_PACK_MODELS_ROOT_HINT);
    expect(hint.textContent).toContain("模型目录");
    expect(hint.textContent).not.toMatch(/[A-Za-z]:\\/);
  });

  it("unknown 状态：安装全部与单包安装都禁用（只给刷新）", async () => {
    const client = makeClient({
      getStatus: vi.fn(async () => makeStatus("unknown")),
    });
    render(<ModelPackPanel client={client} />);

    expect(await screen.findByTestId("model-pack-install-all")).toBeDisabled();
    expect(screen.getByTestId("model-pack-install-image")).toBeDisabled();
  });

  it("文件摘要（无断点）：只给「已安装 x/y 件」", async () => {
    const installedPack = makePack({
      id: "image",
      fileCount: 2,
      files: [
        makeFile({ file: "a.safetensors", installed: true, bytesOnDisk: GIB, partialBytes: 0 }),
        makeFile({ file: "b.safetensors", installed: true, bytesOnDisk: GIB, partialBytes: 0 }),
      ],
    });
    const client = makeClient({
      getStatus: vi.fn(async () => makeStatus("installed", { packs: [installedPack] })),
    });
    render(<ModelPackPanel client={client} />);

    const summary = await screen.findByTestId("model-pack-file-summary");
    expect(summary).toHaveTextContent("已安装 2/2 件");
    expect(summary.textContent).not.toContain("断点");
  });
});
