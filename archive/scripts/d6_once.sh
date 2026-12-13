#!/usr/bin/env bash
set -eo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
export MODEL_API_URL=https://chat.ecnu.edu.cn/open/api/v1 MODEL_NAME=ecnu-plus MODEL_VIDEO_NAME=ecnu-max
export MODEL_API_PROFILE=openai MODEL_THINKING_FORMAT=ecnu MODEL_SOLVER_THINKING=disabled ASR_BACKEND=local
export MAX_PARALLEL=4 MODEL_MAX_CONCURRENCY=2 MODEL_RPM=0 KDD_DOC_CACHE_MODE=readwrite
export KDD_QUALITY_FEATURES="" KDD_REPAIR_LIMIT=0 KDD_SOLVER_REQUEST_LIMIT=80
if [[ $# == 0 || ( $# == 1 && $1 == --dry-run ) ]]; then
    exec python scripts/check_model.py --dry-run
fi
if [[ $# != 1 || $1 != --run-r1 ]]; then
    echo '原 D6 已结束。用法：bash scripts/d6_once.sh [--dry-run|--run-r1]' >&2
    exit 2
fi
reports=docs/optimization/preflight_reports
previous=model-check-20261213_002620_521667_7db399.json
if [[ ! -d "$reports/.d6-20261213-started" ]] || ! cmp -s "$reports/$previous" docs/model-check.json; then
    echo 'D6 标记或最近报告不匹配，停止执行。' >&2
    exit 1
fi
for report in "$reports"/model-check-*.json; do
    if [[ -f "$report" && "${report##*/}" != model-check-20261212_231027.json && "${report##*/}" != "$previous" ]]; then
        echo '已有新预检报告，停止以避免重复调用。' >&2
        exit 1
    fi
done
mkdir "$reports/.d6-r1-20261213-started" || {
    echo '无法登记单次执行，禁止重复预检。' >&2
    exit 1
}
exec python scripts/check_model.py
