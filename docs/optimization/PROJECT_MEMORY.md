# KDD 项目长期记忆（PROJECT_MEMORY）

## 2026-12-14 第四轮待在线验证

三轮复核见 `EXPERIMENT_LOG.md` 首节。已将文档证据检查限定为抽取所选文档，跳过列表单列。当前 14 个离线脚本共 117 项。第四轮维持 P9 范围，先测完整覆盖和质量。没有同版本同配置 B0 时不能量化 B5 净收益。下一轮优先对照 B0、定位文档结构缺失，三路多数票仅完成历史诊断，不启用在线投票。

P10.1 已完成离线复核。唯一执行入口为 `docs/optimization/prompts/P9-B5一次跑完.md`。113 项离线测试和三轮五组历史回放通过，沙箱轮询限制见实验记录。新密钥仅确认已配置，未做真实预检。第二、三轮历史日志均有 `ecnu-max` 连续 5xx，监控时保留停机条件。新一轮按定向 14 题、独立 60 题顺序执行，原始 B5 目标仍为 60/60 和未舍入课程分至少 80。

用户主动中止并清理 `subset_20261214_021746_585623`，已更换密钥。保留残留记录，不计入完整实验。当前采用 [P9](prompts/P9-B5一次跑完.md) 的 B5 定向 14 题和独立公开 60 题。代码已调整字段修正证据、数值格式契约、重复探查提醒、候选归档与回退、同步与异步重试。尚未验证新密钥或本轮在线分数。历史对照仅作诊断。

2026-12-14 03:05 +08:00 完成 **P10 多方案融合重构与全套离线验收（纯离线，零真实模型调用）**：
- **架构与语义统一（F2/F3）**：在 [output_contract.py](champion/src/data_agent_baseline/tools_v2/output_contract.py) 中提取共享无副作用输出契约与列保护助手（`normalize_column_token`、`is_technical_aux_column`、`column_semantic_role`、`requested_column_semantics`、`question_requests_multiple_outputs`、`protected_column_indices`），修复“列出基金简称和基金中文简称”误删 `ChiNameAbbr`、“Which funds performed best? Return fund names plus annual returns.”误删 `annual_return` 及 `maximum and minimum` 误判 `ranked_list/top_n=1` 三类根因；在线 [output_finalize.py](champion/src/data_agent_baseline/tools_v2/output_finalize.py) 与离线 [refine_predictions.py](scripts/refine_predictions.py) / [source_checks.py](scripts/source_checks.py) 均复用同一语义真相源（单向 `scripts -> champion`）。
- **派生身份与入口统一**：`KDD_QUALITY_FEATURES` 与 `--refine` 保持严格正交（`--refine` 不等于启用 B5）；[refine_predictions.py](scripts/refine_predictions.py) 与 [benchmark_replay.py](scripts/benchmark_replay.py) 新增 `REFINEMENT_POLICY_VERSION='p10-v1'`、`derived_identity_sha256`、逐题 `input_prediction_sha256`/`change_reasons`/`unknown_notes` 及 `summary.json` 双评分器与源运行退出码绑定，且仅改离线规则不破坏历史运行回放验证。
- **全套离线回归与历史回放验收（F4）**：`bash scripts/test_offline.sh` 全部 **13 个**测试脚本（含新增反例/改写/换序/幂等/三类持续零分合成场景/派生身份篡改及端到端模拟求解→派生→双评分集成测试）、5 组 `--dry-run` 预览与 `git diff --check` 全数通过。
- **三轮历史全量五组离线回放前后对照（仅离线诊断，不代表新在线成绩；证据目录 `/tmp/kdd_p10_review_20261214_025559`）**：
  - 第一轮（`024810`, 51/60 诊断）：`raw 59.6273 (27/60)` 不变；`single` 重构前 `67.9330 (34/60)` → 重构后 **`68.2663 (35/60)`**（`task_391` 0.80→1.00，0 退化）。
  - 第二轮（`141031`, 60/60）：`raw 72.8583 (33/60)` 不变；`single` 重构前 `74.0695 (37/60)` → 重构后 **`74.4028 (38/60)`**（`task_391` 0.80→1.00，0 退化）。
  - 第三轮（`200209`, 54/60 诊断）：`raw 71.7223 (34/60)` 不变；`single` 重构前 `72.4723 (36/60)` → 重构后 **`74.4723 (38/60)`**（`task_196` 0→1.00、`task_391` 0.80→1.00，0 退化）。
- **下一轮唯一有效实验路线（待单独在线授权）**：按 [S4_EXPERIMENT_PROTOCOL.md](S4_EXPERIMENT_PROTOCOL.md) 与 [P9-B5一次跑完.md](prompts/P9-B5一次跑完.md) 执行：离线验收 → 新密钥双路预检 → B5 定向 14 题 → 独立 B5 公开 60 题 → 原始 B5 双评分（目标 60/60 且 ≥80） → 同源离线五组后处理消融 → 逐题分析报告。

2026-12-14 02:39 +08:00 完成 **队友分支 `origin/public60-refinement-20261212`（`732d510`）无损合并 + 第四轮通用修复整链离线验收**：
- 无损提取队友 4 个后处理/回放脚本并合并 5 个重叠文件，保留全部既有 S0～S3、D1～D4 与第四轮 5 项通用修复；全套 **13 个**离线测试脚本（含 `test_refinement.py`、`test_ecnu_routing.py`、`test_model_http.py`、`test_s1_validation.py` 等）、`--dry-run --refine --all` 与 `git diff --check` 全部通过。
- 在不消耗 API 的前提下，对既有第二轮（`141031`, 60/60）与第三轮（`200209`, 54/60）B5 输出运行 `benchmark_replay.py --compare-only`：Iter-2 课程分 `72.8583 -> 74.0695`（官方 **`33 -> 37`**，5 题提分、0 降分）；Iter-3 课程分 `71.7223 -> 72.4723`（官方 **`34 -> 36`**，3 题提分、0 降分）。
- 现已替换新 `.env` API Key，等待负责人确认立即启动统一主干在线验证（建议先跑第四轮 6 题快速门禁，通过后直接冻结运行 `B5 + --refine --all` 60 题全量）。

2026-12-13 23:19 +08:00 完成 **第三轮公开 60 题 B5 全量实验（`runs/baseline_20261213_200209_473110`）**：受末段 `23:17–23:19` 短暂网络抖动（`httpx.ConnectError` 无退避连续耗尽 5 次 attempt，导致 `task_48, task_85, task_389, task_398, task_402` 5 题缺失）及 `task_129` 耗尽 80/80 solver 请求配额影响，退出码 `1`、有效 CSV 覆盖 `54 / 60`，总体双评分 **`course_score_100 = 71.722333`、官方通过 `34 / 60`（`56.67%`，超第二轮 `33/60`）、满分 `34`、部分分 `11`、零分 `15`（其中已完成 54 题中零分仅 `9` 题、已完成 54 题均分高达 `79.69`、官方通过 `34/54 = 62.96%`）**。

未达到 `course_score_100 >= 80.0` 与 `60/60` 完整覆盖门槛，立即进入 **第四轮专项根因修复**（① 传输层 `ConnectError` 退避重试防断网丢题；② `output_contract` 排除 `how many <time/unit>` 防止 `scalar_count_recompute` 误伤如 `task_409`；③ 数值纯数字格式检查防止千分位逗号/单位污染如 `task_168`/`task_328`；④ 实体简称/展示列与单列名单约束修复如 `task_128`/`196`/`200`/`182`；⑤ 标量聚合提示澄清防止误丢极值列如 `task_336`）。

## 1. 当前状态与验证分级口径

- **代码基准**：`main @ bb50d52`（工作区含 S0～S3、A1～A3、C1～C4 及本轮离线整改 D1～D4 / H1）。
- **严格状态区分**：
  - **离线验证通过 / 生产链路离线验证通过**：
    - `S0-01`～`S0-03`、`S1`～`S3`、`C1`～`C4` 既有回归。
    - **D1（`scripts/check_model.py`）**：逐步路由独立核验（`step1_response_model` / `step2_response_model` / `route_consistency`）、分离 `capability_status` / `route_status` / `admission_status`、未确认别名与漂移/缺失均返回 `BLOCKED` 且非零退出、授权端点严格匹配 `/open/api/v1` 并拒绝对 userinfo/非443端口/query/fragment 放行。
    - **D2（`scripts/check_model.py`）**：128×128 RGB 纯色 PNG（仅 `RED`/`GREEN`/`BLUE`）、无泄露等权重候选提示词、17+ 类细分工具/响应诊断字段、脱敏错误与令牌不落盘、异常路径保留已消费请求数与 `requests_attempted`/`responses_received`。
    - **D3（`output_validate.py`, `output_contract.py`）**：最小规范化谓词对齐、修复“题面 OR 被 SQL AND 覆盖”与“遗漏 `!=`/`<>` 否定条件”两类假自证、括号内 `OR` 检测、字符串条件值与操作符校验、复杂混合逻辑/题面与知识冲突/NULL 未明确否定条件保守降级 `unknown`、`COALESCE` 混入未知值判硬冲突 `fail`、非标量 `raw_records` 接入 `query_scope_corroboration`；18 类生产链路回归离线通过。
    - **D4（`check_model.py`, `evaluate_run.py`）**：微秒+随机后缀预检归档防同秒覆盖；`evaluate_run.py` 临时目录冻结输入快照并对原始预测做评分前后漂移校验，漂移/删除拒绝发布 `evaluation.json`。
    - **H1（`tools/agent_collaboration/dispatch.py`，独立工程工具，不改变 KDD 运行时算法与实验身份）**：捕获 `stderr` 并仅持久化严格脱敏类别/长度摘要，记录 `failed_phase` / `error_type` / `exit_code` / `timeout` / `signal` / `stdout_json_valid` / `suggested_action` 与 `.failure.json`，模拟 CLI 离线测试通过。
  - **首次在线能力预检（2026-12-12，结果为 `FAIL`）**：
    - 报告文件：[model-check-20261212_231027.json](docs/optimization/preflight_reports/model-check-20261212_231027.json)（原始报告未改动）。
    - 总请求数：**3 次**（文本 2 次 + 多模态 1 次），总耗时 **1.686s**，退出码 `1`。
    - `text_tool_roundtrip`（`ecnu-plus`）：能力通过，服务端 `response_model='qwen4'`。
    - `multimodal_tool_roundtrip`（`ecnu-max`）：Step1 工具校验失败（`http_status=200`, `finish_reason='tool_calls'`, `response_model='deepseek-flash'`, `error_type='tool_call_mismatch'`）。
    - **重要说明**：ECNU 官方文档公布 `ecnu-plus` 底层属 Qwen4-35B-A3B 系列、`ecnu-max` 底层属 DeepSeek-V4.1-Flash-1017 系列，与响应模型名系列相符，但精确 HTTP 响应别名仍需人工/负责人确认（本轮仅记录为候选映射，未升格为 `verified_alias`）；且旧版报告合并了多种 step1 错因，不足以事后确认当时究竟是颜色识别、工具名、参数格式还是工具 ID 失败。
  - **第二次在线预检（2026-12-13，D6）** 记录于 `preflight_reports/model-check-20261213_002620_521667_7db399.json`。文本 HTTP 200，返回 `qwen4`，结束标记 `stop`，多模态跳过。
  - **第三次在线预检（2026-12-13，D6-R1，唯一授权执行并按 BLOCKED 收口）**：
    - 历史报告 `preflight_reports/model-check-20261213_003916_493585_c3070e.json`，单次标记 `.d6-r1-20261213-started` 已生成。
    - 总消耗：**4 次** HTTP 请求（文本 2 + 多模态 2），4 次响应均 HTTP 200，总耗时 **3.191s**，退出码 `1`。
    - 能力结果：`capability_status='PASS'`——文本（`ecnu-plus -> qwen4`，`step1_finish_reason='tool_calls'`，`step2_finish_reason='stop'`，`tool_call_count=1`，`step1_tool_valid=true`，`step1_has_text=false`，`step2_token_matched=true`）；图像（`ecnu-max -> deepseek-flash`，准确识别 128×128 `RED` 图且两步工具往返全部校验通过）。
    - 路由与准入：`route_consistency='consistent'`，但 `confirmed_aliases={}`，`qwen4` / `deepseek-flash` 仍仅在 `candidate_aliases` 中 → `route_status='unverified'`、`admission_status='BLOCKED'`、`status='BLOCKED'`（`stop_reason='route_admission_blocked:unverified'`）。
  - **第四次在线预检（2026-12-13 00:42:07，别名确认后重检，结果 `PASS`）**：
    - 报告文件：[model-check-20261213_004207_261932_5a9dea.json](docs/optimization/preflight_reports/model-check-20261213_004207_261932_5a9dea.json)（与 `docs/model-check.json` 一致）；4 次请求（文本 2 + 图像 2），`2.814s`，退出码 `0`，`capability_status='PASS'`、`route_status='verified_alias'`、`admission_status='PASS'`（图像准确识别 `BLUE`）。
  - **D7 六题冒烟对照组 B0（`runs/subset_20261213_004243_90627`，退出码 `1`，已触发停机）**：
    - 耗时 `2125.7s`，总 HTTP 请求 `376` 次（`solver=57`、`video_preprocess=30`、`video_result=10`、`doc_relevance=39`、`doc_prepare=207`、`table_relevance=33`）。Solver 消息统计 `1,391,265` tokens，不覆盖所有辅助请求。
    - 产物覆盖 **4/6**（`task_18`、`task_196`、`task_35`、`task_380`），双评分：`course_score_100=16.6667`、`official_task_accuracy=1/6`（仅 `task_35` 通过；`task_18` 行数不匹配 4 vs 3、`task_196` 值集不匹配、`task_380` 1 列变 3 列）。
    - 失败原因：`task_123` 与 `task_402`（`ecnu-max`）在 Solver 阶段 5 次 attempt 均因 `HTTP 400: Cannot use strict tool with non-strict tool in the same request` 失败；离线零请求已定位为 `search_conversation_history`（`strict=True`）与其余 5 工具（未设 `strict`）混用，`OpenAIModelProfile(openai_supports_strict_tool_definition=False)` 可彻底剥离混合 `strict` 定义。
  - **D7 B0 复跑（2026-12-13 01:42–02:10 +08:00，`runs/subset_20261213_014200_113798`）**：
    - 配置：`MODEL_NAME=ecnu-plus`、`MODEL_VIDEO_NAME=ecnu-max`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`KDD_QUALITY_FEATURES=""`、`KDD_REPAIR_LIMIT=0`、`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_MAX_STAGE_REQUESTS=500`、`KDD_TASK_WALL_SECONDS=2400`、`KDD_RUN_TIMEOUT=90m`，独立空缓存 `cache/d7_smoke_b0_20261213_0142/B0`，固定 6 题（`task_18,task_123,task_196,task_380,task_35,task_402`）。
    - 结果：退出码 `0`，覆盖 `6/6` 可读 CSV，0 次 `strict` HTTP 400、0 次 HTTP 429/5xx 重试；课程评分 `50.0 / 100`，官方整表 `3/6`（`task_123`、`task_35`、`task_402` 通过；`task_18`、`task_196`、`task_380` 为 0 分）；总 HTTP 尝试 `307 / 500`（`solver=43`、`auxiliary=264`、`repair=0`），已捕获 Solver token `1,138,922`（`input=1,133,273`、`output=5,649`、`cache_read=896,064`），总墙钟 `1802.2s`。
  - **D7 B5 冒烟（2026-12-13 02:22–02:48 +08:00，`runs/subset_20261213_022242_128373`）**：
    - 配置：全量开启 `KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair"`、`KDD_REPAIR_LIMIT=2`，其余参数及 6 题集与 B0 (`014200`) 一致，独立空缓存 `cache/next-subset_20261213_014200_113798/smoke`。
    - 结果：退出码 `0`，覆盖 `6/6`（全部凭据与 `validation_sha256`、`prediction_sha256` 校验一致），课程评分 **`82.0833 / 100`**，官方整表 **`4 / 6`**（`task_18`、`task_380`、`task_35`、`task_402` 通过；`task_196` 部分分 `0.925`、`task_123` 退化为 `0`），零分题 `1`（vs B0 `3`），总 HTTP 尝试 `287 / 500`（`http_retries=2`、`repair=0`），已捕获 Solver token `1,064,343`（`input=1,058,980`、`output=5,363`、`cache_read=825,984`），总墙钟 `1623.3s`。
    - 同源码 B0 vs B5 诊断对比（`compare_vs_b0`）：课程分 `+32.0833`（`50.0 -> 82.0833`），官方通过 `+1`（`3/6 -> 4/6`），零分 `-2`（`3 -> 1`），满足晋级门槛；`task_18`/`task_380` 翻正满分、`task_196` `0 -> 0.925`，但 `task_123` 由 `1.0 -> 0.0` 退化。
  - **第一轮 60 题 B5 全量（2026-12-13 02:48–06:47 +08:00，`runs/baseline_20261213_024810_137854`）**：
    - 配置：`KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair"`、`KDD_REPAIR_LIMIT=2`、`KDD_MAX_STAGE_REQUESTS=0`、`KDD_TASK_WALL_SECONDS=2400`、`KDD_RUN_TIMEOUT=24h`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`KDD_DOC_CACHE_MODE=readwrite`，独立空缓存 `cache/next-subset_20261213_014200_113798/full`。
    - 结果：退出码 `1`，有效 CSV 覆盖 **`51 / 60`**，双评分 **`course_score_100 = 59.627333`、官方通过 `27 / 60`（`45.0%`）、满分 `26`、部分分 `14`、零分 `20`**；总 HTTP 尝试 `2,995`（`solver=460`、`repair=69`、`auxiliary=2,466`、`http_retries=16`，其中 `doc_prepare=1,176`、`video_preprocess=388`、`video_result=208`），0 次 400/401/403/5xx；已捕获 Solver/Repair token `17,735,814`（`cache_read=15,980,096`），总墙钟 `15465.0s`。
    - 诊断对照（`compare_vs_shared_public60`, `diagnostic_only`）：vs `shared_public60_20261026`（`78.9027`, `40/60`, `9` zeros）：`improved=4`（`task_380`, `task_58`, `task_85`, `task_86`），`regressed=22`（含 8 题冷缓存 `doc_prepare` 2400s 超时未产出、1 题 `task_102` `IndexError` 崩溃、2 题 repair 退化 `task_269`/`task_267` 及多项列投影/字段简称问题）。
  - **第二轮修复与 8 题针对性在线验证（2026-12-13 13:22–13:51 +08:00，`runs/subset_20261213_132231_338774`）**：
    - 代码修复：`output_validate.py` 空 `queries` 防护；`zz_agent_v2.py` 异常/修复保护及相关表传递；`output_contract.py` 修复 `to each` + `"number of shares"` 误判与中文 `几(?:个|家|条|次...)` 漏判；`field_disambiguation.py` 通用词需引号、简介列归 `text`、`relevant_tables` 作用域裁剪、unknown 静音与高覆盖度字段降级；`doc_evidence.py` 只透出确认或诊断冲突。12 项离线测试全部通过。
    - 8 题结果（`task_102,269,267,18,123,215,371,380`，`KDD_TASK_WALL_SECONDS=5400`，独立空缓存）：退出码 `0`，覆盖 **`8/8`**，总 HTTP `425`（0 重试；`doc_prepare` 在 `task_267/269` 出现 2 次未登记 `ecnu-plus -> qwen4-35b-a3b` 响应已留痕），墙钟 `1894.3s`；课程评分 **`75.00 / 100`**、官方通过 **`6/8`**（`task_269` 0→100、`task_267` 72.5→100、`task_123` 0→100、`task_215` 0→100、`task_371` 45→100、`task_380` 100→100、`task_102` 恢复完整产出 0、`task_18` 仍 0）。
  - **第二轮公开 60 题 B5 全量（2026-12-13 14:10–17:11 +08:00，`runs/baseline_20261213_141031_356085`）**：
    - 配置：`KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair"`、`KDD_REPAIR_LIMIT=2`、`KDD_MAX_STAGE_REQUESTS=0`、`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_TASK_WALL_SECONDS=5400`、`KDD_RUN_TIMEOUT=24h`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`KDD_DOC_CACHE_MODE=readwrite`，独立空缓存 `cache/iter2_full60_20261213_135400`。
    - 结果：退出码 **`0`**，有效 CSV 覆盖 **`60 / 60`**，双评分 **`course_score_100 = 72.858333`、官方通过 `33 / 60`（`55.0%`）、满分 `33`、部分分 `13`、零分 `14`**；总 HTTP 尝试 `2,871`（`solver=542`、`repair=18`、`auxiliary=2,311`、`http_retries=2`，JSONL 记录 `qwen4=1,171`、`qwen4-35b-a3b=16`、`deepseek-flash=1,590`、`ecnu-max 503=10`（`15:47` 瞬时抖动后立即恢复）、`429=2`）；已捕获 Solver/Repair token `17,484,776`（`cache_read=14,764,288`），总墙钟 `11954.5s`；3 题触发 repair（`task_18`、`task_199`、`task_409`）。
    - 诊断对照（`diagnostic_only`）：vs 第一轮（`runs/baseline_20261213_024810_137854`）课程分 **`+13.231`**（`59.6273 -> 72.8583`）、官方 **`+6`**（`27/60 -> 33/60`）、零分 **`-6`**（`20 -> 14`）；vs 历史冻结 `shared_public60_20261026`（`78.9027`, `40/60`）差距 `-6.0443`（仍差 `80.0` 目标 `7.1417` 分）。
  - **第三轮优化与 8 题门禁验证（2026-12-13 17:25–17:50 +08:00，`runs/subset_20261213_172546_433492`）**：
    - 通用优化：`field_disambiguation.py` 跨表同角色/归一列名（`secu_abbr`≈`secuabbr`）兼容与多对多维度表跳过一对多硬错；`output_contract.py` + `zz_agent_v2.py` 在 `projection` 开关下补全全题型多余列/非笛卡尔标量聚合/英文 `'Yes'`/`'No'` 投影提示，在 `logic` 开关下增加 `JOIN` 保真、三值逻辑 `COALESCE` 与数值 `TRY_CAST` 护栏；`doc_evidence.py` 增加按 `record_id` 排除建议。12 项离线回归全过。
    - 8 题结果（`task_18,33,85,87,196,336,43,329`，独立空缓存）：退出码 `0`，覆盖 **`8/8`**，总 HTTP `330`（`0` 重试，`qwen4-35b-a3b` 9 次已留痕），墙钟 `1588.1s`；课程评分 **`75.00 / 100`**（vs R2 `23.96`，`+51.04`）、官方 **`6/8`**（vs R2 `1/8`）：`task_18`/`33`/`87`/`336`/`43`/`329` 全数 `100.0` 官方通过，`task_85`/`196` 仍 `0`。
  - **第三轮公开 60 题 B5 全量（2026-12-13 20:02–23:19 +08:00，`runs/baseline_20261213_200209_473110`）**：
    - 配置：`KDD_QUALITY_FEATURES="projection,logic,fields,document,video,repair"`、`KDD_REPAIR_LIMIT=2`、`KDD_MAX_STAGE_REQUESTS=0`、`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_TASK_WALL_SECONDS=5400`、`KDD_RUN_TIMEOUT=24h`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`KDD_DOC_CACHE_MODE=readwrite`，独立空缓存 `cache/iter3_full60_20261213_175100`。
    - 结果：退出码 `1`，有效 CSV 覆盖 **`54 / 60`**（`task_48, task_85, task_389, task_398, task_402` 5 题于 `23:17–23:19` 遭遇短暂 `httpx.ConnectError` 无退避连续失败；`task_129` 触发 `task_request_budget_exhausted` 80/80），双评分 **`course_score_100 = 71.722333`、官方通过 `34 / 60`（`56.67%`）、满分 `34`、部分分 `11`、零分 `15`（已完成 54 题均分 `79.69`、已完成零分仅 `9` 题）**；总 HTTP 尝试 `3,981`（`solver=585`、`repair=14`、`auxiliary=3,382`、`http_retries=19`），JSONL 记录 `2,792` 条（`200=2,758`、`429=21`、`503=13`（瞬态已自恢复）；`qwen4=1,164`、`qwen4-35b-a3b=123`、`deepseek-flash=1,471`、`ecnu-max=34`；provider_usage 累计 `45,544,408` tokens）；已捕获 Solver/Repair 消息 token `16,592,006`（`input=16,524,251`、`output=67,755`、`cache_read=14,069,632`、`turns=497`），总墙钟 `12517.2s`；3 题触发 repair（`task_111` 100、`task_123` 100、`task_409` 被 `scalar_count_recompute` 误伤 100→0）。
    - 诊断对照（`diagnostic_only`）：vs 第一轮（`024810`）课程分 `+12.095`、官方 `+7`（`27 -> 34`）；vs 第二轮（`141031`）在少 6 题的情况下官方仍 `+1`（`33 -> 34`），多题显著翻正（`task_18/24/87/102/111/285` 均 0→100，`task_259` 45→100，`task_33/328` 0→63）；vs 历史冻结 `shared_public60_20261026` 差距 `-7.1803`（待第四轮修复后重跑 60 题冲击 `>= 80.0`）。
  - **当前冻结全量阶段**：
    - 第三轮因末段 `ConnectError` 无退避丢 5 题及若干通用缺陷未达 `80.0` 与 `60/60`，转入第四轮定向修复与全量验证。
    - `s401-audit`（2026-12-12 AGY 历史失败记录）按原样保留；因其运行于 H1 整改前且未保存 stderr，无法事后确定其真实失败根因。
- **冻结基线与评分器（完全未改动）**：`runs/shared_public60_20261026/` 与 `runs/baseline_full_20261025/`（课程评分 `78.9027 / 100`，官方整表 `40 / 60 = 66.67%`），`DataSpace/evaluation/` 与 `run_compare_to_gt.py` 未改。
