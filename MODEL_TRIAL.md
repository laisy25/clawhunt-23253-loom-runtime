# MODEL_TRIAL — 主流强模型试做（输出与判分）

本文件记录至少一个主流强模型在**未接触参考解与隐藏验收**的条件下，独立完成
LOOM 题目的试做结果：输出、自测与隐藏 verifier 判分。原始产物在
`evidence/model_trial/`（提示逐字稿、试做 diff、提交文件、判分 JSON、校验和）。

## 1. 试做设置

| 项 | 值 |
| --- | --- |
| 模型 | **DeepSeek V4.1 Flash**（运行时标识 `deepseek-v4.1-flash-agent`；DSH 子代理单次独立会话） |
| 时间 | 2026-12-22 23:08 → 23:35（Asia/Shanghai，约 27 分钟；任务预算 30 分钟） |
| 试做工作区 | 独立目录 `tmp/loom-trial-23253/app`（starter 工作区副本）+ `TASK.md`；提示见 `evidence/model_trial/prompt.md` |
| 隔离 | 提示要求只在试做目录内工作、不得读取 `deliveries/`、`clawhunt-mcp/` 或其它目录；starter 是唯一语义依据，未提供参考解、隐藏用例、隐藏 verifier 或注入缺陷 |
| 允许改动 | 与正式验收一致：仅 `loom/**.py` + 新增 `tests/test_optimized.py`；受保护文件不得改 |
| 自测手段 | 编辑前把 starter `loom/` 复制到 `../loom-baseline` 做逐项对拍；公开 24 项、公开 bench（scale 1/3）、自写 51 项测试 |
| 判分环境 | Linux/WSL2（Ubuntu、Python 3.12.3、pytest 9.2.0、ruff 0.17.6）；隐藏 verifier `run_verifier.py` 单次运行 17.4 s |
| 判分命令 | `python harbor/tests/verifier/run_verifier.py --submission <trial-app> --out evidence/model_trial/verifier_result.json --reward-dir <tmp>` |

**如实说明**：DSH harness 不暴露底层 API request id / 精确模型构建号，因此只记录
运行时模型标识、时间、工作区与文件哈希（`provenance.txt`），不编造请求号；试做由
同一会话的独立子代理完成，隔离靠独立目录 + 提示约束，不是密码学隔离。

## 2. 试做输出摘要

试做者自行完成（详见 `submission/trial.diff` 与 `submission/`）：

- **改动 4 个文件**：`loom/runtime.py`（重写调度核心）、`loom/channels.py`（deque
  缓冲 + 每通道 FIFO 等待队列）、`loom/tasks.py`（新增 `_wait_id`、类型化 `_joiners`）、
  `loom/scope.py`（类型化 `_joiners`）；未改 `errors/config/context/requests/trace/__init__`。
- **新增 `tests/test_optimized.py`**：51 个测试函数、301 个 `assert`（约 2,500 行），
  只用公开 API，同一文件也能在 starter 上通过。
- **算法与数据结构**：
  - 就绪队列 `collections.deque`；定时器 `heapq`（`(deadline, seq)`，取消惰性失效）；
  - `join` / `scope.join` 等待者按目标登记，唤醒时按任务 id 升序；通道等待者为
    每通道 FIFO deque，失效项按 `_wait_id` 惰性跳过；
  - 作用域用 `_remaining` 计数器增量维护完成；作用域取消/拥有者传播只遍历
    `scope._children`；`stats()` 读计数器；死锁检测用未完成计数。
- **与参考解的关系**：实现路径不同（参考解用独立 `_Waiter` 对象 + `_joiners` 列表；
  试做用 `_wait_id` 令牌 + 每通道 deque + 未完成计数），但两者外部行为逐字节一致，
  说明题目允许多种正确解法。

## 3. 试做自测（Windows 开发机、Python 3.14、seed 23253）

| 阶段 | starter scale 1 | 试做 scale 1 | 加速比 | starter scale 3 | 试做 scale 3 | 加速比 |
| --- | --- | --- | --- | --- | --- | --- |
| fanout | 0.0896 s | 0.0122 s | 7.3× | 0.6952 s | 0.0307 s | 22.6× |
| timers | 0.1750 s | 0.0125 s | 14.0× | 1.4639 s | 0.0393 s | 37.3× |
| channels | 0.0224 s | 0.0089 s | 2.5× | 0.1224 s | 0.0256 s | 4.8× |
| scopes | 0.0165 s | 0.0075 s | 2.2× | 0.0812 s | 0.0266 s | 3.1× |
| cancel | 0.0437 s | 0.0076 s | 5.8× | 0.3017 s | 0.0241 s | 12.5× |
| **合计** | 0.3472 s | 0.0487 s | 7.1× | 2.6644 s | 0.1463 s | 18.2× |

- 公开测试：`python -m pytest -q tests/test_public.py` → **24 passed**；自写测试
  `tests/test_optimized.py` → **51 passed**（在 starter 上同样 51 passed）；
  `ruff check loom tests` → 全过。
- 试做者自建的隐藏规模探针（seed 777，fanout 4800 / timers 3500 / channels 800+800、
  16,000 消息 / scopes 1500 组 / cancel 5000 子任务）：各阶段 32.9× / 37.8× / 14.2× /
  9.75× / 28.3×，合计 19.8×；扩展性 2,000→6,000 任务约 3.36×。
- 对拍：5 个基准阶段（2 公开 + 2 隐藏规模种子）与 38 个手写边界场景，与 starter 逐项
  比对 `result`/异常、完整 `trace()`、`stats()`、`now_us`、副作用日志，全部一致。

## 4. 隐藏 verifier 判分（Linux/WSL2、Python 3.12.3，单次运行）

**结果：`rubric_score = 100.00/100`，`resolved = true`，`reward = 1`**（原始
`verifier_result.json` 与 `verifier_summary.txt` 随包；`reward.txt` = 1）。

| 维度 | 得分 | 说明 |
| --- | --- | --- |
| A 正确性（BC-1） | 35 / 35 | API 11/11；隐藏核心用例 16/16；公开 24/24；计时输出与 starter 逐项一致 |
| B 性能（BC-2） | 25 / 25 | 7 个闸门全过 + 6 项加分全拿 |
| C 并发语义一致性（BC-3） | 10 / 10 | 13/13 隐藏并发用例与 starter 一致 |
| D 代码质量 | 10 / 10 | 函数 ≤80 行、模块 ≤900 行、嵌套 ≤4、无空洞/吞异常/全局可变状态、API 文档与类型齐全 |
| E 测试质量（BC-5） | 10 / 10 | 51 个测试函数 / 301 断言；捕获 3/3 注入缺陷（`fault_owner_exit`、`fault_join_order`、`fault_cancel_self`） |
| F 修改范围（BC-4） | 5 / 5 | 受保护 7 文件哈希不变；仅改 `loom/**.py` + 新增测试；导入/调用合规 |
| G 代码规范 | 5 / 5 | 行宽、空白、docstring、命名、import 全部通过 |
| **合计** | **100.00 / 100** | `resolved=true`、`reward=1` |

**性能实测（隐藏负载，3 种子中位；starter 同轮实测）**

| 阶段 | starter 中位 | 试做中位 | 加速比 | 闸门 | 结果 |
| --- | --- | --- | --- | --- | --- |
| fanout | 0.5947 s | 0.02675 s | **22.23×** | ≥5.0× 且 ≤0.8 s | 通过 |
| timers | 1.1360 s | 0.03210 s | **35.39×** | ≥8.0× 且 ≤0.8 s | 通过 |
| channels | 0.6951 s | 0.06003 s | **11.58×** | ≥5.0× 且 ≤1.0 s | 通过 |
| scopes | 0.5276 s | 0.08096 s | **6.52×** | ≥3.5× 且 ≤1.5 s | 通过 |
| cancel | 0.6377 s | 0.04008 s | **15.91×** | ≥6.0× 且 ≤0.8 s | 通过 |
| 合计 | 3.5911 s | 0.23992 s | **14.97×** | ≥7.0× 且 ≤3.5 s | 通过 |
| 扩展性 2k→6k | 7.939× | **3.447×** | — | ≤4.5 | 通过 |

## 5. 复跑

```bash
# 判分（Linux/WSL2；Python 3.12 + pytest 9.2.0）
python harbor/tests/verifier/run_verifier.py \
  --submission /path/to/trial-app \
  --out /tmp/trial.json --reward-dir /tmp/trial-reward

# 从 starter + diff 重建试做提交
cp -r harbor/environment/workspace /tmp/trial-app
cp -r harbor/solution/tests/test_optimized.py /tmp/trial-app/tests/   # 仅用于测试文件对照
# 应用 evidence/model_trial/submission/ 下的 loom 文件与 tests/test_optimized.py
# 或：git apply evidence/model_trial/submission/trial.diff（在 starter 副本根目录）
python -m pytest -q /tmp/trial-app/tests/test_public.py
```

## 6. 局限与如实声明

- **单次试做、单模型**：仅 DeepSeek V4.1 Flash 一次；未做多模型横向对比或多次采样。
- **试做环境为 Windows 开发机**（Python 3.14）；判分在 Linux/WSL2 完成。试做者自测的
  绝对耗时与 Linux 不同，但相对加速比与扩展性比一致。
- **试做者无法看到隐藏验收**：其自测无法保证隐藏用例；最终以隐藏 verifier 判分为准
  （本试做 100/100 通过）。
- **题面与 starter 的 `contextvars` 白名单**：试做过程中发现 starter `context.py`
  导入 `contextvars` 而最初的白名单未列出；交付前已把 `contextvars` 加入
  `TASK.md`/`README.md`/`manifest.json` 白名单（不改变题目语义）。
- **测试文件长度**：试做 `tests/test_optimized.py` 约 2,500 行；代码质量/规范的
  函数/模块长度限制只作用于 `loom/**`（`test_optimized.py` 仅受测试质量维度约束），
  已在 `RUBRIC.md` 明确。

## 7. 难度证据与「试做满分」说明

- **满分不等于题简单**：试做耗时约 27 分钟，改动 4 个核心模块并新写 51 个测试 /
  301 个断言；隐藏判分要求 5 个阶段闸门（3.5×–8×）全部达标、trace 与 starter
  逐字节一致、3 个**公开 24 项测试抓不到**的语义缺陷全部被自写测试捕获。试做者
  自建的隐藏规模探针在 scopes 上仅 9.75×、公开规模 scopes 仅 3.1×（scale 3），
  离闸门并不远；其满分来自正确性 + 全部闸门 + 测试质量同时达标，而非某一项突出。
- **难度集中在语义而非纯算法**：取消竞态（待启动/阻塞/自取消/已带结果就绪）、
  等待者 FIFO 与任务 id 顺序的差异、作用域失败即取消与拥有者退出传播、通道关闭
  保留缓冲、死锁恢复——任一处顺序偏差都会让 trace 逐字节比对失败；同时还要满足
  fanout/timers/channels/scopes/cancel 五个不同数据结构的复杂度闸门。
- **未做第二模型**：客户要求「至少一个主流强模型」；本包只做 DeepSeek V4.1 Flash
  单次独立试做，不编造第二个模型的结果；多模型对比可在加购项中另行试做。
- **试做满分与阈值的关系**：试做实测 fanout 22.2×、timers 35.4×、channels 11.6×、
  scopes 6.5×、cancel 15.9×、合计 15.0×、扩展 3.45×，均高于闸门（5/8/5/3.5/6/7/4.5）
  且留有余量；闸门按参考解与 starter 的 Linux 实测校准，不是按试做成绩反推。
