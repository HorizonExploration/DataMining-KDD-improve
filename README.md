# DataAgent · alpha

面向 KDD Cup 2026 Data Agents 的数据挖掘课程项目。输入问题与表格、数据库、文档或视频，输出每题一个完整的 <code>prediction.csv</code>。正式版本见 [VERSION](VERSION)。P 系列编号只用于追踪来源、实验配置和历史归档。

[架构与分工](docs/ARCHITECTURE.md) · [安装](docs/SETUP.md) · [运行与验收](docs/TEAM_GUIDE.md) · [逐题结果](results/alpha/offline60.csv) · [版本取舍](docs/optimization/HISTORY.md)

## 一张图看懂求解流程

**alpha 使用双模型角色路由。** 所有题的 Solver 主推理由 `ecnu-max` 负责，`ecnu-plus` 主执行文档抽取和相关性判断等任务。图像理解走 max，Python 与 DuckDB 查询在本地执行。见[角色与调用点](docs/ARCHITECTURE.md#双模型角色路由)。

![alpha 控制流图，绿色为本人主导，橙色为队友主导，蓝色为原生资产，紫色为共同整合](docs/figures/alpha-cfg.svg)

- **原生资产**提供多模态预处理、工具式 Solver、DuckDB 执行与两个评分器。项目对这些入口做了本地适配。
- **队友**实现 ECNU 接入、运行管理、单源 Refine、整表投票及视频证据核验。默认先精修每个候选。
- **本人**负责 Lite 求解控制、单源增强、行列多重集建模、中心表选择、按分歧追加求解和统一验收入口。两份签名一致时停止，否则取第三份。最终整表保留，不拼接不同来源的单元格。

## 从哪里开始

只复核已发布的逐题统计时，在仓库根目录运行以下命令。仅需 Python 标准库，不使用密钥、历史模型会话或原始数据。

~~~bash
python3 -I -B scripts/verify_alpha.py
~~~

按[安装说明](docs/SETUP.md)准备环境和公开输入后，在 Linux 或 WSL 中执行无计费预览。

~~~bash
source scripts/env.sh
python scripts/data_agent.py --version
python scripts/data_agent.py preview
python scripts/data_agent.py preview --stage full
~~~

[统一入口](scripts/data_agent.py)区分预览、离线回放与付费实验。无参数仅预览。回放需要三份有凭据的完整历史归档。在线从小样本开始，必须通过前置阶段才能扩大规模。[单轮脚本](scripts/run_tasks.sh)用于诊断和对照，单轮成绩不代表 alpha 的最终选答。

## 验收结果

公开 60 题，按 P15、P17 首轮、P17 复验的固定顺序离线回放。P15 按题路由，两轮 P17 按角色路由，历史回放无法单独衡量本次路由变更的收益。先冻结候选与选择，再用原评分器计分。当前未完成 alpha 独立在线 60 题评测。

| 同源或同预算对照 | 课程分 / 100 | 官方通过 | 候选数 |
|---|---:|---:|---:|
| 首轮原始输出 | 75.7608 | 35/60 | 60 |
| 队友原版单源 Refine | 83.7498 | 43/60 | 60 |
| 整合版单源精修 | 85.3610 | 46/60 | 60 |
| 同预算简单投票 | 86.3055 | 48/60 | 136 |
| 同预算投票与视频核验 | 87.1388 | 49/60 | 136 |
| **alpha 默认联合选答** | **86.3748** | **47/60** | **136** |

**可复核的主要收益是节省重复求解。** 44 题取两份即停，16 题取第三份。与固定三份相比，联合选答的 60 个来源选择全部一致，少取 44 份候选。历史请求按题相加从 9,792 次降至 7,400 次，仍高于首轮的 3,262 次。联合选择尚未稳定超过投票与视频核验。不同环节的成绩不能作为个人独立提分相加。

## 仓库边界

| 位置 | 作用 |
|---|---|
| [champion](champion/) · [DataSpace](DataSpace/) | 上游代码及课程适配、官方评测 |
| [scripts/selection](scripts/selection/) | 单一选答实现、在线调度与测试 |
| [scripts/quality_chain](scripts/quality_chain/) | 保真与过程诊断，单独离线验收 |
| [docs](docs/) · [intro-plan](intro-plan/) | 当前说明、历史决策和原始课程材料 |
| [results/alpha](results/alpha/) | 不含题面、模型对话和参考答案的逐题统计 |

[10 月共享归档](runs/shared_public60_20261026/)和[历史复盘](intro-plan/baseline-evaluate/README.md)仅供追溯。实际密钥、数据集、权重和新运行日志均留在本地。上游来源与许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)、[版本指纹](config/upstream_versions.json)和 [LICENSE](LICENSE)。
