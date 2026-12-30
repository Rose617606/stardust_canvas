/** 项目归档面板（B11 · N 族）—— 行为逐条钉死；期望值出处＝渲染端/主进程实读。
 *
 * | 本件钉的格 | 实读出处（转述） |
 * |---|---|
 * | 两个动作钮文案（逐字） | 桌面壳菜单项 zh 档，逐字实读 |
 * | 导出中标题 | 渲染端导出面板的标题模板，实读尾随 ` {percent}%`——本仓无进度通道，登记 |
 * | 导出成功/失败标题 | 渲染端导出面板两条状态标题，逐字实读 |
 * | 导入中/成功/部分未恢复/失败标题 | 渲染端导入面板四条状态标题，逐字实读 |
 * | 「部分未恢复」判据＝missing > 0（expected − inserted） | 渲染端 `handleImportResult` 一族：missing 按 expected − inserted 算 |
 * | 结果行展示路径（toast 的 description＝filePath／targetDir） | 渲染端导入结果 toast 的两处 description 读法 |
 *
 * ★ 2026-10-23（P-140b 用户用语改版）：面板与两节、两钮、六条状态标题统一改叫
 *   「备份／恢复」——**这是用户点名的偏离**，改版前的逐字文案不再是本件的期望值；上表保留
 *   只作"实读长什么样"的出处记录。见 `archiveConstants.ts` 的改版注。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ArchivePanel } from "./ArchivePanel";
import { ArchiveApiError, type ArchiveClient } from "./archiveApi";
import type { ArchiveExportResult, ArchiveImportResult } from "./archiveConstants";

afterEach(() => {
  cleanup();
});

function exportResult(overrides: Partial<ArchiveExportResult> = {}): ArchiveExportResult {
  return {
    filePath: "D:/workspace/e2e-ws-1009-2026-10-11.zip",
    size: 2048,
    opencodeSessionCount: 0,
    dedupAliasCount: 0,
    ...overrides,
  };
}

function importResult(overrides: Partial<ArchiveImportResult> = {}): ArchiveImportResult {
  return {
    targetDir: "D:/workspace/demo",
    name: "demo",
    originalName: "demo",
    opencodeSessionCount: 0,
    expectedOpencodeSessionCount: 0,
    opencodeImportError: null,
    rematerializedAliasCount: 0,
    ...overrides,
  };
}

function makeClient(overrides: Partial<ArchiveClient> = {}): ArchiveClient {
  return {
    exportProjectZip: vi.fn(async () => exportResult()),
    importProjectZip: vi.fn(async () => importResult()),
    ...overrides,
  };
}

describe("ArchivePanel", () => {
  it("两个动作钮文案＝改版用语（备份当前项目／从备份恢复）；导出/导入各一个输入区", () => {
    render(<ArchivePanel client={makeClient()} baseUrl="http://gw" />);
    expect(screen.getByTestId("archive-panel")).toBeInTheDocument();
    expect(screen.getByText("备份当前项目")).toBeInTheDocument();
    expect(screen.getByText("从备份包恢复")).toBeInTheDocument();
    expect(screen.getByTestId("archive-export-dest")).toBeInTheDocument();
    expect(screen.getByTestId("archive-import-zip")).toBeInTheDocument();
    expect(screen.getByTestId("archive-import-dest")).toBeInTheDocument();
  });

  it("两节各有一枚「备份／恢复」组标题（存在性；不锁细节）", () => {
    render(<ArchivePanel client={makeClient()} baseUrl="http://gw" />);
    // 2026-10-23 用户用语改版：两节说明行同时承担分组标题，前缀直说「备份：」「恢复：」。
    expect(screen.getByText(/^备份：/)).toBeInTheDocument();
    expect(screen.getByText(/^恢复：/)).toBeInTheDocument();
  });

  it("导出：留空落点 ⇒ 客户端收 undefined；跑动中标题是「正在备份项目」且钮禁用；成功后「项目已备份」＋路径", async () => {
    let release: (() => void) | undefined;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    const client = makeClient({
      exportProjectZip: vi.fn(async () => {
        await pending;
        return exportResult();
      }),
    });
    render(<ArchivePanel client={client} baseUrl="http://gw" />);
    fireEvent.click(screen.getByTestId("archive-export-run"));
    expect(await screen.findByText("项目备份进行中")).toBeInTheDocument();
    expect(screen.getByTestId("archive-export-run")).toBeDisabled();
    release?.();
    await waitFor(() => expect(screen.getByText("项目已备份")).toBeInTheDocument());
    expect(client.exportProjectZip).toHaveBeenCalledWith(undefined);
    expect(screen.getByText("D:/workspace/e2e-ws-1009-2026-10-11.zip")).toBeInTheDocument();
  });

  it("导出：填了落点 ⇒ 去空白后逐字传；结果行给「打开备份包」新标签链接（/api/local-file）", async () => {
    const client = makeClient();
    render(<ArchivePanel client={client} baseUrl="http://gw" />);
    fireEvent.change(screen.getByTestId("archive-export-dest"), {
      target: { value: "  D:/out/proj.zip  " },
    });
    fireEvent.click(screen.getByTestId("archive-export-run"));
    await waitFor(() => expect(client.exportProjectZip).toHaveBeenCalledWith("D:/out/proj.zip"));
    const link = await screen.findByTestId("archive-export-open");
    expect(link.getAttribute("href")).toBe(
      "http://gw/api/local-file?path=" + encodeURIComponent("D:/workspace/e2e-ws-1009-2026-10-11.zip"),
    );
    expect(link.getAttribute("target")).toBe("_blank");
  });

  it("导出失败：标题「备份失败」＋服务端 message；醒目（role=alert）", async () => {
    const client = makeClient({
      exportProjectZip: vi.fn(async () => {
        throw new ArchiveApiError(
          400,
          "INVALID_REQUEST",
          "Project archive export to zip failed: Export destination must be outside the project folder",
        );
      }),
    });
    render(<ArchivePanel client={client} baseUrl="http://gw" />);
    fireEvent.click(screen.getByTestId("archive-export-run"));
    expect(await screen.findByText("备份未成功")).toBeInTheDocument();
    expect(
      screen.getByText(/must be outside the project folder/),
    ).toBeInTheDocument();
  });

  it("导入：zip 路径为空 ⇒ 一个请求都不发，只提示必填", async () => {
    const client = makeClient();
    render(<ArchivePanel client={client} baseUrl="http://gw" />);
    fireEvent.click(screen.getByTestId("archive-import-run"));
    expect(await screen.findByText("请先填备份包（.zip）的路径")).toBeInTheDocument();
    expect(client.importProjectZip).not.toHaveBeenCalled();
  });

  it("导入：路径与落点都传给客户端；成功标题「项目已恢复」＋targetDir", async () => {
    const client = makeClient();
    render(<ArchivePanel client={client} baseUrl="http://gw" />);
    fireEvent.change(screen.getByTestId("archive-import-zip"), {
      target: { value: "D:/in/proj.zip" },
    });
    fireEvent.change(screen.getByTestId("archive-import-dest"), {
      target: { value: "D:/out" },
    });
    fireEvent.click(screen.getByTestId("archive-import-run"));
    await waitFor(() =>
      expect(client.importProjectZip).toHaveBeenCalledWith({
        zipPath: "D:/in/proj.zip",
        destDir: "D:/out",
      }),
    );
    expect(await screen.findByText("项目已恢复")).toBeInTheDocument();
    expect(screen.getByText("D:/workspace/demo")).toBeInTheDocument();
  });

  it("导入：缺会话（expected>inserted）⇒「项目已恢复，但部分会话未恢复」＋细节", async () => {
    const client = makeClient({
      importProjectZip: vi.fn(async () =>
        importResult({
          opencodeSessionCount: 0,
          expectedOpencodeSessionCount: 2,
          opencodeImportError: "OpenCode session store unavailable",
        }),
      ),
    });
    render(<ArchivePanel client={client} baseUrl="http://gw" />);
    fireEvent.change(screen.getByTestId("archive-import-zip"), {
      target: { value: "D:/in/proj.zip" },
    });
    fireEvent.click(screen.getByTestId("archive-import-run"));
    expect(await screen.findByText("项目已恢复，但部分会话未能恢复")).toBeInTheDocument();
    expect(screen.getByText(/OpenCode session store unavailable/)).toBeInTheDocument();
  });

  it("导入：恢复目录落工作区内（后端可识别码）⇒ 给用户可读的中文提示", async () => {
    const client = makeClient({
      importProjectZip: vi.fn(async () => {
        throw new ArchiveApiError(
          400,
          "IMPORT_DEST_INSIDE_WORKSPACE",
          "Project archive import from zip failed: Import destination must be outside the workspace folder",
        );
      }),
    });
    render(<ArchivePanel client={client} baseUrl="http://gw" />);
    fireEvent.change(screen.getByTestId("archive-import-zip"), {
      target: { value: "D:/in/bad.zip" },
    });
    fireEvent.change(screen.getByTestId("archive-import-dest"), {
      target: { value: "D:/ws/inside" },
    });
    fireEvent.click(screen.getByTestId("archive-import-run"));

    expect(await screen.findByText("恢复未成功")).toBeInTheDocument();
    expect(
      screen.getByText("恢复目录不能落在当前工作区内，请换一个工作区之外的目录。"),
    ).toBeInTheDocument();
  });

  it("导入失败：标题「恢复失败」＋服务端 message（role=alert）", async () => {
    const client = makeClient({
      importProjectZip: vi.fn(async () => {
        throw new ArchiveApiError(
          400,
          "INVALID_REQUEST",
          "Project archive import from zip failed: Not a Hub project archive: manifest.json missing",
        );
      }),
    });
    render(<ArchivePanel client={client} baseUrl="http://gw" />);
    fireEvent.change(screen.getByTestId("archive-import-zip"), {
      target: { value: "D:/in/bad.zip" },
    });
    fireEvent.click(screen.getByTestId("archive-import-run"));
    expect(await screen.findByText("恢复未成功")).toBeInTheDocument();
    expect(screen.getByText(/manifest.json missing/)).toBeInTheDocument();
  });
});
