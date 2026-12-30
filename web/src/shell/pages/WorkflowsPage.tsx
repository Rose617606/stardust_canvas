/** 工作流（原「流程库」，2026-10-30 改名）—— **卡片网格 ＋ 抽屉详情**（左）与 **使用工作流**（右）。
 *
 * ## 这一页要回答的三个问题（P-305 验收判据，逐条落到件里）
 *
 * | 问题 | 谁答 |
 * |---|---|
 * | 这是干什么的 | 页头一句 ＋ 卡片上的产出类型／要准备什么 ＋ 抽屉「这条工作流做什么」 |
 * | 需要什么 | 卡片上的模型就绪度 ＋ 抽屉「模型依赖／资源文件」 |
 * | 我能不能用 | 抽屉「兼容性」（环境自检真接口）＋ 右栏缺件提示（「去模型台」） |
 *
 * ## 版面为什么是 左网格 ／ 右使用栏
 *
 * 左＝**看与挑**（网格，宽）、右＝**用与跑**（窄栏，可滚）。1024×700 下右栏固定 288px、
 * 左栏 `minmax(240px,1fr)` 自动列数 ⇒ 不出现横向滚动（P-312 预检那条「右栏需横滚 186px」
 * 的根因是旧的定宽表格，这里换成网格后不再有固定宽内容）。
 *
 * ## 数据从哪来（三份，全走真接口）
 *
 * - 清单／打开／导入导出：`ComfyUiLibraryClient`（库管理面现有十条口）；
 * - **画像**（模型依赖／可调项／产出类型）：`useWorkflowProfiles` 读**每条工作流的本体**
 *   ——借「导出」那条已有的产品口（`GET …/{id}/export`），不新开接口；
 * - 模型安装状态：`ModelPackClient.getStatus()`（模型包自己那把尺子）；
 * - 兼容性：`EnvironmentClient.getReport()`（**只在抽屉打开时**查，最坏 12 秒不进首屏）。
 *
 * 四份都**注入式**：测试给假实现，生产按网关基址自建。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { failureReasonFromError } from "../../canvas/errorCopy";
import { resolveGatewayBaseUrl } from "../../canvas/constants";
import {
  createComfyUiLibraryClient,
  type ComfyUiLibraryClient,
} from "../../comfyui/comfyuiLibraryApi";
import { ComfyUiLibraryPanel } from "../../comfyui/ComfyUiLibraryPanel";
import { CANVAS_RELOAD_EVENT_NAME } from "../../comfyui/comfyuiLibraryConstants";
import { createComfyUiRunClient, type ComfyUiRunClient } from "../../comfyui/comfyuiRunApi";
import { ComfyUiRunConsolePanel } from "../../comfyui/ComfyUiRunConsolePanel";
import { useWorkflowProfiles } from "../../comfyui/useWorkflowProfiles";
import { createRuntimeClient, type RuntimeClient } from "../../runtime/runtimeApi";
import {
  createEnvironmentClient,
  type EnvironmentClient,
} from "../../environment/environmentApi";
import {
  createModelPackClient,
  type ModelPackClient,
} from "../../modelPacks/modelPackApi";
import type { ModelPackStatus } from "../../modelPacks/modelPackConstants";
import { ShellPageFrame } from "./ShellPageFrame";
import { WORKFLOWS_PAGE_LABEL } from "../shellConstants";

/** 本页要的四个客户端（一次建好，两个面板共用一份）。 */
export interface WorkflowsPageClients {
  readonly library: ComfyUiLibraryClient;
  readonly run: ComfyUiRunClient;
  readonly modelPacks: ModelPackClient;
  readonly environment: EnvironmentClient;
  /** 「在 ComfyUI 中编辑」被「未运行」挡住时，给启动入口（真实启动＋轮询到 running）。 */
  readonly runtime: RuntimeClient;
}

/** 启动 ComfyUI 的等待上限：后端冷启动预算 180 秒（`comfyui_backend` 的 `READY_TIMEOUT_SEC`）。 */
const RUNTIME_START_TIMEOUT_MS = 180_000;
/** 启动期间查状态的口径：2 秒一档（与后端就绪轮询同一节拍）。 */
const RUNTIME_START_POLL_INTERVAL_MS = 2_000;

/** 生产路径的四个客户端：基址同源。 */
function createWorkflowsPageClients(): WorkflowsPageClients {
  const baseUrl = resolveGatewayBaseUrl();
  return {
    library: createComfyUiLibraryClient({ baseUrl }),
    run: createComfyUiRunClient({ baseUrl }),
    modelPacks: createModelPackClient({ baseUrl }),
    environment: createEnvironmentClient({ baseUrl }),
    runtime: createRuntimeClient({ baseUrl }),
  };
}

export interface WorkflowsPageProps {
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  readonly clients?: WorkflowsPageClients;
}

export function WorkflowsPage({ clients: injected }: WorkflowsPageProps = {}) {
  const [clients] = useState<WorkflowsPageClients>(() => injected ?? createWorkflowsPageClients());
  const [selectedId, setSelectedId] = useState("");
  /** 卡片上高频参数的改动（键＝`<节点id>.<输入名>`）。右栏试跑用它做种子——
   *  这是"卡上直接可调"的真实消费者（提交时随 overrides 发出）。 */
  const [cardOverrides, setCardOverrides] = useState<
    Record<string, Record<string, string | boolean>>
  >({});
  /** 每条工作流货单声明的参数名（卡片据此只画 manifest 真有的高频参数）。
   *  `null`＝还没拿到/拿不到 ⇒ 卡片退回图里的真实参数（不因缺信息清空）。 */
  const [manifestParamKeys, setManifestParamKeys] = useState<
    Record<string, readonly string[]> | null
  >(null);
  useEffect(() => {
    const fetchKeys = clients.library.listManifestParamKeys;
    if (fetchKeys === undefined) return;
    let cancelled = false;
    void (async () => {
      try {
        const result = await fetchKeys.call(clients.library);
        if (cancelled) return;
        setManifestParamKeys(
          Object.fromEntries(result.workflows.map((row) => [row.id, row.params])),
        );
      } catch {
        // 拿不到货单参数名 ⇒ 卡片退回图里的真实参数；不把整页打崩，也不冒充"没有参数"。
        if (!cancelled) setManifestParamKeys(null);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [clients.library]);
  const handleCardOverrideChange = useCallback(
    (workflowId: string, key: string, value: string | boolean) => {
      setCardOverrides((current) => ({
        ...current,
        [workflowId]: { ...(current[workflowId] ?? {}), [key]: value },
      }));
    },
    [],
  );

  // 画像要「清单里有哪些 id」。左栏拉完清单会回传一份（`onListed`）——**不再重复发
  // 一次 GET**：同一条请求发两遍在真机上肉眼可见（加载态各闪一次），也没必要。
  const [workflowIds, setWorkflowIds] = useState<readonly string[]>([]);

  const profiles = useWorkflowProfiles(clients.library, workflowIds);

  // 模型包状态：页面级一次（卡片、抽屉、右栏三处共用同一份快照）。
  const [modelStatus, setModelStatus] = useState<ModelPackStatus | null>(null);
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const status = await clients.modelPacks.getStatus();
        if (!cancelled) setModelStatus(status);
      } catch {
        // 读不到＝「状态未知」，卡片照实这么说（不冒充缺件）。
        if (!cancelled) setModelStatus(null);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [clients.modelPacks]);

  /** 右栏的「放到画布」：与左栏「使用」同一条路（库客户端 open + 喊画布重载）。
   *  失败不吞：把人话回给面板上屏（面板自己那一格 role=alert）。 */
  const placeOnCanvas = useCallback(
    async (workflowId: string): Promise<string | null> => {
      try {
        const result = await clients.library.openWorkflow(workflowId);
        if (result.status !== "opened") {
          return result.error ?? `添加工作流失败：${result.status}`;
        }
        window.dispatchEvent(new CustomEvent(CANVAS_RELOAD_EVENT_NAME));
        setSelectedId(workflowId);
        return null;
      } catch (error) {
        return `添加工作流失败：${failureReasonFromError(error)}`;
      }
    },
    [clients.library],
  );

  const exportHref = useMemo(
    () => (workflowId: string) => clients.library.exportWorkflowUrl(workflowId),
    [clients.library],
  );

  /** ComfyUI 未运行时的「启动」：真实 start → 轮询 status 到 running。
   *  冷启动最长约 3 分钟（后端 READY_TIMEOUT_SEC=180），所以轮询上限 180 秒；
   *  进入 failed 立刻停（不把失败拖成超时）。 */
  const runtimeStartingRef = useRef(false);
  const startRuntime = useCallback(async (): Promise<{ ok: boolean; message?: string }> => {
    if (runtimeStartingRef.current) return { ok: false, message: "已经在启动了，稍等。" };
    runtimeStartingRef.current = true;
    try {
      try {
        await clients.runtime.start();
      } catch (error) {
        return { ok: false, message: failureReasonFromError(error) };
      }
      const deadline = Date.now() + RUNTIME_START_TIMEOUT_MS;
      while (Date.now() < deadline) {
        const status = await clients.runtime.getStatus();
        if (status.state === "running") return { ok: true };
        if (status.state === "failed") {
          return { ok: false, message: "运行环境进入失败态；前往环境自检看原因。" };
        }
        await new Promise((resolve) => window.setTimeout(resolve, RUNTIME_START_POLL_INTERVAL_MS));
      }
      return { ok: false, message: "启动超时（180 秒内没有就绪）；前往环境自检看卡在哪一步。" };
    } catch (error) {
      return { ok: false, message: failureReasonFromError(error) };
    } finally {
      runtimeStartingRef.current = false;
    }
  }, [clients.runtime]);

  return (
    <ShellPageFrame
      pageId="workflows"
      title={WORKFLOWS_PAGE_LABEL}
      description="工作流的模板库：看清可以调整哪些参数、需要准备什么，进 ComfyUI 改，或放到画布；也能导入导出。"
    >
      <div className="flex h-full min-h-0">
        <div
          className="flex min-h-0 min-w-0 flex-1 flex-col border-r border-border"
          data-action-ui-id="workflows-left"
        >
          <ComfyUiLibraryPanel
            client={clients.library}
            profiles={profiles}
            modelStatus={modelStatus}
            environment={clients.environment}
            onListed={(rows) => setWorkflowIds(rows.map((row) => row.id))}
            onStartRuntime={startRuntime}
            cardOverrides={cardOverrides}
            onCardOverrideChange={handleCardOverrideChange}
            manifestParamKeys={manifestParamKeys ?? undefined}
          />
        </div>
        <div
          className="flex w-[288px] min-h-0 shrink-0 flex-col"
          data-action-ui-id="workflows-right"
        >
          <ComfyUiRunConsolePanel
            client={clients.run}
            profiles={profiles}
            modelStatus={modelStatus}
            selectedId={selectedId}
            onSelect={setSelectedId}
            onUse={placeOnCanvas}
            exportHref={exportHref}
            seedOverrides={selectedId === "" ? undefined : cardOverrides[selectedId]}
          />
        </div>
      </div>
    </ShellPageFrame>
  );
}
