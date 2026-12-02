# Stata Validation

[简体中文](docs/validation/README.zh-CN.md)

## Development source checked on 2026-12-02

The development source passed these checks on Windows with Python 3.11.7 and Stata 17 MP. Install the checkout with `python -m pip install -e ".[dev]"` to reproduce them.

| Check | Result | What it exercises |
|---|---:|---|
| Ordinary Python suite | 559/559 | Estimation, output, option errors, and regressions using saved Stata reference values. Local runner tests also executed on this machine. |
| Live Stata 17 suite | 20/20 | Numerical comparisons on the same generated data across all 14 estimation commands. |
| Runnable examples | 9/9 | End-to-end calls through the public APIs, including display and postestimation. |

For instance, the ordinary suite tests weighted DID on 432 candidate JTRAIN plant-years, including the 382 retained rows and the full two-period covariance matrix. The live suite checks six event periods and all 36 covariance entries on a separate synthetic panel. [JTRAIN regression test](tests/test_did_imputation_covariance.py) · [Live cases and solver settings](docs/validation/reproducible-validation.md)

A separate real-data check compared five BJS unit-slope effects on 176 EZUNEM observations. With the reference ado's default settings, 15 of 20 coefficients, standard errors and 90% interval endpoints met the `1e-6` relative tolerance. With double precision and tighter weight iteration, 18 of 20 passed. Two upper endpoints near zero still differed by up to `6.34e-6` in relative terms. All 20 passed only after tightening the first-stage fixed-effect solver in a diagnostic copy of the ado.

## July 2026 Snapshot

The following values describe the July 2026 release tests on controlled synthetic and public real-data cases. They summarize the reported coefficients and standard errors for the options exercised at the time.

Relative deviation is:

```text
|Python - Stata| / max(|Stata|, 1e-15)
```

| Family | Passed comparisons | Max coefficient deviation | Max SE deviation |
|---|---:|---:|---:|
| Linear / FE | 18/18 | 2.48e-7 | 2.25e-7 |
| IV | 5/5 | 1.16e-8 | 3.74e-8 |
| Binary / count | 12/12 | 1.33e-7 | 8.42e-8 |
| DID | 2/2 + 1 functional check | 8.13e-8 | 5.13e-8 |
| RD | 3/3 | 9.23e-8 | 2.96e-8 |
| **Total** | **40/40** | **2.48e-7** | **2.25e-7** |

Full local Stata validation checks completed with `856 passed, 12 skipped`.
The skipped checks are eight intentionally unsupported weighted GLM/PPML
contracts and four IV fields that Stata does not store under the tested VCE;
none is a failed numerical comparison.
The public self-contained suite completed `10/10` reproducible validation
cases with Stata 17. The aggregate values and formula are stored in
[`research/results/validation/evidence-summary.json`](research/results/validation/evidence-summary.json).

## Comparison Method

Each numerical case records the Stata command, the Python entry point, the
data source, and the fields compared. Depending on the estimator, fields
include:

- coefficients and standard errors;
- t/z statistics, p-values, and confidence intervals;
- sample size and degrees of freedom;
- R-squared, RMSE, F statistics, log likelihood, and deviance;
- estimator-specific outputs such as absorbed degrees of freedom, ATT
  aggregations, or RD effective sample counts.

The standard acceptance target is relative deviation below `1e-6`.
Documented numerical or architectural exceptions are described in the
[ADRs](docs/adr/) and [known issues](docs/release/known-issues.md).

## Reproducible Validation Cases

Users with Stata 17 can run the 20 self-contained public cases covering all 14 estimation commands:

```bash
python -m pytest tests/stata_validation/ -v -s
```

The suite creates deterministic synthetic data and Stata input files at run
time. A missing or non-17 Stata executable fails the prerequisite check with
an explicit reason. If a required community command is unavailable, only its
case skips. Stata is needed only for these comparisons, not for normal
package use.

See [Reproducible Stata Validation](docs/validation/reproducible-validation.md) for
coverage and environment requirements.

## Command Coverage

| Family | Public commands | Evidence |
|---|---|---|
| Linear / FE | `regress`, `xtreg_fe`, `areg`, `reghdfe` | Synthetic and public real-data Stata 17 comparisons |
| IV | `ivregress_2sls`, `ivreghdfe` | Synthetic and public real-data Stata 17 comparisons |
| Binary / count | `logit`, `probit`, `poisson`, `ppmlhdfe` | Synthetic and public real-data Stata 17 comparisons |
| DID | `did_imputation`, `eventstudyinteract`, `csdid` | Numerical and functional Stata validation |
| RD | `rdrobust` | Synthetic and public real-data Stata 17 comparisons |

All 14 public commands have synthetic and real-data evidence for their
documented support surface. Exact option boundaries are listed in the
[command support matrix](docs/command-support-matrix/README.md).

## Evidence Index

- [Validation overview](docs/validation/overview.md)
- [Validation policy](docs/validation/validation-policy.md)
- [Evidence matrix](docs/validation/evidence-matrix.md)
- [Dataset registry](docs/validation/dataset-registry.md)
- [Machine-readable evidence summary](research/results/validation/evidence-summary.json)
- [Human-readable evidence summary](research/results/validation/evidence-summary.md)
