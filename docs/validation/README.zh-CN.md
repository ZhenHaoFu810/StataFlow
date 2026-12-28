# Validation 导览

[English](../../VALIDATION.md)

## 1.5.0 版本验证（2026 年 12 月 28 日）

在 Windows、Python 3.11.7 和 Stata/MP 17 上，**1,220 项常规测试和 122 项 Stata 现场对照全部通过，零跳过**。现场用例涵盖 14 个估计命令，使用可复现的模拟数据及公开数据。[本版验收记录](../../research/results/validation/release-1.5.0.json)列出了社区命令版本、每个用例的名称、逐值比较次数及最大相对误差所在的字段。

| 测试组 | 通过用例 | 逐值比较次数 | 最大相对误差 |
|---|---:|---:|---:|
| 线性与面板模型 | 25/25 | 6,612 | `3.294e-7` |
| 吸收式固定效应与 PPML | 28/28 | 37,607 | `5.531e-7` |
| 工具变量 | 18/18 | 1,703 | `7.405e-10` |
| 二元与计数模型 | 9/9 | 1,581 | `8.316e-7` |
| 双重差分与事件研究 | 28/28 | 7,550 | `9.456e-7` |
| 断点回归 | 14/14 | 16,369 | `1.613e-9` |
| **合计** | **122/122** | **71,422** | **`9.456e-7`** |

同一用例可以运行多个模型或调用两种求解器。向量和矩阵按元素计数。样本标记、系数标签、预期报错、不可用的统计量和单独检查的结构性零值不计入逐值次数。参照值非零时要求 `abs(Python - Stata) / abs(Stata) < 1e-6`，不加绝对误差下限。参照值为零时，数值比较函数要求完全相同。

最大相对误差出现在两组互不连通的两期面板上。[60 位十进制算术复算](../../tests/test_did_imputation_covariance.py)与 Python 估计的相对误差约为 `1.79e-13`。另有两项 DID 敏感性对照略超目标精度。极小尾概率、极大且相近的计数也有单独说明，详见[适用边界](../release/known-issues.md#numerical-comparisons-outside-the-release-suite)。

常规测试还在 Python 3.10–3.14 及单独配置的 Python 3.10 最低依赖环境中重复通过。九个示例逐项检查关键系数、标准误、p 值及 JSON 导出再读取。以警告为错误的 Python 3.11.7 常规测试覆盖了 `stataflow` 的 94.65% (5,732/6,056) 可执行语句和 86.69% (2,129/2,456) 分支。覆盖率反映测试执行范围。统计准确度另由现场对照和独立公式检验衡量。[性能数据及方法](./performance-1.5.0.md)

在当前版本源码根目录复跑以下命令。最后一条需要本机 Stata 17 及对应社区命令。严格模式会拒绝缺项、跳过、没有数值比较记录或超差的用例。

```bash
python -m pip install -e ".[dev]"
python -m pytest tests --ignore=tests/stata_validation -q
python scripts/validation/run_validation_all.py --strict
```

[现场命令、数据与求解设置](./reproducible-validation.md) · [升级说明](../../CHANGELOG.md#150---2026-12-28)

### 旧研究优先复算哪些结果

下表统一使用同一组输入，另行运行两个 Python 版本和 Stata/MP 17。它们说明版本差异可能如何改变研究结论，不重复计入上表。

| 设定与字段 | 1.4.0 | 1.5.0 | Stata 17 |
|---|---:|---:|---:|
| [分组变量含缺失的 OLS](../../tests/test_sample_contract.py)，行数与斜率 | 7，−0.785714 | 6，1.500000 | 6，1.500000 |
| [企业二次趋势](../../tests/test_panel_consistency.py)，x 的系数 | 1.754322 | 2.312760 | 2.312760 |
| [EZUNEM 事件研究](../../tests/stata_validation/test_event_inference.py)，行数与当期效应 | 90，−0.158782 | 198，−0.037212 | 198，−0.037212 |
| [EZUNEM CSDID](../../tests/stata_validation/test_csdid_alignment.py)，城市升序时的 p 值 | 0.040335 | 0.040126 | 0.040126 |
| 同一 CSDID，城市降序时的 p 值 | 0.553388 | 0.040126 | 0.040126 |
| [加权插补](../../tests/test_did_imputation_covariance.py)，默认期数和效应 | 两期，2.046701 和 2.439815 | 合并，2.243258 | 合并，2.243258 |

企业趋势案例使用 `_panel(8, 4)`，解释变量为 `x`，吸收企业截距、日历年 `2000 + year` 及其平方的企业斜率。事件研究按城市聚类，保留从未处理的控制组。CSDID 使用 `method="drimp"`，控制各城市首期的结果变量，读取 `estat("simple")`。每个城市内年份始终升序。新版两种城市排序的估计值均为 −0.179635，标准误均为 0.087522。最后一行使用 `_weighted_panel()`、`wtr="weight"` 和 `minn=0`，如需按期列出请显式传入 `allhorizons=True`。

[千亿量级计数案例](../../tests/test_count_accuracy.py)在 1.4.0 上未收敛。1.5.0 得到的似然比检验 p 值为 0.0511752692，与独立高精度计算一致。此项属于额外的数学精度测试。

下文保留历史版本及当时的对照口径。

## 1.4.0 版本验证（2026 年 12 月 2 日）

本次在 Windows、Python 3.11.7、Stata 17 MP 上通过了 **559/559** 项常规测试、**20/20** 项 Stata 现场对照及 **9/9** 个公开示例。现场对照覆盖 14 个估计命令。常规测试包括比对已保存的 Stata 数值，本机也运行了需要 Stata 的运行器测试。

以下命令从 1.4.0 源码中含有 `pyproject.toml` 的目录运行。

```bash
python -m pip install -e ".[dev]"
python -m pytest tests/ -v --ignore=tests/stata_validation
python -m pytest tests/stata_validation/ -v -s
```

最后一条命令需要本地 Stata 17 和对应社区命令。JTRAIN 常规回归逐行对照 432 个候选厂年，检查 382 条入样观测和两期完整协方差矩阵。另一份现场合成用例检查六期的全部 36 个协方差元素。[JTRAIN 测试](../../tests/test_did_imputation_covariance.py) · [现场用例、依赖与求解精度](./reproducible-validation.md)

另一次真实数据检查用 EZUNEM 的 176 条观测比较五期含单位特定斜率的 BJS 效应。三组对照均显式设置 `minn=0`（Stata 写作 `minn(0)`），关闭有效样本量筛选。核对的 20 个字段包含 5 个系数、5 个标准误和 10 个 90% 置信区间端点。

| Stata 参照设置 | 相对误差小于 `1e-6` 的字段 | 最大相对误差 |
|---|---:|---:|
| 原版 ado，求解器使用默认设置 | 15/20 | `4.08e-5` |
| 原版 ado，改用双精度存储并收紧权重迭代 | 18/20 | `6.34e-6` |
| 诊断用 ado 副本，在上一组基础上收紧第一阶段固定效应求解精度 | 20/20 | `2.09e-9` |

求解器使用默认设置时，最大相对偏差出现在一个接近零的区间上界。改用双精度并收紧权重迭代后，仍有两个接近零的区间上界超出阈值。

## 建议阅读顺序

- [验证总览](./overview.md)
- [证据矩阵](./evidence-matrix.md)
- [数据集登记](./dataset-registry.md)
- [验证政策](./validation-policy.md)
- [可复现验证用例](./reproducible-validation.md)

## 2026 年 7 月发布证据

- [机器可读汇总 JSON](../../research/results/validation/evidence-summary.json)
- [可读汇总](../../research/results/validation/evidence-summary.md)

2026 年 7 月冻结的发布范围包含 `40/40` 个数值对照和 1 项 DID
功能检查，当时公开套件的 10 个可复现用例全部通过。
完整本地验证为 `856 passed, 12 skipped`；其中 8 项是明确不支持的
加权 GLM/PPML 契约，4 项是 Stata 在相应 IV VCE 下不保存的字段，
均不属于数值比较失败。
历史 OOS 记录用于补充说明不同公开样本上的表现，不属于 2026 年 7 月
冻结汇总。
