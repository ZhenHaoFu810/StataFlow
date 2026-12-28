# Support Matrix: `ivreghdfe`

## Completeness Status

**Beta.** The wrapper supports 2SLS, two-step GMM, and LIML with categorical
fixed effects. Options include Fuller and k-class estimation, robust covariance,
one- or two-way clustering, and first-stage diagnostics. The [validation cases](#alignment-evidence)
below identify the combinations checked against Stata 17.

## Command Target

Two-stage least squares with high-dimensional fixed effects, aligned with Stata community command `ivreghdfe`.

## Python Entry

```python
from stataflow.compat.stata import ivreghdfe

result = ivreghdfe(
    data, y="depvar",
    x_exog=["x1"], x_endog=["x2"], instruments=["z1", "z2"],
    absorb=["firm_id", "year_id"], vce="cluster", cluster="industry", first=True,
)

print(result.fit.f_stat, result.fit.f_pvalue)
print(result.first_stage["x2"]["f_stat"], result.first_stage["x2"]["df_r"])
print(result.iv.weak_identification_label, result.iv.weak_identification_stat)
```

## Supported Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `data` | `pd.DataFrame` | Input data |
| `y` | `str` | Dependent variable |
| `x_exog` | `list[str]` | Exogenous regressors |
| `x_endog` | `list[str]` | Endogenous regressors |
| `instruments` | `list[str]` | Excluded instruments |
| `absorb` | `str \| list[str]` | Categorical variables to absorb (1+ supported) |
| `vce` | `str` | `"ols"`, `"robust"`, `"cluster"` (for 1-way clustering, an FE equal to or nested in the cluster writes off `df_a` like Stata) |
| `cluster` | `str \| list[str]` | Cluster variable(s); pass a list for 2-way cluster-robust VCE (required when `vce="cluster"`) |
| `noconstant` | `bool` | Suppress the intercept. Effective fixed effects still absorb every group level. |
| `keepsingletons` | `bool` | Retain singleton observations |
| `first` | `bool` | If `True`, compute and return first-stage diagnostics in `result.first_stage` |
| `estimator` | `str` | `"2sls"` (default), `"gmm2s"`, `"liml"` |
| `fuller` | `float` | Fuller adjustment for LIML (e.g. `fuller=1`); only valid with `estimator="liml"` |
| `kclass` | `float` | User-specified k-class parameter; only valid with `estimator="liml"` |
| `missing` | `str` | `"drop"` only |

## Supported Result Fields

The structural equation reports coefficients, standard errors, t-statistics,
p-values, confidence intervals, a joint F test, R², adjusted R², RMSE, and absorbed
degrees of freedom (`result.fit.df_a`). Fit statistics use the structural residuals
after absorbing fixed effects. With clustering, the finite-sample correction uses
the retained structural regressors and the absorbed degrees of freedom. The GMM
weighting matrix and overidentification statistic use unadjusted moments.

When every absorb variable has only one level, StataFlow retains its legacy
`ivreg2` intercept convention and adds a warning. Stata's `ivreghdfe, absorb(one)`
absorbs that intercept, so coefficient reporting, standard errors, and fit
statistics can differ in this special case.

When `estimator="liml"`, `result.liml_k` and `result.liml_lambda` contain the k-class parameter and the minimum eigenvalue.

### First stage and rank tests

With `first=True`, `result.first_stage[name]` holds the following diagnostics.
JSON exports preserve the rows in `result.iv.first_stage` with a `name` field.
- `r2` — first-stage R² on the within-transformed sample
- `partial_r2` — partial R-squared (after partialling out included exogenous)
- `shea_r2` — Shea partial R-squared (equals `partial_r2` for single endogenous variable)
- `f_stat` — F-statistic of excluded instruments
- `f_pvalue` — p-value of F-statistic
- `df` — numerator degrees of freedom (number of excluded instruments)
- `df_r` — denominator degrees of freedom, equal to the cluster count minus one for a one-way clustered model

The joint rank tests remain available without `first=True`. With multiple
endogenous variables, the weak-identification F tests the least identified
direction and generally differs from each equation's first-stage F.

| Field in `result.iv` | Conventional covariance | Robust or clustered covariance |
|---|---|---|
| `underidentification_stat` | Anderson canonical correlation LM | Kleibergen–Paap rk LM |
| `weak_identification_stat` | Cragg–Donald Wald F | Kleibergen–Paap rk Wald F |
| `overidentification_stat` | Sargan | Hansen J |

The underidentification test also exposes `underidentification_df` and
`underidentification_pvalue`. The corresponding short names are `idstat`,
`iddf`, `idp`, and `widstat` in `result.diagnostics`.

Stock and Yogo's (2005) maximal-size critical values apply to the Cragg–Donald
statistic under i.i.d. errors. StataFlow checks the 10% cutoff only for the
conventional model. The in-memory `sy_10pct`, `sy_15pct`, `sy_20pct`, and
`sy_25pct` attributes give reference values for one or two endogenous regressors
and up to ten excluded instruments. Entries outside this range and those for
Fuller-adjusted LIML are unavailable. The [lookup test](../../tests/stata_validation/test_iv_inference.py)
compares all 152 supported cutoffs with the tables used by `ivreg2`.

### Overidentification

For overidentified equations, `result.iv.overidentification_label`, `overidentification_stat`,
`overidentification_df`, and `overidentification_pvalue` identify and report the
test. Exactly identified equations have no test. The legacy `result.hansen_j`
and `result.hansen_j_df` GMM attributes mirror the numerical `e(j)` and `e(jdf)`
slots, including conventional Sargan results. Use the labeled fields in
`result.iv` for reporting and serialization.

### Rank and two-way clustering

The first-stage projection checks rank after scaling each column to unit length.
An unidentified projection raises `ValueError`. With two-way clustering, subtracting
the score covariance for the cluster intersection can yield an indefinite matrix.
The estimator preserves the community command's reported covariance, flags the
problem, and leaves inference unavailable for a coefficient with nonpositive
variance. Model and identification tests use positive independent restrictions.
The first-stage F needs the entire excluded-instrument block to be positive
definite. Overidentification requires a full-rank positive moment covariance.
If that condition fails, the J test is omitted and two-step GMM raises `ValueError`.

When one of two cluster dimensions has fewer than three groups, the existing
compatibility fallback emits a warning and uses the dimension with more groups.
Read the effective cluster from `result.model.cluster_var` and the original
request from `result.model.family_metadata["requested_cluster"]`. The effective
dimension determines the nesting correction. Check
`result.diagnostics.cluster_count` before interpreting those results.

## Factor Variable Support

The wrapper layer automatically expands Stata-style factor terms in `x_exog`, `x_endog`, and `instruments`:

- `c.x1`, `i.g`
- `ib2.g`, `b2.g` (explicit base level)
- `o2.g` (explicit omitted level)
- `c.x1#c.x2`, `c.x1##c.x2`
- `i.g1#i.g2`, `i.g1##i.g2`
- `i.g1#c.x1`, `i.g1##c.x1`
- `c.x1#i.g1`, `c.x1##i.g1` (mixed-order symmetry, equivalent to `i.g1#c.x1` / `i.g1##c.x1`)
- `x1#x2`, `x1##x2` (bare variables inside `#` / `##` are treated as continuous)
- `x1##i.g`, `i.g##x1` (mixed bare continuous and categorical)

`absorb` also accepts Stata-style space-separated strings (e.g., `absorb="firm year"`) in addition to Python lists.

Unsupported factor syntax (`ib.` without level, `o.` without level, `b.` without level, time-series operators) remain hard-rejected with `ValueError`.

## Postestimation

In-sample predictions are available on a fitted `IVAbsorbingOLS` or through
`result.predict()` from the wrapper. Passing `newdata` raises `NotImplementedError`.
JSON round trips retain the fit and diagnostics but omit the fitted model.

- `predict(type="xb")`
- `predict(type="xbd")`
- `predict(type="residuals")`
- `predict(type="d")`
- `predict(type="dresiduals")`
- `predict(type="stdp")` — standard error of the linear prediction; OLS, robust, and cluster VCE verified

## Planned Parameters

- `ffirst` compact first-stage diagnostics
- 3-way and higher multi-way clustering

## Explicitly Unsupported Parameters

Heterogeneous slopes inside `absorb`, `ffirst`, `partial`, and other known
unimplemented options raise `NotImplementedError`. Unknown options such as
`fstage`, `savefirst`, `savetf`, `pool`, and `dfadj` raise `ValueError`.

## Alignment Evidence

The [live IV tests](../../tests/stata_validation/test_iv_inference.py) compare
coefficient tables, covariance matrices, structural fit, `e(first)`, `e(idstat)`,
`e(widstat)`, and `e(j)` with Stata 17 and the community commands `ivreghdfe`
and `ranktest`. Synthetic designs include multiple endogenous regressors,
two-step GMM with three excluded instruments, and nested and non-nested clusters.
The [Card data](../../research/data/public/iv/card.csv) cover GMM and a
rank-deficient covariance matrix with three clusters and six slopes.

The synthetic two-effect panel checks robust, nested one-way cluster, and
two-way cluster estimates. Six additional designs check missing diagnostics,
the rank of the reported covariance, and two-step GMM failures when the moment
covariance is indefinite. The [offline tests](../../tests/test_iv_inference.py)
cover singletons, collinearity, predictions, rescaling, and JSON round trips.

### Earlier validation cases

| Area | Archived case IDs |
|---|---|
| Absorbed 2SLS and factor expansion | `w2_ivreghdfe_basic`, `w2_ivreghdfe_cluster`, `w2_ivreghdfe_real_panel`, `a2_factor_ivreghdfe_basic` |
| First stage and two-way clustering | `w7_ivreghdfe_first_basic`, `w7_ivreghdfe_2way_cluster` |
| GMM2S | `w10_gmm2s_overid`, `w10_gmm2s_cluster`, `w10_card_gmm2s` |
| LIML, Fuller and k-class | `w10_liml_weak`, `w10_fuller_adjust`, `w10_kclass_basic`, `w10_card_liml` |
| Weak identification and prediction | `w10_weakiv_test`, `w10_card_weakiv`, `w11_reghdfe_stdp` |

## Core Implementation

[`IVAbsorbingOLS`](../../src/stataflow/estimators/iv.py),
[IV inference routines](../../src/stataflow/estimators/_iv_inference.py), and
[Stock–Yogo cutoffs](../../src/stataflow/estimators/_stock_yogo.py).
