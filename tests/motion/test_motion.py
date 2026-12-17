"""Motion pipeline unit tests. Run: source scripts/env.sh && PYTHONPATH=. envs/sam3d/bin/python -s -m pytest tests/motion"""
import numpy as np
from scipy.spatial.transform import Rotation

from motion import bvh, provenance


def read_bvh(path):
    """-> hip (T, 3), local rotations (T, bones, 3, 3) in hierarchy order."""
    lines = open(path).read().split("MOTION")[1].strip().splitlines()
    v = np.array([[float(x) for x in s.split()] for s in lines[2:]])
    assert lines[0] == f"Frames: {len(v)}"
    return v[:, :3], Rotation.from_euler("YXZ", v[:, 3:].reshape(-1, 3), degrees=True).as_matrix().reshape(len(v), -1, 3, 3)


def test_bvh_roundtrip(tmp_path):
    T, K = 6, len(bvh.BONES)
    W = Rotation.random(T * K, random_state=1).as_matrix().reshape(T, K, 3, 3)
    hip = np.random.default_rng(0).normal(size=(T, 3))
    bvh.write(tmp_path / "x.bvh", hip, W, 30)
    hip2, L2 = read_bvh(tmp_path / "x.bvh")
    parent = W[:, [max(p, 0) for p in bvh.PARENT]]
    L = np.where(np.array(bvh.PARENT)[None, :, None, None] >= 0, np.swapaxes(parent, -1, -2) @ W, W)
    assert np.abs(hip2 - hip).max() < 1e-4
    assert np.abs(L2 - L[:, list(bvh._dfs(0))]).max() < 1e-4


def _turn_with_noise(T=60, outlier=None):
    rng = np.random.default_rng(2)
    true = Rotation.from_euler("y", np.linspace(0, 90, T)[:, None], degrees=True)
    noisy = Rotation.from_rotvec(rng.normal(scale=np.radians(3), size=(T, 3))) * true
    m = noisy.as_matrix()
    if outlier is not None:  # one frame flipped far away (an occluded hand jumping)
        m[outlier] = (Rotation.from_euler("x", 120, degrees=True) * true[outlier]).as_matrix()
    return np.repeat(m[:, None], 127, 1), rng.normal(scale=0.01, size=(T, 3)), true


def _error(D, true):  # mean angle (deg) of joint 0 from the true motion
    return np.degrees((Rotation.from_matrix(D[:, 0]) * true.inv()).magnitude()).mean()


def test_smooth_presets_order():
    D, root, true = _turn_with_noise()
    assert bvh.smooth(D, root, bvh.SMOOTH["off"])[0] is D
    errs = [_error(bvh.smooth(D, root, bvh.SMOOTH[p])[0], true) for p in ("off", "light", "strong")]
    assert errs[0] > errs[1] > errs[2]


def test_smooth_removes_one_frame_spike():
    D, root, true = _turn_with_noise(outlier=30)
    Ds = bvh.smooth(D, root, bvh.SMOOTH["light"])[0]
    assert np.degrees((Rotation.from_matrix(Ds[30, 0]) * true[30].inv()).magnitude()) < 10


def test_missing_frame_repeats_previous(tmp_path):
    for i in (0, 1, 3):
        np.savez(tmp_path / f"f{i:06d}.npz", x=np.array(i))
    assert [int(z["x"]) for z in bvh.load_frames(tmp_path)] == [0, 1, 1, 3]


def test_collapsed_frames():
    d = np.linspace(0.8, 4, 180)
    frames = [{"pred_cam_t": [0, 0, z], "bbox": [0, 0, 1, 1]} for z in d]
    assert bvh.filter_collapsed(frames, 30)[1]["count"] == 0
    for i, z in ((0, np.nan), (60, 7), (61, 1e11), (179, 0)):
        frames[i] = {"pred_cam_t": [0, 0, z], "bbox": [0, 0, 1, 1]}
    frames[100] = {"pred_cam_t": [0, 0, d[100]], "bbox": [0, 0, 0, 1]}
    clean, report = bvh.filter_collapsed(frames, 30)
    assert report["count"] == 5
    assert clean[0] is frames[1] and clean[60] is frames[59] and clean[61] is frames[59]
    assert clean[100] is frames[99] and clean[179] is frames[178]


def test_collapse_onset_frame():  # owner punch f402: the first collapsing frame is only 1.9x the median distance
    d = np.full(120, 0.78)
    d[60:66] = [1.49, 3.2, 5.8, 5.8, 6.2, 5.4]
    frames = [{"pred_cam_t": [0, 0, z], "bbox": [0, 0, 1, 1]} for z in d]
    clean, report = bvh.filter_collapsed(frames, 30)
    assert report["count"] == 6 and all(clean[i] is frames[59] for i in range(60, 66))


def test_convert_rest_pose_frames(tmp_path):
    for i in range(5):  # the MHR mean body in its rest pose, 5 m in front of the camera
        np.savez(tmp_path / f"f{i:06d}.npz", shape_params=np.zeros(45), mhr_model_params=np.zeros(204),
                 expr_params=np.zeros(72), pred_cam_t=np.array([0, 0, 5.0]))
    assert bvh.convert(tmp_path, tmp_path / "x.bvh", 30, "strong") == 5
    hip, _ = read_bvh(tmp_path / "x.bvh")
    assert np.allclose(hip[:, [0, 2]], 0) and abs(hip[:, 1] - bvh.rest()[0][1, 1]).max() < 0.03  # stands on the floor


def test_level_is_worst_axis():
    assert provenance.record("own", "", "own", "")["license"]["level"] == "ok"
    r = provenance.record("own", "", "third_party", "Magnetic", reasons=["extra"])
    assert r["license"]["level"] == "check"
    assert "안무: 남의 안무 (Magnetic)" in r["license"]["reasons"] and r["license"]["reasons"][-1] == "extra"


def test_hand_grade():
    def frames(left_px):
        return [{"lhand_bbox": np.array([0, 0, p, p]), "rhand_bbox": np.array([0, 0, 100, 100]),
                 "bbox": np.array([0, 0, 50, 700])} for p in left_px]
    assert provenance.hand_grade(frames([100] * 9 + [10]))["grade"] == "A"
    assert provenance.hand_grade(frames([100] * 5 + [10] * 5))["grade"] == "B"
    g = provenance.hand_grade(frames([100] * 4 + [10] * 6))
    assert g["grade"] == "C" and g["person_height_px"] == 700 and g["over64_right"] == 1.0
    assert provenance.hand_grade(frames([100] * 9 + [np.nan]))["over64_left"] == 0.9  # no hand box found: not over 64


def test_info_and_frame(tmp_path, capsys):  # VN Studio 모션 탭이 쓰는 cli info / frame
    import json, cv2
    from motion import cli
    w = cv2.VideoWriter(str(tmp_path / "v.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 24, (64, 48))
    for i in range(12):
        w.write(np.full((48, 64, 3), i * 20, np.uint8))
    w.release()
    cli.main(["info", str(tmp_path / "v.mp4")])
    assert json.loads(capsys.readouterr().out) == {"fps": 24.0, "frames": 12, "duration": 0.5, "width": 64, "height": 48}
    cli.main(["frame", str(tmp_path / "v.mp4"), "0.25", str(tmp_path / "f.jpg")])
    assert cv2.imread(str(tmp_path / "f.jpg")).shape == (48, 64, 3)


def test_flat_feet_lifts_heel_pitch():  # 하이힐: 두 발이 발끝 25° 내린 채 서 있으면 25°를 재서 편다
    T, K = 10, len(bvh.BONES)
    W = np.repeat(np.eye(3)[None, None], T, 0).repeat(K, 1)
    for S in ("Left", "Right"):
        W[:, bvh.NAMES.index(f"{S}Foot")] = Rotation.from_euler("x", 25, degrees=True).as_matrix()  # toes down
    hip = np.tile([0, bvh.rest()[0][1, 1], 0], (T, 1))
    W2, deg = bvh.flat_feet(W, hip, 30)
    assert np.allclose(deg, 25, atol=0.5)
    rise = lambda c: c[:, [0, 2], 1] - c[:, [1, 3], 1]  # heel height above ball, per foot
    t0 = rise(bvh._contacts(np.eye(3)[None, None].repeat(K, 1), hip[:1]))
    assert np.abs(rise(bvh._contacts(W2, hip)) - t0).max() < 0.005 < rise(bvh._contacts(W, hip)).min() - t0.max()
    assert np.allclose(W2[:, bvh.NAMES.index("LeftToeBase")], np.eye(3))  # toes keep their world rotation
