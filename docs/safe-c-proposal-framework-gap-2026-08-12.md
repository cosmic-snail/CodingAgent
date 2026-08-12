# SafeC-RLVR 提案与当前框架 Gap 评估

## 结论

当前代码框架可以支撑 **E0 的小规模工程原型**，但不能直接支撑提案中的 100 题 benchmark、E1 多模型全景或 E2 RL 主实验。

准确地说，现有系统已经证明了以下工程骨架可行：任务加载、代码生成、C 编译、固定测试、strict warnings、ASan/UBSan、版本化 provenance 和不可覆盖发布。但当前 12 题都很简单，73 个 case 全部通过，安全测试只是把同一批功能 case 放到 sanitizer build 下执行。因此“SanitizerPass@1 = 1.0”只说明这些路径没有触发报告，不能证明代码在任务输入域内安全，也不能支持提案对安全缺口、静态信号代理性或三目标张力的研究结论。

建议把项目拆成两篇论文对应的两个工程阶段：

1. 先做 C-AlgoSafeBench 与 E0/E1 零样本实证；
2. 只有 benchmark 的 oracle、信号方差、吞吐和统计方案通过退出门槛后，再单独规划 SafeC-RLVR 训练。

## 提案识别上的 Gap

### 1. 主 estimand 还没有收紧

提案同时覆盖 benchmark、静态/动态信号关系、多目标 RL、reward hacking、C→C++ 泛化和跨规模规律。这些不是一个可一次识别的实验。

论文一建议将主 estimand 定义为：

> 在固定任务、prompt、解码预算和 oracle 预算下，不同模型生成纯 C 解答的三目标联合成功概率 `J@k = P(functional ∧ sanitizer-clean ∧ static-compliant)`，以及静态信号对动态 sanitizer failure 的条件预测能力。

论文二再定义：

> 在相同基座、训练数据、采样预算和评测集下，多目标 RLVR 相对 correctness-only RLVR 的 `ΔJ@k`，并同时报告 `ΔFunctional@k`，检验安全提升是否来自删除功能。

RQ4 的 C++ 迁移应暂缓；它会改变语言、工具规则、训练数据和 oracle，容易把论文二再次扩成独立项目。

### 2. “动态真值/完美验证器”表述过强

ASan/UBSan 是**执行路径上的高精度动态 oracle**，不是内存安全证明。未执行路径、未建模输入、部分泄漏和工具未覆盖的未定义行为仍会漏报。当前配置还显式使用 `detect_leaks=0`。

因此 benchmark 必须同时提供：

- 可执行 functional oracle；
- 独立的 boundary/security cases；
- 固定 seed、固定预算的 fuzz driver；
- 已知 unsafe mutants/canaries，用于测量 oracle 能否抓住预期缺陷；
- sanitizer、静态分析器版本和规则 profile。

### 3. RQ2b 需要防止“无方差”与混杂

当前 12 题的 WarningFree 与 SanitizerPass 都是 12/12，无法估计相关性。要研究 static compliance 是否可代理 sanitizer，任务必须产生足够的正负例，并区分：

- 任务难度、代码长度、指针/堆使用等共同原因；
- 静态规则 family（ARR/INT/MEM/EXP）；
- 动态 finding family（OOB、overflow、UAF、leak、uninitialized）；
- functional-pass 条件下的分析，避免编译失败和删功能造成伪相关。

预注册的分析至少应报告条件风险比、bootstrap CI、按任务 cluster 的不确定性，以及静态 violation count 对 sanitizer failure 的 AUROC；不能只报 Pearson correlation。

### 4. Novelty 结论仍需独立核验

本次只评估了本地提案与代码，没有重新验证文献引用和“无人使用 sanitizer 作为 RL reward”等最新性声明。进入实验前应对 SecCoderX、CWEval、Dai et al. 和 2026 年 RLVR 工作做一次以一手论文/官方仓库为准的 novelty audit，并把结论写成可撤销的 empirical claim。

## 当前代码能力与缺口

| 提案需要 | 当前状态 | 判断 |
|---|---|---|
| JSONL 任务与契约校验 | 已有 `task_schema.py`，contract 仍是自由文本 | 部分具备 |
| C 生成、编译、功能测试 | 已有，单函数、单行标量输出 | 可做冒烟，不足以覆盖复杂算法题 |
| strict warnings | 已有 compiler warnings，且只归因模型代码 | 已具备 |
| ASan/UBSan | 已有 structured probe、受限执行和结果分类 | 已具备执行器，缺独立安全输入与 fuzz |
| 静态 CERT/MISRA 通道 | 没有；本机也未安装 `clang-tidy`/`cppcheck` | 缺失 |
| 多样本 `pass@k/J@k` | 配置虽有 `n`，生成器只保存 `choices[0]` | 缺失 |
| 多模型/多 prompt matched arms | 单配置、单模型、单 prompt 目录 | 缺失 |
| 样本级不可变 artifact | 当前按 task 只有一份 `code.c` | 缺失 |
| Benchmark split/难度/日期/来源 | 当前 12 题无这些字段 | 缺失 |
| 动态安全 oracle 质量校准 | 无 unsafe mutants/canaries | 缺失 |
| 并行吞吐与预算记录 | 逐题顺序执行 | 缺失 |
| 统计分析与置信区间 | 只有比例汇总 | 缺失 |
| RL reward adapter / trainer | 无 | 缺失 |
| 完整 sandbox | 有资源限制和进程组清理，无 filesystem/network isolation | 训练前必须补齐或接外部 sandbox |
| Provenance/不可覆盖聚合 | 已有，且会快照 baseline 输入 | 强项，可复用 |

## 是否足够实验

### 现在可以可信地做

- 验证 C 代码能否编译、通过固定功能 case；
- 验证同一功能 harness 在 ASan/UBSan 下是否报告 finding；
- 检查模型代码的 strict compiler warnings；
- 验证运行元数据、输入哈希和不可覆盖发布；
- 用 5–10 个精心设计的任务验证新 schema、static adapter 和 security driver。

### 现在不能可信地做

- 宣称算法题 C 代码的真实安全率；
- 估计静态合规与动态安全的转移率；
- 计算 pass@k、func-sec@k、SAFE@k 或 J@k；
- 比较模型规模、prompt、奖励组合；
- 把现有质量函数直接作为在线 RL reward；
- 得出 sanitizer 是“真值”或静态分析可替代 sanitizer 的结论。

## 推荐决策

**Proceed，但缩窄为 C-AlgoSafeBench E0/E1。**

先实现一个 10 题 pilot，每题至少包含 functional cases、独立 security cases、固定预算 fuzz driver、static profile 和 unsafe mutants。退出条件通过后扩到 100 题并跑多模型 E1。RL 训练必须等待以下条件成立：

- unsafe mutant recall 达到预注册门槛；
- functional 与 security oracle 在人工审计样本上无明显误判；
- pilot 中 sanitizer/static 两个标签都有足够方差；
- 单样本评估吞吐与成本满足训练预算；
- reward JSON schema 稳定且能重放；
- 训练执行迁移到具备 filesystem/network isolation 的 sandbox。

对应实施计划见 [`docs/superpowers/plans/2026-08-12-c-algosafe-e0-e1.md`](superpowers/plans/2026-08-12-c-algosafe-e0-e1.md)。
