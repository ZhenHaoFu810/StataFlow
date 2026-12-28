# StataFlow User Guide

[简体中文](./USER_GUIDE.zh-CN.md) · [Cookbook](./cookbook.md) · [Command support](./command-support-matrix/README.md)

StataFlow fits econometric models to pandas DataFrames. Start with a command
such as `regress` or `logit`. The returned object gives you the estimation
sample, coefficient table and covariance matrix. On supported models you can
also predict and compute marginal effects directly from that result.

## Install

Use Python 3.10 or newer. Installation brings in NumPy, pandas and SciPy.
You need Stata 17 only to reproduce the live comparison tests.

```bash
python -m pip install StataFlow
python -m pip show StataFlow
```

For an editable development install, run `python -m pip install -e ".[dev]"`
from a checkout of the [repository](https://github.com/ZhenHaoFu810/StataFlow).

## Fit a model and check its sample

Every Python block in this guide runs independently. Here a wage equation
allows the return to experience to differ across two groups. The outcome is
missing on one row. Keep the original row order when using the sample mask.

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

`years` gives the slope for group 0. Add the `1.group#c.years` coefficient
to get the slope for group 1. The default `predict()` returns the linear
predictor (`"xb"`) for the retained rows. To preserve all original rows,
assign with `df.loc[mask, "fitted"] = fit.predict()`.

To use your own data, replace the data creation step with
`pd.read_csv("wages.csv")` or `pd.read_stata("wages.dta", convert_categoricals=False)`.
Keeping numeric codes from Stata preserves the meaning of an explicit
reference level such as `ib2.region`. Use `x=["years"]` for a single regressor.
`rdrobust` takes one running variable as a string instead.

## Choose a command

The estimation functions below are available from both `stataflow` and
`stataflow.compat.stata`. Follow a command link for supported options, return
fields, validation cases and limitations.

| Goal | Command | Key inputs |
|---|---|---|
| Ordinary least squares | [regress](./command-support-matrix/regress.md) | `x=["age", "i.region"]` |
| Panel fixed effects | [xtreg_fe](./command-support-matrix/xtreg-fe.md) | `fe="firm"` |
| Absorb one effect | [areg](./command-support-matrix/areg.md) | `absorb="firm"` |
| Multiple fixed effects | [reghdfe](./command-support-matrix/reghdfe.md) | `absorb=["firm", "year"]` |
| Instrumental variables | [ivregress_2sls](./command-support-matrix/ivregress-2sls.md), [ivreghdfe](./command-support-matrix/ivreghdfe.md) | `x_exog`, `x_endog` and excluded `instruments`. Add `absorb` for the latter. |
| Binary outcomes | [logit](./command-support-matrix/logit.md), [probit](./command-support-matrix/probit.md) | Numeric outcome with both 0 and 1 |
| Counts or nonnegative outcomes | [poisson](./command-support-matrix/poisson.md), [ppmlhdfe](./command-support-matrix/ppmlhdfe.md) | Use PPML with `absorb` for fixed effects |
| Staggered adoption | [did_imputation](./command-support-matrix/did-imputation.md), [eventstudyinteract](./command-support-matrix/eventstudyinteract.md), [csdid](./command-support-matrix/csdid.md) | Check the cohort coding for each command |
| Regression discontinuity | [rdrobust](./command-support-matrix/rdrobust.md) | `x="score"` and cutoff `c` |

Most estimation commands return a `ResultSchema`. `csdid` returns a fitted
model. Use `model.result` for its event study or `model.estat("simple")` for
the overall post-treatment estimate. The plotting helper
`stataflow.compat.stata.rdplot` returns a dictionary of plotting data.

## Read and archive a fitted result

`display()` prints a table, `summary(width=100)` returns text, and
`to_html()` returns HTML for a notebook or report. Use `show_ci=False` to
hide confidence intervals. For `regress`, `xtreg_fe` and `areg`, `level=90`
sets the coefficient interval to 90%. The interval heading follows the saved
level. Older archives without a recorded level keep the original endpoints
under a generic heading.

Use the native estimator when fitting multiple specifications to the same
columns. Each in-memory result keeps the fitted state for its own sample.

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

- `to_dict()` makes an independent copy of the public fields. `to_json()`
  encodes nonfinite numbers as JSON `null`. Both exports omit the fitted
  estimator and in-memory attachments such as saved fixed effects. Compute
  predictions and margins before exporting if you will need them later.
- Use `saved.fit.model_test`, `saved.fit.model_stat` and
  `saved.fit.model_pvalue` to identify the model test.
  An F statistic may be unavailable because the command uses a chi-square
  test or because the covariance matrix has insufficient rank. Check
  `saved.diagnostics.warnings` and handle `None` before formatting optional
  statistics.
- Coefficient `t_stat` stores the reported t or z statistic. Look at the
  table heading. Check `is_base` and `is_omitted` before using a row in a
  calculation. Missing coefficient inference can appear as `NaN`. A zero
  placeholder for an omitted level provides no evidence about its effect.
- Use `variance.row_names` to index the covariance matrix. In logit and
  Poisson ratio displays, the stored covariance stays on the original
  coefficient scale. PPML with `eform=True` transforms the reported
  covariance as well. Fit without exponentiation for log-scale contrasts.

## Predict from original columns and report effects

Use `i.` for a nonnegative integer category and `c.` for a continuous variable.
The command layer expands these terms. Native classes take the concrete design
columns. In the example, the reference category is 1. The new data contains
only groups 0 and 2. Prediction retains the original reference group.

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

`"dydx"` averages over the estimation sample. For `x` it averages the
derivative of predicted probability. For `2.g` it changes each observation's
group from 1 to 2, recalculates interactions and averages the probability
change. `"atmeans"` evaluates effects at the covariate means. The two answers
can differ in a nonlinear model. Margins intervals use 95%.

| Term | Interpretation |
|---|---|
| `i.g`, `ib1.g` | Use the smallest observed category by default, or explicitly set 1 as the base. |
| `o2.g` | Omit level 2 as a standalone indicator. In interactions Stata expands this modifier like `i.g`. |
| `i.g#c.x` | With no separate `x`, fit a slope for every group. A name such as `0b.g#c.x` can be an estimated slope. |
| `i.g##c.x` | Include both main effects and the interaction. Slopes for other groups differ from the reference slope by their interaction coefficients. |
| `c.x##c.x` | Include `x` and its square. |

Bare names inside `#` and `##` are continuous in StataFlow. Spell out the
prefixes when porting a Stata formula. Use the same explicit base consistently.
Mixed `#` and `##` in a single expression and time-series operators such as
`L.x` are unsupported. For interaction margins, include both main effects and
use two-way terms. An empty cell can make a contrast unestimable. Check for
missing effects and standard errors.

### Which predictions are available?

| Command | Typical prediction | New data | Margins |
|---|---|---|---|
| `regress` | `xb`, `residuals` | Yes, include the outcome for residuals | Yes |
| `xtreg_fe` | `xb`, panel effect `u`, full fit `xbu`, within error `e`, composite error `ue` | `xb` and `ue` only, including its alias `residuals` | Yes |
| `areg`, `reghdfe` | `xb`, `xbd` including fixed effects, `residuals`, `stdp` | No | Yes |
| `logit`, `probit`, `poisson` | `xb` for the index, `pr` for binary probabilities, `mu` for the mean | Yes | Yes |
| `ppmlhdfe` | `mu` includes absorbed effects and exposure. `xb` excludes absorbed effects. | No | Average effects. See [at-means limits](./command-support-matrix/ppmlhdfe.md). |
| `ivreghdfe` | `xb`, `xbd`, `residuals`, `stdp` | No | No |
| `ivregress_2sls`, DID and RD | Read the reported estimates directly | No | No |

Pass raw source columns to the in-memory result for prediction. Missing
factor values yield missing predictions and unseen categories raise an error.
`stdp` measures uncertainty in the reported linear predictor. It excludes
future observation noise.

## Check inference before comparing results

1. **Compare the rows.** `sample.n_input_rows` counts the input rows.
   `sample.nobs` and `sample.sample_mask` describe the sample used by the
   command. Missing regressors, original factor inputs, cluster IDs and
   weights can change the sample. Absorption can also remove groups with a
   single remaining observation. For RD, read `rd.n_eff_left` and
   `rd.n_eff_right` for counts inside the bandwidth.
2. **Match the weights.** `regress` and `areg` take analytic weights via
   `aweight`, including arrays aligned by position. `reghdfe` accepts an
   analytic weight column. `ppmlhdfe` takes a probability weight column
   via `pweight`. In `regress`, missing and zero weights drop rows and
   positive weights are normalized to sum to the retained sample size.
   Combining analytic weights with two-way clustering in `regress` is
   unsupported. `rdrobust(weights=...)` multiplies the kernel by positive
   observation weights.
3. **Match the covariance estimator.** For one-way clustering, set
   `vce="cluster", cluster="firm"`. Two-way clustering uses
   `cluster=["firm", "year"]` with `regress`, `reghdfe`, `ivreghdfe` or
   `ppmlhdfe`. Absorbing firm and year effects alone does not request
   clustering. `xtreg_fe(vce="robust")` clusters by panel. In a two-way
   `regress` fit, the model F retains the conventional statistic, while
   slope inference uses the clustered covariance.
4. **Check the test definition.** For `ivregress_2sls`, the structural
   equation uses z statistics and typically reports a Wald chi-square.
   `first=True` adds a separate first-stage F for each endogenous variable.
   Read `iv.overidentification_label` together with the statistic. A
   conventional Sargan test and a robust score test use different assumptions.
   [The IV recipes](./cookbook.md#instrumental-variables) cover clustered
   inference, absorbed IV and weak identification.
5. **Verify cohort coding.** A unit ID of zero can be valid. In
   `did_imputation` a missing first-treatment period means never treated,
   and period zero can be a real adoption date. In `csdid` the cohort code
   zero means never treated. Keep a separate never-treated indicator and,
   if necessary, shift the time axis and all treated dates by the same
   amount. See the [panel example](./cookbook.md#difference-in-differences).

6. **Choose the treatment target.** By default, `did_imputation` pools
   eligible treated rows across dates. For weighted effects by period,
   specify `allhorizons=True`. A unit-specific trend requires sufficient
   untreated history to identify its slope. [Weighted example](./cookbook.md#keep-imputed-effects-and-weights-in-memory)

If an option raises `ValueError` or `NotImplementedError`, check its
[command matrix](./command-support-matrix/README.md) before changing the
specification. For a reproducible comparison, keep the input row order,
command arguments, package version and any diagnostic warnings with the
saved result. The [cookbook](./cookbook.md) pairs complete Python examples
with Stata commands. More scripts are available in [examples](../examples/).
