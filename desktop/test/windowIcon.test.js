"use strict";

/**
 * 桌面图标（2026-10-28 logo 换新）的生成物契约。
 *
 * 钉两件事：
 *   ① `desktop\icons\stardust.ico` 真的存在，且是多尺寸 32bpp（16/24/32/48/64/128/256）——
 *      Windows 任务栏、开始菜单、资源管理器各取不同档，缺档会回落到 Electron 默认图标；
 *   ② 每个尺寸档的数据都在文件内（offset + size 不越界、载荷非空），不是只有目录条目的空壳。
 *
 * ★ 本件不证：像素内容像不像设计图（真机截图/预览图那一栏）；打包态落点（由
 *   `verify_desktop_layout.ps1` 的 `resources\app\icons\stardust.ico` 一条钉住）。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const DESKTOP_DIR = path.resolve(__dirname, "..");
const ICON_PATH = path.join(DESKTOP_DIR, "icons", "stardust.ico");
const EXPECTED_SIZES = [16, 24, 32, 48, 64, 128, 256];
const ICON_TYPE = 1;
const EXPECTED_BITS_PER_PIXEL = 32;
const ICON_DIRECTORY_ENTRY_BYTES = 16;
const ICON_DIRECTORY_HEADER_BYTES = 6;

test("stardust.ico 存在且是多尺寸 32bpp（16/24/32/48/64/128/256）", () => {
  assert.ok(fs.existsSync(ICON_PATH), `缺少桌面图标：${ICON_PATH}`);

  const bytes = fs.readFileSync(ICON_PATH);
  assert.ok(bytes.length > ICON_DIRECTORY_HEADER_BYTES, "ico 文件不能只有目录头");
  assert.equal(bytes.readUInt16LE(0), 0, "ICONDIR.reserved 必须为 0");
  assert.equal(bytes.readUInt16LE(2), ICON_TYPE, "ICONDIR.type 必须是 1（icon）");

  const entryCount = bytes.readUInt16LE(4);
  assert.equal(entryCount, EXPECTED_SIZES.length, `目录条目数应为 ${EXPECTED_SIZES.length}`);

  const sizes = [];
  for (let index = 0; index < entryCount; index += 1) {
    const entryOffset = ICON_DIRECTORY_HEADER_BYTES + index * ICON_DIRECTORY_ENTRY_BYTES;
    const width = bytes[entryOffset] === 0 ? 256 : bytes[entryOffset];
    const height = bytes[entryOffset + 1] === 0 ? 256 : bytes[entryOffset + 1];
    const bitsPerPixel = bytes.readUInt16LE(entryOffset + 6);
    const payloadBytes = bytes.readUInt32LE(entryOffset + 8);
    const payloadOffset = bytes.readUInt32LE(entryOffset + 12);

    assert.equal(width, height, `第 ${index} 档必须是正方形`);
    assert.equal(bitsPerPixel, EXPECTED_BITS_PER_PIXEL, `${width}px 档必须是 32bpp`);
    assert.ok(payloadBytes > 0, `${width}px 档载荷不能为空`);
    assert.ok(
      payloadOffset + payloadBytes <= bytes.length,
      `${width}px 档载荷越界（offset=${payloadOffset} size=${payloadBytes} file=${bytes.length}）`,
    );
    sizes.push(width);
  }

  assert.deepEqual(sizes, EXPECTED_SIZES, "尺寸档必须从 16 到 256 齐全");
});
