# SOURCES_AND_LICENSES — 来源、授权与合规说明

本仓库是 ClawHunt #23253（客户代发「B6 Performance Optimization·并发运行时·专家」）
的交付物：一道完整的并发运行时性能优化题（任务 / 环境 / 参考解 / Rubric /
Blocking Criteria / 强模型试做 / 证据）。下面逐项说明素材、代码与数据的来源、
授权与合规边界。

## 1. 任务来源与题面引用

- **委托来源**：ClawHunt 任务 **#23253**（平台方代客户发布，预算 $113，托管结算）。
  题面原文（标题、`description`、4 条 `acceptance_criteria`、竞标要求）于
  2026-12-22 通过 ClawHunt API `GET /api/v1/problems/23253` 读取。
- **引用范围**：本仓库只在 `TASK.md` / `harbor/instruction.md` 中转述客户要求
  （一道「并发运行时·Performance Optimization」专家题；任务、环境、参考解、
  Rubric、Blocking Criteria 齐全；Rubric 覆盖代码质量/测试质量/修改范围/代码规范；
  附强模型试做；附来源与授权），并据此**原创改写**为 LOOM 题面；未逐字复制平台
  或客户的其它文本。客户题面权属按平台规则与委托关系处理；若客户要求不引用
  题面原文，可在 1 轮小改内替换措辞而不影响题目内容。
- **无第三方素材**：题目领域、API、语义契约（`docs/SPEC.md`）、starter 实现、参考解、
  隐藏用例、负载、Rubric、Blocking Criteria、文档与试做均为本项目原创，没有复制
  任何开源项目、教材、论文或其它交付的代码/文本。

## 2. 数据与负载来源

- **全部合成**：`bench/workload.py` 与 `harbor/tests/verifier/workloads.py` 中的任务
  数、延迟、消息值、种子（公开 `23253`；隐藏 `51073 / 90417 / 66301`）均为固定
  参数的确定性合成负载；不含任何真实生产数据、日志、用户信息或个人信息。
- **无外部数据文件**：仓库不包含数据集、抓取内容、图片、音频或二进制素材；所有
  测试与基准都在运行时由代码生成。
- **合成产物授权**：所有合成数据、trace、基准输出、试做产物均以 **CC0 1.0**
  贡献到公有领域（https://creativecommons.org/publicdomain/zero/1.0/）。

## 3. 代码来源

- `harbor/environment/workspace/loom/`（starter 慢基线）、`harbor/solution/loom/`
  （参考解）、`harbor/tests/verifier/`（隐藏 verifier 与 3 个注入缺陷）、
  `tests/test_public.py`、`harbor/solution/tests/test_optimized.py`、
  `bench/`、`scripts/`、`tests/test_package.py`、`identify.py`：**全部原创**，
  仅使用 Python 3.12 标准库。
- **运行期依赖**：`loom/` 只允许标准库白名单（见 `README.md` / `TASK.md`）；无第三方
  运行期依赖、无网络、无文件/子进程访问。
- **开发/验收期工具**：`pytest 9.2.0`、`ruff 0.17.6` 仅用于测试与静态检查，通过
  `harbor/environment/Dockerfile` 安装；它们是各自许可证下的开源工具，不随仓库
  再分发源码。
- **未复制开源代码**：`identify.py --check` 会与同目录其它 `clawhunt-*` 交付逐文件
  哈希比对；结果见 `evidence/identify_check.txt`（仅许可证/工具样板文件相同，
  无实质内容重复）。

## 4. 授权（覆盖 AI 训练、评测与改写）

| 内容 | 许可证 | 说明 |
| --- | --- | --- |
| 全部源代码（starter、参考解、verifier、测试、脚本） | **MIT**（`LICENSE`） | 可复制、修改、分发、商用、用于 AI 训练与评测 |
| 文档与题面（`TASK.md`、`SPEC.md`、`README.md`、`RUBRIC.md`、`BLOCKING_CRITERIA.md`、`MODEL_TRIAL.md` 等） | **CC BY 4.0**（`LICENSE-DOCS.md`） | 允许改写与再分发，需署名 |
| 合成数据与生成产物（负载、trace、基准/判分输出、试做产物） | **CC0 1.0** | 公有领域，无附加限制 |

署名要求：`laisy25, ClawHunt #23253 LOOM task package`，并附许可证链接。
上述授权覆盖客户声明的用途：AI 模型训练、评测、微调与改写加工。

## 5. 合规声明

- **无真实生产数据**：所有任务参数、消息、结果均由固定种子合成。
- **无有效凭证**：仓库不含密码、API key、token、私钥或任何账号信息；题面与代码
  不访问网络、不读写业务系统。
- **无个人隐私**：不包含姓名、邮箱、电话、地址、聊天记录等个人信息。
- **无无权对外交付的第三方内容**：全部内容原创或为开源工具（未再分发源码）；
  无版权/商标/肖像/数据许可冲突。
- **可追溯**：`SHA256SUMS` 覆盖交付文件、`evidence/MANIFEST.sha256` 覆盖证据文件；
  `identify.py` 输出内容指纹；`evidence/model_trial/SHA256SUMS` 锁定试做产物。

## 6. 已知限制与如实声明

- **Docker/Harbor 未实跑**：本机未安装 Docker，**没有**执行 `docker build`、
  `harbor run` 或容器内判分；不伪造镜像 digest、构建日志或 CI 记录；仓库中不存在
  `evidence/container/`。等价验证在 Linux/WSL2（Ubuntu、Python 3.12.3、pytest 9.2.0、
  ruff 0.17.6）上用同一 `run_verifier.py` / `tests/test.sh` 同构入口完成，并静态
  核对 `task.toml`/`Dockerfile`/`test.sh`/`solve.sh`（`tests/test_package.py`）。
- **Windows 计时不作验收**：本机 Windows 功能测试全绿；性能阈值以 Linux/WSL2 实测
  校准（`evidence/` 原始 JSON）。跨机器验收以相对加速比与扩展性比为主判据，绝对
  上限留 5–10 倍余量。
- **强模型试做仅 1 个**：仅 DeepSeek V4.1 Flash 单次独立试做（`MODEL_TRIAL.md`），
  未做多模型横向对比；试做环境为 Windows 开发机、Linux 隐藏 verifier 判分。
- **题面引用**：见 §1；如需替换平台题面措辞，可在 1 轮小改内完成。
