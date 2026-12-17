"""Camera focal length for SAM 3D Body (replaces MoGe-2, whose weights became CC BY-NC-SA 4.0 on 2026-12-11).
focal(): --focal-px, else the shoot's takes.csv `focal_px` column, else SAM 3D Body's own default (image diagonal).
Calibrate a phone once per resolution and mode from a checkerboard video (OpenCV calibrateCamera):
  envs/sam3d/bin/python -s -m motion.camera VIDEO [--board 9x6] [--every 10]
  board = inner corners per row x column of the printed checkerboard; prints the focal length in pixels of the
  decoded (upright) frame, which is what --focal-px and takes.csv want."""
import argparse, csv, json, math
from pathlib import Path


def focal(video, size, focal_px=None):
    """-> {"focal_px", "source"}. video: the original clip (takes.csv sits beside it or one folder up, as in
    shoot/<date>/raw/<name>.mov + shoot/<date>/takes.csv); size: (width, height) of the decoded frames."""
    if focal_px:
        return {"focal_px": float(focal_px), "source": "--focal-px"}
    v = Path(video)
    for p in (v.parent / "takes.csv", v.parent.parent / "takes.csv"):
        if p.is_file():
            with open(p, newline="") as f:
                for row in csv.DictReader(f):
                    if v.stem in (row.get("name"), Path(row.get("original") or "").stem) and (row.get("focal_px") or "").strip():
                        return {"focal_px": float(row["focal_px"]), "source": str(p)}
    return {"focal_px": round(math.hypot(*size), 1), "source": "sam_default"}  # = sam_3d_body prepare_batch default


def calibrate(video, board=(9, 6), every=10):
    import cv2, numpy as np
    obj = np.zeros((board[0] * board[1], 3), np.float32)
    obj[:, :2] = np.mgrid[:board[0], :board[1]].T.reshape(-1, 2)
    cap, pts, n, size = cv2.VideoCapture(str(video)), [], 0, None
    while True:
        ok, img = cap.read()
        if not ok:
            break
        if n % every == 0:
            g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            size = g.shape[::-1]
            found, c = cv2.findChessboardCorners(g, board)
            if found:
                pts.append(cv2.cornerSubPix(g, c, (11, 11), (-1, -1), (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 1e-3)))
        n += 1
    if len(pts) < 5:
        raise SystemExit(f"체커보드를 찾은 프레임이 {len(pts)}개뿐 (5개 이상 필요): --board 칸 수(안쪽 교차점)와 영상을 확인")
    rms, K, *_ = cv2.calibrateCamera([obj] * len(pts), pts, size, None, None)
    return {"focal_px": round(float((K[0, 0] + K[1, 1]) / 2), 1), "fx": round(float(K[0, 0]), 1), "fy": round(float(K[1, 1]), 1),
            "width": size[0], "height": size[1], "frames_used": len(pts), "rms_px": round(float(rms), 3)}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("video")
    p.add_argument("--board", default="9x6", help="안쪽 교차점 수 가로x세로 (예: 9x6)")
    p.add_argument("--every", type=int, default=10, help="N프레임마다 하나씩 쓴다")
    a = p.parse_args()
    print(json.dumps(calibrate(a.video, tuple(int(x) for x in a.board.split("x")), a.every)))
