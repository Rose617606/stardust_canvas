/** 选图上传前的 HEIC → JPEG 预转换（P-310）。
 *
 * ## 为什么住在这里
 *
 * HEIC 预览**不是设置项，是选图现场的能力**（见
 * `shell/pages/PreferencesPage.tsx` 模块头「HEIC 预览」那一条）。本仓的选图现场有四个
 * 宿主——建卡菜单（`MediaAssetPicker`）、详细编辑（`MediaDetailFilePicker`）、
 * 卡上图片落点（`CardImageSpotsControl`）、聊天附件（`AgentChatSidebar`）——
 * 它们**都走同一个咽喉** `createUploadClient.uploadFile`（`POST /api/upload`）。
 *
 * ⇒ 所以转换不做进每个 picker，而是做在咽喉里：新增宿主自动受益，不存在"漏改一处、
 * 那条路上仍是 HEIC 照旧上传"的组合。
 *
 * ## 口径
 *
 * - **只处理新选文件**：工作区里已经存在的 HEIC 资产不迁移、不转换（那是另一件事）；
 * - **判定只有一份**：`isHeicFilename`（`misc/miscConstants.ts` 单一定义）；
 * - 非 HEIC 文件**照旧返回同一个实例**：零转换器调用、零额外请求（上传路径一个字节不变）；
 * - 转换走既有端点 `POST /api/media/heic-preview`（客户端 `miscApi.previewHeic`，零新 API）；
 * - 成功 = 把对象 URL 取回 Blob（对象 URL 只是同进程的临时句柄，上传要的是字节）⇒
 *   `revokeObjectURL` ⇒ 生成**同名 `.jpg`、`image/jpeg`** 的 `File`；
 * - 失败 = 抛 `HEIC 转换失败：` ＋ 服务端原始报错（不静默；调用方的 `role="alert"` 直接可读）。
 *
 * ## 失败面为什么不吞
 *
 * 上传路径吞掉就会变成"上传了一个下游读不了的 HEIC"——那是静默失败（工程规范 #7）。
 * 所以这里**只转成功才放行**，失败一律把服务端那句人话抛上去。
 */

import type { HeicPreviewOutcome } from "../misc/miscApi";
import { isHeicFilename } from "../misc/miscConstants";

/** 可注入的 HEIC 转换口（生产 = `createMiscClient({ baseUrl }).previewHeic`）。 */
export type HeicPreviewFn = (
  filename: string,
  bytes: ArrayBuffer | Blob,
) => Promise<HeicPreviewOutcome>;

/** 失败消息前缀（上屏原始文案的一部分；组件测试按它找 `role="alert"`）。 */
export const HEIC_CONVERSION_FAILED_PREFIX = "HEIC 转换失败：";

const JPEG_MIME_TYPE = "image/jpeg";
const JPEG_FILE_EXTENSION = ".jpg";

/**
 * HEIC 文件名 → 同名 JPEG 文件名（只换最后一段扩展名；无扩展名的整名补 `.jpg`）。
 *
 * `isHeicFilename("heic")` 为真（`extensionFromFilename` 对无点名回整名，见
 * `miscConstants.ts` 的更正注）——所以这里必须能接住"没有点"的输入。
 */
export function jpegFileNameForHeic(filename: string): string {
  const lastDot = filename.lastIndexOf(".");
  if (lastDot < 0) return `${filename}${JPEG_FILE_EXTENSION}`;
  return `${filename.slice(0, lastDot)}${JPEG_FILE_EXTENSION}`;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** 对象 URL 的释放是 best-effort：它不是所有宿主都有（jsdom 就没有），
 *  但生产浏览器一定有；缺了也不该让"取回 Blob 成功"变成一次失败。 */
function releaseObjectUrl(url: string): void {
  if (typeof URL.revokeObjectURL === "function") {
    URL.revokeObjectURL(url);
  }
}

/**
 * 上传前的预转换：非 HEIC 照旧返回；HEIC 走 `previewHeic` 换 JPEG。
 *
 * 注入了 `previewHeic` 而不是在内部建客户端：上传客户端已经持有网关基址，
 * 默认实现由 `createUploadClient` 那一层给（见 `uploadApi.ts`），本文件保持纯函数可测。
 */
export async function convertHeicFileForUpload(
  file: File,
  previewHeic: HeicPreviewFn,
): Promise<File> {
  if (!isHeicFilename(file.name)) return file;

  let outcome: HeicPreviewOutcome;
  try {
    outcome = await previewHeic(file.name, file);
  } catch (error) {
    // 注入实现违约（或网络层直接抛）也要带同一句前缀，调用方才有一致的读法。
    throw new Error(`${HEIC_CONVERSION_FAILED_PREFIX}${errorMessage(error)}`);
  }
  if (!outcome.ok) {
    throw new Error(`${HEIC_CONVERSION_FAILED_PREFIX}${outcome.message}`);
  }

  let jpegBlob: Blob;
  try {
    // Why 用全局 fetch：对象 URL 是浏览器进程内的临时句柄，不是网关请求；
    // 走客户端的注入 fetchImpl 会把测试替身和真网络混在一条链上。
    const response = await fetch(outcome.url);
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }
    jpegBlob = await response.blob();
  } catch (error) {
    throw new Error(`${HEIC_CONVERSION_FAILED_PREFIX}转换结果读取失败：${errorMessage(error)}`);
  } finally {
    // 无论成败都释放：对象 URL 只服务这一次上传，不留在整页生命周期里。
    releaseObjectUrl(outcome.url);
  }

  return new File([jpegBlob], jpegFileNameForHeic(file.name), {
    type: JPEG_MIME_TYPE,
    // 保留原始文件的修改时间：换的只是编码容器，不是"另一个文件"。
    lastModified: file.lastModified,
  });
}
