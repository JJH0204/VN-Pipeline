"""모션 파이프라인: 영상 → 한 사람의 3D 동작 → Unity Humanoid FBX + .motion.json. 실행은 scripts/motion.sh.
  run VIDEO NAME --source TYPE --choreo TYPE [--start 초] [--duration 초] [--pick X,Y] [--focal-px F] [--smooth light|strong|off]
  export NAME [--smooth light|strong|off] [--in-place | --both] [--foot-lock] [--heels]   이미 추정한 프레임을 다른 보정으로
      다시 내보낸다(추정 없이 수 초). --both: 루트 모션판과 제자리판(_inplace)을 함께
  info VIDEO          길이·fps·크기를 JSON 한 줄로 (VN Studio 모션 탭)
  frame VIDEO T OUT   T초 프레임을 JPEG로 (VN Studio에서 따라갈 사람 고르기)
  import FILE NAME --source TYPE --choreo TYPE   남의 FBX·BVH(Mixamo·라이브러리 등)를 표준 골격으로 바꿔 클립으로 (3단계)
  text PROMPT NAME [--seconds 초] [--seed N]    MoMask 글→모션 (🟡 시안용: 학습 데이터 AMASS 비상업)
결과: output/motion/NAME/{src.mp4, guide_audio.wav, frames/, source.json, NAME_<보정>[_inplace][_footlock].bvh/.fbx/.motion.json}
      import·text는 추정한 프레임이 없어 NAME_off.{bvh,fbx,motion.json}만 (보정 없음 = off)
      output/motion/reference_tpose.fbx — Unity: 이 파일로 Humanoid 아바타를 만들고(Spine2 → UpperChest), 클립은
      Copy From Other Avatar + Root Transform 기준 Original (docs/MOTION_CAPTURE_PLAN.md 4단계)"""
import argparse, json, os, re, shutil, subprocess, sys
from pathlib import Path

from motion import bvh, camera, provenance

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output/motion"
MOMASK = ROOT / "ComfyUI/motion-pipeline/MoMask"
MOMASK_FPS, MOMASK_MAX = 20, 196  # MoMask(HumanML3D): 20fps, 길이는 4프레임 단위, 최대 196프레임 (9.8초)


def ffmpeg(*args):
    import imageio_ffmpeg
    return subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", *map(str, args)], capture_output=True, text=True)


def blender(src, dst, script="bvh_to_fbx.py"):
    r = subprocess.run([str(x) for x in (ROOT / "scripts/blender.sh", "--background", "--python",
                                         ROOT / "scripts/blender" / script, "--", src, dst)], capture_output=True, text=True)
    if r.returncode or not Path(dst).exists():
        why = next((x for x in reversed(r.stdout.splitlines()) if x.startswith("[import] 실패")), "")
        sys.exit(why.replace("[import] 실패: ", "가져오기 실패: ") or f"Blender 변환 실패: {dst}\n{r.stdout[-2000:]}{r.stderr[-2000:]}")


def export(name, smooth, in_place, heels=False, no_collapse_filter=False, foot_lock=False):
    import cv2
    d = OUT / name
    if not (d / "source.json").exists():
        sys.exit(f"{d}/source.json 없음: 먼저 run으로 추정한다")
    ref = OUT / "reference_tpose.fbx"
    if not ref.exists():
        bvh.tpose(OUT / "reference_tpose.bvh")
        blender(OUT / "reference_tpose.bvh", ref)
    fps = cv2.VideoCapture(str(d / "src.mp4")).get(cv2.CAP_PROP_FPS)  # exact (23.976); imageio's metadata rounds to 23.98
    if not fps:
        sys.exit(f"{d}/src.mp4 의 fps를 읽지 못함")
    stem = d / (f"{name}_{smooth}" + "_inplace" * in_place + "_footlock" * foot_lock)  # variants never overwrite each other
    Z = bvh.load_frames(d / "frames")
    if no_collapse_filter:
        filtered = {"enabled": False, "count": 0, "ranges": [], "threshold": None}
    else:
        Z, filtered = bvh.filter_collapsed(Z, fps)
    print(f"무너진 프레임 필터: {filtered['count']}개 (활성: {filtered['enabled']})", flush=True)
    n = bvh.convert(d / "frames", f"{stem}.bvh", fps, smooth, in_place, heels, data=Z, foot_lock=foot_lock)
    blender(f"{stem}.bvh", f"{stem}.fbx")
    rec = provenance.record(**json.loads((d / "source.json").read_text()),
                            cleanup={"smooth": smooth, "in_place": in_place, "heels": heels, "foot_lock": foot_lock, "fps": round(fps, 3), "frames": n,
                                     "collapsed_frames": filtered},
                            quality={"hands": provenance.hand_grade(Z)})
    Path(f"{stem}.motion.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n")
    print(f"{stem}.fbx: {n}프레임 {n / fps:.2f}초, 등급 {rec['license']['level']}, 손 등급 {rec['quality']['hands']['grade']}")


def open_video(path):
    import cv2
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        sys.exit(f"영상을 열지 못함: {path}")
    return cap


def info(video):
    import cv2
    cap = open_video(video)
    ok, img = cap.read()  # size from a decoded frame: it is upright (phone rotation applied), like the frames estimate sees
    if not ok:
        sys.exit(f"영상 프레임을 읽지 못함: {video}")
    fps, n = cap.get(cv2.CAP_PROP_FPS), int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if n <= 0:  # some webm/mkv carry no frame count: count by decoding
        import imageio_ffmpeg
        n = imageio_ffmpeg.count_frames_and_secs(str(video))[0]
    print(json.dumps({"fps": round(fps, 3), "frames": n, "duration": round(n / fps, 3) if fps else 0,
                      "width": img.shape[1], "height": img.shape[0]}))


def frame(video, t, out):
    import cv2
    cap = open_video(video)
    cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
    ok, img = cap.read()
    if not ok or not cv2.imwrite(str(out), img, [cv2.IMWRITE_JPEG_QUALITY, 88]):
        sys.exit(f"{t}초 프레임을 읽지 못함: {video}")


def clip_import(src, name, out, source, source_note, choreo, choreo_note, reasons=(), tool="import", **extra):
    """FBX·BVH → out/NAME/NAME_off.{bvh,fbx,motion.json}. 추정 프레임이 없으니 보정은 off(원본 그대로) 하나뿐이다."""
    d = Path(out) / name
    if not d.exists():  # 실패하면 지운다 (Studio 실행기가 먼저 만든 폴더는 run.log와 함께 남겨 원인을 보인다)
        d.mkdir(parents=True)
        try:
            return clip_import(src, name, out, source, source_note, choreo, choreo_note, reasons, tool, **extra)
        except BaseException:
            shutil.rmtree(d, ignore_errors=True)
            raise
    stem = d / f"{name}_off"
    print("단계: 가져오기", flush=True)
    blender(src, f"{stem}.bvh", "import_to_bvh.py")
    head = Path(f"{stem}.bvh").read_text().split("MOTION", 1)[1]
    n, ft = int(re.search(r"Frames:\s*(\d+)", head)[1]), float(re.search(r"Frame Time:\s*([\d.]+)", head)[1])
    print("단계: FBX 변환", flush=True)
    blender(f"{stem}.bvh", f"{stem}.fbx")
    rec = provenance.record(source, source_note, choreo, choreo_note, reasons, tool=tool,
                            cleanup={"smooth": "off", "in_place": False, "heels": False, "fps": round(1 / ft, 3), "frames": n},
                            original=Path(src).name, **extra)
    Path(f"{stem}.motion.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n")
    print(f"{stem}.fbx: {n}프레임 {n * ft:.2f}초, 등급 {rec['license']['level']}")


def text(a):
    """MoMask 글→모션 1개. 생성물(MoMask/generation/<ext>)은 옮긴 뒤 지운다."""
    ext = f"vn_{a.name}_{os.getpid()}"
    gen = MOMASK / "generation" / ext
    n = min(MOMASK_MAX, max(8, round(a.seconds * MOMASK_FPS / 4) * 4)) if a.seconds else 0
    cmd = [ROOT / "envs/momask/bin/python", "gen_t2m.py", "--ext", ext, "--text_prompt", a.prompt, "--repeat_times", "1",
           "--seed", a.seed, *(["--motion_length", n] if n else [])]
    # 작은 모델이라 MPS 이득이 없다(스파이크 2026-11-13): CPU가 기본이라 이미지 생성과 GPU를 다투지 않는다
    env = dict(os.environ, MOMASK_DEVICE=os.environ.get("MOMASK_DEVICE", "cpu"), PYTORCH_ENABLE_MPS_FALLBACK="1")
    print("단계: 모델 불러오기", flush=True)
    try:
        if subprocess.run(list(map(str, cmd)), cwd=MOMASK, env=env, stdin=subprocess.DEVNULL).returncode:
            sys.exit("MoMask 생성 실패 (위 로그 참고)")
        bvhs = [p for p in (gen / "animations/0").glob("sample0_repeat0_len*.bvh") if not p.stem.endswith("_ik")]
        if not bvhs:
            sys.exit(f"MoMask 결과 BVH가 없습니다: {gen}")
        clip_import(bvhs[0], a.name, a.out, "text", a.prompt, "none", "", tool="momask",
                    generation={"prompt": a.prompt, "seed": a.seed, "seconds": a.seconds})
    finally:
        shutil.rmtree(gen, ignore_errors=True)


def run(a):
    d = OUT / a.name
    if not Path(a.video).is_file():
        sys.exit(f"영상 없음: {a.video}")
    print("단계: 자르기", flush=True)  # "단계:" lines are progress markers for VN Studio
    shutil.rmtree(d / "frames", ignore_errors=True)  # a re-run replaces the estimate; stale frames would mix in
    d.mkdir(parents=True, exist_ok=True)
    cut = ["-ss", a.start, "-i", a.video] + (["-t", a.duration] if a.duration else [])
    r = ffmpeg(*cut, "-an", "-c:v", "libx264", "-crf", "12", d / "src.mp4")
    if r.returncode:
        sys.exit(f"영상 자르기 실패: {r.stderr}")
    if ffmpeg(*cut, "-vn", "-c:a", "pcm_s16le", d / "guide_audio.wav").returncode:
        print("오디오 트랙 없음: guide_audio.wav를 만들지 않았다")
    import cv2
    v = cv2.VideoCapture(str(d / "src.mp4"))  # re-encoded upright, so these are the frames' own width and height
    cam = camera.focal(a.video, (v.get(cv2.CAP_PROP_FRAME_WIDTH), v.get(cv2.CAP_PROP_FRAME_HEIGHT)), a.focal_px)
    print(f"초점 거리 {cam['focal_px']} px ({cam['source']})", flush=True)
    (d / "source.json").write_text(json.dumps(
        {"source": a.source, "source_note": a.source_note, "choreo": a.choreo, "choreo_note": a.choreo_note,
         "reasons": a.reason, "camera": cam}, ensure_ascii=False, indent=2) + "\n")
    print("단계: 모델 불러오기", flush=True)
    from motion.estimate import estimate  # loads the models: only when estimating
    estimate(d / "src.mp4", d / "frames", cam["focal_px"], a.pick, a.det_every)
    print("단계: FBX 변환", flush=True)
    exports(a)


def exports(a):
    for in_place in (False, True) if a.both else (a.in_place,):
        export(a.name, a.smooth, in_place, a.heels, a.no_collapse_filter, a.foot_lock)


def name(s):  # becomes a folder under output/motion
    if not re.fullmatch(r"\w[\w.-]*", s):
        raise argparse.ArgumentTypeError("이름은 글자·숫자·_ . - 만 (폴더 이름이 된다)")
    return s


def main(argv=None):
    p = argparse.ArgumentParser(prog="scripts/motion.sh", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="영상에서 추정하고 내보낸다")
    r.add_argument("video")
    r.add_argument("name", type=name)
    r.add_argument("--start", type=float, default=0, help="시작 초")
    r.add_argument("--duration", type=float, default=0, help="길이 초 (0 = 끝까지)")
    r.add_argument("--pick", type=lambda s: [float(v) for v in s.split(",")],
                   help="여러 명일 때 첫 프레임에서 따라갈 사람 위의 한 점 x,y (원본 픽셀). 없으면 맨 왼쪽 사람")
    r.add_argument("--det-every", type=int, default=8, help="N프레임마다 사람을 다시 찾아 이어 붙인다 (0 = 첫 프레임만)")
    r.add_argument("--source", required=True, choices=provenance.SOURCE, help="원본 영상의 출처")
    r.add_argument("--source-note", default="", help="원본 설명·링크")
    r.add_argument("--choreo", required=True, choices=provenance.CHOREO, help="안무의 출처")
    r.add_argument("--choreo-note", default="", help="안무 이름·원작자")
    r.add_argument("--reason", action="append", default=[], help="출처 사유를 더한다 (여러 번)")
    r.add_argument("--focal-px", type=float, help="카메라 초점 거리(픽셀, python -m motion.camera로 잰 값). 없으면 촬영 폴더 "
                   "takes.csv의 focal_px, 그것도 없으면 SAM 기본값(화면 대각선)")
    e = sub.add_parser("export", help="추정한 프레임을 다시 내보낸다 (보정 바꾸기)")
    e.add_argument("name", type=name)
    for x in (r, e):
        x.add_argument("--smooth", choices=bvh.SMOOTH, default="light",
                       help="light: 빠른 손동작을 덜 지움 / strong: 떨림을 가장 많이 지움 / off: 원본 그대로")
        x.add_argument("--in-place", action="store_true", help="수평 이동을 없앤다 (카메라가 움직인 영상, 게임용 제자리 클립)")
        x.add_argument("--heels", action="store_true", help="힐을 신은 댄서: 뒤꿈치 든 발을 평평하게 펴고 몸을 그만큼 낮춘다")
        x.add_argument("--no-collapse-filter", action="store_true", help="무너진 추정 프레임 필터를 끈다")
        x.add_argument("--foot-lock", action="store_true", help="디딘 발을 제자리에 고정한다 (발 미끄러짐, 파일 이름에 _footlock)")
        x.add_argument("--both", action="store_true", help="루트 모션판과 제자리판(_inplace)을 함께 내보낸다 (걷기·대기는 제자리, 공격 스텝은 루트)")
    i = sub.add_parser("info", help="영상 길이·fps·크기 (JSON)")
    i.add_argument("video")
    f = sub.add_parser("frame", help="한 프레임을 JPEG로")
    f.add_argument("video")
    f.add_argument("t", type=float, help="초")
    f.add_argument("out", help="저장할 .jpg")
    m = sub.add_parser("import", help="FBX·BVH를 표준 골격 클립으로 가져온다")
    m.add_argument("file")
    t = sub.add_parser("text", help="MoMask 글→모션 (🟡 시안용)")
    t.add_argument("prompt", help="영어 문장. 예: a person walks forward and waves.")
    for x in (m, t):
        x.add_argument("name", type=name)
        x.add_argument("--out", default=OUT, help="클립 폴더를 만들 곳 (기본 output/motion)")
    m.add_argument("--source", required=True, choices=provenance.SOURCE, help="파일의 출처")
    m.add_argument("--source-note", default="", help="출처 설명·링크·약관")
    m.add_argument("--choreo", required=True, choices=provenance.CHOREO, help="안무의 출처")
    m.add_argument("--choreo-note", default="", help="안무 이름·원작자")
    m.add_argument("--reason", action="append", default=[], help="출처 사유를 더한다 (여러 번)")
    t.add_argument("--seconds", type=float, default=0, help=f"길이 초 (0 = 모델이 정함, 최대 {MOMASK_MAX / MOMASK_FPS}초)")
    t.add_argument("--seed", type=int, default=1)
    a = p.parse_args(argv)
    if a.cmd == "run":
        run(a)
    elif a.cmd == "import":
        clip_import(a.file, a.name, a.out, a.source, a.source_note, a.choreo, a.choreo_note, a.reason)
    elif a.cmd == "text":
        text(a)
    elif a.cmd == "export":
        exports(a)
    elif a.cmd == "info":
        info(a.video)
    else:
        frame(a.video, a.t, a.out)


if __name__ == "__main__":
    main()
