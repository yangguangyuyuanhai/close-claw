# Design Document: AI 自动化开发控制系统

## Overview

AI 自动化开发控制系统是一个面向软件交付过程的 AI 原生开发控制系统。该系统通过单控制面(Steward)统一调度、多执行体隔离执行、契约与测试先行、机器裁决事实、人类裁决价值的方式,将 AI 从"代码生成器"升级为"可治理、可验证、可扩展的软件交付系统"。

### 核心设计理念

1. **单控制面,多执行体**: Steward 作为唯一控制面负责状态管理和阶段流转,Architect/Tester/Executor 作为专业执行体各司其职
2. **契约先于实现**: 先由 Architect 输出边界和契约,再由 Tester 生成验证链,最后由 Executor 在约束下实现
3. **双校验链防护**: 契约校验链验证"是否按设计实现",意图验收链验证"设计是否符合真实意图"
4. **隔离执行,证据优先**: 所有执行发生在隔离沙箱中,返回结构化证据而非简单的"完成了"
5. **人类前置把关**: 通过 Architect Gate 和 Tester Gate 让人类在契约和测试阶段介入,而非末端救火
6. **有限重试,死信兜底**: 每个回退链路都有最大重试次数,达到上限后进入人工介入状态

### 主链路

```
Human Input
    ↓
Steward (澄清 + IntentVersion 固化)
    ↓
Architect (生成 ContractPack)
    ↓
ContractPreflight (静态预检)
    ↓
Architect Gate (人工审批 + REPL 交互)
    ↓
Tester (生成 TestPack)
    ↓
Tester Gate (人工审批 + REPL 交互)
    ↓
Executor (生成 MergeCandidate)
    ↓
ImplementationPreflight (静态预检)
    ↓
ExecutorHarness (隔离执行 + 证据采集)
    ↓
Validator (契约校验 + 意图验收)
    ↓
Promotion (收敛到 CanonicalWorkspace)
    ↓
Complete
```


## Architecture

### 系统分层

系统采用三层架构:

1. **控制层 (Control Layer)**: Steward 作为唯一控制面,负责状态机管理、阶段流转、Gate 协调和高风险动作协议
2. **执行层 (Execution Layer)**: Architect、Tester、Executor 作为专业执行体,各自负责契约设计、测试生成和代码实现
3. **基础设施层 (Infrastructure Layer)**: RunWorkspace、ContextPack Builder、ExecutorHarness、Validator 提供持久化、上下文治理、隔离执行和裁决能力

### 核心组件交互

```mermaid
graph TB
    Human[Human] -->|输入任务| Steward
    Steward -->|生成 ContextPack| Architect
    Architect -->|ContractPack draft| ContractPreflight
    ContractPreflight -->|预检通过| ArchitectGate
    ArchitectGate -->|人工放行| Steward
    Steward -->|生成 ContextPack| Tester
    Tester -->|TestPack draft| TesterGate
    TesterGate -->|人工放行| Steward
    Steward -->|生成 ContextPack| Executor
    Executor -->|MergeCandidate| ImplementationPreflight
    ImplementationPreflight -->|预检通过| ExecutorHarness
    ExecutorHarness -->|ExecutionReport| Validator
    Validator -->|ValidatorReport| Steward
    Steward -->|验证通过| Promotion
    Promotion -->|PromotionReport| Steward
    
    ContractPreflight -.->|失败| Architect
    ImplementationPreflight -.->|失败| Executor
    Validator -.->|失败归因| Executor
    Validator -.->|失败归因| Tester
    Validator -.->|失败归因| Architect
    Promotion -.->|失败| Executor
```

### 状态机设计

任务状态机包含以下核心状态:

- `CLARIFYING`: 澄清必要变量
- `INTENT_CONFIRMED`: 意图已确认
- `ARCHITECTING`: 架构设计中
- `CONTRACT_PREFLIGHT`: 契约预检中
- `WAITING_FOR_HUMAN_APPROVAL`: 等待人工审批 (Architect Gate / Tester Gate)
- `TESTING`: 测试生成中
- `EXECUTING`: 代码实现中
- `IMPLEMENTATION_PREFLIGHT`: 实现预检中
- `SANDBOX_EXECUTING`: 沙箱执行中
- `VALIDATING`: 验证中
- `PROMOTING`: 推广中
- `COMPLETED`: 已完成
- `HUMAN_INTERVENTION_REQUIRED`: 需要人工介入
- `STOPPED_BY_HUMAN`: 人工终止


### 失败归因与路由策略

当验证失败时,Validator 必须执行四分类归因:

1. **implementation_defect**: 实现代码有问题 → 回传 Executor
2. **test_defect**: 测试设计有问题 → 回传 Tester (重新进入 Tester Gate)
3. **contract_defect**: 契约设计有问题 → 回传 Architect (重新进入 Architect Gate)
4. **ambiguous_or_environmental**: 无法确定或环境问题 → 进入 HUMAN_INTERVENTION_REQUIRED

特别地,当契约校验链通过但意图验收链 BLOCKER 失败时(双校验链冲突),系统默认判定为 contract_defect,强制回退到 Architect。

### 重试与熔断机制

每个可回退阶段维护独立的重试预算(建议默认值为 3):

- Architect ↔ ContractPreflight: 最多 3 次
- Architect Gate: 人工决策,无自动重试
- Tester Gate: 人工决策,无自动重试
- Executor ↔ ImplementationPreflight: 最多 3 次
- Executor ↔ Validator: 最多 3 次
- Promotion: 最多 3 次

达到重试上限后,系统触发循环中断器,生成 DeadLetterSnapshot,进入 HUMAN_INTERVENTION_REQUIRED 状态。

### 上下文预算治理

为避免超出 token 预算,系统为每个 Agent 生成预算受控的 ContextPack:

| Agent | Input Budget | Output Budget | 字段选择策略 |
|-------|-------------|---------------|-------------|
| Architect | 8K | 4K | IntentVersion 全文 + Current_Architecture_Snapshot 摘要 |
| Tester | 6K | 3K | IntentVersion 摘要 + ContractPack 全文 |
| Executor | 10K | 8K | IntentVersion 摘要 + ContractPack 摘要 + TestPack 全文 |
| Judge | 4K | 2K | IntentVersion 摘要 + Judge_Rubric_Checklist 全文 + ExecutionReport.evidence_summary |

当 artifact 超出预算时,ContextPack Builder 执行摘要压缩,但必须保留回溯到原始证据的引用链。


## Components and Interfaces

### Steward (控制面)

**职责**:
- 接收需求并识别缺失变量
- 发起澄清并生成/确认 IntentVersion
- 驱动阶段流转和状态机管理
- 在进入 Gate 前生成 GatekeeperBriefing
- 托管 Gate 的 REPL 会话和命令解析
- 触发高风险动作协议
- 维护重试预算和循环轨迹
- 作为唯一 CanonicalWorkspace 收敛者

**接口**:
```python
class Steward:
    def receive_task(self, task_input: str) -> RunManifest
    def clarify_intent(self, run_id: str) -> List[ClarificationQuestion]
    def confirm_intent(self, run_id: str, answers: Dict) -> IntentVersion
    def generate_gatekeeper_briefing(self, gate_name: str, attempt_no: int) -> GatekeeperBriefing
    def enter_gate(self, gate_name: str, attempt_no: int) -> GateSession
    def process_gate_command(self, session_id: str, command: str) -> GateCommandResult
    def approve_gate(self, session_id: str) -> GateDecision
    def reject_gate(self, session_id: str, reason: str) -> GateDecision
    def trigger_promotion(self, run_id: str, attempt_no: int) -> PromotionReport
    def handle_dead_letter(self, run_id: str) -> DeadLetterSnapshot
```

**约束**:
- 不直接编码
- 不替代 Architect/Tester/Executor 的专业职责
- 是唯一可以驱动阶段流转和发起 Promotion 的角色

---

### Architect (架构设计)

**职责**:
- 基于 IntentVersion 生成 ContractPack
- 在 Architect Gate 中解释设计取舍和风险
- 在 Gate 中响应人工追问
- 在 Gate 中原地修订 draft

**接口**:
```python
class Architect:
    def generate_contract(self, context_pack: ContextPack) -> ContractPack
    def provide_recommended_inquiries(self, draft: ContractPack) -> List[str]
    def answer_inquiry(self, question: str, draft: ContractPack) -> str
    def revise_draft(self, edit_request: str, draft: ContractPack) -> ContractPack
```

**输入**: ContextPack (包含 IntentVersion 全文 + Current_Architecture_Snapshot 摘要)

**输出**: ContractPack (包含 intent_version_id、接口约束、数据约束、结构边界、依赖要求、testing_strategy、declared_external_interactions、review_metadata、启动说明)

**约束**:
- 不直接实现代码
- 输出必须可被静态预检
- 采用 minimal_change 作为默认启发式策略,但不得高于 IntentVersion 的约束

---

### ContractPreflight (契约预检)

**职责**:
- 对 ContractPack 执行静态验证
- 检查 schema 完整性、接口一致性、依赖合法性

**接口**:
```python
class ContractPreflight:
    def validate_contract(self, contract_pack: ContractPack) -> PreflightResult
```

**输入**: ContractPack

**输出**: PreflightResult (包含 pass、failures、warnings)

**约束**:
- 只做静态分析
- 不检查尚未生成的实现代码
- 不替代后续实现级预检

---

### Architect Gate (架构审查门控)

**职责**:
- 作为 Steward 托管下的会话视图/处理器
- 展示 GatekeeperBriefing 和推荐追问
- 支持 REPL 交互循环
- 生成 GateDecision 供 Steward 处理

**接口**:
```python
class ArchitectGate:
    def enter(self, briefing: GatekeeperBriefing, draft: ContractPack) -> GateSession
    def process_question(self, session: GateSession, question: str) -> str
    def process_edit(self, session: GateSession, edit_request: str) -> ContractPack
    def show_diff(self, session: GateSession) -> str
    def generate_decision(self, session: GateSession, decision_type: str) -> GateDecision
```

**支持命令**: `/approve`, `/reject`, `/edit`, `/diff`, 自然语言追问

**约束**:
- Gate 不拥有独立状态推进权,所有状态流转由 Steward 驱动
- 未通过 Architect Gate 的契约不得流入 Tester
- Human 的修改必须保留原始 draft

---

### Tester (测试设计)

**职责**:
- 基于 IntentVersion、ContractPack 和 testing_strategy 生成 TestPack
- 生成契约测试和意图验收测试
- 在 Tester Gate 中解释覆盖边界和妥协

**接口**:
```python
class Tester:
    def generate_tests(self, context_pack: ContextPack) -> TestPack
    def provide_recommended_inquiries(self, draft: TestPack) -> List[str]
    def answer_inquiry(self, question: str, draft: TestPack) -> str
    def revise_draft(self, edit_request: str, draft: TestPack) -> TestPack
```

**输入**: ContextPack (包含 IntentVersion 摘要 + ContractPack 全文)

**输出**: TestPack (包含 Contract_Test_Pack + Intent_Judge_Pack)

**约束**:
- 契约测试使用传统可执行测试
- 意图验收测试使用 LLM-as-a-Judge 机制
- Judge Rubric 必须逐项 checklist,区分 BLOCKER 和 ADVISORY

---

### Tester Gate (测试审查门控)

**职责**:
- 作为 Steward 托管下的会话视图/处理器
- 展示 GatekeeperBriefing 和推荐追问
- 支持 REPL 交互循环
- 生成 GateDecision 供 Steward 处理

**接口**:
```python
class TesterGate:
    def enter(self, briefing: GatekeeperBriefing, draft: TestPack) -> GateSession
    def process_question(self, session: GateSession, question: str) -> str
    def process_edit(self, session: GateSession, edit_request: str) -> TestPack
    def show_diff(self, session: GateSession) -> str
    def generate_decision(self, session: GateSession, decision_type: str, attribution: Optional[str]) -> GateDecision
```

**支持命令**: `/approve`, `/reject`, `/edit`, `/diff`, 自然语言追问

**约束**:
- Gate 不拥有独立状态推进权,所有状态流转由 Steward 驱动
- 未通过 Tester Gate 的测试包不得流入 Executor
- reject 时需要指定归因(test_defect / contract_defect)

---

### Executor (代码实现)

**职责**:
- 基于 IntentVersion、ContractPack、TestPack 生成或修订实现代码
- 基于反馈迭代实现

**接口**:
```python
class Executor:
    def generate_implementation(self, context_pack: ContextPack) -> MergeCandidate
    def revise_implementation(self, feedback: ValidatorReport, context_pack: ContextPack) -> MergeCandidate
```

**输入**: ContextPack (包含 IntentVersion 摘要 + ContractPack 摘要 + TestPack 全文)

**输出**: MergeCandidate (包含 base_revision、base_tree_fingerprint、changed_files、change_summary、entry_point、run_command)

**约束**:
- 不直接写入 CanonicalWorkspace
- 不直接裁决测试结果

---

### ImplementationPreflight (实现预检)

**职责**:
- 对实现产物执行静态验证
- 检查 AST/语法、import/入口、目录结构

**接口**:
```python
class ImplementationPreflight:
    def validate_implementation(self, merge_candidate: MergeCandidate, contract_pack: ContractPack) -> PreflightResult
```

**输入**: MergeCandidate + ContractPack

**输出**: PreflightResult (包含 pass、failures、warnings)

**约束**:
- 只做静态检查
- 不替代沙箱运行和真实测试

---

### ExecutorHarness (执行沙箱)

**职责**:
- 在隔离环境中落地并执行 MergeCandidate
- 采集 stdout/stderr、API 响应样本、测试结果
- 对日志进行特征提取式浓缩

**接口**:
```python
class ExecutorHarness:
    def execute(self, merge_candidate: MergeCandidate, test_pack: TestPack, contract_pack: ContractPack) -> ExecutionReport
    def cleanup(self, sandbox_id: str) -> None
```

**输入**: MergeCandidate + TestPack + ContractPack

**输出**: ExecutionReport (包含 startup_success、health_check_pass、stdout_summary、stderr_summary、api_probe_samples、evidence_summary、artifact_index、cold_start_ms、cache_hit)

**约束**:
- 必须依据 ContractPack.declared_external_interactions 执行"默认断网 + 未声明外部调用阻断 + Mock/Stub 优先"
- 必须具备超时控制和进程组级终止能力
- 必须记录冷启动/热启动耗时和缓存策略

---

### Validator (验证器)

**职责**:
- 执行契约校验链
- 调用意图验收链
- 执行失败归因
- 汇总机器裁决结果

**接口**:
```python
class Validator:
    def validate(self, execution_report: ExecutionReport, test_pack: TestPack, context_pack: ContextPack) -> ValidatorReport
    def attribute_failure(self, execution_report: ExecutionReport, test_pack: TestPack) -> FailureAttribution
```

**输入**: ExecutionReport + TestPack + ContextPack (for Judge)

**输出**: ValidatorReport (包含 machine_gate_pass、failure_attribution、route_target、judge_confidence、judge_abstained、consistency_check_status、checklist_results、blocker_failures、advisory_flags、evidence_refs、suggested_rework、conflict_detected)

**约束**:
- 先执行契约校验链,再执行意图验收链
- 双校验链冲突时默认判定为 contract_defect
- Judge 低置信度/abstain/不一致时不触发自动路由

---

### Judge (LLM 裁决器)

**职责**:
- 基于 Judge Rubric Checklist 裁决意图是否达成

**接口**:
```python
class Judge:
    def judge(self, context_pack: ContextPack) -> JudgeResult
```

**输入**: ContextPack (包含 IntentVersion 摘要 + Judge_Rubric_Checklist 全文 + ExecutionReport.evidence_summary)

**输出**: JudgeResult (包含 score、machine_gate_pass、confidence、abstain、consistency_check_status、reasoning_summary、checklist_results、blocker_failures、advisory_flags、failed_intent_items、evidence_refs、suggested_rework)

**约束**:
- 逐项消费 Rubric Checklist
- 不对关键项进行补偿性放行
- 仅基于证据做裁决
- 输出稳定性信号

---

### Promotion (推广)

**职责**:
- 将验证通过的 MergeCandidate 收敛到 CanonicalWorkspace
- 执行基线校验、dry-run、冲突检查
- 处理 apply 后验证失败和回滚

**接口**:
```python
class Promotion:
    def promote(self, run_id: str, attempt_no: int, validator_report: ValidatorReport) -> PromotionReport
    def rollback(self, promotion_id: str) -> RollbackResult
```

**输入**: run_id + attempt_no + ValidatorReport (已验证通过的上下文)

**输出**: PromotionReport (包含 apply_success、baseline_check_pass、conflict_detected、dry_run_result、post_apply_validation、rollback_triggered、rollback_success、next_state、conflict_summary、side_effect_markers_ref)

**约束**:
- 只有 Steward 能发起 Promotion
- 必须消费"已验证通过"的上下文,不接受裸 MergeCandidate
- 未经验证通过的变更不得进入 CanonicalWorkspace
- apply 属于高风险动作,必须走强制协议
- 外部副作用按可逆性分级处理

---

### RunWorkspace (运行工作区)

**职责**:
- 为每次任务分配唯一 run_id
- 创建持久化工作目录
- 序列化各阶段工件
- 提供 artifact 追溯能力

**接口**:
```python
class RunWorkspace:
    def create_run(self) -> str  # 返回 run_id
    def create_attempt(self, run_id: str) -> int  # 返回 attempt_no
    def save_artifact(self, run_id: str, attempt_no: int, artifact_type: str, content: Any) -> str
    def load_artifact(self, run_id: str, attempt_no: int, artifact_type: str) -> Any
    def append_phase_journal(self, run_id: str, entry: PhaseJournalEntry) -> None
    def update_side_effect_markers(self, run_id: str, markers: List[SideEffectMarker]) -> None
```

**目录结构**:
```
.runs/run-{uuid}/
├── intent.md
├── intent_versions/
│   └── v-{n}.md
├── run_manifest.json
├── architecture_snapshots/
│   └── v-{n}.json
├── architecture_snapshot.json (可选)
├── attempts/{n}/
│   ├── contract_pack.generated.json
│   ├── contract_pack.json
│   ├── test_pack.generated.json
│   ├── test_pack.json
│   ├── merge_candidate/
│   ├── execution_report.json
│   ├── validator_report.json
│   ├── promotion_report.json
│   ├── gate_decisions/
│   │   ├── architect_gate.json
│   │   └── tester_gate.json
│   ├── gatekeeper_briefings/
│   │   ├── architect_gate.md
│   │   └── tester_gate.md
│   ├── gate_sessions/
│   │   ├── architect_gate.jsonl
│   │   └── tester_gate.jsonl
│   ├── context_packs/
│   └── artifacts/
├── dead_letter_snapshot.json
├── phase_journal.jsonl
└── side_effect_markers.json
```

---

### ContextPack Builder (上下文包构建器)

**职责**:
- 为不同 Agent 生成带 token 预算约束的输入上下文
- 执行字段选择、摘要压缩、片段摘录

**接口**:
```python
class ContextPackBuilder:
    def build_for_architect(self, run_id: str, attempt_no: int) -> ContextPack
    def build_for_tester(self, run_id: str, attempt_no: int) -> ContextPack
    def build_for_executor(self, run_id: str, attempt_no: int) -> ContextPack
    def build_for_judge(self, run_id: str, attempt_no: int) -> ContextPack
```

**输出**: ContextPack (包含 target_agent_role、token_budget、actual_token_count、artifact_refs、selected_fields、summary_blocks、excerpt_blocks、omitted_sections、traceback_refs)

**约束**:
- 不得默认透传全量 artifact
- 必须保留从摘要回溯到原始证据的引用链


## Data Models

### IntentVersion

不可变的意图版本记录。

```python
@dataclass
class IntentVersion:
    intent_version_id: str  # 格式: v-{timestamp}-{hash}
    task_goal: str
    success_criteria: List[str]
    key_constraints: List[str]
    explicit_non_goals: List[str]
    version_source: str  # "initial" | "human_revision" | "clarification_result"
    generated_at: datetime
    sha256: str
```

**存储位置**: `.runs/run-{uuid}/intent_versions/v-{n}.md`

**便捷入口**: `.runs/run-{uuid}/intent.md` (指向当前生效版本)

---

### ContractPack

契约包,定义接口、数据、边界等设计约束。

```python
@dataclass
class TestingStrategy:
    test_framework: str  # e.g., "pytest", "unittest"
    test_command: str  # e.g., "pytest tests/"
    test_dependencies: List[str]
    mock_strategy: str  # "mock_server" | "stub" | "fake_adapter"
    mock_config: Dict[str, Any]

@dataclass
class ContractPack:
    intent_version_id: str
    interface_constraints: Dict[str, Any]  # API 契约
    data_constraints: Dict[str, Any]  # 数据模型
    module_boundaries: Dict[str, Any]  # 模块边界
    dependency_requirements: List[str]
    testing_strategy: TestingStrategy
    declared_external_interactions: List[ExternalInteraction]
    startup_instructions: str
    review_metadata: ReviewMetadata
    generated_at: datetime
    sha256: str

@dataclass
class ReviewMetadata:
    key_design_decisions: List[str]
    main_tradeoffs: List[str]
    recommended_review_focus: List[str]
    conflict_with_existing_arch: Optional[str]
    change_necessity_explanation: Optional[str]
    new_modified_unchanged_markers: Dict[str, str]  # 标注新增/修改/保持不变

@dataclass
class ExternalInteraction:
    interaction_type: str  # "api_call" | "database_write" | "message_queue" | "cloud_config"
    target: str
    purpose: str
    mock_available: bool
```

**存储位置**: 
- 生成态: `.runs/run-{uuid}/attempts/{n}/contract_pack.generated.json`
- 放行态: `.runs/run-{uuid}/attempts/{n}/contract_pack.json`

---

### TestPack

测试包,包含契约测试和意图验收测试。

```python
@dataclass
class ContractTestPack:
    test_files: List[str]
    test_commands: List[str]
    health_check_rules: List[HealthCheckRule]
    expected_coverage: float

@dataclass
class IntentJudgePack:
    judge_rubric_checklist: List[RubricItem]
    evidence_collection_requirements: List[str]

@dataclass
class RubricItem:
    item_id: str
    description: str
    severity: str  # "BLOCKER" | "ADVISORY"
    validation_method: str

@dataclass
class TestPack:
    intent_version_id: str
    contract_test_pack: ContractTestPack
    intent_judge_pack: IntentJudgePack
    review_metadata: ReviewMetadata
    generated_at: datetime
    sha256: str
```

**存储位置**:
- 生成态: `.runs/run-{uuid}/attempts/{n}/test_pack.generated.json`
- 放行态: `.runs/run-{uuid}/attempts/{n}/test_pack.json`

---

### MergeCandidate

合并候选,包含待验证的代码变更。

```python
@dataclass
class MergeCandidate:
    intent_version_id: str
    base_revision: str  # Git commit hash
    base_tree_fingerprint: str  # 工作树指纹
    changed_files: List[ChangedFile]
    change_summary: str
    entry_point: str
    run_command: str
    contract_version_ref: str
    generated_at: datetime
    sha256: str

@dataclass
class ChangedFile:
    path: str
    operation: str  # "add" | "modify" | "delete"
    content: Optional[str]
    diff: Optional[str]
```

**存储位置**: `.runs/run-{uuid}/attempts/{n}/merge_candidate/`

---

### ExecutionReport

执行报告,包含沙箱执行的结构化证据。

```python
@dataclass
class EvidenceSummary:
    exception_types: List[str]
    stack_traces: List[str]
    exit_codes: List[int]
    probe_failures: List[str]
    startup_failures: List[str]
    error_fingerprints: Dict[str, int]  # 错误指纹 -> 出现次数
    key_error_contexts: List[str]  # 关键报错前后上下文

@dataclass
class ExecutionReport:
    attempt_no: int
    startup_success: bool
    health_check_pass: bool
    stdout_summary: str
    stderr_summary: str
    api_probe_samples: List[Dict[str, Any]]
    syntax_check_results: Dict[str, Any]
    basic_test_results: Dict[str, Any]
    evidence_summary: EvidenceSummary
    artifact_index: Dict[str, str]  # artifact_type -> file_path
    cold_start_ms: int
    cache_hit: bool
    generated_at: datetime
    sha256: str
```

**存储位置**: `.runs/run-{uuid}/attempts/{n}/execution_report.json`

---

### ValidatorReport

验证报告,包含机器裁决结果。

```python
@dataclass
class ChecklistResult:
    item_id: str
    passed: bool
    severity: str  # "BLOCKER" | "ADVISORY"
    evidence_refs: List[str]
    reasoning: str

@dataclass
class ValidatorReport:
    attempt_no: int
    machine_gate_pass: bool
    failure_attribution: Optional[str]  # "implementation_defect" | "test_defect" | "contract_defect" | "ambiguous_or_environmental"
    route_target: Optional[str]  # "executor" | "tester" | "architect" | "human"
    judge_confidence: float
    judge_abstained: bool
    consistency_check_status: str  # "consistent" | "inconsistent" | "not_checked"
    checklist_results: List[ChecklistResult]
    blocker_failures: List[str]
    advisory_flags: List[str]
    evidence_refs: List[str]
    suggested_rework: str
    conflict_detected: bool  # 双校验链冲突标记
    intent_version_id: str
    generated_at: datetime
    sha256: str
```

**存储位置**: `.runs/run-{uuid}/attempts/{n}/validator_report.json`

---

### PromotionReport

推广报告,包含变更收敛结果。

```python
@dataclass
class PromotionReport:
    attempt_no: int
    apply_success: bool
    baseline_check_pass: bool
    conflict_detected: bool
    dry_run_result: Dict[str, Any]
    post_apply_validation: Dict[str, Any]
    rollback_triggered: bool
    rollback_success: Optional[bool]
    next_state: str
    conflict_summary: Optional[str]
    side_effect_markers_ref: str
    generated_at: datetime
    sha256: str
```

**存储位置**: `.runs/run-{uuid}/attempts/{n}/promotion_report.json`

---

### GatekeeperBriefing

门控简报,用于人工审批前的标准化说明。

```python
@dataclass
class GatekeeperBriefing:
    gate_name: str
    attempt_no: int
    artifact_ref: str
    where_are_we: str  # 当前坐标
    what_is_this: str  # 工件定义
    what_to_check: List[str]  # 核对清单
    what_happens_next: str  # 下游影响
    recommended_inquiries: List[str]  # 推荐追问
    tradeoff_notes: List[str]  # 权衡说明
    risk_flags: List[str]  # 风险标记
    evidence_refs: List[str]
    generated_by: str
    generated_at: datetime
    sha256: str
```

**存储位置**: `.runs/run-{uuid}/attempts/{n}/gatekeeper_briefings/{gate_name}.md`

---

### GateSession

门控会话,承载人工审批期间的交互状态。

```python
@dataclass
class QuestionAnswer:
    question: str
    answer: str
    timestamp: datetime

@dataclass
class GateSession:
    gate_name: str
    attempt_no: int
    status: str  # "open" | "pending_edit" | "approved" | "rejected" | "exited"
    briefing_ref: str
    command_history: List[str]  # 完整命令历史
    question_answer_log: List[QuestionAnswer]
    pending_diff_ref: Optional[str]
    supported_commands: List[str]  # ["/approve", "/reject", "/edit", "/diff"]
    last_agent_response_ref: Optional[str]
    resolved_by: Optional[str]
    created_at: datetime
    updated_at: datetime
    sha256: str
```

**存储位置**: `.runs/run-{uuid}/attempts/{n}/gate_sessions/{gate_name}.json`

---

### GateDecision

门控决策,记录一次人工 Gate 的处理结果。

```python
@dataclass
class GateDecision:
    gate_name: str
    attempt_no: int
    decision: str  # "approve_as_is" | "edit_and_approve" | "reject_for_regen"
    route_target: Optional[str]  # "tester" | "architect" | None
    input_artifact_ref: str
    approved_artifact_ref: str
    review_notes: str
    reviewed_by: str
    decided_at: datetime
    sha256: str
```

**存储位置**: `.runs/run-{uuid}/attempts/{n}/gate_decisions/{gate_name}.json`

---

### ContextPack

上下文包,用于向 Agent 传递预算受控的输入。

```python
@dataclass
class SummaryBlock:
    section: str
    summary: str
    token_count: int

@dataclass
class ExcerptBlock:
    section: str
    excerpt: str
    line_range: Optional[Tuple[int, int]]
    token_count: int

@dataclass
class ContextPack:
    target_agent_role: str
    token_budget: int
    actual_token_count: int
    compression_ratio: float  # actual_token_count / original_token_count
    artifact_refs: List[str]
    selected_fields: Dict[str, Any]
    summary_blocks: List[SummaryBlock]
    excerpt_blocks: List[ExcerptBlock]
    omitted_sections: List[str]
    traceback_refs: Dict[str, str]  # section -> original_artifact_path
    generated_at: datetime
    sha256: str
```

**存储位置**: `.runs/run-{uuid}/attempts/{n}/context_packs/{agent_role}.json`

---

### RunManifest

运行清单,记录单次 run_id 的全局信息。

```python
@dataclass
class RunManifest:
    run_id: str
    current_attempt_no: int
    current_task_status: str
    current_intent_version_id: str
    canonical_workspace_id: str
    latest_successful_phase: Optional[str]
    last_dead_letter_summary: Optional[str]
    retry_budgets: Dict[str, int]  # phase -> remaining_retries
    total_token_consumption: Dict[str, int]  # agent_role -> total_tokens
    created_at: datetime
    updated_at: datetime
    sha256: str
```

**存储位置**: `.runs/run-{uuid}/run_manifest.json`

---

### PhaseJournal

阶段日志,记录状态变迁。

```python
@dataclass
class PhaseJournalEntry:
    phase_name: str
    attempt_no: int
    status: str  # "queued" | "in_progress" | "waiting_for_human_approval" | "approved_by_human" | "rejected_by_human" | "succeeded" | "failed" | "skipped" | "dead_lettered" | "stopped_by_human"
    input_artifact_refs: List[str]
    output_artifact_refs: List[str]
    intent_version_id: str
    idempotency_key: str
    failure_attribution: Optional[str]
    timestamp: datetime
```

**存储位置**: `.runs/run-{uuid}/phase_journal.jsonl` (追加写)

---

### SideEffectMarker

副作用标记,记录外部副作用。

```python
@dataclass
class SideEffectMarker:
    side_effect_id: str
    side_effect_type: str  # "api_call" | "database_write" | "message_queue" | "cloud_config" | "deployment"
    target_object: str
    side_effect_class: str  # "reversible" | "compensatable" | "idempotent_only" | "irreversible_manual"
    idempotency_key: str
    committed: bool
    commit_timestamp: Optional[datetime]
    compensation_plan_ref: Optional[str]
    rollback_status: Optional[str]  # "not_attempted" | "succeeded" | "failed" | "not_applicable"
    manual_intervention_required: bool
    attempt_no: int
    created_at: datetime
    sha256: str
```

**存储位置**: `.runs/run-{uuid}/side_effect_markers.json`

---

### DeadLetterSnapshot

死信快照,记录任务进入 HUMAN_INTERVENTION_REQUIRED 时的错误快照。

```python
@dataclass
class LoopTrace:
    phase: str
    attempt_no: int
    failure_reason: str
    timestamp: datetime

@dataclass
class DeadLetterSnapshot:
    run_id: str
    attempt_no: int
    current_phase: str
    retry_count: int
    loop_trace: List[LoopTrace]
    last_failure_reason: str
    key_log_summary: str
    recommended_intervention_point: str
    intent_version_id: str
    created_at: datetime
    sha256: str
```

**存储位置**: `.runs/run-{uuid}/dead_letter_snapshot.json`

---

### Current_Architecture_Snapshot

当前架构快照,用于增量设计启发。

```python
@dataclass
class ModuleBoundary:
    module_name: str
    responsibilities: List[str]
    dependencies: List[str]

@dataclass
class InterfaceDefinition:
    interface_name: str
    methods: List[Dict[str, Any]]
    contracts: List[str]

@dataclass
class CurrentArchitectureSnapshot:
    snapshot_version: str
    generated_by: str  # "promotion_success"
    module_boundaries: List[ModuleBoundary]
    interface_definitions: List[InterfaceDefinition]
    data_models: Dict[str, Any]
    dependency_graph: Dict[str, List[str]]
    directory_structure: Dict[str, Any]
    external_interactions: List[ExternalInteraction]
    generated_at: datetime
    sha256: str
```

**存储位置**: 
- 版本化: `.runs/run-{uuid}/architecture_snapshots/v-{n}.json`
- 当前指针 (可选): `.runs/run-{uuid}/architecture_snapshot.json`

**生成时机**: Promotion 成功后生成新版本


## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property Reflection

在从 acceptance criteria 提取 properties 前,我进行了冗余分析:

**合并的 properties**:
- 多个关于"创建唯一目录"的 criteria (13.1, 13.2) 可合并为一个关于目录唯一性的 property
- 多个关于"达到重试上限进入熔断"的 criteria (3.9, 8.7, 15.3) 可合并为一个关于熔断机制的 property
- 多个关于"artifact schema 完整性"的 criteria (13.17-32) 可合并为一个关于 schema 验证的 property
- 多个关于"网络隔离"的 criteria (9.2, 9.3, 18.5) 可合并为一个关于声明检查的 property
- 多个关于"Gate 审批流程"的 criteria (4.8, 4.9, 6.8, 6.9, 6.10) 可合并为关于 Gate 决策路由的 properties
- 多个关于"不可逆副作用处理"的 criteria (12.12, 16.6) 可合并为一个 property

**保留的独立 properties**:
- 意图版本不可变性 (1.8, 1.10) - 这是核心约束
- 双校验链冲突仲裁 (10.12) - 这是关键设计决策
- Steward 控制面唯一性 (15.11, 15.12) - 这是架构约束
- 环境复用条件 (9.16, 9.17) - 这是性能与安全的平衡
- Judge 稳定性约束 (11.9, 25.2) - 这是质量保障

经过 reflection,我将 80+ 个 criteria 精简为约 40 个独立且有价值的 properties。

---

### Property 1: 任务接收生成唯一 run_id

*For any* 自然语言任务输入,系统接收后必须生成唯一的 run_id 和有效的初始状态

**Validates: Requirements 1.1**

---

### Property 2: 缺失变量触发澄清

*For any* 缺失关键变量的任务输入,系统必须进入澄清状态而不是直接生成 IntentVersion

**Validates: Requirements 1.2, 1.4**

---

### Property 3: IntentVersion 不可变性

*For any* 已确认的 IntentVersion,后续修订必须创建新版本而不是覆盖旧版本,且旧版本内容保持不变

**Validates: Requirements 1.8, 1.10**

---

### Property 4: ContractPack 完整性

*For any* Architect 生成的 ContractPack,必须包含 intent_version_id、接口约束、数据约束、结构边界、依赖要求、testing_strategy、declared_external_interactions 和启动说明

**Validates: Requirements 2.6**

---

### Property 5: 冲突优先满足 IntentVersion

*For any* IntentVersion 与现有架构冲突的场景,Architect 必须优先满足 IntentVersion 且在 review_metadata 中记录冲突说明和变更必要性

**Validates: Requirements 2.4**

---

### Property 6: 契约预检失败回传

*For any* ContractPreflight 失败且未超过最大重试次数的场景,系统必须将失败快照回传给 Architect 且重试计数正确递增

**Validates: Requirements 3.8**

---

### Property 7: 熔断机制触发

*For any* 可回退阶段达到最大重试次数的场景,系统必须触发循环中断器、生成 DeadLetterSnapshot 并进入 HUMAN_INTERVENTION_REQUIRED 状态

**Validates: Requirements 3.9, 8.7, 15.3, 15.4, 19.5**

---

### Property 8: GatekeeperBriefing 四象限完整性

*For any* 生成的 GatekeeperBriefing,必须包含当前坐标(where_are_we)、工件定义(what_is_this)、核对清单(what_to_check)和下游影响(what_happens_next)四个象限

**Validates: Requirements 4.2**

---

### Property 9: Gate 审批生成决策记录

*For any* Human 执行 /approve 的 Gate,系统必须将放行版本落盘(contract_pack.json 或 test_pack.json)并生成包含决策、审批人和时间戳的 GateDecision

**Validates: Requirements 4.8, 6.8**

---

### Property 10: Gate 拒绝创建新 attempt

*For any* Human 执行 /reject 的 Gate,系统必须创建新的 attempt_no 并根据归因路由到正确的 Agent (Architect/Tester)

**Validates: Requirements 4.9, 6.9, 6.10**

---

### Property 11: TestPack 双包结构

*For any* Tester 生成的 TestPack,必须包含 Contract_Test_Pack 和 Intent_Judge_Pack 两部分

**Validates: Requirements 5.2**

---

### Property 12: Judge Rubric 逐项 checklist

*For any* Intent_Judge_Pack 中的 Judge_Rubric,必须将 IntentVersion 拆解为逐项 checklist 而不是笼统描述,且每项必须标记 BLOCKER 或 ADVISORY

**Validates: Requirements 5.7, 5.8**

---

### Property 13: MergeCandidate 基线完整性

*For any* Executor 生成的 MergeCandidate,必须携带 base_revision 和 base_tree_fingerprint

**Validates: Requirements 7.3**

---

### Property 14: Executor 不写入 CanonicalWorkspace

*For any* Executor 执行过程,不得直接修改 CanonicalWorkspace 的任何文件

**Validates: Requirements 7.5**

---

### Property 15: 实现预检失败回传

*For any* ImplementationPreflight 失败且未超过最大重试次数的场景,系统必须将失败快照回传给 Executor

**Validates: Requirements 8.6**

---

### Property 16: 网络隔离与声明检查

*For any* 未在 ContractPack.declared_external_interactions 中声明的外部出站流量,ExecutorHarness 必须阻断该调用

**Validates: Requirements 9.2, 9.3, 18.5**

---

### Property 17: 日志特征提取式浓缩

*For any* 超大日志,ExecutorHarness 必须执行特征提取式浓缩,优先保留异常栈、退出码、关键报错锚点、相邻上下文和同类错误指纹

**Validates: Requirements 9.10, 9.11, 29.2**

---

### Property 18: 环境复用条件

*For any* 依赖指纹未变化且基础运行时未变化且上次执行未被标记为环境污染的场景,ExecutorHarness 必须允许复用环境;否则必须强制全新构建

**Validates: Requirements 9.16, 9.17**

---

### Property 19: 验证执行顺序

*For any* Validator 执行,必须先执行契约校验链再执行意图验收链

**Validates: Requirements 10.1**

---

### Property 20: 失败四分类归因

*For any* 验证失败场景,Validator 必须执行四分类归因(implementation_defect / test_defect / contract_defect / ambiguous_or_environmental)并路由到正确目标

**Validates: Requirements 10.2, 10.3, 10.4, 10.5, 10.6**

---

### Property 21: 双校验链冲突仲裁

*For any* 契约校验链通过但意图验收链 BLOCKER 失败的场景,Validator 必须默认判定为 contract_defect 并在 ValidatorReport 中明确标注冲突情况和仲裁依据

**Validates: Requirements 10.12, 10.14**

---

### Property 22: Judge 逐项消费 Rubric

*For any* Judge 执行,必须逐项消费 Rubric_Checklist 并输出逐项判定结果,而不是根据整体印象打分

**Validates: Requirements 11.4**

---

### Property 23: BLOCKER 项不补偿放行

*For any* 被标记为 BLOCKER 的 checklist 项失败,Judge 不得用其他项得分进行补偿性放行

**Validates: Requirements 11.5**

---

### Property 24: Judge 稳定性约束

*For any* Judge 输出低置信度或 abstain 或重复评估不一致的场景,系统必须降级为 HUMAN_INTERVENTION_REQUIRED 或仅作为 Human 参考信号,不得触发自动 blocker 路由

**Validates: Requirements 11.9, 25.2**

---

### Property 25: Promotion 基线校验

*For any* Promotion 发起前,必须校验 base_revision 与 base_tree_fingerprint 是否仍匹配 CanonicalWorkspace;若不匹配且未超过重试次数则回传 Executor

**Validates: Requirements 12.2, 12.3, 23.5**

---

### Property 26: Promotion 流程完整性

*For any* 基线匹配的 Promotion,必须执行 dry_run_apply、冲突检查和最小回归验证

**Validates: Requirements 12.5**

---

### Property 27: 副作用分类与处理约束

*For any* Promotion 期间的外部副作用,必须分类为 reversible / compensatable / idempotent_only / irreversible_manual;对于 idempotent_only 或 irreversible_manual 类型,系统不得宣称自动回滚成功并必须进入 HUMAN_INTERVENTION_REQUIRED

**Validates: Requirements 12.10, 12.12, 16.6**

---

### Property 28: 目录唯一性与隔离

*For any* 任务,系统必须创建唯一的 run_id 目录;对于每次重试,必须创建唯一的 attempt_no 目录;同一 run_id 的不同 attempt 工件不得相互覆盖

**Validates: Requirements 13.1, 13.2, 13.3, 21.5**

---

### Property 46: Attempt 隔离强制性

*For any* 重新生成 ContractPack / TestPack / MergeCandidate / ValidatorReport / PromotionReport 的自动重试,必须先创建新的 attempt_no;不得在原 attempt 目录中原地覆盖任何已生成的工件

**Validates: Requirements 13.2, 13.3**

---

### Property 29: 阶段间路径传递

*For any* 阶段切换,系统必须通过 run_dir 和 attempt_no 路径传递上下文,而不是只通过内存对象

**Validates: Requirements 13.8**

---

### Property 30: Artifact Schema 完整性

*For any* 生成的 artifact (GateDecision / RunManifest / DeadLetterSnapshot / ExecutionReport / MergeCandidate / ValidatorReport / PromotionReport / SideEffectMarker / GatekeeperBriefing / GateSession / ContextPack),必须包含其 schema 定义的所有必需字段和 sha256 校验值

**Validates: Requirements 13.17-32**

---

### Property 31: ContextPack 预算约束

*For any* 生成的 ContextPack,必须遵守目标 Agent 的 token 预算;当 artifact 超出预算时必须执行压缩,但必须保留从摘要回溯到原始证据的引用链

**Validates: Requirements 14.1, 14.3, 14.4**

---

### Property 32: 证据优先压缩策略

*For any* 超出预算的上下文,系统必须优先丢弃低价值冗余日志而不是关键失败证据

**Validates: Requirements 14.6**

---

### Property 33: Steward 控制面唯一性

*For any* 阶段流转、Gate 进入/退出、高风险动作协议和 Promotion 发起,必须且只能由 Steward 驱动;Architect、Tester、Executor、Validator、Promotion 不得绕过 Steward 直接推进状态机

**Validates: Requirements 15.11, 15.12**

---

### Property 34: 高风险动作协议流程

*For any* 高风险动作(修改配置、删除文件、安装 Skill、主工作区 apply/merge、外部写入、部署、修改子代理配置),必须执行 plan -> auth_check -> validate -> dry_run -> apply -> health_check -> rollback_if_needed 流程

**Validates: Requirements 16.2**

---

### Property 35: 拒绝分类路由

*For any* Human 拒绝当前结果的场景,系统必须要求选择拒绝分类(implementation_change / spec_change / strategy_change / stop)并据此执行确定的状态转移和 IntentVersion 管理

**Validates: Requirements 17.4, 17.5, 17.6, 17.7, 17.8**

---

### Property 36: 进程树清理

*For any* ExecutorHarness 执行完成或超时,必须清理整个进程树而不是只清理父进程,且不得残留僵尸进程

**Validates: Requirements 19.1, 19.2, 28.3**

---

### Property 37: 结构化日志与追溯

*For any* 阶段执行,必须生成结构化日志并追加到 phase_journal.jsonl;执行证据必须可追溯到原始 artifact

**Validates: Requirements 20.1, 20.2, 27.10**

---

### Property 38: 死信完整记录

*For any* 进入 HUMAN_INTERVENTION_REQUIRED 状态的任务,必须保留完整的循环轨迹、错误快照和推荐介入点

**Validates: Requirements 20.4**

---

### Property 39: 断点恢复幂等性

*For any* 调度进程异常退出后的恢复,系统必须基于 PhaseJournal、idempotency_key 和 SideEffectMarker 安全恢复任务上下文;已提交的外部副作用不得重复执行

**Validates: Requirements 21.2, 21.3**

---

### Property 40: Token 消耗监控与压缩触发

*For any* 单次调用超出预算的场景,系统必须记录警告并触发 ContextPack 压缩;每个阶段的 token 消耗必须记录到 PhaseJournal 用于成本分析

**Validates: Requirements 22.4, 22.6**

---

### Property 41: 推广回滚可审计

*For any* Promotion 失败触发回滚的场景,代码/工作区层面的回滚操作必须可审计并记录到 PromotionReport

**Validates: Requirements 23.2**

---

### Property 42: 沙箱性能监控

*For any* ExecutorHarness 执行,必须记录 cold_start_ms、cache_hit 和实际启动耗时;标记为环境污染的沙箱不得被静默复用

**Validates: Requirements 24.1, 24.4**

---

### Property 43: 目录结构规范

*For any* 创建的 run 工作区,必须遵循规范的目录结构(intent.md / intent_versions / run_manifest.json / attempts / phase_journal.jsonl / side_effect_markers.json 等)

**Validates: Requirements 27.7**

---

### Property 44: 证据浓缩降级策略

*For any* 无法可靠浓缩的日志,系统必须升级为更高保真度的原始日志片段而不是机械截断中间部分

**Validates: Requirements 29.6**

---

### Property 45: Gate 会话终结条件

*For any* GateSession,只有收到显式终结命令(/approve 或 /reject)时才结束会话;普通问答和原地修改不得隐式结束 Gate

**Validates: Requirements 30.10, 30.11**


## Error Handling

### 错误分类

系统将错误分为以下几类:

1. **用户输入错误**: 无效的任务描述、缺失必要变量
   - 处理: 发起澄清,不进入下游
   
2. **契约设计错误**: ContractPack 不完整、不一致
   - 处理: ContractPreflight 阻断,回传 Architect,最多重试 3 次
   
3. **测试设计错误**: TestPack 覆盖不足、Rubric 不合理
   - 处理: 人工在 Tester Gate 拒绝,回传 Tester
   
4. **实现代码错误**: 语法错误、逻辑错误、测试失败
   - 处理: ImplementationPreflight 或 Validator 阻断,回传 Executor,最多重试 3 次
   
5. **环境错误**: 依赖缺失、网络问题、资源不足
   - 处理: 归因为 ambiguous_or_environmental,进入 HUMAN_INTERVENTION_REQUIRED
   
6. **基线漂移错误**: CanonicalWorkspace 在执行期间被外部修改
   - 处理: Promotion 检测到后回传 Executor 重新生成,最多重试 3 次
   
7. **副作用错误**: 外部系统调用失败、回滚失败
   - 处理: 根据 side_effect_class 决定是否自动补偿或进入人工介入

### 错误传播策略

1. **同步错误**: 在当前阶段立即捕获并处理
   - 例如: ContractPreflight 检测到 schema 错误
   
2. **异步错误**: 在后续阶段检测并归因
   - 例如: Validator 检测到契约测试失败,归因为 implementation_defect 或 contract_defect
   
3. **级联错误**: 一个错误导致多个下游失败
   - 处理: 在最早的失败点熔断,避免浪费资源

### 重试策略

每个可回退阶段维护独立的重试预算:

| 阶段 | 最大重试次数 | 重试条件 | 熔断后状态 |
|------|-------------|---------|-----------|
| Architect ↔ ContractPreflight | 3 | 预检失败 | HUMAN_INTERVENTION_REQUIRED |
| Executor ↔ ImplementationPreflight | 3 | 预检失败 | HUMAN_INTERVENTION_REQUIRED |
| Executor ↔ Validator | 3 | 验证失败且归因为 implementation_defect | HUMAN_INTERVENTION_REQUIRED |
| Tester ↔ Validator | 3 | 验证失败且归因为 test_defect | 重新进入 Tester Gate |
| Architect ↔ Validator | 3 | 验证失败且归因为 contract_defect | 重新进入 Architect Gate |
| Promotion | 3 | 基线漂移或 apply 失败 | HUMAN_INTERVENTION_REQUIRED |

重试计数在 RunManifest.retry_budgets 中维护,每次重试前递减,达到 0 时触发熔断。

### 熔断机制

当任一阶段达到最大重试次数时:

1. 系统生成 DeadLetterSnapshot,包含:
   - 循环轨迹(每次重试的阶段、attempt_no、失败原因、时间戳)
   - 最近失败原因
   - 关键日志摘要
   - 推荐介入点

2. 任务状态切换为 HUMAN_INTERVENTION_REQUIRED

3. 系统停止自动重试,等待人工介入

4. 人工可以:
   - 修改 IntentVersion 并重启
   - 直接修改 ContractPack/TestPack 并放行
   - 手动修复环境问题后恢复
   - 终止任务

### 副作用错误处理

根据 side_effect_class 采取不同策略:

1. **reversible**: 自动回滚,记录回滚结果
   - 例如: Git commit 可以 revert
   
2. **compensatable**: 执行预定义补偿动作,记录补偿结果
   - 例如: 创建资源后可以删除资源
   
3. **idempotent_only**: 记录、去重,不重复执行,但不宣称可回滚
   - 例如: 幂等的 API 调用
   
4. **irreversible_manual**: 记录、标记需要人工介入,不自动处理
   - 例如: 发送邮件、触发外部流程

对于 3 和 4,系统在 Promotion 失败后必须进入 HUMAN_INTERVENTION_REQUIRED,不得宣称自动回滚成功。

### 错误日志与追溯

所有错误必须:

1. 记录到 PhaseJournal,包含:
   - 阶段名称
   - attempt_no
   - 失败状态
   - failure_attribution
   - 时间戳

2. 生成结构化错误报告,包含:
   - 错误类型
   - 错误消息
   - 堆栈跟踪(如适用)
   - 相关 artifact 引用
   - 建议修复方案

3. 保留完整证据链,从错误现象追溯到根因

### 恢复策略

当调度进程异常退出后:

1. 系统读取 PhaseJournal 恢复任务状态

2. 检查 SideEffectMarker 确定哪些副作用已提交

3. 基于 PhaseJournal + SideEffectMarker + idempotency_key 判断恢复策略:
   - **replay**: 阶段未完成且无副作用,可安全重放
   - **skip**: 阶段已完成且副作用已提交,跳过该阶段
   - **rollback**: 阶段部分完成但状态不一致,需要回滚
   - **human handoff**: 无法确定安全恢复路径,进入 HUMAN_INTERVENTION_REQUIRED

4. 根据判定结果执行相应恢复动作

5. 已提交的外部副作用不得重复执行

6. 若无法安全恢复,进入 HUMAN_INTERVENTION_REQUIRED


## Testing Strategy

### 双重测试方法

系统采用 **Unit Testing** 和 **Property-Based Testing** 相结合的策略:

1. **Unit Tests**: 验证特定示例、边缘情况和错误条件
   - 用于测试具体的业务逻辑
   - 用于测试集成点
   - 用于测试已知的边缘情况

2. **Property Tests**: 验证跨所有输入的通用属性
   - 用于测试不变量
   - 用于测试状态转换的正确性
   - 用于测试数据完整性

两者互补,共同提供全面的测试覆盖。

### Property-Based Testing 配置

**测试框架**: Python Hypothesis

**配置要求**:
- 每个 property test 最少 100 次迭代
- 每个 test 必须引用设计文档中的 property
- 标签格式: `# Feature: ai-dev-control-system, Property {number}: {property_text}`

**示例**:
```python
from hypothesis import given, strategies as st
import hypothesis

# Feature: ai-dev-control-system, Property 1: 任务接收生成唯一 run_id
@given(task_input=st.text(min_size=1))
@hypothesis.settings(max_examples=100)
def test_task_reception_generates_unique_run_id(task_input):
    steward = Steward()
    run_manifest_1 = steward.receive_task(task_input)
    run_manifest_2 = steward.receive_task(task_input)
    
    assert run_manifest_1.run_id != run_manifest_2.run_id
    assert run_manifest_1.current_task_status == "CLARIFYING" or run_manifest_1.current_task_status == "INTENT_CONFIRMED"
```

### 测试覆盖范围

#### 1. 控制层测试 (Steward)

**Unit Tests**:
- 测试澄清问题生成
- 测试 IntentVersion 确认流程
- 测试 GatekeeperBriefing 生成
- 测试 Gate 命令解析
- 测试状态机转换的具体场景

**Property Tests**:
- Property 1: 任务接收生成唯一 run_id
- Property 2: 缺失变量触发澄清
- Property 7: 熔断机制触发
- Property 33: Steward 控制面唯一性

#### 2. 执行层测试 (Architect / Tester / Executor)

**Unit Tests**:
- 测试 Architect 生成特定类型的 ContractPack
- 测试 Tester 生成特定类型的 TestPack
- 测试 Executor 处理特定反馈的修订逻辑
- 测试 Gate 中的 REPL 交互

**Property Tests**:
- Property 3: IntentVersion 不可变性
- Property 4: ContractPack 完整性
- Property 5: 冲突优先满足 IntentVersion
- Property 11: TestPack 双包结构
- Property 12: Judge Rubric 逐项 checklist
- Property 13: MergeCandidate 基线完整性
- Property 14: Executor 不写入 CanonicalWorkspace

#### 3. 预检测试 (ContractPreflight / ImplementationPreflight)

**Unit Tests**:
- 测试特定 schema 错误的检测
- 测试特定语法错误的检测
- 测试依赖合法性检查

**Property Tests**:
- Property 6: 契约预检失败回传
- Property 15: 实现预检失败回传

#### 4. 沙箱执行测试 (ExecutorHarness)

**Unit Tests**:
- 测试特定超时场景
- 测试特定进程清理场景
- 测试特定网络阻断场景
- 测试日志浓缩的具体示例

**Property Tests**:
- Property 16: 网络隔离与声明检查
- Property 17: 日志特征提取式浓缩
- Property 18: 环境复用条件
- Property 36: 进程树清理
- Property 42: 沙箱性能监控

#### 5. 验证测试 (Validator / Judge)

**Unit Tests**:
- 测试特定失败场景的归因
- 测试特定 Judge Rubric 的评估
- 测试双校验链冲突的具体案例

**Property Tests**:
- Property 19: 验证执行顺序
- Property 20: 失败四分类归因
- Property 21: 双校验链冲突仲裁
- Property 22: Judge 逐项消费 Rubric
- Property 23: BLOCKER 项不补偿放行
- Property 24: Judge 稳定性约束

#### 6. 推广测试 (Promotion)

**Unit Tests**:
- 测试特定冲突场景的处理
- 测试特定回滚场景
- 测试特定副作用补偿场景

**Property Tests**:
- Property 25: Promotion 基线校验
- Property 26: Promotion 流程完整性
- Property 27: 副作用分类与处理约束
- Property 41: 推广回滚可审计

#### 7. 基础设施测试 (RunWorkspace / ContextPack Builder)

**Unit Tests**:
- 测试特定目录创建场景
- 测试特定 artifact 序列化/反序列化
- 测试特定 ContextPack 压缩场景

**Property Tests**:
- Property 28: 目录唯一性与隔离
- Property 29: 阶段间路径传递
- Property 30: Artifact Schema 完整性
- Property 31: ContextPack 预算约束
- Property 32: 证据优先压缩策略
- Property 43: 目录结构规范

#### 8. 可靠性测试

**Unit Tests**:
- 测试特定异常退出后的恢复场景
- 测试特定副作用去重场景
- 测试特定死信生成场景

**Property Tests**:
- Property 37: 结构化日志与追溯
- Property 38: 死信完整记录
- Property 39: 断点恢复幂等性
- Property 40: Token 消耗监控与压缩触发

#### 9. Gate 交互测试

**Unit Tests**:
- 测试特定 Gate 命令的处理
- 测试特定问答场景
- 测试特定原地修改场景

**Property Tests**:
- Property 8: GatekeeperBriefing 四象限完整性
- Property 9: Gate 审批生成决策记录
- Property 10: Gate 拒绝创建新 attempt
- Property 45: Gate 会话终结条件

#### 10. 高风险动作测试

**Unit Tests**:
- 测试特定高风险动作的协议流程
- 测试特定拒绝分类的路由

**Property Tests**:
- Property 34: 高风险动作协议流程
- Property 35: 拒绝分类路由

#### 11. 证据浓缩测试

**Unit Tests**:
- 测试特定类型日志的浓缩
- 测试特定降级场景

**Property Tests**:
- Property 44: 证据浓缩降级策略

### 测试数据生成策略

使用 Hypothesis 的 strategies 生成测试数据:

1. **IntentVersion**: 生成包含不同完整性的意图描述
2. **ContractPack**: 生成包含不同字段组合的契约
3. **TestPack**: 生成包含不同 Rubric 的测试包
4. **MergeCandidate**: 生成包含不同文件变更的候选
5. **ExecutionReport**: 生成包含不同证据的执行报告
6. **日志**: 生成包含不同错误模式的日志

### 集成测试

除了单元测试和 property 测试,还需要端到端集成测试:

1. **完整流程测试**: 从任务输入到 Promotion 完成的完整链路
2. **失败恢复测试**: 模拟各阶段失败并验证恢复逻辑
3. **Gate 交互测试**: 模拟人工审批的完整交互流程
4. **并发测试**: 验证多个任务并发执行时的隔离性
5. **性能测试**: 验证沙箱启动时间、token 消耗等性能指标

### 测试环境

1. **单元测试环境**: 使用 mock 和 stub 隔离依赖
2. **集成测试环境**: 使用真实的文件系统和进程管理
3. **沙箱测试环境**: 使用容器或虚拟环境隔离执行
4. **CI/CD 环境**: 在每次提交时自动运行所有测试

### 测试覆盖率目标

- **代码覆盖率**: 最低 80%
- **Property 覆盖率**: 所有 45 个 properties 都有对应的 property test
- **边缘情况覆盖率**: 所有已知边缘情况都有对应的 unit test
- **集成测试覆盖率**: 所有主链路和关键分支都有集成测试

### 测试维护策略

1. **测试与代码同步**: 每次修改代码时同步更新测试
2. **失败案例回归**: 每次发现 bug 后添加对应的回归测试
3. **Property 演进**: 随着需求变化更新 property 定义
4. **测试重构**: 定期重构测试代码以提高可维护性

---

## 总结

本设计文档定义了 AI 自动化开发控制系统的完整架构、组件接口、数据模型、正确性属性、错误处理和测试策略。

**核心设计亮点**:

1. **单控制面多执行体**: Steward 统一调度,专业组件各司其职
2. **契约先行**: 先设计后实现,先测试后执行
3. **双校验链**: 契约校验 + 意图验收,防止"测试回音壁"
4. **人类前置把关**: Architect Gate 和 Tester Gate 让人类在关键节点介入
5. **隔离执行**: 沙箱执行 + 证据采集 + 结构化裁决
6. **有限重试**: 每个阶段都有重试预算和熔断机制
7. **上下文治理**: ContextPack 控制 token 预算,避免超限
8. **可追溯性**: 所有工件持久化,所有决策可审计
9. **可恢复性**: 基于 PhaseJournal 和 SideEffectMarker 的断点恢复
10. **双重测试**: Unit Tests + Property Tests 提供全面覆盖

**MVP 范围**:

本设计聚焦于构建最小可闭环的 AI 开发执行链路,确保契约校验链和意图验收链同时存在,确保执行发生在隔离沙箱中,确保验证通过的变更可安全收敛到 canonical workspace,确保高风险动作不能绕过协议。

后续可扩展 Skill 治理、记忆沉淀、多代理并发等能力。

