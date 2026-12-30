/** Chat Box 的四类模型目录接线（只读真实来源，不在前端编表）。
 *
 * 两个数据源，按类目各管各的（P-405）：
 * - `language` / `audio` → `createModelCatalogClient(...).catalog()` → `GET /api/models`
 *   （`src/server/routers/model_catalog.py::catalog_body`）的 `textModels` / `audioModels`；
 * - `image` / `video` → `createGenerationTaskClient(...).listWorkflows()` →
 *   `GET /api/canvas/workflows`（本地盘上真有的工作流），再按画布卡片的
 *   `CARD_T2I_WORKFLOWS` ＋ `CARD_I2I_WORKFLOWS` 的并集过滤、按表序排序。
 *
 * Why 图片/视频不再读 `/api/models`：那里是静态云端目录，当前版本
 * 没有云端生成执行链——列出来的条目点选后跑不通。本地真实生成面只有工作流清单；
 * 「画布卡片列得出」是既有判据（`canvas/standaloneWorkflows.ts` 的读盘核验），
 * 聊天窗从同两张表派生，不另抄白名单。
 *
 * 每类独立：各自的选中值、各自的存储键、空表/失败各自如实（不画空壳）。
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { resolveGatewayBaseUrl } from "../canvas/constants";
import {
  createGenerationTaskClient,
  type GenerationTaskClient,
  type WorkflowOption,
} from "../canvas/generationTaskApi";
import {
  CARD_I2I_WORKFLOWS,
  CARD_T2I_WORKFLOWS,
} from "../canvas/standaloneWorkflows";
import {
  createModelCatalogClient,
  type ModelCatalogClient,
} from "../modelCatalog/modelCatalogApi";
import {
  CHAT_MODEL_CATEGORIES,
  readStoredChatModelId,
  resolveChatModelId,
  resolveExplicitChatModelId,
  storeChatModelId,
  toChatModelOption,
  type ChatModelCategory,
  type ChatModelOption,
} from "./chatModelPreference";

/** 只取列清单这一格：测试给替身；生产缺省＝`createGenerationTaskClient`（同一网关基址）。 */
export type ChatWorkflowListClient = Pick<GenerationTaskClient, "listWorkflows">;

export interface ChatModelGroup {
  readonly options: readonly ChatModelOption[];
  /** 当前选中；空表时为 `null`。 */
  readonly currentId: string | null;
  readonly select: (modelId: string) => void;
}

export interface ChatModelsState {
  readonly groups: Readonly<Record<ChatModelCategory, ChatModelGroup>>;
  readonly loading: boolean;
  /** 语言/音频目录（`GET /api/models`）的读取失败；旧的单字段，保留给工具条兜底。 */
  readonly error: string | null;
  /** 按类目的读取失败：图片/视频＝本地工作流清单；语言/音频＝目录（各自不牵连）。 */
  readonly categoryErrors: Readonly<Record<ChatModelCategory, string | null>>;
  /** 两条清单一并重拉（图片/视频失败态里的「重试」出口）。 */
  readonly retry: () => void;
}

/** 媒体两组的 provider 一律显示「本地」——它们是盘上的工作流，不是云端服务商。 */
const MEDIA_MODEL_PROVIDER_LABEL = "本地";

/** 图片/视频两组可列的工作流 id：卡片两张表（t2i → i2i）的并集，**顺序即表序**。
 *  Why 派生而不是抄一份：卡片上列得出的就是真能跑的；两处各写一份迟早会漂开
 *  （`standaloneWorkflows.ts` 头注的「为什么表单开一个模块」同一条理由）。 */
const CHAT_MEDIA_WORKFLOW_IDS: Readonly<
  Record<"image" | "video", readonly string[]>
> = {
  image: [...new Set([...CARD_T2I_WORKFLOWS.image, ...CARD_I2I_WORKFLOWS.image])],
  video: [...new Set([...CARD_T2I_WORKFLOWS.video, ...CARD_I2I_WORKFLOWS.video])],
};

interface CatalogEntry {
  readonly id?: unknown;
  readonly name?: unknown;
  readonly display_name?: unknown;
}

/** 目录条目 → 界面选项（缺 id 的条目丢弃；不编造）。 */
function readCatalogOptions(
  entries: readonly CatalogEntry[] | undefined,
): ChatModelOption[] {
  return (entries ?? [])
    .map((entry) => toChatModelOption(entry))
    .filter((option): option is ChatModelOption => option !== null);
}

/** 本地工作流行 → 聊天选项：**按白名单表序**列出，只收自己声明成同类媒体的行。
 *  Why 不按清单返回顺序：清单顺序由后端扫描目录决定，换台机器就可能变；缺省项
 *  必须是稳定的白名单首项。 */
function readMediaOptions(
  category: "image" | "video",
  workflows: readonly WorkflowOption[],
): ChatModelOption[] {
  const rowsById = new Map(workflows.map((row) => [row.workflowId, row]));
  return CHAT_MEDIA_WORKFLOW_IDS[category]
    .map((workflowId) => rowsById.get(workflowId))
    // 媒种闸：行自己的 `mediaType` 必须与类目一致（表挂错也不列）。
    .filter(
      (row): row is WorkflowOption =>
        row !== undefined && row.mediaType === category,
    )
    .map((row) => ({
      id: row.workflowId,
      label: row.displayName,
      provider: MEDIA_MODEL_PROVIDER_LABEL,
    }));
}

function describeFailure(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

/** 四类目录只在挂载时拉一次（两条清单并行）；`retry` 重拉两条。 */
export function useChatModels(
  client?: ModelCatalogClient,
  workflowClient?: ChatWorkflowListClient,
): ChatModelsState {
  const [lazyClient] = useState<ModelCatalogClient>(() =>
    client ?? createModelCatalogClient({ baseUrl: resolveGatewayBaseUrl() }),
  );
  const activeClient = client ?? lazyClient;
  /** ★ 与上面同形：工作流清单客户端只建一次（每次渲染新建会让 effect 依赖反复重拉）。 */
  const [lazyWorkflowClient] = useState<ChatWorkflowListClient>(
    () =>
      workflowClient ??
      createGenerationTaskClient({ baseUrl: resolveGatewayBaseUrl() }),
  );
  const activeWorkflowClient = workflowClient ?? lazyWorkflowClient;

  const [options, setOptions] = useState<
    Readonly<Record<ChatModelCategory, readonly ChatModelOption[]>>
  >({ language: [], image: [], video: [], audio: [] });
  const [selected, setSelected] = useState<
    Readonly<Record<ChatModelCategory, string | null>>
  >({ language: null, image: null, video: null, audio: null });
  const [loading, setLoading] = useState(true);
  /** 语言/音频（目录）与图片/视频（工作流清单）的失败分开存：一边坏不拖另一边。 */
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [mediaError, setMediaError] = useState<string | null>(null);
  /** 重拉令牌：`retry()` 自增，effect 依赖它重新拉两条清单。 */
  const [reloadKey, setReloadKey] = useState(0);
  /** 用户已手动选过的类目：目录晚到/重拉时不许把选择顶回缺省。 */
  const userPickedRef = useRef<Partial<Record<ChatModelCategory, string>>>({});

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    // Why allSettled 而不是 all：两条来源互不依赖，一条失败不能让另一条的结果一起丢
    // （早期的 `.catch` 会把四组一起清空，图片/视频失败会连带语言/音频报错）。
    Promise.allSettled([
      activeClient.catalog(),
      activeWorkflowClient.listWorkflows(),
    ]).then(([catalogResult, workflowResult]) => {
      if (cancelled) return;

      const catalogBody =
        catalogResult.status === "fulfilled" ? catalogResult.value : null;
      const workflowRows =
        workflowResult.status === "fulfilled" ? workflowResult.value : null;

      const nextOptions: Readonly<
        Record<ChatModelCategory, readonly ChatModelOption[]>
      > = {
        language:
          catalogBody === null ? [] : readCatalogOptions(catalogBody.textModels),
        image:
          workflowRows === null ? [] : readMediaOptions("image", workflowRows),
        video:
          workflowRows === null ? [] : readMediaOptions("video", workflowRows),
        audio:
          catalogBody === null ? [] : readCatalogOptions(catalogBody.audioModels),
      };
      setOptions(nextOptions);

      const nextSelected = { ...selected };
      for (const category of CHAT_MODEL_CATEGORIES) {
        const picked = userPickedRef.current[category] ?? null;
        const list = nextOptions[category];
        const storedId = readStoredChatModelId(category);
        // 图片/视频存的是 workflowId；已存的云 id（如 `banana-2`）不在新列表时，
        // `resolveChatModelId` 回落到首项（＝白名单顺序首项），不留死选项。
        nextSelected[category] =
          picked !== null && list.some((option) => option.id === picked)
            ? picked
            : category === "language"
              ? resolveExplicitChatModelId(storedId, list)
              : resolveChatModelId(storedId, list, null);
      }
      setSelected(nextSelected);

      const nextCatalogError =
        catalogResult.status === "rejected"
          ? describeFailure(catalogResult.reason)
          : null;
      const nextMediaError =
        workflowResult.status === "rejected"
          ? describeFailure(workflowResult.reason)
          : null;
      if (catalogResult.status === "rejected") {
        console.warn("[chat-model] 模型目录拉取失败", catalogResult.reason);
      }
      if (workflowResult.status === "rejected") {
        console.warn("[chat-model] 本地工作流清单拉取失败", workflowResult.reason);
      }
      setCatalogError(nextCatalogError);
      setMediaError(nextMediaError);
      setLoading(false);
    });
    return () => {
      cancelled = true;
    };
    // `selected` 故意不进依赖：它只用来兜"目录重拉时保留现状"，进依赖会自激。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeClient, activeWorkflowClient, reloadKey]);

  const makeSelect = useCallback(
    (category: ChatModelCategory) => (modelId: string): void => {
      userPickedRef.current[category] = modelId;
      setSelected((previous) => ({ ...previous, [category]: modelId }));
      storeChatModelId(category, modelId);
    },
    [],
  );

  const retry = useCallback((): void => {
    setReloadKey((key) => key + 1);
  }, []);

  const groups = {
    language: {
      options: options.language,
      currentId: selected.language,
      select: makeSelect("language"),
    },
    image: {
      options: options.image,
      currentId: selected.image,
      select: makeSelect("image"),
    },
    video: {
      options: options.video,
      currentId: selected.video,
      select: makeSelect("video"),
    },
    audio: {
      options: options.audio,
      currentId: selected.audio,
      select: makeSelect("audio"),
    },
  } as const;

  const categoryErrors = {
    language: catalogError,
    image: mediaError,
    video: mediaError,
    audio: catalogError,
  } as const;

  return {
    groups,
    loading,
    error: catalogError,
    categoryErrors,
    retry,
  };
}
