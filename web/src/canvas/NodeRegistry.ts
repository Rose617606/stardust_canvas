/**
 * 节点组件注册表。
 *
 * 画布靠一张「节点类型 → 组件」的表驱动 React Flow 的 `nodeTypes`；默认节点与将来
 * 的插件都往这里登记。类型定义（mode 支持声明）与组件同键保存在同一条记录里，
 * 查询、枚举、注销都从这一张表派生，避免两份键集各自维护而走散。
 *
 * 每次登记/注销后版本号 +1，供消费端做变更检测。
 */

import type { ComponentType } from "react";
import type { Edge, EdgeProps, NodeProps } from "@xyflow/react";
import type { CanvasMode } from "../types/canvas";
import type { CanvasFlowNode } from "./flowTypes";

// 边组件的元素类型按 React Flow 的 `edgeTypes` 对齐：EdgeProps<Edge<EdgeData,
// string>>（`type` 必填，不是 string | undefined）。注册表只做透传。
type DefaultEdgeProps = EdgeProps<Edge<Record<string, unknown>, string>>;

export interface NodeComponentDefinition {
  type: string;
  /** 声明支持哪些 mode；不声明 = 全 mode，显式空数组 = 不匹配任何 mode。 */
  supportedModes?: CanvasMode[];
}

/** 一条注册记录：定义与组件同键同生命周期。 */
interface NodeRegistration {
  definition: NodeComponentDefinition;
  component: ComponentType<NodeProps<CanvasFlowNode>>;
}

/** 未声明 supportedModes 视为全 mode 可用。 */
function supportsMode(definition: NodeComponentDefinition, mode: CanvasMode): boolean {
  const modes = definition.supportedModes;
  if (!modes) return true;
  return modes.includes(mode);
}

export class NodeRegistry {
  private nodeTable = new Map<string, NodeRegistration>();
  private edgeTable = new Map<string, ComponentType<DefaultEdgeProps>>();
  private revision = 0;

  register(
    definition: NodeComponentDefinition,
    component: ComponentType<NodeProps<CanvasFlowNode>>,
  ): void {
    this.nodeTable.set(definition.type, { definition, component });
    this.revision += 1;
  }

  registerEdge(type: string, component: ComponentType<DefaultEdgeProps>): void {
    this.edgeTable.set(type, component);
    this.revision += 1;
  }

  unregister(type: string): void {
    this.nodeTable.delete(type);
    this.revision += 1;
  }

  unregisterEdge(type: string): void {
    this.edgeTable.delete(type);
    this.revision += 1;
  }

  getDefinition(type: string): NodeComponentDefinition | undefined {
    return this.nodeTable.get(type)?.definition;
  }

  getNodeComponent(type: string): ComponentType<NodeProps<CanvasFlowNode>> | undefined {
    return this.nodeTable.get(type)?.component;
  }

  getEdgeComponent(type: string): ComponentType<EdgeProps> | undefined {
    return this.edgeTable.get(type);
  }

  /** 单调递增的变更号：每次登记/注销 +1。 */
  getVersion(): number {
    return this.revision;
  }

  listTypes(mode?: CanvasMode): NodeComponentDefinition[] {
    const registered = Array.from(this.nodeTable.values(), (entry) => entry.definition);
    if (!mode) return registered;
    return registered.filter((definition) => supportsMode(definition, mode));
  }

  /** 全部已注册节点组件，直接作为 React Flow 的 `nodeTypes`。 */
  getNodeComponentMap(): Record<string, ComponentType<NodeProps<CanvasFlowNode>>> {
    return Object.fromEntries(
      Array.from(this.nodeTable, ([type, entry]) => [type, entry.component] as const),
    );
  }

  /** 全部已注册边组件，直接作为 React Flow 的 `edgeTypes`。 */
  getEdgeComponentMap(): Record<string, ComponentType<DefaultEdgeProps>> {
    return Object.fromEntries(this.edgeTable);
  }
}
