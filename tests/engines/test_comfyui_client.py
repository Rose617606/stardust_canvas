r"""ComfyUI 客户端（`src/engines/comfyui_client.py`）——契约测试。

## 硬规矩：一个真网络请求都不发

全部走 `httpx.MockTransport`：**不监听真端口、不碰 6006 / 8188 / 8002、不碰任何云端**。
`MockTransport` 的 handler 就是本文件的"服务端"，每条用例自己写它怎么回话，
顺带把收到的请求记下来供断言。

## 期望值

下面每一条用例钉的都是 `ComfyUIClient` 对外可观测的契约：请求方法与路径、
请求体形状、响应解析出的状态／错误正文／产物清单、异常类型与状态码、日志文本，
以及轮询的节奏与停止条件。期望值写在用例里；实现侧的常量与分支在
`src/engines/comfyui_client.py`。
"""

from __future__ import annotations

import inspect
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from engines.comfyui_client import (
    API_PREFIX,
    BASE_URL_ENV_VAR,
    DEFAULT_BASE_URL,
    DEFAULT_HTTP_TIMEOUT_SECONDS,
    DEFAULT_POLL_TIMEOUT_SECONDS,
    OUTPUT_MEDIA_KEYS,
    QUEUE_GONE_CONFIRM_POLLS,
    QUEUE_PROBE_AFTER_MISSING_POLLS,
    ComfyUIClient,
    ComfyUIClientError,
    ComfyUIFilenameError,
    ComfyUIHTTPError,
    ComfyUITaskGoneError,
    ComfyUITimeoutError,
    GenerationState,
    OutputFile,
    UploadedFile,
)
from engines.proxy_policy import (
    ENV_HTTP_PROXY_UPPER,
    LOOPBACK_NO_PROXY_ENTRIES,
    MOUNT_PATTERN_HTTP,
    MOUNT_PATTERN_HTTPS,
)


# ── 夹具 ────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _clear_comfyui_base_url_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """用例开始前清空 `COMFYUI_BASE_URL`：同进程别的用例可能直接写过 os.environ。

    Why 全局清理：`comfyui_backend.manager` 采纳已运行实例时会把 env 指向
    `18188`（直接写 os.environ，monkeypatch 撤不回）。本文件所有「缺省基址」
    断言都按 env 判定，被污染时假红成 `18188 != 6006`。用例内部自己 setenv
    的场景不受影响（它们在 setup 之后才设置）。
    """
    monkeypatch.delenv(BASE_URL_ENV_VAR, raising=False)


@pytest.fixture
async def make_client():
    """造一个**只连 MockTransport** 的客户端，并交出它收到的请求清单。

    Why 交出请求清单而不是在 handler 里直接 assert：
    `httpx.MockTransport` 的 handler 抛出的异常会被 httpx 包成 `TransportError`，
    断言失败会变成"网络错"的假象。记录 + 事后断言，失败信息才是断言本身。
    """
    opened: list[httpx.AsyncClient] = []

    def _make(
        handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any
    ) -> tuple[ComfyUIClient, list[httpx.Request]]:
        requests: list[httpx.Request] = []

        def _recording(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return handler(request)

        http = httpx.AsyncClient(transport=httpx.MockTransport(_recording))
        opened.append(http)
        return ComfyUIClient(http=http, **kwargs), requests

    yield _make
    for http in opened:
        await http.aclose()


def _ok(payload: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json=payload)


def _text_response(status_code: int, body: str) -> httpx.Response:
    return httpx.Response(status_code, text=body)


# ── 1. 构造与解析 ───────────────────────────────────────────────────────


async def test_裸路径前缀是空串_默认基址是6006(make_client) -> None:
    """这里其实是**三件各自独立**的事，别捆成一句：前缀是空串、缺省基址是
    `127.0.0.1:6006`（非上游默认 8188）、基址 env 名是 `COMFYUI_BASE_URL`。

    **裸路径**（不加 `/api`）意味着端点直接拼在基址根上——`test_基址_末尾斜杠被规整掉_不出现双斜杠`
    钉的就是拼接后的 `/prompt`。
    """
    assert API_PREFIX == ""
    assert DEFAULT_BASE_URL == "http://127.0.0.1:6006"
    assert BASE_URL_ENV_VAR == "COMFYUI_BASE_URL"

    client, _ = make_client(lambda request: _ok({"prompt_id": "p"}), base_url=DEFAULT_BASE_URL)
    assert client.base_url == DEFAULT_BASE_URL


async def test_基址_参数优先于env(make_client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(BASE_URL_ENV_VAR, "http://env-host.test:1111")
    client, _ = make_client(lambda request: _ok({"prompt_id": "p"}), base_url="http://arg-host.test:2222")
    assert client.base_url == "http://arg-host.test:2222"


async def test_基址_没参数时读env(make_client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(BASE_URL_ENV_VAR, "http://env-host.test:1111")
    client, _ = make_client(lambda request: _ok({"prompt_id": "p"}))
    assert client.base_url == "http://env-host.test:1111"


async def test_基址_没参数也没env时用默认(make_client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(BASE_URL_ENV_VAR, raising=False)
    client, _ = make_client(lambda request: _ok({"prompt_id": "p"}))
    assert client.base_url == DEFAULT_BASE_URL


async def test_基址_末尾斜杠被规整掉_不出现双斜杠(make_client) -> None:
    """防御性：`base_url` 带尾斜杠是配置里最常见的写法之一，不许拼出 `//prompt`。"""
    client, requests = make_client(
        lambda request: _ok({"prompt_id": "p"}), base_url="http://127.0.0.1:6006/"
    )
    await client.submit({})
    assert requests[0].url.path == "/prompt"


async def test_基址_空串或纯空白回退到默认(make_client, monkeypatch: pytest.MonkeyPatch) -> None:
    """防御性：空串是"没配"而不是"配成空地址"——配成空地址会拼出相对 URL 再炸在别处。"""
    monkeypatch.delenv(BASE_URL_ENV_VAR, raising=False)
    client, _ = make_client(lambda request: _ok({"prompt_id": "p"}), base_url="   ")
    assert client.base_url == DEFAULT_BASE_URL


async def test_client_id_默认取进程内稳定值_可显式覆盖(make_client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(BASE_URL_ENV_VAR, raising=False)
    first, _ = make_client(lambda request: _ok({"prompt_id": "p"}))
    second, _ = make_client(lambda request: _ok({"prompt_id": "p"}))
    assert first.client_id == second.client_id
    assert first.client_id != ""

    third, _ = make_client(lambda request: _ok({"prompt_id": "p"}), client_id="fixed-id")
    assert third.client_id == "fixed-id"


async def test_轮询参数_负数或零超时一律拒绝(
    make_client, caplog: pytest.LogCaptureFixture
) -> None:
    """防御性：负间隔 == 忙等轰炸服务端；零/负超时 == 永远等不到，都是配置事故。

    ★ 两句都断言**先留了日志**（工程规范第 7 条：禁止静默失败）——否则配置事故在现场
    只表现为"某个不相干的调用点炸了"。
    """
    handler = lambda request: _ok({"prompt_id": "p"})  # noqa: E731
    with caplog.at_level(logging.ERROR):
        with pytest.raises(ValueError):
            make_client(handler, poll_interval_seconds=-1.0)
        with pytest.raises(ValueError):
            make_client(handler, poll_timeout_seconds=0.0)
        with pytest.raises(ValueError):
            make_client(handler, poll_timeout_seconds=-5.0)

    logged = [record.getMessage() for record in caplog.records]
    assert any("poll_interval_seconds" in message for message in logged)
    assert any("poll_timeout_seconds" in message for message in logged)


def test_契约类型_状态枚举三值() -> None:
    assert GenerationState.RUNNING == "running"
    assert GenerationState.DONE == "done"
    assert GenerationState.FAILED == "failed"


# ── 2. submit ───────────────────────────────────────────────────────────


async def test_提交成功_拿到prompt_id(make_client) -> None:
    workflow = {"3": {"class_type": "KSampler", "inputs": {"steps": 4}}}

    def handler(request: httpx.Request) -> httpx.Response:
        return _ok({"prompt_id": "p-0001"})

    client, requests = make_client(handler)
    result = await client.submit(workflow)

    assert result.ok is True
    assert result.prompt_id == "p-0001"
    assert result.error is None
    assert result.node_errors is None

    request = requests[0]
    assert request.method == "POST"
    assert request.url.path == "/prompt"
    assert request.url.host == "127.0.0.1"
    assert request.url.port == 6006


async def test_提交体形状_照官方编辑器(make_client) -> None:
    """`{client_id, prompt, extra_data:{comfy_usage_source}}`——提交体就这三个键。

    ★ `extra_pnginfo` 我方**不带**（只存提交格式，没有界面格式可带）。
    """
    workflow = {"3": {"class_type": "KSampler", "inputs": {"steps": 4}}}
    client, requests = make_client(lambda request: _ok({"prompt_id": "p-1"}))
    await client.submit(workflow)

    payload = _json_body(requests[0])
    assert payload["client_id"] == client.client_id
    assert payload["prompt"] == workflow
    assert payload["extra_data"] == {"comfy_usage_source": "comfyui-frontend"}
    assert "extra_pnginfo" not in payload["extra_data"]


async def test_提交_不改写送进去的工作流(make_client) -> None:
    workflow = {"3": {"class_type": "KSampler", "inputs": {"steps": 4}}}
    snapshot = {"3": {"class_type": "KSampler", "inputs": {"steps": 4}}}
    client, _ = make_client(lambda request: _ok({"prompt_id": "p-1"}))
    await client.submit(workflow)
    assert workflow == snapshot


async def test_提交撞400_node_errors原样带出(make_client) -> None:
    """★ "原样" = 一个键不加、一个键不减、不改写：`node_errors` 原样带出。"""
    node_errors: dict[str, Any] = {
        "3": {
            "errors": [
                {
                    "type": "value_not_in_list",
                    "message": "Value not in list",
                    "details": "ckpt_name: 'nope.safetensors' not in ['a.safetensors']",
                    "extra_info": {"input_name": "ckpt_name"},
                }
            ],
            "class_type": "CheckpointLoaderSimple",
            "dependent_outputs": ["9"],
            # ★ 服务端将来新加的键：我方不许丢
            "future_field_we_do_not_know": {"nested": [1, 2, 3]},
        }
    }
    body = {
        "error": {
            "type": "prompt_outputs_failed_validation",
            "message": "Prompt outputs failed validation",
            "details": "",
        },
        "node_errors": node_errors,
        "exec_info": {"queue_remaining": 0},
    }

    client, _ = make_client(lambda request: httpx.Response(400, json=body))
    result = await client.submit({"3": {"class_type": "KSampler", "inputs": {}}})

    assert result.ok is False
    assert result.prompt_id is None
    assert result.error == "Prompt outputs failed validation"
    assert result.node_errors == node_errors
    assert set(result.node_errors or {}) == set(node_errors)
    assert set((result.node_errors or {})["3"]) == set(node_errors["3"])


async def test_提交_200带node_errors也带出(make_client) -> None:
    """200 分支也读 `node_errors`：成功提交但带 `node_errors` 时仍算入队成功，
    但 `node_errors` 本层不许丢掉。

    ★ 本用例钉的是**200 分支也读**这个行为；
    **不是**"服务端确实会这样回"——服务端何时这样返回未核。
    """
    node_errors = {"5": {"errors": [{"type": "x", "message": "y", "details": "z"}]}}
    body = {"prompt_id": "p-9", "node_errors": node_errors}
    client, _ = make_client(lambda request: httpx.Response(200, json=body))
    result = await client.submit({"5": {"class_type": "KSampler", "inputs": {}}})

    assert result.ok is True
    assert result.prompt_id == "p-9"
    assert result.node_errors == node_errors


async def test_提交_200但没prompt_id算失败(make_client) -> None:
    """200 但响应体里没有 `prompt_id` ⇒ 判提交失败，且 `error` 有文案。"""
    client, _ = make_client(lambda request: _ok({"node_errors": {}}))
    result = await client.submit({})

    assert result.ok is False
    assert result.prompt_id is None
    assert result.error


async def test_提交_400但体不是JSON_也要给出错因(make_client) -> None:
    """防御性：网关/隧道挡在前面时回的是 HTML，不是 JSON——不许在这里炸成解析异常。"""
    client, _ = make_client(lambda request: _text_response(400, "<html>bad gateway</html>"))
    result = await client.submit({})

    assert result.ok is False
    assert result.error is not None
    assert "bad gateway" in result.error
    assert result.node_errors is None


async def test_提交_连不上时抛错_不许吞成_ok为假(make_client) -> None:
    """「网络不通」与「服务端判你提交不合法」是**两回事**，不许揉成一个 `ok=False`。

    揉进去的后果：上层看到 `ok=False` 会去读 `node_errors` 找图的问题，
    而真正的原因（隧道掉了 / 实例关机了）只剩下一个字符串。
    """

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client, _ = make_client(handler)
    with pytest.raises(httpx.ConnectError):
        await client.submit({})


async def test_提交_500也要判失败并报状态码(make_client) -> None:
    client, _ = make_client(lambda request: _text_response(500, "boom"))
    result = await client.submit({})

    assert result.ok is False
    assert "500" in (result.error or "")


# ── 3. poll ─────────────────────────────────────────────────────────────


async def test_轮询_不在history里算还在跑(make_client) -> None:
    client, requests = make_client(lambda request: _ok({}))
    result = await client.poll("p-1")

    assert result.state is GenerationState.RUNNING
    assert result.outputs == ()
    assert result.error is None
    assert requests[0].url.path == "/history/p-1"


async def test_轮询_success算完成(make_client) -> None:
    body = {"p-1": {"status": {"completed": True, "status_str": "success", "messages": []}}}
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert result.state is GenerationState.DONE
    assert result.error is None


async def test_轮询_error算失败_正文取自messages(make_client) -> None:
    """错误正文从 `status.messages` 里那条 `["execution_error", {...}]` 的
    `exception_message` 取；取不到时退回 `status_str`（下一条用例）。
    """
    body = {
        "p-1": {
            "status": {
                "completed": True,
                "status_str": "error",
                "messages": [
                    ["execution_start", {"prompt_id": "p-1"}],
                    [
                        "execution_error",
                        {
                            "prompt_id": "p-1",
                            "node_id": "3",
                            "node_type": "KSampler",
                            "exception_message": "CUDA out of memory",
                            "exception_type": "RuntimeError",
                            "traceback": ["..."],
                        },
                    ],
                ],
            }
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert result.state is GenerationState.FAILED
    assert result.error == "CUDA out of memory"


async def test_轮询_error但取不到正文_退回status_str(make_client) -> None:
    body = {
        "p-1": {
            "status": {
                "completed": True,
                "status_str": "error",
                "messages": [["execution_start", {"prompt_id": "p-1"}]],
            }
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert result.state is GenerationState.FAILED
    assert result.error == "error"


async def test_轮询_completed为真但非success也算失败(make_client) -> None:
    """完成 ≠ 成功：`completed=True` 但 `status_str` 不是 `success` 也算失败。"""
    body = {"p-1": {"status": {"completed": True, "status_str": "cancelled", "messages": []}}}
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert result.state is GenerationState.FAILED
    assert result.error == "cancelled"


async def test_轮询_失败但一个错因都没给_也要有可读文案(make_client) -> None:
    """`FAILED` + `error=None` 到上层就是"失败了，原因：None"——那正是静默失败。"""
    body = {"p-1": {"status": {"completed": True, "messages": []}}}
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert result.state is GenerationState.FAILED
    assert result.error


async def test_轮询_还没completed算还在跑(make_client) -> None:
    body = {"p-1": {"status": {"completed": False, "status_str": "", "messages": []}}}
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert result.state is GenerationState.RUNNING


async def test_轮询_status缺失算还在跑_不炸(make_client) -> None:
    """防御性：判不了就当还在跑——`wait` 有超时兜底，比在这里猜一个状态安全。"""
    client, _ = make_client(lambda request: _ok({"p-1": {"outputs": {}}}))
    result = await client.poll("p-1")

    assert result.state is GenerationState.RUNNING


async def test_轮询_产物展平顺序_先节点id字符串序再数组内序(make_client) -> None:
    """★ 顺序必须稳定：节点 id 按**字符串序**（不是数值序）。"""
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                # 故意用 2、10 两个 id：字符串序 = ("10", "2")，数值序 = ("2", "10")
                "2": {
                    "images": [
                        {"filename": "b1.png", "subfolder": "", "type": "output"},
                        {"filename": "b2.png", "subfolder": "", "type": "output"},
                    ]
                },
                "10": {"images": [{"filename": "a1.png", "subfolder": "", "type": "output"}]},
            },
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert result.state is GenerationState.DONE
    assert [file.filename for file in result.outputs] == ["a1.png", "b1.png", "b2.png"]
    assert all(isinstance(file, OutputFile) for file in result.outputs)


async def test_轮询_同节点内类别次序照服务端键序(make_client) -> None:
    """★ 次序**跟随服务端返回体的键序**，不是那个成员数组的字面序。

    展平遍历的是 outputs 映射本身——服务端 JSON 的**键序**；
    `OUTPUT_MEDIA_KEYS` 那个元组只做成员过滤，是**白名单**，不是排序表
    （对应 `src/engines/comfyui_client.py` 的 `_flatten_outputs`）。

    Why 把 JSON 键序**故意打乱**：声明序与键序在这份返回体里不同，按声明序展平会得到
    另一个清单——这一条就是"跟随键序"的钉子。

    ★ 顺带钉住 `category`（`key` 的第三格 `group`）：它是**界面组名**
    （`images` / `gifs` / …），不是 `outputKind` 映射出来的那个 `image|video|audio`
    ——两者混用会让 digest 的语义错位。
    """
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                "1": {
                    # 故意把键序打乱：键序是 audio→videos→gifs→images，
                    # 而那个成员数组的字面序是 images→videos→gifs→audio
                    "audio": [{"filename": "d.flac", "subfolder": "", "type": "output"}],
                    "videos": [{"filename": "c.mp4", "subfolder": "", "type": "output"}],
                    "gifs": [{"filename": "b.gif", "subfolder": "", "type": "output"}],
                    "images": [{"filename": "a.png", "subfolder": "", "type": "output"}],
                }
            },
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert [file.filename for file in result.outputs] == ["d.flac", "c.mp4", "b.gif", "a.png"]
    assert [file.category for file in result.outputs] == [
        "audio",
        "videos",
        "gifs",
        "images",
    ]


def test_产物成员白名单_五组_顺序不承重() -> None:
    """成员白名单＝**五组**：`images / videos / gifs / audio / files`。

    它只管"收哪些"，**不管先后**——先后由返回体键序定
    （`test_轮询_同节点内类别次序照服务端键序` 钉的就是这一点）。所以这里钉的是**集合**，
    不是元组顺序：本元组的书写顺序只是给人读的，不是承重结构。
    """
    assert set(OUTPUT_MEDIA_KEYS) == {"images", "videos", "gifs", "audio", "files"}


async def test_轮询_第五组files_也收进来(make_client, caplog: pytest.LogCaptureFixture) -> None:
    """白名单的第五组 `files`：少了它时，云端落一份 zip / glb / json 会在展平处被
    整批丢掉（画布上什么都没有，日志里只有一句"未登记的产物类别"）。

    ★ 两半都钉：条目**收进来**（带 `category="files"`，落点 `key` 的第三格要它）、
    且**不再算"未登记类别"**（那条 warning 不该再为 `files` 响）。
    """
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                "1": {
                    "files": [
                        {"filename": "model.glb", "subfolder": "", "type": "output"},
                        {"filename": "meta.json", "subfolder": "extra", "type": "output"},
                    ]
                }
            },
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    with caplog.at_level("WARNING"):
        result = await client.poll("p-1")

    assert [(file.filename, file.category) for file in result.outputs] == [
        ("model.glb", "files"),
        ("meta.json", "files"),
    ]
    assert [record for record in caplog.records if "未登记的产物类别" in record.getMessage()] == []


async def test_轮询_产物带全subfolder与type(make_client) -> None:
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                "1": {"images": [{"filename": "a.png", "subfolder": "sub/dir", "type": "temp"}]}
            },
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert result.outputs[0] == OutputFile(
        filename="a.png",
        subfolder="sub/dir",
        type="temp",
        node_id="1",
        category="images",
    )


async def test_轮询_产物带节点id与界面组名_落点key要的两格(make_client) -> None:
    """`key` 的另两格：`[promptId, executionNodeId, group, …]`——
    `node_id` 是 outputs 那层的**执行节点 id**，`category` 是组名（images/gifs/videos/audio）。

    Why 这两格要一路带到 `OutputFile`：落点的 digest 是拿整个 key 算的——少了它们，
    同一个 prompt 下"两个节点各出一份同名文件"就算出同一个 digest（只能靠"撞车报失败"兜着）。
    数据本来就有（`_flatten_outputs` 手上就是 `node_id` ＋ 组名），别在中途收窄掉。
    """
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                "2": {"images": [{"filename": "a.png", "subfolder": "", "type": "output"}]},
                "10": {"audio": [{"filename": "z.flac", "subfolder": "", "type": "output"}]},
            },
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert [(file.node_id, file.category) for file in result.outputs] == [
        ("10", "audio"),
        ("2", "images"),
    ]


# ── P-88：`images` ＋ `animated` 必须认成视频 ────────────────────────────
#
# `SaveVideo` / `SaveAnimatedWEBP` 一族的 history 形状是
# `{"images": [...], "animated": [true]}`：`images` 里装的是**视频文件**，
# `animated` 只是与 `images` 逐项对齐的**标志**（不是第六类产物）。
# 不映射时 `OutputFile.category` 会停在 `images` ⇒ 视频操作在本地轨
# `_select_outputs` 里选不中 ⇒ 回 201 `{ok:false}`。


async def test_轮询_只有images_保持图片组(make_client) -> None:
    """没有 `animated` 时行为不变：`images` 仍是图片组（不许把视频映射扩散出去）。"""
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                "1": {"images": [{"filename": "a.png", "subfolder": "", "type": "output"}]}
            },
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert [(file.filename, file.category) for file in result.outputs] == [("a.png", "images")]


async def test_轮询_animated_true把images归到视频组(
    make_client, caplog: pytest.LogCaptureFixture
) -> None:
    """P-88 的主案：`images` 里的文件按 `animated: [true]` 归到视频组。

    ★ 两半都钉：文件**收进来**且组名是 `videos`；`animated` 自己**不产生文件**，
    也不再被当成"未登记的产物类别"警告。
    """
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                "1": {
                    "images": [
                        {"filename": "clip_00001_.webm", "subfolder": "", "type": "output"}
                    ],
                    "animated": [True],
                }
            },
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    with caplog.at_level("WARNING"):
        result = await client.poll("p-1")

    assert [(file.filename, file.category) for file in result.outputs] == [
        ("clip_00001_.webm", "videos")
    ]
    assert len(result.outputs) == 1, "`animated` 是标志，不是第六类产物"
    assert [record for record in caplog.records if "animated" in record.getMessage()] == []


async def test_轮询_animated_false保持图片组(make_client) -> None:
    """`animated: [false]` ⇒ 这一份是静态图，组名保持 `images`。"""
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                "1": {
                    "images": [{"filename": "still.png", "subfolder": "", "type": "output"}],
                    "animated": [False],
                }
            },
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert [(file.filename, file.category) for file in result.outputs] == [
        ("still.png", "images")
    ]


async def test_轮询_animated单个布尔_整组同值(make_client) -> None:
    """`animated` 也可能是单个布尔（不是数组）⇒ 整组 `images` 同值。"""
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                "1": {
                    "images": [
                        {"filename": "f1.webm", "subfolder": "", "type": "output"},
                        {"filename": "f2.webm", "subfolder": "", "type": "output"},
                    ],
                    "animated": True,
                }
            },
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert [file.category for file in result.outputs] == ["videos", "videos"]


async def test_轮询_animated长度不齐或非布尔_按能确定的来且留痕(
    make_client, caplog: pytest.LogCaptureFixture
) -> None:
    """边界：`animated` 与 `images` 长度不齐 / 元素不是布尔 ⇒ **不崩**。

    能确定的照映射走；确定不了的按图片处理（保持旧行为），并把异常形状记进日志。
    另外 `animated` 之外的未知键（这里给 `text`）仍要照旧警告——不许被一起吞掉。
    """
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                # 节点 1：animated 比 images 短，且第二项不是布尔
                "1": {
                    "images": [
                        {"filename": "a.webm", "subfolder": "", "type": "output"},
                        {"filename": "b.png", "subfolder": "", "type": "output"},
                        {"filename": "c.png", "subfolder": "", "type": "output"},
                    ],
                    "animated": [True, "yes"],
                    "text": ["hello"],
                },
                # 节点 2：animated 比 images 长
                "2": {
                    "images": [{"filename": "d.png", "subfolder": "", "type": "output"}],
                    "animated": [True, False],
                },
            },
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    with caplog.at_level("WARNING"):
        result = await client.poll("p-1")

    assert [(file.filename, file.category) for file in result.outputs] == [
        ("a.webm", "videos"),
        ("b.png", "images"),
        ("c.png", "images"),
        # 节点 2 的第 2 个标志越界被忽略；第 1 个 `True` 仍然生效。
        ("d.png", "videos"),
    ]
    messages = [record.getMessage() for record in caplog.records]
    assert any("animated" in message for message in messages), "长度不齐/非布尔要留痕"
    # `animated` 之外的未知键照旧警告，且不许把 `animated` 混进"未登记"那句。
    unknown = [message for message in messages if "未登记的产物类别" in message]
    assert unknown, "`text` 这类未知键仍要警告"
    assert all("animated" not in message for message in unknown)


async def test_轮询_既有videos与gifs不受animated影响(make_client) -> None:
    """`animated` 只映射 `images`；既有的 `videos` / `gifs` 组名原样不动。"""
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                "1": {
                    "videos": [{"filename": "a.mp4", "subfolder": "", "type": "output"}],
                    "gifs": [{"filename": "b.gif", "subfolder": "", "type": "output"}],
                    "images": [{"filename": "c.webp", "subfolder": "", "type": "output"}],
                    "animated": [True],
                }
            },
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    result = await client.poll("p-1")

    assert [(file.filename, file.category) for file in result.outputs] == [
        ("a.mp4", "videos"),
        ("b.gif", "gifs"),
        ("c.webp", "videos"),
    ]


async def test_轮询_残次产物条目跳过_不炸也不静默(make_client, caplog: pytest.LogCaptureFixture) -> None:
    """服务端给了缺字段的条目：既不炸，也不当没事（要有日志）。"""
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                "1": {
                    "images": [
                        {"filename": "good.png", "subfolder": "", "type": "output"},
                        {"subfolder": "", "type": "output"},
                        "not-a-mapping",
                    ]
                }
            },
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    with caplog.at_level("WARNING"):
        result = await client.poll("p-1")

    assert [file.filename for file in result.outputs] == ["good.png"]
    assert caplog.records


async def test_轮询_未登记的媒体键要留痕(make_client, caplog: pytest.LogCaptureFixture) -> None:
    """别的媒体键（如 `text`）我方不认——但**不许静默丢**。"""
    body = {
        "p-1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {"1": {"text": ["hello"]}},
        }
    }
    client, _ = make_client(lambda request: _ok(body))
    with caplog.at_level("WARNING"):
        result = await client.poll("p-1")

    assert result.outputs == ()
    assert any("text" in record.getMessage() for record in caplog.records)


async def test_轮询_非2xx_抛错带状态码与正文片段(make_client) -> None:
    """★ 非 2xx **不许**悄悄判成 `RUNNING`。

    判成 RUNNING 的后果不是"多等一会儿"：`wait` 会一路空转到 `poll_timeout_seconds`，
    最后抛一句"等超时了"，而真正的原因（隧道掉了 / 实例关机了）一个字节都没留下
    ——那正是"静默失败"的形状。

    Why 与 submit 的处理不同：submit 有 `SubmitResult` 可折（服务端"判你提交不合法"
    是**业务结论**，折进 `ok=False` 是对的）；poll 这里没有可折的语义，只有抛。
    """
    client, _ = make_client(lambda request: _text_response(503, "<html>tunnel down</html>"))

    with pytest.raises(ComfyUIHTTPError) as exc_info:
        await client.poll("p-1")

    assert exc_info.value.status_code == 503
    assert "tunnel down" in exc_info.value.body_snippet


# ── 4. download ─────────────────────────────────────────────────────────


async def test_取货_二进制逐字节一致_且带三个查询参数(make_client) -> None:
    payload = bytes(range(256)) * 4

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload)

    client, requests = make_client(handler)
    file = OutputFile(
        filename="a.mp4", subfolder="sub/dir", type="output", node_id="1", category="videos"
    )
    got = await client.download(file)

    assert got == payload

    request = requests[0]
    assert request.method == "GET"
    assert request.url.path == "/view"
    assert request.url.params["filename"] == "a.mp4"
    assert request.url.params["subfolder"] == "sub/dir"
    assert request.url.params["type"] == "output"


async def test_取货_非2xx_抛错带状态码与正文片段(make_client) -> None:
    client, _ = make_client(lambda request: _text_response(404, "file not found"))
    file = OutputFile(
        filename="missing.png", subfolder="", type="output", node_id="1", category="images"
    )

    with pytest.raises(ComfyUIHTTPError) as exc_info:
        await client.download(file)

    assert exc_info.value.status_code == 404
    assert "file not found" in exc_info.value.body_snippet
    assert isinstance(exc_info.value, ComfyUIClientError)


async def test_取货_500也抛(make_client) -> None:
    client, _ = make_client(lambda request: _text_response(500, "internal"))
    with pytest.raises(ComfyUIHTTPError):
        await client.download(
            OutputFile(
                filename="a.png", subfolder="", type="output", node_id="1", category="images"
            )
        )


# ── 5. upload_image ─────────────────────────────────────────────────────


async def test_传图_成功回执_且请求带MIME(make_client, tmp_path: Path) -> None:
    """★ 不带 MIME 云端回 400——所以断言 part 里真有 `Content-Type`。

    `overwrite` 取 `"true"` 是**我方自定**，详见 `src/engines/comfyui_client.py` 里
    `FIELD_OVERWRITE` 上的注释。"""
    source = tmp_path / "frame.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    def handler(request: httpx.Request) -> httpx.Response:
        return _ok({"name": "frame.png", "subfolder": "", "type": "input"})

    client, requests = make_client(handler)
    uploaded = await client.upload_image(source)

    assert uploaded == UploadedFile(name="frame.png", subfolder="", type="input")

    request = requests[0]
    assert request.method == "POST"
    assert request.url.path == "/upload/image"

    body = request.content
    assert b'name="image"' in body
    assert b"frame.png" in body
    # ★ 断言文件 part 自己带了 Content-Type（MIME 那条的判别格）
    assert b"Content-Type: image/png" in body
    assert b'name="overwrite"' in body
    assert b"true" in body


async def test_传图_filename参数覆盖_并用它猜MIME(make_client, tmp_path: Path) -> None:
    source = tmp_path / "local_name.dat"
    source.write_bytes(b"jpeg-bytes")

    def handler(request: httpx.Request) -> httpx.Response:
        return _ok({"name": "sent.jpg", "subfolder": "", "type": "input"})

    client, requests = make_client(handler)
    uploaded = await client.upload_image(source, filename="sent.jpg")

    assert uploaded.name == "sent.jpg"
    assert b"sent.jpg" in requests[0].content
    assert b"Content-Type: image/jpeg" in requests[0].content


async def test_传图_非ASCII文件名_抛错且不发请求(make_client, tmp_path: Path) -> None:
    """★ 非 ASCII 文件名（`黑金高级`）会在传输中变成乱码（如 `�ڽ�߼�`）。

    判据是**一个请求都不发**——不是"发了但改名糊弄过去"。
    """
    source = tmp_path / "黑金高级.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    client, requests = make_client(lambda request: _ok({"name": "x", "subfolder": "", "type": "input"}))

    with pytest.raises(ComfyUIFilenameError) as exc_info:
        await client.upload_image(source)

    assert "ASCII" in str(exc_info.value)
    assert requests == []


async def test_传图_filename参数非ASCII也抛(make_client, tmp_path: Path) -> None:
    source = tmp_path / "ok.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    client, requests = make_client(lambda request: _ok({"name": "x", "subfolder": "", "type": "input"}))

    with pytest.raises(ComfyUIFilenameError):
        await client.upload_image(source, filename="中文.png")

    assert requests == []


async def test_传图_文件名空_抛错(make_client, tmp_path: Path) -> None:
    source = tmp_path / "ok.png"
    source.write_bytes(b"x")
    client, requests = make_client(lambda request: _ok({"name": "x", "subfolder": "", "type": "input"}))

    with pytest.raises(ComfyUIFilenameError):
        await client.upload_image(source, filename="")

    assert requests == []


async def test_传图_路径不存在_抛错(make_client, tmp_path: Path) -> None:
    client, requests = make_client(lambda request: _ok({"name": "x", "subfolder": "", "type": "input"}))

    with pytest.raises(OSError):
        await client.upload_image(tmp_path / "nope.png")

    assert requests == []


async def test_传图_非2xx_抛错(make_client, tmp_path: Path) -> None:
    source = tmp_path / "frame.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    client, _ = make_client(lambda request: _text_response(400, "bad upload"))

    with pytest.raises(ComfyUIHTTPError) as exc_info:
        await client.upload_image(source)

    assert exc_info.value.status_code == 400


async def test_传图_回执缺name_抛错(make_client, tmp_path: Path) -> None:
    """防御性：回执里没有 `name` ＝ 没说清"到底存成什么了"。

    Why 不拿个空串糊过去：`UploadedFile.name` 是后续引用素材的**唯一把手**
    （参考图靠文件名被引用），一个空名字到下游就是"找不到图"，
    而且错会炸在离这里很远的地方。
    """
    source = tmp_path / "frame.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    client, _ = make_client(lambda request: _ok({"subfolder": "", "type": "input"}))

    with pytest.raises(ComfyUIClientError):
        await client.upload_image(source)


async def test_传图_回执缺subfolder或type_抛错(make_client, tmp_path: Path) -> None:
    """防御性：`subfolder` / `type` 就是 `/view` 的查询参数。

    少一个，后续取货拼出来的 URL 就取不回这份文件——宁可在这里响亮地拒掉。
    """
    source = tmp_path / "frame.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    client, _ = make_client(lambda request: _ok({"name": "frame.png", "type": "input"}))

    with pytest.raises(ComfyUIClientError):
        await client.upload_image(source)


async def test_传图_认不出扩展名_兜底MIME并告警(
    make_client, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """★ 兜底那一格：认不出扩展名时**仍然带一个 MIME + 打警告**，不许静默。

    带一个的理由：不给 MIME 必被回 400。至于"显式写这个兜底值会不会同样被拒"——
    **那是推断、未实测**（见 `FALLBACK_CONTENT_TYPE` 上的标注）。
    """
    source = tmp_path / "frame.zzz"
    source.write_bytes(b"bytes")

    def handler(request: httpx.Request) -> httpx.Response:
        return _ok({"name": "frame.zzz", "subfolder": "", "type": "input"})

    client, requests = make_client(handler)
    with caplog.at_level("WARNING"):
        uploaded = await client.upload_image(source)

    assert uploaded.name == "frame.zzz"
    # ★ 这两个字面值**故意写死**，不引用 `FALLBACK_CONTENT_TYPE`：
    # 它是发给真服务端的**协议常量**，而且是个**未实测的推断**（见 src 上那处标注）
    # ——用例拿常量自指的话，把常量的值改坏（如改成 `application/x-unknown`）
    # 测试照样全绿，等于一格都没钉住。这里钉的就是"发出去的到底是什么字节"。
    assert b"Content-Type: application/octet-stream" in requests[0].content
    assert any(
        "application/octet-stream" in record.getMessage() for record in caplog.records
    )


# ── 6. wait ─────────────────────────────────────────────────────────────


async def test_等待_先跑两次再完成(make_client) -> None:
    """★ 用 MockTransport 计数：RUNNING → RUNNING → DONE，第三次才收手。"""
    replies: list[httpx.Response] = [
        _ok({}),
        _ok({"p-1": {"status": {"completed": False, "status_str": "", "messages": []}}}),
        _ok(
            {
                "p-1": {
                    "status": {"completed": True, "status_str": "success", "messages": []},
                    "outputs": {"1": {"images": [{"filename": "done.png", "subfolder": "", "type": "output"}]}},
                }
            }
        ),
    ]
    seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(1)
        return replies.pop(0)

    client, requests = make_client(handler, poll_interval_seconds=0.001, poll_timeout_seconds=30.0)
    result = await client.wait("p-1")

    assert result.state is GenerationState.DONE
    assert [file.filename for file in result.outputs] == ["done.png"]
    assert len(requests) == 3
    assert all(request.url.path == "/history/p-1" for request in requests)


async def test_等待_失败态直接返回不等满(make_client) -> None:
    body = {"p-1": {"status": {"completed": True, "status_str": "error", "messages": []}}}
    client, requests = make_client(
        lambda request: _ok(body), poll_interval_seconds=0.001, poll_timeout_seconds=30.0
    )
    result = await client.wait("p-1")

    assert result.state is GenerationState.FAILED
    assert len(requests) == 1


async def test_等待_超时抛错(make_client) -> None:
    client, requests = make_client(
        lambda request: _ok({}), poll_interval_seconds=0.01, poll_timeout_seconds=0.05
    )

    with pytest.raises(ComfyUITimeoutError) as exc_info:
        await client.wait("p-1")

    assert "p-1" in str(exc_info.value)
    assert isinstance(exc_info.value, ComfyUIClientError)
    assert len(requests) >= 1


def test_等待_缺省上限是六小时() -> None:
    """等待上限的**缺省值**是 6 小时（21600 秒）。

    Why 是这一格：产线建客户端是**无参**调用（`src/server/app.py` 的 `create_app` 的 `ComfyUIClient()`）
    ——缺省值就是产线值；还是 1 小时的话，"跑得比 1 小时长的活"必然落进超时那一格。
    """
    assert DEFAULT_POLL_TIMEOUT_SECONDS == 21600.0
    default = inspect.signature(ComfyUIClient.__init__).parameters[
        "poll_timeout_seconds"
    ].default
    assert default == DEFAULT_POLL_TIMEOUT_SECONDS


async def test_等待_单次轮询失败不中止_继续等到出活(
    make_client, caplog: pytest.LogCaptureFixture
) -> None:
    """★ 本地 ComfyUI 回一次 5xx ＝"这一次问不到"，**不是**"这活没了"——记一条
    warning、接着轮询（一次失败就整体放弃是比超时更常见的那条病）。"""
    replies: list[httpx.Response] = [
        _text_response(500, "<html>502 bad gateway</html>"),
        _ok({"p-1": {"status": {"completed": False, "status_str": "", "messages": []}}}),
        _ok(
            {
                "p-1": {
                    "status": {"completed": True, "status_str": "success", "messages": []},
                    "outputs": {
                        "1": {"images": [{"filename": "done.png", "subfolder": "", "type": "output"}]}
                    },
                }
            }
        ),
    ]
    seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(1)
        return replies.pop(0)

    client, _ = make_client(
        handler, poll_interval_seconds=0.001, poll_timeout_seconds=30.0
    )
    with caplog.at_level(logging.WARNING):
        result = await client.wait("p-1")

    assert result.state is GenerationState.DONE
    assert [file.filename for file in result.outputs] == ["done.png"]
    assert len(seen) == 3  # 500 那一次没有把等待判死：接着问了第二次、第三次
    assert any(
        record.levelname == "WARNING" and "p-1" in record.getMessage()
        for record in caplog.records
    )


async def test_等待_传输错也不中止(make_client) -> None:
    """传输层抖一下（连不上 / 读超时）与 5xx 同一处置：**接着轮询**。
    ——它们都落进那张宽网，单次都不许把整次等待判死（非预期异常那一条同此处置）。"""
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ReadTimeout("读超时（本件摆的）")
        return _ok(
            {
                "p-1": {
                    "status": {"completed": True, "status_str": "success", "messages": []},
                }
            }
        )

    client, _ = make_client(
        handler, poll_interval_seconds=0.001, poll_timeout_seconds=30.0
    )
    result = await client.wait("p-1")

    assert result.state is GenerationState.DONE
    assert len(calls) == 2


async def test_等待_一直问不到也走到死线_抛超时(make_client) -> None:
    """"失败不中止" ≠ "永远等"：死线照旧——失败的那几次照样计进轮询次数、
    照样在死线上抛（失败只改变"这一次的读法"，不改变"最长等多久"）。"""
    client, requests = make_client(
        lambda request: _text_response(503, "down"),
        poll_interval_seconds=0.001,
        poll_timeout_seconds=0.02,
    )

    with pytest.raises(ComfyUITimeoutError) as exc_info:
        await client.wait("p-1")

    assert "p-1" in str(exc_info.value)
    assert "问不到" in str(exc_info.value)
    assert len(requests) >= 1


async def test_等待_非预期异常也不中止_宽网捕获(make_client) -> None:
    """★ 这张网是**宽的**，且「宽网 ＋ 记 warning 继续」是**配套的一整个行为**：
    捕获**一切** `Exception`（含程序错误），一律记一条 warning 后接着轮询。

    ⚠ **唯一例外的格（登记）**：`Exception` 之外的 `BaseException`
    （`KeyboardInterrupt` / `SystemExit` / asyncio 的 `CancelledError`）**照旧穿出去**。
    JS 的 `catch` 没有"带内取消"这个形态——Python 的取消靠 `CancelledError`
    （`BaseException` 子类）传递，吞掉它这个协程就**不可取消**（关服务时会挂住）。
    """
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            # 程序错误（宽网照样兜住的那一类）：不是客户端判定、也不是传输层
            raise RuntimeError("本件摆的非预期异常")
        return _ok(
            {
                "p-1": {
                    "status": {"completed": True, "status_str": "success", "messages": []},
                }
            }
        )

    client, _ = make_client(
        handler, poll_interval_seconds=0.001, poll_timeout_seconds=30.0
    )
    result = await client.wait("p-1")

    assert result.state is GenerationState.DONE
    assert len(calls) == 2  # 第一次那个程序错误没有把这次等待判死


# ── 6b. P-456：任务被外部终止 ⇒ 查不到就收手 ───────────────────────────
#
# 症状（2026-11-07 现场）：重绘任务在 ComfyUI 侧被手动杀掉后，`/history/<id>` 恒空，
# 本客户端按 5s 一路问到 6 小时（39 分钟 412 次仍未停）。
#
# 判据：history 无记录时再打 `GET /queue`，`queue_running`／`queue_pending` 任一处
# 有它 ⇒ 还在跑；**两边都没有 ⇒ `failed`「已丢失」**。本客户端此前只实现了 4/5 条
# 端点（队列那格省掉），所以「任务已不在」这一格根本判不出来。
#
# 产品口径：不拿"单次查不到"当丢失（ComfyUI 抖一下／回一次 5xx 是常态，宽网照旧），
# 而是**连续 N 次**都查不到才收手；收手必须响亮
# （抛 `ComfyUITaskGoneError`，由引擎落终态并清账，见 `comfyui_engine`）。


async def test_等待_history与queue都查不到_判任务已不在并停止轮询(make_client) -> None:
    """P-456 本体：`/history` 恒空 ＋ `/queue` 也没有 ⇒ 收手，不是问到 6 小时。"""
    history_paths: list[str] = []
    queue_calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/queue":
            queue_calls.append(1)
            return _ok({"queue_running": [], "queue_pending": []})
        history_paths.append(request.url.path)
        return _ok({})

    client, _ = make_client(
        handler, poll_interval_seconds=0.001, poll_timeout_seconds=5.0
    )

    with pytest.raises(ComfyUITaskGoneError) as exc_info:
        await client.wait("p-1")

    assert "p-1" in str(exc_info.value)
    assert "已不在" in str(exc_info.value)
    # ★ 有界：3 次空 history 后开始探队列，连续 2 次不在 ⇒ 收手（不是问到死线）。
    assert len(history_paths) == (
        QUEUE_PROBE_AFTER_MISSING_POLLS + QUEUE_GONE_CONFIRM_POLLS - 1
    )
    assert len(queue_calls) == QUEUE_GONE_CONFIRM_POLLS
    assert all(path == "/history/p-1" for path in history_paths)


async def test_等待_history为空但queue里还在_继续等不误判(make_client) -> None:
    """队列里还找得到 ⇒ **绝不**判丢失（排队中/正在跑都是这一格）。"""
    history_calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/queue":
            return _ok(
                {
                    "queue_running": [[0, "p-1", {}, {}, []]],
                    "queue_pending": [],
                }
            )
        history_calls.append(1)
        if len(history_calls) <= QUEUE_PROBE_AFTER_MISSING_POLLS + 1:
            return _ok({})
        return _ok(
            {
                "p-1": {
                    "status": {"completed": True, "status_str": "success", "messages": []},
                }
            }
        )

    client, _ = make_client(
        handler, poll_interval_seconds=0.001, poll_timeout_seconds=5.0
    )
    result = await client.wait("p-1")

    assert result.state is GenerationState.DONE
    assert len(history_calls) == QUEUE_PROBE_AFTER_MISSING_POLLS + 2


async def test_等待_查队列失败不判丢失_继续等(
    make_client, caplog: pytest.LogCaptureFixture
) -> None:
    """`/queue` 自己坏了（500）＝这一次判不了，**不许**当成"任务没了"。

    与"单次轮询失败不中止"同一条宽网：保守侧是"继续等"，不是"提前判死"。
    """
    history_calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/queue":
            return _text_response(500, "queue exploded")
        history_calls.append(1)
        if len(history_calls) <= QUEUE_PROBE_AFTER_MISSING_POLLS + 2:
            return _ok({})
        return _ok(
            {
                "p-1": {
                    "status": {"completed": True, "status_str": "success", "messages": []},
                }
            }
        )

    client, _ = make_client(
        handler, poll_interval_seconds=0.001, poll_timeout_seconds=5.0
    )
    with caplog.at_level(logging.WARNING):
        result = await client.wait("p-1")

    assert result.state is GenerationState.DONE
    assert any(
        record.levelname == "WARNING" and "查队列" in record.getMessage()
        for record in caplog.records
    )


async def test_等待_history有条目在跑_不查queue(make_client) -> None:
    """history 有条目（`completed:false`）＝任务确实在跑，**不必**再打 `/queue`。

    Why 要钉：每拍多打一发 `/queue` 不只是浪费——(1) 会让"已出结果但状态还没写全"
    的窗口被误读；(2) 正常的长时间任务会平白多一倍请求。
    """
    queue_calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/queue":
            queue_calls.append(1)
            return _ok({"queue_running": [], "queue_pending": []})
        return _ok(
            {
                "p-1": {
                    "status": {"completed": False, "status_str": "", "messages": []},
                }
            }
        )

    client, _ = make_client(
        handler, poll_interval_seconds=0.001, poll_timeout_seconds=0.02
    )
    with pytest.raises(ComfyUITimeoutError):
        await client.wait("p-1")

    assert queue_calls == []


async def test_查队列_pending里的任务也算还在(make_client) -> None:
    """`queue_pending` 里搜到同样算"还在"。"""
    client, requests = make_client(
        lambda request: _ok(
            {
                "queue_running": [],
                "queue_pending": [[0, "p-1", {}, {}, []]],
            }
        )
    )

    assert await client.queue_contains("p-1") is True
    assert [request.url.path for request in requests] == ["/queue"]


async def test_查队列_形状不认识就抛错_不冒充丢失(make_client) -> None:
    """两个键都不在（形状不认识）⇒ 抛错交给宽网，**不许**回 `False` 判丢失。"""
    client, _ = make_client(lambda request: _ok({}))

    with pytest.raises(ComfyUIClientError):
        await client.queue_contains("p-1")


async def test_查队列_局部坏形状也抛错_不冒充丢失(make_client) -> None:
    """一格是数组、另一格不是 ⇒ **同样判不了**（不能"跳过坏的那格"再回 False）。

    缺口：`queue_pending` 是字符串时，它里面有没有这个 id **根本不知道**；
    拿"没看懂"当"没有"会落终态丢任务。保守侧是抛错，由 `wait` 的宽网继续等。
    """
    client, _ = make_client(
        lambda request: _ok({"queue_running": [], "queue_pending": "not-a-list"})
    )

    with pytest.raises(ComfyUIClientError):
        await client.queue_contains("p-1")


async def test_等待_连续计数被打断就重来_交替序列(make_client) -> None:
    """交替序列：两个计数都是**连续**的，不是累计。

    剧本：missing×3 → 队空(confirm=1) → **队里还在**(confirm 清零) → 队空(confirm=1)
    → **一次 poll 失败**(两个计数都清零) → missing×3 → 队空(confirm=1) → 队空(confirm=2)
    ⇒ 收手。若把"活着一次"或"失败一次"当成累计，队列会被提前问完、早于第 10 拍判 Lost
    ——两边的次数断言就会红。
    """
    history_actions = [
        "missing",
        "missing",
        "missing",  # 第 3 拍开始探队列
        "missing",  # 队里还在 ⇒ confirm 清零
        "missing",  # confirm=1
        "fail",  # 传输失败 ⇒ 两个计数清零
        "missing",
        "missing",
        "missing",  # 重新数到 3，confirm=1
        "missing",  # confirm=2 ⇒ 收手
    ]
    queue_actions = ["empty", "alive", "empty", "empty", "empty"]
    history_calls: list[int] = []
    queue_calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/queue":
            queue_calls.append(1)
            action = queue_actions.pop(0) if queue_actions else "empty"
            if action == "alive":
                return _ok(
                    {"queue_running": [[0, "p-1", {}, {}, []]], "queue_pending": []}
                )
            return _ok({"queue_running": [], "queue_pending": []})
        history_calls.append(1)
        action = history_actions.pop(0) if history_actions else "missing"
        if action == "fail":
            return _text_response(500, "transient")
        return _ok({})

    client, _ = make_client(
        handler, poll_interval_seconds=0.001, poll_timeout_seconds=5.0
    )

    with pytest.raises(ComfyUITaskGoneError):
        await client.wait("p-1")

    assert len(history_calls) == 10
    assert len(queue_calls) == 5


async def test_等待_history有条目时_两处连续计数一起清零再从头数(make_client) -> None:
    """P-456：`history_present=True` 分支必须把 missing 与 queue-gone 两个计数**一起清零**。

    一次 present 同时打断两条连续链，才是"任务确实在"的完整证据：
    - 只清 missing、不清 queue-gone ⇒ history 7 次、queue 2 次；
    - 只清 queue-gone、不清 missing ⇒ history 6 次、queue 3 次；
    - 两处都不清 ⇒ history 5 次、queue 2 次；
    - 两处都清 ⇒ 本用例钉的 history 8 次、queue 3 次。

    present 的条目未完成（`completed=False`、`status_str=""`）⇒ RUNNING 且
    `history_present=True`；队列恒空。请求序列应为 `HHHQHHHHQHQ`：第 3 拍 missing 后
    首次探队列；present 后两计数归零、重新数满 3 拍才再探；第 8 拍第二次 queue-empty
    触发 `ComfyUITaskGoneError`。
    """
    history_actions = [
        "missing",
        "missing",
        "missing",  # 第 3 拍后第一次探队列（confirm=1）
        "present",  # 有条目 ⇒ 两个连续计数一起清零
        "missing",
        "missing",
        "missing",  # 重新数满 3 拍，第二次探队列（confirm=1）
        "missing",  # 第三次探队列（confirm=2）⇒ 收手
    ]
    history_calls: list[int] = []
    queue_calls: list[int] = []
    request_marks: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/queue":
            queue_calls.append(1)
            request_marks.append("Q")
            return _ok({"queue_running": [], "queue_pending": []})
        history_calls.append(1)
        request_marks.append("H")
        action = history_actions.pop(0) if history_actions else "missing"
        if action == "present":
            return _ok(
                {
                    "p-1": {
                        "status": {
                            "completed": False,
                            "status_str": "",
                            "messages": [],
                        }
                    }
                }
            )
        return _ok({})

    client, _ = make_client(
        handler, poll_interval_seconds=0.001, poll_timeout_seconds=5.0
    )

    with pytest.raises(ComfyUITaskGoneError) as excinfo:
        await client.wait("p-1")

    assert "已不在" in str(excinfo.value)
    assert len(history_calls) == 8
    assert len(queue_calls) == 3
    assert "".join(request_marks) == "HHHQHHHHQHQ"


# ── 7. interrupt ────────────────────────────────────────────────────────


async def test_叫停_带id发prompt_id_body(make_client) -> None:
    client, requests = make_client(lambda request: httpx.Response(200, json={}))
    await client.interrupt("p-1")

    request = requests[0]
    assert request.method == "POST"
    assert request.url.path == "/interrupt"
    assert _json_body(request) == {"prompt_id": "p-1"}


async def test_叫停_不带id发空body(make_client) -> None:
    """无 id 时**无 body**（＝清空队列）。"""
    client, requests = make_client(lambda request: httpx.Response(200, json={}))
    await client.interrupt()

    assert requests[0].content == b""


async def test_叫停_非2xx抛错(make_client) -> None:
    client, _ = make_client(lambda request: _text_response(500, "nope"))
    with pytest.raises(ComfyUIHTTPError):
        await client.interrupt("p-1")


# ── 8. 生命周期 ──────────────────────────────────────────────────────────


async def test_自建http客户端_aclose可重复调用() -> None:
    """注入的 http 归调用方管；自建的归我方管。`aclose` 幂等（重复关不炸）。

    ★ 惰性建之后多出来的那一格：**一次请求都没发过**时 `aclose()` 也得安静地过
    ——没有东西可关，不炸、也不假装关了谁。
    """
    client = ComfyUIClient()
    await client.aclose()
    await client.aclose()


async def test_自建http客户端_惰性建_第一次真发请求才建(monkeypatch: pytest.MonkeyPatch) -> None:
    """★ 构造**不建**、第一次真发请求才建、建过就记住（建的时候照旧带那个超时）。

    Why 惰性：`httpx.AsyncClient(verify=True)` 构造时要建一次 SSL 上下文，是实打实的
    开销；而 `create_app`（`src/server/app.py` 的 `create_app`）每次调用都造一个
    `ComfyUIClient`，构造期就建会把整棵测试树拖慢。

    钉法：把 `httpx.AsyncClient` 换成计数工厂（**返回的仍是真 AsyncClient**，只把传输层
    换成 `MockTransport`——不监听任何真端口）。
    """
    built: list[httpx.AsyncClient] = []
    real_async_client = httpx.AsyncClient

    def _spy(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        client = real_async_client(
            *args,
            transport=httpx.MockTransport(lambda request: _ok({"prompt_id": "p-1"})),
            **kwargs,
        )
        built.append(client)
        return client

    monkeypatch.setattr(httpx, "AsyncClient", _spy)
    client = ComfyUIClient()

    assert built == []  # 构造期一个都不建

    await client.submit({"1": {}})
    assert len(built) == 1  # 第一次真发请求 → 建
    assert built[0].timeout.read == DEFAULT_HTTP_TIMEOUT_SECONDS  # 建时照旧带那个超时

    await client.submit({"1": {}})
    assert len(built) == 1  # 第二次照用那一份（不是每请求一份）

    await client.aclose()
    assert built[0].is_closed  # 自建的那一份真的关掉了


async def test_注入的http客户端_aclose不去关它(make_client) -> None:
    """注入点的所有权必须是"谁的谁管"——关掉调用方的 client 是灾难性的副作用。"""
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: _ok({})))
    client = ComfyUIClient(http=http)
    await client.aclose()
    try:
        assert not http.is_closed
    finally:
        await http.aclose()


# ── 9. 出网代理（**只从环境变量取 ＋ 回环一律豁免**）────────────────────
#
# 三条规则：回环三格（`127.0.0.1` / `localhost` / `[::1]`）一律豁免；豁免集合＝
# env `NO_PROXY` 并上回环三格；只有 env 里配了代理那条路才装代理，httpx 自带的
# env／注册表读取关掉（`trust_env=False`）。
# 本机的现场：注册表里那个代理是 `http://127.0.0.1:10808`（`getproxies()` 实读），
# 而它连着的时候正好会把"没连上"伪装成"营业性拒绝"。

#: 与代理有关的 env 名字，一个都不许漏（漏一个测试就随机器串味）。
_PROXY_ENV_NAMES = (
    "HTTP_PROXY",
    "http_proxy",
    "HTTPS_PROXY",
    "https_proxy",
    "ALL_PROXY",
    "all_proxy",
    "NO_PROXY",
    "no_proxy",
    "STARDUST_NETWORK_PROXY_MODE",
)


#: 回环三格该长成的 mounts 键（手写一遍是为了**独立于实现**钉住它，另有一条用例
#: 专门钉"这三格与 `proxy_policy.LOOPBACK_NO_PROXY_ENTRIES` 不许漂开"）。
_LOOPBACK_MOUNT_PATTERNS = ("all://127.0.0.1", "all://localhost", "all://[::1]")


def test_回环三格_与判定小件里那份不许漂开() -> None:
    """手写的那三格与生产常量必须一致——漂开的表现是"豁免挂在一个永远不匹配的键上"。"""
    assert _LOOPBACK_MOUNT_PATTERNS == tuple(
        f"all://{entry}" for entry in LOOPBACK_NO_PROXY_ENTRIES
    )


class _ClientSpyLog:
    """记账：每次构造的 kwargs、发出去的请求、造出来的客户端（好在收尾关掉）。"""

    def __init__(self) -> None:
        self.kwargs: list[dict[str, Any]] = []
        self.requests: list[httpx.Request] = []
        self.clients: list[httpx.AsyncClient] = []


@pytest.fixture
def clean_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """把代理有关的 env 全摘掉——本机**真有**系统代理，不摘测试就随机器串味。"""
    for name in _PROXY_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
async def client_spy(monkeypatch: pytest.MonkeyPatch):
    """把 `httpx.AsyncClient` 换成记账工厂（**返回的仍是真客户端**，只把传输层换成
    `MockTransport`——不监听任何真端口）。

    Why 记 kwargs 而不只看行为：mounts 里那份代理**要撞上真 socket 才看得见**，
    而本文件硬规矩是"一个真网络请求都不发"。真 socket 那一头在
    一次性桩代理突变脚本（不入本仓）：本机回环上的桩代理，四颗牙都在那儿当场跑坏一次。
    """
    log = _ClientSpyLog()
    real_async_client = httpx.AsyncClient

    def _spy(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        log.kwargs.append(dict(kwargs))

        def _handler(request: httpx.Request) -> httpx.Response:
            log.requests.append(request)
            return _ok({"prompt_id": "p-1"})

        client = real_async_client(
            *args, transport=httpx.MockTransport(_handler), **kwargs
        )
        log.clients.append(client)
        return client

    monkeypatch.setattr(httpx, "AsyncClient", _spy)
    yield log
    for client in log.clients:
        await client.aclose()


async def test_自建客户端_trust_env关掉_代理由我们装(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`trust_env=False`（不翻注册表）＋ `mounts`（env 代理与回环豁免都由我们摆）。

    ★ 两颗钉子分开钉：`trust_env` 管"httpx 自己那条路关没关"，`mounts` 管"我们这条路口径对不对"。
    只钉前者防不住"关掉了但没补上 env 代理"（那就成了把 env 代理整条丢掉的一刀切）。

    ★ 只配了 `HTTP_PROXY` 时**两格都在**：https 跟着 http 走
    （`env-http-proxy-agent` 的既有行为）。
    """
    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")
    client = ComfyUIClient(http=None)
    await client.submit({"1": {}})

    assert len(client_spy.kwargs) == 1  # 惰性建：构造期不建，这一次请求才建
    assert client_spy.kwargs[0]["trust_env"] is False
    assert set(client_spy.kwargs[0]["mounts"]) == {
        MOUNT_PATTERN_HTTP,
        MOUNT_PATTERN_HTTPS,
        *_LOOPBACK_MOUNT_PATTERNS,
    }


async def test_httpx那条读env或注册表的路没被走(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """钉机制：httpx 自己那条取代理的路（`httpx._utils.getproxies`）一旦被走就当场炸。

    Why 在测试里碰一个私有名字：这一格要钉的正是"httpx 会不会自己去读 env／注册表"，
    没有公开口子能钉到它。哪天 httpx 改名了，`monkeypatch.setattr` 会当场 `AttributeError`
    ——红得比漏网好。
    """
    import httpx._utils as httpx_utils

    def _boom() -> dict[str, str]:
        raise AssertionError("httpx 去读 env／注册表代理了——代理只该由 proxy_policy 决定")

    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")
    monkeypatch.setattr(httpx_utils, "getproxies", _boom)

    client = ComfyUIClient(http=None)
    reply = await client.submit({"1": {}})  # 不炸即通过（炸了就是 trust_env 被翻回去了）

    assert (reply.ok, reply.prompt_id) == (True, "p-1")


async def test_回环目标_落默认传输不走代理(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """env 里配了代理，打 `127.0.0.1` 也**不许**走它——这正是演练里翻车的那一发。

    绿：豁免那格是 `None` ⇒ httpx 用默认传输（＝spy 那个 MockTransport，记得到请求）。
    红（把豁免去掉）：`http://` 那一格赢 ⇒ 去连代理（`127.0.0.1:1`，关着的）⇒ `ConnectError`。
    """
    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")
    client = ComfyUIClient(base_url="http://127.0.0.1:6006")

    await client.submit({"1": {}})

    assert [request.url.host for request in client_spy.requests] == ["127.0.0.1"]


async def test_缺省基址就是隧道那条约定的地址_落在回环豁免里(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """缺省基址（`127.0.0.1:6006`）就是隧道那条约定的地址——**它必须直达**。

    这条与上一条分开：上一条钉"回环豁免"这条规则，这一条钉"缺省值真的落在规则里"
    （缺省值哪天被改成别的地址，这里当场红）。
    """
    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")

    client = ComfyUIClient()  # 不给 base_url ⇒ 走缺省
    await client.submit({"1": {}})

    assert client_spy.requests[0].url.host == "127.0.0.1"
    assert client_spy.requests[0].url.port == 6006


async def test_非回环目标_交给env代理(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """代理的**另一半**：env 里配了代理，非回环目标该走它（别把 `trust_env=False` 一刀切）。

    绿：`http://` 那一格赢 ⇒ 去连"代理"（`127.0.0.1:1`，关着的）⇒ `ConnectError`，
    且**默认传输一个请求都没收到**。
    红（env 代理被丢掉）：那一发会落到默认传输上 ⇒ MockTransport 回 200 ⇒ 不抛，测试红。
    """
    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")
    client = ComfyUIClient(base_url="http://comfyui-not-here.invalid:6006")

    with pytest.raises(httpx.ConnectError):
        await client.submit({"1": {}})

    assert client_spy.requests == []  # 没走默认传输 ⇒ 那一发确实交给了代理那条腿


# ── 工具 ────────────────────────────────────────────────────────────────


def _json_body(request: httpx.Request) -> dict[str, Any]:
    return json.loads(request.content.decode("utf-8"))
