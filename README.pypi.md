# StataFlow

StataFlow provides 14 Stata-compatible estimation commands for Python. Fit
linear and fixed-effects regressions, instrumental-variable models, binary and
count models, difference-in-differences designs, and regression discontinuity
models on pandas data frames. The commands run in Python. The project checks
documented combinations of commands and options against Stata 17.

## Fit a regression

Install StataFlow on Python 3.10 or newer.

```bash
python -m pip install StataFlow
```

Estimate the association between experience and wages with robust standard
errors. The result table reports the coefficients, standard errors, and
confidence intervals.

```python
import pandas as pd
from stataflow.compat.stata import regress

data = pd.DataFrame({
    "experience": [1, 2, 3, 4, 5, 6],
    "wage": [12.0, 14.5, 14.0, 18.0, 19.5, 21.0],
})
result = regress(data, y="wage", x=["experience"], vce="robust")
result.display()
```

Inspect the original estimation rows, compute average effects and serialize a result for downstream use.

```python
print(data.loc[result.sample.sample_mask])
print(result.margins().params)
payload = result.to_json()
```

## Upgrading from 1.4.0

Version 1.5.0 corrects sample selection for categorical variables, panel inference, IV diagnostics, treatment-effect aggregation and RD bandwidths. Refit affected analyses. Match coefficient names when comparing results, especially in IV models. Supported fitted results now expose predictions and marginal effects directly. [Migration notes](https://github.com/ZhenHaoFu810/StataFlow/blob/v1.5.0/CHANGELOG.md#150---2026-12-28)

For weighted `did_imputation`, the default now estimates a pooled effect. Specify `allhorizons=True` to estimate effects by period. [Weight and grouping rules](https://github.com/ZhenHaoFu810/StataFlow/blob/v1.5.0/docs/adr/ADR-0010-did-imputation-targets.md)

The runtime dependencies are NumPy, pandas and SciPy. With NumPy 2, use a compatible pandas build such as 2.3.3. [Installation troubleshooting](https://github.com/ZhenHaoFu810/StataFlow/blob/v1.5.0/docs/release/known-issues.md#installing-in-an-existing-environment)

Estimation runs without Stata. To reproduce the comparisons, use the [matching source checkout](https://github.com/ZhenHaoFu810/StataFlow/tree/v1.5.0) with its test data, Stata 17 and the required community packages.

## Validation

The 1.5.0 release passed 1,220 ordinary tests and 122 live Stata 17 cases. The [versioned validation report](https://github.com/ZhenHaoFu810/StataFlow/blob/v1.5.0/VALIDATION.md) lists the fields tested, the settings used to evaluate small tail probabilities and additional comparisons outside the target tolerance. [Benchmarks](https://github.com/ZhenHaoFu810/StataFlow/blob/v1.5.0/docs/validation/performance-1.5.0.md) include timing ranges and changes in peak memory allocations.

## Documentation

- [User guide](https://github.com/ZhenHaoFu810/StataFlow/blob/main/docs/USER_GUIDE.md)
- [Supported commands and options](https://github.com/ZhenHaoFu810/StataFlow/blob/main/docs/command-support-matrix/README.md)
- [Validation against Stata](https://github.com/ZhenHaoFu810/StataFlow/blob/main/VALIDATION.md)
- [Known limitations](https://github.com/ZhenHaoFu810/StataFlow/blob/main/docs/release/known-issues.md)

The StataFlow code is available under the [MIT License](https://github.com/ZhenHaoFu810/StataFlow/blob/main/LICENSE).
