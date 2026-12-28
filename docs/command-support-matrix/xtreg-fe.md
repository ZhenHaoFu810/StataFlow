# Support Matrix: `xtreg, fe`

## Command Target

Fixed-effects (within) panel regression, aligned with Stata 17 `xtreg, fe`.

## Python Entry

```python
from stataflow.compat.stata import xtreg_fe

result = xtreg_fe(data, y="depvar", x=["x1", "x2"], fe="id")
```

## Supported Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `data` | `pd.DataFrame` | Input data |
| `y` | `str` | Dependent variable |
| `x` | `list[str]` | Independent variables |
| `fe` | `str` | Entity identifier |
| `vce` | `str` | `"ols"`, `"robust"`, `"cluster"` (`robust` is panel-robust: the same sandwich as `cluster(fe)` in Stata 17) |
| `cluster` | `str` | Required for `vce="cluster"`. Each panel must be nested within one cluster on the fitted sample. |
| `level` | numeric | Confidence percentage, 10 through 99.99 with up to two decimal places (default 95). [Option details](../adr/ADR-0008-command-option-validation.md) |
| `missing` | `str` | `"drop"` only |

## Supported Result Fields

Coefficients, standard errors, t-statistics, p-values, confidence intervals, within R-squared, adjusted R-squared, RMSE, F-statistic.

A cluster-robust model can store a different `fit.df_model` and `fit.model_df_num`. The latter is the numerator degrees of freedom of the reported joint test. A singular restriction covariance leaves the F test unavailable. Stata's default margins after `xtreg, fe` use normal inference.

## Prediction

| Type | Value on the estimation sample |
|---|---|
| `xb` | Linear part, including the reported average intercept |
| `u` | Individual panel effect |
| `xbu` | Fitted value including the panel effect |
| `e` | Within-panel residual, whose sum of squares equals `fit.rss` |
| `ue` or `residuals` | Composite error, equal to the response minus `xb` |

For new rows use `xb`, or `ue` when outcomes are supplied. The other prediction types require the fitted panel.

## Planned Parameters

- Weights (`aweight`, `fweight`, `pweight`)
- `nonest` (nonestimable handling)
- `dfadj`

## Explicitly Unsupported Parameters

All other Stata options are hard-rejected via `ValueError`.

## Alignment Evidence


The [panel inference tests](../../tests/stata_validation/test_panel_inference.py) compare the complete covariance, model tests, sample flags and predictions on unbalanced synthetic and Grunfeld panels. [Rank tests](../../tests/stata_validation/test_panel_rank.py) cover conventional inference, small cluster counts and scaled variables.

## Core Implementation

`src/stataflow/estimators/fe.py`
