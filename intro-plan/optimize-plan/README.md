# P15 联合候选与实验交接

先看[交接摘要](../../docs/optimization/PROJECT_MEMORY.md)和[任务清单](optimization_backlog.csv)。当前以 P15 独立全量为基准，原始双评分和同源五组回放分别记录。P16 已回退，历史运行只作审计。

- [Lite 与 Champion 审计](../../docs/optimization/P13_LITE_VS_CHAMPION_AUDIT.md)及 [P14 执行方案](Baseline优化修改总方案.md)解释求解边界。
- [P15 预处理保真与提分验证](P15-预处理保真与提分验证.md)记录预处理设计。[联合候选逐题成绩](../../results/p15_full_1215_0016_72895/scores.csv)不能用于单模块归因。
- [诊断证据](诊断证据与实验边界.md)解释 R5 失分与可比范围。
- [Gemini 离线入口](../../docs/optimization/prompts/README.md)按任务选择提示词。
- [冻结摘要](../../docs/optimization/p14_replay_freeze.json)保存原始基线和 R1–R5 的独立回放指纹。
- [实验协议](../../docs/optimization/S4_EXPERIMENT_PROTOCOL.md)规定冻结、授权、评分和停机条件。

旧在线 B5 已退役。历史实验和决策留作审计，禁止按旧命令启动或将旧预测混入新运行。
