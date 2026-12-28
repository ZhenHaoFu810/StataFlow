# StataFlow 用户手册

[English](./USER_GUIDE.md) · [实用示例](./cookbook.zh-CN.md) · [命令支持矩阵](./command-support-matrix/README.md)

StataFlow 使用 pandas 数据框估计计量模型。可以从 `regress` 或 `logit` 开始。
返回结果包含估计样本、系数表和协方差矩阵。对支持预测和边际效应的模型，
可以直接调用结果对象的方法。

## 安装

使用 Python 3.10 或更新版本。安装时会自动引入 NumPy、pandas 和 SciPy。
只有复现本地对照测试时才需要 Stata 17。

```bash
python -m pip install StataFlow
python -m pip show StataFlow
```

若要以可编辑模式安装开发环境，在[仓库](https://github.com/ZhenHaoFu810/StataFlow)
根目录运行 `python -m pip install -e ".[dev]"`。

## 拟合模型并检查样本

本手册中的每个 Python 代码块均可单独运行。下面用工资方程估计两组劳动者各自的
工作经验回报率。其中一行工资缺失。用样本掩码取回估计行时，须保持原始行序。

```python
import numpy as np
import pandas as pd
from stataflow import regress

rng = np.random.default_rng(42)
years = rng.uniform(0, 20, 240)
group = rng.integers(0, 2, 240)
wage = 12 + 2 * group + (0.5 + 0.25 * group) * years + rng.normal(size=240)
df = pd.DataFrame({"wage": wage, "years": years, "group": group})
df.loc[7, "wage"] = np.nan

fit = regress(df, y="wage", x=["i.group##c.years"], vce="robust", level=90)
fit.display(detail="compact")
mask = np.asarray(fit.sample.sample_mask)
assert mask.sum() == fit.sample.nobs == 239
used = df.loc[mask].copy()
used["fitted"] = fit.predict()
used["residual"] = fit.predict("residuals")
np.testing.assert_allclose(used["fitted"] + used["residual"], used["wage"])
print(used.head())
print(fit.diagnostics.warnings)
```

`years` 是第 0 组的斜率，加上 `1.group#c.years` 的系数即可得到第 1 组的斜率。
`predict()` 默认返回入样行的线性预测值（`"xb"`）。若想保留全部原始行，
可用 `df.loc[mask, "fitted"] = fit.predict()` 写回预测值。

换用自己的数据时，可用 `pd.read_csv("wages.csv")` 或
`pd.read_stata("wages.dta", convert_categoricals=False)` 读取文件。
保留 Stata 的原始数值编码，才能准确指定 `ib2.region` 这样的参照组。
即使只有一个解释变量，也写成 `x=["years"]`。断点回归 `rdrobust` 的驱动变量
则用一个字符串指定。

## 选择命令

下表的估计函数都可以从 `stataflow` 或 `stataflow.compat.stata` 导入。
点击命令名可查阅参数、返回字段、验证用例和限制。

| 分析目标 | 命令 | 关键输入 |
|---|---|---|
| 普通最小二乘 | [regress](./command-support-matrix/regress.md) | `x=["age", "i.region"]` |
| 面板固定效应 | [xtreg_fe](./command-support-matrix/xtreg-fe.md) | `fe="firm"` |
| 吸收一个固定效应 | [areg](./command-support-matrix/areg.md) | `absorb="firm"` |
| 多维固定效应 | [reghdfe](./command-support-matrix/reghdfe.md) | `absorb=["firm", "year"]` |
| 工具变量 | [ivregress_2sls](./command-support-matrix/ivregress-2sls.md)、[ivreghdfe](./command-support-matrix/ivreghdfe.md) | 用 `x_exog`、`x_endog` 和 `instruments` 分别指定外生解释变量、内生解释变量和排除工具。后者还需 `absorb`。 |
| 二元结果 | [logit](./command-support-matrix/logit.md)、[probit](./command-support-matrix/probit.md) | 数值型结果，样本中同时有 0 和 1 |
| 计数或其他非负结果 | [poisson](./command-support-matrix/poisson.md)、[ppmlhdfe](./command-support-matrix/ppmlhdfe.md) | 用带 `absorb` 的 PPML 估计固定效应模型 |
| 分期实施政策 | [did_imputation](./command-support-matrix/did-imputation.md)、[eventstudyinteract](./command-support-matrix/eventstudyinteract.md)、[csdid](./command-support-matrix/csdid.md) | 分别核对各命令的首次处理期编码 |
| 断点回归 | [rdrobust](./command-support-matrix/rdrobust.md) | `x="score"` 和断点 `c` |

大多数估计命令返回 `ResultSchema`。`csdid` 返回拟合好的模型，
用 `model.result` 获取事件研究结果，用 `model.estat("simple")` 获取总体处理后效应。
绘图辅助函数 `stataflow.compat.stata.rdplot` 返回包含绘图数据的字典。

## 查看和保存估计结果

`display()` 打印表格，`summary(width=100)` 返回文本，`to_html()` 返回适合
笔记本或报告的 HTML。`show_ci=False` 可以隐藏置信区间。对于 `regress`、
`xtreg_fe` 和 `areg`，`level=90` 将系数置信水平设为 90%。表头随存档中的
置信水平变化。旧存档若缺少置信水平，仍显示原上下界，表头只标明是置信区间。

需要对同一组变量反复拟合时，可以使用原生估计器。
内存中的每个结果对象都保留了对应估计样本的拟合状态。

```python
import numpy as np
import pandas as pd
from stataflow import OLS
from stataflow.results import ResultSchema

rng = np.random.default_rng(15)
x = rng.normal(size=100)
df = pd.DataFrame({"y": 1 + x + rng.normal(size=100), "x": x,
                   "firm": np.repeat(np.arange(20), 5)})
df.loc[0, "firm"] = np.nan
model = OLS(df, y="y", x=["x"])
clustered = model.fit(vce="cluster", cluster="firm")
robust = model.fit(vce="robust")
assert len(clustered.predict()) == 99 and len(robust.predict()) == 100

payload = clustered.to_json()
saved = ResultSchema.from_json(payload)
saved.validate()
table = pd.DataFrame(saved.to_dict()["coefficients"]).set_index("name")
names = saved.variance.row_names
cov = pd.DataFrame(saved.variance.values, index=names, columns=names)
print(table.loc["x", ["beta", "std_err", "p_value", "ci_low", "ci_high"]])
print(cov.loc["x", "x"], saved.fit.model_test, saved.fit.model_pvalue)
print(saved.summary(width=100))
```

- `to_dict()` 独立复制公开字段。`to_json()` 将非有限数编码为 JSON `null`。
  两种导出都不含拟合器或保存的固定效应等内存附件。若后续需要预测值和边际
  效应，请先计算并另行保存。
- 查看 `saved.fit.model_test`、`saved.fit.model_stat` 和
  `saved.fit.model_pvalue`，确认模型整体检验的类型和结果。命令使用卡方检验
  或协方差矩阵秩不足时，F 统计量可能为空。先读 `saved.diagnostics.warnings`，
  再判断可选统计量是否为 `None`，最后设置输出格式。
- 系数行的 `t_stat` 保存表头所示的 t 或 z 统计量。计算前先检查 `is_base`
  和 `is_omitted`。缺失的推断量可能显示为 `NaN`。省略项的占位零值无法用来
  判断该项的效应。
- 用 `variance.row_names` 给协方差矩阵标注行列名。Logit 和 Poisson 报告比值时，
  保存的协方差仍在原始系数尺度上。PPML 使用 `eform=True` 时也会变换报告的
  协方差。若要在线性预测尺度上做对比，可直接拟合未取指数的模型。

## 用原始变量预测并报告边际效应

用 `i.` 标记非负整数编码的分类变量，用 `c.` 标记连续变量。
命令层自动展开这些项。原生估计器直接接收展开后的设计矩阵列。
下面的例子把类别 1 设为参照组。新数据只包含类别 0 和 2，预测时仍沿用原参照组。

```python
import numpy as np
import pandas as pd
from stataflow import logit

rng = np.random.default_rng(17)
x = rng.normal(size=450)
g = np.arange(450) % 3
eta = -0.6 + 0.4 * g + (0.5 + 0.15 * g) * x
df = pd.DataFrame({"y": rng.binomial(1, 1 / (1 + np.exp(-eta))), "x": x, "g": g})
fit = logit(df, y="y", x=["ib1.g##c.x"], vce="robust")

new = pd.DataFrame({"g": [0, 2], "x": [1.0, 1.0]})
print(fit.predict("pr", newdata=new))
ame = fit.margins("dydx")
at_mean = fit.margins("atmeans")
print(pd.DataFrame({"effect": ame.params, "se": ame.bse, "p": ame.pvalues}))
print(ame.conf_int["x"], at_mean.params["x"])
```

`"dydx"` 在估计样本上取平均。对于 `x`，它计算预测概率对 `x` 的平均导数。
对于 `2.g`，它先分别把每一行的组别设为 1 和 2，重算交互项，再对两种情形
下的预测概率之差取平均。`"atmeans"` 则在协变量均值处计算效应。
非线性模型中两种结果可以不同。边际效应的置信水平为 95%。

| 项 | 含义 |
|---|---|
| `i.g`、`ib1.g` | 默认使用观测到的最小类别作为参照组，也可显式指定类别 1。 |
| `o2.g` | 单独写时省略类别 2。在交互项中，Stata 按 `i.g` 展开这一修饰符。 |
| `i.g#c.x` | 若没有另列 `x`，每组单独估计斜率。名称含 `0b.g#c.x` 的行也可能有估计值。 |
| `i.g##c.x` | 包含两个主效应与交互项。其他组相对参照组的斜率差由交互项系数给出。 |
| `c.x##c.x` | 包含 `x` 及其平方项。 |

StataFlow 将 `#` 和 `##` 内未写前缀的变量视作连续变量。
迁移 Stata 公式时建议写全前缀，并对同一变量使用一致的参照组。
单个表达式中混用 `#` 和 `##`、以及 `L.x` 等时间序列算子均不支持。
要计算交互项的边际效应，请使用包含两个主效应的二阶交互式。
某些类别组合没有观测时，对比可能无法估计，请检查效应及标准误是否缺失。

### 哪些预测可用？

| 命令 | 常用预测类型 | 可传新数据 | 边际效应 |
|---|---|---|---|
| `regress` | `xb`、`residuals` | 可以，计算残差时还需结果变量 | 支持 |
| `xtreg_fe` | `xb`、个体效应 `u`、完整拟合值 `xbu`、组内误差 `e`、复合误差 `ue` | 仅 `xb` 和 `ue`，后者也可写成 `residuals` | 支持 |
| `areg`、`reghdfe` | `xb`、包含固定效应的 `xbd`、`residuals`、`stdp` | 否 | 支持 |
| `logit`、`probit`、`poisson` | 线性指数 `xb`、二元概率 `pr`、均值 `mu` | 可以 | 支持 |
| `ppmlhdfe` | `mu` 包含吸收的固定效应和暴露量。`xb` 不含吸收的固定效应。 | 否 | 支持平均效应。[均值处效应有限制](./command-support-matrix/ppmlhdfe.md)。 |
| `ivreghdfe` | `xb`、`xbd`、`residuals`、`stdp` | 否 | 否 |
| `ivregress_2sls`、DID 和 RD | 直接读取已报告的估计值 | 否 | 否 |

在内存中的结果对象上做样本外预测时，传入原始变量列。
因子值缺失会得到缺失的预测值，未见过的新类别会触发错误。
`stdp` 衡量已报告线性预测值的不确定性，不包含未来观测的随机误差。

## 比较结果前先核对推断口径

1. **先比样本。** `sample.n_input_rows` 是输入行数。`sample.nobs` 和
   `sample.sample_mask` 描述命令实际使用的样本。解释变量、原始因子、
   聚类标识或权重缺失都可能改变样本。吸收固定效应还可能剔除只剩一条
   观测的组。断点回归带宽内的样本数见 `rd.n_eff_left` 和 `rd.n_eff_right`。
2. **核对权重。** `regress` 和 `areg` 通过 `aweight` 接收分析权重，
   也可以传按行位置对齐的数组。`reghdfe` 接收分析权重列名，
   `ppmlhdfe` 用 `pweight` 指定概率权重列。`regress` 剔除权重缺失或
   为零的行，再把正权重归一化，使其总和等于入样行数。`regress` 不支持
   分析权重与双向聚类同时使用。`rdrobust(weights=...)` 将观测的正权重
   乘入核权重。
3. **核对协方差估计方式。** 单向聚类用 `vce="cluster", cluster="firm"`。
   在 `regress`、`reghdfe`、`ivreghdfe` 或 `ppmlhdfe` 中，用
   `cluster=["firm", "year"]` 指定双向聚类。只吸收企业与年份效应不会自动
   按这两维聚类。`xtreg_fe(vce="robust")` 按面板个体聚类。
   `regress` 双向聚类后，整体 F 检验保留常规统计量，斜率推断使用聚类协方差。
4. **核对检验定义。** `ivregress_2sls` 的结构方程使用 z 统计量，整体检验
   通常为 Wald 卡方检验。`first=True` 为每个内生变量单独给出一阶段 F 检验。
   读取过度识别统计量时，要同时读取 `iv.overidentification_label`。
   常规 Sargan 检验和稳健得分检验所依赖的假设不同。
   [工具变量示例](./cookbook.zh-CN.md#工具变量)介绍聚类推断、吸收固定效应和弱识别。
5. **核对处理批次编码。** 个体编号可以是零。`did_imputation` 以首次处理期
   缺失表示从未处理，零期可以是真实处理期。`csdid` 以批次编码零表示从未处理。
   建议单独保存从未处理指示变量，必要时对时间轴和所有已处理组的首次处理期
   加上同一个常数。参见[面板示例](./cookbook.zh-CN.md#双重差分)。

6. **确认处理效应的口径。** `did_imputation` 默认合并各期符合条件的处理观测。
   要逐期估计加权效应，请传 `allhorizons=True`。若指定个体趋势，处理前
   必须有足够的观测来识别斜率。[加权示例](./cookbook.zh-CN.md#在内存中保留插补效应和权重)

遇到 `ValueError` 或 `NotImplementedError` 时，先查阅[命令支持矩阵](./command-support-matrix/README.md)，
再决定是否修改模型设定。复现时请同时保留输入行序、命令参数、包版本、
诊断警告和估计结果。[实用示例](./cookbook.zh-CN.md)提供可单独运行的 Python
代码及对应的 Stata 命令。[示例目录](../examples/)中还有完整脚本。
