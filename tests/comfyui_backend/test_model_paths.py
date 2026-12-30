"""模型目录配置（首启托管 MVP 第 5 件）：`model-paths.json` ＋ `--extra-model-paths-config` 路径规划。

行为要点（`register_managed_paths`、`write_local_models_yaml`、`local_models_yaml_path`、
`extra_model_paths_launch_args` 四个入口）：
- `model-paths.json` 四键 `{schemaVersion, activeDirectory, directories, managedDataDirectory}`；
  保留已有的绝对路径，追加「控制根 userdata/models」与「安装根 userdata/models」，
  `activeDirectory` 缺省指向安装根那一份；
- 生成的 YAML 用 `hub_local_comfyui_<i>` / `hub_registered_models_<i>` 两族键；
  路径用 `json.dumps` 转义（JSON 双引号串是合法 YAML）；
- 原生 ComfyUI 安装的类别值带 `models/` 前缀；已有的 models 根则去掉 `models/`；
- 两类目录列表都为空时不生成 YAML（并删掉旧文件），启动参数也不追加；
- `resolve_active_directory` 对空白值走托管根，对非法值回退托管根并标记 `invalid-fallback`。

★ 本文件不下载模型、不读真机目录：只验证配置写入与路径规划。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from comfyui_backend import model_paths
from comfyui_backend.model_paths import (
    ACTIVE_SOURCE_DEFAULT,
    ACTIVE_SOURCE_INVALID_FALLBACK,
    ACTIVE_SOURCE_USER,
    ALIGNMENT_NOTICE_CODE,
    LOCAL_MODEL_SUBDIRS,
    MODEL_ROOT_ALIGNMENT_FILENAME,
    ModelPathsError,
    align_legacy_active_directory,
    build_local_models_yaml,
    extra_model_paths_launch_args,
    local_models_yaml_path,
    register_managed_paths,
    resolve_active_directory,
    take_alignment_notice,
    write_active_directory,
    write_local_models_yaml,
)


# ---------- 目录表 ----------

def test_模型子目录表是十八类加策展FlashVSR_仍排除custom_nodes与datasets() -> None:
    assert len(LOCAL_MODEL_SUBDIRS) == 19
    assert set(LOCAL_MODEL_SUBDIRS) == {
        "checkpoints", "configs", "loras", "vae", "text_encoders",
        "diffusion_models", "clip_vision", "style_models", "embeddings",
        "diffusers", "vae_approx", "controlnet", "gligen", "upscale_models",
        "hypernetworks", "photomaker", "model_patches", "audio_encoders",
        # Why 只加这个类别：FlashVSR 是权重目录，不是把 custom_nodes 代码目录
        # 开放给侧载；节点代码仍只能由随包策展插件同步。
        "FlashVSR",
    }
    assert LOCAL_MODEL_SUBDIRS["FlashVSR"] == "models/FlashVSR/"
    assert "custom_nodes" not in LOCAL_MODEL_SUBDIRS
    assert "datasets" not in LOCAL_MODEL_SUBDIRS


# ---------- model-paths.json ----------

def test_首次登记写出四键并默认指向安装根的模型目录(tmp_path: Path) -> None:
    control_root = tmp_path / "control"
    install_root = tmp_path / "install"
    control_root.mkdir()

    registered = register_managed_paths(control_root, install_root)

    path = control_root / "model-paths.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    managed_models = str(install_root / "userdata" / "models")
    default_models = str(control_root / "userdata" / "models")
    assert payload == {
        "schemaVersion": 1,
        "activeDirectory": managed_models,
        "directories": [default_models, managed_models],
        "managedDataDirectory": str(install_root / "userdata"),
    }
    assert registered == (default_models,)
    assert not list(control_root.glob("*.tmp"))


def test_登记保留既有绝对路径并丢掉相对路径(tmp_path: Path) -> None:
    control_root = tmp_path / "control"
    install_root = tmp_path / "install"
    control_root.mkdir()
    external = str(tmp_path / "external-models")
    (control_root / "model-paths.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "activeDirectory": external,
                "directories": [external, "relative/path", 42],
            }
        ),
        encoding="utf-8",
    )

    registered = register_managed_paths(control_root, install_root)

    payload = json.loads((control_root / "model-paths.json").read_text(encoding="utf-8"))
    assert payload["activeDirectory"] == external
    assert payload["directories"] == [
        external,
        str(control_root / "userdata" / "models"),
        str(install_root / "userdata" / "models"),
    ]
    assert registered == (external, str(control_root / "userdata" / "models"))


def test_登记遇到坏JSON按空表重来(tmp_path: Path) -> None:
    control_root = tmp_path / "control"
    install_root = tmp_path / "install"
    control_root.mkdir()
    (control_root / "model-paths.json").write_text("{oops", encoding="utf-8")

    register_managed_paths(control_root, install_root)

    payload = json.loads((control_root / "model-paths.json").read_text(encoding="utf-8"))
    assert payload["schemaVersion"] == 1
    assert payload["directories"][-1] == str(install_root / "userdata" / "models")


# ---------- activeDirectory：一个真源（P-435） ----------

def _seed_paths(control_root: Path, payload: object) -> Path:
    control_root.mkdir(parents=True, exist_ok=True)
    path = control_root / "model-paths.json"
    path.write_text(
        payload if isinstance(payload, str) else json.dumps(payload),
        encoding="utf-8",
    )
    return path


def test_resolve_active_无文件时回托管根_来源default(tmp_path: Path) -> None:
    resolved = resolve_active_directory(tmp_path / "control", tmp_path / "install")

    assert resolved.path == tmp_path / "install" / "userdata" / "models"
    assert resolved.source == ACTIVE_SOURCE_DEFAULT
    assert resolved.raw is None
    assert resolved.exists is False


def test_resolve_active_用户绝对路径存在_来源user(tmp_path: Path) -> None:
    models = tmp_path / "M" / "Models"
    models.mkdir(parents=True)
    _seed_paths(
        tmp_path / "control",
        {"schemaVersion": 1, "activeDirectory": str(models)},
    )

    resolved = resolve_active_directory(tmp_path / "control", tmp_path / "install")

    assert resolved.path == models
    assert resolved.source == ACTIVE_SOURCE_USER
    assert resolved.raw == str(models)
    assert resolved.exists is True


def test_resolve_active_合法但目录不存在_不回落_来源user(tmp_path: Path) -> None:
    missing = tmp_path / "M" / "Gone"
    _seed_paths(
        tmp_path / "control",
        {"schemaVersion": 1, "activeDirectory": str(missing)},
    )

    resolved = resolve_active_directory(tmp_path / "control", tmp_path / "install")

    assert resolved.path == missing
    assert resolved.source == ACTIVE_SOURCE_USER
    assert resolved.exists is False


@pytest.mark.parametrize(
    "active",
    ["relative/models", "D:\\bad\x01path"],
    ids=["相对路径", "控制字符"],
)
def test_resolve_active_非法值回退托管根并标记invalid_fallback(
    active: str, tmp_path: Path
) -> None:
    _seed_paths(
        tmp_path / "control", {"schemaVersion": 1, "activeDirectory": active}
    )

    resolved = resolve_active_directory(tmp_path / "control", tmp_path / "install")

    assert resolved.path == tmp_path / "install" / "userdata" / "models"
    assert resolved.source == ACTIVE_SOURCE_INVALID_FALLBACK
    assert resolved.raw == active


def test_resolve_active_空白值按未配置走托管根(tmp_path: Path) -> None:
    _seed_paths(
        tmp_path / "control", {"schemaVersion": 1, "activeDirectory": "  "}
    )

    resolved = resolve_active_directory(tmp_path / "control", tmp_path / "install")

    assert resolved.path == tmp_path / "install" / "userdata" / "models"
    assert resolved.source == ACTIVE_SOURCE_DEFAULT
    assert resolved.raw is None


def test_resolve_active_指向文件也算invalid_fallback(tmp_path: Path) -> None:
    file_path = tmp_path / "not-a-dir.txt"
    file_path.write_text("x", encoding="utf-8")
    _seed_paths(
        tmp_path / "control",
        {"schemaVersion": 1, "activeDirectory": str(file_path)},
    )

    resolved = resolve_active_directory(tmp_path / "control", tmp_path / "install")

    assert resolved.source == ACTIVE_SOURCE_INVALID_FALLBACK
    assert resolved.path == tmp_path / "install" / "userdata" / "models"


def test_write_active_保留directories与managedDataDirectory(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    managed = install / "userdata" / "models"
    directories = ["D:\\Keep\\Models", str(managed)]
    managed_data = str(tmp_path / "custom-userdata")
    _seed_paths(
        control,
        {
            "schemaVersion": 1,
            "activeDirectory": "D:\\Old",
            "directories": directories,
            "managedDataDirectory": managed_data,
        },
    )
    new_root = tmp_path / "M" / "Models"
    new_root.mkdir(parents=True)

    written = write_active_directory(control, install, new_root)

    assert written == new_root
    payload = json.loads((control / "model-paths.json").read_text(encoding="utf-8"))
    assert payload == {
        "schemaVersion": 1,
        "activeDirectory": str(new_root),
        "directories": directories,
        "managedDataDirectory": managed_data,
    }
    assert not list(control.glob("*.tmp"))


def test_write_active_首次生成四键_不新增目录(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    new_root = tmp_path / "Models"
    new_root.mkdir()

    write_active_directory(control, install, str(new_root))

    payload = json.loads((control / "model-paths.json").read_text(encoding="utf-8"))
    assert payload == {
        "schemaVersion": 1,
        "activeDirectory": str(new_root),
        "directories": [],
        "managedDataDirectory": str(install / "userdata"),
    }


def test_write_active_写失败时旧文件字节不变(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    control = tmp_path / "control"
    old = _seed_paths(
        control,
        {"schemaVersion": 1, "activeDirectory": "D:\\Old", "directories": ["D:\\Keep"]},
    )
    before = old.read_bytes()

    def _fail(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(model_paths, "_write_json_atomic", _fail)

    with pytest.raises(ModelPathsError) as raised:
        write_active_directory(control, tmp_path / "install", tmp_path)

    assert raised.value.code == "active-directory-commit-failed"
    assert raised.value.http_status == 500
    assert old.read_bytes() == before


def test_write_active_读回不一致时恢复旧字节并报commit_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    control = tmp_path / "control"
    old = _seed_paths(
        control,
        {"schemaVersion": 1, "activeDirectory": "D:\\Old", "directories": ["D:\\Keep"]},
    )
    before = old.read_bytes()
    real_write = model_paths._write_json_atomic

    def _corrupt(path: Path, payload: dict[str, object]) -> None:
        broken = dict(payload)
        broken["activeDirectory"] = "D:\\Wrong"
        real_write(path, broken)

    monkeypatch.setattr(model_paths, "_write_json_atomic", _corrupt)

    with pytest.raises(ModelPathsError) as raised:
        write_active_directory(control, tmp_path / "install", tmp_path)

    assert raised.value.code == "active-directory-commit-failed"
    assert old.read_bytes() == before
    assert not list(control.glob("*.tmp"))


def test_老配置分叉_以托管根对齐一次并保留directories(
    tmp_path: Path,
) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    managed = install / "userdata" / "models"
    old_active = tmp_path / "M" / "Models"
    old_active.mkdir(parents=True)
    directories = ["D:\\Keep\\Models", str(managed)]
    managed_data = str(tmp_path / "custom-userdata")
    _seed_paths(
        control,
        {
            "schemaVersion": 1,
            "activeDirectory": str(old_active),
            "directories": directories,
            "managedDataDirectory": managed_data,
        },
    )

    alignment = align_legacy_active_directory(control, install)

    assert alignment is not None
    assert alignment.previous_active == str(old_active)
    assert alignment.aligned_to == str(managed)
    payload = json.loads((control / "model-paths.json").read_text(encoding="utf-8"))
    assert payload["activeDirectory"] == str(managed)
    assert payload["directories"] == directories
    assert payload["managedDataDirectory"] == managed_data
    assert (control / MODEL_ROOT_ALIGNMENT_FILENAME).is_file()
    # 只对齐一次：第二次不再动文件。
    assert align_legacy_active_directory(control, install) is None


def test_老配置分叉_提示只取一次(tmp_path: Path) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    old_active = tmp_path / "M" / "Models"
    old_active.mkdir(parents=True)
    _seed_paths(
        control,
        {"schemaVersion": 1, "activeDirectory": str(old_active)},
    )

    assert take_alignment_notice(control) is None
    align_legacy_active_directory(control, install)

    assert take_alignment_notice(control) == ALIGNMENT_NOTICE_CODE
    assert take_alignment_notice(control) is None


@pytest.mark.parametrize(
    "payload",
    [
        {"schemaVersion": 1, "directories": []},
        {"schemaVersion": 1, "activeDirectory": "{managed}"},
    ],
    ids=["无active键", "active就是托管根"],
)
def test_没有分叉时不写标记(tmp_path: Path, payload: dict[str, object]) -> None:
    control = tmp_path / "control"
    install = tmp_path / "install"
    managed = install / "userdata" / "models"
    payload = {
        **payload,
        "activeDirectory": payload.get("activeDirectory", "").replace(
            "{managed}", str(managed)
        ),
    }
    path = _seed_paths(control, payload)
    before = path.read_bytes()

    assert align_legacy_active_directory(control, install) is None
    assert path.read_bytes() == before
    assert not (control / MODEL_ROOT_ALIGNMENT_FILENAME).exists()


def test_active非法时不改写文件也不对齐(tmp_path: Path) -> None:
    control = tmp_path / "control"
    path = _seed_paths(
        control,
        {"schemaVersion": 1, "activeDirectory": "relative/models"},
    )
    before = path.read_bytes()

    assert align_legacy_active_directory(control, tmp_path / "install") is None
    assert path.read_bytes() == before


# ---------- local-models.yaml ----------

def test_本地ComfyUI基目录生成带models前缀的类别(tmp_path: Path) -> None:
    base = str(tmp_path / "ComfyUI")
    text = build_local_models_yaml([base], [])
    assert text  # 非空
    payload = yaml.safe_load(text)
    assert list(payload) == ["hub_local_comfyui_0"]
    section = payload["hub_local_comfyui_0"]
    assert section["base_path"] == base
    assert section["checkpoints"] == "models/checkpoints/"
    assert section["loras"] == "models/loras/"
    assert len([key for key in section if key != "base_path"]) == 19


def test_已登记models根生成去掉models前缀的类别(tmp_path: Path) -> None:
    models_root = str(tmp_path / "external-models")
    text = build_local_models_yaml([], [models_root])
    payload = yaml.safe_load(text)
    assert list(payload) == ["hub_registered_models_0"]
    section = payload["hub_registered_models_0"]
    assert section["base_path"] == models_root
    assert section["checkpoints"] == "checkpoints/"
    assert section["text_encoders"] == "text_encoders/\nclip/"
    assert section["diffusion_models"] == "unet/\ndiffusion_models/"


def test_两类来源同时写并按序编号(tmp_path: Path) -> None:
    bases = [str(tmp_path / "a"), str(tmp_path / "b")]
    roots = [str(tmp_path / "models-a")]
    payload = yaml.safe_load(build_local_models_yaml(bases, roots))
    assert list(payload) == [
        "hub_local_comfyui_0",
        "hub_local_comfyui_1",
        "hub_registered_models_0",
    ]


def test_没有来源时不生成YAML() -> None:
    assert build_local_models_yaml([], []) == ""


def test_写YAML返回路径且内容可解析(tmp_path: Path) -> None:
    path = write_local_models_yaml(tmp_path, [str(tmp_path / "ComfyUI")], [])
    assert path == local_models_yaml_path(tmp_path)
    assert path is not None and path.is_file()
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["hub_local_comfyui_0"]["base_path"]
    assert not list(tmp_path.glob("local-models.yaml.*.tmp"))


def test_没有来源时删掉旧YAML并返回None(tmp_path: Path) -> None:
    stale = local_models_yaml_path(tmp_path)
    stale.write_text("old: true\n", encoding="utf-8")
    assert write_local_models_yaml(tmp_path, [], []) is None
    assert not stale.exists()


# ---------- --extra-model-paths-config 规划 ----------

def test_没有可写来源时不追加参数(tmp_path: Path) -> None:
    assert extra_model_paths_launch_args(tmp_path, [], []) == ()


def test_有来源时返回成对的追加参数(tmp_path: Path) -> None:
    args = extra_model_paths_launch_args(tmp_path, [str(tmp_path / "ComfyUI")], [])
    assert args == ("--extra-model-paths-config", str(local_models_yaml_path(tmp_path)))
    assert local_models_yaml_path(tmp_path).is_file()
