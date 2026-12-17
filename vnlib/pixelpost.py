"""도트 후처리·검수·내보내기·목업·이펙트·출처 기록 (엔진 불필요).

  load_profile / list_profiles  게임별 아트 프로필(해상도, PPU, 마스터 팔레트, 테두리·빛 규칙, 캐릭터 칸·피벗·부착점, 하지 말 것)
  reduce       그림을 실제 픽셀 크기로 축소 — 비정수 배율은 PixelOE(contrast), LoRA 8배 도트의 정확한 1/8 축소는 면적 평균(box)도 가능
  to_palette   고정 마스터 팔레트(게임 전체 1개)의 가장 가까운 색으로 (Oklab 거리 — 프레임별 양자화 깜빡임 방지)
  outline      실루엣 바깥 1픽셀 테두리
  align / pack 발 바닥선·머리 중심 정렬 + Unity PixelArtImporter.cs 호환 시트 PNG + JSON(frameSize, columns, pivotNormalized, frameTags, attach)
  validate_sheet / validate_character_sheets  팔레트 밖 색·반투명 픽셀·테두리 규칙·잘못된 칸 크기·동작 간 피벗 흔들림·JSON 계약 위반 검사
  preview / compose_mockup / compare_sheets   회색·밝은·어두운 배경 1x/3x 대조 시트, 타깃 해상도 목업 합성기, 버전 비교 시트
  run_pixelfx  T7의 Node + pixelfx로 이펙트 코드(.js) 렌더 → 마스터 팔레트·1비트 알파 시트 변환
  record_provenance / check_models_license / write_provenance_markdown  에셋별 모델·LoRA·시드·명령·도구 버전·라이선스 판정 자동 기록
"""
import datetime
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .config import ROOT, find_model

PIXELOE_SRC = ROOT / "envs" / "src" / "PixelOE" / "src"  # git clone https://github.com/KohakuBlueleaf/PixelOE (Apache-2.0)
PIXELFX_DIR = ROOT / "envs" / "src" / "pixelfx"          # git clone https://github.com/patch-gg/pixelfx (MIT, 크레딧 필요)
NODE_BIN = ROOT / "envs" / "tools" / "node" / "bin"
PROFILE_DIR = ROOT / "profiles"

PREVIEW_BG = ((128, 128, 128), (232, 226, 210), (24, 20, 18))  # 회색, 밝은 바닥, 어두운 바닥

# 학습된 라이선스 판정표 (배교자 v1~v3 실측 및 검증 결과)
LICENSES = {
    "waiIllustriousSDXL_v170.safetensors": {
        "name": "WAI-illustrious-SDXL v17.0",
        "level": "ok",
        "commercial": True,
        "license": "Civitai (Image, RentCivit 허용 / 모델 재판매 불가)",
        "note": "생성한 그림의 상업적 이용 허용. 기반 Illustrious-XL(Fair AI Public License 1.0-SD) 원문은 별도 확인 권장.",
    },
    "wai": {
        "name": "프리셋 wai (WAI-illustrious-SDXL v17.0)",
        "level": "ok",
        "commercial": True,
        "license": "Civitai (생성물 상업 이용 허용)",
        "note": "생성한 그림의 상업적 이용 허용.",
    },
    "SakuLike_ILXL.safetensors": {
        "name": "PixelArt - SakuLike_ILXL v0.1 (Civitai 1788100)",
        "level": "grey",
        "commercial": True,
        "license": "Civitai (Sell 허용, 크레딧 불필요) — 회색 지대 기록",
        "note": "결과물 판매 허용 표기. 회색 지대(차단하지 않고 기록): 학습 자료가 특정 작가(sakuemonq) 화풍을 딴 다른 LoRA로 만든 AI 그림임.",
    },
    "controlnet-openpose-sdxl-1.0.safetensors": {
        "name": "xinsir controlnet-openpose-sdxl-1.0",
        "level": "ok",
        "commercial": True,
        "license": "Apache-2.0",
        "note": "상업용 게임 에셋 포즈 제어에 사용 가능 (권장 강도 1.2).",
    },
    "noob_openpose.safetensors": {
        "name": "Laxhar noob_openpose",
        "level": "forbidden",
        "commercial": False,
        "license": "표기 없음 (비상업 간주)",
        "note": "저장소에 라이선스 표기가 없으며 NoobAI 팀 모델이므로 상업용 게임 에셋에 사용 금지 (xinsir ControlNet 사용 권장).",
    },
    "NoobAI-XL-Vpred-v1.0.safetensors": {
        "name": "NoobAI-XL Vpred 1.0",
        "level": "forbidden",
        "commercial": False,
        "license": "비상업 (결과물 포함 상업적 이용 금지)",
        "note": "생성 결과물을 포함해 모든 상업적 이용 금지. 게임 에셋에 사용 금지.",
    },
    "NoobAI-XL-v1.1.safetensors": {
        "name": "NoobAI-XL 1.1",
        "level": "forbidden",
        "commercial": False,
        "license": "비상업 (결과물 포함 상업적 이용 금지)",
        "note": "생성 결과물을 포함해 모든 상업적 이용 금지. 게임 에셋에 사용 금지.",
    },
    "noob": {"name": "프리셋 noob (NoobAI-XL)", "level": "forbidden", "commercial": False,
             "license": "비상업", "note": "결과물 포함 상업적 이용 금지. 게임 에셋에 사용 금지."},
    "noob-hq": {"name": "프리셋 noob-hq (NoobAI-XL)", "level": "forbidden", "commercial": False,
                "license": "비상업", "note": "결과물 포함 상업적 이용 금지. 게임 에셋에 사용 금지."},
    "noob-eps": {"name": "프리셋 noob-eps (NoobAI-XL)", "level": "forbidden", "commercial": False,
                 "license": "비상업", "note": "결과물 포함 상업적 이용 금지. 게임 에셋에 사용 금지."},
    "birefnet.safetensors": {
        "name": "BiRefNet (배경 제거)",
        "level": "ok",
        "commercial": True,
        "license": "MIT (원 저장소 ZhengPeng7/BiRefNet)",
        "note": "배경 제거(--cutout) 도구로 사용.",
    },
    "PixelOE": {
        "name": "PixelOE (KohakuBlueleaf/PixelOE)",
        "level": "ok",
        "commercial": True,
        "license": "Apache-2.0",
        "note": "윤곽선을 살리는 픽셀 축소 도구.",
    },
    "pixelfx": {
        "name": "pixelfx (patch-gg/pixelfx)",
        "level": "credit_required",
        "commercial": True,
        "credit_required": True,
        "license": "MIT (© 2026 Patch, © 2026 Hugo Duprez) — 크레딧 필수, 'Patch Pixel' 글꼴 제외",
        "note": "이펙트 렌더러. 게임 크레딧에 MIT 라이선스 전문 표기 필수. 저장소의 글꼴 'Patch Pixel'은 MIT 밖이므로 절대 사용 금지.",
    },
    "ComfyUI": {"name": "ComfyUI", "level": "ok", "commercial": True, "license": "GPL-3.0 (도구로만 사용)", "note": "생성 엔진."},
    "Node.js": {"name": "Node.js", "level": "ok", "commercial": True, "license": "MIT", "note": "pixelfx 실행 런타임."},
    "Galmuri": {
        "name": "Galmuri (갈무리 한글 픽셀 글꼴, v2.40.4)",
        "level": "credit_required",
        "commercial": True,
        "credit_required": True,
        "license": "SIL Open Font License 1.1 (© 2019–2025 Lee Minseo, github.com/quiple/galmuri)",
        "note": "상업용 게임 임베딩 및 배포 가능. OFL 1.1 전문(Assets/Art/Fonts/OFL.txt) 및 저작권 표기 포함.",
    },
}


# ---------------------------------------------------------------------- 프로필 & 팔레트
def parse_hex(s):
    h = str(s).strip().lstrip("#")
    if len(h) != 6:
        raise ValueError(f"6자리 16진수 색(rrggbb)이어야 합니다: {s}")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def list_profiles():
    if not PROFILE_DIR.is_dir():
        return []
    out = []
    for p in sorted(PROFILE_DIR.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if not d.get("palette"):
                continue  # 도트 게임 프로필이 아님 (Studio 게임 선택 전용, 예: dormireve)
            out.append({"id": d.get("id") or p.stem, "name": d.get("name") or p.stem,
                        "resolution": d.get("resolution"), "ppu": d.get("ppu"),
                        "tone": d.get("tone", ""), "characters": list((d.get("characters") or {}).keys()),
                        "path": str(p)})
        except Exception:
            continue
    return out


def load_profile(ref="apostate"):
    """프로필 ID('apostate'), JSON 경로, 또는 dict → 프로필 dict."""
    if isinstance(ref, dict):
        return ref
    p = Path(str(ref))
    if not p.is_file():
        p = PROFILE_DIR / f"{ref}.json"
    if not p.is_file():
        raise ValueError(f"게임 프로필을 찾을 수 없습니다: {ref} ({PROFILE_DIR})")
    data = json.loads(p.read_text(encoding="utf-8"))
    data.setdefault("id", p.stem)
    data["_path"] = str(p)
    return data


def load_palette(path_or_profile):
    """팔레트 파일(.hex/.txt/.png/.json) 또는 프로필 ID/dict → (n, 3) uint8."""
    if isinstance(path_or_profile, np.ndarray):
        return path_or_profile
    if isinstance(path_or_profile, dict):
        cols = [parse_hex(c["hex"] if isinstance(c, dict) else c[0]) for c in path_or_profile["palette"]]
        return np.array(cols, np.uint8)
    p = Path(str(path_or_profile))
    if not p.is_file() and (PROFILE_DIR / f"{path_or_profile}.json").is_file():
        return load_palette(load_profile(path_or_profile))
    if p.suffix.lower() == ".json":
        return load_palette(json.loads(p.read_text(encoding="utf-8")))
    if p.suffix.lower() in (".hex", ".txt"):
        cols = [ln.split()[0].lstrip("#") for ln in p.read_text(encoding="utf-8").splitlines()
                if ln.strip() and not ln.strip().startswith(";")]
        return np.array([[int(c[i:i + 2], 16) for i in (0, 2, 4)] for c in cols], np.uint8)
    a = np.asarray(Image.open(p).convert("RGB")).reshape(-1, 3)
    return np.unique(a, axis=0)


def load_named_palette(path_or_profile):
    """이름이 붙은 팔레트 → OrderedDict 성격의 {name: (r, g, b)}."""
    if isinstance(path_or_profile, dict):
        return {(c["name"] if isinstance(c, dict) else c[1]): parse_hex(c["hex"] if isinstance(c, dict) else c[0])
                for c in path_or_profile.get("palette", [])}
    p = Path(str(path_or_profile))
    if not p.is_file() and (PROFILE_DIR / f"{path_or_profile}.json").is_file():
        return load_named_palette(load_profile(path_or_profile))
    if p.suffix.lower() == ".json":
        return load_named_palette(json.loads(p.read_text(encoding="utf-8")))
    out = {}
    for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines()):
        parts = ln.strip().split()
        if parts and not parts[0].startswith(";"):
            out[parts[1] if len(parts) > 1 else f"c{i}"] = parse_hex(parts[0])
    return out


def profile_bgs(profile=None):
    if not profile:
        return PREVIEW_BG
    prof = load_profile(profile) if not isinstance(profile, dict) else profile
    bgs = prof.get("backgrounds") or {}
    return (tuple(bgs.get("grey", PREVIEW_BG[0])),
            tuple(bgs.get("light", PREVIEW_BG[1])),
            tuple(bgs.get("dark", PREVIEW_BG[2])))


def save_palette_png(palette, path, cell=32, cols=8):
    """마스터 팔레트 견본 PNG 저장."""
    pal = load_palette(palette)
    n = len(pal)
    cols = min(cols, n)
    rows = -(-n // cols)
    im = Image.new("RGB", (cols * cell, rows * cell), (0, 0, 0))
    for i, rgb in enumerate(pal):
        x, y = (i % cols) * cell, (i // cols) * cell
        im.paste(Image.new("RGB", (cell, cell), tuple(int(v) for v in rgb)), (x, y))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return im


# ---------------------------------------------------------------------- 축소·팔레트·정렬
def reduce(im, size, method="pixeloe"):
    """RGBA 그림 → size(가로, 세로) 실제 픽셀 RGBA.
    method='pixeloe'(기본): 비정수 축소에서 윤곽·작은 장식을 살리는 PixelOE contrast 축소.
    method='box': 면적 평균 축소 (도트 LoRA의 8배 도트를 정확히 1/8로 줄이거나 PixelOE 없이 쓸 때).
    method='auto': 정확한 1/8 정수 축소이거나 PixelOE가 없으면 box, 그 외에는 pixeloe."""
    im = im.convert("RGBA")
    alpha = np.asarray(im.getchannel("A").resize(size, Image.Resampling.BOX)) >= 128
    if method == "auto":
        exact_eighth = (im.width == size[0] * 8 and im.height == size[1] * 8)
        method = "box" if exact_eighth or not (PIXELOE_SRC / "pixeloe").is_dir() else "pixeloe"
    if method == "box":
        flat = Image.new("RGBA", im.size, (128, 128, 128, 255))
        flat.alpha_composite(im)
        rgb = np.asarray(flat.convert("RGB").resize(size, Image.Resampling.BOX))
        return rgba(rgb, alpha)
    if not (PIXELOE_SRC / "pixeloe").is_dir():
        raise RuntimeError(f"PixelOE가 없습니다: git clone https://github.com/KohakuBlueleaf/PixelOE {PIXELOE_SRC.parent}")
    if str(PIXELOE_SRC) not in sys.path:
        sys.path.insert(0, str(PIXELOE_SRC))
    import cv2
    from pixeloe.legacy.pixelize import pixelize
    flat = Image.new("RGBA", im.size, (128, 128, 128, 255))  # 회색 바탕: 밝은 윤곽·어두운 윤곽 모두 대비가 남는다
    flat.alpha_composite(im)
    patch = max(2, round(im.width / size[0]))
    out = pixelize(cv2.cvtColor(np.asarray(flat.convert("RGB")), cv2.COLOR_RGB2BGR), mode="contrast",
                   target_size=size, patch_size=patch, thickness=2, no_upscale=True)
    out = cv2.resize(cv2.cvtColor(out, cv2.COLOR_BGR2RGB), size, interpolation=cv2.INTER_NEAREST)
    return rgba(out, alpha)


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


def sprite_row(im, n, height, palette, outline_color=None, base=0, method="pixeloe"):
    """한 줄 그림(투명 RGBA, n칸) → (실제 픽셀 프레임 목록, 배율). 배율은 base 칸(기준 프레임)의 키가 height 픽셀
    (테두리 포함)이 되도록 줄 전체에 하나 — 모든 줄의 첫 칸을 같은 기준 자세로 그려 두면 줄끼리 크기가 맞는다."""
    cs = cells(im.convert("RGBA"), n)
    h0 = figure_height(cs[base])
    if not h0:
        raise ValueError("기준 칸이 비어 있습니다")
    k = (height - (2 if outline_color is not None else 0)) / h0
    size = (max(1, round(cs[0].width * k)), max(1, round(cs[0].height * k)))
    pal = load_palette(palette)
    out = []
    for c in cs:
        a = np.asarray(reduce(c, size, method=method))
        f = rgba(to_palette(a[:, :, :3], pal), islands(a[:, :, 3] > 0))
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


# ---------------------------------------------------------------------- 내보내기 계약 (Unity PixelArtImporter.cs 호환)
def from_pivot(pt, pivot):
    """칸 왼쪽 위 기준 픽셀 [x, y] → 피벗(발) 기준 픽셀 [x - px, py - y] (오른쪽 +, 위 +)."""
    return None if pt is None else [int(pt[0]) - int(pivot[0]), int(pivot[1]) - int(pt[1])]


def _is_point(v):
    return isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v)


def attach_meta(pivot, attach=None, pieces=None, hover=None, n_frames=None):
    """Unity PixelArtImporter.cs 호환 메타데이터 조립:
    meta.attach 에는 이름마다 [x, y] 점 하나 또는 프레임별 ([x, y] | null) 목록만 넣는다(점이 아닌 값이 들어가면 임포터가 멈춤).
    피벗 기준 좌표는 meta.attachFromPivot, 부속 스프라이트 정보는 meta.pieces, 부유 높이는 meta.hover 로 분리한다."""
    out = {}
    if attach:
        clean, rel = {}, {}
        for name, val in attach.items():
            if val is None:
                continue
            if _is_point(val):
                pt = [int(val[0]), int(val[1])]
                clean[name] = pt
                rel[name] = from_pivot(pt, pivot)
            elif isinstance(val, (list, tuple)) and all(p is None or _is_point(p) for p in val):
                if n_frames is not None and len(val) != n_frames:
                    raise ValueError(f"meta.attach.{name} 길이({len(val)})가 프레임 수({n_frames})와 다릅니다")
                pts = [None if p is None else [int(p[0]), int(p[1])] for p in val]
                clean[name] = pts
                rel[name] = [from_pivot(p, pivot) for p in pts]
            else:
                raise ValueError(f"meta.attach.{name} 에는 [x, y] 좌표 또는 프레임별 좌표 목록만 넣을 수 있습니다 (PixelArtImporter 계약): {val!r}")
        if clean:
            out["attach"] = clean
            out["attachFromPivot"] = rel
    if pieces:
        out["pieces"] = pieces
    if hover is not None:
        out["hover"] = hover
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
    if len(durations) != n:
        raise ValueError(f"durations 개수({len(durations)})가 프레임 수({n})와 다릅니다")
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
    ext = dict(extra or {})
    if "attach" in ext and "attachFromPivot" not in ext:
        ext.update(attach_meta(pivot, ext.get("attach"), ext.get("pieces"), ext.get("hover"), n_frames=n))
    doc = {"frames": meta,
           "meta": {"image": path.name, "size": {"w": sheet.width, "h": sheet.height}, "frameSize": [w, h],
                    "pivot": [int(pivot[0]), int(pivot[1])],
                    "pivotNormalized": [round(pivot[0] / w, 4), round(1 - pivot[1] / h, 4)],
                    "columns": cols,
                    "frameTags": [{"name": t[0], "from": int(t[1]), "to": int(t[2]), "loop": bool(t[3])} for t in tags],
                    **ext}}
    path.with_suffix(".json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return sheet


# ---------------------------------------------------------------------- 검증기 (팔레트·1비트 알파·테두리·칸 크기·피벗·JSON 계약)
def validate_image(im, palette=None, outline_color=None):
    """RGBA 그림 규칙 검사 → 한국어 오류 문자열 목록 (빈 목록이면 통과)."""
    errs = []
    a = np.asarray(im.convert("RGBA"))
    alphas = set(np.unique(a[:, :, 3]).tolist())
    if not alphas <= {0, 255}:
        semi = int(((a[:, :, 3] > 0) & (a[:, :, 3] < 255)).sum())
        errs.append(f"반투명 픽셀 {semi}개 발견 (1비트 알파 위반: 알파 값 {sorted(alphas - {0, 255})[:5]})")
    op = a[:, :, 3] > 0
    if not op.any():
        errs.append("불투명 픽셀이 하나도 없는 빈 그림입니다")
        return errs
    if palette is not None:
        pal = load_palette(palette)
        allowed = {tuple(int(v) for v in c) for c in pal}
        used = {tuple(int(v) for v in c) for c in np.unique(a[op][:, :3], axis=0)}
        bad = sorted(used - allowed)
        if bad:
            hexes = ["#{:02x}{:02x}{:02x}".format(*c) for c in bad[:6]]
            errs.append(f"마스터 팔레트 밖의 색 {len(bad)}종 발견: {', '.join(hexes)}")
    if outline_color is not None:
        oc = parse_hex(outline_color) if isinstance(outline_color, str) else tuple(int(v) for v in outline_color)
        # 불투명 픽셀 중 상하좌우에 투명 픽셀(또는 캔버스 경계)과 맞닿은 바깥 테두리 픽셀 검사
        # (죽음 연출의 피 웅덩이나 공격 궤적 잔상처럼 테두리 없는 일부 효과를 허용하기 위해 외곽의 절반 이상이 테두리 색인지 검사)
        pad = np.pad(op, 1, constant_values=False)
        rim = op & (~pad[:-2, 1:-1] | ~pad[2:, 1:-1] | ~pad[1:-1, :-2] | ~pad[1:-1, 2:])
        rim_cols = a[rim][:, :3]
        matched = int(np.all(rim_cols == oc, axis=1).sum())
        if len(rim_cols) > 0 and matched < len(rim_cols) * 0.5:
            errs.append(f"바깥 테두리 규칙 위반: 외곽 픽셀 {len(rim_cols)}개 중 지정 테두리 색(#{oc[0]:02x}{oc[1]:02x}{oc[2]:02x})이 {matched}개뿐입니다")
    return errs


def _resolve_char_spec(profile=None, char_id=None, palette=None, cell=None, pivot=None, outline_color=None):
    prof = load_profile(profile) if profile else None
    if prof and palette is None:
        palette = load_palette(prof)
    ch = (prof.get("characters") or {}).get(char_id) if (prof and char_id) else None
    if ch:
        if cell is None and ch.get("cell"):
            cell = tuple(ch["cell"])
        if pivot is None and ch.get("pivot"):
            pivot = tuple(ch["pivot"])
        if outline_color is None and ch.get("outline"):
            outline_color = ch["outline"]
    return prof, ch, palette, cell, pivot, outline_color


def validate_sheet(path, profile=None, char_id=None, palette=None, cell=None, pivot=None, outline_color=None, require_json=True):
    """시트 PNG(+ 같은 이름 .json)를 프로필과 Unity PixelArtImporter.cs 계약에 맞춰 검사한다."""
    path = Path(path)
    _, _, palette, cell, pivot, outline_color = _resolve_char_spec(profile, char_id, palette, cell, pivot, outline_color)
    errs = []
    if not path.is_file():
        return {"ok": False, "path": str(path), "errors": [f"파일이 없습니다: {path}"], "frames": 0, "cell": None, "pivot": None}
    im = Image.open(path)
    w, h = im.size
    errs.extend(validate_image(im, palette=palette, outline_color=outline_color))
    jpath = path.with_suffix(".json")
    if not jpath.is_file():
        if require_json:
            errs.append(f"시트 JSON 파일이 없습니다: {jpath.name}")
        return {"ok": not errs, "path": str(path), "errors": errs, "frames": 1, "cell": [w, h], "pivot": None}
    try:
        doc = json.loads(jpath.read_text(encoding="utf-8"))
    except Exception as e:
        errs.append(f"JSON 파싱 실패 ({jpath.name}): {e}")
        return {"ok": False, "path": str(path), "errors": errs, "frames": 0, "cell": None, "pivot": None}

    frames = doc.get("frames")
    meta = doc.get("meta")
    if not isinstance(frames, list) or not frames:
        errs.append("JSON 'frames'가 비어 있거나 배열이 아닙니다")
        frames = []
    if not isinstance(meta, dict):
        errs.append("JSON 'meta' 객체가 없습니다")
        meta = {}

    fs = meta.get("frameSize")
    cols = meta.get("columns")
    got_pivot = meta.get("pivot")
    pnorm = meta.get("pivotNormalized")
    sz = meta.get("size")

    if not (_is_point(fs) and fs[0] > 0 and fs[1] > 0):
        errs.append(f"meta.frameSize 가 올바르지 않습니다: {fs!r}")
        fw, fh = w, h
    else:
        fw, fh = int(fs[0]), int(fs[1])
        if cell is not None and [fw, fh] != [int(cell[0]), int(cell[1])]:
            errs.append(f"칸 크기 불일치: 시트 {fw}×{fh} != 기준 {cell[0]}×{cell[1]}")

    if isinstance(sz, dict) and (sz.get("w") != w or sz.get("h") != h):
        errs.append(f"meta.size({sz})가 실제 PNG 크기({w}×{h})와 다릅니다")
    if not isinstance(cols, int) or cols <= 0:
        errs.append(f"meta.columns 가 양의 정수가 아닙니다: {cols!r}")
    elif frames and (w != fw * cols or h != fh * (-(-len(frames) // cols))):
        errs.append(f"시트 크기({w}×{h})가 칸({fw}×{fh}) × 열({cols})·프레임({len(frames)})과 맞지 않습니다")

    if not _is_point(got_pivot):
        errs.append(f"meta.pivot 이 [x, y] 좌표가 아닙니다: {got_pivot!r}")
    else:
        px, py = float(got_pivot[0]), float(got_pivot[1])
        if not (0 <= px <= fw and 0 <= py <= fh):
            errs.append(f"meta.pivot({got_pivot})이 칸({fw}×{fh}) 밖입니다")
        if cell is not None or pivot is not None:
            if pivot is not None and [int(px), int(py)] != [int(pivot[0]), int(pivot[1])]:
                errs.append(f"피벗 불일치: 시트 {got_pivot} != 기준 {list(pivot)}")
        exp_norm = [round(px / fw, 4), round(1 - py / fh, 4)]
        if not (_is_point(pnorm) and abs(pnorm[0] - exp_norm[0]) <= 1e-3 and abs(pnorm[1] - exp_norm[1]) <= 1e-3):
            errs.append(f"meta.pivotNormalized({pnorm})가 Unity 기준값({exp_norm}, 왼쪽 아래 원점)과 다릅니다")

    for i, f in enumerate(frames):
        r = (f or {}).get("frame") or {}
        dur = (f or {}).get("duration")
        if not all(isinstance(r.get(k), int) for k in ("x", "y", "w", "h")):
            errs.append(f"frames[{i}].frame 이 정수 사각형이 아닙니다: {r!r}")
        elif (r["w"], r["h"]) != (fw, fh) or r["x"] < 0 or r["y"] < 0 or r["x"] + r["w"] > w or r["y"] + r["h"] > h:
            errs.append(f"frames[{i}].frame({r})이 칸 크기({fw}×{fh}) 또는 시트 경계({w}×{h})와 맞지 않습니다")
        if not isinstance(dur, (int, float)) or dur <= 0:
            errs.append(f"frames[{i}].duration({dur!r})은 양수(ms)여야 합니다")

    tags = meta.get("frameTags")
    if not isinstance(tags, list) or not tags:
        errs.append("meta.frameTags 가 비어 있거나 배열이 아닙니다")
    else:
        for t in tags:
            if not isinstance(t, dict) or not isinstance(t.get("name"), str) or not isinstance(t.get("loop"), bool):
                errs.append(f"meta.frameTags 항목 형식 오류: {t!r}")
            elif not (isinstance(t.get("from"), int) and isinstance(t.get("to"), int) and 0 <= t["from"] <= t["to"] < len(frames)):
                errs.append(f"meta.frameTags 구간 오류({t!r}): 프레임 수 {len(frames)}")

    att = meta.get("attach")
    if att is not None:
        if not isinstance(att, dict):
            errs.append("meta.attach 는 객체여야 합니다")
        else:
            for k, v in att.items():
                if _is_point(v):
                    continue
                if isinstance(v, list) and len(v) == len(frames) and all(p is None or _is_point(p) for p in v):
                    continue
                errs.append(f"meta.attach.{k} 계약 위반: PixelArtImporter.cs 는 [x, y] 또는 길이 {len(frames)}의 ([x, y]|null) 배열만 읽습니다 (현재 값: {v!r})")

    ns = meta.get("nineSlice")
    if ns is not None:
        if not (isinstance(ns, (list, tuple)) and len(ns) == 4 and all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in ns)):
            errs.append(f"meta.nineSlice 는 [left, bottom, right, top] 음이 아닌 정수 4개여야 합니다: {ns!r}")
        elif ns[0] + ns[2] > fw or ns[1] + ns[3] > fh:
            errs.append(f"meta.nineSlice({ns}) 테두리 합이 칸 크기({fw}×{fh})를 넘습니다")

    return {"ok": not errs, "path": str(path), "errors": errs, "frames": len(frames),
            "cell": [fw, fh] if _is_point(fs) else None, "pivot": list(got_pivot) if _is_point(got_pivot) else None,
            "nineSlice": list(ns) if isinstance(ns, (list, tuple)) and len(ns) == 4 else None}


def _is_preview_png(p):
    s = p.stem.lower()
    return (p.name.endswith(".preview.png")
            or any(s.endswith(k) for k in ("_preview", "_preview_1x", "_1x", "_x3", "_check"))
            or any(s.startswith(k) for k in ("mockup", "compare_", "palette")))


def _expand_validate_paths(paths):
    if isinstance(paths, (str, Path)):
        paths = [paths]
    out = []
    for item in paths:
        p = Path(item)
        if p.is_dir():
            out.extend(sorted(f for f in p.rglob("*.png") if not _is_preview_png(f)))
        else:
            out.append(p)
    return out


def _collect_piece_stems(prof, paths):
    pieces = set()
    if prof:
        for ch in (prof.get("characters") or {}).values():
            for pinfo in (ch.get("pieces") or {}).values():
                sp = (pinfo or {}).get("sprite")
                if isinstance(sp, dict):
                    pieces.update(Path(str(v)).stem.lower() for v in sp.values() if v)
                elif isinstance(sp, str):
                    pieces.add(Path(sp).stem.lower())
    for p in paths:
        jp = Path(p).with_suffix(".json")
        if jp.is_file():
            try:
                doc = json.loads(jp.read_text(encoding="utf-8"))
                for pinfo in ((doc.get("meta") or {}).get("pieces") or {}).values():
                    sp = (pinfo or {}).get("sprite")
                    if isinstance(sp, dict):
                        pieces.update(Path(str(v)).stem.lower() for v in sp.values() if v)
                    elif isinstance(sp, str):
                        pieces.add(Path(sp).stem.lower())
            except Exception:
                pass
    return pieces


def validate_character_sheets(paths, profile=None, char_id=None, palette=None, cell=None, pivot=None, outline_color=None):
    """한 캐릭터(또는 폴더)의 여러 동작 시트와 부속 소품을 검사하고, 같은 캐릭터의 동작 시트 사이에만 칸 크기·피벗 일관성을 확인한다."""
    targets = _expand_validate_paths(paths)
    prof = load_profile(profile) if profile else None
    pal = load_palette(palette if palette is not None else prof) if (palette is not None or prof) else None
    chars_map = {k.lower(): k for k in (prof.get("characters") or {})} if prof else {}
    piece_stems = _collect_piece_stems(prof, targets)
    has_any_json = any(Path(p).with_suffix(".json").is_file() for p in targets)

    target_cids = set()
    if char_id:
        target_cids.add(char_id.lower())
    for p in targets:
        pref = Path(p).stem.split("_")[0].lower()
        if pref in chars_map:
            target_cids.add(pref)
    if not target_cids and not prof:
        prefs = [Path(p).stem.split("_")[0].lower() for p in targets
                 if "_" in Path(p).stem and Path(p).stem.lower() not in piece_stems and Path(p).with_suffix(".json").is_file()]
        counts = {k: prefs.count(k) for k in set(prefs) if prefs.count(k) >= 2}
        if len(counts) == 1 and len(targets) > next(iter(counts.values())):
            target_cids.update(counts.keys())

    has_prefixed = {cid: any(Path(p).stem.lower().startswith(f"{cid}_") for p in targets) for cid in target_cids}

    results = []
    by_char = {}
    for p in targets:
        p = Path(p)
        stem_low = p.stem.lower()
        pref = stem_low.split("_")[0]
        has_json = p.with_suffix(".json").is_file()

        is_prop = (stem_low in piece_stems) or (not has_json and has_any_json)
        file_cid = None
        if not is_prop:
            if char_id:
                cid_low = char_id.lower()
                if has_prefixed.get(cid_low) and not stem_low.startswith(f"{cid_low}_"):
                    is_prop = True
                else:
                    file_cid = chars_map.get(cid_low, char_id)
            elif pref in chars_map and stem_low.startswith(f"{pref}_"):
                file_cid = chars_map[pref]
            elif pref in target_cids and stem_low.startswith(f"{pref}_"):
                file_cid = pref
            elif not prof and (cell is not None or pivot is not None or not target_cids):
                file_cid = "default"
            else:
                is_prop = True

        if is_prop:
            r = validate_sheet(p, profile=prof, char_id=None, palette=pal,
                               cell=None, pivot=None, outline_color=None, require_json=has_json)
            r["role"] = "prop"
        else:
            use_cid = file_cid if (prof and file_cid in (prof.get("characters") or {})) else char_id
            r = validate_sheet(p, profile=prof, char_id=use_cid, palette=pal,
                               cell=cell, pivot=pivot, outline_color=outline_color, require_json=True)
            r["role"] = "character"
            by_char.setdefault(file_cid or "default", []).append(r)
        results.append(r)

    cross_errors = []
    for char_results in by_char.values():
        cells_seen = {tuple(r["cell"]): r["path"] for r in char_results if r.get("cell")}
        pivots_seen = {tuple(r["pivot"]): r["path"] for r in char_results if r.get("pivot")}
        if len(cells_seen) > 1:
            cross_errors.append(f"동작 사이에 칸 크기(frameSize)가 다릅니다: { {k: Path(v).name for k, v in cells_seen.items()} }")
        if len(pivots_seen) > 1:
            cross_errors.append(f"동작 사이에 피벗(pivot)이 움직였습니다: { {k: Path(v).name for k, v in pivots_seen.items()} }")
    ok = all(r["ok"] for r in results) and not cross_errors
    return {"ok": ok, "results": results, "cross_errors": cross_errors}


# ---------------------------------------------------------------------- 대조 시트 · 목업 합성기 · 버전 비교
def preview(rows, path, scale=4, bgs=PREVIEW_BG[:1], gap=2, also_1x=False):
    """확인용 대조 시트: rows = [[RGBA 그림, …], …]를 줄마다 나란히, 최근접으로 scale배, 배경색마다 한 번씩
    (가로로 긴 시트는 배경을 위아래로, 세로로 긴 시트는 옆으로 쌓는다). also_1x=True면 <이름>_1x.png 도 함께 저장."""
    rows = [r for r in rows if r]
    w = max(sum(im.width + gap for im in r) for r in rows) + gap
    h = sum(max(im.height for im in r) + gap for r in rows) + gap
    down = w >= h
    out = Image.new("RGB", (w, h * len(bgs)) if down else (w * len(bgs), h))
    for b, bg in enumerate(bgs):
        panel = Image.new("RGBA", (w, h), tuple(bg) + (255,))
        y = gap
        for r in rows:
            x, rh = gap, max(im.height for im in r)
            for im in r:
                im = im.convert("RGBA")
                panel.alpha_composite(im, (x, y + rh - im.height))  # 바닥선 맞춤
                x += im.width + gap
            y += rh + gap
        out.paste(panel.convert("RGB"), (0, b * h) if down else (b * w, 0))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if also_1x and scale != 1:
        out.save(path.with_name(f"{path.stem}_1x{path.suffix}"))
    scaled = out.resize((out.width * scale, out.height * scale), Image.Resampling.NEAREST) if scale != 1 else out
    scaled.save(path)
    return scaled


def sheet_frames(png_path):
    """시트 PNG(+ 같은 이름 JSON)에서 (프레임 Image 목록, meta dict)를 읽는다. JSON이 없으면 낱장 1프레임."""
    png_path = Path(png_path)
    im = Image.open(png_path).convert("RGBA")
    jpath = png_path.with_suffix(".json")
    if not jpath.is_file():
        return [im], {"frameSize": [im.width, im.height], "pivot": [im.width // 2, im.height // 2]}
    doc = json.loads(jpath.read_text(encoding="utf-8"))
    frames = [im.crop((f["frame"]["x"], f["frame"]["y"], f["frame"]["x"] + f["frame"]["w"], f["frame"]["y"] + f["frame"]["h"]))
              for f in doc["frames"]]
    return frames, doc["meta"]


def _put_sprite(scene, im, x, y, pivot=None, flip=False, alpha_mul=1.0):
    im = im.convert("RGBA")
    if alpha_mul < 1.0:
        a = np.asarray(im).copy()
        a[:, :, 3] = (a[:, :, 3] * alpha_mul).astype(np.uint8)
        im = Image.fromarray(a, "RGBA")
    px, py = pivot if pivot is not None else (im.width // 2, im.height // 2)
    if flip:
        im, px = im.transpose(Image.Transpose.FLIP_LEFT_RIGHT), im.width - px
    scene.alpha_composite(im, (int(round(x - px)), int(round(y - py))))


def nine_slice(im, border, size):
    """9-슬라이스(Nine-Slice) 확대 합성. border = [left, bottom, right, top] (Unity SpriteRect.border 순서), size = (w, h)."""
    im = im.convert("RGBA")
    sw, sh = im.size
    tw, th = int(size[0]), int(size[1])
    L, B, R, T = [int(v) for v in border]
    out = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    cw, ch = max(0, tw - L - R), max(0, th - T - B)

    def paste_part(sx0, sy0, sx1, sy1, dx0, dy0, dw, dh):
        if dw <= 0 or dh <= 0 or sx1 <= sx0 or sy1 <= sy0:
            return
        part = im.crop((sx0, sy0, sx1, sy1))
        if part.size != (dw, dh):
            part = part.resize((dw, dh), Image.Resampling.NEAREST)
        out.paste(part, (dx0, dy0))

    paste_part(L, T, sw - R, sh - B, L, T, cw, ch)
    paste_part(L, 0, sw - R, T, L, 0, cw, T)
    paste_part(L, sh - B, sw - R, sh, L, th - B, cw, B)
    paste_part(0, T, L, sh - B, 0, T, L, ch)
    paste_part(sw - R, T, sw, sh - B, tw - R, T, R, ch)
    paste_part(0, 0, L, T, 0, 0, L, T)
    paste_part(sw - R, 0, sw, T, tw - R, 0, R, T)
    paste_part(0, sh - B, L, sh, 0, th - B, L, B)
    paste_part(sw - R, sh - B, sw, sh, tw - R, th - B, R, B)
    return out



def compose_mockup(spec, out_path, profile="apostate", scale=3):
    """타깃 해상도(예: 640×360) 목업 합성기.
    spec: dict 또는 JSON 파일 경로 또는 시트 폴더 경로.
      - base_dir: 에셋 기준 폴더
      - background: "#rrggbb" 또는 [r, g, b]
      - floor_tile: 바닥 타일 상대경로(격자로 채움), wall_tile: 북쪽 벽 타일, wall_y: 벽 바닥선 y
      - placements: [{sheet, frame: 0, x, y, flip: false, shadow: "Common/shadow_small.png", pieces: {"revolver": "Pastor/revolver.png", ...}}]
        발(피벗) y 순서대로 정렬해 그리고, 시트 JSON의 meta.attach 와 meta.pieces 를 읽어 부속 조각을 자동으로 붙인다.
        왼쪽 반전(flip=True)일 때도 그림자는 반전하지 않는다(아트 바이블 규칙)."""
    prof = load_profile(profile) if profile else {"resolution": [640, 360], "shadow_alpha": 0.4}
    if isinstance(spec, (str, Path)):
        p = Path(spec)
        if p.is_dir():
            sheets = sorted(j.with_suffix(".png") for j in p.rglob("*.json") if j.with_suffix(".png").is_file() and j.stem != "provenance")
            W, H = prof.get("resolution", [640, 360])
            cols = max(1, min(len(sheets), 4))
            placements = []
            for idx, sh in enumerate(sheets[:12]):
                gx = int((idx % cols + 0.5) * W / cols)
                gy = int((idx // cols + 1) * H / (max(1, -(-min(len(sheets), 12) // cols)) + 1)) + 24
                placements.append({"sheet": str(sh.relative_to(p)), "frame": 0, "x": gx, "y": gy})
            spec = {"base_dir": str(p), "placements": placements}
        else:
            spec = json.loads(p.read_text(encoding="utf-8"))
            spec.setdefault("base_dir", str(p.parent))

    W, H = spec.get("resolution") or prof.get("resolution", [640, 360])
    bg = spec.get("background") or prof.get("backgrounds", {}).get("light", [204, 208, 209])
    if isinstance(bg, str):
        bg = parse_hex(bg)
    base_dir = Path(spec.get("base_dir", "."))
    shadow_alpha = float(spec.get("shadow_alpha", prof.get("shadow_alpha", 0.4)))
    scene = Image.new("RGBA", (W, H), tuple(bg) + (255,))

    if spec.get("background_image"):
        bg_p = Path(spec["background_image"])
        if not bg_p.is_file():
            bg_p = base_dir / bg_p
        bg_im = Image.open(bg_p).convert("RGBA")
        if bg_im.size != (W, H):
            bg_im = bg_im.resize((W, H), Image.Resampling.NEAREST)
        scene.alpha_composite(bg_im, (0, 0))

    if spec.get("floor_tile"):
        ft = Image.open(base_dir / spec["floor_tile"]).convert("RGBA")
        wy = int(spec.get("wall_y", 0))
        for y in range(wy, H, ft.height):
            for x in range(0, W, ft.width):
                scene.alpha_composite(ft, (x, y))
    if spec.get("wall_tile"):
        wt = Image.open(base_dir / spec["wall_tile"]).convert("RGBA")
        wy = int(spec.get("wall_y", wt.height))
        for x in range(0, W, wt.width):
            scene.alpha_composite(wt, (x, wy - wt.height))

    items = sorted(spec.get("placements", []), key=lambda it: it.get("z_y", it.get("y", 0)))
    for it in items:
        x, y, flip = int(it["x"]), int(it["y"]), bool(it.get("flip", False))
        if it.get("shadow"):
            sh_im = Image.open(base_dir / it["shadow"]).convert("RGBA")
            _put_sprite(scene, sh_im, x, y, pivot=it.get("shadow_pivot"), flip=False, alpha_mul=shadow_alpha)
        frames, meta = sheet_frames(base_dir / it["sheet"])
        fi = min(int(it.get("frame", 0)), len(frames) - 1)
        f = frames[fi]
        ns_border = it.get("nineSlice") or meta.get("nineSlice")
        if it.get("size") and ns_border:
            f = nine_slice(f, ns_border, it["size"])
            piv = it.get("pivot") or [0, 0]
        else:
            piv = it.get("pivot") or meta.get("pivot") or [f.width // 2, f.height // 2]
        if it.get("crop"):
            cx0, cy0, cw, ch = [int(v) for v in it["crop"]]
            f = f.crop((cx0, cy0, cx0 + cw, cy0 + ch))

        def draw_pieces(behind):
            att = meta.get("attach") or {}
            pcs = meta.get("pieces") or {}
            for pname, pinfo in pcs.items():
                if bool(pinfo.get("behindBody", False)) != behind:
                    continue
                at_name = pinfo.get("at", pname)
                raw = att.get(at_name)
                pt = raw[fi] if (isinstance(raw, list) and raw and not isinstance(raw[0], (int, float))) else raw
                if not _is_point(pt):
                    continue
                sp_rel = (it.get("pieces") or {}).get(pname) or pinfo.get("sprite")
                if not sp_rel:
                    continue
                sp_path = base_dir / (sp_rel if str(sp_rel).endswith(".png") else f"{sp_rel}.png")
                if not sp_path.is_file():
                    candidates = list(base_dir.rglob(sp_path.name))
                    if not candidates:
                        continue
                    sp_path = candidates[0]
                sp_frames, sp_meta = sheet_frames(sp_path)
                sp_im = sp_frames[min(fi, len(sp_frames) - 1)]
                sp_piv = pinfo.get("pivot") or sp_meta.get("pivot") or [sp_im.width // 2, sp_im.height // 2]
                px = x + (pt[0] - piv[0]) * (-1 if flip else 1)
                py = y + (pt[1] - piv[1])
                _put_sprite(scene, sp_im, px, py, pivot=sp_piv, flip=flip)

        draw_pieces(True)
        _put_sprite(scene, f, x, y, pivot=piv, flip=flip, alpha_mul=float(it.get("alpha", 1.0)))
        draw_pieces(False)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rgb_out = scene.convert("RGB")
    rgb_out.save(out_path)
    if scale and scale > 1:
        x_path = out_path.with_name(f"{out_path.stem}_x{scale}{out_path.suffix}")
        rgb_out.resize((W * scale, H * scale), Image.Resampling.NEAREST).save(x_path)
    return rgb_out


def _load_single_compare_source(s, picks=None):
    if "#" in s and not Path(s).exists():
        s, pick_str = s.rsplit("#", 1)
        picks = [int(x) for x in pick_str.split(",") if x.strip().isdigit()]
    if ":" in s and not Path(s).exists():
        rev, rel = s.split(":", 1)
        repo = ROOT
        if "@" in rev:
            repo_str, rev = rev.split("@", 1)
            repo = Path(repo_str)
        png_bytes = subprocess.run(["git", "-C", str(repo), "show", f"{rev}:{rel}"], capture_output=True, check=True).stdout
        im = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
        jrel = str(Path(rel).with_suffix(".json"))
        j_res = subprocess.run(["git", "-C", str(repo), "show", f"{rev}:{jrel}"], capture_output=True)
        if j_res.returncode == 0:
            meta = json.loads(j_res.stdout)
            fr = [im.crop((f["frame"]["x"], f["frame"]["y"], f["frame"]["x"] + f["frame"]["w"], f["frame"]["y"] + f["frame"]["h"]))
                  for f in meta["frames"]]
        else:
            fr = [im]
    else:
        fr, _ = sheet_frames(s)
    if picks:
        fr = [fr[i] for i in picks if i < len(fr)]
    return fr


def _load_compare_frames(src, picks=None):
    """src: Image 목록, 시트 PNG 경로, 'git_rev:rel/path.png[#0,2]', 또는 '+'로 이어 붙인 여러 시트."""
    if isinstance(src, (list, tuple)) and src and isinstance(src[0], Image.Image):
        fr = list(src)
        if picks:
            fr = [fr[i] for i in picks if i < len(fr)]
    else:
        parts = [p for p in str(src).split("+") if p]
        fr = []
        for part in parts:
            fr.extend(_load_single_compare_source(part, picks if len(parts) == 1 else None))
    boxes = [f.getbbox() for f in fr if f.getbbox()]
    if boxes:
        top, bottom = min(b[1] for b in boxes), max(b[3] for b in boxes)
        fr = [f.crop((max(0, (f.getbbox() or (0, 0, f.width, f.height))[0] - 2), top,
                      min(f.width, (f.getbbox() or (0, 0, f.width, f.height))[2] + 2), bottom)) for f in fr]
    return fr


def compare_sheets(items, out_path, bg=(204, 208, 209), gap=4):
    """버전/시트 비교 그림 생성.
    items: [(라벨, 시트경로_또는_프레임목록, 배율), ...]
    위에서부터 순서대로 라벨과 함께 같은 배경 위에 나란히 쌓아 비교한다."""
    strips = []
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(f"._cmp_tmp_{os.getpid()}.png")
    try:
        for item in items:
            label, src = item[0], item[1]
            scale = int(item[2]) if len(item) > 2 else 4
            picks = item[3] if len(item) > 3 else None
            fr = _load_compare_frames(src, picks)
            st = preview([fr], tmp, scale=scale, bgs=(tuple(bg),), gap=gap)
            strips.append((str(label), st))
    finally:
        if tmp.exists():
            tmp.unlink()
    sheet = Image.new("RGB", (max(s.width for _, s in strips) + 48, sum(s.height for _, s in strips)), tuple(bg))
    draw, y = ImageDraw.Draw(sheet), 0
    for label, st in strips:
        sheet.paste(st, (48, y))
        draw.text((8, y + st.height // 2 - 4), label, fill=(8, 8, 10))
        y += st.height
    sheet.save(out_path)
    return sheet


# ---------------------------------------------------------------------- 이펙트 러너 (pixelfx + Node on T7)
def write_pal_js(profile, dst_path):
    """프로필의 ramps 를 pixelfx용 _pal.js 로 내보낸다."""
    prof = load_profile(profile)
    lines = [f"// Generated from profile '{prof['id']}' ({prof.get('name', '')}). Files starting with _ are helpers."]
    for name, cols in (prof.get("ramps") or {}).items():
        lines.append(f"export const {name} = {json.dumps(cols)};")
    Path(dst_path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_pixelfx(src, out_dir, palette=None, profile="apostate", group="custom", preview_path=None, options=None):
    """T7의 Node + pixelfx로 이펙트 소스(.js 파일 또는 폴더, 또는 라이브러리 ID 'fire/torch')를 렌더하고
    마스터 팔레트·1비트 알파 시트 PNG+JSON으로 변환한다. 프로필·팔레트가 둘 다 없으면 색은 그대로(알파만 1비트).
    options: 이펙트 옵션 JSON (예: {"palette": ["#102", …]} 색 바꾸기) — render.mjs --opts"""
    if not (PIXELFX_DIR / "tools" / "render.mjs").is_file():
        raise RuntimeError(f"pixelfx가 없습니다: {PIXELFX_DIR}")
    node_exe = NODE_BIN / "node"
    if not node_exe.is_file() and not shutil.which("node"):
        raise RuntimeError(f"Node.js가 없습니다: {NODE_BIN}")

    prof = load_profile(profile) if profile else None
    pal = load_palette(palette if palette is not None else prof) if (palette is not None or prof) else None
    bgs = profile_bgs(prof)

    src_path = Path(src)
    library = not src_path.exists() and str(src).count("/") == 1 and (PIXELFX_DIR / "src" / "fx" / f"{src}.js").is_file()
    if library:  # pixelfx에 들어 있는 이펙트: 복사 없이 그 자리에서 렌더 (같은 폴더의 _lib.js를 import 하므로)
        group, name = str(src).split("/")
        effect_names = [name]
    else:
        if not src_path.exists() and prof and (PROFILE_DIR / f"{prof['id']}_fx").is_dir():
            src_path = PROFILE_DIR / f"{prof['id']}_fx"
        js_files = [src_path] if src_path.is_file() else sorted(src_path.glob("*.js"))
        effect_names = [f.stem for f in js_files if not f.name.startswith("_")]
    if not effect_names:
        raise ValueError(f"렌더할 이펙트 .js 파일이 없습니다: {src}")

    dst = PIXELFX_DIR / "src" / "fx" / group
    if not library:
        dst.mkdir(parents=True, exist_ok=True)
        if src_path.is_dir():
            for f in src_path.glob("*.js"):
                shutil.copy(f, dst / f.name)
        else:
            shutil.copy(src_path, dst / src_path.name)
            sib_pal = src_path.parent / "_pal.js"
            if sib_pal.is_file():
                shutil.copy(sib_pal, dst / "_pal.js")
        if not (dst / "_pal.js").is_file() and prof and prof.get("ramps"):
            write_pal_js(prof, dst / "_pal.js")

    env = dict(os.environ, PATH=f"{NODE_BIN}:{os.environ.get('PATH', '')}")
    target_arg = f"{group}/{effect_names[0]}" if len(effect_names) == 1 else group
    chk = subprocess.run(["node", "tools/check.mjs", target_arg], cwd=PIXELFX_DIR, env=env, capture_output=True, text=True)
    if chk.returncode != 0:
        raise RuntimeError(f"pixelfx 문법/계약 검사 실패:\n{chk.stderr or chk.stdout}")
    opts = ["--opts", json.dumps(options)] if options else []
    ren = subprocess.run(["node", "tools/render.mjs", target_arg, "--sheet", *opts], cwd=PIXELFX_DIR, env=env,
                         capture_output=True, text=True)
    if ren.returncode != 0:
        raise RuntimeError(f"pixelfx 렌더 실패:\n{ren.stderr or ren.stdout}")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs, all_rows = [], []
    for name in effect_names:
        rec = PIXELFX_DIR / "records" / group / name
        meta = json.loads((rec / f"{name}.json").read_text(encoding="utf-8"))
        sheet = Image.open(rec / f"{name}.png").convert("RGBA")
        frames = []
        for f in meta["frames"]:
            r = f["frame"]
            a = np.asarray(sheet.crop((r["x"], r["y"], r["x"] + r["w"], r["y"] + r["h"])))
            frames.append(rgba(to_palette(a[:, :, :3], pal) if pal is not None else a[:, :, :3], a[:, :, 3] >= 128))
        while len(frames) > 1 and frames[-1].getbbox() is None:
            frames.pop()
        fx = meta["meta"]["pixelfx"]
        stem = name.replace("-", "_")
        out_png = out_dir / f"{stem}.png"
        durs = [f["duration"] for f in meta["frames"][:len(frames)]]
        prov = record_provenance(
            out_png, method="pixelfx",
            command=f"vn.py px fx {src} --out {out_dir}",
            models=["pixelfx", "Node.js"],
            profile=prof["id"] if prof else None,
            commercial=prof.get("commercial", True) if prof else True,
            write_sidecar=False,
        )
        pack(frames, out_png, durs, fx["pivot"], columns=min(len(frames), 8),
             tags=[(stem, 0, len(frames) - 1, fx["loop"])],
             extra={"fps": fx["fps"], "source": f"pixelfx {fx['id']} ({name}.js)", "provenance": prov})
        val = validate_sheet(out_png, palette=pal)
        outputs.append({"name": stem, "path": str(out_png), "frames": len(frames), "pivot": fx["pivot"],
                        "loop": fx["loop"], "valid": val["ok"], "errors": val["errors"]})
        all_rows.append(frames[:8])

    if preview_path is None:
        preview_path = out_dir / "effects_preview.png"
    preview(all_rows, preview_path, scale=3, bgs=bgs, also_1x=True)
    return outputs


# ---------------------------------------------------------------------- 출처(Provenance) 및 라이선스 자동 기록
def _git_rev(path):
    try:
        r = subprocess.run(["git", "-C", str(path), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=3)
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def tool_versions():
    node_ver = None
    try:
        node_exe = str(NODE_BIN / "node") if (NODE_BIN / "node").is_file() else "node"
        r = subprocess.run([node_exe, "--version"], capture_output=True, text=True, timeout=3)
        if r.returncode == 0:
            node_ver = r.stdout.strip().lstrip("v")
    except Exception:
        pass
    pfx_ver = None
    pkg = PIXELFX_DIR / "package.json"
    if pkg.is_file():
        try:
            pfx_ver = json.loads(pkg.read_text(encoding="utf-8")).get("version")
        except Exception:
            pass
    return {
        "vn_pipeline": _git_rev(ROOT) or "unknown",
        "pixeloe": _git_rev(PIXELOE_SRC.parent) if PIXELOE_SRC.parent.is_dir() else None,
        "pixelfx": f"{pfx_ver or ''} ({_git_rev(PIXELFX_DIR) or 'unknown'})".strip(),
        "node": node_ver,
    }


def _model_sha256_prefix(name):
    for folder in ("checkpoints", "loras", "controlnet"):
        p = find_model(folder, name)
        if p and p.is_file():
            h = hashlib.sha256()
            with open(p, "rb") as f:
                h.update(f.read(1024 * 1024))  # 앞 1MB 빠른 지문
            return h.hexdigest()[:12]
    return None


def license_verdict(item_name):
    """모델·프리셋·도구 이름 → 라이선스 판정 dict."""
    s = str(item_name).strip()
    base = s.partition(":")[0]
    if base in LICENSES:
        return {"id": base, **LICENSES[base]}
    low = base.lower()
    if "noob" in low:
        return {"id": base, "name": base, "level": "forbidden", "commercial": False,
                "license": "비상업 (NoobAI 계열)", "note": "NoobAI 및 noob_openpose 계열은 상업용 게임 에셋에 사용 금지."}
    if "sakulike" in low:
        return {"id": base, **LICENSES["SakuLike_ILXL.safetensors"]}
    if "wai" in low and "illustrious" in low:
        return {"id": base, **LICENSES["waiIllustriousSDXL_v170.safetensors"]}
    if "xinsir" in low or "controlnet-openpose-sdxl" in low:
        return {"id": base, **LICENSES["controlnet-openpose-sdxl-1.0.safetensors"]}
    return {"id": base, "name": base, "level": "unknown", "commercial": None,
            "license": "직접 확인 필요", "note": "배포 페이지에서 상업 이용 가능 여부와 학습 출처를 확인하세요."}


def check_models_license(models, commercial=True):
    """모델·LoRA·ControlNet·도구 목록의 상업 이용 적격성 판정.
    commercial=True 일 때 forbidden 모델(NoobAI, noob_openpose 등)이 있으면 ValueError 를 일으킨다."""
    items = [license_verdict(m) for m in (models or []) if m]
    blocked = [it for it in items if it["level"] == "forbidden"]
    warnings = [it for it in items if it["level"] in ("grey", "unknown")]
    credits = [it for it in items if it.get("credit_required")]
    if commercial and blocked:
        names = ", ".join(f"{it['id']} ({it['note']})" for it in blocked)
        raise ValueError(f"상업용 게임 에셋에 사용할 수 없는 모델/도구가 포함되어 있습니다: {names}")
    return {"ok": not (commercial and blocked), "blocked": blocked, "warnings": warnings, "credits": credits, "items": items}


def extract_png_provenance(png_path):
    """ComfyUI가 저장한 PNG 텍스트 청크(prompt)에서 체크포인트, LoRA, ControlNet, 시드를 자동 추출한다."""
    out = {"ckpt": None, "loras": [], "controlnet": None, "seed": None}
    try:
        im = Image.open(png_path)
        raw = (im.info or {}).get("prompt")
        if not raw:
            return out
        graph = json.loads(raw)
        for node in graph.values():
            if not isinstance(node, dict):
                continue
            ct = str(node.get("class_type", ""))
            inp = node.get("inputs") or {}
            if "CheckpointLoader" in ct and inp.get("ckpt_name"):
                out["ckpt"] = inp["ckpt_name"]
            elif "LoraLoader" in ct and inp.get("lora_name"):
                out["loras"].append(f"{inp['lora_name']}:{inp.get('strength_model', 1.0)}")
            elif "ControlNetLoader" in ct and inp.get("control_net_name"):
                out["controlnet"] = inp["control_net_name"]
            elif "KSampler" in ct and out["seed"] is None:
                out["seed"] = inp.get("seed", inp.get("noise_seed"))
    except Exception:
        pass
    return out


def record_provenance(asset_path, method, source_png=None, command=None, models=None, seed=None,
                      profile=None, commercial=True, write_sidecar=True):
    """에셋 하나의 출처·모델·시드·명령·도구 버전·라이선스 판정을 기록하고 시트 JSON 및 provenance.json 원장에 반영한다."""
    asset_path = Path(asset_path)
    used = list(models or [])
    extracted = extract_png_provenance(source_png) if source_png and Path(source_png).is_file() else {}
    if extracted.get("ckpt") and extracted["ckpt"] not in used:
        used.append(extracted["ckpt"])
    for lr in extracted.get("loras") or []:
        if lr not in used:
            used.append(lr)
    if extracted.get("controlnet") and extracted["controlnet"] not in used:
        used.append(extracted["controlnet"])
    if seed is None:
        seed = extracted.get("seed")
    if method == "sprite_row" and "PixelOE" not in used:
        used.append("PixelOE")
    if method == "pixelfx" and "pixelfx" not in used:
        used.append("pixelfx")

    lic = check_models_license(used, commercial=commercial)
    entry = {
        "asset": asset_path.name,
        "path": str(asset_path),
        "method": method,
        "profile": profile,
        "source_png": str(source_png) if source_png else None,
        "seed": seed,
        "command": command,
        "models": [{"id": it["id"], "name": it["name"], "level": it["level"], "license": it["license"],
                    "note": it["note"], "sha256_head": _model_sha256_prefix(it["id"])} for it in lic["items"]],
        "grey_zone": [it["note"] for it in lic["warnings"]],
        "credit_required": [it["note"] for it in lic["credits"]],
        "tools": tool_versions(),
        "date": datetime.date.today().isoformat(),
    }
    if write_sidecar:
        jpath = asset_path.with_suffix(".json")
        if jpath.is_file():
            try:
                doc = json.loads(jpath.read_text(encoding="utf-8"))
                doc.setdefault("meta", {})["provenance"] = entry
                jpath.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            except Exception:
                pass
        ledger_path = asset_path.parent / "provenance.json"
        ledger = {"entries": {}}
        if ledger_path.is_file():
            try:
                ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
            except Exception:
                ledger = {"entries": {}}
        ledger.setdefault("entries", {})[asset_path.name] = entry
        ledger["updated"] = entry["date"]
        ledger["tools"] = entry["tools"]
        ledger_path.write_text(json.dumps(ledger, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return entry


PIXELFX_MIT_TEXT = """MIT License

Copyright (c) 2026 Patch
Copyright (c) 2026 Hugo Duprez

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE."""


def write_provenance_markdown(entries_or_dir, out_dir):
    """기록된 출처 목록(또는 폴더 안의 시트 JSON/provenance.json)으로 PROVENANCE.md 와 CREDITS.md 를 생성한다."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    entries = {}
    if isinstance(entries_or_dir, dict):
        entries = entries_or_dir.get("entries", entries_or_dir)
    else:
        src_dir = Path(entries_or_dir)
        lp = src_dir / "provenance.json"
        if lp.is_file():
            entries.update(json.loads(lp.read_text(encoding="utf-8")).get("entries", {}))
        for jp in sorted(src_dir.rglob("*.json")):
            if jp.name == "provenance.json":
                continue
            try:
                doc = json.loads(jp.read_text(encoding="utf-8"))
                pv = (doc.get("meta") or {}).get("provenance")
                if pv:
                    entries[jp.with_suffix(".png").name] = pv
            except Exception:
                continue

    tv = tool_versions()
    lines = [
        "# 출처 기록 (PROVENANCE)",
        "",
        f"- 기록일: {datetime.date.today().isoformat()}",
        f"- 파이프라인 버전: VN-Pipeline `{tv['vn_pipeline']}`, PixelOE `{tv['pixeloe']}`, pixelfx `{tv['pixelfx']}`, Node `{tv['node']}`",
        "- 원칙: 상업 이용 금지 모델(`NoobAI-XL`, `noob_openpose`)은 차단하고, 회색 지대(`SakuLike_ILXL`)는 차단하지 않고 기록하며, 크레딧 의무(`pixelfx` MIT)는 `CREDITS.md`로 분리합니다.",
        "",
        "## 에셋별 기록",
        "",
        "| 에셋 | 제작 방식 | 시드 | 사용 모델·도구 | 명령 / 비고 |",
        "|---|---|---|---|---|",
    ]
    used_models = {}
    for name, e in sorted(entries.items()):
        ms = ", ".join(m["id"] for m in e.get("models", [])) or "-"
        for m in e.get("models", []):
            used_models[m["id"]] = m
        notes = "; ".join(filter(None, [e.get("command") or "", *e.get("grey_zone", []), *e.get("credit_required", [])])) or "-"
        lines.append(f"| `{name}` | `{e.get('method', '-')}` | {e.get('seed') or '-'} | {ms} | {notes} |")

    lines.extend([
        "",
        "## 모델·도구 라이선스 판정표",
        "",
        "| 항목 | 판정 | 라이선스 | 설명 |",
        "|---|---|---|---|",
    ])
    for k in ("waiIllustriousSDXL_v170.safetensors", "SakuLike_ILXL.safetensors",
              "controlnet-openpose-sdxl-1.0.safetensors", "noob_openpose.safetensors",
              "NoobAI-XL-Vpred-v1.0.safetensors", "birefnet.safetensors", "PixelOE", "pixelfx"):
        it = LICENSES[k]
        lines.append(f"| `{k}` ({it['name']}) | **{it['level']}** | {it['license']} | {it['note']} |")

    prov_md = out_dir / "PROVENANCE.md"
    prov_md.write_text("\n".join(lines) + "\n", encoding="utf-8")

    cred_lines = [
        "# 크레딧 (CREDITS — 게임 배포물에 포함할 것)",
        "",
        "## 이펙트 (pixelfx — MIT 라이선스 표기 필수)",
        "",
        "- pixelfx — https://github.com/patch-gg/pixelfx — MIT License, Copyright (c) 2026 Patch, Copyright (c) 2026 Hugo Duprez",
        "- 일부 이펙트는 pixelfx에 포함된 Sprite Fusion 공개 픽셀 VFX 코드(https://www.spritefusion.com/pixel-art-vfx, MIT License, Copyright (c) 2026 Hugo Duprez)를 사용합니다.",
        "- **주의**: pixelfx 저장소의 글꼴 \"Patch Pixel\"은 MIT 라이선스에 포함되지 않으므로 게임 에셋에 사용하지 않았습니다.",
        "",
        "```",
        PIXELFX_MIT_TEXT,
        "```",
        "",
        "## 그림 제작 도구 (크레딧 의무 없음, 기록용)",
        "",
        "- WAI-illustrious-SDXL v17.0, PixelArt - SakuLike_ILXL (LoRA, twog), xinsir controlnet-openpose-sdxl-1.0 (Apache-2.0), BiRefNet (MIT), PixelOE (Apache-2.0)",
    ]
    cred_md = out_dir / "CREDITS.md"
    cred_md.write_text("\n".join(cred_lines) + "\n", encoding="utf-8")
    return {"provenance": str(prov_md), "credits": str(cred_md), "count": len(entries)}
