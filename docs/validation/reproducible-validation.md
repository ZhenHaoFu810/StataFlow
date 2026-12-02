# Reproducible Stata Validation Cases

`tests/stata_validation/` contains 20 self-contained cases across all 14 estimation commands. Users can run them
with a local Stata 17 installation. Each case generates deterministic
synthetic data, runs matching Stata and Python estimations, and compares
field-level results.

## Coverage

| Type | Case | Compared fields |
|---|---|---|
| Built-in | `regress, vce(robust)` | coefficients, robust SE, `df_resid` |
| Built-in | `xtreg, fe vce(robust)` | coefficients, robust SE, `df_resid` |
| Built-in | `areg, vce(cluster ...)` | coefficients, clustered SE |
| Built-in | `ivregress 2sls, vce(robust)` | coefficients, robust SE |
| Built-in | `logit, vce(robust)` | coefficients, robust SE |
| Built-in | `poisson, vce(robust)` | coefficients, robust SE |
| Community | `reghdfe, vce(cluster ...)` | coefficients, clustered SE |
| Community | `did_imputation` | event-study coefficients and SE |
| Community | `csdid, method(reg)` | event-study coefficients and SE |
| Community | `rdrobust, h(0.5)` | `tau_cl`, `se_tau_cl`, effective N |
| Built-in | `regress [aw=w], robust` with missing outcomes, covariates and weights | coefficients, SE, individual sample rows |
| Built-in | `xtreg, fe` on an unbalanced panel | coefficients, SE, N |
| Built-in | `probit, robust` | coefficients, SE, log likelihood |
| Built-in | `poisson, vce(cluster firm)` | coefficients, clustered SE, N |
| Built-in | `ivregress 2sls, vce(cluster firm)` | coefficients, clustered SE, N |
| Community | `ivreghdfe` with FE nested in clusters | both slope estimates, clustered SE, N |
| Community | `ppmlhdfe` with an exposure | slope, robust SE, N at solver tolerance 1e-12 on both sides |
| Community | `eventstudyinteract` with two cohorts and never-treated controls | interaction-weighted estimates, clustered SE, N |
| Community | `rdrobust` with ties in the running variable | conventional and bias-corrected effects, conventional and robust SE, effective N |
| Community | `did_imputation` with nonuniform treatment weights | six event-time effects, SE, all 36 covariance entries, N |

Relative deviation uses
`|Python - Stata| / max(|Stata|, 1e-15)`. Coefficients and standard errors use
`rtol=1e-6`. The shared helper also accepts absolute differences below
`1e-8` near zero. The weighted DID test compares every covariance entry at
`rtol=1e-6`, with zero absolute tolerance. It sets Stata's default variable
storage to double and requests an imputation-weight solver tolerance of
`1e-12`. With float storage and default solver settings one small cross-period
covariance differs by 1.59e-6 in relative terms. With double storage and the
default solver tolerance, it differs by 1.30e-6. With double storage and the
tighter solver tolerance, the maximum across all 36 entries is 1.36e-8 or
less. The unweighted DID case uses default settings and the standard SE tolerance.

## Run

```bash
pytest tests/stata_validation/ -v -s
```

From the repository root, `python scripts/validation/run_validation_all.py`
runs the same cases grouped by command family. For one family, use its entry
point, for example `python scripts/validation/run_validation_did.py`.
Each run writes a local `research/results/validation/<family>-runner.json`
with its test list and pytest exit code. Check pytest's pass and skip counts
to see which cases actually ran.

The cases:

1. generate seeded synthetic data;
2. create Stata input and command files;
3. execute Stata 17 in batch mode;
4. parse high-precision output;
5. compare coefficients, standard errors, and applicable metadata.

Stata execution artifacts are temporary validation outputs and are not source
artifacts.

## Requirements

- A locally configured Stata 17 executable.
- `reghdfe` and `ftools` for the HDFE case.
- `ivreghdfe`, `ivreg2` and their dependencies for absorbed IV.
- `ppmlhdfe` for absorbed Poisson and `eventstudyinteract` with its dependencies for the interaction-weighted event study.
- `did_imputation` for the BJS case.
- `csdid` and `drdid` for the Callaway-Sant'Anna case.
- `rdrobust` for the RD case.

Install community commands from their official distribution channels before
running the corresponding cases.

## Prerequisite and Skip Semantics

- If Stata 17 is unavailable, or another Stata release is selected, the suite
  fails its prerequisite check with an explicit reason.
- If a required community command is unavailable, only that case skips.
- The public CI environment collects the cases but does not claim proprietary
  Stata execution.

The July 2026 release run completed all `10/10` cases with Stata 17.

The development suite completed 20/20 cases with Stata 17 on 2026-12-02.
The ordinary Python suite also checks a real JTRAIN panel against frozen
Stata results. This case uses 1987 employment weights and compares the two
event-time coefficients, standard errors, all four covariance entries and
every estimation-sample flag across 432 candidate plant-years (382 retained).
Run it without Stata using
`python -m pytest tests/test_did_imputation_covariance.py -k jtrain`.

## Evidence Boundary

Public validation materials include deterministic generators, comparison
helpers, public datasets, field-level assertions, and the aggregate evidence
summary. They exclude Stata licenses, proprietary datasets, local paths,
third-party source mirrors, and pre-generated private logs.

Related documentation:

- [Validation Overview](./overview.md)
- [Validation Policy](./validation-policy.md)
- [Evidence Matrix](./evidence-matrix.md)
- [Validation Summary](../../research/results/validation/evidence-summary.md)
