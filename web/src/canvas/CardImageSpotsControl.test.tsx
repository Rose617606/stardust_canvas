/** 卡上「首帧 / 尾帧」两格图片落点 —— 组件测。
 *
 * 钉四件事：①只在货单声明了 `image_paths.spots` 的任务卡上出现；
 * ②选择已有图片 / 上传 / 清除都把**工作区相对路径**按 position 写回节点；
 * ③上传失败、类型不对、写回落空都要**出声**；④只给尾帧时给出明确提示。
 *
 * 上传口走 props 注入（同 `VoicePanel` 的 `uploadFile`），不在用例里发真网络。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useCallback, useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NodeDataWriteProvider } from "./nodeDataWrite";
import {
  createAssetIndexStore,
  getAssetIndexStore,
  resetDefaultAssetIndexClient,
  setAssetIndexStore,
} from "../tags/assetIndex";
import {
  CARD_IMAGE_SPOTS_BLOCK_TESTID,
  CardImageSpotsControl,
  imageSpotTestId,
} from "./CardImageSpotsControl";
import { createUploadClient, type UploadedFile } from "../upload/uploadApi";

afterEach(cleanup);

beforeEach(() => {
  setAssetIndexStore(createAssetIndexStore());
  resetDefaultAssetIndexClient();
});

const CARD = { id: "v1", type: "video", data: { model_id: "h3_t2v", prompt: "镜头推进" } };

function uploaded(relative: string): UploadedFile {
  return { relative, path: relative, staged: false };
}

function renderControl(
  node: Record<string, unknown> = CARD,
  options: {
    updateNodeData?: (nodeId: string, patch: Record<string, unknown>) => boolean;
    uploadImage?: (file: File) => Promise<UploadedFile>;
  } = {},
) {
  const updateNodeData = options.updateNodeData ?? vi.fn(() => true);
  const uploadImage = options.uploadImage ?? vi.fn(async () => uploaded("images/up.png"));
  render(
    <NodeDataWriteProvider value={updateNodeData}>
      <CardImageSpotsControl
        node={node as { id: string; type?: string | null; data?: Record<string, unknown> }}
        uploadImage={uploadImage as never}
      />
    </NodeDataWriteProvider>,
  );
  return { updateNodeData, uploadImage };
}

function spotPart(index: number, part: "upload" | "upload-input" | "select" | "clear"): HTMLElement {
  const element = document.querySelector(
    `[data-testid="${imageSpotTestId(index)}-${part}"]`,
  );
  expect(element).not.toBeNull();
  return element as HTMLElement;
}

/** 可被外部改 `data` 的宿主：模拟"上传途中另一处写进了 image_paths"。 */
function Harness({
  initialData,
  uploadImage,
}: {
  initialData: Record<string, unknown>;
  uploadImage: (file: File) => Promise<UploadedFile>;
}) {
  const [data, setData] = useState(initialData);
  const updateNodeData = useCallback(
    (_nodeId: string, patch: Record<string, unknown>): boolean => {
      setData((previous) => ({ ...previous, ...patch }));
      return true;
    },
    [],
  );
  return (
    <NodeDataWriteProvider value={updateNodeData}>
      <button
        type="button"
        data-testid="external-write-last"
        onClick={() =>
          setData((previous) => ({
            ...previous,
            image_paths: ["", "images/external-last.png"],
          }))
        }
      >
        外部写尾帧
      </button>
      <span data-testid="harness-paths">{JSON.stringify(data.image_paths ?? [])}</span>
      <CardImageSpotsControl
        node={{ id: "v1", type: "video", data }}
        uploadImage={uploadImage}
      />
    </NodeDataWriteProvider>
  );
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

describe("CardImageSpotsControl：渲染", () => {
  it("h3_t2v 任务卡 ⇒ 出现「首帧」「尾帧」两格，按 0/1 排", () => {
    renderControl();
    expect(screen.getByTestId(CARD_IMAGE_SPOTS_BLOCK_TESTID)).toBeInTheDocument();
    expect(screen.getByTestId(imageSpotTestId(0))).toHaveTextContent("首帧");
    expect(screen.getByTestId(imageSpotTestId(1))).toHaveTextContent("尾帧");
    expect(screen.getByTestId(imageSpotTestId(0))).toHaveTextContent("第 1 张");
    expect(screen.getByTestId(imageSpotTestId(1))).toHaveTextContent("第 2 张");
  });

  it("不是图片落点卡（没有 spots / 卡类型不符）⇒ 整件不画", () => {
    renderControl({ id: "v1", type: "video", data: { model_id: "h3_lipsync" } });
    expect(screen.queryByTestId(CARD_IMAGE_SPOTS_BLOCK_TESTID)).not.toBeInTheDocument();
  });

  it("没有写入口（画布外渲染）⇒ 整件不画（降级不是撒谎）", () => {
    render(
      <CardImageSpotsControl
        node={CARD as { id: string; type?: string | null; data?: Record<string, unknown> }}
      />,
    );
    expect(screen.queryByTestId(CARD_IMAGE_SPOTS_BLOCK_TESTID)).not.toBeInTheDocument();
  });

  it("已选首帧时显示文件名；两格都在时两行各自可读", () => {
    renderControl({
      ...CARD,
      data: {
        ...CARD.data,
        image_paths: ["images/first.png", "images/last.png"],
      },
    });
    expect(screen.getByTestId(imageSpotTestId(0))).toHaveTextContent("first.png");
    expect(screen.getByTestId(imageSpotTestId(1))).toHaveTextContent("last.png");
  });
});

describe("CardImageSpotsControl：选择已有图片（按 position 写回）", () => {
  it("选首帧 ⇒ updateNodeData(image_paths[0])", () => {
    getAssetIndexStore().setReady(
      [{ id: "asset-1", path: "images/ref.png", type: "image", name: "ref.png" }],
      new Set(),
    );
    const { updateNodeData } = renderControl();
    fireEvent.change(spotPart(0, "select"), { target: { value: "images/ref.png" } });
    expect(updateNodeData).toHaveBeenCalledWith("v1", {
      image_paths: ["images/ref.png"],
    });
  });

  it("选尾帧 ⇒ 位置 1，不挤到位置 0", () => {
    getAssetIndexStore().setReady(
      [{ id: "asset-2", path: "images/last.png", type: "image", name: "last.png" }],
      new Set(),
    );
    const { updateNodeData } = renderControl({
      ...CARD,
      data: { ...CARD.data, image_paths: ["images/first.png"] },
    });
    fireEvent.change(spotPart(1, "select"), { target: { value: "images/last.png" } });
    expect(updateNodeData).toHaveBeenCalledWith("v1", {
      image_paths: ["images/first.png", "images/last.png"],
    });
  });

  it("清除首帧 ⇒ 只清这一格（尾帧原位保留，生成前会被判缺口）", () => {
    const { updateNodeData } = renderControl({
      ...CARD,
      data: {
        ...CARD.data,
        image_paths: ["images/first.png", "images/last.png"],
      },
    });
    fireEvent.click(spotPart(0, "clear"));
    expect(updateNodeData).toHaveBeenCalledWith("v1", {
      image_paths: ["", "images/last.png"],
    });
  });

  it("写回落空（节点已不在画布）⇒ role=alert 出声，不装作存上", () => {
    getAssetIndexStore().setReady(
      [{ id: "asset-1", path: "images/ref.png", type: "image", name: "ref.png" }],
      new Set(),
    );
    renderControl(CARD, { updateNodeData: () => false });
    fireEvent.change(spotPart(0, "select"), { target: { value: "images/ref.png" } });
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("画布上已经找不到这个节点，所以没能保存。");
  });
});

describe("CardImageSpotsControl：上传", () => {
  it("上传图片 ⇒ 走注入的上传口，回填 relative（工作区相对路径）", async () => {
    const uploadImage = vi.fn(async () => uploaded("images/uploaded.png"));
    const { updateNodeData } = renderControl(CARD, { uploadImage });
    const file = new File(["png"], "first.png", { type: "image/png" });
    fireEvent.change(spotPart(0, "upload-input"), { target: { files: [file] } });
    await vi.waitFor(() =>
      expect(uploadImage).toHaveBeenCalledWith(expect.objectContaining({ name: "first.png" })),
    );
    expect(updateNodeData).toHaveBeenCalledWith("v1", {
      image_paths: ["images/uploaded.png"],
    });
  });

  it("上传失败 ⇒ role=alert 亮原因，不写节点", async () => {
    const uploadImage = vi.fn(async () => {
      throw new Error("网络断了");
    });
    const { updateNodeData } = renderControl(CARD, { uploadImage });
    const file = new File(["png"], "first.png", { type: "image/png" });
    fireEvent.change(spotPart(0, "upload-input"), { target: { files: [file] } });
    await vi.waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("网络断了"));
    expect(updateNodeData).not.toHaveBeenCalled();
  });

  it("HEIC 转换失败（真实 uploadFile 链）⇒ role=alert 亮服务器原话，不写节点（P-310）", async () => {
    const heicPreview = vi.fn(async () => ({
      ok: false as const,
      message: "HEIC conversion failed: sharp: …",
    }));
    const fetchImpl = vi.fn(
      async () =>
        new Response(JSON.stringify({ ok: true, relative: "images/first.heic" }), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        }),
    );
    const uploadImage = createUploadClient({
      baseUrl: "http://gw.test",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      heicPreview,
    }).uploadFile;
    const { updateNodeData } = renderControl(CARD, { uploadImage });
    const file = new File(["heic"], "first.heic", { type: "image/heic" });

    fireEvent.change(spotPart(0, "upload-input"), { target: { files: [file] } });

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("HEIC 转换失败："));
    expect(screen.getByRole("alert")).toHaveTextContent("HEIC conversion failed: sharp: …");
    // 转换失败 = 上传没发生：假 fetch 一次都不该被调，节点也不写。
    expect(fetchImpl).not.toHaveBeenCalled();
    expect(updateNodeData).not.toHaveBeenCalled();
  });

  it("类型不对 ⇒ 上传口一次都不调，就地报「类型不在允许范围内」", () => {
    const uploadImage = vi.fn(async () => uploaded("images/x.png"));
    renderControl(CARD, { uploadImage });
    const file = new File(["txt"], "notes.txt", { type: "text/plain" });
    fireEvent.change(spotPart(0, "upload-input"), { target: { files: [file] } });
    expect(uploadImage).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent("类型不在允许范围内");
  });
});

describe("CardImageSpotsControl：上传期间不许并发写（e1 复核）", () => {
  it("首帧上传未返回时，尾帧那一行的上传/选择/清除全部禁用", async () => {
    const pending = deferred<UploadedFile>();
    const uploadImage = vi.fn(() => pending.promise);
    render(
      <Harness
        initialData={{ ...CARD.data, image_paths: ["", "images/last.png"] }}
        uploadImage={uploadImage}
      />,
    );
    const file = new File(["png"], "first.png", { type: "image/png" });
    fireEvent.change(spotPart(0, "upload-input"), { target: { files: [file] } });
    await waitFor(() => expect(uploadImage).toHaveBeenCalledTimes(1));

    // 上传那一行换文案；另一行**不换文案但整行禁用**（入口上堵掉两路写）。
    expect(spotPart(0, "upload")).toHaveTextContent("上传中…");
    expect(spotPart(1, "upload")).toHaveTextContent("上传");
    expect((spotPart(1, "upload") as HTMLButtonElement).disabled).toBe(true);
    expect((spotPart(1, "select") as HTMLSelectElement).disabled).toBe(true);
    expect((spotPart(1, "clear") as HTMLButtonElement).disabled).toBe(true);

    pending.resolve(uploaded("images/uploaded.png"));
    await waitFor(() =>
      expect(screen.getByTestId("harness-paths")).toHaveTextContent(
        '["images/uploaded.png","images/last.png"]',
      ),
    );
  });

  it("上传途中别处写进 image_paths ⇒ 上传返回后按最新值合并，不覆盖", async () => {
    const pending = deferred<UploadedFile>();
    const uploadImage = vi.fn(() => pending.promise);
    render(
      <Harness initialData={{ ...CARD.data, image_paths: [] }} uploadImage={uploadImage} />,
    );
    const file = new File(["png"], "first.png", { type: "image/png" });
    fireEvent.change(spotPart(0, "upload-input"), { target: { files: [file] } });
    await waitFor(() => expect(uploadImage).toHaveBeenCalledTimes(1));

    // 模拟另一条写路（不是本 UI——本 UI 已被上面那条禁用闸挡住）在上传途中写尾帧。
    fireEvent.click(screen.getByTestId("external-write-last"));
    expect(screen.getByTestId("harness-paths")).toHaveTextContent(
      '["","images/external-last.png"]',
    );

    pending.resolve(uploaded("images/uploaded.png"));
    await waitFor(() =>
      expect(screen.getByTestId("harness-paths")).toHaveTextContent(
        '["images/uploaded.png","images/external-last.png"]',
      ),
    );
  });

  it("上传中另一行被程序化 change：handler 入口闸仍不许第二次上传", async () => {
    const pending = deferred<UploadedFile>();
    const uploadImage = vi.fn(() => pending.promise);
    render(
      <Harness
        initialData={{ ...CARD.data, image_paths: ["", "images/last.png"] }}
        uploadImage={uploadImage}
      />,
    );
    const first = new File(["png"], "first.png", { type: "image/png" });
    fireEvent.change(spotPart(0, "upload-input"), { target: { files: [first] } });
    await waitFor(() => expect(uploadImage).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(spotPart(0, "upload")).toHaveTextContent("上传中…"),
    );

    // disabled 属性挡不住 fireEvent.change（同 dispatchEvent 绕过 disabled 的思路）：
    // 这里钉的是 handleUpload 自己的 `busyIndex !== null` 闸，不是 UI 的 disabled。
    const second = new File(["png"], "second.png", { type: "image/png" });
    fireEvent.change(spotPart(1, "upload-input"), { target: { files: [second] } });
    await Promise.resolve();
    expect(uploadImage).toHaveBeenCalledTimes(1);

    pending.resolve(uploaded("images/uploaded.png"));
    await waitFor(() =>
      expect(screen.getByTestId("harness-paths")).toHaveTextContent(
        '["images/uploaded.png","images/last.png"]',
      ),
    );
  });
});

describe("CardImageSpotsControl：只给尾帧的提示", () => {
  it("首帧空、尾帧有 ⇒ 就地说明为什么不能这样提交", () => {
    renderControl({
      ...CARD,
      data: { ...CARD.data, image_paths: ["", "images/last.png"] },
    });
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("首帧");
    expect(alert).toHaveTextContent("位置");
  });
});
