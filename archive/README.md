# 历史资产归档目录（archive）

本目录集中存放初期探索阶段与 2026-10 基线阶段的历史资料、一次性导出分析脚本及未联调配置模板；现行开发与实验请以根目录 [README.md](../README.md)、[AGENTS.md](../AGENTS.md)、[docs/](../docs/) 与 [scripts/](../scripts/) 为准。

## 目录索引

- [archive/docs/](docs/)：初期环境规划与部署记录（已由 [docs/SETUP.md](../docs/SETUP.md) 与 [docs/TEAM_GUIDE.md](../docs/TEAM_GUIDE.md) 替代）
  - [基础环境搭建计划.md](docs/%E5%9F%BA%E7%A1%80%E7%8E%AF%E5%A2%83%E6%90%AD%E5%BB%BA%E8%AE%A1%E5%88%92.md)
  - [项目梳理与环境部署指南.md](docs/%E9%A1%B9%E7%9B%AE%E6%A2%B3%E7%90%86%E4%B8%8E%E7%8E%AF%E5%A2%83%E9%83%A8%E7%BD%B2%E6%8C%87%E5%8D%97.md)
- [archive/scripts/](scripts/)：历史阶段已被新系统替代的一次性归档、试跑、锁检与分析脚本
  - `analyze_experiment.py`：汇总 `runs/baseline_full_20261025` 成绩与耗时
  - `export_public_results.py`：导出脱敏评测结果到 `results/`
  - `export_team_logs.py`：归档脱敏日志与模型对话压缩包
  - `export_team_run.py`：导出团队共享运行目录
  - `run_model_trial.py`：2026-10 历史单模型试跑脚本（已由 `scripts/run_tasks.sh --b0/--b5` 替代）
  - `d6_once.sh`：2026-12-13 D6-R1 一次性预检锁脚本（已由新版 `scripts/check_model.py` 替代）
- [archive/configs/](configs/)：历史或未联调的配置模板
  - `.env.deepseek.example`：DeepSeek 官方 API 未联调候选配置模板（不含令牌）

## 其他历史记录

- 2026-10 全量基线评价与 ECNU 混合模型故障定位记录已移至 [docs/archive/](../docs/archive/)：
  - [本次全量实验评价与耗时分析.md](../docs/archive/%E6%9C%AC%E6%AC%A1%E5%85%A8%E9%87%8F%E5%AE%9E%E9%AA%8C%E8%AF%84%E4%BB%B7%E4%B8%8E%E8%80%97%E6%97%B6%E5%88%86%E6%9E%90.md)
  - [ECNU混合模型修复说明.md](../docs/archive/ECNU%E6%B7%B7%E5%90%88%E6%A8%A1%E5%9E%8B%E4%BF%AE%E5%A4%8D%E8%AF%B4%E6%98%8E.md)
