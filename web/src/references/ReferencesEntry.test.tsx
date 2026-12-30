/** 引用与依赖的入口件 —— 开合语义与「浮层里就是那个面板」两格。 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ReferencesEntry } from "./ReferencesEntry";
import type { CanvasReferencesClient } from "./canvasReferencesApi";
import type { DependenciesClient } from "./dependenciesApi";

afterEach(() => {
  cleanup();
});

const referencesClient: CanvasReferencesClient = {
  searchReferences: vi.fn(async () => []),
  resolveReferences: vi.fn(async () => []),
  loadReferenceText: vi.fn(async () => ""),
  referenceContentUrl: vi.fn(() => "http://gw/x"),
};

const dependenciesClient: DependenciesClient = {
  getUpstream: vi.fn(async () => ({ asset_id: "", depth: 0, nodes: [] })),
  getDownstream: vi.fn(async () => ({ asset_id: "", depth: 0, nodes: [] })),
  getInputs: vi.fn(async () => ({ asset_id: "", inputs: [] })),
  addDependency: vi.fn(async () => ({ id: 1 })),
  removeDependency: vi.fn(async () => ({ ok: true, deleted: true })),
};

describe("ReferencesEntry", () => {
  it("默认不渲染浮层；点钮才开", () => {
    render(
      <ReferencesEntry referencesClient={referencesClient} dependenciesClient={dependenciesClient} />,
    );
    expect(screen.queryByText("提及文件")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /引用与依赖/ }));
    expect(screen.getByText("提及文件")).toBeDefined();
  });

  it("浮层里就是那个面板（两个页签都在）", () => {
    render(
      <ReferencesEntry referencesClient={referencesClient} dependenciesClient={dependenciesClient} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /引用与依赖/ }));
    expect(screen.getByRole("tab", { name: "引用" })).toBeDefined();
    expect(screen.getByRole("tab", { name: "依赖" })).toBeDefined();
  });

  it("埋点：钮上有 `references-entry`（纪律 #67① 的埋点迁移位）", () => {
    render(
      <ReferencesEntry referencesClient={referencesClient} dependenciesClient={dependenciesClient} />,
    );
    expect(document.querySelector('[data-action-ui-id="references-entry"]')).not.toBeNull();
  });

  it("生产缺省不吃注入 —— 冒烟：不给 client 也能挂载（不炸，不开浮层不发请求）", async () => {
    render(<ReferencesEntry />);
    fireEvent.click(screen.getByRole("button", { name: /引用与依赖/ }));
    await waitFor(() => {
      expect(screen.getByText("提及文件")).toBeDefined();
    });
    expect(referencesClient.searchReferences).not.toHaveBeenCalled();
  });
});
