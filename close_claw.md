# AI 自动化开发控制系统 PRD（草案）

## 1. 文档信息

- 产品名称：AI 自动化开发控制系统
- 文档类型：产品需求文档（PRD）
- 当前状态：草案 v0.1
- 适用阶段：方向确认 / MVP 范围评审

---

## 2. 产品概述

### 2.1 产品定义

本产品不是一个“会写代码的大模型”，也不是一个单点 AI 编程助手，而是一个面向软件交付过程的 AI 原生开发控制系统。

该系统通过：

- 单控制面统一调度
- 多执行体隔离执行
- 契约与测试先行
- 机器裁决事实
- 人类裁决价值
- 记忆沉淀持续优化

将 AI 从“代码生成器”升级为“可治理、可验证、可扩展的软件交付系统”。

### 2.2 一句话定位

一个以 `Steward` 为控制面、以 `Architect -> ContractPreflight -> Architect Gate -> Tester -> Tester Gate -> Executor -> ImplementationPreflight -> ExecutorHarness -> Validator -> Promotion` 为主链路、以 `Skill` 和 `Memory` 为能力沉淀层的 AI 自动化开发控制系统。

### 2.3 目标用户

- 需要借助 AI 持续推进真实工程任务的独立开发者
- 管理复杂任务拆解、实现、测试、验收流程的小团队
- 希望把 AI 从“辅助写代码”升级为“半自动交付系统”的工程负责人

---

## 3. 问题定义

### 3.1 当前开发模式的核心问题

传统“单一全能 AI”开发模式存在以下结构性缺陷：

- 上下文污染：任务变复杂后，单一上下文容易漂移
- 风险失控：改配置、删文件、部署等高风险动作容易被跳过流程
- 验收失真：AI 可能围绕错误理解写出看似全绿的结果
- 并发脆弱：多个任务同时推进时，容易相互覆盖、相互污染
- 经验浪费：失败与有效方法无法结构化沉淀

### 3.2 产品要解决的根问题

本产品要解决的不是“如何让 AI 更会写代码”，而是：

- 如何让 AI 在工程边界内稳定推进任务
- 如何把自然语言目标转为机器可执行约束
- 如何让测试和验收真正构成机器裁决事实
- 如何让高风险操作受控
- 如何让多代理并发执行但状态可收敛
- 如何把经验沉淀为可复用方法

---

## 4. 产品目标与非目标

### 4.1 产品目标

本产品在 MVP 阶段的目标为：

1. 构建一个最小可闭环的 AI 开发执行链路：
   `Intent -> Architect -> ContractPreflight -> Architect Gate -> Tester -> Tester Gate -> Executor -> ImplementationPreflight -> ExecutorHarness -> Validator -> Promotion`
2. 确保“契约校验链”和“意图验收链”同时存在
3. 确保执行发生在隔离沙箱中，并生成结构化执行证据
4. 确保验证通过的变更可安全收敛到 canonical workspace
5. 确保高风险动作不能绕过协议
6. 为后续 Skill 治理、记忆沉淀、多代理并发打下基础

### 4.2 非目标

MVP 阶段不追求：

- 做成通用 IDE 聊天产品
- 一开始就支持大规模多代理并发
- 一开始就做复杂事件总线与分布式调度
- 一开始就覆盖所有编程语言和运行时
- 让人类完全退出决策链

---

## 5. 核心原则

### 5.1 机器裁决事实，人类裁决价值

机器负责裁决：

- 代码是否可运行
- API 是否打通
- 配置是否生效
- 测试是否通过
- 健康检查是否异常
- 是否建议回滚

人类负责裁决：

- 方案是否符合业务目标
- 架构演化是否值得继续
- 是否接受当前交付结果

### 5.2 单控制面，多执行体

- `Steward` 是唯一控制面
- `Executor` 负责生成或修订实现
- `ExecutorHarness` 负责隔离执行与取证
- 子代理未来可以扩展，但主工作区写入必须收敛到单点

### 5.3 契约先于实现

- 先由 `Architect` 输出边界和契约
- 再由 `Tester` 生成机器可裁决的验证链
- `Executor` 只在契约与测试约束下实现

### 5.4 防止“测试回音壁”

系统必须长期保留两条独立验证来源：

- 契约校验链：验证“有没有按设计实现”
- 意图验收链：验证“这个设计是不是人真正想要的”

### 5.5 隔离执行，证据优先

执行结果不能只返回“完成了”，必须返回结构化证据，供后续裁决使用。

### 5.6 有限重试，死信兜底

系统不能假设所有节点都会在有限轮次内自动收敛。

- 任一局部回退链路都必须有最大重试次数
- 达到上限后必须触发循环中断器
- 任务必须进入 `HUMAN_INTERVENTION_REQUIRED` 死信状态
- 系统必须输出可复盘的循环轨迹与错误快照

对于人类主动终止的任务，系统必须支持 `STOPPED_BY_HUMAN` 终态，而不是继续自动流转。

### 5.7 全局重试与 Attempt 隔离原则

任何会重新生成工件的自动重试，在重新生成 `ContractPack`、`TestPack`、`MergeCandidate`、`ValidatorReport` 或 `PromotionReport` 之前，必须先由 `Steward / Run Workspace` 分配新的、单调递增的 `attempt_no`，并创建全新的物理目录。

严格禁止在当前 attempt 目录下原地覆盖关键工件。

只有纯读取、纯判定、纯回放这类不会重新生成工件的操作，才允许继续使用当前 `attempt_no`。

### 5.8 上下文预算与分层摘要原则

系统必须默认假设 `ContractPack`、`TestPack`、`ExecutionReport` 和累计证据会超过单次 prompt 的可承载范围。

因此，任一 Agent 在消费上游工件前，必须先通过带预算约束的 `ContextPack` 获取：

- 必要字段
- 结构化摘要
- 关键片段摘录
- 指向完整 artifact 的引用

严格禁止将全量 artifact 无差别注入所有 Agent。

### 5.9 沙箱效率与复用原则

隔离执行必须同时满足正确性和性能约束。

系统必须明确：

- 冷启动预算
- 环境复用条件
- 依赖缓存策略
- 基础镜像或虚拟环境缓存策略

在不破坏隔离正确性的前提下，应优先复用可验证安全的执行环境，而不是在每个 attempt 上都全量重建。

### 5.10 Judge 稳定性优先于 Judge 覆盖率

Judge 只有在满足稳定性约束时，才能参与自动路由。

如果 Judge 输出出现以下任一情况：

- 低置信度
- 明确 abstain
- 同一证据上的重复评估不一致

则该结果不得直接触发自动 blocker 路由，必须降级为 `HUMAN_INTERVENTION_REQUIRED` 或仅作为 Human 参考信号。

### 5.11 副作用可追踪不等于副作用可回滚

系统必须显式区分以下两类能力：

- 代码与工作区层面的回滚
- 外部副作用的去重、补偿或人工接管

`SideEffectMarker` 的价值在于记录、去重、分类和辅助恢复，而不是证明任意外部副作用都可被安全自动撤销。

因此，所有外部副作用至少必须被分为：

- `reversible`：系统可验证地自动回滚
- `compensatable`：系统可执行预定义补偿动作，但补偿不等于原路撤销
- `idempotent_only`：只能保证不重复执行，不能宣称可回滚
- `irreversible_manual`：必须进入人工处理，不得宣称自动回滚成功

对于 `idempotent_only` 和 `irreversible_manual` 类型，系统不得把 `rollback-if-needed` 表述为安全自动回滚。

### 5.12 Human-in-the-Loop Gate 优先于末端救火

人类的主体性必须体现在“前置把关”而不是“末端兜底”。

因此系统在以下两个阶段必须显式进入 `WAITING_FOR_HUMAN_APPROVAL`：

- `Architect` 输出 `ContractPack` 之后
- `Tester` 输出 `TestPack` 之后

在这两个 Gate 中，Human 必须拥有：

- 审查中间核心产物
- 直接修订后放行
- 驳回并要求重新生成

未经 `Architect Gate` 与 `Tester Gate` 放行的 `ContractPack` / `TestPack`，不得进入后续实现与执行闭环。

### 5.13 MVP 默认断网，外部交互一律预声明

在 MVP 阶段，`ExecutorHarness` 与验证环境默认禁止不受信任的外部出站流量。

所有外部 API、云配置、消息队列或数据库写入，必须满足：

- 事先在 `ContractPack` 中显式声明
- 在测试/验证环境中优先通过 Mock Server、Stub 或 Fake Adapter 执行
- 未声明的真实外部调用默认阻断，而不是事后靠副作用分类补救

### 5.14 Gate 必须先简报，再进入交互循环

`WAITING_FOR_HUMAN_APPROVAL` 不能退化为“把一坨 artifact 丢给人类看”。

因此，系统在进入任一人工 Gate 前，必须先由 `Steward` 生成标准化 `Gatekeeper Briefing`，用于降低认知负担并防止盲目放行。

每份 `Gatekeeper Briefing` 至少必须覆盖四个象限：

- 当前坐标（Where are we）
- 工件定义（What is this）
- 核对清单（What to check）
- 下游影响（What happens next）

此外，Gate 不能只有“看完就批”的单次交互，而必须包含：

- 主动推荐追问：对应 Agent 必须先给出 3-5 个高风险问题、架构权衡或你应该追问的点
- REPL 交互循环：Human 可以继续自然语言追问、要求原地修改、查看 diff，直到显式输入系统指令结束 Gate

没有 `Gatekeeper Briefing`、没有推荐追问、或没有交互循环能力的 Gate，不得进入 `WAITING_FOR_HUMAN_APPROVAL`。

---

## 6. 产品架构

### 6.1 角色与职责

#### Human

负责：

- 输入目标
- 确认原始意图
- 审查 `ContractPack` 并决定 `approve_as_is / edit_and_approve / reject_for_regen`
- 审查 `TestPack` 并决定 `approve_as_is / edit_and_approve / reject_for_regen`
- 在 Gate 期间对 Agent 发起自然语言追问
- 在 Gate 期间通过 `/approve`、`/reject`、`/edit`、`/diff` 等命令驱动状态流转
- 在异常、改向或停止任务时接管流程

#### Steward

负责：

- 接收需求
- 识别缺失变量并发起澄清
- 产出或确认当前生效的 `IntentVersion`
- 判断任务复杂度
- 选择 Skill
- 驱动阶段流转
- 在进入人工 Gate 前生成 `Gatekeeper Briefing`
- 托管 Gate 的 REPL 会话、命令解析和会话状态
- 触发高风险动作协议
- 收敛结果与状态
- 维护重试预算、循环轨迹和死信状态

约束：

- 不直接编码
- 不直接替代 Architect / Tester / Executor

#### Architect

负责把当前生效的 `IntentVersion` 转为 `ContractPack`，内容包括：

- API 契约
- 数据模型
- 模块边界
- 目录/分层要求
- 非功能约束
- 依赖声明
- `testing_strategy`
- 已声明的外部交互边界
- 启动与交付说明

约束：

- 不直接实现代码
- 输出必须可被静态预检
- 在 `Architect Gate` 期间必须解释关键设计取舍、风险和下游影响

#### ContractPreflight

负责在 `Architect -> Tester` 之间做“契约级预检”，阻断结构上不可用的契约：

- 契约 schema 完整性检查
- 接口、数据模型、模块边界的一致性检查
- 依赖名合法性预检
- Python 版本与运行时约束基础预检
- 启动命令和交付说明的格式检查

约束：

- 只做静态分析
- 不检查尚未生成的实现代码
- 不替代后续实现级预检

#### Architect Gate

负责：

- 让系统进入 `WAITING_FOR_HUMAN_APPROVAL`
- 向 Human 展示 `Gatekeeper Briefing`
- 向 Human 展示 `ContractPack` draft 与预检结果
- 支持 Human 对 `Architect` 发起自然语言追问
- 支持 `Architect` 在 Gate 内原地修改 draft 并刷新 briefing
- 记录 `approve_as_is / edit_and_approve / reject_for_regen` 决策

约束：

- 未通过 `Architect Gate` 的契约不得流入 `Tester`
- Human 的修改必须保留原始 draft，不得原地覆盖生成态工件

#### Tester

负责输出 `TestPack`，包含两部分：

- `Contract Test Pack`
- `Intent Judge Pack`

其中：

- 契约校验链使用传统可执行测试
- 意图验收链使用证据驱动的 LLM-as-a-Judge 机制
- Judge 必须依据逐项 checklist 式 Rubric，而不是笼统打分
- 契约测试框架、测试命令、依赖和 Mock 方式必须遵循 `ContractPack.testing_strategy`
- 在 `Tester Gate` 期间必须解释测试覆盖边界、遗漏风险和取舍

#### Tester Gate

负责：

- 让系统进入 `WAITING_FOR_HUMAN_APPROVAL`
- 向 Human 展示 `Gatekeeper Briefing`
- 向 Human 展示 `TestPack` draft
- 支持 Human 对 `Tester` 发起自然语言追问
- 支持 `Tester` 在 Gate 内原地修改 draft 并刷新 briefing
- 记录 `approve_as_is / edit_and_approve / reject_for_regen` 决策

约束：

- 未通过 `Tester Gate` 的测试包不得流入 `Executor`
- Human 的修改必须保留原始 draft，不得原地覆盖生成态工件

#### Executor

负责基于 `IntentVersion + ContractPack + TestPack` 产出可执行实现，输出 `ChangeSet` 或 `MergeCandidate`：

- 生成或修订源代码
- 根据失败反馈迭代实现
- 维持与契约、测试和目录结构的一致性
- 输出供后续静态预检和沙箱执行使用的变更集

约束：

- 不直接写入 canonical workspace
- 不直接裁决测试结果

#### ImplementationPreflight

负责在 `Executor -> ExecutorHarness` 之间对实现产物做“代码级预检”：

- AST / 语法预检
- import / 入口存在性预检
- 目录结构和关键文件存在性检查
- 实现产物与 `ContractPack` 的基础映射检查

约束：

- 只做静态检查
- 不替代沙箱运行和真实测试

#### ExecutorHarness

负责：

- 在隔离沙箱中落地 `ChangeSet` 或 `MergeCandidate`
- 启动服务或执行程序
- 采集 stdout / stderr
- 运行探针与基础测试
- 抽取 API 响应样本
- 输出 `ExecutionReport`

约束：

- 必须具备超时控制
- 必须具备进程组管理
- 必须具备证据浓缩能力
- 必须具备环境复用与缓存策略
- 必须记录冷启动与热启动耗时

#### Validator

负责：

- 执行契约校验链
- 调用意图验收链
- 汇总机器裁决结果
- 输出结构化结论与返工建议

#### Promotion / Canonical Apply

负责将验证通过的 `MergeCandidate` 安全收敛到 canonical workspace：

- 由 `Steward` 统一发起和控制
- 执行 dry-run apply 和冲突检查
- 应用变更到主工作区
- 运行应用后最小验证
- 失败时执行代码回滚或允许的补偿流程，并生成 `PromotionReport`

约束：

- 未经验证通过的变更不得进入 canonical workspace
- apply 属于高风险动作，必须走强制协议

#### Run Workspace / Artifact Bus

负责：

- 为每次任务分配唯一 `run_id`
- 创建持久化工作目录
- 将各阶段工件序列化为文件
- 作为阶段间数据传递的物理载体
- 为 `ContextPack` 提供可追溯的物理载体
- 为失败复盘、断点续跑、证据追溯提供基础

约束：

- 不能只依赖内存变量传递关键工件
- 阶段切换必须以落盘工件为准，而不是以内存态为准

#### ContextPack Builder

负责在各阶段为不同 Agent 生成带 token 预算约束的输入上下文。

至少需要支持：

- 基于角色的字段选择
- 结构化摘要与片段摘录
- 引用完整 artifact 的索引
- token 预算控制
- 多阶段摘要压缩

约束：

- 不得默认透传全量 artifact
- 必须保留从摘要回溯到原始证据的引用链

### 6.2 核心对象

#### Intent.md / IntentVersion

用于固化人类原始目标。

- `intent.md` 作为当前生效意图的便捷入口
- 每次人类确认或修订意图时，系统必须生成新的不可变 `IntentVersion`
- 每个 attempt 必须显式引用其使用的 `intent_version_id`

单个 `IntentVersion` 至少包含：

- `intent_version_id`
- 任务目标
- 成功标准
- 关键约束
- 明确不做什么
- 版本生成时间
- 版本来源说明

#### ContractPack

用于定义：

- `intent_version_id`
- 接口约束
- 数据约束
- 结构边界
- 依赖要求
- `testing_strategy`：测试框架、执行命令、测试依赖、Mock / Stub 策略
- `declared_external_interactions`
- `review_metadata`：关键设计说明、主要权衡、建议审查焦点
- 启动方式

#### TestPack

用于定义：

- `intent_version_id`
- 可执行契约测试
- 健康检查规则
- Judge Rubric Checklist
- 证据采集要求
- `review_metadata`：覆盖边界、已知妥协、建议审查焦点

#### GateDecision

用于记录一次人工 Gate 的处理结果，至少包含：

- `gate_name`
- `attempt_no`
- `decision`：`approve_as_is / edit_and_approve / reject_for_regen`
- `route_target`
- `input_artifact_ref`
- `approved_artifact_ref`
- `review_notes`
- `reviewed_by`
- 时间戳

#### GatekeeperBriefing

用于在 Gate 等待人工审批前，生成标准化的前置简报，至少包含：

- `gate_name`
- `attempt_no`
- `artifact_ref`
- `where_are_we`
- `what_is_this`
- `what_to_check`
- `what_happens_next`
- `recommended_inquiries`
- `tradeoff_notes`
- `risk_flags`
- `evidence_refs`
- `generated_by`
- 时间戳

#### GateSession

用于承载一次人工 Gate 期间的 REPL 交互状态，至少包含：

- `gate_name`
- `attempt_no`
- `status`：`open / pending_edit / approved / rejected / exited`
- `briefing_ref`
- `question_answer_log`
- `pending_diff_ref`
- `supported_commands`
- `last_agent_response_ref`
- `resolved_by`
- 时间戳

#### ContextPack

用于向具体 Agent 传递预算受控的输入上下文，至少包含：

- `target_agent_role`
- `token_budget`
- `artifact_refs`
- `selected_fields`
- `summary_blocks`
- `excerpt_blocks`
- `omitted_sections`
- `traceback_refs`

#### ChangeSet / MergeCandidate

用于承载 `Executor` 生成的实现结果，至少包含：

- `intent_version_id`
- 基线仓库状态：`base_revision`
- 基线工作树指纹：`base_tree_fingerprint`
- 修改文件集合或补丁
- 关键变更说明
- 目标入口文件与运行方式
- 适用的契约版本
- 供 `ExecutorHarness` 和 `Promotion` 使用的应用信息

#### ExecutionReport

用于记录：

- 执行是否启动成功
- 健康检查是否通过
- 标准输出与错误输出摘要
- API 探针样本
- 语法检查结果
- 基础测试结果
- 完整 artifact 索引
- 证据浓缩摘要

#### ValidatorReport

用于记录机器裁决阶段的结构化结论，至少包含：

- `machine_gate_pass`
- `failure_attribution`
- `route_target`
- `judge_confidence`
- `judge_abstained`
- `consistency_check_status`
- `checklist_results`
- `blocker_failures`
- `advisory_flags`
- `evidence_refs`
- `suggested_rework`
- `intent_version_id`

#### PromotionReport

用于记录变更从隔离环境进入 canonical workspace 的结果，至少包含：

- apply 是否成功
- 基线校验是否通过
- 是否发生冲突
- dry-run 结果
- apply 后验证结果
- 是否触发回滚
- 回滚是否成功
- 下一状态
- 相关日志与冲突摘要

#### RunManifest

用于记录单次 `run_id` 的全局信息，至少包含：

- 当前 attempt 计数
- 当前任务状态
- 当前生效的 `intent_version_id`
- canonical workspace 标识
- 最新成功阶段
- 最近一次 dead-letter 摘要

#### Run Workspace

用于作为单次任务的持久化总线，建议目录结构为：

- `.runs/run-{uuid}/intent.md`
- `.runs/run-{uuid}/intent_versions/v-{n}.md`
- `.runs/run-{uuid}/run_manifest.json`
- `.runs/run-{uuid}/attempts/{n}/contract_pack.generated.json`
- `.runs/run-{uuid}/attempts/{n}/contract_pack.json`
- `.runs/run-{uuid}/attempts/{n}/test_pack.generated.json`
- `.runs/run-{uuid}/attempts/{n}/test_pack.json`
- `.runs/run-{uuid}/attempts/{n}/merge_candidate/`
- `.runs/run-{uuid}/attempts/{n}/execution_report.json`
- `.runs/run-{uuid}/attempts/{n}/validator_report.json`
- `.runs/run-{uuid}/attempts/{n}/promotion_report.json`
- `.runs/run-{uuid}/attempts/{n}/gate_decisions/architect_gate.json`
- `.runs/run-{uuid}/attempts/{n}/gate_decisions/tester_gate.json`
- `.runs/run-{uuid}/attempts/{n}/gatekeeper_briefings/architect_gate.md`
- `.runs/run-{uuid}/attempts/{n}/gatekeeper_briefings/tester_gate.md`
- `.runs/run-{uuid}/attempts/{n}/gate_sessions/architect_gate.jsonl`
- `.runs/run-{uuid}/attempts/{n}/gate_sessions/tester_gate.jsonl`
- `.runs/run-{uuid}/attempts/{n}/context_packs/`
- `.runs/run-{uuid}/attempts/{n}/artifacts/`
- `.runs/run-{uuid}/dead_letter_snapshot.json`
- `.runs/run-{uuid}/phase_journal.jsonl`
- `.runs/run-{uuid}/side_effect_markers.json`

MVP 默认采用 `attempt-numbered` 编址；每次重试必须写入新的 attempt 目录，不得覆盖前一次失败工件。阶段间默认传递 `run_dir` 和 `attempt_no`，而不是传递未持久化的内存对象。

#### PhaseJournal

用于以追加写方式记录阶段状态变迁，至少包含：

- `phase_name`
- `attempt`
- `status`：`queued / in_progress / waiting_for_human_approval / approved_by_human / rejected_by_human / succeeded / failed / skipped / dead_lettered / stopped_by_human`
- `attempt_no`
- `input_artifact_refs`
- `output_artifact_refs`
- `intent_version_id`
- `idempotency_key`
- `failure_attribution`
- 时间戳

#### SideEffectMarker

用于标记不可逆或需去重的外部副作用，至少包含：

- 副作用类型
- 目标对象
- `side_effect_class`：`reversible / compensatable / idempotent_only / irreversible_manual`
- `idempotency_key`
- 是否已提交
- 提交时间
- `compensation_plan_ref`
- 回滚状态
- `manual_intervention_required`

#### DeadLetterSnapshot

用于记录任务进入 `HUMAN_INTERVENTION_REQUIRED` 时的错误快照，至少包含：

- 当前阶段
- 已重试次数
- 循环轨迹
- 最近失败原因
- 关键日志摘要
- 推荐的人类介入点

---

## 7. MVP 范围

### 7.1 MVP 主链路

MVP 的最小可运行闭环定义为：

1. 用户输入任务
2. `Steward` 判断是否缺失必要变量
3. 若缺失必要变量，则进入澄清环节
4. `Steward` 生成或确认当前 `IntentVersion`，并更新 `intent.md` 便捷入口
5. `Architect` 生成 `ContractPack`
6. `ContractPreflight` 做静态阻断
7. `Architect Gate` 进入 `WAITING_FOR_HUMAN_APPROVAL`
8. `Tester` 生成 `TestPack`
9. `Tester Gate` 进入 `WAITING_FOR_HUMAN_APPROVAL`
10. `Executor` 生成 `ChangeSet` 或 `MergeCandidate`
11. `ImplementationPreflight` 做实现级静态预检
12. `ExecutorHarness` 在隔离沙箱执行实现
13. `Validator` 完成契约裁决与意图裁决
14. `Steward` 触发 `Promotion / Canonical Apply` 收敛到主工作区

### 7.2 MVP 必须包含的能力

- 任务状态机
- 缺失变量澄清机制
- `Intent.md` 生成与编辑确认
- 不可变 `IntentVersion` 管理
- `ContractPack` 生成
- `ContractPreflight` 静态预检
- `Architect Gate`
- `TestPack` 生成
- `Tester Gate`
- `Gatekeeper Briefing`
- Agent-Guided Interactive Gate REPL
- 代码生成/修订组件
- 实现级静态预检
- 隔离执行沙箱
- 沙箱复用与缓存策略
- 默认断网的验证环境
- 文件系统持久化总线
- `ContextPack` 生成与预算治理
- 日志、API 响应、测试结果采集
- 契约校验链
- LLM-as-a-Judge 意图验收链
- Judge 稳定性约束
- 结构化 `ValidatorReport`
- 变更安全收敛到 canonical workspace
- `testing_strategy` 与 Mock / Stub 约束
- Human reject 的确定性状态转移
- 有限重试、循环中断器、死信状态

### 7.3 MVP 明确不做的能力

- 大规模多 Executor 并行编排
- 持久化事件总线
- 分布式队列
- 完整 Skill 商店
- 完整记忆治理平台
- 跨语言多运行时支持
- 未声明外部系统的真实写入与自动副作用补偿

---

## 8. 关键流程

### 8.1 需求进入流程

1. 用户输入自然语言任务
2. `Steward` 判断输入是否缺失系统运行所需的必要变量
3. 若缺失必要变量，系统必须先发起澄清问题，而不是直接生成 `Intent.md`
4. 用户回答澄清问题后，`Steward` 生成当前意图草案
5. 人类确认或修订后，系统必须生成新的不可变 `IntentVersion`
6. `intent.md` 只作为当前生效版本的便捷入口，真实版本必须落盘到 `intent_versions/`
7. `RunManifest` 必须更新当前 `intent_version_id`
8. 用户后续如修订意图，系统不得原地覆盖旧版本，而必须创建新的 `IntentVersion`

### 8.2 架构与测试准备流程

1. `Steward / ContextPack Builder` 先为 `Architect` 生成预算受控的 `ContextPack`
2. `Architect` 基于当前生效的 `IntentVersion` 输出 `ContractPack` draft，并落盘为 `contract_pack.generated.json`
3. `ContractPreflight` 对 `ContractPack` draft 做契约级静态扫描
4. 若预检失败且未超过最大重试次数，则将失败快照回传给 `Architect`
5. 若预检失败达到最大重试次数，则触发循环中断器，任务进入 `HUMAN_INTERVENTION_REQUIRED`
6. 若预检通过，`Steward` 必须先生成 `Architect Gate` 的 `Gatekeeper Briefing`
7. `Architect` 必须基于当前 draft 主动提供 3-5 个推荐追问，指出高风险问题、架构权衡或你应该揪着它问的点
8. 只有在 `Gatekeeper Briefing` 和推荐追问都生成后，系统状态才可切换为 `WAITING_FOR_HUMAN_APPROVAL`
9. `Architect Gate` 必须进入 REPL 交互循环：Human 可自然语言追问，或输入 `/approve`、`/reject`、`/edit`、`/diff`
10. 若 Human 发起追问，`Architect` 必须在当前 GateSession 中响应，并保留问答记录
11. 若 Human 输入 `/edit` 或提出明确修改要求，`Architect` 必须在当前 attempt 内原地修订 draft、保留 diff，并刷新 `Gatekeeper Briefing`
12. 若 Human 最终执行 `/approve`，系统必须将放行版本落盘为 `contract_pack.json`，并记录 `GateDecision`
13. 若 Human 最终执行 `/reject`，系统必须创建新的 `attempt_no` 并回传 `Architect`
14. 只有通过 `Architect Gate` 的 `ContractPack` 才允许流入 `Tester`
15. `Steward / ContextPack Builder` 为 `Tester` 生成预算受控的 `ContextPack`
16. `Tester` 必须基于 `IntentVersion + ContractPack + testing_strategy` 生成 `TestPack` draft，并落盘为 `test_pack.generated.json`
17. `Steward` 必须先生成 `Tester Gate` 的 `Gatekeeper Briefing`
18. `Tester` 必须基于当前 draft 主动提供 3-5 个推荐追问，指出覆盖边界、妥协和潜在遗漏
19. 只有在 `Gatekeeper Briefing` 和推荐追问都生成后，系统状态才可再次切换为 `WAITING_FOR_HUMAN_APPROVAL`
20. `Tester Gate` 必须进入 REPL 交互循环：Human 可自然语言追问，或输入 `/approve`、`/reject`、`/edit`、`/diff`
21. 若 Human 发起追问，`Tester` 必须在当前 GateSession 中响应，并保留问答记录
22. 若 Human 输入 `/edit` 或提出明确修改要求，`Tester` 必须在当前 attempt 内原地修订 draft、保留 diff，并刷新 `Gatekeeper Briefing`
23. 若 Human 最终执行 `/approve`，系统必须将放行版本落盘为 `test_pack.json`，并记录 `GateDecision`
24. 若 Human 最终执行 `/reject` 且根因属于测试设计问题，则系统必须创建新的 `attempt_no` 并回传 `Tester`
25. 若 Human 最终执行 `/reject` 且根因属于契约设计问题，则系统必须创建新的 `attempt_no` 并回传 `Architect`
26. `ContractPack`、`TestPack`、`Gatekeeper Briefing`、GateSession、Gate 决策和相关 `ContextPack` 必须落盘到当前 `attempt_no` 目录，并记录 `intent_version_id`

### 8.3 实现生成与预检流程

1. `Steward / ContextPack Builder` 为 `Executor` 生成预算受控的 `ContextPack`
2. `Executor` 从 `Run Workspace` 读取经人工放行的 `IntentVersion`、`ContractPack`、`TestPack`
3. `Executor` 生成或修订 `ChangeSet / MergeCandidate`
4. `ImplementationPreflight` 对实现产物做 AST、import、入口和目录级静态检查
5. 若预检失败且未超过最大重试次数，则将失败快照回传给 `Executor`
6. 若预检失败达到最大重试次数，则触发循环中断器，任务进入 `HUMAN_INTERVENTION_REQUIRED`
7. `MergeCandidate` 和相关 `ContextPack` 必须写入当前 `attempt_no` 目录，并记录 `base_revision`、`base_tree_fingerprint` 与 `intent_version_id`

### 8.4 执行与取证流程

1. `ExecutorHarness` 从 `Run Workspace` 读取 `MergeCandidate`、契约、测试要求和执行配置
2. `ExecutorHarness` 必须在默认断网且禁止未声明外部出站流量的隔离环境中落地并执行实现
3. 服务启动后自动执行探针与基础校验
4. 自动采集 stdout / stderr / API 响应样本 / 测试结果
5. 生成 `ExecutionReport`
6. 对超大日志执行特征提取、异常栈聚合、退出码提取和关键上下文保留，生成 `evidence_summary`
7. `ExecutorHarness` 必须记录本次执行的冷启动或热启动耗时，以及命中的缓存策略
8. 将 `ExecutionReport` 和 artifacts 落盘到当前 `attempt_no` 目录

### 8.5 机器裁决流程

1. `Validator` 先执行契约校验链
2. `Validator` 必须先做失败归因：`implementation_defect / test_defect / contract_defect / ambiguous_or_environmental`
3. 若契约事实不成立且归因为 `implementation_defect`，且未超过最大重试次数，则输出结构化失败原因并回传 `Executor`
4. 若契约事实不成立且归因为 `test_defect`，且未超过最大重试次数，则回传 `Tester`，并重新进入 `Tester Gate`
5. 若契约事实不成立且归因为 `contract_defect`，且未超过最大重试次数，则回传 `Architect`，并重新进入 `Architect Gate`
6. 若契约事实不成立且归因为 `ambiguous_or_environmental`，则直接进入 `HUMAN_INTERVENTION_REQUIRED`
7. 任一路由达到最大重试次数，则触发循环中断器，任务进入 `HUMAN_INTERVENTION_REQUIRED`
8. 若契约成立，则由 `Steward / ContextPack Builder` 为 Judge 生成预算受控的 `ContextPack`
9. 执行基于 Judge Rubric Checklist 的意图验收链
10. Judge 必须区分 `BLOCKER` 项与 `ADVISORY` 项
11. 若 Judge 低置信度、明确 abstain 或重复评估不一致，则不得触发自动 blocker 路由，必须进入 `HUMAN_INTERVENTION_REQUIRED`
12. 若意图验收链出现 `BLOCKER` 失败，且 Judge 稳定性约束成立，`Validator` 必须执行与契约失败同等的 failure attribution 四分流
13. 若 `BLOCKER` 失败归因为 `implementation_defect`，且未超过最大重试次数，则创建新的 `attempt_no` 并回传 `Executor`
14. 若 `BLOCKER` 失败归因为 `test_defect`，且未超过最大重试次数，则创建新的 `attempt_no` 并回传 `Tester`，重新进入 `Tester Gate`
15. 若 `BLOCKER` 失败归因为 `contract_defect`，且未超过最大重试次数，则创建新的 `attempt_no` 并回传 `Architect`，重新进入 `Architect Gate`
16. 若 `BLOCKER` 失败归因为 `ambiguous_or_environmental` 或无法确定，则直接进入 `HUMAN_INTERVENTION_REQUIRED`
17. `ADVISORY` 项只能作为 Human 的复盘或改向信号，不得单独导致自动驳回
18. `Validator` 汇总结论，生成 `ValidatorReport`，输出通过/失败/返工建议和 failure attribution
19. `ValidatorReport` 至少必须包含 `machine_gate_pass`、`failure_attribution`、`route_target`、`judge_confidence`、`judge_abstained`、`consistency_check_status`、`checklist_results`、`evidence_refs`、`suggested_rework` 和 `intent_version_id`
20. `ValidatorReport` 和相关 Judge `ContextPack` 必须落盘到当前 `attempt_no` 目录

### 8.6 人类裁决流程

1. 若任务进入 `HUMAN_INTERVENTION_REQUIRED`，用户先接管异常任务
2. Human 的常规介入点应以前置 `Architect Gate` 和 `Tester Gate` 为主，而不是在每一轮实现后做末端验收
3. 若机器确认事实成立，但用户决定改向，用户基于 `ValidatorReport` 做价值判断：
   - 是否符合真实目标
   - 是否值得继续演进
   - 是否接受当前结果
4. 对 Judge 的 `ADVISORY` 项，最终解释权归 Human
5. 若 Human 拒绝当前结果，必须选择拒绝分类：`implementation_change / spec_change / strategy_change / stop`
6. 若为 `implementation_change`，则保持当前 `intent_version_id` 不变，创建新的 `attempt_no`，并回传 `Executor`
7. 若为 `spec_change`，则必须先生成新的 `IntentVersion`，更新 `RunManifest`，再创建新的 `attempt_no` 并回传 `Architect`
8. 若为 `strategy_change`，则任务进入 `HUMAN_INTERVENTION_REQUIRED`，等待人类重构目标或策略
9. 若为 `stop`，则任务进入 `STOPPED_BY_HUMAN` 终态，不再自动流转

### 8.7 交付收敛与推广流程

1. 只有在机器阻断项通过，且当前 `ContractPack` / `TestPack` 已通过人工 Gate 放行后，`Steward` 才可发起 `Promotion / Canonical Apply`
2. `Steward` 从 `Run Workspace` 读取 `MergeCandidate`
3. `Promotion` 必须先校验 `base_revision` 与 `base_tree_fingerprint` 是否仍匹配 canonical workspace
4. 若基线不匹配且未超过最大重试次数，则将 repo drift 快照回传给 `Executor`
5. 若基线不匹配达到最大重试次数，则进入 `HUMAN_INTERVENTION_REQUIRED`
6. 基线匹配后，执行 dry-run apply、冲突检查和最小回归验证
7. 若 apply 失败且未超过最大重试次数，则将冲突快照回传给 `Executor`
8. 若 apply 失败达到最大重试次数，则进入 `HUMAN_INTERVENTION_REQUIRED`
9. 若 apply 成功，则写入 canonical workspace 并记录 `PromotionReport`
10. 若 apply 后验证失败，则必须先区分“代码/工作区回滚”与“外部副作用处理”，并更新 `SideEffectMarker`
11. 对于未发生外部副作用，或仅发生 `reversible` / `compensatable` 副作用的情况，系统才允许执行自动回滚或补偿流程
12. 若自动代码回滚与允许的补偿动作成功，且未超过 promotion 重试预算，则生成 `PromotionReport` 并回传给 `Executor`
13. 若发生 `idempotent_only` 或 `irreversible_manual` 副作用，则系统最多只能记录、去重并阻止重复执行，不得宣称安全自动回滚，任务必须进入 `HUMAN_INTERVENTION_REQUIRED`
14. 若代码回滚失败、补偿失败，或同类 promotion 失败达到阈值，则直接进入 `HUMAN_INTERVENTION_REQUIRED`

### 8.8 熔断与死信流程

1. `Steward` 必须为每个可回退阶段维护重试预算
2. 默认最大重试次数建议为 3
3. 任何会重新生成工件的自动重试，都必须先分配新的 `attempt_no` 并创建新的 attempt 目录
4. 严格禁止在当前 attempt 目录内原地覆盖 `ContractPack`、`TestPack`、`MergeCandidate`、`ValidatorReport` 或 `PromotionReport`
5. 只有纯读取、纯判定、纯回放这类不重新生成工件的操作，才允许继续使用当前 `attempt_no`
6. 当 `Architect <-> ContractPreflight`、`Architect Gate`、`Tester Gate`、`Executor <-> ImplementationPreflight`、`Executor / Tester / Architect <-> Validator` 或 `Promotion` 出现重复失败时，系统必须记录循环轨迹
7. 达到重试上限后，系统必须生成 `DeadLetterSnapshot`
8. 任务状态必须从自动流转切换为 `HUMAN_INTERVENTION_REQUIRED`
9. 在人类显式处理前，系统不得继续自动烧 token 重试

---

## 9. 功能需求

### 9.1 Steward 功能需求

- FR-001：系统必须支持输入自然语言开发任务
- FR-002：系统必须在生成 `Intent.md` 前识别必要变量是否缺失
- FR-003：当必要变量缺失时，系统必须先发起澄清问题，而不是直接生成 `Intent.md`
- FR-004：系统必须能够将任务转换为结构化 `Intent.md`
- FR-004A：每次人类确认或修订意图时，系统必须生成新的不可变 `IntentVersion`
- FR-004B：系统必须在 `RunManifest` 中维护当前生效的 `intent_version_id`
- FR-005：系统必须维护任务阶段状态
- FR-006：系统必须为每个可回退阶段维护最大重试次数
- FR-007：达到重试上限时，系统必须切换到 `HUMAN_INTERVENTION_REQUIRED`
- FR-008：系统必须生成循环轨迹和 `DeadLetterSnapshot`
- FR-009：系统必须控制高风险动作只能按协议执行
- FR-010：系统必须作为唯一 canonical workspace 收敛者
- FR-010A：系统必须在 `Architect` 与 `Tester` 产出核心工件后进入 `WAITING_FOR_HUMAN_APPROVAL`
- FR-010B：系统必须支持在 Gate 中记录 `approve_as_is / edit_and_approve / reject_for_regen`
- FR-010D：系统必须在进入任一人工 Gate 的 `WAITING_FOR_HUMAN_APPROVAL` 前生成 `Gatekeeper Briefing`
- FR-010E：每个 Gate 的发起 Agent 必须主动提供 3-5 个 `recommended_inquiries`
- FR-010F：Gate 必须支持自然语言追问与至少 `/approve`、`/reject`、`/edit`、`/diff` 四类显式命令
- FR-010G：Gate 中的 `/edit` 必须在当前 attempt 内保留 diff、刷新 briefing，并更新 GateSession
- FR-010C：当 Human 拒绝机器验证通过的结果时，系统必须要求给出拒绝分类并据此执行确定的状态转移

### 9.2 Architect 功能需求

- FR-011：系统必须能够生成结构化 `ContractPack`
- FR-012：`ContractPack` 必须覆盖 `intent_version_id`、接口、数据、边界、依赖、`testing_strategy`、已声明外部交互和启动说明
- FR-012A：`ContractPack` 必须携带 `review_metadata`
- FR-013：Architect 输出必须可被静态分析
- FR-013A：`testing_strategy` 必须至少定义测试框架、测试命令、测试依赖和 Mock / Stub 策略

### 9.3 ContractPreflight 功能需求

- FR-014：系统必须对 `ContractPack` 执行 schema 完整性检查
- FR-015：系统必须检查接口、数据模型和模块边界的一致性
- FR-016：系统必须支持依赖名合法性检查
- FR-017：对于公共依赖，系统应支持基于包索引元数据的存在性校验
- FR-018：预检失败时不得直接进入 Tester 阶段

### 9.4 Tester 功能需求

- FR-019：系统必须生成契约校验链测试
- FR-020：系统必须生成包含 `intent_version_id` 的 `TestPack`
- FR-020A：`TestPack` 必须携带 `review_metadata`
- FR-021：Judge Rubric 必须将当前 attempt 绑定的 `IntentVersion` 拆解为逐项 checklist，而不是笼统描述
- FR-022：Judge Rubric 必须支持为每个检查项标记 `BLOCKER` 或 `ADVISORY`
- FR-023：系统必须定义执行证据采集要求
- FR-023A：`Tester` 生成测试时必须遵循 `ContractPack.testing_strategy`

### 9.5 Executor 功能需求

- FR-024：系统必须基于当前 attempt 绑定的 `IntentVersion`、`ContractPack`、`TestPack` 生成或修订实现代码
- FR-025：系统必须输出 `ChangeSet` 或 `MergeCandidate`
- FR-026：`MergeCandidate` 必须携带 `base_revision` 与 `base_tree_fingerprint`
- FR-027：系统必须能够基于 `ImplementationPreflight`、`Validator` 和 `Promotion` 反馈修订实现
- FR-028：Executor 输出不得直接写入 canonical workspace

### 9.6 ImplementationPreflight 功能需求

- FR-029：系统必须对实现产物执行 AST / 语法预检
- FR-030：系统必须支持 import / 入口文件基础检查
- FR-031：系统必须检查关键目录结构和文件存在性
- FR-032：预检失败时必须回传给 `Executor`，而不是回传给 `Architect`

### 9.7 ExecutorHarness 功能需求

- FR-033：系统必须在隔离环境执行 `ChangeSet / MergeCandidate`
- FR-034：系统必须捕获 stdout / stderr
- FR-035：系统必须采集 API 响应样本
- FR-036：系统必须执行基础 syntax / smoke check
- FR-037：系统必须施加 startup timeout、probe timeout、wall-clock timeout
- FR-038：系统必须具备进程组级终止能力
- FR-039：系统必须对超大日志做特征提取式浓缩，而不是只按固定行数截断
- FR-039A：日志浓缩必须优先保留异常栈、退出码、关键报错锚点、相邻上下文和同类错误指纹
- FR-040：系统必须将执行证据和 artifacts 序列化写入当前 `attempt_no` 目录
- FR-040A：系统必须定义并记录 sandbox `cold_start_budget_ms` 与实际启动耗时
- FR-040B：系统必须支持环境复用策略、依赖缓存或镜像缓存策略
- FR-040C：系统必须明确何时允许复用 sandbox，何时必须强制全新构建
- FR-040D：MVP 阶段的 `ExecutorHarness` 与验证环境必须默认禁止未声明的外部出站流量
- FR-040E：所有外部调用必须先在 `ContractPack` 中声明，并在验证环境中优先走 Mock Server、Stub 或 Fake Adapter

### 9.8 Validator 功能需求

- FR-041：系统必须先跑契约校验链，再跑意图验收链
- FR-042：系统必须支持调用独立 LLM Judge
- FR-043：Judge 输出必须包含分数、结论、失败点、证据引用
- FR-044：Judge 必须逐项消费 Judge Rubric Checklist，并输出逐项判定结果
- FR-045：系统必须区分 `BLOCKER` 失败与 `ADVISORY` 提示
- FR-046：系统必须对失败做至少四类归因：`implementation_defect / test_defect / contract_defect / ambiguous_or_environmental`
- FR-046A：意图验收链的 `BLOCKER` 失败必须复用与契约失败相同的 failure attribution 四分流
- FR-047：系统必须输出结构化 `ValidatorReport`
- FR-047A：`ValidatorReport` 必须至少包含 `machine_gate_pass`、`failure_attribution`、`route_target`、`checklist_results`、`evidence_refs`、`suggested_rework` 和 `intent_version_id`
- FR-047B：Judge 输出必须包含 `confidence`、`abstain` 或等价稳定性信号
- FR-047C：低置信度、abstain 或重复评估不一致的 Judge 结果不得触发自动 blocker 路由

### 9.9 Promotion / Canonical Apply 功能需求

- FR-048：系统必须支持将验证通过的 `MergeCandidate` 收敛到 canonical workspace
- FR-049：apply 前必须校验 `base_revision` 与 `base_tree_fingerprint`
- FR-050：apply 前必须执行 dry-run、冲突检查和最小回归验证
- FR-051：apply 失败时必须生成冲突快照并支持回传给 `Executor`
- FR-052：apply 后验证失败时，系统必须支持代码/工作区层面的回滚
- FR-052A：系统必须在 promotion 期间对外部副作用进行分类：`reversible / compensatable / idempotent_only / irreversible_manual`
- FR-052B：只有 `reversible` 或 `compensatable` 副作用允许进入自动补偿流程
- FR-052C：对于 `idempotent_only` 或 `irreversible_manual` 副作用，系统不得宣称自动回滚成功，必须进入 `HUMAN_INTERVENTION_REQUIRED`
- FR-053：代码回滚成功、补偿失败、代码回滚失败和 promotion 超预算等情况必须有明确下一状态
- FR-054：推广结果必须产出 `PromotionReport`

### 9.10 Run Workspace / Artifact Bus 功能需求

- FR-055：系统必须为每个任务创建唯一 `run_id` 目录
- FR-056：系统必须为每次重试创建唯一 `attempt_no` 目录
- FR-056A：任何会重新生成工件的自动重试，都必须先创建新的 `attempt_no` 目录
- FR-057：`ContractPack`、`TestPack`、`MergeCandidate`、`ExecutionReport`、`ValidatorReport`、`PromotionReport` 必须按 attempt 落盘
- FR-057A：系统必须同时持久化 `contract_pack.generated.json`、`contract_pack.json`、`test_pack.generated.json`、`test_pack.json` 和对应 `GateDecision`
- FR-057B：系统必须按 attempt 持久化 `Gatekeeper Briefing`
- FR-057C：系统必须按 attempt 持久化 `GateSession` 问答记录、命令历史和 gate 内 diff
- FR-058：阶段之间必须通过 `run_dir` 和 `attempt_no` 路径传递上下文，而不是只通过内存对象
- FR-059：系统必须维护 `PhaseJournal`
- FR-060：系统必须为高风险副作用维护 `SideEffectMarker`
- FR-060A：`SideEffectMarker` 必须记录 `side_effect_class`
- FR-060B：`SideEffectMarker` 必须支持记录 `compensation_plan_ref` 与 `manual_intervention_required`
- FR-061：每个 artifact 记录应至少带 `sha256` 或等价校验元数据
- FR-062：系统必须支持基于 journal、idempotency key 和副作用标记进行断点恢复和失败复盘，但该能力不得被表述为对所有外部副作用的自动可逆性承诺
- FR-062A：系统必须维护不可变的 `intent_versions/`，且每个 attempt 必须显式记录 `intent_version_id`
- FR-062B：系统必须为 `Architect`、`Tester`、`Executor`、Judge 生成带 token 预算约束的 `ContextPack`
- FR-062C：`ContextPack` 必须支持字段选择、摘要压缩、片段摘录和原始 artifact 引用链

---

## 10. 非功能需求

### 10.1 安全与隔离

- NFR-001：执行环境必须与主工作区隔离
- NFR-002：高风险动作必须走显式协议
- NFR-003：主工作区写入必须受控且可审计
- NFR-003A：MVP 阶段验证环境默认断网，未声明外部出站流量必须被阻断

### 10.2 可靠性

- NFR-004：执行器必须防止僵尸进程残留
- NFR-005：执行器必须在超时后强制清理进程树
- NFR-006：失败场景必须返回结构化错误
- NFR-007：状态机必须具备有限重试与熔断机制
- NFR-008：达到重试上限后不得继续自动重试
- NFR-008A：Judge 低置信度或不稳定输出不得驱动自动重试

### 10.3 可观察性

- NFR-009：所有阶段必须有结构化日志
- NFR-010：执行证据必须可追溯
- NFR-011：裁决结果必须可追溯到证据来源
- NFR-012：死信状态必须保留循环轨迹与错误快照
- NFR-012A：`Gatekeeper Briefing` 必须可追溯到其引用的 artifact、预检结果和下游路由说明
- NFR-012B：Gate 终端界面必须优先呈现简报、推荐追问和命令提示，而不是默认展示全量 artifact
- NFR-012C：Gate REPL 中的自然语言问答、命令和 agent 原地修改记录必须可审计

### 10.4 可持久化与恢复

- NFR-013：关键工件必须持久化到文件系统
- NFR-014：调度进程异常退出后，应能基于 `PhaseJournal`、`idempotency_key` 和 `SideEffectMarker` 安全恢复任务上下文
- NFR-015：对于已提交的外部副作用，恢复流程不得重复执行
- NFR-015A：副作用追踪与去重不得被等同表述为外部系统状态的自动安全回滚
- NFR-016：同一 `run_id` 的不同 attempt 工件不得相互覆盖
- NFR-016A：不同 `IntentVersion` 必须保持不可变，后续修订不得覆盖旧意图版本
- NFR-016B：`ContextPack` 必须可回溯到其来源 artifact 与摘要策略

### 10.5 上下文预算治理

- NFR-017：系统必须为 `Architect`、`Tester`、`Executor`、Judge 定义独立的 prompt/token 预算
- NFR-018：默认不得向任一 Agent 透传全量 artifact，除非 artifact 体积低于预算阈值
- NFR-019：多阶段摘要压缩不得丢失回溯到原始证据的引用链

### 10.6 交付收敛

- NFR-020：验证通过的变更必须可安全推广到 canonical workspace
- NFR-021：推广失败时，代码/工作区层面的回滚必须可审计
- NFR-021A：外部副作用必须按可逆性分级处理，`idempotent_only` 与 `irreversible_manual` 类型不得宣称自动安全回滚
- NFR-022：推广前必须验证 candidate 基线与当前仓库状态的一致性

### 10.7 沙箱性能与复用

- NFR-023：系统必须定义 sandbox 冷启动预算并记录实际耗时
- NFR-024：依赖缓存、镜像缓存或等价复用机制必须可观测
- NFR-025：sandbox 复用策略必须显式声明安全边界，不得在污染环境上静默复用

### 10.8 Judge 稳定性

- NFR-026：Judge 用于自动路由的输出必须包含稳定性信号，如 `confidence`、`abstain` 或一致性校验结果
- NFR-027：低置信度、abstain 或重复评估不一致的 Judge 输出不得直接触发 blocker 自动路由

### 10.9 可扩展性

- NFR-028：后续应可扩展多 Executor
- NFR-029：后续应可扩展 Skill 插件化加载
- NFR-030：后续应可扩展记忆沉淀与检索

---

## 11. 技术实现约束

### 11.1 首期实现语言与形态

- 首期使用 Python 实现
- 首期使用本地异步调度器
- 首期以单机模式运行

### 11.2 首期状态持久化策略

MVP 阶段采用“文件系统作为数据总线”：

- 每次任务创建唯一 `run_id`
- 每次意图确认或修订创建新的 `intent_versions/v-{n}.md`
- 工作目录建议为 `.runs/run-{uuid}/`
- 每次重试创建新的 `.runs/run-{uuid}/attempts/{n}/`
- 各阶段工件强制序列化为 `.md`、`.json`、日志文件和 artifact 文件
- `Architect Gate` 与 `Tester Gate` 必须保留生成态 draft 和放行态 artifact，不得互相覆盖
- 阶段切换时默认传递 `run_dir` 与 `attempt_no`
- 关键阶段必须追加写入 `phase_journal.jsonl`
- 高风险副作用必须记录 `idempotency_key` 和 `side_effect_markers.json`
- 恢复流程必须先读取 `PhaseJournal` 和 `SideEffectMarker`，再决定重放、跳过或回滚
- 每个 artifact 应附带 `sha256` 或等价校验元数据
- 需要为 `Architect`、`Tester`、`Executor`、Judge 生成并落盘对应的 `ContextPack`

建议目录结构：

1. `.runs/run-{uuid}/intent.md`
2. `.runs/run-{uuid}/intent_versions/v-{n}.md`
3. `.runs/run-{uuid}/run_manifest.json`
4. `.runs/run-{uuid}/attempts/{n}/contract_pack.generated.json`
5. `.runs/run-{uuid}/attempts/{n}/contract_pack.json`
6. `.runs/run-{uuid}/attempts/{n}/test_pack.generated.json`
7. `.runs/run-{uuid}/attempts/{n}/test_pack.json`
8. `.runs/run-{uuid}/attempts/{n}/merge_candidate/`
9. `.runs/run-{uuid}/attempts/{n}/execution_report.json`
10. `.runs/run-{uuid}/attempts/{n}/validator_report.json`
11. `.runs/run-{uuid}/attempts/{n}/promotion_report.json`
12. `.runs/run-{uuid}/attempts/{n}/gate_decisions/architect_gate.json`
13. `.runs/run-{uuid}/attempts/{n}/gate_decisions/tester_gate.json`
14. `.runs/run-{uuid}/attempts/{n}/context_packs/`
15. `.runs/run-{uuid}/attempts/{n}/artifacts/`
16. `.runs/run-{uuid}/dead_letter_snapshot.json`
17. `.runs/run-{uuid}/phase_journal.jsonl`
18. `.runs/run-{uuid}/side_effect_markers.json`

### 11.3 首期沙箱策略

优先顺序：

1. 临时目录 + 独立虚拟环境
2. 独立 worktree
3. Docker 容器

MVP 阶段目标是先验证“执行取证闭环”和“机器裁决闭环”，不一开始上重型编排。

首期必须同时定义：

- `cold_start_budget_ms`
- `warm_reuse_policy`
- `dependency_cache_policy`
- `image_cache_policy`
- `network_egress_policy`

默认允许复用的前提至少包括：

- 依赖指纹未变化
- 基础运行时未变化
- 上一次执行未被标记为环境污染

以下情况必须强制全新构建：

- 依赖声明变化
- 基础镜像或虚拟环境模板变化
- 上一次执行中检测到环境污染、残留进程或不可信副作用

MVP 阶段默认策略：

- `ExecutorHarness` 与验证环境默认断网
- 未在 `ContractPack.declared_external_interactions` 中声明的外部访问一律阻断
- 需要外部依赖的测试必须通过 Mock Server、Stub 或 Fake Adapter 完成

### 11.4 进程管理要求

- Linux/macOS：子进程应使用 `start_new_session=True`
- Windows：应使用独立进程组创建方式
- 杀进程时必须杀整个进程树，而不是只杀父进程

### 11.5 证据浓缩要求

日志默认不直接传给 Judge 全量消费，必须先做浓缩：

- 优先提取异常类型、stack trace、exit code、probe 失败点和启动失败锚点
- 保留关键报错片段前后的相邻上下文
- 聚合同类错误指纹
- 对容器、依赖、导入和配置类问题保留专门的诊断字段
- 无法可靠浓缩时，必须升级为更高保真度的原始日志片段，而不是机械截断中间部分

完整日志保留为 artifact，按需回查。

### 11.6 上下文打包与预算策略

系统必须为 `Architect`、`Tester`、`Executor`、Judge 分别定义默认 token 预算。

`ContextPack` 的生成至少遵循以下规则：

- 默认优先传摘要、索引和必要片段
- 超出预算时优先丢弃低价值冗余日志，而不是关键失败证据
- 必须保留回溯到原始 artifact 的引用
- 不同角色必须使用不同的字段选择模板
- 对人工 Gate，必须额外生成面向 Human 的 `Gatekeeper Briefing`，而不是直接透传原始 artifact

### 11.7 Agent-Guided Interactive Gate 终端交互规范

当系统进入任一人工 Gate 时，终端界面必须优先展示以下区域：

1. 进度面包屑：显示当前位于 `Intent -> Architect -> ContractPreflight -> Architect Gate -> ...` 的哪一步
2. `Gatekeeper Briefing`：显示当前工件定义、审查重点和下游影响
3. 推荐追问：由当前 Agent 主动给出的 3-5 个高风险问题或权衡点
4. 命令提示：显示当前可用的 `/approve`、`/reject`、`/edit`、`/diff` 及自然语言追问入口

Gate 期间必须支持以下交互模式：

- Human 直接输入自然语言问题，由当前 Gate Agent 回答
- Human 输入 `/diff` 查看 gate 内修改差异
- Human 输入 `/edit` 或自然语言修改要求，触发当前 Agent 原地修订 artifact
- Human 输入 `/approve` 明确放行当前 Gate
- Human 输入 `/reject` 明确拒绝当前 Gate 并触发回流

只有收到显式终结命令 `/approve` 或 `/reject`，GateSession 才能结束；普通问答和原地修改不得隐式结束 Gate。

---

## 12. LLM-as-a-Judge 需求定义

### 12.1 使用目的

用于解决“传统测试无法直接裁决自然语言意图是否达成”的问题。

### 12.2 输入

Judge 的输入必须至少包含：

- 当前 attempt 绑定的 `IntentVersion`
- `ContractPack` 摘要
- `Judge Rubric Checklist`
- `ExecutionReport.evidence_summary`
- 契约测试结果摘要

### 12.3 输出

Judge 输出必须结构化，至少包含：

- `score`：0-100
- `machine_gate_pass`：是否通过机器阻断项
- `confidence`
- `abstain`
- `consistency_check_status`
- `reasoning_summary`
- `checklist_results`
- `blocker_failures`
- `advisory_flags`
- `failed_intent_items`
- `evidence_refs`
- `suggested_rework`

### 12.4 使用约束

- Judge 只基于证据做裁决，不直接看无限长原始日志
- Judge 结论不能替代契约校验链
- 契约校验链失败时，Judge 不得直接放行
- Judge 必须逐项消费 Rubric Checklist，而不是根据整体印象打“同情分”
- 对被标记为关键项的 checklist，Judge 不得用其他项得分进行补偿性放行
- `BLOCKER` 项可以触发自动阻断
- `ADVISORY` 项只能作为 Human 评审信号，不能单独构成机器拒绝
- 任何会驱动自动 blocker 路由的 Judge 结果，都必须满足最低稳定性门槛
- 低置信度、abstain 或一致性校验失败的 Judge 输出，必须降级为 `HUMAN_INTERVENTION_REQUIRED` 或 Human 参考信号

---

## 13. 高风险动作协议

以下动作必须进入强制流程：

- 修改配置
- 删除文件
- 安装 Skill
- 主工作区 apply / merge
- 外部写入
- 部署动作
- 修改子代理配置

统一流程：

`plan -> auth-check -> validate -> dry-run -> apply -> health-check -> rollback-if-needed`

补充约束：

- 对外部写入，`rollback-if-needed` 只能用于 `reversible` 或 `compensatable` 副作用
- 所有外部写入必须在执行前声明 `side_effect_class`
- 对 `compensatable` 副作用，必须预先声明 `compensation_plan_ref`
- 对 `idempotent_only` 或 `irreversible_manual` 副作用，不得承诺自动回滚；失败后只能去重、记录并升级为人工接管
- MVP 阶段默认不执行未声明的真实外部写入；验证环境中的外部交互应优先走 Mock / Stub

---

## 14. 验收标准

### 14.1 MVP 验收标准

若以下条件同时成立，则判定 MVP 可用：

- 对缺失关键变量的需求能够先澄清再生成 `Intent.md`
- 可从自然语言任务生成 `Intent.md` 并固化为不可变 `IntentVersion`
- 可从 `IntentVersion` 生成 `ContractPack`
- `ContractPreflight` 能阻断明显幻觉契约
- `Architect Gate` 与 `Tester Gate` 可进入 `WAITING_FOR_HUMAN_APPROVAL`
- 每个 Gate 在等待审批前都能生成带四象限说明的 `Gatekeeper Briefing`
- 每个 Gate 都能主动给出 3-5 个推荐追问，并支持 REPL 式问答与 `/approve`、`/reject`、`/edit`、`/diff`
- `Tester` 可同时生成两条验证链
- `ContractPack` 可明确给出 `testing_strategy`
- `Executor` 可基于契约和测试生成 `MergeCandidate`
- `MergeCandidate` 可携带 `base_revision` 与 repo fingerprint
- `ImplementationPreflight` 可阻断明显不可运行的实现
- Judge 具备基于 checklist 的裁决能力
- `ExecutorHarness` 能在隔离环境中执行并产出证据
- Sandbox 具备可观测的冷启动预算与复用策略
- MVP 验证环境默认断网，未声明外部出站流量会被阻断
- 所有核心工件可按 attempt 持久化到 `Run Workspace`
- 角色级 `ContextPack` 可在预算内传递必要上下文
- 证据浓缩能保留异常栈、退出码和关键调试上下文，而不是机械截断
- 人类修订意图时可生成不可变 `IntentVersion`
- 系统可基于 `PhaseJournal`、artifact 校验元数据和副作用标记安全恢复
- 系统能区分代码回滚与外部副作用处理，且不会把副作用标记误表述为自动安全回滚
- `Validator` 可输出 failure attribution 并路由到 `Executor / Tester / Architect / HUMAN_INTERVENTION_REQUIRED`
- 任务达到重试上限后可进入 `HUMAN_INTERVENTION_REQUIRED`
- `Validator` 能输出结构化机器裁决报告
- Judge 低置信度或不稳定输出不会驱动自动 blocker 路由
- 验证通过的变更可安全收敛到 canonical workspace
- promotion 回滚后的下一状态是确定的
- Human reject 后的下一状态是确定的
- 用户主要在前置 Gate 和异常改向场景介入，不需要手工验底层事实

### 14.2 失败判定

任一情况成立，MVP 即视为未达标：

- 没有 `Architect`，直接从意图跳到实现
- 没有 `Architect Gate` 或 `Tester Gate`，中间核心产物未经人工放行就流入下游
- Gate 直接暴露原始 artifact，缺少 `Gatekeeper Briefing`
- Gate 只支持二元批准，不支持推荐追问和 REPL 交互循环
- 没有双校验链，只有传统测试
- 没有澄清环节，直接把模糊需求翻译成 `Intent.md`
- 没有代码生产者，只有执行沙箱
- 在代码生成前就做 AST / import 级伪校验
- 执行器不产出结构化证据
- 日志浓缩仍靠固定行数截断，无法稳定保留 root cause
- 验证环境未默认阻断未声明的外部出站流量
- 工件只存在 singleton 路径中，无法保留失败 attempt
- `intent.md` 被原地覆盖，旧 attempt 无法还原真实意图版本
- 没有 phase journal / idempotency / side-effect marker 就宣称可恢复
- validation 失败只能回 `Executor`，不能区分 spec defect 与 implementation defect
- 状态机能无限重试而没有死信状态
- 超时或子进程残留无法被系统自动处理
- `MergeCandidate` 不携带 base repo state
- 验证通过的变更无法进入 canonical workspace
- promotion 回滚后没有确定下一状态
- Human reject 后没有确定下一状态
- `ValidatorReport` 未被建模为可恢复消费的一等 artifact
- Judge 没有证据约束，直接主观裁决
- 没有角色级上下文预算治理，导致全量 artifact 直接进入 prompt
- 沙箱没有冷启动预算、缓存或复用策略
- Judge 不输出稳定性信号，却直接驱动自动路由

---

## 15. 风险与开放问题

### 15.1 已识别风险

- 自然语言 `Intent.md` 仍可能表达不完整
- Architect 可能生成“看起来合理但不可实现”的契约
- Executor 可能在多轮修订中引入局部正确但整体不一致的变更
- Judge 可能被低质量证据误导
- 执行环境治理是最重的基础设施成本
- 澄清环节过少会导致下游跑偏，过多会损伤交互效率
- 文件系统总线在并发阶段可能暴露新的锁和一致性问题
- canonical workspace 推广阶段可能暴露冲突、回滚和副作用去重问题
- failure attribution 误判会把问题路由到错误责任方
- Human rejection 分类过粗或过细，都会影响系统回路效率
- sandbox 复用策略过宽会造成脏环境污染，过严会导致冷启动成本过高
- ContextPack 压缩策略不当会造成关键证据丢失或 token 浪费
- 多代理并发收敛在后续阶段仍是高风险问题

### 15.2 当前开放问题

- 何种规则用于判断“必要变量缺失”并触发澄清
- 最大重试次数是否应按阶段动态配置
- `ContractPack` 应采用 Markdown、JSON 还是混合格式
- `MergeCandidate` 应以补丁、完整文件覆盖还是 worktree 引用为主
- attempt-numbered 之外，何时升级为内容寻址 artifact 存储
- `Promotion` 阶段的最小回归验证应覆盖到什么程度
- Judge 使用单模型还是双模型交叉裁决
- `BLOCKER` 与 `ADVISORY` 的默认划分规则如何制定
- failure attribution 的判定器由规则驱动、LLM 驱动还是混合驱动
- Judge 的稳定性门槛如何校准
- 各角色默认 token 预算应如何设定
- Human rejection 分类是否需要进一步细化
- 首期沙箱是否直接进入 Docker
- Skill 机制在 MVP 中只保留内置模板，还是开放外部定义

---

## 16. 后续路线图建议

### Phase 1：MVP 闭环

- 单任务单执行器
- 主链路各责任层跑通
- 双校验链可用
- 沙箱可取证
- 变更可推广到 canonical workspace

### Phase 2：可治理化

- Skill 插件管理
- 基础事故记忆
- 更强的失败回退机制

### Phase 3：多执行体扩展

- 多 Executor 并行
- 独立 worktree / 容器编排
- 更严格的收敛与冲突治理

### Phase 4：系统进化

- 程序性记忆沉淀
- 用户偏好记忆
- 复杂任务方法论自动注入

---

## 17. 结论

本产品的本质不是“AI 写代码工具”，而是“AI 驱动的软件交付控制系统”。

其最小成立条件不是模型能力本身，而是六件事同时成立：

- 有 `Architect` 负责把意图转成契约
- 有 `Tester` 负责把契约和意图转成机器可裁决标准
- 有 `Executor` 负责生成和修订实现
- 有 `ImplementationPreflight` 负责对实现做静态阻断
- 有 `ExecutorHarness` 负责在隔离环境中执行并产出证据
- 有 `Validator + Promotion` 负责基于证据裁决并把结果安全收敛到 canonical workspace

只有在这六层都存在时，系统才不会退化为“单体大模型盲写代码”或“只验证不交付”的半成品系统。
