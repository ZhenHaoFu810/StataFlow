# Support Matrix: `ivregress 2sls`

## Command Target

Two-stage least squares instrumental-variables regression, aligned with Stata 17 `ivregress 2sls`.

## Python Entry

```python
from stataflow.compat.stata import ivregress_2sls

result = ivregress_2sls(
    data, y="depvar",
    x_exog=["x1"], x_endog=["x2"], instruments=["z1", "z2"],
    vce="robust", first=True,
)

print(result.fit.model_test, result.fit.model_stat, result.fit.model_pvalue)
print(result.first_stage["x2"]["f_stat"])
print(result.iv.overidentification_label, result.iv.overidentification_stat)
```

## Supported Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `data` | `pd.DataFrame` | Input data |
| `y` | `str` | Dependent variable |
| `x_exog` | `list[str]` | Exogenous regressors |
| `x_endog` | `list[str]` | Endogenous regressors |
| `instruments` | `list[str]` | Excluded instruments |
| `vce` | `str` | `"ols"` (conventional), `"robust"`, or `"cluster"`. The wrapper also accepts `"cluster group"`. |
| `cluster` | `str` | Cluster variable (required when `vce="cluster"`) |
| `first` | `bool` | If `True`, compute and attach first-stage diagnostics in `result.first_stage` |
| `noconstant` | `bool` | If `True`, omit the constant term |
| `missing` | `str` | `"drop"` only |

## Supported Result Fields

The structural equation follows Stata 17's default large-sample inference. The shared
`CoefficientRow.t_stat` slot holds a **z-statistic**. Two-sided p-values and confidence
intervals use the normal distribution. The default RMSE is `sqrt(RSS / N)`.

| Question | Where to look |
|---|---|
| Are the structural slopes jointly zero? | `result.fit.model_stat`, `model_df_num`, and `model_pvalue` hold the Wald chi-square test. Stata omits the test with `noconstant=True`. The structural `f_stat`, `f_pvalue`, and `df_resid` are unset. |
| How much variation does the model explain? | `result.fit.r2` and `r2_adj` are `None` when Stata omits them, including negative structural R² and the no-intercept specification. |
| Do the excluded instruments explain an endogenous variable? | With `first=True`, read `result.first_stage[name]`. The same rows survive a JSON round trip in `result.iv.first_stage`, each with a `name` field. |

First-stage rows contain `r2`, `partial_r2`, `shea_r2`, `f_stat`, `f_pvalue`, `df`, and
`df_r`. They use the estimation sample and the requested covariance estimator.
The first-stage F uses finite-sample corrections, with `G - 1` denominator degrees
of freedom for `G` clusters. Requesting these rows leaves structural inference unchanged.

### Identification and variable roles

An endogenous variable cannot also be a control or an excluded instrument.
The outcome cannot appear in either list. Repeating an instrument or including
a control in the instrument list adds no identifying information and the
wrapper counts it only once. The projection uses unit-length columns, so
changing measurement units does not change the numerical rank check.

If the projected regressors lack independent variation, Stata can omit an
endogenous coefficient. StataFlow raises `ValueError` with `Underidentified`
to surface that the requested structural equation cannot be estimated in full.

### Overidentification

For overidentified models, read `result.iv.overidentification_label`,
`overidentification_stat`, `overidentification_df`, and `overidentification_pvalue`.
Redundant instruments are excluded from the degrees of freedom. Exactly identified
models have no overidentification test.

| VCE | Stata 17 `estat overid` result |
|---|---|
| Conventional | Sargan chi-square, with Basmann in `result.iv.basmann_stat` and `basmann_pvalue`. |
| Robust | Wooldridge's robust score chi-square, labeled `Robust score`. |
| Cluster | Stata returns `r(498)`. Test fields remain unset and `result.diagnostics.warnings` explains why. |

The rank and weak-identification fields documented for [absorbed IV](ivreghdfe.md)
are specific to that command. The built-in 2SLS wrapper does not populate them.

## Factor Variable Support

The wrapper layer automatically expands Stata-style factor terms in `x_exog`, `x_endog`, and `instruments`:

- `c.x1`, `i.g`
- `ib2.g`, `b2.g`, `o2.g` for explicit base or omitted levels
- `c.x1#c.x2`, `c.x1##c.x2`
- `i.g1#i.g2`, `i.g1##i.g2`
- `i.g1#c.x1`, `i.g1##c.x1`
- `c.x1#i.g1`, `c.x1##i.g1` (mixed-order symmetry, equivalent to `i.g1#c.x1` / `i.g1##c.x1`)

Base and omitted-level prefixes without a level and time-series operators raise
`ValueError`. Missing values in the original variables still exclude a row after expansion.

## Planned Parameters

- `ffirst` (fuller first-stage output)
- `beta`, `hascons`, `tsscons`, `level`

## Explicitly Unsupported Parameters

Known unimplemented options such as `fwl`, `partial`, `ffirst`, and `wmatrix`
raise `NotImplementedError`. Unknown options, including `estimator` and `small`,
raise `ValueError`.

## Alignment Evidence

The [live Stata 17 checks](../../tests/stata_validation/test_iv_inference.py) use
synthetic observations and the [Card schooling data](../../research/data/public/iv/card.csv).
They compare coefficients, standard errors, z-statistics, p-values, confidence
intervals, covariance entries, fit statistics, `estat firststage`, and `estat overid`.
They also cover a no-intercept model, multiple endogenous variables,
measurement-unit changes, duplicate instruments, and an orthogonal first stage.
The [offline tests](../../tests/test_iv_inference.py) check rescaling, omitted
instruments, rank-deficient cluster tests, and JSON serialization.

## Core Implementation

[`IV2SLS`](../../src/stataflow/estimators/iv.py) and
[IV inference routines](../../src/stataflow/estimators/_iv_inference.py).
