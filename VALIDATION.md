# Stata Validation

[简体中文](docs/validation/README.zh-CN.md)

## Version 1.5.0 validation on 2026-12-28

The release passed **1,220 ordinary tests** and **122 live Stata 17 comparisons** on Windows with Python 3.11.7 and Stata/MP 17. There were no skips. The live cases exercised all 14 estimation commands on generated and public data. The reference packages, settings, complete test IDs and measured errors are in the [release record](research/results/validation/release-1.5.0.json).

| Test family | Cases passed | Scalar comparisons | Largest relative error |
|---|---:|---:|---:|
| Linear models and panels | 25/25 | 6,612 | `3.294e-7` |
| Absorption and PPML | 28/28 | 37,607 | `5.531e-7` |
| Instrumental variables | 18/18 | 1,703 | `7.405e-10` |
| Binary and count models | 9/9 | 1,581 | `8.316e-7` |
| Difference in differences | 28/28 | 7,550 | `9.456e-7` |
| Regression discontinuity | 14/14 | 16,369 | `1.613e-9` |
| **Total** | **122/122** | **71,422** | **`9.456e-7`** |

Each vector or matrix contributes one comparison per element. A case can run several specifications or both solvers. Separate checks on labels, sample membership, exceptions, unavailable inference and structural zeros are excluded from these counts. For a nonzero Stata reference the criterion is `abs(Python - Stata) / abs(Stata) < 1e-6`. A zero reference requires exact equality in the numerical helper. No absolute tolerance is added. [Data, fields and reference settings](docs/validation/reproducible-validation.md)

The largest recorded relative difference was a small imputation estimate for two disconnected pairs of periods. A [direct 60-digit calculation](tests/test_did_imputation_covariance.py) agreed with Python to about `1.79e-13` relative error. Additional sensitivity checks include two DID quantities just outside the target, very small tail probabilities and extreme count data. See [numerical limits](docs/release/known-issues.md#numerical-comparisons-outside-the-release-suite) before applying these results to other specifications.

We repeated the ordinary tests on Python 3.10–3.14 and a separate minimum-dependency environment on Python 3.10. All nine examples check an identified coefficient, uncertainty and a JSON round trip. On the 3.11.7 run with warnings treated as errors, the ordinary suite covered 94.65% (5,732/6,056) of executable statements and 86.69% (2,129/2,456) of branches in `stataflow`. Coverage measures execution, independently of the numerical comparisons. [Performance measurements](docs/validation/performance-1.5.0.md)

### What changes when refitting an analysis

These are separate reproductions on identical input data. They illustrate which results to check first after upgrading. The Stata column uses Stata/MP 17 and the community packages in the release record. The examples are already represented in the regression tests or supplementary checks and do not add to the totals above.

| Example and statistic | 1.4.0 | 1.5.0 | Stata 17 |
|---|---:|---:|---:|
| [OLS with a missing group](tests/test_sample_contract.py), rows and slope | 7, −0.785714 | 6, 1.500000 | 6, 1.500000 |
| [Quadratic firm trends](tests/test_panel_consistency.py), slope on x | 1.754322 | 2.312760 | 2.312760 |
| [EZUNEM event study](tests/stata_validation/test_event_inference.py), rows and event-zero coefficient | 90, −0.158782 | 198, −0.037212 | 198, −0.037212 |
| [EZUNEM CSDID](tests/stata_validation/test_csdid_alignment.py), p-value in ascending city order | 0.040335 | 0.040126 | 0.040126 |
| Same CSDID in descending city order | 0.553388 | 0.040126 | 0.040126 |
| [Weighted imputation](tests/test_did_imputation_covariance.py), default across dates | Two periods, 2.046701 and 2.439815 | Pooled, 2.243258 | Pooled, 2.243258 |

For the quadratic example, use `_panel(8, 4)`, a single regressor `x`, and firm intercepts with slopes on `2000 + year` and its square. The event study uses the cluster-only specification with the never-treated indicator. The CSDID example uses `method="drimp"`, the initial outcome as a control and `estat("simple")`. It keeps years ascending within each city. Both orderings now give an estimate of −0.179635 and a standard error of 0.087522. The final example uses `_weighted_panel()`, `wtr="weight"` and `minn=0`. Explicitly request `allhorizons=True` to keep separate periods.

In the [100-billion-count Poisson example](tests/test_count_accuracy.py), 1.4.0 failed to converge. Version 1.5.0 returned an LR p-value of 0.0511752692 against an independent high-precision calculation. This last result is a mathematical stress test.

The following sections preserve results from earlier releases. Their test inventories and precision summaries apply to their respective versions.

## Version 1.4.0 validation on 2026-12-02

The 1.4.0 checks ran on Windows with Python 3.11.7 and Stata 17 MP. Install the 1.4.0 source checkout with `python -m pip install -e ".[dev]"` to reproduce them.

| Check | Result | What it exercises |
|---|---:|---|
| Ordinary Python suite | 559/559 | Estimation, output, option errors, and regressions using saved Stata reference values. Local runner tests also executed on this machine. |
| Live Stata 17 suite | 20/20 | Numerical comparisons on the same generated data across all 14 estimation commands. |
| Runnable examples | 9/9 | End-to-end calls through the public APIs, including display and postestimation. |

For instance, the ordinary suite tests weighted DID on 432 candidate JTRAIN plant-years, including the 382 retained rows and the full two-period covariance matrix. The live suite checks six event periods and all 36 covariance entries on a separate synthetic panel. [JTRAIN regression test](tests/test_did_imputation_covariance.py) · [Live cases and solver settings](docs/validation/reproducible-validation.md)

A separate check on 176 EZUNEM observations compared five BJS unit-slope effects. Each run explicitly disabled the effective-sample filter with `minn=0` (Stata `minn(0)`). The 20 fields were five coefficients, five standard errors and ten 90% interval endpoints.

| Stata reference settings | Fields within `1e-6` relative error | Largest relative error |
|---|---:|---:|
| Original ado, default solver settings | 15/20 | `4.08e-5` |
| Original ado, double storage and tighter weight iteration | 18/20 | `6.34e-6` |
| Diagnostic ado copy, also tightening the first-stage fixed-effect solver | 20/20 | `2.09e-9` |

The largest discrepancy under the default solver settings was an upper interval endpoint near zero. Two near-zero upper endpoints still exceeded the tolerance after tightening weight iteration.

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

In a checkout of the current version, run the following commands.

```bash
python -m pip install -e ".[dev]"
python -m pytest tests --ignore=tests/stata_validation -q
python scripts/validation/run_validation_all.py --strict
```

The last step needs Stata 17 and the community packages listed in the [reproduction guide](docs/validation/reproducible-validation.md). It compares the observed test IDs with the release inventory and checks numerical records. A missing executable, absent dependency, skipped case, empty comparison or failed test prevents a strict pass. The package itself runs without Stata.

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
- [July 2026 machine-readable evidence summary](research/results/validation/evidence-summary.json)
- [July 2026 human-readable evidence summary](research/results/validation/evidence-summary.md)
