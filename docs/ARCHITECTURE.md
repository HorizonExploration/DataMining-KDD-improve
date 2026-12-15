# 系统结构与改进范围

```mermaid
flowchart TD
    A[公开60题 task.json + context] --> B[Agent 主循环]
    B --> C{是否有视频}
    C -->|是| D[ecnu-max + CPU语音转写 + 关键帧]
    C -->|否| E[ecnu-plus]
    D --> F[相关性判断与文档结构化]
    E --> F
    F --> G[数据探索 / DuckDB / solver.py]
    G --> H[prediction.csv + 完成凭据]
    H --> I[单源 Refine：日期、源表核对、投影]
    I --> J[实时只读预览 / 退出后最终双评分]
```

## 核心入口

| 文件 | 职责 |
|---|---|
| `champion/src/data_agent_baseline/zz_agent_v2.py` | 批量任务、单循环控制、阶段计时与统一提交出口 `commit_task_prediction` |
| `tools_v2/solver_progress.py` | `lite` 轨迹校准收敛控制（静态 `tools` 定义、执行前原子探查闸门、1 次 schema 恢复与有界早停） |
| `tools_v2/general_tools.py` | 模型配置、按视频输入路由、客户端构造 |
| `tools_v2/model_http.py` | 异步限流、429 与瞬态传输异常指数退避、阶段请求预算、脱敏请求用量 |
| `tools_v2/speed_runtime.py` | 同步/异步共享预算、冷却恢复、后台视频单路执行 |
| `tools_v2/artifact_cache.py` | 文档缓存指纹、完整性检查与原子写入 |
| `tools_v2/runtime_config.py` / `quality_config.py` | `p14-v1` 分别解析执行保护、提示版本和 JOIN 诊断，三者纳入运行身份 |
| `agents_v2/solver_agent.py` / `tools_v2/explore_tool.py` | `KDD_SOLVER_PROMPT` 选择提示，`KDD_JOIN_DIAGNOSTICS` 控制附加统计，均不依赖收敛控制器 |
| `tools_v2/run_state.py` | 源码、输入、模型、质量配置、双评分器指纹、`lite` 轻量结构校验 `validate_prediction_structural` 与完成凭据 |
| `doc_tools/doc_prepare.py` | 文档抽取、缓存使用和结构化表生成 |
| `video/frame_html_tool.py` | 视频截图转版面文本，继承任务模型与线程上下文 |
| `scripts/run_tasks.sh` / `live_progress.py` / `check_model.py` | 实验入口、独立看板、双路预检；`--live-score` 和 `--refine` 仅为兼容参数 |
| `scripts/refine_predictions.py` / `source_checks.py` / `output_contract.py` | 确定性单源处理：日期 → 来源证据 → 投影。只读任务上下文，不使用模型或评分反馈 |
| `scripts/evaluate_run.py` / `compare_runs.py` / `benchmark_replay.py` | 退出后固定快照双评分；新运行默认比较融合结果，`compare_runs.py --raw` 仅作原始诊断。五组消融独立输出 |
| `scripts/diagnose_doc_extraction.py` / `check_responses.py` | 只读上游文档抽取诊断（跳过/稀疏/失败/已证漏段/来源不足）与历史日志路由异常巡检 |

表中 `tools_v2/`、`doc_tools/`、`video/` 相对 `champion/src/data_agent_baseline/`，`scripts/` 相对仓库根目录。

## 在线与离线边界

- B0 与 Lite 共享任务循环。Lite 按模型轮计算停滞，工具定义保持静态。`run_solver` 清理上一次候选，Lite 将成功执行的脚本和 CSV 哈希绑定到提交检查。视频直接写表单独标注，结构通过不代表业务正确。
- `scripts/output_contract.py` 仅供离线 Refine 识别目标列与保护列。它与规则脚本进入派生身份，改动不改变在线源码指纹。所有题集共用 `refine_table` 和 `score_snapshot`。看板在临时目录计分，退出后原子发布 `final/`。根目录原始分用于诊断，不回流 Agent。
- 文档抽取在 `doc_tools/fanout_struct.py` 保护原始日期、缺失标记和金额单位，转换失败保留原值并避免错误复用。`scripts/diagnose_doc_extraction.py` 只读诊断，不能据此修改预测。
- 研发状态见[任务清单](../intro-plan/optimize-plan/optimization_backlog.csv)，验收见[实验协议](optimization/S4_EXPERIMENT_PROTOCOL.md)。

## 本项目新增与适配

上游已有 Agent、数据处理和多模态流程。本项目新增文档缓存、共享请求预算、完成凭据与实验管理模块，并适配 ECNU API。相关性投票、分区抽取和求解循环仍来自参考系统，不能将整个参考实现当作本项目从零开发。

模型路由读取任务上下文中的编号，再检查输入目录是否存在视频；编号仅用于定位输入，不包含逐题答案或硬编码模型清单。线程通过 contextvars 继承模型路由，截图识别也读取同一任务配置。

进程内所有模型请求受共享预算限制；它不限制同一令牌在其他程序中的调用。HTTP 指标保存状态、模型名、耗时和用量，不保存鉴权头或完整请求体。历史未覆盖同步调用的指标不能与修复后的请求计数直接作总量比较。

缓存仅复用完整成功的文档抽取，身份包括内容、知识背景、模型、思考配置、相关代码与依赖锁。失败分区、转换错误或校验失败的缓存会被拒绝；不缓存 gold 或任务预测。未声明模型版本时，缓存按日期隔离。

## 实验与评测边界

`completion.json` 说明模型流程正常结束、CSV 可读且哈希匹配，不证明业务答案正确。模型/源码变化后保留旧输出需要显式审查并记录来源，不能绕过验证直接改指纹。

课程评分按列匹配并按 `λ=0.1` 扣除多余预测列；官方评测按配置进行类型归一和完整行关系比较。两者应并列报告，不能互相替代。

公开结果是“33份历史plus + 27份max”的恢复性实验。未来若验证纯统一路由方案，应另建干净实验，固定输入、缓存策略、代码及模型配置，完整运行60题。
