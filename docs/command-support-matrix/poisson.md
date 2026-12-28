# Support Matrix: `poisson`

## Command Target

Poisson regression (MLE), aligned with Stata 17 `poisson`.

## Python Entry

```python
from stataflow.compat.stata import poisson

result = poisson(data, y="depvar", x=["x1", "x2"], vce="robust")
```

## Supported Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `data` | `pd.DataFrame` | Input data |
| `y` | `str` | Nonnegative response, with at least one positive value |
| `x` | `list[str]` | Independent variables |
| `vce` | `str` | `"ols"`, `"robust"`, `"cluster"` |
| `cluster` | `str` | Cluster variable (required when `vce="cluster"`) |
| `noconstant` | `bool` | Drop constant term |
| `eform` | `bool` | Report exponentiated coefficients |
| `irr` | `bool` | Alias for `eform` (matches Stata `irr`) |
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

Incidence-rate ratios (`irr=True` or `eform=True`) use exponentiated estimates and
confidence limits with delta-method standard errors. Factor reference rows
show 1 with missing inference. Tests, predictions and the stored covariance
still use the original coefficient scale. Check
`result.model.family_metadata["eform"]` to identify the display scale.

The solver starts at the log mean count when an intercept is present and
halves overshooting Newton steps. A separated design with no finite maximum
raises `RuntimeError`.

### Large, nearly equal counts

With a large common count and small differences between groups, subtracting
two rounded log likelihoods can change the likelihood-ratio test. StataFlow
computes the gain from the difference in deviances and evaluates the common
log-factorial term separately. [Independent numerical tests](../../tests/test_count_accuracy.py)
compare these quantities with 80-digit reference calculations for
two groups with counts ranging from about 1,000 to 10 trillion.

The extreme cases are outside the strict Stata comparison claim. In the
test centered at 100 billion counts, the reference likelihood-ratio
statistic is 3.8025278083 and the p-value is 0.0511752692. StataFlow
reproduces these values. The tested Stata 17 run reported a statistic of
3.7322998047. The ordinary-count comparisons below use live Stata output.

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
`result.predict(type="mu")`. Predictions on the fitted sample follow
the retained row order. With `newdata`, supply the expanded predictor columns
used to fit the model.

A fitted result also supports `margins()` while its model is in memory.
This example uses a binary or multilevel group `g` and a continuous predictor
`x`.

```python
result = poisson(data, y="depvar", x=["i.g##c.x"], vce="robust")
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

- `offset`, `exposure` (currently hard-rejected with `NotImplementedError`)
- `nonrtolerance`, `difficult`
- `from` (starting values)

## Explicitly Unsupported Parameters

`exposure` and `offset` are explicitly recognized but raise `NotImplementedError`. All other unsupported Stata `poisson` options are hard-rejected via `ValueError`.

## Alignment Evidence

The [live Stata 17 tests](../../tests/stata_validation/test_glm_inference.py)
compare synthetic data and ships accident counts. Model tests use the default
solver settings. For precise tail probabilities, the margins and weighted
comparisons use Stata `tolerance(1e-12) ltolerance(1e-13) nrtolerance(1e-13)`
and core Python `tol=1e-12`. Wrapper margins also use the default Python tolerance. The transformed table uses the same precise Stata
reference with the wrapper's default Python solver. The field comparisons
use relative tolerance `1e-6` and zero absolute tolerance.

Earlier validation cases include the following.

- Synthetic cases: Stata validation case `w3_poisson_basic`
- Real-data cases: Stata validation case `w3_poisson_real`
- Margins cases: Stata validation case `w5_margins_real_crime1`
- Validated by Stata 17 comparison for MLE with conventional, robust, and cluster-robust VCE

## Core Implementation

`src/stataflow/estimators/glm.py` (`Poisson`)
