# P19　数据保真、过程挖掘和结果一致性验证

独立离线模块。冠军框架和项目已有数据运行时提供工具，队友 Refine 提供 dates、evidence 和 projection，原评分器独立验收。新增部分以整列可行格式交集、原文定位、工具批次关系、输入回放和行元组核验解释损失。Codex 辅助实现与验证。

在 KDD 根目录，使用项目环境执行以下命令。输出目录必须为新路径。

    unset MODEL_API_KEY
    export KDD_ENV_FILE=.env.example
    PY=./champion/.venv/bin/python
    D=scripts/quality_chain
    "$PY" -B "$D/test_chain.py" -v
    "$PY" -B "$D/run.py" "runs/quality-$(date +%s)"

默认读取 run.py 中完成归档及原单源 Refine。也可用 --pair RAW SINGLE 指定一组具有同样凭据、日志、预测和双评分的完整 60 题归档。--export 仅导出有变化的补值或排序副本。不得将回放作为原始运行或续跑凭据。仅使用可信本地日志，受限 DuckDB 中仅回放可验证单条 SELECT，不执行归档 Python。

- fidelity.py 可独立运行，参数为源 CSV、新 CSV、JSON 字段类型映射。支持 date、numeric、identifier、month、text。保留歧义列与未声明列。需列内格式一致。
- lineage.py 复用 audit_query_transitions 验证归档，关联原值与修正值、批次转移及输出阶段。字段名命中只供筛选。recovery.py 对缺失的数值进行有证据与直接回填对照。已有非空结果不得变动。source_order.py 仅对照原文顺序，不识别问题指定的排序规则。evaluate_chain.py 在候选全部冻结后评分。
- 历史 `--bench` 校验固定的 P20 源码指纹。复核该归档时使用当时的源码和 `KDD_DOC_PROFILE=off`，不更新旧指纹。当前主流程的文档核查使用[独立回放](../../docs/DOC_PROFILE.md)。
- 另加 --bench 指向本机课程资料 P19 目录，需 air.zip、protocol.md 与相邻的保真验收目录。外部材料不随代码分发。详细实验报告、演示和指纹位于本机课程资料 KDD/P19/README.md、演示.html 和 final/summary.json。见 [实验记录](../../docs/optimization/EXPERIMENT_LOG.md)。
- 已知 60 题的局部增益全部集中于第 58 题。直接回填也能同分，原文定位只能说明数值共现。保留原版默认配置，不将历史对照宣传成在线增益。停用该独立入口即可回退。
