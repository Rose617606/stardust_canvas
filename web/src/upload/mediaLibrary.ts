/** 媒体库的那几件口 —— 一个组合根，把上传族与建卡族的两个客户端拼成 `CanvasView` 的一个注入点。
 *
 * Why 单独一个门面（与 `createGenerationTaskClient` 同一条形状）：`CanvasView` 的注入面
 * 因此只有**一个**可空 prop（App.tsx 是共享件、本仓不许动；缺省在 `CanvasView` 里自建，
 * 见那边的模块头）。两个客户端各自仍可单测、各自带自己的错误类型。
 *
 * ## 模块级默认实例（H2/H3 导入那一屏用；2026-10-10 夜班 A3）
 *
 * A1 的三件口（列资产／传文件／建卡）由 `CanvasView` 经 prop 注入；**H2/H3 的导入那一屏
 * 不在这条链上**——它的宿主是菜单里的 `MediaAssetPicker`，而 `CanvasView.tsx` 本仓**禁碰**
 * （B4 在写）。跨子树取客户端已有现成做法：`tags/assetIndex.ts` 的
 * `setDefaultAssetIndexClient` / `getDefaultAssetIndexClient`（节点组件拿不到 prop 时走它）。
 * 这里照同一条：`getDefaultMediaLibrary()` 懒建一个（基址＝`resolveGatewayBaseUrl()`），
 * 测试用 `setDefaultMediaLibrary()` 换假的。
 */

import {
  createMediaNodeClient,
  type MediaNodeClient,
  type MediaNodeInput,
  type MediaNodeResult,
} from "./canvasMediaNodeApi";
import type { MediaAssetOption, MediaKind } from "./mediaKinds";
import { createUploadClient, type ImportResult, type UploadedFile } from "./uploadApi";
import { resolveGatewayBaseUrl } from "../canvas/constants";

export interface MediaLibrary {
  /** 列工作区里该类型的媒体资产（`GET /api/assets` + 类型过滤）。 */
  listAssets(kind: MediaKind): Promise<MediaAssetOption[]>;
  /** 把一个本地文件传进工作区（`POST /api/upload`，直传那一支）。 */
  uploadFile(file: File): Promise<UploadedFile>;
  /** 把已入 vault 的资产投影成画布卡（`POST /api/canvas/media-node`）。 */
  createMediaNode(input: MediaNodeInput): Promise<MediaNodeResult>;
  /** H2：工作区外的文件（绝对路径）带进工作区。 */
  importExternal(absolutePaths: readonly string[]): Promise<ImportResult>;
  /** H3：从 URL 拉取（后端有 SSRF 门）。 */
  importUrls(urls: readonly string[]): Promise<ImportResult>;
}

export interface MediaLibraryOptions {
  baseUrl: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
}

export function createMediaLibrary(options: MediaLibraryOptions): MediaLibrary {
  const uploadClient = createUploadClient(options);
  const mediaNodeClient: MediaNodeClient = createMediaNodeClient(options);
  return {
    listAssets: (kind) => uploadClient.listAssets(kind),
    uploadFile: (file) => uploadClient.uploadFile(file),
    createMediaNode: (input) => mediaNodeClient.createMediaNode(input),
    importExternal: (absolutePaths) => uploadClient.importExternal(absolutePaths),
    importUrls: (urls) => uploadClient.importUrls(urls),
  };
}

// ── 模块级默认实例（照 tags/assetIndex.ts 的做法：两件口）──────────────────

let defaultMediaLibrary: MediaLibrary | null = null;

/** 取默认实例（没有就懒建一个，基址＝网关基址唯一事实源）。 */
export function getDefaultMediaLibrary(): MediaLibrary {
  if (defaultMediaLibrary === null) {
    defaultMediaLibrary = createMediaLibrary({ baseUrl: resolveGatewayBaseUrl() });
  }
  return defaultMediaLibrary;
}

/** 测试用：换一个（生产路径不调）。 */
export function setDefaultMediaLibrary(library: MediaLibrary | null): void {
  defaultMediaLibrary = library;
}
