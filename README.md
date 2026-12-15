# DataMining-KDD-improve

基于 KDD Cup 2026 Data Agents 的数据挖掘课程项目：让 LLM 自动读取表格、数据库、文档和视频，调用工具完成分析，并输出每题的 `prediction.csv`。

在冠军参考方案上，本项目增加了 **Lite 运行保护、文档保真处理、单源 Refine 与双评分**，并适配 ECNU 模型路由、并发限流、缓存和断点续跑。这是课程改进项目，不是上游官方仓库。来源与版本见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

团队成员请先看 [团队使用指南](docs/TEAM_GUIDE.md)：已共享资料、环境准备、建议分工和协作口径。

## 公开 60 题单轮优化与评测

当前运行代码恢复到 **P15 联合候选**。Solver 写入 `predictions/`，退出后单独评分；全量可选 Refine。P15 采用 `--lite`、`KDD_SOLVER_PROMPT=p14`、`KDD_JOIN_DIAGNOSTICS=0`，退出后做五组同源回放。

- `--lite` 开启运行保护，`--b0` 关闭。独立可选 `KDD_SOLVER_PROMPT=champion|p13|p14` 和 `KDD_JOIN_DIAGNOSTICS=0|1`，默认 `champion` 与 `0`。传 `--live` 显示进度，`--live-score` 增加原始分预览。
- 仅 `--all` 可加 `--refine`，退出后在 `comparison/` 生成 `raw` 和 `single` 对照。只用本次预测和输入，不按分数选答案。非零退出或缺题仅供诊断。
- 旧 B5 及其语义自动修正已移除。Lite 不决定答案正确性，Refine 不读取 gold，不把评分反馈给 Solver。

### 当前独立全量基准：P15（R6）

| 同一轮公开 60 题 | 课程分 / 100 | 官方整题通过 | 课程零分 |
|---|---:|---:|---:|
| 原始预测 | 75.7608 | 35/60 | 11 |
| 单源融合 | **85.3610** | **46/60** | **7** |

这是同一批预测的前后对照，不是两次独立在线实验。[逐题五组成绩](results/p15_full_1215_0016_72895/scores.csv)中，`raw` 是原始结果，`dates`、`projection`、`evidence` 分别只启用一项，`single` 是三项按固定顺序融合。各组 `*_course` 取均值乘 100，`*_official` 求和即通过数。按[现行协议](docs/optimization/S4_EXPERIMENT_PROTOCOL.md)，课程分达标，官方通过数和零分题数尚未达标。

P16 断点恢复后融合 82.2223 / 42 题通过，已退回 P15。运行方式和评分路径不跨版本混用，详见[实验记录](docs/optimization/EXPERIMENT_LOG.md)。

```bash
source scripts/env.sh
KDD_ENV_FILE=.env.example KDD_SOLVER_PROMPT=p14 bash scripts/run_tasks.sh --lite --all --dry-run
# 仅已授权且配置真实密钥时启动：KDD_SOLVER_PROMPT=p14 bash scripts/run_tasks.sh --lite --all
python scripts/live_progress.py "$RUN_DIR" --watch
# 可选：对已退出的全量运行做五组离线消融
python scripts/benchmark_replay.py "$NEW_DIR" "$FULL_RUN"
```

### 团队历史基线 `732d510` 三次全量汇总（2026-12-12）

| 全量测试 | 得分 |
|---|---:|
| 第一次 | 78.7500 |
| 第二次 | 81.4167 |
| 第三次 | 83.6945 |
| **平均分** | **81.2871** |

三次均覆盖公开 60 题，使用课程评分 λ=0.1。该分支支持离线精修，现有汇总未标明各轮原始与派生分数。按[证据边界](intro-plan/optimize-plan/诊断证据与实验边界.md)复用，不能把平均分直接标为原始 B0。

## 历史共享基线（非本轮成绩）

2026-10-26 完成固定公开 **60 题**，课程评分使用 `λ=0.1`，缺失预测计零。

| 指标 | 结果 |
|---|---:|
| 预测文件覆盖 | 60/60 |
| 课程得分 | **78.9027 / 100** |
| 课程参考基线 | 75.6387 / 100 |
| 相对参考基线提高 | **3.2640 分** |
| 课程满分 / 部分分 / 零分 | 36 / 15 / 9 题 |
| DataSpace 官方整题通过 | **40/60，66.67%** |

结果来自 **33 份历史 `ecnu-plus` 输出 + 27 份 `ecnu-max` 补跑输出**。原先图片请求持续返回 HTTP 500，切换视频题模型后恢复了结果覆盖；生成 CSV 不代表答案正确。

最后 26 题补跑耗时 **71 分 29 秒**，不是从零跑完 60 题的时间。首次启动到最终评分历时约 **10 小时 51 分钟**，其中包含调试、失败重试、配置切换和 WSL 中断。单次公开题结果不能证明模型泛化能力或并发加速倍数。

公开结果：[评测 JSON](results/public60_20261026/evaluation.json) · [逐题成绩与耗时](results/public60_20261026/task_results.csv) · [分析摘要](results/public60_20261026/summary.json) · [详细评价](docs/archive/本次全量实验评价与耗时分析.md)。

## 目录

```text
champion/       改进后的 Agent、工具、多模态处理和锁定依赖
DataSpace/      上游 DataSpace 参考代码与官方整表评测器
scripts/        数据准备、运行、续跑、监控、评测和离线检查
config/         上游源码版本与来源
docs/           安装、架构、运行和实验分析
results/        可公开的脱敏评分、逐题统计和实验配置
runs/shared_public60_20261026/  历史共享预测、完成凭据、求解代码和计时归档
intro-plan/     课程原始PPT、历史baseline复盘与优化计划入口
archive/scripts/ 历史成绩复算、团队运行与脱敏日志导出
.env.example    ECNU 混用配置模板，不含令牌
```

运行后生成的数据、gold、缓存、权重、虚拟环境和本机配置不提交到Git。`runs/` 只提交[团队共享归档](runs/shared_public60_20261026/README.md)，含60题原始预测及复盘资料，以及[保留日志与模型对话压缩包](runs/shared_public60_20261026/logs/README.md)；完整约2GB运行目录仍留在本机。课程资料见 [intro-plan](intro-plan/README.md)，数据与权重由成员按准备脚本下载。

## 安装与准备

推荐 Linux / WSL2、Python 3.12、4 核 CPU、16 GiB 内存和至少 40–60 GiB 可用磁盘。LLM 通过 API 调用，本地使用 CPU + int8 进行语音转写，不要求 CUDA。

先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，然后：

```bash
git clone https://github.com/HorizonExploration/DataMining-KDD-improve.git
cd DataMining-KDD-improve
cd champion
uv sync --frozen --python 3.12
cd ..
source scripts/env.sh
python scripts/prepare_assets.py data
python scripts/prepare_assets.py asr
python scripts/prepare_assets.py ffmpeg
python scripts/check_environment.py
```

下载脚本固定数据和 ASR 版本，并校验数据归档哈希。首次下载较大；已有完整资源时会复用。详细说明见 [安装与数据准备](docs/SETUP.md)。

## 配置模型

```bash
cp -n .env.example .env
chmod 600 .env
# 在本机编辑 .env，填写 MODEL_API_KEY
```

默认模板采用以下策略：

```dotenv
MODEL_NAME=ecnu-plus
MODEL_VIDEO_NAME=ecnu-max
MAX_PARALLEL=4
MODEL_MAX_CONCURRENCY=2
MODEL_THINKING_FORMAT=ecnu
MODEL_SOLVER_THINKING=disabled
KDD_DOC_CACHE_MODE=readwrite
```

包含 `context/video/briefing.mp4` 的任务使用 `ecnu-max`，无视频任务使用 `ecnu-plus`。同步截图请求和异步 Agent 请求共用进程内预算，遇到 429 自动降速。视频预处理在后台单路执行，降低 CPU 与内存争抢。将 `MODEL_VIDEO_NAME` 留空可使用单一模型。

ECNU 接口的模型可用性、额度和费用以账户及[官方文档](https://developer.ecnu.edu.cn/vitepress/llm/model.html)为准。遇到明确的 `quota_exceeded`，停止新调用，保留运行目录；降低并发不能补充额度。

## 运行与实时进度

```bash
source scripts/env.sh
# 仅预览，不调用模型
KDD_SOLVER_PROMPT=p14 bash scripts/run_tasks.sh --lite --dry-run --all
# 以下为计费操作示例，须先获授权、明确预算并通过预检
python scripts/check_model.py
# 选定题集后单独启动；全量用 --all 替换 task_44
KDD_SOLVER_PROMPT=p14 bash scripts/run_tasks.sh --lite task_44
```

启动时会打印实际实验目录。另开终端进入项目，执行 `source scripts/env.sh`，将 `RUN_DIR` 设为该目录，再查看：

```bash
tail -n 80 -F "$RUN_DIR/console.log"
python scripts/monitor_run.py "$RUN_DIR" | python -m json.tool
```

完整题单中断后，先按[续跑说明](docs/加速运行与断点续跑.md)恢复原环境变量和缓存目录。以下仅预览配置，不校验旧身份、不请求模型：

```bash
python scripts/resume_current_run.py "$RUN_DIR" --dry-run
```

原地续跑会归档旧会话并由监控脚本触发原始评分。对普通新建全量运行，确认退出且没有旧评分或同名回放目录后，按 P15 流程生成原始双分及五组对照：

```bash
python scripts/evaluate_run.py "$RUN_DIR"
python scripts/benchmark_replay.py "$RUN_DIR/ablation" "$RUN_DIR"
```

五组回放见 `ablation/scores.csv` 和 `ablation/summary.json`，融合预测在 `ablation/single/predictions/`。单题仅执行 `python scripts/evaluate_run.py "$RUN_DIR" --tasks task_44`。评分会写文件，请勿覆盖历史归档；gold 不作为 Agent 输入。

缓存、配置变更和严格续跑见 [加速运行与断点续跑](docs/加速运行与断点续跑.md)。不要直接覆盖已有实验的模型配置或修改预测来提高成绩。

## 离线验证

安装依赖并按上文准备公开题单和数据后即可离线回归，不需要令牌：

```bash
unset MODEL_API_KEY
KDD_ENV_FILE=.env.example bash scripts/test_offline.sh
```

检查 HTTP 并发与退避、线程与协程共享预算、模型路由、缓存完整性和结果复用，不调用付费模型。需要数据、ASR 和 FFmpeg 的本地能力检查使用 `python scripts/check_environment.py`。

## 实现与后续方向

- 通用多模态路由与逐次请求模型记录，避免将 max 请求误记为 plus。
- 同步/异步统一限流、429 冷却与渐进恢复，降低无效重试。
- 只缓存完整成功的文档抽取，使用输入、模型、参数与代码指纹隔离结果。
- 可审计的完成凭据、原地续跑和配置迁移，保留旧结果与评分。
- 同时报告课程列匹配分与官方整表准确率，区分输出有效性与业务正确性。

后续重点是区分额度耗尽与短时限流、避免文档跨指标错填、核对排名与并列边界。见[架构](docs/ARCHITECTURE.md)、[当前任务](intro-plan/optimize-plan/README.md)和[早期 ECNU 路由故障复盘](docs/archive/ECNU混合模型修复说明.md)。

## 参考与许可

- [zhezh/kddcup2026_champion](https://github.com/zhezh/kddcup2026_champion)：Agent 参考实现。
- [HKUSTDial/DataSpace](https://github.com/HKUSTDial/DataSpace)：任务与官方评测参考。
- [HKUSTDial/DataSpace 数据集](https://huggingface.co/datasets/HKUSTDial/DataSpace)：数据下载来源。
- [ECNU 模型平台](https://developer.ecnu.edu.cn/vitepress/llm/)：模型服务。

上游固定版本见 [config/upstream_versions.json](config/upstream_versions.json)。新增独立部分的许可范围与第三方权益说明见 [LICENSE](LICENSE) 和 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
