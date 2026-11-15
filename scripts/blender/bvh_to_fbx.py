"""
Motion pipeline: BVH → Unity Humanoid FBX converter (Blender headless). Used by motion/cli.py (scripts/motion.sh).

Usage:
  blender --background --python bvh_to_fbx.py -- input.bvh output.fbx

Unity FBX settings applied:
  - Axis: Y-up (Unity)
  - Scale: 1.0 (Blender cm → Unity m handled at Unity import via FBX unit)
  - Apply unit scale: True
"""

import bpy
import sys
import os

def convert(bvh_path: str, fbx_path: str):
    # 씬 초기화
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # BVH 임포트
    bpy.ops.import_anim.bvh(
        filepath=bvh_path,
        global_scale=1.0,
        frame_start=1,
        use_fps_scale=False,
        update_scene_fps=True,
        update_scene_duration=True,
        use_cyclic=False,
        rotate_mode='NATIVE',
        axis_forward='-Z',
        axis_up='Y',
    )

    # 임포터는 장면 길이를 늘리기만 하고 줄이지 않는다(기본 250프레임) → 짧은 클립도 250프레임으로 구워지므로 액션 길이에 맞춘다
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = map(int, bpy.context.object.animation_data.action.frame_range)

    # 메시 없는 뼈대는 FBX에 BindPose가 없어서 Unity·Blender가 노드 기본값을 기본 자세로 읽는다. 그 기본값은 내보내는 순간의
    # 자세라서, 애니메이션 앞(frame_start-1)에 BVH 기본 자세(T자세) 키를 넣고 그 프레임에서 내보낸다. 굽는 범위는 그대로다.
    rest = scene.frame_start - 1
    for pb in bpy.context.object.pose.bones:
        pb.location, pb.rotation_quaternion, pb.rotation_euler = (0, 0, 0), (1, 0, 0, 0), (0, 0, 0)
        for path in ("location", "rotation_euler" if pb.rotation_mode != 'QUATERNION' else "rotation_quaternion"):
            pb.keyframe_insert(path, frame=rest)
    scene.frame_set(rest)
    # FBX 테이크 이름 = 장면 이름 → Unity 클립 이름. 기본값 "Scene"이면 모든 클립 이름이 같아진다.
    scene.name = os.path.splitext(os.path.basename(fbx_path))[0]

    print(f"[bvh2fbx] BVH 임포트 완료: {bvh_path}")
    print(f"[bvh2fbx] 오브젝트: {[o.name for o in bpy.context.scene.objects]}")

    # 모든 오브젝트 선택
    bpy.ops.object.select_all(action='SELECT')

    # FBX 익스포트 (Unity Humanoid 호환)
    bpy.ops.export_scene.fbx(
        filepath=fbx_path,
        use_selection=False,
        object_types={'ARMATURE'},
        use_mesh_modifiers=True,
        add_leaf_bones=False,          # Unity는 leaf bone 불필요
        primary_bone_axis='Y',
        secondary_bone_axis='X',
        use_armature_deform_only=False,
        bake_anim=True,
        bake_anim_use_all_bones=True,
        bake_anim_use_nla_strips=False,
        bake_anim_use_all_actions=False,
        bake_anim_force_startend_keying=True,
        bake_anim_step=1.0,
        bake_anim_simplify_factor=0.0,  # 단순화 없음 (품질 보존)
        path_mode='COPY',
        axis_forward='-Z',
        axis_up='Y',
        global_scale=1.0,
        apply_unit_scale=True,
        apply_scale_options='FBX_SCALE_NONE',
    )

    print(f"[bvh2fbx] FBX 익스포트 완료: {fbx_path}")


if __name__ == "__main__":
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        print("Usage: blender --background --python bvh_to_fbx.py -- input.bvh output.fbx")
        sys.exit(1)

    if len(argv) < 2:
        print("인자 부족: input.bvh output.fbx 필요")
        sys.exit(1)

    bvh_in = os.path.abspath(argv[0])
    fbx_out = os.path.abspath(argv[1])

    if not os.path.exists(bvh_in):
        print(f"BVH 파일 없음: {bvh_in}")
        sys.exit(1)

    os.makedirs(os.path.dirname(fbx_out), exist_ok=True)
    convert(bvh_in, fbx_out)
