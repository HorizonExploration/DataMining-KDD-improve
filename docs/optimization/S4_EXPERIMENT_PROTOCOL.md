# alpha 实验协议与历史冻结记录

当前按[团队指南](../TEAM_GUIDE.md)的预览、回放和在线分阶段验收执行。仅在线同版本的通过记录可用于晋级。离线回放和旧阶段不提供晋级资格。保留历史约定供追溯，下方旧版本的命令和授权已结束。

## 历史 P15 联合候选

原始求解和 Refine 分开验收。`--live-score` 仅预览原始结果。全量退出后可从同一来源按 `dates → evidence → projection` 生成 `single`，不投票、不按得分选版本。Solver 与 Refine 均不得接触 gold。评分仅限独立看板和退出后评测，不参与推理或调度。

任务与授权状态以[清单](../../intro-plan/optimize-plan/optimization_backlog.csv)为准。历史运行不授权重跑。

**启动与恢复**：先明确路由、请求上限、时间与授权范围，再做预检。出现明确的 `quota_exceeded` 时人工停止，保留清单、凭据和日志。恢复前核对剩余预算、源码、配置、输入和完成凭据；原地续跑不按全新冷启动报告。预检只检查能力与路由，不能证明余额。详见[运行说明](../加速运行与断点续跑.md)。

## 08 冻结和复现

1. 冻结工作区实际源码及未跟踪依赖、输入、提示、工具定义、运行设置、模型端点指纹、缓存、评分器、Refine 和预算。Git HEAD 单独不足以标识未提交改动。保留 `run_manifest.json`、任务凭据与逐题差异表。核对预检、启动、恢复三个入口。
2. 离线复现时从 KDD 根目录加载 `source scripts/env.sh`，再执行下列命令。每次只给一个历史来源。对比[原始冻结记录](p14_replay_freeze.json)中的 `scores_sha256` 与新 `scores.csv`，另核对原始归档逐题双分。若共享依赖变化，派生身份可能变化，须披露原因和分数差异。

```bash
export KDD_ENV_FILE=.env.example
unset MODEL_API_KEY
bash scripts/test_offline.sh || exit 1
out=$(mktemp -d)
for run in $(python -c 'import json; print(*json.load(open("docs/optimization/p14_replay_freeze.json"))["sources"])'); do
  python scripts/benchmark_replay.py "$out/$run" "runs/$run" || exit 1
  sha256sum "$out/$run/scores.csv"
done
```

## 09 历史小集设计（未执行）

P14-08R 已修复[共享日期误拦](../../intro-plan/optimize-plan/P15-预处理保真与提分验证.md)。P14-09 与 P15-06 均已跳过，P14-10 并入 P15-07 联合全量；不能据此声称已完成单因素验证。以下指纹、配置和预算仅用于追溯。

### 2026-12-14 离线预登记 P14-R

保持 A → B → C → D 顺序，每组使用下列同一组 13 题。没有在线授权，不执行真实预检或试跑。独立空缓存，不复用预测。每组正常退出后使用同一题单双评分，先查凭据、路由和保护题，再决定能否继续。所有题均进入分母。

`task_389,task_300,task_33,task_378,task_182,task_103,task_336,task_129,task_123,task_402,task_35,task_184,task_312`

| 样本 | 首先核实的行为 |
|---|---|
| 389、300 | 明确月份和千分位的原值保真、可选空节与缺记录分开判定 |
| 33、378、182 | 合法交集与补充属性覆盖、实体和事件粒度、排名与关联顺序 |
| 103、336 | 源序、重复和配对、汇总行与最终业务列 |
| 129 | 长探索能及时执行并得到本轮有效凭据 |
| 123、402 | 高波动视频样本，核对视频输入和输出形状，不作稳定满分假设 |
| 35、184、312 | R1–R5 均为双满分的保护样本，分别检查日期与金额、基金关联、视频阈值。任何一道未获原始双满分均停止晋级 |

原 10 题 R5 为 607 次 HTTP，其中 Solver 132 次。加入长探索和两道稳定保护题后，R1、R2、R4、R5 的这 13 题逐题 `total_http_attempts` 合计分别为 874、723、835、782。R3 只有 11 条记录，不用于完整组估算。四组预计约 2892～3496 次，不含预检。单组建议 `KDD_MAX_STAGE_REQUESTS=1100`，另预检最多 4 次，最多 4404 次。逐组扣账，禁用自动补跑。历史范围不保证未来用量。

冻结模板取 `.env.example` 的端点及 `ecnu-plus` 和 `ecnu-max`，本地 ASR，`--lite`，并发 4/2，`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_TASK_WALL_SECONDS=5400`、`KDD_RUN_TIMEOUT=4h`。每组独立目录使用 `readwrite`。实际配置须在启动前用 `--dry-run` 核对，不允许用示例密钥运行。以下为按 `run_identity` 和 `digest_json` 计算的候选身份，包含未提交运行时代码、输入、ASR、模型设置与评分器。变更需重新冻结。

| 组 | `identity_sha256` |
|---|---|
| A（P14-R 历史记录） | `9363563d7f1e0e39d7f96e7c6ef0cb0bc16c77e9f61a70eb182ecdb579a1b20e` |
| B（P14-R 历史记录） | `b8d64bdc3f95e920932de0de6e820e98e1660d9a2f0a0e049da1023913369349` |
| C（P14-R 历史记录） | `563309c8ac8c023c6ee56af04db7c7551d637dc92149557a4a7aa30ff4b8a051` |
| D（P14-R 历史记录） | `8e1dbb980a88f1fda31e948e0ffc3a84dd7794374d957a55dd1363684f626211` |

### 2026-12-15 P14-08R 与 P15 联合候选重冻指纹

完成 P14-08R 中文日期误拦修复及 P15-01～05 后，使用 `.env.example` 模板重冻的 P14 四组（`KDD_MAX_STAGE_REQUESTS=1100`, `KDD_RUN_TIMEOUT=4h`）与 P15 联合候选全量实测身份（`KDD_SOLVER_PROMPT=p14`, `KDD_JOIN_DIAGNOSTICS=0`, `KDD_MAX_STAGE_REQUESTS=5000`, `KDD_RUN_TIMEOUT=24h`）：

| 组 | 提示与 JOIN 诊断 / 范围 | `identity_sha256` |
|---|---|---|
| A（P14-08R 后） | `champion / 0`（模板） | `f4d6441b34418d13ff8df0d9d9e58c3b72879a8aa2cbc9b1624a6b7b80fb87d7` |
| B（P14-08R 后） | `p13 / 0`（模板） | `98b723ee45d499d3a3448a078f219e234a88fe07fbdbb22afdae32c1c3da2500` |
| C（P14-08R 后） | `p14 / 0`（模板） | `12401b8eecc0d04bff03647184bd095f1a616a24f25542d295b2dedb75af00ce` |
| D（P14-08R 后） | `p14 / 1`（模板） | `5f62ffcaa2ed45c9f8d567cc1601ff79374171b60c92df67ca8214f3ba04764b` |
| P15-JOINT（`p15_full` 实测） | `--lite`, `p14 / 0` + P14-08R/P15-02（`.env` 正式运行清单） | `eee75d43fa61d1c1a96e797d8288c3a427e41f24a057b113c04c366a66bb4f87` |

`compare_runs.py` 导出每题 `solver_input_match`。`different` 或 `unknown` 仅作端到端诊断。`same` 表示所记录的数据文件字节、选择、视频与动态上下文指纹相同，仍须检查实际路由和模型波动。SQLite 字节差异可能仅来自物理布局。错误标签仅描述 CSV 差异，不等价于评分或推理根因。

### 对照与晋级

预登记具备可区分证据的样本，覆盖历史失分、长探索、合法重复、显式 ID、完整日期、真实交集及原先正确的保护样本。记录每题预期行为、退化标准和隔离方式，不能按结果替换题目。固定 Lite 保护、模型路由、预算、并发、输入和工具。默认不重跑全量 B0。

| 组 | 提示与 JOIN 诊断 | 用途 |
|---|---|---|
| A | champion / 0 | 当前共享运行时下的静态参照 |
| B | p13 / 0 | 相对 A 仅改变提示 |
| C | 08 冻结的最小候选 / 0 | 相对 B 检验关系规划，无新增候选则省略 |
| D | 与 C 相同 / 1，无 C 时沿用 B | 与对应关闭组配对，只测 JOIN 证据 |

组别为实验设计，未授予执行权限。若需检验 Lite 本身，另行授权同提示、同诊断、同资源的保护开关小集。文档转换改动另用相同原文和抽取快照做配对。求解策略对照须验证进入 Solver 的表和视频证据一致。现有入口若不能固定快照，记录差异并降为端到端诊断，不归因单个模块。严禁复用预测或将旧答案提供给模型。

在线前明确端点、模型、题单、组别、顺序、总请求或费用范围、并发与超时。预检一次最多 4 次物理请求，退出 0 且能力与路由准入均通过再继续。传输重试和辅助请求计入预算。鉴权失败、未准入路由、同模型连续五次 5xx、预算或超时触顶、非零退出、凭据异常均停止后续组。禁止自动切模型、补跑、拼接、择优。小集要求有效完成、无保护样本退化、无失控耗尽或误拦，报告逐题得失和成本后再决定是否晋级。修代码后重新冻结。

## 10 全量与退出后验收，须另行授权

独立空缓存和全新目录运行一次冻结候选，公开 60 题、零预测复用。确认退出且无旧产物，再执行 `python scripts/evaluate_run.py "$FULL_RUN"` 和 `python scripts/benchmark_replay.py "$FULL_RUN/ablation" "$FULL_RUN"`。保留原始 `evaluation.json` 和五组 `ablation/scores.csv`、`ablation/summary.json`，对应精修预测在 `ablation/single/predictions/`。若启动时指定 `--all --refine`，退出后另在 `comparison/` 生成 raw 和 single 对照。自 P17-06 起，仅显式加 `--with-finalize` 才同时生成 `finalized`，按同一精修目标线单列报告。`KDD_SOLVER_PROMPT=p17` 只启用查询证据挖掘，`KDD_MODEL_ROUTING=roles` 只切换模型分工。单项对照仅更改一个开关。缺题计零，非零退出或覆盖不足只供诊断。

| 结论 | 需要的证据 |
|---|---|
| 工程完成 | 退出 0、60/60 有效凭据，身份与路由一致。列出收束触发、恢复与误拦、首份有效执行、HTTP 尝试与重试、token、墙钟和累计阶段时间 |
| 精修目标 | 同源 `single` 课程 ≥85、官方 ≥49/60、零分 ≤6 |
| 原始目标 | `raw` 课程 ≥80、官方 ≥40/60、零分 ≤8。与同源精修分别验收 |

公开题重复开发和跨版本比较只支持诊断。报告原始与派生各自的升降、改写同分、成本和未验证项。禁止根据单轮差异宣称因果提升或未见任务泛化。

## 历史 P15 预处理独立对照（已跳过）

按 [P15 方案](../../intro-plan/optimize-plan/P15-预处理保真与提分验证.md)的 05–07 取舍候选。固定 Solver，只改变一项预处理，核对干预前输入。预处理后指纹允许有可解释的差异。单独预登记题单、保护题、身份与预算，不占用 P14 四组配额。沿用本协议的停机、退出后评分及全量指标。没有合格候选时不启动。
