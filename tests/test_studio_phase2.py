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


def _texts(built):
    return [n["inputs"]["text"] for n in built["graph"].values() if n["class_type"] == "CLIPTextEncode"]


def test_style_preset_applies_and_missing_file_is_noop(tmp_path, monkeypatch):
    job = {"mode": "prompt", "prompt": "1girl, knight", "preset": "wai", "count": 1, "seed": 7, "style": "toon"}
    b = graphs.build(job, PRESETS, settings())
    pos, neg = _texts(b)[:2]
    assert pos.startswith("toon (style)") and "1girl, knight" in pos and neg.endswith("realistic, 3d, photo")
    assert b["summary"].startswith("[툰]")
    for mode in ("bg", "icon", "pixel"):
        assert _texts(graphs.build(dict(job, mode=mode, prompt="sword"), PRESETS, settings()))[0].startswith("toon (style)")
    with pytest.raises(graphs.JobError, match="스타일"):
        graphs.build(dict(job, style="nope"), PRESETS, settings())
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)  # styles.json 없음 → 스타일 무시, 예전과 같은 그래프
    plain = graphs.build({k: v for k, v in job.items() if k != "style"}, PRESETS, settings())
    assert graphs.build(job, PRESETS, settings())["graph"] == plain["graph"]


def test_real_style_uses_commercial_preset():
    """「실사」 그림체는 RealVisXL 프리셋(openrail++, 판매 가능)을 고르고 판매용 모드에서도 통과한다"""
    presets = config.load_presets()
    assert config.load_styles()["real"]["preset"] == "realvis" and not config.preset_noncommercial(presets["realvis"])
    b = graphs.build({"mode": "prompt", "prompt": "a knight in a castle", "count": 1, "seed": 3, "style": "real"},
                     presets, settings(sale_mode=True))
    assert b["preset"] == "realvis" and _texts(b)[0].startswith("photo, photorealistic")
    assert any(n.get("inputs", {}).get("ckpt_name") == "RealVisXL_V5.0_fp16.safetensors" for n in b["graph"].values())


def test_project_output_folder():
    job = {"mode": "prompt", "prompt": "1girl", "preset": "wai", "count": 1, "seed": 1}
    assert graphs.build(job, PRESETS, settings())["prefixes"][0].startswith("prompt/")
    assert graphs.build(dict(job, project="dormireve"), PRESETS, settings())["prefixes"][0].startswith("dormireve/prompt/")
    assert {"dormireve", "apostate"} <= set(config.load_projects())
    with pytest.raises(graphs.JobError, match="게임"):
        graphs.build(dict(job, project="nope"), PRESETS, settings())


def test_gallery_classify_project_paths():
    from studio.gallery import classify
    assert classify("dormireve/prompt/a.png") == ("prompt", None)
    assert classify("dormireve/icons/set/64px/a.png") == ("icon_size", None)
    assert classify("dormireve/haru/concept/a.png") == ("concept", "haru")
    assert classify("haru/concept/a.png") == ("concept", "haru")
    assert classify("icons/pixel/a.png") == ("icon", None)
    assert classify("_secret/dormireve/backgrounds/a.png") == ("bg", None)


def test_common_errors_in_korean():
    from studio.jobs import explain, format_exec_error
    assert "메모리" in explain("MPS backend out of memory (MPS allocated: 18 GB)")
    assert "디스크" in explain("OSError: [Errno 28] No space left on device")
    assert "손상" in explain("Error while deserializing header: HeaderTooLarge")
    assert explain("some new failure") == ""
    msg = format_exec_error({"node_id": "5", "exception_message": "Allocation on device", "exception_type": "torch.OutOfMemoryError"},
                            {"5": "1차 생성"})
    assert msg.startswith("'1차 생성' 단계에서") and "메모리가 부족합니다" in msg


def test_finished_job_hides_deleted_outputs(tmp_path, monkeypatch):
    from studio import jobs as jm
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    (tmp_path / "a.png").write_bytes(b"x")
    m = jm.JobManager.__new__(jm.JobManager)
    m.previews = {}
    job = {"id": "j", "status": "done", "outputs": [{"path": "a.png"}, {"path": "gone.png"}]}
    pub = m.public(job)
    assert [o["path"] for o in pub["outputs"]] == ["a.png"] and pub["missing_outputs"] == 1
    assert len(job["outputs"]) == 2  # 기록 자체는 그대로
    assert "missing_outputs" not in m.public(dict(job, status="running"))


def test_px_fx_library_effect_with_recolour(tmp_path):
    """VFX 탭 내보내기 = px fx: pixelfx 라이브러리 ID를 복사 없이 렌더, 색 바꾸기 옵션, 프로필 없으면 색 그대로"""
    from vnlib import pixelpost as pp
    if not (pp.PIXELFX_DIR / "src" / "fx" / "fire" / "torch.js").is_file():
        pytest.skip("pixelfx 없음")
    ice = ["#0b1a33", "#1f6aa5", "#6fd0f0", "#ffffff"]
    rows = pp.run_pixelfx("fire/torch", tmp_path, profile=None, options={"palette": ice})
    assert rows[0]["name"] == "torch" and rows[0]["frames"] > 1 and rows[0]["valid"], rows
    meta = json.loads((tmp_path / "torch.json").read_text())
    assert meta["meta"]["frameSize"] and (tmp_path / "effects_preview.png").is_file()
    rows = pp.run_pixelfx("fire/torch", tmp_path / "apostate", profile="apostate")
    assert rows[0]["valid"], rows[0]["errors"]  # 배교자 마스터 팔레트로 맞춤


def test_motion_clip_lists_inplace_footlock_variants(tmp_path, monkeypatch):
    """motion/cli.py export가 NAME_<보정>[_inplace][_footlock]로 내보내면 목록·Unity 묶음에 모두 보인다"""
    import asyncio
    from studio import motion
    from studio.common import ApiError
    monkeypatch.setattr(motion, "OUT", tmp_path)
    monkeypatch.setattr(motion, "OUTPUT_DIR", tmp_path)
    d = tmp_path / "walk"
    d.mkdir()
    for key, c in (("light", {}), ("light_inplace", {"in_place": True}), ("strong_inplace_footlock", {"in_place": True, "foot_lock": True}),
                   ("light_bogus", {})):
        (d / f"walk_{key}.motion.json").write_text(json.dumps({"cleanup": dict(c, fps=30, frames=10), "license": {"level": "ok"},
                                                                "camera": {"focal_px": 1200.0, "source": "--focal-px"}}))
        (d / f"walk_{key}.fbx").write_bytes(b"x")
        (d / f"walk_{key}.bvh").write_bytes(b"b")
    (tmp_path / "reference_tpose.fbx").write_bytes(b"t")
    m = motion.Motion(None, None, None)
    clip = m._clip(d)
    assert clip["camera"] == {"focal_px": 1200.0, "source": "--focal-px"}
    v = {x["key"]: x for x in clip["variants"]}
    assert set(v) == {"light", "light_inplace", "strong_inplace_footlock"}
    assert v["strong_inplace_footlock"]["foot_lock"] and v["light_inplace"]["in_place"] and not v["light"]["in_place"]
    data, fname = asyncio.run(m.bundle("walk", "strong_inplace_footlock"))
    assert fname == "walk_strong_inplace_footlock_unity.zip" and data[:2] == b"PK"
    import io, zipfile
    names = set(zipfile.ZipFile(io.BytesIO(data)).namelist())
    assert {f"walk_strong_inplace_footlock/walk_strong_inplace_footlock.{x}" for x in ("fbx", "bvh", "motion.json")} <= names
    with pytest.raises(ApiError):
        asyncio.run(m.bundle("walk", "../x"))

    # 다시 내보내기: 발 고정·둘 다(루트+제자리)를 motion.cli 인자로 넘긴다
    (d / "source.json").write_text("{}")
    (d / "frames").mkdir()
    (d / "frames/f000000.npz").write_bytes(b"")
    calls = []

    async def fake_cli(args, timeout):
        calls.append(args)
        return 0, "ok", ""
    monkeypatch.setattr(motion, "run_cli", fake_cli)
    asyncio.run(m.export("walk", {"smooth": "light", "both": True, "in_place": True, "foot_lock": True}))
    assert calls[-1] == ["export", "walk", "--smooth=light", "--both", "--foot-lock"]
    asyncio.run(m.export("walk", {"smooth": "off", "in_place": True, "heels": True}))
    assert calls[-1] == ["export", "walk", "--smooth=off", "--in-place", "--heels"]
    with pytest.raises(ApiError):
        asyncio.run(m.export("walk", {"foot_lock": "maybe"}))


def test_mesh_lists_results_and_waits_for_other_jobs(tmp_path, monkeypatch):
    """3D 탭: output/[게임/]models3d/*.glb를 목록으로, 이미지 작업 중이면 시작하지 않는다"""
    import asyncio
    from studio import mesh
    from studio.common import ApiError
    monkeypatch.setattr(mesh, "OUTPUT_DIR", tmp_path)
    for rel in ("models3d/chair", "dormireve/models3d/cup"):
        g = tmp_path / f"{rel}.glb"
        g.parent.mkdir(parents=True, exist_ok=True)
        g.write_bytes(b"glTF")
        g.with_suffix(".json").write_text(json.dumps({"faces": 10, "device": "mps"}))
    (tmp_path / "models3d/chair_input.png").write_bytes(b"png")
    idle = type("M", (), {"active": lambda self: False})()
    m = mesh.Mesh(None, type("J", (), {"active": {"j1": 1}})(), idle)
    items = {x["name"]: x for x in m.items()}
    assert items["chair"]["project"] == "" and items["chair"]["input_url"] and items["chair"]["meta"]["faces"] == 10
    assert items["cup"]["project"] == "dormireve" and items["cup"]["input_url"] is None
    monkeypatch.setattr(m, "available", lambda: True)
    with pytest.raises(ApiError, match="이미지·모션 작업"):
        asyncio.run(m.make(None))


def test_motion_run_passes_focal_footlock_both(tmp_path, monkeypatch):
    """모션 만들기: 초점 거리·발 고정·둘 다를 motion.cli run 인자로 넘긴다"""
    from studio import motion
    from studio.common import ApiError
    monkeypatch.setattr(motion, "OUT", tmp_path / "motion")
    monkeypatch.setattr(motion, "UPLOADS", tmp_path)
    uid = "u20261217_120000_abcdef.mp4"
    (tmp_path / uid).write_bytes(b"v")
    m = motion.Motion(None, None, None)
    m.state = None
    body = {"upload": uid, "name": "walk", "source": "own", "choreo": "own", "source_note": "직접 촬영", "choreo_note": "걷기", "focal_px": 1234.5, "both": True, "foot_lock": True}
    args, st = m._run_args(body)
    assert "--focal-px=1234.5" in args and "--both" in args and "--foot-lock" in args and "--in-place" not in args
    assert st["options"]["focal_px"] == 1234.5 and st["options"]["both"]
    args, _ = m._run_args(dict(body, focal_px="", both=False, foot_lock=False))
    assert not any(a.startswith(("--focal-px", "--both", "--foot-lock")) for a in args)
    with pytest.raises(ApiError):
        m._run_args(dict(body, focal_px=-3))


def test_motion_export_with_symlinked_output(tmp_path, monkeypatch):
    """output/이 심볼릭 링크(워크트리)여도 다시 내보내기 응답의 클립 정보가 만들어진다 (전에는 rel_posix ValueError → 500)"""
    import asyncio
    from studio import motion
    real = tmp_path / "real"
    (real / "motion/walk/frames").mkdir(parents=True)
    (tmp_path / "output").symlink_to(real)
    out = tmp_path / "output"
    monkeypatch.setattr(motion, "OUT", out / "motion")
    monkeypatch.setattr(motion, "OUTPUT_DIR", out)
    d = out / "motion/walk"
    (d / "source.json").write_text("{}")
    (d / "frames/f000000.npz").write_bytes(b"")
    (d / "walk_light.motion.json").write_text(json.dumps({"cleanup": {"fps": 30, "frames": 10}}))
    (d / "walk_light.fbx").write_bytes(b"x")

    async def fake_cli(args, timeout):
        return 0, "ok", ""
    monkeypatch.setattr(motion, "run_cli", fake_cli)
    res = asyncio.run(motion.Motion(None, None, None).export("walk", {"smooth": "light"}))
    assert res["clip"]["variants"][0]["fbx_url"] == "/files/motion/walk/walk_light.fbx"
