# Close Claw 项目交接文档

## 1. 交接目的
本文档用于将当前 `close_claw` 项目交给人工继续处理。重点不是回顾全部历史，而是让接手人能快速回答这几个问题：

- 当前系统是什么状态
- 应该如何启动和人工测试
- 主控制链和最近的重要改造是什么
- 失败时该去哪里看证据
- 目前还有哪些已知风险和未收口项


## 2. 当前项目状态
当前仓库路径：

- `C:\Users\YRQ\Documents\Playground\close_claw`

当前系统不是聊天式 IDE，而是一个带控制面的 AI 开发控制链系统。主链路仍然是：

1. `Intent Confirmation`
2. `Architect`
3. `ContractPreflight`
4. `Architect Gate`
5. `Tester`
6. `Tester Gate`
7. `Executor`
8. `ImplementationPreflight`
9. `ExecutorHarness`
10. `Validator`
11. `Promotion`

控制原则没有变：

- `Steward` 是唯一控制面
- `Gate / Validator / Promotion` 没有被绕过
- `Executor` 只产出 proposal，不直写 canonical
- skill/memory 只作为能力沉淀与上下文注入，不获得控制权


## 3. 最近已完成的关键改造

### 3.1 TUI 收口
全屏 TUI 已完成以下收口：

- 删除了中央上方独立状态框
- 删除了右侧“活动流”板块
- 所有运行态状态统一显示在中央“控制链窗口”
- Gate 简报里增加了 AI 当前方案摘要，而不是只显示审查提示

对应核心文件：

- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\terminal_tui.py`

### 3.2 Executor 从文件级推进到 patch 级
`Executor` 不再只是一次生成大包文件，而是走：

1. blueprint
2. changed file plan
3. patch plan
4. deterministic patch apply
5. static validation
6. assembled `MergeCandidate`

对应核心文件：

- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\patch_layer.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\generation_layer.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\execution_layer.py`

### 3.3 Patch 协议层
patch 生成链现在有显式协议层：

1. raw payload decode
2. deterministic normalization
3. semantic validation
4. apply + static validation

其中：

- `replace_all`
- `rationale`

这类机械可推导字段允许由协议层补齐，并留下审计痕迹。

但真正语义必填字段缺失时，仍会报 `artifact_shape_failure`，不会静默吞掉。

### 3.4 诊断先行 + 人工批准 + 自我修复
当前失败链不再只是“失败后只读摘要”。现在的行为是：

1. 系统先归因
2. `Steward` 生成结构化诊断摘要和修复建议
3. TUI 进入批准态
4. 人工批准具体方案
5. 系统按批准方案继续修复

这套链已经接入全屏 TUI，不要求必须跳去外部 CLI。

对应核心文件：

- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\pipeline.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\control_layer.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\intervention_layer.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\models.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\terminal_tui.py`


## 4. 当前支持的失败分类
当前 `InterventionBriefing.issue_type` 已细化为：

- `artifact_shape_failure`
- `transport_failure`
- `undeclared_dependency`
- `syntax_failure`
- `runtime_failure`

含义：

- `artifact_shape_failure`：模型吐出的工件或 patch payload 结构不完整
- `transport_failure`：模型调用链卡在网络/SSL/timeout/remote disconnect
- `undeclared_dependency`：实现或测试引用了未在契约中声明的依赖
- `syntax_failure`：实现预检阶段发现语法错误
- `runtime_failure`：真正进入执行/验证后出现运行时缺陷


## 5. TUI 当前人工操作方式

### 5.1 推荐启动方式
先重建镜像：

```powershell
docker build -t close_claw-test:latest C:\Users\YRQ\Documents\Playground\close_claw
```

再设置 GLM key：

```powershell
$env:ZHIPUAI_API_KEY="你的真实 GLM key"
```

启动中文全屏 TUI：

```powershell
docker run --rm -it -e TERM=xterm-256color -e ZHIPUAI_API_KEY -v "C:\Users\YRQ\Documents\Playground\close_claw:/app" -w /app close_claw-test:latest close-claw ui --lang zh --workspace-root /app/runtime/manual_ui
```

不要再用这类命令作为默认启动方式：

```powershell
python -m pip install -e .[dev] ...
```

原因：

- 当前环境到 `pypi.org` 可能出现 SSL EOF
- 运行时 `pip install` 会触发 build isolation
- 容易在启动前就被 `setuptools` 拉取失败卡住

如果必须在容器内临时安装，至少用：

```powershell
python -m pip install --no-build-isolation -e .[dev]
```

但这不是首选。

### 5.2 TUI 内的基本交互
运行时主要操作：

- `F2`：切换中英文
- `q`：在终态时退出
- `/status`：回到控制链窗口
- `/history`：查看历史事件
- `/artifacts`：查看工件引用
- `/brief`：在 Gate 打开时查看 Gate 简报

### 5.3 Intervention / Repair Approval 态
如果进入人工批准修复态，底部命令栏应可用。

可以直接输入：

```text
/choose 1
/choose 2
/choose recommended
```

也可以点按钮：

- 左侧 `Approve` 会映射到方案 1
- 左侧 `Reject` 会映射到方案 2

当前这条恢复链已经接通到：

- `PipelineRunner.resolve_intervention(...)`

如果看到 intervention 但命令栏完全不可用，说明你跑的不是最新镜像或最新代码。


## 6. 上游工件是否会传给执行层
答案是：会，而且是明确传递，不是凭空生成。

执行层 `Executor` 当前吃的上游工件是：

- 已批准的 `contract_pack`
- 已批准的 `test_pack`

关键位置：

- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\context_builder.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\pipeline.py`

具体表现：

- `build_for_executor(...)` 会装入 `contract_pack` 和 `test_pack`
- `Executor` 不是按自由发挥写实现，而是按上游契约和测试约束来出实现 proposal

也就是说，流程不是：

- “先有执行，再让测试来兜底”

而是：

- `Architect` 定契约
- `Tester` 定测试约束
- `Executor` 依照这两者生成实现


## 7. 运行工件在哪里看
如果使用：

- `--workspace-root /app/runtime/manual_ui`

那么主机上对应的是：

- `C:\Users\YRQ\Documents\Playground\close_claw\runtime\manual_ui`

重点目录：

- `C:\Users\YRQ\Documents\Playground\close_claw\runtime\manual_ui\.runs`
- `C:\Users\YRQ\Documents\Playground\close_claw\runtime\manual_ui\canonical`
- `C:\Users\YRQ\Documents\Playground\close_claw\runtime\manual_ui\skills`
- `C:\Users\YRQ\Documents\Playground\close_claw\runtime\manual_ui\memory`

单次 run 常看这些文件：

- `run_manifest.json`
- `phase_journal.jsonl`
- `dead_letter_snapshot.json`
- `attempts/<n>/artifacts/intervention_briefing.json`
- `attempts/<n>/artifacts/rework_feedback/*.json`
- `attempts/<n>/artifacts/executor_patch_protocol_failure.json`
- `attempts/<n>/artifacts/executor_file_patch_plans.json`
- `attempts/<n>/artifacts/llm_calls/*.json`
- `attempts/<n>/merge_candidate/manifest.json`
- `attempts/<n>/execution_report.json`
- `attempts/<n>/validator_report.json`


## 8. 当前已知问题

### 8.1 GLM transport failure 仍然存在
常见表现：

- `SSL: UNEXPECTED_EOF_WHILE_READING`
- `The read operation timed out`
- `Remote end closed connection without response`

系统现在已经能：

- 把这类问题分类为 `transport_failure`
- 给出结构化诊断
- 在 TUI 中要求人工批准下一步动作

但这不代表外部传输层问题本身已经消失。

### 8.2 全量回归没有在最新一轮全部跑完
最新一轮和“批准修复链”直接相关的 Docker 定向回归已经通过，但整仓全量 `pytest` 没有在本轮再次完整封板。

当前已确认通过的定向 Docker 回归：

- `tests/test_terminal_tui.py`
- `tests/test_control_layer_property.py`
- `tests/test_pipeline_integration.py`

结果：

- `45 passed`

因此当前状态是：

- 主链相关改造已验证
- 但还不能把它视为“整仓最终封板版”

### 8.3 主机 Python 环境不可依赖
当前宿主机上的 `python` / `py` 调用异常，不适合作为本地运行基线。

结论：

- 继续坚持 Docker-only


## 9. 最近人工接手时最可能遇到的问题

### 情况 A：TUI 启动前就报 pip / setuptools / SSL
原因：

- 运行时又调用了 `pip install -e .[dev]`
- 容器到 PyPI 的 SSL 不稳定

处理：

- 先 `docker build`
- 运行时直接调用 `close-claw ui`

### 情况 B：看起来总死在“实现生成”
原因通常不是一个，而是这些问题都被路由回 `executor`：

- patch shape failure
- invalid JSON / truncated payload
- transport failure
- implementation preflight failure

处理：

- 先看 `intervention_briefing.json`
- 看它到底是：
  - `artifact_shape_failure`
  - `transport_failure`
  - `undeclared_dependency`
  - `syntax_failure`
  - `runtime_failure`

不要只看 UI 上“当前阶段：实现生成”这几个字。

### 情况 C：进入 intervention 但不知道该选什么
优先判断：

- 如果是 `transport_failure`
  - 先选 `retry_executor_with_narrower_scope`
  - 如果已经做过一次 scope reduction 还失败，再考虑 `reduce_scope_via_architect`

- 如果是 `artifact_shape_failure`
  - 先选 `repair_executor_payload_shape`
  - 如果指纹重复、切片明显过大，再考虑 `reduce_scope_via_architect`

- 如果是 `undeclared_dependency`
  - 取决于你是否接受这个依赖进入契约


## 10. 建议的人工接手顺序

1. 先重建镜像  
2. 用一个小任务验证 TUI 和批准链  
3. 再用真实任务压 executor  
4. 遇到 failure 时先读 `intervention_briefing.json`，再决定 route  
5. 如果要封板，再补整仓全量 Docker 回归

推荐小任务：

- `实现一个命令行待办清单`
- `实现一个文本状态服务`
- `实现一个简单日志解析器`

不建议上来就测：

- 大 GUI
- 大型网络交互系统
- 依赖图复杂的任务


## 11. 本轮重点验证结果
本轮最新已完成的 Docker 定向验证命令：

```powershell
docker run --rm -v "C:\Users\YRQ\Documents\Playground\close_claw:/app" -w /app close_claw-test:latest sh -lc "python -m pip install -e .[dev] >/tmp/close_claw_pip.log && pytest tests/test_terminal_tui.py tests/test_control_layer_property.py tests/test_pipeline_integration.py -q"
```

结果：

- `45 passed`

说明：

- 这条命令是测试用，不是推荐的人工启动方式
- 推荐的人工启动方式仍然是先 `docker build`，再直接运行 `close-claw ui`


## 12. 最关键的源码入口
如果要继续人工改，优先看这些文件：

- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\pipeline.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\control_layer.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\intervention_layer.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\patch_layer.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\generation_layer.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\execution_layer.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\context_builder.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\terminal_tui.py`
- `C:\Users\YRQ\Documents\Playground\close_claw\src\close_claw\workspace.py`


## 13. 交接结论
当前项目已经具备：

- 统一控制链
- patch 级 Executor
- 显式 failure classification
- TUI 内联 intervention approval
- skill/memory 治理基础

但它仍然不是“无风险封板版”。人工接手时最应该盯的不是普通业务逻辑，而是：

- executor 侧的大模型返回稳定性
- transport failure 的频率
- intervention 选项是否足够准确
- 全量回归是否能全部通过

如果接手目标是“继续人工处理项目”，当前最合适的工作模式是：

- Docker-only
- 小任务先验
- 失败时以 `intervention_briefing` 和 `phase_journal` 为主证据
- 不依赖宿主机 Python
