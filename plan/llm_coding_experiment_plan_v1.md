# 大语言模型工业控制代码生成实验计划 v1

本文件是实验的**权威执行路线图**。原始研究方案及 v0 路线图继续保留，见
[`llm_coding_experiment_plan_v0.md`](llm_coding_experiment_plan_v0.md)；本路线图的详细设计依据见
[`docs/superpowers/specs/2026-08-09-benchmark-v1-roadmap-design.md`](../docs/superpowers/specs/2026-08-09-benchmark-v1-roadmap-design.md)。

## 设计原则

- 冻结 v0.1 的任务、prompt、原始模型响应、提取/生成代码及历史指标产物，后续工作不得改写该基线。任何重跑必须使用新的 run ID，且绝不覆盖冻结产物。
- 首次尝试结果、质量/安全结果与修复后结果必须分开保存、分开报告，彼此不得覆盖。
- 继续使用既有的 Compile@1、Functional@1 与 TestPassRate 定义。
- 严格告警、sanitizer 与控制安全验证是相互独立的评测通道。
- 在扩展至 30 个任务前，先完成 trace harness。
- MISRA-C 不是 Phase 0.5 的准入门槛。

## 里程碑

| 版本 | 范围 | 退出标准 |
|---|---|---|
| v0.1（完成） | 12 个通用 C 任务及完整 pipeline。 | 12/12 编译通过、12/12 功能通过、73/73 测试通过。 |
| v0.1.1（完成） | evaluator 单元测试、任务契约、严格告警、ASan/UBSan、运行元数据。 | 基线结果不变；不安全 fixture 能被检出；结果可追溯。 |
| v0.2 | trace schema、scan harness、3 个工业控制试点。 | 状态隔离；可按 scan 比较；互锁、N-1 和 reset 边界可测试。 |
| v0.3 | 30 个 IndustrialControlBench-C 任务。 | 10 个 Basic、10 个 Industrial、10 个 Temporal-Like 任务均已验证。 |
| v0.4 | 30 个等价 ST 任务及配对分析。 | 共享语义 ID 与 traces；后端错误单独分类。 |
| v0.5 | 定时器、边沿与真实 scan 时序语义。 | TemporalPass@1 可复现，并具备错误分类体系。 |
| v0.6 | 编译、测试与安全反馈驱动的修复。 | 首次尝试与修复后指标分开统计。 |
| v1.0 | 完整 C/ST benchmark、prompt 对比与研究报告。 | 所有结果表均可由版本化产物重新构建。 |

## 指标体系

| 类别 | 指标 |
|---|---|
| 基线 | Compile@1、Functional@1、TestPassRate |
| 质量 | WarningFree@1、SanitizerPass@1 |
| 工业控制 | StatefulCorrect@1、SafetyPass@1 |
| 时序 | TemporalPass@1 |
| 修复 | Repair Success Rate、Repair Iterations |

## 当前工作边界

**v0.1.1 已完成。** 下一项工作是为 v0.2 单独制定实施计划，再依次实现 trace schema、scan harness 和 3 个工业控制试点；不在基础设施验证前批量扩题，也不把普通 C 代码风格优化或完整 MISRA 合规作为前置条件。

v0.1.1 的质量评估器只面向固定、已审阅语料，并要求在不含敏感凭据的 disposable workspace 中运行。现有资源限制、最小环境、临时目录和进程组清理不是完整安全沙箱；filesystem/network/container isolation 留给后续独立子项目。

v0.1.1 的最终可复现证据使用 run ID `baseline_v0_1_1_r3`。其 immutable aggregate 自包含本次评估实际读取的 baseline 输入快照，并以平台原子 no-replace rename 发布；旧 `baseline_v0_1_1` 与 `baseline_v0_1_1_r2` 只作为历史运行保留。
