# LOOM 行为契约（SPEC）

本文件是 LOOM 运行时**唯一权威的行为定义**。任何优化都必须与它逐条一致：
外部可观察行为包括返回值、异常类型与消息、任务状态、虚拟时间、`RuntimeStats`
以及**规范事件 trace**。`tests/test_public.py` 是契约的公开样例；隐藏验收使用
未修改的 starter 作为 oracle，在隐藏场景上逐项比对上述全部输出。

## 1. 模型与术语

- **任务（task）**：一个生成器函数 `fn(*args)`。运行时调用它得到 generator，之后
  反复 `send`/`throw` 驱动。生成器每次 `yield` 的值必须是一个**请求对象**
  （见 §2.3），运行时处理后把结果 `send` 回生成器；`return v` 使任务成功，
  返回 `v`；抛异常使任务失败。
- **虚拟时钟**：整数微秒 `now_us`，初值 0。只有在就绪队列为空、需要触发定时器
  时才推进到最近的活动定时器截止时间。真实时间不影响任何行为。
- **协作式单线程**：任意时刻只有一个任务在运行；任务在 `yield` 处让出。
- **就绪队列**：FIFO。入队顺序决定后续执行顺序。
- **id 分配**（每个 `Runtime` 独立，从 1 开始）：
  - 任务 `t1, t2, ...`：按 `submit` 顺序（含 `Scope.submit` 与 `Runtime.run` 的根任务）；
  - 作用域 `s1, s2, ...`：按 `create_scope` 顺序；
  - 通道 `c1, c2, ...`：按**首次绑定**顺序（首次被某个任务 `send`/`recv`/`close` 使用，
    或在任务内 `close`）；未绑定的 `Channel.id` 为 `None`。一个通道只能属于一个
    `Runtime`，跨 Runtime 使用会得到 `InvalidStateError`。
- **默认名字**：任务 `task-<id>`，作用域 `scope-<id>`；显式 `name` 必须是 `str`。

## 2. 公开 API

### 2.1 导出（`import loom`）

`Runtime`、`RuntimeConfig`、`RuntimeStats`、`TaskHandle`、`TaskStatus`、`Scope`、
`Channel`、`LoomError`、`Cancelled`、`ChannelClosed`、`ScopeFailed`、`DeadlockError`、
`TaskNotDone`、`InvalidStateError`、`sleep`、`yield_now`、`check_cancelled`、`join`、
`current_task`。

### 2.2 `Runtime`

```python
Runtime(config: RuntimeConfig | None = None)
  .now -> float                 # now_us / 1_000_000
  .now_us -> int
  .submit(fn, *args, name=None) -> TaskHandle
  .run(fn, *args, name=None) -> Any
  .run_until_idle() -> None
  .create_scope(name=None) -> Scope
  .stats() -> RuntimeStats
  .trace() -> tuple[str, ...]
  .trace_digest() -> str        # sha256("\n".join(trace).encode("utf-8")).hexdigest()
```

- `RuntimeConfig` 是 frozen dataclass，字段 `trace: bool = True`。`trace=False` 时
  不记录 trace（`trace()` 为 `()`，`digest` 为空串的 SHA-256），其余行为与统计不变。
- `submit` 立即创建任务并入就绪队列（状态 `PENDING`），不运行；`run_until_idle`
  或 `run` 才驱动。`fn` 不可调用时 `submit` 抛 `TypeError`。
- `run(fn, ...)`：提交根任务（`scope=None`），驱动到空闲，然后返回根任务结果；
  根任务失败/取消则抛出对应异常；死锁则抛 `DeadlockError`。在任务内调用
  `run`/`run_until_idle` 抛 `InvalidStateError("runtime is already running")`。
- `run_until_idle()`：驱动调度器直到没有就绪任务、没有活动定时器；若仍有未完成
  任务则抛 `DeadlockError`（见 §3.7）。空闲时再次调用直接返回 `None`。
- `create_scope(name=None)`：创建作用域。在任务内调用时当前任务即**拥有者**；
  在任务外（主线程）调用时没有拥有者。`name` 非 `str` 抛 `TypeError`。
- `Runtime` 可复用：多次 `run`/`run_until_idle` 共享 id 序列、虚拟时钟、trace 与统计。
- `stats()` 返回 frozen dataclass `RuntimeStats`，字段见 §5。

### 2.3 请求与辅助函数

| 写法 | 含义 | 恢复时得到 |
| --- | --- | --- |
| `yield loom.sleep(seconds)` | 在当前虚拟时间上安排定时器，阻塞到截止时间 | `None` |
| `yield loom.yield_now()` | 当前任务排到就绪队列尾部 | `None` |
| `yield loom.check_cancelled()` | 取消检查点，不阻塞 | `None` |
| `yield loom.join(handle)` | 等待任务 `handle` 完成并沿用其结果/异常 | 目标返回值，或抛出目标异常 |
| `yield channel.send(item)` | 向通道发送；缓冲满时阻塞 | `None` |
| `yield channel.recv()` | 从通道接收；缓冲空时阻塞 | 收到的 item |
| `yield scope.join()` | 等待作用域全部子任务完成 | 子任务结果列表（提交顺序），或 `ScopeFailed` |

- 所有请求对象都是不透明的；任务 `yield` 非请求值（如 `42`）时，运行时向该任务
  抛出 `InvalidStateError("unsupported request: <类型名>")`（可被任务捕获）。
- `sleep(seconds)`：`seconds` 必须是非负有限 `int`/`float`（`bool` 不算），否则在
  调用时抛 `ValueError("sleep seconds must be a finite non-negative number")`。
  截止时间 `deadline_us = now_us + int(round(seconds * 1_000_000))`（Python `round`）。
- `join(handle)`：`handle` 不是 `TaskHandle` 时抛 `TypeError("join() expects a TaskHandle")`。
  在任务内 `join` 自己抛 `InvalidStateError("join() cannot target the current task")`；
  跨 Runtime 抛 `InvalidStateError("task belongs to another runtime")`。
- `current_task()`：当前正在执行的任务句柄，任务外为 `None`。
- 每个请求（含 `check_cancelled`）都是**取消检查点**：处理请求前若当前任务已被
  请求取消，则向任务抛出 `Cancelled`（见 §3.5）。

### 2.4 `TaskHandle` 与 `TaskStatus`

`TaskStatus` 枚举：`PENDING`、`RUNNING`、`SUCCEEDED`、`FAILED`、`CANCELLED`
（值分别为 `"pending"`、`"running"`、`"succeeded"`、`"failed"`、`"cancelled"`）。

- 属性：`id`、`name`、`scope`（`Scope | None`）、`status`、`done`、`cancelled`。
- `cancel() -> bool`：任务已结束返回 `False`；否则请求取消并返回 `True`（幂等，
  重复调用不再产生事件）。跨 Runtime 抛 `InvalidStateError("task belongs to another runtime")`。
- `result()`：未结束抛 `TaskNotDone("task t<id> is not done")`；成功返回结果；
  失败/取消抛出该任务保存的异常对象（取消时为 `Cancelled`）。
- `exception()`：未结束或成功返回 `None`；否则返回保存的异常对象（取消时为 `Cancelled`）。

### 2.5 `Channel`

```python
Channel(capacity: int = 0)     # 0 = 无界；>0 = 有界缓冲
  .capacity, .closed, .id, .qsize
  .send(item) -> SendRequest
  .recv() -> RecvRequest
  .close() -> None
```

- `capacity` 必须是非负整数（`bool` 不算），否则 `ValueError("channel capacity must be a non-negative integer")`。
- 语义为 FIFO 缓冲队列：
  - `send`：若通道已关闭 → 抛 `ChannelClosed`；若缓冲未满（无界或 `qsize < capacity`）→
    入队并立即完成；若缓冲已满 → 发送者阻塞，直到有接收者腾出位置（此时其 item
    入队、`send` 完成、发送者重新就绪）。
  - `recv`：若缓冲非空 → 取出队首并立即完成；否则若已关闭 → 抛 `ChannelClosed`；
    否则阻塞，直到有 item 送达或通道关闭（关闭则抛 `ChannelClosed`）。
  - 等待者按**阻塞先后（FIFO）**配对：有多个等待接收者时，最早阻塞者先收到 item；
    有多个等待发送者时，最早阻塞者的 item 先入队。
  - `close()`：幂等。标记关闭并记录 `ch.close`；所有等待接收者以 `ChannelClosed`
    唤醒（不会收到 item）；所有等待发送者以 `ChannelClosed` 唤醒（其 item 丢弃）；
    **已缓冲的 item 保留**，之后 `recv` 仍按 FIFO 取完，取空后再 `recv` 才抛
    `ChannelClosed`；关闭后 `send` 立即抛 `ChannelClosed`。
- `close()` 在任务内调用或通道已绑定时记录事件；在主线程对**未绑定**通道调用只置
  关闭标志（不产生事件），之后首次在任务中使用时绑定并因已关闭而报错。

### 2.6 `Scope` 与结构化并发

```python
scope.id, scope.name, scope.children, scope.done, scope.failed, scope.cancelled
scope.submit(fn, *args, name=None) -> TaskHandle
scope.cancel() -> None
scope.join() -> ScopeJoinRequest     # 供 yield 使用
```

- 子任务按 `submit` 顺序编号并保存在 `children`。`scope.join()` 返回的结果列表
  也按子任务 id 升序（= 提交顺序）。
- `scope.done`：全部子任务结束且结果已确定。`scope.failed`：结束且结果为失败
  （`ScopeFailed`）。`scope.cancelled`：该作用域曾被请求取消（显式 `cancel`、
  子任务失败自动取消、或拥有者任务结束/被取消触发）；可在 `done` 之前就为 `True`。
- **失败即取消**：某个子任务以非 `Cancelled` 异常失败时（第一次）记录
  `scope.fail s<sid> t<tid>`，随即取消该作用域（记录 `scope.cancel s<sid>`），
  按子任务 id 升序取消所有未完成子任务（见 §3.5）。
- **拥有者**：任务内创建的作用域归该任务所有。拥有者任务**结束**（成功、失败或
  取消）时，其所有未完成的作用域被取消；拥有者被取消时，取消先传播到这些作用域。
  主线程创建的作用域没有拥有者，不会被自动取消。
- `scope.cancel()`：已结束则无操作；否则首次取消记录 `scope.cancel s<sid>` 并取消
  所有未完成子任务（按 id 升序）。`scope.cancelled` 变为 `True`。
- `scope.submit`：作用域已结束或已请求取消（`done or cancelled`）时抛
  `InvalidStateError("scope s<id> is closed")`；跨 Runtime 抛
  `InvalidStateError("scope belongs to another runtime")`；`fn` 不可调用抛 `TypeError`。
- `yield scope.join()`：
  - 作用域已结束：成功则返回结果列表（新列表），失败则抛出该作用域的 `ScopeFailed`；
  - 未结束：调用任务阻塞为**作用域加入者**；作用域完成时按加入者任务 id 升序唤醒；
  - 若等待中的任务自身被取消，则抛出 `Cancelled`（不会收到 `ScopeFailed`）。
  - 同一作用域可被多个任务 join；重复 join 允许。
- 作用域完成时判定：
  - `errors` = 所有以非 `Cancelled` 异常失败的子任务异常，按子任务 id 升序；
  - `cancelled` = 以 `CANCELLED` 结束的子任务数量；
  - 若 `errors` 非空、或 `cancelled > 0`、或作用域曾被请求取消 → 失败，
    `ScopeFailed(scope_name, errors, cancelled)`；
  - 否则成功，结果为各子任务返回值列表。
- 作用域失败时，`ScopeFailed` 的消息为
  `"scope <name> failed: <len(errors)> error(s), <cancelled> cancelled"`，
  属性 `errors: tuple[BaseException, ...]`、`cancelled: int`、`scope: str`（名字）。

## 3. 调度语义

### 3.1 启动

任务首次被从就绪队列取出时：状态置 `RUNNING`，记录 `task.start t<id> <name>`，
然后调用 `fn(*args)`。若调用抛异常，按失败结束；若返回值不是 generator，
以 `InvalidStateError("task function must return a generator")` 失败。

### 3.2 就绪队列与快路径

- 弹出队首任务即一次调度步（`scheduler_steps += 1`）。已结束任务若仍在队列中
  （例如待启动任务在运行前被取消），弹出时直接跳过，不计步、不产生事件。
- 请求处理分为**快路径**（立即完成并继续执行当前任务，不重新入队）与**阻塞路径**
  （当前任务让出，之后被唤醒时重新入队尾部）：
  - `yield_now`：总是阻塞路径（任务重新入队尾部）。
  - `check_cancelled`：快路径。
  - `sleep`：总是阻塞路径（安排定时器）。
  - `send`/`recv`：能立即完成时走快路径；否则阻塞。
  - `join`/`scope.join`：目标已结束时快路径；否则阻塞。
- 任务 `return` 或异常退出后，不再被调度；其 `task.finish` 事件记录后，按 §3.4
  的固定顺序通知相关方。

### 3.3 定时器与虚拟时钟

- 定时器按 `(deadline_us, 调度序号)` 排序；调度序号在每次 `sleep` 时递增，用于
  相同截止时间的稳定排序。
- 调度循环：只要就绪队列非空就执行任务；为空时取**最早的活动定时器**，把
  `now_us` 推进到其截止时间，然后按 `(deadline, seq)` 顺序**一次性触发所有**该
  截止时间的活动定时器：每个记录 `timer.fire t<id>` 并把对应任务重新入队（恢复值
  `None`），然后继续主循环。
- 被取消的定时器不再触发，也不会把时钟推进到它的截止时间。
- `sleep(0)` 的截止时间等于当前时间：它先阻塞任务，等所有就绪任务执行完后，
  在时间不前进的情况下触发。

### 3.4 任务结束与通知顺序

`_finish` 对每个任务恰好记录一次 `task.finish`，随后严格按以下顺序：

1. 记录 `task.finish t<id> ok | fail:<异常类名> | cancelled`；
2. 取消该任务拥有且未完成的所有作用域（按创建顺序）；
3. 唤醒等待该任务（`join`）的任务：按等待者任务 id 升序，成功给值、失败/取消给异常；
4. 若该任务属于某个作用域，更新该作用域：子任务失败时按 §2.6 触发 `scope.fail`
   与 `scope.cancel`；若全部子任务结束则完成作用域，并按加入者任务 id 升序唤醒
   其 `join` 等待者。

等待者被唤醒只是重新入队（不产生事件）；其恢复执行时产生后续事件。

### 3.5 取消

- **请求取消**（`handle.cancel()`、`scope.cancel()`、子任务失败、拥有者结束/取消）：
  对每个尚未结束的任务，首次请求时记录 `task.cancel t<id>`，并把取消传播到它拥有
  的作用域（记录 `scope.cancel` 并取消子任务），随后：
  - 任务尚未启动（`PENDING`）：立即以 `CANCELLED` 结束（记录 `task.finish ... cancelled`，
    不记录 `task.start`，不执行函数体）；其 `join` 等待者收到 `Cancelled`。
  - 任务阻塞中：从等待结构摘除（定时器失效；通道/join/作用域等待者失效），
    以 `Cancelled` 唤醒；恢复时向生成器抛出 `Cancelled`。
  - 任务在就绪队列中等待 `yield_now` 恢复：把恢复结果改为 `Cancelled`，恢复时抛出。
  - 任务已带着结果（值或异常）在就绪队列中：先交付该结果；取消在该任务下一个
    检查点生效。
  - 任务正在执行（自取消）：只置标志；该任务下一个检查点抛出 `Cancelled`。
- 任务收到 `Cancelled` 后：若未捕获，任务以 `CANCELLED` 结束（`task.finish ... cancelled`）；
  若捕获后继续执行，之后每个检查点仍会再次收到 `Cancelled`；若捕获后正常
  `return`，则按成功结束（`task.finish ... ok`，`tasks_completed` 计数，不记取消）。
- `handle.cancel()` 对已结束任务返回 `False` 且不产生事件；对未结束任务返回 `True`。
- 取消传播顺序：先记录当前任务的 `task.cancel`，再按拥有作用域创建顺序逐个处理；
  取消一个作用域时按子任务 id 升序逐个请求取消。

### 3.6 通道事件顺序

- 记录 `ch.send t<发送者> c<通道>` 表示一次发送完成；`ch.recv t<接收者> c<通道>`
  表示一次接收完成（拿到 item）。
- 快路径 `send`（缓冲未满）：先入队；若有等待接收者，立即把队首 item 交给最早
  的等待接收者：先记录 `ch.send`，再记录 `ch.recv`，接收者重新入队，发送者继续。
- 快路径 `recv`（缓冲非空）：先取出队首 item 并记录 `ch.recv`；若有等待发送者，
  把最早等待发送者的 item 入队、记录 `ch.send` 并唤醒该发送者；接收者继续。
- 阻塞的 `send` 在缓冲腾出位置时完成：由触发的 `recv` 记录 `ch.recv` 之后，
  再记录该发送者的 `ch.send`。
- `close()`：记录 `ch.close c<通道>`；随后按阻塞顺序唤醒等待接收者（`ChannelClosed`），
  再按阻塞顺序唤醒等待发送者（`ChannelClosed`）。被关闭唤醒的等待者不产生
  `ch.recv`/`ch.send` 事件。
- 取消等待中的发送者/接收者不产生 `ch.*` 事件；其等待位置作废，后续配对跳过它。

### 3.7 死锁

调度器既无就绪任务、又无活动定时器时：若存在未结束任务（只能处于阻塞状态），
抛出 `DeadlockError`，`.pending` 为未结束任务 id 升序元组，消息为
`"deadlock: <n> task(s) blocked: t<id>, t<id>, ..."`。抛出后运行时状态保留：调用方
可以 `cancel` 阻塞任务并再次 `run_until_idle()` 恢复（被唤醒任务会以 `Cancelled` 结束）。

### 3.8 运行时复用

`Runtime` 可连续多次 `run` / `run_until_idle`：id 继续递增，`now_us` 不重置，
trace 继续追加，统计继续累计；通道与作用域对象仍可跨 run 使用（只要不跨 Runtime）。

## 4. 异常

| 异常 | 触发 | 消息 / 属性 |
| --- | --- | --- |
| `LoomError` | 所有 LOOM 错误的基类 | — |
| `Cancelled` | 任务被取消并观察到取消 | `"task t<id> cancelled"`；`.task`、`.task_name` |
| `ChannelClosed` | 对已关闭通道 `send`/`recv` | `"channel c<id> closed"`；`.channel` |
| `ScopeFailed` | 作用域 `join` 且作用域失败 | 见 §2.6；`.errors`、`.cancelled`、`.scope` |
| `DeadlockError` | 见 §3.7 | 见 §3.7；`.pending` |
| `TaskNotDone` | 任务未结束时 `handle.result()` | `"task t<id> is not done"`；`.task` |
| `InvalidStateError` | 非法用法/不支持的请求 | 见各节 |

`ScopeFailed`、`Cancelled`、`ChannelClosed`、`DeadlockError`、`TaskNotDone`、
`InvalidStateError` 均继承 `LoomError`，`LoomError` 继承 `Exception`。

## 5. Trace 与统计

### 5.1 Trace

每条事件一行：`f"{now_us:09d} {seq:06d} {kind} {detail}"`，`seq` 从 1 开始，每记录
一条事件加 1；`now_us` 为记录时的虚拟微秒时间。事件全集：

| kind | detail 示例 | 何时记录 |
| --- | --- | --- |
| `task.start` | `t3 worker-2` | 任务首次被调度、调用函数前 |
| `task.finish` | `t3 ok` / `t3 fail:ValueError` / `t3 cancelled` | 任务结束时 |
| `task.cancel` | `t3` | 首次对未结束任务请求取消时 |
| `timer.fire` | `t3` | 活动定时器触发时 |
| `ch.send` | `t2 c1` | 发送完成时 |
| `ch.recv` | `t4 c1` | 接收完成（拿到 item）时 |
| `ch.close` | `c1` | 首次 `close()` 时 |
| `scope.fail` | `s1 t7` | 作用域第一次有子任务以非 `Cancelled` 异常失败时 |
| `scope.cancel` | `s1` | 首次对作用域请求取消时 |

- 记录顺序由 §3 各条与 §3.4 的固定顺序决定；未列出的内部操作不产生事件。
- `trace()` 返回不可变快照（`tuple[str, ...]`）；`trace_digest()` 为
  `sha256("\n".join(trace_lines).encode("utf-8")).hexdigest()`。

### 5.2 RuntimeStats

`tasks_submitted`（提交总数）、`tasks_completed`（`ok` 结束）、`tasks_failed`
（`fail:*` 结束）、`tasks_cancelled`（`cancelled` 结束）、`timers_scheduled`
（`sleep` 次数，含 `sleep(0)`）、`timers_fired`（实际触发的定时器数）、
`messages_sent`（完成的 `send` 数）、`messages_received`（拿到 item 的 `recv` 数）、
`scheduler_steps`（实际从就绪队列弹出并执行的任务步数，跳过已结束任务不计）。

## 6. 约束与验收口径

- 运行期只允许 Python 标准库；`loom/` 内导入白名单与禁止调用见 `README.md` 与
  隐藏范围检查。允许重写、拆分或新增 `loom/**.py` 模块；**不得**修改受保护文件。
- 隐藏验收会把候选实现的 trace、`stats`、返回值/异常、虚拟时间与未修改的 starter
  在隐藏用例与隐藏负载上逐项比对；任何差异都判为正确性失败。性能闸门与评分见
  `TASK.md` / 仓库 `RUBRIC.md`。
