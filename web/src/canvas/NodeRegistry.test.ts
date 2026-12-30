import { describe, expect, it } from "vitest";
import { NodeRegistry } from "./NodeRegistry";
import type { NodeComponentDefinition } from "./NodeRegistry";

function textDefinition(): NodeComponentDefinition {
  return { type: "text", supportedModes: ["freeform", "workflow"] };
}

describe("NodeRegistry（类语义逐条钉住）", () => {
  it("register 后 types / nodeComponents / version 同时可见", () => {
    const registry = new NodeRegistry();
    const component = () => null;
    const definition = textDefinition();

    registry.register(definition, component);

    expect(registry.getDefinition("text")).toBe(definition);
    expect(registry.getNodeComponent("text")).toBe(component);
    expect(registry.getNodeComponentMap()).toEqual({ text: component });
    expect(registry.getVersion()).toBe(1);
  });

  it("同名重复 register 覆盖旧组件，version 继续递增", () => {
    const registry = new NodeRegistry();
    const first = () => null;
    const second = () => null;

    registry.register(textDefinition(), first);
    registry.register({ type: "text" }, second);

    expect(registry.getNodeComponent("text")).toBe(second);
    expect(registry.getVersion()).toBe(2);
  });

  it("unregister 同时删掉 types 与 nodeComponents（缺一个都会让这张表失效）", () => {
    const registry = new NodeRegistry();
    registry.register(textDefinition(), () => null);

    registry.unregister("text");

    expect(registry.getDefinition("text")).toBeUndefined();
    expect(registry.getNodeComponent("text")).toBeUndefined();
    expect(registry.getNodeComponentMap()).toEqual({});
    expect(registry.getVersion()).toBe(2);
  });

  it("registerEdge / unregisterEdge 只动边表", () => {
    const registry = new NodeRegistry();
    const edgeComponent = () => null;

    registry.registerEdge("derivation", edgeComponent);
    expect(registry.getEdgeComponent("derivation")).toBe(edgeComponent);
    expect(registry.getEdgeComponentMap()).toEqual({ derivation: edgeComponent });

    registry.unregisterEdge("derivation");
    expect(registry.getEdgeComponent("derivation")).toBeUndefined();
    expect(registry.getEdgeComponentMap()).toEqual({});
  });

  it("listTypes 不带 mode 给全量，带 mode 只给支持该 mode 的类型", () => {
    const registry = new NodeRegistry();
    registry.register({ type: "text", supportedModes: ["freeform", "workflow"] }, () => null);
    registry.register({ type: "sticker", supportedModes: ["freeform"] }, () => null);
    registry.register({ type: "file" }, () => null); // 未声明 supportedModes = 全 mode

    const all = registry.listTypes().map((d) => d.type);
    expect(all).toEqual(["text", "sticker", "file"]);

    const freeformOnly = registry.listTypes("freeform").map((d) => d.type);
    expect(freeformOnly).toEqual(["text", "sticker", "file"]);

    const workflowOnly = registry.listTypes("workflow").map((d) => d.type);
    expect(workflowOnly).toEqual(["text", "file"]);
  });

  it("unregister 未注册的类型不抛错", () => {
    const registry = new NodeRegistry();
    expect(() => registry.unregister("nope")).not.toThrow();
  });
});
