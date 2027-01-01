# 架构与工程决策记录（DECISIONS）

## D-050　alpha 定版与历史成绩分开标记（2027-01-01）

保留 ALPHA-06 已接入的文档处理和预算控制。ALPHA-07 的两道故障题均正常完成，联合选择与单源精修及简单投票持平。保留停止规则，结束在线验证。以 `alpha-final` 交付整合版，`alpha-submission-87.1388` 保留原包源码基点。旧成绩只引用原投票和视频核验方案。运行名称继续使用 alpha。详见[定版说明](../ALPHA_RELEASE.md)。

## D-049　ALPHA-06 在发送前保护求解机会（2027-01-01）

恢复 solver 模式，复用 Lite 预留公式。保留现有入库核查。先验证整列百分数口径，再对剩余转换检查可用额度。低票文档曾有缺表反例，继续关闭弱票降级。新增的局部窗口与单表覆盖策略仅供单独消融。遇到字段语义或调度退化时，分别关闭 KDD_LOCAL_PERCENT 或 KDD_DOC_BUDGET，使用新目录对照。详见[验收记录](../ADAPTIVE_DOCUMENTS.md)。

## D-048　文档质量核查接入 alpha（2027-01-01）

统一入口与单轮入口均默认 `KDD_DOC_PROFILE=apply`。核查在 SQLite 写入后执行，便于验证真实业务投影且兼容缓存。`audit` 保留诊断，`off` 关闭。P20 两个改值开关继续关闭，保持上游抽取、Refine 和整表选择独立。跨模式禁止复用预测或晋级。若提示干扰求解，可切回 `audit` 并另开运行。发布旧成绩时使用单独保留的 `839299a` 成绩包。见[离线验收](../DOC_PROFILE.md)。

## D-047　alpha 恢复双模型角色路由（2027-01-01）

按用户指定分工，alpha 正式入口的所有阶段固定 ecnu-max 主推理、ecnu-plus 主执行。此项取代 D-037 中按题选模型的默认值，保留 Lite、p14、单源 Refine、分歧追加与整表冻结。预检次数、每波预算和晋级条件不变。模型分工不改变供应商 thinking 参数。

单轮脚本在 ECNU 预设下通过 `auto` 得到相同角色，支持显式 `task` 对照和非 ECNU 模型。切换角色需新开目录，历史按题运行不能用来续跑或晋级。线上效果待独立验证。若需回退正式入口，应同时回退路由配置、验收条件与配套测试。

## D-046　统一为 alpha（2027-01-01）

保留冠军求解循环、队友单源精修和自适应联合选答。P24 没有出现由有效对照引起的决策修正，停止上线。P20 保留独立验收。候选选择目录改用功能名，在线阶段检查版本、路径与评分凭据。详见[整合记录](HISTORY.md)。

## D-045　P23 不接入默认求解，不启动付费试验（2027-01-01）

完整行支持的平均增益集中于一道题，多次执行信号只覆盖一个可救题。保留已有多数提前停止作为实验对照。只在出现独立证据、重新登记且通过离线门槛后考虑上线。见 [P23](HISTORY.md)。

## D-044　P22 保留实验入口，不晋级（2026-12-31）

按用户要求回退 GPT 并离线验证。提前停止对既定选择无损，节省也适用于简单投票。联合选择在历史数据上未稳定超过同预算对照，且小集 P15 已双满分。禁止用不同配置历史回放替代在线验证。见 [离线报告](HISTORY.md)。

## D-042　P22 采用独立在线编排入口（2026-12-31）

保留普通 P15 入口。P22 使用同源首份、先二后三、共同候选前缀、实际总 HTTP 和预登记双阶段门槛。三源追加只针对签名分歧。对照严格胜出且保护题和成本合格后才考虑扩量。ECNU 维护期间不切模型，不使用历史预测替代。禁用独立入口即可回退。见 [P22](HISTORY.md)。

## D-041　P21 多来源互证仅作离线诊断（2026-12-31）

历史无复用五源比首源更稳，替换来源和三源结果有波动。联合方法对相对多数未过两档同预算门槛，候选数量为单轮数倍。保持默认单源验收与 P15 配置。禁止将历史答案交给 Solver。停用独立入口即可回退。只有另行授权且固定费用、模型和新运行协议，才评估新候选的实际收益。见 [P21](HISTORY.md)。

## D-040　P20 作为实验入口（2026-12-31）

[七组消融](HISTORY.md)。整列推断仅在声明类型及无冲突格式下启用。逐格恢复可能引入选择性缺失，整列准入在已见数据上全部放弃。两开关均默认 off，证据恢复只建议审计。复用现有抽取、入库、查询、Refine 与评分路径，运行身份隔离。

## D-039　P19 个人模块保持离线（2026-12-31）

只以 [quality_chain](../../scripts/quality_chain/README.md) 验证完成归档。文档原值与修正值可能不同，按来源顺序不适用于所有排序要求。补值和顺序的项目增益集中于一道开发题，直接回填同分。保留 P15 与队友原版 single，不改变在线入口，不自动采用回放副本。

## D-038 保留离线探查与提交对照（2026-12-31）

[审计工具和限制](HISTORY.md)。按手动命令分析已结束运行，保留任务执行凭据和唯一成功轨迹校验，不访问评分或更改答案。未见独立泛化依据，停止通用算法开发，不进入在线主循环。

## D-037 恢复 P15 求解配置，单独控制查询证据与输出规范化（2026-12-29）

两轮 P17 的融合成绩相差 10.1387 分，新增 finalize 只改变首轮已知三题，P15 和复验均无改写。两轮对照无法分离模型路由、提示和在线采样各自的影响。撤销 D-036 的自动联动，复用现有挖掘器、单源 Refine 和 benchmark_replay 入口。保留 Lite 的执行绑定、收敛保护、缓存隔离、完成凭据、双评分和精修产物完整性检查。默认采用 P15 的任务路由和 p14 提示。

- `KDD_SOLVER_PROMPT=p17` 仅试验求解前证据挖掘，无适用证据时使用 p14。
- `--all --refine` 固定选择 single。显式追加 `--with-finalize` 才生成并选择 finalized，保留 raw、single，不看分换答案。原始运行与派生精修分别记录身份。
- `KDD_MODEL_ROUTING=roles` 仅试验角色分工。显式 auto 保留原兼容行为。复现 P17 复验策略需同时选择 roles、p17 和带 finalize 的全量精修，再开新目录。没有新调用授权。

再次考虑默认启用时，应先固定其他变量，单独验证候选在独立样本上的收益和退化。复用历史输出只能检验后处理，无法估计新一次模型求解的分数。

## D-036 P17 全量启用精修时固定追加输出规范化（2026-12-29）

在启动脚本解析环境后按有效提示版本选择。P17 加 `--all --refine` 使用既有 `benchmark_replay.py --compare-only --with-finalize`，输出 raw、single 与 finalized，预先指定 finalized 作为融合结果。未传 `--refine` 不精修，其余版本继续生成原两组。原始预测和历史实验不改动。退出后缺少所选精修评测或汇总时返回失败。P17 单源旧对照仍在 comparison/single，可用于回滚与核对。此次未改变求解、修复规则或评测器。

## D-035 仅在既有单源 Refine 后可选规范输出（2026-12-29）

复用 `output_contract.py` 的粒度判定、受保护列、列角色与多目标检查，在 `refine_predictions.py` 增加 `finalize_with_audit`。在原日期、数据源证据和投影处理完成后，核对现有合计或单列格式。仅接受明确的记录总数、唯一合计、至少两个非重复明细组与精确整数和。没有合计时不补算。金额列要求问题和表头都支持数值语义，全列单位一致、分隔合法，禁止换算、四舍五入和部分改列。单个英文是非问句搭配布尔列才统一 Yes/No，显式格式优先。问法识别与币种显示约定仍有误判风险。

`benchmark_replay.py --with-finalize` 额外输出 `finalized`，对照组为同一首个来源的 `single`。沿用原始完成凭据、独立派生身份和双评分器，单源默认流程不变。关闭时省略该参数。默认不开启，不接入在线求解，不按题选择输出。已知案例同源回放只支持诊断，未见样本或任务明确要求保留单位时需特别关注格式误改风险。

## D-034 只在可复算的差异出现时提供证据（2026-12-29）

增加可选 `KDD_SOLVER_PROMPT=p17`。以题面词项关联字段描述，要求字典明确关联和实际唯一的参考键。只比较两侧均单值且完整的组，报告覆盖和差异，不用重复记录投票。对要求精确匹配的低基数类别报告相近前缀的原值频数。分别触发相关提示，无提示时回到 p14。在完成文档准备后共用本题 DuckDB，只向既有 Solver 给出证据。否定语义、错位的同名键、混合缺值和不同时间属性不能用来强制改答。

全量原始与精修的通过数上升，课程分与耗时退化，保持实验可选，不扩大规则或按题号切换。P15 基准配置为 `KDD_MODEL_ROUTING=task KDD_SOLVER_PROMPT=p14 KDD_JOIN_DIAGNOSTICS=0` 加 Lite。P17-01 模型分工未回退。复现历史代码须使用各自快照。

## D-033 ECNU 按职责路由（2026-12-28）

沿用单一 Solver、共享请求预算和原有工具。ECNU 默认由 ecnu-max 处理主推理和图像，ecnu-plus 处理文档、表格与语音提示等执行任务。角色与供应商 thinking 参数分开配置。用 KDD_MODEL_ROUTING=task 恢复按题路由。模式及生效角色名纳入实验身份，不能跨身份复用结果。

## D-032 以 P15 独立全量快照恢复主线（2026-12-15）

P16 恢复后未达到融合验收目标。按负责人要求，以 P15 启动归档恢复运行代码和测试，不撤销同一提交内较早的 Lite 工作。D-031 不再生效；保留 P16 的提交与实验记录，不能用两轮差值推断单项改动的因果效果。

## D-031 单源 Refine 成为默认提交（2026-12-15）

固定单次运行的日期、源表校验、投影顺序。看板和最终发布复用同一变换与双评分函数，不让评分参与选答。只发布通过来源及哈希检查的结果，部分运行标明仅诊断。原始诊断与单项消融独立保存；排查求解回归用 `compare_runs.py --raw`，不重新标记历史成绩。若规则不兼容，冻结新版本另开目录，不覆盖既有 `final/`。

## D-030 P14-08R 共享中文日期保真、P15 预处理兜底与联合全量验收（2026-12-15）

- **背景**：按 P15 专项要求先完成 P14-08R（解决完整中文日期因仅校验阿拉伯四位年而全部被误拦的共享阻塞），再实施 P15-01～05 离线核查与最小高收益改进，随后跳过 P14-09/P15-06 直接完成一次公开 60 题联合候选全量实验。
- **决策**：
  1. **P14-08R 唯一日历解码校验（`doc_tools/fanout_struct.py`）**：在 `_validate_normalized_value` 新增 `_CN_YEAR_DIGIT_MAP`、`_parse_cn_int`、`_extract_years`、`_extract_full_dates`，按唯一合法公历年月日核对完整中文/阿拉伯日期，拦截非法闰日、年份篡改、纯年月编造确定日及无明确截点的中文区间，R1–R5 五轮留存样例实测 `805/805` 正例全部通过、`88/88` 错转全部拒绝。
  2. **P15-02 严格 schema 数值列去千分位兜底（`doc_tools/fanout_struct.py`）**：在 `apply_column_normalize` 末尾对 schema 明确声明数值语义（且非编号、非显式保留千分位、非含 `'不带单位字符串'` 误伤、整列 100% 匹配严格千分位数字形态）的未归一化列剥除千分位逗号；R5 67 个残余千分位列安全清洗 60 列、保守保留 7 个混单位/文本列。
  3. **P15-01 校正文档选择诊断（`scripts/diagnose_doc_extraction.py`）**：保留只读属性，将 `loguru_run.log` 最终多数投票 `relevant/skipped` 与落库 SQLite、`solver.py` 引用绑定至全部状态的 `evidence`，杜绝 `doc_relevance_allmsg.json` 首轮否票覆盖已抽取落库表（R1–R5 `mis_skipped` 从 36 降至 `0`）。
  4. **P15-03 / P15-04 止损边界**：实证核查视频 `RECOMPUTE`（`task_102`、`task_300`）及 `data/input60` CSV/JSON/SQLite 加载均无新增结构性缺陷证据，不改视频管线与 `datasource_runtime.py`。
  5. **跳过在线配对后的归因边界**：`runs/p15_full_1215_0016_72895`（60/60，退出 0）取得 `raw 75.7608 / 35`、`single 85.3610 / 46`。因联合切换 `p14` 提示与预处理改动且跳过 `P14-09`/`P15-06`，不得把本轮差异归因至单一模块；另观察到 `'NaN' -> value_erased` 阻断同列有效值及 `task_208` 单位后缀仍待后续聚焦解决。
- **回滚方法**：
  - `fanout_struct.py`、`diagnose_doc_extraction.py` 均支持按单文件无损回退；因 `artifact_cache.document_identity` 已纳入 `fanout_struct.py` 哈希，跨版本缓存天然隔离。
  - 提示可通过 `KDD_SOLVER_PROMPT=champion` 或 `p13` 零代码切换，冻结 Refine 与历史运行均未修改。

## D-029 分开验证预处理与求解策略（2026-12-14）

[P15 审计](../../intro-plan/optimize-plan/P15-预处理保真与提分验证.md)不依赖 P14 的在线得分。中文日期误拦影响全部候选，作为 P14-08R 统一修复后重新冻结。其余 P15 变动隔离，固定输入和只读查询确认收益后再选单个候选。原始和派生、课程和官方分别验收。缺值不推定为漏抽，未证实收益时可直接结束专项。

## D-028 P14-R 只校验可证事实（2026-12-14）

日期与编号的转换同时经过试运行和实际写表检查。JOIN 展开只用匹配键频次，聚合或截断时隐藏连接行数。诊断可用 `KDD_JOIN_DIAGNOSTICS=0` 关闭。Solver 输入仅记录摘要，缺失或差异时放弃单因素归因。Refine 与评分器继续冻结。切换提示不能回滚共享标准化改动，需单独还原 `fanout_struct.py` 并重新冻结。

## D-027 P14-02～P14-08 最小候选提示、上游文档漂移防护与关系查询规划边界（2026-12-14）

- **背景**：P14-00/01 完成三轴隔离后，继续按 P14 规划验证最小提示候选、文档标准化原值漂移、只读文档诊断、作用域明确的中性 JOIN 统计以及最终输出边界与离线归因。
- **决策**：
  1. **最小候选提示词 `p14`（P14-02 / P14-06）**：保持 `champion`（9849 字符）与 `p13`（9832 字符）冻结不变，仅允许通过独立环境变量 `KDD_SOLVER_PROMPT=p14`（9963 字符，较 `champion` +114、较 `p13` +131）开启最小关系查询规划候选；`scaffold_tool.py` 保持不改，继续保持单任务循环与静态工具定义。
  2. **上游文档原值保真与千分位兜底（P14-03）**：根因定位显示 R5 `task_389` 的偏移发生在 `fanout_struct.py` Phase 5.5 Normalizer 生成的分支顺序错位（将 `calendar year` 正则置于具体 `month-end` 之前）。在 `_probe_transform` 与 `apply_column_normalize` 引入 `_validate_normalized_value`，拒绝明显月份/季度/超界/前导零篡改并保留原值，存在漂移或 `failed>0` 时阻断写入 `DocumentCache`，并更新 `NORMALIZER_SYSTEM` 与严格 schema 数值千分位兜底。
  3. **只读章节与溯源诊断（P14-04）**：在 `scripts/diagnose_doc_extraction.py` 保留只读口径（禁止自动补抽），区分真实遗漏与自然稀疏可选空章节（`naturally_empty_or_sparse`），并新增 `_check_provenance_alignment` 对 1-based 原文行号进行键一致校验，标记合法多行（`legal_multi_row`）与 `truncated_tail`。
  4. **作用域明确的中性 JOIN 诊断（P14-05）**：在 `tools_v2/explore_tool.py` 保持 `KDD_JOIN_DIAGNOSTICS=0` 时零额外 DuckDB 查询且 `tools` JSON Schema 静态不变；开启时明确标注 `scope`（`full_query` vs `base_tables_unfiltered`，带过滤/聚合/DISTINCT 时不输出误导性无过滤并表行数）、统一 `primary_table="unspecified"`、给出显式 `cardinality` 与 `key_containment` 及耗时长度统计。
  5. **输出边界与多标签离线错误分类（P14-07）**：保持 Refine 全部脚本完全冻结不变；在 `scripts/compare_runs.py` 接受 `p14` 并新增 `classify_prediction_errors`，在不改变评分器的前提下按多种可共存错误类型及评分器冲突归因。
- **回滚方法**：
  - 提示策略：设置 `KDD_SOLVER_PROMPT=champion` 或 `p13`（默认即 `champion`），即可完全回退 `p14` 提示，或仅回滚 `solver_agent.py` / `quality_config.py` / `zz_agent_v2.py` 中的 `p14` 分支。
  - JOIN 诊断：设置 `KDD_JOIN_DIAGNOSTICS=0`（默认即 `0`）即零开销关闭，或单独回滚 `tools_v2/explore_tool.py`。
  - 文档标准化与诊断：可单独按文件回滚 `champion/src/data_agent_baseline/doc_tools/fanout_struct.py`、`scripts/diagnose_doc_extraction.py`、`scripts/compare_runs.py`；由于带漂移拒绝机制，未通过校验的旧缓存在后续隔离空缓存运行中自然不复用。

## D-026 P14 独立验证运行保护、提示和关联证据（2026-12-14）

- R5 原始分低于 78.9027，探索收束未触发。此前提供进度控制器还会选用不同提示，关联诊断也无独立开关，无法从整组得分分辨贡献。
- 保留同一个 Solver 和提交出口。`--lite` 控制运行保护及资源预设，`KDD_SOLVER_PROMPT` 选择 `champion` 或 `p13`，`KDD_JOIN_DIAGNOSTICS` 决定是否执行附加统计。默认 `champion/0` 作为静态参照，保留其已知行序、视图和空值描述问题供对照。`p13/1` 对应 D-025 的策略组合。离线精修另行回放。
- 切换策略使用新目录。版本 `p14-v1` 与旧凭据隔离。比较时显式核对资源、上游数据和策略差异，只有单因素配对才讨论该因素。保留 P13 审计与旧实验，P14 取代原定 P13 在线阶段。

## D-025 P13 减法式修正：回退 Lite 冗余提示重写，保留工程收敛与上游诊断护栏（2026-12-14）

- **依据**：按本轮补充要求对 `CHAMP`（`78.9027`, `40/60`, 11 列错）、`R4`（`78.2777`, `39/60`, 9 列错）与 `R5`（`77.0307`, `33/60`, 15 列错）进行全量及 9 题逐题取证审计（详见 [P13_LITE_VS_CHAMPION_AUDIT.md](P13_LITE_VS_CHAMPION_AUDIT.md)）。核查发现 R5 15 道列数错误中有 11 题严格多于 `CHAMP`（12 题多于 `R4`），如 `task_44(1→4)`、`task_168(1→2)`、`task_362(1→4)`；而 R4 使用原 Champion `_SYSTEM_INSTRUCTION_STATIC` 时反而未出现此类膨胀。
- **决策**：遵循最小必要干预与减法原则，严格区分“在线求解提示”、“工程收敛护栏”与“离线 Refine”：
  1. **回退无明确在线收益的提示与脚手架重写**：`agents_v2/solver_agent.py` 撤销 `_LITE_PROMPT_REPLACEMENTS` 对原 Champion“列选择 + 解题前口径决策”的整段重写，恢复原 Champion 3 类分型与“默认只输出目标列”约束，仅保留 5 处 1 行事实/矛盾修正（DuckDB 视图对齐、`order_sensitive` 行序、`edit_solver` 行快照、`ORDER BY NULLS LAST`、删除重复自检，`lite_chars=9,832 < b0_chars=9,849`）；`tools_v2/scaffold_tool.py` 恢复原 Champion 简洁注释；`zz_agent_v2.py` 删除 `video_rules` 第 5 条；`agents_v2/video_result_agent.py` 恢复原 `STEP1`/`STEP3` 简洁表述。
  2. **保留经过验证的代码级护栏与上游诊断**：保留 `model_http.py`/`general_tools.py` 传输与 ECNU 兼容、`solver_progress.py` 静态工具单点收敛控制、`run_solver_tool.py`/`commit_task_prediction` 执行哈希绑定、只读 `explore_tool.diagnose_join_coverage`、`video_result_agent.run_video_result_async` 确定性 `unit_consistent=False / step2 失败 -> RECOMPUTE` 降级、只读 `scripts/diagnose_doc_extraction.py` 及独立离线 `scripts/refine_predictions.py`。
- **回滚与限制**：本轮纯离线完成，仅减法精简已验证可消除诱导冗余列的提示来源，原始在线分变化必须留待单独授权的在线实验验证，绝不将离线 Refine 提分计入 Lite 原始分。

## D-024 P13 Lite 与 Refine 离线优化、正向投影保护与范围/关联诊断（2026-12-14）

- **依据**：按 [P13 执行方案](../../intro-plan/optimize-plan/Baseline优化修改总方案.md) 与 R5（`baseline_lite_1214_1635_832116`）失分根因（18 题官方未通过中 9 题列数不符、4 题行数不符、5 题关系不符），开展 `P13-01` 至 `P13-06` 离线开发与五轮同源回放验证。
- **决策**：
  1. **P13-01 原位精修 Lite 提示词与脚手架**：仅在 `agents_v2/solver_agent.py` 的 `_LITE_PROMPT_REPLACEMENTS` 与 `tools_v2/scaffold_tool.py` 的 `_render_scaffold` 明确“一行代表什么、最终业务列与中间连接/排序列分离、标量计数单行单列输出”，保持 `_SYSTEM_INSTRUCTION_STATIC` 与 B0 字节完全一致、静态 `tools` 定义与请求数零增加。
  2. **P13-02 集中保护与正向辅助列证据**：在 `scripts/output_contract.py` 剥离纯排序从句后识别输出 ID 语义，新增 `analyze_projection_helpers`（仅凭 `only` 显式目标、`record_id`、排序辅助列、多行唯一常量过滤上下文、及带同简称实体/复合主键碰撞护栏的冗余安全别名等正向证据投影，绝不凭列名/位置/数值唯一性直接删列），由 `scripts/refine_predictions.py` 统一调用；无明确辅助证据的多列宽表与歧义列（如 `task_208`、`task_257`）原样保留并记 `unknown_notes`。
  3. **P13-03 DuckDB 只读关联覆盖诊断**：在 `tools_v2/explore_tool.py` 新增 `diagnose_join_coverage` 接入 `_run_explore`（不改变 `explore_data` 签名或 docstring），对可直接解析的双表等值连接按真实键集合报告未匹配键、NULL 键、重复键展开与未知主表标注；绝不自动改写 SQL 或强制 `LEFT JOIN` / `DISTINCT`。
  4. **P13-04 只读文档锚点与编号差异分类**：在 `scripts/diagnose_doc_extraction.py` 扩展 `记录单元/档案条目/战略单元` 锚点匹配，新增同数字异长/单编辑距变体（`22957` vs `2957`）识别为 `unknown / id_numbering_mismatch_or_variant`，并只读记录 `cache_source.json` 冷/热来源；修正 R4 `task_257` 误报漏抽，禁止任何自动补抽。
  5. **P13-05 视频角色分工与单位不一致确定性降级**：在 `video_result_agent.py`（`STEP1`/`STEP3`）与 `zz_agent_v2.py`（`video_rules` 第 5 条）明确区分筛选规则/局部示例/完整答案/范围未知，并在 `run_video_result_async` 对未可靠换算的 `unit_consistent=False` 与 `step2` 异常强制降级 `RECOMPUTE`，严禁仅由示例直写或覆盖已执行 SQL 候选。
- **回滚条件**：每项改动均局限在单一职责模块（在线提示、`output_contract`/`refine_predictions`、只读 `diagnose_join_coverage`、只读 `diagnose_doc_extraction`、`video_result_agent`），各自独立可撤销；保持 `--b0` 与 `--refine` 严格正交。

## D-023 P13 移除旧在线 B5（2026-12-14）

R4 唯一修正将满分候选改错。R5 Lite 正常交付 60 题，尚无同条件证据支持继续维护六开关。撤销 D-022 中保留旧启动路径的决定。历史记录仅供追溯，旧预测仍可离线回放。

仅保留 Lite 和 B0。旧开关与非零修正额度报错。离线列语义迁至 `scripts/output_contract.py`，单独纳入派生指纹。沿用同一任务循环，Lite 绑定本次脚本与结果哈希。后续只接收可独立撤销、可解释且有反例保护的改动。

## D-022 P12 架构减法、`lite` 静态工具收敛与离线全链验收（2026-12-14）

- **依据**：按 [Baseline优化修改总方案](../../intro-plan/optimize-plan/Baseline优化修改总方案.md) 与 Codex 独立补充审查意见完成 L1–L6 离线开发与验收。
- **决策**：
  1. **L1 主控精简与旧逻辑隔离**：在 `quality_config.py`（策略版本 `p12-v1`）与 `run_tasks.sh --lite` 新增与旧特性及非零 `KDD_REPAIR_LIMIT` 互斥的 `lite` 模式；将旧 B5 契约、字段、文档、视频范围与修正逻辑完整抽入惰性加载的 `tools_v2/legacy_b5_policy.py`；`lite` 提交仅走 `run_state.validate_prediction_structural`（标记 `structural_pass`/`structural_fail`，允许 0 行与 0 计数），经独立子进程验证未加载重型验证/修正模块且重型调用为 0；清理 10 个零调用死文件（生产代码净减 4,371 行，`process_one_task` 从 879 行缩至 701 行），同时保留 B0 与旧 `--b5` 完整兼容。
  2. **L2 静态工具定义 + 单一执行前收束闸门**：移除 `Tool(..., prepare=...)` 动态隐藏路径，通过 `httpx.MockTransport` 验证正常、收束、恢复三阶段发送给模型的序列化 `tools` 列表、顺序与 JSON Schema 指纹完全一致（不保证线上缓存命中率不下降，实际命中留待 L7 实测）；`tools_v2/solver_progress.py` 按 R1–R4 轨迹校准预留额度（`min(14, max(4, round(cap*0.2)))`），仅在 `explore_data` 执行前通过 `acquire_explore_slot()` 原子判定/扣减，`after_model_request` 仅计模型轮与批量工具数、`before_model_request` 在全部工具执行完毕后结算无进展轮次并实施有界早停，缺表/缺列报错在余量充足时原子授予 1 次定向恢复。
  3. **L3 提示词原位冲突修正与无损提交**：保留 `_SYSTEM_INSTRUCTION_STATIC` 供 B0/旧 B5 字节级复现；通过 `build_solver_system_instruction(..., lite_mode=True)` 原位替换冲突（删除“最终评分忽略列名和行顺序”“排序时务必要排除掉null值”“每次编辑前必须先 read_solver”及重复自检，9,862 → 9,426 字符），并在 `run_solver` 对仅输出 `record_id` 且题面未要求时给非阻塞提醒（不按列名拒收、不改原值）。
  4. **L4 独立后处理护栏与 L5 只读文档诊断**：`scripts/refine_predictions.py`（`p12`）将原文日期保护前置、区分合法纯数字简称与表头错位、收紧业务 `mode` 匹配并显式区分通用规则与金融领域规则，R1–R4 五组回放均 `0` 退化；新增只读 `scripts/diagnose_doc_extraction.py` 对齐源记录、分段、DB 与 provenance（缺 provenance 严格记为 `insufficient_provenance`）。
- **状态**：已完成 L1–L6 全部离线验收，停在 L7 前等待在线授权。

## D-021 P12 优先精简 B5，复用团队基线（2026-12-14）

R4 唯一语义修正导致退化，另有无执行耗尽。采用[单一求解路径](../../intro-plan/optimize-plan/Baseline优化修改总方案.md)，旧 B5 保持可复现，轻量候选不调用重型语义复算和修正。保留执行反馈与独立离线精修。队友结果用于历史参照，不追加 B0 或多路投票。若新路径破坏现有行为，回退对应提取并保留反例。此项为设计决策，替代历史记录里的下一轮建议。

## D-020：P11 夜间两轮零请求离线迭代与安全停在线决策（2026-12-14）
- **日期**：2026-12-14
- **依据**　第四轮 B5 全量 `runs/baseline_1214_0341_626725` 退出码为 `1`（`59/60`，缺 `task_129`）。按当时的 P11 指令停止新增在线调用，转入两轮零请求离线验证。
- **决策**：
  1. **Iter 1（`scripts/refine_predictions.py`）**：在 `security_map()` 中跳过表头错位且超半数为纯数字代码的 `short` 列并过滤单行纯数字代码，修复如 `公募基金行业投资.csv` 污染 `ChiNameAbbr -> SecuAbbr` 映射导致的唯一简称冲突丢弃；同时将 `evidence_with_audit` 扩展至无显式 `中文简称`/`代码`/`基金公司`/`基金经理`/`全称` 请求的中文基金表，并在 `projection_with_audit` 中为 `哪种.+均值最[大小]` 补充 `.*mode` 匹配。
  2. **Iter 2（`scripts/refine_predictions.py`）**：新增 `_parse_cn_numeral_date`（`datetime.date` 严格校验）至 `dates_with_audit()`，仅对日期列先将合法中文大写公历日期转为 ISO `YYYY-MM-DD`，再执行原有午夜时间戳归一化。
  3. 保持 `REFINEMENT_POLICY_VERSION = 'p10.1'`、`champion/`、`DataSpace/` 与冻结实验结果完全不变；全部修改以 `R1～R4` 四轮全量（240 题次）同源离线回放验证 `0 退化` 后保留，快照与完整日志存 `runs/baseline_1214_0341_626725/night_review/`。
- **回滚条件**：已完整保存 `night_review/snapshots/iter{1,2}/` 改前副本及 SHA256，可按轮次无损恢复至夜间初始态。

## D-019 P10.1 路由、保真与回放核验（2026-12-14）

- 根据华东师大开发者平台《模型介绍》所列 Qwen4-35B-A3B 和历史响应，为 `ecnu-plus` 增加精确返回名 `qwen4-35b-a3b`。保留 `qwen4` 和 `ecnu-max` 的 `deepseek-flash`，禁止前缀匹配。预检两步同名，监控逐请求核对。
- 求解器注释和题面受保护字段冲突时保留原表并记 `unknown`。注册地缺失时仅对明确限定已知注册地且档案无矛盾的样本分组。
- 运行、续跑、正式比较与派生共用 `read_verified_prediction`。启用质量开关时拒绝缺失、被改或过期的验证报告。派生身份版本 `p10.1`、模式版本 3，纳入每一来源的逐题预测摘要，缺题以 null 占位。回放核对跨组来源一致和评分快照与生成结果一致。

## D-018：P10 多方案融合重构、共享输出契约与派生身份绑定（2026-12-14）
- **日期**：2026-12-14
- **依据**：合入队友分支 `732d510` 后存在两套独立输出投影规则冲突（已复现“列出基金简称和基金中文简称”误删 `ChiNameAbbr`、“Which funds performed best? Return fund names plus annual returns.”误删 `annual_return`）、`output_contract` 将 `maximum and minimum` 误判为 `ranked_list/top_n=1`、以及离线派生结果缺少规则/共享依赖/源运行身份绑定等问题。
- **决策**：
  1. 在 `champion/src/data_agent_baseline/tools_v2/output_contract.py` 维护单一输出语义真相源（`normalize_column_token`、`is_technical_aux_column`、`column_semantic_role`、`requested_column_semantics`、`question_requests_multiple_outputs`、`protected_column_indices` 及配对极值非 `top_n=1` 修复），由在线 `output_finalize.py` 与离线 `scripts/refine_predictions.py` 单向复用（严禁 `champion` 反向导入 `scripts`）。
  2. 硬化 `scripts/source_checks.py` 与 `scripts/refine_predictions.py`：任何来源缺失、歧义或不完整映射均保持原表不变并记入 `unknown_notes`，扩展 `latest_period` 支持中英文资产负债表列名、扩展 `evidence` 安全查表覆盖 `ChiName`/`基金中文名称` 唯一简称映射。
  3. 在 `refine_predictions.py` 与 `benchmark_replay.py` 中建立 `REFINEMENT_POLICY_VERSION='p10-v1'` 与 `derived_identity_sha256`（绑定离线脚本、共享依赖哈希、阶段顺序及源运行身份），并在 `summary.json` 绑定双评分器指纹、源退出码与全量分布指标；保持 `KDD_QUALITY_FEATURES` 与 `--refine` 严格正交。
  4. 统一 README、ARCHITECTURE、TEAM_GUIDE、S4 协议与 P9 为唯一当前实验流程（离线验收 → 新密钥双路预检 → B5 定向 14 题 → 独立 B5 公开 60 题 → 原始 B5 双评分 → 同源离线五组后处理消融）。
- **回滚条件**：保持 `KDD_QUALITY_FEATURES=""` 且不传 `--refine` 即完全回退原 B0；在线与离线可独立开关。

## D-017：合并队友分支 `public60-refinement-20261212` 并启用第四轮通用修复杂合体（2026-12-14）
- **日期**：2026-12-14
- **依据**：远程仓库 `origin` 仅存在 `main`（`bb50d52`）与队友分支 `public60-refinement-20261212`（`732d510`）。核查确认双方在底层 ECNU `strict` 400 修复与并发/缓存基础设施重合，但核心优化“上游认知/证据链/容错 B5”与“下游确定性三步后处理 `--refine`”完全互补。
- **决策**：
  1. 在保留本机全部 S0～S3、A1～A3、C1～C4、D1～D4 及第四轮 5 项通用修复的基础上，无损合入队友分支 4 个新脚本（`scripts/refine_predictions.py`、`scripts/source_checks.py`、`scripts/benchmark_replay.py`、`scripts/test_refinement.py`）并合并 5 个重叠文件（`general_tools.py`、`test_ecnu_routing.py`、`run_tasks.sh`、`test_offline.sh`、`README.md`），不擅自 `git commit`/`push`。
  2. 保持第四轮通用修复（传输层 `ConnectError` 指数退避重试、`how many <unit>` 测量类排除 `scalar_count`、纯数值格式防逗号/单位污染、实体名单/极值投影与反死循环提示），同时通过 `run_tasks.sh --refine --all` 与 `benchmark_replay.py` 保留“原始 B5”与“B5 + --refine”同批零方差双评对照（并单独记录含特例/日期规整在内的拆分贡献与泛化边界）。

## D-016：第四轮误修防护与传输重试（2026-12-14）

仅凭 SQL 引用或知识库中的字段偏好无法证明展示字段错误。明确的展示角色与实际表头冲突才触发字段改写，较高覆盖率候选仍保留。CSV 哈希未变或硬冲突数未下降时恢复原预测、求解代码和投影来源。记录各轮候选供退出后复评。探查提醒保留查询结果。HTTP 传输与 429 退避由项目统一管理，模型 SDK 不叠加重试。退避时释放并发槽位，实际效果留待在线验收。

## D-015：第二轮全量收敛性修复与单题墙钟调整（2026-12-13）
- **日期**：2026-12-13
- **依据**：第一轮 60 题 B5（`runs/baseline_20261213_024810_137854`）暴露 `task_102` `queries[-1]` 崩溃、8 题冷缓存 `doc_prepare` 超过 2400s、`task_269` `"number of shares"` 误触发 `scalar_count_shape` 修正、`task_267` 通用词 `"name"` 误触 `field_selection_mismatch`，以及大量 `unknown` 消歧/文档提示噪声。
- **决策**：
  1. 增加空 `queries` 保护（返回 `no_literal_run_sql_query`）、`_live_stats_provider` 异常隔离及 `run_bounded_repair_loop` 候选保留保护；
  2. 收紧 `output_contract.py` 英文计数判定并补全 `"to each"` 与中文 `"总共有几次"` 识别；
  3. 对 `field_disambiguation.py` 按 `table_relevance` 相关表裁剪、简介列归 `text`、通用英文列名要求引号/反引号、高覆盖率字段保护及 `unknown` 静音；`doc_evidence.py` 只透出确认或诊断冲突；
  4. 将全量在线 `KDD_TASK_WALL_SECONDS` 放宽至 `5400` 秒，避免复杂冷文档抽取被截断。第二轮 60 题（`runs/baseline_20261213_141031_356085`）达成 `60/60` 覆盖与 `72.8583 / 100`（`+13.231`）。

## D-014：D7 失败后的兼容与核验（2026-12-13）

仅对 ECNU 的 OpenAI profile 关闭 strict 工具声明，保留工具集、其他服务配置和原有传输重试。以真实 Solver 经 SDK 序列化后的请求作为离线验收依据。明确的混合 strict 错误停止当前题的重复尝试。区分 Solver 消息统计和实际 HTTP 发送数。

文档核验按题面年限、列名、原文数值和分句定位。未关联记录不参与硬修正。实体名单提示受 projection 门控，显式要求的多列保留。原始数据缺失时允许同一实体的独立佐证。旧故障组不参与新对照。

## D-013b：预检沿用 Solver 的自动工具选择（2026-12-13）

采用离线截获的 `tool_choice=auto`，以系统指令明确工具往返。ECNU 通用对话文档展示了工具调用，未明确说明强制选择参数的支持范围。第一步仍要求 `tool_calls`，第二步仍要求 `stop` 和正确令牌。诊断不改变准入结论。D6 失败记录与单次标记保留。

## D-013a：首轮以组合效果决定晋级（2026-12-13，历史策略）

先比较新代码 B0 和 B5，暂缓逐项消融及性能调优。两组使用独立空缓存、相同题集、并发及预算。6 题检查流程，16 题检查退化和保护题，再冻结候选做 60 题双评分。只报告组合变化。复杂筛选保留 `unknown`，待真实样本揭示主要损失后再扩展规则。AGY 联调独立推进。（注：2026-12-14 起已由 S4 协议与 P9 统一流程替代。）

## D-013：负责人确认 ECNU 模型别名并解除阶段预算紧上限（2026-12-13）
- **日期**：2026-12-13
- **依据**：`D6-R1` 实测（`model-check-20261213_003916_493585_c3070e.json`）两路工具往返均获 `capability_status=PASS` 且步骤路由一致（`ecnu-plus -> qwen4`、`ecnu-max -> deepseek-flash`）。项目负责人已明确“认可并授权 不设明显预算上限 继续实验”。
- **决策**　在 [scripts/check_model.py](../../scripts/check_model.py) 的 `DEFAULT_CONFIRMED_MODEL_ALIASES` 中正式登记 `ecnu-plus: ('qwen4',)` 与 `ecnu-max: ('deepseek-flash',)`（未登记的其余模型名、前缀变体或前后步不一致仍严格 `BLOCKED`）。当时在线实验启用 `KDD_MAX_STAGE_REQUESTS=0` 与 `KDD_TASK_WALL_SECONDS=""`（保留 `KDD_SOLVER_REQUEST_LIMIT=80` 防单题死循环与外层 `KDD_RUN_TIMEOUT` 安全超时），并继续逐阶段按 `D7 -> 验收 -> D8 -> 验收 -> D9` 顺序推进及记录真实请求/Token 消耗。

## D-001：统一采用 `KDD_QUALITY_FEATURES` 控制新能力且默认全关
- **日期**：2026-12-12
- **决策**：使用 `KDD_QUALITY_FEATURES`（`projection,logic,fields,document,video,repair`）与 `KDD_REPAIR_LIMIT` 控制质量增强开关；默认全关（空串），保持原有 `B0` 提示词、工具列表与请求行为兼容。
- **回滚条件**：设置 `KDD_QUALITY_FEATURES=""` 即立即回退基线兼容路径。

## D-002：严格隔离答案路径与通用性约束
- **日期**：2026-12-12
- **决策**：禁止按题号、文件哈希或特定公开题分支求解；禁止推理阶段读取 `gold.csv` 或 `evaluation/configs/`；禁止用评分器挑选修正候选。

## D-003：三层验证分离、列条件绑定与三态 `pass` / `fail` / `unknown`（T1 / C1 更新）
- **日期**：2026-12-12
- **决策**：将 `csv_valid`（结构）、`query_output_consistency`（SQL 执行自洽）和 `scope_proven`（独立题意范围证明）分离。仅当 SQL 列名/运算符/阈值与题面、知识独立绑定且未遗漏题面明确过滤条件，同时无多表连接/`OR`/复杂子查询/多 `run_sql`/分支/Python 后处理时才设 `scope_proven=True`；列替换或条件遗漏一律降级为 `unknown`，避免假 `pass` 与误触发修正。

## D-004：缓存与运行身份及预算策略隔离（T3 / C2 / C3 更新）
- **日期**：2026-12-12
- **决策**：`KDD_SOLVER_REQUEST_LIMIT`、`KDD_MAX_STAGE_REQUESTS`、`KDD_TASK_WALL_SECONDS`、`KDD_RUN_TIMEOUT`（通过 `resolve_run_timeout` 规范化处理空值）与双评分器指纹纳入 `run_identity`；`KDD_TASK_WALL_SECONDS` 自任务预处理前开始计时并约束全部异步阶段与修正循环，外层 `timeout $KDD_RUN_TIMEOUT` 兜底不可异步取消的同步调用。

## D-005：确定性本地规则 + 全轮耦合异常回退（T2 更新）
- **日期**：2026-12-12
- **决策**：`repair_controller.py` 对执行器、统计复算、外部证据核验与验证全链路实行统一异常/取消/墙钟超时保护，回退时原子恢复 `prediction.csv` 与伴随 `solver.py`，避免文件字节 hash 变化单独伪造 `new_evidence`。

## D-006：严格正式实验可比与评分防过期绑定（T4 / C4 更新）
- **日期**：2026-12-12
- **决策**：`evaluate_run.py` 记录 `prediction_hashes` 与 `predictions_sha256`；`compare_runs.py` 强制要求独立运行目录、公开 60 题全齐、完整身份与必填配置、双规范评分器 SHA256、`evaluation.json` 内嵌指纹及每题现存预测文件哈希一致、零复用，否则强制标为 `diagnostic_only`。

## D-007：三层统一配置优先级（T5 更新）
- **日期**：2026-12-12
- **决策**：`scripts/env.sh` 不再导出可能与终端传参冲突的回落默认值；由 `tools_v2/runtime_config.py` 在 `check_model.py`、`run_tasks.sh` 与 `resume_current_run.py` 中统一实施 `显式环境变量 > KDD_ENV_FILE/.env > 兜底默认值`。

## D-008：文档投影内部溯源与多维视频范围核查（T7 更新）
- **日期**：2026-12-12
- **决策**：`output_finalize.py` 在投影移除 `record_id` 前写入隔离文件 `workdir/.projection_provenance.json`；视频校验覆盖实体不相交、时间窗口冲突、整库聚合与未知范围合法明细保护。

## D-009：预检传输层零重定向/零重试与失败立即中止（A1 / A2）
- **日期**：2026-12-12
- **决策**：`scripts/check_model.py` 强制 `allow_redirects=False`、`Retry(total=0)`、`TooManyRedirects` 拦截、`_PreflightBudget(total_limit=4, per_capability_limit=2)`、ECNU HTTPS 白名单校验及文本失败即跳过多模态；每次运行独立写入 `docs/optimization/preflight_reports/model-check-<ts>.json` 并原子更新 `docs/model-check.json`，路由模型名不一致时标注 `route_status='unverified'`。

## D-010：逐步路由验证、能力/准入分离与候选别名策略（D1 / D2 / D4.1）
- **日期**：2026-12-12
- **决策**：`scripts/check_model.py` 按 step1/step2 分别记录响应模型与路由状态，禁止第二步响应覆盖第一步错误或缺失；分离 `capability_status`、`route_status`（`verified_exact` / `verified_alias` / `unverified` / `missing` / `inconsistent`）与 `admission_status`（`PASS` / `BLOCKED` / `FAIL`），仅 `admission_status == 'PASS'` 时退出码为 0。`ecnu-plus -> qwen4` 与 `ecnu-max -> deepseek-flash` 仅记录为与官方底层系列相符的候选映射，未获确认前准入保持 `BLOCKED`。视觉探针改用 128×128 RGB（`RED`/`GREEN`/`BLUE`）并输出结构化脱敏诊断字段；独立预检报告采用微秒+随机后缀文件名防止同秒覆盖。
- **兼容性变化说明**：此前旧测试允许能力 PASS 但 `route_status='unverified'` 时整体返回 `status='PASS'`；D1 起该场景将 `capability_status='PASS'` 与 `admission_status='BLOCKED'`、`status='BLOCKED'` 分离并非零退出，以防未确认路由进入正式实验。

## D-011：最小规范化谓词验证与 NULL 否定语义保守降级（D3）
- **日期**：2026-12-12
- **决策**：`tools_v2/output_validate.py` 与 `output_contract.py` 引入 `NormalizedPredicate` 对齐题面/知识与 SQL `WHERE`（覆盖数值比较、字符串 `=`/`!=`/`<>`/`is not`、括号内 `OR` 检测、连接词一致性与同列多阈值），并显式区分否定筛选下表内 `unknown_count > 0` 与 `COALESCE` 泄漏：`COALESCE` 混入未知值判硬冲突 `fail`，表内含未知值但题面未明确 NULL 策略、或出现混合逻辑/`OR` 改 `AND`/题面与知识冲突时统一保守降级 `unknown` 且不触发自动修正；非标量查询若 `scope_proven=False` 通过 `query_scope_corroboration` 置为 `unknown`。

## D-012：双评分前冻结输入快照与漂移拒绝发布（D4.2）
- **日期**：2026-12-12
- **决策**：`scripts/evaluate_run.py` 在临时目录创建预测文件字节快照供两套原始评分器读取并据此计算 `prediction_hashes` 与 `predictions_sha256`；写入 `evaluation.json` 前复核原始预测文件未被修改或删除，发现漂移立即中止并拒绝发布虚假结果。

