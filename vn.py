#!/usr/bin/env python3
"""VN-Pipeline CLI. (GUI는 VN Studio — ./studio.sh 또는 'VN Studio.app')

ComfyUI 서버가 켜져 있어야 합니다(./start.sh 또는 VN Studio가 자동 실행).

  python3 vn.py prompt "1girl, maid, cat ears, smile" --n 4        # 자유 프롬프트
  python3 vn.py prompt                                             # 대화형
  python3 vn.py prompt "waving, park" --char haru                  # 캐릭터 외형 + 자유 프롬프트
  python3 vn.py concept haru --n 8                                 # 캐릭터 시안
  python3 vn.py sprite  haru                                       # 스탠딩 + 표정 차분 + 투명 PNG
  python3 vn.py cg      haru "sitting on bench, park, sunset"
  python3 vn.py bg      "classroom, afternoon, sunlight" --name classroom --n 4
  python3 vn.py pixel   "red potion, glass bottle" --subject object --px 64 --colors 16   # 도트(픽셀 아트)
  python3 vn.py icon    "sword\nhealth potion\ngold coin" --style game --name rpg_items      # 아이콘 세트 (줄마다 1개)
  python3 vn.py sheet   haru --motions walk,attack --frames 4 --cell-px 64   # 게임 스프라이트 시트 (동작 × 4방향)
  python3 vn.py export  haru                                       # UI용 워크플로 JSON 저장
  python3 vn.py tag     참고그림.png                               # 이미지 → 프롬프트(Danbooru 태그) 추출
  python3 vn.py pose detect 참고그림.png                           # 이미지 → 포즈(OpenPose 뼈대) 저장 (input/poses/)
  python3 vn.py prompt "1girl, maid, full body" --pose poses/pose_20261109_120000_ab12.png   # 포즈 따라 그리기
  python3 vn.py pose list                                          # 저장된 포즈 목록
  python3 vn.py pose row walk --dir right --base                   # 게임 스프라이트용 포즈 한 줄 (걷기 6프레임 + 기준 프레임)
  python3 vn.py px sprite 줄그림.png --cells 7 --height 40 --palette 팔레트.hex --cell 48x56 --out 시트.png   # 도트 후처리

tag·pose detect·pose row·px는 ComfyUI 없이 동작합니다 (태거: models/tagger/, 포즈 감지: DWPose). 옵션: python3 vn.py tag --help
포즈(--pose)는 prompt/concept/sprite/cg에서 1차 생성에만 적용됩니다 (ControlNet OpenPose, SDXL 모델 전용).
캐릭터는 ID(haru) 또는 JSON 경로(characters/sample_heroine.json) 둘 다 가능.
모델 프리셋/LoRA 메모/전역 설정은 config/*.json (VN Studio의 '모델·LoRA' 탭에서 편집 가능).
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
import time
import uuid
from pathlib import Path

from vnlib import characters as chars
from vnlib import comfy
from vnlib import pose as poselib
from vnlib import tagger
from vnlib.config import ENGINE_PYTHON, ROOT, SIZES, ConfigError, find_model, load_presets, load_settings
from vnlib import spritesheet as sheetlib
from vnlib.graphs import DITHERS, ICON_STYLES, ICON_TILES, PIXEL_SUBJECTS, JobError, build

# 트레이스백 없이 "오류: …" 한 줄로 보여 줄 오류 (설정·캐릭터 파일 문제, 작업 설정 오류, ComfyUI 연결 실패, 파일 입출력)
USER_ERRORS = (JobError, RuntimeError, chars.CharacterError, ConfigError, OSError, ValueError)


def lora_arg(s):
    name, _, w = s.rpartition(":")
    return {"name": name, "weight": float(w)} if name else {"name": s, "weight": 0.8}


def char_ref(ref):
    """ID 또는 파일 경로 → character_data dict"""
    p = Path(ref)
    if p.suffix == ".json" and p.exists():
        return chars.load_path(p)
    return chars.load(ref)


def parse_args(argv=None):
    presets = load_presets()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["prompt", "concept", "sprite", "cg", "bg", "pixel", "icon", "sheet", "export", "tag", "pose"],
                    help="tag: 이미지에서 프롬프트 추출 (python3 vn.py tag --help) / "
                         "pose: 포즈 만들기·목록 (python3 vn.py pose --help)")
    ap.add_argument("target", nargs="?", default="", help="prompt: 프롬프트 / bg: 배경 설명 / pixel: 대상 설명 / "
                         "icon: 아이콘 목록(줄바꿈 또는 \\n 또는 ; 로 구분) / 그 외: 캐릭터 ID 또는 JSON")
    ap.add_argument("scene", nargs="?", default="", help="cg 장면 프롬프트")
    ap.add_argument("--model", choices=list(presets), help="모델 프리셋")
    ap.add_argument("--lora", dest="loras", action="append", type=lora_arg, default=[], help="파일명:가중치")
    ap.add_argument("--n", type=int, help="장수 (기본: prompt 1, 그 외 4)")
    ap.add_argument("--seed", type=int, help="시드 (여러 장이면 +1씩)")
    ap.add_argument("--size", choices=list(SIZES), help="해상도 프리셋")
    ap.add_argument("--fast", action="store_true", help="하이레즈 생략")
    ap.add_argument("--no-hands", action="store_true", help="손 보정 생략")
    ap.add_argument("--upscale", action="store_true", help="스프라이트 2배 업스케일")
    ap.add_argument("--char", help="prompt 모드에서 캐릭터 외형을 붙일 ID/JSON")
    ap.add_argument("--neg", default="", help="추가 네거티브")
    ap.add_argument("--raw", action="store_true", help="품질 태그/기본 네거티브 자동 추가 안 함")
    ap.add_argument("--cutout", action="store_true", help="prompt: 배경을 지운 투명 PNG로 저장 (vn.py px sprite 의 입력)")
    ap.add_argument("--no-face", action="store_true", help="얼굴 보정 생략 (도트 LoRA 그림은 보정하면 픽셀이 뭉개짐)")
    ap.add_argument("--name", default=None, help="prompt·bg·pixel 파일 이름 / icon 세트(폴더) 이름")
    ap.add_argument("--subject", choices=list(PIXEL_SUBJECTS), help="pixel: 대상 종류 (기본 object)")
    ap.add_argument("--px", type=int, metavar="16~512", help="pixel: 결과 가로 픽셀 수 (기본 128)")
    ap.add_argument("--colors", type=int, metavar="2~256", help="pixel: 팔레트 색 수 (기본 32)")
    ap.add_argument("--dither", choices=list(DITHERS), help="pixel: 디더링 (기본 none)")
    ap.add_argument("--opaque", action="store_true", help="pixel·icon: 투명 배경 대신 배경 유지")
    ap.add_argument("--style", choices=list(ICON_STYLES), help="icon: 스타일 (기본 game)")
    ap.add_argument("--tile", choices=["auto"] + list(ICON_TILES), help="icon --style glossy: 타일 색 (기본 auto)")
    ap.add_argument("--motions", default="walk", help=f"sheet: 동작 (쉼표로 구분: {','.join(sheetlib.MOTION_ORDER)})")
    ap.add_argument("--dirs", default="down,left,right,up", help="sheet: 방향 (쉼표로 구분: down,left,right,up)")
    ap.add_argument("--frames", type=int, choices=list(sheetlib.FRAMES), default=4, help="sheet: 동작당 프레임 수")
    ap.add_argument("--no-mirror", action="store_true", help="sheet: 왼쪽을 오른쪽 반전 대신 따로 생성")
    ap.add_argument("--cell-px", type=int, metavar="16~256", help="sheet: 도트화 (칸 가로 픽셀 수). 생략하면 일반 그림")
    ap.add_argument("--hires", action="store_true", help="sheet: 하이레즈 켜기 (기본 끔)")
    ap.add_argument("--sizes", default=None, metavar="256,128,64",
                    help="icon: 원본(1024) 외에 함께 저장할 크기 (기본 256,128,64, 빈 값이면 원본만)")
    ap.add_argument("--pose", metavar="poses/파일.png",
                    help="포즈 따라 그리기: input/poses/ 의 포즈 (vn.py pose list / pose detect). bg에서는 무시")
    ap.add_argument("--pose-strength", type=_ratio(0.1, 2.0), metavar="0.1~2.0",
                    help="포즈 강도 (기본: 설정값, 모델을 바꾸면 그 모델 권장값)")
    ap.add_argument("--pose-end", type=_ratio(0.1, 1.0), metavar="0.1~1.0", help="포즈 적용 구간 끝 (기본: 설정값)")
    ap.add_argument("--pose-model", metavar="파일", help="ControlNet 파일 (models/controlnet/, 기본: 설정값)")
    a = ap.parse_args(argv)
    if a.n is None:
        a.n = 1 if a.mode in ("prompt", "icon") else 4
    if not a.pose and (a.pose_strength is not None or a.pose_end is not None or a.pose_model):
        ap.error("--pose-strength/--pose-end/--pose-model 은 --pose 와 함께 쓰세요")
    if a.pose_model and not find_model("controlnet", a.pose_model):
        names = [c["name"] for c in poselib.list_controlnets()]
        ap.error(f"ControlNet 파일을 찾을 수 없습니다: {a.pose_model} (설치된 파일: {', '.join(names) or '없음'})")
    return a


def to_job(a):
    job = {"mode": a.mode, "preset": a.model, "loras": a.loras, "count": a.n, "seed": a.seed,
           "size": a.size, "hires": not a.fast, "hands": not a.no_hands, "face": not a.no_face,
           "upscale": a.upscale, "negative": a.neg, "raw": a.raw, "name": a.name, "cutout": a.cutout}
    if a.mode == "prompt":
        job["prompt"] = a.target
        if a.char:
            job["character_data"] = char_ref(a.char)
    elif a.mode == "bg":
        job["prompt"] = a.target
    elif a.mode == "pixel":
        job["prompt"] = a.target
        job["pixel"] = {"subject": a.subject, "width": a.px, "colors": a.colors, "dither": a.dither,
                        "transparent": False if a.opaque else None}
    elif a.mode == "sheet":
        p = Path(a.target)
        if (p.suffix == ".json" and p.exists()) or (chars.valid_id(a.target) and chars.path_for(a.target).exists()):
            job["character_data"] = char_ref(a.target)
            job["prompt"] = a.scene
        else:
            job["prompt"] = a.target
        job["hires"] = a.hires
        job["count"] = 1
        job["sheet"] = {"motions": [x.strip() for x in a.motions.split(",") if x.strip()],
                        "directions": [x.strip() for x in a.dirs.split(",") if x.strip()],
                        "frames": a.frames, "mirror": not a.no_mirror, "transparent": not a.opaque,
                        "pixel": {"width": a.cell_px, "colors": a.colors or 32} if a.cell_px else None}
    elif a.mode == "icon":
        job["prompt"] = a.target.replace("\\n", "\n").replace(";", "\n")
        sizes = None if a.sizes is None else [int(x) for x in a.sizes.split(",") if x.strip()]
        job["icon"] = {"style": a.style, "sizes": sizes, "transparent": False if a.opaque else None, "tile": a.tile}
    else:
        job["character_data"] = char_ref(a.target)
        job["prompt"] = a.scene
    if getattr(a, "pose", None):
        job["pose"] = {"name": poselib.normalize_name(a.pose), "strength": a.pose_strength, "end": a.pose_end,
                       "model": a.pose_model}
    return job


def run(job):
    server = load_settings()["comfy_url"]
    r = build(job)
    run_id = uuid.uuid4().hex[:8]
    for node in r["graph"].values():  # 같은 설정을 다시 돌려도 저장 노드는 새로 실행 (ComfyUI 캐시 우회)
        if node.get("class_type") == "SaveImage":
            node["inputs"]["cli_run"] = run_id
    print(f"mode={job['mode']} preset={r['preset']} seed={r['seeds']} nodes={len(r['graph'])}")
    if r.get("pose"):
        ps = r["pose"]
        print(f"포즈: {ps['name']} ({ps['image']}) ControlNet={ps['model']} 강도={ps['strength']} 구간 끝={ps['end']}"
              " — 1차 생성만 (약 40% 느려짐)")
    elif job.get("pose"):
        print("포즈: 배경 모드에서는 쓰지 않습니다")
    for f in comfy.wait(server, comfy.submit(server, r["graph"])):
        print("  output/" + f)


def interactive(base_argv):
    print("대화형 모드: 프롬프트(Danbooru 태그)를 입력하세요. 빈 줄 또는 Ctrl+D로 종료.")
    print("  옵션도 같이 쓸 수 있음 → 예: cat ears, maid, smile --n 2 --size square --model noob")
    while True:
        try:
            line = input("\nprompt> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line:
            return
        text, _, opts = line.partition(" --")
        try:
            a = parse_args(["prompt", text] + base_argv + (shlex.split("--" + opts) if opts else []))
            run(to_job(a))
        except SystemExit:
            continue
        except USER_ERRORS as e:
            print(f"오류: {e}")
        except KeyboardInterrupt:
            print("\n중단했습니다. (ComfyUI에 이미 넣은 작업은 계속 진행될 수 있습니다)")


# ---------------------------------------------------------------------- tag: 이미지 → 프롬프트
def _ratio(lo, hi):
    def conv(s):
        try:
            v = float(s)
        except ValueError:
            raise argparse.ArgumentTypeError(f"숫자를 입력하세요: {s}") from None
        if not lo <= v <= hi:
            raise argparse.ArgumentTypeError(f"{lo}~{hi} 사이 값이어야 합니다: {s}")
        return v
    return conv


def parse_tag_args(argv):
    s = load_settings()
    th = s.get("tagger_threshold", 0.35)
    cth = s.get("tagger_char_threshold", 0.85)
    ap = argparse.ArgumentParser(
        prog="vn.py tag",
        description="이미지에서 Danbooru 태그(프롬프트)를 뽑습니다. ComfyUI는 필요 없습니다.\n"
                    "그룹별 태그(점수)와 최종 프롬프트 한 줄을 출력합니다. 기본으로 '제외 권장' 그룹은 프롬프트에서 뺍니다.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="예: python3 vn.py tag output/haru/sprite/haru_base_00001_.png --threshold 0.5")
    ap.add_argument("images", nargs="+", metavar="이미지", help="이미지 파일 (png/jpg/webp/gif/bmp, 여러 개 가능)")
    ap.add_argument("--threshold", type=_ratio(0.05, 0.95), default=th,
                    help=f"일반 태그 기준값: 낮추면 태그가 많아지고 부정확해짐 (기본 {th})")
    ap.add_argument("--char-threshold", type=_ratio(0.3, 0.99), default=cth,
                    help=f"캐릭터 태그(예: hatsune miku) 기준값 (기본 {cth})")
    ap.add_argument("--model", help="태거 모델 폴더 이름 (models/tagger/<이름>, 기본: 설정값)")
    ap.add_argument("--all", action="store_true", help="'제외 권장' 태그(tachi-e, transparent background, 글자·서명, 선정적 태그 등)도 프롬프트에 넣기")
    a = ap.parse_args(argv)
    if a.model is None:
        a.model = tagger.default_name(s.get("tagger_model"))
    return a


def _reexec_with_engine(what="태거"):
    """numpy/onnxruntime이 없는 Python(예: Homebrew python3)으로 실행했으면 엔진 Python으로 다시 실행"""
    try:
        same = Path(sys.executable).resolve() == ENGINE_PYTHON.resolve()
    except OSError:
        same = False
    if same or os.environ.get("VN_TAG_REEXEC") == "1" or not ENGINE_PYTHON.is_file():
        return
    print(f"({what}에 필요한 라이브러리가 이 Python에 없어 엔진 Python으로 다시 실행합니다: {ENGINE_PYTHON})",
          file=sys.stderr)
    sys.stdout.flush()
    os.environ["VN_TAG_REEXEC"] = "1"
    os.execv(str(ENGINE_PYTHON), [str(ENGINE_PYTHON), str(Path(__file__).resolve())] + sys.argv[1:])


def print_tags(path, res, a, elapsed):
    w, h = res["size"]
    print(f"{path}  ({w}×{h}, 모델 {res['model']}, {elapsed:.1f}초)")
    rating = res["rating"]
    top = max(tagger.RATINGS, key=lambda k: rating.get(k, 0))
    print("  등급: " + ", ".join(f"{k} {rating.get(k, 0) * 100:.0f}%" for k in tagger.RATINGS))
    if top in ("questionable", "explicit"):
        print("  주의: 선정성 등급이 높게 나왔습니다. 생성 기본 네거티브에 nsfw가 있으니 태그를 확인하세요.")
    chosen = []
    for g in tagger.GROUPS:
        items = [t for t in res["tags"] if t["group"] == g
                 and t["score"] >= (a.char_threshold if t["kind"] == "character" else a.threshold)]
        if not items:
            continue
        line = ", ".join(f"{t['tag']} {t['score'] * 100:.0f}%" for t in items)
        note = ""
        if g == "meta" and not a.all:
            note = "  ← 프롬프트에서 뺌 (--all 이면 포함)"
        elif g == "character":
            note = "  ← 기존 캐릭터로 인식됨: 넣으면 그 캐릭터 모습이 강하게 반영됩니다"
        print(f"  [{tagger.GROUP_LABELS[g]}] {line}{note}")
        if g != "meta" or a.all:
            chosen.extend(items)
    print("  프롬프트:")
    print(tagger.to_prompt(chosen) or "(기준값을 넘는 태그가 없습니다 — --threshold 를 낮춰 보세요)")


def tag_main(argv):
    a = parse_tag_args(argv)
    if tagger.runtime_error():
        _reexec_with_engine()
        raise tagger.TaggerError(tagger.runtime_error(), "unavailable")
    if a.model is None:
        raise tagger.TaggerError(tagger.no_model_message(), "unavailable")
    tg = None  # 모델은 처음으로 읽을 수 있는 이미지가 나왔을 때 불러옴 (파일 이름 오타에 수십 초 쓰지 않게)
    failed = 0
    for i, path in enumerate(a.images):
        if i:
            print()
        t1 = time.time()
        try:
            im = tagger.open_image(path)
            try:
                if tg is None:
                    t0 = time.time()
                    tg = tagger.get(a.model)
                    if time.time() - t0 > 1.5:
                        print(f"(태거 모델 불러옴: {time.time() - t0:.1f}초)", file=sys.stderr)
                    t1 += time.time() - t0
                res = tg.predict(im)
            finally:
                im.close()
        except tagger.TaggerError as e:
            if e.kind not in ("image", "error"):
                raise
            print(f"{path}\n  오류: {e}")
            failed += 1
            continue
        except Exception as e:  # 예상 못 한 오류도 이 파일만 실패로 처리하고 다음 파일로
            print(f"{path}\n  오류: 이미지를 처리하지 못했습니다 ({e.__class__.__name__})")
            failed += 1
            continue
        res["model"] = tg.name
        print_tags(path, res, a, time.time() - t1)
    if failed:
        sys.exit(1)


# ---------------------------------------------------------------------- pose: 이미지 → 포즈(OpenPose 맵)
def _size_arg(s):
    if s in SIZES:
        return SIZES[s]
    w, sep, h = s.lower().replace("×", "x").partition("x")
    try:
        w, h = int(w), int(h)
    except ValueError:
        raise argparse.ArgumentTypeError(f"크기는 832x1216 또는 {'/'.join(SIZES)} 형식이어야 합니다: {s}") from None
    if not sep or not (poselib.MIN_SIDE <= w <= poselib.MAX_SIDE and poselib.MIN_SIDE <= h <= poselib.MAX_SIDE):
        raise argparse.ArgumentTypeError(f"가로·세로는 {poselib.MIN_SIDE}~{poselib.MAX_SIDE} 사이여야 합니다: {s}")
    return w, h


def pose_main(argv):
    ap = argparse.ArgumentParser(
        prog="vn.py pose",
        description="포즈 따라 그리기용 포즈(OpenPose 뼈대 그림)를 만들고 관리합니다. ComfyUI는 필요 없습니다.\n"
                    "  detect  이미지에서 사람 자세를 감지해 input/poses/ 에 저장 (전신 그림이 가장 정확)\n"
                    "  row     게임 스프라이트용 포즈 한 줄(동작 프레임을 가로로, 또는 정면·옆·뒤 기준 디자인)을 저장\n"
                    "  list    저장된 포즈 목록",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="예: python3 vn.py pose detect output/haru/sprite/haru_base_00001_.png\n"
               "    python3 vn.py prompt \"1girl, maid, full body\" --pose poses/pose_20261109_120000_ab12.png")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="detect|row|list")
    d = sub.add_parser("detect", help="이미지 → 포즈 저장")
    d.add_argument("images", nargs="+", metavar="이미지", help="이미지 파일 (여러 개 가능)")
    d.add_argument("--size", type=_size_arg, metavar="832x1216",
                   help=f"포즈 맵 크기 (WxH 또는 {'/'.join(SIZES)}). 기본: 원본 비율의 SDXL 크기. 비율이 다르면 가운데 기준으로 자름")
    d.add_argument("--all", action="store_true", help="여러 명 모두 (기본: 가장 큰 사람 1명)")
    d.add_argument("--no-hands", action="store_true", help="손가락 뼈대 빼기")
    sub.add_parser("list", help="저장된 포즈 목록")
    r = sub.add_parser("row", help="스프라이트용 포즈 한 줄 저장",
                       epilog="예: python3 vn.py pose row turnaround / python3 vn.py pose row walk --dir right --base")
    r.add_argument("motion", choices=["turnaround"] + list(sheetlib.MOTION_ORDER),
                   help="turnaround: 서 있는 정면·옆·뒤 3칸 (기준 디자인용) / 그 외: 동작 프레임 한 줄")
    r.add_argument("--dir", default="down", choices=list(sheetlib.DIR_ORDER), help="방향 (기본 down = 정면)")
    r.add_argument("--frames", type=int, default=6, metavar="2~7", help="프레임 수 (기본 6)")
    r.add_argument("--base", action="store_true",
                   help="맨 앞에 서 있는 기준 프레임을 붙임 (줄끼리 캐릭터 크기를 맞추는 기준, px sprite 가 씀)")
    r.add_argument("--cell", type=int, default=288, metavar="px", help="칸 가로 (기본 288, 세로는 1.5배)")
    r.add_argument("--heads", type=float, metavar="2~4", help="SD 비율 뼈대 (예: 2.5등신). 생략하면 약 7등신")
    a = ap.parse_args(argv)

    if a.cmd == "row":
        if a.heads:
            sheetlib.set_heads(a.heads)
        if a.motion == "turnaround":
            cells, origin = sheetlib.TURNAROUND, "turnaround down·right·up"
        else:
            if not 2 <= a.frames <= 7:
                ap.error("--frames 는 2~7")
            cells = sheetlib.row_cells(a.motion, a.dir, a.frames, a.base)
            origin = f"{a.motion} {a.dir} {a.frames}f" + (" +base" if a.base else "")
        origin += f" {a.heads:g}등신" if a.heads else ""
        kp, (W, H) = sheetlib.cells_pose(cells, a.cell)
        meta = poselib.save_pose({"source": "3d", "origin": origin, "width": W, "height": H, "hands": False},
                                 keypoints=kp)
        tags = ", ".join(dict.fromkeys(sheetlib.DIRECTIONS[d][1] for _, d, _ in cells)) if a.motion != "turnaround" \
            else "multiple views, turnaround, front view, side view, back view"
        print(f"저장: poses/{meta['name']}  ({W}×{H}, {len(cells)}칸: {origin})")
        print(f"  생성: python3 vn.py prompt \"<캐릭터 태그>, {tags}, full body, simple background, white background\" "
              f"--pose poses/{meta['name']} --fast --no-hands --no-face --cutout")
        return

    if a.cmd == "list":
        poses = poselib.list_poses()
        if not poses:
            print(f"저장된 포즈가 없습니다 ({poselib.POSE_DIR}). python3 vn.py pose detect <이미지> 로 만드세요.")
            return
        for m in poses:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(m.get("created") or 0)))
            extra = []
            if m.get("people"):
                extra.append(f"{m['people']}명")
            if m.get("hands"):
                extra.append("손")
            if m.get("view"):
                extra.append(m["view"])
            print(f"poses/{m['name']}  {m.get('width')}×{m.get('height')}  {m.get('source')}  {when}  "
                  f"{m.get('origin') or ''} {' '.join(extra)}".rstrip())
        return

    err = poselib.detect_error()
    if err:
        if poselib.runtime_error():
            _reexec_with_engine("포즈 감지")
        raise poselib.PoseError(err, "unavailable")
    W, H = a.size if a.size else (None, None)
    failed = 0
    for i, path in enumerate(a.images):
        if i:
            print()
        try:
            im = poselib.open_image(path)
            try:
                res = poselib.detect(im, W, H, hands=not a.no_hands, all_people=a.all)
                src = poselib.preview_jpeg(im, *res["size"])
            finally:
                im.close()
            meta = poselib.save_pose(
                {"source": "image", "origin": Path(path).name, "width": res["size"][0], "height": res["size"][1],
                 "hands": not a.no_hands, "cropped": res["cropped"], "detected": res["detected"]},
                keypoints=res["keypoints"], src_bytes=src)
        except poselib.PoseError as e:
            if e.kind == "unavailable":
                raise
            print(f"{path}\n  오류: {e}")
            failed += 1
            continue
        w, h = res["size"]
        notes = [f"{res['people']}명"]
        if res["detected"] > res["people"]:
            notes.append(f"감지 {res['detected']}명 중 가장 큰 사람")
        if res["cropped"]:
            notes.append("원본과 비율이 달라 가운데 기준으로 자름")
        if res.get("cold"):
            notes.append(f"모델 불러옴 {res['elapsed']:.1f}초")
        print(f"{path}\n  저장: poses/{meta['name']}  ({w}×{h}, {', '.join(notes)})")
        print(f"  생성: python3 vn.py prompt \"1girl, solo, full body\" --pose poses/{meta['name']}")
    if failed:
        sys.exit(1)


# ---------------------------------------------------------------------- px: 도트 후처리 (생성 그림 → 게임 스프라이트)
def _wh(s):
    w, _, h = s.lower().replace(",", "x").partition("x")
    try:
        return int(w), int(h)
    except ValueError:
        raise argparse.ArgumentTypeError(f"가로x세로 형식이어야 합니다 (예: 48x56): {s}") from None


def px_main(argv):
    ap = argparse.ArgumentParser(
        prog="vn.py px",
        description="풀 도트 게임 리소스 파이프라인 (프로필·디자인 잠금·후처리·검수·레시피·이펙트·목업·출처 기록).\n"
                    "turnaround 외의 명령은 ComfyUI 없이 동작합니다 (PixelOE: envs/src/PixelOE, pixelfx: envs/src/pixelfx).\n"
                    "  profile     게임 아트 프로필(해상도·PPU·팔레트·캐릭터 규격·하지 말 것) 보기 / 팔레트 내보내기\n"
                    "  turnaround  디자인 잠금용 3면(정면·옆·뒤) 기준 그림 생성 + 고정 특징 체크리스트 출력\n"
                    "  sprite      한 줄 그림 → 팔레트 고정·1비트 알파·발 기준 정렬 → Unity 시트 PNG + JSON + 검수\n"
                    "  validate    시트·낱장 PNG 및 JSON 계약(팔레트·1비트 알파·칸·동작 간 피벗·attach) 검수\n"
                    "  recipe      부위 조립 캐릭터 레시피 템플릿 생성(--init), 문자 지도 덤프(--dump), 또는 레시피 실행\n"
                    "  fx          pixelfx(Node) 이펙트 코드 렌더 → 마스터 팔레트·1비트 알파 시트 + 대조 시트\n"
                    "  preview     회색·밝은·어두운 배경 대조 시트 (1배 및 확대)\n"
                    "  mockup      타깃 해상도(예: 640×360) 화면 목업 합성 (+ 3배 확대본)\n"
                    "  compare     버전별(예: v1·v2·v3) 시트 나란히 비교\n"
                    "  provenance  모델·도구 라이선스 판정 및 PROVENANCE.md · CREDITS.md 생성",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="예:\n"
               "  python3 vn.py px profile apostate\n"
               "  python3 vn.py px turnaround --profile apostate --char pastor --seed 2001\n"
               "  python3 vn.py px sprite row.png --cells 7 --profile apostate --char pastor --drop-base --out out/pastor_run_right.png\n"
               "  python3 vn.py px validate out/pastor_*.png --profile apostate --char pastor\n"
               "  python3 vn.py px recipe --init choir --profile apostate --out recipe_choir.py\n"
               "  python3 vn.py px fx profiles/apostate_fx --profile apostate --out out/effects")
    sub = ap.add_subparsers(dest="cmd", required=True,
                            metavar="profile|turnaround|sprite|validate|recipe|fx|preview|mockup|compare|provenance")

    pf = sub.add_parser("profile", help="게임 아트 프로필 조회 및 팔레트 내보내기")
    pf.add_argument("name", nargs="?", default="apostate", help="프로필 ID 또는 JSON 경로 (기본: apostate)")
    pf.add_argument("--list", action="store_true", help="설치된 프로필 목록")
    pf.add_argument("--export-hex", metavar="경로.hex", help="마스터 팔레트를 .hex 파일로 내보내기")
    pf.add_argument("--export-png", metavar="경로.png", help="마스터 팔레트 견본 PNG 내보내기")

    ta = sub.add_parser("turnaround", help="디자인 잠금용 정면·옆·뒤 3면 기준 그림 생성")
    ta.add_argument("--profile", default="apostate", help="게임 프로필 (기본: apostate)")
    ta.add_argument("--char", required=True, help="프로필 안의 캐릭터 ID (예: pastor, guardian)")
    ta.add_argument("--seed", type=int, help="시드 (기본: 캐릭터 디자인 잠금 시드)")
    ta.add_argument("--heads", type=float, metavar="2~4", help="SD 비율 뼈대 등신 (생략하면 프로필 기본값)")
    ta.add_argument("--cell", type=int, help="포즈 한 칸 가로 픽셀 (기본: 프로필의 turnaround_cell=384)")
    ta.add_argument("--name", help="출력 파일 이름 접두어")
    ta.add_argument("--dry-run", action="store_true", help="ComfyUI 실행 없이 포즈 저장 후 생성 명령과 고정 특징만 출력")

    sp = sub.add_parser("sprite", help="한 줄 그림 → 스프라이트 시트 PNG + JSON")
    sp.add_argument("image", help="투명 PNG 한 줄 (프레임이 가로로 나란히)")
    sp.add_argument("--cells", type=int, required=True, help="그림 속 칸 수 (pose row 가 알려 준 칸 수)")
    sp.add_argument("--profile", help="게임 프로필 ID/경로 (지정하면 팔레트·테두리·칸·피벗·부착점을 자동 적용하고 검수)")
    sp.add_argument("--char", help="프로필 안의 캐릭터 ID (예: pastor, guardian)")
    sp.add_argument("--view", default="down", choices=["down", "right", "up"], help="방향 (부착점 적용용, 기본 down)")
    sp.add_argument("--height", type=int, metavar="px",
                    help="첫 칸(기준 프레임) 캐릭터의 키 = 게임 속 픽셀 수 (프로필 캐릭터가 있으면 생략 가능)")
    sp.add_argument("--palette", help="팔레트: .hex, 색 견본 PNG, 또는 프로필 ID")
    sp.add_argument("--outline", metavar="rrggbb", help="실루엣 바깥 1픽셀 테두리 색 (생략하면 프로필 캐릭터 값 또는 없음)")
    sp.add_argument("--cell", type=_wh, metavar="가로x세로", help="시트의 칸 크기 (프로필 캐릭터가 있으면 생략 가능)")
    sp.add_argument("--pivot", type=_wh, metavar="x,y", help="칸 안의 발 위치 (기본: 캐릭터 피벗 또는 가로 가운데·아래에서 4픽셀)")
    sp.add_argument("--ms", type=int, default=100, help="프레임 시간 (기본 100)")
    sp.add_argument("--method", choices=["pixeloe", "box", "auto"], default="pixeloe",
                    help="축소 방식: pixeloe(비정수 축소 윤곽 보존, 기본) / box(LoRA 정확한 1/8 면적 평균) / auto")
    sp.add_argument("--drop-base", action="store_true", help="첫 칸(기준 프레임)은 크기만 재고 시트에서 뺌")
    sp.add_argument("--once", action="store_true", help="반복하지 않는 동작 (JSON의 loop = false)")
    sp.add_argument("--out", required=True, help="결과 PNG (같은 이름의 .json, .preview.png 도 함께)")

    vl = sub.add_parser("validate", help="시트·스프라이트 PNG 및 Unity JSON 계약 검수")
    vl.add_argument("paths", nargs="+", help="검사할 PNG 파일 또는 폴더")
    vl.add_argument("--profile", default="apostate", help="게임 프로필 (기본: apostate)")
    vl.add_argument("--char", help="프로필 안의 캐릭터 ID (칸 크기·피벗·테두리 색 강제)")
    vl.add_argument("--palette", help="프로필 대신 쓸 팔레트 파일")
    vl.add_argument("--cell", type=_wh, help="기대하는 칸 크기 (가로x세로)")
    vl.add_argument("--pivot", type=_wh, help="기대하는 피벗 (x,y)")
    vl.add_argument("--outline", metavar="rrggbb", help="기대하는 바깥 1px 테두리 색")
    vl.add_argument("--single", action="store_true", help="시트 JSON이 없는 낱장 스프라이트로만 검사")

    rc = sub.add_parser("recipe", help="캐릭터 부위 조립 레시피 템플릿 생성·실행·문자 지도 덤프")
    rc.add_argument("script", nargs="?", help="실행할 레시피 .py 파일")
    rc.add_argument("--init", metavar="CHAR_ID", help="프로필 기준으로 새 캐릭터 레시피 .py 템플릿 생성")
    rc.add_argument("--dump", metavar="PNG", help="스프라이트 PNG를 문자 지도(char-map)로 터미널에 출력")
    rc.add_argument("--profile", default="apostate", help="게임 프로필 (기본: apostate)")
    rc.add_argument("--out", help="--init 일 때 저장할 .py 경로, 또는 레시피 실행 시 --out 인자로 전달할 폴더")

    fx = sub.add_parser("fx", help="pixelfx 이펙트 코드(.js) 렌더 → 팔레트·1비트 알파 시트")
    fx.add_argument("src", nargs="?", default="profiles/apostate_fx", help="이펙트 .js 파일·폴더 또는 pixelfx 이펙트 ID(예: fire/torch) (기본: profiles/apostate_fx)")
    fx.add_argument("--out", required=True, help="결과 시트 PNG + JSON 저장 폴더")
    fx.add_argument("--profile", default="apostate", help="게임 프로필 (기본: apostate)")
    fx.add_argument("--palette", help="프로필 대신 쓸 팔레트 파일")
    fx.add_argument("--group", default="custom", help="pixelfx 작업 그룹 이름 (기본: custom)")
    fx.add_argument("--preview", help="확인용 대조 시트 경로 (기본: <out>/effects_preview.png)")

    pv = sub.add_parser("preview", help="확인용 대조 시트 (회색·밝은·어두운 배경)")
    pv.add_argument("images", nargs="+")
    pv.add_argument("--out", required=True)
    pv.add_argument("--scale", type=int, default=3, help="확대 배율 (기본 3)")
    pv.add_argument("--profile", help="게임 프로필 (배경색 적용)")
    pv.add_argument("--also-1x", action="store_true", default=True, help="1배 크기(_1x.png)도 함께 저장 (기본 켜짐)")

    mk = sub.add_parser("mockup", help="타깃 해상도(예: 640×360) 목업 합성기")
    mk.add_argument("spec", help="목업 배치 JSON 파일 또는 시트들이 들어 있는 폴더")
    mk.add_argument("--out", required=True, help="결과 목업 PNG (_x3.png 도 함께 생성)")
    mk.add_argument("--profile", default="apostate", help="게임 프로필 (기본: apostate)")
    mk.add_argument("--scale", type=int, default=3, help="확대본 배율 (기본 3)")

    cm = sub.add_parser("compare", help="버전별 시트 나란히 비교")
    cm.add_argument("items", nargs="+", metavar="라벨=경로[:배율]",
                    help="예: v1=old/pastor.png:4 v3=new/pastor.png:6 (또는 시트 경로만 나열)")
    cm.add_argument("--out", required=True, help="비교 시트 PNG 저장 경로")
    cm.add_argument("--profile", default="apostate", help="게임 프로필 (배경색 적용)")
    cm.add_argument("--scale", type=int, default=4, help="배율을 생략했을 때 쓸 기본 배율 (기본 4)")

    pr = sub.add_parser("provenance", help="출처(PROVENANCE.md)·크레딧(CREDITS.md) 생성 및 라이선스 점검")
    pr.add_argument("target", nargs="?", default=".", help="시트 JSON / provenance.json 이 있는 폴더")
    pr.add_argument("--out-dir", help="PROVENANCE.md · CREDITS.md 를 쓸 폴더 (기본: target)")
    pr.add_argument("--check", help="쉼표로 구분한 모델·도구 이름의 상업 라이선스 적격성만 즉시 확인")

    a = ap.parse_args(argv)
    try:
        from PIL import Image
        from vnlib import pixelpost as pp
        from vnlib import pixelrecipe as prc
    except ImportError:
        _reexec_with_engine("도트 후처리")
        raise

    if a.cmd == "profile":
        if a.list:
            for item in pp.list_profiles():
                print(f"{item['id']}\t{item['name']}\t해상도={item['resolution']} PPU={item['ppu']}\t캐릭터={','.join(item['characters'])}")
            return
        prof = pp.load_profile(a.name)
        if a.export_hex:
            lines = [f"{c['hex']} {c['name']}" for c in prof.get("palette", [])]
            Path(a.export_hex).parent.mkdir(parents=True, exist_ok=True)
            Path(a.export_hex).write_text("\n".join(lines) + "\n", encoding="utf-8")
            print(f"팔레트(.hex) 저장: {a.export_hex}")
        if a.export_png:
            pp.save_palette_png(prof, a.export_png)
            print(f"팔레트 견본(.png) 저장: {a.export_png}")
        print(f"[{prof['id']}] {prof.get('name')} — {prof.get('tone')}")
        print(f"  기준 해상도: {prof['resolution'][0]}×{prof['resolution'][1]}, PPU: {prof['ppu']}, 시점: {prof.get('view')}, 알파: {prof.get('alpha')}")
        print(f"  빛 규칙: {prof.get('light', {}).get('rule')}")
        print(f"  테두리 규칙: {prof.get('outline', {}).get('rule')}")
        print(f"  마스터 팔레트: {len(prof.get('palette', []))}색")
        print("  등장인물 규격:")
        for cid, ch in (prof.get("characters") or {}).items():
            locks = ", ".join((ch.get("design_lock") or {}).get("must_keep", [])[:3])
            print(f"    - {cid} ({ch.get('name')}): 키 {ch.get('height')}px, 칸 {ch['cell'][0]}×{ch['cell'][1]}, "
                  f"피벗 ({ch['pivot'][0]},{ch['pivot'][1]}), 테두리 #{ch.get('outline')} | 잠금: {locks}")
        print(f"  하지 말 것 ({len(prof.get('do_not', []))}항목):")
        for d in prof.get("do_not", [])[:6]:
            print(f"    - 금지: {d['dont']} → 대신: {d['instead']}")
        return

    if a.cmd == "turnaround":
        prof = pp.load_profile(a.profile)
        ch = (prof.get("characters") or {}).get(a.char)
        if not ch:
            ap.error(f"프로필 '{prof['id']}'에 캐릭터 '{a.char}'가 없습니다 (가능: {', '.join(prof.get('characters', {}))})")
        gen = prof.get("generation") or {}
        preset = gen.get("preset", "wai")
        lora = gen.get("lora") or {"name": "SakuLike_ILXL.safetensors", "weight": 1.0}
        pose_model = gen.get("pose_model", "controlnet-openpose-sdxl-1.0.safetensors")
        pose_strength = float(gen.get("pose_strength", 1.2))
        pp.check_models_license([preset, gen.get("ckpt"), lora.get("name"), pose_model, "birefnet.safetensors"],
                                commercial=prof.get("commercial", True))
        heads = a.heads if a.heads is not None else gen.get("heads")
        if heads:
            sheetlib.set_heads(float(heads))
        cell_w = a.cell or int(gen.get("turnaround_cell", 384))
        kp, (W, H) = sheetlib.cells_pose(sheetlib.TURNAROUND, cell_w)
        origin = f"turnaround down·right·up ({prof['id']}:{a.char})" + (f" {heads:g}등신" if heads else "")
        seed = a.seed if a.seed is not None else (ch.get("design_lock") or {}).get("seed") or 2001
        prompt = f"{ch.get('prompt', '')}, multiple views, turnaround, reference sheet, front view, side view, back view, standing, arms at sides, full body, simple background, white background"
        neg = ", ".join(filter(None, [ch.get("negative", ""), gen.get("negative_tags", "")]))
        name = a.name or f"{a.char}_turnaround"
        pose_name = "<turnaround.png>" if a.dry_run else poselib.save_pose(
            {"source": "3d", "origin": origin, "width": W, "height": H, "hands": False}, keypoints=kp)["name"]
        print(f"디자인 잠금 3면 포즈: poses/{pose_name} ({W}×{H})")
        print(f"캐릭터 [{a.char}] 절대 바뀌면 안 되는 특징(디자인 잠금):")
        for item in (ch.get("design_lock") or {}).get("must_keep", []):
            print(f"  ✓ {item}")
        cmd_str = (f"python3 vn.py prompt \"{prompt}\" --pose poses/{pose_name} "
                   f"--pose-model {pose_model} --pose-strength {pose_strength} "
                   f"--lora {lora['name']}:{lora['weight']} --neg \"{neg}\" "
                   f"--fast --no-hands --no-face --cutout --seed {seed} --name {name}")
        print(f"생성 명령:\n  {cmd_str}")
        if a.dry_run:
            return
        run({
            "mode": "prompt", "preset": preset, "loras": [lora], "count": 1, "seed": seed,
            "size": None, "hires": False, "hands": False, "face": False, "upscale": False,
            "negative": neg, "raw": False, "name": name, "cutout": True, "prompt": prompt,
            "pose": {"name": poselib.normalize_name(f"poses/{pose_name}"),
                     "strength": pose_strength, "end": 1.0, "model": pose_model},
        })
        return

    if a.cmd == "preview":
        bgs = pp.profile_bgs(a.profile) if a.profile else pp.PREVIEW_BG
        pp.preview([[Image.open(f).convert("RGBA")] for f in a.images], a.out, scale=a.scale, bgs=bgs, also_1x=a.also_1x)
        print(a.out)
        return

    if a.cmd == "validate":
        targets = pp._expand_validate_paths(a.paths)
        if not targets:
            ap.error("검사할 PNG 파일이 없습니다")
        if a.single:
            prof, _, pal, _, _, oc = pp._resolve_char_spec(a.profile, a.char, a.palette, a.cell, a.pivot, a.outline)
            failed = 0
            for t in targets:
                errs = pp.validate_image(Image.open(t), palette=pal, outline_color=oc)
                print(f"{'PASS' if not errs else 'FAIL'}  {t}" + (f" — {'; '.join(errs)}" if errs else ""))
                failed += bool(errs)
            if failed:
                sys.exit(1)
            return
        res = pp.validate_character_sheets(targets, profile=a.profile, char_id=a.char,
                                           palette=a.palette, cell=a.cell, pivot=a.pivot, outline_color=a.outline)
        for r in res["results"]:
            status = "PASS" if r["ok"] else "FAIL"
            role_tag = " [소품/단독]" if r.get("role") == "prop" else ""
            ns_tag = f", 9-slice {r['nineSlice']}" if r.get("nineSlice") else ""
            detail = f"{role_tag} ({r['frames']}f, 칸 {r['cell']}, 피벗 {r['pivot']}{ns_tag})" if r["ok"] else f"{role_tag} — {'; '.join(r['errors'])}"
            print(f"{status}  {r['path']}{detail}")
        for ce in res["cross_errors"]:
            print(f"FAIL  [동작 간 일관성] {ce}")
        if not res["ok"]:
            sys.exit(1)
        return

    if a.cmd == "recipe":
        if a.dump:
            kit = prc.RecipeKit(a.profile)
            print(kit.dump(Image.open(a.dump)))
            return
        if a.init:
            code = prc.recipe_template(a.profile, a.init)
            if a.out:
                out_p = Path(a.out)
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(code, encoding="utf-8")
                print(f"레시피 템플릿 저장: {out_p}")
            else:
                print(code)
            return
        if not a.script:
            ap.error("실행할 레시피 .py 경로를 지정하거나 --init <캐릭터ID> 또는 --dump <PNG> 를 쓰세요")
        cmd = [sys.executable, str(Path(a.script).resolve())]
        if a.out:
            cmd.extend(["--out", str(a.out)])
        # 레시피 파일이 저장소 밖에 있어도 vnlib를 찾도록 (템플릿의 상위 폴더 탐색은 저장소 안에서만 통함)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [str(ROOT), os.environ.get("PYTHONPATH")])))
        subprocess.run(cmd, check=True, env=env)
        return

    if a.cmd == "fx":
        outs = pp.run_pixelfx(a.src, a.out, palette=a.palette, profile=a.profile, group=a.group, preview_path=a.preview)
        for item in outs:
            print(f"{item['path']}  ({item['frames']}프레임, 피벗 {item['pivot']}, loop={item['loop']}, 검수={'PASS' if item['valid'] else 'FAIL'})")
            if not item["valid"]:
                sys.exit(f"오류: 이펙트 검수 실패: {item['errors']}")
        return

    if a.cmd == "mockup":
        pp.compose_mockup(a.spec, a.out, profile=a.profile, scale=a.scale)
        print(a.out)
        return

    if a.cmd == "compare":
        parsed = []
        for idx, it in enumerate(a.items):
            label, sep, rest = it.partition("=")
            if not sep:
                label, rest = f"v{idx + 1}", label
            scale = a.scale
            if ":" in rest and rest.rsplit(":", 1)[-1].isdigit():
                rest, sc = rest.rsplit(":", 1)
                scale = int(sc)
            parsed.append((label, rest, scale))
        bgs = pp.profile_bgs(a.profile) if a.profile else pp.PREVIEW_BG
        pp.compare_sheets(parsed, a.out, bg=bgs[1])
        print(a.out)
        return

    if a.cmd == "provenance":
        if a.check:
            res = pp.check_models_license([x.strip() for x in a.check.split(",") if x.strip()], commercial=True)
            for it in res["items"]:
                print(f"{it['id']}: [{it['level']}] {it['license']} — {it['note']}")
            return
        out_d = a.out_dir or a.target
        res = pp.write_provenance_markdown(a.target, out_d)
        print(f"PROVENANCE: {res['provenance']} ({res['count']}개 에셋)\nCREDITS:    {res['credits']}")
        return

    # sprite 서브커맨드
    prof, ch, pal, cell, pivot, outline_hex = pp._resolve_char_spec(
        a.profile, a.char, a.palette, a.cell, a.pivot, a.outline)
    height = a.height or (ch.get("height") if ch else None)
    if not height or pal is None or not cell:
        ap.error("--profile 과 --char 를 지정하거나, --height · --palette · --cell 을 모두 지정하세요")
    color = pp.parse_hex(outline_hex) if isinstance(outline_hex, str) else outline_hex
    frames, k = pp.sprite_row(Image.open(a.image), a.cells, height, pal, color, method=a.method)
    heights = [pp.figure_height(f) for f in frames]
    if a.drop_base:
        frames = frames[1:]
    pivot = pivot or (cell[0] // 2, cell[1] - 4)
    out = Path(a.out)
    frames = pp.align(frames, cell, pivot)
    extra = {}
    if prof and a.char:
        kit = prc.RecipeKit(prof, a.char)
        extra.update(kit.char_attach(a.view, frames))
    prov = pp.record_provenance(
        out, method="sprite_row", source_png=a.image,
        command=" ".join(["vn.py", "px", *argv]),
        profile=prof["id"] if prof else None,
        commercial=prof.get("commercial", True) if prof else True,
        write_sidecar=False,
    )
    extra["provenance"] = prov
    pp.pack(frames, out, a.ms, pivot, tags=[(out.stem, 0, len(frames) - 1, not a.once)], extra=extra)
    pp.record_provenance(out, method="sprite_row", source_png=a.image,
                         command=" ".join(["vn.py", "px", *argv]),
                         profile=prof["id"] if prof else None,
                         commercial=prof.get("commercial", True) if prof else True,
                         write_sidecar=True)
    bgs = pp.profile_bgs(prof) if prof else pp.PREVIEW_BG
    pp.preview([frames], out.with_suffix(".preview.png"), scale=3, bgs=bgs, also_1x=True)
    val = pp.validate_sheet(out, profile=prof, char_id=a.char, palette=pal, cell=cell, pivot=pivot, outline_color=color)
    if not val["ok"]:
        sys.exit(f"오류: 생성된 시트가 검수를 통과하지 못했습니다: {'; '.join(val['errors'])}")
    print(f"{out}  ({len(frames)}프레임, 칸 {cell[0]}×{cell[1]}, 피벗 {pivot[0]},{pivot[1]}, 검수 PASS)")
    print(f"  배율 1/{1 / k:.2f} · 칸별 키(px): {heights} — 기준 칸과 많이 다르면 그 프레임을 다시 그리세요")


def main():
    try:
        if len(sys.argv) > 1 and sys.argv[1] == "px":
            return px_main(sys.argv[2:])
        if len(sys.argv) > 1 and sys.argv[1] == "tag":
            return tag_main(sys.argv[2:])
        if len(sys.argv) > 1 and sys.argv[1] == "pose":
            return pose_main(sys.argv[2:])
        a = parse_args()
        if a.mode == "prompt" and not a.target:
            return interactive(sys.argv[2:])
        if a.mode == "export":
            c = char_ref(a.target)
            for mode in ("sprite", "concept"):
                r = build({"mode": mode, "character_data": c, "count": 1, "preset": a.model})
                out = ROOT / "workflows" / f"{c['id']}_{mode}_api.json"
                out.parent.mkdir(exist_ok=True)
                out.write_text(json.dumps(r["graph"], indent=2, ensure_ascii=False))
                print(out)
            return
        run(to_job(a))
    except USER_ERRORS as e:
        sys.exit(f"오류: {e}")
    except KeyboardInterrupt:
        print()
        sys.exit("중단했습니다. (ComfyUI에 이미 넣은 작업은 계속 진행될 수 있습니다)")


if __name__ == "__main__":
    main()
