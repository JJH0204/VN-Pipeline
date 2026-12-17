"""이미지 한 장 → 3D 메시 GLB (TripoSR, 코드·가중치 MIT). scripts/mesh.sh로 실행한다(envs/triposr).
  scripts/mesh.sh IMAGE OUT.glb [--device mps|cpu] [--keep-bg]
OUT.glb 옆에 OUT_input.png(배경을 지우고 가운데 맞춘 입력)와 OUT.json(시간·꼭짓점 수·라이선스)을 쓴다.
"단계:" 줄은 VN Studio 진행 표시용. 꼭짓점 색만 있고 텍스처·뼈대는 없다(시안·참고용 형태)."""
import argparse, json, os, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "envs/src/TripoSR"))
LICENSE = {"level": "ok", "summary": "TripoSR 코드·가중치 MIT (Tripo AI·Stability AI), 배경 제거 rembg u2net. 학습 데이터 Objaverse 개별 라이선스는 미확인"}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("image")
    p.add_argument("out", help="저장할 .glb")
    p.add_argument("--device", choices=("mps", "cpu"), default="mps")
    p.add_argument("--keep-bg", action="store_true", help="배경 제거를 건너뛴다 (이미 투명·회색 배경인 그림)")
    a = p.parse_args(argv)
    print("단계: 모델 불러오기", flush=True)
    import numpy as np, rembg, torch, trimesh
    from PIL import Image
    from torchmcubes import marching_cubes
    from tsr.system import TSR
    from tsr.utils import remove_background, resize_foreground, to_gradio_3d_orientation
    dev = a.device if a.device == "cpu" or torch.backends.mps.is_available() else "cpu"
    T, t = {}, time.time()
    model = TSR.from_pretrained("stabilityai/TripoSR", config_name="config.yaml", weight_name="model.ckpt")
    model.renderer.set_chunk_size(8192)
    model.to(dev)
    T["load"] = time.time() - t
    print("단계: 배경 지우기", flush=True)
    t = time.time()
    img = Image.open(a.image)
    if a.keep_bg:
        img = img.convert("RGB")
    else:
        rgba = np.array(resize_foreground(remove_background(img, rembg.new_session()), 0.85)).astype(np.float32) / 255
        img = Image.fromarray(((rgba[..., :3] * rgba[..., 3:] + (1 - rgba[..., 3:]) * 0.5) * 255).astype(np.uint8))
    T["preprocess"] = time.time() - t
    print("단계: 형태 만들기", flush=True)
    t = time.time()
    with torch.no_grad():
        codes = model([img], device=dev)
    T["model"] = time.time() - t
    print("단계: 메시 뽑기", flush=True)
    t = time.time()
    model.set_marching_cubes_resolution(256)
    # torchmcubes는 CPU 텐서만 받는다(MPS면 RuntimeError, TripoSR의 대체 경로는 AttributeError만 잡음)
    model.isosurface_helper.mc_func = lambda lvl, th: tuple(x.to(lvl.device) for x in marching_cubes(lvl.cpu(), th))
    mesh = to_gradio_3d_orientation(model.extract_mesh(codes, True, resolution=256)[0])  # Z-up → Y-up (정면 -Z)
    mesh.apply_transform(trimesh.transformations.rotation_matrix(np.pi, [0, 1, 0]))  # glTF·Unity 관례: 정면 +Z
    T["mesh"] = time.time() - t
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(out)
    img.save(out.with_name(out.stem + "_input.png"))
    meta = {"tool": "triposr", "source": os.path.basename(a.image), "device": dev, "seconds": {k: round(v, 1) for k, v in T.items()},
            "vertices": len(mesh.vertices), "faces": len(mesh.faces), "license": LICENSE, "created": time.strftime("%Y-%m-%d")}
    out.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    print(f"{out}: 꼭짓점 {meta['vertices']}개, 면 {meta['faces']}개, {sum(T.values()):.0f}초 ({dev})", flush=True)


if __name__ == "__main__":
    main()
