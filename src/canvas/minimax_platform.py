r"""MiniMax **官方平台**的共用事实：域名与错误码表（实读）。

## 为什么单开一格

平台 TTS／克隆／音色设计（`canvas/tts_cloud_platform.py`）与平台 ASR
（`canvas/asr_cloud_platform.py`）打的是**同一套域名与同一张错误码表**：
- 域名：国内 `https://api.minimax.cn`（缺省）；`https://api.minimax.chat` 只作
  显式 legacy（老部署自己把 `MINIMAX_CLOUD_BASE_URL` 指过去；不再由代码缺省）；
- 错误码：官方表见 `platform.minimax.cn/docs/api-reference/errorcode`。

两处各抄一份迟早漂（一边把 2056 判可重试、另一边判死），所以把**表**摆在这里，
适配器只消费，不各自维护副本。

## 错误码表读法（逐条对官方中文表）

`retryable` 只回答"**原样重试有没有意义**"——不是"最终会不会成功"：
- 1000/1001/1002/1013/1024/1033/1039/2045：瞬时/系统/限流 ⇒ `True`；
- 2056（M Plan 资源限制）：官方说法是"等待下一个时间段资源释放后再次尝试"
  ⇒ `True`（现在重试必失败，但过窗口重试是对的，交给调用方的退避策略）；
- 1004/1008/1026/1027/1041/1042/1043/1044/2013/20132/2037/2038/2039/2042/2048/2049：
  鉴权/余额/内容/参数/权限 ⇒ `False`（重试只会再被拒）。

★ 2061 **不在官方表里**（`.cn` 与 `.io` 两页都实读核过）：调用方拿到它时
`platform_error_info` 回 `None` ⇒ 保留 `upstream_code`、按**不可重试**处理
（真网跑过 2061 是账号套餐/权限问题，不是路径问题；见 `tts_cloud_platform` 模块头）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


# ── 域名 ────────────────────────────────────────────────────────────────

DEFAULT_PLATFORM_BASE_URL: Final = "https://api.minimax.cn"
DEPRECATED_PLATFORM_BASE_URL: Final = "https://api.minimax.chat"


# ── 官方错误码表（`/v1/*` 的 `base_resp.status_code` / OpenAI 风格 `error.message` 尾码）──


@dataclass(frozen=True)
class PlatformErrorInfo:
    """一条官方错误码的稳定含义与"原样重试有没有意义"。"""

    meaning: str
    retryable: bool


PLATFORM_ERROR_CODES: Final[dict[int, PlatformErrorInfo]] = {
    1000: PlatformErrorInfo("未知错误/系统默认错误", True),
    1001: PlatformErrorInfo("请求超时", True),
    1002: PlatformErrorInfo("请求频率超限", True),
    1004: PlatformErrorInfo("未授权/Token 不匹配/Cookie 缺失", False),
    1008: PlatformErrorInfo("余额不足", False),
    # 1013 在 errorcode 页没有单列，但上传/删除接口的 `base_resp` 枚举里明确写着
    # "1013, 服务内部错误"（实读）。
    1013: PlatformErrorInfo("服务内部错误", True),
    1024: PlatformErrorInfo("内部错误", True),
    1026: PlatformErrorInfo("输入内容涉敏", False),
    1027: PlatformErrorInfo("输出内容涉敏", False),
    1033: PlatformErrorInfo("系统错误/下游服务错误", True),
    1039: PlatformErrorInfo("Token 限制", True),
    1041: PlatformErrorInfo("连接数限制", False),
    1042: PlatformErrorInfo("不可见字符比例超限/非法字符超过 10%", False),
    1043: PlatformErrorInfo("ASR 相似度检查失败", False),
    1044: PlatformErrorInfo("音色克隆提示词相似度检查失败", False),
    2013: PlatformErrorInfo("参数错误", False),
    20132: PlatformErrorInfo("语音克隆样本或 voice_id 参数错误", False),
    2037: PlatformErrorInfo("语音时长不符合要求(太长或太短)", False),
    2038: PlatformErrorInfo("用户语音克隆功能被禁用", False),
    2039: PlatformErrorInfo("语音克隆 voice_id 重复", False),
    2042: PlatformErrorInfo("无权访问该 voice_id", False),
    2045: PlatformErrorInfo("请求频率增长超限", True),
    2048: PlatformErrorInfo("语音克隆提示音频太长", False),
    2049: PlatformErrorInfo("无效的 API Key", False),
    2056: PlatformErrorInfo("超出 M Plan 资源限制", True),
}


def platform_error_info(code: int) -> PlatformErrorInfo | None:
    """查表；**表外码（含 2061）回 `None`**——调用方按"未知、不可重试"处理。"""
    return PLATFORM_ERROR_CODES.get(code)


__all__: list[str] = [
    "DEFAULT_PLATFORM_BASE_URL",
    "DEPRECATED_PLATFORM_BASE_URL",
    "PLATFORM_ERROR_CODES",
    "PlatformErrorInfo",
    "platform_error_info",
]
