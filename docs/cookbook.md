# StataFlow Cookbook

[简体中文](./cookbook.zh-CN.md) · [User guide](./USER_GUIDE.md) · [Command support](./command-support-matrix/README.md)

Each Python block builds its own data and runs independently after
`python -m pip install StataFlow`. The Stata commands assume the same
columns are in memory and the relevant community commands are installed.
To compare a recipe on your own machine, export its numeric DataFrame with
`df.astype("float64").to_stata("recipe.dta", write_index=False)` and load it with
`use "recipe.dta", clear` in Stata.

- [Linear models](#linear-models)
- [Factor variables](#factor-variables)
- [Instrumental variables](#instrumental-variables)
- [Generalized linear models](#generalized-linear-models)
- [Difference-in-differences](#difference-in-differences)
- [Regression discontinuity](#regression-discontinuity)
- [Working with results](#working-with-results)

## Linear models

### Audit an analytic-weighted regression

Compare conventional, robust and clustered inference using identical rows.
Here one cluster ID is missing and two weights are unusable. The clustered
fit supplies a common sample for the other two regressions.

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

All fits use 237 observations and the same slope. The one-way clustered
fit uses 29 degrees of freedom for coefficient tests. The robust fit uses
235. Analytic weights are normalized after screening, so rescaling every
positive weight by the same constant leaves the estimates unchanged.
An otherwise eligible row with a negative weight raises an error.

For a regression through the origin, use `noconstant=True` and interpret
R² relative to the uncentered sum of squares. For two-way clustering use
`vce="cluster", cluster=["firm", "year"]` on an unweighted `regress` fit.
The model F in that case follows Stata 17's conventional F. With robust or
one-way clustered inference, a rank-deficient covariance can leave the
joint F and p-value missing even when individual standard errors exist.

### Absorb effects and recover fitted values

The panel has one observation per firm and year. Compare the within
estimator with `areg`, then add year effects. Compute the full fitted value
and check that it includes the absorbed contribution.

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

- `xtreg_fe(vce="robust")` clusters by panel. `areg` and `reghdfe` have
  distinct degrees-of-freedom rules for absorbed effects nested in a
  cluster. Compare slopes, sample masks and residual degrees of freedom
  before interpreting differences in standard errors.
- `reghdfe` removes singletons recursively by default. Use
  `keepsingletons=True` only when the intended comparison retains them.
  `savefe=True` returns a dictionary of pandas Series indexed by group
  level. Save these separately from the JSON result. The normalization of
  individual fixed effects can vary, so compare `predict("xbd")` on the same rows.
- `technique="auto"` chooses a solver based on the design. For large
  categorical models `technique="map"` uses alternating projections.
  Saving separate effects requires `"lsdv"`, which can use much more memory.
  `stdp` estimates the standard error of `xb`.

### Choose group trends, two-way clustering or panel HAC

These three calls illustrate distinct specifications. The first lets each
firm have its own trend. The second allows dependence within firms and
within years. The third uses Driscoll–Kraay standard errors.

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

In this two-way example Stata may warn that it adjusted a covariance
matrix with a negative eigenvalue. Inspect the reported covariance and
cluster counts when comparing the two fits.

`absorb="firm##c.year"` includes firm intercepts and slopes. For slopes
alone, use `"firm#c.year"` or `[("firm", "year", False)]`. The Driscoll–Kraay
path requires `timevar` and cannot be combined with `cluster` or `savefe`.
Check [reghdfe support](./command-support-matrix/reghdfe.md) before moving
a community-command option between versions.

## Factor variables

### Compare a group slope with a group contrast

A slope describes a change in `x` within one group. A factor margin
compares two groups holding `x` fixed for each observation. The two
quantities answer different questions.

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

`i.g#c.x` without a separate `x` allows a slope for every group and
has a common intercept. Adding `x` makes its coefficient the reference
slope. `i.g##c.x` also includes group indicators. To compare two factors,
use `i.g##i.h` with numeric, nonnegative integer categories. With two
continuous inputs write `c.x##c.z`. Use explicit prefixes when transferring
Stata formulas because bare interaction inputs are continuous here.

A fitted result reconstructs products and indicators from raw prediction
columns. An unseen category raises `ValueError`. For margins use two-way
interactions with both main effects. Check whether every required cell is
observed before interpreting a discrete change.

## Instrumental variables

### Separate the structural test from first-stage and overidentification tests

The example gives `x` an error component shared with the outcome.
The controls enter `x_exog`. Put only excluded instruments in `instruments`.
For each covariance choice, collect the tests by name.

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

- The structural equation uses z statistics and a Wald chi-square here.
  The first-stage F tests the excluded instruments for one endogenous
  variable. The in-memory shortcut `result.first_stage["x"]` corresponds
  to a named entry in the serialized `result.iv.first_stage` list.
- With conventional covariance, `estat overid` gives Sargan and Basmann
  statistics. Read the latter from `iv.basmann_stat` and `iv.basmann_pvalue`.
  With robust covariance the label is `Robust score`. With clustering the
  Stata 17 command rejects `estat overid`, so these fields remain unset.
  Exactly identified equations also lack an overidentification test.
- A control repeated in the instrument list adds no identifying variation.
  Reusing an endogenous variable as an instrument or requesting an
  unidentified projection raises an error. `ivregress_2sls` has no
  `predict` or `margins` interface.

### Absorb fixed effects and check identification

Estimate 2SLS and two-step generalized method of moments (GMM) on the same
panel. Use the reported weak-identification label and check diagnostics
before interpreting any test.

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

| Test in `ivreghdfe` | Conventional | Robust or clustered |
|---|---|---|
| Underidentification | Anderson canonical correlation LM | Kleibergen–Paap rk LM |
| Weak identification | Cragg–Donald Wald F | Kleibergen–Paap rk Wald F |
| Overidentification | Sargan | Hansen J |

With several endogenous regressors, individual first-stage F statistics
and the joint weak-identification statistic can differ. Stock–Yogo cutoffs
apply to the conventional Cragg–Donald test under independent, identically
distributed errors. For limited-information maximum likelihood use
`estimator="liml"`. The default Fuller adjustment is zero. To request one,
pass `fuller=1`. Use `kclass` separately for a fixed k-class parameter.

With two-way clustering, an indefinite moment covariance can suppress
tests or prevent two-step GMM. If a cluster dimension has fewer than three
groups, `ivreghdfe` warns and uses the dimension with more groups. Check
`diagnostics.cluster_count`. If all absorbed effects have just one level,
the wrapper retains an intercept under its compatibility convention and
warns that the Stata results can differ. See the
[absorbed IV matrix](./command-support-matrix/ivreghdfe.md).

## Generalized linear models

### Predict probabilities and counts

Request the response scale explicitly. With `or_=True` logit reports odds
ratios. With `irr=True` Poisson reports incidence-rate ratios. The underlying
model still predicts probabilities or means.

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

The conventional intercept models use likelihood-ratio chi-square tests.
Robust and clustered fits use Wald tests when estimable. For ratios,
confidence limits are exponentiated and standard errors use the delta method.
Tests and stored covariance stay on the original coefficient scale in these
models. The wrappers reject analytic weights. A binary model needs both
outcomes and a finite maximum. If fitting fails, check for separation before
changing the model.

### Include exposure in a fixed-effects count model

Poisson pseudo-maximum likelihood (PPML) accepts nonnegative outcomes,
including zeros. Here firm 0 has no events, one row has zero probability
weight and another lacks an exposure. Compare exposure in original units
with an offset already on the log scale.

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

Choose one of `exposure` and `offset`. Exposure must be positive on
eligible rows. These options are unavailable on the plain `poisson` wrapper.
`ppmlhdfe` defaults to robust inference and accepts probability weights.
The wrapper maps `vce="ols"` to robust inference. The native
`PPMLHDFE.fit(vce="ols")` instead requests inverse Fisher information.

Default `separation="fe"` repeatedly drops singleton groups and groups
with all-zero outcomes. It does not cover every form of separation by
regressors. If the solver fails, inspect the outcome within each group and
candidate indicator before increasing `maxiter` or changing `tolerance`.

- `mu` includes fixed effects and the offset. `xb` excludes absorbed effects.
  `pearson` and `working` are residuals. `deviance` gives each observation's
  nonnegative contribution before probability weighting.
- `margins()` averages response-scale effects with the fitted effects and
  offsets held fixed. `margins("atmeans")` is unsupported with varying fixed
  effects and no offset or exposure. Use in-sample predictions only.
- With `eform=True` the reported PPML covariance is on the ratio scale.
  Tests use the original coefficients. See [PPML details](./command-support-matrix/ppmlhdfe.md).

## Difference-in-differences

### Keep real zero values distinct from never-treated codes

Here unit 0 is a real unit and period 0 is a real adoption date. The
original `adopt` column uses missing values exclusively for known
never-treated units. Verify that assumption against the source data.
Resolve unknown treatment histories before building any control indicator.

| Command | First treatment | Never treated |
|---|---|---|
| `did_imputation` | Finite date, including zero or negative periods | Missing |
| `csdid` | Positive date on the same grid as `time` | Zero |
| `eventstudyinteract` | Cohort date and relative-time indicators | Pass the name of a binary indicator to `control_cohort`. Use 1 for controls. |

The shifted calendar adds four to every period and every treated date,
preserving event time. It leaves unit IDs intact. Never-treated units get
zero in the shifted cohort field only. The same DataFrame now supports all
three calls.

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

### Interpret the three results

**Imputation.** `allhorizons=True` reports nonnegative event horizons
(`tau0`, `tau1`, …). `pretrends=2` adds `pre1` and `pre2` plus a joint F
test. The default `minn=30` screens effects by effective treated sample
size. `minn=0` explicitly disables suppression. Use `autosample=True` to
drop non-imputable observations when that is the target specification.
Global `controls` can add coefficient rows, so select effects by name.

**Callaway–Sant’Anna.** Clustering defaults to the unit. Omit an explicit
`cluster(id)` when `ivar(id)` identifies the same column, since the tested
Stata command rejects this combination. `cs.result` gives the event aggregation. Use
`cs.estat("group")` or `cs.estat("calendar")` for alternative summaries.
The pretrend statistic is a Wald chi-square. `notyet=True` allows
later-treated cohorts as controls. With no never-treated units the estimator
uses later cohorts automatically. Each comparison requires a unit at both
its baseline and target periods. `method="dripw"` and `method="drimp"`
require `xvars`. Mixed exact-zero and nonzero cohort-period effects trigger
a warning because the reference aggregation excludes exact-zero cells.
Review the [CSDID aggregation rules](./command-support-matrix/csdid.md)
before interpreting the overall estimate.

**Sun–Abraham.** The wrapper generates indicators, omits period −1 and
pools earlier or later observations into the two endpoints. In this example
`Dp2` includes every event time from 2 onward. To define your own endpoint
rules, pass precomputed columns via `event_dummies` and omit the automatic
arguments `time`, `first_treat`, `horizons` and `omit`. Set all indicators to
zero for control observations. In Stata the `rel < .` condition prevents
missing control dates from entering `Dp2`.

### Keep imputed effects and weights in memory

Use the native estimator to inspect saved series. `saveestimates` names the
requested estimate. Access the rows on the fitted model and write them to
disk separately if required.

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

Here the total treatment weight is identical in both periods. The pooled effect
therefore equals the mean of the two period estimates. With unequal totals,
weight each period by its share of the total. In a pooled analysis, setting
`size` to zero on untreated rows avoids supplying nonzero starting weights
for the reference variance calculation. A refit replaces the model's saved
effects and weights. Copy any series you need before fitting another model.

The imputation command rejects `window`. The native estimator has a
Python-specific window option. See [imputation details](./command-support-matrix/did-imputation.md)
for treatment weights, heterogeneous effects and sample restrictions.

## Regression discontinuity

### Check the bandwidth, effective observations and first stage

The running variable is `score` and the cutoff is zero. Treatment
probability jumps at the cutoff. The first call estimates the jump in the
outcome. The fuzzy design scales that jump by the jump in treatment.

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

- `sample.sample_mask` identifies rows retained before applying bandwidths.
  `rd.n_eff_left` and `rd.n_eff_right` count effective observations in
  the main windows. The robust row combines the bias-corrected estimate
  with its robust standard error.
- Manual `h` overrides automatic bandwidth selection. The bias bandwidth
  `b` defaults to the manual `h`. For fuzzy RD, supply `h` or use
  `sharpbw=True` for sharp bandwidth selection. A constant treatment on
  one side can trigger the sharp rule automatically. Check for a weak
  treatment jump before reporting a ratio.
- `weights="w"` supplies observation weights that multiply the kernel.
  Missing or nonpositive weights exclude rows. Use `vce="cluster"` or
  `vce="nncluster"` with a cluster variable for clustered inference.
  `rdplot` returns binned observations and fitted coordinates for plotting.
  See the [RD matrix](./command-support-matrix/rdrobust.md) for selector
  families and repeated running values.

## Working with results

### Export a coefficient table and preserve the covariance

Save the coefficient rows and covariance together when future comparisons
need cross-covariances. This example reconstructs the standard error of a
slope difference and checks the JSON round trip without writing a file.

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

To create files, call `rows.to_csv("coefficients.csv")` and
`Path("fit.json").write_text(payload, encoding="utf-8")` after importing
`Path` from `pathlib`. Keep the package version, command and input data
with the archive. The saved values support display and arithmetic.
Prediction and margins require a supported in-memory fit.

### Troubleshoot missing output

| Symptom | What to check |
|---|---|
| F or R² is missing | Read `result.fit.model_test`, the reported rank `result.fit.rank` and `result.diagnostics.warnings`. Some commands report a chi-square or suppress R². |
| Fewer predictions than input rows | Use `df.loc[result.sample.sample_mask]` in the original order. Inspect missing variables, weights, singletons and separation. |
| Missing or zero coefficient inference | Check `is_base` and `is_omitted` as well as the covariance and cluster count. Do not interpret an omitted row as an estimated zero. |
| Unsupported option or prediction type | Check the [command matrix](./command-support-matrix/README.md) and [prediction table](./USER_GUIDE.md#which-predictions-are-available) before changing the specification. |
