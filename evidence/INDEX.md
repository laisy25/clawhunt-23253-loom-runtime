# evidence/ — 索引

本目录是 ClawHunt #23253 LOOM 题包的原始证据。除 `package_tests.txt` 外均由
`scripts/run_local_check.py --with-baseline --with-calibration` 在 Linux/WSL2
（Ubuntu、Python 3.12.3、pytest 9.2.0、ruff 0.17.6）上重建；`identify_check.txt`
在 Windows 上生成（WSL 上扫描同级交付的 `node_modules` 较慢，同一脚本、同一逻辑）。

| 文件 | 内容 | 生成方式 |
| --- | --- | --- |
| `tests.txt` | starter 公开 24 passed；参考解公开 24 passed；参考回归 15 passed；ruff clean | `run_local_check.py` |
| `bench.txt` | 公开 bench（seed 23253）starter vs 参考解，scale 1/3，五阶段耗时与 trace 摘要 | `bench/bench.py` |
| `golden_crosscheck.txt` | starter vs 参考解 200 个随机/边界场景逐项对拍（0 mismatch） | `scripts/crosscheck.py --seeds 40` |
| `mutants.txt` | 参考回归测试对 3 个注入缺陷的捕获结果（3/3 CAUGHT） | `scripts/check_faults.py` |
| `identify.txt` | 题包内容指纹（分组 SHA-256、instruction SHA-256） | `identify.py` |
| `identify_check.txt` | 与同级 `clawhunt-*` 交付逐文件哈希比对（0 实质重复） | `identify.py --check --deliveries ..`（Windows） |
| `verifier_reference.json` / `.txt` | 参考解隐藏判分（100.00 / resolved=true / reward=1）与完整明细 | `run_verifier.py` |
| `verifier_baseline.json` / `.txt` | 未改 starter 隐藏判分（65.00 / false / 0；BC-2、BC-5 失败） | `run_verifier.py` |
| `verifier_weak_tests.json` / `.txt` | 校准：弱测试（94.00，BC-5 失败） | `run_verifier.py` |
| `verifier_scope_violation.json` / `.txt` | 校准：越界修改（95.00，BC-4 失败） | `run_verifier.py` |
| `verifier_semantic_fault.json` / `.txt` | 校准：`fault_owner_exit`（80.00，BC-3/BC-5 失败） | `run_verifier.py` |
| `verifier_no_tests.json` / `.txt` | 校准：无测试文件（90.00，BC-5 失败） | `run_verifier.py` |
| `reward_reference/`、`reward_baseline/`、`reward_<label>/` | `reward.txt` 与 `rubric.json`（Harbor 同构输出） | `run_verifier.py --reward-dir` |
| `calibration.md` | 4 个校准变体汇总（全部 reward=0） | `run_local_check.py` |
| `model_trial/` | 强模型试做：`prompt.md`、`provenance.txt`、`report.md`、`verifier_result.json`、`verifier_summary.txt`、`reward.txt`、`submission/`（4 个改动 loom 文件 + 新增测试 + `trial.diff`）、`SHA256SUMS` | 独立试做 + `run_verifier.py` |
| `package_tests.txt` | 包级验收（`python -m pytest -q`）输出 | `run_local_check.py` |
| `MANIFEST.sha256` | 本目录文件校验和（不含 `MANIFEST.sha256` 与 `package_tests.txt`） | `scripts/make_sha256sums.py` |
| `INDEX.md` | 本索引 | 手写 |

**校验**（仓库根目录）：

```bash
sha256sum -c SHA256SUMS
cd evidence && sha256sum -c MANIFEST.sha256
cd model_trial && sha256sum -c SHA256SUMS
cd model_trial/submission && sha256sum -c MANIFEST.sha256
```

**关键实测**（Linux/WSL2，Python 3.12.3，单核；3 种子中位）：

| 阶段 | starter | 参考解 | 加速比 | 试做 | 试做加速比 |
| --- | --- | --- | --- | --- | --- |
| fanout | 0.5875 s | 0.0286 s | 20.55× | 0.0268 s | 22.23× |
| timers | 1.1191 s | 0.0316 s | 35.43× | 0.0321 s | 35.39× |
| channels | 0.7056 s | 0.0609 s | 11.59× | 0.0600 s | 11.58× |
| scopes | 0.5031 s | 0.0850 s | 5.92× | 0.0810 s | 6.52× |
| cancel | 0.6459 s | 0.0465 s | 13.90× | 0.0401 s | 15.91× |
| 合计 | 3.5612 s | 0.2525 s | 14.10× | 0.2399 s | 14.97× |
| 扩展性 2k→6k | 8.695× | 2.954× | — | 3.447× | — |

**未实跑**：Docker 构建与 `harbor run` 容器内判分（本机无 Docker；不伪造日志/镜像
digest/CI 记录；`evidence/container/` 不存在）。等价验证在 Linux/WSL2 上以同一
`run_verifier.py` / `tests/test.sh` 同构入口完成。
