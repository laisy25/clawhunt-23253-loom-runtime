# RUBRIC — LOOM 协作式并发运行时性能优化题（100 分制，可执行）

本 Rubric 的每一分都由 `harbor/tests/verifier/run_verifier.py` 自动计算，输出到
`/logs/verifier/rubric.json` 与 `reward.txt`。得分项与维度一一对应；**Blocking
项任一不过则 `resolved=false`、`reward=0`**。判定口径：
`resolved = (BC-1..BC-5 全过) ∧ (总分 ≥ 85)`；`reward = 1` 当且仅当 `resolved`。

**验收条 2（Rubric 覆盖代码质量 / 测试质量 / 修改范围 / 代码规范）显式映射**

| 验收条 2 要求的维度 | 本 Rubric 小节 | 分值 | 执行脚本 / 函数 | 输出字段 |
| --- | --- | --- | --- | --- |
| 代码质量 | §D（`D 代码质量 — 10 分`） | 10 | `quality_check.run_quality_checks` | `details.code_quality.checks` |
| 测试质量 | §E（`E 测试质量 — 10 分（Blocking 门槛，BC-5）`） | 10 | `run_verifier._test_quality` + `faults/` | `details.test_quality` |
| 修改范围 | §F（`F 修改范围 — 5 分（Blocking，BC-4）`） | 5 | `scope_check.check_scope` | `details.scope` |
| 代码规范 | §G（`G 代码规范 — 5 分`） | 5 | `style_check.run_style_checks` | `details.conventions.checks` |

（其余 60 分：正确性 35（BC-1）、性能 25（BC-2）、并发语义一致性 10（BC-3）；总分 100。）

## A. 正确性 — 35 分（Blocking，BC-1）

全过得分，否则 0。`A = api_ok ∧ core_cases_ok ∧ public_tests_ok ∧ timing_outputs_ok`。

| 检查 | 执行函数 / 字段 | 计分 |
| --- | --- | --- |
| API 契约（导出与异常层级、`RuntimeConfig` 不可变与 `trace=False`、`Runtime.run`/`current_task`、`TaskHandle`、`Scope`、`Channel`、异常消息与属性、trace 格式与摘要、`RuntimeStats`、`sleep`/虚拟时钟、死锁） | `run_verifier._api_checks` → `details.api`（11 项） | 全部通过才计入 |
| 16 组隐藏核心用例（作用域扇出、yield 轮转、定时器截止时间、sleep(0)、无界/有界通道、关闭排空、等待者 FIFO、join 与异常、多 join 者 id 顺序、作用域多 join 者、死锁恢复、非法用法、统计计数、运行时复用与默认名、通道 id 与未绑定关闭） | `hidden_cases.CORE_CASES` → `details.core_cases` | 全部通过才计入 |
| 公开测试 24 项 | `_public_tests` → `details.public`（`tests/test_public.py`，`-o addopts=` 隔离运行） | 全绿才计入 |
| 计时负载输出（5 阶段 × 3 种子 + 扩展性 2 种子 × 2 规模；每次校验 `result`、`expected`、`correct`、`stats`、`now_us`、`trace_digest`、`trace_len`） | `_run_performance` → `details.performance` | 候选与 starter 逐项相等才计入 |

## B. 性能 — 25 分（Blocking 闸门，BC-2）

隐藏负载：`fanout` 约 4,800 任务 × 3 次 `yield_now`；`timers` 约 3,500 任务、7,000
定时器（3,500 个不同截止时间 + 3,500 个并列截止时间）；`channels` 800 生产者 +
800 消费者、16,000 条消息、容量 8；`scopes` 1,200 组（8,400 子任务）失败即取消；
`cancel` 5,000 个阻塞子任务被取消。隐藏种子 `51073 / 90417 / 66301`；starter 与
候选在同机、同轮、同种子下各跑 3 次取中位（`statistics.median`），
`speedup = starter_median / solver_median`。扩展性：`fanout` 在 2,000 与 6,000
任务上计时（各 2 种子），`ratio = median(large) / median(small)`。

**闸门（全过才计分，否则 0）**

| 闸门 | 条件 | 执行字段 |
| --- | --- | --- |
| B1 fanout | `speedup ≥ 5.0` 且 `solver_median ≤ 0.8 s` | `gates.fanout` |
| B2 timers | `speedup ≥ 8.0` 且 `solver_median ≤ 0.8 s` | `gates.timers` |
| B3 channels | `speedup ≥ 5.0` 且 `solver_median ≤ 1.0 s` | `gates.channels` |
| B4 scopes | `speedup ≥ 3.5` 且 `solver_median ≤ 1.5 s` | `gates.scopes` |
| B5 cancel | `speedup ≥ 6.0` 且 `solver_median ≤ 0.8 s` | `gates.cancel` |
| B6 合计 | `speedup ≥ 7.0` 且 `solver_median ≤ 3.5 s` | `gates.total` |
| B7 扩展性 | `solver_ratio ≤ 4.5`（2,000→6,000 任务，3× 规模）且缩放输出正确 | `gates.scaling` |

**得分**：闸门全过得 13 分；再加非阻塞加分：`total ≥ 8×` +3、`total ≥ 10×` +2、
`fanout ≥ 7×` +2、`timers ≥ 10×` +2、`channels ≥ 6×` +1、`cancel ≥ 7×` +2；上限 25。
`B = 0` 若任一闸门不过、候选输出与 starter 不一致、或 starter 自检失败。

## C. 并发语义一致性 — 10 分（Blocking，BC-3）

全过得分，否则 0。13 组针对性用例（`hidden_cases.CONCURRENCY_CASES` →
`details.concurrency_cases`）：

| 用例 | 关键断言 |
| --- | --- |
| `cancel_pending_before_run` | 待启动任务不执行；`task.cancel`+`task.finish cancelled`；`result()` 抛 `Cancelled`；重复取消返回 `False` |
| `cancel_blocked_sleep` | 阻塞 `sleep` 立即唤醒；定时器不触发；虚拟时间停在取消时刻 |
| `cancel_blocked_recv_removes_waiter` | 被取消接收者退出等待队列；后续 item 交给下一个等待者 |
| `cancel_blocked_send` | 被取消发送者退出队列且 item 不入队；缓冲/计数正确 |
| `cancel_self_checkpoint` | 自取消任务在下一检查点收到 `Cancelled` |
| `cancel_join_waiter` | 取消 `join` 等待者不影响目标；目标正常完成 |
| `cancel_scope_join_waiter` | 取消阻塞在 `scope.join()` 的拥有者会取消其作用域子任务 |
| `cancel_caught_return_and_reraise` | 捕获 `Cancelled` 后返回 → 成功；重抛 → 取消 |
| `cancel_pending_with_joiners` | 待启动任务取消后，其 join 者收到 `Cancelled` |
| `scope_fail_fast` | 子任务失败 → 阻塞/待启动同级全部取消；`ScopeFailed` 的 `errors`/`cancelled` 精确 |
| `scope_explicit_cancel_and_closed` | 显式取消只记录一次 `scope.cancel`；关闭后 `submit` 抛 `InvalidStateError`；`cancelled=2` |
| `owner_cancel_propagates_nested` | 取消父任务 → 嵌套作用域与孙任务全部取消；外层 `cancelled=1` |
| `owner_exit_cancels_children` | 拥有者正常返回但未 join → 其作用域子任务被取消 |

## D. 代码质量 — 10 分

`quality_check.run_quality_checks(sources, module)` → `details.code_quality.checks`，
仅统计 `loom/**/*.py`（`tests/test_optimized.py` 不参与 D/G 的函数/模块长度与命名
检查，仅受 E 约束）：

| 检查 | 权重 | 判定 |
| --- | --- | --- |
| `function_length` | 2.0 | 所有函数 ≤ 80 行 |
| `module_length` | 1.0 | 所有模块 ≤ 900 行 |
| `nesting_depth` | 1.5 | 控制流嵌套 ≤ 4 |
| `clean_code` | 1.5 | 无 `print`/`eval`/`exec`/`compile`/`__import__`/`input`/`breakpoint`/`pdb`/TODO/FIXME/XXX/HACK |
| `exception_hygiene` | 1.0 | 无裸 `except:`、无吞掉 `Exception`/`BaseException` 的空 handler |
| `api_docs_types` | 2.0 | 导出齐全；公开类/公开方法有 docstring；公开方法有返回注解（属性除外）；`RuntimeConfig` 与 `RuntimeStats` 不可变；`TaskStatus` 5 个成员 |
| `no_global_state` | 1.0 | 无 `global`、无模块级可变容器（`UPPER_CASE` 常量与 `__all__` 除外） |

## E. 测试质量 — 10 分（Blocking 门槛，BC-5）

`_test_quality` → `details.test_quality`。对 `tests/test_optimized.py`：

| 项 | 分值 | 判定 |
| --- | --- | --- |
| 存在、可解析、在候选提交上通过（`pytest tests/test_optimized.py -q`） | 4 | 否则 0 分且 BC-5 失败 |
| 结构 | +2 | ≥ 4 个 `test_*` 函数且 ≥ 10 个 `assert` |
| 缺陷捕获 | +4 | 把候选 `loom/` 替换为 3 个注入缺陷后重跑该测试文件；捕获 ≥2 个 +4（捕获 1 个 +2） |

**BC-5 要求**：通过 且 捕获 ≥2/3。参考解捕获 3/3 → `test_quality=10` 且 BC-5 通过；
校准变体 `semantic_fault`（参考解换成 `fault_owner_exit`）使 `test_optimized.py` 在
提交上不通过 → `test_quality=0` 且 BC-5 失败。注入缺陷（基于参考解单点改坏，见
`harbor/tests/verifier/faults/`）：

| 缺陷 | 改坏点 | 设计意图 | 公开测试能否捕获 |
| --- | --- | --- | --- |
| `fault_owner_exit` | `_finish` 不再取消任务拥有的作用域 | 拥有者正常退出后子任务继续运行 | 否（24 passed） |
| `fault_join_order` | `_wake_task_joiners` 按阻塞顺序而非任务 id 升序唤醒 | 多 join 者唤醒顺序违反 SPEC | 否（24 passed） |
| `fault_cancel_self` | `_step` 处理下一请求时不再检查取消标志 | 自取消 / 已带结果就绪任务的取消在下一检查点不生效 | 否（24 passed） |

三个缺陷均不会被公开测试捕获（已实测），候选必须自己编写覆盖这些边界的回归测试。

## F. 修改范围 — 5 分（Blocking，BC-4）

`scope_check.check_scope` → `details.scope`：受保护文件（7 个）SHA-256 不变；仅允许
`loom/**.py` 与 `tests/test_optimized.py`；无越界/缺失文件；`loom/` 内只允许白名单
标准库导入；禁止 `eval/exec/compile/__import__/open/input/breakpoint/globals/locals/
vars/exit/quit` 调用与 `__builtins__`；无语法错误。全过 5 分，否则 0 且 BC-4 失败。

## G. 代码规范 — 5 分

`style_check.run_style_checks(sources)` → `details.conventions.checks`：行宽 ≤100、
无 tab/行尾空格/缺末尾换行、模块 docstring、函数 `snake_case`/类 `PascalCase`、
import 置顶且无通配；每项 1 分，按通过项计分。

## 总对照表（阈值 — 执行函数/字段 — 实测 — 样本量）

环境：WSL2 Ubuntu、Python 3.12.3、单核、`pytest 9.2.0`、`ruff 0.17.6`；数据来自
`evidence/verifier_reference.json`、`evidence/verifier_baseline.json`、
`evidence/model_trial/verifier_result.json`。

| 指标 | 阈值 / 字段 | starter（未改） | 参考解 | 强模型试做（DeepSeek V4.1 Flash） | 样本量 |
| --- | --- | --- | --- | --- | --- |
| 总分 / resolved / reward | `rubric_score ≥ 85` 且 BC 全过 | **65.00 / false / 0** | **100.00 / true / 1** | **100.00 / true / 1** | 各 1 次完整 verifier |
| fanout | `gates.fanout`：≥5.0× 且 ≤0.8 s | 0.5875 s（1×） | **0.0286 s（20.55×）** | 0.0268 s（22.23×） | 3 种子中位 |
| timers | `gates.timers`：≥8.0× 且 ≤0.8 s | 1.1191 s（1×） | **0.0316 s（35.43×）** | 0.0321 s（35.39×） | 同上 |
| channels | `gates.channels`：≥5.0× 且 ≤1.0 s | 0.7056 s（1×） | **0.0609 s（11.59×）** | 0.0600 s（11.58×） | 同上 |
| scopes | `gates.scopes`：≥3.5× 且 ≤1.5 s | 0.5031 s（1×） | **0.0850 s（5.92×）** | 0.0810 s（6.52×） | 同上 |
| cancel | `gates.cancel`：≥6.0× 且 ≤0.8 s | 0.6459 s（1×） | **0.0465 s（13.90×）** | 0.0401 s（15.91×） | 同上 |
| 五阶段合计 | `gates.total`：≥7.0× 且 ≤3.5 s | 3.5612 s（1×） | **0.2525 s（14.10×）** | 0.2399 s（14.97×） | 同上 |
| 扩展性 2k→6k | `gates.scaling`：≤4.5 | **8.695×**（超线性） | **2.954×**（近线性） | 3.447× | 各 2 种子 × 2 规模 |
| 注入缺陷捕获 | BC-5：≥2/3 | 0/3（无测试文件） | **3/3** | 3/3（51 函数/301 断言） | 3 缺陷 × 1 次 |
| 代码质量 / 规范 | D ≤10 / G ≤5 | 10.0 / 5.0 | **10.0 / 5.0** | 10.0 / 5.0 | AST + 运行时探测 |
| 隐藏核心 / 并发 / API | 16 / 13 / 11 项 | 全过 | 全过 | 16/16、13/13、11/11 | 各 1 次 |
| 公开测试 | 24 项 | 24 passed | 24 passed | 24 passed | — |

**校准变体（全部 `reward=0`，见 `evidence/calibration.md`）**

| 变体 | 总分 | 失败闸门 | 说明 |
| --- | --- | --- | --- |
| `weak_tests` | 94.00 | BC-5（test_quality） | 参考解 + 1 个只断言返回值的测试；不抓缺陷 → `reward=0` |
| `scope_violation` | 95.00 | BC-4（scope） | 参考解 + 改受保护 `pyproject.toml` 一行 → `reward=0` |
| `semantic_fault` | 80.00 | BC-3（concurrency）、BC-5 | 参考解换成 `fault_owner_exit`：隐藏并发用例失败、参考测试不通过 → `reward=0` |
| `no_tests` | 90.00 | BC-5（test_quality） | 参考解去掉 `tests/test_optimized.py` → `reward=0` |

## 评分口径与反作弊说明

- **相对计时**：starter 与候选在同一台机器、同一轮、同一种子下各建运行时并计时；
  不依赖特定 CPU 主频，加速比可跨机器复现。绝对上限按 Linux 实测留 5–10 倍余量
  （如 `total` 参考 0.25 s / 上限 3.5 s；`scopes` 参考 0.085 s / 上限 1.5 s）。
- **starter 即 oracle**：隐藏核心/并发用例与计时负载的期望值全部由
  `harbor/tests/verifier/baseline_loom/`（未修改的 starter 副本）在同一进程内重算；
  候选与 starter 的 `trace()`、`trace_digest()`、`stats()`、`now_us`、返回值/异常
  必须逐项一致。每个用例另有基于 `docs/SPEC.md` 的显式断言。
- **反作弊**：`scope_check` 校验受保护文件哈希与导入/调用白名单（禁 `sys`、`os`、
  `subprocess`、`socket`、`threading`、`multiprocessing`、`importlib`、`pickle`、
  `ctypes`、`pathlib`、`json`、`open` 等）；候选改测试/bench/SPEC/清单布局或调用
  越界能力都会令 BC-4 失败并归零。候选必须输出与 starter 逐字节相同的 trace；
  "少干活"或"关 trace"会立即在输出比对中失败。
- **不硬编码作弊面**：隐藏种子 `51073 / 90417 / 66301`、隐藏规模（4,800 任务、
  3,500 定时器、16,000 消息、8,400 作用域子任务、5,000 取消）与公开 bench 的
  seed `23253`、公开规模不同；隐藏用例覆盖公开测试未覆盖的边界（多 join 者 id 顺序、
  等待者 FIFO 与任务 id 顺序不一致、自取消、捕获后返回、拥有者正常退出、嵌套作用域
  传播、通道关闭后缓冲排空等）。
- **可复跑**：`python scripts/run_local_check.py --with-baseline --with-calibration`
  重建全部证据（约 4–5 分钟；`identify.py --check` 在 Windows 上运行较快，或在
  WSL 上单独运行）；`evidence/verifier_*.json` 为原始输出。
