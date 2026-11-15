#!/bin/bash
# T7의 Blender를 HOME까지 T7(envs/home)로 돌려 실행한다. 사용법은 Blender와 같다: scripts/blender.sh --background --python x.py -- ...
# macOS Blender는 BLENDER_USER_RESOURCES와 상관없이 ~/.thumbnails를 만들어서, HOME을 바꿔야 Mac에 흔적이 남지 않는다.
source "$(cd "$(dirname "$0")" && pwd)/env.sh"
mkdir -p "$VN_ROOT/envs/home"
HOME="$VN_ROOT/envs/home" exec "${VN_BLENDER:-$(dirname "$VN_ROOT")/Applications/Blender.app/Contents/MacOS/Blender}" "$@"
