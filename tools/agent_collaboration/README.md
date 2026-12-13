# KDD 与 AGY 的任务交接

在 KDD 根目录使用 WSL、Python 3.11+、已登录的 `~/.local/bin/agy`。Codex 整理任务，你确认后由 AGY 在临时副本内工作，Codex 独立复核报告和补丁。无需后台服务。

## 首次复核

如果本机已经准备好 `s401-audit`，直接查看和执行。

```bash
python3 tools/agent_collaboration/dispatch.py show s401-audit
python3 tools/agent_collaboration/dispatch.py run s401-audit
```

核对任务、文件列表、时间及额度后，在终端输入 `s401-audit` 确认。完成后告诉 Codex “复审 s401-audit”，无需粘贴报告。

## 新任务

```bash
tool=tools/agent_collaboration/dispatch.py
python3 "$tool" prepare s401-review-02 '只读检查预检失败路径，给出证据和未验证项。' \
  --read scripts/check_model.py scripts/test_check_model.py --seconds 600
python3 "$tool" run s401-review-02
python3 "$tool" show s401-review-02
```

改动任务使用 `--edit` 指定已有文本文件，`--read` 放其余依赖。只支持 `AGENTS.md` 以及 `scripts/`、`champion/src/`、`docs/optimization/` 内的 `.md`、`.py`、`.sh`。每个任务使用新 ID。任务创建后源码变化会阻止启动。临时新增文件不带回，删除、链接替换或改动只读输入会导致交接失败。

## 复审

`.agent-workspace/` 已忽略。`tasks/` 保存任务和源文件指纹，`sessions/` 保存状态（含失败时的结构化阶段、错误分类、退出码、耗时及脱敏 `stderr_summary`），`reports/` 保存返回文本、会话 ID、用量等可用字段，以及可选的同名 `.patch` 或失败诊断 `.failure.json`，`reviews/` 保存复审决定。AGY 成功只进入 `pending_review`。将报告和补丁当作待核实的输入。检查实际改动、当前源码、反例及离线测试后记录结论。

> 说明：`s401-audit`（2026-12-12）发生于本次 H1 整改前，当时 `stderr` 被丢弃且未保存结构化失败报告，因此原始 `stderr` 已丢失，无法事后确认其真实失败根因；该记录按原样保留，不得覆盖或重置。如需再次使用真实 AGY，必须新建任务 ID 并由用户在交互终端人工确认。

```bash
task_id=s401-review-02
git apply --check ".agent-workspace/reports/$task_id.patch"
python3 tools/agent_collaboration/dispatch.py review "$task_id" changes_requested '填写具体问题和复现证据'
python3 tools/agent_collaboration/dispatch.py review "$task_id" accepted '填写已通过的检查和剩余限制'
```

替换占位符，只有生成补丁时才检查补丁，两种结论选其一。复审不会应用补丁。失败、超时或中断保留记录及 `.failure.json`，不自动重试。`stderr_summary` 仅保留已知安全分类或长度统计，未知原始输出与敏感令牌均不落盘。查明原因后另建任务。若 AGY 要求工作区信任或权限，保留官方权限检查。

## 边界

`run` 会通过官方 CLI 使用 Google 服务，限一次 CLI 启动，不限制内部模型调用次数或费用。默认 600 秒，外层另留 5 秒退出时间。禁止把密钥、私有数据、在线实验命令放入任务或输入文件。工具使用环境变量白名单、临时副本和 `--sandbox`，仍依赖本机 CLI 权限及配置。副本和提示词无法保证操作系统级隔离。报告只做常见密钥格式遮盖，补丁保留原文，分享前需人工检查。KDD 真实预检和在线题目实验另行授权。

工具回归使用 `python3 tools/agent_collaboration/test_dispatch.py`，仅启动模拟进程。
