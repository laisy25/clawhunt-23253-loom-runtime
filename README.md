# ClawHunt #23253 · LOOM 协作式并发运行时 · Performance Optimization（专家）题包

**一句话**：把一道「任务 / 环境 / 参考解 / Rubric / Blocking Criteria / 强模型试做」
齐全的并发运行时性能优化题交到客户手里——starter 是一个正确但平方级慢的确定性
协作式并发任务运行时（FIFO 调度、虚拟时钟定时器、有界/无界 FIFO 通道、结构化
作用域与失败即取消、协作式取消、死锁检测、逐字节规范 trace）；优化后隐藏负载五阶段
合计 **3.56 s → 0.25 s（14.1×）**、扩展性 2,000→6,000 任务 **8.70× → 2.95×**，且
trace / 统计 / 异常与 starter **逐项一致**；强模型 DeepSeek V4.1 Flash 单次独立试做
隐藏判分 **100/100、resolved=true、3/3 缺陷**。

- **交付仓库**：https://github.com/laisy25/clawhunt-23253-loom-runtime
- **相关作品**：#23256 STRATA（文件系统快照）、#23262 CONCORD（共识库）、#23266 EDDY
  （流处理）、#23240 Vellum（渲染）、#23220 EMBER（自动微分）
- **预计交付时间**：中标后 1 天内（题包/参考解/verifier/证据/试做已就绪；含 1 轮小改）
- **来源授权**：全原创、全合成；无第三方素材/真实数据/凭证/隐私；MIT + CC BY 4.0 + CC0

## 一、验收对照（客户 4 条）

| 验收原文 | 交付物 | 证据 / 复跑 |
| --- | --- | --- |
| 1. 一道完整的「并发运行时·Performance Optimization」题：任务、环境、参考解、Rubric、Blocking Criteria 齐全 | `TASK.md` / `harbor/instruction.md`；`harbor/environment/`（Dockerfile + starter：`loom/` 慢基线、`docs/SPEC.md`、24 项公开测试、`bench/`）；`harbor/solution/`（参考解 + 15 项回归 + `solve.sh`）；`RUBRIC.md`；`BLOCKING_CRITERIA.md`；`harbor/tests/`（`test.sh` + 隐藏 verifier） | `python -m pytest -q`（包级验收）；参考解隐藏判分 **100.00/100、resolved=true、reward=1**（`evidence/verifier_reference.json`） |
| 2. Rubric 准确可执行，覆盖代码质量、测试质量、修改范围、代码规范 | 7 维 100 分：正确性 35（BC-1）、性能 25（BC-2）、并发语义一致性 10（BC-3）、代码质量 10、测试质量 10（BC-5）、修改范围 5（BC-4）、代码规范 5；全部由 `run_verifier.py` 与 `quality_check.py`/`style_check.py`/`scope_check.py` 自动判定 | starter **65.00**（BC-2/BC-5 失败）；参考解 **100.00**；4 个校准变体 94/95/80/90 均 `reward=0`（`evidence/calibration.md`） |
| 3. 附至少一个主流强模型试做结果 | `MODEL_TRIAL.md`、`evidence/model_trial/`（提示逐字稿、provenance、试做报告、提交 diff、隐藏判分 JSON 与摘要） | DeepSeek V4.1 Flash 单次独立试做（约 27 分钟）→ 隐藏判分 **100.00/100、resolved=true、reward=1**（fanout 22.2×、timers 35.4×、channels 11.6×、scopes 6.5×、cancel 15.9×、合计 15.0×；3/3 缺陷；51 测试/301 断言） |
| 4. 附来源与授权说明 | `SOURCES_AND_LICENSES.md`、`LICENSE`（MIT）、`LICENSE-DOCS.md`（CC BY 4.0）、合成数据 CC0 1.0、`identify.py`、`SHA256SUMS`、`evidence/MANIFEST.sha256` | 全原创；`python identify.py --check` → 0 实质重复（`evidence/identify_check.txt`）；全文件校验和 |

## 二、题目设计：难在哪

**契约（`docs/SPEC.md`，约 300 行）**：任务 = 生成器函数，每次 `yield` 一个请求
（`sleep`/`yield_now`/`check_cancelled`/`join`/`channel.send`/`channel.recv`/
`scope.join`）。虚拟时钟以微秒计，只在就绪队列为空时推进；就绪队列 FIFO；定时器按
`(deadline, seq)` 排序并一次性触发同一截止时间的全部定时器；通道为 FIFO 缓冲
（`capacity=0` 无界），关闭后已缓冲 item 仍可被接收，等待接收者/发送者按阻塞顺序
唤醒；作用域为结构化并发：子任务失败即记录 `scope.fail` 并取消同级（按任务 id
升序），拥有者任务结束/被取消时取消其作用域；取消在检查点交付，阻塞任务立即唤醒、
待启动任务永不运行；死锁检测列出阻塞任务 id；规范 trace 共 9 类事件、逐字节可比；
`RuntimeStats` 9 个计数精确。

**starter 的 6 个朴素慢点（正确但平方级）**：`list.pop(0)` 就绪队列；每次线性扫描
全部定时器；任务完成时扫描全部任务找 join 者；每次通道收发扫描全部任务找等待者
（按阻塞顺序挑最早者）；每个子任务结束时重扫作用域子任务列表；作用域取消扫描全部
任务；`stats()` 每次全表统计。

**参考解的关键点**：`deque` 就绪队列；`heapq` 定时器 + 惰性失效；每目标任务
`_joiners`（按任务 id 升序唤醒）；每通道 FIFO 等待 `deque` + 惰性跳过；作用域
`_remaining` 计数 + 只遍历 `scope._children`；取消传播只走拥有作用域与子任务列表；
统计 O(1) 计数。全部保持 trace 事件顺序与 starter 一致（`scripts/crosscheck.py`
在 200 个随机/边界场景上逐项对拍）。

**为什么是专家级**：优化面横跨调度、定时器、通道、结构化取消与统计；既要拿到
10–35× 的算法级加速，又要逐事件守住 trace 顺序、取消竞态、等待者 FIFO 与任务 id
顺序的差异、作用域失败传播、死锁恢复；还要自己写测试抓住 3 个公开测试抓不到的
语义缺陷（拥有者正常退出、join 唤醒顺序、自取消检查点）。

## 三、目录结构

```text
TASK.md / harbor/instruction.md      题面（BC-1..BC-5、Rubric、约束、自检命令）
RUBRIC.md                            7 维 100 分可执行评分 + 总对照表 + 校准变体
BLOCKING_CRITERIA.md                 5 条硬闸门、判定表、阈值依据、复跑命令
SOURCES_AND_LICENSES.md              来源、授权、合规、未实跑项如实说明
MODEL_TRIAL.md                       强模型试做：提示、输出、判分、provenance、局限
harbor/task.toml                     Harbor schema 1.4 任务定义
harbor/environment/Dockerfile        python:3.12-slim + pytest 9.2.0 + ruff 0.17.6，/app，无外网
harbor/environment/workspace/        starter：loom/（慢基线）、docs/SPEC.md、tests/（24 公开）、bench/
harbor/solution/                     参考解 loom/ + tests/test_optimized.py（15 项）+ solve.sh
harbor/tests/test.sh                 Harbor verifier 入口（/tests → /logs/verifier）
harbor/tests/verifier/               run_verifier.py、hidden_cases.py、hidden_spec.py、workloads.py、
                                     scope_check.py、quality_check.py、style_check.py、
                                     baseline_loom/（未改 starter oracle）、faults/（3 注入缺陷）
scripts/                             run_local_check.py、crosscheck.py、check_faults.py、
                                     make_faults.py、make_manifest.py、make_sha256sums.py
tests/test_package.py                包级验收（四部分/Manifest/Rubric/证据/试做/授权/校验和）
evidence/                            原始运行输出、verifier 判分 JSON、校准、试做、索引、校验和
```

## 四、本机实测（Linux/WSL2 Ubuntu、Python 3.12.3、单核）

隐藏负载：`fanout` ~4,800 任务；`timers` ~3,500 任务/7,000 定时器；`channels` 800+800
/16,000 消息；`scopes` 1,200 组/8,400 子任务；`cancel` 5,000 子任务。starter 与候选
同机同轮各 3 种子取中位；原始输出 `evidence/verifier_reference.json`。

| 阶段 | starter | 参考解 | 加速比 | 闸门 | 强模型试做 | 试做加速比 |
| --- | --- | --- | --- | --- | --- | --- |
| fanout | 0.5875 s | **0.0286 s** | **20.55×** | ≥5.0× / ≤0.8 s | 0.0268 s | 22.23× |
| timers | 1.1191 s | **0.0316 s** | **35.43×** | ≥8.0× / ≤0.8 s | 0.0321 s | 35.39× |
| channels | 0.7056 s | **0.0609 s** | **11.59×** | ≥5.0× / ≤1.0 s | 0.0600 s | 11.58× |
| scopes | 0.5031 s | **0.0850 s** | **5.92×** | ≥3.5× / ≤1.5 s | 0.0810 s | 6.52× |
| cancel | 0.6459 s | **0.0465 s** | **13.90×** | ≥6.0× / ≤0.8 s | 0.0401 s | 15.91× |
| 合计 | 3.5612 s | **0.2525 s** | **14.10×** | ≥7.0× / ≤3.5 s | 0.2399 s | 14.97× |
| 扩展性 2k→6k | 8.695× | **2.954×** | — | ≤4.5 | 3.447× | — |

判分：参考解 **100.00/100、resolved=true、reward=1**（16/16 核心、13/13 并发、
11/11 API、3/3 缺陷、质量 10/10、规范 5/5、范围 5/5）；starter **65.00/100、
resolved=false、reward=0**（BC-2、BC-5 失败）；校准变体 `weak_tests` 94、
`scope_violation` 95、`semantic_fault` 80、`no_tests` 90，全部 `reward=0`。

公开 bench（`bench/bench.py --seed 23253`，公开规模）：starter scale 1 = 0.186 s、
scale 3 = 1.530 s；参考解 scale 1 = 0.035 s、scale 3 = 0.115 s（`evidence/bench.txt`）。

## 五、复跑

```bash
# 0) 包级验收（交付物自检；约 3 s）
python -m pytest -q

# 1) 一键重建证据（Linux/WSL2；约 4–5 分钟；含参考解/基线/校准/对拍/缺陷/校验和）
python scripts/run_local_check.py --with-baseline --with-calibration
#    identify.py --check 在 WSL 上扫描同目录大量 node_modules 较慢；
#    可在 Windows 上单独跑：python identify.py --check --deliveries ..

# 2) 单独看参考解（在临时副本里）
cp -r harbor/environment/workspace /tmp/sub
bash harbor/solution/solve.sh            # SOLUTION_DIR=$PWD/harbor/solution APP_DIR=/tmp/sub
python -m pytest -q                      # 公开 24 passed
python -m pytest -q tests/test_optimized.py   # 参考回归 15 passed
python bench/bench.py --seed 23253 --scale 3

# 3) 隐藏 verifier（对任意工作区副本；与 Harbor tests/test.sh 同一入口）
python harbor/tests/verifier/run_verifier.py \
  --submission /tmp/sub --out /tmp/ref.json --reward-dir /tmp/reward-ref

# 4) Harbor（需 Docker；本机未实跑，见 §六）
#    harbor run --task harbor/task.toml
```

### 验收方一步判定（4 条验收各一条命令 + 期望输出）

| 验收 | 命令（仓库根目录） | 期望 |
| --- | --- | --- |
| 1 完整题 | `python -m pytest -q` | 包级测试全绿（四部分齐全、Harbor 1.4、参考解 100、starter 65、校准 0） |
| 2 Rubric 可执行 | `python -m pytest -q -k "rubric or reference_and_baseline or evidence_reports"` | 全绿；`RUBRIC.md` 7 维 → 执行函数 → 实测值对照 |
| 3 强模型试做 | `cat MODEL_TRIAL.md && python -c "import json;d=json.load(open('evidence/model_trial/verifier_result.json',encoding='utf-8'));print(d['rubric_score'],d['resolved'],d['blocking'])"` | 见 `MODEL_TRIAL.md`；判分 100.00 / True / 全过；提交 diff 随包 |
| 4 来源授权 | `python identify.py --check --deliveries ..` | `no substantive overlap with sibling deliveries (task content is original)` |

## 六、Harbor 打包与未实跑项（如实）

- **未实跑**：本机未安装 Docker，**没有**执行 `docker build`、`harbor run` 或容器内
  判分；**不伪造**构建日志、镜像 digest 或 CI 记录；`evidence/container/` 不存在。
  等价验证：在 Linux/WSL2 上用同一 `run_verifier.py` 与 `tests/test.sh` 同构入口完成
  参考解 100 / starter 65 / 校准 0 的完整判分，并静态核对 `task.toml`/`Dockerfile`/
  `test.sh`/`solve.sh`（`tests/test_package.py::test_harbor_task_definition`）。
- **Harbor 1.4 约定**：`environment/Dockerfile` 把 `workspace/` 复制到 `/app`；
  `solution/solve.sh` 把 `harbor/solution/loom/` 与 `tests/test_optimized.py` 覆盖进
  `/app`；`tests/test.sh` 从 `/tests`、`/app`、`/logs/verifier` 运行 verifier 并写
  `reward.txt`/`rubric.json`。`task.toml`：`schema_version="1.4"`、`workdir=/app`、
  `network_mode="no-network"`、`cpus=1`、`memory_mb=2048`、verifier 900 s、agent 3600 s。
- **给验收方的 Harbor 一步复跑（需已安装 Docker + Harbor；本机未实跑，仅给命令与
  预期，不声称已执行）**：

  ```bash
  # 1) 构建环境镜像（预期 exit 0；含 Python 3.12 + pytest 9.2.0 + ruff 0.17.6）
  docker build -t loom-23253 harbor/environment
  # 2) 参考解：把 solution 覆盖进镜像副本，再用 test.sh 同构入口判分
  #    预期：rubric=100.00、reward=1、exit 0
  docker run --rm -v "$PWD/harbor/solution:/solution:ro" -v "$PWD/harbor/tests:/tests:ro" loom-23253 \
    bash -lc 'cp -r /solution/loom/. /app/loom/ && cp /solution/tests/test_optimized.py /app/tests/ && bash /tests/test.sh'
  # 3) 未改 starter（预期：rubric=65.00、reward=0、exit 0；无 tests/test_optimized.py）
  docker run --rm -v "$PWD/harbor/tests:/tests:ro" loom-23253 bash /tests/test.sh
  # 或按 Harbor 1.4 约定：harbor run --task harbor/task.toml（需本机 Harbor CLI）
  ```

  本机无 Docker，以上命令**未执行**；若验收方在具备 Docker 的环境复跑，可将
  `docker build` 日志、容器内参考解/starter/校准判分日志与镜像 digest 放入
  `evidence/container/`（当前**不存在**该目录）。
- **性能环境**：阈值在 Linux/WSL2（Python 3.12）校准；容器内为 Linux。相对加速比与
  扩展性比是主判据，绝对上限留 5–10 倍余量（如 `total` 参考 0.25 s / 上限 3.5 s）。
  在明显更慢的机器上仍按相对比判定。
- **依赖与访问**：运行期仅 Python 3.12 标准库；pytest/ruff 仅验收/开发期；无网络、
  无账号、无凭证、无环境变量；verifier 只读 `/app`、`/tests`、`/logs/verifier` 与
  系统临时目录。

## 七、已知局限与边界

- Docker/Harbor 容器实跑未执行（本机无 Docker，已声明）；等价验证与静态核对随包。
- Windows 计时不作为验收；公开 bench 在 Windows 上偏慢（Python 3.14 + NTFS），
  Linux 数据见 `evidence/bench.txt`。
- 强模型试做仅 DeepSeek V4.1 Flash 单次；未做多模型横向对比。
- 隐藏负载与阈值基于 1 CPU / 2 GB 的 Linux 环境；若验收机 CPU 极慢，绝对上限仍留
  5–10 倍余量，相对比不受影响。
- 试做发现并已修复的白名单瑕疵：`contextvars` 已加入 `TASK.md`/`README.md`/
  `manifest.json`；不影响题目语义。
- 不含：Docker 构建/`harbor run` 容器实跑；多模型对比；其它领域题目；真实业务系统/
  数据/凭证。

## 八、来源与授权（摘要）

全原创、全合成；无第三方素材/真实生产数据/凭证/隐私。代码 MIT、文档 CC BY 4.0、
合成数据与生成产物 CC0 1.0；授权覆盖 AI 模型训练/评测/改写加工。详见
`SOURCES_AND_LICENSES.md`；`python identify.py --check` 与同级交付 0 实质重复；
`sha256sum -c SHA256SUMS` 与 `evidence/MANIFEST.sha256` 锁定交付版本。
