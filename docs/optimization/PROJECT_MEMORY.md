# KDD 交接 · 2026-12-15 · 恢复 P15 联合候选

- **当前状态**：按 `p15_full_1215_0016_72895/source.tar.gz` 恢复完整运行代码、脚本和测试。P16 恢复实验已结束，含 12 题复用，融合 82.2223 / 42 题通过。保留归档，不跨版本续跑。
- **当前独立基准**：[P15（R6）](../../results/p15_full_1215_0016_72895/scores.csv) 退出 0，60/60。原始 75.7608 / 35 题通过 / 11 个零分；同源融合 85.3610 / 46 题通过 / 7 个零分。跳过配对小集，不能归因单个模块。
- **交付**：`--lite`、提示 `p14`、JOIN 诊断关闭。看板可选预览原始分；全量退出后用 `evaluate_run.py` 评分及 `benchmark_replay.py` 做五组对照。`ablation/single` 另报，不覆盖原始预测。
- **开发**：Lite 仅负责运行保护，P15 中文日期和千分位保真已保留。历史运行授权不延续，不启动新实验。
- [任务清单](../../intro-plan/optimize-plan/optimization_backlog.csv) · [协议](S4_EXPERIMENT_PROTOCOL.md) · [决策](DECISIONS.md) · [实验记录](EXPERIMENT_LOG.md)
