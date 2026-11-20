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


def look(bgr, b):
    """Colour signature of what is in box b (HSV histogram), to tell crossing dancers apart by their clothes and hair."""
    x0, y0, x1, y1 = (int(v) for v in b)
    roi = cv2.cvtColor(bgr[max(0, y0):max(y0 + 1, y1), max(0, x0):max(x0 + 1, x1)], cv2.COLOR_BGR2HSV)
    h = cv2.calcHist([roi], [0, 1, 2], None, [12, 4, 4], [0, 180, 0, 256, 0, 256])
    return cv2.normalize(h, h).flatten()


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
    box = margin = anchor = ref = None  # anchor: the last box a detection confirmed; ref: the person's colour signature
    for n, rgb in enumerate(iio.get_reader(video)):
        t, bgr, detect, note = time.time(), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), False, ""
        if box is None or (det_every and n % det_every == 0):
            c = det.run_human_detection(bgr, det_cat_id=0, bbox_thr=0.5, nms_thr=0.3, default_to_full_image=False)
            if len(c) and box is None:
                centre = (c[:, :2] + c[:, 2:]) / 2  # boxes come sorted by x: without a pick, the leftmost person
                k = int(np.argmin(np.linalg.norm(centre - (pick if pick is not None else centre[0]), axis=1)))
                box, detect = c[k:k + 1].astype(np.float32), True
                ref = look(bgr, box[0])
            elif len(c):
                # Match against where a detection last confirmed the person: the box carried between detections
                # follows the estimate and can drift off when other dancers cross in front (fancams).
                ova, ovc = [iou(x, anchor) for x in c], [iou(x, box[0]) for x in c]
                k = int(np.argmax(ova)) if max(ova) > 0.3 else int(np.argmax(ovc))
                near = [i for i in range(len(c)) if max(ova[i], ovc[i]) > 0.3]
                if len(near) > 1:  # dancers crossing: both boxes overlap ours, so pick by colour
                    sim = {i: cv2.compareHist(ref, look(bgr, c[i]), cv2.HISTCMP_CORREL) for i in near}
                    k = max(sim, key=sim.get)
                    note = f" look={sim[k]:.2f}/{min(sim.values()):.2f}"
                elif len(near) == 1:  # unambiguous: let the signature follow slow lighting changes
                    ref = 0.9 * ref + 0.1 * look(bgr, c[k])
                best = max(ova[k], ovc[k])
                # the only person in view but no overlap: re-anchor on them (close-ups, where the estimated body
                # runs out of the frame)
                drifted = best <= 0.3 and len(c) == 1
                note = f" det iou={best:.2f}" + (" re-anchored" if drifted else "" if best > 0.3 else " kept") + note
                if best > 0.3 or drifted:
                    box, detect = c[k:k + 1].astype(np.float32), True
            if box is None:  # nobody found (e.g. a stylized 3D character): the whole image is the box
                box, detect = np.array([[0, 0, bgr.shape[1], bgr.shape[0]]], dtype=np.float32), True
            if detect:
                anchor = box[0].copy()
            if ref is None:  # nobody was detected in the first frame: the signature of the full-image box
                ref = look(bgr, box[0])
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
