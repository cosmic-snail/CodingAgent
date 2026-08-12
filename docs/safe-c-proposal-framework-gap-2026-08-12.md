# SafeC-RLVR 联合审计：提案、代码、本机/远程环境与开源框架

> 审计日期：2026-08-12。一手文献结论是截至该日的定向检索结果，不是“文献不存在”的证明。
> 本地代码索引基准：`8a104343eb03d6e7fd2c8c7fbdf859cc42b33f53`。后续代码变化时应按函数名重新定位，不应只依赖行号。

## 结论

当前系统足够做 **E0 的 10 题工程与 oracle 校准 pilot**，不足以直接做 100 题 E1，更不足以直接开始 RLVR。

现有强项是任务校验、C 编译与固定功能测试、strict warnings、ASan/UBSan 执行、资源限制、provenance 和不可覆盖发布。主要 gap 是：独立 security/fuzz oracle、静态分析、多样本 artifact、远程权威 evaluator、统计识别和训练 adapter。

当前协同模式也必须准确描述：**本机保存代码和实验事实，通过 HTTP 调用远程 vLLM；远程尚无 CodingAgent 副本或 evaluator/training worker。** 因此现阶段远程只能算 inference backend，不是完整执行面。

推荐顺序：先建框架无关协议与远程 evaluator，校准 10 题 E0，再扩 100 题 E1；只有 E1 表明存在稳定 headroom、oracle 可信且成本可接受时，才做单独 RL 计划。

## 一手文献审计与 novelty 修正

### 可守的新颖性

截至 2026-08-12，本次覆盖 arXiv、OpenReview、ACL Anthology、AAAI/NeurIPS/ICSE 官方页面及作者仓库的定向检索，**尚未核验到**一项工作同时满足：

1. pure-C algorithm generation；
2. coverage-conditioned ASan/UBSan 动态执行结果直接进入在线 policy reward；
3. 功能通过是安全与规则奖励的硬门控；
4. 联合研究功能、动态缺陷与规则检查，并校准 oracle。

这只能写成检索结果，不能写“空白确认”或“确认无人占”。

### 已存在的直接先例

| 工作 | 一手来源与核验结论 | 对 SafeC 的含义 |
|---|---|---|
| SecCoderX | [论文](https://arxiv.org/abs/2602.07422)、[仓库](https://github.com/AndrewWTY/SecCoderX)。已有在线 GRPO、漏洞奖励模型、长度/AST/交互奖励；ICLR 归属未独立核验，宜写 arXiv/OpenReview submission | 广义“安全代码 RL + 防删功能”不是新意 |
| CWEval | [论文](https://arxiv.org/abs/2501.08200)、[官方会议页](https://conf.researchr.org/details/icse-2025/llm4code-2025-papers/24/CWEval-Outcome-driven-Evaluation-on-Functionality-and-Security-of-LLM-Code-Generatio)、[仓库](https://github.com/Co1lin/CWEval)。LLM4Code 2025 workshop；119 tasks/31 CWE/5 languages；C 越界任务已用 ASan | sanitizer 用于代码生成安全评测不是新意；应复用 functionality/security 分离与 unsafe exemplar 校准 |
| REAL | [NeurIPS 2025 论文](https://proceedings.neurips.cc/paper_files/paper/2025/file/c676042ee324ba0bc60b8fcf2278a0cd-Paper-Conference.pdf)、[仓库](https://github.com/yaof20/ReaL)。程序分析 detector + 单测 hybrid reward，PPO 训练并报告 conjunction | “多验证器、功能+质量联合 RL、无需参考答案”不是新意；这是最重要遗漏基线 |
| Ruff RLVR | [论文](https://arxiv.org/abs/2605.30478)。已有 pass-gated 单测+静态奖励、按行归一和 anti-shortcut；hidden test 上组合奖励未稳定胜过 unit-only | 级联门控本身不是新意；C/sanitizer/oracle 校准才是差异 |
| Dai et al. | [ICSE 2026](https://conf.researchr.org/details/icse-2026/icse-2026-research-track/175/Rethinking-the-Evaluation-of-Secure-Code-Generation)、[论文](https://arxiv.org/abs/2503.15554)。SAFE@k 与 broken-fix 风险成立；60–92% 删除代码只来自特定人工审计子集 | 必须报告功能损失；不能泛化该百分比 |
| Themis | [AAAI 2026 论文](https://ojs.aaai.org/index.php/AAAI/article/download/40741/44702)、[仓库](https://github.com/ysy-phoenix/Themis)。研究 RL 测试 oracle 的 false positive 与约束感知测试生成 | E0 必须先量化 oracle recall/误报，不能直接把 OJ case 当安全真值 |
| Amazon SAST-GRPO | [Amazon Science 官方报告](https://cdn.amazon.science/e8/ee/d32747ba4913b203489b5d4bc3df/purpl3pwn3rs-secure-and-useful-models-are-reasonable.pdf)。以 CodeGuru/SAST outcome 训练 Qwen2.5-Coder-7B vulnerability refiner，并加入 utility/长度约束 | “安全分析器作为 GRPO reward”已有先例；任务偏 Python 修复，不是 pure-C 生成或 sanitizer reward |
| MultiPL-E | [论文](https://arxiv.org/abs/2208.08227)、[仓库](https://github.com/nuprl/MultiPL-E)。确实未支持 C，原因是 Python first-order data type 缺少自然 C 对应；不能据此证明 pure-C benchmark 空白 | 只能借状态分类/pass@k；其 ML Restriction license 禁止直接作为训练数据 |
| MISRA 官方 | [MISRA Compliance:2020](https://www.misra.org.uk/app/uploads/2021/06/MISRA-Compliance-2020.pdf) | 静态检查器 rule-clean 不等于完整 MISRA/CERT compliance，也不保证无缺陷 |
| LLVM sanitizers | [ASan](https://clang.llvm.org/docs/AddressSanitizer.html)、[UBSan](https://clang.llvm.org/docs/UndefinedBehaviorSanitizer.html) | 是 coverage-conditioned dynamic evidence；ASan 官方典型约 2× slowdown，不是零成本或安全证明 |

提案贡献应改写为：

> SafeC 构建经 oracle calibration 的 pure-C 三维联合评测基准，并研究在固定测试与 fuzz 覆盖预算下，动态 sanitizer evidence 与静态规则信号的互补性。若后续 RL 实验纳入 learned-proxy baseline，再检验 coverage-aware sanitizer reward 是否带来额外收益。

### 检索可复核记录

- 截止日：2026-08-12；范围：arXiv、OpenReview、ACL Anthology、AAAI、NeurIPS、ICSE/LLM4Code 官方页及作者官方仓库。
- 核心检索组合：`AddressSanitizer|ASan|UBSan` × `reward|GRPO|RLVR|reinforcement learning` × `code generation|LLM|C`；相邻组合包括 secure code generation、repair、fuzzing、C-to-Rust。
- 纳入：论文原文、会议页、作者官方仓库和 LLVM/MISRA 官方文档；排除：仅二手报道、无原文支持的 venue/数字主张。
- “未核验到”表示上述定向检索未发现，不代表系统综述意义上的不存在证明。正式投稿前应保存完整查询、命中与排除表。

## 当前代码能力：人工检查索引

| 能力 | 已有实现 | 人工检查入口 | 当前边界 |
|---|---|---|---|
| JSONL 加载与行号错误 | `src/utils.py:29` `load_tasks` | `tests/test_task_schema.py` | 现有 contract 仍是四段自由文本 |
| 任务 schema/安全 ID/重复 ID | `src/task_schema.py:80`、`:90` | `tests/test_task_schema.py:34` | 无 difficulty/source/split/license/oracle 字段 |
| 单样本 API 生成 | `src/generate.py:33` `generate_one` | `configs/qwen25coder7b.yaml:15`；检查 `choices[0]` | 配置有 `n`，但只保存第一 choice，不能 pass@k |
| C harness | `src/compile_c.py:30` `build_harness` | `tests/test_quality_c.py:532` | 单函数、每 case 单行标量输出；功能与安全 driver 未分离 |
| 输出/运行分类 | `src/run_tests.py:33`、`:65` | `tests/test_run_tests.py:25`、`:87` | 只跑一个聚合 binary，无 fuzz/coverage |
| bounded process | `src/quality_c.py:135`、`:161`、`:173`、`:209`、`:235` | `tests/test_quality_c.py:123`、`:269`、`:322` | 有 rlimit、最小环境、进程组清理；没有 filesystem/network isolation |
| strict warning | `src/quality_c.py:301`、`:353`、`:486` | `tests/test_quality_c.py:50`、`:382`、`:532` | compiler warning，不等于 CERT/MISRA rule compliance |
| sanitizer probe/执行 | `src/quality_c.py:400`、`:437` | `tests/test_quality_c.py:123`、`:640` | ASan/UBSan 只覆盖实际执行路径；本地配置 `detect_leaks=0` |
| source 快照/完整性 | `src/quality_c.py:486`，重点 `:508-567` | `tests/test_quality_c.py:578`、`:607` | 当前 artifact 仍以 task 单样本为单位 |
| 运行 metadata | `src/run_context.py:79`、`:133` | `tests/test_run_context.py:25` | 未记录远程 vLLM service command/capability digest |
| 指标聚合 | `src/evaluate.py:511` `summarize_rows` | `tests/test_evaluate.py:1445` | 只有 @1 比例，无 pass@k/J@k/CI |
| 不可变 aggregate | `src/evaluate.py:981` `_publish_aggregate`；`:424` snapshot；`:881` no-replace | `tests/test_evaluate.py:170` | 可复用发布思想，但尚无 Candidate/ExecutionEvidence schema |
| canonical 保护/质量入口 | `run_all.sh:26` `run_pipeline`、`:68` canonical guard | `tests/test_run_all.py:12` | 适合冻结 baseline，不是 E0/E1 orchestrator |

人工检查建议顺序：先看 `task_schema.py → generate.py → compile_c.py/run_tests.py → quality_c.py → evaluate.py/run_context.py → 对应 tests`。不要从 1500 行的聚合测试开始通读。

## 本机与远程环境事实

### 当前拓扑

```text
本机 /Users/simon/CodingAgent
  ├─ task/config/prompt、生成调度、artifact、统计
  └─ HTTP/Tailscale ──→ 远程 REMOTE_VLLM_HOST:8000 vLLM

远程 Ubuntu 24.04
  └─ Qwen2.5-Coder-7B-Instruct 4-bit vLLM（当前无仓库/评测 worker/训练环境）
```

### 远程只读审计

- CPU/RAM/盘：i9-9900X 10C20T、62 GiB、根盘可用 341 GiB。
- GPU：RTX 2080 Ti 11 GiB，compute capability 7.5，无 BF16；driver 580.173.02；未安装 `nvcc`。
- 当前服务：vLLM 0.26.0、Qwen2.5-Coder-7B-Instruct、bitsandbytes 4-bit、FP16、8192 context；健康检查 HTTP 200；占用约 10.6 GiB 显存。
- Python：`llm` env 有 torch 2.5.1+cu121、transformers 5.14.1、peft、accelerate；无 TRL/DeepSpeed/OpenRLHF/veRL/rLLM。`vllm` env 应保持服务专用。
- 编译：GCC 13.3，ASan/UBSan 可用；无 clang/clang-tidy/cppcheck/cmake/ninja。
- 隔离：有 bubblewrap、cgroup v2、prlimit/timeout，但能力未实际验证；无 Docker/Podman/Apptainer。
- 网络：SSH 与 8000 可达；本机代理需要显式 `NO_PROXY=REMOTE_VLLM_HOST`。vLLM 绑定 `localhost` 且无鉴权，UFW 配置不能假设提供保护。

### 能力判断

- 当前可继续承担 7B 量化推理；训练不能与该服务并行。
- 停服并建立独立环境后，1.5B QLoRA/SFT 可行；1.5B 小 group/短序列 GRPO 仅适合 feasibility；3B 正式 GRPO 不应承诺在 11 GiB 单卡上完成。
- 补仓库/worker、GCC 工具和隔离后，远程 CPU 适合作为 Linux functional + ASan/UBSan evaluator。
- 主论文结果应以远程 Linux evaluator 为权威；本机 smoke 不进入主表。

## 开源框架取舍与目标架构

### 取舍

- **CWEval：reuse** functionality/security 分离、unsafe exemplar、func-sec@k。
- **LiveCodeBench：reuse concepts** release pin、时间窗口、completion/evaluation 分离、resume。
- **MultiPL-E：reuse concepts only** 状态分类与 pass@k；许可证限制训练用途。
- **SandboxFusion：adapt protocol** 借 `/run_code` 风格阶段化 HTTP；其 runtime 不含严格 C/SafeC oracle，不能直接采用。
- **TRL：future first RL adapter**，最小集成；E0/E1 不依赖它。
- **veRL/OpenRLHF：adapt later**，仅在多 GPU/高吞吐需要时。
- **rLLM/Prime Verifiers：adapt for agentic future**，单轮 E0/E1 不引入 trajectory abstraction。
- **E2B：optional backend**，不能成为唯一复现路径。

执行 Task 1 时应把上述拟复用项目的官方仓库、LICENSE、审计时 revision 和“只借概念/导入依赖/复制代码/导入数据”边界冻结进 architecture decision；当前文档的 URL 是审计入口，不是依赖锁文件。

### 推荐架构

```text
本机控制面
  Task Registry + RunManifest + SQLite JobLedger
     ├─ GenerationAdapter → remote vLLM/API → immutable Candidate
     └─ RemoteEvaluatorClient ───────────────────────────────┐
                                                            ▼
远程 Linux 权威执行面                                  Evaluator API
  /v1/capabilities                                   /v1/evaluate[/batch]
  extract → compile → functional → security → ASan/UBSan → fuzz → static
                         │
                         └─ immutable ExecutionEvidence
                                                            │
本机分析面                                                  ▼
  ExecutionEvidence → SignalVector → metrics/CI/J@k → reports
                                  └─ RewardPolicy(versioned) → thin TRL/veRL adapter
```

核心协议必须独立于 RL 框架：

- `TaskSpec`：任务、contract、functional/security/fuzz/static/coverage specs、资源、CWE、split、license、digest。
- `Candidate`：逐 sample 保存模型 revision、prompt/sampling、raw response、source digest。
- `ExecutionEvidence`：逐阶段原始事实、工具链/capability digest、coverage summary、资源、artifact refs、`candidate|oracle|infrastructure` failure class。
- `SignalVector`：每阶段使用 `pass/fail/skipped/unavailable/oracle_error/infrastructure_error` 状态，并另存 coverage；不直接等同 reward。
- `RewardPolicy`：版本化门控与权重，把 SignalVector 映射成 scalar；训练 adapter 只转换数据形状。

`infrastructure_failure` 必须 retry/drop，不能作为 reward 0。E0/E1 使用 SQLite ledger + bounded remote workers 即可，不引入 Ray/Kafka。

## 最终决策

**Proceed，但先做本机控制面 + 远程 Linux evaluator + 10 题 E0。**

RL 前置门：oracle mutant recall/误报、信号方差、吞吐、远程隔离、可重放 schema 全部通过；然后用 TRL 做 1.5B 同步小规模 feasibility。若 3B 或正式 GRPO，需要迁移到至少 24 GiB GPU 或重新缩减设计。

唯一执行计划：[`docs/superpowers/plans/2026-08-12-c-algosafe-e0-e1.md`](superpowers/plans/2026-08-12-c-algosafe-e0-e1.md)。
