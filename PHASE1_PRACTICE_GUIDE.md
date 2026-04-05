# 第一阶段实践指南

## 1. 文档定位

本文档作为 `close_claw` 项目第一阶段提交件,用于指导评审者或操作者在 **只使用 Docker** 的前提下,完成当前 MVP 的安装确认、链路验证、人工 Gate 审查和工件检查。

本文档严格贴合以下设计基线:

- `.kiro/specs/ai-dev-control-system`
- `close_claw.md`

本阶段不把系统定义为通用聊天式 IDE,而是定义为 **AI 自动化开发控制系统的可运行、可验证、可人工把关的最小闭环交付**。

## 2. 第一阶段目标

第一阶段提交要证明的不是“模型能不能写代码”,而是下面这些控制能力已经落地:

1. `Steward` 作为唯一控制面可以驱动主链路流转。
2. 主链路保持完整:
   `Steward -> Architect -> ContractPreflight -> Architect Gate -> Tester -> Tester Gate -> Executor -> ImplementationPreflight -> ExecutorHarness -> Validator -> Promotion`
3. 人类可以在 `Architect Gate` 和 `Tester Gate` 前置介入,而不是在末端补救。
4. 执行发生在隔离环境,并产出结构化证据和可追溯工件。
5. 只有通过 `Promotion` 的结果才会写入 canonical workspace。
6. 终端控制台支持中英文切换,且中文功能与英文保持同步。

## 3. 本阶段提交内容

当前第一阶段提交建议按以下范围验收:

- Docker 容器化运行入口:
  - `Dockerfile`
  - `docker-compose.yaml`
- 核心控制链实现:
  - `src/close_claw/pipeline.py`
  - `src/close_claw/control_layer.py`
  - `src/close_claw/execution_layer.py`
  - `src/close_claw/executor_harness.py`
  - `src/close_claw/validation_layer.py`
  - `src/close_claw/promotion_layer.py`
- 工作区与工件治理:
  - `src/close_claw/workspace.py`
  - `src/close_claw/context_builder.py`
  - `src/close_claw/reliability_layer.py`
- 终端人工测试入口:
  - `src/close_claw/cli.py`
  - `src/close_claw/terminal_ui.py`
  - `src/close_claw/localization.py`
- 自动化验证:
  - `tests/`

## 4. 运行前提

执行本实践指南前,应满足以下条件:

- 本机已安装 Docker Desktop。
- 仓库路径为 `C:\Users\YRQ\Documents\Playground\close_claw`。
- 不在主机 Python 环境直接运行项目。
- 若要联通真实模型,需要设置 `ZHIPUAI_API_KEY`。
- 当前默认 live 模型为 `glm-5`。

说明:

- 之所以默认使用 `glm-5`,是因为当前容器化验证路径优先保证可测通。
- 若后续模型权限变化,可再单独调整 `--glm-model`。

## 5. 第一阶段标准操作流程

### 5.1 回归测试

先确认整仓状态可回归:

```powershell
docker run --rm -v "C:\Users\YRQ\Documents\Playground\close_claw:/app" -w /app close_claw-test:latest pytest
```

预期结果:

- 测试全部通过
- 当前基线结果为 `58 passed`

### 5.2 模型联通测试

若本阶段验收包含真实 LLM 联通,执行:

```powershell
$env:ZHIPUAI_API_KEY="你的key"
docker run --rm -e ZHIPUAI_API_KEY -v "C:\Users\YRQ\Documents\Playground\close_claw:/app" -w /app close_claw-test:latest `
  close-claw llm-smoke `
  --backend glm `
  --output json
```

预期结果:

- `requested_model` 为 `GLM-5`
- `resolved_model` 为 `glm-5`
- `content` 非空

### 5.3 中文终端界面人工测试

启动中文界面:

```powershell
$env:ZHIPUAI_API_KEY="你的key"
docker run --rm -it -e ZHIPUAI_API_KEY -v "C:\Users\YRQ\Documents\Playground\close_claw:/app" -w /app close_claw-test:latest `
  close-claw ui `
  --lang zh `
  --workspace-root /app/runtime/manual_ui_zh
```

预期首屏:

- 显示 `Close Claw 控制台`
- 显示蓝色外星人 ASCII 吉祥物
- 显示 `Session Context / 会话上下文`
- 可以继续录入任务信息

推荐录入内容:

任务目标:

```text
Build hello status service
```

成功标准:

```text
tests pass
entry point prints the expected message
```

关键约束:

```text
python only
docker validation only
```

明确非目标:

```text
network integrations
```

### 5.4 英文终端界面人工测试

启动英文界面:

```powershell
$env:ZHIPUAI_API_KEY="你的key"
docker run --rm -it -e ZHIPUAI_API_KEY -v "C:\Users\YRQ\Documents\Playground\close_claw:/app" -w /app close_claw-test:latest `
  close-claw ui `
  --lang en `
  --workspace-root /app/runtime/manual_ui_en
```

预期结果:

- 功能与中文界面完全一致
- 仅展示语言不同,不改变控制链和数据契约

### 5.5 Gate 审批操作

进入 `Architect Gate` 或 `Tester Gate` 后,建议至少测试以下命令:

- `/status`
- `/brief`
- `/history`
- `/artifacts`
- `/diff`
- `/edit make the contract stricter`
- `/approve looks good`
- `/reject needs stronger tests`

也可以直接输入自然语言问题,例如:

```text
Why this scope?
```

Gate 验收重点:

- 系统先展示 `GatekeeperBriefing`
- 支持推荐追问和自然语言追问
- 支持原地修订和 diff 查看
- `approve` 和 `reject` 会进入明确路由
- `reject` 后生成新的 `attempt_no`,而不是覆盖当前 attempt

### 5.6 工件检查

一次成功 run 后,建议检查以下落盘内容:

- `runtime/<workspace>/.runs/run-.../run_manifest.json`
- `runtime/<workspace>/.runs/run-.../phase_journal.jsonl`
- `runtime/<workspace>/.runs/run-.../attempts/1/`
- `runtime/<workspace>/.runs/run-.../attempts/1/artifacts/llm_calls/`
- `runtime/<workspace>/.runs/run-.../attempts/1/validator_report.json`
- `runtime/<workspace>/.runs/run-.../attempts/1/promotion_report.json`
- `runtime/<workspace>/canonical/src/`
- `runtime/<workspace>/canonical/tests/`

检查重点:

- `run_id` 和 `attempt_no` 可追溯
- 关键阶段有结构化记录
- `llm_calls` 已落盘
- canonical workspace 只有在 `Promotion` 成功后才有结果

## 6. 第一阶段验收清单

满足以下条件即可视为第一阶段提交合格:

- 只能在 Docker 中完成验证,未依赖主机 Python 运行。
- `pytest` 在容器内通过。
- `close-claw ui` 可以启动并进入人工审查流程。
- `Architect Gate` 和 `Tester Gate` 都能完成审查与命令交互。
- 系统能输出结构化 run 工件,而不是只打印完成消息。
- `Promotion` 成功后,结果会进入 canonical workspace。
- 中英文界面功能一致。
- 吉祥物展示为蓝色外星人 ASCII。

## 7. 交付建议

作为第一阶段提交,建议一并附上以下材料:

1. 本文档 `PHASE1_PRACTICE_GUIDE.md`
2. 容器化验证命令
3. 一次成功 run 的 `run_id`
4. 对应 `.runs/run-...` 目录
5. 对应 `runtime/<workspace>/canonical/` 输出

推荐提交口径:

- 已完成 Docker-only 验证链路
- 已完成人工 Gate 审查链路
- 已完成中英文终端界面
- 已完成结构化工件与 canonical 收敛验证

## 8. 风险与边界说明

第一阶段提交仍然遵守以下边界:

- 不把系统包装成通用 IDE。
- 不在主机环境直接执行代码。
- 不绕过 `Architect Gate` 和 `Tester Gate`。
- 不允许 `Executor` 直接写入 canonical workspace。
- 不以“测试绿了”替代双验证链。

如需继续进入下一阶段,建议在此基础上补充:

- 更细的人工测试记录模板
- 失败分支验收脚本
- 提交版运行录像或终端录屏
- 正式阶段报告
