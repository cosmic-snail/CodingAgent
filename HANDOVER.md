# 交接文档 — LLM 工业控制代码生成实验（Phase 0 完成）

> 编写日期：2026-08-07
> 适用对象：接手本项目的 agent / 开发者
> 配套计划：[`plan/llm_coding_experiment_plan_v0.md`](plan/llm_coding_experiment_plan_v0.md)（权威路线图）
> 上一阶段交接要点：**Phase 0（通用 C 代码生成 Pipeline）已全部完成并验证**，下一步是 Phase 1（工业控制 Benchmark）。

---

## 1. 项目概览

研究目标：区分模型在 5 个层面的能力差距 —— 通用代码生成 → 工业控制推理 → PLC 语言（ST）→ PLC 时序语义 → 安全/形式化验证。

研究路线：

```
通用 C 代码生成 (Phase 0 ✅) → C 工业控制任务 (Phase 1) → C/ST 双语言对比 (Phase 2)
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

## 3. 远程推理服务（运行中 ✅）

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
src/evaluate.py              Compile@1 / Functional@1 / TestPassRate → results.csv + summary.json
run_all.sh                   一键全流程
generated/                   （gitignore）模型输出与编译产物
results/                     （gitignore）评测结果
```

**任务 JSONL 字段**：`id` / `category` / `language` / `title` / `description`（自然语言需求，含前置条件）/ `signature`（C 签名）/ `result_format`（printf 格式，如 `%d`）/ `tests`（`{call, expected, setup?}`，call 是 C 表达式，setup 是 case 内前置声明）。

**harness 机制**：每个测试 case 输出一行 `printf(result_format, call)`，run_tests 按行比对 stdout。**只支持单行输出**——这就是为什么目前全部用 `%d` 任务；多返回值/结构体任务需要先扩展 harness。

## 5. 运行手册

```bash
cd /Users/simon/CodingAgent
./run_all.sh                    # 一键：generate → compile → test → evaluate
python3 src/generate.py --task c001_max_of --force   # 单任务重生成
python3 src/generate.py --force                      # 全量重新生成（prompt/数据变化后必须）
python3 src/compile_c.py && python3 src/run_tests.py && python3 src/evaluate.py
```

指标（当前基线，2026-08-07，greedy 一次生成）：

| Compile@1 | Functional@1 | TestPassRate |
|---|---|---|
| 12/12 = 1.0000 | 12/12 = 1.0000 | 73/73 = 1.0000 |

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

## 8. 下一步工作（按计划 §18 顺序）

1. **Step 5：30 个 C Industrial Control Tasks**（计划 §5/§6）——三类各 ~10 个：
   - Basic Control（Start/Stop、Latch、Set/Reset、Alarm、Threshold…）
   - Industrial Logic（Forward/Reverse 互锁、Pump、Tank Filling、Conveyor…）
   - Temporal-Like（scan counter 模拟：delayed start/stop、debounce、watchdog、pulse…）
   - 统一接口 `void plc_scan(State *state, bool inputs..., bool *outputs...)`，每调用一次 = 一个 scan cycle
2. **Step 6：Input Trace Testing**（计划 §7）——多周期输入序列 → 期望输出序列，**需要先扩展 harness**：目前按行比对只支持无状态函数；trace 测试需要 (a) 支持结构体状态参数 (b) setup 执行多周期循环 (c) 输出序列按周期解析。建议在 run_tests.py 增加 trace 模式（每周期输出一行，逐行比对 + safety property 检查）。
3. 之后：Step 7 ST 迁移（同一批任务换 ST 后端）、Step 8 C vs ST 对比分析；prompt 策略实验（P0-P3，计划 §14）随时可并行。

## 9. 已知限制

- 错误分类的 timeout 路径未实测（逻辑简单，subprocess.TimeoutExpired）
- 无单元测试（tests/ 目录空）——evaluate 指标计算、extract 逻辑建议补测
- harness 不支持结构体/多返回值/字符串输出（trace 测试前必须扩展）
- 远程服务是 nohup 后台进程，机器重启后需手动重启（命令见 §3）
- git 仓库只有本机一份，无 remote

## 10. 交接验证清单

新 agent 接手后依次执行：

```bash
curl -s http://REMOTE_VLLM_HOST:8000/v1/models        # 服务存活
cd /Users/simon/CodingAgent
./run_all.sh                                        # 全流程可复现（结果应与 §5 基线一致）
git log --oneline                                   # 应见 4 个提交
```
