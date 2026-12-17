"""VFX 탭: pixelfx(envs/src/pixelfx, MIT) 이펙트 목록·GIF 미리보기·색 바꾸기·시트 내보내기.

내보내기는 `vn.py px fx`와 같은 vnlib.pixelpost.run_pixelfx(1비트 알파 시트 PNG+JSON, 게임 프로필이 있으면 그 팔레트로)를 쓴다.
GIF는 pixelfx가 PATH의 ffmpeg로 만든다: envs/bin/ffmpeg (imageio-ffmpeg 바이너리 링크, README 참고).
"""
import asyncio
import hashlib
import json
import os
import re
import subprocess

from vnlib import config
from vnlib import pixelpost as pp

from .common import DATA_DIR, OUTPUT_DIR, ApiError, file_url, rel_posix

PREVIEW_DIR = DATA_DIR / "vfx_preview"  # 다시 만들 수 있는 캐시 (/vfx-preview/…)
HEX_RE = re.compile(r"^#[0-9a-fA-F]{3}([0-9a-fA-F]{3})?$")
LIST_JS = """
import { allIds, loadEffect } from "./tools/lib/fxlib.mjs";
const out = [];
for (const id of allIds()) {
  try {
    const m = (await loadEffect(id)).meta;
    out.push({ id, name: m.name, desc: m.desc, tags: m.tags, loop: !!m.loop, duration: m.duration, size: m.size,
               palette: Array.isArray(m.options?.palette) ? m.options.palette : null });
  } catch {}
}
console.log(JSON.stringify(out));
"""


def _env():
    bins = [str(config.ROOT / "envs" / "bin"), str(pp.NODE_BIN)]  # ffmpeg 링크, T7의 Node
    return dict(os.environ, PATH=os.pathsep.join(bins + [os.environ.get("PATH", "")]))


def _run(args, timeout=120):
    try:
        r = subprocess.run(args, cwd=pp.PIXELFX_DIR, env=_env(), capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise ApiError(503, f"Node.js를 찾을 수 없습니다 ({pp.NODE_BIN}). README의 도트 이펙트 설치를 확인하세요.") from None
    except subprocess.TimeoutExpired:
        raise ApiError(504, "이펙트 렌더가 너무 오래 걸려 멈췄습니다. 다시 시도하세요.") from None
    if r.returncode != 0:
        raise ApiError(500, f"pixelfx 실행 실패: {(r.stderr or r.stdout).strip()[-600:]}")
    return r.stdout


class Vfx:
    def __init__(self):
        self._effects = None
        self._lock = asyncio.Lock()  # Node 렌더는 한 번에 하나

    def available(self):
        return (pp.PIXELFX_DIR / "tools" / "render.mjs").is_file()

    async def effects(self):
        if not self.available():
            return {"available": False, "effects": [], "ffmpeg": False,
                    "error": f"pixelfx가 없습니다: {pp.PIXELFX_DIR}"}
        if self._effects is None:
            out = await asyncio.to_thread(_run, ["node", "--input-type=module", "-e", LIST_JS])
            self._effects = {e["id"]: e for e in json.loads(out)}
        ffmpeg = (config.ROOT / "envs" / "bin" / "ffmpeg").exists()
        return {"available": True, "effects": list(self._effects.values()), "ffmpeg": ffmpeg}

    async def _check(self, body):
        await self.effects()
        fx = (self._effects or {}).get(body.get("id"))
        if not fx:
            raise ApiError(404, f"이펙트를 찾을 수 없습니다: {body.get('id')!r}")
        pal = body.get("palette") or None
        if pal is not None and (not isinstance(pal, list) or not 1 <= len(pal) <= 24
                                or not all(isinstance(c, str) and HEX_RE.match(c) for c in pal)):
            raise ApiError(400, "색은 #rrggbb 형식으로 1~24개여야 합니다")
        return fx, ({"palette": pal} if pal else None)

    async def preview(self, body):
        """GIF(ffmpeg 있을 때) + 접촉 시트 PNG → user/studio/vfx_preview/<키>/<id>/"""
        fx, opts = await self._check(body)
        key = hashlib.sha1(json.dumps(opts, sort_keys=True).encode()).hexdigest()[:10] if opts else "default"
        out = PREVIEW_DIR / key
        d = out / fx["id"]
        async with self._lock:
            if not (d / "contact.png").is_file():
                args = ["node", "tools/render.mjs", fx["id"], "--gif", "--out", str(out)]
                await asyncio.to_thread(_run, args + (["--opts", json.dumps(opts)] if opts else []))
        url = lambda name: f"/vfx-preview/{key}/{fx['id']}/{name}" if (d / name).is_file() else None  # noqa: E731
        return {"id": fx["id"], "gif": url("anim.gif"), "contact": url("contact.png")}

    async def export(self, body):
        """px fx와 같은 시트 내보내기 → output/[<게임>/]vfx/<분류>_<이름>[_색]/ (도트 게임 프로필이면 그 팔레트로)"""
        fx, opts = await self._check(body)
        project = body.get("project") or ""
        if project and project not in config.load_projects():
            raise ApiError(400, f"게임(프로젝트)을 찾을 수 없습니다: {project}")
        profile = project if project and any(p["id"] == project for p in pp.list_profiles()) else None
        name = fx["id"].replace("/", "_").replace("-", "_")
        if opts:
            name += "_" + hashlib.sha1(json.dumps(opts).encode()).hexdigest()[:6]
        out = OUTPUT_DIR / (f"{project}/vfx" if project else "vfx") / name
        async with self._lock:
            try:
                rows = await asyncio.to_thread(pp.run_pixelfx, fx["id"], out, profile=profile, options=opts)
            except (RuntimeError, ValueError) as e:
                raise ApiError(500, str(e)[:800]) from None
        files = sorted(p for p in out.iterdir() if p.suffix in (".png", ".json"))
        return {"ok": True, "folder": rel_posix(out, OUTPUT_DIR), "profile": profile,
                "sheets": [{"name": r["name"], "frames": r["frames"], "valid": r["valid"], "errors": r["errors"]} for r in rows],
                "files": [{"name": p.name, "url": file_url(rel_posix(p, OUTPUT_DIR))} for p in files]}
