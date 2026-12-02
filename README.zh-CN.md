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

## 功能概览

- **14 个估计命令**：`regress`、`xtreg_fe`、`areg`、`reghdfe`、`ivregress_2sls`、`ivreghdfe`、`logit`、`probit`、`poisson`、`ppmlhdfe`、`did_imputation`、`eventstudyinteract`、`csdid`、`rdrobust`。另行导出的 `rdplot` 是辅助工具，不计入估计命令数。
- **双层 API**：Stata 兼容命令层（`stataflow.compat.stata`）和 Python 原生估计器层（`stataflow.estimators`）。
- **命令感知的 Stata 风格输出**：`result.display()` 自动展示当前命令适用的
  完整结果、拟合统计量和诊断信息；Notebook 使用同一份数据生成安全 HTML。
- **高维固定效应**：支持多固定效应吸收、singleton 处理、个体斜率、聚类 VCE 和大规模 FE 场景。
- **工具变量模型**：支持 2SLS、GMM2S、LIML、Fuller/k-class、一阶段诊断、弱工具变量检验和过度识别检验。
- **二元、计数和 PPML 模型**：支持 Logit、Probit、Poisson、PPML-HDFE 及常用稳健/聚类协方差估计。
- **因果推断**：支持 BJS DID imputation、Sun-Abraham event study、Callaway-Sant'Anna DID 和 sharp/fuzzy RD。
- **Stata 语法子集**：支持 factor variables、按命令列明的 analytic weights、多固定效应和常用 VCE；不支持的参数会显式报错，不会静默忽略。
- **验证优先**：每个公开能力都在已记录的支持范围内经过 Stata 字段级验证。

## 安装

StataFlow 需要 Python 3.10 或更高版本。模型在 Python 中运行，无需 Stata 许可证。用 pip 可以从 PyPI 安装当前稳定版。

```bash
python -m pip install StataFlow
```

要运行 1.4.0 的示例和测试，请进入 1.4.0 源码中含 `pyproject.toml` 的目录，用以下命令安装。

```bash
python -m pip install -e ".[dev]"
```

**从 1.3.1 迁移。** 1.4.0 的 `did_imputation` 默认要求每项效应的处理组有效样本量达到 30。等权时，有效样本量等于可作反事实插补的处理组观测数。权重不等时，即使有超过 30 条观测，权重集中在少数观测上也可能使有效样本量低于 30。传入 `minn=0` 可关闭筛选，也可传入正整数自定门槛。两种设置都使用修正后的标准误和协方差。本版还修正了 PPML 估计样本筛选和含单位特定斜率的 BJS 置信区间。[1.4.0 更新记录](CHANGELOG.md#140---2026-12-02) · [有效样本规则](docs/adr/ADR-0007-did-imputation-effective-sample.md)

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

2026 年 12 月 2 日，1.4.0 的 **559/559** 项常规测试和 **20/20** 项 Stata 17 现场对照全部通过，覆盖 14 个估计命令。9 个示例均在 Windows、Python 3.11.7 环境中运行通过。验证报告还记录了 Stata 求解精度对 EZUNEM 数据中近零置信区间端点的影响。[验证方法、精度边界与复跑步骤](docs/validation/README.zh-CN.md)

下表保留 2026 年 7 月发行时的系数与标准误验证快照。

相对偏差定义为
`|Python - Stata| / max(|Stata|, 1e-15)`。

| 命令族 | 覆盖命令 | Stata 17 对照 | 最大系数偏差 | 最大标准误偏差 |
|---|---|---:|---:|---:|
| 线性 / 固定效应 | `regress`、`areg`、`xtreg_fe`、`reghdfe` | 18/18 | 2.48e-7 | 2.25e-7 |
| 工具变量 | `ivregress_2sls`、`ivreghdfe` | 5/5 | 1.16e-8 | 3.74e-8 |
| 二元 / 计数 | `logit`、`probit`、`poisson`、`ppmlhdfe` | 12/12 | 1.33e-7 | 8.42e-8 |
| DID | `did_imputation`、`csdid`、`eventstudyinteract` | 2/2 + 1 项功能检查 | 8.13e-8 | 5.13e-8 |
| RD | `rdrobust` | 3/3 | 9.23e-8 | 2.96e-8 |
| **合计** | **14 个公开估计命令** | **40/40** | **2.48e-7** | **2.25e-7** |

2026 年 7 月发行时，本地 Stata 验证为 `856 passed, 12 skipped`，公开套件通过
`10/10` 个用例。历史数值存储在
[`evidence-summary.json`](research/results/validation/evidence-summary.json) 中。
上述最大偏差仅适用于 2026 年 7 月冻结的发布验证快照。已记录的数值差异及
不在该聚合范围内的路径见[已知问题](docs/release/known-issues.md)。

## 文档

- [User Guide](docs/USER_GUIDE.md)（[中文](docs/USER_GUIDE.zh-CN.md)）
- [Cookbook](docs/cookbook.md)（[中文](docs/cookbook.zh-CN.md)）
- [Examples](examples/) — 九个确定性 demo 脚本，覆盖全部 14 个公开命令；无需网络或本地 Stata
- [验证证据（JSON）](research/results/validation/evidence-summary.json)
- [验证证据（可读版）](research/results/validation/evidence-summary.md)
- [Changelog](CHANGELOG.md)

## 运行测试

```bash
# 单元和集成测试
python -m pytest tests/ -v --ignore=tests/stata_validation

# 可复现 Stata 验证用例（需要本地 Stata 17）
python -m pytest tests/stata_validation/ -v -s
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
