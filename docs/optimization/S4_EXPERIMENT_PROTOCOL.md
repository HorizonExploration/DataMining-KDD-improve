# S4 首轮组合对照与实验准入

## 2026-12-14 当前唯一有效实验方案（P10.1）

预检与运行监控共享 D-019 的精确模型名。预检同通道两步必须一致。运行时记录各实返名称的分布，同模型连续 5 次 5xx 即停止。B5 每题须有与预测和成功凭据绑定的验证报告。五组回放的 `source_predictions_sha256` 必须等于原始 `evaluation.json` 的 `predictions_sha256`，`raw` 的两套逐题得分必须与原始评分完全一致。按 P9 内嵌核验命令执行。

当前正式实验路线统一以本节与 [P9](prompts/P9-B5一次跑完.md) 为唯一权威入口（后续“2026-12-13 D7 故障后的重启方案”及第 5 节中的旧 B0/B5 6/16/60 配对预算命令均属**历史方案归档，2026-12-13 起已由本节替代**）：

1. **完整离线验收**：`KDD_ENV_FILE=.env.example bash scripts/test_offline.sh`（14 个测试脚本）、`python scripts/check_environment.py`、`git diff --check` 及 `check_model.py`/`run_tasks.sh` `--dry-run` 预览。
2. **新密钥双模型能力预检**：使用本机 `.env` 新密钥执行一次 `python scripts/check_model.py`（最多 4 次请求，`capability_status=PASS` 且 `admission_status=PASS`）。
3. **B5 定向 14 题验证**：独立空缓存执行 `bash scripts/run_tasks.sh "$FOCUS"`，退出后用 `evaluate_run.py --tasks ...` 复评并核查修正轨迹。
4. **独立 B5 公开 60 题实验**：独立空缓存执行 `bash scripts/run_tasks.sh --all`（`KDD_QUALITY_FEATURES=projection,logic,fields,document,video,repair`、`KDD_REPAIR_LIMIT=2`、`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_TASK_WALL_SECONDS=5400`、`MODEL_HTTP_TRANSPORT_RETRIES=5`、`MODEL_HTTP_429_RETRIES=5`、`KDD_MAX_STAGE_REQUESTS=0`、`KDD_RUN_TIMEOUT=24h`）。
5. **原始 B5 双评分**：`python scripts/evaluate_run.py "$FULL_RUN"`（主验收目标为原始 B5 `60/60` 覆盖与课程分 `>= 80.0`，同步追踪 `>= 83`、官方 `>= 47/60`、零分 `<= 7`）。
6. **同源离线五组后处理消融**：`python scripts/benchmark_replay.py "$FULL_RUN/ablation" "$FULL_RUN"`（零模型请求，独立输出 `raw`/`dates`/`projection`/`evidence`/`single` 五组派生预测、派生身份 `derived_identity_sha256` 与双评分，绝不覆盖原始 B5 产物）。
7. **逐题分析与实验报告**：区分“原始 B5 成绩”与“离线后处理派生增量”，单列退化、改对、未变分修改及泛化风险。

### 后续研究顺序（不包含在 P9 在线范围）

1. 同版本对照。冻结本轮代码和配置，独立空缓存、同题单、同请求模型及预算运行 B0。若源码、输入、模型服务或请求配置不可比，另行安排成对实验。逐题分开覆盖与共同完成题的分数差，报告路由分布和运行时段。一次配对只估计当轮差异。
2. 文档结构审计。先对有明确记录边界的文档只读核对源记录、分段、抽取行及来源覆盖。区分筛选跳过、天然空值、漏段和漏行。用合成缺段、稀疏记录和正常空值验证误报。仅在可靠检出后评估一次定向补抽及错误回退，避免全面重抽。
3. 共享预处理的三路小样本试验。仅在另行授权后进行。第一路同时充当单路对照，三路使用隔离工作目录、相同输入及预处理快照。保留行序、字段含义、重复及文本 ID，无法证明等价时保留首选。预先固定 2/3 规则，记录分歧、误改、课程与官方净增益、额外 token、HTTP 和时间。至少两次独立配对验证收益后再考虑扩大，不将历史择优当作目标预测。

> **开关正交性声明**：`KDD_QUALITY_FEATURES`（在线 B5 增强）与 `--refine`（离线确定性后处理）完全独立；`--refine` **不等于**启用 B5，且 `--refine` 仅允许配合 `--all` 使用。

## 2026-12-13 D7 故障后的重启方案（历史归档，非当前执行入口）

00:42:07 别名确认后双路 `echo` 准入通过。D7 B0 使用 1h 外层超时、无单题墙钟及阶段请求限制，耗时 2125.7 秒、376 请求，因视频 Solver 混合工具定义失败而停止。禁止续跑该组或将其与新 B5 配对。旧 300 秒单题、30 分钟全组限制均低于实测耗时。

按原总预算 12,204 保守规划。12 月 13 日三轮预检与故障组共 1 + 4 + 4 + 376 = 385 次。新方案最多 2 × (500 + 1,200 + 4,200) = 11,800 次，合计 12,185 次。即使将前一日的 3 次也计入，仍余 16 次。余量不用于自动重试或额外探针。新单题限时 2400 秒为建议值，需同重启范围一起确认。阶段间不自动转移额度。

先离线执行 `python scripts/test_production_matrix_e2e.py ProductionMatrixE2ETests.test_solver_serialized_ecnu_tools ProductionMatrixE2ETests.test_strict_schema_rejection_stops_attempts`。在线重启时从干净 B0 开始，关注首个视频 Solver 请求。遇同类 400 立即停止整组并归档，不再开始其他组。代码仅自动停止该题，整组仍需运行方监控。两组必须同源码、独立空缓存、零预测复用。逐组退出后双评分，覆盖完整且双评分不降、零分不增、至少一项质量指标提升、无系统性错误才晋级下一阶段。首轮只报告 B0/B5 组合差异。

## 1. 冻结实验基线参数

- **固定题单**：`data/public_reference_tasks.json`（公开 60 题，输入 `data/input60/`）
- **模型与接口配置**：以 `.env.example` 为对照基准（`MODEL_API_URL=https://chat.ecnu.edu.cn/open/api/v1`、`MODEL_NAME=ecnu-plus`、`MODEL_VIDEO_NAME=ecnu-max`、`MODEL_API_PROFILE=openai`、`MODEL_THINKING_FORMAT=ecnu`、`MODEL_SOLVER_THINKING=disabled`、`ASR_BACKEND=local`）
- D-013 已登记 `ecnu-plus -> qwen4`、`ecnu-max -> deepseek-flash` 两个精确别名。两步 `response_model` 必须一致，双路能力通过且路由为 `verified_exact` 或 `verified_alias` 才可准入。未知、缺失或漂移均阻断。
- **并发与缓存控制**：`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`MODEL_RPM=0`、`KDD_DOC_CACHE_MODE=readwrite`（B0～B5 消融保持同值，冷/热缓存研究单独分组对照）
- **三层配置优先级**：由 `tools_v2/runtime_config.py` 在预检、启动、续跑三入口统一执行：**命令行显式参数 > `KDD_ENV_FILE` / `.env` > 兜底默认值**（包含值碰巧与默认值相同的 `MAX_PARALLEL=1`、`KDD_DOC_CACHE_MODE=off` 及显式空值 `KDD_QUALITY_FEATURES=""`）。
- **独立双评分器（D4.2 加固）**：`scripts/evaluate_run.py`（`run_compare_to_gt.py` λ=0.1 + `DataSpace/evaluation/evaluate.py`，仅在实验进程退出后运行）；评分前冻结临时目录输入快照并校验评分期间预测零漂移。

## 2. 题集定义

- **6 题冒烟集（S4-02 冒烟）**：
  `task_18,task_123,task_196,task_380,task_35,task_402`
- **16 题开发集（含 6 题历史满分保护样本：33, 35, 44, 184, 215, 402）**：
  `task_18,task_48,task_85,task_102,task_123,task_129,task_196,task_259,task_300,task_380,task_33,task_35,task_44,task_184,task_215,task_402`
- **60 题独立全量**：`--all`

## 3. B0～B5 消融与对照矩阵

| 组别 | `KDD_QUALITY_FEATURES` | `KDD_REPAIR_LIMIT` | 观察重点 |
|---|---|---:|---|
| `B0` | `""`（全关） | `0` | 同条件新代码控制组（原基线兼容路径） |
| `B1` | `projection` | `0` | 列投影保真与 `.projection_provenance.json` |
| `B2` | `projection,logic` | `0` | 独立 DuckDB 统计与 `query_output_consistency` 分离 |
| `B3` | `projection,logic,fields` | `0` | 字段消歧提示与动态行内配对校验 |
| `B4` | `projection,logic,fields,document` | `0` | 目标记录关联与未知降级 |
| `B5a` | `projection,logic,fields,document,video` | `0` | 视频实体/时间/聚合/多行约束 |
| `B5` | `projection,logic,fields,document,video,repair` | `2` | 有界耦合回退与累计预算消耗 |

## 4. 可执行预算硬上限 vs 经验估算 vs 告警阈值（T3 口径澄清）

本协议严格区分三类概念：

1. **已实现并代码强执行的硬上限（Enforced Hard Caps）**：
   - **单题 Solver 累计上限**：`KDD_SOLVER_REQUEST_LIMIT`（默认 `80`）。跨同一题全部成功/失败 attempt 与定向修正轮共享并递减 `UsageLimits`，耗尽后立即停在当前 attempt（停止原因 `task_request_budget_exhausted`）。
   - **整组阶段 HTTP 请求硬上限**：`KDD_MAX_STAGE_REQUESTS`（默认 `0` 不限以兼容原 B0；在线阶段显式传正整数生效）。通过 `model_http.StageRequestBudget` 与 `speed_runtime` 在多任务/多线程并发下原子扣减，覆盖文本/视频预处理、相关性、文档抽取、Solver、定向修正及所有 HTTP 重试；耗尽后抛出 `BudgetExhaustedError` 阻止任何新物理 HTTP 请求并发出（`stage_request_budget_exhausted`）。
   - **单题墙钟硬上限**：`KDD_TASK_WALL_SECONDS`（可选正浮点秒数）。已移至 `process_one_task` 入口计时并覆盖视频/文档/表相关性异步预处理、多轮 Solver 求解及在途定向修正（`wall_clock_exhausted`）；说明：对于无法由 `asyncio` 立即中断的同步阻塞线程或子进程（如底层 DuckDB/同步解析或视频同步步骤），仍需配合外层 `KDD_RUN_TIMEOUT` 进程级硬超时兜底。
   - **外部运行进程硬超时**：`KDD_RUN_TIMEOUT`（通过 `timeout` 命令强制终止，如 `30m`/`2h`/`24h`；`resume_current_run.py` 通过 `resolve_run_timeout` 将 `None`/空串正确回落为 `'24h'`）。
2. **经验费用与请求估算（Estimation Reference，非硬上限）**：
   - 参考历史基线后 26 题平均约 `60.6` 请求/题（1,575/26）、约 `0.91M` 输入 token/题。实际费用随 ECNU 实时单价、`ecnu-max` 视频比例与 `readwrite` 热文档命中率浮动。
3. **监控告警阈值（Warning Threshold，仅触发人工核查）**：
   - 当阶段实测请求接近预算上限约 `80%` 或单组平均每题耗时/失败率异常升高时，应由运维人员人工复核日志决定是否中止。

| 阶段 | 题数 | 建议外部超时 | 建议显式可执行硬上限 | 经验估算参考 |
|---|---:|---:|---|---|
| 在线预检 `check_model.py` | 0（合成探针） | 单步 HTTP `(15, 60)s` | 代码固定最多 **4 次请求**（失败或准入 `BLOCKED` 即非零退出） | 最多 4 次极短文本/128×128 RGB PNG（RED/GREEN/BLUE）对话 |
| D7 单组 | 6 | `90m` | 单题 Solver 80，单题 2400 秒，整组 500 次 | 400 次复核 |
| D8 单组 | 16 | `4h` | 单题 Solver 80，单题 2400 秒，整组 1200 次 | 960 次复核 |
| D9 单组 | 60 | `24h` | 单题 Solver 80，单题 2400 秒，整组 4200 次 | 3360 次复核 |

**强制停止条件**：
1. `check_model.py` 未返回 `admission_status == "PASS"`（含任意 `capability_status != "PASS"`、非 `assistant`、错工具、未识别 128×128 纯色 PNG、缺失返回令牌、两步路由不一致或未确认别名），立即停止，严禁启动后续 `run_tasks.sh`。
2. 连续出现服务侧 HTTP 5xx（≥5 次）或 401/403 鉴权失败，立即中止并保存已完成产物与 `token_summary.json`。
3. 触发 `task_request_budget_exhausted`、`stage_request_budget_exhausted`、`wall_clock_exhausted` 或 `KDD_RUN_TIMEOUT` 时保存当前已产出结果与完整停止原因并收口退出。

## 5. 本轮授权范围内的执行命令

在 KDD 根目录加载统一参数。以下第一段只做预览。

```bash
source scripts/env.sh
export MODEL_API_URL=https://chat.ecnu.edu.cn/open/api/v1 MODEL_NAME=ecnu-plus MODEL_VIDEO_NAME=ecnu-max
export MODEL_API_PROFILE=openai MODEL_THINKING_FORMAT=ecnu MODEL_SOLVER_THINKING=disabled ASR_BACKEND=local
export MAX_PARALLEL=4 MODEL_MAX_CONCURRENCY=2 MODEL_RPM=0 KDD_DOC_CACHE_MODE=readwrite
export KDD_QUALITY_FEATURES="" KDD_REPAIR_LIMIT=0 KDD_SOLVER_REQUEST_LIMIT=80
python scripts/check_model.py --dry-run
```

### 6 题冒烟

核对别名确认后的最新准入报告、当前配置与重启授权。D6-R1 已用且当时为 BLOCKED，保留原标记。逐段单独执行，核对 B0 退出码、覆盖、停止原因和评分后才执行 B5。任何失败立即停止。

```bash
set -e
PAIR_CACHE="$(mktemp -d "$KDD_ROOT/cache/smoke.XXXXXXXX")"
SMOKE="task_18,task_123,task_196,task_380,task_35,task_402"
MAX_PARALLEL=4 MODEL_MAX_CONCURRENCY=2 KDD_DOC_CACHE_MODE=readwrite \
  KDD_SOLVER_REQUEST_LIMIT=80 KDD_MAX_STAGE_REQUESTS=500 KDD_TASK_WALL_SECONDS=2400 KDD_RUN_TIMEOUT=90m \
  KDD_DOC_CACHE_DIR="$PAIR_CACHE/B0" KDD_QUALITY_FEATURES="" KDD_REPAIR_LIMIT=0 bash scripts/run_tasks.sh "$SMOKE"

MAX_PARALLEL=4 MODEL_MAX_CONCURRENCY=2 KDD_DOC_CACHE_MODE=readwrite \
  KDD_SOLVER_REQUEST_LIMIT=80 KDD_MAX_STAGE_REQUESTS=500 KDD_TASK_WALL_SECONDS=2400 KDD_RUN_TIMEOUT=90m \
  KDD_DOC_CACHE_DIR="$PAIR_CACHE/B5" KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair" KDD_REPAIR_LIMIT=2 bash scripts/run_tasks.sh "$SMOKE"
```

### 16 题开发集

先按下方子集评分方法核对冒烟结果。两组均完整退出且无系统性误删、错配或预算异常后再进入本段。

```bash
set -e
PAIR_CACHE="$(mktemp -d "$KDD_ROOT/cache/dev.XXXXXXXX")"
DEV="task_18,task_48,task_85,task_102,task_123,task_129,task_196,task_259,task_300,task_380,task_33,task_35,task_44,task_184,task_215,task_402"
MAX_PARALLEL=4 MODEL_MAX_CONCURRENCY=2 KDD_DOC_CACHE_MODE=readwrite \
  KDD_SOLVER_REQUEST_LIMIT=80 KDD_MAX_STAGE_REQUESTS=1200 KDD_TASK_WALL_SECONDS=2400 KDD_RUN_TIMEOUT=4h \
  KDD_DOC_CACHE_DIR="$PAIR_CACHE/B0" KDD_QUALITY_FEATURES="" KDD_REPAIR_LIMIT=0 bash scripts/run_tasks.sh "$DEV"

MAX_PARALLEL=4 MODEL_MAX_CONCURRENCY=2 KDD_DOC_CACHE_MODE=readwrite \
  KDD_SOLVER_REQUEST_LIMIT=80 KDD_MAX_STAGE_REQUESTS=1200 KDD_TASK_WALL_SECONDS=2400 KDD_RUN_TIMEOUT=4h \
  KDD_DOC_CACHE_DIR="$PAIR_CACHE/B5" KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair" KDD_REPAIR_LIMIT=2 bash scripts/run_tasks.sh "$DEV"
```

### 每次子集退出后评分

将 `B0_RUN`、`B5_RUN` 分别设为当前阶段实际运行目录。冒烟用 `SMOKE`，开发集将下方 `SMOKE` 换为 `DEV`。核对两组退出码、预测覆盖、两套评分、满分保护题和零分变化，并检查修坏案例。子集对比仅用于诊断。

```bash
IFS=, read -ra selected <<< "$SMOKE"
python scripts/evaluate_run.py "${B0_RUN:?}" --tasks "${selected[@]}"
python scripts/evaluate_run.py "${B5_RUN:?}" --tasks "${selected[@]}"
python scripts/compare_runs.py "$B0_RUN" "$B5_RUN" --out-dir "$B5_RUN/compare_vs_b0"
```

### 60 题全量

开发集复核通过后冻结候选和源码。覆盖或任一评分下降、零分增加、无质量改善或发现系统性错误时先复盘。全量组禁止复用子集预测。

```bash
set -e
PAIR_CACHE="$(mktemp -d "$KDD_ROOT/cache/full.XXXXXXXX")"
PYTHONUNBUFFERED=1 MAX_PARALLEL=4 MODEL_MAX_CONCURRENCY=2 KDD_DOC_CACHE_MODE=readwrite \
  KDD_SOLVER_REQUEST_LIMIT=80 KDD_MAX_STAGE_REQUESTS=4200 KDD_TASK_WALL_SECONDS=2400 KDD_RUN_TIMEOUT=24h \
  KDD_DOC_CACHE_DIR="$PAIR_CACHE/B0" KDD_QUALITY_FEATURES="" KDD_REPAIR_LIMIT=0 bash scripts/run_tasks.sh --all

PYTHONUNBUFFERED=1 MAX_PARALLEL=4 MODEL_MAX_CONCURRENCY=2 KDD_DOC_CACHE_MODE=readwrite \
  KDD_SOLVER_REQUEST_LIMIT=80 KDD_MAX_STAGE_REQUESTS=4200 KDD_TASK_WALL_SECONDS=2400 KDD_RUN_TIMEOUT=24h \
  KDD_DOC_CACHE_DIR="$PAIR_CACHE/B5" KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair" KDD_REPAIR_LIMIT=2 bash scripts/run_tasks.sh --all
```

将 `FULL_B0`、`FULL_B5` 设为两个已退出的全量运行目录。只有 `formal_comparable` 与 `comparable_full_60` 同时为真才采用正式对照结论。

```bash
python scripts/evaluate_run.py "${FULL_B0:?}"
python scripts/evaluate_run.py "${FULL_B5:?}"
python scripts/compare_runs.py "$FULL_B0" "$FULL_B5" --out-dir "$FULL_B5/compare_vs_b0"
```
