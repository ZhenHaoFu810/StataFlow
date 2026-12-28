# StataFlow

**Estimate models in Python with familiar Stata commands. Inspect the sample, covariance and uncertainty behind each result.**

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

## What changed in 1.5.0

Refit earlier analyses that use missing categorical variables, grouped slopes, clustered inference, instrumental variables, DID or RD bandwidth selection. Corrections can change which observations enter the fit, coefficient signs and statistical significance. [Migration notes](CHANGELOG.md#150---2026-12-28) · [Statistical decisions](docs/adr/ADR-0009-estimation-and-results.md)

- Inspect original sample positions, labeled coefficient rows, full covariance matrices and model-specific diagnostics.
- Fit large categorical fixed-effect models with weighted alternating projections. [Compare ten workloads with 1.4.0](docs/validation/performance-1.5.0.md).
- Ask a supported fitted result for predictions or marginal effects. Missing numerical inference is exported as JSON null.
- Reproduce field comparisons on seeded designs and public datasets. Check [known limits](docs/release/known-issues.md) for numerical differences and unsupported options.

## Installation

StataFlow requires Python 3.10 or later. Models run in Python without a Stata license. Install the latest stable release from PyPI with pip.

```bash
python -m pip install StataFlow
```

The runtime dependencies are NumPy, pandas and SciPy. In an existing environment with NumPy 2, use a compatible pandas build such as 2.3.3. See [installation troubleshooting](docs/release/known-issues.md#installing-in-an-existing-environment).

For the complete examples and validation data, clone the matching release tag and install from the directory containing `pyproject.toml`.

```bash
python -m pip install -e ".[dev]"
```

**Weighted DID migration.** `did_imputation` now pools treatment weights across dates by default. For separate event-time effects pass `allhorizons=True` and read the `tau0`, `tau1` and later rows. [Weight and grouping rules](docs/adr/ADR-0010-did-imputation-targets.md)

For users upgrading from 1.3.1 or earlier, `did_imputation` has required 30 effective treated observations per effect by default since 1.4.0. Review the [effective sample rule](docs/adr/ADR-0007-did-imputation-effective-sample.md) before changing `minn`.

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
used = df.loc[result.sample.sample_mask]
fitted = result.predict()
effects = result.margins()
print(effects.params, effects.bse)
payload = result.to_json()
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

Version 1.5.0 passed 1,220 ordinary tests and 122 live Stata 17 cases. The live run recorded 71,422 comparisons of numerical values. The largest relative error in this set was `9.456e-7`. In the EZUNEM example, sorting the cities in the opposite order now leaves the CSDID estimate and its standard error unchanged.

The [1.5.0 validation report](VALIDATION.md) lists the ordinary tests, live Stata 17 comparisons and reproducible settings. It also records precision limits for near-zero DID quantities. A single comparison case can check several fits, individual sample flags and an entire covariance matrix. Results apply to the data, commands and options named in each case.

## Documentation

- [User Guide](docs/USER_GUIDE.md) ([中文](docs/USER_GUIDE.zh-CN.md))
- [Cookbook](docs/cookbook.md) ([中文](docs/cookbook.zh-CN.md))
- [Examples](examples/) — nine deterministic demo scripts covering all 14 public commands; no network or local Stata required
- [Release validation (JSON)](research/results/validation/release-1.5.0.json) · [Reproduction instructions](docs/validation/reproducible-validation.md)
- [How to cite this version](CITATION.cff). Cite the underlying method and source datasets as well.
- [Changelog](CHANGELOG.md)

## Running Tests

```bash
# Unit and integration tests
python -m pytest tests/ -v --ignore=tests/stata_validation

# Reproducible Stata validation cases (require local Stata 17)
python scripts/validation/run_validation_all.py --strict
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
