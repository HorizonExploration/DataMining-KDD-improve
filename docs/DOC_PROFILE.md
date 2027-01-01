# 文档质量核查与求解反馈

[控制流图](figures/alpha-cfg.svg) · [模块](../champion/src/data_agent_baseline/data_quality/doc_profile.py) · [调用位置](../champion/src/data_agent_baseline/doc_tools/doc_prepare.py) · [回放脚本](../scripts/profile_replay.py) · [验收统计](../results/alpha/doc-profile.json)

## 预算与本地转换

ALPHA-06 在结构化前为待求解题预留请求，在模型生成列转换函数前检查确定性规则。先保留原始缺失标记，入库时仅对明确声明的缺失值应用 SQL 空值投影。此后再核查实际入库结果。配置、验收和限制见[预处理预算验收](ADAPTIVE_DOCUMENTS.md)。

## 数据路径

1. 冠军框架完成抽取与合表。项目已有的日期、标识符和数值保护继续生效。可选整列语义转换、原文恢复与本模块各用独立配置。
2. 经新抽取、任务缓存或共享缓存得到的表，在已有恢复逻辑完成后写入 SQLite。使用同一份内存对象及原有辅助列排除规则构造预期业务表。对实际数据库打开只读连接，核查投影列名、列序与整行多重集，保留重复次数。该检查允许记录顺序变化，不检验原文事实。
3. 对保留字段记录非空数、不同值数、转换失败数和声明主键的空值与重复次数。对会被隐藏的 `x_raw` 及其 `x_final`，统计原始有值而修正为空的位置。两侧同时为空不计缺口。空白、空值及字面值 `NULL` 视为缺失，合法 `NA` 保留。同名主列 `x` 存在时只存档该配对。
4. 对数值有唯一解析且非标识符的两组原始值，计算经验累积分布的最大差 D。分组条件仅使用修正列是否缺失，避免把修订误作选择偏差。缺失比例为 p 时，保留组与全部原始值的最大阈值占比差为 pD。这是描述性统计，不推断因果、不自动回填。两侧各至少 5 条才向 Solver 显示 D，这是工程展示门槛。
5. 首先排查写库异常和主键问题，再考虑缺口和转换失败。缺口按数量排序，同数时仅用达到展示条件的 D 辅助排序。输出上限为每题两条，新增提示只含受限字段名和汇总信息。`render_solver_hint` 在 `process_one_task` 组装 Solver 输入前渲染这些建议。核查或报告写入故障不会撤销已成功写入的业务表。

## 运行与隔离

| `KDD_DOC_PROFILE` | 记录 | Solver 输入 |
|---|---|---|
| `apply`（默认） | 保存每张成功核查的表 | 有需复核的风险时增加建议 |
| `audit` | 同上 | 不添加建议 |
| `off` | 不生成新画像 | 不添加建议 |

三种模式都不改写业务值。`KDD_COLUMN_FIDELITY` 与 `KDD_SOURCE_RECOVERY` 均默认关闭，统一入口固定关闭这两项。普通单轮脚本可单独试验它们。核查发生在抽取缓存之后。模式进入运行身份，统一入口在预览、跨阶段晋级和每波完成时检查。切换时新开实验，不能复用另一模式的已完成预测。出现提示干扰可先切为 `audit`。

核对本次运行的 `temp/logs/<task>/doc_extract/summary.json`。表的 `doc_profile` 为 `apply`、`audit`、核查故障时的 `unavailable`，关闭时省略。核查报告在同目录的 `*.profile.json`。`projection` 给出写入检查，`primary_key` 为主键统计，`fields` 为字段画像，`pairs` 保存覆盖及两组距离。没有新报告时，不以同名旧文件判断本轮处理状态。报告中的缺口可能是合法修订、未披露或非目标字段，不能直接计为错误。

## ALPHA-03 离线验证

在 KDD 根目录使用已准备好的输入及本地依赖。常规预览不调用模型。完整离线套件还需仓库的共享测试归档。

~~~bash
source scripts/env.sh
unset MODEL_API_KEY
export KDD_ENV_FILE=.env.example
python scripts/data_agent.py preview --stage pilot
KDD_DOC_PROFILE=audit python scripts/data_agent.py preview --stage confirm
KDD_DOC_PROFILE=off python scripts/data_agent.py preview --stage full
bash scripts/run_tasks.sh --lite --dry-run --all
bash scripts/test_offline.sh
python scripts/quality_chain/test_chain.py
python -I -B scripts/verify_alpha.py
~~~

下列两项依赖本地 P15、P17 首轮和复验的三个运行目录。设置 `AIRLINE_CSV` 指向课程保真验收保存的 `airline.csv`，包含 144 条月度客流。文档回放只取归档抽取结果，通过原写库函数重建临时库，独立 SQL 核对缺口。`demo` 从历史预测直接进入精修及选答。两个入口都不会重新求解。

~~~bash
python scripts/profile_replay.py --runs runs --airline "$AIRLINE_CSV" --out "runs/profile-$(date +%s)"
python scripts/data_agent.py demo
~~~

## 验收结果与边界

- 统一入口 4、7、60 题与单轮 60 题，各预览默认、审计、关闭，共 12 项配置。198 项离线测试与 9 项独立保真测试通过。合成反例覆盖缓存复用、重复行、同形异值、主键、两组分布、提示进入模拟 Solver 和报告写入降级。
- 从 110 个含文档的题次恢复 199 张表，合计 9,007 行。重建库与预期投影 199/199 一致。649 对字段中有 62 对共 1,343 个缺口，含 15 个字面值 `NULL`。34 个题次可产生 51 条复核建议。15 对可计算数值距离，均未达到向 Solver 显示距离的条件。
- 受控实验把同一批月度客流按排名均匀遮蔽或集中遮蔽最高四分之一。缺失率都为 25%，均值相对变化为 +0.1974% 和 −19.6062%。该对照只能说明分布诊断能力。
- 默认 `joint` 在三轮历史候选上得到 86.3748 分、47/60。此前 `839299a` 的 `single_vote_video_prefix` 历史提交为 87.1388 分、49/60。原提交脚本对新回放导出的预测压缩包与此前完全相同。原始求解已发生，不能据此给新提示归因或推断模型会采纳建议。后续[四题复测](ALPHA_RELEASE.md)已统计整套流程的成本与得分，未单独测量提示的边际成本或收益。
