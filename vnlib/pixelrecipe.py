"""캐릭터 부위 조립 레시피 프레임워크 (엔진 불필요).

36~64px 도트 캐릭터의 동작 줄을 AI로 통째로 생성하면 프레임마다 같은 자세가 나오거나 옷자락·얼굴이 자글거린다(실측 3회 실패).
실제로 동작한 방식(배교자 pastor.py · guardian.py · props.py):
  1) 정면·옆·뒤(down·right·up) 기준 디자인을 잠그고,
  2) 머리·몸통·소품은 문자 지도(char-map)로, 팔다리·코트 자락은 굵은 선(seg)과 줄 단위 명암(span)으로 그려,
  3) 동작마다 부위 위치만 옮겨 조립하고 테두리(outline / stack)를 둘러 시트 PNG + JSON으로 내보낸다.
"""
from pathlib import Path

import numpy as np
from PIL import Image

from . import pixelpost as pp

DEFAULT_LETTERS = "0123456789abcdefghijklmnopqrstuv"


def stride_ms(stride_px, speed_units, ppu=32):
    """발이 미끄러지지 않는 프레임 시간(ms): 디딘 발이 한 걸음 동안 뒤로 가는 픽셀 ÷ (초당 이동 유닛 × PPU)."""
    if speed_units <= 0 or ppu <= 0:
        raise ValueError("speed_units 와 ppu 는 양수여야 합니다")
    return int(round(1000.0 * stride_px / (speed_units * ppu)))


class RecipeKit:
    """프로필 기반 픽셀 조립 도구 모음."""

    def __init__(self, profile="apostate", char_id=None):
        self.profile = pp.load_profile(profile)
        self.PALETTE = pp.load_palette(self.profile)
        self.C = pp.load_named_palette(self.profile)
        self.NAMES = list(self.C.keys())
        self.BGS = pp.profile_bgs(self.profile)
        self.PPU = int(self.profile.get("ppu", 32))
        self.LETTERS = dict(zip(self.NAMES, DEFAULT_LETTERS))
        self.KEY = {ch: name for name, ch in self.LETTERS.items()}

        self.char_id = char_id
        self.char = (self.profile.get("characters") or {}).get(char_id) or {}
        self.CELL = tuple(self.char.get("cell", [64, 64]))
        self.PIVOT = tuple(self.char.get("pivot", [self.CELL[0] // 2, self.CELL[1] - 8]))
        out_hex = self.char.get("outline") or (self.profile.get("outline") or {}).get("default", "08080a")
        self.OUTLINE = pp.parse_hex(out_hex) if out_hex else None
        self.HOVER = int(self.char.get("hover", 0))
        self.HEIGHT = int(self.char.get("height", 48))

    def color(self, c):
        if isinstance(c, str):
            return self.C[c] if c in self.C else pp.parse_hex(c)
        return tuple(int(v) for v in c[:3])

    def canvas(self, w=None, h=None):
        w, h = w or self.CELL[0], h or self.CELL[1]
        return np.zeros((h, w, 4), np.uint8)

    def img(self, a):
        return a if isinstance(a, Image.Image) else Image.fromarray(a, "RGBA")

    def put(self, a, x, y, color):
        if 0 <= y < a.shape[0] and 0 <= x < a.shape[1]:
            a[y, x] = (*self.color(color), 255)

    def rect(self, a, x0, y0, x1, y1, color):
        a[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = (*self.color(color), 255)

    def art(self, rows, key=None):
        """문자 지도(줄 길이 동일) → RGBA Image. '.' 과 공백은 투명."""
        kmap = key or self.KEY
        w = len(rows[0])
        if any(len(r) != w for r in rows):
            raise ValueError(f"문자 지도의 줄 길이가 서로 다릅니다: {[len(r) for r in rows]}")
        a = self.canvas(w, len(rows))
        for y, r in enumerate(rows):
            for x, ch in enumerate(r):
                if ch not in ". ":
                    self.put(a, x, y, kmap.get(ch, ch))
        return self.img(a)

    def blit(self, a, rows, x, y, key=None, flip=False, swap=None):
        """문자 지도를 캔버스 a 의 (x, y)에 덮어 찍는다. swap: 먼 쪽 팔다리 등을 한 단계 어둡게 바꿀 때."""
        kmap = key or self.KEY
        for j, r in enumerate(rows):
            line = r[::-1] if flip else r
            for i, ch in enumerate(line):
                if ch not in ". ":
                    mapped = (swap or {}).get(ch, ch)
                    self.put(a, x + i, y + j, kmap.get(mapped, mapped))

    def seg(self, a, p0, p1, color, w=3, flare=0):
        """굵은 선(팔다리 한 마디): 세로에 가까우면 가로로, 가로에 가까우면 세로로 w픽셀씩 찍는다. flare: 끝으로 갈수록 넓어짐."""
        (x0, y0), (x1, y1) = p0, p1
        n = max(abs(x1 - x0), abs(y1 - y0), 1)
        tall = abs(y1 - y0) >= abs(x1 - x0)
        for i in range(n + 1):
            x, y = round(x0 + (x1 - x0) * i / n), round(y0 + (y1 - y0) * i / n)
            wi = w + round(flare * i / n)
            for k in range(wi):
                self.put(a, x + (k - wi // 2) * tall, y + (k - wi // 2) * (not tall), color)

    def span(self, a, y, x0, x1, tones, key=None):
        """가로 한 줄 [x0, x1]을 왼쪽 빛 → 오른쪽 그늘 순서로 채운다."""
        kmap = key or self.KEY
        n = x1 - x0 + 1
        for i in range(n):
            ch = tones[i] if i < len(tones) - 1 else tones[-1] if i == n - 1 else tones[-2]
            self.put(a, x0 + i, y, kmap.get(ch, ch))

    def finish(self, a, outline_color=None):
        oc = self.color(outline_color) if outline_color is not None else self.OUTLINE
        im = self.img(a)
        return pp.outline(im, oc) if oc is not None else im

    def stack(self, layers, outline_color=None, top_raw=None):
        """부위마다 따로 테두리를 둘러 순서대로 겹친다(수호천사처럼 같은 색 부위가 겹쳐도 윤곽이 남게)."""
        oc = self.color(outline_color) if outline_color is not None else self.OUTLINE
        cell = Image.new("RGBA", self.CELL, (0, 0, 0, 0))
        for layer in layers:
            im = self.img(layer)
            cell.alpha_composite(pp.outline(im, oc) if oc is not None else im)
        if top_raw is not None:
            cell.alpha_composite(self.img(top_raw))
        return cell

    def shear_x(self, im_or_arr, ground_y=None, num=2, den=5, sign=-1):
        """줄마다 옆으로 밀어 굳은 채 기울어지는 프레임을 만든다(일반 회전처럼 픽셀이 깨지거나 중간색이 생기지 않음)."""
        gy = self.PIVOT[1] - 1 if ground_y is None else ground_y
        k = np.asarray(self.img(im_or_arr))
        out = np.zeros_like(k)
        for y in range(k.shape[0]):
            out[y] = np.roll(k[y], sign * max(0, (gy - y) * num // den), axis=0)
        return out

    def dump(self, im):
        """이미지를 문자 지도 문자열로 덤프(손질할 좌표를 찾거나 기준 그림을 분해할 때)."""
        a = np.asarray(self.img(im).convert("RGBA"))
        back = {self.C[n]: ch for n, ch in self.LETTERS.items() if n in self.C}
        lines = []
        for y in range(a.shape[0]):
            row = "".join(back.get(tuple(int(v) for v in a[y, x, :3]), "?") if a[y, x, 3] else "." for x in range(a.shape[1]))
            lines.append(f"{y:2d} {row}")
        return "\n".join(lines)

    def char_attach(self, view, frames=None):
        """캐릭터 프로필에 적힌 방향별 부착점·부속 조각을 Unity 임포터 호환 dict 로 돌려준다."""
        att = dict((self.char.get("attach") or {}).get(view) or {})
        if frames:
            for k in list(att.keys()):
                if any( k in (f.info or {}) for f in frames ):
                    att[k] = [(f.info or {}).get(k) for f in frames]
        pcs = {}
        for pname, pinfo in (self.char.get("pieces") or {}).items():
            entry = dict(pinfo)
            if isinstance(entry.get("sprite"), dict):
                entry["sprite"] = entry["sprite"].get(view) or next(iter(entry["sprite"].values()))
            if "behindOnUp" in entry:
                entry["behindBody"] = bool(entry.pop("behindOnUp")) and (view == "up")
            pcs[pname] = entry
        return pp.attach_meta(self.PIVOT, attach=att or None, pieces=pcs or None,
                              hover=self.HOVER if self.HOVER else None, n_frames=len(frames) if frames else None)

    def save_sprite(self, im, path):
        im = self.img(im)
        errs = pp.validate_image(im, palette=self.PALETTE)
        if errs:
            raise ValueError(f"{path}: {'; '.join(errs)}")
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        im.save(p)
        return im

    def pack_sheet(self, frames, path, durations, tags=None, view="down", extra=None, command=None):
        ext = self.char_attach(view, frames)
        if extra:
            ext.update(extra)
        prov = pp.record_provenance(
            path, method="recipe",
            command=command or f"recipe ({self.char_id or Path(path).stem})",
            models=[], profile=self.profile.get("id"),
            commercial=self.profile.get("commercial", True), write_sidecar=False,
        )
        ext["provenance"] = prov
        sheet = pp.pack(frames, path, durations, self.PIVOT, tags=tags, extra=ext)
        val = pp.validate_sheet(path, profile=self.profile, char_id=self.char_id)
        if not val["ok"]:
            raise ValueError(f"{path} 검수 실패: {'; '.join(val['errors'])}")
        pp.record_provenance(path, method="recipe", command=command, profile=self.profile.get("id"),
                             commercial=self.profile.get("commercial", True), write_sidecar=True)
        return sheet


def recipe_template(profile="apostate", char_id="choir"):
    """새 캐릭터가 바로 따라 쓸 수 있는 부위 조립 레시피 파이썬 스크립트 템플릿 생성."""
    prof = pp.load_profile(profile)
    ch = (prof.get("characters") or {}).get(char_id) or {
        "name": char_id, "height": 56, "cell": [80, 80], "pivot": [40, 72], "outline": "3e3018", "hover": 2,
    }
    cell = tuple(ch.get("cell", [80, 80]))
    pivot = tuple(ch.get("pivot", [cell[0] // 2, cell[1] - 8]))
    height = int(ch.get("height", 56))
    hover = int(ch.get("hover", 0))
    locks = "\n".join(f"#   - {item}" for item in (ch.get("design_lock") or {}).get("must_keep", ["디자인 잠금 특징을 적으세요"]))

    return f'''#!/usr/bin/env python3
"""{prof.get('name', profile)} — {ch.get('name', char_id)} ({char_id}) 부위 조립 레시피.

디자인 잠금(절대 바뀌면 안 되는 특징):
{locks}

규칙:
  - 칸 {cell[0]}×{cell[1]}, 피벗 {pivot[0]},{pivot[1]}, 키 {height}px, 부유 {hover}px
  - 빛은 왼쪽 위 한 곳(왼쪽 1/3만 밝고 오른쪽은 깊은 그늘, 중간 단계 1칸)
  - 마스터 팔레트({prof['id']}) 밖의 색·반투명 픽셀·동작 간 피벗 흔들림 금지

실행:
  python3 vn.py px recipe <이_파일.py> --out output/game/{prof['id']}/{char_id}
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve()
for p in [ROOT.parent, *ROOT.parents]:
    if (p / "vnlib" / "pixelrecipe.py").is_file():
        sys.path.insert(0, str(p))
        break

from vnlib import pixelpost as pp  # noqa: E402
from vnlib.pixelrecipe import RecipeKit  # noqa: E402

kit = RecipeKit({prof['id']!r}, {char_id!r})
CELL, PIVOT, HOVER = kit.CELL, kit.PIVOT, kit.HOVER
CX, GROUND = PIVOT[0], PIVOT[1] - HOVER - 1
BODY_H = max(20, {height} - 14)
BODY_TOP = GROUND - BODY_H + 1
HEAD_TOP = BODY_TOP - 12

KEY = {{"o": "ink", "1": "ash1", "2": "ash2", "3": "ash3", "4": "ash4", "5": "ash5",
       "L": "marble-shadow", "M": "marble-mid", "w": "ivory", "W": "paper", "H": "white",
       "d": "gold1", "y": "gold2", "Y": "gold", "g": "gold4", "Z": "gold5",
       "s": "skin3", "t": "skin2", "u": "skin1"}}

# 머리/두건 문자 지도 (down·right·up 3면, 왼쪽은 게임에서 좌우 반전)
HEAD = {{
    "down": [
        "...HHH...",
        "..HHWMM..",
        ".HHoooML.",
        ".Ho5L5oL.",
        ".HoooooL.",
        ".HoHWMoL.",
        ".HooHooL.",
        "..HWoML..",
        "...HML...",
    ],
    "right": [
        "..HHH....",
        ".HHHHWM..",
        "HHHHWMoo.",
        "HHHHWMo5L",
        "HHHHWMooo",
        "HHHHWMoHW",
        "HHHHWMoo.",
        ".HHHWM...",
        "..HHWM...",
    ],
    "up": [
        "...HHH...",
        "..HHHMM..",
        ".HHHHMML.",
        ".HHHHMML.",
        ".HHHHMML.",
        ".HHHHMML.",
        ".HHHHMML.",
        "..HHHMML.",
        "...HHML..",
    ],
}}


def frame(view="down", bob=0, sway=0, arm_dy=0):
    """한 프레임 조립: 몸통 → 팔 → 머리/두건 → 외곽선."""
    body, head, arms = kit.canvas(), kit.canvas(), kit.canvas()
    y0 = BODY_TOP - bob
    for j in range(BODY_H):
        hw = 4 if view == "right" else 6
        dx = sway if j > BODY_H - 6 else 0
        kit.span(body, y0 + j, CX - hw + dx, CX + hw + dx, "HHWML" if j < BODY_H - 2 else "ZYYy", KEY)
    if view != "right":
        kit.seg(arms, (CX - 6, y0 + 3), (CX - 7, y0 + 14 + arm_dy), "white", w=2)
    kit.seg(arms, (CX + (1 if view == "right" else 6), y0 + 3),
            (CX + (3 if view == "right" else 7), y0 + 14 - arm_dy), "marble-mid", w=2)
    kit.blit(head, HEAD[view], CX - 4, HEAD_TOP - bob, KEY)
    return kit.stack([body, arms, head])


def idle_or_hover(view):
    return [frame(view, bob=b, sway=s) for b, s in ((0, 0), (0, 0), (1, 0), (1, 1))]


def death():
    f0 = frame("down", bob=0)
    f1 = frame("down", bob=-HOVER)
    f2 = kit.finish(kit.shear_x(f1, PIVOT[1] - 1, 2, 7))
    f3 = kit.finish(kit.shear_x(f1, PIVOT[1] - 1, 4, 7))
    lying = f1.crop(f1.getbbox()).transpose(pp.Image.Transpose.ROTATE_90)
    cell = pp.Image.new("RGBA", CELL, (0, 0, 0, 0))
    cell.paste(lying, (CX - lying.width // 2, PIVOT[1] - 1 - lying.height))
    return [f0, f1, f2, f3, cell, cell]


def build_all(out_dir):
    out_dir = Path(out_dir)
    rows, paths = [], []
    for view in ("down", "right", "up"):
        fr = idle_or_hover(view)
        p = out_dir / f"{char_id}_hover_{{view}}.png"
        kit.pack_sheet(fr, p, 200, tags=[(f"hover_{{view}}", 0, len(fr) - 1, True)], view=view)
        rows.append(fr)
        paths.append(p)
    d = death()
    dp = out_dir / "{char_id}_death.png"
    kit.pack_sheet(d, dp, [120, 140, 120, 120, 160, 800], tags=[("death", 0, len(d) - 1, False)], view="down")
    rows.append(d)
    paths.append(dp)
    chk = pp.validate_character_sheets(paths, profile=kit.profile, char_id={char_id!r})
    assert chk["ok"], chk
    pp.preview(rows, out_dir / "{char_id}_preview.png", scale=3, bgs=kit.BGS, also_1x=True)
    return paths


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="output/game/{prof['id']}/{char_id}")
    a = ap.parse_args()
    built = build_all(a.out)
    print("생성 및 검수 완료:", [str(p) for p in built])
'''
