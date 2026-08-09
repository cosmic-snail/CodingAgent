# Phase 0.5 Safety Evaluation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不修改 Baseline v0.1 原始生成结果和既有指标定义的前提下，建立可测试的任务契约校验、严格警告、sanitizer、安全结果分类和可复现运行记录，并发布 v1 权威路线图。

**Architecture:** 保留现有 `compile_c.py → run_tests.py → evaluate.py` 为基线通道；新增独立的 task-schema、quality/sanitizer 和 run-metadata 组件。所有新结果写入 `results/runs/<run_id>/`，聚合时读取但不覆盖历史 `results/summary.json`，从而使 Compile@1/Functional@1 与新质量指标互不污染。

**Tech Stack:** Python 3 标准库、PyYAML、requests、C11、macOS `cc`/Clang、AddressSanitizer、UndefinedBehaviorSanitizer、`unittest`、Git。

---

## 文件结构

本计划完成后新增或修改以下文件：

- Create: `plan/llm_coding_experiment_plan_v1.md` — 当前权威研究路线图。
- Modify: `HANDOVER.md` — 指向 v1，并说明 v0.1 已冻结、下一步为 Phase 0.5。
- Modify: `README.md` — 增加基线/质量双通道使用说明。
- Create: `src/task_schema.py` — 任务结构和可选严格契约校验。
- Create: `src/run_context.py` — run ID、文件哈希、Git/编译器元数据和版本化目录。
- Create: `src/quality_c.py` — 严格警告与 sanitizer 独立评价器。
- Modify: `src/extract_code.py` — 支持 CRLF fenced code，并由测试固定行为。
- Modify: `src/run_tests.py` — 抽出精确输出比较与进程错误分类。
- Modify: `src/evaluate.py` — 抽出纯聚合函数，并可合并质量通道指标。
- Modify: `configs/qwen25coder7b.yaml` — 增加 quality 配置，不改 baseline flags。
- Modify: `run_all.sh` — 保持原四步默认行为，增加显式可选质量运行入口。
- Create: `tests/test_extract_code.py` — 代码提取测试。
- Create: `tests/__init__.py` — 保证单文件 unittest 模块路径稳定。
- Create: `tests/test_task_schema.py` — 任务契约测试。
- Create: `tests/test_run_tests.py` — 输出、运行错误和超时分类测试。
- Create: `tests/test_evaluate.py` — 指标计算与多通道隔离测试。
- Create: `tests/test_quality_c.py` — 严格警告和 sanitizer 测试。
- Create: `tests/test_run_context.py` — run ID、哈希和元数据测试。

## Task 1：发布 v1 路线图并更新交接入口

**Files:**
- Create: `plan/llm_coding_experiment_plan_v1.md`
- Modify: `HANDOVER.md:1-6,111-127`
- Modify: `README.md:1-5`

- [ ] **Step 1：记录冻结生成代码的执行前哈希**

Run:

```bash
find generated -name code.c -type f -exec shasum -a 256 {} \; | sort > /tmp/codingagent_generated_hashes_before.txt
test "$(wc -l < /tmp/codingagent_generated_hashes_before.txt | tr -d ' ')" = "12"
```

Expected: 第二条命令退出码为 0，before 文件包含 12 行。该文件只用于本次执行验证，不提交 Git。

- [ ] **Step 2：创建 v1 权威路线图**

创建 `plan/llm_coding_experiment_plan_v1.md`，内容必须完整包含以下阶段表，不删除 v0 文件：

```markdown
# 大语言模型工业控制代码生成实验计划 v1

> 当前权威执行路线。原始方案保留在 `plan/llm_coding_experiment_plan_v0.md`。
> 详细设计见 `docs/superpowers/specs/2026-08-09-benchmark-v1-roadmap-design.md`。

## 设计原则

1. Baseline v0.1 的任务、Prompt、模型输出和指标冻结，不人工修复。
2. Compile@1、Functional@1、TestPassRate 保持原定义。
3. 严格警告、sanitizer 和控制安全使用独立评价通道。
4. 先验证 trace harness，再扩展到 30 个工业控制任务。
5. MISRA-C 不作为 Phase 0.5 阻塞条件。

## 实施顺序

| 里程碑 | 核心交付物 | 退出条件 |
|---|---|---|
| v0.1（已完成） | 12 个普通 C 任务与基础流水线 | 12/12 编译、12/12 功能、73/73 用例 |
| v0.1.1 | 评测器测试、任务契约、严格警告、ASan/UBSan、run metadata | 基线指标不变；不安全 fixture 可被识别；结果可追溯 |
| v0.2 | Trace schema、scan harness、3 个工业试点 | 状态隔离、逐 scan 比对、互锁和 N-1/N/reset 边界全部可测 |
| v0.3 | 30 个 IndustrialControlBench-C 任务 | 10 Basic + 10 Industrial + 10 Temporal-Like，全部通过数据校验 |
| v0.4 | 30 个等价 ST 任务和配对分析 | C/ST 共享语义 ID 与 trace，后端错误独立分类 |
| v0.5 | Timer、边沿、真实 scan 时序语义 | TemporalPass@1 和专用错误分类可复现 |
| v0.6 | Compiler/Test/Safety feedback repair | first-attempt 与 repaired 指标严格分开 |
| v1.0 | 完整 C/ST Benchmark、Prompt 对比和研究报告 | 所有表格可由版本化产物重建 |

## 指标分层

- 基线：Compile@1、Functional@1、TestPassRate
- C 质量：WarningFree@1、SanitizerPass@1
- 工业控制：StatefulCorrect@1、SafetyPass@1
- 时序：TemporalPass@1
- 修复：Repair Success Rate、Repair Iterations

## 当前工作

只执行 v0.1.1。完成其退出条件后，再为 v0.2 编写独立实施计划。
```

- [ ] **Step 3：更新 HANDOVER 的权威计划与当前阶段**

把开头的计划说明改为：

```markdown
> 原始计划：[`plan/llm_coding_experiment_plan_v0.md`](plan/llm_coding_experiment_plan_v0.md)
> 当前权威路线：[`plan/llm_coding_experiment_plan_v1.md`](plan/llm_coding_experiment_plan_v1.md)
> 当前状态：**Baseline v0.1 已冻结，正在进入 Phase 0.5 / Baseline v0.1.1。**
```

把“下一步工作”改成以下顺序：评测器单元测试 → task contract → strict/sanitizer lane → run metadata → 复现基线 → 为 v0.2 制订独立计划。保留原有环境、运行手册和踩坑记录。

- [ ] **Step 4：更新 README 入口**

将 README 第一段中的单一 v0 链接改为：

```markdown
大语言模型工业控制代码生成实验：

- 当前执行路线：[`plan/llm_coding_experiment_plan_v1.md`](plan/llm_coding_experiment_plan_v1.md)
- 原始研究方案：[`plan/llm_coding_experiment_plan_v0.md`](plan/llm_coding_experiment_plan_v0.md)
- 已冻结基线：Phase 0 / Baseline v0.1
```

- [ ] **Step 5：验证文档引用**

Run:

```bash
rg -n 'llm_coding_experiment_plan_v[01]\.md|Baseline v0\.1|Phase 0\.5' README.md HANDOVER.md plan/llm_coding_experiment_plan_v1.md
git diff --check
```

Expected: 三个文档都能找到 v1；v0 文件未修改；`git diff --check` 无输出。

- [ ] **Step 6：提交文档入口**

```bash
git add plan/llm_coding_experiment_plan_v1.md HANDOVER.md README.md
git commit -m "docs: publish benchmark v1 execution roadmap"
```

## Task 2：为代码提取器建立测试并修复 CRLF 兼容性

**Files:**
- Create: `tests/__init__.py`
- Create: `tests/test_extract_code.py`
- Modify: `src/extract_code.py:10`

- [ ] **Step 1：创建测试包标记**

创建空文件 `tests/__init__.py`。

- [ ] **Step 2：写入失败测试**

创建 `tests/test_extract_code.py`：

```python
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from extract_code import extract_c_code


class ExtractCodeTests(unittest.TestCase):
    def test_prefers_c_block(self):
        text = "before\n```python\nprint(1)\n```\n```c\nint f(void) { return 1; }\n```"
        self.assertEqual(extract_c_code(text), "int f(void) { return 1; }")

    def test_uses_untagged_block_as_second_choice(self):
        text = "```\nint f(void) { return 2; }\n```"
        self.assertEqual(extract_c_code(text), "int f(void) { return 2; }")

    def test_falls_back_to_trimmed_text(self):
        self.assertEqual(extract_c_code("  int f(void) { return 3; }  "),
                         "int f(void) { return 3; }")

    def test_empty_text_returns_empty_string(self):
        self.assertEqual(extract_c_code(""), "")

    def test_accepts_crlf_fence(self):
        text = "```c\r\nint f(void) { return 4; }\r\n```"
        self.assertEqual(extract_c_code(text), "int f(void) { return 4; }")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 3：运行测试确认 CRLF 用例失败**

Run:

```bash
python3 -m unittest tests.test_extract_code -v
```

Expected: 前四项通过，`test_accepts_crlf_fence` 失败。

- [ ] **Step 4：实现最小修复**

把 `src/extract_code.py` 的正则改为：

```python
FENCE_RE = re.compile(r"```([a-zA-Z]*)\r?\n(.*?)```", re.DOTALL)
```

- [ ] **Step 5：运行测试确认通过**

Run:

```bash
python3 -m unittest tests.test_extract_code -v
```

Expected: 5 tests，全部 `ok`。

- [ ] **Step 6：提交**

```bash
git add tests/__init__.py tests/test_extract_code.py src/extract_code.py
git commit -m "test: cover C code extraction edge cases"
```

## Task 3：建立任务 Schema 与严格契约校验

**Files:**
- Create: `src/task_schema.py`
- Create: `tests/test_task_schema.py`
- Modify: `src/utils.py:24-32`

- [ ] **Step 1：写入失败测试**

创建 `tests/test_task_schema.py`：

```python
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from task_schema import TaskValidationError, validate_tasks


def valid_task():
    return {
        "id": "c001",
        "category": "basic",
        "language": "c",
        "title": "Identity",
        "description": "Return x.",
        "signature": "int identity(int x)",
        "result_format": "%d",
        "tests": [{"call": "identity(1)", "expected": "1"}],
        "contract": {
            "valid_inputs": "x is any value representable by int",
            "memory": "no pointer inputs",
            "overflow": "no arithmetic is required",
            "invalid_inputs": "none",
        },
    }


class TaskSchemaTests(unittest.TestCase):
    def test_accepts_complete_contract(self):
        validate_tasks([valid_task()], require_contract=True)

    def test_legacy_mode_accepts_missing_contract(self):
        task = valid_task()
        del task["contract"]
        validate_tasks([task], require_contract=False)

    def test_strict_mode_rejects_missing_contract(self):
        task = valid_task()
        del task["contract"]
        with self.assertRaisesRegex(TaskValidationError, "contract"):
            validate_tasks([task], require_contract=True)

    def test_rejects_duplicate_ids(self):
        with self.assertRaisesRegex(TaskValidationError, "duplicate task id"):
            validate_tasks([valid_task(), valid_task()], require_contract=True)

    def test_rejects_empty_tests(self):
        task = valid_task()
        task["tests"] = []
        with self.assertRaisesRegex(TaskValidationError, "tests"):
            validate_tasks([task], require_contract=True)

    def test_rejects_incomplete_contract(self):
        task = valid_task()
        del task["contract"]["overflow"]
        with self.assertRaisesRegex(TaskValidationError, "overflow"):
            validate_tasks([task], require_contract=True)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2：运行测试确认模块不存在**

Run:

```bash
python3 -m unittest tests.test_task_schema -v
```

Expected: FAIL，包含 `ModuleNotFoundError: No module named 'task_schema'`。

- [ ] **Step 3：实现任务校验器**

创建 `src/task_schema.py`：

```python
"""Validation for benchmark task records."""

GENERAL_FIELDS = (
    "id", "category", "language", "title", "description",
    "signature", "result_format", "tests",
)
CONTRACT_FIELDS = ("valid_inputs", "memory", "overflow", "invalid_inputs")


class TaskValidationError(ValueError):
    """Raised when a task record violates the benchmark contract."""


def _require_text(record: dict, field: str, context: str) -> None:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise TaskValidationError(f"{context}: {field} must be non-empty text")


def validate_task(task: dict, require_contract: bool = False) -> None:
    if not isinstance(task, dict):
        raise TaskValidationError("task must be an object")
    context = f"task {task.get('id', '<missing>')}"
    for field in GENERAL_FIELDS:
        if field not in task:
            raise TaskValidationError(f"{context}: missing {field}")
    for field in GENERAL_FIELDS[:-1]:
        _require_text(task, field, context)
    if task["language"] != "c":
        raise TaskValidationError(f"{context}: language must be c")
    tests = task["tests"]
    if not isinstance(tests, list) or not tests:
        raise TaskValidationError(f"{context}: tests must be a non-empty list")
    for index, case in enumerate(tests):
        if not isinstance(case, dict):
            raise TaskValidationError(f"{context}: test {index} must be an object")
        _require_text(case, "call", f"{context} test {index}")
        if "expected" not in case:
            raise TaskValidationError(f"{context} test {index}: missing expected")
    contract = task.get("contract")
    if require_contract and not isinstance(contract, dict):
        raise TaskValidationError(f"{context}: contract must be an object")
    if isinstance(contract, dict):
        for field in CONTRACT_FIELDS:
            _require_text(contract, field, f"{context} contract")


def validate_tasks(tasks: list[dict], require_contract: bool = False) -> None:
    seen = set()
    for task in tasks:
        validate_task(task, require_contract=require_contract)
        task_id = task["id"]
        if task_id in seen:
            raise TaskValidationError(f"duplicate task id: {task_id}")
        seen.add(task_id)
```

- [ ] **Step 4：让 loader 默认保持历史兼容**

把 `src/utils.py` 中的 `load_tasks` 改为：

```python
def load_tasks(path: Path, require_contract: bool = False) -> list[dict]:
    """Load and validate JSONL benchmark tasks."""
    from task_schema import validate_tasks

    tasks = []
    with open(path, encoding="utf-8") as f:
        for line_number, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                tasks.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_number}: invalid JSON: {exc.msg}") from exc
    validate_tasks(tasks, require_contract=require_contract)
    return tasks
```

- [ ] **Step 5：验证严格与兼容模式**

Run:

```bash
python3 -m unittest tests.test_task_schema -v
python3 -c 'import sys; sys.path.insert(0,"src"); from pathlib import Path; from utils import load_tasks; print(len(load_tasks(Path("data/general_c/tasks.jsonl"))))'
```

Expected: 6 tests 全部通过；第二条输出 `12`。

- [ ] **Step 6：提交**

```bash
git add src/task_schema.py src/utils.py tests/test_task_schema.py
git commit -m "feat: validate benchmark task contracts"
```

## Task 4：使功能测试比较与错误分类可单元测试

**Files:**
- Create: `tests/test_run_tests.py`
- Modify: `src/run_tests.py:19-64`

- [ ] **Step 1：写入输出比较失败测试**

创建 `tests/test_run_tests.py`：

```python
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from run_tests import compare_output, run_task


TASK = {
    "id": "fixture",
    "tests": [
        {"call": "f(1)", "expected": "1"},
        {"call": "f(2)", "expected": "2"},
    ],
}


class CompareOutputTests(unittest.TestCase):
    def test_exact_output_passes(self):
        result = compare_output(TASK, "1\n2\n")
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["passed"], 2)

    def test_missing_line_fails(self):
        result = compare_output(TASK, "1\n")
        self.assertEqual(result["verdict"], "wrong_answer")
        self.assertEqual(result["tests"][1]["got"], "<no output>")

    def test_extra_line_fails(self):
        result = compare_output(TASK, "1\n2\nDEBUG\n")
        self.assertEqual(result["verdict"], "unexpected_output")
        self.assertEqual(result["extra_output"], ["DEBUG"])


class RunTaskTests(unittest.TestCase):
    @patch("run_tests.subprocess.run")
    def test_timeout_is_classified(self, run):
        run.side_effect = subprocess.TimeoutExpired(cmd=["fixture"], timeout=0.1)
        result = run_task(TASK, Path("fixture"), 0.1)
        self.assertEqual(result["verdict"], "timeout")

    @patch("run_tests.subprocess.run")
    def test_nonzero_exit_is_runtime_error(self, run):
        run.return_value = subprocess.CompletedProcess(
            args=["fixture"], returncode=3, stdout="", stderr="boom")
        result = run_task(TASK, Path("fixture"), 0.1)
        self.assertEqual(result["verdict"], "runtime_error")
        self.assertEqual(result["stderr"], "boom")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2：运行测试确认缺少 compare_output**

Run:

```bash
python3 -m unittest tests.test_run_tests -v
```

Expected: FAIL，导入 `compare_output` 失败。

- [ ] **Step 3：抽出精确输出比较函数**

在 `src/run_tests.py` 的 `run_task` 前加入：

```python
def compare_output(task: dict, stdout: str) -> dict:
    got_lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    tests = task["tests"]
    results = []
    passed = 0
    for index, test in enumerate(tests):
        expected = str(test["expected"]).strip()
        got = got_lines[index] if index < len(got_lines) else "<no output>"
        ok = got == expected
        passed += int(ok)
        results.append({
            "case": index,
            "call": test["call"],
            "expected": expected,
            "got": got,
            "pass": ok,
        })
    extra_output = got_lines[len(tests):]
    if extra_output:
        verdict = "unexpected_output"
    elif passed == len(tests):
        verdict = "pass"
    else:
        verdict = "wrong_answer"
    return {
        "verdict": verdict,
        "tests": results,
        "passed": passed,
        "total": len(tests),
        "extra_output": extra_output,
    }
```

将 `run_task` 中从 `got_lines =` 到 verdict 计算的代码替换为：

```python
    comparison = compare_output(task, proc.stdout)
    return {
        "task_id": task["id"],
        **comparison,
        "elapsed_s": round(elapsed, 3),
        "stderr": (proc.stderr.strip() or "")[:2000],
    }
```

- [ ] **Step 4：运行测试**

Run:

```bash
python3 -m unittest tests.test_run_tests -v
```

Expected: 5 tests 全部通过。

- [ ] **Step 5：验证历史二进制结果不变**

Run:

```bash
python3 src/run_tests.py
python3 src/evaluate.py
```

Expected: 12 个任务仍为 pass；Functional@1 = 1.0000；TestPassRate = 1.0000。

- [ ] **Step 6：提交**

```bash
git add src/run_tests.py tests/test_run_tests.py
git commit -m "test: make runtime verdicts deterministic"
```

## Task 5：抽出纯指标聚合并固定历史指标定义

**Files:**
- Create: `tests/test_evaluate.py`
- Modify: `src/evaluate.py:18-101`

- [ ] **Step 1：写入失败测试**

创建 `tests/test_evaluate.py`：

```python
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from evaluate import summarize_rows


class EvaluateTests(unittest.TestCase):
    def test_baseline_metrics_use_all_attempted_tasks(self):
        rows = [
            {"id": "a", "category": "basic", "compile": "1", "functional": "1",
             "passed": 2, "total": 2, "error_type": "pass"},
            {"id": "b", "category": "basic", "compile": "1", "functional": "0",
             "passed": 1, "total": 2, "error_type": "wrong_answer"},
            {"id": "c", "category": "stateful", "compile": "0", "functional": "0",
             "passed": 0, "total": 0, "error_type": "compile_error"},
        ]
        summary = summarize_rows(rows)
        self.assertEqual(summary["Compile@1"], 0.6667)
        self.assertEqual(summary["Functional@1"], 0.3333)
        self.assertEqual(summary["TestPassRate"], 0.75)

    def test_quality_metrics_are_independent(self):
        rows = [
            {"id": "a", "category": "basic", "compile": "1", "functional": "1",
             "passed": 1, "total": 1, "error_type": "pass"},
        ]
        quality = {"a": {"warning_free": False, "sanitizer_pass": True}}
        summary = summarize_rows(rows, quality)
        self.assertEqual(summary["Compile@1"], 1.0)
        self.assertEqual(summary["WarningFree@1"], 0.0)
        self.assertEqual(summary["SanitizerPass@1"], 1.0)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2：运行测试确认 summarize_rows 不存在**

Run:

```bash
python3 -m unittest tests.test_evaluate -v
```

Expected: FAIL，导入 `summarize_rows` 失败。

- [ ] **Step 3：实现纯聚合函数**

在 `src/evaluate.py` 的 `main` 前加入：

```python
def summarize_rows(rows: list[dict], quality_by_task: dict | None = None) -> dict:
    n = len(rows)
    n_compile = sum(int(row["compile"]) for row in rows)
    n_functional = sum(int(row["functional"]) for row in rows)
    passed_tests = sum(int(row.get("passed", 0)) for row in rows)
    total_tests = sum(int(row.get("total", 0)) for row in rows)
    errors = Counter(row["error_type"] for row in rows)
    by_category = defaultdict(lambda: {"n": 0, "compile": 0, "functional": 0})
    for row in rows:
        category = by_category[row["category"]]
        category["n"] += 1
        category["compile"] += int(row["compile"])
        category["functional"] += int(row["functional"])
    summary = {
        "total_tasks": n,
        "Compile@1": round(n_compile / n, 4) if n else 0,
        "Functional@1": round(n_functional / n, 4) if n else 0,
        "TestPassRate": round(passed_tests / total_tests, 4) if total_tests else 0,
        "test_cases": {"passed": passed_tests, "total": total_tests},
        "error_distribution": dict(errors),
        "by_category": {
            name: {
                "n": values["n"],
                "Compile@1": round(values["compile"] / values["n"], 4),
                "Functional@1": round(values["functional"] / values["n"], 4),
            }
            for name, values in sorted(by_category.items())
        },
    }
    if quality_by_task is not None:
        attempted = len(quality_by_task)
        warning_free = sum(bool(item["warning_free"]) for item in quality_by_task.values())
        sanitizer_pass = sum(bool(item["sanitizer_pass"]) for item in quality_by_task.values())
        summary["quality_tasks"] = attempted
        summary["WarningFree@1"] = round(warning_free / attempted, 4) if attempted else 0
        summary["SanitizerPass@1"] = round(sanitizer_pass / attempted, 4) if attempted else 0
    return summary
```

修改 `main` 构造的每个 row，使其在写 CSV 前同时保留整数 `passed` 和 `total`；调用 `summarize_rows(rows)` 生成现有 summary。写 CSV 时只选择原有字段，确保 CSV 格式不变。

具体改动为：所有 `no_generation` 和 `compile_error` row 增加 `"passed": 0, "total": 0`；成功编译的 row 增加 `"passed": passed, "total": total`。把错误顺序更新为：

```python
ERROR_ORDER = [
    "compile_error", "runtime_error", "timeout", "unexpected_output",
    "wrong_answer", "pass",
]
```

写 CSV 时使用显式投影，避免内部字段进入历史 CSV：

```python
    csv_fields = [
        "id", "category", "compile", "functional",
        "test_pass_rate", "error_type", "note",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=csv_fields)
        writer.writeheader()
        writer.writerows(
            {field: row[field] for field in csv_fields}
            for row in rows
        )
```

- [ ] **Step 4：运行指标测试和历史评价**

Run:

```bash
python3 -m unittest tests.test_evaluate -v
python3 src/evaluate.py
python3 -c 'import json; s=json.load(open("results/summary.json")); assert s["Compile@1"] == s["Functional@1"] == s["TestPassRate"] == 1.0; print(s["test_cases"])'
```

Expected: 2 tests 通过；最后输出 `{'passed': 73, 'total': 73}`。

- [ ] **Step 5：提交**

```bash
git add src/evaluate.py tests/test_evaluate.py
git commit -m "refactor: isolate benchmark metric aggregation"
```

## Task 6：建立版本化运行上下文

**Files:**
- Create: `src/run_context.py`
- Create: `tests/test_run_context.py`

- [ ] **Step 1：写入失败测试**

创建 `tests/test_run_context.py`：

```python
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from run_context import file_sha256, make_run_id, write_run_metadata


class RunContextTests(unittest.TestCase):
    def test_run_id_is_utc_and_filesystem_safe(self):
        now = datetime(2026, 8, 9, 7, 5, 4, tzinfo=timezone.utc)
        self.assertEqual(make_run_id(now), "20260809T070504Z")

    def test_file_hash_is_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.txt"
            path.write_text("abc", encoding="utf-8")
            self.assertEqual(
                file_sha256(path),
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            )

    def test_metadata_is_written_without_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            metadata = {"run_id": "fixed", "git_commit": "abc"}
            path = write_run_metadata(run_dir, metadata)
            self.assertEqual(json.loads(path.read_text()), metadata)
            with self.assertRaises(FileExistsError):
                write_run_metadata(run_dir, metadata)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2：运行测试确认模块不存在**

Run:

```bash
python3 -m unittest tests.test_run_context -v
```

Expected: FAIL，包含 `ModuleNotFoundError`。

- [ ] **Step 3：实现运行上下文**

创建 `src/run_context.py`：

```python
"""Versioned run directories and reproducibility metadata."""
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def make_run_id(now: datetime | None = None) -> str:
    instant = now or datetime.now(timezone.utc)
    return instant.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def command_output(command: list[str]) -> str:
    proc = subprocess.run(command, capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def collect_run_metadata(
    run_id: str,
    config_path: Path,
    tasks_path: Path,
    compiler: str,
    baseline_flags: list[str],
    strict_flags: list[str],
    sanitizer_flags: list[str],
) -> dict:
    return {
        "run_id": run_id,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": command_output(["git", "rev-parse", "HEAD"]),
        "config_path": str(config_path),
        "config_sha256": file_sha256(config_path),
        "tasks_path": str(tasks_path),
        "tasks_sha256": file_sha256(tasks_path),
        "compiler": compiler,
        "compiler_version": command_output([compiler, "--version"]).splitlines()[0],
        "baseline_flags": baseline_flags,
        "strict_flags": strict_flags,
        "sanitizer_flags": sanitizer_flags,
    }


def write_run_metadata(run_dir: Path, metadata: dict) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "metadata.json"
    with open(path, "x", encoding="utf-8") as stream:
        json.dump(metadata, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return path
```

- [ ] **Step 4：运行测试**

Run:

```bash
python3 -m unittest tests.test_run_context -v
```

Expected: 3 tests 全部通过。

- [ ] **Step 5：提交**

```bash
git add src/run_context.py tests/test_run_context.py
git commit -m "feat: record reproducible experiment run metadata"
```

## Task 7：实现严格警告与 sanitizer 评价器

**Files:**
- Create: `src/quality_c.py`
- Create: `tests/test_quality_c.py`
- Modify: `configs/qwen25coder7b.yaml`

- [ ] **Step 1：增加独立质量配置**

在 `configs/qwen25coder7b.yaml` 的 `pipeline` 后新增顶层配置；不要修改现有 `pipeline.compile_flags`：

```yaml
quality:
  strict_flags:
    - "-std=c11"
    - "-O0"
    - "-Wall"
    - "-Wextra"
    - "-Wpedantic"
    - "-Wconversion"
    - "-Wshadow"
  sanitizer_flags:
    - "-std=c11"
    - "-O1"
    - "-g"
    - "-fsanitize=address,undefined"
    - "-fno-omit-frame-pointer"
  runtime_env:
    ASAN_OPTIONS: "detect_leaks=0:halt_on_error=1"
    UBSAN_OPTIONS: "halt_on_error=1:print_stacktrace=1"
```

- [ ] **Step 2：写入核心质量评价测试**

创建 `tests/test_quality_c.py`：

```python
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from quality_c import compile_source, probe_sanitizer_support, run_sanitized_binary


CC = shutil.which("cc") or shutil.which("gcc")


@unittest.skipUnless(CC, "C compiler required")
class QualityCTests(unittest.TestCase):
    def test_strict_compile_records_warning(self):
        source = "int main(void) { int unused; return 0; }\n"
        with tempfile.TemporaryDirectory() as tmp:
            result = compile_source(
                CC, source, Path(tmp) / "strict_bin",
                ["-std=c11", "-Wall", "-Wextra"],
            )
        self.assertTrue(result["compile_success"])
        self.assertFalse(result["warning_free"])

    def test_clean_source_is_warning_free(self):
        source = "int main(void) { return 0; }\n"
        with tempfile.TemporaryDirectory() as tmp:
            result = compile_source(
                CC, source, Path(tmp) / "strict_bin",
                ["-std=c11", "-Wall", "-Wextra"],
            )
        self.assertTrue(result["warning_free"])

    def test_undefined_behavior_is_detected_when_supported(self):
        flags = ["-std=c11", "-O1", "-fsanitize=undefined"]
        if not probe_sanitizer_support(CC, flags):
            self.skipTest("undefined behavior sanitizer unavailable")
        source = "#include <limits.h>\nint main(void) { volatile int x = INT_MAX; return x + 1; }\n"
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "unsafe_bin"
            compiled = compile_source(CC, source, binary, flags)
            self.assertTrue(compiled["compile_success"])
            result = run_sanitized_binary(
                binary, 2.0,
                {"UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1"},
            )
        self.assertFalse(result["sanitizer_pass"])
        self.assertEqual(result["verdict"], "sanitizer_finding")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 3：运行测试确认模块不存在**

Run:

```bash
python3 -m unittest tests.test_quality_c -v
```

Expected: FAIL，包含 `ModuleNotFoundError: No module named 'quality_c'`。

- [ ] **Step 4：实现可测试的编译和 sanitizer 核心**

创建 `src/quality_c.py`，先写入以下核心函数：

```python
"""Independent strict-warning and sanitizer assessment for generated C."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from compile_c import build_harness, strip_main
from run_context import collect_run_metadata, make_run_id, write_run_metadata
from utils import REPO, load_config, load_tasks, tasks_file_from


def compile_source(compiler: str, source: str, binary: Path, flags: list[str]) -> dict:
    source_path = binary.with_suffix(".c")
    source_path.write_text(source, encoding="utf-8")
    proc = subprocess.run(
        [compiler, *flags, str(source_path), "-o", str(binary)],
        capture_output=True,
        text=True,
    )
    diagnostics = proc.stderr.strip()
    return {
        "compile_success": proc.returncode == 0,
        "returncode": proc.returncode,
        "warning_free": proc.returncode == 0 and not diagnostics,
        "diagnostics": diagnostics[:10000],
    }


def probe_sanitizer_support(compiler: str, flags: list[str]) -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        result = compile_source(
            compiler,
            "int main(void) { return 0; }\n",
            Path(tmp) / "probe",
            flags,
        )
        return result["compile_success"]


def run_sanitized_binary(binary: Path, timeout_s: float, runtime_env: dict) -> dict:
    env = os.environ.copy()
    env.update(runtime_env)
    try:
        proc = subprocess.run(
            [str(binary)], capture_output=True, text=True,
            timeout=timeout_s, env=env,
        )
    except subprocess.TimeoutExpired:
        return {
            "verdict": "timeout",
            "sanitizer_pass": False,
            "returncode": None,
            "stdout": "",
            "stderr": "",
        }
    stderr = proc.stderr.strip()
    finding = proc.returncode != 0 or "runtime error:" in stderr or "AddressSanitizer" in stderr
    return {
        "verdict": "sanitizer_finding" if finding else "pass",
        "sanitizer_pass": not finding,
        "returncode": proc.returncode,
        "stdout": proc.stdout[:10000],
        "stderr": stderr[:10000],
    }
```

- [ ] **Step 5：运行核心测试**

Run:

```bash
python3 -m unittest tests.test_quality_c -v
```

Expected: clean 和 warning 测试通过；UBSan 可用时第三项通过，不可用时明确显示 skipped。

- [ ] **Step 6：实现批量 CLI，不覆盖基线产物**

在 `src/quality_c.py` 追加：

```python
def assess_task(
    compiler: str,
    task: dict,
    code: str,
    task_dir: Path,
    strict_flags: list[str],
    sanitizer_flags: list[str],
    runtime_env: dict,
    timeout_s: float,
    sanitizer_supported: bool,
) -> dict:
    task_dir.mkdir(parents=True, exist_ok=False)
    harness = build_harness(task, strip_main(code))
    strict = compile_source(compiler, harness, task_dir / "strict_bin", strict_flags)
    if sanitizer_supported:
        sanitized_compile = compile_source(
            compiler, harness, task_dir / "sanitized_bin", sanitizer_flags)
        if sanitized_compile["compile_success"]:
            sanitized_run = run_sanitized_binary(
                task_dir / "sanitized_bin", timeout_s, runtime_env)
        else:
            sanitized_run = {
                "verdict": "sanitizer_compile_error",
                "sanitizer_pass": False,
                "returncode": sanitized_compile["returncode"],
                "stdout": "",
                "stderr": sanitized_compile["diagnostics"],
            }
    else:
        sanitized_compile = {"compile_success": False, "unsupported": True}
        sanitized_run = {
            "verdict": "sanitizer_unsupported",
            "sanitizer_pass": False,
            "returncode": None,
            "stdout": "",
            "stderr": "",
        }
    return {
        "task_id": task["id"],
        "warning_free": strict["warning_free"],
        "sanitizer_pass": sanitized_run["sanitizer_pass"],
        "strict": strict,
        "sanitizer_compile": sanitized_compile,
        "sanitizer_run": sanitized_run,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Assess generated C quality")
    parser.add_argument("--config", default=str(REPO / "configs" / "qwen25coder7b.yaml"))
    parser.add_argument("--run-id")
    args = parser.parse_args()

    config_path = Path(args.config)
    config = load_config(config_path)
    pipe = config["pipeline"]
    quality = config["quality"]
    tasks_path = tasks_file_from(pipe)
    tasks = load_tasks(tasks_path)
    compiler = shutil.which("cc") or shutil.which("gcc")
    if compiler is None:
        print("[quality] ERROR: no C compiler found", file=sys.stderr)
        return 1

    run_id = args.run_id or make_run_id()
    run_dir = REPO / pipe["results_dir"] / "runs" / run_id
    quality_dir = run_dir / "quality"
    if run_dir.exists():
        print(f"[quality] ERROR: run already exists: {run_id}", file=sys.stderr)
        return 2

    metadata = collect_run_metadata(
        run_id, config_path, tasks_path, compiler,
        pipe["compile_flags"], quality["strict_flags"], quality["sanitizer_flags"],
    )
    sanitizer_supported = probe_sanitizer_support(compiler, quality["sanitizer_flags"])
    metadata["sanitizer_supported"] = sanitizer_supported
    write_run_metadata(run_dir, metadata)

    generated_dir = REPO / pipe["generated_dir"]
    rows = []
    for task in tasks:
        code_path = generated_dir / task["id"] / "code.c"
        if not code_path.exists():
            rows.append({
                "task_id": task["id"], "warning_free": False,
                "sanitizer_pass": False, "verdict": "no_generation",
            })
            continue
        result = assess_task(
            compiler, task, code_path.read_text(encoding="utf-8"),
            quality_dir / task["id"], quality["strict_flags"],
            quality["sanitizer_flags"], quality.get("runtime_env", {}),
            pipe.get("test_timeout_seconds", 5), sanitizer_supported,
        )
        (quality_dir / task["id"] / "quality.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rows.append({
            "task_id": task["id"],
            "warning_free": result["warning_free"],
            "sanitizer_pass": result["sanitizer_pass"],
            "verdict": result["sanitizer_run"]["verdict"],
        })
    (run_dir / "quality_summary.json").write_text(
        json.dumps({"run_id": run_id, "tasks": rows}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[quality] {len(rows)} task(s) -> {run_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 7：验证独立质量运行**

Run:

```bash
python3 src/quality_c.py --run-id phase0_5_smoke
test -f results/runs/phase0_5_smoke/metadata.json
test -f results/runs/phase0_5_smoke/quality_summary.json
python3 -c 'import json; p=json.load(open("results/runs/phase0_5_smoke/quality_summary.json")); assert len(p["tasks"]) == 12; print(p["run_id"], len(p["tasks"]))'
```

Expected: 输出 `phase0_5_smoke 12`；历史 `results/summary.json` 未改变。

- [ ] **Step 8：提交**

```bash
git add src/quality_c.py tests/test_quality_c.py configs/qwen25coder7b.yaml
git commit -m "feat: add independent C safety assessment lane"
```

## Task 8：把质量指标合并到版本化汇总

**Files:**
- Modify: `src/evaluate.py`
- Modify: `tests/test_evaluate.py`

- [ ] **Step 1：增加质量结果读取失败测试**

在 `tests/test_evaluate.py` 中加入：

```python
import json
import tempfile

from evaluate import load_quality_results


class QualityResultTests(unittest.TestCase):
    def test_loads_quality_rows_by_task_id(self):
        payload = {
            "run_id": "run1",
            "tasks": [
                {"task_id": "a", "warning_free": True, "sanitizer_pass": False},
                {"task_id": "b", "warning_free": False, "sanitizer_pass": True},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quality_summary.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            rows = load_quality_results(path)
        self.assertEqual(rows["a"]["warning_free"], True)
        self.assertEqual(rows["b"]["sanitizer_pass"], True)
```

- [ ] **Step 2：运行测试确认函数不存在**

Run:

```bash
python3 -m unittest tests.test_evaluate -v
```

Expected: FAIL，导入 `load_quality_results` 失败。

- [ ] **Step 3：实现读取和 CLI 参数**

在 import 区增加：

```python
import argparse
from pathlib import Path
```

在 `src/evaluate.py` 中加入：

```python
def load_quality_results(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {row["task_id"]: row for row in payload["tasks"]}
```

将 `main` 开头改为接受 `--quality-run-id`：

```python
    parser = argparse.ArgumentParser(description="Aggregate benchmark results")
    parser.add_argument("--quality-run-id")
    args = parser.parse_args()
```

未提供时保持原输出路径和原 summary；提供时：

```python
    run_dir = results_dir / "runs" / args.quality_run_id
    quality_path = run_dir / "quality_summary.json"
    if not quality_path.exists():
        print(f"[evaluate] ERROR: missing {quality_path}", file=sys.stderr)
        return 2
    quality_by_task = load_quality_results(quality_path)
    summary = summarize_rows(rows, quality_by_task)
    output_summary_path = run_dir / "summary.json"
    output_summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
```

默认分支仍将原 summary 写入 `results/summary.json`。质量分支不得覆盖该文件。

- [ ] **Step 4：运行单元测试和双通道集成验证**

Run:

```bash
python3 -m unittest tests.test_evaluate -v
python3 src/evaluate.py --quality-run-id phase0_5_smoke
python3 -c 'import json; b=json.load(open("results/summary.json")); q=json.load(open("results/runs/phase0_5_smoke/summary.json")); assert b["Compile@1"] == q["Compile@1"] == 1.0; assert "WarningFree@1" not in b; assert "WarningFree@1" in q; print(q["WarningFree@1"], q["SanitizerPass@1"])'
```

Expected: 所有测试通过；打印两个质量指标；基线 summary 不含质量字段。

- [ ] **Step 5：提交**

```bash
git add src/evaluate.py tests/test_evaluate.py
git commit -m "feat: aggregate quality metrics without baseline drift"
```

## Task 9：增加可选质量入口、完整回归和交接说明

**Files:**
- Modify: `run_all.sh`
- Modify: `README.md`
- Modify: `HANDOVER.md`

- [ ] **Step 1：为一键脚本增加显式质量开关**

在 `run_all.sh` 参数处理前加入：

```bash
QUALITY=0
RUN_ID=""
GEN_ARGS=()
while (($#)); do
  case "$1" in
    --quality)
      QUALITY=1
      shift
      ;;
    --run-id)
      if (($# < 2)); then
        echo "--run-id requires a value" >&2
        exit 2
      fi
      RUN_ID="$2"
      shift 2
      ;;
    *)
      GEN_ARGS+=("$1")
      shift
      ;;
  esac
done
```

把生成调用改成：

```bash
python3 src/generate.py "${GEN_ARGS[@]}"
```

在原四步之后加入：

```bash
if ((QUALITY)); then
  if [[ -z "$RUN_ID" ]]; then
    RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)"
  fi
  echo "=== [5/5] quality ==="
  python3 src/quality_c.py --run-id "$RUN_ID"
  python3 src/evaluate.py --quality-run-id "$RUN_ID"
fi
```

默认 `./run_all.sh` 必须仍只执行原四步。

- [ ] **Step 2：更新 README 运行方式**

在“使用”部分增加：

```markdown
# 保持历史定义的四步基线
./run_all.sh

# 在同一不可变生成代码上附加质量/安全评价
./run_all.sh --quality --run-id phase0_5_001

# 只运行本地单元测试，不需要远程模型
python3 -m unittest discover -s tests -v
```

明确说明：`results/summary.json` 是历史兼容汇总；质量运行写入 `results/runs/<run_id>/`；WarningFree@1 和 SanitizerPass@1 不参与 Compile@1。

- [ ] **Step 3：更新 HANDOVER 当前状态与限制**

在 Phase 0.5 完成后将当前状态写为：

```markdown
**Baseline v0.1.1 已完成：**历史功能基线保持不变；严格警告和 sanitizer 使用独立通道；评测器具备本地自动化测试。下一步是 Baseline v0.2（Trace schema、scan harness、3 题试点）。
```

保留以下限制：完整 MISRA-C 未纳入、sanitizer 结果依赖记录的工具链、工业 trace 尚未实现。

- [ ] **Step 4：运行全部单元测试**

Run:

```bash
python3 -m unittest discover -s tests -v
```

Expected: 代码提取 5 项、Schema 6 项、运行分类 5 项、评价至少 3 项、run context 3 项、quality 3 项；除工具链不支持的 sanitizer 测试可以显示 skipped 外，其余全部通过。

- [ ] **Step 5：重新执行基线编译、测试和评价**

Run:

```bash
python3 src/compile_c.py
python3 src/run_tests.py
python3 src/evaluate.py
```

Expected:

```text
Compile@1     = 1.0000 (12/12)
Functional@1  = 1.0000 (12/12)
TestPassRate  = 1.0000 (73/73)
```

- [ ] **Step 6：执行最终质量运行**

Run:

```bash
python3 src/quality_c.py --run-id baseline_v0_1_1
python3 src/evaluate.py --quality-run-id baseline_v0_1_1
python3 -c 'import json; m=json.load(open("results/runs/baseline_v0_1_1/metadata.json")); s=json.load(open("results/runs/baseline_v0_1_1/summary.json")); assert m["run_id"] == "baseline_v0_1_1"; assert s["total_tasks"] == 12; assert "WarningFree@1" in s and "SanitizerPass@1" in s; print(json.dumps(s, indent=2))'
```

Expected: 12 个任务均有质量记录；summary 同时含历史和质量指标；原始生成代码无变化。

- [ ] **Step 7：验证原始生成代码未被修改**

Run:

```bash
git status --short
find generated -name code.c -type f -exec shasum -a 256 {} \; | sort > /tmp/codingagent_generated_hashes_after.txt
diff -u /tmp/codingagent_generated_hashes_before.txt /tmp/codingagent_generated_hashes_after.txt
```

Expected: Git 状态只包含本 Task 的文档/脚本修改；`diff -u` 无输出，证明 12 份原始生成代码未改变。两个哈希文件不提交 Git。

- [ ] **Step 8：提交 Phase 0.5 完成状态**

```bash
git add run_all.sh README.md HANDOVER.md
git commit -m "docs: complete phase 0.5 safety evaluation gate"
```

- [ ] **Step 9：最终检查提交范围**

Run:

```bash
git status --short --branch
git log --oneline --decorate -10
git diff HEAD~1 --check
```

Expected: 工作区干净；最近提交与各 Task 的提交信息一致；无空白错误。不要提交 `generated/`、`results/`、`logs/` 或 `/tmp` 哈希文件。

---

## Phase 0.5 完成定义

只有同时满足以下条件，才可以开始 Baseline v0.2 的实施计划：

1. 历史 12/12、12/12、73/73 指标可复现；
2. baseline 与 quality 结果目录和指标定义彼此隔离；
3. warning fixture 和 UB fixture 能被正确分类；
4. evaluator 的关键成功/失败路径具备自动化测试；
5. 每个质量运行记录 Git、任务集、配置、编译器与 flags；
6. 原始模型输出未被修改；
7. v1 路线、README 和 HANDOVER 状态一致。
