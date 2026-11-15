# 리소스 제작 도구(uv·Python·패키지 캐시·모델 캐시·HF 로그인·Blender 사용자 폴더)를 전부 T7 안(envs/)에 두기 위한 환경 변수.
# T7을 빼면 Mac에 남는 것이 없어야 한다. 모든 모션 스크립트와 Studio 하위 프로세스는 이 파일을 먼저 읽는다.
# 사용: source scripts/env.sh   (bash·zsh)
VN_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]:-${(%):-%x}}")/.." && pwd)"
_E="$VN_ROOT/envs"
export PATH="$_E/bin:$PATH"
export UV_PYTHON_INSTALL_DIR="$_E/python" UV_CACHE_DIR="$_E/cache/uv" UV_TOOL_DIR="$_E/tools" UV_TOOL_BIN_DIR="$_E/bin"
export XDG_CACHE_HOME="$_E/cache" XDG_CONFIG_HOME="$_E/config" XDG_DATA_HOME="$_E/data"
export HF_HOME="$_E/cache/huggingface" TORCH_HOME="$_E/cache/torch" MPLCONFIGDIR="$_E/cache/matplotlib"
export CLIP_CACHE="$_E/cache/clip"                   # MoMask의 OpenAI CLIP 가중치 (transformer.py가 읽음)
export BLENDER_USER_RESOURCES="$_E/cache/blender"    # Blender가 ~/Library/Application Support/Blender를 만들지 않게
unset _E
