# 实验记录（EXPERIMENT_LOG）

## 2027-01-01　ALPHA-08 定版核验

复核 [版本清单](../../results/alpha/release.json)、逐题表与原包摘要，检查 75 个运行文件与 pilot 指纹一致。离线 225 项及保真 9 项通过，完成 4、7、60 题启动预览。只做离线验收，未调用模型。保留原包与历史归档。

## 2027-01-01　ALPHA-07 双模型四题在线复测

实验 `alpha-pilot-bb0b81642230` 独立生成 9 份候选，三波用 82、80、18 次请求，预检另计 4 次。第 196 题追加第三份，第 259 题完成两次。首波原始 75 分、3/4，精修、简单投票、联合选答均为 100 分、4/4。预检外的 180 次中 175 条有用量记录，已记录 3,202,952 Token。无严格增益，未晋级。见[逐题对照](../../results/alpha/online4.csv)与[成本分析](../ALPHA_RELEASE.md)。

## 2027-01-01　ALPHA-06 预处理与预算控制

基于 839299a 的整合工作区。使用原 P15、P17 两轮及上次中止的四题试验，重建分段响应，全程禁用模型。225 项离线回归和 9 项保真测试通过。历史 427 列次的数值聚合对照全部一致，仍有 702 处文本差异。第 259 题已抽取的文档可本地处理全部 32 个非空计划列。早期测试暴露中文“两位小数”被误识别为纯去符号，已增加精度冲突检查。NaN 处理区分原始记录和 SQL 投影。运行命令及边界见[验收记录](../ADAPTIVE_DOCUMENTS.md)，数值见[统计](../../results/alpha/adaptive-docs.json)。

## 2027-01-01　ALPHA-03 文档质量核查主流程验收

基于 `839299a` 的本地改动。默认 `apply`，对照为 `audit`、`off`。单轮 60 题及统一入口 4、7、60 题预览共 12 种组合，保持角色路由及两个 P20 开关关闭。离线测试共 198 + 9 项，通过模拟抽取和 Solver 检查提示、无额外改值、缓存、报告故障、模式身份和跨阶段拒绝。故障模拟最初将保存函数的参数顺序写反，修正后验证降级。

历史 A/B/C 的 199 张文档表通过写入核查，生成 51 条建议，共 34 个题次。重新执行 `demo`，与定版 60 项选择和 240 份分支预测哈希一致。使用定版的 `reproduce_final.py` 在新回放上导出，提交 ZIP 逐字节相同。没有请求模型，不推断线上收益。完整命令、样本口径、限制见[预处理说明](../DOC_PROFILE.md)。

## 2027-01-01　ALPHA-02 双模型路由离线验收

基于 `bf0cbf8`，只恢复角色分工并加强路由核验。`scripts/data_agent.py preview --stage` 分别预览 pilot、confirm、full。即使传入旧 `task` 和颠倒的角色名，4、7、60 题的正式入口均解析为 max 主推理和 plus 主执行。与旧预览相比，p14、Lite、各波 99 / 340 / 4000 请求上限、并发与选答开关保持原值。

用 `selection/online.py` 的请求检查逻辑只读核验三份既有 `model_requests.jsonl`。下表计数为日志行数，不用作计费统计。按阶段核对请求的模型名，视频预处理允许两个模型。P15 按题路由，是用于检验能否识别旧配置的反例。

| 历史来源 | 日志行数 | Solver 请求 max / plus | 文档结构化请求 max / plus | 与新角色分工不符的记录 |
|---|---:|---:|---:|---:|
| P15 | 3208 | 331 / 249 | 819 / 576 | 1349 |
| P17 首轮 | 3298 | 763 / 0 | 0 / 1328 | 0 |
| P17 复验 | 3015 | 635 / 0 | 0 / 1186 | 0 |

`python scripts/data_agent.py demo` 重新精修并选择历史候选，60 个决策、240 份分支哈希和逐题表与原回放一致。未执行真实预检或推理。该结果验证角色校验和选答兼容性，不测量在线提分。

`KDD_ENV_FILE=.env.example bash scripts/test_offline.sh` 的 187 项回归和 `python scripts/quality_chain/test_chain.py` 的 9 项测试均通过。覆盖模拟传输、主循环模型传递、文档列转换、预检拒绝反例、阶段清单校验和显式按题对照。`python -I scripts/verify_alpha.py` 复核了发布的逐题统计。

## 2027-01-01　alpha 版本核对

从队友提交 010e67e 与整合源码分别处理 180 份既有预测，165 份精修输出字节相同。按题复核联合选择与固定三份一致。统一入口完成 4、7、60 题预览、离线回放、182 项主回归与 9 项质量链测试。没有新增在线推理。原版与整合版对照见[贡献分析](../ARCHITECTURE.md)，P24 既有三组试验见[停止依据](HISTORY.md)。

## 2027-01-01　P23-01 至 P23-03 替换与成本验收

5×60 与 3×46 份 single 核对哈希，另复评 300 份主序派生表。P15 85.3610 / 46，投票与 R2 都为 86.3055 / 48，7400 次历史请求。R3 3801 次，只得首答成绩。两个原测试套件 18 项通过。三路交叉审查，零新模型请求。见 [P23](HISTORY.md)。

## 2026-12-31　P22-05 历史离线复评

固定 P15、P17a、P17b，统一 single 后按 P22 取 136 份候选。P15 85.3610、46/60，相对多数 86.3055、48/60，联合 86.3748、47/60。历史请求估计 7400，完整三轮 9792。720 个次序题次保持原选择，12 种次序仅 6 种双分优于简单投票。159 项离线测试通过。详见 [报告](HISTORY.md) 和本机课程资料 KDD/P22-offline。

## 2026-12-31　P22-01 至 P22-03

P15 Lite task 路由，独立冷缓存，第一份 single、相同候选相对多数与 P21 联合互证。测试 141+8+10，360 表与 7200 个三源次序兼容。17:19 真实预检文本第一步 503，1 次请求，未发送任何业务题。两次间隔复核均 maintenance。小集、确认与全量尚未验收。见 [P22](HISTORY.md)。

## 2026-12-31　P21-01 至 P21-03

基于 a5af8f5 和现有工作区，五份 12 月退出 0 且 resume 无复用的完整归档，L15 复用 12 题单列。日期、证据和投影统一用 single。finalize 收益仅见已知开发案例。五源全部排列均值为首源 82.1527、45，队友 vote 84.7305、46.6，相对多数 88.0111、50.6，联合 89.3055、51.2。三源联合 85.0804、47.7，未优于相对多数。额外三份退出 1 归档只对照 46 题共同完成集。未调用模型。8 项单测、50,400 个提前停止对照、固定顺序直接复算 60 题通过。见 [协议和局限](HISTORY.md)。

## 2026-12-31　P20-01 至 P20-03

[报告](HISTORY.md)。五来源等权 52.08% → 85%，简单基线 82.08%，UCI 4/4 持平。199 张历史表，863 个候选格，整列准入回填 0。七组各 180 题次，P20 课程及官方均无净增益。两次回放文件一致，141+14+9 项测试通过。无真实请求。证据在本机 KDD/P20/format_verified、labels_final 和 solver_registered。

## 2026-12-31　P19 数据保真与结果验证

[入口和限制](../../scripts/quality_chain/README.md)。复核 180 份归档和 199 张抽取表，原始和 single 双评分逐题一致。P15 single 85.3610/46 不变。P17a 84.6665/47 → 84.6665/48，P17b 79.5278/43 → 80.1390/44。两项均为已知第 58 题的事后对照。整列解析五来源 52.08% → 85.00%，UCI 新来源 4/4，均持平显式配置。两次结果目录完全一致，9 项模块与 128 项项目离线回归通过，新增真实请求 0。完整证据在本机课程目录 KDD/P19/final。

## 2026-12-31 P18-01 探查与提交离线审计

[命令及数据](HISTORY.md)。180/180 轨迹通过既有脚本与预测校验，2,479 次工具调用。3 道查询变化、2 次同题提示后未改，仅供复核。scripts/test_query_transitions.py 14 项与 scripts/test_offline.sh 原有 128 项通过，新增真实模型请求 0。

## 2026-12-29 P17-06 恢复 P15 默认值和离线回归

基于 `a5af8f5` 的现有工作树。仅修改配置、启动与续跑入口、测试和说明，沿用 P17-03 的精修及评分代码。默认 ECNU 为 task、lite、p14、JOIN 0，并发 4/2，单题 80 轮和 5400 秒，阶段请求上限 5000，全量 24h。保留显式覆盖。本机并发两项同步调整，凭据未变。预检、启动与恢复仅做 `--dry-run`，真实模型请求 0 次。

- `bash -n scripts/run_tasks.sh`、`git diff --check` 和 `KDD_ENV_FILE=.env.example bash scripts/test_offline.sh` 通过，13 组 128 项。模拟请求覆盖按题与角色路由。合成数据在默认和显式 p14 下未调用证据挖掘器，在 p17 下各调用一次。有证据才增强提示。启动测试覆盖两种提示分别配合原始、single、finalized 及非法组合。
- 模板、本机、缺省文件各核对普通全量、Lite 全量加精修、预检、原地续跑四种预览。P15 的旧清单没有路由字段，按旧逻辑补作 task 后，当前 25 个配置字段一致，输入、ASR、服务地址和双评分器指纹相同，源码指纹不同。用相同目录占位文本重建归档提示，当前默认系统提示 9952 字符逐字一致。
- 每批在独立临时目录运行 `python scripts/benchmark_replay.py --compare-only OUT SOURCE`，再显式加 `--with-finalize` 运行第二组。先核对每题预测相对路径消除临时目录差异，再比较预测文件 SHA-256、阶段顺序、派生身份、逐题课程与官方评分。三批共 180 份源预测，六次回放结果与归档相符，源文件未变。P15、P17 首轮的 single 同时与早期 ablation/single 共 120 份文件逐字节一致。

| 历史来源 | raw | single | finalized | 相比 single 改写题数 |
|---|---|---|---|---:|
| p15_full_1215_0016_72895 | 75.7608 / 35 / 11 | 85.3610 / 46 / 7 | 85.3610 / 46 / 7 | 0 |
| p17_full_1228_2014_50417 | 74.9887 / 37 / 12 | 84.6665 / 47 / 7 | 89.6665 / 49 / 4 | 3 |
| p17_repeat_1229_0843_346 | 71.5415 / 35 / 13 | 79.5278 / 43 / 9 | 79.5278 / 43 / 9 | 0 |

各格依次为课程分、官方通过题数、课程零分题数。对照归档依次为 `runs/p15_refine_p17_03_offline_1229`、`runs/p17_03_refine_offline_1229`、复验目录下的 `comparison`。新增规则仅改变首轮第 24、87、168 题，泛化收益未获证实。未重新求解，不新增线上成绩。

## 2026-12-29 P17-05 独立全量重复实验

北京时间 08:43 启动 `runs/p17_repeat_1229_0843_346`，身份 `7ece02f1a00a38d9c973af0bbb7b7d48c438759c7a49002f539e13a292e2be67`。预检档案 `model-check-20261229_084245_871994_d30e0e.json` 4 次请求全部通过。P17-02 是上次运行，P15-07 是历史基准。复制 P17-02 的模型、并发、预算和 Lite 配置，入口为 `bash scripts/run_tasks.sh --lite --all --refine --name p17_repeat`。新缓存目录与本次运行同名，60 题全部待解，无续跑来源。执行身份中的源码差异只有启动脚本，P17-03 Refine 已核对一致。启动前 13 组 124 项测试通过。

比较方法在评分前确定。正式提交口径为 finalized，另报 raw 和 single。比较三轮各阶段的课程分、官方通过数、课程零分数，配对列出新增与失去通过的题目。稳定性看两轮 P17 的逐题通过一致率、共同通过数、课程分绝对变化及耗时。固定检查新增规则的改写与得失，包括开发题以外的变化。沿用 S4 原始和精修目标，分开报告，不按结果挑选版本。单次重复仅用于同题诊断。

### 退出结果

60/60 完成，复用 0，退出 0，独立目录缓存，自动三阶段评分及额外消融均成功。预检与正式运行分开计数。三轮 180 份有效完成凭据与输入、校验、评分器、规则身份均已复核。P17-04 所用两个历史参照不变，比较时使用同版规则。原版单源与最终输出的哈希逐题一致，自动精修与退出后消融中的 raw、single 也分别一致。正式 raw 和精修指标均未达标。

| 本轮阶段 | 课程分 | 官方通过 | 课程零分 |
|---|---:|---:|---:|
| raw | 71.5415 | 35 | 13 |
| dates | 73.0693 | 35 | 13 |
| projection | 71.9583 | 39 | 13 |
| evidence | 77.4915 | 38 | 9 |
| single | 79.5278 | 43 | 9 |
| finalized | 79.5278 | 43 | 9 |

本轮 single 改写 14 题，13 题提分，1 题同分，0 题降分。finalize 执行后改写 0 题。第 24、168 题本轮直接满足要求，第 87 题输出 True，官方通过、课程 0 分。新增提示仍只在第 24、33 题触发。两轮 P17 最终都比 P15 多通过 24、33、329、378，都失去 140、322。两轮 P17 共同通过 42 题，均未通过 10 题，判定一致 52/60。相对上次，本轮新增 48，失去 85、123、215、279、336、380、389。课程差 −10.1387，官方 −6。相对 P15 课程差 −5.8332，官方 −3。两轮 P17 融合平均 84.5972 分和 46 题，未复现稳定优势，保留 P15 参照。

预算计数 3,118 次 HTTP 尝试与 36 次重试，含主求解 644 次、辅助 2,474 次。响应事件 3,015 条，usage 合计 49,491,606 token，Solver 消息口径 21,745,700 token，避免相加。首次 run_solver 返回有效 CSV 共 54 题，第二次 6 题。收束触发、恢复、拒绝探查均为 0。程序 main_wall_s 为 15,215.60。系统时间 08:43:07 至 13:18:15，计时口径有差异。各题阶段累计 60,211.35 秒，含文档准备 32,141.34 秒、主求解 11,963.54 秒，阶段累计包含并发。

脚本 `scripts/test_offline.sh` 离线 13 组 124 项通过。独立评测数据位于本次目录的 `comparison/`、`ablation/` 和 `evaluation.json`。配对审计输出为 `repeat_report.json`、`repeat_scores.csv`。执行 `source scripts/env.sh` 后运行 `python -B runs/p17_repeat_1229_0843_346/verify_repeat.py` 只读复核，不发起模型请求。未按结果修改规则、补跑或选择答案。

## 2026-12-29 P17-04 P15 与 P17 同版精修回放

冻结 P17-03 规则，新增模型调用 0。P15 原始预测集合散列 `ed058bef9c12f892eb6a0975614649adcb03be818e70734b846e1cb1d9b9980a`。使用 `python scripts/benchmark_replay.py --compare-only --with-finalize runs/p15_refine_p17_03_offline_1229 runs/p15_full_1215_0016_72895` 生成独立目录，参照 `runs/p17_03_refine_offline_1229`。再次回放时指定新输出目录。P15 finalized 派生身份 `f68de1429d7ccb30b14b68e9e6f070619ff3f6df510608514bf27bd6922e5a91`。

已核对 120 份历史凭据、相同输入、评分器、λ、阶段顺序、策略和依赖散列，原始与旧精修各自 60/60 字节复现。运行 `source scripts/env.sh` 后可执行 `python -B runs/p15_refine_p17_03_offline_1229/audit_pair.py` 只读核验。逐题结果见各自 scores.csv，配对汇总见 P15 离线目录 comparison.json。

| 组别 | P15 课程 / 官方 / 零分 | P17 课程 / 官方 / 零分 | P17 课程差 | 官方增 / 失 | 课程符号翻转 p / 官方精确 McNemar p |
|---|---|---|---:|---:|---:|
| raw | 75.7608 / 35 / 11 | 74.9887 / 37 / 12 | −0.7722 | 6 / 4 | 0.8643 / 0.7539 |
| single | 85.3610 / 46 / 7 | 84.6665 / 47 / 7 | −0.6945 | 4 / 3 | 0.8589 / 1.0000 |
| finalized | 85.3610 / 46 / 7 | 89.6665 / 49 / 4 | +4.3055 | 5 / 2 | 0.2097 / 0.4531 |

P15 追加规则改变 0 题，87、168 原已达标，24 单值错误无法投影修复。P17 只改已知三题。去掉这三题后按 57 题重算，原始差 +2.6960 分及 +3 题，精修差 +2.7777 分及 +2 题。该事后子集和双侧配对统计只作诊断，未验证未见题泛化。

归档求解脚本显示 33 关联基金档案，12,962 个唯一简称中 2 个代码变化，回报率全同。24 使用精确奖名与年份限制后还需要投影。只有 24、33 实际触发新增提示。378 按公司去重而非计申报条数，329、336 主要改变提交粒度，140、322 失去通过。两轮模型分工和提示同时变化，单次历史推理主程序耗时 +64.37%，响应 usage 合计 +19.51%，无法确认独立模块增益。沿用 D-035，默认行为不变。

## 2026-12-29 P17-03 同源 Refine 离线复评

只读 `runs/p17_full_1228_2014_50417`，使用 P17-02 的全部 60 份预测，新增模型请求 0。原始预测集合 SHA-256 为 `45d7abd8fabe40122946eb9766c3853294e7abd9078ee069afaa4b96195485e5`。在 a5af8f5 工作树上追加可选的 `finalize`。先生成全部变体，再由原有两个评分器各自读取冻结快照。代码散列和来源见各组 `replay.json`，新组派生身份为 `0d3ec3b796d0773511444f1f43b9b0836c90841eb1c6843fec36fe39ce3618d6`。

| 同源组 | 课程分 | 官方通过 | 课程零分 | 相对上一组改写 | 课程升 / 降 / 改写同分 |
|---|---:|---:|---:|---:|---:|
| raw | 74.9887 | 37/60 | 12 | — | — |
| single | 84.6665 | 47/60 | 7 | 15 | 14 / 0 / 1 |
| finalized | 89.6665 | 49/60 | 4 | 3 | 3 / 0 / 0 |

- 第 24 题已算出 14，但多交了分年明细。旧版依赖唯一记录 ID 的计数规则不适用。核对 3 + 4 + 0 + 3 + 4 = 14 后，仅投影已有合计。课程 0 → 1，官方 0 → 1。
- 第 168 题为单列带币种金额。去掉已核实的同一单位和千分位，逐行以 Decimal 比较，30 个数值和顺序全部保持。课程 0 → 1，官方 0 → 1。
- 第 87 题只将 `yes` 写成 `Yes`，课程 0 → 1，官方维持 1。大小写属于约定，未改变判断。
- 其余 57 题相对 single 的 CSV 字节和双分完全相同。剩余课程零分为 200、208、300、328。三题均是开发前已知案例，其他题没有新增收益。新组数值达到精修目标线，原始和原 single 结论保持，未验证泛化或在线能力提升。

复评输出位于 `runs/p17_03_refine_offline_1229/`，含 `summary.json`、`scores.csv` 和各组独立预测与评分。以下命令为复现方式，自动使用新目录。

```bash
source scripts/env.sh
unset MODEL_API_KEY OPENAI_API_KEY
export KDD_ENV_FILE=.env.example PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1
python scripts/benchmark_replay.py --compare-only --with-finalize \
  "runs/p17_03_offline_$(date +%Y%m%d_%H%M%S)" runs/p17_full_1228_2014_50417
```

复核 60 份凭据、验证记录、输入和输出哈希、评分器身份、λ 与逐题双分。重建的 raw 与历史原始、single 与历史 ablation/single 均 60/60 字节一致。再次应用收尾规则，60/60 不变。`python scripts/test_refinement.py` 24 项、`bash scripts/test_offline.sh` 13 组共 123 项均通过，前者包含在后者中。另做固定种子 61229 的临时合成检查，100 轮各 8 项，覆盖合计位置和列序、分组、合计不符、货币精度、原样格式、分隔非法、布尔格式及明确小写，800/800 通过。

## 2026-12-29 P17-02 双模型与按证据启用的求解提示

公开 60 题一次全量，`runs/p17_full_1228_2014_50417`，身份 `3d29d1702fcc9e254695ed7ca3532fbfbbaf6284097062fd64fc63d75b47cb55`。与 P15 R6 对齐题单、输入、ASR、端点和评分器。配置变化为 roles、ecnu-max 推理、ecnu-plus 执行及 p17。Lite，JOIN 诊断 0，4 个任务和 2 个并发请求，独立空文档缓存 readwrite，80 次 Solver、单题 5,400 秒、全量上限 5,000 次和 24 小时。角色预检独立 4 次通过。退出 0，60 份提交与校验摘要通过，零复用。运行代码以该目录下 source.tar.gz 为准。

| 同轮派生 | 课程分 | 整题通过 | 零分 |
|---|---:|---:|---:|
| raw | 74.9887 | 37 | 12 |
| dates | 76.5165 | 37 | 12 |
| projection | 75.4303 | 42 | 12 |
| evidence | 82.6970 | 42 | 7 |
| single | 84.6665 | 47 | 7 |

P15 → P17 原始通过 35 → 37（6 胜 4 负），精修通过 46 → 47（4 胜 3 负）。精修新增 33、329、336、378，失去 140、168、322。精修课程分降低 0.6945，零分保持 7。两阶段均未达协议目标。两道触发题中，33 的跨表代码核对与最终脚本一致，保留全部事实行，0.6333 → 1 且通过。24 调整了精确枚举范围，但给出年度和合计，仍为 0。其余 58 题使用 p14，精修通过净变 0。不能将同时变化的模型分工和提示拆分归因。

全量 HTTP 尝试 3,412，重试 30，主求解 771，辅助 2,641。主程序 main_wall_s 为 20,927.20，P15 为 12,731.86。Solver 捕获 28,419,808 token，响应 usage 合计 58,923,160，两个口径不可相加。无收束、恢复或误拦记录。退出后使用 evaluate_run.py 和 benchmark_replay.py 五组复算。原始评分见 evaluation.json，配对见同目录下 paired.csv 与 paired.json。可执行 `source scripts/env.sh` 后运行 `python -B runs/p17_full_1228_2014_50417/verify_pair.py` 复核已退出数据，不调用模型。

## 2026-12-28 P17-01 角色路由离线验证

使用 .env.example 和模拟 HTTP 运行 bash scripts/test_offline.sh，13 组 116 项通过。check_model.py、run_tasks.sh --lite --all 与 resume_current_run.py 的 --dry-run 对默认角色、旧路由和自定义角色分别一致。三种运行身份互异，导入不匹配的模拟试验被拒绝。未调用真实模型，费用、能力和成绩均未实测。

## 2026-12-15 P16 断点恢复与 P15 回退

- `baseline_lite_1215_1721_290576` 退出 0，复用下述 12 题，新跑 48 题，覆盖 60/60。原始 75.4377 / 31 题通过 / 11 个零分；融合 82.2223 / 42 题通过 / 9 个零分。恢复会话 3514 次 HTTP 尝试，含 700 次重试。非独立冷启动，不作单模块归因。
- 恢复 P15 归档内全部 87 个文件，运行身份记录的 56 个源码哈希匹配。临时目录离线回放 P15，五组预测、`scores.csv` 与 `summary.json` 均与原归档一致。不重跑在线实验。

## 2026-12-15 P16 公开 60 题 · 中断，未发布最终成绩

- 本机 `runs/p16_full_1215_1454_274680`，14:54 启动，17:09 人工中断，退出码 130。`lite / p14 / JOIN=0`，任务与请求并发 4/2，进程请求上限 5000。身份 `33951d3e72bdd474f8390b46dbe0d55b996ed2e8dfc1fc3a02da5a3f8defc863`。
- 日志记录 751 次 HTTP 响应：514 次 200、237 次 429，出现 `quota_exceeded`。这是响应计数，不能据此计算总发送次数或剩余额度。
- 只读复核运行身份、`final_policy`、有效凭据和预测哈希：12/60 有效，48 题未完成。临时副本可按单源策略处理这 12 份预测。原目录无已发布的 `final/`，不把部分均分当全量成绩。
- 首次运行保留原目录；后续恢复另建目录，见上方记录。

## 2026-12-15 P16 离线融合验收（0 次模型请求）

- 在临时副本使用 R6 `p15_full_1215_0016_72895` 原始预测。实时与退出后 60 道题的双分一致，最终 CSV 指纹全部与归档 `ablation/single` 一致。融合 85.3610、46/60、7 个零分；原始 75.7608、35/60。六个更早来源各五组 `benchmark_replay.py` 的 `scores.csv` 仍匹配冻结哈希；规则源码重构改变派生身份，不要求摘要逐字节相同。
- 用 R6 留存抽取表验证：62 个 NaN 不再送入转换，原标记保留；同单位金额在缺转换和仅去逗号两种路径都得到纯数值，整列可直接转换时未请求生成脚本。不能据此推断在线得分。
- 三入口预览、`git diff --check` 和定向测试通过。`bash scripts/test_offline.sh` 13 脚本 114 项通过（沙箱原生异步等待停滞，临时限制单次 epoll 等待 50ms；不修改断言或项目超时）。未启动新全量。

## 2026-12-15 P14-08R / P15-01～05 离线验收与 P15 联合候选公开 60 题全量实验

- **P14-08R & P15 离线开发验收（0 在线请求）**：
  - `doc_tools/fanout_struct.py`（SHA256 `14e706763f40...`）：在 `_validate_normalized_value` 加入中文四字年/月日解码与唯一公历校对、纯年月/区间保护，R1–R5 五轮留存样例实测 **805/805 正例全部通过、88/88 错转全部拒绝**；`apply_column_normalize` 扩展严格 schema 显式数值列去千分位兜底（R5 67 残余列覆盖 60 列、保守保留 7 个混单位/文本列）。
  - `scripts/diagnose_doc_extraction.py`（SHA256 `bc5a3b1deed7...`）：纠正首轮否票覆盖最终多数投票与落库表问题，R1–R5 `mis_skipped` 由 36 降至 `0`（标出 39 例冲突，含 R5 19 例）。
  - **全量原生离线回归**：`unset MODEL_API_KEY && KDD_ENV_FILE=.env.example bash scripts/test_offline.sh` 耗时 `1m21s` 退出 `0`，**13 脚本 113 项测试全部 OK**；六来源各五组历史同源回放与 [p14_replay_freeze.json](p14_replay_freeze.json) 100% 一致；三入口 `--dry-run` 与 `git diff --check` 通过。
- **单次真实模型能力预检（4 HTTP）**：
  - 正式报告：本机 `model-check-20261215_001519_872171_68750c.json`（另先在无外网沙箱内发生 1 次 `ProxyError` 未发包：`model-check-20261215_001438_552496_731173.json`）。
  - 实际发送 4 次 HTTP（文本 2 + 多模态 2，全部 HTTP 200，`4.414s`），`status=PASS`、`capability_status=PASS`、`admission_status=PASS`、`route_status=verified_alias`、`ecnu-plus -> qwen4`、`ecnu-max -> deepseek-flash`（识别 `RED`）。
- **唯一公开 60 题全量实验（联合候选，`runs/p15_full_1215_0016_72895`）**：
  - **授权范围**：按授权跳过 `P14-09` 四组在线小集与 `P15-06` 在线配对，`--lite`、`KDD_SOLVER_PROMPT=p14`、`KDD_JOIN_DIAGNOSTICS=0`、`KDD_REPAIR_LIMIT=0` + P14-08R/P15-02，独立空缓存、零预测复用（`reused=None`）。**未做单模块因果归因**。
  - **工程完整度**：`exit-code.txt=0`，墙钟 **12,731.9s（3h32m23s）**，覆盖 **60/60**（`snapshot_verified=true`），`manifest_identity_sha256=eee75d43fa61d1c1a96e797d8288c3a427e41f24a057b113c04c366a66bb4f87`，`predictions_sha256=ed058bef9c12f892eb6a0975614649adcb03be818e70734b846e1cb1d9b9980a`。
  - **HTTP 与 Token 统计**：`total_http_attempts=3,262`（远低于 `5000` 上限，含预检合计 `3,266 / 5,004`），`solver_requests=580`（尝试 585）、`auxiliary_requests=2,677`、`repair_requests=0`、`http_retries=34`；`model_requests.jsonl` 记录 `3,208` 条响应（`200=3,204`、`429=4`、`5xx=0`；`qwen4=1,153`、`qwen4-35b-a3b=25`、`deepseek-flash=2,026`、`''=4(429)`）；Token 输入 `20,869,800`、输出 `99,303`、`cache_read=17,660,032`（**84.62%**）。
  - **双评分与同源五组消融（`runs/p15_full_1215_0016_72895/ablation`）**：
    - 原始 **`raw`**：**`75.7608` (`75.760833`) / `35/60` (`58.33%`)**，full=35 / partial=14 / zero=11（未达 `≥80 / ≥40 / ≤8`；相对 R5 `77.0307 / 33/60` 为 `-1.2698` 分、`+2` 官方通过；相对 `CHAMP 78.9027 / 40/60` 为 `-3.1418` 分、`-5` 官方）。
    - **`dates`**：`76.9832` / `36/60`（full=37/part=12/zero=11，改 3 升 2 降 0 同 1）。
    - **`projection`**：`77.7497` / `39/60`（full=39/part=11/zero=10，改 6 升 6 降 0）。
    - **`evidence`**：`82.0110` / `39/60`（full=39/part=13/zero=8，改 6 升 6 降 0）。
    - 冻结 Refine **`single`**：**`85.3610` / `46/60` (`76.67%`)**，full=47 / partial=6 / zero=7（改 15 升 14 降 0 同 1；课程分达到 `≥85`，官方距 `≥49` 差 3 题、零分距 `≤6` 多 1 题）。
  - **关键实测证据**：保护题 `task_35`、`task_184`、`task_312` 全部 `100.0/True`（0 退化）；中文日期通过 1,086 条并精确拦截 `task_389`/`task_279`/`task_269` 错转（`task_389` `raw` 官方 PASS、`single=100/True`）；schema 兜底清洗 13 列；新发现 `task_402` `'NaN' -> value_erased` 阻断同列有效值及 `task_208` 单位后缀问题；详见 `runs/p15_full_1215_0016_72895/report.md`。

## 2026-12-14 P15-00 五轮预处理审计

仅离线。对 R1–R5 抽取摘要、结果样例、最终投票和 SQLite 交叉检查，36 个已进入抽取的条目被诊断为跳过，34 个可核实非空表。独立日历比对发现 805 个正确转换在当前实现会被拒绝，另有 88 个错误转换必须继续拒绝。合成闰日经探针和写表复现，原文 `TRY_CAST` 为空。P14-09 先等 08R 修复重冻。

R5 同源回放 `scores.csv` 与冻结一致。用 389 原查询做日期与金额四格输入对照，原始 CSV 字节一致，修复明确月末使官方通过，课程分四组均为 63.33。方法与局限见 [P15 方案](../../intro-plan/optimize-plan/P15-预处理保真与提分验证.md)。未改生产代码、历史运行、冻结 Refine 或评分器，未启动预检或在线题目。

## 2026-12-14 P14-R 离线复核与候选修订

**可向老师汇报的进展**

我们已完成文档数据保真、关系查询规划和实验对照工具的离线修订。复核发现，自动转换程序可能将第二季度改写为年末，连接诊断也可能将未匹配的重复键判为多对多。修复后相关反例及全套 110 项测试通过，六轮历史数据的 30 组离线回放保持一致。最近一次在线 Lite 原始成绩为 77.0307 分、33/60，独立后处理为 84.9998 分、48/60。新候选已冻结，下一步用预登记的 13 题比较四种配置，检验改进能否在真实模型上复现。

**复核记录**

- 未调用真实模型。文档与比较专项原生通过。沙箱中两项异步专项原生等待 60 秒超时，完整 `bash scripts/test_offline.sh` 沿用进程外 `sitecustomize` 将 `EpollSelector.select` 单次等待限制为 50 毫秒，13 个脚本 110 项通过，未修改项目等待逻辑。正常环境仍需原生复跑。
- 新增失败样例覆盖季度越界、季度初误拦、明确日与月末、部分年月、编号丢零；JOIN 测试覆盖非匹配重复键、聚合与 LIMIT。对正常求解入口新增输入摘要断言。比较器支持 `per_task` 列表并分离 Solver 请求与全阶段物理发送，保留精确十进制，无法证明原因时标记未解析关系差异。
- 使用 `.env.example` 预览预检、恢复及四组启动。临时目录独立重跑六来源五组，所有 `scores.csv`、`summary.json` 哈希与 P14 冻结一致。R4 对 R5 比较导出 60 行，R5 全阶段合计 3209 次，评分器分歧 58、87、103、328。历史输入没有完整摘要，不能归因单一模块。
- [预登记与冻结](S4_EXPERIMENT_PROTOCOL.md)覆盖 13 题、四组配置与成本估计。P14-09 和 P14-10 均未启动。

## 2026-12-14 P14-02～P14-08 离线研发验收与冻结复核（0 在线请求）

- **在线消耗**：0 次真实 API 请求（未运行预检与在线小集，按协议停在 P14-09 前）。
- **全量原生离线回归**：在正常环境中执行 `unset MODEL_API_KEY && KDD_ENV_FILE=.env.example bash scripts/test_offline.sh`，耗时 58s、退出码 0，13 个测试脚本共 108 项测试全部 `OK`（12+6+4+10+7+8+11+6+19+3+3+5+14=108，无跳过、无删减 assertions）；改造前基线运行耗时 52s、103 项全通，确认 Codex 沙箱 125s epoll 超时问题在本机正常环境不复现。
- **六来源各五组同源回放核验**：将六组历史运行重新回放至 `/tmp/kdd_p14_replay_JbGtNJ` 后逐一比对 [p14_replay_freeze.json](p14_replay_freeze.json)，`ALL_SIX_FROZEN_REPLAYS_IDENTICAL: True`（所有 `scores_sha256`、`summary_sha256`、`single_identity_sha256` 与课程/官方分数 100% 匹配，原始与派生口径严格分离，无 P14 在线实验分数）。
- **三入口预览与策略切换验证**：
  - `check_model.py --dry-run`（默认 `b0 / champion / join=0`）退出 0；
  - `run_tasks.sh --lite --all --dry-run`（`lite / champion / join=0`）退出 0；
  - `KDD_SOLVER_PROMPT=p14 KDD_JOIN_DIAGNOSTICS=1 bash scripts/run_tasks.sh --lite --all --dry-run`（`lite / p14 / join=1`）退出 0；
  - `resume_current_run.py runs/baseline_lite_1214_1635_832116 --dry-run` 退出 0。
  - 旧开关拒绝核验：`--b5` 退出码 2、`KDD_SOLVER_PROMPT=p15` 退出码 2；不带 `--lite` 时 `KDD_QUALITY_FEATURES=projection,logic` 与 `KDD_REPAIR_LIMIT=2` 均退出码 2（注：显式传 `--lite` 时 `run_tasks.sh` 预设会把对应标志显式覆盖为 `--lite` 安全值并返回退出码 0）。
- **离线错误分类（R5 60 题诊断参考，非在线新成绩）**：`scripts/compare_runs.py` 新增 `classify_prediction_errors` 对 R5（`runs/baseline_lite_1214_1635_832116`）统计多标签成因：`column_mismatch=15`、`row_count_mismatch=7`、`format_mismatch=6`、`order_mismatch=5`、`duplicate_or_pairing_mismatch=4`；无报错精确匹配 25 题，存在 4 题评分器分歧（`task_58`、`task_87`、`task_103`、`task_328`）。
- **提示词与候选文件 SHA256 指纹**：
  - 提示长度：`champion=9849` 字符、`p13=9832` 字符（`-17`）、`p14=9963` 字符（较 `champion` `+114`，较 `p13` `+131`）。
  - `champion/src/data_agent_baseline/agents_v2/solver_agent.py`: `a17b0351df1ff970c8d136ed978e729926ef495d1acc61281f2b87a0dc4b1b13`
  - `champion/src/data_agent_baseline/tools_v2/quality_config.py`: `6c3c0bed411afec64b98decbe30afee64ba2b9651aee27009b3fbfc55320b9ea`
  - `champion/src/data_agent_baseline/doc_tools/fanout_struct.py`: `257b7fa9a38556b11b1b10d8eade7201945c7ff99add0938b10b77fc71814ee8`
  - `champion/src/data_agent_baseline/tools_v2/explore_tool.py`: `47e604ad4b5defaa845aebaa57eb12d05d2b73aa1681cd5ba5c299dd15057564`
  - `champion/src/data_agent_baseline/zz_agent_v2.py`: `be232ea14979d7f13f75b587fcd26788b6691a7476b0ce44d35d4d4f7905e3ad`
  - `scripts/diagnose_doc_extraction.py`: `1dbed33fd7361b12892a637ecac9f4d9a08485bc8fff1ddd6e18eee7cd13b8be`
  - `scripts/compare_runs.py`: `3d240eb8bf9409a35226ac13886bf66ace5e45c106f12bd8e71fa028ec033c7b`
  - `git diff --check` 退出码 0。

## 2026-12-14 P14-00/01 独立回放与运行隔离

- 在工作区版本上逐源执行 `python scripts/benchmark_replay.py "$NEW_DIR" "$SOURCE_RUN"`。原始基线、R1–R5 各自 5 组，360 个原始题位的课程和官方逐题结果与旧归档相同，缺题计零。未使用跨来源投票。见[指纹](p14_replay_freeze.json)与[分项结果](../../intro-plan/optimize-plan/诊断证据与实验边界.md)。
- `KDD_ENV_FILE=.env.example` 下八种 `bash scripts/run_tasks.sh --all --dry-run` 组合与预期一致。离线测试覆盖三入口解析、运行身份、工具定义与附加查询开关。无真实模型调用，无新在线成绩。
- 本沙箱原生 `bash scripts/test_offline.sh` 在首个 HTTP 模拟脚本两次外层超时（125 秒、105 秒）。仅在测试进程中通过临时 `sitecustomize` 将 `EpollSelector.select` 单次等待限制为 50 毫秒，原套件 13 脚本 103 项通过。未修改项目事件循环或测试断言。原生全套仍待正常环境复测。
- 原生单独复测中，配置身份 8 项、正式比较 6 项、P14 工具隔离和 P13 JOIN 诊断各 1 项通过。Lite 和生产矩阵两个脚本整体执行各触及 40 秒外层超时，尚未确认等待原因。`git diff --check`、活动文档链接、CSV 依赖及回放文件哈希核对通过。

## 2026-12-14 22:15 +08:00 P13 减法式修正与 Champion vs Lite 九题取证审计（0 在线请求）

- **专项审计（`docs/optimization/P13_LITE_VS_CHAMPION_AUDIT.md`）**：
  - 全量对照：`CHAMP`（`78.9027`, `40/60`, 11 列错 / 5 行错）、`R4`（`78.2777`, `39/60`, 9 列错 / 6 行错）、`R5`（`77.0307`, `33/60`, 15 列错 / 7 行错）；R5 15 道列数错误中有 11 题严格多于 CHAMP（12 题多于 R4）。
  - 九题严格归因：`task_33`（`INNER JOIN mf_fundarchives` 丢行 + 缺少上游 JOIN 告警，非 Lite）、`task_87`（`'yes'` 官方已 PASS vs 课程评分大小写敏感，非 Lite）、`task_103`（`CHAMP retained_ecnu_plus` vs `R4/R5 deepseek-flash`，R4/R5 同行为，非 Lite）、`task_389`（R5 空缓存文档重抽 `enddate_final=2006-12-31` 及千分位逗号，非 Lite）、`task_44/168/362`（高度可能受 Lite 重写最小列与反复加入 `要求ID则保留` 诱导 + 采样波动）、`task_336/378`（题意/视频口径理解与模型采样为主，可能受 Lite 强调分型影响，证据仍不足以单因归责）。
- **减法精简（`D-025`）**：
  - 回退 `solver_agent.py` `_LITE_PROMPT_REPLACEMENTS` 整段“列选择/口径决策”重写、`scaffold_tool.py` 多项口径清单与 `result[['业务列1']]` 注释、`zz_agent_v2.py` `video_rules` 第 5 条及 `video_result_agent.py` `STEP1/STEP3` 提示扩写；保留 5 处 1 行事实修正（`lite_chars=9,832 < b0_chars=9,849`，`-17` 字符）、代码级视频单位护栏、只读 `diagnose_join_coverage`、工程收敛/哈希/HTTP 护栏及独立离线 Refine。
  - 自 `HEAD (251903e)` 累计净变化：`51 files changed, 1014 insertions(+), 13178 deletions(-)`；自原 Champion (`bb50d52`) 累计 `champion/src/data_agent_baseline/` 净减 `3,926` 行（`+1605 / -5531`）。
- **严格隔离提示**：R1–R5 五组回放收益（`R5 single 84.4860 -> 84.9998 (48/60)`）全部归属离线 `--refine`，**不代表减法后 Lite 在线原始分已提升**；原始在线效果留待后续受控在线验证。

## 2026-12-14 22:00 +08:00 P13-01～P13-06 离线研发验收与 R1–R5 全 300 题位同源回放（0 在线请求，0 退化）

- **离线回归与启动预览**：
  - `KDD_ENV_FILE=.env.example bash scripts/test_offline.sh`：**13 个脚本全部原生通过**（含 `test_refinement.py` 19/19、`test_doc_diagnostics.py` 3/3、`test_p12_lite_and_convergence.py` 12/12）；`git diff --check` 退出码 `0`。
  - 4 组 `--dry-run` 预览（`check_model.py --dry-run`、`run_tasks.sh --lite --focus14 --dry-run`、`--lite --all --dry-run`、`--lite --all --refine --dry-run`）全部退出码 `0`；旧开关 `--b5`、`KDD_QUALITY_FEATURES=projection,logic` 及非 `--lite` 下的 `KDD_REPAIR_LIMIT=2` 均退出码 `2` 清晰拒绝。
- **R4 / R5 只读文档诊断复核 (`diagnose_doc_extraction.py`)**：
  - R4（`baseline_1214_0341_626725`）：`proven_missed_section_or_records` `1 → 0`（`task_257/mf_awards` 的 `22957` vs `2957` 从误报漏抽改判 `unknown / id_numbering_mismatch_or_variant`），`verified_complete` `24 → 28`（`unknown=25`, `naturally_empty_or_sparse=5`, `skipped_by_relevance=227`, `no_docs=1`, `cache_source fresh=58`）。
  - R5（`baseline_lite_1214_1635_832116`）：`verified_complete=26`、`unknown=26`（含 `task_257` `id_mismatch`）、`naturally_empty_or_sparse=4`、`parse_or_extract_failed=3`、`skipped_by_relevance=226`、`no_docs=1`、`cache_source fresh=56`。
- **R1–R5 全新临时目录五组同源离线回放 (`/tmp/kdd_p13_replay_20261214_215729/r{1..5}`, 共 300 题位)**：
  - **5 轮 `raw` 逐题 0 漂移**；`dates` / `projection` / `evidence` / `single` 全部 **0 退化**（课程分退化 0、官方退化 0）：
    - **R1 (`51/60`)**：`raw=59.6273 (27/60)` 不变；`projection 59.9330(30/60) → 60.0163(31/60)`、`single 69.1830(36/60) → 69.2663(37/60)`（新增 `task_362` 95.00→100.00 PASS）。
    - **R2 (`60/60`)**：`raw=72.8583 (33/60)` 不变；`projection 73.2362(37/60) → 73.2917(38/60)`、`single 76.1528(40/60) → 76.2083(41/60)`（新增 `task_322` 96.67→100.00 PASS）。
    - **R3 (`54/60`)**：`raw=71.7223 (34/60)`、`projection 71.9445(37/60)`、`single 74.5557(39/60)`（0 退化）。
    - **R4 (`59/60`)**：`raw=78.2777 (39/60)`、`projection 78.6943(44/60)`、`single 83.7778(48/60)`（0 退化）。
    - **R5 (`60/60`)**：`raw=77.0307 (33/60)` 不变；`projection 77.4748(36/60) → 77.9887(42/60)`、`single 84.4860(42/60) → 84.9998(48/60)`（新增 6 题 100.00 PASS：`task_44, task_48, task_168, task_279, task_322, task_362`；`task_208, task_257` 因无正向唯一辅助证据安全原样保留）。

## 2026-12-14 P13-00 清理回归

旧 B5 启动路径与专用测试退役。13 个离线脚本 96 项通过。沙箱中原生异步测试等待超时，复测使用仓库外临时 `sitecustomize.py` 将 epoll 单次等待限制为 50 ms。未修改项目运行环境。

读取历史预测，在独立临时目录生成五组回放。R1–R4 对应 P11 `night_review/iter2`，R5 对应原 `ablation`。五份 `scores.csv` 逐字节一致，覆盖 300 个题位。`single` 依次为 69.1830、76.1528、74.5557、83.7778、84.4860。迁移输出契约后派生指纹更新，不沿用旧身份。未启动真实预检或求解。

## 2026-12-14 20:00 +08:00 L7 P12 `lite` 公开 60 题独立全量完成（退出码 0，覆盖 60/60，原始 77.0307 / 官方 33/60；同源离线 `single` 84.4860 / 官方 42/60，0 退化）

- **前置双模型在线预检（单次，4 次 HTTP）**：`docs/optimization/preflight_reports/model-check-20261214_163456_952862_a625db.json`，`2.664s` / `exit=0`，`status=PASS`、`capability_status=PASS`、`admission_status=PASS`、`route_status=verified_alias`、`route_consistency=consistent`（`ecnu-plus -> qwen4`，`ecnu-max -> deepseek-flash` 识别 `RED`）。
- **全量运行目录与隔离缓存**：`runs/baseline_lite_1214_1635_832116`，独立空文档缓存（`KDD_DOC_CACHE_MODE=readwrite`），墙钟 `13,250.9s`（`3h40m51s，按 main_wall_s 换算，日志首尾约 3h21m39s，两个计时范围待核`），0 历史预测复用。
- **配置与指纹**：`KDD_QUALITY_FEATURES=lite`、`KDD_REPAIR_LIMIT=0`、`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_TASK_WALL_SECONDS=5400`、`KDD_MAX_STAGE_REQUESTS=0`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`KDD_RUN_TIMEOUT=24h`；`manifest_identity_sha256=3764b06506783903cf0335037eeba6a311f537456916c184ebcd5bfa70ede656`、`predictions_sha256=accf9c923a6292ee540e55e1fe0a923a13e8186ed4a03e15aa7da65c58546a0e`、`snapshot_verified=true`。
- **退出完整性与轻量化验收**：
  - `exit-code.txt=0`，`output-check.json` `60/60` 有效；60 题 `validation.json` 均为 `mode='lite'`、`status='structural_pass'`、`heavy_flags=0`；`repair_attempts_sum = 0`（`repair_http_attempts = 0`）。
  - **收敛控制实测**：60/60 题全部自然收敛并提交有效 CSV（0 次 `attempt2`、0 次 `stop_reason`、`narrowed=0`、`recovery_grants=0`、`rejected_explore_calls=0`、`stalled_turns_after_narrow=0`）；`first_edit_turn` avg `5.75` / median `4` / max `40`，`first_run_turn` & `first_valid_csv_turn` avg `7.17` / median `5` / max `41`，`explore_calls` sum `416` / avg `6.93` / max `54`（上轮 R4 失败的 `task_129` 本轮 44 轮自然收敛）。
- **双评分与同源五组消融（`ablation/raw == evaluation.json` 60 题逐题 0 差异）**：
  - **原始 `lite` (`raw`)**：**`course_score_100 = 77.030667`（`77.0307`）**、**官方整表 `33/60`（`55.00%`）**、满分 `33`、部分分 `16`、零分 `11`（原始未达 `≥80` 目标）。
  - **`dates`**（`derived_identity=9f9c03eda56d`）：`77.6418`（`+0.6111`）、`33/60`（full=34/part=15/zero=11；改 2 升 1 降 0 同 1）。
  - **`projection`**（`derived_identity=4c929380f032`）：`77.4748`（`+0.4441`）、`36/60`（`+3`）（full=36/part=13/zero=11；改 8 升 8 降 0）。
  - **`evidence`**（`derived_identity=0979697a29b8`）：`83.3195`（`+6.2888`）、`38/60`（`+5`）（full=38/part=14/zero=8；改 6 升 6 降 0）。
  - **`single` 联合**（`derived_identity=aed8cce825d4`）：**`84.4860`（`+7.4553`）**、**`42/60`（`70.00%`, `+9`）**（full=43/part=9/zero=8；改 16 升 15 降 0 同 1；超 R4 P11 `single` `83.7778` 与冻结基线 `78.9027`）。
- **HTTP、缓存命中与主要诊断**：
  - `total_http_attempts=3,209`（`http_retries=30`，`solver_http=589`，`repair_http=0`，`aux=2,620`）；`model_requests.jsonl` `3,155` 条响应（`200=3,154`, `429=1`；`qwen4=1,356`, `qwen4-35b-a3b=2`, `deepseek-flash=1,796`）。
  - Token：`input=20,922,123`、`output=96,806`、`cache_read=18,498,048`，**前缀缓存命中率 `88.41%`**（vs R4 B5 `88.89%`，保持同一水平）。
  - `single` 中 7 道高部分分题可人工去掉辅助列改善整表结果，详见[证据页](../../intro-plan/optimize-plan/诊断证据与实验边界.md)。人工选择仅限诊断。文档关联覆盖和视频粒度仍需核实。

## 2026-12-14 07:10 +08:00 P11 夜间两轮小步迭代离线验证（0 在线请求，跨 R1～R4 全 240 题次 0 退化）

- **工作现场**：`runs/baseline_1214_0341_626725/night_review/{state.md,baseline.md,iter1.md,iter2.md,report.md}`（修改前快照位于 `snapshots/iter{1,2}/`）。
- **Iter 1（保留，`refine_predictions.py`）**：`security_map()` 过滤错位纯数字代码污染 + 中文基金 `ChiNameAbbr` 安全映射入口 + `projection` `.*mode` 匹配；`test_refinement.py` 16/16 与干净 `test_offline.sh` 14 脚本 **118 项测试**通过；跨 4 轮独立目录同源回放（均为 `0 退化`）：
  - R4 (`iter1/r4`, 59/60)：`single` `80.4722 (44/60)` → **`83.1667 (47/60)`**（`+2.6945`, `+3` 官方：`task_196, 322, 382`）。
  - R3 (`iter1/r3`, 54/60)：`single` `74.4723 (38/60)` → **`74.5557 (39/60)`**（`task_382`）。
  - R2 (`iter1/r2`, 60/60)：`single` `74.4028 (38/60)` → **`76.1528 (40/60)`**（`task_196, 382`）。
  - R1 (`iter1/r1`, 51/60)：`single` `68.2663 (35/60)` → **`69.1830 (36/60)`**（`task_371`）。
- **Iter 2（保留，`refine_predictions.py`）**：`dates_with_audit()` 新增 `_parse_cn_numeral_date`（含 `datetime.date` 校验）；`test_refinement.py` 17/17 与干净 `test_offline.sh` 14 脚本 **119 项测试**通过；跨 4 轮独立目录同源回放（`0 退化`）：
  - R4 (`iter2/r4`, 59/60)：`dates` `79.8055 (39/60)` → **`80.4167 (40/60)`**；`single` `83.1667 (47/60)` → **`83.7778 (48/60, full=49/part=2/zero=9)`**（`task_402` `0.6333→1.0`；`derived_identity_sha256 = 37f9bfe5794f679c52e0ef1e94e342842b373ac96ac4a3dca714e2d8d81bfee5`）。R1～R3 与 Iter 1 一致且 0 退化。
- 注：本轮仅改进离线同源后处理，原始全量 `raw` 保持 `78.2777 (39/60)` 不变。

## 2026-12-14 07:00 +08:00 第四轮 B5 公开 60 题独立全量完成（退出码 1，覆盖 59/60，原始 78.2777 / 官方 39/60；同源离线 `single` 80.4722 / 官方 44/60）

- **前置离线与预检**：
  - `KDD_ENV_FILE=.env.example bash scripts/test_offline.sh`：14 个脚本 **117 项测试**原生通过（`55s`, 退出码 `0`）；`check_environment.py` 四项 `PASS`；`git diff --check` 空。
  - 在线能力预检（单次执行）：`docs/optimization/preflight_reports/model-check-20261214_034113_019034_c76a27.json`，4 请求 / `2.821s` / `exit=0`，`capability_status=PASS`、`admission_status=PASS`、`route_consistency=consistent`（`ecnu-plus -> qwen4`，`ecnu-max -> deepseek-flash`，识别 `RED`）。
- **全量运行目录与隔离缓存**：`runs/baseline_1214_0341_626725`，独立空缓存 `cache/b5-rc6fmYWE/full`（跳过 14 题直跑 60 题，墙钟 `11,969.7s` / `3h19m44s`）。
- **配置与指纹**：冻结 `HEAD=bb50d52`，`KDD_QUALITY_FEATURES=projection,logic,fields,document,video,repair`、`KDD_REPAIR_LIMIT=2`、`KDD_SOLVER_REQUEST_LIMIT=80`、`KDD_TASK_WALL_SECONDS=5400`、`KDD_MAX_STAGE_REQUESTS=0`、`MAX_PARALLEL=4`、`MODEL_MAX_CONCURRENCY=2`、`MODEL_HTTP_TRANSPORT_RETRIES=5`、`MODEL_HTTP_429_RETRIES=5`、`KDD_DOC_CACHE_MODE=readwrite`；`manifest_identity_sha256=4bc5e85e0464448cca276dcd01911eae04e22f519dc4626c40cdc83142c7f39f`、`predictions_sha256=a4b842d3840c406447667f879d7dda61ee77891da88546e5f55aa5c6371e02e4`。
- **退出完整性**：`exit-code.txt=1`（有效预测 **`59/60`**，0 复用，59 题 `completion.json`/`validation.json`/`prediction.csv` SHA256 与身份全一致）；唯一缺题 **`task_129`**（80 轮调用 109 次 `explore_data`、0 次 `edit_solver`/`run_solver`，触发 `task_request_budget_exhausted`）。
- **双评分与同源五组消融（均通过 `raw == evaluation.json` 逐题严格交叉校验）**：
  - **原始 B5 (`raw`)**：**`course_score_100 = 78.277667`（`78.2777`）**、**官方整表 `39/60`（`65.00%`）**、满分 `38`、部分分 `12`、零分 `10`（已完成 59 题均分 `79.6044`）。
  - **`dates`**（`derived_identity=69a9a160f8cc`）：`79.8055`（`+1.5278`）、`39/60`（full=40/part=10/zero=10；改 3 升 2 降 0：`task_10` 0.45→1.0、`task_389` 0.6333→1.0）。
  - **`projection`**（`derived_identity=3f1c6aae0cff`）：`78.6110`（`+0.3333`）、**`43/60`（`+4`）**（full=42/part=8/zero=10；改 4 升 4 降 0：`task_48, 133, 200, 279`）。
  - **`evidence`**（`derived_identity=dfaef057ff10`）：`78.6110`（`+0.3333`）、**`40/60`（`+1`）**（full=39/part=11/zero=10；改 1 升 1 降 0：`task_391`）。
  - **`single` 联合**（`derived_identity=7feb7a9091c8`）：**`80.4722`（`+2.1945`）**、**`44/60`（`73.33%`, `+5`）**（full=45/part=5/zero=10；改 8 升 7 降 0）。
- **诊断对照（`diagnostic_only`）**：vs R1（`+18.6503`，9 缺题补齐贡献 `+9.3333` + 50 共同题贡献 `+9.3170`）、vs R2（`+5.4193`，59 共同题贡献 `+7.0860`，因 `task_129` 失 `-1.6667`）、vs R3（`+6.5553`，5 断网补齐贡献 `+5.3610` + 54 共同题贡献 `+1.1943`）、vs 历史基线 `shared_public60_20261026`（`-0.6250`，59 共同题均值 `80.2400 -> 79.6044`）。
- **质量模块、Repair 与耗时审计**：
  - 59 份 `validation.json` 终态均为 `unknown`；`doc_relevance` 跳过 `224` 份文档（55 题），抽取 `61` 张表均有来源（0 缺来源），其中 `57` 张 `target_doc_records_unconfirmed`（含 7 题 `doc_conflict_unlinked` 如 `task_18` 保全 100 分），4 张部分关联（0 硬冲突）；`video_evidence` 28 题 `allow_full_db_replacement=False`（`rules_only=24`, `mixed=4`）。
  - **`repair` 仅 `task_85` 1 题触发**（1 轮 / 29 次 HTTP / `94.58s`），SHA256 核验通过，临时副本重评确认 **修坏**：`round_0`（5 行 `100.0 / PASS`）因 `entity_deduplication` 误修为 `round_1`（3 行 `0.0 / FAIL`，损 `-1.6667` 分）。
  - HTTP：`token_summary` 总尝试 `3,132`（`http_retries=38`）；JSONL `3,050` 条响应（`200=3,044`, `429=6`；`qwen4=1,260`, `qwen4-35b-a3b=7`, `deepseek-flash=1,777`）；Token 双口径：`20,673,733`（captured solver+repair）vs `47,392,507`（provider_usage 全阶段）；`doc_prepare` 累计 `24,021.8s`（占阶段总耗时 `50.9%`）。详细归因见 `runs/baseline_1214_0341_626725/report.md`。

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

`subset_20261214_021746_585623` 由用户主动中止清理，不据此判断密钥额度。未调用新密钥。`scripts/test_offline.sh` 的 13 个脚本逐项运行共 104 项通过，测试进程将 `EpollSelector.select` 单次等待限制为 50ms。沙箱直接执行默认脚本 125 秒超时，须在实验机复核。使用 `.env.example` 完成预检预览及 B5 14/60 题启动预览。非法负数传输重试配置以退出码 2 拒绝。当时计划按 P9 执行，尚无第四轮在线成绩。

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

- **前置预检（2026-12-13T00:42:07+08:00）**　登记负责人确认别名（`ecnu-plus -> qwen4`、`ecnu-max -> deepseek-flash`）后执行 `python scripts/check_model.py`（4 请求、`2.814s`、退出码 `0`），`capability_status=PASS`、`route_status=verified_alias`、`admission_status=PASS`。见[预检报告](preflight_reports/model-check-20261213_004207_261932_5a9dea.json)。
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
- **报告产物**　[独立报告](preflight_reports/model-check-20261212_231027.json) 记录本次结果。本机 `docs/model-check.json` 随后续预检更新。
- **结论与处置**：目前仍仅此 1 次在线预检且结果为 `FAIL`，**尚未执行第二次在线预检，严禁启动任何在线题目实验，真实分数提升尚未证明**。
