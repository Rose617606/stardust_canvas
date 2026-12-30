/** 模型包面板：取消收口 seam（`f77c1456` 复核补测）。
 *
 * 真后端取消收口时返回 `state=cancelled`，同时**仍带**一份错误载荷
 * `{code:"cancelled", retryable:false, phase:"cancelled"}`（见
 * `src/comfyui_backend/model_pack.py` 的 `ModelPackManager._cancel_locked`）。
 * 前端契约：取消是**状态**不是失败——
 * ① `state=cancelled` ＋ `error.code=cancelled` 时不能弹红色错误卡；
 * ② 已取消后主按钮仍可点，能直接重新安装；
 * ③ 该豁免只认 `code=cancelled`：别的错误码仍要弹卡（防止「取消把真错误吞了」）。
 *
 * 本件用 fake client 回真形状的状态快照，不 mock 面板逻辑。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ModelPackPanel } from "./ModelPackPanel";
import type { ModelPackClient } from "./modelPackApi";
import {
  MODEL_PACK_CANCELLED_ERROR_CODE,
  MODEL_PACK_CANCEL_ACCEPTED_HINT,
  MODEL_PACK_CANCEL_WAITING_LABEL,
  MODEL_PACK_INSTALL_ALL_LABEL,
  MODEL_PACK_STATE_DESCRIPTIONS,
  MODEL_PACK_STATE_LABELS,
  type ModelPack,
  type ModelPackErrorInfo,
  type ModelPackFile,
  type ModelPackOperation,
  type ModelPackStatus,
} from "./modelPackConstants";

const GIB = 1024 ** 3;
const AT_ISO = "2026-10-22T00:10:00.000Z";
const FILE_NAME = "qwen_image_vae.safetensors";
const FILE_RELATIVE_PATH = `vae/${FILE_NAME}`;

const CANCELLED_ERROR: ModelPackErrorInfo = {
  code: MODEL_PACK_CANCELLED_ERROR_CODE,
  message: "下载已取消",
  retryable: false,
  phase: "cancelled",
  at: AT_ISO,
};

function makeFile(overrides: Partial<ModelPackFile> = {}): ModelPackFile {
  return {
    file: FILE_NAME,
    targetSubdir: "vae",
    relativePath: FILE_RELATIVE_PATH,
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

function makeOperation(
  overrides: Partial<ModelPackOperation> = {},
): ModelPackOperation {
  return {
    operationId: "op-cancelled",
    kind: "model-install",
    phase: "cancelled",
    progress: 0.2,
    packIds: ["image"],
    currentFile: FILE_RELATIVE_PATH,
    filesTotal: 1,
    filesDone: 0,
    bytesTotal: GIB,
    bytesDone: GIB / 5,
    startedAt: AT_ISO,
    finishedAt: AT_ISO,
    error: CANCELLED_ERROR,
    ...overrides,
  };
}

/** 取消收口的真形状：状态与错误体同时在场，operation 已收口（finishedAt 非空）。 */
function cancelledStatus(
  overrides: Partial<ModelPackStatus> = {},
): ModelPackStatus {
  return {
    schemaVersion: 1,
    state: "cancelled",
    packs: [makePack()],
    totalBytes: GIB,
    installedBytes: 0,
    missingBytes: GIB,
    operation: makeOperation(),
    error: CANCELLED_ERROR,
    updatedAt: AT_ISO,
    ...overrides,
  };
}

/** 活跃下载：取消按钮可见（`finishedAt === null`）；轮询仍回 downloading ⇒ 等待提示保留。
 *  复用 `cancelledStatus` 只是复用整份快照的形状，状态字段全部覆盖。 */
function downloadingStatus(overrides: Partial<ModelPackStatus> = {}): ModelPackStatus {
  return cancelledStatus({
    state: "downloading",
    operation: makeOperation({ phase: "downloading", finishedAt: null, error: null }),
    error: null,
    ...overrides,
  });
}

function makeClient(status: ModelPackStatus): ModelPackClient {
  return {
    getStatus: vi.fn(async () => status),
    install: vi.fn(async () => ({
      operationId: "op-next",
      state: "downloading" as const,
      accepted: true,
      operation: null,
    })),
    cancel: vi.fn(async () => ({
      operationId: null,
      state: "cancelled" as const,
      accepted: false,
      operation: null,
    })),
  };
}

afterEach(() => cleanup());

describe("ModelPackPanel：取消收口 seam", () => {
  it("★ 点取消 → `client.cancel()` 恰一次；受理后显示等待提示（14 号审计 S4）", async () => {
    // 本文件原先只测 cancelled 快照的渲染与重装，从不点 `model-pack-cancel`；
    // 删掉面板里的 `client.cancel()` 它仍 3 passed。这条把「点 → 真调用 → 等待」
    // 补进本文件，使文件名与实际覆盖一致。
    const client = makeClient(downloadingStatus());
    vi.mocked(client.cancel).mockResolvedValue({
      operationId: "op-cancel",
      state: "downloading",
      accepted: true,
      operation: null,
    });
    render(<ModelPackPanel client={client} />);

    const button = await screen.findByTestId("model-pack-cancel");
    expect(client.cancel).not.toHaveBeenCalled();

    fireEvent.click(button);

    await waitFor(() => expect(client.cancel).toHaveBeenCalledTimes(1));
    expect(client.cancel).toHaveBeenCalledWith();
    // 202 只代表受理：面板不提前改状态，只上「等待取消」提示 + 按钮禁用。
    const notice = await screen.findByTestId("model-pack-cancel-accepted");
    expect(notice).toHaveTextContent(MODEL_PACK_CANCEL_ACCEPTED_HINT);
    await waitFor(() =>
      expect(screen.getByTestId("model-pack-cancel")).toHaveTextContent(
        MODEL_PACK_CANCEL_WAITING_LABEL,
      ),
    );
    expect(screen.getByTestId("model-pack-cancel")).toBeDisabled();
  });

  it("★ state=cancelled + error.code=cancelled：显示「已取消」状态，不弹红色错误卡", async () => {
    const client = makeClient(cancelledStatus());
    render(<ModelPackPanel client={client} />);

    const stateNode = await screen.findByTestId("model-pack-state");
    expect(stateNode).toHaveTextContent(MODEL_PACK_STATE_LABELS.cancelled);
    expect(
      screen.getByText(MODEL_PACK_STATE_DESCRIPTIONS.cancelled),
    ).toBeInTheDocument();

    // 取消不是失败：错误卡（含错误码/可重试标注/重试按钮）一律不出现。
    expect(screen.queryByTestId("model-pack-error")).toBeNull();
    expect(screen.queryByTestId("model-pack-error-code")).toBeNull();
    expect(screen.queryByTestId("model-pack-error-retryable")).toBeNull();
    expect(screen.queryByTestId("model-pack-error-retry")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("★ 已取消后可以直接重新安装：主按钮可用，点击重发 install(undefined)", async () => {
    const client = makeClient(cancelledStatus());
    render(<ModelPackPanel client={client} />);

    const button = await screen.findByTestId("model-pack-install-all");
    expect(button).toBeEnabled();
    expect(button).toHaveTextContent(MODEL_PACK_INSTALL_ALL_LABEL);
    expect(client.install).not.toHaveBeenCalled();

    fireEvent.click(button);
    await waitFor(() => expect(client.install).toHaveBeenCalledTimes(1));
    expect(client.install).toHaveBeenCalledWith(undefined);
  });

  it("对照：cancelled 状态但错误码不是 cancelled（如 download-failed）仍弹错误卡", async () => {
    const failedError: ModelPackErrorInfo = {
      code: "download-failed",
      message: "模型下载失败；稍后重试。",
      retryable: true,
      phase: "failed",
      at: AT_ISO,
    };
    const client = makeClient(cancelledStatus({ error: failedError }));
    render(<ModelPackPanel client={client} />);

    const card = await screen.findByTestId("model-pack-error");
    expect(card).toHaveTextContent("模型下载失败；稍后重试。");
    expect(screen.getByTestId("model-pack-error-code")).toHaveTextContent(
      "download-failed",
    );
  });
});
