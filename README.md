# LLM Industrial Code Generation — Phase 0: C Code Benchmark Pipeline

大语言模型工业控制代码生成实验。
当前执行路线：[`plan/llm_coding_experiment_plan_v1.md`](plan/llm_coding_experiment_plan_v1.md)；原始研究方案：[`plan/llm_coding_experiment_plan_v0.md`](plan/llm_coding_experiment_plan_v0.md)。
已冻结基线：**Phase 0 / Baseline v0.1**。本阶段验证通用 C 代码生成的完整实验流水线：**生成 → 编译 → 测试 → 评估**。

## 架构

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
src/evaluate.py ──→ results/results.csv + results/summary.json
```

## 环境

- **推理端**：远程机 `REMOTE_VLLM_HOST`（RTX 2080 Ti 11GB, tailscale），`vllm` conda 环境
  - 模型：`Qwen/Qwen2.5-Coder-7B-Instruct`（本地 `~/models/Qwen2.5-Coder-7B-Instruct`）
  - 量化：vLLM `bitsandbytes` 4-bit（`--quantization bitsandbytes --dtype float16`）
  - 服务：OpenAI 兼容 API，`http://REMOTE_VLLM_HOST:8000/v1`，模型名 `qwen2.5-coder-7b-instruct`
  - 采样：greedy（`temperature=0`），保证可复现
- **评测端**：本机（macOS），`gcc` + Python 3（yaml/requests）

## 使用

```bash
# 一键全流程（生成→编译→测试→评估）
./run_all.sh

# 分步执行
python3 src/generate.py                       # 批量生成（--task 指定任务 / --force 重新生成）
python3 src/compile_c.py                      # 编译并记录 Compile@1
python3 src/run_tests.py                      # 运行测试
python3 src/evaluate.py                       # 汇总指标
```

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

错误分类（`results/results.csv` 的 `error_type` 列）：`compile_error` / `runtime_error` / `timeout` / `wrong_answer` / `pass`，分类逻辑已验证。

## 目录结构

```
configs/         模型与 pipeline 配置
data/general_c/  Phase 0 普通 C 任务（JSONL）
prompts/         prompt 模板（zero-shot）
src/             generate / extract_code / compile_c / run_tests / evaluate
generated/       模型输出（raw.json / output.txt / code.c / harness.c / test_bin / compile.json）
results/         results.csv + summary.json + 每任务测试明细
logs/            日志
```

## 备注

- 本机 macOS 系统代理（localhost:7897）会被 Python `getproxies()` 读取，`generate.py` 已通过
  `session.trust_env = False` 禁用，避免请求被错误转发。
- 远程机下载模型使用 hf-mirror.com 镜像 + `HF_HUB_DISABLE_XET=1`（直连 HF 与 xet 协议不可用）。
