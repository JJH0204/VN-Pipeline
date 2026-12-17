"""모션 가져오기 (scripts/blender/import_to_bvh.py, motion.cli import). Blender가 있어야 한다 (없으면 건너뜀).
Run: source scripts/env.sh && PYTHONPATH=. envs/sam3d/bin/python -s -m pytest tests/motion/test_motion_import.py"""
import json
import os
import re
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from motion import bvh, cli

BLENDER = os.environ.get("VN_BLENDER") or str(cli.ROOT.parent / "Applications/Blender.app/Contents/MacOS/Blender")
pytestmark = pytest.mark.skipif(not os.path.exists(BLENDER), reason="Blender 없음")


def fk(path):
    """BVH → {뼈 이름: (T, 3) 세계 위치}. 채널 순서는 관절마다 파일에 적힌 대로."""
    head, motion = Path(path).read_text().split("MOTION")
    joints, stack = [], []
    for line in head.splitlines():
        w = line.split()
        if w[:1] in (["ROOT"], ["JOINT"]):
            joints.append({"name": w[1], "parent": stack[-1] if stack else None})
        elif w[:1] == ["End"]:
            joints.append(None)
        elif w[:1] == ["OFFSET"] and joints[-1]:
            joints[-1]["off"] = np.array(w[1:4], float)
        elif w[:1] == ["CHANNELS"] and joints[-1]:
            joints[-1]["ch"] = w[2:]
        elif w[:1] == ["{"]:
            stack.append(joints[-1]["name"] if joints[-1] else None)
        elif w[:1] == ["}"]:
            stack.pop()
    joints = [j for j in joints if j]
    v = np.array([[float(x) for x in s.split()] for s in motion.strip().splitlines()[2:]])
    out, rot, col = {}, {}, 0
    for j in joints:
        ch = v[:, col:col + len(j["ch"])]
        col += len(j["ch"])
        pos = np.array([ch[:, j["ch"].index(a + "position")] if a + "position" in j["ch"] else np.full(len(v), o)
                        for a, o in zip("XYZ", j["off"])]).T
        order = "".join(c[0] for c in j["ch"] if c.endswith("rotation"))
        R = Rotation.from_euler(order, ch[:, [j["ch"].index(c + "rotation") for c in order]], degrees=True).as_matrix()
        p = j["parent"]
        if p is None:
            out[j["name"]], rot[j["name"]] = pos, R
        else:
            out[j["name"]] = out[p] + np.einsum("tij,tj->ti", rot[p], pos)
            rot[j["name"]] = rot[p] @ R
    return out


@pytest.fixture
def clip_fbx(tmp_path, monkeypatch):
    """이 파이프라인의 표준 골격 BVH(무작위 동작) → Mixamo식 접두사를 붙여 FBX로 (bvh_to_fbx.py)"""
    monkeypatch.setenv("VN_BLENDER", BLENDER)
    T, K = 8, len(bvh.BONES)
    rng = np.random.default_rng(3)
    W = Rotation.from_rotvec(rng.normal(scale=0.4, size=(T * K, 3))).as_matrix().reshape(T, K, 3, 3)
    hip = np.c_[np.linspace(0, 0.5, T), np.full(T, 0.95), np.zeros(T)]
    bvh.write(tmp_path / "src.bvh", hip, W, 30)
    text = (tmp_path / "src.bvh").read_text()
    (tmp_path / "rig.bvh").write_text(re.sub(r"(ROOT|JOINT) (\w+)", r"\1 mixamorig:\2", text))
    cli.blender(tmp_path / "rig.bvh", tmp_path / "rig.fbx")
    return tmp_path


def test_import_fbx_matches_source(clip_fbx):
    d = clip_fbx
    cli.clip_import(d / "rig.fbx", "clip", d / "out", "library", "시험", "none", "")
    a, b = fk(d / "src.bvh"), fk(d / "out/clip/clip_off.bvh")
    assert set(bvh.NAMES) <= set(b)  # 접두사가 떨어지고 표준 이름만
    for n in ("Hips", "Head", "LeftHand", "RightFoot", "LeftHandIndex3"):
        assert a[n].shape == b[n].shape
        assert np.abs(a[n] - b[n]).max() < 1e-3, n  # 같은 동작 (1 mm 이내)
    m = json.loads((d / "out/clip/clip_off.motion.json").read_text())
    assert m["tool"]["estimator"] == "import" and m["license"]["level"] == "check" and m["cleanup"]["frames"] == 8
    assert (d / "out/clip/clip_off.fbx").is_file()


def test_import_failure_leaves_no_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("VN_BLENDER", BLENDER)
    (tmp_path / "bad.bvh").write_text("HIERARCHY\nROOT Pelvis2\n{\n\tOFFSET 0 0 0\n\tCHANNELS 3 Xposition Yposition Zposition\n"
                                      "\tEnd Site\n\t{\n\t\tOFFSET 0 1 0\n\t}\n}\nMOTION\nFrames: 1\nFrame Time: 0.033\n0 0 0\n")
    with pytest.raises(SystemExit, match="표준 뼈가 없습니다"):
        cli.clip_import(tmp_path / "bad.bvh", "bad", tmp_path / "out", "own", "", "none", "")
    assert not (tmp_path / "out/bad").exists()


def test_studio_text_refused_in_sale_mode_and_import_endpoint(tmp_path, monkeypatch):
    """POST /api/motion/text는 판매용 모드에서 403, /api/motion/import는 BVH를 받아 클립 목록에 올린다"""
    import asyncio
    from aiohttp import FormData, web
    from aiohttp.test_utils import TestClient, TestServer
    from studio import motion
    from studio.common import ApiError
    from vnlib import config

    monkeypatch.setenv("VN_BLENDER", BLENDER)
    monkeypatch.setattr(motion, "OUT", tmp_path / "motion")
    monkeypatch.setattr(motion, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(motion, "UPLOADS", tmp_path / "up")
    m = motion.Motion(type("Hub", (), {"publish": lambda *a: None})(), None, type("Jobs", (), {"active": {}})())
    body = {"prompt": "a person waves.", "name": "draft1"}
    monkeypatch.setattr(config, "load_settings", lambda: {"sale_mode": True})
    with pytest.raises(ApiError) as e:
        asyncio.run(m.text_start(body))
    assert e.value.status == 403 and "판매용" in str(e.value)
    monkeypatch.setattr(config, "load_settings", lambda: {"sale_mode": False})
    monkeypatch.setattr(m, "_launch", lambda args, st: (args, st))
    args, st = asyncio.run(m.text_start(dict(body, prompt="-x", seconds=3)))
    assert args[-3:] == ["--", "-x", "draft1"] and f"--out={motion.OUT}" in args and st["kind"] == "text"

    bvh.write(tmp_path / "walk.bvh", np.c_[np.linspace(0, 1, 4), np.full(4, 0.9), np.zeros(4)],
              np.repeat(np.eye(3)[None, None], 4, 0).repeat(len(bvh.BONES), 1), 30)

    async def go():
        async def imp(request):
            try:
                return web.json_response(await m.import_clip(request))
            except ApiError as e:
                return web.json_response({"error": str(e)}, status=e.status)
        app = web.Application()
        app.router.add_post("/imp", imp)
        async with TestClient(TestServer(app)) as c:
            def form(fname, name):
                f = FormData()
                for k, v in (("name", name), ("source", "own"), ("source_note", "직접"), ("choreo", "none"), ("choreo_note", "걷기")):
                    f.add_field(k, v)
                f.add_field("file", (tmp_path / "walk.bvh").read_bytes(), filename=fname)
                return f
            bad = await c.post("/imp", data=form("walk.mp4", "x"))
            ok = await c.post("/imp", data=form("walk.bvh", "walk"))
            return bad.status, ok.status, await ok.json()

    bad, status, res = asyncio.run(go())
    assert bad == 415 and status == 200, res
    clip = res["clip"]
    assert clip["tool"] == "import" and clip["license"]["level"] == "ok" and clip["variants"][0]["smooth"] == "off"
    assert clip["variants"][0]["fbx_url"] and clip["src_url"] is None and clip["frames_url"] is None
    assert json.loads((tmp_path / "motion/walk/walk_off.motion.json").read_text())["original"] == "walk.bvh"
    assert not any(motion.UPLOADS.iterdir())  # 올린 임시 파일은 지운다
