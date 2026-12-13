# AGENTS.md

## 项目范围

这是基于 KDD Cup 2026 Data Agents 的数据挖掘课程项目。Agent 读取题目和表格、数据库、文档或视频，通过工具生成逐题 `prediction.csv`。课程实验固定使用公开 60 题，题单由资产准备脚本写入 `data/public_reference_tasks.json`。启动参数 `--all` 指这 60 题，原始 DataSpace 数据集包含 410 题。

`champion/` 和 `DataSpace/` 都是直接纳入仓库的上游源码快照。前者包含本项目的运行时改进，后者提供参考基线与官方评测。上游版本、改动范围及许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 和 [config/upstream_versions.json](config/upstream_versions.json)。

## P0 长期研发指令

可直接复制的 [Gemini 接管指令与 P0～P8 分阶段提示词](docs/optimization/prompts/README.md) 按任务选择使用。项目规范以本文件为准，开发进度以任务清单和实际产物为准。

本文件供在仓库中工作的开发助手使用。不要把开发指令、历史成绩或诊断案例注入解题 Agent。所有路径相对 `KDD/`。先确认用户本轮要求的范围，再选择下列工作方式。

| 用户任务 | 执行入口 | 交付边界 |
| --- | --- | --- |
| 首次接管、理解项目 | P1 | 核实架构、现状与风险。仅要求分析时给出结论 |
| 实施优化、继续开发 | P1 或 P7，再按 P2～P5 推进 | 在授权范围内实际编码、测试、更新进度。单项任务完成后不自行扩大范围 |
| 独立审查 | P6 | 先给出可复核发现。仅要求审查时不修改代码 |
| 恢复会话 | P7 | 从已核实的中断点继续，沿用已明确的范围和预算 |
| 课程交付 | P8 | 对照课件检查材料、实验和贡献说明 |

**研发目标**　优先提高公开 60 题的求解正确性，形成可解释、可单独验证的自主贡献。同步核对官方整表结果和业务语义，保证可复现，再优化耗时、请求和内存。主线是字段语义消歧、原始证据核验、执行反馈与有限修正。

**判断依据**　先查源码、真实调用路径、运行产物和反例。计划与记忆可能过期。发现重复建设、依赖不合理或更简单的实现时，说明证据、影响和验证办法，按最小可回滚范围调整。优先复用现有工具和已有模型交互。每项重要能力应能单独关闭，便于对照。

**工作边界**

- 默认使用离线测试、模拟模型、启动预览和已退出实验的临时副本。真实 API 预检、试跑、续跑与批量推理均需明确授权和预算。已有授权覆盖的操作无需重复确认。缺少线上条件时继续独立的离线工作，记录阻塞。
- 保留他人的未提交修改、历史预测、凭据和失败记录。未经明确授权，不删除缓存、不修改真实密钥、不对外上传材料、不提交或推送代码、不执行破坏性 Git 操作。
- 禁止按题号、文件哈希、独有题面字符串或已知答案分支求解。禁止从 gold、评分配置、历史预测或诊断报告反推运行时规则，也不得修改评分器追求提分。用等价合成数据验证通用机制。

## P1 首次接管

1. 检查 `git status --short` 和当前提交。读 [项目说明](README.md)、[架构](docs/ARCHITECTURE.md)、[团队指南](docs/TEAM_GUIDE.md) 与 [课程原始课件](intro-plan/数据挖掘大作业选题-KDD%20CUP%202026.pptx)，明确课程要求与上游贡献边界。
2. 阅读 [历史复盘](intro-plan/baseline-evaluate/README.md)、[全量实验总结](intro-plan/baseline-evaluate/Baseline全量实验总结与评价.md)、[优化入口](intro-plan/optimize-plan/README.md)、[执行方案](intro-plan/optimize-plan/Baseline优化修改总方案.md)、[诊断证据](intro-plan/optimize-plan/诊断证据与实验边界.md) 和 [任务清单](intro-plan/optimize-plan/optimization_backlog.csv)。局部任务只读相关部分。
3. 沿一条实际任务追踪输入、模型路由、文档或视频处理、DuckDB 探查、Solver 执行、CSV 归档、完成凭据和退出后评分。核对最终预测对应的尝试，避免用同题旧失败日志解释最终结果。
4. 区分已实现、仅规划、已验证、待核实的能力，列出首要风险和下一项。整套开发从 CSV 中依赖已满足的首个待办开始，初次为 `S0-01`。某项受阻时记录原因，继续无依赖的已授权工作。

## 从哪里读代码

| 位置 | 职责 |
| --- | --- |
| [scripts/](scripts/) | `run_tasks.sh` 启动实验，`prepare_assets.py` 准备固定版本的数据、ASR 权重和 FFmpeg，`prepare_run.py` 创建实验指纹并校验可复用预测。`monitor_run.py` 查看进度，`resume_current_run.py` 原地续跑，`check_run_outputs.py` 检查产物，`evaluate_run.py` 独立评分。 |
| [champion/src/data_agent_baseline/zz_agent_v2.py](champion/src/data_agent_baseline/zz_agent_v2.py) | 批量调度和单题主循环。建立任务上下文，执行视频预处理、文档相关性判定与结构化、求解脚手架生成、Agent 工具循环及结果归档。 |
| [agents_v2/](champion/src/data_agent_baseline/agents_v2/) 和 [tools_v2/](champion/src/data_agent_baseline/tools_v2/) | Solver、相关性判断、工具调用和数据探索。`scaffold_tool.py` 生成 `solver.py`，探索与求解共用 DuckDB SQL。`general_tools.py` 负责模型路由和客户端配置，`model_http.py` 与 `speed_runtime.py` 负责请求统计、限流与 429 退避。 |
| [doc_tools/](champion/src/data_agent_baseline/doc_tools/)、[video/](champion/src/data_agent_baseline/video/) 和 [asr/](champion/src/data_agent_baseline/asr/) | 文档结构化、视频抽帧及版面识别、语音转写。`tools_v2/artifact_cache.py` 缓存完整成功的文档抽取，`tools_v2/run_state.py` 管理运行身份和完成凭据。 |
| [DataSpace/baseline/](DataSpace/baseline/) 和 [DataSpace/evaluation/](DataSpace/evaluation/) | 上游独立基线提供 `dataspace-agent` 和 `dataspace-baselines` 两个入口。课程启动脚本运行 `champion/`，课程评分脚本加载 `champion` 的列匹配评测器和 DataSpace 官方整表评测器。 |
| [docs/](docs/) 和 [intro-plan/](intro-plan/) | 安装、团队协作、架构、历史评测和优化计划。以当前源码、测试与实验产物判断交付状态。 |
| [results/](results/) 和 [runs/shared_public60_20261026/](runs/shared_public60_20261026/) | 可公开的评分与统计，以及共享的历史预测、凭据、求解代码和少量运行记录。共享归档用于复盘。 |

## P2～P5 分阶段执行

任务 ID、依赖和进度以 [任务清单](intro-plan/optimize-plan/optimization_backlog.csv) 为索引，接口、样本、开关、停止条件和回滚细节见 [执行方案](intro-plan/optimize-plan/Baseline优化修改总方案.md)。下文描述实施要求。使用命令或开关前先确认当前版本已支持。

每项任务先定位根因和最小修改范围，设计正常、异常与反例测试，再实现并接入实际调用链。先跑针对性测试，再跑离线回归，核对开关关闭时的行为、额外请求、任务隔离和复用边界。阶段结束执行 P6，按 P7 记录进度。

### P2 实验基础与最小闭环（S0～S1）

- `S0-01～03` 记录版本、输入和评分指纹，在临时副本复评历史基线。按任务 ID 对齐双评分，识别缺题、重复、配置差异与预测复用。质量开关及实际预算进入实验身份，覆盖启动、续跑与试跑导入。
- `S1-01～02` 在 `agents_v2/solver_agent.py` 的既有交互中提取答案形态、目标列、粒度、排序、重复与空值要求，保留题意依据。`scaffold_tool.py` 分离中间计算和最终投影。仅移除明确的辅助列，保护行序、重复、前导零、合法 `NA` 和原始日期语义。
- `S1-03～04` 在 `run_solver_tool.py` 反馈独立统计，由 `zz_agent_v2.py` 在归档前复核最终文件及哈希。覆盖计数与空集合、分组、否定条件、并列、未知字段、视频直写、异常残留和子进程兜底。旧文件不能冒充本次成功。
- 检查结果使用 `pass`、`fail`、`unknown`。证据不足保留 `unknown`，避免强改和循环重试。分别记录结构有效性、约束状态与评分结果，完成凭据只证明产物及来源。

### P3 字段与文档证据（S2）

- `S2-01` 从 `explore_tool.py`、`table_profile.py` 和 `datasource_runtime.py` 查候选字段的原名、含义、类型、样例、基数、单位、时间范围和关联覆盖。保留实体键及选择依据，验证同名异人、多种简称、列换序和行内错配。不得全局指定某个简称字段。
- `S2-02～03` 跟踪 `doc_tools/fanout_struct.py` 的 `record_id`、section、`__src_line` 与 `provenance`，检查 `doc_prepare.py` 和缓存读写能否还原来源。优先核验影响入选、聚合和排名的字段。区分累计与年化、不同时间窗口、初值与核准值、缺失与零。冲突定位至具体记录和短句，缺证据时不静默改值。
- 使用合成多表与文档验证命中、误报、来源失效和冷热缓存一致性。避免默认逐字段请求模型，禁止用本题修正污染共享抽取。

### P4 视频证据与有限修正（S3）

- `S3-01` 检查 `agents_v2/video_result_agent.py` 到 Solver 的证据传递。区分规则、展示数据、混合和未知，保留帧号或时间、候选分歧与覆盖范围。未经核对不以整库替换视频样本，多数投票不能证明完整性。
- `S3-02` 按冲突选择重新投影、局部改 SQL、探查字段、回查原文或关键帧。服务错误走原退避策略。优先用原始证据和独立复算，避免模型自我确认。
- 语义修正启用时默认每题最多两轮，跨 attempt 共享并计入总请求与墙钟预算。无明确冲突、无新增证据、重复结果或预算耗尽即停止。新候选更差时回退到来源明确且结构有效的候选，记录未解决项，不用评分器挑选答案。
- `S3-03` 模拟首次成功、修复成功、重复失败、超时取消、预算耗尽、回退和并发隔离。检查模型路由、共享限流、视频线程、缓存和续跑。保留成功修正与失败回退轨迹。

### P5 对照实验（S4）

- `S4-01` 冻结题集、模型、端点、开关、并发、缓存、调用或费用上限、超时和停止条件。按实际路由预检文本、图像及工具往返。按授权依次推进 6 题冒烟、16 题开发子集和公开 60 题。开发子集已用于诊断，不能用于宣称独立泛化。
- `S4-02～03` B0 全关，B1～B4 依次累加投影、逻辑、字段、文档，B5a 加视频，B5 加修正，B6 单独研究性能。预算有限时优先同条件 B0 与冻结候选组。跳过消融时只报告组合效果。每组独立目录，冷、热缓存分报，保留负面结果。
- 历史基线另见下方复现规则，分布为 36 满分、15 部分分、9 零分，教师参考 75.6387。两轮方向分别为课程 ≥83、≥87，官方 ≥47、≥52 题，零分 ≤7、≤5，覆盖 60/60。只把实际复评结果写作成绩。
- 按题报告涨跌、退化、通过变化、误报、修复与修坏、复用、请求、Token、墙钟及延迟分布。抽查行内对应、排序和单位。默认晋级要求覆盖与双评分不降、零分不增、至少一项质量指标提升，并排除系统性错误。未达标保留失败证据，关闭问题能力后再评估。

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

在 Linux 或 WSL2 中使用 Python 3.12，依赖以 `champion/uv.lock` 为准。以下命令从仓库根目录执行。离线测试使用临时数据和模拟 HTTP；启动预览需要已准备好的公开题单。

```bash
(cd champion && uv sync --frozen --python 3.12)
source scripts/env.sh
bash scripts/test_offline.sh
KDD_ENV_FILE=.env.example bash scripts/run_tasks.sh --dry-run --all
```

更改 DataSpace 官方评测器时，从仓库根目录执行 `(cd DataSpace && python3 -m unittest discover -s evaluation/tests -v)`。更改独立参考基线时，按 [DataSpace 基线说明](DataSpace/baseline/README.md#tests) 安装并运行其测试。

按 [安装与数据准备](docs/SETUP.md) 准备数据、ASR 权重和 FFmpeg。`python scripts/check_environment.py` 检查本地依赖和资产。`scripts/check_model.py`、`scripts/run_model_trial.py` 以及 `run_tasks.sh` 的实际运行会调用模型 API。完成的普通实验通过 `python scripts/evaluate_run.py runs/<实验目录>` 评分，单题调试可用 `--tasks task_44` 限定评分范围。启动、监控和恢复参数见 [运行与断点续跑](docs/加速运行与断点续跑.md)。

## 修改与复现实验

- 模型配置使用本机 `.env` 或 `KDD_ENV_FILE`。默认模板按 `context/video/briefing.mp4` 的有无选择 `ecnu-max` 或 `ecnu-plus`。`MAX_PARALLEL` 控制任务调度，`MODEL_MAX_CONCURRENCY` 控制进程内模型请求预算。修改请求路径时维持同步与异步请求共享预算，以及视频线程继承任务模型的行为。
- 文档缓存应保留输入内容、知识背景、模型、配置和处理代码等身份检查，只复用完整成功的抽取。续跑前核对 `run_manifest.json`、单题 `completion.json` 与 `prediction.csv` 哈希。通过现有续跑入口处理配置变化，保留原始运行和复用记录，避免手改身份或凭据。
- 运行输入使用 `data/input60/` 的题目与上下文。gold 仅供运行退出后的评分使用，保持求解路径与答案路径分离。完成凭据验证产物与来源，正确性以评测结果为准。
- 同时报课程列匹配分（`λ=0.1`，缺失预测计零）和 DataSpace 官方整表通过率。比较实验时固定题集、评分器、代码、模型、并发和缓存策略，并记录历史预测复用。共享 60 题实验的 78.9027 分、40/60 整题通过来自 33 份历史 plus 输出和 27 份 max 补跑。复核历史评分时使用归档副本，保留已提交的预测和评分。
- 将凭据、数据集、gold、权重、缓存、环境和新实验日志留在本机忽略目录。公开归档或报告前检查日志和模型对话中的本机路径、数据片段和鉴权信息。顶层 README、[团队指南](docs/TEAM_GUIDE.md) 和[架构说明](docs/ARCHITECTURE.md) 提供进一步背景。
