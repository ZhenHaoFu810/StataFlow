# Support Matrix: `reghdfe`

## Completeness Status

**Beta**. Linear models can absorb categorical effects, group-specific slopes or both. Large categorical panels can use weighted alternating projections. The default solver also handles smaller designs with explicit dummies.

## Command Target

High-dimensional fixed-effects regression, aligned with Stata community command `reghdfe`.

## Python Entry

```python
from stataflow.compat.stata import reghdfe

result = reghdfe(
    data, y="depvar", x=["x1", "x2"],
    absorb=["firm_id", "year_id"], vce="cluster", cluster="industry"
)
```

## Supported Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `data` | `pd.DataFrame` | Input data |
| `y` | `str` | Dependent variable |
| `x` | `list[str]` | Independent variables |
| `absorb` | `str \| list \| tuple` | Specify one or more groups. `[("firm_id", "time_trend")]` includes the group intercept (`firm_id##c.time_trend`). `[("firm_id", ["x1", "x2"], False), "year"]` absorbs two firm slopes and year effects (`firm_id#c.(x1 x2) year`). A nested tuple or list accepts a group name, optional nonempty slope names and an optional boolean intercept flag. Strings such as `"False"` and extra fields raise `ValueError`. |
| `vce` | `str` | `"ols"`, `"robust"`, `"cluster"`, `"dkraay"` (Driscoll-Kraay panel HAC with Bartlett kernel). Use `"dkraay_<bw>"` for custom bandwidth (e.g. `"dkraay_5"`). |
| `cluster` | `str \| list[str]` | Cluster variable(s); pass a list for 2-way cluster-robust VCE (required when `vce="cluster"`) |
| `technique` | `str` | `"auto"`, `"map"` (categorical only) or `"lsdv"` (explicit dummies) |
| `aweight` | `str` | Analytic weight column. Zero and missing weights are excluded before recursive singleton removal. |
| `timevar` | `str` | Required only for Driscoll–Kraay inference. Both `"dkraay 3"` and `"dkraay_3"` mean bandwidth three, with two lags. |
| `keepsingletons` | `bool` | If `True`, do not drop singleton observations (default `False`) |
| `noconstant` | `bool` | If `True`, omit the constant term (default `False`) |
| `savefe` | `bool` | If `True`, return fixed-effect alpha estimates in `result.fixed_effects` (default `False`). Incompatible with `technique="map"` and `vce="dkraay"` (which forces MAP). |
| `missing` | `str` | `"drop"` only |

## Supported Result Fields

Coefficients, standard errors, t-statistics, p-values, confidence intervals, R-squared, adjusted R-squared, RMSE, F-statistic, absorbed degrees of freedom (`df_a`).

## Factor Variable Support

The wrapper layer automatically expands Stata-style factor terms in `x`:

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

## Predict Post-estimation

`AbsorbingOLS.predict()` supports the following `type` values (mapped from `reghdfe_p.ado`):

- `"xb"` — linear prediction from reported coefficients (excludes FE dummies)
- `"xbd"` — full prediction including absorbed FE contributions
- `"d"` — sum of fixed-effects contributions (`xbd - xb`)
- `"residuals"` — `y - xbd`
- `"dresiduals"` — `y - xb`

- `stdp` — standard error of the linear prediction (`sqrt(diag(X_reported @ cov_reported @ X_reported.T))`); OLS, robust, and cluster VCE verified

`estat_summarize` is available via `stataflow.postestimation.estat_summarize()`.

## Choosing a specification

- `absorb="firm#c.time"` gives each firm a time slope. The model reports no intercept when none of the absorbed terms supplies one. Use `"firm##c.time"` to add firm intercepts.
- With group intercepts the solver removes each group’s location before checking the rank of its slopes. For example, quadratic trends give the same fit with years 0–3 or 2000–2003. Avoid redundant trends. The community degrees-of-freedom rule can charge separately for proportional columns even when they span the same direction.
- With two categorical effects, the model counts connected components in the bipartite graph of observed levels. Additional effects use the pairwise redundancy rule. A nested effect is treated separately in the cluster adjustment.
- A fitted result returns residuals and fitted values on the original scale. With categorical effects and a reported intercept, `savefe=True` centers each effect over the estimation sample using the specified weights. Sum the mapped effects to recover `predict("d")`. Group slope coefficients are excluded from this export.
- In a saturated model with zero residual degrees of freedom the adjusted R-squared and coefficient inference are missing. Clustered fits without any residual variation from the design are rejected.

## Planned Parameters

- `group` / `individual` FE absorption
- Partialing-out diagnostics (F-statistics for absorbed FEs)
- 3-way and higher multi-way clustering

## Explicitly Unsupported Parameters

`vce(bootstrap)`, `vce(jackknife)`, `mmap`, `fast`, `compress`, `verbose`, and all other reghdfe-specific options not listed above are hard-rejected via `ValueError`.

## Alignment Evidence

The [panel comparisons](../../tests/stata_validation/test_panel_inference.py) check weighted and clustered inference, disconnected panels, time-cluster redundancy, complete covariance, model F and prediction errors on synthetic and Grunfeld data. The [rank cases](../../tests/stata_validation/test_panel_rank.py) include small cluster counts and omitted intercepts. The [slope comparisons](../../tests/stata_validation/test_slope_absorption.py) check pure slopes, joint intercepts and slopes, multiple slopes and groups lacking variation. The [solver checks](../../tests/test_panel_consistency.py) additionally verify weighted identities and parity between MAP and LSDV.

## Core Implementation

`src/stataflow/estimators/absorbing_ols.py`
