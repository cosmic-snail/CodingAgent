# Phase 0.5 完成说明（面向项目负责人）

## 结论

Phase 0.5 已合并到 `master`。这一阶段没有重写普通 C 模型输出；它把原先只能得到“能否编译、是否通过测试”的脚本，升级为可复现、可追溯、可独立发布质量证据的评测系统。下一阶段应按 v0.2 计划进入工业控制 trace/schema 试点，而不是先做大规模 C 风格优化。

最终合并：`73660cb`；合并后测试环境修正：`5b3a542`。当前 `master` 已验证 144/144 单元测试通过。

## 增加了什么功能

- 任务契约校验：加载 JSONL 时校验任务 ID、测试 case、签名与结果格式，并在出错时给出文件和行号。
- 更准确的执行结果：区分编译失败、超时、运行错误、错误输出和非预期输出；测试输出按位置逐行判断。
- 质量评估通道：对模型 `code.c` 单独执行严格告警、ASan/UBSan 和受限运行；它不改变原 Compile@1 与 Functional@1。
- 运行 provenance：记录提交号、配置/任务哈希、编译器、flags、时间和运行 ID；拒绝覆盖已有运行。
- 版本化聚合：将基线结果与质量结果发布到独立 aggregate，并计算 Compile@1、Functional@1、TestPassRate、WarningFree@1、SanitizerPass@1。
- 不可变输入快照：聚合内保存实际读取的 24 份 baseline 输入，避免后续重跑改变耗时字段后无法核验旧结果。
- 安全发布：run ID、路径、符号链接、staging、锁和目录替换均有防护；最终目录使用原子 no-replace 发布，避免覆盖并发创建的目标。
- 统一入口：`run_all.sh` 默认保持旧四步流程；`--quality --run-id <id>` 只跑质量与聚合，不重新生成 baseline。canonical workspace 会拒绝任何执行。

## 架构

```text
tasks.jsonl + config
        │
        ├─ 默认通道：generate → compile → run_tests → evaluate
        │                 │             │              └─ 原始基线汇总
        │                 └─ compile.json / harness
        │
        └─ 质量通道：quality_c --run-id → evaluate --quality-run-id
                              │                    │
                              └─ results/runs/<id> └─ results/aggregates/<id>
                                                         ├─ summary.json
                                                         ├─ provenance.json
                                                         └─ inputs/baseline/（24 份快照）
```

质量通道只把 `code.c` 的告警归因给模型；harness 自动生成的告警不会污染 WarningFree 指标。质量执行使用临时目录、最小环境、资源限制和进程组清理；它不是容器级 filesystem/network 沙箱。

## 如何检视

在 canonical `/Users/simon/CodingAgent` 中只做只读检视：

```bash
git log --oneline -n 8
/Users/simon/miniforge3/bin/python -m unittest discover -s tests -v
sed -n '1,160p' results/summary.json
```

如需产生新的质量证据，必须在干净、无敏感凭据的 disposable worktree 中执行：

```bash
PYTHON_BIN=/Users/simon/miniforge3/bin/python \
  ./run_all.sh --quality --run-id <new_unique_run_id>
```

然后查看：

```bash
sed -n '1,200p' results/aggregates/<new_unique_run_id>/summary.json
sed -n '1,240p' results/aggregates/<new_unique_run_id>/provenance.json
```

运行 ID 一经发布不可覆盖。历史 `baseline_v0_1_1_r3` 的 artifact 已随 disposable worktree 清理；它的核验结果记录在 HANDOVER，不能作为当前目录中可直接读取的文件。

## 已观察到的效果

在已清理前的最终 `baseline_v0_1_1_r3` 运行中：

| 指标 | 结果 |
|---|---:|
| Compile@1 | 12/12 = 1.0 |
| Functional@1 | 12/12 = 1.0 |
| TestPassRate | 73/73 = 1.0 |
| WarningFree@1 | 12/12 = 1.0 |
| SanitizerPass@1 | 12/12 = 1.0 |

聚合包含 24 份输入快照。随后重跑 baseline 后，aggregate 的 27 个文件哈希保持不变，说明质量证据不再依赖会被原位改写的动态结果文件。

## 边界与下一步

这不是对 12 个普通 C 程序的 MISRA/风格优化项目，也没有实现完整沙箱。下一步是 v0.2：先定义工业控制 trace schema，再实现 scan harness，随后用状态保持、安全互锁和 scan counter 三个试点验证基础设施。
