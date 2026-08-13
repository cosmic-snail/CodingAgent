# 交接文档 — LLM 工业控制代码生成实验（Baseline v0.1.1 已完成）

> 编写日期：2026-08-07
> 最后更新：2026-08-12
> 适用对象：接手本项目的 agent / 开发者
> 原始计划：[`plan/llm_coding_experiment_plan_v0.md`](plan/llm_coding_experiment_plan_v0.md)
> 当前权威路线：[`plan/llm_coding_experiment_plan_v1.md`](plan/llm_coding_experiment_plan_v1.md)
> 当前状态：**Phase 0.5 / Baseline v0.1.1 与可迁移公共实验内核（含 `general_c/v1` 冻结兼容验收）已完成；下一实施阶段为 SafeC E0，工业控制 v0.2 保留为同一内核上的后续 DomainProfile。**
> 已批准架构：[`docs/superpowers/specs/2026-08-12-portable-experiment-kernel-design.md`](docs/superpowers/specs/2026-08-12-portable-experiment-kernel-design.md)
> 当前实施计划：[`docs/superpowers/plans/2026-08-12-portable-experiment-kernel.md`](docs/superpowers/plans/2026-08-12-portable-experiment-kernel.md)
> SafeC 后继计划：[`docs/superpowers/plans/2026-08-12-c-algosafe-e0-e1.md`](docs/superpowers/plans/2026-08-12-c-algosafe-e0-e1.md)
> 公共内核验收：[`docs/experiment-kernel-acceptance.md`](docs/experiment-kernel-acceptance.md)

---

## 1. 项目概览

研究目标：区分模型在 5 个层面的能力差距 —— 通用代码生成 → 工业控制推理 → PLC 语言（ST）→ PLC 时序语义 → 安全/形式化验证。

研究路线：

```
通用 C 代码生成 (Phase 0 ✅) → 评测加固前置阶段 (Phase 0.5 / Baseline v0.1.1) → C 工业控制任务 (Phase 1)
→ C/ST 双语言对比 (Phase 2)
→ 真实 PLC 时序语义 (Phase 3) → 编译/验证反馈修复 (Phase 4/5)
```

核心科学问题：C 对而 ST 错 ⇒ Language Gap；C 错且 ST 错 ⇒ Control Reasoning Gap。**所有阶段共用一个 pipeline，只换 Compiler/Runtime/Test Backend。**

## 2. 环境拓扑

| 角色 | 机器 | 用途 |
|---|---|---|
| 评测端 | 本机 macOS (arm64) | 全部 pipeline 代码、gcc 编译、测试、评估 |
| 推理端 | `REMOTE_VLLM_HOST` (tailscale, 用户名 simon, RTX 2080 Ti 11GB) | vLLM 推理服务（常驻） |

- ssh：`ssh REMOTE_VLLM_HOST`（~/.ssh/config 已配置，免密）
- 远程机 conda 环境：
  - `vllm`：vLLM 0.26.0 + torch 2.11 + bitsandbytes 0.50.0（**推理服务用这个**）
  - `llm`：transformers 5.14.1 + bitsandbytes（备用，计划原案的 transformers 方案）
- 模型权重：`~/models/Qwen2.5-Coder-7B-Instruct`（原始权重 15GB，4 个 safetensors 分片）

## 3. 远程推理服务（最后验证：2026-08-09；当前状态以健康检查为准）

- **地址**：`http://REMOTE_VLLM_HOST:8000/v1`（OpenAI 兼容 API）
- **模型名**：`qwen2.5-coder-7b-instruct`（served-model-name）
- **配置**：bitsandbytes 4bit 动态量化 + float16，max_model_len 8192，gpu-memory-utilization 0.9
- **采样**：greedy（temperature=0），保证可复现
- **启动命令**（如服务挂掉，远程机执行）：

```bash
source ~/miniforge3/etc/profile.d/conda.sh
conda activate vllm
nohup ~/miniforge3/envs/vllm/bin/vllm serve /home/simon/models/Qwen2.5-Coder-7B-Instruct \
  --quantization bitsandbytes --dtype float16 --max-model-len 8192 \
  --gpu-memory-utilization 0.9 --served-model-name qwen2.5-coder-7b-instruct \
  --host localhost --port 8000 --trust-remote-code \
  > ~/models/vllm_server.log 2>&1 &
```

- 健康检查：`curl http://REMOTE_VLLM_HOST:8000/v1/models`（应返回 200）
- 日志：`~/models/vllm_server.log`（远程机）

## 4. 代码结构（本机 `/Users/simon/CodingAgent`）

```
configs/qwen25coder7b.yaml   模型/API/采样/pipeline 全部配置（改配置不改代码）
data/general_c/tasks.jsonl   Phase 0 任务集：12 个简单 C 任务（JSONL）
prompts/code_task_system.txt zero-shot system prompt（签名契约/前置条件/风格三节）
src/utils.py                 公共：REPO、load_config/load_tasks/tasks_file_from + sys.path 引导
src/generate.py              批量调用 vLLM API，产出 generated/<id>/{prompt.txt,raw.json,output.txt,code.c}
src/extract_code.py          ```c 代码块提取（三层回退）
src/compile_c.py             剥离模型多余 main → 生成 harness.c → gcc 编译 → compile.json
src/run_tests.py             运行 test_bin，逐行比对 stdout，分类 pass/wrong_answer/runtime_error/timeout
src/evaluate.py              基线汇总；或按 run ID 发布基线 + 质量聚合
src/quality_c.py             模型代码 strict warnings + ASan/UBSan 独立通道
src/run_context.py           run ID、Git/配置/任务/编译器 provenance 与原子发布
run_all.sh                   默认四步基线通道；--quality 运行独立质量通道
generated/                   （gitignore）模型输出与编译产物
results/                     冻结基线；runs/<id>；aggregates/<id>
```

**任务 JSONL 字段**：`id` / `category` / `language` / `title` / `description`（自然语言需求，含前置条件）/ `signature`（C 签名）/ `result_format`（printf 格式，如 `%d`）/ `tests`（`{call, expected, setup?}`，call 是 C 表达式，setup 是 case 内前置声明）。

**harness 机制**：每个测试 case 输出一行 `printf(result_format, call)`，run_tests 按行比对 stdout。**只支持单行输出**——这就是为什么目前全部用 `%d` 任务；多返回值/结构体任务需要先扩展 harness。

## 5. 运行手册

### 冻结基线证据保护（强制）

- 不得在冻结基线的 `generated/` 或 `results/` 中原位重新生成或重跑；`--force` 会破坏性覆盖基线证据。
- `run_all.sh` 会在 canonical `/Users/simon/CodingAgent` 拒绝执行。任何重跑或质量评估都必须在已确认完整、不含敏感凭据的一次性 worktree/副本中进行。
- 所有质量运行必须使用新的 run ID；质量证据写入 `results/runs/<run_id>/`，聚合证据写入 `results/aggregates/<run_id>/`，两者均拒绝覆盖。

以下命令仅供 disposable worktree/副本使用；严禁在 canonical `/Users/simon/CodingAgent` 执行。`baseline_v0_1_1_r3` 是已删除的历史证据 ID；请替换成新的未使用 ID。

```bash
# 必须先进入已确认完整的、可丢弃副本；不能是 /Users/simon/CodingAgent。
cd /path/to/disposable-verified-copy
./run_all.sh                    # 默认：generate → compile → test → evaluate，会改写副本
./run_all.sh --quality --run-id <new_unique_run_id> # 不重新生成；发布版本化质量/聚合证据
PYTHON_BIN=/Users/simon/miniforge3/bin/python ./run_all.sh --quality --run-id <new_run_id>
```

指标（Baseline v0.1.1；原始生成仍为 2026-08-07 greedy 一次生成）：

| Compile@1 | Functional@1 | TestPassRate | WarningFree@1 | SanitizerPass@1 |
|---|---|---|---|---|
| 12/12 = 1.0000 | 12/12 = 1.0000 | 73/73 = 1.0000 | 12/12 = 1.0000 | 12/12 = 1.0000 |

`WarningFree@1` 只检查模型生成的 `code.c`，不把自动生成 harness 的告警归因给模型。`SanitizerPass@1` 的分母只包括本机 sanitizer probe 成功后实际执行的任务。严格告警或 sanitizer finding 不会回写 Compile@1。

历史最终运行 `baseline_v0_1_1_r3` 曾在 Phase 0.5 分支上通过：12/12 编译、12/12 功能、73/73 cases、WarningFree 12/12、SanitizerPass 12/12，五项指标均为 1.0；其质量与聚合提交均为 `92bb1da`，aggregate 文件清单 SHA-256 为 `a6459fb64ed3c05102939c23e55638406c1d4b6034ad3875cb8c5066ce53c6df`。

**重要：**`baseline_v0_1_1_r3` 的 `results/runs/` 与 `results/aggregates/` 是 ignored disposable-worktree artifact，已在 2026-08-11 的分支清理中删除，不能假定它仍存在于 canonical workspace，也不得尝试覆盖或复用该 run ID。若需要可访问的质量证据，先在新的、干净的 disposable worktree 中使用一个全新的 run ID 重跑；aggregate 会把 24 份实际 baseline 输入快照写入 `inputs/baseline/`，并在 `provenance.json` 中以 source path、snapshot path、SHA-256 三元组绑定。

合并记录：Phase 0.5 合并提交为 `73660cb`；随后 `5b3a542` 修正了 `run_all.sh` 测试，使正常 pipeline 测试在 disposable 临时目录执行，同时保留 canonical 拒绝测试。当前 `master` 的完整测试为 144/144 通过。面向使用者的说明见 [`docs/phase-0-5-completion-report.md`](docs/phase-0-5-completion-report.md)。

## 6. 踩坑记录（务必先读，避免重复踩）

1. **macOS 系统代理劫持 requests**：Python `urllib.request.getproxies()` 会读 macOS 系统代理（本机 localhost:7897，Clash 类残留），导致 requests 请求被转发到不存在的代理 → 502/超时。**必须**在请求层禁用：`session = requests.Session(); session.trust_env = False`（generate.py 已做，勿删）。
2. **HF 下载**：直连 huggingface.co 极慢/卡死；xet 协议在镜像下报 401。用 `HF_ENDPOINT=https://hf-mirror.com HF_HUB_DISABLE_XET=1 hf download ...`。
3. **ssh 命令自杀陷阱**：`ssh host 'pkill -f "hf download"'` 会匹配到 ssh 自身的远程命令行（包含同字符串）→ 连接被杀（exit 255）。杀远程进程时用更精确模式或分两步。
4. **vLLM 首次请求 502**：服务刚启动时第一个请求触发 Triton JIT 编译，短暂返回 502/慢。warmup 一次（任意小请求）后正常；重试即可。
5. **bitsandbytes 后端**：vLLM 0.26 的 QUANTIZATION_METHODS 含 `bitsandbytes`，用 `--quantization bitsandbytes --dtype float16` 启动成功；2080 Ti (sm_75) 可用。若未来换 vLLM 版本，先验证后端列表。
6. **数据契约比 prompt 更硬**：c010 任务 description 写 "unsigned char"、签名给 `int` → 模型跟随 description 改了签名。**任务数据内部必须自洽**，prompt 里的签名要求只是软约束。

## 7. 任务数据规范（新增任务时强制）

- description 与 signature 类型/语义完全一致（无矛盾措辞）
- 所有调用方责任写成显式前置条件："You may assume ..."（指针有效性、取值范围、溢出边界）
- 测试用例覆盖：正常值、边界值（0/1/-1/最大值）、题目定义的异常输入
- result_format 与签名返回类型匹配（当前仅支持 `%d` 单值输出）
- 期望值必须与 description 逐字核对

## 8. 下一步工作（公共实验内核 → SafeC E0 → Baseline v0.2）

### 当前接手顺序

1. 公共内核已完成：`ExperimentSpec → DomainProfile → Generation/Evaluation/Training Target → Evidence/Signal → RunManifest`；`general_c/v1` 已通过冻结 baseline 兼容验收，详见 [`docs/experiment-kernel-acceptance.md`](docs/experiment-kernel-acceptance.md)。
2. Target 迁移验收已完成：只替换 inventory，ExperimentSpec、TaskSpec、Candidate 与指标逻辑保持不变。
3. 现在执行 SafeC E0 Task 1；SafeC 只新增 profile、任务与 oracle，不复制生成、远程执行、训练或发布逻辑，并继续遵守远程活动审批门。
4. 工业控制 v0.2 仍按下列顺序实施，作为 `industrial_control_c/v1` profile 接入公共内核。

### 工业控制 v0.2 预留路线

到达该阶段时先创建独立 v0.2 实施计划，再按以下顺序推进：

1. 定义可验证的工业控制 trace schema。
2. 实现 scan harness，保证同 trace 保存状态、不同 trace 隔离状态，并逐 scan 比对。
3. 用 3 个试点验证基础设施：状态保持、安全互锁、scan counter 伪时序；明确覆盖 N-1、N 与 reset 边界。
4. 试点退出门槛通过后，才扩展到 30 个 IndustrialControlBench-C 任务。

### Baseline 维护约束

1. 先阅读 [`docs/phase-0-5-completion-report.md`](docs/phase-0-5-completion-report.md) 与当前 v1 路线，确认本阶段只完成了评测加固，不是工业 trace 实验。
2. 不要在 canonical workspace 运行 `run_all.sh`；默认通道和质量通道都会拒绝执行。
3. 仅在确实需要新质量证据时创建 disposable worktree，确认 `git status --short` 为空，再用全新的 run ID 执行 `./run_all.sh --quality --run-id <id>`。
4. 不要把普通 C 风格重写、完整 MISRA 或未验证的安全声明混入公共内核、SafeC E0 或 v0.2 试点。

普通 C 模型输出的风格重写、完整 MISRA 合规和通用 lint 规则调优不属于 v0.2 前置条件。

## 9. 已知限制

- harness 不支持结构体/多返回值/字符串输出（trace 测试前必须扩展）
- 远程服务是 nohup 后台进程，机器重启后需手动重启（命令见 §3）
- git 仓库只有本机一份，无 remote
- 质量评估器**不是完整安全沙箱**。它提供临时工作目录、最小环境、资源限制和进程组清理，但没有 filesystem/network isolation；只能运行固定、已审阅语料，且 disposable workspace 内不得含敏感凭据。
- 完整 filesystem/network/container isolation 是后续独立子项目，不是 Baseline v0.1.1 已实现能力。
- ASan/UBSan 可用性依赖本机编译器与运行时；元数据中的 structured probe 决定 `SanitizerPass@1` 是否有有效分母。
- Immutable aggregate 发布要求 macOS `renameatx_np(RENAME_EXCL)` 或 Linux `renameat2(RENAME_NOREPLACE)`；缺少原子 no-replace 原语的平台会失败关闭。
- 尚无工业 trace schema、scan harness 或工业控制试点，这些属于 v0.2。

## 10. 交接验证清单

新 agent 接手后依次执行：

```bash
cd /Users/simon/CodingAgent
curl -s http://REMOTE_VLLM_HOST:8000/v1/models        # 只读：服务健康检查
find generated -name code.c -type f | wc -l          # 只读：应为 12
sed -n '1,160p' results/summary.json                 # 只读：确认 12 tasks、73/73 cases、三项指标均为 1.0
git log --oneline -n 12                              # 只读：检查近期历史或定位已知 baseline 提交

# 确定性回归测试在 disposable worktree 中执行，不访问远程模型
cd /path/to/disposable-worktree
/Users/simon/miniforge3/bin/python -m unittest discover -s tests -v
```
