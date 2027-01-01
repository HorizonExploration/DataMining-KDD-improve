#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

DRY_RUN=0
REFINE=0
WITH_FINALIZE=0
FAST=0
LIVE=0
LIVE_SCORE=0
PRESET=''
TASK_SET_FLAG=''
CUSTOM_NAME=''
RESUME_FROM=''
POSITIONALS=()

print_usage() {
    cat <<'EOF'
用法：
  bash scripts/run_tasks.sh [选项] [task_题号[,task_题号...] | --all | --focus14 | --smoke6]

常用简化命令：
  bash scripts/run_tasks.sh --lite --focus14 --live-score       # 一键启动 lite 14 题定向验证 + 实时进度/得分看板
  bash scripts/run_tasks.sh --lite --all --live-score           # 一键启动 lite 60 题全量 + 实时进度/得分看板
  bash scripts/run_tasks.sh --lite --all --refine --live-score  # Lite 60 题全量 + 退出后确定性精修对照
  bash scripts/run_tasks.sh --lite --all --name round5 --dry-run # 预览 lite 实验目录与参数（不消耗额度）

选项：
  --lite             按 alpha 单轮预设启用运行保护与隔离缓存，与 --b0 互斥
  两种模式独立读取 KDD_SOLVER_PROMPT=champion|p13|p14|p17 和 KDD_JOIN_DIAGNOSTICS=0|1
  文档预处理独立配置 KDD_COLUMN_FIDELITY、KDD_SOURCE_RECOVERY 和 KDD_DOC_PROFILE，均可选 off|audit|apply
  KDD_DOC_BUDGET=solver 保护求解请求，KDD_LOCAL_PERCENT=apply 本地百分数转换，均可设为 off
  KDD_DOC_WINDOW 和 KDD_DOC_DEMAND 取 off 或 apply，默认 off
  KDD_COLUMN_FIDELITY、KDD_SOURCE_RECOVERY 默认 off。KDD_DOC_PROFILE 默认 apply，只提供核查提示，不改写业务值
  --b0               关闭 Lite 保护，原始提示另设 KDD_SOLVER_PROMPT=champion
  --all              运行固定公开 60 题
  --focus14          运行第四轮 P9 定向 14 题
  --smoke6           运行 6 题冒烟集
  --name TAG         自定义实验名（如 round4 -> runs/round4_1214_0325_<pid>）
  --live             终端实时滚动显示进度条看板（完整日志同时保存至 console.log）
  --live-score       在看板上实时只读观测总分、官方通过与满分/部分分/零分分布（自动启用 --live）
  --refine           全量退出后输出 raw 与 single 对照（仅限 --all）
  --with-finalize    在 single 后另生成 finalized（须同时指定 --all --refine，与提示独立）
  --dry-run          仅预览生效配置与目标目录名，不调用模型
  --fast             提高同配置并发上限
  --resume RUN_DIR   从已有实验目录续跑未完成或校验失败的任务
EOF
}

while [[ "$#" -gt 0 ]]; do
    case "$1" in
        -h|--help) print_usage; exit 0 ;;
        --lite|--b0)
            [[ -z "$PRESET" || "$PRESET" == "${1#--}" ]] || { echo '--lite 与 --b0 互斥' >&2; exit 2; }
            PRESET="${1#--}"; shift ;;
        --b5) echo 'B5 已移除，请明确选择 --lite 或 --b0' >&2; exit 2 ;;
        --all) TASK_SET_FLAG='all'; POSITIONALS+=('--all'); shift ;;
        --focus14) TASK_SET_FLAG='focus14'; POSITIONALS+=('task_267,task_269,task_409,task_168,task_328,task_182,task_196,task_200,task_336,task_129,task_18,task_102,task_378,task_128'); shift ;;
        --smoke6) TASK_SET_FLAG='smoke6'; POSITIONALS+=('task_18,task_123,task_196,task_380,task_35,task_402'); shift ;;
        --name)
            [[ "$#" -ge 2 ]] || { echo '--name 需要实验名称标签' >&2; exit 2; }
            CUSTOM_NAME="$2"; shift 2 ;;
        --live) LIVE=1; shift ;;
        --live-score) LIVE=1; LIVE_SCORE=1; shift ;;
        --refine) REFINE=1; shift ;;
        --with-finalize) WITH_FINALIZE=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        --fast) FAST=1; shift ;;
        --resume)
            [[ "$#" -ge 2 ]] || { echo '--resume 需要实验目录' >&2; exit 2; }
            RESUME_FROM="$2"; shift 2 ;;
        *) POSITIONALS+=("$1"); shift ;;
    esac
done
set -- "${POSITIONALS[@]}"

if [[ -n "$CUSTOM_NAME" && ! "$CUSTOM_NAME" =~ ^[A-Za-z0-9_-]{1,40}$ ]]; then
    echo '--name 仅允许 1~40 位字母、数字、下划线或短横线' >&2
    exit 2
fi
if [[ "$WITH_FINALIZE" == 1 && "$REFINE" != 1 ]]; then
    echo '--with-finalize 需要 --all --refine' >&2
    exit 2
fi
if [[ "$REFINE" == 1 ]]; then
    if [[ "$#" != 1 || "${1:-}" != '--all' ]]; then
        echo '--refine 仅用于 --all 全量评测' >&2
        exit 2
    fi
    export PYTHONUNBUFFERED=1
fi

USER_HAS_CACHE_DIR=0
if [[ -n "${KDD_DOC_CACHE_DIR:-}" ]]; then
    USER_HAS_CACHE_DIR=1
fi

if [[ "$PRESET" == 'lite' ]]; then
    export KDD_QUALITY_FEATURES=lite
    export KDD_REPAIR_LIMIT=0
    export KDD_SOLVER_REQUEST_LIMIT="${KDD_SOLVER_REQUEST_LIMIT:-80}"
    export MODEL_HTTP_TRANSPORT_RETRIES="${MODEL_HTTP_TRANSPORT_RETRIES:-5}"
    export MODEL_HTTP_429_RETRIES="${MODEL_HTTP_429_RETRIES:-5}"
    export KDD_DOC_CACHE_MODE="${KDD_DOC_CACHE_MODE:-readwrite}"
    export MAX_PARALLEL="${MAX_PARALLEL:-4}"
    export MODEL_MAX_CONCURRENCY="${MODEL_MAX_CONCURRENCY:-2}"
    export MODEL_RPM="${MODEL_RPM:-0}"
    export MODEL_API_PROFILE="${MODEL_API_PROFILE:-openai}"
    export MODEL_THINKING_FORMAT="${MODEL_THINKING_FORMAT:-ecnu}"
    export MODEL_SOLVER_THINKING="${MODEL_SOLVER_THINKING:-disabled}"
    export ASR_BACKEND="${ASR_BACKEND:-local}"
    export PYTHONUNBUFFERED=1
elif [[ "$PRESET" == 'b0' ]]; then
    export KDD_QUALITY_FEATURES=""
    export KDD_REPAIR_LIMIT="0"
fi

# 统一三层配置解析：命令行显式环境变量 > KDD_ENV_FILE/.env > 兜底默认值。
export KDD_ENV_FILE="${KDD_ENV_FILE:-$KDD_ROOT/.env}"
unset KDD_CONFIG_READY
while IFS= read -r -d '' item; do
    export "$item"
done < <(python - <<'PY'
import os, sys
from pathlib import Path
root = Path(os.environ['KDD_ROOT'])
sys.path.insert(0, str(root / 'champion/src/data_agent_baseline'))
from tools_v2.runtime_config import MANAGED_CONFIG_KEYS, resolve_runtime_env
try:
    resolved = resolve_runtime_env(root, os.environ)
except ValueError as err:
    raise SystemExit(str(err))
for k in MANAGED_CONFIG_KEYS:
    print(f'{k}={resolved[k]}', end='\0')
print('KDD_CONFIG_READY=1', end='\0')
PY
)
[[ "${KDD_CONFIG_READY:-}" == 1 ]] || exit 2
unset KDD_CONFIG_READY

if [[ -z "$PRESET" && "$KDD_QUALITY_FEATURES" == lite ]]; then
    PRESET=lite
fi

# Choose the post-processing case before scoring, independently of the solver.
REFINE_CASE=''
REPLAY_ARGS=(--compare-only)
if [[ "$REFINE" == 1 ]]; then
    REFINE_CASE=single
    if [[ "$WITH_FINALIZE" == 1 ]]; then
        REFINE_CASE=finalized
        REPLAY_ARGS+=(--with-finalize)
    fi
fi

if [[ "$FAST" == 1 ]]; then
    export KDD_DOC_CACHE_MODE=readwrite
    export MODEL_MAX_CONCURRENCY="$(python - <<'PY'
import os
from urllib.parse import urlsplit
host = urlsplit(os.environ['MODEL_API_URL']).hostname
roles = os.environ['KDD_MODEL_ROUTING'] == 'roles'
name = os.environ['MODEL_EXECUTION_NAME' if roles else 'MODEL_NAME']
vision = os.environ['MODEL_REASONING_NAME' if roles else 'MODEL_VIDEO_NAME']
limit = os.environ['MODEL_MAX_CONCURRENCY']
if host == 'chat.ecnu.edu.cn' and vision == 'ecnu-max':
    limit = str(min(int(limit), 3))
elif host == 'chat.ecnu.edu.cn' and name in {'ecnu-plus', 'ecnu-max'}:
    limit = '4' if name == 'ecnu-plus' else '3'
elif host == 'api.deepseek.com' and os.environ['MODEL_API_PROFILE'] == 'deepseek':
    limit = '6'
print(limit)
PY
)"
fi

if [[ -z "${MODEL_API_KEY:-}" && "$DRY_RUN" == 0 ]]; then
    echo '未配置 MODEL_API_KEY；请在本机 .env 或终端设置令牌。' >&2
    exit 1
fi
if [[ ! -f "$KDD_ROOT/data/input60.complete.json" ]]; then
    echo '固定 60 题输入尚未准备完成，请先运行 prepare_assets.py data。' >&2
    exit 1
fi

CHECK_TASK_ARGS=()
if [[ "${1:-}" == '--all' && "$#" == 1 ]]; then
    RUN_PREFIX=baseline
    if [[ "$PRESET" == 'lite' ]]; then
        DEFAULT_TIMEOUT=24h
    else
        DEFAULT_TIMEOUT=8h
    fi
    # Full-run identity must match resume and must not depend on post-processing.
    export KDD_RUN_TIMEOUT="${KDD_RUN_TIMEOUT:-$DEFAULT_TIMEOUT}"
elif [[ "$#" == 1 && "$1" =~ ^task_[0-9]+(,task_[0-9]+)*$ ]]; then
    IFS=',' read -r -a CHECK_TASK_ARGS <<< "$1"
    declare -A task_seen=()
    for task in "${CHECK_TASK_ARGS[@]}"; do
        [[ -d "$INPUT_DIR/$task" ]] || { echo "公开输入中不存在 $task" >&2; exit 2; }
        [[ -z "${task_seen[$task]:-}" ]] || { echo "重复题号 $task" >&2; exit 2; }
        task_seen[$task]=1
    done
    RUN_PREFIX="smoke_$1"
    DEFAULT_TIMEOUT=30m
    if [[ "${#CHECK_TASK_ARGS[@]}" -gt 1 ]]; then
        RUN_PREFIX=subset
        if [[ "$TASK_SET_FLAG" == 'focus14' ]]; then
            DEFAULT_TIMEOUT=6h
        elif [[ "$TASK_SET_FLAG" == 'smoke6' ]]; then
            DEFAULT_TIMEOUT=90m
        else
            DEFAULT_TIMEOUT=2h
        fi
    fi
else
    print_usage >&2
    exit 2
fi

RUN_STAMP="$(TZ=Asia/Shanghai date +%m%d_%H%M)"
if [[ -n "$CUSTOM_NAME" ]]; then
    RUN_ID="${CUSTOM_NAME}_${RUN_STAMP}_$$"
elif [[ -n "$PRESET" ]]; then
    if [[ "$RUN_PREFIX" == 'baseline' ]]; then
        RUN_ID="baseline_${PRESET}_${RUN_STAMP}_$$"
    elif [[ "$TASK_SET_FLAG" == 'focus14' || "$TASK_SET_FLAG" == 'smoke6' ]]; then
        RUN_ID="subset_${PRESET}_${TASK_SET_FLAG}_${RUN_STAMP}_$$"
    else
        RUN_ID="${RUN_PREFIX}_${PRESET}_${RUN_STAMP}_$$"
    fi
else
    RUN_ID="${RUN_PREFIX}_${RUN_STAMP}_$$"
fi
export RUN_ID

if [[ "$PRESET" == 'lite' && "$USER_HAS_CACHE_DIR" == 0 ]]; then
    export KDD_DOC_CACHE_DIR="$KDD_ROOT/cache/$RUN_ID"
fi
export KDD_DOC_CACHE_DIR="$(python - <<'PY'
import os
from pathlib import Path
p = Path(os.environ['KDD_DOC_CACHE_DIR']).expanduser()
root = Path(os.environ['KDD_ROOT'])
print((p if p.is_absolute() else root / p).resolve())
PY
)"

if [[ "$DRY_RUN" == 1 ]]; then
    KDD_FAST_PREVIEW="$FAST" \
    KDD_REFINE_PREVIEW="$REFINE" \
    KDD_REFINE_CASE="$REFINE_CASE" \
    KDD_RESUME_PREVIEW="$RESUME_FROM" \
    KDD_PRESET_PREVIEW="$PRESET" \
    KDD_TASK_SET_PREVIEW="${TASK_SET_FLAG:-custom}" \
    KDD_LIVE_PREVIEW="$LIVE" \
    KDD_LIVE_SCORE_PREVIEW="$LIVE_SCORE" \
    python - "${CHECK_TASK_ARGS[@]}" <<'PY'
import json, os, sys
from pathlib import Path
root = Path(os.environ['KDD_ROOT'])
sys.path.insert(0, str(root / 'champion/src/data_agent_baseline'))
from tools_v2.runtime_config import build_config_preview
tasks = sys.argv[1:] or json.loads((root / 'data/public_reference_tasks.json').read_text())['task_ids']
preview = build_config_preview(os.environ, root=root)
out = {
    'dry_run': True,
    'run_id_preview': os.environ['RUN_ID'],
    'preset': os.environ['KDD_PRESET_PREVIEW'] or None,
    'task_set': os.environ['KDD_TASK_SET_PREVIEW'],
    'task_count': len(tasks),
    'tasks': tasks,
    **preview,
    'fast': os.environ['KDD_FAST_PREVIEW'] == '1',
    'refine': os.environ['KDD_REFINE_PREVIEW'] == '1',
    'refine_case': os.environ['KDD_REFINE_CASE'] or None,
    'with_finalize': os.environ['KDD_REFINE_CASE'] == 'finalized',
    'live': os.environ['KDD_LIVE_PREVIEW'] == '1',
    'live_score': os.environ['KDD_LIVE_SCORE_PREVIEW'] == '1',
    'resume_from': os.environ['KDD_RESUME_PREVIEW'] or None,
}
print(json.dumps(out, ensure_ascii=False, indent=2))
PY
    exit 0
fi

if [[ -n "$RESUME_FROM" ]]; then
    [[ "$RESUME_FROM" == /* ]] || RESUME_FROM="$KDD_ROOT/$RESUME_FROM"
    [[ -f "$RESUME_FROM/run_manifest.json" ]] || {
        echo '来源没有本版 run_manifest.json，无法严格续跑；不会调用模型。' >&2
        exit 2
    }
fi

export RUN_DIR="$KDD_ROOT/runs/$RUN_ID"
export OUTPUT_DIR="$RUN_DIR/predictions"
export TEMP_DIR="$RUN_DIR/temp"
mkdir -p "$OUTPUT_DIR" "$TEMP_DIR"
cd "$KDD_ROOT/champion"
{
    date -Is
    git rev-parse HEAD 2>/dev/null || printf 'source-archive\n'
    python --version
    uv --version
    sha256sum uv.lock
    printf 'MODEL_NAME=%s\nMODEL_API_URL=%s\nINPUT_DIR=%s\n' "$MODEL_NAME" "$MODEL_API_URL" "$INPUT_DIR"
    printf 'KDD_MODEL_ROUTING=%s\nMODEL_VIDEO_NAME=%s\n' "$KDD_MODEL_ROUTING" "$MODEL_VIDEO_NAME"
    if [[ "$KDD_MODEL_ROUTING" == roles ]]; then
        printf 'MODEL_REASONING_NAME=%s\nMODEL_EXECUTION_NAME=%s\n' "$MODEL_REASONING_NAME" "$MODEL_EXECUTION_NAME"
    fi
    printf 'MAX_PARALLEL=%s\nMODEL_MAX_CONCURRENCY=%s\nMODEL_RPM=%s\nMODEL_THINKING_FORMAT=%s\nASR_BACKEND=%s\n' \
        "$MAX_PARALLEL" "$MODEL_MAX_CONCURRENCY" "$MODEL_RPM" "$MODEL_THINKING_FORMAT" "$ASR_BACKEND"
    printf 'MODEL_API_PROFILE=%s\nMODEL_SOLVER_THINKING=%s\nMODEL_VERSION_LABEL=%s\n' \
        "$MODEL_API_PROFILE" "$MODEL_SOLVER_THINKING" "${MODEL_VERSION_LABEL:-unspecified}"
    printf 'MODEL_HTTP_TIMEOUT=%s\nMODEL_HTTP_CONNECT_TIMEOUT=%s\nMODEL_HTTP_429_RETRIES=%s\n' \
        "${MODEL_HTTP_TIMEOUT:-300}" "${MODEL_HTTP_CONNECT_TIMEOUT:-5}" "${MODEL_HTTP_429_RETRIES:-5}"
    printf 'MODEL_HTTP_TRANSPORT_RETRIES=%s\n' "$MODEL_HTTP_TRANSPORT_RETRIES"
    printf 'KDD_DOC_CACHE_MODE=%s\nKDD_DOC_CACHE_DIR=%s\nFAST=%s\nRESUME_FROM=%s\n' \
        "$KDD_DOC_CACHE_MODE" "$KDD_DOC_CACHE_DIR" "$FAST" "$RESUME_FROM"
    printf 'REFINE=%s\nREFINE_CASE=%s\nPRESET=%s\n' "$REFINE" "$REFINE_CASE" "$PRESET"
    printf 'KDD_SOLVER_PROMPT=%s\nKDD_JOIN_DIAGNOSTICS=%s\n' "$KDD_SOLVER_PROMPT" "$KDD_JOIN_DIAGNOSTICS"
    printf 'KDD_DOC_BUDGET=%s\nKDD_LOCAL_PERCENT=%s\nKDD_DOC_WINDOW=%s\nKDD_DOC_DEMAND=%s\n' "$KDD_DOC_BUDGET" "$KDD_LOCAL_PERCENT" "$KDD_DOC_WINDOW" "$KDD_DOC_DEMAND"
    printf 'KDD_COLUMN_FIDELITY=%s\nKDD_SOURCE_RECOVERY=%s\nKDD_DOC_PROFILE=%s\n' "$KDD_COLUMN_FIDELITY" "$KDD_SOURCE_RECOVERY" "$KDD_DOC_PROFILE"
    printf 'KDD_QUALITY_FEATURES=%s\nKDD_REPAIR_LIMIT=%s\n' \
        "${KDD_QUALITY_FEATURES:-}" "${KDD_REPAIR_LIMIT:-0}"
    printf 'KDD_SOLVER_REQUEST_LIMIT=%s\nKDD_MAX_STAGE_REQUESTS=%s\nKDD_TASK_WALL_SECONDS=%s\n' \
        "${KDD_SOLVER_REQUEST_LIMIT:-80}" "${KDD_MAX_STAGE_REQUESTS:-0}" "${KDD_TASK_WALL_SECONDS:-}"
    printf 'RUN_TIMEOUT=%s\n' "${KDD_RUN_TIMEOUT:-$DEFAULT_TIMEOUT}"
} > "$RUN_DIR/versions.txt"
tar --exclude='__pycache__' -czf "$RUN_DIR/source.tar.gz" -C "$KDD_ROOT" \
    champion/src champion/pyproject.toml champion/uv.lock champion/uv.toml scripts
RESUME_ARGS=()
if [[ -n "$RESUME_FROM" ]]; then
    RESUME_ARGS=(--resume "$RESUME_FROM")
fi
PENDING_TASKS="$(python "$KDD_ROOT/scripts/prepare_run.py" "${RESUME_ARGS[@]}" "${CHECK_TASK_ARGS[@]}")"
export KDD_RUN_IDENTITY="$(python -c 'import json,os; from pathlib import Path; print(json.loads((Path(os.environ["RUN_DIR"])/"run_manifest.json").read_text())["identity_sha256"])')"
echo "实验目录：$RUN_DIR"
set +e
if [[ -n "$PENDING_TASKS" ]]; then
    if [[ "$LIVE" == 1 ]]; then
        timeout "${KDD_RUN_TIMEOUT:-$DEFAULT_TIMEOUT}" python src/data_agent_baseline/zz_agent_v2.py \
            --only-tasks "$PENDING_TASKS" --max-parallel "$MAX_PARALLEL" > "$RUN_DIR/console.log" 2>&1 &
        AGENT_PID=$!
        LIVE_ARGS=("$RUN_DIR" --watch)
        if [[ "$LIVE_SCORE" == 1 ]]; then
            LIVE_ARGS+=(--live-score)
        fi
        python "$KDD_ROOT/scripts/live_progress.py" "${LIVE_ARGS[@]}" || true &
        WATCH_PID=$!
        trap 'kill "$WATCH_PID" "$AGENT_PID" 2>/dev/null || true' INT TERM
        wait "$AGENT_PID"
        STATUS=$?
        kill "$WATCH_PID" 2>/dev/null || true
        wait "$WATCH_PID" 2>/dev/null || true
        trap - INT TERM
    else
        timeout "${KDD_RUN_TIMEOUT:-$DEFAULT_TIMEOUT}" python src/data_agent_baseline/zz_agent_v2.py \
            --only-tasks "$PENDING_TASKS" --max-parallel "$MAX_PARALLEL" 2>&1 | tee "$RUN_DIR/console.log"
        STATUS=${PIPESTATUS[0]}
    fi
else
    echo '所选任务均有匹配且校验通过的成功预测，无需再次调用模型。' | tee "$RUN_DIR/console.log"
    STATUS=0
fi
python "$KDD_ROOT/scripts/check_run_outputs.py" "${CHECK_TASK_ARGS[@]}"
OUTPUT_STATUS=$?
if [[ "$STATUS" == 0 && "$OUTPUT_STATUS" != 0 ]]; then
    STATUS=$OUTPUT_STATUS
fi
set -e
printf '%s\n' "$STATUS" > "$RUN_DIR/exit-code.txt"
if [[ "$LIVE" == 1 ]]; then
    FINAL_LIVE_ARGS=("$RUN_DIR")
    if [[ "$LIVE_SCORE" == 1 ]]; then
        FINAL_LIVE_ARGS+=(--live-score)
    fi
    python "$KDD_ROOT/scripts/live_progress.py" "${FINAL_LIVE_ARGS[@]}" || true
fi
if [[ "$REFINE" == 1 ]]; then
    if [[ "$STATUS" != 0 ]]; then
        echo "推理或完整性检查未通过。下方按 60 题计分，缺失或无凭据的预测计零。" >&2
        echo "续跑时使用 --resume $RUN_DIR --refine --all ${REPLAY_ARGS[*]:1}" >&2
    fi
    COMPARE_STATUS=0
    python "$KDD_ROOT/scripts/benchmark_replay.py" "${REPLAY_ARGS[@]}" "$RUN_DIR/comparison" "$RUN_DIR" || COMPARE_STATUS=$?
    if [[ "$STATUS" == 0 ]]; then
        STATUS=$COMPARE_STATUS
    fi
    if [[ ! -f "$RUN_DIR/comparison/summary.json" || ! -f "$RUN_DIR/comparison/$REFINE_CASE/evaluation.json" ]]; then
        echo "精修产物不完整，未确认 $REFINE_CASE 结果" >&2
        if [[ "$STATUS" == 0 ]]; then STATUS=1; fi
        exit "$STATUS"
    fi
    echo "评分汇总 $RUN_DIR/comparison/summary.json"
    echo "逐题对照 $RUN_DIR/comparison/scores.csv"
    echo "优化预测 $RUN_DIR/comparison/$REFINE_CASE/predictions"
fi
exit "$STATUS"
