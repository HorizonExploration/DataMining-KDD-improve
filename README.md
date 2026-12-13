# DataMining-KDD-improve

基于 KDD Cup 2026 Data Agents 的数据挖掘课程项目：让 LLM 自动读取表格、数据库、文档和视频，调用工具完成分析，并输出每题的 `prediction.csv`。

本仓库在冠军参考方案上实现了 **ECNU 混合模型路由、同步/异步统一限流、文档缓存、可校验断点续跑和独立评测**。这是参考方案的课程改进项目，不是上游官方仓库。来源与版本见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

团队成员请先看 [团队使用指南](docs/TEAM_GUIDE.md)：已共享资料、环境准备、建议分工和协作口径。

## 公开 60 题单轮优化与评测

当前唯一有效的下一轮实验流程统一定义在 [S4 实验协议](docs/optimization/S4_EXPERIMENT_PROTOCOL.md) 与 [P9 执行指令](docs/optimization/prompts/P9-B5一次跑完.md)（完整离线验收 → 新密钥双模型预检 → B5 定向 14 题 → 独立 B5 公开 60 题 → 原始 B5 双评分 → 同源离线五组后处理消融 → 逐题分析报告）。

- **`KDD_QUALITY_FEATURES`（在线质量开关）与 `--refine`（离线确定性后处理）完全正交**：`--refine` **不等于**启用 B5；默认两者均关闭，保持原 B0 行为兼容。
- **原始预测与派生后处理严格隔离**：实验目录下的 `predictions/`、`completion.json`、`exit-code.txt` 与 `evaluation.json` 始终保留原始模型结果；离线派生输出写入独立目录（如 `comparison/` 或独立 `ablation/`），并在 `replay.json` / `summary.json` 中单独绑定 `derived_identity_sha256`、规则版本、阶段顺序、源码指纹和双评分器指纹，绝不覆盖原始产物。

```bash
# 一键预览 / 启动（自动按 月日_时分 如 1214_0325 命名并隔离缓存）
KDD_ENV_FILE=.env.example bash scripts/run_tasks.sh --b5 --all --live-score --dry-run

# 实际启动简化命令示例（须具备本机 .env 密钥与授权）：
#   bash scripts/run_tasks.sh --b5 --focus14 --live-score          # 定向 14 题 + 实时进度与得分看板
#   bash scripts/run_tasks.sh --b5 --all --live-score              # 公开 60 题 + 实时进度与得分看板
#   bash scripts/run_tasks.sh --b5 --all --refine --live-score     # 全量 B5 + 退出后确定性精修对照
#   bash scripts/run_tasks.sh --b0 --all --name b0check            # 自定义实验名（runs/b0check_MMDD_HHMM_<pid>）

# 单独终端随时只读查看任意运行中的实验滚动条与实时得分（不写入运行目录、不参与求解）：
python scripts/live_progress.py runs/<实验目录名> --watch --live-score

# 对已退出全量运行执行同源五组离线消融（raw / dates / projection / evidence / single，零模型请求）
python scripts/benchmark_replay.py <独立输出目录> runs/<已退出全量目录>
```

缺失或无有效凭据的题计零，覆盖不全时 `--compare-only` 返回非零退出码；清单、输入或预测哈希不匹配时立即中止。若中断需续跑，保持同一环境和代码执行 `bash scripts/run_tasks.sh --resume runs/<原实验目录名> --refine --all`。

### 历史队友分支 `732d510` 三次全量归档（2026-12-12，仅参考）

| 全量测试 | 得分 |
|---|---:|
| 第一次 | 78.7500 |
| 第二次 | 81.4167 |
| 第三次 | 83.6945 |
| **平均分** | **81.2871** |

三次均覆盖公开 60 题，使用课程评分 λ=0.1；规则设计参考了公开题错误分析，仅反映该分支在公开题上的历史表现，不代表当前融合后在线新成绩。

## 实验结果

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
runs/shared_public60_20261026/  本轮预测、完成凭据、求解代码和计时归档
intro-plan/     课程原始PPT、历史baseline复盘与优化计划入口
archive/        初期环境文档、10月一次性导出/分析脚本与未联调配置模板归档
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

ECNU 接口的模型可用性、额度和费用以账户及[官方文档](https://developer.ecnu.edu.cn/vitepress/llm/model.html)为准。本次实测中 plus 文本成功但图片返回 500，max 图片和图像工具闭环通过；不能将这一服务现象理解为模型本体永久没有视觉能力。

## 运行与实时进度

```bash
source scripts/env.sh
# 仅预览，不调用模型
bash scripts/run_tasks.sh --dry-run --all
# 单题端到端验证；下面的命令会调用模型 API
bash scripts/run_tasks.sh task_44
# 全量公开 60 题，实时输出并保存 console.log
PYTHONUNBUFFERED=1 KDD_RUN_TIMEOUT=24h bash scripts/run_tasks.sh --all
```

启动时会打印实际实验目录。另开终端，先进入项目并执行 `source scripts/env.sh`，再查看：

```bash
tail -n 80 -F runs/<实验目录>/console.log
watch -n 5 'python scripts/monitor_run.py runs/<实验目录> | python -m json.tool'
```

实验中断后，在同一目录继续，已完成结果必须通过指纹、完成凭据和 CSV 哈希检查：

```bash
python -u scripts/resume_current_run.py runs/<实验目录>
```

原地续跑会保存历史尝试、拒绝重复启动，并在结束后自动评分。新建实验的 `run_tasks.sh` 在结束后执行输出检查，评分需要单独执行：

```bash
python scripts/evaluate_run.py runs/<实验目录>
```

`--tasks task_44` 仅用于单题评分，不能作为完整 60 题结果。评分脚本要求实验已经退出；gold 不作为 Agent 输入。目录分离不是操作系统级沙箱，使用任意代码工具时仍需检查实际访问边界。

缓存、配置变更和严格续跑见 [加速运行与断点续跑](docs/加速运行与断点续跑.md)。不要直接覆盖已有实验的模型配置或修改预测来提高成绩。

## 离线验证

安装依赖后，不需要令牌或数据集即可运行：

```bash
bash scripts/test_offline.sh
```

检查 HTTP 并发与退避、线程与协程共享预算、模型路由、缓存完整性和结果复用，不调用付费模型。需要数据、ASR 和 FFmpeg 的本地能力检查使用 `python scripts/check_environment.py`。

## 实现与后续方向

- 通用多模态路由与逐次请求模型记录，避免将 max 请求误记为 plus。
- 同步/异步统一限流、429 冷却与渐进恢复，降低无效重试。
- 只缓存完整成功的文档抽取，使用输入、模型、参数与代码指纹隔离结果。
- 可审计的完成凭据、原地续跑和配置迁移，保留旧结果与评分。
- 同时报告课程列匹配分与官方整表准确率，区分输出有效性与业务正确性。

后续优先解决输出列数、日期格式与去重统计错误，再优化 ASR 复用和视频流水线。架构见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)，本轮故障定位见 [ECNU 混合模型修复说明](docs/archive/ECNU混合模型修复说明.md)。

## 参考与许可

- [zhezh/kddcup2026_champion](https://github.com/zhezh/kddcup2026_champion)：Agent 参考实现。
- [HKUSTDial/DataSpace](https://github.com/HKUSTDial/DataSpace)：任务与官方评测参考。
- [HKUSTDial/DataSpace 数据集](https://huggingface.co/datasets/HKUSTDial/DataSpace)：数据下载来源。
- [ECNU 模型平台](https://developer.ecnu.edu.cn/vitepress/llm/)：模型服务。

上游固定版本见 [config/upstream_versions.json](config/upstream_versions.json)。新增独立部分的许可范围与第三方权益说明见 [LICENSE](LICENSE) 和 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
