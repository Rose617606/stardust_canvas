/** 资产 —— 信息架构重排（用户带截图的要求）：
 *
 * 「资产页 的分类 还是有问题 ，其实资产主要两个管理角度 一个是创作角度的 角色 场景 道具
 * 风格自定义，一个是项目角度的 文件账本只功能 不是一个大类引用和依赖是线 看资产的关系的，
 * 所以 最上面的不要这么多按钮 也不要叫 按类型 按视角 这样的描述」
 *
 * 同日两次追加：
 * - 「文件账本 也不用单列 放到项目文件中就好」⇒ 项目文件＝一张列表（`ProjectFilesView`），
 *   项目资产降为同一张表上的「只看项目资产」筛选；
 * - 「资产页的排版再根据 shadcn 好好考虑下 我觉得你更应该考虑 ant design 把页面线排好」
 *   ⇒ 版式骨架照 Ant（Header/Content 分层、8pt 节奏、strip 高度），组件仍走本仓 shadcn 件。
 *
 * ## 顶层只剩两个入口（无组标题、无「按类型／按视角」）
 *
 * | 入口 | 里面是什么 | 默认面 |
 * |---|---|---|
 * | 创作资产 | 类型 chips：全部／角色／场景／风格包／道具／音色／自定义；主体库面板按 chip 过滤，音色走 `VoicePanel`（管理面） | 主体库（全部） |
 * | 项目文件 | 一张账本列表（文件名/路径/类型/大小/时间/标签/操作）；工具条上「只看项目资产」切数据源 | 账本全量 |
 *
 * ## 引用与依赖不再是页签
 *
 * 它是「看资产的关系」的线，不是一个大类。落法：创作资产的「关系」钮、项目文件
 * 行内「关系」都按需开同一个 `ReferencesPanel` 弹层（行内带资产 id 预填）。顶层不占位。
 *
 * ## 深链映射（搜索面／画布入口的契约不能断）
 *
 * 旧页签 id 全部映射到新结构（`resolveAssetsLanding`，表在测试里逐条钉）：
 * - `voices` → 创作资产 + 音色 chip；
 * - `project-assets` → 项目文件 + 「只看项目资产」打开；
 * - `surface`（文件账本）→ 项目文件 + 全量账本；
 * - `references` → 创作资产 + 关系弹层；
 * - `library` → 创作资产 + 全部类型。
 *
 * ## 默认落「项目文件」
 *
 * P-347「资产页是摆设，明明生成了连个素材都没有」——在册生成物在
 * `/api/assets`（账本），主体库是 asset-center 实体库（普通用户可能一条都没有）。本版把
 * 账本收进项目文件视图后，**默认仍落项目文件**，开页即见在册文件；创作资产点一下就到。
 *
 * ## 挂载规矩（P-24）
 *
 * - 顶层两个 section：没到过的不建面（不发网），到过的保持挂载，非活动整段
 *   `invisible + aria-hidden + inert` 收着（不用 display:none，保留滚动位置）；
 * - 创作资产内部两种面（主体库／音色）同一条规矩；
 * - 项目文件只有一张列表，工具条筛选不卸载它（数据源缓存见 `ProjectFilesView`）。
 *
 * ## 客户端从哪来
 *
 * 生产：六个客户端 ＋ 名册都从 `resolveGatewayBaseUrl()`（网关基址唯一事实源）自建，
 * 全部同源；`baseUrl` 另留给 `VoicePanel` 拼试听 URL。测试：注入假实现（`clients` prop）。
 */

import { useCallback, useMemo, useState, type ReactNode } from "react";

import { createAssetCenterClient, type AssetCenterClient } from "../../assetCenter/assetCenterApi";
import { EntityLibraryPanel } from "../../assetCenter/EntityLibraryPanel";
import { ENTITY_TYPES, type EntityType, type EntityTypeFilter } from "../../assetCenter/assetCenterConstants";
import { ENTITY_TYPE_LABELS } from "../../assetCenter/entityLibrary";
import { createAssetSurfaceClient, type AssetSurfaceClientLike } from "../../assetSurface/assetSurfaceApi";
import { ProjectFilesView } from "../../assetSurface/ProjectFilesView";
import { CanvasTagsClient, type CanvasTagsClientLike } from "../../tags/canvasTagsClient";
import { resolveGatewayBaseUrl } from "../../canvas/constants";
import { Button } from "../../components/ui/button";
import { Dialog, DialogContent } from "../../components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../../components/ui/tabs";
import { createCanvasReferencesClient, type CanvasReferencesClient } from "../../references/canvasReferencesApi";
import { createDependenciesClient, type DependenciesClient } from "../../references/dependenciesApi";
import { ReferencesPanel } from "../../references/ReferencesPanel";
import { REFERENCES_ENTRY_LABEL } from "../../references/ReferencesEntry";
import { createProjectAssetsClient, type ProjectAssetsClient } from "../../projectAssets/projectAssetsApi";
import { createVoiceClient, type VoiceClient } from "../../voice/voiceApi";
import { VOICE_ENTRY_LABEL } from "../../voice/voiceConstants";
import { VoicePanel } from "../../voice/VoicePanel";
import {
  ASSETS_PROJECT_ASSETS_TAB_ID,
  ASSETS_VOICES_TAB_ID,
  useAssetsTabRequests,
} from "../shellFocusChannel";
import { ShellPageFrame } from "./ShellPageFrame";

/** 本页各面板要的客户端（合起来一份）。
 *
 * ★ `baseUrl` 是 `VoicePanel` 拼试听 `/files/…` URL 用的（它不由 client 自带）；
 * 与其余客户端**同源**：`createAssetsPageClients()` 只解析一次基址。 */
export interface AssetsPageClients {
  readonly assetCenter: AssetCenterClient;
  readonly assetSurface: AssetSurfaceClientLike;
  readonly references: CanvasReferencesClient;
  readonly dependencies: DependenciesClient;
  readonly projectAssets: ProjectAssetsClient;
  /** 音色面板（从模型台迁入）。 */
  readonly voice: VoiceClient;
  /** 名册读取口（P-164）：项目文件列表的标签列要读名册。
   *  可选——不需要标签能力的注入方可以不补这一格（`voice`／`baseUrl` 仍是必填）。 */
  readonly tagRegistry?: CanvasTagsClientLike;
  /** 音色试听 URL 的基址（与 `voice` 客户端同源）。 */
  readonly baseUrl: string;
}

// ── 顶层两个入口 ───────────────────────────────────────────────────────

export const ASSETS_PAGE_TITLE = "资产";
/** 页头说明压到一句（别放长段）。两个角度的分工说清即可。 */
export const ASSETS_PAGE_DESCRIPTION =
  "创作资产按角色、场景、道具、风格与自定义沉淀；项目文件用一张列表管在册文件与项目资产。";

export const ASSETS_SECTION_CREATIVE_ID = "creative";
export const ASSETS_SECTION_PROJECT_ID = "project";

export type AssetsSectionId =
  | typeof ASSETS_SECTION_CREATIVE_ID
  | typeof ASSETS_SECTION_PROJECT_ID;

export interface AssetsSection {
  readonly id: AssetsSectionId;
  readonly label: string;
}

/** 顶层入口表＝唯一事实来源（顺序＝屏上顺序）。 */
export const ASSETS_SECTIONS: readonly AssetsSection[] = [
  { id: ASSETS_SECTION_CREATIVE_ID, label: "创作资产" },
  { id: ASSETS_SECTION_PROJECT_ID, label: "项目文件" },
];

// ── 创作资产的类型入口 ─────────────────────────────────────────────────

/** "全部"档的 id／文案（与主体库的 `ENTITY_TYPE_FILTER_ALL` 同值，复用它的判据）。 */
export const CREATIVE_ASSET_ALL_ID: EntityTypeFilter = "all";
export const CREATIVE_ASSET_ALL_LABEL = "全部";

/** 音色也走这枚 id（与搜索面/画布入口共用同一常量）。 */
export type CreativeAssetTypeId = EntityTypeFilter | typeof ASSETS_VOICES_TAB_ID;

export interface CreativeAssetTypeEntry {
  readonly id: CreativeAssetTypeId;
  readonly label: string;
}

/** 类型 chips 表＝唯一事实来源：全部／角色／场景／风格包／道具／音色／自定义。
 *
 * 顺序＝**最终位次**：音色在道具之后、自定义之前
 * （「放在道具和自定义之间把」）。它是资产的一种类型；只改位次，不动选中逻辑。
 * 实现上不手写整张实体类型表：取 `ENTITY_TYPES` 里除 custom 之外的前缀，音色插在其后，
 * custom 收尾——将来实体类型增删，位次规则仍只有这一处。 */
const CREATIVE_ASSET_CUSTOM_TYPE_ID: EntityType = "custom";
const ENTITY_TYPES_BEFORE_VOICE: readonly EntityType[] = ENTITY_TYPES.filter(
  (type) => type !== CREATIVE_ASSET_CUSTOM_TYPE_ID,
);

export const CREATIVE_ASSET_TYPE_ENTRIES: readonly CreativeAssetTypeEntry[] = [
  { id: CREATIVE_ASSET_ALL_ID, label: CREATIVE_ASSET_ALL_LABEL },
  ...ENTITY_TYPES_BEFORE_VOICE.map((type) => ({ id: type, label: ENTITY_TYPE_LABELS[type] })),
  { id: ASSETS_VOICES_TAB_ID, label: VOICE_ENTRY_LABEL },
  {
    id: CREATIVE_ASSET_CUSTOM_TYPE_ID,
    label: ENTITY_TYPE_LABELS[CREATIVE_ASSET_CUSTOM_TYPE_ID],
  },
];

/** 创作资产的「关系」次级入口＋弹层（不占顶层）。弹层标题照用
 *  `REFERENCES_ENTRY_LABEL`（「引用与依赖」）——这枚常量仍由本页生产消费，
 *  `ReferencesEntry.tsx` 的头注因此继续成立。 */
export const ASSETS_RELATIONS_LABEL = "关系";
export const ASSETS_RELATIONS_DIALOG_TITLE = REFERENCES_ENTRY_LABEL;
export const ASSETS_RELATIONS_CLOSE_LABEL = "关闭";

// ── 默认落点 ───────────────────────────────────────────────────────────

/** 默认顶层入口：项目文件（P-347 的"开页即见在册生成物"继续成立；见文件头注）。 */
export const DEFAULT_ASSETS_SECTION_ID: AssetsSectionId = ASSETS_SECTION_PROJECT_ID;
/** 创作资产的默认面：全部类型（＝主体库全量）。 */
export const DEFAULT_CREATIVE_ASSET_TYPE_ID: CreativeAssetTypeId = CREATIVE_ASSET_ALL_ID;
/** 项目文件的默认筛选：关闭（账本全量）。 */
export const DEFAULT_ONLY_PROJECT_ASSETS = false;

// ── 旧页签 id → 新结构的映射（深链契约）────────────────────────────────

/** 旧页签 id 字面量（原 `AssetsPage` 的页签表用过；搜索/画布入口仍可能投递）。 */
export const ASSETS_LEGACY_TAB_LIBRARY_ID = "library";
export const ASSETS_LEGACY_TAB_REFERENCES_ID = "references";
export const ASSETS_LEGACY_TAB_SURFACE_ID = "surface";

/** 一次深链请求落到的具体一格。 */
export interface AssetsLandingTarget {
  readonly section: AssetsSectionId;
  readonly creativeType: CreativeAssetTypeId;
  readonly projectAssetsOpen: boolean;
  readonly relationsOpen: boolean;
}

/** 旧页签 id → 新结构。认不出 ⇒ `null`（收件方负责报错，不许静默）。
 *
 * Why 返回完整四格而不是可选：测试逐条比整对象，少一格就等于映射没变也测不出来。 */
export function resolveAssetsLanding(tabId: string): AssetsLandingTarget | null {
  switch (tabId) {
    case ASSETS_LEGACY_TAB_LIBRARY_ID:
      return {
        section: ASSETS_SECTION_CREATIVE_ID,
        creativeType: CREATIVE_ASSET_ALL_ID,
        projectAssetsOpen: false,
        relationsOpen: false,
      };
    case ASSETS_VOICES_TAB_ID:
      return {
        section: ASSETS_SECTION_CREATIVE_ID,
        creativeType: ASSETS_VOICES_TAB_ID,
        projectAssetsOpen: false,
        relationsOpen: false,
      };
    case ASSETS_LEGACY_TAB_REFERENCES_ID:
      return {
        section: ASSETS_SECTION_CREATIVE_ID,
        creativeType: CREATIVE_ASSET_ALL_ID,
        projectAssetsOpen: false,
        relationsOpen: true,
      };
    case ASSETS_PROJECT_ASSETS_TAB_ID:
      return {
        section: ASSETS_SECTION_PROJECT_ID,
        creativeType: CREATIVE_ASSET_ALL_ID,
        projectAssetsOpen: true,
        relationsOpen: false,
      };
    case ASSETS_LEGACY_TAB_SURFACE_ID:
      return {
        section: ASSETS_SECTION_PROJECT_ID,
        creativeType: CREATIVE_ASSET_ALL_ID,
        projectAssetsOpen: false,
        relationsOpen: false,
      };
    default:
      return null;
  }
}

/** 关系弹层当前看谁：创作资产的「关系」不带 id；行内「关系」带资产 id（血缘预填）。 */
interface RelationsTarget {
  /** React key：换资产就换面板实例（初始化值只读一次）。 */
  readonly key: string;
  readonly assetId?: string;
  readonly name?: string;
}

const CREATIVE_RELATIONS_TARGET: RelationsTarget = { key: "creative" };

/** 页签内容层的两档外观（P-24）：非活动整段收起来，不卸载。
 *
 * `visibility:hidden` 而非 `display:none`：保留布局盒与滚动位置；`inert` 挡焦点与点击；
 * `aria-hidden` 让读屏不念收起的面。 */
const ACTIVE_SECTION_CLASS = "min-h-0 overflow-hidden";
const INACTIVE_SECTION_CLASS =
  "absolute inset-0 min-h-0 overflow-hidden invisible z-0 pointer-events-none";

const ACTIVE_CREATIVE_LAYER_CLASS = "h-full min-h-0";
const INACTIVE_CREATIVE_LAYER_CLASS =
  "absolute inset-0 min-h-0 overflow-hidden invisible z-0 pointer-events-none";

/** 生产路径的六个客户端 ＋ 名册：基址**只解析一次**，全部同源。 */
function createAssetsPageClients(): AssetsPageClients {
  const baseUrl = resolveGatewayBaseUrl();
  return {
    assetCenter: createAssetCenterClient({ baseUrl }),
    assetSurface: createAssetSurfaceClient({ baseUrl }),
    references: createCanvasReferencesClient({ baseUrl }),
    dependencies: createDependenciesClient({ baseUrl }),
    projectAssets: createProjectAssetsClient({ baseUrl }),
    voice: createVoiceClient({ baseUrl }),
    // P-164：名册走画布那条现成路由（`GET /api/canvas/tag-registry`），与画布侧同源。
    tagRegistry: new CanvasTagsClient({ baseUrl }),
    baseUrl,
  };
}

export interface AssetsPageProps {
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  readonly clients?: AssetsPageClients;
}

export function AssetsPage({ clients: injected }: AssetsPageProps = {}) {
  const [clients] = useState<AssetsPageClients>(
    () => injected ?? createAssetsPageClients(),
  );

  const [activeSectionId, setActiveSectionId] = useState<AssetsSectionId>(
    DEFAULT_ASSETS_SECTION_ID,
  );
  // P-24：到过的 section 才挂（没到过的不建面＝不发网），到过之后保持挂载（状态不丢）。
  const [mountedSectionIds, setMountedSectionIds] = useState<ReadonlySet<AssetsSectionId>>(
    () => new Set<AssetsSectionId>([DEFAULT_ASSETS_SECTION_ID]),
  );

  const [creativeTypeId, setCreativeTypeId] = useState<CreativeAssetTypeId>(
    DEFAULT_CREATIVE_ASSET_TYPE_ID,
  );
  const [mountedCreativeTypeIds, setMountedCreativeTypeIds] = useState<
    ReadonlySet<CreativeAssetTypeId>
  >(() => new Set<CreativeAssetTypeId>([DEFAULT_CREATIVE_ASSET_TYPE_ID]));

  const [onlyProjectAssets, setOnlyProjectAssets] = useState(DEFAULT_ONLY_PROJECT_ASSETS);
  const [relationsTarget, setRelationsTarget] = useState<RelationsTarget | null>(null);

  const activateSection = useCallback((sectionId: AssetsSectionId): void => {
    setActiveSectionId(sectionId);
    setMountedSectionIds((current) => {
      if (current.has(sectionId)) return current;
      const next = new Set(current);
      next.add(sectionId);
      return next;
    });
  }, []);

  const activateCreativeType = useCallback((typeId: CreativeAssetTypeId): void => {
    setCreativeTypeId(typeId);
    setMountedCreativeTypeIds((current) => {
      if (current.has(typeId)) return current;
      const next = new Set(current);
      next.add(typeId);
      return next;
    });
  }, []);

  const handleSectionChange = (next: string): void => {
    // 认不出来的一律不动（Radix 只会回注册过的值，但类型上是 string——不靠"它不会"，靠查表）。
    const known = ASSETS_SECTIONS.find((section) => section.id === next);
    if (known === undefined) return;
    activateSection(known.id);
  };

  const applyLanding = useCallback(
    (landing: AssetsLandingTarget): void => {
      activateSection(landing.section);
      activateCreativeType(landing.creativeType);
      setOnlyProjectAssets(landing.projectAssetsOpen);
      setRelationsTarget(landing.relationsOpen ? CREATIVE_RELATIONS_TARGET : null);
    },
    [activateCreativeType, activateSection],
  );

  /** 外部入口投递旧页签 id（搜索面/画布音频卡）。认不出不静默（说清是哪个值）。 */
  const handleTabRequest = useCallback(
    (tabId: string): void => {
      const landing = resolveAssetsLanding(tabId);
      if (landing === null) {
        console.error(`assets-page: 收到不认识的页签名「${tabId}」，未切换`);
        return;
      }
      applyLanding(landing);
    },
    [applyLanding],
  );
  useAssetsTabRequests(handleTabRequest);

  const openCreativeRelations = useCallback((): void => {
    setRelationsTarget(CREATIVE_RELATIONS_TARGET);
  }, []);

  const handleRowRelations = useCallback((asset: { id: string; name: string }): void => {
    setRelationsTarget({ key: `asset:${asset.id}`, assetId: asset.id, name: asset.name });
  }, []);

  const closeRelations = useCallback((): void => setRelationsTarget(null), []);

  const creativeVoiceActive = creativeTypeId === ASSETS_VOICES_TAB_ID;
  const libraryTypeFilter = useMemo<EntityTypeFilter>(
    () => (creativeVoiceActive ? CREATIVE_ASSET_ALL_ID : (creativeTypeId as EntityTypeFilter)),
    [creativeTypeId, creativeVoiceActive],
  );

  const renderCreativeSection = (): ReactNode => (
    <div className="flex h-full min-h-0 flex-col">
      {/* 筛选条：44px 高（py-2 ＋ 28px chips）；chips 与「关系」同一条基线。 */}
      <div className="shrink-0 border-b border-border px-4 py-2">
        <div className="flex flex-wrap items-center gap-2">
          <div
            role="group"
            aria-label="创作资产类型"
            className="flex flex-wrap items-center gap-1"
          >
            {CREATIVE_ASSET_TYPE_ENTRIES.map((entry) => {
              const active = creativeTypeId === entry.id;
              return (
                <Button
                  key={entry.id}
                  type="button"
                  variant="ghost"
                  size="sm"
                  aria-pressed={active}
                  data-action-ui-id={`assets-creative-type-${entry.id}`}
                  // 选中＝墨黑反白（设计系统第 2.6 节分段/筛选选中档）；hover 守卫挡 ghost 自带浅灰。
                  // P-339：守卫取 /90、按下取 /80——原写法 `hover:bg-ink-block`
                  // 与静态同值、active 又被 ghost 的同值墨黑盖住，巡检 `hoverDiff`/`activeDiff`
                  // 判「缺 hover / 缺 active」。三档逐级不同才咬得住两档色差（不靠 scale）。
                  className={
                    active
                      ? "bg-ink-block text-ink-block-foreground hover:bg-ink-block/90 hover:text-ink-block-foreground active:bg-ink-block/80"
                      : undefined
                  }
                  onClick={() => activateCreativeType(entry.id)}
                >
                  {entry.label}
                </Button>
              );
            })}
          </div>
          <span className="flex-1" />
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-action-ui-id="assets-creative-relations"
            onClick={openCreativeRelations}
          >
            {ASSETS_RELATIONS_LABEL}
          </Button>
        </div>
      </div>

      {/* 主体库／音色：同一块内容区，切换＝换看得见的那一个（P-24：到过的保持挂载）。 */}
      <div className="relative min-h-0 flex-1">
        <div
          data-testid="assets-creative-library-layer"
          aria-hidden={creativeVoiceActive}
          inert={creativeVoiceActive}
          className={
            creativeVoiceActive ? INACTIVE_CREATIVE_LAYER_CLASS : ACTIVE_CREATIVE_LAYER_CLASS
          }
        >
          <EntityLibraryPanel
            client={clients.assetCenter}
            typeFilter={libraryTypeFilter}
            showTypeFilterRow={false}
          />
        </div>
        {mountedCreativeTypeIds.has(ASSETS_VOICES_TAB_ID) ? (
          <div
            data-testid="assets-creative-voices-layer"
            aria-hidden={!creativeVoiceActive}
            inert={!creativeVoiceActive}
            className={
              creativeVoiceActive ? ACTIVE_CREATIVE_LAYER_CLASS : INACTIVE_CREATIVE_LAYER_CLASS
            }
          >
            <VoicePanel client={clients.voice} baseUrl={clients.baseUrl} />
          </div>
        ) : null}
      </div>
    </div>
  );

  const renderProjectSection = (): ReactNode => (
    <ProjectFilesView
      assetSurface={clients.assetSurface}
      projectAssets={clients.projectAssets}
      tagRegistry={clients.tagRegistry}
      onlyProjectAssets={onlyProjectAssets}
      onOnlyProjectAssetsChange={setOnlyProjectAssets}
      onOpenRelations={handleRowRelations}
    />
  );

  return (
    <ShellPageFrame pageId="assets" title={ASSETS_PAGE_TITLE} description={ASSETS_PAGE_DESCRIPTION}>
      <Tabs
        value={activeSectionId}
        onValueChange={handleSectionChange}
        // `relative` 是非活动 section 的 `absolute inset-0` 定位锚（P-24）。
        className="relative h-full min-h-0 gap-0"
      >
        {/* 顶层切换条：一条 52px strip（py-2 ＋ 36px TabsList），只有两个入口。 */}
        <div className="shrink-0 border-b border-border px-4 py-2">
          <TabsList aria-label="资产分区" className="max-w-full">
            {ASSETS_SECTIONS.map((section) => (
              <TabsTrigger
                key={section.id}
                value={section.id}
                data-action-ui-id={`assets-section-${section.id}`}
                // 窄屏（<sm）把左右内边距收到 4px：外壳固定侧栏在 375 下只给内容区
                // ~135px，两枚四字页签带默认 8px 内边距就差几像素被裁（真机 375 核对）。
                className="px-1 sm:px-2"
              >
                {section.label}
              </TabsTrigger>
            ))}
          </TabsList>
        </div>
        {ASSETS_SECTIONS.map((section) => {
          // 没到过的 section 不建面（不发网）；到过的保持挂载（P-24）。
          if (!mountedSectionIds.has(section.id) && section.id !== activeSectionId) return null;
          const isActive = section.id === activeSectionId;
          return (
            <TabsContent
              key={section.id}
              value={section.id}
              // forceMount：Radix `Presence` 在非活动时会卸载 children；加它才留得住状态。
              forceMount
              aria-hidden={!isActive}
              inert={!isActive}
              className={isActive ? ACTIVE_SECTION_CLASS : INACTIVE_SECTION_CLASS}
            >
              {/* ★ 内容层必须是 flex 列：面板自己的 `flex-1 / overflow-y-auto` 全靠它拿到有界高
                  （真机回归的修法；同例 `ModelsPage.tsx`）。 */}
              <div className="flex h-full min-h-0 flex-col">
                {section.id === ASSETS_SECTION_CREATIVE_ID
                  ? renderCreativeSection()
                  : renderProjectSection()}
              </div>
            </TabsContent>
          );
        })}
      </Tabs>

      {/* 关系弹层（顶层不占位；创作资产「关系」与行内「关系」共用）。 */}
      <Dialog
        open={relationsTarget !== null}
        onOpenChange={(next) => (next ? undefined : closeRelations())}
      >
        {relationsTarget !== null ? (
          <DialogContent className="max-w-[760px] gap-0 p-0">
            <div className="flex h-[min(76vh,680px)] min-h-0 flex-col">
              <div className="flex items-start justify-between gap-3 px-4 pt-4">
                <div className="min-w-0">
                  <h2 className="text-sm font-medium text-foreground">
                    {ASSETS_RELATIONS_DIALOG_TITLE}
                  </h2>
                  {relationsTarget.name !== undefined ? (
                    <p className="truncate text-[11px] text-muted-foreground">
                      {relationsTarget.name}
                    </p>
                  ) : null}
                </div>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  data-action-ui-id="assets-relations-close"
                  onClick={closeRelations}
                >
                  {ASSETS_RELATIONS_CLOSE_LABEL}
                </Button>
              </div>
              <div className="flex min-h-0 flex-1 flex-col">
                <ReferencesPanel
                  key={relationsTarget.key}
                  referencesClient={clients.references}
                  dependenciesClient={clients.dependencies}
                  initialAssetId={relationsTarget.assetId}
                />
              </div>
            </div>
          </DialogContent>
        ) : null}
      </Dialog>
    </ShellPageFrame>
  );
}
