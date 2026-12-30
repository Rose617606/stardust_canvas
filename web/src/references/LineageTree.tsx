/** 依赖树：分段展示一条资产的上游来源、下游衍生与直接输入。
 *
 * 三段数据来自三条互不依赖的请求，每段各自持有 loading/error —— 某一段失败只影响
 * 那一段，另外两段照常呈现。组件本身不取数：`DependenciesClient` 由调用方注入，
 * 这里只负责编排查询与行渲染。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { ChevronDown, ChevronRight, Package, Sprout, TriangleAlert } from "lucide-react";

import { cn } from "../lib/utils";
import type {
  DependencyDownstreamNode,
  DependencyInputNode,
  DependencyUpstreamNode,
  DependenciesClient,
} from "./dependenciesApi";
import {
  DEFAULT_LINEAGE_DEPTH,
  LINEAGE_BROKEN_ATTACHMENT,
  LINEAGE_BROKEN_PARENT,
  LINEAGE_DOWNSTREAM_TITLE,
  LINEAGE_INPUTS_TITLE,
  LINEAGE_NO_INPUTS,
  LINEAGE_STANDALONE_DOWNSTREAM,
  LINEAGE_STANDALONE_UPSTREAM,
  LINEAGE_UPSTREAM_TITLE,
  assetRoleLabel,
  lineageAttachmentEntityLabel,
  lineageBrokenParentWithPath,
  lineageDepthLabel,
  lineageDepthTruncated,
  lineageLoadError,
  lineageNoSelection,
} from "./referencesConstants";

export interface LineageTreeProps {
  /** 要查血缘的资产 id；空串表示未选中，此时一节都不渲染、一次请求都不发。 */
  assetId: string;
  /** 依赖客户端（由调用方注入；生产入口按网关基址自建）。 */
  client: DependenciesClient;
  /** 查询深度，默认值见 `DEFAULT_LINEAGE_DEPTH`；后端会把值夹到 [1, 50]。 */
  depth?: number;
  /** 点击行内资产时回调其 id（未提供则行不可点）。 */
  onSelectAsset?: (assetId: string) => void;
  className?: string;
}

/** 一次查询的三态。 */
interface QueryState<T> {
  data?: T;
  loading: boolean;
  error?: string;
}

/** 把任意抛出物收敛成可上屏的一句话。 */
function failureMessage(cause: unknown): string {
  if (cause instanceof Error) return cause.message;
  return String(cause);
}

/**
 * 三态查询的最小实现。
 *
 * Why 用 `key` 而不是把 `run` 放进依赖：`run` 是每次渲染新建的闭包，直接进依赖会
 * 无限重查。这里走 latest-ref：`run` 只经 ref 读取，重查由 `key`（资产 id ＋ 深度
 * ＋ 段名）触发。
 */
function useLineageQuery<T>(
  enabled: boolean,
  key: string,
  run: () => Promise<T>,
): QueryState<T> {
  const runRef = useRef(run);
  runRef.current = run;
  const [state, setState] = useState<QueryState<T>>({ loading: enabled });

  useEffect(() => {
    if (enabled === false) {
      setState({ loading: false });
      return;
    }
    // `alive` 拦住切换资产/深度之后才返回的旧请求，避免它覆盖新一轮的结果。
    let alive = true;
    setState((previous) => ({ ...previous, loading: true, error: undefined }));
    runRef.current().then(
      (data) => {
        if (alive) setState({ data, loading: false });
      },
      (cause) => {
        // 错误进 state 并上屏，不静默吞掉。
        if (alive) setState({ loading: false, error: failureMessage(cause) });
      },
    );
    return () => {
      alive = false;
    };
  }, [enabled, key]);

  return state;
}

/** 可折叠小标题的共用开关。 */
function useCollapseToggle(): { collapsed: boolean; toggle: () => void } {
  const [collapsed, setCollapsed] = useState(false);
  return {
    collapsed,
    toggle: () => setCollapsed((value) => !value),
  };
}

// ── 小件 ────────────────────────────────────────────────────────────────

/** 角色胶囊：显示 `role` 对应的中文名。 */
function RoleChip({ role }: { role: string }) {
  return (
    <span className="shrink-0 rounded bg-muted px-1 text-[10px] text-muted-foreground">
      {assetRoleLabel(role)}
    </span>
  );
}

/** 实体类型胶囊：直接显示类型名。 */
function EntityTypeChip({ type }: { type: string }) {
  return (
    <span className="shrink-0 rounded bg-muted px-1 text-[10px] text-muted-foreground">
      {type}
    </span>
  );
}

/** 独立态提示：上游无来源 / 下游无衍生。 */
function StandaloneHint({ variant }: { variant: "upstream" | "downstream" }) {
  const text =
    variant === "upstream" ? LINEAGE_STANDALONE_UPSTREAM : LINEAGE_STANDALONE_DOWNSTREAM;
  return (
    <div className="flex items-start gap-1.5 py-1 text-xs text-muted-foreground italic">
      <Sprout size={11} className="mt-0.5 shrink-0" aria-hidden="true" />
      <span className="leading-snug">{text}</span>
    </div>
  );
}

/** 断链行：一句说明 ＋ 可选的角色胶囊。 */
function BrokenRow({ text, role }: { text: string; role?: string }) {
  return (
    <div className="flex items-center gap-1.5 py-0.5 text-xs text-muted-foreground italic">
      <TriangleAlert size={11} className="shrink-0" aria-hidden="true" />
      <span className="truncate">{text}</span>
      {role ? <RoleChip role={role} /> : null}
    </div>
  );
}

interface AttachmentRowProps {
  node: Pick<
    DependencyUpstreamNode,
    | "parent_attachment_entity_id"
    | "parent_attachment_entity_name"
    | "parent_attachment_entity_type"
    | "parent_attachment_filename"
  >;
  role: string;
}

/** 附件行：实体在册时显示「实体名 / 文件名」，不在册时退化为断链句。 */
function AttachmentRow(props: AttachmentRowProps) {
  const { node, role } = props;
  const {
    parent_attachment_entity_id,
    parent_attachment_entity_name,
    parent_attachment_entity_type,
    parent_attachment_filename,
  } = node;

  if (!parent_attachment_entity_name || !parent_attachment_filename) {
    return <BrokenRow text={LINEAGE_BROKEN_ATTACHMENT} role={role} />;
  }

  return (
    <div
      className="flex w-full items-center gap-1.5 px-1 py-0.5 text-xs text-foreground"
      title={parent_attachment_entity_id ?? undefined}
      data-action-ui-id="lineage.attachment-row-live"
    >
      <Package size={11} className="shrink-0 text-muted-foreground" aria-hidden="true" />
      <span className="flex-1 truncate">
        {lineageAttachmentEntityLabel(
          parent_attachment_entity_name,
          parent_attachment_filename,
        )}
      </span>
      {parent_attachment_entity_type ? (
        <EntityTypeChip type={parent_attachment_entity_type} />
      ) : null}
      <RoleChip role={role} />
    </div>
  );
}

function isMissingStatus(status: string | null): boolean {
  return status === "missing";
}

/** 资产行：缺件的行半透明；深度大于一层时在名字后标 `+N`。 */
function AssetRow({
  assetId,
  name,
  path,
  status,
  role,
  depthHint,
  onSelectAsset,
}: {
  assetId: string | null;
  name: string | null;
  path: string | null;
  status: string | null;
  role: string;
  depthHint?: number;
  onSelectAsset?: (assetId: string) => void;
}) {
  const isMissing = isMissingStatus(status);
  const display = name ?? path ?? assetId ?? "";
  const clickable = Boolean(onSelectAsset && assetId);
  const openAsset = () => {
    if (assetId) onSelectAsset?.(assetId);
  };

  return (
    <button
      type="button"
      onClick={openAsset}
      disabled={!clickable}
      className={cn(
        "flex w-full items-center gap-1.5 rounded-sm px-1 py-0.5 text-left text-xs transition-colors",
        clickable
          ? "cursor-pointer text-foreground hover:bg-muted"
          : "cursor-default text-muted-foreground",
        isMissing && "opacity-50",
      )}
      title={path ?? undefined}
    >
      <span className="flex-1 truncate">{display}</span>
      {depthHint !== undefined && depthHint > 1 ? (
        <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
          +{depthHint - 1}
        </span>
      ) : null}
      <RoleChip role={role} />
    </button>
  );
}

/** 一节的标题栏状态：标题＋该节自己的加载/错误态。 */
interface SectionHead {
  readonly title: string;
  readonly loading: boolean;
  readonly error?: string;
}

interface SectionProps {
  readonly head: SectionHead;
  readonly body: ReactNode;
}

/** 可折叠的一节：标题栏状态与主体分开传入，内容按需挂载。 */
function Section({ head, body }: SectionProps) {
  const { collapsed, toggle } = useCollapseToggle();
  const Arrow = collapsed ? ChevronRight : ChevronDown;
  return (
    <section className="flex flex-col gap-1">
      {/* 裸 <button> 会带浏览器默认底色、边框与光标，这里一次性压掉三样，
          让折叠标题与面板内其它标题外观一致。 */}
      <button
        type="button"
        onClick={toggle}
        className="flex cursor-pointer items-center gap-1 border-0 bg-transparent font-sans text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
      >
        <Arrow size={12} strokeWidth={1.5} className="shrink-0" aria-hidden="true" />
        <span>{head.title}</span>
        {head.loading ? (
          <span className="ml-1 text-[10px] text-muted-foreground">…</span>
        ) : null}
      </button>
      {!collapsed && (
        <div className="pl-3.5">
          {head.error ? (
            <div className="py-1 text-xs text-destructive">{lineageLoadError(head.error)}</div>
          ) : (
            body
          )}
        </div>
      )}
    </section>
  );
}

/** 深度触顶提示：有节点落在 `maxDepth` 或更深时显示。 */
function CapNotice({ maxDepth }: { maxDepth: number }) {
  return (
    <div className="pl-1 text-xs text-muted-foreground italic">
      {lineageDepthTruncated(maxDepth)}
    </div>
  );
}

/** 按深度把上游节点归桶，桶按深度升序返回。 */
function groupByAscendingDepth(
  nodes: DependencyUpstreamNode[],
): Array<[number, DependencyUpstreamNode[]]> {
  const buckets = new Map<number, DependencyUpstreamNode[]>();
  for (const node of nodes) {
    const levelNodes = buckets.get(node.depth);
    if (levelNodes) {
      levelNodes.push(node);
    } else {
      buckets.set(node.depth, [node]);
    }
  }
  return [...buckets.entries()].sort(([leftDepth], [rightDepth]) => leftDepth - rightDepth);
}

// ── 三段 ────────────────────────────────────────────────────────────────

/** 上游：按深度分层，每层一个可折叠标题。 */
function UpstreamView({
  nodes,
  maxDepth,
  onSelectAsset,
}: {
  nodes: DependencyUpstreamNode[];
  maxDepth: number;
  onSelectAsset?: (assetId: string) => void;
}) {
  const groupedByDepth = useMemo(() => groupByAscendingDepth(nodes), [nodes]);

  if (nodes.length === 0) return <StandaloneHint variant="upstream" />;
  const reachedCap = nodes.some((node) => node.depth >= maxDepth);
  return (
    <div className="flex flex-col gap-1">
      {groupedByDepth.map(([nodeDepth, levelNodes]) => (
        <UpstreamLevel
          key={nodeDepth}
          depth={nodeDepth}
          nodes={levelNodes}
          onSelectAsset={onSelectAsset}
        />
      ))}
      {reachedCap ? <CapNotice maxDepth={maxDepth} /> : null}
    </div>
  );
}

function UpstreamLevel({
  depth,
  nodes,
  onSelectAsset,
}: {
  depth: number;
  nodes: DependencyUpstreamNode[];
  onSelectAsset?: (assetId: string) => void;
}) {
  const { collapsed, toggle } = useCollapseToggle();
  const Arrow = collapsed ? ChevronRight : ChevronDown;
  return (
    <div className="flex flex-col">
      {/* 与 Section 标题同一套 reset：底/边/光标三项默认样式一起压掉。 */}
      <button
        type="button"
        onClick={toggle}
        className="flex cursor-pointer items-center gap-1 border-0 bg-transparent font-sans text-xs text-muted-foreground transition-colors hover:text-foreground"
      >
        <Arrow size={11} className="shrink-0" aria-hidden="true" />
        <span>{lineageDepthLabel(depth, nodes.length)}</span>
      </button>
      {!collapsed && (
        <ul className="flex flex-col pl-3.5">
          {nodes.map((node) => (
            <li key={node.id}>
              <UpstreamRow node={node} onSelectAsset={onSelectAsset} />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

interface UpstreamRowProps {
  node: DependencyUpstreamNode;
  onSelectAsset?: (assetId: string) => void;
}

/** 上游一行的三种形态：资产 / 附件 / 断链。 */
function UpstreamRow(props: UpstreamRowProps) {
  const { node, onSelectAsset } = props;
  if (node.parent_id !== null) {
    return (
      <AssetRow
        assetId={node.parent_id}
        path={node.parent_path}
        name={node.parent_name}
        status={node.parent_status}
        role={node.role}
        onSelectAsset={onSelectAsset}
      />
    );
  }
  if (node.parent_attachment_id) {
    return <AttachmentRow node={node} role={node.role} />;
  }
  // 父资产与父附件都缺失：来源已被删除。能读到旧路径时把它带进提示句。
  const fallbackPath =
    typeof node.metadata?.parent_path === "string" ? node.metadata.parent_path : null;
  return (
    <BrokenRow
      text={fallbackPath ? lineageBrokenParentWithPath(fallbackPath) : LINEAGE_BROKEN_PARENT}
      role={node.role}
    />
  );
}

interface DescendantsViewProps {
  nodes: DependencyDownstreamNode[];
  maxDepth: number;
  onSelectAsset?: (assetId: string) => void;
}

/** 下游：不分层，平铺展示，用 `+N` 标出相隔层数。 */
function DescendantsView(props: DescendantsViewProps) {
  const { nodes, maxDepth, onSelectAsset } = props;
  if (nodes.length < 1) return <StandaloneHint variant="downstream" />;
  const reachedCap = nodes.some((node) => node.depth >= maxDepth);
  return (
    <div className="flex flex-col gap-0.5">
      <ul className="flex flex-col">
        {nodes.map((node) => (
          <li key={node.id}>
            <AssetRow
              assetId={node.child_id}
              path={node.child_path}
              name={node.child_name}
              status={node.child_status}
              role={node.role}
              depthHint={node.depth}
              onSelectAsset={onSelectAsset}
            />
          </li>
        ))}
      </ul>
      {reachedCap ? <CapNotice maxDepth={maxDepth} /> : null}
    </div>
  );
}

interface InputsViewProps {
  nodes: DependencyInputNode[];
  onSelectAsset?: (assetId: string) => void;
}

/** 直接输入：单跳，列出各角色来源。 */
function InputsView(props: InputsViewProps) {
  const { nodes, onSelectAsset } = props;
  if (nodes.length < 1) {
    return (
      <div className="flex items-center gap-1.5 py-1 text-xs text-muted-foreground italic">
        <Sprout size={11} className="shrink-0" aria-hidden="true" />
        <span>{LINEAGE_NO_INPUTS}</span>
      </div>
    );
  }
  return (
    <ul className="flex flex-col">
      {nodes.map((node) => (
        <li key={node.id}>
          <InputRow node={node} onSelectAsset={onSelectAsset} />
        </li>
      ))}
    </ul>
  );
}

interface InputRowProps {
  node: DependencyInputNode;
  onSelectAsset?: (assetId: string) => void;
}

function InputRow(props: InputRowProps) {
  const { node, onSelectAsset } = props;
  if (node.parent_id !== null) {
    return (
      <AssetRow
        assetId={node.parent_id}
        path={node.parent_path}
        name={node.parent_name}
        status={node.parent_status}
        role={node.role}
        onSelectAsset={onSelectAsset}
      />
    );
  }
  if (node.parent_attachment_id) {
    return <AttachmentRow node={node} role={node.role} />;
  }
  return <BrokenRow text={LINEAGE_BROKEN_PARENT} role={node.role} />;
}

// ── 主件 ────────────────────────────────────────────────────────────────

/** 一节标题栏的公开状态（loading/error 来自该节自己的查询）。 */
export interface LineageSectionStatus {
  readonly loading: boolean;
  readonly error?: string;
}

export interface LineageSectionStates {
  readonly upstream: LineageSectionStatus;
  readonly downstream: LineageSectionStatus;
  readonly inputs: LineageSectionStatus;
}

/** 三段的次序与标题（布局契约）；只从状态映射标题栏，不碰查询。 */
export interface LineageSectionHead extends LineageSectionStatus {
  readonly key: "upstream" | "downstream" | "inputs";
  readonly title: string;
}

export function lineageSectionHeads(
  states: LineageSectionStates,
): readonly LineageSectionHead[] {
  return [
    {
      key: "upstream",
      title: LINEAGE_UPSTREAM_TITLE,
      loading: states.upstream.loading,
      error: states.upstream.error,
    },
    {
      key: "downstream",
      title: LINEAGE_DOWNSTREAM_TITLE,
      loading: states.downstream.loading,
      error: states.downstream.error,
    },
    {
      key: "inputs",
      title: LINEAGE_INPUTS_TITLE,
      loading: states.inputs.loading,
      error: states.inputs.error,
    },
  ];
}

export function LineageTree({
  assetId,
  client,
  depth = DEFAULT_LINEAGE_DEPTH,
  onSelectAsset,
  className,
}: LineageTreeProps) {
  const enabled = assetId !== "";
  const upstream = useLineageQuery(enabled, `${assetId}|${depth}|upstream`, () =>
    client.getUpstream(assetId, depth),
  );
  const downstream = useLineageQuery(enabled, `${assetId}|${depth}|downstream`, () =>
    client.getDownstream(assetId, depth),
  );
  const inputs = useLineageQuery(enabled, `${assetId}|inputs`, () =>
    client.getInputs(assetId),
  );

  if (!enabled) {
    return (
      <div
        className={cn(
          "flex items-center justify-center py-6 text-xs text-muted-foreground",
          className,
        )}
      >
        {lineageNoSelection()}
      </div>
    );
  }

  const upstreamNodes =
    (upstream.data?.nodes as DependencyUpstreamNode[] | undefined) ?? [];
  const downstreamNodes =
    (downstream.data?.nodes as DependencyDownstreamNode[] | undefined) ?? [];
  const [upstreamHead, downstreamHead, inputsHead] = lineageSectionHeads({
    upstream,
    downstream,
    inputs,
  });

  // 视图描述表：每项＝标题栏状态＋主体；次序与三段请求的语义次序一致。
  const sections: ReadonlyArray<{
    readonly head: LineageSectionHead;
    readonly body: ReactNode;
  }> = [
    {
      head: upstreamHead,
      body: (
        <UpstreamView
          nodes={upstreamNodes}
          maxDepth={depth}
          onSelectAsset={onSelectAsset}
        />
      ),
    },
    {
      head: downstreamHead,
      body: (
        <DescendantsView
          nodes={downstreamNodes}
          maxDepth={depth}
          onSelectAsset={onSelectAsset}
        />
      ),
    },
    {
      head: inputsHead,
      body: (
        <InputsView nodes={inputs.data?.inputs ?? []} onSelectAsset={onSelectAsset} />
      ),
    },
  ];

  return (
    <div className={cn("flex flex-col gap-4 text-xs", className)}>
      {sections.map((section) => (
        <Section key={section.head.key} head={section.head} body={section.body} />
      ))}
    </div>
  );
}
