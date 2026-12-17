#!/bin/bash
# 이미지 한 장 → 3D 메시(GLB): TripoSR (MIT, envs/src/TripoSR, 환경 envs/triposr). 사용: scripts/mesh.sh 이미지 out.glb [--device cpu]
# 설치: README 「이미지 → 3D (TripoSR)」. 가중치·배경 제거 모델·캐시는 전부 T7 envs/ 아래.
source "$(cd "$(dirname "$0")" && pwd)/env.sh"
U2NET_HOME="$VN_ROOT/envs/cache/u2net" exec "$VN_ROOT/envs/triposr/bin/python" -s "$VN_ROOT/scripts/image_to_mesh.py" "$@" < /dev/null
