# alpha 运行与验收指南

在仓库根目录操作。先按[安装说明](SETUP.md)准备 WSL 或 Linux 环境。入口 [data_agent.py](../scripts/data_agent.py) 不带参数只预览，没有自动发起在线实验的默认操作。

[定版说明与原包核验](ALPHA_RELEASE.md) · [版本清单](../results/alpha/release.json)

定版保留四题复测记录，未通过增益门槛。以下七题和全量命令仅说明阶段依赖。本次交接到此结束，常规复核只执行预览和离线检查。

## 预处理预算

默认启用 `KDD_DOC_BUDGET=solver` 与 `KDD_LOCAL_PERCENT=apply`。建议先核对预览中的 `max_stage_requests`、`doc_budget` 和 `local_percent`。完成后在 `token_summary.json` 的 `total.stage_budget` 检查实际请求数、Solver 预留与发送前拒绝次数。详见[预处理预算与离线复核](ADAPTIVE_DOCUMENTS.md)。

## 主流程的文档质量核查

默认值为 `KDD_DOC_PROFILE=apply`。`KDD_COLUMN_FIDELITY` 与 `KDD_SOURCE_RECOVERY` 独立且默认 `off`。统一入口固定后两项关闭。每次只改变一种模式，在仓库根目录运行以下无计费预览。

~~~bash
source scripts/env.sh
python scripts/data_agent.py preview --stage pilot
KDD_DOC_PROFILE=audit python scripts/data_agent.py preview --stage confirm
KDD_DOC_PROFILE=off python scripts/data_agent.py preview --stage full
~~~

核查 `preview.doc_profile` 和 `preview.tasks`。有意切换模式时应创建新运行，跨模式的旧结果不能续跑或晋级。`preview` 不运行抽取、不生成报告。实际处理过文档的运行在 `temp/logs/<task>/doc_extract/` 留下 `summary.json` 和每表的 `*.profile.json`。以该次任务的 `summary.json` 为准。另见[字段解释和离线回放](DOC_PROFILE.md)。

## 三种复核深度

| 目的 | 命令或输入 | 能证明什么 |
|---|---|---|
| 核算定版记录 | 运行下方标准库脚本 | 历史 60 题、四题复测、请求数、已记录用量与文件摘要自洽，不重新执行模型或评分器 |
| 复测程序 | 准备依赖与公开输入，运行离线套件 | 模拟工具、预算、精修、选答、凭据和晋级保护 |
| 复现历史回放 | 另备三份完整运行及本地评测资产 | 从原始预测重做精修、候选选择和双评分。归档不随仓库发布 |

~~~bash
python3 -I -B scripts/verify_alpha.py
source scripts/env.sh
python scripts/data_agent.py --version
python scripts/data_agent.py preview --stage pilot
python scripts/data_agent.py preview --stage confirm
python scripts/data_agent.py preview --stage full
KDD_ENV_FILE=.env.example bash scripts/test_offline.sh
python scripts/quality_chain/test_chain.py
~~~

在各阶段预览的 `preview` 中检查 `model_routing=roles`、`reasoning_model=ecnu-max`、`execution_model=ecnu-plus`。`model` 和 `video_model` 保留为兼容字段，分别对应执行与推理客户端。`check_model.py --dry-run` 只预览执行模型的文本工具往返和推理模型的多模态工具往返。在线预检合计最多 4 次请求。

若历史归档放在默认位置，运行 <code>python scripts/data_agent.py demo</code>。自定义位置用下方命令，三个参数必须是互不重复、退出成功、无续跑复用且有完整凭据的 60 题原始运行目录。

~~~bash
python scripts/data_agent.py demo --sources \
  runs/p15_full_1215_0016_72895 \
  runs/p17_full_1228_2014_50417 \
  runs/p17_repeat_1229_0843_346
~~~

回放写入新的 <code>runs/alpha-demo-*</code>。运行记录按 plan.json、freeze.json、report.json 追踪，逐题表为 tasks.csv，选中结果是 joint/predictions。历史运行目录保持原名。回放不能用于批准在线实验。

## 在线阶段与预算

以下命令会调用计费模型，只在已经明确授权且预算足够时逐条执行。每阶段先预检，再按 2 或 3 波生成新候选。不得复用旧预测。每个阶段内，缓存按波隔离。

| 阶段 | 题数 | 每波 HTTP 上限 | 含 4 次预检的阶段上限 |
|---|---:|---:|---:|
| pilot | 4 | 99 | 301 |
| confirm | 7 | 340 | 1,024 |
| full | 60 | 4,000 | 12,004 |

~~~bash
python scripts/data_agent.py run --stage pilot
# 通过后将 PILOT_DIR 指向此次输出的 runs/alpha-pilot-* 目录
python scripts/data_agent.py run --stage confirm --parent "$PILOT_DIR"
# 通过后将 CONFIRM_DIR 指向此次输出的 runs/alpha-confirm-* 目录
python scripts/data_agent.py run --stage full --parent "$CONFIRM_DIR"
~~~

前置运行须与当前版本、输入指纹、源码和评分记录一致。联合选择要同时超过单源和同预算简单投票的两项分数，不能失去基线已通过题，且须符合候选和请求上限。确认阶段另有保护题。任一条件不符即停止晋级。历史小样本存在基线满分现象，不据此调整题单或放宽门槛。

## 单轮排查与协作

- [单轮运行与恢复](加速运行与断点续跑.md)用于排查单次求解。单轮 resume 不得代替多候选在线阶段。预览不证明服务可用。
- [版本取舍](optimization/HISTORY.md)说明退役开关、保留的可选研究模块与适用范围。alpha 固定双模型角色路由。新文档质量提示默认启用，p17 证据提示、P20 整列格式推断和原文恢复、额外 finalize 默认关闭。
- 不提交密钥、原始输入、gold、权重、模型交互和新运行目录。对外引用[逐题统计](../results/alpha/offline60.csv)时标注离线回放和样本来源。
