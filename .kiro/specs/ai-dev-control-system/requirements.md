# Requirements Document

## Introduction

AI 自动化开发控制系统是一个面向软件交付过程的 AI 原生开发控制系统。该系统通过单控制面统一调度、多执行体隔离执行、契约与测试先行、机器裁决事实、人类裁决价值的方式,将 AI 从"代码生成器"升级为"可治理、可验证、可扩展的软件交付系统"。

核心主链路: Steward -> Architect -> ContractPreflight -> Architect Gate -> Tester -> Tester Gate -> Executor -> ImplementationPreflight -> ExecutorHarness -> Validator -> Promotion

MVP 核心目标:
1. 构建最小可闭环的 AI 开发执行链路
2. 确保契约校验链和意图验收链同时存在
3. 确保执行发生在隔离沙箱中
4. 确保验证通过的变更可安全收敛到 canonical workspace
5. 确保高风险动作不能绕过协议

MVP 非目标 (明确不做):
1. 不做成通用 IDE 聊天产品
2. 不一开始就支持大规模多代理并发
3. 不一开始就做复杂事件总线与分布式调度
4. 不一开始就覆盖所有编程语言和运行时
5. 不让人类完全退出决策链

## Glossary

- **System**: AI 自动化开发控制系统整体
- **Steward**: 控制面组件,负责统一调度和状态管理
- **Architect**: 架构设计组件,负责将意图转换为契约
- **ContractPreflight**: 契约预检组件,负责静态验证契约完整性
- **Architect_Gate**: 架构审查门控,负责人工审批契约
- **Tester**: 测试设计组件,负责生成契约测试和意图验收测试
- **Tester_Gate**: 测试审查门控,负责人工审批测试包
- **Executor**: 执行器组件,负责生成和修订实现代码
- **ImplementationPreflight**: 实现预检组件,负责静态验证实现代码
- **ExecutorHarness**: 执行沙箱组件,负责隔离执行和证据采集
- **Validator**: 验证器组件,负责机器裁决
- **Promotion**: 推广组件,负责将变更收敛到主工作区
- **IntentVersion**: 不可变的意图版本记录
- **ContractPack**: 契约包,包含接口、数据模型、边界等设计约束
- **TestPack**: 测试包,包含契约测试和意图验收测试
- **MergeCandidate**: 合并候选,包含待验证的代码变更
- **ExecutionReport**: 执行报告,包含沙箱执行的结构化证据
- **ValidatorReport**: 验证报告,包含机器裁决结果
- **PromotionReport**: 推广报告,包含变更收敛结果
- **GatekeeperBriefing**: 门控简报,用于人工审批前的标准化说明
- **GateSession**: 门控会话,承载人工审批期间的交互状态
- **ContextPack**: 上下文包,用于向 Agent 传递预算受控的输入
- **RunWorkspace**: 运行工作区,用于持久化任务工件
- **PhaseJournal**: 阶段日志,记录状态变迁
- **SideEffectMarker**: 副作用标记,记录外部副作用
- **Judge**: LLM 裁决器,用于意图验收
- **CanonicalWorkspace**: 主工作区,最终代码收敛目标


## Requirements

### Requirement 1: 任务接收与意图澄清

**User Story:** 作为开发者,我希望系统能够识别缺失的关键变量并澄清后再生成意图文档,以便避免歧义推迟到下游阶段

#### Acceptance Criteria

1. THE System SHALL 支持接收自然语言开发任务输入
2. WHEN 接收到任务输入时, THE Steward SHALL 识别系统运行所需的必要变量是否缺失
3. THE Steward MAY 先生成带显式默认假设的 intent.md draft 用于辅助澄清
4. IF 关键变量缺失, THEN THE Steward SHALL 发起澄清问题,IntentVersion 不得定稿,不得进入下游
5. THE Steward SHALL 在澄清时提供推荐选项和默认值,而不是开放式提问
6. THE Steward SHALL NOT 直接把模糊需求翻译成 IntentVersion 并放行到 Architect
7. WHEN 用户回答澄清问题后, THE Steward SHALL 生成或更新 intent.md draft
8. WHEN 人类明确确认 intent.md draft 后, THE System SHALL 冻结为新的不可变 IntentVersion
9. THE System SHALL 在 RunManifest 中维护当前生效的 intent_version_id
10. WHEN 用户后续修订意图时, THE System SHALL 创建新的 IntentVersion 而不是覆盖旧版本
11. THE Steward SHALL NOT 直接编码或替代 Architect、Tester、Executor

### Requirement 2: 架构设计与契约生成

**User Story:** 作为系统,我需要将意图转换为结构化契约,以便为后续实现提供明确边界

#### Acceptance Criteria

1. THE Architect SHALL 基于当前生效的 IntentVersion 生成 ContractPack
2. WHERE 存在 Current_Architecture_Snapshot, THE Architect MAY 将其作为参考输入用于增量设计启发
3. THE Architect SHALL 采用 minimal_change 作为默认启发式策略,但不得高于 IntentVersion 的约束
4. WHEN IntentVersion 与现有架构冲突时, THE Architect SHALL 优先满足 IntentVersion,并在 review_metadata 中说明冲突和变更必要性
5. THE Architect MAY 在 ContractPack 中标注新增/修改/保持不变的部分用于人工审查
6. THE ContractPack SHALL 包含 intent_version_id、接口约束、数据约束、结构边界、依赖要求、testing_strategy、declared_external_interactions 和启动说明
7. THE ContractPack SHALL 携带 review_metadata 用于人工审查
8. THE testing_strategy SHALL 定义测试框架、测试命令、测试依赖和 Mock/Stub 策略
9. THE Architect SHALL 输出可被静态分析的契约
10. THE Architect SHALL NOT 直接实现代码

### Requirement 3: 契约静态预检

**User Story:** 作为系统,我需要在契约流入下游前进行静态验证,以便及早发现结构性问题

#### Acceptance Criteria

1. THE ContractPreflight SHALL 对 ContractPack 执行 schema 完整性检查
2. THE ContractPreflight SHALL 检查接口、数据模型和模块边界的一致性
3. THE ContractPreflight SHALL 支持依赖名合法性检查
4. WHERE 依赖为公共包且存在本地镜像或缓存元数据, THE ContractPreflight MAY 使用本地索引做存在性校验
5. THE ContractPreflight SHALL NOT 依赖公网查询作为契约有效性的前置条件
6. THE ContractPreflight SHALL 只做静态分析,不得检查尚未生成的实现代码
7. THE ContractPreflight SHALL NOT 替代后续实现级预检
8. IF 预检失败且未超过最大重试次数, THEN THE System SHALL 将失败快照回传给 Architect
9. IF 预检失败达到最大重试次数, THEN THE System SHALL 触发循环中断器并进入 HUMAN_INTERVENTION_REQUIRED 状态
10. IF 预检通过, THEN THE System SHALL 允许进入 Architect_Gate

### Requirement 4: 架构审查门控

**User Story:** 作为开发者,我需要在契约流入下游前进行审查和确认,以便确保设计符合预期

#### Acceptance Criteria

1. WHEN ContractPreflight 通过后, THE Steward SHALL 生成 Architect_Gate 的 GatekeeperBriefing
2. THE GatekeeperBriefing SHALL 包含当前坐标、工件定义、核对清单和下游影响四个象限
3. THE Architect SHALL 基于当前 draft 提供 3-5 个推荐追问,指出高风险问题、架构权衡或应该追问的点
4. WHEN GatekeeperBriefing 和推荐追问生成后, THE System SHALL 切换为 WAITING_FOR_HUMAN_APPROVAL 状态
5. THE Architect_Gate SHALL 支持 REPL 交互循环
6. WHEN Human 发起追问时, THE Architect SHALL 在当前 GateSession 中响应并保留问答记录
7. WHEN Human 输入 /edit 或提出修改要求时, THE Architect SHALL 在当前 attempt 内原地修订 draft、保留 diff 并刷新 GatekeeperBriefing
8. WHEN Human 执行 /approve 时, THE System SHALL 将放行版本落盘为 contract_pack.json 并记录 GateDecision
9. WHEN Human 执行 /reject 时, THE System SHALL 创建新的 attempt_no 并回传 Architect
10. THE System SHALL 仅允许通过 Architect_Gate 的 ContractPack 流入 Tester

### Requirement 5: 测试设计与生成

**User Story:** 作为系统,我需要生成契约测试和意图验收测试,以便建立机器裁决标准

#### Acceptance Criteria

1. THE Tester SHALL 基于 IntentVersion、ContractPack 和 testing_strategy 生成 TestPack
2. THE TestPack SHALL 包含 Contract_Test_Pack 和 Intent_Judge_Pack 两部分
3. THE TestPack SHALL 包含 intent_version_id
4. THE TestPack SHALL 携带 review_metadata 用于人工审查
5. THE Contract_Test_Pack SHALL 使用传统可执行测试
6. THE Intent_Judge_Pack SHALL 使用证据驱动的 LLM-as-a-Judge 机制
7. THE Judge_Rubric SHALL 将 IntentVersion 拆解为逐项 checklist
8. THE Judge_Rubric SHALL 支持为每个检查项标记 BLOCKER 或 ADVISORY
9. THE Tester SHALL 遵循 ContractPack.testing_strategy 生成测试
10. THE Tester SHALL 定义执行证据采集要求

### Requirement 6: 测试审查门控

**User Story:** 作为开发者,我需要在测试包流入下游前进行审查和确认,以便确保测试覆盖符合预期

#### Acceptance Criteria

1. WHEN Tester 生成 TestPack 后, THE Steward SHALL 生成 Tester_Gate 的 GatekeeperBriefing
2. THE GatekeeperBriefing SHALL 包含当前坐标、工件定义、核对清单和下游影响四个象限
3. THE Tester SHALL 基于当前 draft 提供 3-5 个推荐追问
4. WHEN GatekeeperBriefing 和推荐追问生成后, THE System SHALL 切换为 WAITING_FOR_HUMAN_APPROVAL 状态
5. THE Tester_Gate SHALL 支持 REPL 交互循环
6. WHEN Human 发起追问时, THE Tester SHALL 在当前 GateSession 中响应并保留问答记录
7. WHEN Human 输入 /edit 或提出修改要求时, THE Tester SHALL 在当前 attempt 内原地修订 draft、保留 diff 并刷新 GatekeeperBriefing
8. WHEN Human 执行 /approve 时, THE System SHALL 将放行版本落盘为 test_pack.json 并记录 GateDecision
9. WHEN Human 执行 /reject 且根因属于测试设计问题时, THE System SHALL 创建新的 attempt_no 并回传 Tester
10. WHEN Human 执行 /reject 且根因属于契约设计问题时, THE System SHALL 创建新的 attempt_no 并回传 Architect
11. THE System SHALL 仅允许通过 Tester_Gate 的 TestPack 流入 Executor

### Requirement 7: 实现生成与修订

**User Story:** 作为系统,我需要基于契约和测试生成可执行实现,以便完成开发任务

#### Acceptance Criteria

1. THE Executor SHALL 基于 IntentVersion、ContractPack 和 TestPack 生成或修订实现代码
2. THE Executor SHALL 输出 ChangeSet 或 MergeCandidate
3. THE MergeCandidate SHALL 携带 base_revision 和 base_tree_fingerprint
4. THE Executor SHALL 能够基于 ImplementationPreflight、Validator 和 Promotion 反馈修订实现
5. THE Executor SHALL NOT 直接写入 CanonicalWorkspace
6. THE Executor SHALL NOT 裁决测试结果

### Requirement 8: 实现静态预检

**User Story:** 作为系统,我需要在实现进入沙箱前进行静态验证,以便及早发现代码级问题

#### Acceptance Criteria

1. THE ImplementationPreflight SHALL 对实现产物执行 AST/语法预检
2. THE ImplementationPreflight SHALL 支持 import/入口文件基础检查
3. THE ImplementationPreflight SHALL 检查关键目录结构和文件存在性
4. THE ImplementationPreflight SHALL 检查实现产物与 ContractPack 的基础映射
5. THE ImplementationPreflight SHALL 只做静态检查,不得替代沙箱运行和真实测试
6. IF 预检失败且未超过最大重试次数, THEN THE System SHALL 将失败快照回传给 Executor
7. IF 预检失败达到最大重试次数, THEN THE System SHALL 触发循环中断器并进入 HUMAN_INTERVENTION_REQUIRED 状态

### Requirement 9: 隔离执行与证据采集

**User Story:** 作为系统,我需要在隔离环境中执行实现并采集结构化证据,以便进行机器裁决

#### Acceptance Criteria

1. THE ExecutorHarness SHALL 在隔离环境中落地并执行 ChangeSet 或 MergeCandidate
2. THE ExecutorHarness SHALL 在默认断网且禁止未声明外部出站流量的环境中执行
3. WHEN 外部调用未在 ContractPack.declared_external_interactions 中声明时, THE ExecutorHarness SHALL 阻断该调用
4. WHERE 需要外部依赖, THE ExecutorHarness SHALL 优先通过 Mock_Server、Stub 或 Fake_Adapter 完成
5. THE ExecutorHarness SHALL 捕获 stdout 和 stderr
6. THE ExecutorHarness SHALL 采集 API 响应样本
7. THE ExecutorHarness SHALL 执行基础 syntax/smoke check
8. THE ExecutorHarness SHALL 施加 startup_timeout、probe_timeout 和 wall_clock_timeout
9. THE ExecutorHarness SHALL 具备进程组级终止能力
10. THE ExecutorHarness SHALL 对超大日志做特征提取式浓缩
11. THE ExecutorHarness SHALL 优先保留异常栈、退出码、关键报错锚点、相邻上下文和同类错误指纹
12. THE ExecutorHarness SHALL 将执行证据和 artifacts 序列化写入当前 attempt_no 目录
13. THE ExecutorHarness SHALL 定义并记录 sandbox cold_start_budget_ms 与实际启动耗时
14. THE ExecutorHarness SHALL 支持环境复用策略、依赖缓存或镜像缓存策略
15. THE ExecutorHarness SHALL 明确何时允许复用 sandbox 何时必须强制全新构建
16. WHEN 依赖指纹未变化且基础运行时未变化且上次执行未被标记为环境污染时, THE ExecutorHarness SHALL 允许复用环境
17. WHEN 依赖声明变化或基础镜像变化或检测到环境污染时, THE ExecutorHarness SHALL 强制全新构建

### Requirement 10: 机器裁决与失败归因 (双校验链冲突仲裁)

**User Story:** 作为系统,我需要基于证据进行机器裁决并准确归因失败,当双校验链冲突时明确优先级,以便正确路由返工

#### Acceptance Criteria

1. THE Validator SHALL 先执行契约校验链再执行意图验收链
2. THE Validator SHALL 对失败做至少四类归因: implementation_defect、test_defect、contract_defect、ambiguous_or_environmental
3. IF 契约事实不成立且归因为 implementation_defect 且未超过最大重试次数, THEN THE Validator SHALL 输出结构化失败原因并回传 Executor
4. IF 契约事实不成立且归因为 test_defect 且未超过最大重试次数, THEN THE Validator SHALL 回传 Tester 并重新进入 Tester_Gate
5. IF 契约事实不成立且归因为 contract_defect 且未超过最大重试次数, THEN THE Validator SHALL 回传 Architect 并重新进入 Architect_Gate
6. IF 契约事实不成立且归因为 ambiguous_or_environmental, THEN THE Validator SHALL 直接进入 HUMAN_INTERVENTION_REQUIRED 状态
7. IF 任一路由达到最大重试次数, THEN THE System SHALL 触发循环中断器并进入 HUMAN_INTERVENTION_REQUIRED 状态
8. IF 契约成立, THEN THE Validator SHALL 执行基于 Judge_Rubric_Checklist 的意图验收链
9. THE Validator SHALL 区分 BLOCKER 项与 ADVISORY 项
10. IF Judge 低置信度或明确 abstain 或重复评估不一致, THEN THE Validator SHALL 不触发自动 blocker 路由并进入 HUMAN_INTERVENTION_REQUIRED 状态
11. IF 意图验收链出现 BLOCKER 失败且 Judge 稳定性约束成立, THEN THE Validator SHALL 执行与契约失败同等的 failure_attribution 四分流
12. **WHEN 契约校验链通过但意图验收链 BLOCKER 失败时 (双校验链冲突), THE Validator SHALL 默认判定为 contract_defect (契约与意图失配)**
13. **WHEN 判定为 contract_defect 时, THE Validator SHALL 强制回退到 Architect 并重新进入 Architect_Gate, 而不是让 Executor 在错误接口上继续迭代**
14. THE Validator SHALL 在 ValidatorReport 中明确标注双校验链冲突情况和仲裁依据
15. THE Validator SHALL 输出结构化 ValidatorReport
16. THE ValidatorReport SHALL 包含 machine_gate_pass、failure_attribution、route_target、judge_confidence、judge_abstained、consistency_check_status、checklist_results、evidence_refs、suggested_rework、conflict_detected 和 intent_version_id
17. THE Validator SHALL 将 ADVISORY 项作为 Human 的复盘或改向信号而不是自动驳回依据

### Requirement 11: LLM-as-a-Judge 裁决

**User Story:** 作为系统,我需要使用 LLM Judge 裁决自然语言意图是否达成,以便补充传统测试无法覆盖的验收

#### Acceptance Criteria

1. THE Judge SHALL 基于 IntentVersion、ContractPack 摘要、Judge_Rubric_Checklist、ExecutionReport.evidence_summary 和契约测试结果摘要进行裁决
2. THE Judge SHALL 输出结构化结论
3. THE Judge SHALL 输出 score、machine_gate_pass、confidence、abstain、consistency_check_status、reasoning_summary、checklist_results、blocker_failures、advisory_flags、failed_intent_items、evidence_refs 和 suggested_rework
4. THE Judge SHALL 逐项消费 Rubric_Checklist 而不是根据整体印象打分
5. THE Judge SHALL 不对被标记为关键项的 checklist 用其他项得分进行补偿性放行
6. THE Judge SHALL 仅基于证据做裁决而不是查看无限长原始日志
7. WHEN 契约校验链失败时, THE Judge SHALL 不直接放行
8. THE Judge SHALL 输出稳定性信号用于自动路由决策
9. WHEN Judge 输出低置信度或 abstain 或一致性校验失败时, THE System SHALL 降级为 HUMAN_INTERVENTION_REQUIRED 或 Human 参考信号

### Requirement 12: 变更推广与收敛

**User Story:** 作为系统,我需要将验证通过的变更安全收敛到主工作区,以便完成交付

#### Acceptance Criteria

1. THE Promotion SHALL 支持将验证通过的 MergeCandidate 收敛到 CanonicalWorkspace
2. WHEN 发起 Promotion 前, THE Promotion SHALL 校验 base_revision 与 base_tree_fingerprint 是否仍匹配 CanonicalWorkspace
3. IF 基线不匹配且未超过最大重试次数, THEN THE Promotion SHALL 将 repo_drift 快照回传给 Executor
4. IF 基线不匹配达到最大重试次数, THEN THE System SHALL 进入 HUMAN_INTERVENTION_REQUIRED 状态
5. WHEN 基线匹配后, THE Promotion SHALL 执行 dry_run_apply、冲突检查和最小回归验证
6. IF apply 失败且未超过最大重试次数, THEN THE Promotion SHALL 将冲突快照回传给 Executor
7. IF apply 失败达到最大重试次数, THEN THE System SHALL 进入 HUMAN_INTERVENTION_REQUIRED 状态
8. WHEN apply 成功时, THE Promotion SHALL 写入 CanonicalWorkspace 并记录 PromotionReport
9. IF apply 后验证失败, THEN THE Promotion SHALL 区分代码/工作区回滚与外部副作用处理
10. THE Promotion SHALL 在期间对外部副作用进行分类: reversible、compensatable、idempotent_only、irreversible_manual
11. WHERE 副作用为 reversible 或 compensatable, THE Promotion SHALL 允许进入自动补偿流程
12. WHERE 副作用为 idempotent_only 或 irreversible_manual, THE Promotion SHALL 不宣称自动回滚成功并进入 HUMAN_INTERVENTION_REQUIRED 状态
13. IF 自动代码回滚与允许的补偿动作成功且未超过 promotion 重试预算, THEN THE Promotion SHALL 生成 PromotionReport 并回传给 Executor
14. IF 代码回滚失败或补偿失败或同类 promotion 失败达到阈值, THEN THE System SHALL 直接进入 HUMAN_INTERVENTION_REQUIRED 状态
15. THE Promotion SHALL 产出 PromotionReport

### Requirement 13: 运行工作区与工件持久化

**User Story:** 作为系统,我需要持久化所有关键工件,以便支持断点恢复和失败复盘

#### Acceptance Criteria

1. THE System SHALL 为每个任务创建唯一 run_id 目录
2. THE System SHALL 为每次重试创建唯一 attempt_no 目录
3. WHEN 执行会重新生成工件的自动重试时, THE System SHALL 先创建新的 attempt_no 目录
4. THE System SHALL 按 attempt 落盘 ContractPack、TestPack、MergeCandidate、ExecutionReport、ValidatorReport 和 PromotionReport
5. THE System SHALL 同时持久化 contract_pack.generated.json、contract_pack.json、test_pack.generated.json、test_pack.json 和对应 GateDecision
6. THE System SHALL 按 attempt 持久化 GatekeeperBriefing
7. THE System SHALL 按 attempt 持久化 GateSession 问答记录、命令历史和 gate 内 diff
8. THE System SHALL 通过 run_dir 和 attempt_no 路径传递阶段间上下文而不是只通过内存对象
9. THE System SHALL 维护 PhaseJournal
10. THE System SHALL 为高风险副作用维护 SideEffectMarker
11. THE SideEffectMarker SHALL 记录 side_effect_class
12. THE SideEffectMarker SHALL 支持记录 compensation_plan_ref 与 manual_intervention_required
13. THE System SHALL 为每个 artifact 记录至少带 sha256 或等价校验元数据
14. THE System SHALL 支持基于 journal、idempotency_key 和副作用标记进行断点恢复和失败复盘
15. THE System SHALL 维护不可变的 intent_versions 目录
16. THE System SHALL 在每个 attempt 中显式记录 intent_version_id

#### Artifact Schema Requirements

17. THE GateDecision SHALL 至少包含: gate_name、attempt_no、decision、route_target、input_artifact_ref、approved_artifact_ref、review_notes、reviewed_by、timestamp、sha256
18. THE RunManifest SHALL 至少包含: run_id、current_attempt_no、current_task_status、current_intent_version_id、canonical_workspace_id、latest_successful_phase、last_dead_letter_summary、created_at、updated_at、sha256
19. THE DeadLetterSnapshot SHALL 至少包含: run_id、attempt_no、current_phase、retry_count、loop_trace、last_failure_reason、key_log_summary、recommended_intervention_point、intent_version_id、timestamp、sha256
20. WHERE Current_Architecture_Snapshot 存在, IT SHALL 按版本保留为 `architecture_snapshots/v-{n}.json`
21. THE Current_Architecture_Snapshot SHALL 至少包含: snapshot_version、generated_by、module_boundaries、interface_definitions、data_models、dependency_graph、directory_structure、external_interactions、generated_at、sha256
22. THE System MAY 维护 `architecture_snapshot.json` 作为当前版本指针
23. THE Current_Architecture_Snapshot SHALL 在 Promotion 成功后生成新版本,而不是在每次 Architect 输出后更新
24. THE GatekeeperBriefing SHALL 至少包含: gate_name、attempt_no、artifact_ref、where_are_we、what_is_this、what_to_check、what_happens_next、recommended_inquiries、tradeoff_notes、risk_flags、evidence_refs、generated_by、timestamp、sha256
25. THE GateSession SHALL 至少包含: gate_name、attempt_no、status、briefing_ref、question_answer_log、pending_diff_ref、supported_commands、last_agent_response_ref、resolved_by、timestamp、sha256
26. THE ContextPack SHALL 至少包含: target_agent_role、token_budget、actual_token_count、artifact_refs、selected_fields、summary_blocks、excerpt_blocks、omitted_sections、traceback_refs、generated_at、sha256
27. THE ExecutionReport SHALL 至少包含: attempt_no、startup_success、health_check_pass、stdout_summary、stderr_summary、api_probe_samples、syntax_check_results、basic_test_results、evidence_summary、artifact_index、cold_start_ms、cache_hit、timestamp、sha256
28. THE MergeCandidate SHALL 至少包含: intent_version_id、base_revision、base_tree_fingerprint、changed_files、change_summary、entry_point、run_command、contract_version_ref、timestamp、sha256
29. THE ValidatorReport SHALL 至少包含: attempt_no、machine_gate_pass、failure_attribution、route_target、judge_confidence、judge_abstained、consistency_check_status、checklist_results、blocker_failures、advisory_flags、evidence_refs、suggested_rework、conflict_detected、intent_version_id、timestamp、sha256
30. THE PromotionReport SHALL 至少包含: attempt_no、apply_success、baseline_check_pass、conflict_detected、dry_run_result、post_apply_validation、rollback_triggered、rollback_success、next_state、conflict_summary、side_effect_markers_ref、timestamp、sha256
31. THE SideEffectMarker SHALL 至少包含: side_effect_id、side_effect_type、target_object、side_effect_class、idempotency_key、committed、commit_timestamp、compensation_plan_ref、rollback_status、manual_intervention_required、attempt_no、timestamp、sha256
32. THE System SHALL 持久化所有上述 artifact 到对应的 attempt 目录或 run 目录

### Requirement 14: 上下文预算治理 (ContextPack 生成策略)

**User Story:** 作为系统,我需要控制传递给各 Agent 的上下文大小,以便避免超出 token 预算

#### Acceptance Criteria

1. THE System SHALL 为 Architect、Tester、Executor 和 Judge 生成带 token 预算约束的 ContextPack
2. THE ContextPack SHALL 支持字段选择、摘要压缩、片段摘录和原始 artifact 引用链
3. THE System SHALL 不默认向任一 Agent 透传全量 artifact 除非 artifact 体积低于预算阈值
4. THE ContextPack SHALL 保留从摘要回溯到原始证据的引用链
5. THE System SHALL 为不同角色使用不同的字段选择模板:
   - Architect: IntentVersion 全文 + Current_Architecture_Snapshot 摘要
   - Tester: IntentVersion 摘要 + ContractPack 全文
   - Executor: IntentVersion 摘要 + ContractPack 摘要 + TestPack 全文
   - Judge: IntentVersion 摘要 + Judge_Rubric_Checklist 全文 + ExecutionReport.evidence_summary
6. WHEN 超出预算时, THE System SHALL 优先丢弃低价值冗余日志而不是关键失败证据
7. THE ContextPack SHALL 记录 token_budget、actual_token_count 和 compression_ratio 用于可观测性

### Requirement 15: 状态管理与熔断 (Steward 唯一控制面)

**User Story:** 作为系统,我需要通过 Steward 统一管理任务状态并在达到重试上限时熔断,以便避免无限重试和状态混乱

#### Acceptance Criteria

1. THE Steward SHALL 作为唯一控制面维护任务阶段状态
2. THE Steward SHALL 为每个可回退阶段维护最大重试次数
3. WHEN 达到重试上限时, THE Steward SHALL 切换到 HUMAN_INTERVENTION_REQUIRED 状态
4. THE Steward SHALL 生成循环轨迹和 DeadLetterSnapshot
5. WHEN 任务进入 HUMAN_INTERVENTION_REQUIRED 时, THE System SHALL 输出可复盘的循环轨迹与错误快照
6. THE System SHALL 支持 STOPPED_BY_HUMAN 终态用于人类主动终止的任务
7. THE Steward SHALL 作为唯一 CanonicalWorkspace 收敛者
8. THE Steward SHALL 在 Architect 与 Tester 产出核心工件后进入 WAITING_FOR_HUMAN_APPROVAL 状态
9. THE Steward SHALL 支持在 Gate 中记录 approve_as_is、edit_and_approve 或 reject_for_regen 决策
10. WHEN Human 拒绝机器验证通过的结果时, THE Steward SHALL 要求给出拒绝分类并据此执行确定的状态转移
11. **THE Steward SHALL 是唯一可以驱动阶段流转、进入/退出 Gate、发起高风险动作协议和 Promotion 的角色**
12. **THE Architect、Tester、Executor、Validator、Promotion SHALL NOT 绕过 Steward 直接推进状态机**
13. **THE Steward SHALL NOT 直接编码或替代 Architect、Tester、Executor 的专业职责**

### Requirement 16: 高风险动作协议

**User Story:** 作为系统,我需要对高风险动作执行强制协议,以便确保安全性

#### Acceptance Criteria

1. THE System SHALL 对修改配置、删除文件、安装 Skill、主工作区 apply/merge、外部写入、部署动作和修改子代理配置执行强制协议
2. THE System SHALL 对高风险动作执行 plan -> auth_check -> validate -> dry_run -> apply -> health_check -> rollback_if_needed 流程
3. WHERE 涉及外部写入, THE System SHALL 仅对 reversible 或 compensatable 副作用使用 rollback_if_needed
4. THE System SHALL 要求所有外部写入在执行前声明 side_effect_class
5. WHERE 副作用为 compensatable, THE System SHALL 要求预先声明 compensation_plan_ref
6. WHERE 副作用为 idempotent_only 或 irreversible_manual, THE System SHALL 不承诺自动回滚并在失败后升级为人工接管

### Requirement 17: 人类裁决与改向

**User Story:** 作为开发者,我需要在关键节点进行价值判断和改向决策,以便确保系统朝正确方向演进

#### Acceptance Criteria

1. WHEN 任务进入 HUMAN_INTERVENTION_REQUIRED 时, THE System SHALL 允许 Human 接管异常任务
2. WHEN 机器确认事实成立但用户决定改向时, THE System SHALL 允许 Human 基于 ValidatorReport 做价值判断
3. THE System SHALL 允许 Human 对 Judge 的 ADVISORY 项拥有最终解释权
4. WHEN Human 拒绝当前结果时, THE System SHALL 要求选择拒绝分类: implementation_change、spec_change、strategy_change 或 stop
5. WHERE 拒绝分类为 implementation_change, THE System SHALL 保持当前 intent_version_id 不变并创建新的 attempt_no 回传 Executor
6. WHERE 拒绝分类为 spec_change, THE System SHALL 先生成新的 IntentVersion、更新 RunManifest、再创建新的 attempt_no 回传 Architect
7. WHERE 拒绝分类为 strategy_change, THE System SHALL 进入 HUMAN_INTERVENTION_REQUIRED 状态等待人类重构目标或策略
8. WHERE 拒绝分类为 stop, THE System SHALL 进入 STOPPED_BY_HUMAN 终态不再自动流转


### Requirement 18: 安全隔离与网络策略

**User Story:** 作为系统,我需要确保执行环境与主工作区隔离并控制网络访问,以便保护主工作区安全

#### Acceptance Criteria

1. THE System SHALL 确保执行环境与主工作区隔离
2. THE System SHALL 确保高风险动作走显式协议
3. THE System SHALL 确保主工作区写入受控且可审计
4. THE ExecutorHarness SHALL 在 MVP 阶段默认在验证环境中断网
5. THE ExecutorHarness SHALL 阻断未在 ContractPack.declared_external_interactions 中声明的外部出站流量
6. THE ExecutorHarness SHALL 优先使用临时目录加独立虚拟环境作为沙箱
7. THE ExecutorHarness SHALL 定义 cold_start_budget_ms、warm_reuse_policy、dependency_cache_policy、image_cache_policy 和 network_egress_policy
8. WHEN 依赖指纹未变化且基础运行时未变化且上次执行未被标记为环境污染时, THE ExecutorHarness SHALL 允许复用环境
9. WHEN 依赖声明变化或基础镜像变化或检测到环境污染时, THE ExecutorHarness SHALL 强制全新构建

### Requirement 19: 可靠性保障

**User Story:** 作为系统,我需要防止进程残留和超时失控,以便确保系统可靠运行

#### Acceptance Criteria

1. THE ExecutorHarness SHALL 防止僵尸进程残留
2. WHEN 超时后, THE ExecutorHarness SHALL 强制清理进程树
3. WHEN 失败场景发生时, THE System SHALL 返回结构化错误
4. THE System SHALL 具备有限重试与熔断机制
5. WHEN 达到重试上限后, THE System SHALL 不继续自动重试
6. WHEN Judge 低置信度或不稳定输出时, THE System SHALL 不驱动自动重试

### Requirement 20: 可观察性

**User Story:** 作为开发者,我需要追溯所有阶段的执行证据,以便进行问题诊断和复盘

#### Acceptance Criteria

1. THE System SHALL 为所有阶段提供结构化日志
2. THE System SHALL 确保执行证据可追溯
3. THE System SHALL 确保裁决结果可追溯到证据来源
4. WHEN 进入死信状态时, THE System SHALL 保留循环轨迹与错误快照
5. THE GatekeeperBriefing SHALL 可追溯到其引用的 artifact、预检结果和下游路由说明
6. THE System SHALL 在 Gate 终端界面优先呈现简报、推荐追问和命令提示而不是默认展示全量 artifact
7. THE System SHALL 确保 Gate_REPL 中的自然语言问答、命令和 agent 原地修改记录可审计

### Requirement 21: 可持久化与恢复

**User Story:** 作为系统,我需要持久化关键工件并支持断点恢复,以便应对异常退出

#### Acceptance Criteria

1. THE System SHALL 持久化关键工件到文件系统
2. WHEN 调度进程异常退出后, THE System SHALL 能基于 PhaseJournal、idempotency_key 和 SideEffectMarker 安全恢复任务上下文
3. WHERE 外部副作用已提交, THE System SHALL 确保恢复流程不重复执行
4. THE System SHALL 不将副作用追踪与去重等同表述为外部系统状态的自动安全回滚
5. THE System SHALL 确保同一 run_id 的不同 attempt 工件不相互覆盖
6. THE System SHALL 确保不同 IntentVersion 保持不可变且后续修订不覆盖旧意图版本
7. THE ContextPack SHALL 可回溯到其来源 artifact 与摘要策略

### Requirement 22: Token 预算定义与监控

**User Story:** 作为系统,我需要为各 Agent 定义可配置的 token 预算并监控消耗,以便控制成本和避免超限

#### Acceptance Criteria

1. THE System SHALL 支持为 Architect、Tester、Executor 和 Judge 配置独立的 prompt/token 预算
2. THE System SHALL 提供初始建议值:
   - Architect: 8K input / 4K output
   - Tester: 6K input / 3K output
   - Executor: 10K input / 8K output
   - Judge: 4K input / 2K output
3. THE System SHALL 在 RunManifest 中记录每个 Agent 的累计 token 消耗
4. THE System SHALL 在单次调用超出预算时记录警告并触发 ContextPack 压缩
5. THE System SHALL 确保多阶段摘要压缩不丢失回溯到原始证据的引用链
6. THE System SHALL 在 PhaseJournal 中记录每个阶段的 token 消耗用于成本分析

### Requirement 23: 交付收敛保障

**User Story:** 作为系统,我需要安全地将变更推广到主工作区,以便完成交付

#### Acceptance Criteria

1. THE System SHALL 确保验证通过的变更可安全推广到 CanonicalWorkspace
2. WHEN 推广失败时, THE System SHALL 确保代码/工作区层面的回滚可审计
3. THE System SHALL 按可逆性分级处理外部副作用
4. WHERE 副作用为 idempotent_only 或 irreversible_manual, THE System SHALL 不宣称自动安全回滚
5. WHEN 推广前, THE System SHALL 验证 candidate 基线与当前仓库状态的一致性

### Requirement 24: 沙箱性能与复用

**User Story:** 作为系统,我需要平衡沙箱隔离性和性能,以便提高执行效率

#### Acceptance Criteria

1. THE System SHALL 定义 sandbox 冷启动预算并记录实际耗时
2. THE System SHALL 确保依赖缓存、镜像缓存或等价复用机制可观测
3. THE System SHALL 显式声明 sandbox 复用策略的安全边界
4. THE System SHALL 不在污染环境上静默复用

### Requirement 25: Judge 稳定性保障

**User Story:** 作为系统,我需要确保 Judge 输出稳定可靠,以便支持自动路由决策

#### Acceptance Criteria

1. WHERE Judge 用于自动路由, THE Judge SHALL 输出包含稳定性信号如 confidence、abstain 或一致性校验结果
2. WHEN Judge 输出低置信度或 abstain 或重复评估不一致时, THE System SHALL 不直接触发 blocker 自动路由

### Requirement 26: 可扩展性预留

**User Story:** 作为系统,我需要预留扩展能力,以便后续支持更复杂场景

#### Acceptance Criteria

1. THE System SHALL 支持后续扩展多 Executor
2. THE System SHALL 支持后续扩展 Skill 插件化加载
3. THE System SHALL 支持后续扩展记忆沉淀与检索
4. THE ContractPack MAY 预留 contract_version 和 last_modified_by 字段用于未来的多代理协同
5. THE System MAY 预留契约变更通知的 schema 定义,但 MVP 阶段不要求实现多代理同步行为

### Requirement 27: 技术实现约束

**User Story:** 作为系统,我需要遵循 MVP 阶段的技术约束,以便快速验证核心闭环

#### Acceptance Criteria

1. THE System SHALL 使用 Python 实现
2. THE System SHALL 使用本地异步调度器
3. THE System SHALL 以单机模式运行
4. THE System SHALL 采用文件系统作为数据总线
5. THE System SHALL 为每次任务创建唯一 run_id
6. THE System SHALL 为每次意图确认或修订创建新的 intent_versions/v-{n}.md
7. THE System SHALL 使用以下目录结构组织工作区:
   - `.runs/run-{uuid}/intent.md` (当前生效意图的便捷入口)
   - `.runs/run-{uuid}/intent_versions/v-{n}.md` (不可变意图版本)
   - `.runs/run-{uuid}/run_manifest.json` (运行清单)
   - `.runs/run-{uuid}/architecture_snapshots/v-{n}.json` (架构快照版本)
   - `.runs/run-{uuid}/architecture_snapshot.json` (当前架构快照指针,可选)
   - `.runs/run-{uuid}/attempts/{n}/contract_pack.generated.json` (生成态契约)
   - `.runs/run-{uuid}/attempts/{n}/contract_pack.json` (放行态契约)
   - `.runs/run-{uuid}/attempts/{n}/test_pack.generated.json` (生成态测试包)
   - `.runs/run-{uuid}/attempts/{n}/test_pack.json` (放行态测试包)
   - `.runs/run-{uuid}/attempts/{n}/merge_candidate/` (合并候选目录)
   - `.runs/run-{uuid}/attempts/{n}/execution_report.json` (执行报告)
   - `.runs/run-{uuid}/attempts/{n}/validator_report.json` (验证报告)
   - `.runs/run-{uuid}/attempts/{n}/promotion_report.json` (推广报告)
   - `.runs/run-{uuid}/attempts/{n}/gate_decisions/architect_gate.json` (架构门控决策)
   - `.runs/run-{uuid}/attempts/{n}/gate_decisions/tester_gate.json` (测试门控决策)
   - `.runs/run-{uuid}/attempts/{n}/gatekeeper_briefings/architect_gate.md` (架构门控简报)
   - `.runs/run-{uuid}/attempts/{n}/gatekeeper_briefings/tester_gate.md` (测试门控简报)
   - `.runs/run-{uuid}/attempts/{n}/gate_sessions/architect_gate.jsonl` (架构门控会话)
   - `.runs/run-{uuid}/attempts/{n}/gate_sessions/tester_gate.jsonl` (测试门控会话)
   - `.runs/run-{uuid}/attempts/{n}/context_packs/` (上下文包目录)
   - `.runs/run-{uuid}/attempts/{n}/artifacts/` (其他工件目录)
   - `.runs/run-{uuid}/dead_letter_snapshot.json` (死信快照)
   - `.runs/run-{uuid}/phase_journal.jsonl` (阶段日志)
   - `.runs/run-{uuid}/side_effect_markers.json` (副作用标记)
8. THE System SHALL 各阶段工件强制序列化为 .md、.json、日志文件和 artifact 文件
9. THE System SHALL 在阶段切换时默认传递 run_dir 与 attempt_no
10. THE System SHALL 关键阶段追加写入 phase_journal.jsonl
11. THE System SHALL 高风险副作用记录 idempotency_key 和 side_effect_markers.json

### Requirement 28: 进程管理

**User Story:** 作为系统,我需要正确管理子进程,以便防止进程泄漏

#### Acceptance Criteria

1. WHERE 运行在 Linux/macOS, THE ExecutorHarness SHALL 使用 start_new_session=True 创建子进程
2. WHERE 运行在 Windows, THE ExecutorHarness SHALL 使用独立进程组创建方式
3. WHEN 杀进程时, THE ExecutorHarness SHALL 杀整个进程树而不是只杀父进程

### Requirement 29: 证据浓缩

**User Story:** 作为系统,我需要对日志进行智能浓缩,以便 Judge 能高效消费关键证据

#### Acceptance Criteria

1. THE System SHALL 不直接传给 Judge 全量日志
2. THE System SHALL 优先提取异常类型、stack_trace、exit_code、probe 失败点和启动失败锚点
3. THE System SHALL 保留关键报错片段前后的相邻上下文
4. THE System SHALL 聚合同类错误指纹
5. THE System SHALL 对容器、依赖、导入和配置类问题保留专门的诊断字段
6. WHEN 无法可靠浓缩时, THE System SHALL 升级为更高保真度的原始日志片段而不是机械截断中间部分
7. THE System SHALL 保留完整日志为 artifact 按需回查

### Requirement 30: Gate 终端交互规范

**User Story:** 作为开发者,我需要在 Gate 中获得清晰的交互界面,以便高效完成审查

#### Acceptance Criteria

1. WHEN 进入任一人工 Gate 时, THE System SHALL 在终端界面优先展示进度面包屑
2. THE System SHALL 显示 GatekeeperBriefing
3. THE System SHALL 显示推荐追问
4. THE System SHALL 显示命令提示
5. THE System SHALL 支持 Human 直接输入自然语言问题由当前 Gate_Agent 回答
6. THE System SHALL 支持 Human 输入 /diff 查看 gate 内修改差异
7. THE System SHALL 支持 Human 输入 /edit 或自然语言修改要求触发当前 Agent 原地修订 artifact
8. THE System SHALL 支持 Human 输入 /approve 明确放行当前 Gate
9. THE System SHALL 支持 Human 输入 /reject 明确拒绝当前 Gate 并触发回流
10. WHEN 收到显式终结命令 /approve 或 /reject 时, THE System SHALL 结束 GateSession
11. THE System SHALL 确保普通问答和原地修改不隐式结束 Gate

