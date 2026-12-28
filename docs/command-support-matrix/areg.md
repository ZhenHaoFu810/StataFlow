# Support Matrix: `areg`

## Command Target

Linear regression with a single absorbed fixed effect, aligned with Stata 17 `areg`.

## Python Entry

```python
from stataflow.compat.stata import areg

result = areg(data, y="depvar", x=["x1", "x2"], absorb="firm_id")
```

## Supported Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `data` | `pd.DataFrame` | Input data |
| `y` | `str` | Dependent variable |
| `x` | `list[str]` | Independent variables |
| `absorb` | `str` | Single categorical variable to absorb |
| `vce` | `str` | `"ols"`, `"robust"`, `"cluster"` (cluster uses \(k_{\mathrm{eff}}=k_x+1_{\mathrm{const}}+\mathrm{df\_a}\); nested absorb keeps `df_a`) |
| `cluster` | `str` | Cluster variable (required when `vce="cluster"`) |
| `level` | numeric | Confidence percentage, 10 through 99.99 with up to two decimal places (default 95). [Option details](../adr/ADR-0008-command-option-validation.md) |
| `aweight` | column or vector | Positive analytic weights normalized after screening. Zero and missing weights are excluded. |
| `missing` | `str` | `"drop"` only |

## Supported Result Fields

Coefficients, standard errors, t-statistics, p-values, confidence intervals, R-squared, adjusted R-squared, RMSE, F-statistic, absorbed degrees of freedom.

## Factor Variable Support

The wrapper layer automatically expands Stata-style factor terms in `x`:

- `c.x1`, `i.g`
- `c.x1#c.x2`, `c.x1##c.x2`
- `i.g1#i.g2`, `i.g1##i.g2`
- `i.g1#c.x1`, `i.g1##c.x1`

Unsupported factor syntax (`ib#.`, `o.`, `b.` without level, time-series operators) remain hard-rejected with `ValueError`.

## Planned Parameters

- `absorb` with multiple variables (use `reghdfe` for multi-way)
- `generate` (save residuals)

## Explicitly Unsupported Parameters

All other Stata options are hard-rejected via `ValueError`.

## Alignment Evidence


The [panel cases](../../tests/stata_validation/test_panel_inference.py) compare sample membership and factor coefficients with Stata 17 on synthetic and Grunfeld data. They also check weighted marginal effects with interactions. The [built-in cases](../../tests/stata_validation/test_builtin_commands.py) include clustered standard errors. The model retains absorbed rank in its cluster adjustment, including when absorption is nested within the cluster.

## Core Implementation

`src/stataflow/estimators/absorbing_ols.py` (single-absorb path)
