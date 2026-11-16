"""VN Studio 게임 도트 리소스 워크플로 API (프로필·디자인 잠금·후처리·검수·레시피·pixelfx·목업·출처 기록)."""
import asyncio
from pathlib import Path

from PIL import Image

from studio.common import OUTPUT_DIR, ApiError, file_url, rel_posix, safe_path, thumb_url
from vnlib import pixelpost as pp
from vnlib import pixelrecipe as prc
from vnlib import pose as poselib
from vnlib import spritesheet as sheetlib


class GamePixel:
    def __init__(self, jobs):
        self.jobs = jobs
        self._lock = asyncio.Lock()

    def _game_dir(self, profile_id):
        if not profile_id or not str(profile_id).replace("-", "").replace("_", "").isalnum():
            raise ApiError(400, f"올바르지 않은 프로필 ID입니다: {profile_id}")
        d = OUTPUT_DIR / "game" / str(profile_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _scan_outputs(self, profile_id):
        gdir = self._game_dir(profile_id)
        items = []
        for p in sorted(gdir.rglob("*.png"), key=lambda x: x.stat().st_mtime, reverse=True):
            rel = rel_posix(p, OUTPUT_DIR)
            kind = "preview" if ("preview" in p.stem or "mockup" in p.stem or "compare" in p.stem) else "sheet"
            has_json = p.with_suffix(".json").is_file()
            items.append({
                "name": p.name,
                "rel": rel,
                "url": file_url(rel),
                "thumb": thumb_url(rel),
                "json_url": file_url(rel_posix(p.with_suffix(".json"), OUTPUT_DIR)) if has_json else None,
                "kind": kind,
                "mtime": p.stat().st_mtime,
            })
        docs = {}
        for doc_name in ("PROVENANCE.md", "CREDITS.md"):
            dp = gdir / doc_name
            if dp.is_file():
                docs[doc_name] = {"url": file_url(rel_posix(dp, OUTPUT_DIR)), "text": dp.read_text(encoding="utf-8")[:4000]}
        return items, docs

    async def overview(self, profile_id="apostate"):
        def _load():
            profiles = pp.list_profiles()
            pid = profile_id or (profiles[0]["id"] if profiles else "apostate")
            try:
                prof = pp.load_profile(pid)
            except ValueError as e:
                raise ApiError(404, str(e)) from None
            fx_dir = pp.PROFILE_DIR / f"{prof['id']}_fx"
            fx_files = sorted(f.stem for f in fx_dir.glob("*.js") if not f.name.startswith("_")) if fx_dir.is_dir() else []
            items, docs = self._scan_outputs(prof["id"])
            return {
                "profiles": profiles,
                "profile": prof,
                "fx_sources": fx_files,
                "licenses": pp.LICENSES,
                "tools": {
                    **pp.tool_versions(),
                    "pixeloe_ready": (pp.PIXELOE_SRC / "pixeloe").is_dir(),
                    "pixelfx_ready": (pp.PIXELFX_DIR / "tools" / "render.mjs").is_file(),
                    "node_ready": (pp.NODE_BIN / "node").is_file(),
                },
                "outputs": items,
                "docs": docs,
            }
        return await asyncio.to_thread(_load)

    async def turnaround(self, body):
        pid = body.get("profile") or "apostate"
        cid = body.get("char")
        try:
            prof = pp.load_profile(pid)
        except ValueError as e:
            raise ApiError(404, str(e)) from None
        ch = (prof.get("characters") or {}).get(cid)
        if not ch:
            raise ApiError(400, f"프로필 '{pid}'에 캐릭터 '{cid}'가 없습니다")
        gen = prof.get("generation") or {}
        preset = body.get("preset") or gen.get("preset", "wai")
        lora = gen.get("lora") or {"name": "SakuLike_ILXL.safetensors", "weight": 1.0}
        pose_model = gen.get("pose_model", "controlnet-openpose-sdxl-1.0.safetensors")
        pose_strength = float(gen.get("pose_strength", 1.2))
        try:
            pp.check_models_license([preset, gen.get("ckpt"), lora.get("name"), pose_model, "birefnet.safetensors"],
                                    commercial=prof.get("commercial", True))
        except ValueError as e:
            raise ApiError(400, str(e)) from None

        heads = body.get("heads") if body.get("heads") is not None else gen.get("heads")
        cell_w = int(body.get("cell") or gen.get("turnaround_cell", 384))

        def _make_pose():
            if heads:
                sheetlib.set_heads(float(heads))
            kp, (W, H) = sheetlib.cells_pose(sheetlib.TURNAROUND, cell_w)
            origin = f"turnaround down·right·up ({pid}:{cid})" + (f" {float(heads):g}등신" if heads else "")
            return poselib.save_pose({"source": "3d", "origin": origin, "width": W, "height": H, "hands": False}, keypoints=kp)

        meta = await asyncio.to_thread(_make_pose)
        seed = body.get("seed")
        if seed is None:
            seed = (ch.get("design_lock") or {}).get("seed") or 2001
        base_prompt = (body.get("prompt") or ch.get("prompt") or "").strip()
        prompt = f"{base_prompt}, multiple views, turnaround, reference sheet, front view, side view, back view, standing, arms at sides, full body, simple background, white background"
        neg = ", ".join(filter(None, [body.get("negative") or ch.get("negative", ""), gen.get("negative_tags", "")]))
        name = body.get("name") or f"{cid}_turnaround"
        job = await self.jobs.submit({
            "mode": "prompt",
            "preset": preset,
            "loras": [lora],
            "count": 1,
            "seed": int(seed),
            "size": None,
            "hires": False,
            "hands": False,
            "face": False,
            "upscale": False,
            "negative": neg,
            "raw": False,
            "name": name,
            "cutout": True,
            "prompt": prompt,
            "pose": {"name": poselib.normalize_name(f"poses/{meta['name']}"),
                     "strength": pose_strength, "end": 1.0, "model": pose_model},
        })
        return {"job": job, "pose": meta["name"], "design_lock": ch.get("design_lock")}

    async def postprocess_sprite(self, body):
        pid = body.get("profile") or "apostate"
        cid = body.get("char") or None
        view = body.get("view") or "down"
        img_rel = (body.get("image") or "").strip()
        if not img_rel:
            raise ApiError(400, "입력 이미지 경로(output/ 기준)를 입력하세요")
        src_path = safe_path(OUTPUT_DIR, img_rel)
        cells_n = int(body.get("cells") or 3)
        ms = int(body.get("ms") or 100)
        method = body.get("method") or "pixeloe"
        drop_base = bool(body.get("drop_base", False))
        once = bool(body.get("once", False))
        out_name = (body.get("name") or f"{cid or src_path.stem}_{view}").strip()
        if not out_name.endswith(".png"):
            out_name += ".png"

        def _run():
            prof, ch, pal, cell, pivot, outline_hex = pp._resolve_char_spec(
                pid, cid, None, body.get("cell"), body.get("pivot"), body.get("outline"))
            height = int(body.get("height") or (ch.get("height") if ch else 48))
            cell = tuple(cell or (64, 64))
            pivot = tuple(pivot or (cell[0] // 2, cell[1] - 8))
            color = pp.parse_hex(outline_hex) if isinstance(outline_hex, str) else outline_hex
            frames, k = pp.sprite_row(Image.open(src_path), cells_n, height, pal, color, method=method)
            heights = [pp.figure_height(f) for f in frames]
            if drop_base and len(frames) > 1:
                frames = frames[1:]
            frames = pp.align(frames, cell, pivot)
            gdir = self._game_dir(prof["id"])
            out_path = safe_path(gdir, out_name, must_exist=False)
            extra = {}
            if prof and cid and cid in (prof.get("characters") or {}):
                kit = prc.RecipeKit(prof, cid)
                extra.update(kit.char_attach(view, frames))
            cmd_str = f"vn.py px sprite {img_rel} --cells {cells_n} --profile {pid}" + (f" --char {cid}" if cid else "")
            prov = pp.record_provenance(out_path, method="sprite_row", source_png=src_path, command=cmd_str,
                                        profile=prof["id"], commercial=prof.get("commercial", True), write_sidecar=False)
            extra["provenance"] = prov
            pp.pack(frames, out_path, ms, pivot, tags=[(out_path.stem, 0, len(frames) - 1, not once)], extra=extra)
            pp.record_provenance(out_path, method="sprite_row", source_png=src_path, command=cmd_str,
                                 profile=prof["id"], commercial=prof.get("commercial", True), write_sidecar=True)
            pv_path = out_path.with_suffix(".preview.png")
            pp.preview([frames], pv_path, scale=3, bgs=pp.profile_bgs(prof), also_1x=True)
            val = pp.validate_sheet(out_path, profile=prof, char_id=cid, palette=pal, cell=cell, pivot=pivot, outline_color=color)
            rel_out = rel_posix(out_path, OUTPUT_DIR)
            rel_pv = rel_posix(pv_path, OUTPUT_DIR)
            return {
                "sheet": file_url(rel_out),
                "preview": file_url(rel_pv),
                "heights": heights,
                "scale_denom": round(1 / k, 2) if k else None,
                "validation": val,
            }

        async with self._lock:
            try:
                return await asyncio.to_thread(_run)
            except (ValueError, RuntimeError) as e:
                raise ApiError(400, str(e)) from None

    async def validate(self, body):
        pid = body.get("profile") or "apostate"
        cid = body.get("char") or None
        rel = (body.get("path") or f"game/{pid}").strip()
        target = safe_path(OUTPUT_DIR, rel, must_exist=False)

        def _run():
            if not target.exists():
                raise ApiError(404, f"검사할 경로가 없습니다: {rel}")
            if target.is_dir():
                paths = sorted(j.with_suffix(".png") for j in target.rglob("*.json")
                               if j.with_suffix(".png").is_file() and j.stem != "provenance")
                if cid:
                    paths = [p for p in paths if p.name.startswith(f"{cid}_")]
            else:
                paths = [target]
            if not paths:
                return {"ok": True, "results": [], "cross_errors": [], "message": "검사할 시트 파일(.png+.json)이 아직 없습니다"}
            res = pp.validate_character_sheets(paths, profile=pid, char_id=cid) if cid or len(paths) == 1 else {
                "ok": True, "results": [pp.validate_sheet(p, profile=pid) for p in paths], "cross_errors": [],
            }
            if not cid and len(paths) > 1:
                res["ok"] = all(r["ok"] for r in res["results"])
            for r in res["results"]:
                try:
                    r["rel"] = rel_posix(Path(r["path"]), OUTPUT_DIR)
                except ValueError:
                    r["rel"] = r["path"]
            return res

        return await asyncio.to_thread(_run)

    async def render_fx(self, body):
        pid = body.get("profile") or "apostate"
        effect = (body.get("effect") or "all").strip()

        def _run():
            prof = pp.load_profile(pid)
            fx_dir = pp.PROFILE_DIR / f"{prof['id']}_fx"
            src = fx_dir if effect in ("all", "") else (fx_dir / (effect if effect.endswith(".js") else f"{effect}.js"))
            out_dir = self._game_dir(prof["id"]) / "effects"
            pv_path = out_dir / "effects_preview.png"
            outs = pp.run_pixelfx(src, out_dir, profile=prof, group=prof["id"], preview_path=pv_path)
            return {
                "effects": outs,
                "preview": file_url(rel_posix(pv_path, OUTPUT_DIR)),
                "preview_1x": file_url(rel_posix(out_dir / "effects_preview_1x.png", OUTPUT_DIR)),
            }

        async with self._lock:
            try:
                return await asyncio.to_thread(_run)
            except (ValueError, RuntimeError) as e:
                raise ApiError(400, str(e)) from None

    async def action(self, body):
        pid = body.get("profile") or "apostate"
        act = body.get("action")
        cid = body.get("char") or "choir"

        def _run():
            prof = pp.load_profile(pid)
            gdir = self._game_dir(prof["id"])
            if act == "recipe_run":
                code = prc.recipe_template(prof, cid)
                rfile = gdir / f"recipe_{cid}.py"
                rfile.write_text(code, encoding="utf-8")
                cdir = gdir / cid
                ns = {"__name__": "__not_main__", "__file__": str(rfile)}
                exec(compile(code, str(rfile), "exec"), ns)
                built = ns["build_all"](cdir)
                pv = cdir / f"{cid}_preview.png"
                return {
                    "action": act,
                    "script": rel_posix(rfile, OUTPUT_DIR),
                    "sheets": [rel_posix(p, OUTPUT_DIR) for p in built],
                    "preview": file_url(rel_posix(pv, OUTPUT_DIR)) if pv.is_file() else None,
                }
            if act == "mockup":
                out_p = gdir / "mockup.png"
                pp.compose_mockup(gdir, out_p, profile=prof, scale=3)
                return {
                    "action": act,
                    "mockup": file_url(rel_posix(out_p, OUTPUT_DIR)),
                    "mockup_x3": file_url(rel_posix(gdir / "mockup_x3.png", OUTPUT_DIR)),
                }
            if act == "provenance":
                res = pp.write_provenance_markdown(gdir, gdir)
                return {
                    "action": act,
                    **res,
                    "provenance_url": file_url(rel_posix(Path(res["provenance"]), OUTPUT_DIR)),
                    "credits_url": file_url(rel_posix(Path(res["credits"]), OUTPUT_DIR)),
                }
            raise ApiError(400, f"지원하지 않는 작업입니다: {act}")

        async with self._lock:
            try:
                return await asyncio.to_thread(_run)
            except ApiError:
                raise
            except Exception as e:
                raise ApiError(400, str(e)) from None
