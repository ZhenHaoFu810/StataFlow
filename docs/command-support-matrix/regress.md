# Support Matrix: `regress`

## Command Target

Ordinary least squares (OLS) linear regression, aligned with Stata 17 `regress`.

## Python Entry

```python
from stataflow.compat.stata import regress

result = regress(
    data, y="depvar", x=["x1", "x2"], aweight="weight",
    vce="cluster", cluster="firm", level=90,
)
print(result.fit.f_stat, result.fit.f_pvalue)
print(result.predict(type="residuals"))
```

## Supported Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `data` | `pd.DataFrame` | Input data |
| `y` | `str` | Dependent variable |
| `x` | `list[str]` | Independent variables |
| `vce` | `str` | `"ols"`, `"robust"`, `"cluster"` |
| `cluster` | `str` or `list[str]` | Single variable name for one-way clustering or a list of two names for two-way clustering. Use with `vce="cluster"`. |
| `aweight` | `str`, array, or Series | Analytic weights for conventional, robust, and one-way clustered models. Array and Series inputs match rows by position. |
| `noconstant` | `bool` | Drop constant term |
| `level` | numeric | Confidence percentage, 10 through 99.99 with up to two decimal places (default 95). [Option details](../adr/ADR-0008-command-option-validation.md) |
| `missing` | `str` | `"drop"` only |

## Supported Result Fields

The result includes coefficient estimates, standard errors, t-statistics,
two-sided p-values, confidence intervals, the full covariance matrix, and
the estimation sample in `result.sample.sample_mask`. Fit statistics include
R², adjusted R², RMSE, model and residual sums of squares, and the model F test.

### Sample and weights

Missing values in the outcome, original regressors, cluster identifiers, or
analytic weights exclude a row. Zero weights also exclude a row. Negative
weights on otherwise eligible rows raise `ValueError`. Positive weights are
normalized to sum to the retained sample size. Multiplying every weight by
the same positive number leaves the fit and its uncertainty unchanged.

### Model tests

| Covariance | Model F | Inference degrees of freedom |
|---|---|---|
| Conventional | Mean model sum of squares divided by mean residual sum of squares | N − k |
| Robust (HC1) | Joint Wald test of all slopes | N − k |
| One-way cluster | Joint Wald test of all slopes | G − 1 |
| Two-way cluster | Conventional model F saved by Stata 17 | min(G₁, G₂) − 1 |

Here k counts retained parameters, including the intercept when fitted.
G counts clusters. RMSE always uses N − k. With `noconstant=True`, R² uses
the uncentered total sum of squares and adjusted R² uses N in its numerator.
The two-way F probability uses the stored `e(df_r)`. For custom confidence
intervals in the two-way Stata 17 comparison, set the Stata session level
with `set level 90` to match `level=90`. That replay reads the session default.

If the full robust or one-way clustered covariance loses rank, Stata suppresses
the joint F test. In that case `result.fit.f_stat` and `f_pvalue` are `None`,
and `result.diagnostics.warnings` identifies the rank deficiency. The retained
coefficient estimates and their available individual inference remain accessible.
An exact fit has no residual variance and no joint F test.

### Postestimation

`result.predict()` and `result.predict(type="residuals")` use the retained rows.
For new data, supply the active design columns and include the outcome for
residuals. `result.margins(type="dydx")` and `result.margins(type="atmeans")`
use the fitted covariance and exclude the intercept from the reported effects.

## Planned Parameters

- `fweight`, `pweight`, `iweight`
- `beta` (standardized coefficients)
- `hascons`, `tsscons`

## Explicitly Unsupported Parameters

Combining `aweight` with two-way clustering raises `NotImplementedError`.
In the Stata 17 comparison this combination screened the sample by weight
but ignored the relative weights when fitting the equation. The wrapper also
rejects unimplemented options such as `beta` and `eform`. Unknown options
raise `ValueError`.

## Factor Variable Support

The wrapper layer automatically expands Stata-style factor terms in `x`:

- `c.x1`, `i.g`
- `ib2.g`, `b2.g` (explicit base level)
- `o2.g` (explicit omitted level)
- `c.x1#c.x2`, `c.x1##c.x2`
- `i.g1#i.g2`, `i.g1##i.g2`
- `i.g1#c.x1`, `i.g1##c.x1`
- `x1#x2`, `x1##x2` (bare variables inside `#` / `##` are treated as continuous)
- `x1##i.g`, `i.g##x1` (mixed bare continuous and categorical)

Unsupported factor syntax (`ib.` without level, `o.` without level, `b.` without level, time-series operators) remain hard-rejected with `ValueError`.

## Alignment Evidence

The [live Stata 17 tests](../../tests/stata_validation/test_ols_inference.py)
compare synthetic observations and the [Grunfeld investment panel](../../research/data/public/panel/grunfeld.csv)
across ten specifications each. They check complete coefficient tables,
covariance matrices, model statistics, and weighted one-way cluster sample
membership and predictions. Additional cases check two to four clusters,
large shifts and changes of units, and an exact fit. The
[offline tests](../../tests/test_ols_inference.py) also verify tail probabilities,
weight scaling, nullable weights, and an independent grouped-score calculation.

### Earlier validation cases

- Synthetic cases: Stata validation case `p1_ols_basic`, Stata validation case `p1_cluster_firm`
- Factor-syntax cases: Stata validation case `a2_factor_regress_basic` — `regress y i.g##c.x1`; Stata validation case `a2_factor_regress_bare` — `regress y x1##x2` mapped to Stata `c.x1##c.x2`; Stata validation case `a2_factor_regress_base` — `regress y ib2.g##c.x1`
- Real-data cases: Stata validation case `v1_regress_real_grunfeld` (Grunfeld investment panel)
- Validated by Stata 17 comparison for OLS, HC1 robust, and cluster-robust VCE

## Core Implementation

[`OLS`](../../src/stataflow/estimators/ols.py) and
[sample and weight handling](../../src/stataflow/estimators/_sample.py).
