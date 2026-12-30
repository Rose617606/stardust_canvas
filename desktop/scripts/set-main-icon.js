/** 给主 exe 写内嵌图标：Velopack 快捷方式读的是这份资源。 */
const path = require("node:path");
const { rcedit } = require("rcedit");

function requireAbsolutePath(value, name) {
  if (typeof value !== "string" || value.trim() === "" || !path.isAbsolute(value)) {
    throw new TypeError(`${name} 必须是绝对路径`);
  }
  return value;
}

async function setMainIcon({ exePath, iconPath, rceditImpl = rcedit }) {
  const exe = requireAbsolutePath(exePath, "主 exe 路径");
  const icon = requireAbsolutePath(iconPath, "图标路径");
  await rceditImpl(exe, { icon });
}

if (require.main === module) {
  const [exePath, iconPath] = process.argv.slice(2);
  setMainIcon({ exePath, iconPath }).catch((error) => {
    console.error(`写入主 exe 图标失败：${error?.message ?? error}`);
    process.exitCode = 1;
  });
}

module.exports = { setMainIcon };
