# Support Matrix: `logit`

## Command Target

Logistic regression (MLE), aligned with Stata 17 `logit`.

## Python Entry

```python
from stataflow.compat.stata import logit

result = logit(data, y="depvar", x=["x1", "x2"], vce="robust")
```

## Supported Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `data` | `pd.DataFrame` | Input data |
| `y` | `str` | Dependent variable (binary 0/1) |
| `x` | `list[str]` | Independent variables |
| `vce` | `str` | `"ols"`, `"robust"`, `"cluster"` |
| `cluster` | `str` | Cluster variable (required when `vce="cluster"`) |
| `noconstant` | `bool` | Drop constant term |
| `or_` | `bool` | Report odds ratios (Stata `or`) |
| `missing` | `str` | `"drop"` only |

## Supported Result Fields

Coefficient rows include estimates, standard errors, z statistics, two-sided
p-values and confidence limits. The fit records the log likelihood, convergence
status and iteration count. It also records deviance.

| Fit | Joint test | McFadden pseudo R-squared |
|-----|------------|----------------------------|
| Intercept and default VCE | Likelihood-ratio chi-squared | Reported |
| Intercept and robust or clustered VCE | Wald chi-squared | Reported |
| `noconstant=True` with any VCE | Wald chi-squared | Unavailable |

`fit.model_test` identifies the statistic. A rank-deficient sandwich covariance
leaves the joint Wald statistic and its p-value unavailable. The result reports
the rank and a diagnostic warning.

Odds ratios (`or_=True`) use exponentiated estimates and
confidence limits with delta-method standard errors. Factor reference rows
show 1 with missing inference. Tests, predictions and the stored covariance
still use the original coefficient scale. Check
`result.model.family_metadata["eform"]` to identify the display scale.

The estimation sample must contain both 0 and 1. Complete and quasi-complete
separation raise `RuntimeError`. Automatic removal of perfectly predicted
groups is outside this wrapper's scope.

## Factor Variable Support

The wrapper expands these forms in `x`.

- `c.x1`, `i.g`
- `ib2.g`, `b2.g` (explicit base level)
- `o2.g` (explicit omitted level)
- `c.x1#c.x2`, `c.x1##c.x2`
- `i.g1#i.g2`, `i.g1##i.g2`
- `i.g1#c.x1`, `i.g1##c.x1`

Unsupported factor syntax (`ib.` without level, `o.` without level, `b.` without level, time-series operators) remain hard-rejected with `ValueError`.

## Postestimation

A fitted wrapper result supports `result.predict(type="xb")` and
`result.predict(type="pr")`. Predictions on the fitted sample follow
the retained row order. With `newdata`, supply the expanded predictor columns
used to fit the model.

A fitted result also supports `margins()` while its model is in memory.
This example uses a binary or multilevel group `g` and a continuous predictor
`x`.

```python
result = logit(data, y="depvar", x=["i.g##c.x"], vce="robust")
average = result.margins(type="dydx")
at_means = result.margins(type="atmeans")
```

Each factor level is compared with the same base. The continuous derivative
includes its interaction terms. Two-way interactions require both main
effects. At means, interaction columns are recomputed from the means of
the main effects. Standard errors use the full delta-method gradient.

The core `weights=` argument accepts positive prior weights and normalizes
them to sum to the number of retained observations. The wrapper rejects
`aweight=`. The validation uses Stata importance weights rescaled after
sample selection.

## Planned Parameters

- `offset`, `exposure`
- `asis` (perfect prediction handling)
- `nonrtolerance`, `difficult`
- `from` (starting values)

## Explicitly Unsupported Parameters

The wrapper rejects `eform` and other unsupported options with `ValueError`.

## Alignment Evidence

The [live Stata 17 tests](../../tests/stata_validation/test_glm_inference.py)
compare synthetic data and Mroz labor participation. Model tests use the default
solver settings. For precise tail probabilities, the margins and weighted
comparisons use Stata `tolerance(1e-12) ltolerance(1e-13) nrtolerance(1e-13)`
and core Python `tol=1e-12`. Wrapper margins also use the default Python tolerance. The transformed table uses the same precise Stata
reference with the wrapper's default Python solver. The field comparisons
use relative tolerance `1e-6` and zero absolute tolerance.

Earlier validation cases include the following.

- Synthetic cases: Stata validation case `w3_logit_basic`
- Real-data cases: Stata validation case `w3_logit_real`
- Factor-syntax cases: Stata validation case `a2_factor_logit_basic` — `logit y_bin c.x1##c.x2`; Stata validation case `a2_factor_logit_base` — `logit y_bin ib2.g##c.x1`
- Margins cases: Stata validation case `w5_margins_logit_basic`, Stata validation case `w5_margins_real_mroz`
- Validated by Stata 17 comparison for MLE with conventional, robust, and cluster-robust VCE

## Core Implementation

`src/stataflow/estimators/glm.py` (`Logit`)
