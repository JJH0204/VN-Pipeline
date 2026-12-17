"""도트 후처리·검증기·내보내기 계약·레시피·목업·출처·pixelfx 자체 검사.
실행:
  /Volumes/T7/VN-Pipeline/ComfyUI/Installs/ComfyUI/standalone-env/bin/python tests/test_pixelpost.py
  PYTHONPATH=. /Volumes/T7/VN-Pipeline/envs/sam3d/bin/python -m pytest tests/test_pixelpost.py tests/test_pose_heads.py
"""
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from vnlib import pixelpost as pp  # noqa: E402
from vnlib import pixelrecipe as prc  # noqa: E402

PAL = np.array([[0, 0, 0], [255, 255, 255], [200, 30, 30]], np.uint8)


def _figure(arm=False):
    a = np.zeros((12, 12, 4), np.uint8)
    a[2:10, 4:7] = 255
    if arm:
        a[5, 7:11] = 255
    return Image.fromarray(a, "RGBA")


def test_pixelpost_core():
    # to_palette: 가장 가까운 팔레트 색 (Oklab)
    assert pp.to_palette(np.array([[[10, 5, 5], [180, 40, 50], [230, 240, 235]]], np.uint8), PAL).tolist() == [PAL[[0, 2, 1]].tolist()]

    # anchor/align: 팔을 옆으로 뻗어도 발 바닥선과 머리 중심은 그대로
    assert pp.anchor(_figure(False)) == pp.anchor(_figure(True)) == (5, 10)
    cells = pp.align([_figure(False), _figure(True)], (16, 16), (8, 14))
    assert all(np.asarray(c)[13, 7, 3] == 255 and np.asarray(c)[14, 7, 3] == 0 for c in cells)

    # outline: 바깥 1픽셀, islands: 작은 조각 제거
    o = np.asarray(pp.outline(_figure(False), (1, 2, 3)))
    assert tuple(o[1, 5]) == (1, 2, 3, 255) and o[2, 5, 0] == 255 and o[0, 5, 3] == 0
    m = np.zeros((10, 10), bool)
    m[1:8, 1:8] = True
    m[9, 9] = True
    assert pp.islands(m).sum() == 49

    # reduce box mode (엔진·PixelOE 없이 1/8 축소)
    big = Image.new("RGBA", (64, 64), (200, 30, 30, 255))
    sm = pp.reduce(big, (8, 8), method="box")
    assert sm.size == (8, 8)


def test_profile_and_palette():
    prof = pp.load_profile("apostate")
    assert prof["resolution"] == [640, 360] and prof["ppu"] == 32
    assert len(prof["palette"]) == 32 and len(prof["do_not"]) == 14
    assert "pastor" in prof["characters"] and "guardian" in prof["characters"]
    pal = pp.load_palette("apostate")
    assert pal.shape == (32, 3)
    named = pp.load_named_palette("apostate")
    assert named["ink"] == (8, 8, 10) and named["gold1"] == (62, 48, 24)


def test_export_contract_and_validators():
    cells = [pp.outline(_figure(False), (0, 0, 0)), pp.outline(_figure(True), (0, 0, 0))]
    cells = pp.align(cells, (16, 16), (8, 14))
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        att = pp.attach_meta((8, 14), attach={"hand": [10, 8], "mouth": [[9, 4], None]},
                             pieces={"revolver": {"sprite": "revolver", "at": "hand", "pivot": [2, 6]}},
                             hover=0, n_frames=2)
        assert att["attachFromPivot"] == {"hand": [2, 6], "mouth": [[1, 10], None]}
        assert "pieces" not in att["attach"]

        sheet_path = d / "walk.png"
        sheet = pp.pack(cells, sheet_path, 100, (8, 14), tags=[("walk", 0, 1, True)], extra=att)
        doc = json.loads((d / "walk.json").read_text(encoding="utf-8"))
        assert sheet.size == (32, 16) and doc["frames"][1]["frame"] == {"x": 16, "y": 0, "w": 16, "h": 16}
        assert doc["meta"]["pivot"] == [8, 14] and doc["meta"]["pivotNormalized"] == [0.5, 0.125]
        assert doc["meta"]["frameTags"] == [{"name": "walk", "from": 0, "to": 1, "loop": True}]
        assert doc["meta"]["attach"]["hand"] == [10, 8]

        # 정상 시트는 검증 통과
        v = pp.validate_sheet(sheet_path, palette=PAL, cell=(16, 16), pivot=(8, 14), outline_color=(0, 0, 0))
        assert v["ok"], v["errors"]

        # 1) 팔레트 밖의 색 감지
        bad_pal_im = np.asarray(sheet).copy()
        bad_pal_im[8, 5] = (12, 34, 56, 255)
        bad_pal_path = d / "bad_pal.png"
        Image.fromarray(bad_pal_im, "RGBA").save(bad_pal_path)
        (d / "bad_pal.json").write_text(json.dumps(doc), encoding="utf-8")
        v_pal = pp.validate_sheet(bad_pal_path, palette=PAL)
        assert not v_pal["ok"] and any("팔레트 밖의 색" in e for e in v_pal["errors"])

        # 2) 반투명 픽셀(1비트 알파 위반) 감지
        bad_alpha_im = np.asarray(sheet).copy()
        bad_alpha_im[8, 5, 3] = 120
        bad_alpha_path = d / "bad_alpha.png"
        Image.fromarray(bad_alpha_im, "RGBA").save(bad_alpha_path)
        (d / "bad_alpha.json").write_text(json.dumps(doc), encoding="utf-8")
        v_alpha = pp.validate_sheet(bad_alpha_path, palette=PAL)
        assert not v_alpha["ok"] and any("반투명 픽셀" in e for e in v_alpha["errors"])

        # 3) 잘못된 칸 크기 감지
        v_cell = pp.validate_sheet(sheet_path, palette=PAL, cell=(32, 32))
        assert not v_cell["ok"] and any("칸 크기 불일치" in e for e in v_cell["errors"])

        # 4) 동작 사이에 피벗이 움직이면 실패
        run_path = d / "run.png"
        pp.pack(cells, run_path, 60, (9, 14), tags=[("run", 0, 1, True)])
        v_cross = pp.validate_character_sheets([sheet_path, run_path], palette=PAL)
        assert not v_cross["ok"] and any("피벗(pivot)이 움직였습니다" in e for e in v_cross["cross_errors"])

        # 5) meta.attach 에 점이 아닌 객체가 들어가면(v3 임포터 중단 원인) 실패
        bad_att_doc = json.loads(json.dumps(doc))
        bad_att_doc["meta"]["attach"]["revolver"] = {"sprite": "revolver"}
        bad_att_path = d / "bad_att.png"
        sheet.save(bad_att_path)
        (d / "bad_att.json").write_text(json.dumps(bad_att_doc), encoding="utf-8")
        v_att = pp.validate_sheet(bad_att_path, palette=PAL)
        assert not v_att["ok"] and any("meta.attach.revolver 계약 위반" in e for e in v_att["errors"])

        # 6) 캐릭터 폴더에 소품(cigarette_ember.png, revolver.png 등 다른 칸·피벗·단장 스프라이트)이 함께 있을 때:
        #    소품은 자체 규격으로 검수하고, 동작 간 일관성(frameSize·pivot)은 해당 캐릭터의 동작 시트끼리만 비교해야 함
        char_dir = d / "Pastor"
        char_dir.mkdir()
        pastor_cells = pp.align([pp.outline(_figure(False), (8, 8, 10)), pp.outline(_figure(True), (8, 8, 10))], (64, 64), (32, 56))
        pastor_att = pp.attach_meta((32, 56), attach={"hand": [36, 34], "mouth": [[36, 15], [36, 15]]},
                                    pieces={"revolver": {"sprite": "revolver", "at": "hand", "pivot": [2, 6]},
                                            "ember": {"sprite": "cigarette_ember", "at": "mouth", "pivot": [0, 2]}},
                                    n_frames=2)
        pp.pack(pastor_cells, char_dir / "pastor_idle_down.png", 480, (32, 56), tags=[("idle_down", 0, 1, True)], extra=pastor_att)
        pp.pack(pastor_cells, char_dir / "pastor_run_down.png", 60, (32, 56), tags=[("run_down", 0, 1, True)], extra=pastor_att)
        ember_im = Image.new("RGBA", (5, 4), (0, 0, 0, 0))
        ember_im.putpixel((2, 2), (232, 102, 24, 255))
        pp.pack([ember_im, ember_im], char_dir / "cigarette_ember.png", [220, 120], (0, 2), tags=[("cigarette_ember", 0, 1, True)])
        rev_im = Image.new("RGBA", (12, 9), (0, 0, 0, 0))
        rev_im.putpixel((4, 4), (8, 8, 10, 255))
        rev_im.save(char_dir / "revolver.png")

        v_folder = pp.validate_character_sheets(char_dir, profile="apostate", char_id="pastor")
        assert v_folder["ok"], v_folder
        assert len(v_folder["results"]) == 4 and not v_folder["cross_errors"]
        roles = {Path(r["path"]).name: r["role"] for r in v_folder["results"]}
        assert roles == {
            "cigarette_ember.png": "prop",
            "pastor_idle_down.png": "character",
            "pastor_run_down.png": "character",
            "revolver.png": "prop",
        }
        v_folder_auto = pp.validate_character_sheets(char_dir, profile="apostate")
        assert v_folder_auto["ok"] and not v_folder_auto["cross_errors"]

        # 캐릭터 동작 시트끼리 피벗이 다르면 소품이 섞여 있어도 정확히 실패해야 함
        pp.pack(pastor_cells, char_dir / "pastor_run_down.png", 60, (33, 56), tags=[("run_down", 0, 1, True)], extra=pastor_att)
        v_folder_bad = pp.validate_character_sheets(char_dir, profile="apostate", char_id="pastor")
        assert not v_folder_bad["ok"] and any("피벗(pivot)이 움직였습니다" in e for e in v_folder_bad["cross_errors"])

        # 7) meta.nineSlice 검증 및 nine_slice 확대 합성
        ns_im = Image.new("RGBA", (16, 16), (8, 8, 10, 255))
        pp.pack([ns_im], d / "ui_frame.png", 100, (8, 8), extra={"nineSlice": [4, 4, 4, 4]})
        assert pp.validate_sheet(d / "ui_frame.png", palette="apostate")["ok"]
        stretched = pp.nine_slice(ns_im, [4, 4, 4, 4], (48, 32))
        assert stretched.size == (48, 32)
        pp.pack([ns_im], d / "ui_frame_bad.png", 100, (8, 8), extra={"nineSlice": [10, 4, 10, 4]})
        v_ns_bad = pp.validate_sheet(d / "ui_frame_bad.png", palette="apostate")
        assert not v_ns_bad["ok"] and any("meta.nineSlice" in e for e in v_ns_bad["errors"])


def test_recipe_and_previews():
    assert prc.stride_ms(12.5, 6.5, 32) == 60
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        code = prc.recipe_template("apostate", "choir")
        ns = {"__name__": "__not_main__", "__file__": str(d / "recipe_choir.py")}
        exec(compile(code, str(d / "recipe_choir.py"), "exec"), ns)
        paths = ns["build_all"](d / "choir")
        assert len(paths) == 4 and (d / "choir" / "choir_preview.png").is_file() and (d / "choir" / "choir_preview_1x.png").is_file()

        # 목업 및 비교 시트
        mk = pp.compose_mockup(d / "choir", d / "mockup.png", profile="apostate", scale=3)
        assert mk.size == (640, 360) and (d / "mockup_x3.png").is_file()
        cmp_im = pp.compare_sheets([("v1", paths[0], 2), ("v2", paths[0], 3)], d / "compare.png")
        assert cmp_im.width > 48 and (d / "compare.png").is_file()


def test_provenance_and_licenses():
    res = pp.check_models_license(["wai", "SakuLike_ILXL.safetensors", "controlnet-openpose-sdxl-1.0.safetensors", "pixelfx"], commercial=True)
    assert res["ok"] and len(res["warnings"]) == 1 and len(res["credits"]) == 1
    for forbidden in ("noob", "NoobAI-XL-Vpred-v1.0.safetensors", "noob_openpose.safetensors"):
        try:
            pp.check_models_license([forbidden], commercial=True)
            raise AssertionError(f"비상업 모델이 차단되지 않았습니다: {forbidden}")
        except ValueError:
            pass
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        pp.pack([_figure(False)], d / "item.png", 100, (6, 10))
        pp.record_provenance(d / "item.png", method="sprite_row", command="vn.py px sprite ...",
                             models=["waiIllustriousSDXL_v170.safetensors", "SakuLike_ILXL.safetensors", "pixelfx"],
                             seed=2001, profile="apostate")
        docs = pp.write_provenance_markdown(d, d)
        assert Path(docs["provenance"]).is_file() and Path(docs["credits"]).is_file()
        assert "Patch Pixel" in Path(docs["credits"]).read_text(encoding="utf-8")


def test_pixelfx_runner():
    if not (pp.PIXELFX_DIR / "tools" / "render.mjs").is_file() or not (pp.NODE_BIN / "node").is_file():
        return
    import shutil
    try:
        with tempfile.TemporaryDirectory() as d:
            outs = pp.run_pixelfx(pp.PROFILE_DIR / "apostate_fx" / "bullet.js", d, profile="apostate", group="test_fx")
            assert len(outs) == 1 and outs[0]["valid"] and (Path(d) / "bullet.png").is_file()
    finally:
        shutil.rmtree(pp.PIXELFX_DIR / "src" / "fx" / "test_fx", ignore_errors=True)
        shutil.rmtree(pp.PIXELFX_DIR / "records" / "test_fx", ignore_errors=True)


def test_studio_game_pixel_api():
    import asyncio
    from studio.game_pixel import GamePixel
    gp = GamePixel(jobs=None)
    ov = asyncio.run(gp.overview("apostate"))
    assert ov["profile"]["id"] == "apostate" and "pastor" in ov["profile"]["characters"]
    assert "bullet" in ov["fx_sources"]


if __name__ == "__main__":
    test_pixelpost_core()
    test_profile_and_palette()
    test_export_contract_and_validators()
    test_recipe_and_previews()
    test_provenance_and_licenses()
    test_pixelfx_runner()
    test_studio_game_pixel_api()
    print("pixelpost ok")
