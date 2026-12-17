"""모션 파이프라인: 영상 → 한 사람의 3D 동작 → Unity Humanoid FBX + .motion.json. 실행은 scripts/motion.sh.
  run VIDEO NAME --source TYPE --choreo TYPE [--start 초] [--duration 초] [--pick X,Y] [--focal-px F] [--smooth light|strong|off]
  export NAME [--smooth light|strong|off] [--in-place | --both] [--foot-lock] [--heels]   이미 추정한 프레임을 다른 보정으로
      다시 내보낸다(추정 없이 수 초). --both: 루트 모션판과 제자리판(_inplace)을 함께
  info VIDEO          길이·fps·크기를 JSON 한 줄로 (VN Studio 모션 탭)
  frame VIDEO T OUT   T초 프레임을 JPEG로 (VN Studio에서 따라갈 사람 고르기)
결과: output/motion/NAME/{src.mp4, guide_audio.wav, frames/, source.json, NAME_<보정>[_inplace][_footlock].bvh/.fbx/.motion.json}
      output/motion/reference_tpose.fbx — Unity: 이 파일로 Humanoid 아바타를 만들고(Spine2 → UpperChest), 클립은
      Copy From Other Avatar + Root Transform 기준 Original (docs/MOTION_CAPTURE_PLAN.md 4단계)"""
import argparse, json, re, shutil, subprocess, sys
from pathlib import Path

from motion import bvh, camera, provenance

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output/motion"


def ffmpeg(*args):
    import imageio_ffmpeg
    return subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", *map(str, args)], capture_output=True, text=True)


def blender(src, dst):
    r = subprocess.run([str(x) for x in (ROOT / "scripts/blender.sh", "--background", "--python",
                                         ROOT / "scripts/blender/bvh_to_fbx.py", "--", src, dst)], capture_output=True, text=True)
    if r.returncode or not Path(dst).exists():
        sys.exit(f"Blender FBX 변환 실패: {dst}\n{r.stdout[-2000:]}{r.stderr[-2000:]}")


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
    a = p.parse_args(argv)
    if a.cmd == "run":
        run(a)
    elif a.cmd == "export":
        exports(a)
    elif a.cmd == "info":
        info(a.video)
    else:
        frame(a.video, a.t, a.out)


if __name__ == "__main__":
    main()
