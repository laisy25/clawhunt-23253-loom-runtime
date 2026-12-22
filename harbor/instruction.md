# LOOM 协作式并发运行时：调度、通道、定时器与结构化取消的性能优化（专家）

## 背景

`/app` 里是一个可以正确运行的纯 Python 并发任务运行时 **LOOM**：任务是以生成器
函数编写的协作式协程，通过 `yield` 请求挂起；运行时提供 FIFO 就绪队列、虚拟时钟
定时器、有界/无界 FIFO 通道、结构化并发作用域、协作式取消传播、死锁检测，以及
可逐字节比对的规范事件 trace 与统计。

当前 starter 为了直观正确，把大量操作写成了线性扫描与全表遍历：就绪队列
`list.pop(0)`；每次触发定时器都线性扫描全部定时器；每个任务结束时扫描全部任务
寻找 `join` 等待者；每次通道收发扫描全部任务寻找等待者；作用域每完成一个子任务
就重扫子任务列表；作用域取消扫描全部任务；`stats()` 也每次全表统计。在隐藏负载
（约 5,000 任务 / 3,500 定时器 / 16,000 条消息 / 8,000+ 取消）下，starter 的
五阶段总耗时约 4–7 秒，且随规模呈平方级增长。

你的任务：**在不改变任何外部可观察行为（`docs/SPEC.md`）的前提下，把 LOOM 的
调度、定时器、通道、作用域、取消与统计优化到可用性能**，并补齐能抓住语义回归
的测试。规范事件 trace 必须与未修改的 starter 逐字节一致。

## 工作区

工作目录 `/app`（本仓库根）：

- `docs/SPEC.md` —— **行为契约的唯一权威定义**：API、调度顺序、虚拟时钟、通道与
  关闭语义、结构化作用域与失败即取消、取消传播、死锁、trace 格式与事件顺序、
  异常消息、统计字段。任何改动都必须与它逐条一致。
- `loom/` —— 实现（`errors.py`、`config.py`、`context.py`、`requests.py`、`tasks.py`、
  `scope.py`、`trace.py`、`channels.py`、`runtime.py`、`__init__.py`）。这是你**唯一
  可以改代码**的地方；可重写、拆分或新增模块（仅 `.py`）。
- `tests/test_public.py` —— 24 项公开验收（**受保护，不得修改**）。
- `bench/workload.py`、`bench/bench.py` —— 确定性合成负载与基准（**受保护，不得修改**）。
  隐藏验收使用同样的 5 个阶段（`fanout` / `timers` / `channels` / `scopes` / `cancel`）
  与缩放探针，但使用**隐藏种子与更大规模**。
- `README.md`、`docs/SPEC.md`、`pyproject.toml`、`bench/`、`tests/test_public.py` ——
  受保护，不得修改；也不得新增除 `loom/**.py` 与 `tests/test_optimized.py` 之外的文件。

## 交付物

1. **优化后的 `loom/`**：保持全部公开导出、签名、默认值、异常类型与消息、trace
   格式与事件顺序、`RuntimeStats` 字段与统计口径不变；只允许 Python 标准库白名单
   导入；可新增内部模块，但不得引入第三方依赖或越界能力（见 `README.md`）。
2. **新增 `tests/test_optimized.py`**：你为本次优化补充的回归测试（唯一允许新增的
   文件；不得修改既有测试）。测试须能独立通过，并真正覆盖你改动涉及的语义边界：
   定时器同截止时间顺序、通道关闭与缓冲排空、取消待启动/阻塞中/自取消任务、
   作用域失败即取消、拥有者结束/取消向作用域传播、join 与死锁、trace 顺序等。
   隐藏验收会用 3 个注入缺陷检查你的测试能否至少捕获 2 个。

## 硬性验收（任一不满足即 0 分；`reward=0`）

| 编号 | 闸门 | 要求（隐藏负载；starter 在同一台机器、同一轮内实测） |
| --- | --- | --- |
| BC-1 | 正确性 | 公开测试全绿；API 契约通过；隐藏用例与计时负载的返回值、异常、`trace()`、`trace_digest()`、`stats()`、`now_us` 与未修改的 starter 逐项一致 |
| BC-2 | 性能 | `fanout` ≥ **5.0×** 且 ≤ 0.8 s；`timers` ≥ **8.0×** 且 ≤ 0.8 s；`channels` ≥ **5.0×** 且 ≤ 1.0 s；`scopes` ≥ **3.5×** 且 ≤ 1.5 s；`cancel` ≥ **6.0×** 且 ≤ 0.8 s；五阶段合计 ≥ **7.0×** 且 ≤ 3.5 s；扩展性：2,000→6,000 任务（3× 规模）耗时比 ≤ **4.5**（starter 约 8–10×） |
| BC-3 | 并发语义一致性 | 取消（待启动/阻塞/自取消/传播）、作用域（失败即取消/显式取消/拥有者结束/嵌套）、通道（有界/关闭/等待者 FIFO）、join、死锁与恢复等隐藏用例逐项与 starter 一致 |
| BC-4 | 修改范围与依赖 | 受保护文件 SHA-256 不变；只改 `loom/**`（仅 `.py`）并新增 `tests/test_optimized.py`；导入白名单与禁用调用合规；无越界文件 |
| BC-5 | 测试质量 | `tests/test_optimized.py` 存在、在提交上通过，并能捕获 3 个注入缺陷中的至少 2 个 |

隐藏负载规模：`fanout` 约 4,800 任务、`timers` 约 3,500 任务（7,000 定时器）、
`channels` 约 800 生产者/800 消费者/16,000 条消息、`scopes` 约 1,500 组（10,500
子任务）、`cancel` 约 5,000 个被取消子任务；固定隐藏种子、无真实数据。阈值在
Linux（Python 3.12）上校准；验收在 Docker 容器内运行，绝对耗时上限留有约 5–10 倍
余量。**相对加速比与扩展性比是主要判据**，不依赖特定 CPU。

## 评分 Rubric（100 分；BC 全过且总分 ≥ 85 才 `resolved`）

| 维度 | 分值 | 执行方式 | 要点 |
| --- | --- | --- | --- |
| A 正确性（BC-1） | 35 | 全过得分，否则 0 | API 契约 + 隐藏手写/随机用例 + 24 项公开测试 + 计时负载输出与 starter 逐项比对 |
| B 性能（BC-2） | 25 | 闸门全过才计分 | 闸门 13 分；`total` ≥ 8× +3、≥ 10× +2，`fanout` ≥ 7× +2，`timers` ≥ 10× +2，`channels` ≥ 6× +1，`cancel` ≥ 7× +2 |
| C 并发语义一致性（BC-3） | 10 | 全过得分，否则 0 | 10 组针对性隐藏用例（取消/作用域/通道关闭/join/死锁） |
| D 代码质量 | 10 | AST + 运行时探测 | 函数 ≤ 80 行、模块 ≤ 900 行、嵌套 ≤ 4、无 print/eval/TODO/pdb、异常卫生、公开 API 文档+类型注解+不可变配置、无全局可变状态 |
| E 测试质量（BC-5） | 10 | 通过 + 捕获缺陷 | 通过 4 分；≥ 4 个测试函数且 ≥ 10 个断言 +2；捕获 ≥ 2/3 缺陷 +4（捕获 1 个 +2）；BC-5 要求通过且捕获 ≥ 2 |
| F 修改范围（BC-4） | 5 | 哈希 + AST | 受保护文件、允许路径、导入白名单、禁用调用 |
| G 代码规范 | 5 | AST/文本 | 行宽 ≤ 100、无 tab/行尾空格/缺末尾换行、模块 docstring、命名、import 置顶无通配 |

## 自检命令（在 `/app` 下）

```bash
python -m pytest -q                                  # 公开验收：24 passed
python -m ruff check loom tests                      # 代码规范（可选）
python bench/bench.py --seed 23253                   # 公开五阶段基准
python bench/bench.py --seed 23253 --scale 3         # 接近隐藏规模
python -m pytest -q tests/test_optimized.py          # 你自己的回归测试
```

隐藏验收（`tests/test.sh`）会先校验范围，再跑 API/隐藏用例/公开测试/性能/质量/
测试质量，写出 `reward.txt` 与 `rubric.json`。

## 约束

- **只允许标准库**。可导入：`__future__`、`abc`、`bisect`、`collections`、
  `contextlib`、`contextvars`、`copy`、`dataclasses`、`enum`、`functools`、`hashlib`、
  `heapq`、`inspect`、`itertools`、`math`、`operator`、`statistics`、`time`、`types`、
  `typing`、`weakref`、`loom`。其它导入（含 `sys`、`os`、`subprocess`、`socket`、
  `threading`、`multiprocessing`、`importlib`、`pickle`、`ctypes`、`pathlib`、`json`）
  一律禁止。
- **禁止调用**：`eval`、`exec`、`compile`、`__import__`、`open`、`input`、
  `breakpoint`、`globals`、`locals`、`vars`、`exit`、`quit`。
- 运行期不得联网、不得访问文件或启动子进程。不得修改受保护文件；不得在工作区
  新增除 `tests/test_optimized.py` 与 `loom/**.py` 之外的文件。
- 验收环境：Python 3.12、pytest 9.2.0、ruff 0.17.6，无外网，1 CPU / 2 GB 内存；
  agent 限时 60 分钟，verifier 限时 15 分钟。
