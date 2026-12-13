# 架构与工程决策记录（DECISIONS）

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
- **决策**：在 [scripts/check_model.py](scripts/check_model.py) 的 `DEFAULT_CONFIRMED_MODEL_ALIASES` 中正式登记 `ecnu-plus: ('qwen4',)` 与 `ecnu-max: ('deepseek-flash',)`（未登记的其余模型名、前缀变体或前后步不一致仍严格 `BLOCKED`）。在线实验启用 `KDD_MAX_STAGE_REQUESTS=0` 与 `KDD_TASK_WALL_SECONDS=""`（保留 `KDD_SOLVER_REQUEST_LIMIT=80` 防单题死循环与外层 `KDD_RUN_TIMEOUT` 安全超时），并继续逐阶段按 `D7 -> 验收 -> D8 -> 验收 -> D9` 顺序推进及记录真实请求/Token 消耗。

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

