"""模型目录（P-307）——自动探测、清点与「已收录目录」读写。

契约出处：
- 上游 `hub/start-backend.py`（只读参考）`LOCAL_MODEL_INDICATORS`
  （10 个指示目录，非空才算「真有模型」）与 `detect_local_comfy_bases`
  （Desktop config.json 的 `basePath`、`~/Documents`／`~`／`~/Desktop`／`~/Downloads`
  下的 `ComfyUI` 与 `ComfyUI_windows_portable/ComfyUI`、Windows `C:`–`F:` 盘同名目录）；
- 用户实况（P-307）：模型在 `D:\\Models`（**裸 models 根**，不是 ComfyUI 安装）
  ⇒ 本仓探测在「按上游做法」之外多探两路裸根：`<盘>:\\Models`／`<home>\\Models`（收录为
  **主动扩展**，理由＝上游只认 ComfyUI 安装，用户的实际模型不在那里）。

**探测只读**：本模块的探测函数不写任何文件。写动作只有 `add_registered_directory`／
`remove_registered_directory` 两个显式调用，且只改 `model-paths.json` 的 `directories`
（`activeDirectory` 与其余两键保持不动）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from comfyui_backend import model_dirs
from comfyui_backend.model_dirs import (
    MODEL_INDICATORS,
    ModelDirectoryError,
    add_registered_directory,
    count_model_files,
    detect_local_comfy_bases,
    detect_model_roots,
    prepare_local_models_config,
    register_directory_error,
    remove_registered_directory,
    set_active_directory,
)
from comfyui_backend.model_paths import (
    MODEL_ROOT_ALIGNMENT_FILENAME,
    default_model_roots,
    local_models_yaml_path,
    read_model_directories,
    resolve_active_directory,
)


def _write(path: Path, content: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _comfy_install(base: Path, *, subdir: str = "checkpoints", name: str = "a.safetensors") -> Path:
    _write(base / "models" / subdir / name)
    return base


# ---------- 探测 ----------


def test_探测_三路_用户目录与盘符下的ComfyUI(tmp_path: Path) -> None:
    home = tmp_path / "home"
    documents_install = _comfy_install(home / "Documents" / "ComfyUI")
    portable_install = _comfy_install(
        home / "ComfyUI_windows_portable" / "ComfyUI", subdir="loras"
    )
    drive_install = _comfy_install(tmp_path / "drive-D" / "ComfyUI", subdir="vae")

    detected = detect_model_roots(
        home=home,
        appdata=tmp_path / "appdata",
        platform="win32",
        drive_roots=(tmp_path / "drive-D",),
    )

    roots = [entry["path"] for entry in detected]
    assert str(documents_install / "models") in roots
    assert str(portable_install / "models") in roots
    assert str(drive_install / "models") in roots


def test_探测_扩展_裸models根_D盘Models被认出(tmp_path: Path) -> None:
    bare = tmp_path / "drive-D" / "Models"
    _write(bare / "diffusion_models" / "flux3.safetensors")

    detected = detect_model_roots(
        home=tmp_path / "home",
        appdata=tmp_path / "appdata",
        platform="win32",
        drive_roots=(tmp_path / "drive-D",),
    )

    assert [entry["path"] for entry in detected] == [str(bare)]
    assert detected[0]["source"] == "bare-models"
    assert detected[0]["modelFileCount"] == 1
    assert detected[0]["categories"] == [{"name": "diffusion_models", "fileCount": 1}]


def test_探测_裸models根只含FlashVSR权重也能认出(tmp_path: Path) -> None:
    bare = tmp_path / "drive-D" / "Models"
    _write(bare / "FlashVSR" / "posi_prompt.pth")

    detected = detect_model_roots(
        home=tmp_path / "home",
        appdata=tmp_path / "appdata",
        platform="win32",
        drive_roots=(tmp_path / "drive-D",),
    )

    assert [entry["path"] for entry in detected] == [str(bare)]
    assert detected[0]["categories"] == [{"name": "FlashVSR", "fileCount": 1}]


def test_探测_ComfyUI_Desktop的config_json里basePath是最可靠来源(tmp_path: Path) -> None:
    base = _comfy_install(tmp_path / "portable-install", subdir="checkpoints")
    appdata = tmp_path / "appdata"
    _write(appdata / "ComfyUI" / "config.json", json.dumps({"basePath": str(base)}))

    detected = detect_model_roots(
        home=tmp_path / "home",
        appdata=appdata,
        platform="win32",
        drive_roots=(),
    )

    assert [(entry["path"], entry["source"]) for entry in detected] == [
        (str(base / "models"), "desktop-config")
    ]


def test_探测_空脚手架不算_指示目录必须非空(tmp_path: Path) -> None:
    empty = tmp_path / "home" / "ComfyUI"
    (empty / "models" / "checkpoints").mkdir(parents=True)
    (empty / "models" / "loras").mkdir(parents=True)

    detected = detect_model_roots(
        home=tmp_path / "home",
        appdata=tmp_path / "appdata",
        platform="linux",
        drive_roots=(),
    )

    assert detected == []


def test_探测_隐藏文件不算真有模型(tmp_path: Path) -> None:
    install = tmp_path / "home" / "ComfyUI"
    _write(install / "models" / "checkpoints" / ".gitkeep", "")

    detected = detect_model_roots(
        home=tmp_path / "home",
        appdata=tmp_path / "appdata",
        platform="linux",
        drive_roots=(),
    )

    assert detected == []


def test_探测_排除表里的目录不再以候选出现(tmp_path: Path) -> None:
    install = _comfy_install(tmp_path / "home" / "ComfyUI")
    models_root = install / "models"

    detected = detect_model_roots(
        home=tmp_path / "home",
        appdata=tmp_path / "appdata",
        platform="linux",
        drive_roots=(),
        exclude=(str(models_root),),
    )

    assert detected == []


def test_探测_同一个目录被多路命中只出一行(tmp_path: Path) -> None:
    # `~/ComfyUI/models` 同时会被 `~/ComfyUI`（用户目录一路）与裸根 `~/models`（无文件，
    # 不命中）扫到；用 realpath 去重后只许一行。
    install = _comfy_install(tmp_path / "home" / "ComfyUI")
    detected = detect_model_roots(
        home=tmp_path / "home",
        appdata=tmp_path / "appdata",
        platform="linux",
        drive_roots=(),
    )
    assert [entry["path"] for entry in detected] == [str(install / "models")]


def test_指示目录是十类加策展FlashVSR() -> None:
    assert MODEL_INDICATORS == (
        "checkpoints",
        "loras",
        "vae",
        "unet",
        "diffusion_models",
        "text_encoders",
        "clip",
        "controlnet",
        "upscale_models",
        "embeddings",
        "FlashVSR",
    )


# ---------- 清点 ----------


def test_清点_按18类算文件数_别名子目录合并且隐藏文件跳过(tmp_path: Path) -> None:
    root = tmp_path / "Models"
    _write(root / "unet" / "a.safetensors")
    _write(root / "diffusion_models" / "b.safetensors")
    _write(root / "clip" / "c.safetensors")
    _write(root / "text_encoders" / "d.safetensors")
    _write(root / "checkpoints" / "nested" / "e.safetensors")
    _write(root / "checkpoints" / ".hidden", "")
    _write(root / "unknown-category" / "f.safetensors")

    total, categories = count_model_files(root)

    assert total == 5
    assert categories == (
        ("checkpoints", 1),
        ("text_encoders", 2),
        ("diffusion_models", 2),
    )


def test_清点_不存在的目录回零不抛(tmp_path: Path) -> None:
    assert count_model_files(tmp_path / "nope") == (0, ())


# ---------- 已收录目录读写（model-paths.json） ----------


def _seed_registry(control_root: Path, *, active: str | None = None) -> None:
    control_root.mkdir(parents=True, exist_ok=True)
    payload: dict[str, object] = {
        "schemaVersion": 1,
        "directories": [],
        "managedDataDirectory": str(control_root / "userdata"),
    }
    if active is not None:
        payload["activeDirectory"] = active
    (control_root / "model-paths.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )


def test_添加目录_写入directories且保留activeDirectory(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    _seed_registry(control, active=str(tmp_path / "downloads-root"))
    models = tmp_path / "D-Models"
    models.mkdir()

    registered = add_registered_directory(control, install, str(models))

    raw = json.loads((control / "model-paths.json").read_text(encoding="utf-8"))
    assert raw["schemaVersion"] == 1
    assert raw["activeDirectory"] == str(tmp_path / "downloads-root")
    assert raw["managedDataDirectory"] == str(install / "userdata")
    assert str(models) in raw["directories"]
    # 返回值＝用户目录（产品自带的两处不混进来）。
    assert registered == (str(models),)
    assert read_model_directories(control, install) == (str(models),)


def test_添加目录_重复添加幂等(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    _seed_registry(control)
    models = tmp_path / "D-Models"
    models.mkdir()

    first = add_registered_directory(control, install, str(models))
    second = add_registered_directory(control, install, str(models))

    assert first == second == (str(models),)
    raw = json.loads((control / "model-paths.json").read_text(encoding="utf-8"))
    assert raw["directories"].count(str(models)) == 1


def test_添加目录_相对路径与不存在与空串都被拒(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    _seed_registry(control)

    with pytest.raises(ModelDirectoryError):
        add_registered_directory(control, install, "Models")
    with pytest.raises(ModelDirectoryError):
        add_registered_directory(control, install, str(tmp_path / "missing"))
    with pytest.raises(ModelDirectoryError):
        add_registered_directory(control, install, "   ")


def test_移除目录_只删用户那条_产品自带两处仍在(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    _seed_registry(control)
    models = tmp_path / "D-Models"
    models.mkdir()
    add_registered_directory(control, install, str(models))

    registered = remove_registered_directory(control, install, str(models))

    assert registered == ()
    raw = json.loads((control / "model-paths.json").read_text(encoding="utf-8"))
    defaults = default_model_roots(control, install)
    assert str(models) not in raw["directories"]
    for root in defaults:
        assert root in raw["directories"]


def test_移除目录_不存在的那条是幂等空操作(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    _seed_registry(control)

    assert remove_registered_directory(control, install, str(tmp_path / "nope")) == ()


def test_坏文件存在时添加不崩_按空表处理(tmp_path: Path) -> None:
    control = tmp_path / "control"
    control.mkdir(parents=True)
    (control / "model-paths.json").write_text("{oops", encoding="utf-8")
    models = tmp_path / "Models"
    models.mkdir()

    registered = add_registered_directory(control, tmp_path / "install", str(models))

    assert registered == (str(models),)


def test_错误码表_每种拒绝都有稳定code(tmp_path: Path) -> None:
    assert register_directory_error("Models") == "directory-not-absolute"
    assert (
        register_directory_error(str(tmp_path / "missing")) == "directory-not-found"
    )
    file_path = _write(tmp_path / "a.txt")
    assert register_directory_error(str(file_path)) == "directory-not-a-directory"
    assert register_directory_error("  ") == "directory-not-absolute"
    assert register_directory_error(str(tmp_path)) is None


# ---------- activeDirectory：切换当前模型根（P-435） ----------


def _seed_paths(control: Path, payload: dict[str, object]) -> Path:
    control.mkdir(parents=True, exist_ok=True)
    path = control / "model-paths.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_set_active_写同一份配置并保留directories(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    old = tmp_path / "D" / "Models"
    old.mkdir(parents=True)
    new = tmp_path / "M" / "Models"
    new.mkdir(parents=True)
    _seed_paths(
        control,
        {
            "schemaVersion": 1,
            "activeDirectory": str(old),
            "directories": ["D:\\Keep\\Models"],
            "managedDataDirectory": str(tmp_path / "userdata"),
        },
    )

    returned = set_active_directory(control, install, str(new))

    assert returned == new
    payload = json.loads((control / "model-paths.json").read_text(encoding="utf-8"))
    assert payload["activeDirectory"] == str(new)
    assert payload["directories"] == ["D:\\Keep\\Models"]
    assert payload["managedDataDirectory"] == str(tmp_path / "userdata")
    assert resolve_active_directory(control, install).path == new


def test_set_active_目录不存在但父目录存在时创建(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    target = tmp_path / "M" / "Models"
    target.parent.mkdir()

    set_active_directory(control, install, str(target))

    assert target.is_dir()
    assert resolve_active_directory(control, install).path == target


def test_set_active_父目录不存在时拒绝且不创建(tmp_path: Path) -> None:
    control = tmp_path / "control"
    target = tmp_path / "Z" / "Models"

    with pytest.raises(ModelDirectoryError) as raised:
        set_active_directory(control, tmp_path / "install", str(target))

    assert raised.value.code == "directory-not-found"
    assert raised.value.http_status == 400
    assert not target.exists()
    assert not (control / "model-paths.json").exists()


@pytest.mark.parametrize(
    ("directory", "code"),
    [
        ("Models", "directory-not-absolute"),
        ("   ", "directory-not-absolute"),
        ("D:\\bad\x01path", "directory-invalid"),
    ],
    ids=["相对路径", "空白", "控制字符"],
)
def test_set_active_非法路径回稳定码(
    directory: str, code: str, tmp_path: Path
) -> None:
    with pytest.raises(ModelDirectoryError) as raised:
        set_active_directory(tmp_path / "control", tmp_path / "install", directory)
    assert raised.value.code == code


def test_set_active_路径是文件时拒绝(tmp_path: Path) -> None:
    file_path = _write(tmp_path / "a.txt")

    with pytest.raises(ModelDirectoryError) as raised:
        set_active_directory(tmp_path / "control", tmp_path / "install", str(file_path))

    assert raised.value.code == "directory-not-a-directory"


def test_set_active_网络盘拒绝_UNC与映射盘(tmp_path: Path) -> None:
    with pytest.raises(ModelDirectoryError) as unc:
        set_active_directory(
            tmp_path / "control",
            tmp_path / "install",
            "\\\\server\\share\\Models",
        )
    assert unc.value.code == "active-directory-network-unsupported"

    mapped = tmp_path / "M" / "Models"
    mapped.mkdir(parents=True)
    with pytest.raises(ModelDirectoryError) as remote:
        set_active_directory(
            tmp_path / "control",
            tmp_path / "install",
            str(mapped),
            drive_type_impl=lambda _root: 4,
        )
    assert remote.value.code == "active-directory-network-unsupported"


def test_set_active_不可写时拒绝_配置不变(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    control = tmp_path / "control"
    path = _seed_paths(
        control,
        {"schemaVersion": 1, "activeDirectory": "D:\\Old", "directories": []},
    )
    before = path.read_bytes()
    target = tmp_path / "M" / "Models"
    target.mkdir(parents=True)

    def _fail(_directory: Path) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(model_dirs, "_probe_directory_writable", _fail)

    with pytest.raises(ModelDirectoryError) as raised:
        set_active_directory(control, tmp_path / "install", str(target))

    assert raised.value.code == "active-directory-not-writable"
    assert raised.value.http_status == 400
    assert path.read_bytes() == before


def test_set_active_下载中409且不写配置(tmp_path: Path) -> None:
    control = tmp_path / "control"
    path = _seed_paths(
        control,
        {"schemaVersion": 1, "activeDirectory": "D:\\Old", "directories": []},
    )
    before = path.read_bytes()
    target = tmp_path / "M" / "Models"
    target.mkdir(parents=True)

    with pytest.raises(ModelDirectoryError) as raised:
        set_active_directory(
            control,
            tmp_path / "install",
            str(target),
            operation_active=lambda: True,
        )

    assert raised.value.code == "operation-in-progress"
    assert raised.value.http_status == 409
    assert path.read_bytes() == before


def test_set_active_同路径幂等_配置字节不变并写下对齐标记(tmp_path: Path) -> None:
    control = tmp_path / "control"
    target = tmp_path / "M" / "Models"
    target.mkdir(parents=True)
    path = _seed_paths(
        control,
        {"schemaVersion": 1, "activeDirectory": str(target), "directories": []},
    )
    before = path.read_bytes()

    set_active_directory(control, tmp_path / "install", str(target))

    assert path.read_bytes() == before
    assert (control / MODEL_ROOT_ALIGNMENT_FILENAME).is_file()


# ---------- 启动配置（P-260：已收录目录真正接到托管启动） ----------


def test_启动基目录_只取ComfyUI安装来源_裸models根不算(tmp_path: Path) -> None:
    """`hub_local_comfyui_*` 要的是 ComfyUI 安装根；裸 models 根不是安装。"""
    home = tmp_path / "home"
    documents_install = _comfy_install(home / "Documents" / "ComfyUI")
    bare = tmp_path / "drive-D" / "Models"
    _write(bare / "checkpoints" / "b.safetensors")

    bases = detect_local_comfy_bases(
        home=home,
        appdata=tmp_path / "appdata",
        platform="win32",
        drive_roots=(tmp_path / "drive-D",),
    )

    assert bases == (str(documents_install),)


def test_启动配置_有探测基目录与已登记根时写YAML且不挂custom_nodes(
    tmp_path: Path,
) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    home = tmp_path / "home"
    comfy_base = _comfy_install(home / "ComfyUI", subdir="loras")
    registered = tmp_path / "D-Models"
    registered.mkdir()
    add_registered_directory(control, install, str(registered))

    path = prepare_local_models_config(
        control,
        install,
        home=home,
        appdata=tmp_path / "appdata",
        platform="win32",
        drive_roots=(),
    )

    assert path == local_models_yaml_path(control)
    assert path is not None and path.is_file()
    text = path.read_text(encoding="utf-8")
    payload = yaml.safe_load(text)
    assert list(payload) == ["hub_local_comfyui_0", "hub_registered_models_0"]
    assert payload["hub_local_comfyui_0"]["base_path"] == str(comfy_base)
    assert payload["hub_local_comfyui_0"]["checkpoints"] == "models/checkpoints/"
    assert payload["hub_registered_models_0"]["base_path"] == str(registered)
    # 已收录根是 models 根本身 ⇒ 类别值剥掉 `models/` 前缀。
    assert payload["hub_registered_models_0"]["checkpoints"] == "checkpoints/"
    # 路径用 `json.dumps` 转义（Windows 反斜杠安全），所以按转义后的形态找。
    assert json.dumps(str(registered)) in text
    assert "custom_nodes" not in text


def test_启动配置_没有来源时不生成YAML并删掉旧文件(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    stale = local_models_yaml_path(control)
    stale.parent.mkdir(parents=True)
    stale.write_text("old: true\n", encoding="utf-8")

    path = prepare_local_models_config(
        control,
        install,
        home=tmp_path / "home",
        appdata=tmp_path / "appdata",
        platform="win32",
        drive_roots=(),
    )

    assert path is None
    assert not stale.exists()


def test_启动配置_只有探测基目录没有登记也生成YAML(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    home = tmp_path / "home"
    comfy_base = _comfy_install(home / "ComfyUI")

    path = prepare_local_models_config(
        control,
        install,
        home=home,
        appdata=tmp_path / "appdata",
        platform="win32",
        drive_roots=(),
    )

    assert path is not None
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert list(payload) == ["hub_local_comfyui_0"]
    assert payload["hub_local_comfyui_0"]["base_path"] == str(comfy_base)


def test_启动配置_自动探测到的裸models根也挂载_不需要用户先登记(
    tmp_path: Path,
) -> None:
    """P-402：新装/重装后用户没点过「模型目录→添加」，但 `D:\\Models` 已经
    有模型——环境必须自己把它挂上，否则 ComfyUI 看到 0 个模型（Value not in list）。

    判据：YAML 里出现 `hub_detected_models_0`，base_path 指向裸 models 根，
    类别值剥掉 `models/` 前缀（与已收录根同形）。
    """
    control = tmp_path / "control"
    install = tmp_path / "install"
    home = tmp_path / "home"
    bare = tmp_path / "drive-D" / "Models"
    _write(bare / "diffusion_models" / "flux3-image-klein-int8-convrot.safetensors")

    path = prepare_local_models_config(
        control,
        install,
        home=home,
        appdata=tmp_path / "appdata",
        platform="win32",
        drive_roots=(tmp_path / "drive-D",),
    )

    assert path is not None
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert "hub_detected_models_0" in payload
    assert payload["hub_detected_models_0"]["base_path"] == str(bare)
    # 某些类别是多目录（unet＋diffusion_models 同一键）⇒ 只断言目标子目录在值里。
    assert "diffusion_models/" in payload["hub_detected_models_0"]["diffusion_models"]


def test_启动配置_active不作为额外根重复挂载_其他老登记仍挂(tmp_path: Path) -> None:
    """P-435：active 已由 `--models-directory` 交给 ComfyUI，YAML 不得再挂一次；
    老 `directories` 只为兼容继续挂载（UI 已不展示）。"""
    control = tmp_path / "control"
    install = tmp_path / "install"
    active = tmp_path / "M" / "Models"
    keep = tmp_path / "D" / "Keep"
    active.mkdir(parents=True)
    keep.mkdir(parents=True)
    (active / "checkpoints").mkdir()
    (active / "checkpoints" / "a.safetensors").write_text("x", encoding="utf-8")
    _seed_paths(
        control,
        {
            "schemaVersion": 1,
            "activeDirectory": str(active),
            "directories": [str(active), str(keep)],
        },
    )

    path = prepare_local_models_config(
        control,
        install,
        home=tmp_path / "home",
        appdata=tmp_path / "appdata",
        platform="win32",
        drive_roots=(),
    )

    assert path is not None
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    registered = {
        key: value["base_path"]
        for key, value in payload.items()
        if str(key).startswith("hub_registered_models_")
    }
    assert set(registered.values()) == {str(keep)}


def test_启动配置_active被探测到时也不挂探测段(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    drive = tmp_path / "drive-M"
    active = drive / "Models"
    (active / "checkpoints").mkdir(parents=True)
    (active / "checkpoints" / "a.safetensors").write_text("x", encoding="utf-8")
    _seed_paths(
        control,
        {"schemaVersion": 1, "activeDirectory": str(active), "directories": []},
    )

    path = prepare_local_models_config(
        control,
        install,
        home=tmp_path / "home",
        appdata=tmp_path / "appdata",
        platform="win32",
        drive_roots=(drive,),
    )

    assert path is None


def test_启动配置_同一路径既登记又被探测到_不重复挂载(tmp_path: Path) -> None:
    """P-402：收录与探测撞到同一路径时只挂一次；**同时**另一条只被探测到的
    裸 models 根必须照常挂上。

    Why 加第二条路径：只断言「YAML 里没有 hub_detected_models_*」时，把整段
    自动挂载功能删掉也能过（缺省状态恰好满足）。必须钉住「该出现的仍出现」，
    这条用例才有牙。
    """
    control = tmp_path / "control"
    install = tmp_path / "install"
    home = tmp_path / "home"
    registered_bare = tmp_path / "drive-D" / "Models"
    detected_only_bare = tmp_path / "drive-E" / "Models"
    _write(registered_bare / "checkpoints" / "a.safetensors")
    _write(detected_only_bare / "checkpoints" / "b.safetensors")
    add_registered_directory(control, install, str(registered_bare))

    path = prepare_local_models_config(
        control,
        install,
        home=home,
        appdata=tmp_path / "appdata",
        platform="win32",
        drive_roots=(tmp_path / "drive-D", tmp_path / "drive-E"),
    )

    assert path is not None
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert payload["hub_registered_models_0"]["base_path"] == str(registered_bare)
    detected_keys = [
        key for key in payload if str(key).startswith("hub_detected_models_")
    ]
    assert detected_keys == ["hub_detected_models_0"]
    assert payload["hub_detected_models_0"]["base_path"] == str(detected_only_bare)
    # 已收录的 D 盘根不得在探测段再出现一次（realpath 去重）。
    assert all(
        payload[key]["base_path"] != str(registered_bare) for key in detected_keys
    )
