# LLM Industrial Code Generation — Baseline v0.1.1

大语言模型工业控制代码生成实验。
当前实施计划：[`docs/superpowers/plans/2026-08-12-portable-experiment-kernel.md`](docs/superpowers/plans/2026-08-12-portable-experiment-kernel.md)；长期研究路线：[`plan/llm_coding_experiment_plan_v1.md`](plan/llm_coding_experiment_plan_v1.md)；原始研究方案：[`plan/llm_coding_experiment_plan_v0.md`](plan/llm_coding_experiment_plan_v0.md)。
已冻结基线：**Phase 0 / Baseline v0.1**。Phase 0.5 / Baseline v0.1.1 已在不修改模型原始输出和历史基线指标的前提下，补齐任务契约、评测器测试、严格告警、ASan/UBSan 与可追溯运行记录。

## 架构

### 当前 Baseline v0.1.1

```
Natural Language Task (data/general_c/tasks.jsonl)
        ↓
src/generate.py ──→ vLLM (远程机, Qwen2.5-Coder-7B-Instruct, bitsandbytes 4bit)
        ↓
generated/<task_id>/code.c
        ↓
src/compile_c.py ──→ gcc (自动生成 harness, 编译)
        ↓
src/run_tests.py ──→ 逐测试用例比对 stdout
        ↓
src/evaluate.py ──→ results/results.csv + results/summary.json（冻结基线）
        │
        └── src/quality_c.py ──→ results/runs/<run_id>/
                    └── src/evaluate.py --quality-run-id
                            ──→ results/aggregates/<run_id>/
```

### 目标：可迁移实验内核

`ExperimentSpec` 是一次实验的声明式入口：它选择任务、领域规则、生成/评测/训练计划和逻辑 Target，但不写死主机、IP、用户目录或云厂商。实际连接信息由独立 deployment inventory 提供。

```mermaid
flowchart TD
    U[研究者编写 ExperimentSpec]
    U --> V[1. 校验实验配置]
    V --> T[加载 TaskSpec]
    V --> D[加载 DomainProfile]
    V --> C[检查各 Target 能力]
    C -->|能力不足| X[启动前失败<br/>不产生不完整实验]
    C -->|检查通过| O[Experiment Orchestrator]

    O --> G[2. 代码生成]
    subgraph GT["GenerationTarget：本机、远程推理服务器或云端"]
        G --> CA[Candidate<br/>源码、模型参数、提示词、种子]
    end

    CA --> E[3. 运行评价工具]
    subgraph ET["EvaluationTarget：本机、远程 Linux 或云端"]
        E --> E1[编译]
        E1 --> E2[功能测试]
        E2 --> E3[Sanitizer / Static / 领域 Oracle]
        E3 --> EV[ExecutionEvidence]
    end

    EV --> S[DomainProfile<br/>派生 SignalVector]
    S --> Q{是否启用训练?}
    Q -->|否| A[聚合指标]
    Q -->|是| W[RewardPolicy<br/>计算训练奖励]
    W --> L[4. 训练循环]

    subgraph TT["TrainingTarget：远程 GPU 或云 GPU"]
        L --> CK[Checkpoint]
    end

    CK --> H[5. 保留测试集独立推理]
    H --> G2[GenerationTarget]
    G2 --> E5[EvaluationTarget]
    E5 --> HE[Held-out Evidence]
    HE --> A
    A --> M[生成不可变 RunManifest]
    M --> R[发布实验结果]
```

```mermaid
classDiagram
    class ExperimentSpec {
        +experiment_id
        +domain_profile
        +task_release
        +generation_plan
        +evaluation_plan
        +training_plan
        +target_bindings
        +data_splits
    }
    class ExperimentOrchestrator {
        +validate()
        +prepareTargets()
        +generate()
        +evaluate()
        +train()
        +evaluateCheckpoint()
        +publish()
    }
    class TaskSpec
    class DomainProfile {
        <<interface>>
        +validateTask()
        +buildOracles()
        +deriveSignals()
        +metricPolicy()
    }
    class GeneralCProfile
    class SafeCProfile
    class IndustrialControlCProfile {
        <<future plugin>>
    }
    class ExecutionTarget {
        <<interface>>
        +capabilities()
        +prepare()
        +health()
    }
    class GenerationTarget
    class EvaluationTarget
    class TrainingTarget
    class CapabilityManifest
    class Candidate
    class ExecutionEvidence
    class SignalVector
    class RewardPolicy
    class TrainerAdapter
    class RunManifest

    ExperimentSpec --> ExperimentOrchestrator : 驱动
    ExperimentSpec --> TaskSpec : 选择
    ExperimentSpec --> DomainProfile : 选择
    ExperimentSpec --> ExecutionTarget : 绑定
    DomainProfile <|.. GeneralCProfile
    DomainProfile <|.. SafeCProfile
    DomainProfile <|.. IndustrialControlCProfile
    ExecutionTarget <|.. GenerationTarget
    ExecutionTarget <|.. EvaluationTarget
    ExecutionTarget <|.. TrainingTarget
    ExecutionTarget --> CapabilityManifest : 声明能力
    ExperimentOrchestrator --> Candidate : 生成
    Candidate --> ExecutionEvidence : 被评测
    DomainProfile --> SignalVector : 从证据派生
    ExecutionEvidence --> SignalVector
    SignalVector --> RewardPolicy : 可选训练输入
    RewardPolicy --> TrainerAdapter
    TrainerAdapter --> TrainingTarget
    ExperimentOrchestrator --> RunManifest : 发布
    ExecutionEvidence --> RunManifest : 固化
```

正式设计见 [`docs/superpowers/specs/2026-08-12-portable-experiment-kernel-design.md`](docs/superpowers/specs/2026-08-12-portable-experiment-kernel-design.md)，实施顺序见 [`docs/superpowers/plans/2026-08-12-portable-experiment-kernel.md`](docs/superpowers/plans/2026-08-12-portable-experiment-kernel.md)。SafeC 和未来工业控制 C 都作为 `DomainProfile` 复用这套内核。

可迁移实验内核的本地校验、迁移流程与当前 fail-closed 运行边界见 [`docs/experiment-kernel.md`](docs/experiment-kernel.md)。

## 环境

- **推理端**：远程机 `REMOTE_VLLM_HOST`（RTX 2080 Ti 11GB, tailscale），`vllm` conda 环境
  - 模型：`Qwen/Qwen2.5-Coder-7B-Instruct`（本地 `~/models/Qwen2.5-Coder-7B-Instruct`）
  - 量化：vLLM `bitsandbytes` 4-bit（`--quantization bitsandbytes --dtype float16`）
  - 服务：OpenAI 兼容 API，`http://REMOTE_VLLM_HOST:8000/v1`，模型名 `qwen2.5-coder-7b-instruct`
  - 采样：greedy（`temperature=0`），保证可复现
- **评测端**：本机（macOS），Apple Clang/`cc` + Python 3（PyYAML、requests）
- **默认 Python**：若存在则使用 `/Users/simon/miniforge3/bin/python`，否则使用 `python3`；可通过 `PYTHON_BIN=/path/to/python` 显式覆盖。

## 使用

`/Users/simon/CodingAgent` 是冻结 canonical workspace，`run_all.sh` 会在该目录拒绝执行。所有会执行模型代码或改写运行产物的命令都只能在不含敏感凭据的、可丢弃 worktree/完整副本中运行。

```bash
# 仅在 disposable worktree/copy：历史四步基线通道
./run_all.sh

# 仅在干净的 disposable worktree/copy：独立质量通道 + 不可变聚合
./run_all.sh --quality --run-id baseline_v0_1_1_r3

# 显式选择具备 PyYAML/requests 的解释器
PYTHON_BIN=/Users/simon/miniforge3/bin/python \
  ./run_all.sh --quality --run-id baseline_v0_1_1_r3

# 不访问远程模型的确定性测试
/Users/simon/miniforge3/bin/python -m unittest discover -s tests -v
```

默认模式保持 `generate → compile → run_tests → evaluate` 四步行为，所有额外参数会按原始 argv 边界传给 `generate.py`，并会改写当前副本的基线产物。质量模式不调用生成、基线编译或基线测试，只读取现有输入，创建 `results/runs/<run_id>/`，再发布 `results/aggregates/<run_id>/`；run ID 不得复用，且质量模式拒绝生成参数。

当前最终证据使用 run ID `baseline_v0_1_1_r3`。聚合目录内的 `inputs/baseline/` 保存本次实际读取的 24 份 baseline 输入原始字节，`provenance.json` 记录每份输入的 source path、snapshot path 与 SHA-256，因此源 worktree 后续重跑后仍可独立核验。旧 `baseline_v0_1_1` 与 `baseline_v0_1_1_r2` 仅作为历史运行保留，不作为最终证据。

配置：`configs/qwen25coder7b.yaml`（API 地址、采样参数、编译参数、超时）。

## 数据

`data/general_c/tasks.jsonl`：12 个简单 C 任务（JSONL），每个任务含：
- 自然语言需求 `description`、函数签名 `signature`
- `result_format`（printf 格式）、4~8 组测试用例 `tests`（`call` + `expected`，可选 `setup`）

## 指标（计划 §4.4）

| 指标 | 定义 | 当前结果 (2026-08-07) |
|---|---|---|
| Compile@1 | 编译成功任务数 / 总任务数 | 12/12 = 1.0000 |
| Functional@1 | 全部测试通过任务数 / 总任务数 | 12/12 = 1.0000 |
| TestPassRate | 通过测试用例数 / 总测试用例数 | 73/73 = 1.0000 |
| WarningFree@1 | **仅模型 `code.c`** 在固定 strict flags 下无告警任务数 / 质量任务数 | 12/12 = 1.0000 |
| SanitizerPass@1 | sanitizer 可用时，全部既有测试输入无报告且正常退出任务数 / sanitizer 任务数 | 12/12 = 1.0000 |

基线错误分类包括 `no_generation` / `compile_error` / `runtime_error` / `timeout` / `wrong_answer` / `unexpected_output` / `pass`；严格告警和 sanitizer finding 在独立通道保留，不改变 Compile@1。

## 目录结构

```
configs/         模型与 pipeline 配置
data/general_c/  Phase 0 普通 C 任务（JSONL）
prompts/         prompt 模板（zero-shot）
src/             generate / extract_code / compile_c / run_tests / evaluate
generated/       模型输出（raw.json / output.txt / code.c / harness.c / test_bin / compile.json）
results/         冻结基线汇总、runs/<run_id>/ 质量证据、aggregates/<run_id>/ 聚合证据
logs/            日志
```

## 备注

- 本机 macOS 系统代理（localhost:7897）会被 Python `getproxies()` 读取，`generate.py` 已通过
  `session.trust_env = False` 禁用，避免请求被错误转发。
- 远程机下载模型使用 hf-mirror.com 镜像 + `HF_HUB_DISABLE_XET=1`（直连 HF 与 xet 协议不可用）。
- 质量评估器不是完整安全沙箱。它只适用于固定、已审阅语料，并且必须在不含敏感凭据的 disposable workspace 中运行；进程组清理、资源限制、最小环境和临时工作目录不能提供文件系统或网络隔离。完整的 filesystem/network/container isolation 属于后续独立子项目。
- Immutable aggregate 的最终发布依赖操作系统原子 no-replace rename：macOS 使用 `renameatx_np(RENAME_EXCL)`，Linux 使用 `renameat2(RENAME_NOREPLACE)`；平台或 libc 不提供该原语时会明确失败关闭，不回退到可能覆盖目标的普通 rename。

## 下一步

先实现可迁移公共实验内核并通过 `general_c/v1` 冻结语义和 Target 迁移验收；随后执行 SafeC E0。工业控制 Baseline v0.2 的空间继续保留，届时以 `industrial_control_c/v1` profile 实现 trace schema、scan harness 和 3 个试点任务（状态保持、安全互锁、scan counter 时序），通过后才扩展规模。本阶段不对普通 C 模型输出做人工风格优化，也不引入完整 MISRA 合规门禁。
