"""SAM 3D Body per-frame npz -> T-pose BVH with Mixamo bone names (Unity Humanoid maps them on its own).
Every clip uses one fixed skeleton (MHR mean body), so one reference avatar fits all clips: Unity reads a mesh-less FBX's
rest pose from the first animation frame, so clips use "Copy From Other Avatar" with the `tpose()` file.
Rotation retarget: each kept bone gets the world rotation its MHR joint made relative to the MHR rest pose (A-pose),
re-based onto a clean T-pose (arms, hands and finger segments straightened along X, legs straight down). Joints left out
(twists, extra spine, thumb0/pinky0, foot sub-joints) fold into the next kept joint's world rotation."""
import functools, glob, os
from pathlib import Path

import numpy as np, roma, torch
from scipy.ndimage import gaussian_filter1d, maximum_filter1d, median_filter, minimum_filter1d
from scipy.spatial.transform import Rotation

MHR = Path(__file__).resolve().parent.parent / "models/motion/mhr-assets/assets/mhr_model.pt"
# Gaussian sigma in frames after a 5-frame median (removes 1-2 frame spikes); fingers get 2x. strong keeps jitter lowest,
# light keeps more of fast hand motion (strong cut a 3.3 Hz hand wave to 40%).
SMOOTH = {"off": 0, "light": 0.75, "strong": 1.5}
FINGERS = np.r_[43:65, 79:101]  # MHR r/l pinky0 .. thumb_null
# Camera distance vs its ~1 s median: normal clips stay within 1.19x (9 dance/walk clips), a collapse starts at
# 1.9x (owner punch f402) and runs to 1e11, so 1.5x catches the onset frame too.
DISTANCE_RATIO = 1.5


# name, parent, MHR joint for the position, MHR joint for the rotation, MHR joint for the End Site (leaf only)
def _side(S, o):  # o = MHR index offset: left side = right side + 36
    j = lambda i: i + o
    fingers = []
    for f, (a1, a2, a3, end) in {"Thumb": (61, 62, 63, 64), "Index": (56, 57, 58, 59), "Middle": (52, 53, 54, 55),
                                 "Ring": (48, 49, 50, 51), "Pinky": (44, 45, 46, 47)}.items():
        fingers += [(f"{S}Hand{f}1", f"{S}Hand", j(a1), j(a1), None), (f"{S}Hand{f}2", f"{S}Hand{f}1", j(a2), j(a2), None),
                    (f"{S}Hand{f}3", f"{S}Hand{f}2", j(a3), j(a3), j(end))]
    leg = 2 if S == "Left" else 18
    return [(f"{S}Shoulder", "Spine2", j(38), j(38), None), (f"{S}Arm", f"{S}Shoulder", j(39), j(39), None),
            (f"{S}ForeArm", f"{S}Arm", j(40), j(40), None), (f"{S}Hand", f"{S}ForeArm", j(42), j(42), None), *fingers,
            (f"{S}UpLeg", "Hips", leg, leg, None), (f"{S}Leg", f"{S}UpLeg", leg + 1, leg + 1, None),
            (f"{S}Foot", f"{S}Leg", leg + 2, leg + 4, None), (f"{S}ToeBase", f"{S}Foot", leg + 6, leg + 6, -1)]


BONES = [("Hips", None, 1, 1, None), ("Spine", "Hips", 34, 34, None), ("Spine1", "Spine", 35, 35, None),
         ("Spine2", "Spine1", 37, 37, None), ("Neck", "Spine2", 110, 110, None), ("Head", "Neck", 113, 113, 126),
         *_side("Right", 0), *_side("Left", 36)]
NAMES = [b[0] for b in BONES]
PARENT = [NAMES.index(b[1]) if b[1] else -1 for b in BONES]


@functools.cache
def _model():
    return torch.jit.load(str(MHR), map_location="cpu").eval()


def mhr(shape, params, expr):
    with torch.no_grad():
        _, s = _model()(*(torch.tensor(x, dtype=torch.float32) for x in (shape, params, expr)))
    s = s.numpy()
    return s[..., :3] / 100, roma.unitquat_to_rotmat(torch.tensor(s[..., 3:7])).numpy()  # metres (MHR: Y up, +Z front)


@functools.cache
def rest():
    """The fixed skeleton: MHR mean body rest pose (A-pose, soles at y = 0) -> T-pose bone rotations R, joint positions,
    end sites. A straightened bone turns by the smallest rotation that points it (towards its child joint) along the
    target axis, on top of its parent's turn, so bends open in their own plane and the palms end up facing down."""
    P0, G0 = (x[0] for x in mhr(np.zeros((1, 45)), np.zeros((1, 204)), np.zeros((1, 72))))

    def tip(k):
        b = BONES[k]
        if b[4] is not None:
            return P0[b[4]] if b[4] >= 0 else P0[b[2]] + (P0[b[2]] - P0[b[2] - 1]) * 0.6  # toe tip: extend ball dir
        kids = [c for c in range(len(BONES)) if PARENT[c] == k]
        return P0[BONES[next((c for c in kids if "Middle" in NAMES[c]), kids[0])][2]]  # hand points at middle finger

    def target(n):
        if n.endswith(("UpLeg", "Leg")):
            return np.array([0, -1, 0])
        if "Thumb" not in n and any(w in n for w in ("Arm", "Hand")):
            return np.array([1 if n.startswith("Left") else -1, 0, 0])

    R = np.repeat(np.eye(3)[None], len(BONES), 0)
    pos = np.zeros((len(BONES), 3))
    for k, b in enumerate(BONES):  # BONES lists parents before children
        pk = PARENT[k]
        R[k] = R[pk] if pk >= 0 else np.eye(3)
        pos[k] = P0[b[2]] if pk < 0 else pos[pk] + R[pk] @ (P0[b[2]] - P0[BONES[pk][2]])
        t = target(NAMES[k])
        if t is not None:
            R[k] = Rotation.align_vectors([t], [R[k] @ (tip(k) - P0[b[2]])])[0].as_matrix() @ R[k]
    ends = {k: R[k] @ (tip(k) - P0[b[2]]) for k, b in enumerate(BONES) if b[4] is not None}
    return P0, G0, R, pos, ends


def smooth(D, root, sigma):
    """D: (T, 127, 3, 3) joint world rotations, root: (T, 3). 5-frame median, then Gaussian sigma (fingers 2x sigma)."""
    if sigma <= 0:
        return D, root
    T = len(D)
    q = Rotation.from_matrix(D.reshape(-1, 3, 3)).as_quat().reshape(T, -1, 4)
    for t in range(1, T):  # same hemisphere as the previous frame before averaging
        q[t] *= np.where((q[t] * q[t - 1]).sum(-1, keepdims=True) < 0, -1, 1)
    q = median_filter(q, size=(5, 1, 1), mode="nearest")
    qs = gaussian_filter1d(q, sigma, axis=0, mode="nearest")
    qs[:, FINGERS] = gaussian_filter1d(q[:, FINGERS], 2 * sigma, axis=0, mode="nearest")
    D = Rotation.from_quat(qs.reshape(-1, 4)).as_matrix().reshape(D.shape)
    return D, gaussian_filter1d(median_filter(root, size=(5, 1), mode="nearest"), sigma, axis=0, mode="nearest")


def _fk(W, hip):
    """World position of every bone's head on the exported skeleton, (T, bones, 3)."""
    pos = rest()[3]
    X = np.zeros((len(W), len(BONES), 3))
    for k in range(len(BONES)):
        pk = PARENT[k]
        X[:, k] = hip if pk < 0 else X[:, pk] + W[:, pk] @ (pos[k] - pos[pk])
    return X


def _contacts(W, hip):
    """The 4 foot contact points (left heel, left ball, right heel, right ball; heel = MHR subtalar on the Foot bone,
    ball = ToeBase) on the exported skeleton, (T, 4, 3)."""
    P0, _, R, _, _ = rest()
    X = _fk(W, hip)
    out = []
    for S, leg in (("Left", 2), ("Right", 18)):
        f = NAMES.index(f"{S}Foot")
        out += [X[:, f] + W[:, f] @ (R[f] @ (P0[leg + 4] - P0[leg + 2])), X[:, NAMES.index(f"{S}ToeBase")]]
    return np.stack(out, 1)


def flat_feet(W, hip, fps):
    """A dancer in heels stands on the balls of her feet; a character in flat shoes should not. Per foot: the toe-down
    pitch (heel above ball, beyond the T-pose) on frames where the foot carries weight (its ball is the lowest point and
    nearly still); every frame's foot turns up by that much about the ankle. ToeBase keeps its world rotation, so the
    toes stay on the floor; the floor fit in convert() then lowers the body by the heel height. -> W, degrees per foot."""
    C, C0 = _contacts(W, hip), _contacts(np.repeat(np.eye(3)[None, None], len(BONES), 1), [[0, rest()[0][1, 1], 0]])

    def pitch(c, i):  # toe-down angle of the heel -> ball line
        v = c[:, 2 * i + 1] - c[:, 2 * i]
        return np.arctan2(-v[:, 1], np.linalg.norm(v[:, [0, 2]], axis=1)), v * [1, 0, 1]

    W, low, out = W.copy(), C[..., 1].min(1), []
    for i, S in enumerate(("Left", "Right")):
        (p, fwd), ball = pitch(C, i), C[:, 2 * i + 1]
        p = p - pitch(C0, i)[0]
        on = (ball[:, 1] - low < 0.03) & (np.linalg.norm(np.gradient(ball, axis=0), axis=1) * fps < 0.4)
        a = float(np.median(p[on])) if on.any() else 0.0
        axis = np.cross(fwd, [0, 1, 0])  # the foot's lateral axis: turning by +a about it lifts the toes
        f = NAMES.index(f"{S}Foot")
        W[:, f] = Rotation.from_rotvec(axis / np.linalg.norm(axis, axis=1, keepdims=True) * a).as_matrix() @ W[:, f]
        out.append(round(np.degrees(a), 1))
    return W, out


def _runs(m):  # [(start, end)) of the True runs in a bool array
    e = np.flatnonzero(np.diff(np.r_[0, m.astype(int), 0]))
    return list(zip(e[::2], e[1::2]))


def _turn(a, b):  # smallest rotations taking vectors a to b, (T, 3) -> (T, 3, 3)
    a, b = a / np.linalg.norm(a, axis=1, keepdims=True), b / np.linalg.norm(b, axis=1, keepdims=True)
    ax = np.cross(a, b)
    s = np.linalg.norm(ax, axis=1)
    return Rotation.from_rotvec(ax / np.maximum(s, 1e-12)[:, None] * np.arctan2(s, (a * b).sum(1))[:, None]).as_matrix()


def lock_feet(W, hip, fps):
    """Pin planted feet (foot skate). -> W, hip, stats. A foot is planted while its weight-bearing point is within 3 cm
    of the floor (its T-pose height) and moves under 0.4 m/s for at least ~0.13 s. The weight-bearing point is the heel,
    or the ball once the heel is 1.5 cm above it (the foot rolls over the ball); that point stays on its spot, and a
    point taking over the weight mid-plant keeps the spot it has at the switch.
    Gaps under ~0.13 s (height noise) do not split a plant. The foot keeps its world rotation and moves as a whole so
    that point sits on the spot (moving it at most 5 cm); the correction fades in and out over ~0.13 s (longer for a big one: at most
    0.3 m/s), or blends straight into the next plant where the fades would overlap. Where the ankle is then out of the leg's reach (or of the input's own stretch) the hips
    come down just enough (smoothed) instead of snapping the knee straight, and both legs are solved there so a free
    foot does not sink with them. UpLeg and Leg turn by the smallest rotations that put knee and ankle on target, the
    knee bending towards the thigh's front; no other bone changes."""
    W, hip = W.copy(), hip.copy()
    C = _contacts(W, hip)
    h = C[..., 1] - _contacts(np.repeat(np.eye(3)[None, None], len(BONES), 1), [[0, rest()[0][1, 1], 0]])[..., 1]
    v = np.linalg.norm(np.gradient(C, axis=0), axis=-1) * fps
    T, n, t = len(W), max(2, round(0.13 * fps)), np.arange(len(W))
    X, pos = _fk(W, hip), rest()[3]
    legs, stats = [], {"plants": 0}
    for i, S in enumerate(("Left", "Right")):
        u, l, f = (NAMES.index(S + b) for b in ("UpLeg", "Leg", "Foot"))
        ball = h[:, 2 * i] - h[:, 2 * i + 1] > 0.015
        p = np.where(ball, 2 * i + 1, 2 * i)  # weight-bearing contact point per frame
        on = (h[t, p] < 0.03) & (v[t, p] < 0.4)
        for a, b in _runs(~on):  # a frame or two of height noise does not split a plant
            if 0 < a and b < T and b - a < n:
                on[a:b] = True
        plants = []
        for a, b in _runs(on):
            if b - a < n:
                continue
            cuts, off = [a, *(a + 1 + np.flatnonzero(ball[a + 1:b] != ball[a:b - 1])), b], np.zeros((b - a, 3))
            for s_, e in zip(cuts, cuts[1:]):  # a point taking over the weight keeps the spot it has at the switch
                P = C[np.arange(s_, e), p[s_:e]]
                off[s_ - a:e - a] = (P.mean(0) if s_ == a else C[s_, p[s_]] + off[s_ - a - 1]) - P
            # shortcut: a foot that strays over 5 cm from its spot keeps the excess as a slow slide (estimator drift or a
            # shuffle); holding it all made the release a fast knee dip (owner fist f104). Split such plants if it shows.
            off *= np.minimum(1, 0.05 / np.maximum(np.linalg.norm(off, axis=1), 1e-9))[:, None]
            ramp = [max(n, int(np.ceil(np.linalg.norm(o) * fps / 0.3))) for o in (off[0], off[-1])]  # <= 0.3 m/s
            plants.append((a, b, off, *ramp))
        stats["plants"] += len(plants)
        # the correction goes linearly from a plant's edge to zero, or straight to the next plant if their ramps overlap
        x, y = [], []
        for k, (a, b, off, r_in, r_out) in enumerate(plants):
            if k == 0 or a - plants[k - 1][1] > plants[k - 1][4] + r_in:
                x, y = x + [a - r_in - 1], y + [np.zeros(4)]
            x, y = x + list(range(a, b)), y + [np.r_[o, 1] for o in off]
            if k == len(plants) - 1 or plants[k + 1][0] - b > r_out + plants[k + 1][3]:
                x, y = x + [b + r_out], y + [np.zeros(4)]
        y = np.array(y).reshape(-1, 4)  # correction xyz, and 1 where the leg is solved
        corr = np.stack([np.interp(t, x, y[:, j]) for j in range(4)], 1) if x else np.zeros((T, 4))
        legs.append((u, l, f, X[:, f] + corr[:, :3], corr[:, 3] > 0))
    # hips down where a target is out of reach: the drop that brings the hip joint back within reach of it
    drop = np.zeros(T)
    for u, l, f, tg, sel in legs:
        # a leg the input already holds straighter than that is fine as it is: only the extra stretch counts
        L = np.linalg.norm(pos[l] - pos[u]) + np.linalg.norm(pos[f] - pos[l])
        reach = np.clip(np.linalg.norm(X[:, f] - X[:, u], axis=1), 0.98 * L, 0.998 * L)
        d = tg - X[:, u]
        r = np.linalg.norm(d[:, [0, 2]], axis=1)
        need = -d[:, 1] - np.sqrt(np.maximum(reach ** 2 - r ** 2, 0))
        drop = np.maximum(drop, np.where(sel & (np.linalg.norm(d, axis=1) > reach), need, 0))
    drop = gaussian_filter1d(maximum_filter1d(drop, 2 * n + 1, mode="nearest"), n / 2, mode="nearest")
    hip[:, 1] -= drop
    X = _fk(W, hip)
    stats["hip_drop_cm_max"], stats["clamped_frames"] = round(float(drop.max()) * 100, 1), 0
    for u, l, f, tg, sel in legs:
        sel = sel | (drop > 0)  # lowered hips: a free foot keeps its place too, not sinking with them
        l1, l2 = np.linalg.norm(pos[l] - pos[u]), np.linalg.norm(pos[f] - pos[l])
        H, K = X[:, u], X[:, l]
        d = np.linalg.norm(tg - H, axis=1)
        dc = np.clip(d, abs(l1 - l2) + 1e-4, (l1 + l2) * 0.999)
        stats["clamped_frames"] += int((sel & (dc != d)).sum())
        tg = H + (tg - H) / d[:, None] * dc[:, None]
        axis = (tg - H) / dc[:, None]
        # the knee bends towards the thigh's front (+Z): within 2 deg (median, max 7.5) of the knee's own bend direction
        # on real clips, and unlike the knee's own offset it stays defined on a straight leg
        pole = W[:, u] @ [0, 0, 1]
        pole -= (pole * axis).sum(1, keepdims=True) * axis
        pole /= np.linalg.norm(pole, axis=1, keepdims=True)
        x = (l1 ** 2 - l2 ** 2 + dc ** 2) / (2 * dc)
        K2 = H + axis * x[:, None] + pole * np.sqrt(np.maximum(l1 ** 2 - x ** 2, 0))[:, None]
        W[sel, u] = _turn(K - H, K2 - H)[sel] @ W[sel, u]
        K1 = H + W[:, u] @ (pos[l] - pos[u])
        W[sel, l] = _turn(K1 + W[:, l] @ (pos[f] - pos[l]) - K1, tg - K1)[sel] @ W[sel, l]
    return W, hip, stats


def load_frames(frames):
    """f<index>.npz files in order; a missing index (no person found) repeats the previous frame, keeping the timing."""
    files = {int(Path(f).stem[1:]): f for f in glob.glob(os.path.join(frames, "f*.npz"))}
    if not files:
        raise SystemExit(f"no f*.npz in {frames}")
    Z, last = [], None
    for i in range(min(files), max(files) + 1):
        last = np.load(files[i]) if i in files else last
        Z.append(last)
    return Z


def filter_collapsed(Z, fps):
    """Replace invalid estimates before retargeting and floor fitting, without changing frame timing."""
    distance = np.array([float(z["pred_cam_t"][2]) for z in Z])
    invalid = ~np.isfinite(distance) | (distance <= 0)
    bbox = np.array([np.asarray(z["bbox"]).reshape(-1)[:4] if "bbox" in z else [0, 0, 1, 1] for z in Z])
    degenerate = ~np.isfinite(bbox).all(axis=1) | (bbox[:, 2] <= bbox[:, 0]) | (bbox[:, 3] <= bbox[:, 1])
    valid = ~(invalid | degenerate)
    window = min(len(Z), max(1, round(fps)))
    spike = np.zeros(len(Z), dtype=bool)
    for i in range(len(Z)):
        start = min(max(0, i - window // 2), len(Z) - window)
        local = distance[start:start + window][valid[start:start + window]]
        if valid[i] and len(local):
            median = np.median(local)
            spike[i] = distance[i] > DISTANCE_RATIO * median or distance[i] < median / DISTANCE_RATIO
    reasons = {"invalid_camera_distance": invalid, "degenerate_bbox": degenerate, "camera_distance_outlier": spike}
    bad = invalid | degenerate | spike
    good = np.flatnonzero(~bad)
    if not len(good):
        raise ValueError("모든 프레임이 무너져 대체할 정상 프레임이 없다")
    filled = list(Z)
    last = int(good[0])
    for i in range(len(Z)):
        if bad[i]:
            filled[i] = Z[last]
        else:
            last = i
    ranges = []
    for reason, mask in reasons.items():
        bounds = np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)
        ranges.extend({"reason": reason, "frames": [int(a), int(b - 1)],
                       "seconds": [round(a / fps, 3), round((b - 1) / fps, 3)]} for a, b in bounds)
    return filled, {"enabled": True, "count": int(bad.sum()), "ranges": ranges,
                    "threshold": {"window_seconds": window / fps, "distance_ratio": DISTANCE_RATIO}}


def convert(frames, out, fps, smooth_preset="light", in_place=False, heels=False, data=None, foot_lock=False):
    """npz frames -> BVH. Root: hips position from the camera translation (x, z relative to the first frame, y
    absolute), so travel is real only with a fixed camera; in_place drops horizontal travel; heels flattens the feet
    of a dancer in high heels (flat_feet); foot_lock pins planted feet (lock_feet)."""
    P0, G0, R, pos, ends = rest()
    Z = filter_collapsed(load_frames(frames), fps)[0] if data is None else data
    P, G = mhr(*(np.stack([z[k] for z in Z]) for k in ("shape_params", "mhr_model_params", "expr_params")))
    D = G @ np.swapaxes(G0, -1, -2)[None]  # world rotation each joint made relative to rest, (T, 127, 3, 3)
    cam = np.stack([z["pred_cam_t"] for z in Z]) * [1, -1, -1]  # camera coords (y down, z forward) -> MHR axes
    root = (P + cam[:, None])[:, 1] - (P + cam[:, None])[:1, 1] * [1, 0, 1]
    if in_place:
        root[:, [0, 2]] = 0
    D, root = smooth(D, root, SMOOTH[smooth_preset])
    W = D[:, [b[3] for b in BONES]] @ np.swapaxes(R, -1, -2)[None]  # target world rotation per bone
    if heels:
        W, deg = flat_feet(W, root, fps)
        print(f"힐 보정: 발끝 내림 왼발 {deg[0]}° 오른발 {deg[1]}°를 폈다", flush=True)
    # Floor, measured on the exported skeleton (SAM's leg lengths change from frame to frame): how far the lowest
    # contact point sits above its T-pose height; the floor is the 1 s running minimum of that, smoothed. Feet touch
    # it, short hops stay in the air, slow drift (camera errors) goes away.
    c = (_contacts(W, root) - _contacts(np.repeat(np.eye(3)[None, None], len(BONES), 1), [[0, P0[1, 1], 0]]))[..., 1].min(1)
    root[:, 1] -= gaussian_filter1d(minimum_filter1d(c, max(1, round(fps)), mode="nearest"), fps / 4, mode="nearest")
    if foot_lock:
        W, root, st = lock_feet(W, root, fps)
        print(f"발 고정: 디딤 {st['plants']}번, 엉덩이 최대 {st['hip_drop_cm_max']} cm 내림, 다리 길이로 자른 프레임 {st['clamped_frames']}", flush=True)
    write(out, root, W, fps)
    return len(Z)


def tpose(out):
    """One-frame T-pose of the same skeleton: the reference for Unity's Humanoid avatar."""
    write(out, np.array([[0, rest()[0][1, 1], 0]]), np.repeat(np.eye(3)[None, None], len(BONES), 1), 30)


def write(out, hip, W, fps):
    """hip: (T, 3) metres, W: (T, bones, 3, 3) world rotations relative to the T-pose. Euler YXZ, unwrapped."""
    P0, _, _, pos, ends = rest()
    T = len(W)
    L = np.swapaxes(np.where(np.array(PARENT)[None, :, None, None] >= 0, W[:, np.maximum(PARENT, 0)], np.eye(3)), -1, -2) @ W
    eul = np.unwrap(Rotation.from_matrix(L.reshape(-1, 3, 3)).as_euler("YXZ", degrees=True).reshape(T, len(BONES), 3),
                    period=360, axis=0)
    lines = ["HIERARCHY"]

    def joint(k, depth):
        t = "\t" * depth
        # root OFFSET = rest hip height (channels stay absolute; Blender subtracts it), so the rest pose stands on the floor
        off = pos[k] - pos[PARENT[k]] if PARENT[k] >= 0 else np.array([0, P0[1, 1], 0])
        lines.append(f"{t}{'ROOT' if PARENT[k] < 0 else 'JOINT'} {NAMES[k]}\n{t}{{\n{t}\tOFFSET {off[0]:.6f} {off[1]:.6f} {off[2]:.6f}")
        lines.append(f"{t}\tCHANNELS " + ("6 Xposition Yposition Zposition " if PARENT[k] < 0 else "3 ") + "Yrotation Xrotation Zrotation")
        for c in (c for c in range(len(BONES)) if PARENT[c] == k):
            joint(c, depth + 1)
        if k in ends:
            e = ends[k]
            lines.append(f"{t}\tEnd Site\n{t}\t{{\n{t}\t\tOFFSET {e[0]:.6f} {e[1]:.6f} {e[2]:.6f}\n{t}\t}}")
        lines.append(f"{t}}}")

    joint(0, 0)
    seq = list(_dfs(0))
    lines.append(f"MOTION\nFrames: {T}\nFrame Time: {1 / fps:.6f}")
    lines += [" ".join(f"{v:.4f}" for v in [*hip[t], *eul[t, seq].reshape(-1)]) for t in range(T)]
    Path(out).write_text("\n".join(lines) + "\n")


def _dfs(k):  # depth-first order matching the hierarchy text
    yield k
    for c in range(len(BONES)):
        if PARENT[c] == k:
            yield from _dfs(c)
