# Implementation Plan: AI 自动化开发控制系统

## Overview

本实现计划将 AI 自动化开发控制系统拆解为可执行的任务列表。系统采用单控制面(Steward)统一调度、多执行体隔离执行、契约与测试先行、机器裁决事实、人类裁决价值的架构。

核心实现策略:
- 自底向上构建:先基础设施层,再执行层,最后控制层
- 契约先行:先定义数据模型和接口,再实现逻辑
- 增量验证:关键里程碑设置验证点
- 测试驱动:关键组件配套 property tests 和 unit tests

注: Architect Gate 和 Tester Gate 是系统运行时的人类审批阶段,不是实现计划的验收 checkpoint

实现语言: **纯 Python** (符合 close_claw MVP 技术约束)
- 控制层: Steward (Python)
- 基础设施层: RunWorkspace, ContextPack Builder (Python)
- 执行层: Architect, Tester, Executor, Judge (Python)
- 验证层: Validator (Python)
- 沙箱执行: ExecutorHarness (Python subprocess + 进程管理)
- 推广层: Promotion (Python)
- 通信: **文件系统作为唯一数据总线** (artifact 交换,不引入 RPC/gRPC)

测试框架: pytest + Hypothesis (property-based testing)

技术约束 (close_claw MVP):
- 首期 Python
- 本地异步调度器
- 单机模式
- 文件系统作为数据总线

关键 Property Tests (P0 - 必做):
- Property 7: 熔断机制触发
- Property 16: 网络隔离与声明检查
- Property 19: 验证执行顺序
- Property 20: 失败四分类归因
- Property 21: 双校验链冲突仲裁
- Property 24: Judge 稳定性约束
- Property 25: Promotion 基线校验
- Property 28: 目录唯一性与隔离
- Property 30: Artifact Schema 完整性
- Property 33: Steward 控制面唯一性
- Property 37: 结构化日志与追溯
- Property 39: 断点恢复幂等性
- Property 43: 目录结构规范
- Property 45: Gate 会话终结条件
- Property 46: Attempt 隔离强制性

## Tasks

- [ ] 1. 项目初始化与基础设施
  - 创建项目目录结构
  - 配置 Python 环境 (requirements.txt / pyproject.toml)
  - 配置测试框架 (pytest + Hypothesis)
  - 创建基础日志配置
  - _Requirements: 27.1, 27.2, 27.7_

- [ ] 2. 数据模型定义 (Python)
  - [ ] 2.1 定义核心数据类
    - 实现 IntentVersion, ContractPack, TestPack, MergeCandidate 数据类
    - 实现 ExecutionReport, ValidatorReport, PromotionReport 数据类
    - 实现 GatekeeperBriefing, GateSession, GateDecision 数据类
    - 实现 ContextPack, RunManifest, PhaseJournal, SideEffectMarker 数据类
    - 实现 DeadLetterSnapshot, CurrentArchitectureSnapshot 数据类
    - 所有数据类使用 @dataclass 装饰器并包含 sha256 字段
    - _Requirements: 13.17-32_

  - [ ] 2.2 编写数据模型 property tests (P0 必做)
    - **Property 30: Artifact Schema 完整性**
    - **Validates: Requirements 13.17-32**

- [ ] 3. 基础设施层实现 (Python)
  - [ ] 3.1 实现 RunWorkspace 工作区管理
    - 实现 run_id 和 attempt_no 生成逻辑
    - 实现目录结构创建和管理
    - 实现 artifact 序列化/反序列化
    - 实现 PhaseJournal 追加写入
    - 实现 SideEffectMarker 管理
    - _Requirements: 13.1, 13.2, 13.4, 13.9, 13.10, 27.7_

  - [ ] 3.2 编写 RunWorkspace property tests (P0 必做)
    - **Property 28: 目录唯一性与隔离**
    - **Property 43: 目录结构规范**
    - **Property 46: Attempt 隔离强制性**
    - **Validates: Requirements 13.1, 13.2, 13.3, 21.5, 27.7**

  - [ ] 3.3 实现 ContextPack Builder
    - 实现字段选择策略
    - 实现摘要压缩逻辑
    - 实现 token 预算控制
    - 实现回溯引用链维护
    - 为 Architect/Tester/Executor/Judge 实现不同的构建策略
    - _Requirements: 14.1, 14.2, 14.4, 14.5, 14.7_

  - [ ]* 3.4 编写 ContextPack Builder property tests
    - **Property 31: ContextPack 预算约束**
    - **Property 32: 证据优先压缩策略**
    - **Validates: Requirements 14.1, 14.3, 14.4, 14.6**

- [ ] 4. 沙箱执行层实现 (Python)
  - [ ] 4.1 实现 ExecutorHarness 核心逻辑
    - 实现隔离环境创建(临时目录 + 虚拟环境)
    - 实现进程启动和进程组管理
    - 实现超时控制(startup_timeout, probe_timeout, wall_clock_timeout)
    - 实现进程树清理逻辑
    - _Requirements: 9.1, 9.8, 9.9, 19.1, 19.2, 28.1, 28.2, 28.3_

  - [ ] 4.2 实现网络隔离与声明检查
    - 实现默认断网策略
    - 实现 declared_external_interactions 白名单检查
    - 实现未声明流量阻断
    - _Requirements: 9.2, 9.3, 18.1, 18.5_

  - [ ] 4.3 实现证据采集与日志浓缩
    - 捕获 stdout/stderr
    - 采集 API 响应样本
    - 实现特征提取式日志浓缩(异常栈、退出码、关键报错锚点)
    - 实现错误指纹聚合
    - _Requirements: 9.5, 9.6, 9.10, 9.11, 29.1, 29.2, 29.3, 29.4, 29.5, 29.6_

  - [ ] 4.4 实现环境复用策略
    - 实现依赖指纹计算
    - 实现环境污染标记
    - 实现复用条件判断逻辑
    - 记录 cold_start_ms 和 cache_hit
    - _Requirements: 9.14, 9.15, 9.16, 9.17, 18.8, 18.9, 24.1, 24.2_

  - [ ] 4.5 生成 ExecutionReport
    - 汇总所有证据到 EvidenceSummary
    - 生成 artifact_index
    - 记录性能指标
    - _Requirements: 9.12, 13.27_

  - [ ] 4.6 编写 ExecutorHarness property tests (P0 必做)
    - **Property 16: 网络隔离与声明检查**
    - **Property 17: 日志特征提取式浓缩**
    - **Property 18: 环境复用条件**
    - **Property 36: 进程树清理**
    - **Property 42: 沙箱性能监控**
    - **Property 44: 证据浓缩降级策略**
    - **Validates: Requirements 9.2, 9.3, 9.10, 9.11, 9.16, 9.17, 18.5, 19.1, 19.2, 24.1, 24.4, 28.3, 29.6**

- [ ] 5. 执行层实现 (Python)
  - [ ] 5.1 实现 Architect 组件
    - 实现基于 IntentVersion 生成 ContractPack 的逻辑
    - 实现 minimal_change 启发式策略
    - 实现冲突检测和 review_metadata 生成
    - 实现推荐追问生成
    - 实现 Gate 中的问答和原地修订逻辑
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.9_

  - [ ]* 5.2 编写 Architect property tests
    - **Property 4: ContractPack 完整性**
    - **Property 5: 冲突优先满足 IntentVersion**
    - **Validates: Requirements 2.4, 2.6**

  - [ ] 5.3 实现 ContractPreflight 组件
    - 实现 schema 完整性检查
    - 实现接口一致性检查
    - 实现依赖合法性检查
    - 生成 PreflightResult
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6_

  - [ ]* 5.4 编写 ContractPreflight property tests
    - **Property 6: 契约预检失败回传**
    - **Validates: Requirements 3.8**

  - [ ] 5.5 实现 Tester 组件
    - 实现基于 ContractPack 和 testing_strategy 生成 TestPack
    - 实现 Contract_Test_Pack 生成(传统测试)
    - 实现 Intent_Judge_Pack 生成(Judge Rubric Checklist)
    - 区分 BLOCKER 和 ADVISORY 项
    - 实现推荐追问生成
    - 实现 Gate 中的问答和原地修订逻辑
    - _Requirements: 5.1, 5.2, 5.5, 5.6, 5.7, 5.8, 5.9_

  - [ ]* 5.6 编写 Tester property tests
    - **Property 11: TestPack 双包结构**
    - **Property 12: Judge Rubric 逐项 checklist**
    - **Validates: Requirements 5.2, 5.7, 5.8**

  - [ ] 5.7 实现 Executor 组件
    - 实现基于 ContractPack 和 TestPack 生成实现代码
    - 实现基于 ValidatorReport 反馈修订代码
    - 生成 MergeCandidate(包含 base_revision 和 base_tree_fingerprint)
    - 确保不直接写入 CanonicalWorkspace
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5_

  - [ ]* 5.8 编写 Executor property tests
    - **Property 13: MergeCandidate 基线完整性**
    - **Property 14: Executor 不写入 CanonicalWorkspace**
    - **Validates: Requirements 7.3, 7.5**

  - [ ] 5.9 实现 ImplementationPreflight 组件
    - 实现 AST/语法预检
    - 实现 import/入口文件检查
    - 实现目录结构检查
    - 实现与 ContractPack 的基础映射检查
    - 生成 PreflightResult
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5_

  - [ ]* 5.10 编写 ImplementationPreflight property tests
    - **Property 15: 实现预检失败回传**
    - **Validates: Requirements 8.6**

- [ ] 6. 验证层实现 (Python)
  - [ ] 6.1 实现 Judge 组件
    - 实现基于 Judge_Rubric_Checklist 的逐项裁决
    - 实现 BLOCKER 项不补偿放行逻辑
    - 实现稳定性信号输出(confidence, abstain, consistency_check_status)
    - 生成 JudgeResult
    - _Requirements: 11.1, 11.2, 11.4, 11.5, 11.6, 11.8_

  - [ ] 6.2 编写 Judge property tests (P0 必做)
    - **Property 22: Judge 逐项消费 Rubric**
    - **Property 23: BLOCKER 项不补偿放行**
    - **Property 24: Judge 稳定性约束**
    - **Validates: Requirements 11.4, 11.5, 11.9, 25.2**

  - [ ] 6.3 实现 Validator 组件
    - 实现契约校验链执行
    - 实现意图验收链执行(调用 Judge)
    - 实现失败四分类归因(implementation_defect/test_defect/contract_defect/ambiguous_or_environmental)
    - 实现双校验链冲突仲裁(默认判定为 contract_defect)
    - 实现路由目标决策
    - 生成 ValidatorReport
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.8, 10.9, 10.11, 10.12, 10.14, 10.16_

  - [ ] 6.4 编写 Validator property tests (P0 必做)
    - **Property 19: 验证执行顺序**
    - **Property 20: 失败四分类归因**
    - **Property 21: 双校验链冲突仲裁**
    - **Validates: Requirements 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.12, 10.14**

- [ ] 7. 推广层实现 (Python)
  - [ ] 7.1 实现 Promotion 组件核心逻辑
    - 实现基线校验(base_revision 和 base_tree_fingerprint)
    - 实现 dry_run_apply
    - 实现冲突检查
    - 实现最小回归验证
    - 实现 apply 到 CanonicalWorkspace
    - _Requirements: 12.1, 12.2, 12.5, 12.8, 23.1, 23.5_

  - [ ] 7.2 实现副作用分类与处理
    - 实现副作用四分类(reversible/compensatable/idempotent_only/irreversible_manual)
    - 实现 reversible 副作用的自动回滚
    - 实现 compensatable 副作用的补偿动作
    - 对 idempotent_only 和 irreversible_manual 进入人工介入
    - _Requirements: 12.10, 12.11, 12.12, 16.3, 16.4, 16.5, 16.6_

  - [ ] 7.3 实现回滚逻辑
    - 实现代码/工作区回滚
    - 实现回滚可审计记录
    - 生成 PromotionReport
    - _Requirements: 12.9, 12.13, 12.14, 12.15, 23.2_

  - [ ] 7.4 实现 Promotion 成功后生成 CurrentArchitectureSnapshot
    - 在 Promotion 成功后触发架构快照生成
    - 提取 module_boundaries, interface_definitions, data_models
    - 提取 dependency_graph, directory_structure, external_interactions
    - 生成版本化快照到 architecture_snapshots/v-{n}.json
    - 更新 architecture_snapshot.json 指针(可选)
    - _Requirements: 13.20, 13.21, 13.22, 13.23_

  - [ ] 7.5 编写 Promotion property tests (P0 必做)
    - **Property 25: Promotion 基线校验**
    - **Property 26: Promotion 流程完整性**
    - **Property 27: 副作用分类与处理约束**
    - **Property 41: 推广回滚可审计**
    - **Validates: Requirements 12.2, 12.3, 12.5, 12.10, 12.12, 16.6, 23.2, 23.5**

- [ ] 8. Milestone: 验证架构快照生成
  - 验证 Promotion 成功后 CurrentArchitectureSnapshot 已生成
  - 验证架构快照包含所有必需字段
  - 验证版本化快照已落盘到 architecture_snapshots/
  - 运行相关集成测试

- [ ] 9. 控制层实现 (Python)
  - [ ] 9.1 实现状态机管理
    - 定义所有任务状态枚举
    - 实现状态转换逻辑
    - 实现重试预算管理
    - 实现熔断机制
    - 生成 DeadLetterSnapshot
    - _Requirements: 15.1, 15.2, 15.3, 15.4, 15.5_

  - [ ] 9.2 编写状态机 property tests (P0 必做)
    - **Property 7: 熔断机制触发**
    - **Property 38: 死信完整记录**
    - **Validates: Requirements 3.9, 8.7, 15.3, 15.4, 19.5, 20.4**

  - [ ] 9.3 实现 Steward 任务接收与澄清
    - 实现任务输入接收
    - 实现缺失变量识别
    - 实现澄清问题生成(带推荐选项和默认值)
    - 实现 IntentVersion 确认和冻结
    - 实现 IntentVersion 不可变性保障
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.7, 1.8, 1.9, 1.10_

  - [ ]* 9.4 编写 Steward 澄清 property tests
    - **Property 1: 任务接收生成唯一 run_id**
    - **Property 2: 缺失变量触发澄清**
    - **Property 3: IntentVersion 不可变性**
    - **Validates: Requirements 1.1, 1.2, 1.4, 1.8, 1.10**

  - [ ] 9.5 实现 GatekeeperBriefing 生成
    - 实现四象限简报生成(where_are_we/what_is_this/what_to_check/what_happens_next)
    - 实现推荐追问生成
    - 实现风险标记和权衡说明
    - _Requirements: 4.1, 4.2, 4.3, 6.1, 6.2, 6.3, 13.24_

  - [ ]* 9.6 编写 GatekeeperBriefing property tests
    - **Property 8: GatekeeperBriefing 四象限完整性**
    - **Validates: Requirements 4.2**

  - [ ] 9.7 实现 Gate REPL 交互
    - 实现 GateSession 管理
    - 实现命令解析(/approve, /reject, /edit, /diff)
    - 实现自然语言问答路由到对应 Agent
    - 实现原地修订和 diff 记录
    - 实现 GateDecision 生成
    - _Requirements: 4.5, 4.6, 4.7, 4.8, 4.9, 6.5, 6.6, 6.7, 6.8, 6.9, 6.10, 13.25, 30.1-11_

  - [ ] 9.8 编写 Gate 交互 property tests (P0 必做)
    - **Property 9: Gate 审批生成决策记录**
    - **Property 10: Gate 拒绝创建新 attempt**
    - **Property 45: Gate 会话终结条件**
    - **Validates: Requirements 4.8, 4.9, 6.8, 6.9, 6.10, 30.10, 30.11**

  - [ ] 9.9 实现 Architect 消费 CurrentArchitectureSnapshot
    - 在 Architect 生成 ContractPack 前读取 CurrentArchitectureSnapshot
    - 将架构快照作为参考输入用于增量设计启发
    - 采用 minimal_change 作为默认启发式策略
    - 当 IntentVersion 与现有架构冲突时优先满足 IntentVersion
    - 在 review_metadata 中标注冲突和变更必要性
    - _Requirements: 2.2, 2.3, 2.4, 13.20_

  - [ ] 9.10 实现本地异步调度器 (Run Driver)
    - 实现 run/attempt 生命周期管理
    - 实现 phase 调度逻辑
    - 实现 artifact bus 串接
    - 实现异步任务队列
    - _Requirements: 15.6, 15.7, 27.1, 27.2_

  - [ ] 9.11 实现阶段流转协调
    - 实现 Architect -> ContractPreflight -> Architect Gate 流程
    - 实现 Tester -> Tester Gate 流程
    - 实现 Executor -> ImplementationPreflight -> ExecutorHarness -> Validator 流程
    - 实现 Validator 失败归因路由
    - 实现 Promotion 触发
    - 确保 Steward 是唯一可驱动状态流转的角色
    - _Requirements: 15.7, 15.8, 15.11, 15.12, 15.13_

  - [ ] 9.12 编写阶段流转 property tests (P0 必做)
    - **Property 33: Steward 控制面唯一性**
    - **Property 29: 阶段间路径传递**
    - **Validates: Requirements 13.8, 15.11, 15.12**

  - [ ] 9.13 实现高风险动作协议
    - 实现 plan -> auth_check -> validate -> dry_run -> apply -> health_check -> rollback_if_needed 流程
    - 实现副作用声明检查
    - 实现补偿计划验证
    - _Requirements: 16.1, 16.2, 16.3, 16.4, 16.5_

  - [ ]* 9.14 编写高风险动作 property tests
    - **Property 34: 高风险动作协议流程**
    - **Validates: Requirements 16.2**

  - [ ] 9.15 实现人类裁决与改向
    - 实现拒绝分类选择(implementation_change/spec_change/strategy_change/stop)
    - 实现基于分类的路由逻辑
    - 实现 IntentVersion 修订和新版本创建
    - _Requirements: 17.1, 17.2, 17.3, 17.4, 17.5, 17.6, 17.7, 17.8_

  - [ ]* 9.16 编写人类裁决 property tests
    - **Property 35: 拒绝分类路由**
    - **Validates: Requirements 17.4, 17.5, 17.6, 17.7, 17.8**

- [ ] 10. Milestone: 验证架构快照消费
  - 验证 Architect 在生成 ContractPack 前读取 CurrentArchitectureSnapshot
  - 验证 minimal_change 启发式策略生效
  - 验证冲突检测和 review_metadata 生成正确
  - 运行相关集成测试

- [ ] 11. 可靠性保障实现 (Python)
  - [ ] 11.1 实现断点恢复机制
    - 实现基于 PhaseJournal 的状态恢复
    - 实现基于 SideEffectMarker 的副作用去重
    - 实现基于 idempotency_key 的幂等性保障
    - 实现恢复策略判断(replay/skip/rollback/human handoff)
    - _Requirements: 21.1, 21.2, 21.3, 21.4, 21.5, 21.6_

  - [ ] 11.2 编写断点恢复 property tests (P0 必做)
    - **Property 39: 断点恢复幂等性**
    - **Validates: Requirements 21.2, 21.3**

  - [ ] 11.3 实现结构化日志与追溯
    - 实现 PhaseJournal 追加写入
    - 实现 artifact 引用链维护
    - 实现证据追溯能力
    - _Requirements: 20.1, 20.2, 20.3, 20.5, 20.6, 20.7, 27.10_

  - [ ] 11.4 编写日志追溯 property tests (P0 必做)
    - **Property 37: 结构化日志与追溯**
    - **Validates: Requirements 20.1, 20.2, 27.10**

  - [ ] 11.5 实现 Token 预算监控
    - 实现 token 消耗记录到 RunManifest
    - 实现超出预算时的警告和压缩触发
    - 实现 token 消耗记录到 PhaseJournal
    - _Requirements: 22.1, 22.2, 22.3, 22.4, 22.5, 22.6_

  - [ ]* 11.6 编写 Token 监控 property tests
    - **Property 40: Token 消耗监控与压缩触发**
    - **Validates: Requirements 22.4, 22.6**

- [ ] 12. 端到端集成与测试
  - [ ] 12.1 实现完整流程集成
    - 将所有组件串联起来
    - 实现从任务输入到 Promotion 完成的完整链路
    - 实现失败回退和重试逻辑
    - _Requirements: 所有 Requirements_

  - [ ] 12.2 编写端到端集成测试
    - 测试成功场景的完整流程
    - 测试各阶段失败和恢复场景
    - 测试 Gate 交互场景
    - 测试熔断和死信场景
    - _Requirements: 所有 Requirements_

  - [ ] 12.3 编写性能测试
    - 测试沙箱启动时间
    - 测试 token 消耗
    - 测试并发任务隔离性
    - _Requirements: 24.1, 24.2, 24.3_

- [ ] 13. Milestone: 最终验证
  - 确保所有 P0 property tests 通过
  - 确保端到端集成测试通过
  - 确保 Promotion 成功后生成架构快照
  - 确保 Architect 正确消费架构快照
  - 确保本地异步调度器正常工作
  - 运行完整回归测试

## Notes

- 任务标记 `*` 的为可选测试任务,可根据 MVP 进度决定是否实施
- **P0 必做 property tests (15 项)**: Property 7, 16, 19, 20, 21, 24, 25, 28, 30, 33, 37, 39, 43, 45, 46
- 每个 property test 必须引用设计文档中的 property 编号
- **所有组件使用纯 Python 实现,不引入 Go**
- **文件系统作为唯一数据总线,不引入 RPC/gRPC**
- **本地异步调度器负责 run/attempt 生命周期和 phase 调度**
- 所有 artifact 必须包含 sha256 校验值
- 所有状态变迁必须记录到 PhaseJournal
- 高风险副作用必须记录到 SideEffectMarker
- 达到重试上限后必须生成 DeadLetterSnapshot 并进入 HUMAN_INTERVENTION_REQUIRED 状态
- **Architect Gate 和 Tester Gate 是系统运行时的人类审批阶段,不是实现计划的验收 checkpoint**
- **HUMAN_INTERVENTION_REQUIRED 是失败/熔断终态,不是实现里程碑**
- **Promotion 成功后必须生成 CurrentArchitectureSnapshot 版本化快照**
- **Architect 必须消费 CurrentArchitectureSnapshot 作为增量设计启发**
