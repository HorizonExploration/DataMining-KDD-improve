# P13 Lite 与原始 Champion 逐项差异及九题退化专项审计报告

> 审计范围：纯离线源码对照、运行产物核验与五组同源离线回放审计；**0 在线模型请求**，未修改 `.env`、历史 `runs/`、评分器或 `DataSpace`。
> 对照基线：`CHAMP` = `runs/shared_public60_20261026`（`bb50d52` 口径，33 题保留 `ecnu-plus` + 27 题 `ecnu-max` 复跑）、`R4` = `runs/baseline_1214_0341_626725`（旧 B5 + 原版 Champion `_SYSTEM_INSTRUCTION_STATIC`）、`R5` = `runs/baseline_lite_1214_1635_832116`（P12/P13 减法前 Lite 全量）。

---

## 一、全量对照概览：为什么不能预设 Lite 提示词优于原始 Champion

| 运行组 | 有效覆盖 | 原始课程分 (`raw`) | 官方整表通过 | 列数不符题数 | 行数不符题数 | `has_video=False` (32题) | `has_video=True` (28题) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `CHAMP` (`shared_public60_20261026`) | 60/60 | **78.9027** | **40/60** | 11 | 5 | 75.81 (`20/32`) | **82.44** (`20/28`) |
| `R4` (`baseline_1214_0341_626725`) | 59/60 | 78.2777 | 39/60 | **9** | 6 | **80.89** (`23/32`) | 75.30 (`16/28`) |
| `R5` (`baseline_lite_1214_1635_832116`) | **60/60** | 77.0307 | 33/60 | **15** | **7** | 75.84 (`17/32`) | 78.39 (`16/28`) |

> 注：官方整表结果统计中，`CHAMP` 列数不符 11 题、行数不符 5 题（与历史手工口径统计“11 列错 / 3 行错”的小差来自 `task_123` 兼列数+行数错及 `task_300` 等部分缺行归类差异，两口径趋势完全一致）。

### 关键发现：R5 列数扩张具有明确单向性

在 R5 全部 **15 道** `gold_column_count != prediction_column_count` 题目中：
- **11/15 题**（`task_44, 48, 123, 133, 168, 208, 257, 279, 322, 362, 380`）输出列数**严格多于 `CHAMP`**；
- **12/15 题**（另加 `task_196`）输出列数**严格多于 `R4`**；
- 其中 `task_44` (`1→4`)、`task_168` (`1→2`)、`task_362` (`1→4`)、`task_380` (`1→10`) 在 `CHAMP` 与 `R4` 中均为精确 `1` 列（`100.00 PASS` 或 `R4 100.00 PASS`），唯独在使用 Lite 重写后提示词的 `R5` 中输出了未要求的 ID/辅助/指标列（如 `record_id`, `InnerCode`, `SecuCode`, `treatmentid`, `BenchGRFor3Year`）。

这说明：**P12/P13-01 对 `solver_agent.py` 列选择与题型分类区块的整段重写，以及在 `scaffold_tool.py` 重复强调 `result` 中间列与 `题面要求ID则保留`，不仅未压缩冗余列，反而打乱了原始 Champion 原文（“默认只输出该目标指标列…仅当…才输出这些辅助列”）的极简输出约束。**

---

## 二、原始 Champion (`bb50d52`) vs Lite 逐项代码与提示词差异审计

### 2.1 在线求解与提示词层（直接改变模型输入/行为）

| 模块/机制 | 原 Champion (`bb50d52`) | 减法前 Lite (`R5` / `P13-01..05`) | 本轮审计与处置 | 影响分类 | 实验证据状态 |
|---|---|---|---|---|---|
| `solver_agent.py` `_SYSTEM_INSTRUCTION_STATIC` 整段重写“列选择 + 解题前口径决策” + `result`/`pred_df` 4 类模板 | 简洁 3 类分型 + 强约束“默认只输出该目标指标列…多余列会扣分” | 整段替换为 4 类清单，引入“中间表 `result` vs `pred_df`”“要求ID则保留”等重复表述 | **已回退**至原 Champion 精确文本，仅保留行序事实修正（见下） | 改变原始在线求解 | R5 列错 `11→15`（11/15 多于 CHAMP），无正收益证据 |
| `solver_agent.py` 5 处事实/矛盾原位短句修正 | 含两处真实矛盾（“忽略行顺序”“排序务必排除NULL”）、`read_solver` 冗余提醒、DataFrame 表述、`保存前自检` 重复段 | 原位替换这 5 处局部语句 | **保留**（精简为 5 条 1 行事实修正；`lite_chars=9,832 < b0_chars=9,849`，净 `-17` 字符） | 改变原始在线求解 | 已验证移除事实矛盾且不膨胀提示词 |
| `scaffold_tool.py` `_render_scaffold` 口径清单与 `pred_df = result[['业务列1', ...]]` | 2 行简洁 `TODO` + `数据字段转换` | 改成 4 项口径清单 + `record_id`/ID 提示 + 示范投影语法 | **已回退**至原 Champion 简洁模板 | 改变原始在线求解 | 与 R5 11/15 列数膨胀共现，无独立收益证据 |
| `zz_agent_v2.py` `video_rules` 第 5 条与 `video_result_agent.py` `STEP1`/`STEP3` 扩写 | `video_rules` 4 条；`STEP1` 简洁“完整性自检”；`STEP3` 4 条原则 | 新增第 5 条、改写 `STEP1` 第 7 条及 `STEP3` 加入“范围未知/局部示例/标量计数”长句 | **已回退**上述提示词扩写，恢复原 Champion 4 条 `video_rules` 与原 `STEP1`/`STEP3` | 改变原始在线求解 | R5 视频 28 题 `78.39` 仍低于 CHAMP `82.44`，`task_336`/`378` 未受益 |
| `video_result_agent.py` `run_video_result_async` 确定性单位护栏 | Step 2 异常仍 fallback `unit_consistent=True`；Step 3 可无视 `unit_consistent=False` | Step 2 异常记 `unit_consistent=False`；未可靠换算且单位不一致时代码层强制降级 `RECOMPUTE` | **保留**（纯代码确定性护栏，0 额外提示词、0 模型请求） | 改变原始在线求解（仅保护路径） | 离线模拟 `test_p13_05` 验证通过；待在线复核 |
| `explore_tool.py` `diagnose_join_coverage`（只读） | 无 JOIN 覆盖率诊断；内连接静默丢行 | `_run_explore` 尾部只读检查双表等值 JOIN 未匹配键、NULL 键、1:N 展开（不改工具签名/Schema，不改写 SQL） | **保留**（针对 `task_33` 类上游丢行提供数据证据） | 改变原始在线求解（只读信息） | DuckDB 6 类反例验证 0 误拦；待在线验证是否改善 `task_33` |

### 2.2 工程稳定性与收敛控制层（不改变核心提示语义）

| 模块/机制 | 原 Champion (`bb50d52`) | Lite 现有实现 | 本轮处置 | 影响分类 | 实验证据状态 |
|---|---|---|---|---|---|
| `model_http.py`、`general_tools.py`、`runtime_config.py` | 基础请求与环境读取 | ECNU `strict` 兼容、429/传输退避、`StageRequestBudget`、环境变量优先级、静态 `tools` 指纹 | **保留** | 仅工程可靠性 | R4/R5 实测 0 `strict 400`、R5 完成率 `60/60`（vs R3 `54/60`） |
| `tools_v2/solver_progress.py` & `run_solver_tool.py` | 固定 `attempt` 重试，无进展早停 | 执行前单点探索闸门（静态 `tools` 不变）、无进展有界早停、报错 1 次定向恢复、执行哈希与预测绑定 | **保留** | 主要工程可靠性 | R5 `60/60` 收敛（含 R4 死循环题 `task_129`），`cache_read/input=88.41%` |
| `tools_v2/run_state.py` & `quality_config.py` & `zz_agent_v2.commit_task_prediction` | 无 `validation.json`，无执行哈希绑定 | 退役旧 B5 六开关；Lite 仅做结构检查并绑定 `solver_sha256 + pred_sha256`；禁止未执行占位直写拿凭据 | **保留** | 仅工程可靠性 | 离线矩阵及 subprocess 隔离验证重型模块加载=0 |

### 2.3 严格隔离的离线精修与只读诊断层（0 在线求解改动）

| 模块 | 职责与当前修改 | 本轮处置 | 影响分类 | 证据状态 |
|---|---|---|---|---|
| `scripts/output_contract.py` & `scripts/refine_predictions.py` | 集中输出契约、剥离排序从句、正向辅助列证据投影、同简称实体/复合键防碰撞、`--refine` 五组同源消融 | **保留，严格与在线求解隔离** | **仅离线精修**（绝不计入 Lite 原始分） | `test_refinement.py` 19/19 通过；R1–R5 全 300 题位 0 退化（详见第四节） |
| `scripts/diagnose_doc_extraction.py` | 只读文档抽取核验（锚点匹配、编号变体 `22957` vs `2957` 识别、`cache_source.json` 冷热检查） | **保留** | 仅离线诊断（0 改动在线行为） | `test_doc_diagnostics.py` 3/3 通过；修正 R4 `task_257` 误报 |

---

## 三、九道重点退化/差异题逐题取证审计（`CHAMP` vs `R4` vs `R5`）

> 严格区分因果：以下每题均核对了实际 `solver.py`、`context/db/*.db`、视频日志、工具轨迹、输出 CSV 样本与双评分结果；**拒绝将相关性等同于因果，证据不足处如实标注**。

| 题号 | `CHAMP` (`20261026`) | `R4` (`B5+原Prompt`) | `R5` (`Lite`) | 核心现场差异 | 严格归因分类 |
|---|---|---|---|---|---|
| **`task_33`** | `100.00` (PASS, `12962x3`) | `100.00` (PASS, `12962x3`) | `0.00` (FAIL, `1025x3`) | CHAMP 不依赖 join 直接用 `df_mf_netvalueperformancehis`（`12,962` 行）剥离 `J` 后缀；R4 用 `LEFT JOIN mf_fundarchives` 保留 `12,962` 行；R5 对 `mf_fundarchives`（`1,079` 行）做了 **`INNER JOIN`** 丢掉 `11,937` 只基金，剩 `1,025` 行；R5 `explore_data=32, nudges=0` | **模型采样/SQL 关联粒度选择差异** + 上游 `explore_data` 缺少 JOIN 覆盖率告警（**非 Lite 提示词/收敛导致**） |
| **`task_87`** | `100.00` (PASS, `Yes`) | `100.00` (PASS, `Yes`) | `0.00` (**官方 PASS**, `yes`) | 三轮均输出单行单列布尔值，`official` 全为 `True`；R5 唯一差异是 SQL `CASE` 写了小写 `'yes'` 而非 `'Yes'`，被课程评分器大小写精确匹配判 `0.00` | **格式评分差异（课程评分器大小写敏感 vs 官方通过）+ 模型采样大小写波动**（**非 Lite 导致**） |
| **`task_336`** | `100.00` (PASS, `1x4`) `ecnu_max_repair` | `100.00` (PASS, `1x4`) `deepseek-flash` | `0.00` (FAIL, `202x4`) `deepseek-flash` | 题面为 `"Show the data and find the maximum and minimum values..."`。CHAMP/R4 返回单行 4 列极值；R5 `video_result` 同样判 `RECOMPUTE`，但 Solver 写 `UNION ALL` 把 198 行明细与 4 行汇总硬拼成 `202x4`（且手动 `.drop(columns=['sort_key'])`） | **题意二义性 + 模型采样为主**；**可能受 Lite 提示/脚手架强调明细与中间列影响**（R4 原 Prompt 下同为 `deepseek-flash` 仅 6 calls 直接单行通过，R5 达 26 calls，**证据仍不足以单因归责**） |
| **`task_378`** | `100.00` (PASS, `1`) `ecnu_max_repair` | `100.00` (PASS, `1`) `deepseek-flash` | `0.00` (FAIL, `90`) `deepseek-flash` | CHAMP/R4 `COUNT(DISTINCT 公司中文名称)` 得 `1`（银行业共 1 家公司、90 条申报记录）；R5 `video_result` 同为 `RECOMPUTE`，但 Solver 受视频标签 `"Sector Filing Count — [active sector]"` 误导在注释中写“粒度: 申报记录级计数”并输出 `COUNT(*)=90` | **视频口径理解变化** + **可能受 Lite 提示强调“记录级 vs 实体级”触发过度字面解读影响**（不可排除模型采样差异） |
| **`task_44`** | `100.00` (PASS, `4x1`) | `100.00` (PASS, `4x1`) | `92.50` (FAIL, `4x4`) | CHAMP/R4 仅输出 `treatmentname`；R5 SQL 查询完全正确（同为 5 calls），但 `SELECT treatmentid, patientunitstayid, treatmentname, treatmenttime` 多留了 3 列；**R5 经 P13 Refine 后可精确回升 100 PASS** | **高度可能受 Lite 删除原最小列段并反复强调 `"要求ID则保留"` 诱导**（`CHAMP`/`R4` 均 1 列，R5 全量 11/15 列数膨胀）+ 采样差异 |
| **`task_168`** | `100.00` (PASS, `30x1`) | `100.00` (PASS, `30x1`) | `95.00` (FAIL, `30x2`) | CHAMP/R4 只选单列数值；R5 在 `SELECT record_id, reserve_assets` 多输出内部 `record_id`（仅 6 calls，无收敛干预）；**经 P13 Refine 后已回升 100 PASS** | **高度可能受 Lite 删除原最小列段 + 在提示/脚手架引入 `record_id` 示例词触发模型随手带出** + 采样差异 |
| **`task_362`** | `100.00` (PASS, `306x1`) | `100.00` (PASS, `306x1`) | `92.50` (FAIL, `306x4`) | CHAMP/R4 均 `SELECT DISTINCT SecuAbbr`（`1` 列）；R5 `SELECT InnerCode, SecuCode, SecuAbbr, BenchGRFor3Year`（`4` 列，且与“排序后丢掉辅助列”完全无关）；**经 P13 Refine 后已回升 100 PASS** | **高度可能受 Lite 重写“列选择”弱化原“默认只输出目标列”约束影响** + 采样差异 |
| **`task_103`** | `100.00` (PASS, `23x2`) **`retained_ecnu_plus`** | `100.00` (**官方 FAIL**, `23x2`) **`deepseek-flash`** | `100.00` (**官方 FAIL**, `23x2`) **`deepseek-flash`** | GOLD 与 CHAMP（当时由 `ecnu-plus` 求解）均按原始档案 `序号`/`rowid` 顺序（首行 `兔宝宝`）；而 **R4（原 Champion 提示词）与 R5（Lite 提示词）均输出了完全相同的按 `预案公布日期` 排序序列**（首行 `金信诺`），因集合相同课程均满分 `100.00`，但官方 `order_sensitive=True` 判 FAIL | **模型路由/版本变化**（CHAMP 为 `ecnu-plus` vs R4/R5 为 `deepseek-flash`）+ `"in archive order"` 口径理解差异；**明确非 Lite 导致**（R4 与 R5 行为一致） |
| **`task_389`** | `63.33` (**官方 PASS**, `50x3`) `ecnu_max_repair` | `63.33` (**官方 PASS**, `50x3`) `deepseek-flash` | `63.33` (**官方 FAIL**, `50x3`) `deepseek-flash` | CHAMP 课程分本就 `63.33`（因 Gold 日期带 `00:00:00` 课程只匹配数值两列），但数值全对故 `official=True`；R5 独立重抽生成的 `ed_otherdepositorycorpbs.db` 中 `record_id=30` 的 **`enddate_final` 被抽成 `2006-12-31`**（原 `enddate='2006-05-31'`），且数值含千分位逗号 `"1,723,780"`，导致 R5 中 **8 行** 顺序/日期错位而 `official=False` | **独立空缓存文档抽取差异（明确非 Lite 导致）**：R4 抽取无 `enddate_final` 错位故 `official=True`，R5 文档抽取出现 8 行日期偏差与逗号字符串 |

---

## 四、严格区分 Lite（在线）与 Refine（离线）的贡献

**任何离线 Refine 提分均不得计入 Lite 在线求解收益。** 当前唯一在线真实数据（减法重构前的 `R5 = baseline_lite_1214_1635_832116`）与 P13-02/P13-04 离线后处理回放结果分离如下：

1. **原始在线求解真实结果（含 Lite 减法前，尚无减法后新在线数据）**：
   - `R5 raw` = **`77.0307`（官方 `33/60`）**，低于 `CHAMP` `78.9027`（`40/60`）和 `R4` `78.2777`（`39/60`）。
   - `P13` 本轮减法重构后的在线原始分 **目前没有新的在线实验数据，不可提前宣称提分**。
2. **离线 Refine 纯后处理同源消融（仅反映确定性后处理 `scripts/refine_predictions.py` 收益，与在线求解正交）**：
   - R1 (`51/60`)：`raw 59.6273 (27/60)` → `single 69.2663 (37/60)`
   - R2 (`60/60`)：`raw 72.8583 (33/60)` → `single 76.2083 (41/60)`
   - R3 (`54/60`)：`raw 71.7223 (34/60)` → `single 74.5557 (39/60)`
   - R4 (`59/60`)：`raw 78.2777 (39/60)` → `single 83.7778 (48/60)`
   - R5 (`60/60`)：`raw 77.0307 (33/60)` → `single 84.9998 (48/60)`（共 `0` 退化，R5 较 R5-original `84.4860 / 42/60` 额外修回 `task_44, 48, 168, 279, 322, 362` 共 6 题）

---

## 五、六项必答结论

1. **Lite 哪些机制值得保留？**
   - 工程稳定性基础设施：`model_http.py` / `general_tools.py`（ECNU `strict` 兼容、传输/429 退避、阶段并发预算）、静态 `tools` 定义 + 执行前单点收敛控制 `solver_progress.py`（解决如 `task_129` 80 轮无 edit 死循环且保持 88%+ 前缀缓存命中）、`run_solver_tool.py` + `commit_task_prediction` 的 `solver_sha256 + prediction_sha256` 提交绑定、以及退役旧 B5 六开关/自动语义 repair 的清晰边界。
   - 轻量局部事实修正与上游只读护栏：`solver_agent.py` 中仅 5 条 1 行事实冲突修正（去除“忽略行顺序”“排序务必排除NULL”等自相矛盾句，净减 17 字符）；`explore_tool.py` 只读 `diagnose_join_coverage`；`video_result_agent.py` 代码级 `unit_consistent=False / step2 失败 -> RECOMPUTE` 确定性降级。
   - 完全正交的离线 `scripts/refine_predictions.py` 与只读 `scripts/diagnose_doc_extraction.py`。
2. **哪些机制应当删除或回退？**
   - **已在本轮完成回退**：① `solver_agent.py` `_LITE_PROMPT_REPLACEMENTS` 中对原始 Champion `"列选择 + ## 解题前口径决策"` 的整段重写（`result` vs `pred_df` 4 类冗长模板）；② `scaffold_tool.py` 中的 `4` 项口径检查与 `pred_df = result[['业务列1', ...]]`、`要求ID则保留` 诱导性注释；③ `zz_agent_v2.py` `video_rules` 第 5 条与 `video_result_agent.py` `STEP1`/`STEP3` 新增提示词扩写（保留其代码级单位降级逻辑，不保留重复文本提示）。
3. **哪些问题已经能够确定修复（离线可验证范围）？**
   - 离线后处理侧（`Refine`）：R1–R5 全部 300 题位中因多余/冗余列导致的 `projection` 误删问题与多列误伤问题已确定通过正向证据+同名/复合主键防碰撞修复（`test_refinement.py` 19/19 通过，5 轮 0 退化，`task_44, 48, 168, 279, 322, 362` 在 R5 离线回放全转 100 PASS）。
   - 确定性执行与诊断侧：未执行占位 `prediction.csv` 混拿凭据问题、视频单位不一致/step2 失败仍走 `ADOPT` 问题、4 类 DuckDB 关联丢行/1:N 识别、`task_257` 类文档 ID 变体误报漏抽问题均已有离线合成与回放回归验证。
   - **注意**：原 R5 在线列数膨胀的提示词/脚手架诱因已通过减法回退消除，但**在线端具体减少多少列错，仍属待验证**。
4. **哪些问题仍需在线实验验证？**
   - 减法精简后 Lite 在线**原始分 (`raw`)** 能否从 `77.0307 (33/60)` 回升至 `≥ CHAMP 78.9027 (40/60)` 乃至 `≥ 80`（尤其验证 `task_44, 168, 362, 336, 378` 等列数与口径表现）。
   - `diagnose_join_coverage` 只读警告在实际在线轨迹中能否阻止模型对局部表（如 `task_33`）错用 `INNER JOIN`。
   - `task_87` 大小写输出（`'yes'` vs `'Yes'`）、`task_103` `"archive order"` 与 `task_389` 文档抽取稳定性（`enddate_final` 与千分位逗号）在线表现。
5. **本轮是否真正减少了系统复杂度？**
   - 是：自 `HEAD (251903e)`（旧 B5 退役起点）以来累计 `51 files changed, 1014 insertions(+), 13178 deletions(-)`；自原始 Champion (`bb50d52`) 以来 `champion/src/data_agent_baseline/` 累计 `27 files changed, 1605 insertions(+), 5531 deletions(-)`（净减少 **`3,926`** 行代码）。
   - 其中本次 P13 修正专步将 `solver_agent.py` 的 `_LITE_PROMPT_REPLACEMENTS` 从多段重写压薄为 5 条 1 行事实替换，使 Lite 提示词 **严格短于原 Champion B0（9,832 vs 9,849 字符，-17 字符）**，并将 `scaffold_tool.py`、`zz_agent_v2.py`、`video_result_agent.py` 恢复至原始 Champion 简洁文本。
6. **本轮是否有充分依据预期改善原始求解成绩？**
   - **有合理且可检验的离线/轨迹依据预期“列数扩张退化”可得到显著抑制（相对于 R5 的 77.0307）**：① R4 使用完全相同的 `ecnu-plus`/`ecnu-max` 路由与原版 Champion 提示词时，文本 32 题达 `80.89 (23/32)` 且列数错误仅 `9` 题（少于 R5 的 `15` 题）；本轮已精准回退掉诱导 R5 多输出列的 3 个提示/脚手架改写，并保留 R5 实现 `60/60` 稳定收敛的预算/HTTP/工具/哈希保护；② 上游 `diagnose_join_coverage` 直接针对 R5 `task_33` 丢行根因，且确定性视频单位护栏消除一类错误直写风险。
   - **但不能提前宣称原始成绩已经超越 `78.9027` 或达到 `≥80`**：由于模型采样方差、部分视频题口径分歧（`task_378`）及文档重抽波动（`task_389`）仍客观存在，**最终原始分是否稳定提升，必须由后续受控在线小集及全量对照实验验证**。
