"""도트 후처리 자체 검사: ComfyUI·PixelOE 없이 돈다.  실행: <엔진 python> tests/test_pixelpost.py"""
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from vnlib import pixelpost as pp  # noqa: E402

PAL = np.array([[0, 0, 0], [255, 255, 255], [200, 30, 30]], np.uint8)

# snap: 8배 도트 그림 → 블록마다 한 색 (가장자리 번짐 1픽셀은 중앙값이 무시)
big = np.zeros((16, 16, 3), np.uint8)
big[:8, 8:] = (250, 250, 250)
big[0, 8:] = (120, 120, 120)
assert pp.snap(Image.fromarray(big), 8).tolist() == [[[0, 0, 0], [250, 250, 250]], [[0, 0, 0], [0, 0, 0]]]

# key: 테두리와 이어진 배경만 지우고, 테두리로 막힌 안쪽의 다른 색은 남긴다
rgb = np.full((7, 7, 3), 240, np.uint8)
rgb[2:5, 2:5] = 0
rgb[3, 3] = (200, 30, 30)
alpha = pp.key(rgb)
assert alpha.sum() == 9 and alpha[3, 3] and not alpha[0, 0]

# to_palette: 가장 가까운 팔레트 색
assert pp.to_palette(np.array([[[10, 5, 5], [180, 40, 50], [230, 240, 235]]], np.uint8), PAL).tolist() == [PAL[[0, 2, 1]].tolist()]

# anchor/align: 팔을 옆으로 뻗어도 발 바닥선과 머리 중심은 그대로
def figure(arm):
    a = np.zeros((12, 12, 4), np.uint8)
    a[2:10, 4:7] = 255
    if arm:
        a[5, 7:11] = 255
    return Image.fromarray(a, "RGBA")

assert pp.anchor(figure(False)) == pp.anchor(figure(True)) == (5, 10)
cells = pp.align([figure(False), figure(True)], (16, 16), (8, 14))
assert all(np.asarray(c)[13, 7, 3] == 255 and np.asarray(c)[14, 7, 3] == 0 for c in cells)

# outline: 바깥 1픽셀, islands: 작은 조각 제거
o = np.asarray(pp.outline(figure(False), (1, 2, 3)))
assert tuple(o[1, 5]) == (1, 2, 3, 255) and o[2, 5, 0] == 255 and o[0, 5, 3] == 0
m = np.zeros((10, 10), bool)
m[1:8, 1:8] = True
m[9, 9] = True
assert pp.islands(m).sum() == 49

# pack: 시트와 JSON
with tempfile.TemporaryDirectory() as d:
    sheet = pp.pack(cells, Path(d) / "walk.png", 100, (8, 14), tags=[("walk", 0, 1, True)])
    doc = json.loads((Path(d) / "walk.json").read_text())
    assert sheet.size == (32, 16) and doc["frames"][1]["frame"] == {"x": 16, "y": 0, "w": 16, "h": 16}
    assert doc["meta"]["pivot"] == [8, 14] and doc["meta"]["pivotNormalized"] == [0.5, 0.125]
    assert doc["meta"]["frameTags"] == [{"name": "walk", "from": 0, "to": 1, "loop": True}]
    pp.preview([cells], Path(d) / "p.png", scale=2, bgs=pp.PREVIEW_BG)
print("pixelpost ok")
