# Support matrix for `ppmlhdfe`

**Beta — categorical fixed effects.** StataFlow estimates Poisson
pseudo-maximum likelihood with one or more categorical fixed effects. At
each step of iteratively reweighted least squares (IRLS), it removes the
weighted group means from the working response and regressors. This avoids
allocating a dense matrix with one column per fixed-effect category.

## Fit a model

```python
from stataflow.compat.stata import ppmlhdfe

result = ppmlhdfe(
    data, y="trade", x=["distance", "tariff"],
    absorb="exporter importer", vce="cluster", cluster="pair_id",
)
print(result.summary())
fitted = result.predict("mu")
effects = result.margins()
```

The wrapper returns a `ResultSchema`. For the native estimator, use
`PPMLHDFE(data, y, x, absorb=...).fit()`. Both the in-memory result and the
fitted estimator support predictions and marginal effects.

## Supported parameters

| Wrapper parameter | Meaning |
|---|---|
| `data` | Input pandas DataFrame. |
| `y` | Nonnegative outcome column. Fractional outcomes and zeros are allowed. |
| `x` | List of regressors. The wrapper expands Stata-style factor terms. |
| `absorb` | Categorical fixed effects as a list of names or a space-separated string. |
| `vce` | `"robust"` (default) or `"cluster"`. The wrapper maps `"ols"` to robust inference like the Stata command. Native `PPMLHDFE.fit(vce="ols")` requests inverse Fisher information. |
| `cluster` | One column name or two distinct names for `vce="cluster"`. Each dimension must have at least two clusters in the estimation sample. |
| `pweight` | Probability-weight column. The native estimator calls this argument `weights`. |
| `offset` | Column entering the log mean with a coefficient of one. |
| `exposure` | Positive column entering as its logarithm. Use only one of `offset` and `exposure`. |
| `noconstant` | Python extension that hides the normalized constant. The fixed effects still span an intercept. |
| `maxiter` | Positive iteration limit, default 100. The native argument is `max_iter`. |
| `tolerance` | Positive convergence tolerance, default `1e-8`. The native argument is `tol`. |
| `eform` | Report incidence-rate ratios, delta-method standard errors and exponentiated confidence limits. |
| `separation` | `"fe"` (default, also selected by `None`) or `"none"`. |
| `missing` | Only `"drop"` is supported. |

The wrapper accepts `c.x`, `i.g`, explicit bases such as `ib2.g` and
`b2.g`, omitted levels such as `o2.g`, and interactions with `#` and `##`.
For example, `i.g##c.x` includes main effects and group-specific slopes.
Bare variables within interactions are continuous. An interaction in `x`
is different from a heterogeneous slope in `absorb`, which is unsupported.

## Sample selection and convergence

The fit excludes incomplete rows and zero probability weights before removing
singleton groups. With `separation="fe"`, a group containing only zero
outcomes is removed. Screening repeats because these removals can create
new singletons or zero groups in another dimension. The sample mask retains
the original row positions, including when the pandas index contains
duplicates.

The native constructor checks that `offset` and `exposure` are mutually
exclusive. Exposure positivity is checked during `fit()`, once the cluster,
factor, weight and other sample restrictions are known. A zero exposure in
a row already excluded for a missing cluster does not invalidate the fit.

The Python implementation handles fixed-effect separation only. Stata's
default command can also detect separation from combinations of regressors
using simplex and ReLU routines. A diverging log mean or an exhausted
iteration budget causes a Python estimation error. Check zero-only indicators
and the model specification before increasing `maxiter`.

### Large, nearly equal counts

PPMLHDFE and Poisson share a stable calculation of the log likelihood and
deviance. [Independent numerical tests](../../tests/test_count_accuracy.py)
check both estimators against 80-digit reference calculations for two groups,
including nearly equal counts as large as 10 trillion. The PPML test uses
one fixed-effect category so the exact fitted means are known.

These extreme cases are outside the strict Stata comparison claim. For this
design at 10 million, 1 billion and 100 billion counts, the tested Stata 17
`ppmlhdfe` 2.3.3 run returned `r(430)` with tight convergence settings.
At 1 trillion it reported zero deviance where the reference value was
approximately `7.21115e-9`. The separate validation cases below use live
Stata estimates on ordinary count panels.

## Inference and output

- The estimator reports coefficients, standard errors, z-statistics,
  two-sided p-values, confidence intervals, log pseudolikelihood, deviance,
  pseudo R-squared and absorbed degrees of freedom. `fit.rank` counts
  estimable slopes, as in Stata's `e(rank)`. Clustered fits leave
  `fit.df_resid` missing to follow `e(df_r)`.
- Two-way clustering combines the two cluster dimensions and subtracts their
  intersection. If the covariance is indefinite, the estimator truncates
  negative eigenvalues of the full standardized covariance matrix before
  rescaling. A singular slope covariance makes the joint Wald test
  unavailable. Diagnostics record these cases.
- With `eform=True`, the reported covariance follows the transformed table.
  The z-tests, p-values, predictions and marginal effects retain the fitted
  model's log-coefficient scale.

## Predictions and marginal effects

`result.predict(type)` returns one value per retained row, in input order.
Use `data.loc[result.sample.sample_mask]` to align these values with the
original observations.

| Prediction | Value |
|---|---|
| `"xb"` | Reported linear predictor including offset or log exposure and excluding absorbed effects. |
| `"mu"` | Fitted conditional mean including absorbed effects and the offset. |
| `"residuals"` | Outcome minus the fitted mean. |
| `"pearson"` | Response residual divided by the square root of the fitted mean. |
| `"working"` | Response residual divided by the fitted mean. |
| `"deviance"` | Nonnegative contribution to deviance before applying probability weights. |

`result.margins("dydx")` averages effects over the estimation sample with
the fitted fixed effects and offsets held at their observation-specific
values. Probability weights apply to both effects and gradients. For example,
`i.g##c.x` yields discrete changes relative to the base category and the
derivative with respect to `x`.

`result.margins("atmeans")` evaluates the regressors at their weighted
means. With varying fixed effects and no offset or exposure, the tested
Stata command uses the first observation's fixed effect, so reordering
observations changes its answer. Python raises `NotImplementedError` for
that combination. Average marginal effects remain available.

The estimator does not support out-of-sample prediction, `stdp`, Anscombe
residuals, analytic weights, more than two cluster dimensions or absorbed
slopes. Unknown options raise `ValueError`. Interactions without their
required main effects are unsupported for marginal effects.

## Validation

[Field-level comparisons](../../tests/stata_validation/test_ppml_inference.py)
use Stata 17 with `ppmlhdfe` 2.3.3 on synthetic panels, the public ships
accident data and California county counts. They check sample membership,
coefficient tables, covariance, fit statistics, row-level predictions,
residuals and marginal effects. The tests use precise inner projections and
additional final IRLS passes in Stata so saved fixed effects have converged.
The relative error limit is `1e-6` with zero absolute tolerance.

[Python tests](../../tests/test_ppml_inference.py) cover high-cardinality
panels, weight and outcome rescaling, separation, unsupported configurations,
refitting, and independent numerical derivatives for marginal-effect standard
errors. The core implementation is in
[ppmlhdfe.py](../../src/stataflow/estimators/ppmlhdfe.py).
