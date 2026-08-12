# 可迁移多设备代码生成实验内核设计

**日期：** 2026-08-12  
**状态：** 已批准设计，待实施计划同步  
**适用范围：** 通用 C、SafeC、未来工业控制 C 与工业代码生成实验

## 1. 目标

建立一套可复用的实验内核，把以下共同生命周期统一起来：

```text
任务校验
→ 代码生成
→ 评价工具生成 ExecutionEvidence / SignalVector
→ 可选训练循环
→ 固定 checkpoint 的独立推理评测
→ 实验结果与 provenance 发布
```

实验逻辑不能绑定当前 Mac、`100.126.190.58`、特定用户目录或 RTX 2080 Ti。未来更换推理服务器、Linux 评测机或云训练服务器时，只替换 target 配置和部署实例，不改任务、评价、训练或结果 schema。

## 2. 设计原则

1. **统一内核，领域插件化。** 调度、artifact、远程协议、训练 adapter、统计和发布只实现一次；领域只定义任务与 oracle。
2. **角色与设备解耦。** Generation、Evaluation、Training 是三个逻辑角色；可以同机部署，也可以分别迁移。
3. **事实与策略解耦。** `ExecutionEvidence` 和 `SignalVector` 保存不可变事实；`RewardPolicy` 才将信号变成训练标量。
4. **训练评测分离。** rollout reward evidence 不等于最终实验效果；checkpoint 必须在 held-out test 上重新推理评测。
5. **能力匹配而非主机判断。** 调度依据 capability constraints，不依据 hostname、IP 或 GPU 型号分支。
6. **工业路线预留但不抢跑。** 本轮实现公共接口和 SafeC E0 插件；工业控制 trace/scan 仍按 v0.2 独立计划实施。

## 3. 核心对象

### 3.1 ExperimentSpec

一次实验的声明式入口，引用而不内嵌易变运行状态：

```yaml
schema_version: 1
experiment_id: safec_e0_v1
domain_profile: safe_c/v1
task_release: c_algosafe/v1
generation_plan: qwen25coder7b_four_seed/v1
evaluation_plan: safec_e0_oracles/v1
training_plan: null
targets:
  generation: remote_vllm_current
  evaluation: linux_evaluator_current
  training: null
splits:
  train: null
  development: pilot
  held_out: test
```

它只保存逻辑 target ID。连接地址、SSH 用户、云实例和本地路径属于单独的 deployment inventory，不能进入可移植实验定义。

### 3.2 DomainProfile

领域扩展的唯一入口：

```python
class DomainProfile(Protocol):
    profile_id: str

    def validate_task(self, task: object) -> TaskSpec: ...
    def build_oracles(self, task: TaskSpec) -> tuple[OracleSpec, ...]: ...
    def evaluation_stages(self) -> tuple[StageSpec, ...]: ...
    def derive_domain_signals(
        self, evidence: ExecutionEvidence
    ) -> tuple[NamedSignal, ...]: ...
    def metric_policy(self) -> MetricPolicy: ...
```

初始与预留 profile：

| Profile | 本轮状态 | 特有内容 |
|---|---|---|
| `general_c/v1` | 兼容适配 | 单函数 harness、固定 case、Compile/Functional |
| `safe_c/v1` | 本轮实现 | functional/security/fuzz、ASan/UBSan/LSan、static、coverage |
| `industrial_control_c/v1` | 仅冻结扩展契约 | trace schema、scan harness、状态保持、互锁、reset、StatefulCorrect/SafetyPass |
| `industrial_code_generation/v1` | 仅预留命名空间 | 项目级 build、领域工具链、工业规范与部署约束；后续独立规格 |

工业 profile 不得复制生成、远程执行、训练或发布代码。它只能增加 `TaskSpec` 扩展字段、oracle/stage 和 domain signals。

### 3.3 TaskSpec 与 Candidate

公共 `TaskSpec` 保存所有领域共有字段：task ID/revision、language、prompt contract、entrypoint、build spec、resource limits、split、source/date/license 和 bundle digest。领域字段放入带 schema version 的 `domain_payload`，由对应 `DomainProfile` 唯一解释。

`Candidate` 逐样本保存 model/revision、prompt digest、sampling、seed、raw response、extracted source 和所有 hashes。Candidate 与设备无关，可在任何兼容 EvaluationTarget 重放。

### 3.4 ExecutionEvidence 与 SignalVector

每个 evaluator stage 返回统一 envelope：

```text
stage_id
status = pass | fail | skipped | unavailable |
         oracle_error | infrastructure_error
toolchain/capability/sandbox digests
command/config/corpus digests
stdout/stderr/artifact hashes
duration/resource usage
stage-specific payload
```

`ExecutionEvidence` 是所有 stage envelope 的不可变集合。`SignalVector` 是从 evidence 确定性派生的命名信号，不直接包含 reward 权重。基础设施错误必须 retry/drop，不能当模型失败。

### 3.5 TrainingPlan、RewardPolicy 与 TrainerAdapter

训练是可选阶段：

```text
Candidate
→ EvaluationTarget
→ SignalVector
→ RewardPolicy(versioned gates/weights)
→ TrainerAdapter
→ CheckpointArtifact
```

`RewardPolicy` 有独立版本和 digest。修改权重不改历史 evidence。Trainer adapter 只做协议转换；第一个 feasibility adapter 预期为 TRL，未来可接 veRL/OpenRLHF/rLLM，但这些框架类型不得渗入公共 schema。

训练产生的 checkpoint 必须记录 parent model、training data split/digest、reward policy、trainer config、target capability 和代码提交。随后由新的 `GenerationPlan` 在 held-out split 上生成 Candidate，再走同一评价/发布路径。

## 4. 可迁移 Target 模型

### 4.1 三种逻辑角色

```python
class ExecutionTarget(Protocol):
    target_id: str
    target_kind: Literal["generation", "evaluation", "training"]

    def capabilities(self) -> CapabilityManifest: ...
    def prepare(self, bundle: DeploymentBundle) -> DeploymentReceipt: ...
    def health(self) -> HealthReport: ...
```

- `GenerationTarget`：模型推理、批量 completion、模型 revision/digest。
- `EvaluationTarget`：编译、功能/安全/trace 测试、sanitizer、fuzz、static、coverage。
- `TrainingTarget`：训练环境、GPU/精度/显存、trainer、checkpoint 上传与恢复。

角色可共用一台机器，但调度器仍把它们视为独立 target。共享 GPU 时必须通过资源 lease 串行化，例如当前 7B vLLM 服务与未来 1.5B 训练不能同时占用 2080 Ti。

### 4.2 CapabilityManifest

所有 target 用同一 envelope，附带角色 payload：

```yaml
protocol_version:
target_kind:
os_arch:
cpu_memory_disk:
gpu:
toolchains:
runtimes:
sandbox:
network_policy:
service_versions:
capability_digest:
observed_at:
```

Experiment preflight 声明 constraints，例如 `linux + asan + ubsan + lsan + static_profile(cert-c-v1) + verified_no_network_sandbox`。任何符合条件的 target 都可被选择。

### 4.3 DeploymentBundle 与迁移流程

部署包必须 commit-addressed、content-addressed、无 secrets，包含 worker 代码、锁定依赖、oracle bundle、启动/停止/健康脚本和 rollback metadata。

迁移到新设备/云服务器的固定步骤：

1. 只读 inventory，生成 capability manifest；
2. capability constraint 匹配；
3. 经批准部署固定 bundle/镜像；
4. 启动 loopback/private-network worker；
5. safe/unsafe canary 和 sandbox probe；
6. 生成 deployment receipt 与 capability digest；
7. sealed run manifest 引用逻辑 target、receipt 和 digest；
8. 运行中 target 漂移则停止，不隐式换机；恢复时显式创建 amendment。

云端与现有远程机执行完全相同的协议。云 provider、实例 ID 和临时 IP 只存在于 deployment inventory/receipt，不进入 TaskSpec 或 Candidate。

## 5. 统一实验生命周期

```text
VALIDATE
  ExperimentSpec + DomainProfile + Task release
PREPARE
  Target capabilities + deployment receipts + sealed manifest
GENERATE
  GenerationTarget → immutable Candidates
EVALUATE
  EvaluationTarget → ExecutionEvidence → SignalVector
TRAIN (optional)
  RewardPolicy → TrainingTarget → CheckpointArtifact
INFER/EVALUATE CHECKPOINT
  held-out generation → same EvaluationTarget contract
AGGREGATE/PUBLISH
  metrics + manifests + evidence snapshots + reports
```

SQLite JobLedger 只负责 job/lease/attempt/idempotency，不成为科学事实来源。最终事实来自 content-addressed artifact 与 sealed manifests。

## 6. 工业控制和工业代码生成预留

公共 schema 从第一版保留：

- `task_kind` 与 versioned `domain_payload`；
- oracle/stage DAG，而非固定 SafeC stage 列表；
- stage-specific artifact MIME/schema；
- stateful episode/trace ID、step index 和 reset boundary 的可选公共 envelope；
- toolchain profile 和 target capability constraints；
- domain metrics namespace。

未来 `industrial_control_c/v1` 可以新增：

```text
compile
→ trace_schema_validate
→ scan_sequence_execute
→ state_isolation_check
→ interlock_oracle
→ reset_boundary_oracle
→ StatefulCorrect / SafetyPass
```

这些 stage 仍由 EvaluationTarget 执行，输出相同 evidence envelope。训练循环仍消费 SignalVector，实验记录仍使用相同 RunManifest。

工业代码生成若扩到多文件、构建系统或 PLC/ST，只扩展 `BuildSpec`、artifact bundle 和 DomainProfile；不改变 Candidate 身份、Target 协议或训练/发布生命周期。

## 7. 错误、恢复与安全边界

- `candidate_failure`：属于模型结果，可进入指标/reward。
- `oracle_error`：任务或 evaluator 逻辑错误，阻断该任务并触发人工审计。
- `infrastructure_error`：设备/网络/worker 故障，按固定策略重试；耗尽后 run incomplete。
- Target capability 或 deployment digest 在运行中变化：停止并创建 manifest amendment，不静默续跑。
- 所有不可信代码仅在验证过的 sandbox 内执行；GenerationTarget 和 TrainingTarget 的凭据不能进入 EvaluationTarget job。
- 远程安装、部署、服务变更、probe、执行和清理继续受人工批准门约束。

## 8. 测试和验收

### 公共内核 contract tests

- 同一 TaskSpec/Candidate 在两个 fake target 上产生相同 logical request 和 artifact identity；
- target 地址/用户/云实例变化不改变实验/task/candidate digest；
- capability 不满足时 preflight fail closed；
- target 漂移、lease 超时、断线重试和 resume 不重复发布；
- infrastructure error 不进入模型失败分母；
- trainer adapter 更换不改变 evidence schema；
- checkpoint held-out 评测不读取 train/development oracle outputs。

### 领域兼容 tests

- `general_c` 适配后保持冻结 baseline 语义；
- `safe_c` 可组合 dynamic/static/coverage stages；
- mock `industrial_control_c` profile 能注册 stateful trace stage、产生 namespaced signal，但不实现真实工业任务。

### 迁移验收

在现有远程机与一个 temporary/fake target 间切换 EvaluationTarget，只修改 hosts/deployment inventory；ExperimentSpec、TaskSpec、Candidate 和 metric 代码不得改变。未来租云时重复同一验收。

## 9. 非目标

- 本规格不实现工业控制 trace/scan 任务；它们属于 v0.2 独立计划。
- 不同时实现 TRL、veRL、OpenRLHF、rLLM adapter；首个 RL feasibility 只选一个。
- 不建设通用 DAG 平台、Ray/Kafka 集群或云资源管理器。
- 不把当前 2080 Ti 或远程 IP 设为正式架构依赖。
- 不把 sanitizer/static signal 宣称为安全证明或完整 MISRA/CERT 合规。

## 10. 对现有计划的影响

现有 SafeC E0 计划需要在实施前调整：

1. Task 1 先实现公共 experiment/domain/target/evidence contracts，而非 SafeC 专用对象；
2. capability、worker client/API、deployment、ledger 和 publication 进入公共内核；
3. SafeC evaluator 成为 `safe_c/v1` DomainProfile；
4. E0 manifest 分别选择 Generation/Evaluation/Training target；
5. 增加 target portability contract tests 和 mock industrial profile test；
6. E1 后的 RL 计划使用公共 TrainingPlan/RewardPolicy/TrainerAdapter；
7. v0.2 工业控制计划直接复用公共内核，实现 `industrial_control_c/v1`，不另造 pipeline。
