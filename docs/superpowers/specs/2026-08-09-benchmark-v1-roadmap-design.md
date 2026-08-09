# LLM 工业控制代码生成 Benchmark v1 路线设计

## 1. 目的

本文定义 Phase 0 通用 C 基线完成后的修订路线。新路线在工业控制主线前增加范围受控的 Phase 0.5，用于提高评测器可信度并补充 C 代码安全评价，然后继续研究工业控制推理、C/ST 语言差距、PLC 时序语义以及反馈引导修复。

本次调整的原则是：补齐足以信任实验结果的安全与评测能力，但不把项目变成通用 C 编码规范工程。

## 2. 当前基线

Baseline v0.1 已完成，并作为历史基线冻结：

- Qwen2.5-Coder-7B-Instruct 已通过现有 vLLM 服务进行确定性推理；
- 12 个普通 C 任务已有完整生成、编译和功能测试产物；
- 已记录 Compile@1 = 12/12、Functional@1 = 12/12、TestPassRate = 73/73；
- 模型原始输出属于实验原始证据，不允许人工修改。

当前 100% 结果只证明模型通过了已有样例，不能证明代码没有未定义行为，也不能证明代码在契约外输入下健壮或符合工业编码规范。

## 3. 已确认的设计决策

### 3.1 保留原始计划

`plan/llm_coding_experiment_plan_v0.md` 保持不变，继续代表最初研究方案。另建 `plan/llm_coding_experiment_plan_v1.md` 作为后续执行的权威路线图；`HANDOVER.md` 同时保留 v0 链接，并明确 v1 为当前版本。

### 3.2 冻结 Baseline v0.1

现有任务、Prompt、模型输出、原始响应和指标作为可复现基线保留。后续发现的安全问题写入新的评价结果，不回写或改写历史 Compile@1、Functional@1。

### 3.3 生成与评价分离

同一份不可变的生成代码进入彼此独立的评价通道：

1. **基线编译通道**：保持当前编译配置和 Compile@1 定义；
2. **功能测试通道**：保持样例测试以及 Functional@1、TestPassRate 定义；
3. **代码质量通道**：记录严格警告，但不把警告转换成基线编译失败；
4. **动态安全通道**：运行 sanitizer 插桩程序，记录运行期安全问题；
5. **控制安全通道**：在 scan trace 上检查禁止状态和任务安全属性。

这样可以提高评价强度，同时避免严格工具悄悄改变历史指标的含义。

### 3.4 先建 Trace 基础设施，再批量造题

原计划先制作 30 道工业控制题，再建立 Input Trace Testing，存在数据格式和 harness 返工风险。v1 调整为：

1. 定义工业任务与 trace 数据契约；
2. 实现并验证 scan trace harness；
3. 用 3 个代表性任务验证数据契约和评价流程；
4. 再扩展到 30 个任务。

3 个试点分别覆盖状态保持、安全互锁和基于 scan counter 的伪时序。

### 3.5 暂不以 MISRA-C 为门槛

Phase 0.5 不要求完整 MISRA-C 合规、认证级编码规范评分或大规模 lint 规则调优。它们可以作为后续独立实验；当前只处理会影响测量可信度的常见 C 风险和评测器正确性。

## 4. 范围

### 4.1 本轮包含

- 为关键 Python 评测逻辑建立自动化测试；
- 独立收集严格编译警告；
- 在本机编译器支持范围内运行 AddressSanitizer 和 UndefinedBehaviorSanitizer；
- 明确输入范围、指针有效性、整数范围和溢出假设；
- 定义适用于工业控制的 trace 数据结构；
- 生成 scan-cycle harness 并比较逐周期输出；
- 每个 scan 独立检查安全属性；
- 扩展指标与错误分类，同时保持历史指标定义；
- C 和 ST 任务共享语义 ID 与 trace fixture。

### 4.2 Phase 0.5 不包含

- 人工修复或美化模型生成的 C 代码；
- 更换模型或采样配置；
- 用更强 Prompt 隐藏基线缺陷；
- 把 MISRA-C 认证作为阶段验收要求；
- 实现 ST 编译后端；
- 引入真实 PLC Timer、厂商专有运行时或形式化验证。

这些内容属于后续阶段或单独的受控实验。

## 5. 评价架构

同一生成产物通过多个互不覆盖的评价器：

```text
Task + Prompt + Model Configuration
                |
                v
       Immutable Generated C
          /      |      \
         v       v       v
 Baseline C   Strict C   Sanitized C
   compile     analysis    runtime
         \       |       /
          \      |      /
           v     v     v
       Versioned result records
                |
                v
      Aggregate metrics by lane
```

对工业控制任务，功能通道按输入轨迹逐次调用生成的 `plc_scan`，同一条 trace 内保存状态，不同 trace 之间重新初始化状态。每个周期同时检查预期输出和安全属性。

## 6. 组件与文件边界

实现继续采用当前的小脚本结构，但明确以下职责：

- `src/compile_c.py`：只负责历史兼容的基线编译；
- `src/quality_c.py`：负责严格警告、sanitizer 编译与独立结果记录；
- `src/task_schema.py`：负责普通 C 与工业 trace 任务的结构和契约验证；
- `src/trace_harness.py`：只负责把工业任务和 trace 转换为 C harness；
- `src/run_trace_tests.py`：执行 trace binary，解析逐周期输出并检查安全属性；
- `src/evaluate.py`：聚合各评价通道结果，不从功能通过推断安全通过；
- `tests/`：保存不依赖远程模型的确定性单元测试与 fixture；
- `data/industrial_c/`：保存 3 个试点以及后续 30 个 C 工业任务；
- `data/industrial_st/`：保存与 C 任务共享语义 ID 和 trace 的 ST 版本；
- `results/runs/<run_id>/`：按运行保存元数据和评价结果，避免覆盖冻结基线；
- `plan/llm_coding_experiment_plan_v1.md`：保存用户可直接跟踪的修订路线图。

若实现时发现某个文件职责过重，只允许按上述职责拆分，不进行无关重构。

## 7. 数据契约

### 7.1 普通 C 任务

每个普通 C 任务必须明确：

- 标量有效范围；
- 数组长度能否为 0、能否为负数；
- 指针有效性和可访问元素数量；
- 中间值、累加值与返回值是否保证不溢出；
- 非法输入的规定行为，或明确声明非法输入不在任务域内。

冻结的 v0.1 数据不修改。若对契约进行审计和澄清，应产生新的任务集版本；使用新任务集重新生成属于新的实验运行。

### 7.2 工业控制 Trace 任务

每个工业任务必须包含：

- C/ST 共享的稳定语义任务 ID；
- 类别和难度；
- 状态声明及初始状态；
- 带类型的输入和输出；
- scan-cycle 需求及更新优先级；
- 一条或多条命名 trace，内含有序输入和预期输出；
- 每个 scan 都要检查的安全属性；
- 输入假设和非法输入策略；
- Phase 1 中以 scan 次数表示的伪时序参数。

预期输出与安全属性必须分开记录。即使 nominal 输出比对成功，只要违反全局安全不变量，仍然必须保留安全失败结果。

## 8. 指标

### 8.1 保留指标

- **Compile@1**：基线编译成功任务数 / 尝试任务数；
- **Functional@1**：通过全部指定功能测试的任务数 / 尝试任务数；
- **TestPassRate**：通过功能用例数 / 已执行功能用例数。

### 8.2 新增指标

- **WarningFree@1**：在固定严格警告配置下无警告任务数 / 尝试任务数；
- **SanitizerPass@1**：全部安全测试输入运行完毕且没有 sanitizer 报告或异常退出的任务数 / 尝试任务数；
- **StatefulCorrect@1**：通过全部状态相关 trace 断言的工业任务数 / 尝试工业任务数；
- **SafetyPass@1**：所有 scan 均满足全部安全属性的工业任务数 / 尝试工业任务数；
- **TemporalPass@1**：通过全部时序 trace 断言的任务数 / 尝试时序任务数。

所有指标必须同时保存分子、分母、工具链配置、任务集版本、Prompt 版本、模型配置和 run ID。

## 9. 错误分类

v1 不再把所有失败折叠为 `wrong_answer`，而是保留以下层次：

- no generation；
- extraction error；
- baseline compile error；
- strict warning finding；
- sanitizer finding；
- runtime error；
- timeout；
- functional mismatch；
- state-transition error；
- safety-property violation；
- temporal error；
- ST syntax/type error；
- PLC scan-semantics error；
- repair exhausted。

同一任务可以同时携带多个评价通道的 finding。即使任务已发生功能错误，也不能丢弃次级安全问题。

## 10. 修订阶段与验收门

### Baseline v0.1：冻结普通 C Pipeline

状态：已完成。

证据为现有 12 个任务、生成产物和 12/12/73 结果。任何重新执行都必须使用新的 run ID，不覆盖历史记录。

### Baseline v0.1.1：Phase 0.5 评测器与 C 安全门禁

交付物：

- 代码提取、任务验证、指标聚合、超时分类和安全结果解析测试；
- 严格警告配置和独立 warning 记录；
- sanitizer 编译、运行和独立结果记录；
- 普通 C 任务契约审计规则；
- 可复现的运行元数据。

退出条件：

- 基线通道可以复现冻结指标；
- 严格警告不改变 Compile@1；
- 人为构造的不安全 fixture 能被 sanitizer 发现并正确分类；
- 评测器测试覆盖通过、功能不匹配、编译失败、运行错误、超时和安全失败；
- 结果能定位任务集、Prompt、模型、编译参数和 run ID；
- 所有评价器都不修改模型原始输出。

### Baseline v0.2：Trace 框架与 3 题试点

交付物：

- 可验证的工业 trace schema；
- scan-cycle harness；
- trace 输出与安全属性评价；
- 状态保持、正反转互锁、延迟启动 3 个试点任务。

退出条件：

- 同一 trace 内状态正确保存，不同 trace 之间不会泄漏状态；
- 每个 scan 的预期输出都被检查；
- 正反转同时输出能被独立识别为安全失败；
- counter 时序明确覆盖 `N-1`、`N` 和复位边界；
- 格式错误的 trace 在生成前被拒绝。

### Baseline v0.3：30 题 IndustrialControlBench-C

交付物：

- 10 个 Basic Control 任务；
- 10 个 Industrial Logic 任务；
- 10 个 Temporal-Like 任务；
- 完整 Prompt、生成、编译、trace、质量、安全和汇总结果。

退出条件：

- 30 个任务全部通过 schema 和契约验证；
- 每题按适用性包含正常、边界、复位/故障和安全相关 trace；
- 每个指标有明确分母和分类汇总；
- 使用已提交配置和版本化数据可以复现实验。

### Baseline v0.4：等价 C/ST Benchmark

交付物：

- 30 个与 C 任务共享语义 ID 和 trace 的 ST 任务；
- ST 编译/运行后端；
- 成对 C/ST 结果；
- Language Gap 与 Control Reasoning Gap 分析。

退出条件：

- C 和 ST 版本使用相同语义需求和 trace；
- 后端错误与功能、安全错误分开分类；
- 按类别报告 C 正确/ST 错误、C 错误/ST 错误的任务数。

### Baseline v0.5：真实 PLC 时序语义

交付物：

- IEC 61131-3 Timer 和 edge-trigger 任务；
- 明确的 scan 顺序和 Timer 语义；
- 时序属性与边界 trace。

退出条件：

- Timer、边沿和 scan 顺序错误具有独立分类；
- 时序指标与普通功能指标分开；
- 任务语义不依赖未记录的厂商行为。

### Baseline v0.6：反馈引导修复

交付物：

- 不修复的原始基线；
- compiler-guided repair 实验；
- test/safety-feedback repair 实验；
- 有最大轮数的完整修复历史。

退出条件：

- 每次修复都保存原始输出、反馈、修订输出和结果；
- Repair Success Rate 和 Repair Iterations 不覆盖 first-attempt 指标；
- 所有对比策略使用相同任务和停止条件。

### Baseline v1.0：完整研究基线

交付物：

- 版本化 C/ST Benchmark 和自动评价；
- 功能、质量、安全、状态和时序指标；
- 固定模型设置下的多 Prompt 策略对比；
- 完整错误分类和配对分析；
- 针对部分安全关键任务的形式化属性评价；
- 可复现实验包和研究报告。

退出条件：

- 每张结果表都能由记录的产物和配置重新生成；
- first-attempt 与 repaired performance 永不混算；
- 结论能够区分通用编码、工业推理、PLC 语言、时序语义和安全失败。

## 11. 测试策略

评测器代码采用测试先行。单元测试尽量使用小型确定性 fixture，不依赖远程模型服务。

必须具备以下 fixture：

- 合法与非法任务记录；
- 可编译和故意不可编译的 C 代码；
- 正确与错误的功能输出；
- 确定性超时程序；
- 能被 sanitizer 识别的未定义行为程序；
- 正确状态保持、跨 trace 状态泄漏、互锁违反和 Timer 差一错误程序。

远程生成属于集成步骤，不是运行评测器单元测试的前置条件。

## 12. 可复现性与证据

每次实验运行必须记录：

- run ID 和时间；
- Git commit；
- 任务集和 Prompt 标识；
- 模型与采样配置；
- 各评价通道的编译器身份和参数；
- 解释 sanitizer 行为所需的操作系统与运行环境；
- 原始生成、提取代码、编译输出、运行输出、逐例 finding 和汇总指标。

生成和结果目录可以继续不进入 Git，但目录结构和元数据必须确保一次运行能够被无歧义归档。

## 13. 风险与控制

- **范围膨胀为编码规范认证**：MISRA-C 不进入 Phase 0.5 验收门；
- **指标漂移**：采用独立结果通道并冻结指标定义；
- **Prompt 污染**：冻结基线 Prompt，安全 Prompt 只作为后续独立实验条件；
- **任务与测试共同偏差**：使用显式契约、独立安全属性、边界 trace 和版本化任务修订；
- **Harness 缺陷被误判为模型缺陷**：先建立评测器测试，再跑 3 题试点；
- **C/ST 语义不等价**：共享语义 ID、trace fixture 和后端无关需求。

## 14. 路线摘要

```text
冻结 Baseline v0.1
        -> Phase 0.5 评测器与 C 安全门禁
        -> Trace 框架与 3 题试点
        -> 30 题 IndustrialControlBench-C
        -> 配对 IndustrialControlBench-ST
        -> 真实 PLC 时序语义
        -> 反馈引导修复
        -> 可复现 Baseline v1.0
```

该顺序继续以工业控制科研问题为主线，只增加足以保证测量可信度的安全与评测工作。
