# 大语言模型工业控制代码生成实验计划

## 1. 项目目标

本阶段目标是先利用通用编程语言建立一套稳定、可复现的代码生成与评测框架。(后续转向PLC Structured Text（ST）代码生成问题)

整体研究路线为：

```text
通用 C 代码生成
      ↓
验证实验 Pipeline
      ↓
C 语言工业控制任务
      ↓
测试模型工业控制推理能力
      ↓
相同任务迁移至 IEC 61131-3 ST
      ↓
分析 PLC Language Gap
      ↓
加入 PLC 时序语义
      ↓
Compiler / Verification Guided Generation
```

核心目的是逐步区分以下几类能力：

1. 通用代码生成能力；
2. 工业控制逻辑推理能力；
3. PLC 专用语言生成能力；
4. PLC 时序语义理解能力；
5. 安全约束与形式化正确性。

---

## 2. 基础实验环境

### 2.1 硬件

现有环境：

- NVIDIA RTX 2080 Ti
- 11 GB 显存
- 单 GPU
- 环境ip=REMOTE_VLLM_HOST（与本机在同一tailscale vpn下）
- 环境usr=simon

模型建议：

**Qwen2.5-Coder-7B-Instruct**

推理配置：

- 4-bit NF4
- FP16 compute
- Transformers
- bitsandbytes
- deterministic generation

初始阶段：

```python
do_sample = False
```

以保证实验可复现。

---

## 3. 总体实验架构

第一阶段系统统一设计为：

```text
Natural Language Requirement
            ↓
       Prompt Builder
            ↓
      Code LLM 7B
            ↓
      Generated Code
            ↓
       Code Cleaner
            ↓
   Compiler / Interpreter
            ↓
       Automated Tests
            ↓
      Result Collector
            ↓
         CSV / JSON
```

所有阶段尽量使用相同框架。

后续从 C 切换到 ST 时，只替换：

```text
Compiler
Runtime
Test Backend
```

而不重新设计整个系统。

---

## 4. Phase 0：通用 C 代码生成 Pipeline

### 4.1 目标

首先验证实验系统本身是否正常工作。

需要完成：

- 模型加载；
- Prompt 输入；
- 批量代码生成；
- 自动代码提取；
- GCC 编译；
- 单元测试；
- 错误日志保存；
- 自动统计指标。

此阶段暂时不强调工业控制。

### 4.2 数据规模

建立：

**10～20 个简单 C Programming Tasks**

例如：

1. 最大值计算；
2. 数组求和；
3. 条件判断；
4. 状态更新；
5. 数值范围检测；
6. 简单计数器；
7. 状态切换；
8. Boolean logic；
9. 简单有限状态机；
10. 输入输出映射。

### 4.3 基础 Pipeline

```text
Task
 ↓
LLM
 ↓
generated.c
 ↓
gcc
 ↓
Executable
 ↓
Unit Tests
 ↓
PASS / FAIL
```

### 4.4 指标

至少记录：

#### Compile@1

```text
编译成功任务数 / 总任务数
```

#### Functional@1

```text
通过全部测试任务数 / 总任务数
```

#### TestPassRate

```text
通过测试用例数 / 总测试用例数
```

同时记录：

- generation tokens；
- compiler error；
- runtime error；
- wrong answer；
- timeout。

---

## 5. Phase 1：C 语言工业控制 Benchmark

这是第一个真正具有研究意义的阶段。

### 5.1 核心思想

虽然目标语言仍然是 C，但不再测试普通算法，而是测试：

**Industrial Control Reasoning**

统一要求模型实现：

```c
void plc_scan(...)
```

模拟一个 PLC Scan Cycle。

例如：

```c
typedef struct {
    bool motor;
} ControllerState;

void plc_scan(
    ControllerState *state,
    bool start,
    bool stop,
    bool emergency_stop
);
```

每调用一次：

```text
plc_scan()
```

代表一个 PLC 扫描周期。

---

## 6. 工业控制任务设计

初始建立：

**30 个任务**

分三类。

### 6.1 Basic Control

约 10 个。

包括：

- Start / Stop；
- Latch；
- Set / Reset；
- Alarm；
- Threshold；
- Boolean logic；
- 状态保持；
- Reset；
- Enable；
- Mode selection。

例如：

```text
Start = TRUE
→ Motor ON

下一周期：

Start = FALSE

Motor 仍然保持 ON

直到：

Stop = TRUE
```

主要测试：

**Stateful Control**

### 6.2 Industrial Logic

约 10 个。

包括：

- Motor Forward / Reverse；
- Motor Interlock；
- Pump Control；
- Tank Filling；
- Dual Pump；
- Conveyor；
- Valve Control；
- Alarm Acknowledge；
- Operating Mode；
- Finite State Machine。

重点增加：

**Safety Constraints**

例如：

```text
MotorForward AND MotorReverse
```

必须始终为 FALSE。

### 6.3 Temporal-Like Control

第一阶段暂时不使用真正 PLC Timer，而是用 Scan Counter 模拟。

例如：

```text
Start 连续保持 TRUE 5 个 scan
Motor 才允许启动。
```

模型可以使用：

```c
state->start_counter++;
```

模拟时间。

任务可以包括：

- delayed start；
- delayed stop；
- timeout；
- debounce；
- watchdog；
- pulse；
- edge detection；
- minimum on time；
- minimum off time；
- sequential activation。

这样可以提前测试模型的：

**跨周期时序推理能力**

而不用立即引入 ST 的 TON/TOF。

---

## 7. 测试方式

每道工业控制题不只测试一次输入，而是测试：

**Input Trace**

例如：

```text
Scan 0
Start=0 Stop=0

Scan 1
Start=1 Stop=0

Scan 2
Start=0 Stop=0

Scan 3
Start=0 Stop=0

Scan 4
Start=0 Stop=1
```

预期：

```text
Motor

Scan 0 → OFF
Scan 1 → ON
Scan 2 → ON
Scan 3 → ON
Scan 4 → OFF
```

因此真正测试的是：

```text
I0 → O0
I1 → O1
I2 → O2
...
IN → ON
```

而不是单一函数输入输出。

---

## 8. Phase 1 数据格式

建议 JSONL：

```json
{
  "id": "motor_001",
  "category": "stateful_control",
  "language": "c",
  "inputs": {
    "start": "bool",
    "stop": "bool",
    "emergency_stop": "bool"
  },
  "outputs": {
    "motor": "bool"
  },
  "requirements": [
    "Start turns the motor on",
    "Motor remains on after Start becomes false",
    "Stop turns the motor off",
    "EmergencyStop has highest priority"
  ]
}
```

另外单独保存：

```text
test traces
expected outputs
safety properties
```

---

## 9. Phase 2：C / ST 双语言 Benchmark

当 C 版本稳定后，将**同一批工业控制任务**转换成 IEC 61131-3 ST。

重要原则：

**任务语义不变。**

例如同一道：

```text
Forward / Reverse Motor
```

分别生成：

```text
Natural Language
       │
   ┌───┴───┐
   ↓       ↓
   C       ST
   ↓       ↓
 Tests   Tests
```

这样即可获得：

```text
C Functional@1
ST Functional@1
```

---

## 10. 核心研究问题：Language Gap

这一阶段重点分析：

### 情况 A

```text
C = 正确
ST = 正确
```

说明模型：

- 理解控制逻辑；
- 也掌握 PLC 语言。

### 情况 B

```text
C = 正确
ST = 错误
```

说明主要存在：

**PLC Language Knowledge Gap**

即：

模型理解需求，但是不熟悉 ST。

### 情况 C

```text
C = 错误
ST = 错误
```

说明问题很可能来自：

**Industrial Control Reasoning Gap**

而不是编程语言。

这是整个实验设计中非常重要的对照。

---

## 11. Phase 3：真实 PLC 时序语义

完成 C/ST 基础对比后，再正式引入：

- TON；
- TOF；
- TP；
- R_TRIG；
- F_TRIG；
- scan cycle；
- state persistence；
- timer reset；
- sequential control。

数据集扩展为：

```text
PLC-TimeBench
```

重点研究：

**模型是否真正理解 PLC temporal semantics。**

---

## 12. Phase 4：自动反馈与代码修复

在得到纯生成 Baseline 后加入：

```text
LLM
 ↓
Code
 ↓
Compiler
 ↓
Error
 ↓
LLM Repair
```

对比：

### Baseline

```text
Generate Once
```

### Compiler-Guided

```text
Generate
→ Compile
→ Error Feedback
→ Repair
```

指标：

- Repair Success Rate；
- Average Repair Iterations；
- Compile@1；
- Compile@3；
- Functional@1；
- Functional After Repair。

---

## 13. Phase 5：形式化验证

最终加入：

```text
Requirement
     ↓
    LLM
     ↓
 PLC Code
     ↓
Formal Verification
     ↓
 Counterexample
     ↓
    LLM
     ↓
   Repair
```

重点解决：

- Safety；
- Temporal correctness；
- Interlocking；
- Forbidden states；
- Reachability；
- Fault handling。

---

## 14. 模型实验设计

第一阶段固定：

**Qwen2.5-Coder-7B-Instruct**

避免同时改变太多变量。

先比较 Prompt Strategy：

| ID | Method |
|---|---|
| P0 | Basic zero-shot |
| P1 | Expert system prompt |
| P2 | 1-shot |
| P3 | 3-shot |

统一：

```python
do_sample = False
```

之后再加入其它模型。

---

## 15. 推荐评价指标

整个项目逐渐形成以下指标体系。

### 代码层面

- Compile@1
- Syntax Error Rate

### 功能层面

- Functional@1
- Test Pass Rate

### 工业控制层面

- SafetyPass@1
- StatefulCorrect@1

### 时序层面

- TemporalPass@1

### 自动修复层面

- Repair Success Rate
- Repair Iterations

---

## 16. Error Taxonomy

建议从第一次实验就记录错误分类。

包括：

```text
Syntax Error
Type Error
Undefined Variable
Compilation Error
Runtime Error
Logical Error
State Error
Safety Error
Temporal Error
Hallucinated API
Wrong Language
```

后续 ST 阶段增加：

```text
Timer Error
Function Block Error
PLC Scan Semantics Error
Vendor-specific Syntax
```

---

## 17. Repository 规划

建议项目结构：

```text
llm-industrial-code/
│
├── README.md
├── requirements.txt
├── configs/
│   └── qwen25coder7b.yaml
├── data/
│   ├── general_c/
│   ├── industrial_c/
│   └── industrial_st/
├── prompts/
│   ├── zero_shot/
│   ├── one_shot/
│   └── three_shot/
├── src/
│   ├── generate.py
│   ├── extract_code.py
│   ├── compile_c.py
│   ├── run_tests.py
│   ├── evaluate.py
│   └── utils.py
├── generated/
├── tests/
├── results/
└── logs/
```

后续增加：

```text
compile_st.py
verify.py
repair.py
```

即可。

---

## 18. 实施顺序

建议严格按照以下顺序推进。

### Step 1：完成本地 7B 模型部署

验收：

```text
Prompt → C Code
```

正常工作。

### Step 2：完成自动编译

```text
C Code → GCC → PASS / FAIL
```

### Step 3：完成自动测试

```text
Executable → Unit Tests
```

到这里整个基础 Pipeline 已经建立。

### Step 4：制作 10～20 个普通 C Tasks

确认：

- batch generation；
- compile；
- test；
- result collection

全部稳定。

### Step 5：制作 30 个 C Industrial Control Tasks

正式测试：

**Industrial Control Reasoning**

### Step 6：建立 Input Trace Testing

重点测试：

- state；
- latch；
- sequence；
- interlock；
- pseudo timing。

### Step 7：迁移至 IEC 61131-3 ST

把相同 30 个任务迁移到 ST，形成：

```text
IndustrialControlBench-C
IndustrialControlBench-ST
```

### Step 8：完成 C vs ST 对比实验

重点分析：

**Reasoning Gap 与 Language Gap。**

---

## 19. 第一阶段预期结果

预计最终形成类似结果：

| Category | C Compile | C Functional | ST Compile | ST Functional |
|---|---:|---:|---:|---:|
| Basic | 98% | 92% | 90% | 82% |
| Industrial | 95% | 75% | 80% | 55% |
| Temporal | 90% | 55% | 72% | 30% |

以上数字仅用于展示结果形式，不预设真实实验结果。

真正关注的是性能差异。

例如：

```text
C Basic
       ↓
表现较高

C Industrial
       ↓
性能下降

ST Industrial
       ↓
进一步下降

ST Temporal
       ↓
明显下降
```

如果实验呈现这种趋势，就可以逐渐验证：

```text
General Coding Ability
        ≠
Industrial Control Reasoning
        ≠
PLC Language Knowledge
        ≠
PLC Temporal Reasoning
```

---

## 20. 阶段性成果规划

### Baseline v0.1

完成：

```text
7B Model
+
C Generation
+
GCC
+
Unit Test
```

目标：

验证 Pipeline。

### Baseline v0.2

完成：

```text
30 Industrial C Tasks
+
Scan-based Testing
```

目标：

验证工业控制推理。

### Baseline v0.3

完成：

```text
30 C Tasks
+
30 Equivalent ST Tasks
```

目标：

分析 Language Gap。

### Baseline v0.4

增加：

```text
Timers
Edge Trigger
Temporal Constraints
```

目标：

测试 PLC Temporal Reasoning。

### Baseline v1.0

形成：

```text
C / ST Benchmark
+
Automatic Evaluation
+
Error Taxonomy
+
Multiple Prompt Strategies
+
完整实验结果
```

此时已经具备较完整的科研 Baseline。

---

## 21. 当前最优先的工作

目前不需要立刻收集大量 PLC 代码，也不需要微调模型。

最优先完成三个模块：

```text
generate.py
     ↓
compile_c.py
     ↓
run_tests.py
```

使系统能够自动完成：

```bash
python generate.py
python compile_c.py
python run_tests.py
python evaluate.py
```

并最终生成：

```text
results.csv
```

只有这套流水线稳定之后，再开始扩大工业任务数量和迁移至 ST。

---

## 22. 核心科研问题

本项目最终希望逐步回答：

### RQ1
7B 级代码大模型的通用代码生成能力如何？

### RQ2
模型是否能够理解有状态的工业控制逻辑？

### RQ3
模型的工业控制失败来自控制推理还是 PLC 语言知识？

### RQ4
模型是否能够理解 PLC scan-cycle 和 temporal semantics？

### RQ5
Compiler feedback 是否能够提升生成正确率？

### RQ6
Formal verification feedback 是否能够进一步提高安全性和时序正确性？

整个研究路线因此形成：

```text
General Coding
      ↓
Control Reasoning
      ↓
PLC Programming
      ↓
Temporal Reasoning
      ↓
Safety Verification
```

相比直接从 ST 微调入手，这种方案具有更明确的变量控制和失败归因能力，也更适合作为后续论文实验体系的基础。
