# StataFlow

**Stata-aligned econometrics for Python, with field-level validation across the documented support surface.**

[简体中文](README.zh-CN.md)

[![CI](https://github.com/ZhenHaoFu810/StataFlow/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ZhenHaoFu810/StataFlow/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/stataflow.svg)](https://pypi.org/project/StataFlow/)
[![Downloads](https://static.pepy.tech/badge/stataflow)](https://pepy.tech/projects/stataflow?timeRange=threeMonths&category=version&includeCIDownloads=true&granularity=weekly&viewType=line&versions=Total%2C1.*%2C0.*)
[![Python 3.10-3.14](https://img.shields.io/badge/Python-3.10--3.14-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![License](https://img.shields.io/pypi/l/stataflow.svg)](LICENSE)
[![Typing](https://img.shields.io/pypi/types/stataflow.svg)](https://pypi.org/project/StataFlow/)
[![Stata validation](https://img.shields.io/badge/Stata_validation-documented_support_surface-1f6f5f.svg)](VALIDATION.md)

[Installation](#installation) · [Quick Start](#quick-start) · [Validation](#validation) · [Documentation](#documentation) · [Contributing](CONTRIBUTING.md)

## Why StataFlow

StataFlow lets researchers fit models in Python with familiar Stata commands and inspect coefficients, standard errors, and the rows used for estimation. Its 14 estimation commands are checked against Stata 17 on documented combinations of options using synthetic and public datasets.

## Features

- **14 estimation commands in Python**: `regress`, `xtreg_fe`, `areg`, `reghdfe`, `ivregress_2sls`, `ivreghdfe`, `logit`, `probit`, `poisson`, `ppmlhdfe`, `did_imputation`, `eventstudyinteract`, `csdid`, and `rdrobust`. The exported `rdplot` companion is a helper and is not counted as an estimation command.
- **Two API layers**: a Stata-compatible command layer (`stataflow.compat.stata`) and a Python-native estimator layer (`stataflow.estimators`).
- **Command-aware Stata-style output**: `result.display()` prints a complete,
  adaptive result table with the statistics and diagnostics relevant to each
  command; notebooks receive the same content as escaped HTML.
- **High-dimensional fixed effects**: MAP absorption for large FE designs, multi-FE workflows, singleton handling, individual slopes, and cluster-aware VCE paths.
- **Instrumental variables**: 2SLS, GMM2S, LIML, Fuller/k-class, first-stage diagnostics, weak-instrument tests, and overidentification tests.
- **Binary, count, and PPML models**: Logit, Probit, Poisson, and PPML-HDFE with robust and clustered covariance estimators.
- **Causal inference**: BJS DID imputation, Sun-Abraham event-study interactions, Callaway-Sant'Anna DID, and sharp/fuzzy regression discontinuity.
- **Stata-compatible syntax subsets**: factor variables, command-specific analytic-weight support, multiple fixed effects, common VCE choices, and hard rejection of unsupported parameters.
- **Validation-first development**: public commands have field-level Stata validation across the documented support surface.

## Installation

StataFlow requires Python 3.10 or later. Models run in Python without a Stata license. Install the latest stable release from PyPI with pip.

```bash
python -m pip install StataFlow
```

To run the examples and tests for 1.4.0, install the 1.4.0 source checkout from the directory containing `pyproject.toml`.

```bash
python -m pip install -e ".[dev]"
```

**Upgrading from 1.3.1.** In 1.4.0, `did_imputation` requires 30 effective treated observations per effect by default. With equal weights this is the number of imputable treated observations. With unequal weights a few large weights can reduce the effective sample below 30 even when there are more than 30 rows. Set `minn=0` to disable this filter or specify a positive integer to set your own minimum. Updated standard errors and covariances still apply. PPML sample selection and BJS intervals with unit-specific slopes have also changed. [1.4.0 changes](CHANGELOG.md#140---2026-12-02) · [Effective-sample rule](docs/adr/ADR-0007-did-imputation-effective-sample.md)

## Quick Start

### Stata-Compatible API

This regression estimates the association between experience and wages using six observations and robust standard errors.

```python
import pandas as pd
from stataflow.compat.stata import regress

df = pd.DataFrame({
    "experience": [1, 2, 3, 4, 5, 6],
    "wage": [12.0, 14.5, 14.0, 18.0, 19.5, 21.0],
})
result = regress(df, y="wage", x=["experience"], vce="robust")
result.display()
```

For high-dimensional fixed effects with clustered errors, run `python examples/demo_reghdfe.py` from a source checkout. Other examples cover instrumental variables, binary and count outcomes, DID, and RD. [Runnable examples](examples/README.md)

### Native Python API

The native API returns the same regression result and lets you retain the fitted estimator.

```python
from stataflow import OLS

model = OLS(data=df, y="wage", x=["experience"])
result = model.fit(vce="robust")
```

### Working with Results

```python
result.display()                         # Full output with 95% CI
result.display(detail="compact")        # Header, coefficients, core fit
result.display(show_ci=False)           # Hide confidence intervals
text = result.summary(width=100)        # Return the same table as text
html = result.to_html()                 # Escaped HTML for reports/notebooks
```

## Supported Models

| Family | Available via | Estimators and VCE |
|--------|---------------|--------------------|
| Linear | `regress`, `areg`, `xtreg_fe`, `reghdfe` | OLS with `ols`, `robust` (HC1), and command-specific clustering; `reghdfe` also supports `dkraay` panel HAC |
| IV | `ivregress_2sls`, `ivreghdfe` | 2SLS, GMM2S, LIML, Fuller/k-class, first-stage diagnostics, weak-IV tests |
| Binary / Count | `logit`, `probit`, `poisson` | MLE with `ols`, `robust`, and `cluster` VCE |
| PPML + HDFE | `ppmlhdfe` | IRLS with fixed effects, offset/exposure, separation checks, `eform`, and common prediction types |
| DID | `did_imputation`, `csdid`, `eventstudyinteract` | BJS imputation, Callaway-Sant'Anna, and Sun-Abraham IW estimators |
| RD | `rdrobust` | Sharp/fuzzy RD, MSE/CER bandwidth selectors, covariates, weights, mass points, and cluster/nncluster VCE |

See the [Command Support Matrix](docs/command-support-matrix/README.md) and [Known Issues](docs/release/known-issues.md) for exact support boundaries.

## Validation

The 1.4.0 checks on 2026-12-02 passed **559/559** ordinary tests and **20/20** live Stata 17 cases across all 14 estimation commands. All nine examples ran on Windows with Python 3.11.7. The validation report also records how Stata solver settings affect near-zero interval endpoints on EZUNEM. [Validation methods, precision limits and reproduction steps](VALIDATION.md)

The table below preserves the July 2026 release snapshot of coefficient and standard-error comparisons.

Relative deviation is `|Python - Stata| / max(|Stata|, 1e-15)`.

| Family | Covered commands | Stata 17 comparisons | Max coefficient deviation | Max SE deviation |
|---|---|---:|---:|---:|
| Linear / FE | `regress`, `areg`, `xtreg_fe`, `reghdfe` | 18/18 | 2.48e-7 | 2.25e-7 |
| IV | `ivregress_2sls`, `ivreghdfe` | 5/5 | 1.16e-8 | 3.74e-8 |
| Binary / count | `logit`, `probit`, `poisson`, `ppmlhdfe` | 12/12 | 1.33e-7 | 8.42e-8 |
| DID | `did_imputation`, `csdid`, `eventstudyinteract` | 2/2 + 1 functional check | 8.13e-8 | 5.13e-8 |
| RD | `rdrobust` | 3/3 | 9.23e-8 | 2.96e-8 |
| **Total** | **14 public estimation commands** | **40/40** | **2.48e-7** | **2.25e-7** |

The July 2026 release recorded `856 passed, 12 skipped` in local Stata checks
and `10/10` in the public suite. The historical values above are stored in
[`evidence-summary.json`](research/results/validation/evidence-summary.json).
The maxima above apply only to the July 2026 release snapshot. Documented
numerical differences and paths outside this aggregate scope are listed in
[Known Issues](docs/release/known-issues.md).

## Documentation

- [User Guide](docs/USER_GUIDE.md) ([中文](docs/USER_GUIDE.zh-CN.md))
- [Cookbook](docs/cookbook.md) ([中文](docs/cookbook.zh-CN.md))
- [Examples](examples/) — nine deterministic demo scripts covering all 14 public commands; no network or local Stata required
- [Validation Evidence (JSON)](research/results/validation/evidence-summary.json)
- [Validation Evidence (readable)](research/results/validation/evidence-summary.md)
- [Changelog](CHANGELOG.md)

## Running Tests

```bash
# Unit and integration tests
python -m pytest tests/ -v --ignore=tests/stata_validation

# Reproducible Stata validation cases (require local Stata 17)
python -m pytest tests/stata_validation/ -v -s
```

## Community

- [Contributing Guide](CONTRIBUTING.md) — development workflow, testing requirements, and PR checks
- [Security Policy](SECURITY.md) — supported versions and private vulnerability reporting
- [Code of Conduct](CODE_OF_CONDUCT.md)

## Project Growth

<p align="center">
  <a href="https://www.star-history.com/#ZhenHaoFu810/StataFlow&Date">
    <img src="docs/assets/star-history-2026-10-09.png" alt="StataFlow GitHub star history through October 2026" width="720">
  </a>
</p>

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.
