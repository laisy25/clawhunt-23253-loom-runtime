# 强模型试做报告 — DeepSeek V4.1 Flash × LOOM（ClawHunt #23253）

## 1. 结论

| 项 | 结果 |
| --- | --- |
| 模型 | DeepSeek V4.1 Flash（`deepseek-v4.1-flash-agent`，DSH 子代理单次会话） |
| 试做用时 | 约 27 分钟（2026-12-22 23:08 → 23:35 +08:00；预算 30 分钟） |
| 隐藏 verifier | **100.00 / 100**，`resolved = true`，`reward = 1` |
| 硬性闸门 | BC-1..BC-5 全过 |
| 隐藏核心用例 | 16 / 16 |
| 隐藏并发语义用例 | 13 / 13 |
| API 契约 | 11 / 11 |
| 公开测试 | 24 / 24 |
| 注入缺陷捕获 | 3 / 3（`fault_owner_exit`、`fault_join_order`、`fault_cancel_self`） |
| 测试结构 | 51 个测试函数 / 301 个断言 |
| 性能（隐藏负载，3 种子中位） | fanout 22.23×、timers 35.39×、channels 11.58×、scopes 6.52×、cancel 15.91×、合计 14.97×；扩展性 3.447×（starter 7.939×） |
| 代码质量 / 规范 / 范围 | 10/10、5/5、5/5 |

判分原始文件：`verifier_result.json`、`verifier_summary.txt`、`reward.txt`。
试做提交：`submission/`（4 个改动的 `loom` 文件 + 新增测试 + 完整 `trial.diff`）。
提示逐字稿：`prompt.md`。时间线/哈希：`provenance.txt`。

## 2. 试做任务与隔离

- 试做工作区是 starter 的独立副本（`tmp/loom-trial-23253/app`），题面为
  `tmp/loom-trial-23253/TASK.md`；试做提示见 `prompt.md`，要求只在试做目录内工作，
  不读取 `deliveries/`、`clawhunt-mcp/` 或其它目录。
- 未向试做者提供参考解、隐藏用例、隐藏 verifier、注入缺陷或隐藏种子/规模；试做者
  只能依据 `TASK.md`、`docs/SPEC.md`、公开 24 项测试、公开 bench 与 starter 代码。
- 试做者编辑前把 starter `loom/` 复制到 `../loom-baseline` 作为语义 oracle，自建
  随机/手写场景逐项对拍 `trace()`、`stats()`、`now_us`、返回值与异常。

## 3. 试做产出

改动 4 个文件（`loom/runtime.py`、`loom/channels.py`、`loom/tasks.py`、`loom/scope.py`），
新增 `tests/test_optimized.py`（51 函数 / 301 断言）。核心变更：

1. **就绪队列**：`list.pop(0)` → `collections.deque.popleft()`。
2. **定时器**：每次线性扫描 → `heapq` 堆，键 `(deadline, seq)`；取消时惰性标记
   `entry.active = False`，堆顶失效项在取定时器时丢弃；同截止时间按 seq 出堆。
3. **join 等待者**：完成时扫描全部任务 → 目标任务上的 `_joiners` 列表；唤醒时按
   等待者任务 id 升序；取消时令牌失效、唤醒时跳过。
4. **通道等待者**：每次收发扫描全部任务 → 每通道 FIFO `deque`；取消/唤醒用
   `_wait_id` 令牌惰性跳过；缓冲改为 `deque`。
5. **作用域**：每个子任务结束重扫子任务列表 → `_remaining` 增量计数；作用域取消与
   拥有者传播只遍历 `scope._children`；完成时一次遍历计算 errors/cancelled。
6. **统计**：`stats()` 全表扫描 → 结束/唤醒时更新计数器；死锁检测用未完成计数。
7. **保持不变**：`_step` 状态机、请求语义、异常消息/属性、trace 事件与顺序、公开
   签名/默认值/文档、全部受保护文件。

试做者的实现与参考解不同（令牌式 `_wait_id` + 每通道 deque + 未完成计数 vs
参考解的 `_Waiter` 对象 + 每目标 `_joiners` 列表），但外部行为逐字节一致，说明
题目允许多种正确解法。

## 4. 试做自测（试做者报告，Windows / Python 3.14 / seed 23253）

| 阶段 | starter scale 1 | 试做 scale 1 | 加速比 | starter scale 3 | 试做 scale 3 | 加速比 |
| --- | --- | --- | --- | --- | --- | --- |
| fanout | 0.0896 s | 0.0122 s | 7.3× | 0.6952 s | 0.0307 s | 22.6× |
| timers | 0.1750 s | 0.0125 s | 14.0× | 1.4639 s | 0.0393 s | 37.3× |
| channels | 0.0224 s | 0.0089 s | 2.5× | 0.1224 s | 0.0256 s | 4.8× |
| scopes | 0.0165 s | 0.0075 s | 2.2× | 0.0812 s | 0.0266 s | 3.1× |
| cancel | 0.0437 s | 0.0076 s | 5.8× | 0.3017 s | 0.0241 s | 12.5× |
| 合计 | 0.3472 s | 0.0487 s | 7.1× | 2.6644 s | 0.1463 s | 18.2× |

- 隐藏规模探针（seed 777；fanout 4800、timers 3500、channels 800+800/16,000 消息、
  scopes 1500 组/10,500 子任务、cancel 5,000 子任务）：32.9× / 37.8× / 14.2× / 9.75× /
  28.3×，合计 19.8×；2,000→6,000 扩展比 3.36×。
- 公开测试 24 passed；自写测试 51 passed（在 starter 上同样 51 passed）；
  `ruff check loom tests` 全过。
- 对拍：5 个基准阶段 × 4 组种子/规模 + 38 个手写边界场景（定时器并列/惰性取消、
  通道关闭/排空/取消后重阻塞、作用域失败即取消/拥有者结束/取消/嵌套、join 与
  scope-joiner 顺序、待启动/阻塞/自取消/已带结果取消、死锁恢复、运行时复用、
  关闭 trace、跨运行时误用、动态提交等）与 starter 全部一致。

## 5. 隐藏 verifier 判分（Linux/WSL2、Python 3.12.3）

命令：

```bash
python harbor/tests/verifier/run_verifier.py \
  --submission ../../tmp/loom-trial-23253/app \
  --out evidence/model_trial/verifier_result.json \
  --reward-dir /tmp/trial_reward
```

输出（`verifier_summary.txt`）：

```text
rubric=100.00/100 resolved=True reward=1 | correctness=True performance=True concurrency=True scope=True test_quality=True
speedups={'fanout': 22.23, 'timers': 35.39, 'channels': 11.58, 'scopes': 6.52, 'cancel': 15.91, 'total': 14.97} solver_total=0.23992s baseline_total=3.59111s
scaling=3.447x (baseline 7.939x)
quality=10.0/10 conventions=5.0/5 test_quality=10.0/10 faults_caught=3/3
```

隐藏负载中位耗时（秒）：

| 阶段 | starter | 试做 | 加速比 |
| --- | --- | --- | --- |
| fanout | 0.59470 | 0.02675 | 22.23× |
| timers | 1.13601 | 0.03210 | 35.39× |
| channels | 0.69512 | 0.06003 | 11.58× |
| scopes | 0.52762 | 0.08096 | 6.52× |
| cancel | 0.63766 | 0.04008 | 15.91× |
| 合计 | 3.59111 | 0.23992 | 14.97× |

扩展性：2,000→6,000 任务，starter 7.939×，试做 3.447×（闸门 ≤4.5）。

注入缺陷捕获：`fault_cancel_self`、`fault_join_order`、`fault_owner_exit` 均被
`tests/test_optimized.py` 捕获（3/3）。

## 6. 如实声明与局限

- 单模型、单次试做；未做多模型对比或重复采样。
- 试做在 Windows 开发机进行；绝对耗时与 Linux 不同，判分以 Linux 隐藏 verifier 为准。
- 试做者不知道隐藏用例、隐藏种子与注入缺陷；其自测通过不等于隐藏通过，最终以
  `verifier_result.json` 为准。
- DSH 不暴露底层 API request id / 精确模型构建号；`provenance.txt` 记录运行时
  标识、时间、路径与文件哈希，未编造请求号。
- 试做过程中发现的唯一题面瑕疵是 `contextvars` 未列入导入白名单；交付前已修正
  （`TASK.md`、`README.md`、`manifest.json`），不改变语义，也不影响试做代码。
