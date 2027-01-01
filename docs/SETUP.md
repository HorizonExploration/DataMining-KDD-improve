# 安装、数据与运行准备

仓库根目录以 `scripts/env.sh` 的位置动态确定，不依赖开发者本机的绝对路径。安装环境与下载资源均在本机生成，不包含在 Git 仓库中。

## 依赖

- Linux / WSL2，Python 3.12，uv。
- 推荐 4 核 CPU、16 GiB 内存、8 GiB swap，预留 40–60 GiB 磁盘。
- LLM 使用远程 API；本地 faster-whisper 使用 CPU + int8，不要求显卡。

```bash
cd champion
uv sync --frozen --python 3.12
cd ..
source scripts/env.sh
uv pip check --python champion/.venv/bin/python
```

`champion/uv.lock` 是依赖版本依据。不要先重新克隆上游覆盖 `champion/` 或 `DataSpace/`，当前源码已经包含本项目改进。

## 数据与工具

```bash
python scripts/prepare_assets.py data
python scripts/prepare_assets.py asr
python scripts/prepare_assets.py ffmpeg
python scripts/check_environment.py
```

数据来自 HKUSTDial/DataSpace，固定版本为 `96be19257d7aa251dbce4771d46a26fc36f6dc52`。脚本校验归档 SHA-256，从完整 410 题输入中构建固定公开 60 题的 `data/input60/`，只复制题目及 context，不复制 gold。

ASR 使用固定版本的 tiny、medium 权重，存入 `champion/asr_models/`。FFmpeg/FFprobe 由 static-ffmpeg 提供并链接到 `tools/bin/`。下载较大，脚本支持保留部分下载与完整资产复用。

`docs/data-integrity.json` 等本机完整性记录由脚本生成。它们不提交到 Git，但不要在整理本地环境时随意删除，否则准备脚本可能重新检查或下载资产。

## 文档核查配置

模块复用 Python 标准库、既有列解析器和 SQLite，无需新服务和依赖。新旧 `.env` 均支持 `KDD_DOC_PROFILE`，未声明时默认 `apply`。可以在单次命令前指定 `audit` 或 `off`。该模式单独影响求解输入，不改变抽取缓存的业务值。详见[说明](DOC_PROFILE.md)。不要用不同配置的已完成预测续跑。

## API 配置

```bash
cp -n .env.example .env
chmod 600 .env
```

在本机编辑 `.env` 填入 `MODEL_API_KEY`，不要将令牌写入 README、日志、命令历史或提交。默认四题并行，两个角色共享进程内的两个请求名额。

alpha 统一入口固定 `roles`、`MODEL_REASONING_NAME=ecnu-max` 和 `MODEL_EXECUTION_NAME=ecnu-plus`。底层单轮脚本使用[配置模板](../.env.example)的 `auto`，在默认 ECNU 配置下也解析为 `roles`，自定义非 ECNU 模型仍按 `task` 运行。若旧 `.env` 写有 `KDD_MODEL_ROUTING=task`，单轮运行前可显式传入 `KDD_MODEL_ROUTING=roles` 并核对两个角色名。

## alpha 无计费预览

~~~bash
python scripts/data_agent.py --version
python scripts/data_agent.py preview
~~~

检查 `preview.doc_profile` 为 `apply`（或本次显式选择的模式），`preview.reasoning_model` 为 `ecnu-max`，`preview.execution_model` 为 `ecnu-plus`。预览只校验配置和输入准备情况。在线预检由统一入口执行并保存在每次实验目录。回放依赖本机历史归档，完整说明见[团队指南](TEAM_GUIDE.md)。

定版预览还应显示 `doc_budget=solver`、`local_percent=apply`、`doc_window=off`、`doc_demand=off`。复用旧环境时检查本机变量，切换策略后另开运行目录。见[预算与回退行为](ADAPTIVE_DOCUMENTS.md)。

## 无令牌的离线检查

```bash
python3 -I -B scripts/verify_alpha.py  # 只复核定版统计，无需准备输入
unset MODEL_API_KEY
export KDD_ENV_FILE=.env.example
python scripts/test_check_model.py  # 模拟预检，安装依赖后即可执行
bash scripts/test_offline.sh        # 完整回归须先执行上文的 prepare_assets.py data
```

完整回归包含本地公开题单、输入指纹、合成数据和模拟 HTTP 测试，不下载数据或调用模型。`check_environment.py` 另行验证表格、SQL、PDF、FFmpeg/PyAV 和 Agent 导入能力。
