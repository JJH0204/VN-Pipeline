"""
모션 가져오기: 남이 만든 FBX·BVH(Mixamo·Rokoko·라이브러리·MoMask) → 이 파이프라인의 표준 골격 BVH (Blender 헤드리스).
결과 BVH는 bvh_to_fbx.py가 Unity FBX로 바꾼다 (motion/cli.py import). docs/MOTION_CAPTURE_PLAN.md 3단계.

Usage:
  blender --background --python import_to_bvh.py -- input.(fbx|bvh) output.bvh

- 뼈 이름을 표준 이름(motion/bvh.py NAMES = Mixamo 이름에서 접두사를 뗀 것)으로 바꾼다: `mixamorig:` 같은 접두사를 떼고,
  아래 표에 있는 다른 이름을 고친다. 표준 몸통 뼈가 빠지면 실패한다(무엇이 없는지 출력).
- 단위는 미터, Y-up (bvh_to_fbx.py가 그렇게 읽는다). FBX의 cm 단위는 오브젝트 배율로 들어오고, 숫자가 사람 키로 보기에
  너무 크면(엉덩이 높이 10 넘음) cm로 보고 1/100 한다.
"""

import bpy
import math
from mathutils import Matrix
import os
import sys

# 다른 골격 이름 → 표준 이름. shortcut: 아는 것만 (MoMask, Unreal 마네킹). 새 골격은 실패 메시지의 이름을 보고 더한다.
RENAME = {"LeftToe": "LeftToeBase", "RightToe": "RightToeBase",
          "pelvis": "Hips", "spine_01": "Spine", "spine_02": "Spine1", "spine_03": "Spine2", "neck_01": "Neck", "head": "Head"}
for s, S in (("l", "Left"), ("r", "Right")):
    RENAME.update({f"clavicle_{s}": f"{S}Shoulder", f"upperarm_{s}": f"{S}Arm", f"lowerarm_{s}": f"{S}ForeArm",
                   f"hand_{s}": f"{S}Hand", f"thigh_{s}": f"{S}UpLeg", f"calf_{s}": f"{S}Leg", f"foot_{s}": f"{S}Foot",
                   f"ball_{s}": f"{S}ToeBase"})
REQUIRED = ["Hips", "Spine", "Neck", "Head", *(f"{S}{b}" for S in ("Left", "Right")
                                               for b in ("Arm", "ForeArm", "Hand", "UpLeg", "Leg", "Foot"))]


def fail(msg):
    print(f"[import] 실패: {msg}")
    sys.exit(1)


def convert(src, dst):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if src.lower().endswith(".bvh"):
        # bvh_to_fbx.py와 같이 변환 없이 읽는다: 뼈대 공간 = BVH 좌표(Y-up)
        bpy.ops.import_anim.bvh(filepath=src, global_scale=1.0, frame_start=1, use_fps_scale=False, update_scene_fps=True,
                                update_scene_duration=True, rotate_mode='NATIVE', axis_forward='Y', axis_up='Z')
    else:
        try:  # 끝 뼈(Head·Hand)가 잎이라 ignore_leaf_bones는 쓰지 않는다
            bpy.ops.import_scene.fbx(filepath=src, automatic_bone_orientation=False)
        except RuntimeError as e:
            fail(f"FBX를 읽지 못했습니다 (Blender: {str(e).strip().splitlines()[-1]})")
    arms = [o for o in bpy.context.scene.objects if o.type == 'ARMATURE']
    if not arms:
        fail("뼈대(armature)가 없습니다")
    arm = max(arms, key=lambda o: len(o.data.bones))
    action = arm.animation_data and arm.animation_data.action
    if not action:
        fail("애니메이션이 없습니다 (뼈대만 있는 파일)")

    for b in arm.data.bones:
        short = b.name.rsplit(":", 1)[-1]  # mixamorig:Hips, mixamorig1:Hips …
        b.name = RENAME.get(short, short)  # 뼈 이름을 바꾸면 Blender가 액션 경로도 같이 고친다
    names = {b.name for b in arm.data.bones}
    missing = [n for n in REQUIRED if n not in names]
    if missing:
        fail(f"표준 뼈가 없습니다: {', '.join(missing)}. 파일의 뼈 이름: {', '.join(sorted(names))[:1500]}")

    # BVH 내보내기는 뼈대 공간 그대로 쓴다 → 뼈대 공간이 Y-up이어야 한다. FBX 축 변환은 보통 오브젝트 회전으로 들어오지만,
    # Blender에서 축을 구워 내보낸 FBX는 뼈대 공간이 Z-up이다: -90°X를 뼈대에 적용해 Y-up(+Z 정면)으로 돌린다.
    up = arm.data.bones["Head"].head_local - arm.data.bones["Hips"].head_local
    scale = arm.matrix_world.to_scale().x
    if up.z > max(abs(up.x), abs(up.y)):
        # 기본 자세 뼈만 돌린다 (포즈 키는 뼈 기준이라 같이 돈다). transform_apply는 애니메이션 평가 때문에 안 먹을 때가 있다
        arm.data.transform(Matrix.Rotation(-math.pi / 2, 4, "X"))
        print("[import] Z-up 뼈대 → Y-up으로 돌림")
    elif abs(up.y) < max(abs(up.x), abs(up.z)) or up.y < 0:
        fail("머리가 위(Y나 Z)를 향하지 않는 뼈대입니다 (Unity용 Y-up FBX로 내보내 다시 올리세요)")
    if arm.data.bones["Hips"].head_local.y * scale > 10:  # 사람 엉덩이 높이 10 m 이상 = cm 숫자
        scale *= 0.01

    scene = bpy.context.scene
    start, end = map(round, action.frame_range)  # FBX 키 시각이 1.99999처럼 들어온다: int()면 한 프레임 밀림
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.export_anim.bvh(filepath=dst, frame_start=start, frame_end=end, global_scale=scale, rotate_mode='NATIVE',
                            root_transform_only=True)
    fps = scene.render.fps / scene.render.fps_base
    print(f"[import] {os.path.basename(src)} → {dst}: 뼈 {len(names)}개, {end - start + 1}프레임, {fps:g}fps, 배율 {scale:g}")


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if len(argv) < 2:
        fail("인자 부족: input.(fbx|bvh) output.bvh")
    if not os.path.isfile(argv[0]):
        fail(f"파일 없음: {argv[0]}")
    convert(os.path.abspath(argv[0]), os.path.abspath(argv[1]))
