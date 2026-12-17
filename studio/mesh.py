"""3D 탭: 이미지 한 장 → 3D 메시(GLB) 시안. TripoSR(MIT)를 scripts/mesh.sh 하위 프로세스로 돌린다(envs/triposr).

결과: output/[게임/]models3d/<이름>.glb + <이름>_input.png + <이름>.json. 한 번에 하나만, 이미지 작업·모션 작업이
없을 때만(통합 메모리를 같이 씀) 시작하고, 시작 전에 ComfyUI 모델을 내린다(/free).
"""
import asyncio
import json
import os
import re
import shutil
import tempfile
import time

from vnlib import config

from .comfy_link import ComfyError
from .common import DATA_DIR, OUTPUT_DIR, ROOT, ApiError, file_url, log, rel_posix
from .downloads import safe_filename

MESH_SH = ROOT / "scripts/mesh.sh"
KIND = "models3d"
NAME_RE = re.compile(r"\w[\w.-]{0,59}")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
MAX_IMAGE = 30 * 1024 ** 2
TIMEOUT = 900


class Mesh:
    def __init__(self, comfy, jobs, motion):
        self.comfy, self.jobs, self.motion = comfy, jobs, motion
        self.lock = asyncio.Lock()

    def available(self):
        return (ROOT / "envs/triposr/bin/python").exists() and (ROOT / "envs/src/TripoSR/tsr").is_dir()

    def items(self):
        out = []
        for g in [*OUTPUT_DIR.glob(f"{KIND}/*.glb"), *OUTPUT_DIR.glob(f"*/{KIND}/*.glb")]:
            try:
                meta = json.loads(g.with_suffix(".json").read_text())
            except (OSError, ValueError):
                meta = {}
            png = g.with_name(g.stem + "_input.png")
            rel = rel_posix(g.parent, OUTPUT_DIR)
            out.append({"name": g.stem, "project": rel.split("/")[0] if "/" in rel else "", "mtime": g.stat().st_mtime,
                        "glb_url": file_url(rel_posix(g, OUTPUT_DIR)), "size": g.stat().st_size,
                        "input_url": file_url(rel_posix(png, OUTPUT_DIR)) if png.is_file() else None, "meta": meta})
        return sorted(out, key=lambda x: -x["mtime"])

    async def overview(self):
        return {"available": self.available(), "busy": self.lock.locked(), "items": await asyncio.to_thread(self.items)}

    async def make(self, request):
        """POST /api/mesh — multipart: image, name, project(선택). 끝날 때까지 기다린다(이 Mac에서 약 1분)."""
        if not self.available():
            raise ApiError(503, "TripoSR가 설치되어 있지 않습니다 (envs/triposr, envs/src/TripoSR). README 「이미지 → 3D」를 보세요.")
        if self.lock.locked():
            raise ApiError(409, "3D 만들기가 이미 진행 중입니다. 끝난 뒤 다시 시도하세요.", reason="busy")
        if self.jobs.active or self.motion.active():
            raise ApiError(409, "이미지·모션 작업이 끝난 뒤 시작하세요 (메모리를 같이 씁니다).", reason="busy")
        fields, tmp = {}, None
        try:
            try:
                reader = await request.multipart()
                while (part := await reader.next()) is not None:
                    if part.name != "image":
                        fields[part.name] = (await part.read_chunk(4096)).decode("utf-8", "replace")
                        await part.release()
                        continue
                    fname = safe_filename(part.filename)
                    if os.path.splitext(fname)[1].lower() not in IMAGE_EXTS:
                        raise ApiError(415, "PNG·JPG·WEBP 이미지만 쓸 수 있습니다")
                    DATA_DIR.mkdir(parents=True, exist_ok=True)
                    tmp = tempfile.mkdtemp(dir=DATA_DIR)
                    fields["file"], size = os.path.join(tmp, fname), 0
                    with open(fields["file"], "wb") as f:
                        while chunk := await part.read_chunk(1024 * 1024):
                            size += len(chunk)
                            if size > MAX_IMAGE:
                                raise ApiError(413, f"이미지가 너무 큽니다 (최대 {MAX_IMAGE // 1024 ** 2}MB)")
                            f.write(chunk)
            except (ValueError, AssertionError, KeyError):
                raise ApiError(400, "업로드 형식(multipart/form-data)이 올바르지 않습니다") from None
            if "file" not in fields:
                raise ApiError(400, "image 필드로 그림을 보내세요")
            name, project = fields.get("name", "").strip(), fields.get("project", "").strip()
            if not NAME_RE.fullmatch(name):
                raise ApiError(400, "이름은 글자·숫자·_ . - 만 쓸 수 있습니다 (60자 이하, 파일 이름이 됩니다)")
            if project and project not in config.load_projects():
                raise ApiError(400, f"모르는 게임입니다: {project}")
            out = OUTPUT_DIR / (f"{project}/" if project else "") / KIND / f"{name}.glb"
            if out.exists():
                raise ApiError(409, f"같은 이름의 3D 결과가 이미 있습니다: {name}", reason="exists")
            async with self.lock:
                if self.comfy.running:
                    try:
                        await self.comfy.post_json("/free", {"unload_models": True, "free_memory": True}, timeout=10)
                    except ComfyError as e:
                        log.warning("ComfyUI /free 실패 (그대로 진행): %s", e)
                t0 = time.time()
                p = await asyncio.create_subprocess_exec(str(MESH_SH), fields["file"], str(out), cwd=ROOT,
                                                         stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
                try:
                    text = (await asyncio.wait_for(p.communicate(), TIMEOUT))[0].decode("utf-8", "replace")
                except asyncio.TimeoutError:
                    p.kill()
                    await p.wait()
                    raise ApiError(504, f"3D 만들기가 {TIMEOUT // 60}분 안에 끝나지 않아 멈췄습니다") from None
            lines = [x for x in text.splitlines() if x.strip()]
            if p.returncode or not out.is_file():
                raise ApiError(500, "3D를 만들지 못했습니다: " + (lines[-1] if lines else f"종료 코드 {p.returncode}"),
                               log_tail=lines[-30:])
            log.info("3D 만들기: %s (%.0f초)", out, time.time() - t0)
            item = next(x for x in await asyncio.to_thread(self.items) if x["glb_url"] == file_url(rel_posix(out, OUTPUT_DIR)))
            return {"ok": True, "message": lines[-1], "item": item}
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
