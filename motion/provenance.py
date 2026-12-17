"""<name>.motion.json: where a clip came from and how it was made. Labels only, never blocks (docs/MOTION_CAPTURE_PLAN.md
「출처 표기」, 「소스 영상 품질 규칙」)."""
import datetime, json
from pathlib import Path

import numpy as np

TABLE = Path(__file__).resolve().parent.parent / "config/motion_licenses.json"
ORDER = ["ok", "check", "no"]
SOURCE = {"own": ("ok", "직접 촬영"), "ai_video": ("ok", "직접 만든 AI 영상"), "third_party": ("check", "남의 영상"),
          "library": ("check", "라이브러리, 약관 확인 필요"), "service": ("check", "서비스, 약관 확인 필요"),
          "unknown": ("check", "출처 불명"), "text": ("ok", "글(프롬프트)로 생성")}
CHOREO = {"own": ("ok", "자체 안무"), "none": ("ok", "안무 아님"), "third_party": ("check", "남의 안무")}


def hand_grade(Z):
    """SAM 3D Body drops its hand-crop refinement when a hand box is 64 px or less, so the share of frames over 64 px
    (the lower of the two hands) is an upper bound on frames with refined hands. A >= 90%, B >= 50%, C below."""
    box = {k: np.stack([z[k] for z in Z]).reshape(len(Z), -1) for k in ("lhand_bbox", "rhand_bbox", "bbox")}
    # a hand the model found no box for comes back as NaN: it counts as not over 64 px
    side = {k: np.nan_to_num(np.minimum(b[:, 2] - b[:, 0], b[:, 3] - b[:, 1])) for k, b in box.items()}  # shorter side, px
    ol, orr = float((side["lhand_bbox"] > 64).mean()), float((side["rhand_bbox"] > 64).mean())
    return {"grade": "A" if min(ol, orr) >= 0.9 else "B" if min(ol, orr) >= 0.5 else "C",
            "over64_left": round(ol, 3), "over64_right": round(orr, 3),
            "median_box_px": [int(np.median(side["lhand_bbox"])), int(np.median(side["rhand_bbox"]))],
            "person_height_px": int(np.median(box["bbox"][:, 3] - box["bbox"][:, 1]))}


def record(source, source_note, choreo, choreo_note, reasons=(), tool="sam3d", **extra):
    """The .motion.json content. Level = the worst of tool, source and choreography."""
    t = json.loads(TABLE.read_text())["tools"][tool]
    (sl, sk), (cl, ck) = SOURCE[source], CHOREO[choreo]
    note = lambda n: f" ({n})" if n else ""
    return {"source": {"type": source, "note": source_note}, "choreography": {"type": choreo, "note": choreo_note},
            "tool": {"estimator": tool, "body_model": t.get("body_model", "mhr")},
            "license": {"level": max((t["level"], sl, cl), key=ORDER.index),
                        "reasons": [f"도구: {t['summary']}", f"원본: {sk}{note(source_note)}", f"안무: {ck}{note(choreo_note)}",
                                    *reasons]},
            **extra, "created": datetime.date.today().isoformat()}
