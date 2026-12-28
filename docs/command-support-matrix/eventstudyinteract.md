# Support Matrix: `eventstudyinteract`

## Completeness Status

**Beta** — the Sun-Abraham interaction-weighted event-study estimator with auto dummy generation is implemented and verified, but `window`, `minn`, and full output/reporting options are missing.

## Command Target

Sun & Abraham interaction-weighted event-study estimator, aligned with Stata community command `eventstudyinteract`.

## Python Entry

```python
from stataflow.compat.stata import eventstudyinteract

# Auto-generation mode (command-semantic interface)
result = eventstudyinteract(
    data, y="y", time="year", first_treat="first_treat",
    horizons=[-3, -2, -1, 0, 1, 2, 3], omit=-1,
    cohort="first_treat", control_cohort="never_treat",
    absorb=["unit_id", "year"], cluster="unit_id"
)

# Legacy mode with pre-generated dummies
result = eventstudyinteract(
    data, y="y", event_dummies=["dm3", "dm2", "d0", "dp1", "dp2"],
    cohort="first_treat", control_cohort="never_treat",
    absorb=["unit_id", "year"], cluster="unit_id"
)
```

## Supported Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `data` | `pd.DataFrame` | Input data |
| `y` | `str` | Dependent variable |
| `event_dummies` | `list[str]` | Pre-generated relative-time dummy variables (legacy mode) |
| `time` | `str` | Time identifier (auto-generation mode) |
| `first_treat` | `str` | First treatment period variable (auto-generation mode) |
| `horizons` | `list[int]` | Relative-time horizons to include (auto-generation mode) |
| `omit` | `int` | Omitted reference horizon (auto-generation mode) |
| `cohort` | `str` | Cohort variable (first treatment period) |
| `control_cohort` | `str` | Binary indicator for control cohort |
| `absorb` | `list[str]` | Fixed-effect variables to absorb |
| `vce` | `str` or `None` | Defaults to `"cluster"` when `cluster` is supplied and `"ols"` otherwise. |
| `cluster` | `str` | Cluster variable, required with `vce="cluster"`. A conflict with `vce="ols"` raises an error. |
| `covariates` | `list[str]` | Additional numeric controls for the cohort-interaction regression |
| `aweight` | `str` | Analytic weight column. Zero and missing weights are excluded. |

With automatic generation, times outside the requested range are binned into the nearest endpoint. Choose a reference period using `omit`. Pre-generated `event_dummies` cannot be combined with `time`, `first_treat`, `horizons` or `omit`.

Set `control_cohort` to 1 for controls and 0 for treated cohorts. A control can have a missing treatment date. Zero and negative treatment dates are valid on the treated rows. The model requires two categorical effects and independent event indicators with treated observations. Inspect `result.diagnostics.warnings` for any period omitted after absorption.

## Supported Result Fields

Each event row reports an interaction-weighted estimate, standard error, t statistic, p-value and interval. `result.variance` contains the joint covariance of the estimates, including uncertainty in the cohort weights. The underlying regression determines `fit.df_model`, `fit.df_a`, `fit.df_resid`, `fit.rank`, R-squared, RMSE and the model F test. That test concerns the cohort interactions and controls. For example, 12 clusters supply at most 11 denominator degrees of freedom.

## Planned Parameters

- `window` (event horizon window)
- `minn` (minimum cohort share)
- `cohort` share reporting

## Explicitly Unsupported Parameters

`window`, `minn`, `save`, `replace`, `graph`, and all other eventstudyinteract-specific options are hard-rejected via `ValueError`.

## Alignment Evidence


The [public event-study comparisons](../../tests/stata_validation/test_event_inference.py) use synthetic and EZUNEM panels. They compare all six inference fields for each event, every covariance entry and the underlying regression statistics. Options include conventional and clustered inference, analytic weights and a control variable. The [sample tests](../../tests/test_event_inference.py) check treatment at zero, negative dates, repeated indexes, invalid indicators and the cluster shorthand.

## Core Implementation

`src/stataflow/estimators/eventstudyinteract.py`
