# AGENTS.md

## 项目范围

这是基于 KDD Cup 2026 Data Agents 的数据挖掘课程项目。Agent 读取题目和表格、数据库、文档或视频，通过工具生成逐题 `prediction.csv`。课程实验固定使用公开 60 题，题单由资产准备脚本写入 `data/public_reference_tasks.json`。启动参数 `--all` 指这 60 题，原始 DataSpace 数据集包含 410 题。

`champion/` 和 `DataSpace/` 都是直接纳入仓库的上游源码快照。前者包含本项目的运行时改进，后者提供参考基线与官方评测。上游版本、改动范围及许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 和 [config/upstream_versions.json](config/upstream_versions.json)。

## P0 长期研发指令

按任务选择 [Gemini 工作指令](docs/optimization/prompts/README.md)。项目规范以本文件为准，开发进度以任务清单和实际产物为准。

本文件供在仓库中工作的开发助手使用。不要把开发指令、历史成绩或诊断案例注入解题 Agent。所有路径相对 `KDD/`。先确认用户本轮要求的范围，再选择下列工作方式。

| 用户任务 | 执行入口 | 交付边界 |
| --- | --- | --- |
| 首次接管、理解项目 | P1 | 核实架构、现状与风险。仅要求分析时给出结论 |
| 实施优化、继续开发 | P1 或 P7，再按[任务入口](docs/optimization/prompts/README.md)核对当前阶段 | 在授权范围内实际编码、测试、更新进度。单项任务完成后不自行扩大范围 |
| 独立审查 | P6 | 先给出可复核发现。仅要求审查时不修改代码 |
| 恢复会话 | P7 | 从已核实的中断点继续，沿用已明确的范围和预算 |
| 课程交付 | P8 | 对照课件检查材料、实验和贡献说明 |

**研发目标**　alpha 使用 scripts/data_agent.py 统一入口，分开验收原始求解、单源 Refine 和按需联合选答，同时保留 Lite 运行保护、Solver 提示、关联探查与后处理各自的诊断边界。复用历史参照，不重跑全量 B0。禁止恢复语义自动改答或把领域后处理并入在线求解。

**判断依据**　先查源码、真实调用路径、运行产物和反例。计划与记忆可能过期。发现重复建设、依赖不合理或更简单的实现时，说明证据、影响和验证办法，按最小可回滚范围调整。优先复用现有工具和已有模型交互。每项重要能力应能单独关闭，便于对照。

**工作边界**

- 默认使用离线测试、模拟模型、启动预览和已退出实验的临时副本。真实 API 预检、试跑、续跑与批量推理均需明确授权和预算。已有授权覆盖的操作无需重复确认。缺少线上条件时继续独立的离线工作，记录阻塞。
- 保留他人的未提交修改、历史预测、凭据和失败记录。未经明确授权，不删除缓存、不修改真实密钥、不对外上传材料、不提交或推送代码、不执行破坏性 Git 操作。
- 禁止按题号、文件哈希、独有题面字符串或已知答案分支求解。禁止从 gold、评分配置、历史预测或诊断报告反推运行时规则，也不得修改评分器追求提分。用等价合成数据验证通用机制。

## P1 首次接管

1. 检查 `git status --short` 和当前提交。读 [项目说明](README.md)、[架构](docs/ARCHITECTURE.md)、[团队指南](docs/TEAM_GUIDE.md) 与 [课程原始课件](intro-plan/数据挖掘大作业选题-KDD%20CUP%202026.pptx)，明确课程要求与上游贡献边界。
2. 阅读 [历史复盘](intro-plan/baseline-evaluate/README.md)、[全量实验总结](intro-plan/baseline-evaluate/Baseline全量实验总结与评价.md)、[优化入口](intro-plan/optimize-plan/README.md)、[执行方案](intro-plan/optimize-plan/Baseline优化修改总方案.md)、[诊断证据](intro-plan/optimize-plan/诊断证据与实验边界.md) 和 [任务清单](intro-plan/optimize-plan/optimization_backlog.csv)。局部任务只读相关部分。
3. 沿一条实际任务追踪输入、模型路由、文档或视频处理、DuckDB 探查、Solver 执行、CSV 归档、完成凭据和退出后评分。核对最终预测对应的尝试，避免用同题旧失败日志解释最终结果。
4. 区分已实现、仅规划、已验证、待核实的能力，列出首要风险和下一项。从当前 CSV 中依赖已满足的首个待办开始。某项受阻时记录原因，继续无依赖的已授权工作。

## 从哪里读代码

| 位置 | 职责 |
| --- | --- |
| [scripts/](scripts/) | data_agent.py 是 alpha 的统一入口，selection/ 管理预算与整表选择，run_tasks.sh 启动单轮实验，`prepare_assets.py` 准备固定版本的数据、ASR 权重和 FFmpeg，`prepare_run.py` 创建实验指纹并校验可复用预测。`monitor_run.py` 查看进度，`resume_current_run.py` 原地续跑，`check_run_outputs.py` 检查产物，`evaluate_run.py` 独立评分。 |
| [champion/src/data_agent_baseline/zz_agent_v2.py](champion/src/data_agent_baseline/zz_agent_v2.py) | 批量调度和单题主循环。建立任务上下文，执行视频预处理、文档相关性判定与结构化、求解脚手架生成、Agent 工具循环及结果归档。 |
| [agents_v2/](champion/src/data_agent_baseline/agents_v2/) 和 [tools_v2/](champion/src/data_agent_baseline/tools_v2/) | Solver、相关性判断、工具调用和数据探索。`scaffold_tool.py` 生成 `solver.py`，探索与求解共用 DuckDB SQL。`general_tools.py` 负责模型路由和客户端配置，`model_http.py` 与 `speed_runtime.py` 负责请求统计、限流与 429 退避。 |
| [doc_tools/](champion/src/data_agent_baseline/doc_tools/)、[video/](champion/src/data_agent_baseline/video/) 和 [asr/](champion/src/data_agent_baseline/asr/) | 文档结构化、视频抽帧及版面识别、语音转写。`tools_v2/artifact_cache.py` 缓存完整成功的文档抽取，`tools_v2/run_state.py` 管理运行身份和完成凭据。 |
| [DataSpace/baseline/](DataSpace/baseline/) 和 [DataSpace/evaluation/](DataSpace/evaluation/) | 上游独立基线提供 `dataspace-agent` 和 `dataspace-baselines` 两个入口。课程启动脚本运行 `champion/`，课程评分脚本加载 `champion` 的列匹配评测器和 DataSpace 官方整表评测器。 |
| [docs/](docs/) 和 [intro-plan/](intro-plan/) | 安装、团队协作、架构、历史评测和优化计划。以当前源码、测试与实验产物判断交付状态。 |
| [results/](results/) 和 [runs/shared_public60_20261026/](runs/shared_public60_20261026/) | 可公开的评分与统计，以及共享的历史预测、凭据、求解代码和少量运行记录。共享归档用于复盘。 |

## 分阶段执行

任务 ID、依赖和进度以 [任务清单](intro-plan/optimize-plan/optimization_backlog.csv) 为索引。从[当前交接](docs/optimization/PROJECT_MEMORY.md)与[实验协议](docs/optimization/S4_EXPERIMENT_PROTOCOL.md)核对 alpha 状态。P16 已回退，历史指令不授权新调用。

每项任务先定位根因和最小修改范围，设计正常、异常与反例测试，再实现并接入实际调用链。先跑针对性测试，再跑离线回归，核对开关关闭时的行为、额外请求、任务隔离和复用边界。阶段结束执行 P6，按 P7 记录进度。

复用一个 Solver、任务循环与提交出口。轻量路径不加载重型语义检查，不触发语义修正。保护行序、重复行、前导零、合法 `NA` 和日期语义。完成凭据只证明产物和来源，原始双分以退出后 `evaluation.json` 为准，单源 Refine 另报同源回放 `single` 双分。

晋级与停止条件见[当前协议](docs/optimization/S4_EXPERIMENT_PROTOCOL.md)。历史记录不构成新授权。

## P6 独立审查

从实际差异、调用链和反例重新验证，不凭任务状态或测试数量下结论。检查未接入的模块、无效开关、旁路提交、跨任务污染、缓存误用、误删、循环自证、答案泄露、对照混杂和隐藏成本。把可复现问题与尚待核实的风险分开。

按严重度排序，审查 P0 涉及正确性、实验有效性或数据安全，P1 涉及明显退化，P2 涉及维护或性能，P3 为可选改进。每项注明文件与函数、触发条件、证据、影响、验证方法和最小修复。开发范围内优先修复已确认的 P0/P1 并复测。说明剩余风险及阶段是否可晋级。

## P7 项目记忆与会话恢复

恢复时先读本文件、任务 CSV、相关计划和已有记忆，核对 Git 差异、最新测试与实验产物。缺失的记忆文件不阻塞接管。简要说明已完成、未验证、阻塞与下一项，从真实中断点继续。避免重复开发和无依据的昂贵重跑。

在持续开发时优先复用等价记录，缺少时按需建立下列文件。只读审查和单次问答无需创建。不要把完整日志、密钥、敏感样本写入记忆。

| 记录 | 更新时机与内容 |
| --- | --- |
| `intro-plan/optimize-plan/optimization_backlog.csv` | 每项任务更新状态、日期、证据路径和阻塞。沿用计划入口定义的状态 |
| `docs/optimization/PROJECT_MEMORY.md` | 阶段结束或中断时记录当前任务、已验证事实、假设、重要接口、失败尝试、下一步 |
| `docs/optimization/DECISIONS.md` | 关键取舍发生时记录依据、替代方案、影响和回滚条件 |
| `docs/optimization/EXPERIMENT_LOG.md` | 每轮记录实验 ID、代码与配置、范围、复用、真实指标、异常和归因限制 |

阶段汇报包括目标与任务 ID、根因、改动文件及接口、实际测试命令与结果、反例、回归与泄露风险、未完成事项、回滚与下一步。区分已设计、已实现、离线通过、待在线验证、在线子集结果和正式全量验收。

## P8 课程交付

按原始课件逐项核对源码、依赖与脱敏配置、逐题预测和失败原因、复现文档、实验结果及课程报告。标明完成、部分完成、缺失或待验证。检查安装、数据准备、开关、单题、批量、恢复和评分命令，明确哪些实际运行过。

报告涵盖任务与数据、原架构、错误根因、自主实现、消融和全量逐题双评分、成功与失败案例、退化、成本、局限、团队分工及上游引用。按实测区分人工诊断、理论空间与新实验，保证报告和产物使用相同实验 ID。没有实测的部分明确留空并说明原因。

## 环境与验证

在 Linux 或 WSL2 中使用 Python 3.12，依赖以 `champion/uv.lock` 为准。以下命令从仓库根目录执行。完整离线回归和启动预览需先按 [SETUP](docs/SETUP.md) 准备公开题单与输入。

```bash
(cd champion && uv sync --frozen --python 3.12)
source scripts/env.sh
unset MODEL_API_KEY
KDD_ENV_FILE=.env.example bash scripts/test_offline.sh
KDD_ENV_FILE=.env.example bash scripts/run_tasks.sh --lite --dry-run --all
```

更改 DataSpace 官方评测器时，从仓库根目录执行 `(cd DataSpace && python3 -m unittest discover -s evaluation/tests -v)`。更改独立参考基线时，按 [DataSpace 基线说明](DataSpace/baseline/README.md#tests) 安装并运行其测试。

按 [安装与数据准备](docs/SETUP.md) 准备数据、ASR 权重和 FFmpeg。`python scripts/check_environment.py` 检查本地依赖和资产。`scripts/check_model.py` 和 `scripts/run_tasks.sh` 的实际运行会调用模型 API。`python scripts/evaluate_run.py runs/<实验目录>` 写入原始评分。全量可传 `--refine` 做两组对照或退出后单独做五组回放。详见[运行与断点续跑](docs/加速运行与断点续跑.md)。

## 修改与复现实验

- 模型配置使用本机 `.env` 或 `KDD_ENV_FILE`。alpha 固定双角色，`ecnu-max` 主推理与视觉，`ecnu-plus` 主执行。默认 ECNU 模板的 `auto` 解析为 `roles`，按题 `task` 仅供单轮对照。`MAX_PARALLEL` 控制任务调度，`MODEL_MAX_CONCURRENCY` 控制进程内模型请求预算。修改请求路径时维持同步与异步请求共享预算，以及视频线程按视觉和执行职责选模型的行为。
- 文档缓存应保留输入内容、知识背景、模型、配置和处理代码等身份检查，只复用完整成功的抽取。续跑前核对 `run_manifest.json`、单题 `completion.json` 与 `prediction.csv` 哈希。通过现有续跑入口处理配置变化，保留原始运行和复用记录，避免手改身份或凭据。
- 运行输入使用 `data/input60/` 的题目与上下文。gold 仅限独立只读看板和退出后双评分器使用，禁止进入 Solver、Refine 或任何运行决策。完成凭据验证产物与来源，正确性以评测结果为准。
- 同时报课程列匹配分（`λ=0.1`，缺失预测计零）和 DataSpace 官方整表通过率。比较实验时固定题集、评分器、代码、模型、并发和缓存策略，并记录历史预测复用。共享 60 题实验的 78.9027 分、40/60 整题通过来自 33 份历史 plus 输出和 27 份 max 补跑。复核历史评分时使用归档副本，保留已提交的预测和评分。
- 将凭据、数据集、gold、权重、缓存、环境和新实验日志留在本机忽略目录。公开归档或报告前检查日志和模型对话中的本机路径、数据片段和鉴权信息。顶层 README、[团队指南](docs/TEAM_GUIDE.md) 和[架构说明](docs/ARCHITECTURE.md) 提供进一步背景。
