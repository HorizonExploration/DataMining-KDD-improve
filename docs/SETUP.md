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

## API 配置

```bash
cp -n .env.example .env
chmod 600 .env
```

在本机编辑 `.env` 填入 `MODEL_API_KEY`，不要将令牌写入 README、日志、命令历史或提交。默认模板为文本 plus、视频 max，四题并行、请求合计上限二。它们是不同层级的并发参数。

先做非计费预览。`--lite` 在加载 `.env` 前设置运行预设，覆盖方式见[运行说明](加速运行与断点续跑.md)：

```bash
KDD_SOLVER_PROMPT=p14 KDD_JOIN_DIAGNOSTICS=0 bash scripts/run_tasks.sh --lite --all --dry-run
```

获得授权并确定请求与时间预算后，再做双路预检。下列命令逐条执行，预检失败或路由未确认时停止。示例题并非全量运行的必经步骤。

```bash
python scripts/check_model.py
bash scripts/run_tasks.sh --b0 task_44 --live
bash scripts/run_tasks.sh --lite task_102 --live
```

预检验证文本和图像的工具往返及模型路由，不验证剩余额度或完整视频流程。全量前确认额度及缓存目录。

## 全量、日志与评分

```bash
KDD_SOLVER_PROMPT=p14 KDD_JOIN_DIAGNOSTICS=0 KDD_RUN_TIMEOUT=24h bash scripts/run_tasks.sh --lite --all
```

保存启动时打印的目录为 `RUN_DIR`。`console.log` 记录进度，`predictions/` 保存原始输出。新实验默认实时展示融合分，退出后自动生成 `final/predictions/` 与 `final/evaluation.json`。确认退出码为 0 且全量凭据齐全后，可用下列命令复核；若 `final/` 缺失，此命令会尝试生成并更新评分，不是只读查询。

```bash
python scripts/evaluate_run.py "$RUN_DIR"
```

只有独立看板和退出后评分器能读 gold，不向 Solver、Refine 或调度决策反馈评分。异常退出时先看[续跑说明](加速运行与断点续跑.md)，不要重写历史归档。

## 无令牌的离线检查

```bash
unset MODEL_API_KEY
export KDD_ENV_FILE=.env.example
python scripts/test_check_model.py  # 模拟预检，安装依赖后即可执行
bash scripts/test_offline.sh        # 完整回归须先执行上文的 prepare_assets.py data
```

完整回归包含本地公开题单、输入指纹、合成数据和模拟 HTTP 测试，不下载数据或调用模型。`check_environment.py` 另行验证表格、SQL、PDF、FFmpeg/PyAV 和 Agent 导入能力。
