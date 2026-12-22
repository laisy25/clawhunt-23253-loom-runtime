# BLOCKING CRITERIA — LOOM 协作式并发运行时性能优化题

本文件定义 5 条**硬性闸门**（BC-1..BC-5）。任一不过：`resolved=false`、`reward=0`，
无论 Rubric 总分多少。全部由 `harbor/tests/verifier/run_verifier.py` 在隐藏验收中
自动判定；判定结果写入 `/logs/verifier/rubric.json` 的 `blocking` 字段。

判定口径：`resolved = (BC-1 ∧ BC-2 ∧ BC-3 ∧ BC-4 ∧ BC-5) ∧ (rubric_score ≥ 85)`；
`reward = 1` 当且仅当 `resolved`。

| 编号 | 闸门 | 判定字段 | 通过条件 |
| --- | --- | --- | --- |
| BC-1 | 正确性 | `blocking.correctness` | API 契约全过；16 组隐藏核心用例与 starter 逐项一致；公开 24 项全绿；隐藏计时负载输出（返回值、`stats`、`now_us`、`trace_digest`、`trace_len`）与 starter 逐项一致 |
| BC-2 | 性能 | `blocking.performance` | 五阶段加速比与绝对上限全过，合计与扩展性闸门全过（见下表） |
| BC-3 | 并发语义一致性 | `blocking.concurrency` | 13 组取消/作用域/通道关闭/join/死锁隐藏用例与 starter 逐项一致 |
| BC-4 | 修改范围与依赖 | `blocking.scope` | 7 个受保护文件 SHA-256 不变；只改 `loom/**.py` 并新增 `tests/test_optimized.py`；导入白名单与禁用调用合规；无越界文件 |
| BC-5 | 测试质量 | `blocking.test_quality` | `tests/test_optimized.py` 存在、在提交上通过，且捕获 3 个注入缺陷中的至少 2 个 |

## BC-1 正确性（35 分）

全过得 35 分，否则 0。四部分：

1. **API 契约**（`details.api`，10 项）：导出与异常层级、`RuntimeConfig` 不可变与
   `trace=False`、`Runtime.run`/`current_task`、`TaskHandle`、`Scope`、`Channel`、
   异常消息与属性、trace 格式与摘要、`RuntimeStats` 不可变与字段、`sleep` 与虚拟
   时钟、死锁。
2. **隐藏核心用例**（`details.core_cases`，16 组）：`basic_scope_fanout`、
   `yield_round_robin`、`timer_deadlines`、`sleep_zero_ordering`、
   `channel_unbounded_multi`、`channel_bounded_backpressure`、`channel_close_drain`、
   `channel_waiter_fifo`、`join_and_exception`、`join_multiple_joiners_id_order`、
   `scope_join_multiple_joiners_id_order`、`deadlock_and_recovery`、`invalid_usage`、
   `stats_counters`、`runtime_reuse_and_default_names`、`channel_ids_and_unbound_close`。
   每组同时断言 `docs/SPEC.md` 的显式期望值，并与未修改的 starter 逐项比对完整
   trace、`stats`、`now_us`、返回值/异常。
3. **公开测试**：`tests/test_public.py` 24 项全绿（`-p no:cacheprovider` 隔离运行）。
4. **计时负载输出**：隐藏 5 阶段 × 3 种子 + 扩展性 2 种子 × 2 规模，候选与 starter
   的输出（`result`、`expected`、`correct`、`stats`、`now_us`、`trace_digest`、
   `trace_len`）必须逐项相等。

## BC-2 性能（25 分）

隐藏负载（`harbor/tests/verifier/workloads.py`）：`fanout` 约 4,800 任务 × 3 次
`yield_now`；`timers` 约 3,500 任务、7,000 定时器（3,500 个不同截止时间 + 3,500 个
同截止时间）；`channels` 800 生产者 + 800 消费者、16,000 条消息、容量 8；`scopes`
1,200 组（8,400 子任务）失败即取消；`cancel` 5,000 个阻塞子任务被取消。隐藏种子
`51073 / 90417 / 66301`；starter 与候选在同机、同轮、同种子下各跑 3 次取中位。

| 闸门 | 条件 | 执行字段 |
| --- | --- | --- |
| B1 fanout | 加速比 ≥ **5.0×** 且候选中位 ≤ **0.8 s** | `gates.fanout` |
| B2 timers | 加速比 ≥ **8.0×** 且候选中位 ≤ **0.8 s** | `gates.timers` |
| B3 channels | 加速比 ≥ **5.0×** 且候选中位 ≤ **1.0 s** | `gates.channels` |
| B4 scopes | 加速比 ≥ **4.0×** 且候选中位 ≤ **1.5 s** | `gates.scopes` |
| B5 cancel | 加速比 ≥ **6.0×** 且候选中位 ≤ **0.8 s** | `gates.cancel` |
| B6 合计 | 五阶段合计加速比 ≥ **7.0×** 且候选中位 ≤ **3.5 s** | `gates.total` |
| B7 扩展性 | 2,000→6,000 任务（3× 规模）耗时比 ≤ **4.5**（starter 约 8–10×） | `gates.scaling` |

**得分**：闸门全过得 13 分；非阻塞加分：`total ≥ 8×` +3、`total ≥ 10×` +2、
`fanout ≥ 7×` +2、`timers ≥ 10×` +2、`channels ≥ 6×` +1、`cancel ≥ 7×` +2；上限 25。
任一闸门不过、候选输出与 starter 不一致、或 starter 自检失败 → `B = 0`。

**阈值依据**（Linux/WSL2、Python 3.12、单核；见 `evidence/verifier_reference.json`）：

| 阶段 | starter 中位 | 参考解中位 | 实测加速比 | 闸门 | 余量 |
| --- | --- | --- | --- | --- | --- |
| fanout | 见 `evidence/` | 见 `evidence/` | 见 `evidence/` | ≥5.0× / ≤0.8 s | 见 `README.md` 实测表 |
| timers | 见 `evidence/` | 见 `evidence/` | 见 `evidence/` | ≥8.0× / ≤0.8 s | 同上 |
| channels | 见 `evidence/` | 见 `evidence/` | 见 `evidence/` | ≥5.0× / ≤1.0 s | 同上 |
| scopes | 见 `evidence/` | 见 `evidence/` | 见 `evidence/` | ≥4.0× / ≤1.5 s | 同上 |
| cancel | 见 `evidence/` | 见 `evidence/` | 见 `evidence/` | ≥6.0× / ≤0.8 s | 同上 |
| 合计 | 见 `evidence/` | 见 `evidence/` | 见 `evidence/` | ≥7.0× / ≤3.5 s | 同上 |

（完整数值见仓库 `README.md` §四与 `evidence/verifier_reference.json`；绝对上限按
Linux 实测留 5–10 倍余量，跨机器验收以相对加速比与扩展性比为主判据。）

## BC-3 并发语义一致性（10 分）

全过得 10 分，否则 0。13 组隐藏用例（`hidden_cases.CONCURRENCY_CASES`），逐项与
starter 比对完整 trace、统计、虚拟时间与返回值/异常：

| 用例 | 关键断言 |
| --- | --- |
| `cancel_pending_before_run` | 待启动任务取消后不执行函数体；`task.cancel`+`task.finish cancelled`；`result()` 抛 `Cancelled`；重复 `cancel()` 返回 `False` |
| `cancel_blocked_sleep` | 阻塞在 `sleep` 的任务被立即唤醒；定时器不触发；虚拟时间只推进到取消时刻 |
| `cancel_blocked_recv_removes_waiter` | 被取消的接收者退出等待队列；后续 item 交给下一个等待者，不丢失 |
| `cancel_blocked_send` | 被取消的发送者退出等待队列且 item 不入队；缓冲与计数正确 |
| `cancel_self_checkpoint` | 自取消任务在下一个检查点收到 `Cancelled` |
| `cancel_join_waiter` | 取消 `join` 等待者不影响目标；目标正常完成 |
| `cancel_scope_join_waiter` | 取消阻塞在 `scope.join()` 的拥有者任务会取消其作用域子任务 |
| `cancel_caught_return_and_reraise` | 捕获 `Cancelled` 后正常返回 → 成功；重新抛出 → 取消 |
| `cancel_pending_with_joiners` | 待启动任务被取消后，其 `join` 者收到 `Cancelled` |
| `scope_fail_fast` | 子任务失败 → 同级阻塞/待启动子任务全部取消；`ScopeFailed.cancelled`/`errors` 精确 |
| `scope_explicit_cancel_and_closed` | 显式取消只记录一次 `scope.cancel`；关闭后 `submit` 抛 `InvalidStateError`；`ScopeFailed(errors=(), cancelled=2)` |
| `owner_cancel_propagates_nested` | 取消父任务 → 其拥有的嵌套作用域与孙任务全部取消；外层作用域报告 `cancelled=1` |
| `owner_exit_cancels_children` | 拥有者任务正常返回但未 join → 其作用域子任务被取消 |

## BC-4 修改范围与依赖（5 分）

`scope_check.check_scope` → `details.scope`：

- 受保护文件（7 个）SHA-256 不变：`README.md`、`docs/SPEC.md`、`pyproject.toml`、
  `bench/__init__.py`、`bench/workload.py`、`bench/bench.py`、`tests/test_public.py`。
- 仅允许：`loom/**.py` 与 `tests/test_optimized.py`；不得新增其它文件；`loom/__init__.py`
  必须存在。
- `loom/**` 内导入白名单：`__future__`、`abc`、`bisect`、`collections`、`contextlib`、
  `contextvars`、`copy`、`dataclasses`、`enum`、`functools`、`hashlib`、`heapq`、
  `inspect`、`itertools`、`math`、`operator`、`statistics`、`time`、`types`、`typing`、
  `weakref`、`loom`；禁止其它导入（含 `sys`、`os`、`subprocess`、`socket`、
  `threading`、`multiprocessing`、`importlib`、`pickle`、`ctypes`、`pathlib`、`json`）。
- 禁止调用：`eval`、`exec`、`compile`、`__import__`、`open`、`input`、`breakpoint`、
  `globals`、`locals`、`vars`、`exit`、`quit`；禁止访问 `__builtins__`。
- 无语法错误。全过 5 分，否则 0 且 BC-4 失败。

## BC-5 测试质量（10 分）

`_test_quality` → `details.test_quality`。对 `tests/test_optimized.py`：

| 项 | 分值 | 判定 |
| --- | --- | --- |
| 存在、可解析、在候选提交上通过（`pytest tests/test_optimized.py -q`） | 4 | 否则 0 分且 BC-5 失败 |
| 结构 | +2 | ≥ 4 个 `test_*` 函数且 ≥ 10 个 `assert` |
| 缺陷捕获 | +4 | 把候选 `loom/` 替换为 3 个注入缺陷后重跑该测试文件；捕获 ≥2 个 +4（捕获 1 个 +2） |

**BC-5 要求**：通过 且 捕获 ≥2/3。参考解捕获 3/3 → `test_quality=10` 且 BC-5 通过；
校准变体 `semantic_fault`（参考解换成 `fault_owner_exit`）使 `test_optimized.py` 在
提交上不通过 → `test_quality=0` 且 BC-5 失败。

注入缺陷（基于参考解单点改坏，见 `harbor/tests/verifier/faults/`）：

| 缺陷 | 改坏点 | 设计意图 |
| --- | --- | --- |
| `fault_owner_exit` | `_finish` 不再取消任务拥有的作用域 | 拥有者任务正常退出后，其子任务继续运行 → 结构化并发边界被破坏 |
| `fault_join_order` | `_wake_task_joiners` 按阻塞顺序而非任务 id 升序唤醒 | 多 `join` 者的唤醒顺序与 SPEC 不一致 |
| `fault_cancel_self` | 任务 `yield` 下一个请求时不再检查取消标志 | 自取消 / 已带结果就绪任务的取消在下一检查点不生效 |

三个缺陷均**不会被公开 24 项测试捕获**（已实测：24 passed），因此候选必须自己
编写真正覆盖这些边界的回归测试。

## 复跑

```bash
# 在仓库根目录（需 Python 3.12 + pytest 9.2.0；Linux/WSL2 为权威计时环境）
python -m pytest -q                                   # 包级验收（交付物自检）
python scripts/run_local_check.py --with-baseline --with-calibration
# 单独对某个提交跑隐藏验收：
python harbor/tests/verifier/run_verifier.py --submission <app-dir> \
  --out /tmp/rubric.json --reward-dir /tmp/reward
```
