"""모션 탭 — 영상 속 한 사람의 동작 → Unity Humanoid FBX (STUDIO_SPEC §11, docs/MOTION_CAPTURE_PLAN.md 2-2).

추정·변환은 전부 `scripts/motion.sh` 하위 프로세스가 한다(envs/sam3d — 엔진 Python에는 torch가 없고 설치도 금지, §0).
이 모듈은 업로드, 실행기(한 번에 1개), 진행률, 클립 목록, 다시 내보내기, Unity 묶음, 휴지통만 맡는다.

- 올린 영상: user/studio/motion_uploads/ (gitignored /user/). 최근 KEEP_UPLOADS개만 남긴다.
- 실행: Studio 이미지 작업이나 ComfyUI 큐가 비어 있지 않으면 끝날 때까지 **기다렸다가**(대기 1칸) ComfyUI `/free`로
  모델을 내리고 시작한다 — 통합 메모리 24GB를 같이 쓴다. jobs.py는 상태만 읽는다.
- 진행: SSE `motion` 이벤트 = public(). 단계는 cli.py가 찍는 "단계: …" 줄, 프레임은 "fNNNNNN 2.30s" 줄로 안다.
  로그 전체는 output/motion/<이름>/run.log. 취소·Studio 종료는 프로세스 그룹째 끝낸다.
"""
import asyncio
import io
import json
import os
import re
import shutil
import signal
import tempfile
import time
import zipfile
from collections import deque

from vnlib import config

from .comfy_link import ComfyError
from .downloads import safe_filename
from .common import (DATA_DIR, OUTPUT_DIR, ROOT, ApiError, file_url, log, rel_posix, safe_path, to_bool,
                     to_number, to_text)

MOTION_SH = ROOT / "scripts/motion.sh"
OUT = OUTPUT_DIR / "motion"
UPLOADS = DATA_DIR / "motion_uploads"
KEEP_UPLOADS = 5
MAX_UPLOAD = 16 * 1024 ** 3
CHUNK = 1024 * 1024
VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi")
CLIP_EXTS = (".fbx", ".bvh")  # 가져오기 (Mixamo·Rokoko·라이브러리)
MAX_CLIP = 512 * 1024 ** 2
NAME_RE = re.compile(r"\w[\w.-]{0,59}")  # motion/cli.py name()과 같은 규칙 + 길이 제한 (폴더 이름)
UPLOAD_RE = re.compile(r"u\d{8}_\d{6}_[0-9a-f]{6}\.[a-z0-9]{2,4}")
SOURCES = ("own", "ai_video", "third_party", "library", "service", "unknown")  # = motion/provenance.py SOURCE
CHOREOS = ("own", "none", "third_party")                                        # = motion/provenance.py CHOREO
SMOOTHS = ("light", "strong", "off")                                            # = motion/bvh.py SMOOTH
# 내보낸 변형: NAME_<보정>[_inplace][_footlock].{bvh,fbx,motion.json} (motion/cli.py export, 제자리·발 고정판이 서로 덮어쓰지 않음)
VARIANT_RE = re.compile(r"(light|strong|off)(_inplace)?(_footlock)?")
# 이 Mac 실측 (M4 Pro): 모델 불러오기 ≈15초, 프레임당 2.3초, 사람 다시 찾는 프레임 9초, 자르기+FBX 변환 ≈15초
TIMING = {"load": 15, "per_frame": 2.3, "per_detect": 9, "export": 15, "text": 35}  # text: MoMask 1개 + 변환 (CPU)
SALE_REFUSED = ("판매용 모드에서는 글로 만들기(MoMask)를 쓸 수 없습니다. 학습 데이터(AMASS)가 비상업이라 시안용입니다. "
                "시안을 만들려면 모델·LoRA 탭 › 전역 설정에서 판매용 모드를 끄세요.")
FRAME_RE = re.compile(r"^f(\d{6}) ")
STAGE_RE = re.compile(r"^단계: (.+)$")
LOG_TAIL = 40


def estimate_seconds(frames, det_every):
    per = TIMING["per_frame"] if not det_every else \
        ((det_every - 1) * TIMING["per_frame"] + TIMING["per_detect"]) / det_every
    return TIMING["load"] + TIMING["export"] + frames * per


async def run_cli(args, timeout):
    """scripts/motion.sh <args> → (returncode, stdout, stderr). 시간 초과면 프로세스 그룹째 끝내고 504."""
    p = await asyncio.create_subprocess_exec(str(MOTION_SH), *args, cwd=ROOT, stdin=asyncio.subprocess.DEVNULL,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                             start_new_session=True)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        _killpg(p.pid, signal.SIGKILL)
        await p.wait()
        raise ApiError(504, f"모션 도구가 {timeout}초 안에 끝나지 않았습니다") from None
    return p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _killpg(pid, sig):
    try:
        os.killpg(pid, sig)  # start_new_session → pgid = pid. bash → python → ffmpeg·Blender 까지 같이
    except (ProcessLookupError, PermissionError):
        pass


def _last_line(text):
    lines = [x for x in text.splitlines() if x.strip()]
    return lines[-1].strip() if lines else ""


def clip_dir(name):
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise ApiError(400, "클립 이름은 글자·숫자·_ . - 만 쓸 수 있습니다 (60자 이하)")
    safe_path(OUT, name)  # 검사만. 경로는 풀지 않은 OUT 기준 (output/이 심볼릭 링크여도 _clip의 rel_posix가 맞게)
    d = OUT / name
    if not d.is_dir():
        raise ApiError(404, f"클립을 찾을 수 없습니다: {name}")
    return d


def upload_path(uid):
    if not isinstance(uid, str) or not UPLOAD_RE.fullmatch(uid):
        raise ApiError(400, "올린 영상 id가 올바르지 않습니다")
    p = UPLOADS / uid
    if not p.is_file():
        raise ApiError(404, "올린 영상을 찾을 수 없습니다. 다시 올려 주세요 (최근 영상 %d개만 보관합니다)" % KEEP_UPLOADS)
    return p


def readme(stem, meta):
    lic, hands = meta.get("license") or {}, (meta.get("quality") or {}).get("hands") or {}
    level = {"ok": "🟢 문구상 문제 없음", "check": "🟡 확인 필요", "no": "🔴 명시적 제한"}.get(lic.get("level"), "?")
    reasons = "".join(f"\n  - {r}" for r in lic.get("reasons") or [])
    return f"""{stem} — VN Studio 모션 클립 (Unity용 묶음)

들어 있는 파일
- {stem}.fbx: 애니메이션 (Humanoid, Mixamo식 뼈 이름, 손가락은 원본에 있을 때만)
- {stem}.motion.json: 출처·등급·손 등급. FBX 옆에 같이 두세요 (영상을 만들 때 확인).
- {stem}.bvh: 같은 동작의 BVH (3ds Max Biped·다른 DCC용, Unity에는 필요 없음).
- guide_audio.wav: 원본 소리 (있을 때). Timeline 타이밍 맞추기용이며, 음원 권리는 따로입니다.
- reference_tpose.fbx: 기준 T자세. 아바타를 만들 때 한 번만 쓰면 됩니다.

Unity 가져오기 설정
1. reference_tpose.fbx → Rig: Animation Type = Humanoid, Avatar Definition = Create From This Model.
   Configure…에서 Spine2를 UpperChest에 지정하고 Apply.
2. {stem}.fbx → Rig: Animation Type = Humanoid, Avatar Definition = Copy From Other Avatar,
   Source = reference_tpose의 아바타. (메시 없는 FBX는 Unity가 첫 애니메이션 프레임을 기본 자세로 읽습니다)
3. {stem}.fbx → Animation: Root Transform Rotation, Root Transform Position (Y), Root Transform Position (XZ)의
   Based Upon을 모두 Original로. 기본값(Body Orientation)은 첫 프레임 몸 방향을 정면으로 삼아 춤이 통째로 돌아갑니다.
   반복 동작이면 Loop Time을 켭니다. 수평 이동은 Bake Into Pose로 없어지지 않으니, 제자리 클립은 VN Studio에서
   [제자리]로 다시 내보내세요.
4. Timeline: 영상 카메라 기준 방향을 살리려면 Animation 클립의 Remove Start Offset을 끕니다.

이 클립
- 출처 등급: {level}{reasons}
- 손 등급: {hands.get("grade", "?")} — A 손 클로즈업까지 / B 전신·허리 위 샷까지(손 클로즈업은 피함) / C 전신 원거리·뒷줄·1차 시안만
"""


def _export_flags(b):
    """요청의 내보내기 선택 → (motion.cli 인자, 기록용 옵션). both는 루트판+제자리판(_inplace)을 함께 만든다."""
    o = {k: to_bool(b.get(k, False), label) for k, label in
         (("in_place", "제자리"), ("heels", "힐 보정"), ("foot_lock", "발 고정"), ("both", "제자리·루트 함께"))}
    flags = ["--both" if o["both"] else "--in-place" if o["in_place"] else None,
             "--heels" if o["heels"] else None, "--foot-lock" if o["foot_lock"] else None]
    return [f for f in flags if f], o


class Motion:
    def __init__(self, hub, comfy, jobs):
        self.hub, self.comfy, self.jobs = hub, comfy, jobs
        self.state = None  # 마지막 실행 (대기·진행 중이거나 끝난 것). Studio를 다시 켜면 비어 있다
        self.task = None
        self.proc = None
        self.export_lock = asyncio.Lock()

    # ------------------------------------------------------------------ 상태
    def active(self):
        return bool(self.state and self.state["status"] in ("waiting", "running"))

    def public(self):
        return dict(self.state) if self.state else None

    def publish(self):
        self.hub.publish("motion", self.public())

    def busy_reason(self):
        """모션을 시작하면 안 되는 이유 (이미지 작업과 메모리를 같이 씀) | None"""
        n = len(self.jobs.active)
        if n:
            return f"이미지 작업 {n}개가 끝나면 시작합니다 (메모리를 같이 씁니다)"
        c = self.comfy
        if c.running and (c.queue_running_ids or c.queue_pending_ids):
            return "ComfyUI에서 다른 작업이 실행 중입니다. 끝나면 시작합니다"
        return None

    async def overview(self):
        return {"run": self.public(), "clips": await asyncio.to_thread(self.clips), "timing": TIMING,
                "busy": self.busy_reason(), "dir": str(OUT)}

    # ------------------------------------------------------------------ 업로드·영상 정보·프레임
    async def upload(self, request):
        """POST /api/motion/uploads — multipart `video` 하나. 디스크로 바로 흘려 쓴다(큰 파일)."""
        if request.content_length is not None and request.content_length > MAX_UPLOAD:
            raise ApiError(413, f"영상이 너무 큽니다 (최대 {MAX_UPLOAD // 1024 ** 3}GB)")
        try:
            reader = await request.multipart()
            part = await reader.next()
            while part is not None and part.name != "video":
                await part.release()
                part = await reader.next()
        except (ValueError, AssertionError, KeyError):
            raise ApiError(400, "업로드 형식(multipart/form-data)이 올바르지 않습니다") from None
        if part is None or not part.filename:
            raise ApiError(400, "video 필드로 영상 파일을 보내세요")
        ext = os.path.splitext(part.filename)[1].lower()
        if ext not in VIDEO_EXTS:
            raise ApiError(415, "영상 파일(%s)만 올릴 수 있습니다" % " ".join(VIDEO_EXTS))
        UPLOADS.mkdir(parents=True, exist_ok=True)
        uid = f"u{time.strftime('%Y%m%d_%H%M%S')}_{os.urandom(3).hex()}{ext}"
        tmp, size = UPLOADS / (uid + ".part"), 0
        try:
            with open(tmp, "wb") as f:
                while chunk := await part.read_chunk(CHUNK):
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise ApiError(413, f"영상이 너무 큽니다 (최대 {MAX_UPLOAD // 1024 ** 3}GB)")
                    await asyncio.to_thread(f.write, chunk)
            if not size:
                raise ApiError(400, "빈 파일입니다")
            os.replace(tmp, UPLOADS / uid)
        finally:
            tmp.unlink(missing_ok=True)
        try:
            info = await self._probe(UPLOADS / uid)
        except ApiError:
            (UPLOADS / uid).unlink(missing_ok=True)
            raise
        item = {"id": uid, "filename": part.filename[:200], "size": size, **info}
        (UPLOADS / (uid + ".json")).write_text(json.dumps(item, ensure_ascii=False))
        log.info("모션 영상 올림: %s (%s, %.1fMB, %s초, %sfps, %s×%s)", uid, item["filename"], size / 1e6,
                 info["duration"], info["fps"], info["width"], info["height"])
        await asyncio.to_thread(self._prune_uploads)
        return item

    @staticmethod
    async def _probe(path):
        rc, out, err = await run_cli(["info", str(path)], 60)
        try:
            info = json.loads(_last_line(out))
            if rc or not info.get("fps") or not info.get("frames"):
                raise ValueError
        except ValueError:
            raise ApiError(415, "영상을 읽지 못했습니다: " + (_last_line(err) or "알 수 없는 형식")) from None
        return info

    def _prune_uploads(self):
        keep = self.state["upload"] if self.active() else None
        metas = sorted(UPLOADS.glob("u*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for j in metas[KEEP_UPLOADS:]:
            uid = j.name[:-5]
            if uid != keep:
                (UPLOADS / uid).unlink(missing_ok=True)
                j.unlink(missing_ok=True)
        for p in UPLOADS.glob("*.part"):  # 끊긴 업로드
            if time.time() - p.stat().st_mtime > 86400:
                p.unlink(missing_ok=True)

    def upload_info(self, uid):
        p = upload_path(uid)
        try:
            return json.loads((UPLOADS / (uid + ".json")).read_text())
        except (OSError, ValueError):
            return {"id": uid, "filename": p.name, "size": p.stat().st_size}

    async def frame(self, uid, t):
        """GET /api/motion/uploads/{id}/frame?t= → JPEG bytes (원본 크기, 회전 적용)"""
        p = upload_path(uid)
        fd, tmp = tempfile.mkstemp(suffix=".jpg")
        os.close(fd)
        try:
            rc, out, err = await run_cli(["frame", str(p), str(t), tmp], 60)
            if rc:
                raise ApiError(422, _last_line(err + out) or "프레임을 읽지 못했습니다")
            with open(tmp, "rb") as f:
                return f.read()
        finally:
            os.unlink(tmp)

    # ------------------------------------------------------------------ 실행
    def _new_name(self, name):
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise ApiError(400, "클립 이름은 글자·숫자·_ . - 만 쓸 수 있습니다 (60자 이하, 폴더 이름이 됩니다)")
        if (OUT / name).exists() or (self.active() and self.state["name"] == name):
            raise ApiError(409, f"같은 이름의 클립이 이미 있습니다: {name}. 다른 이름을 쓰거나 그 클립을 먼저 지우세요.",
                           reason="exists")
        return name

    @staticmethod
    def _provenance(b):
        """원본·안무 출처 → (source, choreo, 설명들, 추가 사유) — 영상 추정과 가져오기가 같이 쓴다"""
        source, choreo = b.get("source"), b.get("choreo")
        if source not in SOURCES:
            raise ApiError(400, "원본 영상의 출처를 고르세요")
        if choreo not in CHOREOS:
            raise ApiError(400, "안무의 출처를 고르세요")
        snote = to_text(b.get("source_note"), "원본 설명", 300).strip()
        cnote = to_text(b.get("choreo_note"), "안무 설명", 300).strip()
        if not snote:
            raise ApiError(400, "원본 영상 설명(어디서 났는지·링크)을 적으세요")
        if not cnote:
            raise ApiError(400, "안무 설명(안무 이름·원작자, 안무가 아니면 동작 이름)을 적으세요")
        reasons = b.get("reasons") or []
        if not isinstance(reasons, list) or len(reasons) > 10:
            raise ApiError(400, "추가 사유는 10개까지의 목록이어야 합니다")
        reasons = [r for r in (to_text(x, "추가 사유", 300).strip() for x in reasons) if r]
        return source, choreo, snote, cnote, reasons

    def _run_args(self, b):
        uid = b.get("upload")
        video = upload_path(uid)
        info = self.upload_info(uid)
        name = self._new_name(b.get("name"))
        source, choreo, snote, cnote, reasons = self._provenance(b)
        start = to_number(b.get("start", 0), "시작", 0, 1e6)
        duration = to_number(b.get("duration", 0), "길이", 0, 1e6)
        total = float(info.get("duration") or 0)
        if total and start >= total:
            raise ApiError(400, f"시작 위치({start:.2f}초)가 영상 길이({total:.2f}초)보다 깁니다")
        seg = min(duration or total - start, total - start) if total else duration
        frames = max(1, round(seg * float(info.get("fps") or 0))) if seg else 0
        det_every = to_number(b.get("det_every", 8), "사람 다시 찾기 간격", 0, 120, int)
        smooth = b.get("smooth") or "light"
        if smooth not in SMOOTHS:
            raise ApiError(400, "보정은 light, strong, off 중 하나입니다")
        flags, xopts = _export_flags(b)
        focal = b.get("focal_px")
        focal = None if focal in (None, "") else to_number(focal, "초점 거리", 50, 1e5)
        args = ["run", str(video), name, f"--source={source}", f"--source-note={snote}", f"--choreo={choreo}",
                f"--choreo-note={cnote}", *(f"--reason={r}" for r in reasons), f"--start={start}",
                f"--duration={duration}", f"--det-every={det_every}", f"--smooth={smooth}"]
        pick = b.get("pick")
        if pick not in (None, ""):
            if not isinstance(pick, list) or len(pick) != 2:
                raise ApiError(400, "pick은 [x, y] (원본 픽셀)이어야 합니다")
            x = to_number(pick[0], "고른 점 x", 0, info.get("width") or 1e5)
            y = to_number(pick[1], "고른 점 y", 0, info.get("height") or 1e5)
            pick = [round(x, 1), round(y, 1)]
            args.append(f"--pick={pick[0]},{pick[1]}")
        else:
            pick = None
        if focal:
            args.append(f"--focal-px={focal}")
        args += flags
        opts = {"start": start, "duration": duration, "pick": pick, "det_every": det_every, "smooth": smooth,
                "focal_px": focal, **xopts, "source": source, "choreo": choreo}
        return args, {"upload": uid, "filename": info.get("filename"), "name": name, "frames": frames,
                      "estimate": round(estimate_seconds(frames, det_every)), "options": opts}

    async def start(self, body):
        """POST /api/motion/runs"""
        if self.active():
            raise ApiError(409, "이미 모션 작업이 있습니다. 끝나거나 취소한 뒤 다시 시작하세요.", reason="busy")
        args, st = self._run_args(body)
        return self._launch(args, st)

    async def text_start(self, body):
        """POST /api/motion/text {prompt, name, seconds, seed} — MoMask 글→모션 (🟡 시안용, 판매용 모드에서는 거부)"""
        if config.load_settings().get("sale_mode", True):
            raise ApiError(403, SALE_REFUSED, reason="sale_mode")
        if self.active():
            raise ApiError(409, "이미 모션 작업이 있습니다. 끝나거나 취소한 뒤 다시 시작하세요.", reason="busy")
        name = self._new_name(body.get("name"))
        prompt = to_text(body.get("prompt"), "문장", 300).strip()
        if not prompt:
            raise ApiError(400, "만들 동작을 영어 문장으로 적으세요 (예: a person walks forward and waves.)")
        seconds = to_number(body.get("seconds", 0), "길이", 0, 9.8)
        seed = to_number(body.get("seed", 1), "시드", 0, 2 ** 31 - 1, int)
        args = ["text", f"--seconds={seconds}", f"--seed={seed}", f"--out={OUT}", "--", prompt, name]
        return self._launch(args, {"kind": "text", "upload": None, "filename": None, "name": name, "frames": 0,
                                   "estimate": TIMING["text"], "options": {"prompt": prompt, "seconds": seconds, "seed": seed}})

    def _launch(self, args, st):
        st.update(id=f"m{time.strftime('%Y%m%d_%H%M%S')}", status="waiting", stage="대기", frame=0, eta=None,
                  created=time.time(), started=None, finished=None, updated=time.time(), wait_reason=None,
                  error=None, log_tail=None, last_line="")
        self.state = st
        self.task = asyncio.create_task(self._run(st, args))
        self.publish()
        log.info("모션 작업 %s: %s (%d프레임 예상, 약 %d분)", st["id"], st["name"], st["frames"], st["estimate"] // 60)
        return st

    def _set(self, st, **kw):
        st.update(kw, updated=time.time())
        if st is self.state:
            self.publish()

    async def _run(self, st, args):
        logf = None
        tail = deque(maxlen=LOG_TAIL)
        try:
            while reason := self.busy_reason():
                if reason != st["wait_reason"]:
                    self._set(st, wait_reason=reason)
                await asyncio.sleep(2)
            if self.comfy.running:  # SDXL 모델을 내려 통합 메모리를 비운다
                try:
                    await self.comfy.post_json("/free", {"unload_models": True, "free_memory": True}, timeout=10)
                    log.info("모션 시작 전 ComfyUI 메모리 비움 (/free)")
                except ComfyError as e:
                    log.warning("ComfyUI /free 실패 (그대로 진행): %s", e)
            d = OUT / st["name"]
            d.mkdir(parents=True, exist_ok=True)
            logf = open(d / "run.log", "w", encoding="utf-8")
            self._set(st, status="running", stage="모델 불러오기" if st.get("kind") == "text" else "자르기",
                      started=time.time(), wait_reason=None,
                      eta=st["estimate"])
            self.proc = await asyncio.create_subprocess_exec(
                str(MOTION_SH), *args, cwd=ROOT, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, start_new_session=True)
            first = None  # 첫 프레임이 끝난 시각 (모델 불러오기 이후 속도를 재는 기준)
            buf = ""
            while chunk := await self.proc.stdout.read(65536):
                buf += chunk.decode("utf-8", "replace")
                *lines, buf = re.split(r"[\r\n]", buf)  # tqdm 진행 막대는 \r 로 줄을 덮어쓴다
                for line in filter(str.strip, lines):
                    logf.write(line + "\n")
                    tail.append(line)
                    first = self._progress(st, line, first)
            logf.write(buf)
            rc = await self.proc.wait()
            if rc == 0:
                self._set(st, status="done", stage="완료", eta=0, finished=time.time(), frame=st["frames"])
                log.info("모션 작업 끝: %s (%.0f초)", st["name"], st["finished"] - st["started"])
            else:
                if buf.strip():
                    tail.append(buf.strip())
                err = next((x for x in reversed(tail) if not FRAME_RE.match(x)), "") or f"종료 코드 {rc}"
                self._set(st, status="error", stage="실패", eta=None, finished=time.time(), error=err[:500],
                          log_tail=list(tail))
                log.warning("모션 작업 실패: %s — %s", st["name"], err)
        except asyncio.CancelledError:
            await self._kill()
            self._set(st, status="cancelled", stage="취소됨", eta=None, finished=time.time(), log_tail=list(tail))
            log.info("모션 작업 취소: %s", st["name"])
        except Exception as e:  # noqa: BLE001 — 실행기가 죽지 않게: 오류로 표시
            log.exception("모션 실행기 오류")
            await self._kill()
            self._set(st, status="error", stage="실패", eta=None, finished=time.time(), error=f"{e.__class__.__name__}: {e}",
                      log_tail=list(tail))
        finally:
            self.proc = None
            if logf:
                logf.close()

    def _progress(self, st, line, first):
        """한 줄 → 단계·프레임·남은 시간 갱신. 반환: 첫 프레임 시각"""
        now, n_all = time.time(), st["frames"]
        m = STAGE_RE.match(line)
        if m:
            stage = m.group(1).strip()
            eta = TIMING["export"] if stage == "FBX 변환" else st["eta"]
            self._set(st, stage=stage, eta=eta, last_line=line[:200])
            return first
        m = FRAME_RE.match(line)
        if not m:
            st["last_line"] = line[:200]
            return first
        n = int(m.group(1)) + 1
        if n > n_all:
            n_all = n
        if first is None or n == 1:
            first = now
            per = estimate_seconds(1, st["options"]["det_every"]) - TIMING["load"] - TIMING["export"]
        else:
            per = (now - first) / max(1, n - 1)
        self._set(st, stage="추정", frame=n, frames=n_all, eta=round((n_all - n) * per + TIMING["export"]),
                  last_line=line[:200])
        return first

    async def _kill(self):
        p = self.proc
        if p is None or p.returncode is not None:
            return
        _killpg(p.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(p.wait(), 5)
        except asyncio.TimeoutError:
            _killpg(p.pid, signal.SIGKILL)
            await p.wait()

    async def cancel(self):
        """POST /api/motion/runs/cancel"""
        if not self.active():
            raise ApiError(409, "진행 중인 모션 작업이 없습니다")
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        return self.public()

    async def close(self):
        if self.task and not self.task.done():
            log.info("Studio 종료: 진행 중인 모션 작업을 멈춥니다")
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    # ------------------------------------------------------------------ 가져오기
    async def import_clip(self, request):
        """POST /api/motion/import — multipart: file(.fbx|.bvh), name, source, source_note, choreo, choreo_note.
        Blender로 표준 골격 BVH → Unity FBX (수 초). 결과는 영상 클립과 같은 목록·미리보기·Unity 묶음으로 간다."""
        fields, tmp, size = {}, None, 0
        try:
            try:
                reader = await request.multipart()
                while (part := await reader.next()) is not None:
                    if part.name != "file":
                        fields[part.name] = (await part.read_chunk(4096)).decode("utf-8", "replace")
                        await part.release()
                        continue
                    ext = os.path.splitext(part.filename or "")[1].lower()
                    if ext not in CLIP_EXTS:
                        raise ApiError(415, "FBX·BVH 파일만 가져올 수 있습니다")
                    UPLOADS.mkdir(parents=True, exist_ok=True)
                    tmp = tempfile.mkdtemp(dir=UPLOADS)  # 원래 파일 이름 그대로 (.motion.json의 original)
                    fields["filename"] = safe_filename(part.filename) or f"clip{ext}"
                    with open(os.path.join(tmp, fields["filename"]), "wb") as f:
                        while chunk := await part.read_chunk(CHUNK):
                            size += len(chunk)
                            if size > MAX_CLIP:
                                raise ApiError(413, f"파일이 너무 큽니다 (최대 {MAX_CLIP // 1024 ** 2}MB)")
                            f.write(chunk)
            except (ValueError, AssertionError, KeyError):
                raise ApiError(400, "업로드 형식(multipart/form-data)이 올바르지 않습니다") from None
            if not tmp or not size:
                raise ApiError(400, "file 필드로 FBX·BVH 파일을 보내세요")
            name = self._new_name(fields.get("name"))
            source, choreo, snote, cnote, reasons = self._provenance(fields)
            async with self.export_lock:
                t0 = time.time()
                rc, out, err = await run_cli(["import", f"--source={source}", f"--source-note={snote}", f"--choreo={choreo}",
                                              f"--choreo-note={cnote}", f"--out={OUT}", "--",
                                              os.path.join(tmp, fields["filename"]), name], 300)
            if rc:
                raise ApiError(422, _last_line(err) or _last_line(out) or "가져오지 못했습니다",
                               log_tail=(out + err).splitlines()[-LOG_TAIL:])
            log.info("모션 가져오기: %s ← %s (%.1f초)", name, fields["filename"], time.time() - t0)
            return {"ok": True, "message": _last_line(out), "clip": await asyncio.to_thread(self._clip, OUT / name)}
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)

    # ------------------------------------------------------------------ 클립
    def clips(self):
        if not OUT.is_dir():
            return []
        items = [self._clip(d) for d in OUT.iterdir() if d.is_dir() and not d.is_symlink() and NAME_RE.fullmatch(d.name)]
        return sorted(items, key=lambda c: -c["mtime"])

    def _clip(self, d):
        name, variants, meta = d.name, [], None
        for j in sorted(d.glob(f"{name}_*.motion.json")):
            key = j.name[len(name) + 1:-len(".motion.json")]
            if not VARIANT_RE.fullmatch(key):
                continue
            smooth = key.split("_")[0]
            try:
                m = json.loads(j.read_text())
            except (OSError, ValueError):
                continue
            c = m.get("cleanup") or {}
            fbx = d / f"{name}_{key}.fbx"
            variants.append({"key": key, "smooth": smooth, "in_place": bool(c.get("in_place")),
                             "foot_lock": bool(c.get("foot_lock")), "heels": bool(c.get("heels")), "frames": c.get("frames"),
                             "fps": c.get("fps"), "mtime": j.stat().st_mtime,
                             "fbx_url": file_url(rel_posix(fbx, OUTPUT_DIR)) if fbx.is_file() else None,
                             "json_url": file_url(rel_posix(j, OUTPUT_DIR))})
            if variants[-1]["mtime"] >= max(v["mtime"] for v in variants):  # 등급·손 등급은 가장 최근 내보내기 기준
                meta = m
        rel = lambda f: file_url(rel_posix(d / f, OUTPUT_DIR)) if (d / f).is_file() else None  # noqa: E731
        frames = d / "frames"
        return {
            "name": name, "mtime": d.stat().st_mtime, "variants": variants, "incomplete": not variants,
            "running": self.active() and self.state["name"] == name,
            "src_url": rel("src.mp4"), "audio_url": rel("guide_audio.wav"), "log_url": rel("run.log"),
            "frames_url": file_url(rel_posix(frames, OUTPUT_DIR)) if frames.is_dir() else None,
            "fps": variants[0]["fps"] if variants else None,
            "license": (meta or {}).get("license"), "hands": ((meta or {}).get("quality") or {}).get("hands"),
            "source": (meta or {}).get("source"), "choreography": (meta or {}).get("choreography"),
            "created": (meta or {}).get("created"), "tool": ((meta or {}).get("tool") or {}).get("estimator"),
            "prompt": ((meta or {}).get("generation") or {}).get("prompt"), "camera": (meta or {}).get("camera"),
        }

    def _check_idle(self, name):
        if self.active() and self.state["name"] == name:
            raise ApiError(409, "이 클립은 지금 만드는 중입니다. 끝나거나 취소한 뒤 다시 시도하세요.", reason="running")

    async def export(self, name, body):
        """POST /api/motion/clips/{name}/export {smooth, in_place, heels, foot_lock, both} — 이미 추정한 프레임을 다른 보정으로 (수 초)"""
        d = clip_dir(name)
        self._check_idle(name)
        smooth = body.get("smooth") or "light"
        if smooth not in SMOOTHS:
            raise ApiError(400, "보정은 light, strong, off 중 하나입니다")
        flags, xopts = _export_flags(body)
        if not (d / "source.json").is_file() or not any((d / "frames").glob("f*.npz")):
            raise ApiError(409, "추정한 프레임이 없어 다시 내보낼 수 없습니다 (추정이 끝나지 않은 클립)")
        async with self.export_lock:
            t0 = time.time()
            rc, out, err = await run_cli(["export", name, f"--smooth={smooth}", *flags], 300)
        if rc:
            raise ApiError(500, "다시 내보내지 못했습니다: " + (_last_line(err) or _last_line(out)),
                           log_tail=(out + err).splitlines()[-LOG_TAIL:])
        log.info("모션 다시 내보내기: %s %s %s (%.1f초)", name, smooth, " ".join(flags), time.time() - t0)
        return {"ok": True, "message": _last_line(out), "clip": await asyncio.to_thread(self._clip, d)}

    async def bundle(self, name, variant):
        """GET /api/motion/clips/{name}/bundle?variant=<보정>[_inplace][_footlock] → (zip bytes, 파일 이름)"""
        d = clip_dir(name)
        if not isinstance(variant, str) or not VARIANT_RE.fullmatch(variant):
            raise ApiError(400, "변형은 light·strong·off에 _inplace·_footlock이 붙은 이름입니다")
        stem = f"{name}_{variant}"
        fbx, meta, ref = d / f"{stem}.fbx", d / f"{stem}.motion.json", OUT / "reference_tpose.fbx"
        for p in (fbx, meta, ref):
            if not p.is_file():
                raise ApiError(404, f"묶을 파일이 없습니다: {p.name}")

        def build():
            m = json.loads(meta.read_text())
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for p in (fbx, meta, d / f"{stem}.bvh", d / "guide_audio.wav", ref):
                    if p.is_file():
                        z.write(p, f"{stem}/{p.name}")
                z.writestr(f"{stem}/README.txt", readme(stem, m))
            return buf.getvalue()

        return await asyncio.to_thread(build), f"{stem}_unity.zip"

    async def delete(self, name):
        """DELETE /api/motion/clips/{name} → output/.trash/motion/<이름> (갤러리 삭제와 같은 휴지통)"""
        d = clip_dir(name)
        self._check_idle(name)
        dest = OUTPUT_DIR / ".trash" / "motion" / name
        if dest.exists():
            dest = dest.with_name(f"{name}.{time.strftime('%Y%m%d-%H%M%S')}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.move, str(d), str(dest))
        log.info("모션 클립 삭제(휴지통): %s → %s", name, dest)
        return {"ok": True, "name": name, "trash": str(dest)}
