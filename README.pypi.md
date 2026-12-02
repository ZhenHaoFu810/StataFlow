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

## Upgrading from 1.3.1

In 1.4.0, `did_imputation` requires 30 effective treated observations per
effect by default, including when all observations have equal weight. Pass
`minn=0` to disable this filter for small groups. Corrected standard errors and
covariances apply at every threshold. [Migration notes](https://github.com/ZhenHaoFu810/StataFlow/blob/main/CHANGELOG.md#140---2026-12-02)

## Documentation

- [User guide](https://github.com/ZhenHaoFu810/StataFlow/blob/main/docs/USER_GUIDE.md)
- [Supported commands and options](https://github.com/ZhenHaoFu810/StataFlow/blob/main/docs/command-support-matrix/README.md)
- [Validation against Stata](https://github.com/ZhenHaoFu810/StataFlow/blob/main/VALIDATION.md)
- [Known limitations](https://github.com/ZhenHaoFu810/StataFlow/blob/main/docs/release/known-issues.md)

The StataFlow code is available under the [MIT License](https://github.com/ZhenHaoFu810/StataFlow/blob/main/LICENSE).
