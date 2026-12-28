# StataFlow

**面向 Python 的 Stata 对齐计量经济学工具包，在已记录的支持范围内提供字段级验证。**

[English](README.md)

[![CI](https://github.com/ZhenHaoFu810/StataFlow/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ZhenHaoFu810/StataFlow/actions/workflows/ci.yml)
[![PyPI 版本](https://img.shields.io/pypi/v/stataflow.svg)](https://pypi.org/project/StataFlow/)
[![下载量](https://static.pepy.tech/badge/stataflow)](https://pepy.tech/projects/stataflow?timeRange=threeMonths&category=version&includeCIDownloads=true&granularity=weekly&viewType=line&versions=Total%2C1.*%2C0.*)
[![Python 3.10-3.14](https://img.shields.io/badge/Python-3.10--3.14-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![许可证](https://img.shields.io/pypi/l/stataflow.svg)](LICENSE)
[![类型标记](https://img.shields.io/pypi/types/stataflow.svg)](https://pypi.org/project/StataFlow/)
[![Stata 验证](https://img.shields.io/badge/Stata_validation-documented_support_surface-1f6f5f.svg)](VALIDATION.md)

[安装](#安装) · [快速开始](#快速开始) · [验证](#验证状态) · [文档](#文档) · [参与贡献](CONTRIBUTING.md)

## 项目定位

StataFlow 让研究者在 Python 中使用熟悉的 Stata 命令拟合模型，查看系数、标准误和进入估计的观测。项目覆盖 14 个估计命令，已在合成数据和公开真实数据上按文档所列的选项组合与 Stata 17 逐字段对照。

## 升级到 1.5.0

如果分析涉及分类变量缺失、分组斜率、聚类推断、工具变量、DID 或断点带宽选择，请从原始数据重新估计。部分修正会改变入样观测、系数方向或显著性。[迁移说明](CHANGELOG.md#150---2026-12-28) · [统计口径](docs/adr/ADR-0009-estimation-and-results.md)

- 查看原始行位置、系数名称、完整协方差矩阵和各模型的诊断项。
- 使用加权交替投影估计高维固定效应模型。[查看十组性能对比](docs/validation/performance-1.5.0.md)。
- 在支持的拟合结果上直接计算预测值和边际效应。导出 JSON 时，无法报告的推断数值以 `null` 表示。
- 用固定种子的模拟数据和公开数据复核 Stata 17 返回值。[已知限制](docs/release/known-issues.md)列出了需要留意的数值差异和暂未支持的选项。

## 安装

StataFlow 需要 Python 3.10 或更高版本。模型在 Python 中运行，无需 Stata 许可证。用 pip 可以从 PyPI 安装当前稳定版。

```bash
python -m pip install StataFlow
```

运行依赖为 NumPy、pandas 和 SciPy。已有环境若使用 NumPy 2，请搭配兼容的 pandas 版本，例如 2.3.3。使用 pandas 2.0.0 复现旧研究时，可以采用已验证的 NumPy 1.24.0 环境。[安装问题排查](docs/release/known-issues.md#installing-in-an-existing-environment)

要使用完整示例和验证数据，请下载对应版本的 Git 标签，在含 `pyproject.toml` 的目录运行以下命令。

```bash
python -m pip install -e ".[dev]"
```

**加权 DID 迁移提示**　`did_imputation` 默认将各期处理观测合并估计。逐期分析需要显式传 `allhorizons=True`，按 `tau0`、`tau1` 等名称提取效应。[权重与分组规则](docs/adr/ADR-0010-did-imputation-targets.md)

从 1.3.1 或更早版本升级时，请留意 `did_imputation` 自 1.4.0 起默认要求每项效应的处理组有效样本量达到 30。调整 `minn` 前请先查看[有效样本规则](docs/adr/ADR-0007-did-imputation-effective-sample.md)。

## 快速开始

### Stata 兼容 API

下面用六条观测拟合 OLS 回归，并报告稳健标准误。

```python
import pandas as pd
from stataflow.compat.stata import regress

df = pd.DataFrame({
    "experience": [1, 2, 3, 4, 5, 6],
    "wage": [12.0, 14.5, 14.0, 18.0, 19.5, 21.0],
})
result = regress(df, y="wage", x=["experience"], vce="robust")
result.display()
```

在源码目录运行 `python examples/demo_reghdfe.py`，可以试用带聚类标准误的高维固定效应回归。其余示例覆盖工具变量、二元与计数模型、双重差分和断点回归。[可运行示例](examples/README.md)

### Python 原生 API

原生 API 返回相同的回归结果，并可保留拟合后的估计器。

```python
from stataflow import OLS

model = OLS(data=df, y="wage", x=["experience"])
result = model.fit(vce="robust")
```

### 查看结果

```python
result.display()                         # 完整输出，默认含 95% 置信区间
result.display(detail="compact")        # 精简模式
result.display(show_ci=False)           # 隐藏置信区间
text = result.summary(width=100)        # 返回同一张纯文本结果表
html = result.to_html()                 # 用于报告或 Notebook 的安全 HTML
used = df.loc[result.sample.sample_mask]
fitted = result.predict()
effects = result.margins()
print(effects.params, effects.bse)
payload = result.to_json()
```

## 支持的模型

| 类型 | 命令 | 估计器与 VCE |
|------|------|--------------|
| 线性模型 | `regress`、`areg`、`xtreg_fe`、`reghdfe` | OLS，支持 `ols`、`robust` 和按命令列明的聚类 VCE；仅 `reghdfe` 支持 `dkraay` |
| 工具变量 | `ivregress_2sls`、`ivreghdfe` | 2SLS、GMM2S、LIML、Fuller/k-class、一阶段诊断、弱工具变量检验 |
| 二元/计数模型 | `logit`、`probit`、`poisson` | MLE，支持 `ols`、`robust` 和 `cluster` VCE |
| PPML + HDFE | `ppmlhdfe` | IRLS、固定效应、offset/exposure、separation 检测、`eform` 和常用预测类型 |
| DID | `did_imputation`、`csdid`、`eventstudyinteract` | BJS imputation、Callaway-Sant'Anna、Sun-Abraham IW |
| RD | `rdrobust` | Sharp/fuzzy RD、MSE/CER 带宽选择、协变量、权重、mass points、cluster/nncluster VCE |

完整支持边界见[命令支持矩阵](docs/command-support-matrix/README.md)和[已知问题](docs/release/known-issues.md)。

## 验证状态

1.5.0 通过了 1,220 项常规测试和 122 项 Stata 17 现场用例。现场记录的 71,422 次数值比较中，最大相对误差为 `9.456e-7`。在 EZUNEM 案例中，改变城市排序后，CSDID 的估计值和标准误都保持不变。

[1.5.0 验证报告](docs/validation/README.zh-CN.md)列出了常规测试、Stata 17 逐项对照和复跑设置，也记录了接近零的 DID 数值在不同求解精度下的偏差。一项现场用例可以包含多个模型、逐行样本标记和完整协方差矩阵。验证结论仅适用于用例中实际比较的数据、选项和字段。

## 文档

- [User Guide](docs/USER_GUIDE.md)（[中文](docs/USER_GUIDE.zh-CN.md)）
- [Cookbook](docs/cookbook.md)（[中文](docs/cookbook.zh-CN.md)）
- [Examples](examples/) — 九个确定性 demo 脚本，覆盖全部 14 个公开命令；无需网络或本地 Stata
- [本版验收记录（JSON）](research/results/validation/release-1.5.0.json) · [复跑步骤](docs/validation/reproducible-validation.md)
- [软件引用信息](CITATION.cff)。使用时也请引用所采用的方法和数据来源。
- [Changelog](CHANGELOG.md)

## 运行测试

```bash
# 单元和集成测试
python -m pytest tests/ -v --ignore=tests/stata_validation

# 可复现 Stata 验证用例（需要本地 Stata 17）
python scripts/validation/run_validation_all.py --strict
```

## 社区

- [贡献指南](CONTRIBUTING.md) — 开发流程、测试要求与 PR 检查
- [安全政策](SECURITY.md) — 支持的版本与私密漏洞报告渠道
- [行为准则](CODE_OF_CONDUCT.md)

## 项目成长

<p align="center">
  <a href="https://www.star-history.com/#ZhenHaoFu810/StataFlow&Date">
    <img src="docs/assets/star-history-2026-10-09.png" alt="截至 2026 年 10 月的 StataFlow GitHub star 历史" width="720">
  </a>
</p>

## 许可证

本项目采用 MIT License。详情见 [LICENSE](LICENSE)。
