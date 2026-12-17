"""VN Studio 2단계: 판매용 모드·스타일·프로젝트. Run: PYTHONPATH=. envs/sam3d/bin/python -s -m pytest tests/test_studio_phase2.py"""
import json

import pytest

from vnlib import config, graphs

PRESETS = config.DEFAULT_PRESETS


def settings(**kw):
    return dict(config.DEFAULT_SETTINGS, **kw)


def test_noncommercial_names():
    assert config.noncommercial("NoobAI-XL-Vpred-v1.0.safetensors")
    assert config.noncommercial("noob_openpose.safetensors")
    assert config.noncommercial("sub/detailed_hands_unhinged.safetensors")
    assert not config.noncommercial("waiIllustriousSDXL_v170.safetensors")
    assert not config.noncommercial(config.DEFAULT_SETTINGS["pose_model"])
    assert config.preset_noncommercial(PRESETS["noob-eps"])
    assert not config.preset_noncommercial(PRESETS["wai"])
    assert config.preset_noncommercial(dict(PRESETS["wai"], loras=[{"name": "noobai_ep11_stabilizer_v0.178_fp16.safetensors"}]))


def test_old_settings_get_commercial_pose_model(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    (tmp_path / "settings.json").write_text(json.dumps({"pose_model": "noob_openpose.safetensors", "pose_strength": 1.0}))
    s = config.load_settings()
    assert s["sale_mode"] is True and s["pose_model"] == "controlnet-openpose-sdxl-1.0.safetensors" and s["pose_strength"] == 1.2
    # 판매용 모드를 한 번 저장한 뒤의 선택은 그대로 둔다
    (tmp_path / "settings.json").write_text(json.dumps({"pose_model": "noob_openpose.safetensors", "sale_mode": False}))
    assert config.load_settings()["pose_model"] == "noob_openpose.safetensors"


def test_sale_mode_refuses_noncommercial():
    job = {"mode": "prompt", "prompt": "1girl", "preset": "noob-eps", "count": 1, "seed": 1}
    with pytest.raises(graphs.JobError, match="판매용 모드"):
        graphs.build(job, PRESETS, settings())
    with pytest.raises(graphs.JobError, match="LoRA"):
        graphs.build(dict(job, preset="wai", loras=[{"name": "MeMax6-noob-vpred.safetensors", "weight": 0.5}]),
                     PRESETS, settings())
    assert graphs.build(job, PRESETS, settings(sale_mode=False))["preset"] == "noob-eps"
    assert graphs.build(dict(job, preset="wai"), PRESETS, settings())["preset"] == "wai"
    with pytest.raises(graphs.JobError, match="ControlNet noob_openpose"):
        graphs.build({"mode": "sheet", "prompt": "1girl", "preset": "wai"}, PRESETS,
                     settings(pose_model="noob_openpose.safetensors"))


def test_px_recipe_outside_repo(tmp_path):
    """px recipe: 저장소 밖에 둔 레시피 파일도 실행된다 (1단계 점검의 'No module named vnlib' 버그)"""
    import subprocess
    import sys
    recipe, out = tmp_path / "recipe_choir.py", tmp_path / "out"
    vn = [sys.executable, str(config.ROOT / "vn.py"), "px", "recipe"]
    subprocess.run(vn + ["--init", "choir", "--profile", "apostate", "--out", str(recipe)], check=True, cwd=tmp_path)
    r = subprocess.run(vn + [str(recipe), "--out", str(out)], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    assert any(out.rglob("*.png"))
