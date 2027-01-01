# DataAgent alpha · 控制流与贡献边界

![DataAgent alpha 的求解控制流](figures/alpha-cfg.svg)

图按模块主要贡献者着色，菱形表示实际分支。本人指求解控制与多候选整合负责人。原生模块保留上游归属，图中颜色不表示整个文件只有一位作者。多 Agent 交叉审查用于开发和验收，不会在每道题中再启动一组研发代理。

[定版与原提交](ALPHA_RELEASE.md) · [四题复测](../results/alpha/online4.csv) · [历史 60 题](../results/alpha/offline60.csv)

## 从文档到 Solver

在原抽取流程上增加[请求预留与本地列转换](ADAPTIVE_DOCUMENTS.md)。波次开始先为所有待执行任务分配 Solver 预留。每份文档优先查完整缓存，预算允许才开始结构化，合表后只让剩余复杂列进入模型转换。预算不足时向 Solver 暴露原文行表。分段裁剪与单表覆盖判断默认关闭。

在线新抽取、任务内缓存和共享缓存复用同一条入库路径。`prepare_doc_tables_async` 在可选原文恢复之后把业务投影写入 SQLite，再调用 [doc_profile.profile](../champion/src/data_agent_baseline/data_quality/doc_profile.py)。核对列序、整行及其重复次数，对照原始列与修正列检查缺口，记录主键与转换风险。核查不改写表、缓存或模型生成的转换程序。

默认 `apply` 从同题的所有成功表中选择至多两条建议。`render_solver_hint` 将它们附在文档表描述后，`zz_agent_v2.process_one_task` 通过 `doc_db_hint` 传入 Solver。`audit` 只记报告，`off` 跳过。质量报告不可用时记录 `unavailable`，保留已写入的表。无文档任务的求解入口不变。详见[算法、开关与验收](DOC_PROFILE.md)。

离线 `demo` 直接读取已完成的候选，不重新进入上游。图下方的 `839299a` 投票与视频核验是独立提交记录。四题复测覆盖整合流程，没有逐项开关对照，无法分离提示自身的增益。

## 三方分别完成了什么

| 主要归属 | 可追踪的实现 | 实际作用 |
|---|---|---|
| 冠军方案 | [任务主循环](../champion/src/data_agent_baseline/zz_agent_v2.py)、[Solver](../champion/src/data_agent_baseline/agents_v2/solver_agent.py)、[工具](../champion/src/data_agent_baseline/tools_v2/) | 处理多模态资料，注册数据源，探查、生成并执行逐题查询程序 |
| 上游评测 | [课程列匹配](../champion/src/data_agent_baseline/run_compare_to_gt.py)、[官方整表](../DataSpace/evaluation/evaluate.py) | 分别衡量列匹配和整表通过。项目保留两个评分器 |
| 队友 | [启动与运行管理](../scripts/run_tasks.sh)、[进度](../scripts/live_progress.py)、[数据源核验](../scripts/source_checks.py)、[Refine](../scripts/refine_predictions.py) | ECNU 接入、实验运行管理、日期与证据修正、字段投影、整表投票和视频证据回退。原版以提交 010e67e 为准 |
| 本人 | [整列百分数规则](../champion/src/data_agent_baseline/data_quality/percent.py)、[结构化与转换早停](../champion/src/data_agent_baseline/doc_tools/fanout_struct.py)、[请求预算](../champion/src/data_agent_baseline/tools_v2/model_http.py) | 仅转换口径明确的列，按题预留 Solver 机会。预算不足时保留原值或原文行表 |
| 本人 | [收敛控制](../champion/src/data_agent_baseline/tools_v2/solver_progress.py)、[输出字段约束](../scripts/output_contract.py)、[预处理保真](../champion/src/data_agent_baseline/data_quality/) | 控制重复探查、预算和执行反馈，扩展日期与投影保护。本人新增字段画像、写库核验及质量反馈。整列格式推断、原文恢复另设开关并默认关闭 |
| 本人 | [候选表示和距离](../scripts/selection/consensus.py)、[提前停止](../scripts/selection/stream.py)、[阶段调度](../scripts/selection/online.py) | 按行、列签名判断一致性，只为未决题申请第三份，冻结完整候选和选择依据 |
| 共同 | [统一入口](../scripts/data_agent.py)、[凭据](../champion/src/data_agent_baseline/tools_v2/run_state.py)、[双评分封装](../scripts/evaluate_run.py) | 整合双模型角色路由，将单轮求解、精修与选择串起来，记录输入、执行程序和输出来源 |

## 双模型角色路由

[阶段调度](../scripts/selection/online.py)在每一波固定 `KDD_MODEL_ROUTING=roles`。[任务主循环](../champion/src/data_agent_baseline/zz_agent_v2.py)为同一道题构造推理和执行两个客户端，由[模型工厂](../champion/src/data_agent_baseline/tools_v2/general_tools.py)按调用职责选择模型。题目是否包含视频只影响需要处理的资料。

| 职责 | 实际调用点 | 处理内容 |
|---|---|---|
| 主推理 `ecnu-max` | `build_model()`、`role='vision'` | Solver 制定方案、选择工具与修改查询。模型也处理图像版面与视频结果判定 |
| 主执行 `ecnu-plus` | `build_model_nothink()`、`role='execution'` | 文档与表格相关性判断、分段抽取、列转换代码生成和语音识别提示生成 |
| 本地工具 | `run_solver`、DuckDB、Refine、联合选答 | 运行生成的程序、精修和比较完整候选。精修与选答不增加模型请求 |

[文档结构化](../champion/src/data_agent_baseline/doc_tools/fanout_struct.py)接收两个客户端，实际用 plus 规划、抽取和生成列转换程序。视频预处理同时涉及视觉识别与语音提示，可使用两个角色。两个角色共用并发与请求预算，求解器的 `MODEL_SOLVER_THINKING` 参数独立控制。每个正式阶段核对预览、预检报告和每波运行清单。请求日志中，`solver` 和 `video_result` 必须使用 max，`doc_relevance`、`doc_prepare` 和 `table_relevance` 必须使用 plus。视频预处理检查端点与模型范围。

## 一题的控制流

1. **选择运行方式。** 预览只输出配置。在线阶段固定输入、源码和预算，预检通过后启动单轮求解。离线回放只读取三份已退出归档，不运行其中的 Solver。两条路径共用同一份精修与选答逻辑。
2. **形成候选。** 每波按相同角色分工求解。冠军流程处理文档、视频和结构化资料。Solver 在 DuckDB 中探查数据，通过受限工具修改并运行 solver.py。Lite 在循环中跟踪探查与执行进度。可恢复错误在预算内反馈。不可恢复的阶段失败不缩小评分分母。
3. **核验与精修。** 检查运行身份、预测与完成凭据。按 dates → evidence → projection 精修单份表。中文数字日期、原样保留与辅助列保护属于同一阶段内的增强。图中分色是为了交代来源，没有第二套 Refine。额外 finalize 仅作独立消融。
4. **追加或停止。** 第一份保留为单源基线，第二份返回后比较联合签名。相同则选择第一份。不同才取第三份，按总距离选择中心表。候选不齐时停止验收。不把缺失当成一致。
5. **输出与验收。** 同一份已校验字节供计算签名和写出结果。最终保留原始 CSV 的前导零、重复行和行列顺序。单源、简单投票与联合分支同时冻结，默认输出为 joint。评分器才读取参考答案。历史投票加视频的强基线在独立归因实验中计算，不混入默认选答。

## 核心算法与边界

行签名是整行元组的多重集，保留字段配对和出现次数。列签名先对每列求值多重集，再对这些列求多重集。签名只用于比较。可无歧义解释的数字按十进制规范化，空表保留表头，非空表签名不验证列名语义，行顺序也不参与距离。

两个多重集的距离为 **1 − 交集计数 / 并集计数**，交并分别取逐值最小、最大次数。行距离与列距离等权相加，再按到其余候选的距离和取最小者。同分取更早生成的完整表。

当两份签名相同时，它们之间距离为 0，到第三份的距离相同，记为 d。三份总距离分别为 d、d、2d。提前取首份保持联合选择，即便 d 为 0 也成立。这不保证多数答案正确，也不能证明排序、业务口径或标签含义正确。

## 用对照实验拆解贡献

| 固定预测来源 | 原始 | 队友原版 Refine | 增强后单源 |
|---|---:|---:|---:|
| P15 | 75.7608 / 35 | 83.7498 / 43 | 85.3610 / 46 |
| P17 首轮 | 74.9887 / 37 | 85.0277 / 44 | 84.6665 / 47 |
| P17 复验 | 71.5415 / 35 | 79.9083 / 41 | 79.5278 / 43 |

每格为课程分与官方通过数。用同一批已验证输入分别执行原版与整合版单源逻辑，180 份结果中有 165 份字节相同。增强后的官方通过数依次净增 3、3、2，后两轮课程分下降。这是单源模块对照，不能由此推断 Lite 或模型推理带来的增益。

- 第 402 题体现中文日期规范化的修正价值。第 48 题原版精修通过，增强后退步，视频证据改选第三份才恢复通过。
- 第 322 题单源增强修正后，联合选择又失去通过。相对增强单源，联合新增 33、329、378，失去 140、322。
- 同样的 136 份候选，联合比简单投票高 0.0693 分、少通过 1 题。队友投票加视频核验为 87.1388 分、49 题通过。其提前停止与固定三份的输出在这批题上完全一致，此观察不外推到其他样本。

[复核逐题数据](../results/alpha/offline60.csv) · [运行方式](TEAM_GUIDE.md) · [阶段去留](optimization/HISTORY.md)
