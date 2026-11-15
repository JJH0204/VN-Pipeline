#!/bin/bash
# 모션 파이프라인 실행: scripts/motion.sh {run,export} ... (도움말: scripts/motion.sh -h, docs/MOTION_CAPTURE_PLAN.md)
# envs/sam3d 환경으로 돌리고, 도구·캐시는 env.sh가 T7 envs/로 돌린다. -s: 사용자 site-packages(~/.local)를 읽지 않는다.
source "$(cd "$(dirname "$0")" && pwd)/env.sh"
PYTHONPATH="$VN_ROOT" exec "$VN_ROOT/envs/sam3d/bin/python" -s -m motion.cli "$@" < /dev/null
