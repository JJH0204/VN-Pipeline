"""도트 후처리 (엔진 불필요): 도트 LoRA로 크게 그린 그림 → 게임에 넣을 실제 픽셀 크기 스프라이트.

  reduce   그림을 게임 속 픽셀 크기로 줄이기 — PixelOE(윤곽선을 살리는 축소). 실측: 141px 인물을 40px로 줄일 때
           면적 평균은 흐리고 최근접은 지저분했고 PixelOE(contrast)만 윤곽·칼라·십자가가 또렷했다.
  snap     LoRA가 정확히 N배 도트로 그린 그림을 1/N로 (블록 중앙값). 이 경우는 PixelOE와 결과가 거의 같아 의존성 없이 처리.
  key      (투명 PNG가 아닐 때) 배경색 제거 → 1비트 알파
  to_palette  고정 팔레트(게임 전체 1개)의 가장 가까운 색으로 — 프레임마다 따로 양자화하면 옷 색이 깜빡인다
  outline  실루엣 바깥에 1픽셀 테두리
  cells / figure_height / anchor / align  한 줄 그림을 프레임으로 자르고, 첫 칸(기준 프레임) 키로 배율을 정하고,
           발 바닥선과 머리 중심을 기준으로 같은 칸에 정렬
  pack     스프라이트 시트 PNG + JSON(프레임 위치·시간·피벗, Aseprite 배열 형식)
  preview  확인용 대조 시트 (최근접 확대, 회색/밝은/어두운 배경)
"""
import json
import sys
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image

from .config import ROOT

SNAPS = ("median", "area", "center")
PIXELOE_SRC = ROOT / "envs" / "src" / "PixelOE" / "src"  # git clone https://github.com/KohakuBlueleaf/PixelOE (Apache-2.0)


def reduce(im, size):
    """RGBA 그림 → size(가로, 세로) 실제 픽셀 RGBA. 색은 PixelOE contrast 축소, 알파는 면적 평균 뒤 절반 기준 1비트."""
    if not (PIXELOE_SRC / "pixeloe").is_dir():
        raise RuntimeError(f"PixelOE가 없습니다: git clone https://github.com/KohakuBlueleaf/PixelOE {PIXELOE_SRC.parent}")
    if str(PIXELOE_SRC) not in sys.path:
        sys.path.insert(0, str(PIXELOE_SRC))
    import cv2
    from pixeloe.legacy.pixelize import pixelize
    im = im.convert("RGBA")
    flat = Image.new("RGBA", im.size, (128, 128, 128, 255))  # 회색 바탕: 밝은 윤곽·어두운 윤곽 모두 대비가 남는다
    flat.alpha_composite(im)
    patch = max(2, round(im.width / size[0]))
    out = pixelize(cv2.cvtColor(np.asarray(flat.convert("RGB")), cv2.COLOR_RGB2BGR), mode="contrast",
                   target_size=size, patch_size=patch, thickness=2, no_upscale=True)
    out = cv2.resize(cv2.cvtColor(out, cv2.COLOR_BGR2RGB), size, interpolation=cv2.INTER_NEAREST)
    alpha = np.asarray(im.getchannel("A").resize(size, Image.Resampling.BOX)) >= 128
    return rgba(out, alpha)


def load_palette(path):
    """팔레트 파일 → (n, 3) uint8. .hex/.txt는 한 줄에 색 하나(#rrggbb, '#' 뒤는 주석 아님 — 색 뒤 공백 이후는 무시), 그림은 쓰인 색 전부."""
    p = Path(path)
    if p.suffix.lower() in (".hex", ".txt"):
        cols = [ln.split()[0].lstrip("#") for ln in p.read_text().splitlines() if ln.strip() and not ln.startswith(";")]
        return np.array([[int(c[i:i + 2], 16) for i in (0, 2, 4)] for c in cols], np.uint8)
    a = np.asarray(Image.open(p).convert("RGB")).reshape(-1, 3)
    return np.unique(a, axis=0)


def snap(im, grid, method="median"):
    """RGB 그림을 1/grid로: 블록의 중앙값(기본 — 블록 가장자리 번짐에 강함) / 면적 평균 / 가운데 점."""
    a = np.asarray(im.convert("RGB"))
    h, w = a.shape[0] // grid, a.shape[1] // grid
    b = a[:h * grid, :w * grid].reshape(h, grid, w, grid, 3).transpose(0, 2, 1, 3, 4).reshape(h, w, grid * grid, 3)
    if method == "area":
        return b.mean(2).round().astype(np.uint8)
    if method == "center":
        return b[:, :, (grid // 2) * grid + grid // 2].copy()
    return np.median(b, axis=2).astype(np.uint8)


def key(rgb, tol=40, hole_tol=14):
    """배경 제거 → 알파(bool, True = 그림). 배경색 = 테두리 픽셀의 중앙값.
    테두리에서 시작해 배경색과 tol 안쪽인 픽셀을 따라 채우고, 갇힌 곳(팔과 몸 사이)은 hole_tol 안쪽만 지운다."""
    h, w, _ = rgb.shape
    a = rgb.astype(int)
    border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    dist = np.abs(a - np.median(border, axis=0)).max(2)
    cand = dist <= tol
    bg = np.zeros((h, w), bool)
    q = deque((y, x) for y in range(h) for x in range(w) if (y in (0, h - 1) or x in (0, w - 1)) and cand[y, x])
    for y, x in q:
        bg[y, x] = True
    while q:
        y, x = q.popleft()
        for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
            if 0 <= ny < h and 0 <= nx < w and cand[ny, nx] and not bg[ny, nx]:
                bg[ny, nx] = True
                q.append((ny, nx))
    return ~(bg | (dist <= hole_tol))


def _oklab(rgb):
    c = rgb.astype(np.float64) / 255
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    lms = np.cbrt(c @ np.array([[0.4122214708, 0.2119034982, 0.0883024619],
                                [0.5363325363, 0.6806995451, 0.2817188376],
                                [0.0514459929, 0.1073969566, 0.6299787005]]))
    return lms @ np.array([[0.2104542553, 1.9779984951, 0.0259040371],
                           [0.7936177850, -2.4285922050, 0.7827717662],
                           [-0.0040720468, 0.4505937099, -0.8086757660]])


def to_palette(rgb, palette):
    """각 픽셀을 팔레트에서 가장 가까운 색으로 (Oklab 거리)."""
    d = ((_oklab(rgb)[:, :, None, :] - _oklab(palette)[None, None]) ** 2).sum(3)
    return palette[d.argmin(2)]


def rgba(rgb, alpha):
    return Image.fromarray(np.dstack([rgb, np.where(alpha, 255, 0).astype(np.uint8)]), "RGBA")


def islands(alpha, keep=1, min_px=6):
    """떨어져 있는 조각 지우기: 큰 덩어리 keep개와 min_px 이상인 것만 남긴다 (배경 찌꺼기·바닥 그림자 조각)."""
    h, w = alpha.shape
    seen = np.zeros((h, w), bool)
    parts = []
    for sy, sx in zip(*np.nonzero(alpha)):
        if seen[sy, sx]:
            continue
        seen[sy, sx] = True
        q, part = deque([(sy, sx)]), []
        while q:
            y, x = q.popleft()
            part.append((y, x))
            for ny in (y - 1, y, y + 1):
                for nx in (x - 1, x, x + 1):
                    if 0 <= ny < h and 0 <= nx < w and alpha[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((ny, nx))
        parts.append(part)
    parts.sort(key=len, reverse=True)
    out = np.zeros((h, w), bool)
    for i, part in enumerate(parts):
        if i < keep or len(part) >= max(min_px, len(parts[0]) // 8):
            ys, xs = zip(*part)
            out[list(ys), list(xs)] = True
    return out


def outline(im, color):
    """실루엣 바깥(상하좌우로 맞닿은 투명 픽셀)에 1픽셀 테두리. 그림이 사방 1픽셀씩 커지므로 여백이 있어야 한다."""
    a = np.asarray(im).copy()
    op = a[:, :, 3] > 0
    edge = np.zeros_like(op)
    edge[1:] |= op[:-1]
    edge[:-1] |= op[1:]
    edge[:, 1:] |= op[:, :-1]
    edge[:, :-1] |= op[:, 1:]
    a[edge & ~op] = tuple(color) + (255,)
    return Image.fromarray(a, "RGBA")


def figure_height(im):
    """불투명 영역의 세로 픽셀 수 (줄끼리 캐릭터 크기를 비교하는 값)"""
    box = im.getchannel("A").point(lambda v: 255 if v >= 128 else 0).getbbox()
    return box[3] - box[1] if box else 0


def cells(im, n):
    """한 줄 그림(RGBA)을 가로 n칸으로."""
    w = im.width // n
    return [im.crop((i * w, 0, (i + 1) * w, im.height)) for i in range(n)]


def anchor(im):
    """프레임의 기준점 (x, y): y = 가장 낮은 불투명 줄의 아래(발 바닥선), x = 위쪽 40%(머리·어깨)의 가로 중심.
    테두리 상자의 중심을 쓰면 팔·다리를 뻗을 때 몸이 튄다."""
    a = np.asarray(im)[:, :, 3] > 0
    ys, xs = np.nonzero(a)
    if not len(ys):
        return im.width // 2, im.height
    top, bottom = ys.min(), ys.max()
    head = ys <= top + (bottom - top) * 0.4
    return int(round(xs[head].mean())), int(bottom) + 1


def sprite_row(im, n, height, palette, outline_color=None, base=0):
    """한 줄 그림(투명 RGBA, n칸) → (실제 픽셀 프레임 목록, 배율). 배율은 base 칸(기준 프레임)의 키가 height 픽셀
    (테두리 포함)이 되도록 줄 전체에 하나 — 모든 줄의 첫 칸을 같은 기준 자세로 그려 두면 줄끼리 크기가 맞는다."""
    cs = cells(im.convert("RGBA"), n)
    h0 = figure_height(cs[base])
    if not h0:
        raise ValueError("기준 칸이 비어 있습니다")
    k = (height - (2 if outline_color is not None else 0)) / h0
    size = (max(1, round(cs[0].width * k)), max(1, round(cs[0].height * k)))
    out = []
    for c in cs:
        a = np.asarray(reduce(c, size))
        f = rgba(to_palette(a[:, :, :3], palette), islands(a[:, :, 3] > 0))
        if outline_color is not None:
            pad = Image.new("RGBA", (f.width + 2, f.height + 2), (0, 0, 0, 0))
            pad.paste(f, (1, 1))
            f = outline(pad, outline_color)
        out.append(f)
    return out, k


def align(frames, size, pivot, anchors=None):
    """프레임마다 기준점을 pivot(칸 안의 발 위치)에 맞춰 size(가로, 세로) 칸에 놓는다. 넘치면 오류."""
    out = []
    for i, im in enumerate(frames):
        ax, ay = anchors[i] if anchors else anchor(im)
        box = im.getbbox()
        if box is None:
            raise ValueError(f"프레임 {i + 1}이 비어 있습니다")
        dx, dy = pivot[0] - ax, pivot[1] - ay
        if box[0] + dx < 0 or box[1] + dy < 0 or box[2] + dx > size[0] or box[3] + dy > size[1]:
            raise ValueError(f"프레임 {i + 1}이 칸 {size[0]}×{size[1]}을 넘습니다 (그림 영역 {box}, 이동 {dx},{dy})")
        cell = Image.new("RGBA", size, (0, 0, 0, 0))
        cell.paste(im, (dx, dy))
        out.append(cell)
    return out


def pack(frames, path, durations, pivot, columns=0, tags=None, extra=None):
    """프레임(같은 크기 RGBA) → path(.png) + 같은 이름 .json. durations: ms(숫자 하나 또는 프레임별), pivot: 칸 안의 (x, y) 픽셀
    (왼쪽 위 기준; JSON의 pivotNormalized는 Unity식 — 왼쪽 아래 기준 0~1),
    tags: [(이름, 첫 프레임, 끝 프레임, 반복 여부)] — 한 시트에 여러 동작을 넣을 때."""
    path = Path(path)
    w, h = frames[0].size
    n = len(frames)
    cols = columns or n
    rows = -(-n // cols)
    sheet = Image.new("RGBA", (w * cols, h * rows), (0, 0, 0, 0))
    if isinstance(durations, (int, float)):
        durations = [durations] * n
    meta = []
    for i, im in enumerate(frames):
        if im.size != (w, h):
            raise ValueError("프레임 크기가 서로 다릅니다")
        x, y = (i % cols) * w, (i // cols) * h
        sheet.paste(im, (x, y))
        meta.append({"filename": f"{path.stem} {i}", "frame": {"x": x, "y": y, "w": w, "h": h},
                     "sourceSize": {"w": w, "h": h}, "duration": int(durations[i])})
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path)
    tags = tags or [(path.stem, 0, n - 1, True)]
    doc = {"frames": meta,
           "meta": {"image": path.name, "size": {"w": sheet.width, "h": sheet.height}, "frameSize": [w, h],
                    "pivot": list(pivot), "pivotNormalized": [round(pivot[0] / w, 4), round(1 - pivot[1] / h, 4)],
                    "columns": cols,
                    "frameTags": [{"name": t[0], "from": t[1], "to": t[2], "loop": bool(t[3])} for t in tags],
                    **(extra or {})}}
    path.with_suffix(".json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    return sheet


PREVIEW_BG = ((128, 128, 128), (232, 226, 210), (24, 20, 18))  # 회색, 밝은 바닥, 어두운 바닥


def preview(rows, path, scale=4, bgs=PREVIEW_BG[:1], gap=2):
    """확인용 대조 시트: rows = [[RGBA 그림, …], …]를 줄마다 나란히, 최근접으로 scale배, 배경색마다 한 번씩
    (가로로 긴 시트는 배경을 위아래로, 세로로 긴 시트는 옆으로 쌓는다)."""
    rows = [r for r in rows if r]
    w = max(sum(im.width + gap for im in r) for r in rows) + gap
    h = sum(max(im.height for im in r) + gap for r in rows) + gap
    down = w >= h
    out = Image.new("RGB", (w, h * len(bgs)) if down else (w * len(bgs), h))
    for b, bg in enumerate(bgs):
        panel = Image.new("RGBA", (w, h), bg + (255,))
        y = gap
        for r in rows:
            x, rh = gap, max(im.height for im in r)
            for im in r:
                im = im.convert("RGBA")
                panel.alpha_composite(im, (x, y + rh - im.height))  # 바닥선 맞춤
                x += im.width + gap
            y += rh + gap
        out.paste(panel.convert("RGB"), (0, b * h) if down else (b * w, 0))
    out = out.resize((out.width * scale, out.height * scale), Image.Resampling.NEAREST)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    out.save(path)
    return out
