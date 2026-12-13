# 实验记录（EXPERIMENT_LOG）

## 2026-12-14 三轮波动和多数票复核（离线诊断）

三轮共有 165 个完成题次，最终验证报告为 161 个 unknown、4 个 fail。按检查项统计为 1061 个 unknown、296 个 pass、4 个 fail。760 个文档检查项均为 unknown。将 `validation.json` 的文档名按题号、文件 stem 对齐 `console.log` 中 `doc_relevance ok` 的跳过列表，620 条 `doc_provenance_available` 中分别有 193/194、227/227、199/199 对应已跳过的文档。剩余一条原因未确认。现在按抽取阶段的 `relevant_stems` 核验，未入选文件仅记入 `document_evidence.skipped_docs`。未获得筛选结果时仍检查全部。不能据此声称抽取准确率改善。

在 KDD 根目录加载项目环境后执行 `python scripts/audit_solver_variance.py runs/baseline_20261213_*`，输入顺序为 R1、R2、R3。脚本仅核对归档与评分并统计差异，不写入候选。仅使用三轮均有有效预测的 46 题，10 题至少出现一次零分和一次满分。三轮均完成且均为零分的只有 `task_182`、`task_196`、`task_200`、`task_336`，`task_300` 首轮缺失。扩大到至少两次有结果时，60 题中有 15 题观察到两极分数。不同代码、超时、抽取与模型响应混杂，无法据此估计同配置采样方差。

| 首选来源 | 共同题原始课程分 | 最少 3 票时增量 | 最少 2 票时改选题数 | 2 票课程分增量 | 2 票官方通过增量 |
|---|---:|---:|---:|---:|---:|
| R1 | 70.021 | 0 | 4 | +2.989 | +2 |
| R2 | 74.308 | 0 | 3 | +5.725 | +2 |
| R3 | 80.580 | 0 | 4 | +5.326 | +2 |

每次将首选来源放在第一位，另两轮维持时间顺序，调用原有 `vote`，直接查被选表对应的归档成绩。三组结果相关，不能相加或视作独立试验。R3 首选时 `task_259` 从 1 降到 0.45，官方通过转失败。原投票忽略行序、列名，数值归一化可能合并前导零标识。尚不适合直接用于在线三路求解。

R3 六道缺题按 R2 同题成绩代入的反事实总分约为 79.33，仅供估算。历史逐题择优 88.08 依赖已知评分。历史 11 个修正题次、101 次 repair HTTP 尝试只能说明触发与成本，若无原候选字节和对应哈希，不计入已确认的修好或修坏。三轮若仅将 Solver 与修正请求等量增加两份，HTTP 尝试增幅依次约为 35.3%、39.0%、30.1%，无法据此推导费用或耗时。

修改后按离线脚本顺序运行 14 个脚本共 117 项通过，沿用下节的沙箱轮询调整。未发起模型请求。

## 2026-12-14 P10.1 独立离线验收

未发送模型请求。沙箱对本地 `socketpair.send` 返回 EPERM，直接运行 `test_model_http.py` 在异步工具往返超时。仅在测试进程内将 epoll 单次等待限制为 50 ms，按离线脚本顺序逐个运行 13 个脚本，113 项通过，未修改断言或生产事件循环。追加产物检查断言后原生复跑 `test_speed_features.py` 10 项通过。环境检查四项、预检和 14/60 题预览通过。上线前仍需在正常终端原生跑完整套。

临时回放目录 `/tmp/tmp.4hzuGgDKQA`，与 `/tmp/tmp.HwEdAwhycH` 三份 `scores.csv` 逐字节一致。三轮五组各自源预测摘要与原 `evaluation.json` 一致。按原始和 single 顺序，首轮 51/60 为 59.6273 → 68.2663，二轮 60/60 为 72.8583 → 74.4028，三轮 54/60 为 71.7223 → 74.4723。第二轮通过 P9 同源核验。首尾两轮仅诊断。第二、三轮历史响应触发当前连续 5xx 停机规则。尚无第四轮在线结果。

## 2026-12-14 03:03:19 +08:00 P10 多方案融合重构前后三轮历史离线五组回放对照（纯离线诊断，0 模型请求）

- 证据目录：`/tmp/kdd_p10_review_20261214_025559/{before,after}/`；固定 60 题分母（缺失计零），严格单来源（禁止跨轮投票与拼接），**仅用于离线重构验证，不作为新版本在线成绩**。
- 重构后统一离线测试：`KDD_ENV_FILE=.env.example bash scripts/test_offline.sh`（13 个脚本全部通过）、`check_model.py --dry-run`、4 组 `run_tasks.sh --dry-run`（B0/B0+refine/B5/B5+refine）及 `git diff --check` 全数退出码 `0`。
- 三轮五组回放前后结果（`before -> after`，原始 `raw` 预测哈希、覆盖率及双评分 100% 一致）：
  - **第一轮 `runs/baseline_20261213_024810_137854`**（原退出码 `1`，覆盖 `51/60`，仅诊断）：
    - `raw`: `59.6273` (`27/60`, full=26/part=14/zero=20)
    - `dates`: `61.7107` (`27/60`, chg=4/imp=3/reg=0/same=1) → 无变化
    - `projection`: `59.9330` (`30/60`, chg=3/imp=3/reg=0/same=0) → 无变化
    - `evidence`: `65.4328 (30/60)` → **`65.7662 (31/60)`**（chg=5/imp=5/reg=0，新增 `task_391` 0.80→1.00）
    - `single`: `67.9330 (34/60)` → **`68.2663 (35/60)`**（full=36/part=8/zero=16，chg=12/imp=11/reg=0/same=1）
  - **第二轮 `runs/baseline_20261213_141031_356085`**（原退出码 `0`，覆盖 `60/60`）：
    - `raw`: `72.8583` (`33/60`, full=33/part=13/zero=14)
    - `dates`: `72.8583` (`33/60`, chg=1/imp=0/reg=0/same=1) → 无变化
    - `projection`: `73.1528` (`36/60`, chg=4/imp=4/reg=0/same=0) → 无变化
    - `evidence`: `73.7750 (34/60)` → **`74.1083 (35/60)`**（chg=3/imp=2/reg=0/same=1，新增 `task_391` 0.80→1.00）
    - `single`: `74.0695 (37/60)` → **`74.4028 (38/60)`**（full=38/part=8/zero=14，chg=8/imp=6/reg=0/same=2）
  - **第三轮 `runs/baseline_20261213_200209_473110`**（原退出码 `1`，覆盖 `54/60`，仅诊断）：
    - `raw`: `71.7223` (`34/60`, full=34/part=11/zero=15)
    - `dates`: `72.3335` (`34/60`, chg=2/imp=1/reg=0/same=1) → 无变化
    - `projection`: `71.8612` (`36/60`, chg=2/imp=2/reg=0/same=0) → 无变化
    - `evidence`: `71.7223 (34/60)` → **`73.6390 (35/60)`**（chg=3/imp=2/reg=0/same=1，新增 `task_196` 0→1.00 与 `task_391` 0.80→1.00）
    - `single`: `72.4723 (36/60)` → **`74.4723 (38/60)`**（full=39/part=7/zero=14，chg=7/imp=5/reg=0/same=2）

## 2026-12-14 第四轮离线验收

`subset_20261214_021746_585623` 由用户主动中止清理，不据此判断密钥额度。未调用新密钥。`scripts/test_offline.sh` 的 13 个脚本逐项运行共 104 项通过，测试进程将 `EpollSelector.select` 单次等待限制为 50ms。沙箱直接执行默认脚本 125 秒超时，须在实验机复核。使用 `.env.example` 完成预检预览及 B5 14/60 题启动预览。非法负数传输重试配置以退出码 2 拒绝。后续按 [P9](prompts/P9-B5一次跑完.md) 执行，暂无第四轮在线成绩。

## 2026-12-13 23:19:42 +08:00 第三轮 60 题 B5 全量完成（退出码 1，覆盖 54/60，课程分 71.7223 / 官方 34/60，已完成 54 题均分 79.69）

- 运行目录：`runs/baseline_20261213_200209_473110`；独立空缓存：`cache/iter3_full60_20261213_175100`。
- 执行配置：`KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair"`、`KDD_REPAIR_LIMIT=2`、`KDD_MAX_STAGE_REQUESTS=0`、`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_TASK_WALL_SECONDS=5400`、`KDD_RUN_TIMEOUT=24h`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`KDD_DOC_CACHE_MODE=readwrite`。
- 总体结果：退出码 `1`，有效 CSV 覆盖 **`54 / 60`**，总墙钟 **`12517.2s`**（`3h28m55s`）：
  - 6 题缺失原因：`task_48, task_85, task_389, task_398, task_402` 5 题于 `23:17–23:19` 遭遇短暂 `httpx.ConnectError: All connection attempts failed`，因无连接重试退避在 ~8 秒内连烧 5 次 attempt 失败；`task_129` 在 attempt 1 触发 `task_request_budget_exhausted`（80/80）。
- 模型响应与请求统计（`token_summary.json` & `model_requests.jsonl`）：
  - `total_http_attempts=3,981`（`solver=585`、`repair=14`、`auxiliary=3,382`、`http_retries=19`，分阶段 `doc_prepare=1,289`、`table_relevance=843`、`doc_relevance=652`、`solver=585`、`video_preprocess=399`、`video_result=199`、`repair=14`）。
  - JSONL 记录 `2,792` 条（`200=2,758`、`429=21`、`503=13`（瞬态波动后自恢复，末段连续 5xx=0）；`qwen4=1,164`、`qwen4-35b-a3b=123`（留痕）、`deepseek-flash=1,471`、`ecnu-max=34`；provider_usage 累计 `45,544,408` tokens）。
  - 已捕获 Solver/Repair 消息 token `16,592,006`（`input=16,524,251`、`output=67,755`、`cache_read=14,069,632`、`turns=497`），与 JSONL provider_usage 口径分开记录。
- 双评分（`evaluate_run.py`）：`course_score_100=71.722333`、`official_task_accuracy=0.566667`（**`34 / 60`**）、满分 `34`、部分分 `11`、零分 `15`（已完成 54 题中零分仅 `9` 题、54 题均分 **`79.69`**、官方通过 **`34/54 = 62.96%`**）、`snapshot_verified=true`。
- 诊断对照（`compare_runs.py`，均为 `diagnostic_only`）：
  - vs 历史冻结基线 `runs/shared_public60_20261026`（`78.9027`, `40/60`, `9` zeros）：`-7.1803`，`-6` 官方，`+6` 零分（全部为 6 题缺失）。
  - vs 第一轮 `runs/baseline_20261213_024810_137854`（`59.6273`, `27/60`, `20` zeros）：`+12.095`，`+7` 官方，`-5` 零分。
  - vs 第二轮 `runs/baseline_20261213_141031_356085`（`72.8583`, `33/60`, `14` zeros）：`-1.136`（少 6 题），官方反超 `+1`（`33 -> 34`）。
- Repair 触发（仅 3 题）：`task_111`（`field_selection_mismatch` → 100）、`task_123`（`scalar_count_shape` → 100）、`task_409`（`scalar_count_recompute` 误判“how many calendar days apart”为行数计数 → 100 退化为 0）。
- 关键失分归因（进入第四轮修复）：
  1. `ConnectError` 无退避重试致 5 题丢失（`task_48, 85, 389, 398, 402`）；`task_129` 80 轮死循环耗尽配额。
  2. `task_409`（100→0）：`output_contract` 将 `how many calendar days` 误判 `scalar_count`，触发 `scalar_count_recompute` 误修。
  3. `task_168`（100→0）与 `task_328`（63, official=True）：数值列输出含千分位逗号/单位后缀（`"1,473,950元"`、`"506,400.0"`）。
  4. `task_128`（100→0）、`task_196`（0）、`task_200`（0）、`task_182`（0）：`ChiName` vs `SecuAbbr` 简称消歧与 `entity_list` 单列冗余列未强制拦截。
  5. `task_336`（0）：聚合极值提示被误解导致丢弃 max/min 标量列、输出 221 行原始明细。
  6. `task_378`（100→0）：视频行业范围未在 SQL 生效，输出整表 90 行。

## 2026-12-13 17:49:55 +08:00 第三轮 8 题门禁验证通过（退出码 0，覆盖 8/8，课程分 75.00 / 官方 6/8）

- 运行目录：`runs/subset_20261213_172546_433492`；独立空缓存：`cache/iter3_val8_20261213_171800`。
- 固定题集：`task_18, task_33, task_85, task_87, task_196, task_336, task_43, task_329`（第二轮该 8 题仅 `23.96 / 100`、`1/8` 官方通过）。
- 配置：`KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair"`、`KDD_REPAIR_LIMIT=2`、`KDD_TASK_WALL_SECONDS=5400`、`KDD_MAX_STAGE_REQUESTS=0`、`KDD_RUN_TIMEOUT=3h`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`KDD_DOC_CACHE_MODE=readwrite`。
- 结果：退出码 `0`，覆盖 **`8/8`**，总墙钟 `1588.1s`；总 HTTP 尝试 `330`（`solver=71`、`repair=5`、`auxiliary=254`、`http_retries=0`），JSONL 记录 `323` 条 `200`（`ecnu-plus -> qwen4`: 198、`ecnu-plus -> qwen4-35b-a3b`: 9、`ecnu-max -> deepseek-flash`: 116），`0` 错误；已捕获 Solver/Repair token `2,235,830`（`cache_read=1,932,672`）。
- 双评分（`evaluate_run.py --tasks ...`）：`course_score_100=75.0`，`official_task_accuracy=0.75`（`6/8`），`snapshot_verified=true`：
  - `task_18`: R2 `0.0` → **`100.0`（官方 PASS，`2/2`，`rep=0`）**
  - `task_33`: R2 `0.0` → **`100.0`（官方 PASS，`3/3`，`rep=0`）**
  - `task_87`: R2 `0.0` (True) → **`100.0`（官方 PASS，`1/1`，`rep=0`）**
  - `task_336`: R2 `0.0` → **`100.0`（官方 PASS，`4/4`，`rep=0`）**
  - `task_43`: R2 `96.67` (False) → **`100.0`（官方 PASS，`2/2`，`rep=0`）**
  - `task_329`: R2 `95.0` (False) → **`100.0`（官方 PASS，`1/1`，`rep=0`）**
  - `task_85`: R2 `0.0` → `0.0`（`relation_mismatch`，`rep=1`）
  - `task_196`: R2 `0.0` → `0.0`（`column_count_mismatch` 2 vs 1，`rep=0`）
- 准入结论：满足全部门禁，冻结当前代码立即启动第三轮公开 60 题全量实验。

## 2026-12-13 17:11:50 +08:00 第二轮 60 题 B5 全量完成（退出码 0，覆盖 60/60，课程分 72.8583 / 官方 33/60）

- 运行目录：`runs/baseline_20261213_141031_356085`；独立空缓存：`cache/iter2_full60_20261213_135400`。
- 执行配置：`KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair"`、`KDD_REPAIR_LIMIT=2`、`KDD_MAX_STAGE_REQUESTS=0`、`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_TASK_WALL_SECONDS=5400`、`KDD_RUN_TIMEOUT=24h`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`KDD_DOC_CACHE_MODE=readwrite`。
- 总体结果：退出码 **`0`**，有效 CSV 覆盖 **`60 / 60`**（0 崩溃、0 超时），总墙钟 **`11954.5s`**（`3h19m36s`，单题最慢 `task_298` `2748.4s`）；仅 3 题触发 repair（`task_18`、`task_199`、`task_409`，0 次回退误杀）。
- 模型响应与请求统计（`token_summary.json` & `model_requests.jsonl`）：`total_http_attempts=2,871`（`solver=542`、`repair=18`、`auxiliary=2,311`、`http_retries=2`，其中 `doc_prepare=1,040`、`doc_relevance=354`、`table_relevance=335`、`video_preprocess=388`、`video_result=194`）；JSONL 记录 `2,789` 条（`ecnu-plus -> qwen4`: 1,171、`ecnu-plus -> qwen4-35b-a3b`: 16（主要在 `task_129`/`200`/`208`/`257`/`259`/`264` 的 `doc_prepare`/`doc_relevance`/`table_relevance`/`solver`）、`ecnu-max -> deepseek-flash`: 1,590、`ecnu-max 503`: 10（`15:47:23` 短暂波动后立即自恢复 247+ 次连续 200）、`429`: 2，0 次 `400/401/403`）；已捕获 Solver/Repair token `17,484,776`（`input=17,404,654`、`output=80,122`、`cache_read=14,764,288`、`turns=535`）。
- 双评分（`evaluate_run.py`）：`course_score_100=72.85833333333333`，`official_task_accuracy=0.55`（`33 / 60`），`snapshot_verified=true`，`predictions_sha256=daaf79ea5c0796561a2abcafe131f5fb0fd35100b40ef575810efa89f331dc3f`；分布：**满分 `33`、部分分 `13`、零分 `14`**。
- 双对照（`diagnostic_only`）：
  - vs 第一轮全量（`59.6273`, `27/60`, `20` 零分）：**课程分 `+13.231`、官方通过 `+6`、零分 `-6`**，`task_10`（45→100）、`task_123`（0→100）、`task_129`（0→100）、`task_269`（0→100）、`task_267`（72.5→100）、`task_215`（0→100）、`task_371`（45→100）及 6 题超时恢复项（`task_128/199/298/361/402/279`）均显著提升。
  - vs 历史冻结基线（`runs/shared_public60_20261026`，`78.9027`, `40/60`, `9` 零分）：课程分差 `-6.0443`，距离 `80.0` 目标尚差 `7.1417` 分。
- 未达 80 分门槛，转入第三轮根因诊断与针对性迭代优化。

## 2026-12-13 13:51:16 +08:00 第二轮修复 8 题针对性在线验证通过（退出码 0，覆盖 8/8，课程分 75.00 / 官方 6/8）

- 运行目录：`runs/subset_20261213_132231_338774`；独立空缓存：`cache/iter2_val8_20261213_065600`。
- 固定题集：`task_102, task_269, task_267, task_18, task_123, task_215, task_371, task_380`（第一轮该 8 题仅 `27.19 / 100`、`1/8` 官方通过、`7/8` 覆盖）。
- 配置：`KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair"`、`KDD_REPAIR_LIMIT=2`、`KDD_TASK_WALL_SECONDS=5400`、`KDD_MAX_STAGE_REQUESTS=0`、`KDD_RUN_TIMEOUT=3h`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`KDD_DOC_CACHE_MODE=readwrite`。
- 结果：退出码 `0`，覆盖 **`8/8`**，总墙钟 `1894.3s`；总 HTTP 尝试 `425`（`solver=53`、`repair=4`、`auxiliary=368`、`http_retries=0`），`model_requests.jsonl` 记录 `415` 条 `200`（`ecnu-plus -> qwen4`: 243、`ecnu-plus -> qwen4-35b-a3b`: 2（`task_267`/`task_269` 的 `doc_prepare`）、`ecnu-max -> deepseek-flash`: 170），0 次 `400/401/403/429/5xx`；已捕获 Solver/Repair token `1,798,919`（`cache_read=1,445,888`）。
- 双评分（`evaluate_run.py --tasks ...`）：`course_score_100=75.0`，`official_task_accuracy=0.75`（`6/8`），`snapshot_verified=true`：
  - `task_102`: R1 崩溃缺失 → **`0.0`（恢复完整产出 CSV，`relation_mismatch`）**
  - `task_269`: R1 `0.0` (`scalar_count_shape` 误修) → **`100.0`（官方 PASS，`3/3`，`rep=0`）**
  - `task_267`: R1 `72.5` (`field_selection_mismatch` 误修) → **`100.0`（官方 PASS，`4/4`，`rep=0`）**
  - `task_123`: R1 `0.0` (4 列) → **`100.0`（官方 PASS，`1/1`，`rep=1` 正确触发 `scalar_count_shape` 修正）**
  - `task_215`: R1 `0.0` (3 列) → **`100.0`（官方 PASS，`2/2`，`rep=0`）**
  - `task_371`: R1 `45.0` (简称错配) → **`100.0`（官方 PASS，`2/2`，`rep=0`）**
  - `task_380`: R1 `100.0` → **`100.0`（官方 PASS，`1/1`，`rep=0`）**
  - `task_18`: R1 `0.0` → `0.0`（`row_count_mismatch`）
- 准入结论：8 题全部通过门禁，冻结当前代码立即启动第二轮 60 题全量实验。

## 2026-12-13 06:47:33 +08:00 第一轮 60 题 B5 全量完成（退出码 1，覆盖 51/60，课程分 59.6273 / 官方 27/60）

- 运行目录：`runs/baseline_20261213_024810_137854`；独立空缓存：`cache/next-subset_20261213_014200_113798/full`。
- 执行配置：`KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair"`、`KDD_REPAIR_LIMIT=2`、`KDD_MAX_STAGE_REQUESTS=0`、`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_TASK_WALL_SECONDS=2400`、`KDD_RUN_TIMEOUT=24h`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`KDD_DOC_CACHE_MODE=readwrite`。
- 总体结果：退出码 `1`，有效 CSV 覆盖 **`51 / 60`**，总墙钟 **`15465.0s`**（`239.4m`；60 题阶段累计耗时中 `doc_prepare=29403.3s` 占约 49%）；`repair` 在 5 题触发（`task_267`、`task_269`、`task_380`、`task_409`、`task_85`），`task_85` 第 2 轮触发 `rollback_worse_candidate` 回退。
- 模型响应与接口稳定性（`model_requests.jsonl` & `token_summary.json`）：`total_http_attempts=2,995`（`solver=460`、`repair=69`、`auxiliary=2,466`、`http_retries=16`，其中 `doc_prepare=1,176`、`doc_relevance=383`、`table_relevance=311`、`video_preprocess=388`、`video_result=208`）；按模型：`ecnu-plus -> qwen4` 200 占 `1,228` 次（另 `repair` 等），`ecnu-max -> deepseek-flash` 200 正常且 429 重试 16 次，**0 次 400/401/403/5xx，0 次未登记模型漂移**；已捕获 Solver/Repair token `17,735,814`（`input=17,649,885`、`output=85,929`、`cache_read=15,980,096`、`turns=500`）。
- 双评分（`evaluate_run.py`）：`course_score_100=59.62733333333333`，`official_task_accuracy=0.45`（`27 / 60`），`snapshot_verified=true`，`predictions_sha256=755d9c397c086bb2c7ffadfaf962f8e5574e0469dc708bd20efcb6d9f609fa26`；分布：**满分 `26`、部分分 `14`、零分 `20`**（9 题缺失 + 11 题实得分 0）。
- 诊断对照（`compare_vs_shared_public60/summary.json`, `diagnostic_only`）：vs 历史冻结 `runs/shared_public60_20261026`（`78.9027`, `40/60`, `9` zeros）：`improved=4`（`task_380` 0→100、`task_85` 0→100、`task_58` 63.33→100、`task_86` 63.33→100）、`regressed=22`、`unchanged=34`。
- 核心失分与阻塞归因：
  1. **P0 崩溃（`task_102`）**：attempt 1 已产出 CSV 后，在 `output_validate.py:877` `build_independent_stats_for_task` 执行 `raw_sql = queries[-1]` 时因 `queries=[]` 抛出 `IndexError: list index out of range`，导致 `_wrap` 未捕获中断未保存预测。
  2. **P0 单题超时（8 题缺失预测）**：`task_111, 128, 199, 279, 298, 300, 361, 402` 均在冷缓存多文档抽取 `doc_prepare` 耗时 1400–1980s 后触发 `KDD_TASK_WALL_SECONDS=2400` `wall_clock_exhausted`（其中 6 题在 `shared_public60` 为 96.67–100 分）。
  3. **P1 校验/修正误杀**：`task_269` 题面 `"number of shares"` 被误判为 `scalar_count_shape`，repair 将原本表输出改写为单格 `share_count=2`（`100 -> 0`）；`task_267` 触发 `field_selection_mismatch` 降为 `72.50`。
  4. **P1 投影冗余列/字段口径**：多题因多余列扣分或判错（`task_208` 11 列、`task_336` 7 列、`task_123` 4 列、`task_196` 3 列、`task_215` 3 列），`task_371`、`task_33`、`task_87` 等存在简称或布尔表示差异。
- 决策：未达到 `>= 80.0` 及 `60/60` 目标，转入第二轮代码与运行优化规划与修复。

## 2026-12-13 02:48:10 +08:00 D7 B5 六题冒烟通过并晋级，已自动启动 60 题 B5 全量

- B5 运行目录：`runs/subset_20261213_022242_128373`；独立空缓存：`cache/next-subset_20261213_014200_113798/smoke`；对照基线：`runs/subset_20261213_014200_113798`（B0）。
- 执行配置：`KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair"`、`KDD_REPAIR_LIMIT=2`，其余参数同 B0（`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`KDD_MAX_STAGE_REQUESTS=500`、`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_TASK_WALL_SECONDS=2400`、`KDD_RUN_TIMEOUT=90m`、`KDD_DOC_CACHE_MODE=readwrite`）。
- 总体结果：退出码 `0`，覆盖 `6/6` 可读 CSV，6 份 `completion.json` 与 `validation.json` 哈希校验全过；响应日志 280 条（`qwen4` 200×156、`deepseek-flash` 200×122、`ecnu-max` 429×2，0 次 400/401/403）；总墙钟 `1623.3s`。
- 双评分（`evaluate_run.py`）：`course_score_100=82.08333333333333`，`official_task_accuracy=0.6666666666666666`（`4/6`），`snapshot_verified=true`，`predictions_sha256=c89f2d35817edf2520388c90fec94b0b8b975d1296da79adaf48a31c4b7295f5`。
- 同源码配对诊断（`compare_vs_b0/summary.json`）：`course_delta_mean=+32.0833`（`50.0 -> 82.0833`）、`official_pass_count` `3 -> 4`、`zero_count` `3 -> 1`；`task_18` (`0->1.0` Pass)、`task_380` (`0->1.0` Pass)、`task_196` (`0->0.925` Fail: 4 cols vs 1 col)、`task_35` (`1.0->1.0`)、`task_402` (`1.0->1.0`)、`task_123` (`1.0->0.0` Fail: `relation_mismatch`，输出 `over_100yi_count=0`)。
- 预算与 Token 汇总（`token_summary.json`）：`total_http_attempts=287 / 500`（`solver=39`、`auxiliary=248`、`repair=0`、`http_retries=2`，其中 `doc_prepare=133`、`doc_relevance=34`、`table_relevance=41`、`video_preprocess=30`、`video_result=10`）；已捕获 Solver Token `1,064,343`（`input=1,058,980`、`output=5,363`、`cache_read=825,984`、`turns=39`）；Provider 响应统计 280 条总 Token `4,468,678`（不与 Solver 消息累加）。
- 60 题全量已自动启动：`runs/baseline_20261213_024810_137854`（`KDD_MAX_STAGE_REQUESTS=0`、`KDD_RUN_TIMEOUT=24h`、独立空缓存 `cache/next-subset_20261213_014200_113798/full`），正在后台监控执行中。

## 2026-12-13 02:10:09 +08:00 D7 B0 复跑完成（退出码 0，覆盖 6/6，课程分 50.0 / 官方 3/6）

- 运行目录：`runs/subset_20261213_014200_113798`；独立空缓存：`cache/d7_smoke_b0_20261213_0142/B0`；旧故障运行 `runs/subset_20261213_004243_90627` 完整保留未改。
- 执行配置：`MODEL_NAME=ecnu-plus`、`MODEL_VIDEO_NAME=ecnu-max`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`KDD_QUALITY_FEATURES=""`、`KDD_REPAIR_LIMIT=0`、`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_MAX_STAGE_REQUESTS=500`、`KDD_TASK_WALL_SECONDS=2400`、`KDD_RUN_TIMEOUT=90m`、`KDD_DOC_CACHE_MODE=readwrite`。
- 总体结果为退出码 `0`，程序内计时 `1802.2s`，`6/6` 个可读 CSV，0 次 HTTP 400 `strict` 错误，0 次 HTTP 429/5xx 重试。
- 独立复评核对六份凭据与当前源码、数据、评分器指纹一致。响应日志 301 条均为 200，其中 qwen4 170、deepseek-flash 131。与 307 次尝试的差额分布在文档相关性 4、表相关性 1、Solver 1，原因未核实。响应 usage 合计 5,052,400 Token，不能与 Solver 消息统计相加。
- 退出后复盘发现 `task_18` 抽取表将同一五年值写入两条十年字段。原文 591 行明确十年缺失，547 行另有十年记录未输出。需同时检查错配与漏抽。`task_196` 课程匹配列为零，仅删金额未必能解决展示字段问题。`task_380` 的 SQL 直接把未知国籍纳入否定筛选，应区分未知值和有证据的否定。
- 负责人已授权 B5 六题晋级后直接运行一次 B5 公开 60 题。`scripts/continue_b5.py` 两组 dry-run 均通过，执行时 ECNU DNS 解析失败，未产生 B5 目录或新请求。
- 双评分（`evaluate_run.py runs/subset_20261213_014200_113798 --tasks task_18 task_123 task_196 task_380 task_35 task_402`）：`course_score_100=50.0`，`official_task_accuracy=0.5`（`3/6`），`snapshot_verified=true`，`predictions_sha256=38ba04912af63eb1e90db0f6effb567c1731ab7251647c6f2d3e9db6b120f661`（对比前次故障 run：`4/6` 覆盖、课程 `16.6667`、官方 `1/6`）。
- 预算与 Token 汇总（`token_summary.json`）：`total_http_attempts=307 / 500`（`solver=43`、`auxiliary=264`，其中 `doc_prepare=146`、`doc_relevance=39`、`table_relevance=39`、`video_preprocess=30`、`video_result=10`；`repair=0`；`http_retries=0`）；已捕获 Solver Token `1,138,922`（`input=1,133,273`、`output=5,649`、`cache_read=896,064`、`turns=42`）。
- 逐题明细：
  - `task_18`（`qwen4`）：`course=0.0`，`official=False`（`row_count_mismatch`：gold 3 行 vs pred 4 行，`secu_abbr,rrintenyear_final`）；`turns=5`、`http=59`（`solver=5, aux=54`）、`tokens=131,585`、`wall=1155.5s`。
  - `task_123`（视频题，`deepseek-flash`）：`course=1.0`，`official=True`（`cnt=4`）；`attempt 1` 通过，无 `strict` 400；`turns=8`、`http=75`（`solver=8, aux=67`）、`tokens=293,514`、`wall=1276.7s`。
  - `task_196`（`qwen4`）：`course=0.0`，`official=False`（`column_count_mismatch`：gold 1 列 vs pred 2 列，47 行，`基金中文名称,最低认购金额下限(元)`）；`turns=6`、`http=19`（`solver=6, aux=13`）、`tokens=136,901`、`wall=499.8s`。
  - `task_380`（`qwen4`）：`course=0.0`，`official=False`（`row_count_mismatch`：gold 1 行 vs pred 4 行，`ChineseName`）；`turns=13`、`http=41`（`solver=13, aux=28`）、`tokens=294,010`、`wall=599.4s`。
  - `task_35`（`qwen4`）：`course=1.0`，`official=True`（`(3,3)`，`cutoff_date,enterprise_deposits,fiscal_deposits`）；`turns=5`、`http=53`（`solver=6, aux=47`）、`tokens=99,850`、`wall=1051.5s`。
  - `task_402`（视频题，`deepseek-flash`）：`course=1.0`，`official=True`（`海亮股份,2021-09-30,2.3388`）；`attempt 1` 通过，无 `strict` 400；`turns=5`、`http=60`（`solver=5, aux=55`）、`tokens=183,062`、`wall=1202.5s`。
- 边界声明：本次仅运行 `B0`，严格未启动 `B5`、`D8`、`D9` 或其他实验。

## 2026-12-13 D7 停机后的独立核查与离线回放

- `test_production_matrix_e2e.py` 用真实 Solver 和模拟传输复现混合 strict，修复后文本和视频两路的六个工具均无 strict 真值。注入相同 400 后从五次尝试降为一次，无成功凭据。
- `task_18` 临时副本按历史抽取 JSON 重建来源索引。50 条中 46 个空值保留未知，3 个非空值与十年原文相符，另一个值在第 591 行明确属于五年且十年缺失。核验成功定位，未重写预测或重评。
- `task_380` 原库三条国籍空值均有履历佐证，不能机械删除。已确认输出三列与要求一列不符。`task_196` 原库最低认购额为 1，47 条并列。基金中文简称和证券简称逐条不同，现有证据不足以确定展示口径。保留诊断。
- 直接 `timeout 100 bash scripts/test_offline.sh` 在首个脚本超时。仅在临时进程限制 epoll 单次等待最长 50 ms，按相同顺序运行全部 11 脚本，10 + 6 + 3 + 10 + 6 + 8 + 5 + 5 + 7 + 11 + 11 = 82 项通过。未修改测试框架。用 `.env.example` 做 6、16、60 题 B0/B5 六组 dry-run，双评分器 SHA256 与冻结值一致。本次无真实模型请求。

## 2026-12-13 01:16:01 +08:00 D7 B0 退出码 1（视频题 HTTP 400 strict 工具冲突，已按协议停机）

- **前置预检（2026-12-13T00:42:07+08:00）**：登记负责人确认别名（`ecnu-plus -> qwen4`、`ecnu-max -> deepseek-flash`）后执行 `python scripts/check_model.py`（4 请求、`2.814s`、退出码 `0`），`capability_status=PASS`、`route_status=verified_alias`、`admission_status=PASS`（报告：[model-check-20261213_004207_261932_5a9dea.json](docs/optimization/preflight_reports/model-check-20261213_004207_261932_5a9dea.json)）。
- **D7 B0 运行目录**：`runs/subset_20261213_004243_90627`（隔离空缓存 `cache/d7_smoke_20261213/B0`，`KDD_MAX_STAGE_REQUESTS=0`、`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_RUN_TIMEOUT=1h`）。
- 主进程墙钟 `2125.7s`（约 35 分 26 秒）。共 376 次 HTTP，`solver=57, doc_prepare=207, doc_relevance=39, table_relevance=33, video_preprocess=30, video_result=10`，HTTP 重试为 0。捕获的 Solver 消息共 1,391,265 tokens，未计全阶段费用。
- **结果与诊断（`exit-code=1`）**：
  - 预测覆盖 **4/6**：4 道非视频题（`ecnu-plus`）全部输出有效 CSV（`task_35` 满分 1.0；`task_18` 0.0 `row_count_mismatch` 4 vs 3；`task_196` 0.0 `relation_mismatch`；`task_380` 0.0 `column_count_mismatch` 3 vs 1）。
  - 2 道视频题（`task_123`、`task_402`，路由 `ecnu-max -> deepseek-flash`）全部 5 次 attempt 失败：`status_code: 400, {'message': 'Cannot use strict tool with non-strict tool in the same request'}`。
  - 双评分（`evaluate_run.py --tasks ...`，仅 4/6 产出）：课程 `16.6667 / 100`，官方 `1 / 6 (16.67%)`。
- **离线零请求根因核实**：用 `MockTransport` 检查 `build_solver_agent` 发包，发现 `search_conversation_history` 设了 `strict=True` 而 `explore_data`/`run_solver`/`read_solver`/`edit_solver`/`compact_conversation` 均未设 `strict`；使用 `OpenAIModelProfile(openai_supports_strict_tool_definition=False)` 可离线消除 `strict=True` 混合。
- **停机处置**：因 `exit-code=1` 且 `4/6 < 6/6`，**严守协议立即停机，未启动 D7 B5、D8 与 D9，未擅改运行时源码**。

## 2026-12-13 00:39:16 +08:00 D6-R1 已执行，能力 PASS / 路由未确认 BLOCKED 并停止

- **执行入口与标记**：`bash scripts/d6_once.sh --run-r1`（生成 `.d6-r1-20261213-started`，`docs/model-check.json` 与 `docs/optimization/preflight_reports/model-check-20261213_003916_493585_c3070e.json` 完全一致）。
- **请求与耗时**：发送 **4 次**、收到 **4 次**（文本 2 次 + 图像 2 次），均 HTTP 200；总耗时 **3.191s**（文本 `0.938s` + 图像 `2.252s`）；进程退出码 `1`。本轮 12,204 总上限中累计已用 `1(D6) + 4(D6-R1) = 5` 次（注：更早 2026-12-12 首次预检另消耗 3 次），剩余可分配 `12,199` 次。
- **详细诊断结果**：
  - `text_tool_roundtrip`（`requested_model='ecnu-plus'`）：`capability_status=PASS`、`step1_response_model='qwen4'`、`step2_response_model='qwen4'`、`route_consistency='consistent'`、`step1_finish_reason='tool_calls'`、`step2_finish_reason='stop'`、`step1_has_text=false`、`tool_call_count=1`、`step1_tool_valid=true`、`step1_tool_error=null`、`step2_token_matched=true`；但 `route_status='unverified'`、`admission_status='BLOCKED'`。
  - `multimodal_tool_roundtrip`（`requested_model='ecnu-max'`）：`capability_status=PASS`、`step1_response_model='deepseek-flash'`、`step2_response_model='deepseek-flash'`、`route_consistency='consistent'`、`expected_color='RED'`、`observed_color_category='RED'`、`color_matched=true`、`step1_finish_reason='tool_calls'`、`step2_finish_reason='stop'`、`step1_has_text=false`、`tool_call_count=1`、`step1_tool_valid=true`、`step1_tool_error=null`、`step2_token_matched=true`；但 `route_status='unverified'`、`admission_status='BLOCKED'`。
- **综合状态与中止**：`capability_status=PASS`，`route_status=unverified`，`admission_status=BLOCKED`，`status=BLOCKED`（`error_type='route_not_admitted'`、`stop_reason='route_admission_blocked:unverified'`）。依据准入规则不得自行确认 `qwen4`/`deepseek-flash` 别名，**已立即停止所有后续在线步骤，D7（6题）、D8（16题）、D9（60题）、D10 均未执行，未验证任何在线分数变化**。

## 2026-12-13 D6-R1 授权及执行环境检查

用户授权单次诊断，最多 4 请求。沙箱代理 TCP 连接返回 `EPERM`，未执行在线请求。已验证 `bash scripts/d6_once.sh --dry-run` 与临时空脚本的三进程互斥。联网终端入口为 `bash scripts/d6_once.sh --run-r1`。D6 已占用 1 次，两组全量各预留 4,499 次，计划最高累计 12,203 次。

## 2026-12-13 D6 失败后的离线排查

临时目录运行 `build_solver_agent`，用 `httpx.MockTransport` 截获合成任务首个请求。第一次进程超时，临时限制 epoll 单次等待至 50 ms 后成功。Solver 使用系统与用户消息、6 个工具、`tool_choice=auto`、`stream=false` 和 `thinking.type=disabled`。旧探针仅有用户消息，未指定 `tool_choice`。现已对齐请求参数，仍只提供 `echo`。

旧代码把直接文本回复和带合法调用的 `stop` 都记录为调用数未知，无法追溯 D6 实际是哪一种。新代码遇到错误结束标记时提取脱敏工具结构摘要，再以原错误停止。模拟直接文本、合法调用、错误参数三种 `stop` 响应均只发送一次模拟请求，视频跳过。预检 11 项、路由 3 项、配置 8 项通过。无新增在线请求，未确认模型别名。

## 2026-12-13 00:26:20 +08:00 D6 已执行并停止

`preflight_reports/model-check-20261213_002620_521667_7db399.json` 与 `docs/model-check.json` 一致。文本第一步 1 次请求、1 次响应，HTTP 200，`ecnu-plus` 返回 `qwen4`，`finish_reason=stop`，预期 `tool_calls`。检查结束原因时已中止，工具调用数量未记录。路由未确认，多模态跳过。准入 FAIL，单次授权已用，D7～D9 未启动。此前沙箱网络阻塞记录仅为启动前状态。

## 2026-12-13 D6 启动前网络阻塞

用户授权 D6 一次，准入与路由确认后依序进行 D7～D9，两组各阶段均须验收，失败即停。阶段请求上限依次为 4、800、2,400、9,000。本次 `check_model.py --dry-run` 配置通过。沙箱 DNS 返回 `EAI_AGAIN`，代理 TCP 连接返回 `EPERM`，自动审批拒绝沙箱外连通性检查。未执行在线预检，未发送 HTTP 请求，未生成新报告或启动求解。恢复入口为 `bash scripts/d6_once.sh --run`，仅在联网环境运行一次。

## 2026-12-13 首轮离线收尾

- 生产入口配合模拟 Agent 和 DuckDB 验证 5 个分支。`USA` 误写 `usa`、自然语言限定被全表计数替代、中文“或”误写 AND 均返回 `unknown`，正确大小写和明确的全表计数通过。未触发盲修。另核对 D3-07 的 OR 实际返回 3 行。
- 原始 `bash scripts/test_offline.sh` 在 80 秒和 90 秒两次外层限时下均退出 124。临时进程限制 epoll 单次等待至 50 ms 后，11 个脚本共 77 项通过。协作工具 12 项与官方评分器 18 项单独通过，共 107 项。未修改仓库测试调度器。
- 临时副本复评历史 60 题，快照核验通过，课程 78.90266666666666，官方 40/60。该结果只用于确认评分一致性。
- 6、16、60 题分别预览 B0 与 B5。临时目录调用 `prepare_run.py` 生成两份全量清单，每组 60 题待求解、零复用。身份差异仅 `KDD_QUALITY_FEATURES` 和 `KDD_REPAIR_LIMIT`。未新增在线请求，首次预检失败记录保留。

> 口径说明：本表严格区分 **纯离线/仿真验证**、**在线能力预检（非题目评测）** 与 **真实模型在线实验（课程分 `λ=0.1` + 官方整表通过率）**。当前 **尚未启动任何新轮次在线题目实验（S4-02/S4-03 未启动）**，**尚未验证线上分数提升**。

## 基线归档记录

### EXP-BASE-20261026（`shared_public60_20261026` / `baseline_full_20261025`）
- **日期**：2026-10-26（2026-12-12 离线副本复评核实）
- **代码基准**：`main @ bb50d52`
- **配置与模型**：`MODEL_NAME=ecnu-plus`、`MODEL_VIDEO_NAME=ecnu-max`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`MODEL_THINKING_FORMAT=ecnu`、`MODEL_SOLVER_THINKING=disabled`、`KDD_DOC_CACHE_MODE=readwrite`、`KDD_QUALITY_FEATURES=""`
- **真实指标**：`78.9027 / 100`（36 满分 / 15 部分分 / 9 零分），官方整表 `40 / 60 (66.67%)`，教师参考 `75.6387 / 100`。
- **可比结论**：含 33 题历史复用与旧版目录结构，`compare_runs.py` 强制标记为 `diagnostic_only`。

---

## 离线专项整改与生产链路离线验证记录（非在线成绩）

### EXP-OFFLINE-C1C4-20261212
- **日期**：2026-12-12
- **验证层级**：单元测试 + 模拟 HTTPAdapter 传输层计次 + 真实 `zz_agent_v2.process_one_task` 离线仿真
- **覆盖重点**：A1～A3 严格 4 次物理上限/禁止重定向重试/失败立即中止；C1 `fee >= 80` 与遗漏 `country = USA` 降级 `unknown`；C2 续跑 `KDD_RUN_TIMEOUT=""` 回落 `'24h'`；C3 `KDD_TASK_WALL_SECONDS` 覆盖预处理阶段；C4 `evaluation.json` 预测 SHA256 防过期绑定。

### EXP-OFFLINE-D1D4-20261212
- **日期**：2026-12-12
- **验证层级**：纯离线（Mock HTTPAdapter / 真实 `zz_agent_v2.process_one_task` + DuckDB / 临时目录双评分快照 / `--dry-run` 预览）；**未调用真实 API、未启动第二次在线预检、未运行任何在线题目实验**
- **覆盖重点**：
  - D1/D2/D4.1：逐步路由与能力/准入分离（`ecnu-plus -> qwen4`、`ecnu-max -> deepseek-flash` 记为候选映射但准入 `BLOCKED`）、授权端点严格校验、128×128 RGB 探针与细粒度脱敏诊断、微秒+随机后缀报告防覆盖、异常路径预算保留。
  - D3：18 类生产链路语义回归（修复 `amt >= 80 or country = USA` 被 `AND` 覆盖、`amt >= 80 and country != CHN` 遗漏否定条件、字符串错值、括号内 `OR`、NULL 否定歧义与合法明细重复保护）。
  - D4.2：`evaluate_run.py` 输入快照冻结与评分中漂移/删除拒绝发布验证。
- **工程独立工具备注**：AGY 协作工具整改（H1，`tools/agent_collaboration/dispatch.py`）属独立工程维护，11 项模拟 CLI 测试通过；不涉及 KDD 运行时算法改动或在线成绩。原 `s401-audit` 历史失败记录保留未改，因当时未采集 stderr 无法事后确认根因。

---

## 在线模型能力预检记录（S4-01，非题目求解）

### EXP-PREFLIGHT-S4-01-20261212（唯一一次授权执行，结果 FAIL）
- **时间**：`2026-12-12T23:10:27+08:00`
- **端点与入参**：`https://chat.ecnu.edu.cn/open/api/v1`，请求 `MODEL_NAME=ecnu-plus`、`MODEL_VIDEO_NAME=ecnu-max`、`MODEL_API_PROFILE=openai`、`MODEL_THINKING_FORMAT=ecnu`、`MODEL_SOLVER_THINKING=disabled`
- **消耗与耗时**：总计实际发送 **3 次** HTTP 请求（`text: 2`, `video: 1`），总耗时 `1.686s`，退出码 `1`
- **结果明细**：
  - `text_tool_roundtrip`（`ecnu-plus`）：`status=PASS`（2 请求, `0.914s`, `http_status=200`, `finish_reason='stop'`），**实际返回 `response_model='qwen4'`** → 与官方公布的 Qwen4-35B-A3B 系列相符但精确响应别名仍待确认（`route_status='unverified'`）；
  - `multimodal_tool_roundtrip`（`ecnu-max`）：**`status=FAIL`**（1 请求, `0.77s`, `http_status=200`, `failed_step='step1'`, `finish_reason='tool_calls'`, `error_type='tool_call_mismatch'`, `error="step1 未返回有效 echo(text='CYAN') 及非空 id"`），**实际返回 `response_model='deepseek-flash'`** → 与官方公布的 DeepSeek-V4.1-Flash-1017 系列相符；原报告将颜色、工具名、参数与工具 ID 报错合并，不足以确认具体失败层级；
- **报告产物**：[model-check-20261212_231027.json](docs/optimization/preflight_reports/model-check-20261212_231027.json) 与 [docs/model-check.json](docs/model-check.json)（均原样保留）
- **结论与处置**：目前仍仅此 1 次在线预检且结果为 `FAIL`，**尚未执行第二次在线预检，严禁启动任何在线题目实验，真实分数提升尚未证明**。
