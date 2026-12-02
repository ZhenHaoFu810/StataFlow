# Validation 导览

[English](../../VALIDATION.md)

## 2026 年 12 月 2 日开发源码验证

本次在 Windows、Python 3.11.7、Stata 17 MP 上通过了 **559/559** 项常规测试、**20/20** 项 Stata 现场对照及 **9/9** 个公开示例。现场对照覆盖 14 个估计命令。常规测试包括比对已保存的 Stata 数值，本机也运行了需要 Stata 的运行器测试。

以下命令从含有 `pyproject.toml` 的源码目录运行。

```bash
python -m pip install -e ".[dev]"
python -m pytest tests/ -v --ignore=tests/stata_validation
python -m pytest tests/stata_validation/ -v -s
```

最后一条命令需要本地 Stata 17 和对应社区命令。JTRAIN 常规回归逐行对照 432 个候选厂年，检查 382 条入样观测和两期完整协方差矩阵。另一份现场合成用例检查六期的全部 36 个协方差元素。[JTRAIN 测试](../../tests/test_did_imputation_covariance.py) · [现场用例、依赖与求解精度](./reproducible-validation.md)

另一次真实数据检查用 EZUNEM 的 176 条观测比较五期含单位特定斜率的 BJS 效应，共核对 20 个系数、标准误和 90% 区间端点。参照 ado 使用默认设置时，15 个字段达到 `1e-6` 相对误差标准。改用双精度并收紧权重迭代后，18 个字段达标，两个接近零的区间上界仍有最高 `6.34e-6` 的相对偏差。仅在诊断用 ado 副本中进一步收紧第一阶段固定效应求解精度后，20 个字段才全部达标。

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
