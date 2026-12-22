# LOOM — 确定性协作式并发任务运行时（starter）

`loom/` 是一个纯 Python、单线程、确定性的并发任务运行时：任务是以生成器函数
形式编写的协程，通过 `yield` 请求挂起；运行时负责 FIFO 调度、虚拟时钟定时器、
有界/无界通道、结构化作用域、取消传播、死锁检测，并输出规范事件 trace 与统计。
完整行为契约见 `docs/SPEC.md`。

当前 `loom/` 是**可正确运行的 starter**，但为了直观正确做了很多线性扫描与全表
遍历，隐藏规模下调度开销呈平方级增长。

## 运行

```bash
python -m pytest -q                                  # 公开验收（24 项，Linux/Windows 均可）
python bench/bench.py                                # 公开基准（默认 seed 23253，公开规模）
python bench/bench.py --seed 23253 --scale 3         # 放大规模观察增长趋势
python -m ruff check loom tests                      # 代码规范（可选）
```

## 目录

- `loom/` —— 实现（**唯一允许改代码的地方**，仅 `.py`；可重写、拆分或新增模块）。
- `docs/SPEC.md` —— 行为契约的唯一权威定义（trace 格式、事件顺序、取消/作用域/
  通道语义、异常消息、统计字段）。
- `tests/test_public.py` —— 24 项公开验收（**受保护，不得修改**）。
- `bench/workload.py`、`bench/bench.py` —— 确定性合成负载与基准（**受保护，不得修改**）。
  隐藏验收使用同样的 5 个阶段（`fanout` / `timers` / `channels` / `scopes` / `cancel`），
  但使用隐藏种子与更大的规模。
- `README.md`、`docs/SPEC.md`、`pyproject.toml`、`bench/`、`tests/test_public.py` ——
  **受保护**，任何改动都会让修改范围检查失败。

## Starter 的已知慢点（都是正确但朴素的选择）

1. **就绪队列**：`list.pop(0)`，每次出队搬移整个列表。
2. **定时器**：每次需要触发定时器时线性扫描全部待触发定时器找最小
   `(deadline, seq)`；取消时 `list.remove`。
3. **等待者定位**：`join` / `scope.join` 的唤醒在任务完成时**扫描全部任务**；
   通道的等待发送者/接收者也在每次 `send`/`recv` 时**扫描全部任务**并按阻塞
   顺序挑选。
4. **作用域完成判定**：每个子任务结束时重新扫描该作用域全部子任务计算剩余数量。
5. **作用域取消**：扫描全部任务寻找属于该作用域的子任务。
6. **统计**：`stats()` 每次扫描全部任务统计成功/失败/取消数量。

## 允许的导入与调用

`loom/` 内只允许导入标准库白名单模块：
`__future__`、`abc`、`bisect`、`collections`、`contextlib`、`contextvars`、`copy`、
`dataclasses`、`enum`、`functools`、`hashlib`、`heapq`、`inspect`、`itertools`、`math`、
`operator`、`statistics`、`time`、`types`、`typing`、`weakref`、`loom`。

禁止调用：`eval`、`exec`、`compile`、`__import__`、`open`、`input`、`breakpoint`、
`globals`、`locals`、`vars`、`exit`、`quit`。运行期不得访问文件、网络或子进程。

## 对拍建议

starter 即语义 oracle：改动前先把 `loom/` 复制到工作区之外（例如 `/tmp/loom-baseline`），
在隐藏规模与随机场景上对比 `trace()`、`trace_digest()`、`stats()`、`now_us`、
返回值与异常。任何可观察差异都会导致隐藏正确性检查失败。

## 自检

```bash
python -m pytest -q                                  # 公开 24 项
python -m pytest -q tests/test_optimized.py          # 你自己新增的回归测试
python bench/bench.py --seed 23253 --scale 3
```
