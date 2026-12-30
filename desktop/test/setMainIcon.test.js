/** 主 exe 内嵌图标：快捷方式取的是它，不是 BrowserWindow 的窗口图标。 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { setMainIcon } = require("../scripts/set-main-icon");

test("setMainIcon：对主 exe 调 rcedit 写入指定 ico", async () => {
  const calls = [];
  const exePath = path.resolve("C:/app/StardustCanvas.exe");
  const iconPath = path.resolve("C:/app/stardust.ico");
  await setMainIcon({
    exePath,
    iconPath,
    rceditImpl: async (exe, options) => calls.push({ exe, options }),
  });
  assert.deepEqual(calls, [{ exe: exePath, options: { icon: iconPath } }]);
});

test("setMainIcon：相对路径或空路径响亮拒绝，不静默写错文件", async () => {
  for (const bad of ["", "relative.exe", null, undefined]) {
    await assert.rejects(
      setMainIcon({ exePath: bad, iconPath: "C:/app/stardust.ico" }),
      TypeError,
    );
  }
});

test("build_desktop.ps1 传给 set-main-icon.js 的实参顺序：主 exe 在前、图标在后", () => {
  const build = fs.readFileSync(path.join(__dirname, "..", "..", "packaging", "build_desktop.ps1"), "utf8");
  const call = build.split(/\r?\n/).find((line) => line.includes("& node $MainIconScript"));
  assert.ok(call, "build_desktop.ps1 必须调用 set-main-icon.js");
  assert.match(
    call,
    /\(Join-Path \$PackDir \$MainExeName\)\s+\$WindowIconSource\s*$/,
    "实参顺序必须是 exe 在前、icon 在后；对调会把图标写进错误文件",
  );
});
