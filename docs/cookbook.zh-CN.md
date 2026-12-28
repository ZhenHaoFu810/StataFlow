# StataFlow 实用示例

[English](./cookbook.md) · [用户手册](./USER_GUIDE.zh-CN.md) · [命令支持矩阵](./command-support-matrix/README.md)

运行 `python -m pip install StataFlow` 后，每个 Python 代码块都能单独运行，
无需下载数据。配套 Stata 命令假定数据已载入内存，相关社区命令已安装。
本地对照时，可在这些纯数值示例末尾添加
`df.astype("float64").to_stata("recipe.dta", write_index=False)`，再在 Stata 中执行
`use "recipe.dta", clear`。

- [线性模型](#线性模型)
- [因子变量](#因子变量)
- [工具变量](#工具变量)
- [广义线性模型](#广义线性模型)
- [双重差分](#双重差分)
- [断点回归](#断点回归)
- [处理估计结果](#处理估计结果)

## 线性模型

### 检查分析权重和实际样本

要比较常规、稳健和聚类推断，先固定样本。这里一行的聚类标识缺失，
另有两行的权重不可用。先拟合聚类模型，再取出相同的行拟合其余两个模型。

```python
import numpy as np
import pandas as pd
from stataflow import regress

rng = np.random.default_rng(131)
x = rng.normal(size=240)
df = pd.DataFrame({
    "y": 3 + 1.5 * x + rng.normal(size=240), "x": x,
    "firm": np.repeat(np.arange(30), 8), "w": rng.uniform(0.2, 2, 240),
})
df.loc[0, "firm"] = np.nan
df.loc[[1, 2], "w"] = [0.0, np.nan]

clustered = regress(df, "y", ["x"], aweight="w", vce="cluster", cluster="firm")
keep = np.asarray(clustered.sample.sample_mask)
assert np.array_equal(keep, df["firm"].notna() & df["w"].gt(0))
common = df.loc[keep]
ordinary = regress(common, "y", ["x"], aweight="w")
robust = regress(common, "y", ["x"], aweight="w", vce="robust")
for result in (ordinary, robust, clustered):
    slope = next(row for row in result.coefficients if row.name == "x")
    print(result.model.vcetype, result.sample.nobs, slope.beta, slope.std_err,
          result.fit.model_test, result.fit.model_stat, result.fit.df_resid)
print(clustered.diagnostics.cluster_count, clustered.diagnostics.warnings)
```

```stata
regress y x [aw=w], vce(cluster firm)
generate byte common = e(sample)
regress y x if common [aw=w]
regress y x if common [aw=w], vce(robust)
```

三个模型都使用 237 行，斜率相同。单向聚类模型用 29 个自由度检验系数，
稳健模型用 235 个。筛选样本后会对分析权重归一化，因此给所有正权重
乘同一个正常数不会改变估计。其他条件都满足的行若权重为负，会报错。

过原点回归使用 `noconstant=True`，此时 R² 以未中心化的总平方和为基准。
`regress` 双向聚类用 `vce="cluster", cluster=["firm", "year"]`，只能用于
未加权回归。该设定的模型 F 沿用 Stata 17 的常规 F 统计量。
稳健或单向聚类协方差秩不足时，即使能计算部分系数的标准误，
整体 F 和 p 值也可能缺失。

### 吸收固定效应并还原拟合值

面板中每家企业每年一条记录。先比较组内估计和 `areg`，再加入年份效应。
通过下面的恒等式核对完整拟合值是否计入吸收的固定效应。

```python
import numpy as np
import pandas as pd
from stataflow import areg, reghdfe, xtreg_fe
from stataflow.postestimation import estat_summarize

rng = np.random.default_rng(73)
firm = np.repeat(np.arange(24), 10)
year = np.tile(np.arange(10), 24)
x = rng.normal(size=len(firm))
y = x + 0.1 * firm + 0.3 * year + rng.normal(size=len(firm))
df = pd.DataFrame({"firm": firm, "year": year, "x": x, "y": y})

within = xtreg_fe(df, "y", ["x"], fe="firm", vce="robust")
one = areg(df, "y", ["x"], absorb="firm", vce="cluster", cluster="firm")
two = reghdfe(df, "y", ["x"], absorb="firm year", savefe=True,
              vce="cluster", cluster="firm")
for result in (within, one, two):
    print(result.model.command, result.fit.df_a, result.fit.df_resid, result.fit.r2)
np.testing.assert_allclose(two.predict("xb") + two.predict("d"), two.predict("xbd"))
np.testing.assert_allclose(two.predict("xbd") + two.predict("residuals"), y)
print(two.fixed_effects["firm"].head())
print(two.predict("stdp")[:3])
print(estat_summarize(two, data=df, variables=["y", "x"]))
```

```stata
xtset firm year
xtreg y x, fe vce(robust)
areg y x, absorb(firm) vce(cluster firm)
reghdfe y x, absorb(firm year, savefe) vce(cluster firm)
```

- `xtreg_fe(vce="robust")` 按面板个体聚类。固定效应嵌套在聚类组内时，
  `areg` 和 `reghdfe` 对吸收自由度的处理不同。解释标准误差异前，先核对
  斜率、样本掩码和残差自由度。
- `reghdfe` 默认递归删除单例组。需要与保留单例组的设定对照时才传
  `keepsingletons=True`。`savefe=True` 返回字典，每个值都是按组别索引的
  pandas Series。保存 JSON 时请另存这些序列。单项固定效应的归一化方式可能
  不同，建议在相同行上比较 `predict("xbd")`。
- `technique="auto"` 按设计选择算法。大规模分类固定效应模型可以用
  `technique="map"` 进行交替投影。保存单项固定效应需要 `"lsdv"`，
  可能占用更多内存。`stdp` 给出 `xb` 的标准误。

### 选择组别趋势、双向聚类或面板自相关稳健推断

下面是三种不同设定。第一种允许每家企业有自己的趋势项，
第二种允许企业内部与年份内部相关，第三种使用 Driscoll–Kraay 标准误。

```python
import numpy as np
import pandas as pd
from stataflow import reghdfe

rng = np.random.default_rng(86)
firm = np.repeat(np.arange(25), 16)
year = np.tile(np.arange(16), 25)
x = rng.normal(size=len(firm))
df = pd.DataFrame({"firm": firm, "year": year, "x": x,
                   "y": 0.5 * x + 0.02 * firm * year + rng.normal(size=len(x))})

trend = reghdfe(df, "y", ["x"], absorb="firm##c.year", vce="cluster", cluster="firm")
multi = reghdfe(df, "y", ["x"], absorb=["firm", "year"],
                vce="cluster", cluster=["firm", "year"])
dk = reghdfe(df, "y", ["x"], absorb="firm", vce="dkraay", timevar="year")
for result in (trend, multi, dk):
    print(result.model.vcetype, result.coefficients[0].std_err, result.diagnostics.warnings)
```

```stata
reghdfe y x, absorb(firm##c.year) vce(cluster firm)
reghdfe y x, absorb(firm year) vce(cluster firm year)
```

在这个双向聚类示例中，Stata 可能会提示已调整含负特征值的协方差矩阵。
对比两端结果时，请核对报告的协方差和聚类组数。

`absorb="firm##c.year"` 同时吸收企业截距与斜率。若只吸收斜率，
可用 `"firm#c.year"` 或 `[("firm", "year", False)]`。Driscoll–Kraay
需要 `timevar`，不能与 `cluster` 或 `savefe` 同时使用。
迁移社区命令选项前请查阅 [reghdfe 支持范围](./command-support-matrix/reghdfe.md)。

## 因子变量

### 区分组内斜率与组间对比

斜率描述同一组内 `x` 变化的效应。因子的边际效应则逐行固定 `x`，
比较两个组别的预测值。两者回答的问题不同。

```python
import numpy as np
import pandas as pd
from stataflow import regress

rng = np.random.default_rng(41)
g = np.arange(300) % 3
x = rng.uniform(1, 5, len(g))
df = pd.DataFrame({"g": g, "x": x,
                   "y": 4 + g + (2 + g) * x + rng.normal(size=len(g))})
result = regress(df, "y", ["ib1.g##c.x"], vce="robust")
b = {row.name: row.beta for row in result.coefficients if not row.is_omitted}
print("Group 2 slope", b["x"] + b["2.g#c.x"])
effects = result.margins()
contrast = result.predict(newdata=df.assign(g=2)) - result.predict(newdata=df.assign(g=1))
np.testing.assert_allclose(contrast.mean(), effects.params["2.g"])
print("Group 2 versus 1", effects.params["2.g"], effects.bse["2.g"])
print("Average slope", effects.params["x"])
print("Slopes only", regress(df, "y", ["i.g#c.x"]).variance.row_names)
```

```stata
regress y ib1.g##c.x, vce(robust)
margins, dydx(g x)
regress y i.g#c.x
```

单独的 `i.g#c.x` 允许各组有不同的斜率，截距相同。另列 `x` 时，
它的系数成为参照组斜率。`i.g##c.x` 还包含组别指示变量。
两个分类变量的交互可写作 `i.g##i.h`，类别须用非负整数编码。
两个连续变量的交互写作 `c.x##c.z`。由于这里把交互项内无前缀的输入
视为连续变量，迁移 Stata 公式时建议显式写出前缀。

结果对象根据原始预测列重建乘积项和指示变量。新类别会触发 `ValueError`。
若要计算交互项的边际效应，请使用包含两个主效应的二阶交互。
解释组间离散变化前，先检查所需类别组合是否都有观测。

## 工具变量

### 区分结构方程、一阶段和过度识别检验

例子中的 `x` 与结果变量共享一个误差成分。把控制变量放入 `x_exog`，
只把排除工具放入 `instruments`。针对每种协方差设定，按名称读取检验结果。

```python
import numpy as np
import pandas as pd
from stataflow import ivregress_2sls
from stataflow.results import ResultSchema

rng = np.random.default_rng(61)
w, z1, z2, u, e = rng.normal(size=(5, 600))
x = 0.4 * w + z1 + 0.7 * z2 + u
df = pd.DataFrame({"y": 2 * x - w + u + e, "x": x, "w": w,
                   "z1": z1, "z2": z2, "firm": np.repeat(np.arange(60), 10)})
for vce in ("ols", "robust", "cluster"):
    result = ivregress_2sls(
        df, y="y", x_exog=["w"], x_endog=["x"], instruments=["z1", "z2"],
        first=True, vce=vce, cluster="firm" if vce == "cluster" else None,
    )
    print(vce, result.fit.model_test, result.fit.model_stat, result.fit.model_pvalue)
    iv = ResultSchema.from_json(result.to_json()).iv
    for stage in iv.first_stage:
        print(stage["name"], stage["partial_r2"], stage["f_stat"],
              stage["df"], stage["df_r"], stage["f_pvalue"])
    print(iv.overidentification_label, iv.overidentification_stat,
          iv.overidentification_pvalue, result.diagnostics.warnings)
```

```stata
ivregress 2sls y w (x = z1 z2), first
estat overid
ivregress 2sls y w (x = z1 z2), vce(robust) first
estat overid
ivregress 2sls y w (x = z1 z2), vce(cluster firm) first
```

- 本例中，结构方程的系数采用 z 检验，整体采用 Wald 卡方检验。一阶段 F
  针对单个内生变量检验排除工具。内存中的 `result.first_stage["x"]`
  对应可序列化列表 `result.iv.first_stage` 中名称为 `"x"` 的记录。
- 常规协方差下，`estat overid` 给出 Sargan 和 Basmann 统计量。
  后者见 `iv.basmann_stat` 和 `iv.basmann_pvalue`。稳健协方差下，
  标签为 `Robust score`。使用聚类时，Stata 17 拒绝执行 `estat overid`，
  对应字段为空。恰好识别的方程也没有过度识别检验。
- 重复列出控制变量不会增加识别信息。将内生变量本身作为工具，或指定
  无法识别的投影，都会报错。`ivregress_2sls` 未提供预测与边际效应接口。

### 吸收固定效应并检查识别

在同一面板上估计两阶段最小二乘和两步广义矩估计（GMM）。
解释检验前，先确认弱识别检验的标签和诊断信息。

```python
import numpy as np
import pandas as pd
from stataflow import ivreghdfe

rng = np.random.default_rng(26)
firm = np.repeat(np.arange(50), 8)
year = np.tile(np.arange(8), 50)
w, z1, z2, u, e = rng.normal(size=(5, len(firm)))
x = 0.8 * z1 - 0.6 * z2 + 0.4 * w + u
y = 1.2 * x + 0.5 * w + u + e + 0.05 * firm - 0.2 * year
df = pd.DataFrame({"firm": firm, "year": year, "y": y, "x": x,
                   "w": w, "z1": z1, "z2": z2})
for estimator in ("2sls", "gmm2s"):
    result = ivreghdfe(
        df, "y", x_exog=["w"], x_endog=["x"], instruments=["z1", "z2"],
        absorb="firm year", vce="cluster", cluster="firm", first=True,
        estimator=estimator,
    )
    iv = result.iv
    print(estimator, result.fit.f_stat, result.first_stage["x"]["f_stat"])
    print(iv.underidentification_stat, iv.underidentification_pvalue)
    print(iv.weak_identification_label, iv.weak_identification_stat)
    print(iv.overidentification_label, iv.overidentification_pvalue)
    print(result.predict("stdp")[:2], result.diagnostics.warnings)
```

```stata
ivreghdfe y w (x = z1 z2), absorb(firm year) cluster(firm) first
ivreghdfe y w (x = z1 z2), absorb(firm year) cluster(firm) first gmm2s
```

| `ivreghdfe` 的检验 | 常规协方差 | 稳健或聚类协方差 |
|---|---|---|
| 识别不足 | Anderson 典型相关 LM | Kleibergen–Paap rk LM |
| 弱识别 | Cragg–Donald Wald F | Kleibergen–Paap rk Wald F |
| 过度识别 | Sargan | Hansen J |

多个内生变量时，逐个方程的一阶段 F 可能与联合弱识别统计量不同。
Stock–Yogo 临界值适用于误差独立同分布假设下的常规 Cragg–Donald 检验。
有限信息极大似然使用 `estimator="liml"`。Fuller 调整默认值为零，
如需调整可传 `fuller=1`。若需固定 k 类估计参数，可单独传 `kclass`。

双向聚类的矩条件协方差可能不定，导致部分检验缺失或两步 GMM 无法估计。
若某个聚类维度不足三组，`ivreghdfe` 会发出警告并改用组数较多的一维。
请核对 `diagnostics.cluster_count`。若所有吸收变量都只有一个水平，
出于兼容性，命令会保留截距并提示结果可能与 Stata 不同。
详见[吸收固定效应的 IV 支持矩阵](./command-support-matrix/ivreghdfe.md)。

## 广义线性模型

### 预测概率和计数

请显式指定预测尺度。Logit 的 `or_=True` 报告比值比，
Poisson 的 `irr=True` 报告发生率比。模型仍可以预测概率或条件均值。

```python
import numpy as np
import pandas as pd
from stataflow import logit, poisson, probit
from stataflow.postestimation import estat_ic

rng = np.random.default_rng(103)
x = rng.normal(size=400)
g = np.arange(400) % 2
eta = -0.4 + 0.7 * x + 0.4 * g
df = pd.DataFrame({"x": x, "g": g,
                   "d": rng.binomial(1, 1 / (1 + np.exp(-eta))),
                   "count": rng.poisson(np.exp(0.2 + 0.3 * x + 0.5 * g))})
terms = ["i.g##c.x"]
odds = logit(df, "d", terms, vce="robust", or_=True)
latent = probit(df, "d", terms)
rates = poisson(df, "count", terms, vce="robust", irr=True)
new = pd.DataFrame({"g": [0, 1], "x": [0.5, 0.5]})
for result, scale in [(odds, "pr"), (latent, "pr"), (rates, "mu")]:
    print(result.model.command, result.fit.model_test, estat_ic(result))
    print(result.predict(scale, newdata=new), result.margins().params)
```

```stata
logit d i.g##c.x, vce(robust) or
margins, dydx(g x)
probit d i.g##c.x
poisson count i.g##c.x, vce(robust) irr
estat ic
```

含截距且采用常规协方差的模型使用似然比卡方检验。稳健和聚类模型在可以
估计时使用 Wald 检验。展示比值时，置信限取指数，标准误用 Delta 法计算。
这些模型的检验和保存的协方差仍在原始系数尺度上。命令层不接受分析权重。
二元模型要求两种结果都出现，且似然有有限最大值。拟合失败时可先检查分离问题。

### 在固定效应计数模型中纳入暴露量

泊松伪极大似然（PPML）允许非负因变量，包括零。例子中，编号为 0 的企业
没有任何事件，另有一行概率权重为零，一行缺失暴露量。
下面对比原始单位的暴露量与已经取对数的偏置项。

```python
import numpy as np
import pandas as pd
from stataflow import ppmlhdfe

rng = np.random.default_rng(88)
firm = np.repeat(np.arange(30), 8)
year = np.tile(np.arange(8), 30)
x = rng.normal(size=len(firm))
days = rng.uniform(10, 30, len(firm))
mu = days * np.exp(-1.5 + 0.2 * x + 0.01 * firm - 0.03 * year)
df = pd.DataFrame({"firm": firm, "year": year, "x": x, "y": rng.poisson(mu),
                   "days": days, "pw": rng.uniform(1, 2, len(firm))})
df.loc[df["firm"] == 0, "y"] = 0
df.loc[9, "pw"] = 0
df.loc[20, "days"] = np.nan
df["log_days"] = np.log(df["days"])

options = dict(absorb="firm year", vce="cluster", cluster="firm",
               pweight="pw", separation="fe")
result = ppmlhdfe(df, "y", ["x"], exposure="days", **options)
offset_fit = ppmlhdfe(df, "y", ["x"], offset="log_days", **options)
assert result.sample.sample_mask == offset_fit.sample.sample_mask
used = df.loc[result.sample.sample_mask].copy()
assert len(used) == 230 and not used["firm"].eq(0).any()
used["expected"] = result.predict("mu")
np.testing.assert_allclose(used["expected"], offset_fit.predict("mu"))
np.testing.assert_allclose(used["y"] - used["expected"], result.predict("residuals"))
print(result.fit.converged, result.fit.iterations, result.fit.deviance, result.diagnostics.warnings)
print(result.margins().params, result.predict("pearson")[:3])
```

```stata
ppmlhdfe y x [pw=pw], absorb(firm year) vce(cluster firm) exposure(days) separation(fe)
ppmlhdfe y x [pw=pw], absorb(firm year) vce(cluster firm) offset(log_days) separation(fe)
```

`exposure` 和 `offset` 只能选一个。符合其他入样条件的观测必须具有正暴露量。
普通 `poisson` 命令不支持这两个选项。`ppmlhdfe` 默认使用稳健推断并接受
概率权重。命令层把 `vce="ols"` 映射到稳健推断。直接调用原生估计器
`PPMLHDFE.fit(vce="ols")` 则使用 Fisher 信息矩阵的逆。

默认的 `separation="fe"` 会反复剔除单例组以及因变量全部为零的组。
这不能处理由解释变量组合导致的所有分离问题。若拟合失败，建议先按固定效应
组别及可能引起分离的指示变量检查结果分布，再考虑增加 `maxiter` 或调整 `tolerance`。

- `mu` 包含固定效应和偏置项。`xb` 不含吸收的固定效应。
  `pearson` 和 `working` 返回残差。`deviance` 返回施加概率权重前
  每条观测对偏差统计量的非负贡献。
- `margins()` 保持估计的固定效应和偏置项不变，计算响应尺度上的平均边际效应。
  固定效应有变化且未提供偏置项或暴露量时，不支持 `margins("atmeans")`。
  预测仅限估计样本。
- `eform=True` 下，PPML 报告的协方差在比值尺度上，检验仍使用原始系数。
  详见 [PPML 说明](./command-support-matrix/ppmlhdfe.md)。

## 双重差分

### 区分真实零值与从未处理编码

例子中的个体 0 真实存在，第 0 期也确有一组个体开始接受处理。
原始 `adopt` 列仅用缺失表示确认从未处理的个体。使用自己的数据前请核对
这一前提，先弄清处理历史未知的个体，再生成对照组指示变量。

| 命令 | 首次处理期 | 从未处理 |
|---|---|---|
| `did_imputation` | 有限日期，包括零期或负数期 | 缺失 |
| `csdid` | 与 `time` 在同一时间轴上的正日期 | 零 |
| `eventstudyinteract` | 处理批次和相对时间指示变量 | 另建对照组指示列，对照组取 1，用 `control_cohort` 指定该列 |

下面把所有时期和已处理组的首次处理期同时加 4，这样事件时间保持不变。
个体编号原样保留。仅在平移后的处理批次列中，才把从未处理组编码为零。
现在同一个数据框可以用于三种估计。

```python
import numpy as np
import pandas as pd
from stataflow import csdid, did_imputation, eventstudyinteract

rng = np.random.default_rng(2026)
unit = np.repeat(np.arange(120), 7)
period = np.tile(np.arange(-3, 4), 120)
adopt = np.select([unit < 40, unit < 80], [0.0, 2.0], default=np.nan)
treated = period >= adopt
df = pd.DataFrame({
    "id": unit, "t": period, "adopt": adopt,
    "never": np.isnan(adopt).astype(int),
    "y": unit / 20 + 0.4 * period + 2 * treated + rng.normal(size=len(unit)),
})
df["time_pos"] = df["t"] + 4
df["cohort_pos"] = (df["adopt"] + 4).fillna(0).astype(int)

assert df.loc[df["id"].eq(0), "cohort_pos"].eq(4).all()
assert not df.duplicated(["id", "t"]).any()
assert df.groupby("id")["cohort_pos"].nunique().eq(1).all()

imp = did_imputation(df, "y", id="id", time="t", first_treat="adopt",
                     allhorizons=True, pretrends=2, cluster="id")
print({row.name: row.beta for row in imp.coefficients})
print(imp.did.pretrend_stat, imp.did.pretrend_pvalue)

cs = csdid(df, "y", id="id", time="time_pos", first_treat="cohort_pos",
           method="reg", notyet=True)
print(cs.result.did.control_group, cs.result.diagnostics.warnings)
print(cs.estat("simple").coefficients[0].beta)
pre = cs.estat("pretrend")
print(pre.fit.model_test, pre.did.pretrend_df, pre.did.pretrend_pvalue)

event = eventstudyinteract(
    df, "y", cohort="cohort_pos", control_cohort="never",
    time="time_pos", first_treat="cohort_pos", horizons=[-2, -1, 0, 1, 2],
    omit=-1, absorb=["id", "time_pos"], cluster="id",
)
raw_event = eventstudyinteract(
    df, "y", cohort="adopt", control_cohort="never",
    time="t", first_treat="adopt", horizons=[-2, -1, 0, 1, 2],
    omit=-1, absorb=["id", "t"], cluster="id",
)
np.testing.assert_allclose([r.beta for r in event.coefficients],
                           [r.beta for r in raw_event.coefficients])
print({row.name: row.beta for row in event.coefficients})
```

```stata
did_imputation y id t adopt, allhorizons pretrends(2) cluster(id)
csdid y, ivar(id) time(time_pos) gvar(cohort_pos) method(reg) notyet
csdid_estat simple
csdid_estat pretrend
generate rel = time_pos - cohort_pos if never == 0
generate Dm2 = rel <= -2
generate D0  = rel == 0
generate Dp1 = rel == 1
generate Dp2 = rel >= 2 & rel < .
eventstudyinteract y Dm2 D0 Dp1 Dp2, cohort(cohort_pos) control_cohort(never) absorb(id time_pos) vce(cluster id)
```

### 解读三种结果

**插补估计。** `allhorizons=True` 只列出非负事件期的效应（`tau0`、
`tau1` 等）。`pretrends=2` 增加 `pre1`、`pre2` 和联合 F 检验。
默认的 `minn=30` 按有效处理样本量筛选效应。`minn=0` 显式关闭这一限制。
如果模型设定允许剔除无法插补的观测，可使用 `autosample=True`。
全局 `controls` 可能增加系数行，建议按名称提取处理效应。

**Callaway–Sant’Anna。** 默认按个体聚类。若已使用 `ivar(id)` 指定个体，
可省略同列的 `cluster(id)`。本次测试的 Stata 命令会拒绝同时指定这两项。
`cs.result` 返回按事件时间聚合的结果。
`cs.estat("group")` 和 `cs.estat("calendar")` 分别按处理批次和日历时间聚合。
预趋势检验使用 Wald 卡方统计量。`notyet=True` 允许较晚处理的批次作为
对照组。若没有从未处理组，模型会自动使用较晚处理的批次。
每个对比都要求同一个体在基期和目标期同时有观测。
`method="dripw"` 和 `method="drimp"` 都需要 `xvars`。
批次与时期的效应中若精确零值和非零值并存，参考实现会在聚合时排除精确
零值，StataFlow 会发出警告。解释总体效应前请核对
[CSDID 聚合规则](./command-support-matrix/csdid.md)。

**Sun–Abraham。** 命令层自动生成指示变量，省略事件期 −1，并将窗口外的
较早或较晚观测合并到相应端点。本例中 `Dp2` 包含事件时间为 2 及以后的
全部观测。如需自定义端点，可通过 `event_dummies` 传入已有指示列，
并省略自动生成时使用的 `time`、`first_treat`、`horizons` 和 `omit`。
请将对照组的所有事件指示变量设为零。Stata 里加上 `rel < .` 的条件，
可以避免把对照组的缺失日期归入 `Dp2`。

### 在内存中保留插补效应和权重

使用原生估计器读取保存的序列。`saveestimates` 用来指定估计值名称。
从拟合后的模型对象取出结果后，若需落盘，请自行写入文件。

```python
import numpy as np
import pandas as pd
from stataflow import DIDImputation

rng = np.random.default_rng(65)
unit = np.repeat(np.arange(80), 5)
year = np.tile(np.arange(1, 6), 80)
cohort = np.where(unit < 40, 4.0, np.nan)
df = pd.DataFrame({"id": unit, "year": year, "adopt": cohort,
                   "y": year + 2 * (year >= cohort) + rng.normal(size=len(year))})
df["size"] = np.where(year >= cohort, 1.0 + unit % 3, 0.0)
model = DIDImputation(df, "y", "id", "year", "adopt")
pooled = model.fit(wtr="size")
result = model.fit(wtr="size", allhorizons=True, saveestimates="effects", saveweights=True)
assert pooled.variance.row_names == ["tau"]
assert result.variance.row_names == ["tau0", "tau1"]
np.testing.assert_allclose(pooled.coefficients[0].beta, np.mean([r.beta for r in result.coefficients]))
print(result.did.event_window)
print(model.saveestimates_.dropna().head())
print(model.saveweights_.columns.tolist())
```

本例中两个处理期的权重总量相同，因此合并估计等于两期估计值的算术平均。
若各期权重总量不同，请按各期占总权重的比例加权。这里给未处理行的 `size`
赋零，使合并估计的方差计算只以处理行上的权重为初值。重新拟合会替换模型保存的
效应和权重。需要保留旧序列时，请在重新拟合前复制它们。

插补命令层不接受 `window`。原生估计器提供了 Python 扩展窗口选项。
处理权重、异质性效应和样本限制见[插补估计说明](./command-support-matrix/did-imputation.md)。

## 断点回归

### 核对带宽、有效样本量和一阶段

这里的驱动变量为 `score`，断点为零，接受处理的概率在断点处跳变。
第一次调用估计结果变量在断点处的跳跃。模糊断点设定再用处理概率的跳跃
对结果变量的跳跃进行缩放。

```python
import numpy as np
import pandas as pd
from stataflow import rdrobust
from stataflow.compat.stata import rdplot

rng = np.random.default_rng(176)
score = rng.uniform(-2, 2, 800)
takeup = rng.binomial(1, np.where(score >= 0, 0.8, 0.2))
z = rng.normal(size=len(score))
y = 1.5 * takeup + score + 0.2 * z + rng.normal(size=len(score))
df = pd.DataFrame({"score": score, "takeup": takeup, "z": z, "y": y})

jump = rdrobust(df, y="y", x="score", c=0, bwselect="mserd", covs=["z"])
fuzzy = rdrobust(df, y="y", x="score", c=0, fuzzy="takeup", h=0.8, b=1.2)
for result in (jump, fuzzy):
    conventional, corrected, robust = result.coefficients
    print(robust.name, robust.beta, robust.std_err, robust.ci_low, robust.ci_high)
    print(result.rd.h_left, result.rd.h_right, result.rd.n_eff_left, result.rd.n_eff_right)
print(fuzzy.rd.first_stage, fuzzy.rd.first_stage_robust_se)

plot = rdplot(df, "y", "score", c=0, nbins=12, p=1)
print(plot["bins"].head(), plot["fit"].head(), plot["info"])
```

```stata
rdrobust y score, c(0) bwselect(mserd) covs(z)
rdrobust y score, c(0) fuzzy(takeup) h(0.8) b(1.2)
rdplot y score, c(0) nbins(12 12) p(1)
```

- `sample.sample_mask` 标记带宽限制前保留的行。`rd.n_eff_left` 和
  `rd.n_eff_right` 给出主带宽内左右两侧的有效观测数。稳健行同时使用
  偏差校正估计值及对应的稳健标准误。
- 手动指定 `h` 会覆盖自动带宽选择。此时用于偏差校正的 `b` 默认为 `h`。
  模糊断点可提供 `h`，或用 `sharpbw=True` 选择清晰断点的带宽规则。
  若断点一侧处理状态恒定，可能自动启用这一规则。报告比值前，先检查
  处理概率在断点处的跳跃是否过小。
- `weights="w"` 将观测权重乘入核权重。缺失或非正权重会剔除对应观测。
  聚类推断可用 `vce="cluster"` 或 `vce="nncluster"` 并指定聚类变量。
  `rdplot` 返回供绘图使用的分箱观测和拟合坐标。带宽选择及驱动变量
  重复值的处理见[断点回归支持矩阵](./command-support-matrix/rdrobust.md)。

## 处理估计结果

### 导出系数表并保留协方差

若以后需要计算多个系数之间的对比，保存系数时请同时保留协方差矩阵。
下面计算两个斜率之差的标准误，并在内存中验证 JSON 往返。

```python
import numpy as np
import pandas as pd
from stataflow import regress
from stataflow.postestimation import estat_vce
from stataflow.results import ResultSchema

rng = np.random.default_rng(125)
x, z, e = rng.normal(size=(3, 200))
df = pd.DataFrame({"y": 1 + 2 * x + z + e, "x": x, "z": z})
result = regress(df, "y", ["x", "z"], vce="robust", level=90)
result.display(detail="compact")
text = result.summary(width=100, show_ci=False)
html = result.to_html()
payload = result.to_json()
saved = ResultSchema.from_json(payload)
assert saved.summary() == result.summary()

rows = pd.DataFrame(saved.to_dict()["coefficients"]).set_index("name")
names = saved.variance.row_names
v = pd.DataFrame(estat_vce(saved), index=names, columns=names)
delta = rows.loc["x", "beta"] - rows.loc["z", "beta"]
se = np.sqrt(v.loc["x", "x"] + v.loc["z", "z"] - 2 * v.loc["x", "z"])
print(delta, se)
print(rows.to_csv())
```

若要写入文件，可调用 `rows.to_csv("coefficients.csv")`。
再从 `pathlib` 导入 `Path`，用
`Path("fit.json").write_text(payload, encoding="utf-8")` 保存结果。
建议把包版本、命令和输入数据与结果一起归档。读回的结果可用于展示和计算。
预测与边际效应需要仍保留在内存中的受支持模型。

### 排查缺失输出

| 现象 | 检查方法 |
|---|---|
| F 或 R² 缺失 | 查看 `result.fit.model_test`、`result.fit.rank` 和 `result.diagnostics.warnings`。部分命令报告卡方检验或省略 R²。 |
| 预测值少于输入行 | 按原始行序取出 `df.loc[result.sample.sample_mask]`。检查变量缺失、权重、单例组和分离情况。 |
| 系数推断量为空或为零 | 核对 `is_base`、`is_omitted`、协方差及聚类组数。省略行的占位值无法证明该系数为零。 |
| 选项或预测类型不受支持 | 调整模型设定前请查看[命令支持矩阵](./command-support-matrix/README.md)和[预测类型表](./USER_GUIDE.zh-CN.md#哪些预测可用)。 |
