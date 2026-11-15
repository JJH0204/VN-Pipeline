"""SAM 3D Body on a video -> one npz (+ small overlay jpg) per frame for one person. Runs in envs/sam3d.
The person: in the first frame the detected box nearest `pick`, then every `det_every` frames the detected box that
overlaps most with the box carried over from the last frame (multi-person dance videos). Between detections the box
is the last frame's 2D keypoint extent with the margins the detector box had."""
import os, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC, MODELS = ROOT / "envs/src", ROOT / "models/motion"
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
os.environ.setdefault("HF_HUB_CACHE", str(MODELS / "hf-cache/hub"))  # MoGe-2 weights
os.environ.setdefault("SAM3D_DINOV3_DIR", str(SRC / "dinov3"))      # local clone: torch.hub's GitHub lookup hits the rate limit
os.environ["PYOPENGL_PLATFORM"] = ""                                 # the repo defaults to EGL, which macOS lacks
sys.path.insert(0, str(SRC / "sam-3d-body"))

import cv2, imageio.v2 as iio, numpy as np, torch  # noqa: E402
from sam_3d_body import load_sam_3d_body, SAM3DBodyEstimator  # noqa: E402
from tools.build_detector import HumanDetector  # noqa: E402
from tools.build_fov_estimator import FOVEstimator  # noqa: E402
from tools.vis_utils import visualizer  # noqa: E402

# MPS has no float64: make pymomentum's skeleton-state backend default to float32.
import pymomentum.backend.skel_state_backend as _b  # noqa: E402
_orig = _b.global_skel_state_from_local_skel_state
_b.global_skel_state_from_local_skel_state = lambda *a, **k: _orig(*a, **{**k, "use_double_precision": False})


def iou(a, b):
    inter = np.prod(np.clip(np.minimum(a[2:], b[2:]) - np.maximum(a[:2], b[:2]), 0, None))
    return inter / (np.prod(a[2:] - a[:2]) + np.prod(b[2:] - b[:2]) - inter)


def kp_extent(o):
    k = o["pred_keypoints_2d"]
    e = np.r_[k.min(0), k.max(0)]
    return e, np.r_[e[2] - e[0], e[3] - e[1]][[0, 1, 0, 1]]


def overlay(bgr, o, width=960):
    """vertices splatted as points (pinhole, principal point = image centre) + 2D skeleton, scaled down to `width`."""
    h, w = bgr.shape[:2]
    v = o["pred_vertices"] + o["pred_cam_t"]
    uv = (v[:, :2] / v[:, 2:3] * float(o["focal_length"]) + [w / 2, h / 2]).astype(int)
    ok = (uv[:, 0] >= 0) & (uv[:, 0] < w) & (uv[:, 1] >= 0) & (uv[:, 1] < h)
    img = bgr.copy()
    img[uv[ok, 1], uv[ok, 0]] = (255, 190, 110)
    img = cv2.addWeighted(bgr, 0.4, cv2.dilate(img, np.ones((2, 2), np.uint8)), 0.6, 0)
    k = np.concatenate([o["pred_keypoints_2d"], np.ones((len(o["pred_keypoints_2d"]), 1))], axis=-1)
    img = visualizer.draw_skeleton(img, k).astype(np.uint8)
    return cv2.resize(img, (width, round(h * width / w))) if w > width else img


def estimate(video, out, pick=None, det_every=8, device="mps"):
    dev = torch.device(device)
    model, cfg = load_sam_3d_body(str(MODELS / "sam-3d-body-dinov3/model.ckpt"), device=dev,
                                  mhr_path=str(MODELS / "mhr-assets/assets/mhr_model.pt"))
    det = HumanDetector(name="vitdet", device=torch.device("cpu"), path=str(MODELS / "detectors"))  # ViTDet hangs on MPS
    fov = FOVEstimator(name="moge2", device=dev)
    est = SAM3DBodyEstimator(sam_3d_body_model=model, model_cfg=cfg, human_detector=det, human_segmentor=None,
                             fov_estimator=fov)
    K, f = [], fov.get_cam_intrinsics  # fixed lens: reuse the first frame's intrinsics
    fov.get_cam_intrinsics = lambda img, **k: K[0] if K else (K.append(f(img, **k)) or K[0])
    os.makedirs(out, exist_ok=True)
    box = margin = None
    for n, rgb in enumerate(iio.get_reader(video)):
        t, bgr, detect, note = time.time(), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), False, ""
        if box is None or (det_every and n % det_every == 0):
            c = det.run_human_detection(bgr, det_cat_id=0, bbox_thr=0.5, nms_thr=0.3, default_to_full_image=False)
            if len(c) and box is None:
                centre = (c[:, :2] + c[:, 2:]) / 2  # boxes come sorted by x: without a pick, the leftmost person
                k = int(np.argmin(np.linalg.norm(centre - (pick if pick is not None else centre[0]), axis=1)))
                box, detect = c[k:k + 1].astype(np.float32), True
            elif len(c):
                ov = [iou(x, box[0]) for x in c]
                k = int(np.argmax(ov))
                note = f" det iou={ov[k]:.2f}" + ("" if ov[k] > 0.3 else " kept")
                if ov[k] > 0.3:
                    box, detect = c[k:k + 1].astype(np.float32), True
            if box is None:  # nobody found (e.g. a stylized 3D character): the whole image is the box
                box, detect = np.array([[0, 0, bgr.shape[1], bgr.shape[0]]], dtype=np.float32), True
        outs = est.process_one_image(rgb, bboxes=box)
        if not outs:
            print(f"f{n:06d} no person (export repeats the previous frame)", flush=True)
            continue
        o = outs[0]
        e, s = kp_extent(o)
        if detect:
            margin = (box[0] - e) / s
        box = np.clip(e + margin * s, 0, np.tile(bgr.shape[1::-1], 2))[None].astype(np.float32)
        np.savez_compressed(os.path.join(out, f"f{n:06d}.npz"),
                            **{k: np.asarray(v) for k, v in o.items() if k != "pred_vertices"
                               and isinstance(v, (np.ndarray, np.generic, list, tuple, float, int))})
        cv2.imwrite(os.path.join(out, f"f{n:06d}.jpg"), overlay(bgr, o))
        print(f"f{n:06d} {time.time() - t:.2f}s{note}", flush=True)
