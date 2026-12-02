# StataFlow 用户手册

[English](./USER_GUIDE.md)

## 1. 什么是 StataFlow？

StataFlow（`stataflow`）是一个 Python 计量经济学工具包，目标是高精度复现 **Stata 17** 的估计结果。它面向希望用 Python 做计量分析的科研人员、数据分析师和经济学者。

StataFlow 提供**两层使用方式**：

- **`stataflow.compat.stata`** — Stata 风格命令函数（`regress()`、`reghdfe()`、`logit()` 等）。推荐大多数用户使用，语法与 Stata 高度相似。
- **`stataflow`（核心 estimator）** — Python 原生 estimator 类（`OLS`、`Logit`、`PPMLHDFE` 等）。面向需要编程式控制、后估计分析及与 Python 数据管道集成的进阶用户。

每个对外命令都通过 **Stata 17 对照**验证：在相同的合成数据和真实数据集上分别运行 Stata 17 和 Python，对系数、标准误、t 统计量和拟合统计量进行字段级比对。

## 2. 安装

**环境要求：** Python 3.10+、NumPy、pandas、SciPy、scikit-learn、PyYAML。

```bash
pip install StataFlow
```

从源码安装（开发者）：

```bash
git clone https://github.com/ZhenHaoFu810/StataFlow.git
cd StataFlow
pip install -e .
```

**验证安装：**

```python
import stataflow
print(stataflow.__version__)
```

> 仅当需要本地运行可复现验证用例时才需安装 Stata 17。包本身在正常使用中不依赖 Stata。

## 3. 核心概念：从 Stata 到 Python

### 3.1 DataFrame 替代 Stata 的内存数据

Stata 中数据 `use` 后就放在内存里，Python 中放在 `pd.DataFrame` 中：

```python
import pandas as pd

df = pd.read_stata("mydata.dta")  # 读取 Stata 数据
df = pd.read_csv("mydata.csv")    # 读取 CSV

df.head(10)      # 查看前 10 行（类似 browse）
df.describe()    # 描述统计（类似 summarize）
```

### 3.2 命令参数对比

| Stata 语法 | StataFlow (Python) | 说明 |
|---|---|---|
| `reg y x1 x2` | `regress(df, y="y", x=["x1", "x2"])` | `x` 必须是列表 |
| `reg y x1 x2, robust` | `regress(df, y="y", x=["x1", "x2"], vce="robust")` | |
| `reg y x1 x2, cluster(id)` | `regress(df, y="y", x=["x1", "x2"], vce="cluster", cluster="id")` | |
| `absorb(firm year)` | `absorb="firm year"` 或 `absorb=["firm", "year"]` | 两种形式均可 |
| `i.group##c.x` | `x=["i.group##c.x"]` | 因子语法支持 |
| `[aw=w]` | `aweight="w"` | 仅在明确列出 `aweight` 的命令中可用 |

### 3.3 读取结果

大多数 Stata 兼容估计 wrapper 返回 `ResultSchema` 对象。`csdid()` 是例外：
它返回拟合好的 `CSDID` 模型，并通过 `.result`、`.summary()` 和 `.display()`
提供默认 event aggregation。查看 `ResultSchema` 结果的最简单方式是：

```python
result = regress(df, y="wage", x=["edu", "exper"], vce="robust")

# 一键输出命令感知的完整结果表，默认含 95% 置信区间
result.display()

# 精简输出或隐藏置信区间
result.display(detail="compact")
result.display(show_ci=False)

# 获取纯文本或 HTML
text = result.summary(width=100)
html = result.to_html()
```

区间标题沿用估计时的置信水平。例如，`regress(df, y="wage", x=["edu"], level=90)` 在文本和 HTML 表中均显示 90%。`result.to_dict()` 可导出一份独立编辑的快照，`result.to_json()` 可用于存档。用 `ResultSchema.from_json(...)` 读回时会恢复报告数值及置信水平。旧档案若缺少水平记录，表中仍显示原有上下界，并以“置信区间”作为标题。

程序化访问：

```python
for c in result.coefficients:
    print(f"{c.name}: b={c.beta:.6f}, se={c.std_err:.6f}, t={c.t_stat:.2f}, p={c.p_value:.3f}")

print(f"R2 = {result.fit.r2:.4f}")
print(f"F({int(result.fit.df_model)}, {int(result.fit.df_resid)}) = {result.fit.f_stat:.2f}")
print(f"N = {result.sample.nobs}")

# 在 Jupyter/IPython 中，直接输入变量名
result  # 调用 __repr__ → 显示回归表
```

## 4. 你的第一个模型（5 分钟）

```python
import pandas as pd
import numpy as np
from stataflow.compat.stata import regress

# 1. 构造数据
rng = np.random.default_rng(42)
df = pd.DataFrame({
    "wage": 5 + 1.5 * rng.normal(0, 1, 500) + rng.normal(0, 0.5, 500),
    "edu": rng.normal(12, 3, 500),
    "exper": rng.normal(10, 5, 500),
    "state": rng.choice(["CA", "TX", "NY", "FL"], 500),
})

# 2. 简单 OLS（缺失值自动处理）
result = regress(df, y="wage", x=["edu", "exper"])

# 3. 稳健标准误
result_r = regress(df, y="wage", x=["edu", "exper"], vce="robust")

# 4. 聚类标准误
result_c = regress(df, y="wage", x=["edu", "exper"],
                    vce="cluster", cluster="state")

# 5. 导出为 pandas DataFrame
coef_df = pd.DataFrame([
    {"var": c.name, "beta": c.beta, "se": c.std_err,
     "t": c.t_stat, "p": c.p_value}
    for c in result_r.coefficients
])
coef_df.to_csv("results.csv", index=False)
```

## 5. 命令选择指南

| 想做... | 使用命令 | 状态 |
|---|---|---|
| 简单 OLS 回归 | `regress()` | Stable |
| 控制一个固定效应 | `areg()` 或 `xtreg_fe()` | Stable |
| 控制多个固定效应 (HDFE) | `reghdfe()` | Beta |
| 工具变量 2SLS | `ivregress_2sls()` | Stable |
| IV + 多个固定效应 | `ivreghdfe()` | Beta |
| 二元结果 (0/1) | `logit()` 或 `probit()` | Stable |
| 计数数据 | `poisson()` | Stable |
| 计数 + 多个固定效应 | `ppmlhdfe()` | Beta |
| 交错处理 DID | `did_imputation()`、`csdid()`、`eventstudyinteract()` | Beta |
| 断点回归 (RD) | `rdrobust()` | Beta |

详细参数支持范围请参阅 [命令支持矩阵](./command-support-matrix/README.md)。

## 6. 两层使用方式

### 6.1 Stata 风格命令层（推荐）

```python
from stataflow.compat.stata import regress, reghdfe, logit, ivregress_2sls

result = regress(df, y="wage", x=["edu", "exper"], vce="robust")
result = reghdfe(df, y="wage", x=["edu", "exper"],
                 absorb="firm_id year", vce="cluster", cluster="state")
result = logit(df, y="inlf", x=["nwifeinc", "educ", "exper"])
result = ivregress_2sls(df, y="lwage", x_exog=["edu"],
                         x_endog=["exper"], instruments=["age", "kidslt6"],
                         vce="robust")
```

返回 `ResultSchema`，包含 `.coefficients`、`.fit`、`.sample`、`.summary()`。

IV 命令可通过 `first=True` 请求一阶段诊断，结果保存在类型化的
`result.iv.first_stage` 列表中，完整展示模式也会自动输出：

```python
result = ivregress_2sls(
    df, y="lwage", x_exog=["edu"], x_endog=["exper"],
    instruments=["age", "kidslt6"], vce="robust", first=True
)
result.display()
for stage in result.iv.first_stage:
    print(f"{stage['name']}: partial R2={stage['partial_r2']:.4f}, "
          f"F={stage['f_stat']:.2f}")
```

弱识别和过度识别诊断在适用时通过 `result.iv` 提供。

### 6.2 核心 estimator 层（进阶）

```python
from stataflow import OLS, AbsorbingOLS

model = OLS(data=df, y="wage", x=["edu", "exper"])
result = model.fit(vce="robust")
predictions = model.predict(type="xb")        # 线性预测值

model = AbsorbingOLS(data=df, y="wage", x=["edu"], absorb="firm_id")
result = model.fit(vce="cluster", cluster="state")
```

用于需要 `predict()`、`margins()`、编程化迭代模型的场景。

## 7. 因子变量

所有 `x` 参数均支持 Stata 风格因子变量语法：

| 语法 | 含义 | 示例 |
|---|---|---|
| `i.var` | 从分类变量生成虚拟变量 | `i.state` |
| `ibN.var` | 将基组设为第 N 类 | `ib2.state` |
| `oN.var` | 省略第 N 类 | `o3.state` |
| `c.var` | 显式声明为连续变量 | `c.age` |
| `var1#var2` | 仅交互项 | `state#post` |
| `var1##var2` | 主效应 + 交互项 | `state##post` |

**注意**：`#` / `##` 中的裸变量默认按连续变量处理。三向及更高阶
交互（如 `i.g1#i.g2#c.x3`）受支持；`L.x` / `F.x` 时间序列算子以及
不指定水平的 `ib.` 不受支持。

## 8. 已知对齐残差

以下少数场景下，StataFlow 的输出与 Stata 17 存在已记录的容忍度内差异。这些**不是 bug**，而是由实现路径选择导致的结构性差异，并已通过 ADR 归档。

| 领域 | 残差 | 容忍度 | 说明 |
|------|------|--------|------|
| 双向聚类 `_cons` 标准误（`reghdfe`、`ivreghdfe`、`ppmlhdfe`） | ~2–16% | 已记录 | [ADR-0003](./adr/ADR-0003-lsdv-cons-se-under-multiway-cluster.md)：LSDV 与迭代去均值框架的结构性差异。**斜率标准误仍保持 `< 1e-6` 对齐。** |
| 双向聚类秩亏回退 | RuntimeWarning | 已记录 | 当 Cameron-Gelbach-Miller meat 矩阵非正定时，会应用 PSD fix。非秩亏场景下斜率标准误仍保持精确。 |
| `ivreghdfe` cluster `stdp`（cluster 嵌套所有 FE 时） | ~0.28% | `rtol=5e-3` | 已知的小样本修正因子差异 |
| `ppmlhdfe` 残差 | ~0.35% | `rtol=5e-3` | IRLS/HDFE 收敛精度差异 |

## 9. 后估计 (Post-Estimation)

```python
from stataflow import OLS, Logit
from stataflow.postestimation import estat_summarize, estat_ic

# 预测
model = OLS(data=df, y="y", x=["x1", "x2"]); model.fit()
xb = model.predict(type="xb")
residuals = model.predict(type="residuals")

model = Logit(data=df, y="y_bin", x=["x1", "x2"]); model.fit()
pr = model.predict(type="pr")     # 预测概率

# estat summarize
summary = estat_summarize(result, data=df, variables=["y", "x1", "x2"], dep_var="y")

# estat ic（信息准则）
ic = estat_ic(result)
print(f"AIC = {ic['aic']:.2f}, BIC = {ic['bic']:.2f}")
```

### CSDID 结果契约

`csdid()` 返回拟合好的 `CSDID` 模型对象而非 `ResultSchema`。该模型提供默认可展示结果（ADR-0005）：

```python
from stataflow.compat.stata import csdid

model = csdid(df, y="y", id="id", time="time", first_treat="first_treat")

model.display()          # 默认（event）聚合的 Stata 风格表格
text = model.summary()   # 同一表格的字符串形式
result = model.result    # 默认（event）聚合的 ResultSchema

# 显式聚合仍通过 estat() 获取
simple = model.estat("simple")
pretrend = model.estat("pretrend")
```

`model.result` 与 `model.estat("event")` 逐字段一致。注意 `aggtype` 是 `model.estat()` 的参数，不是 `csdid()` wrapper 的参数。

## 10. 常见问题

**Q: `x` 为什么必须是列表？** 因为 stataflow 允许在 `x` 中使用 Stata 风格的因子变量语法（例如 `["i.state##c.post"]`），必须用列表来区分单个字符串与变量名列表。

**Q: 不支持我需要的某个 Stata 选项怎么办？** stataflow 对不支持的参数采用 "hard-reject" 策略（报错而非静默忽略）。查阅 [命令支持矩阵](./command-support-matrix/README.md) 确认具体命令的支持范围。

**Q: 如何区分 `xtreg_fe` 和 `reghdfe`？** `xtreg_fe` 用于单一 FE（面板变量），`reghdfe` 支持多个 FE 及高级功能（MAP、斜率吸收、DK VCE 等）。简单面板模型两者均可使用；2+ FE 场景必须用 `reghdfe`。

**Q: 双向聚类标准误的 RuntimeWarning 是什么意思？** 在 `reghdfe`/`ivreghdfe`/`ppmlhdfe` 的双向聚类中，如果某个聚类维度较小或嵌套在固定效应内，可能导致矩条件矩阵秩亏。此时会发出 `RuntimeWarning` 并应用 PSD fix 回退。非秩亏场景下斜率标准误仍保持 `< 1e-6` 对齐；常数项标准误可能存在约 3%（合成数据）至 16%（真实数据）的残差，详见 [ADR-0003](./adr/ADR-0003-lsdv-cons-se-under-multiway-cluster.md)。

## 11. 下一步

- **[Cookbook（英文）](./cookbook.md)** — 逐命令可复制代码示例
- **[中文使用手册（详细版）](./cookbook.zh-CN.md)** — 含教程、图解和完整代码
- **[命令支持矩阵](./command-support-matrix/README.md)** — 逐命令完整参数支持表
- **[示例](../examples/)** — 9 个可直接运行的 demo，覆盖全部 14 个公开命令
- **[验证证据 JSON](../research/results/validation/evidence-summary.json)** — 可追溯的 Stata 17 对照汇总

---

*最后更新：2026 年 7 月。*
