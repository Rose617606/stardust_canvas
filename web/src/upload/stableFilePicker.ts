/**
 * P-161：文件框输入口挂在菜单之外（稳定宿主）。
 *
 * Why：建节点菜单是 Radix 的 DropdownMenu，系统文件框一打开页面就失焦，Radix 走
 * `onOpenChange(false) -> onClose()` 把整棵菜单卸载（AddNodeMenu 模块头第 2 条）。
 * 隐藏 `<input type="file">` 原先在菜单里的 MediaAssetPicker 中，随菜单一起被移除；
 * 用户在文件框里点「打开」时产生的 `change` 就落不到 React 根——现场表现为
 * 能选文件、但没有 `POST /api/upload`、也没有媒体卡（P-161）。
 *
 * 这里把 input 放到 `document.body`（模块级单例），生命周期与页面一致：
 * 菜单开合只决定「谁登记回调」，不决定 input 在不在。`change` 走原生监听
 * （这个 input 不在 React 根里，合成事件到不了），处理完清空 value（同一文件可再选）。
 *
 * 同一时刻只可能有一个系统文件框 ⇒ 单例足够；后一次打开覆盖前一次的登记，
 * 取消选择不回调，也不会串到上一次的调用方。
 */

export interface FilePickerRequest {
  /** 文件框的 accept 提示（只是提示，选完仍由调用方再判一次类型）。 */
  accept: string;
  /** 用户真的选了文件时调用；取消选择不调用。 */
  onFile: (file: File) => void;
}

/** 打开稳定文件框；宿主（画布层）把它传给菜单里的选择器。 */
export type OpenFilePicker = (request: FilePickerRequest) => void;

const STABLE_INPUT_DATA_ATTRIBUTE = "data-stable-file-input";
const HIDDEN_CLASS_NAME = "hidden";

let stableInput: HTMLInputElement | null = null;
let pendingRequest: FilePickerRequest | null = null;

function handleStableInputChange(event: Event): void {
  const input = event.currentTarget;
  if (!(input instanceof HTMLInputElement)) return;
  const file = input.files?.[0] ?? null;
  // 清空 value：同一条文件连选两次也要再触发一次 change（与 MediaAssetPicker 内建 input 同一条）。
  input.value = "";
  const request = pendingRequest;
  pendingRequest = null;
  if (file !== null && request !== null) request.onFile(file);
}

function ensureStableInput(): HTMLInputElement {
  if (stableInput !== null && stableInput.isConnected) return stableInput;
  if (document.body === null) {
    // 正常点击路径上 body 一定在；真不在就出声，不静默吞掉一次点击。
    console.error("[stableFilePicker] document.body 尚不可用，无法挂载文件输入口");
    throw new Error("stable file input host unavailable");
  }
  // HMR 重载模块后旧 input 可能还留在 body 里：复用它，`onchange` 用属性赋值（替换旧的）。
  const existing = document.querySelector<HTMLInputElement>(
    `input[${STABLE_INPUT_DATA_ATTRIBUTE}]`,
  );
  const input = existing ?? document.createElement("input");
  if (existing === null) {
    input.type = "file";
    input.multiple = false;
    input.className = HIDDEN_CLASS_NAME;
    input.setAttribute(STABLE_INPUT_DATA_ATTRIBUTE, "");
    document.body.appendChild(input);
  }
  input.onchange = handleStableInputChange;
  stableInput = input;
  return input;
}

export function openStableFilePicker(request: FilePickerRequest): void {
  const input = ensureStableInput();
  input.accept = request.accept;
  input.value = "";
  pendingRequest = request;
  input.click();
}
