# 使用方式：source /home/yosoro126/DM-KDD/KDD/scripts/env.sh
export KDD_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PATH="$KDD_ROOT/champion/.venv/bin:$KDD_ROOT/tools/bin:$HOME/.local/bin:$PATH"
export HF_HOME="$KDD_ROOT/downloads/huggingface"
export HF_HUB_DISABLE_XET=1
export HF_HUB_DOWNLOAD_TIMEOUT=120
export INPUT_DIR="$KDD_ROOT/data/input60"
# 禁用参考代码的多地址默认值，使用明确的单一模型接口。
export MODEL_API_URLS=''
export DEFAULT_MODEL_API_URLS=''
