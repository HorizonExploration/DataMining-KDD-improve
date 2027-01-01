# 研发阶段与历史资料

当前版本见 [alpha](../../README.md) 与[整合记录](../../docs/optimization/HISTORY.md)。下列计划用于解释研发过程，当前操作以团队指南为准。

- [Lite 与 Champion 审计](../../docs/optimization/P13_LITE_VS_CHAMPION_AUDIT.md)及 [P14 执行方案](Baseline优化修改总方案.md)解释求解边界。
- [P15 预处理保真与提分验证](P15-预处理保真与提分验证.md)记录预处理设计。[联合候选逐题成绩](../../results/p15_full_1215_0016_72895/scores.csv)不能用于单模块归因。
- [诊断证据](诊断证据与实验边界.md)解释 R5 失分与可比范围。
- [开发入口](../../docs/optimization/prompts/README.md)按任务选择提示词。
- [冻结摘要](../../docs/optimization/p14_replay_freeze.json)保存原始基线和 R1–R5 的独立回放指纹。
- [实验协议](../../docs/optimization/S4_EXPERIMENT_PROTOCOL.md)规定冻结、授权、评分和停机条件。

旧在线 B5 已退役。历史实验和决策留作审计，禁止按旧命令启动或将旧预测混入新运行。
