# Reproducing the Stata 17 comparisons

Use the [source checkout for 1.5.0](https://github.com/ZhenHaoFu810/StataFlow/tree/v1.5.0). PyPI distributions exclude the research datasets and validation suite. The nine example scripts run without Stata.

## Environment

Install Python 3.10–3.14 and a licensed local Stata 17. On Windows, set `STATA_PATH` to the executable if it is outside the standard locations. For example, in PowerShell run `$env:STATA_PATH = "D:\Stata17\StataMP-64.exe"` using your installation path. The runner reads the major version from Stata itself.

Install the community packages required by your cases. Use `which` in Stata to check the resolved ado files. Record versions in any replication archive.

| Family | Community commands and dependencies |
|---|---|
| Linear and panel | The built-in cases need only Stata. Some cross-command checks also exercise the absorbed commands. |
| Absorption | `ftools`, `reghdfe`, `ppmlhdfe` and the absorbed IV dependencies for the common-sample check |
| Instrumental variables | `ivreghdfe`, `ivreg2`, `ranktest`, `reghdfe`, `ftools` |
| Binary and count | The GLM comparisons use built-in Stata commands. |
| DID | `did_imputation`, `eventstudyinteract`, `csdid`, `drdid` and their dependencies, including `reghdfe` |
| RD | `rdrobust`, `rdplot` and the accompanying functions |

The 1.5.0 release record includes the version and SHA-256 of the main ado file resolved by `which` for each of these thirteen commands and dependencies. The hashes identify the installed files, including their line endings. They do not describe every ancillary Mata file.

## Run from the checkout root

```bash
python -m pip install -e ".[dev]"
python -m pytest tests --ignore=tests/stata_validation -q
python scripts/validation/run_validation_all.py --strict
```

To investigate one family use, for example, `python scripts/validation/run_validation_iv.py --strict`. To run one test directly use `python -m pytest tests/stata_validation/test_panel_rank.py -v`.

The family scripts put this checkout's `src` first on the import path and record the expected test IDs, all observed outcomes, skip reasons, missing and unexpected IDs, the number of scalar comparisons in each case, its largest relative error and field, and both exit codes in `research/results/validation/<family>-runner.json`. Each invocation reads its own new pytest XML report. Stata inputs stay under `stata/cases/stata_validation`. Scripts, logs and XML reports stay under `stata/output/stata_validation`. Keep these files local. They can contain machine details.

A missing executable, a different major version, a failed Stata command or an absent completion marker fails the comparison. Missing community commands skip the affected cases when using pytest directly. The release command with `--strict` rejects every skip, error, failure, inventory mismatch, empty numerical comparison and missing or out-of-range error report. Each test can call several commands or fit several specifications. CI collects the registered cases and checks the runner without claiming a local Stata license.

## What the tests compare

| Test group | Main inputs | Fields and boundaries |
|---|---|---|
| [OLS](../../tests/stata_validation/test_ols_inference.py) and [linear panels](../../tests/stata_validation/test_panel_inference.py) | Generated panels, Grunfeld | Estimation rows, coefficient tables, full covariance, model tests, weighted inference, marginal effects and predictions |
| [Factor layout](../../tests/stata_validation/test_factor_layout.py) and [support](../../tests/stata_validation/test_factor_support.py) | Generated panels, Grunfeld | Reference levels, active and omitted interaction cells, missing rows, singleton selection, IV ordering and unavailable contrasts |
| [Panel rank](../../tests/stata_validation/test_panel_rank.py) and [slopes](../../tests/stata_validation/test_slope_absorption.py) | Generated panels, Grunfeld | Model rank and degrees of freedom, missing joint tests, small clusters, rescaled regressors, heterogeneous slopes and fitted residuals |
| [IV](../../tests/stata_validation/test_iv_inference.py) | Synthetic, Card | Main and first-stage inference, covariance, overidentification, weak identification, 152 critical-value lookups, multiple endogenous variables, clustered GMM and identification errors |
| [GLM](../../tests/stata_validation/test_glm_inference.py) | Synthetic, Mroz, ships | Conventional, robust and clustered tests, likelihood, normalized weights, predictions, transformed intervals and delta-method margins |
| [PPML](../../tests/stata_validation/test_ppml_inference.py) | Synthetic, ships, county panel | Fixed effects, count scores, exposure, offset, probability weights, dropped rows, cluster corrections, residuals and marginal effects |
| [Imputation](../../tests/stata_validation/test_did_imputation_alignment.py) and [weighted cases](../../tests/stata_validation/test_additional_paths.py) | Synthetic, JTRAIN, EZUNEM | Horizons, pretrends, controls, cross-covariance, saved effects, sample membership and disconnected designs |
| [Imputation slopes](../../tests/stata_validation/test_did_slopes.py) | Synthetic, EZUNEM | Unit or time slopes, rank failures, explicit dummy regression, coefficient tables and covariance. See the precision note below for tail probabilities. |
| [Pooled and grouped targets](../../tests/stata_validation/test_did_targets.py) | Synthetic, JTRAIN | Aggregation across dates, sums, multiple weights, exact term order, coefficient table and joint covariance. Each saved weight vector is also checked in relative Euclidean norm below `1e-9` because the iterative reference leaves small residuals at mathematical zeros. |
| [Event studies](../../tests/stata_validation/test_event_inference.py) | Synthetic, EZUNEM | Cohort interactions, control dates, cluster and weighted t inference, model statistics, complete event covariance |
| [CSDID](../../tests/stata_validation/test_csdid_alignment.py) | Synthetic, EZUNEM, all-treated panels | Paired comparisons and three estimators, aggregation, pretrend chi-square, covariances, exact zeros and rank |
| [RD selectors](../../tests/stata_validation/test_rd_bandwidth.py) and [inference](../../tests/stata_validation/test_rd_inference.py) | Synthetic, Senate | Ten selectors, side bandwidths, support, bias correction, first stages, four variance choices, intervals and tail probabilities |
| [Plotting helper](../../tests/stata_validation/test_rdplot.py) | Synthetic, tied running values, Senate | Bin identifiers, counts, boundaries, means, standard errors, polynomial curves and covariate adjustment |

The [original built-in](../../tests/stata_validation/test_builtin_commands.py) and [community cases](../../tests/stata_validation/test_community_commands.py) remain in the suite. The registered unit is a pytest test ID. The [release inventory](../../research/results/validation/release-1.5.0.json) gives per-family counts.

## Precision and interpretation

The scalar and array helpers require relative error strictly below `1e-6` for nonzero numerical references, with zero absolute tolerance. They reject different shapes, empty arrays and nonfinite values. Each matrix entry counts once per comparison, including repeated checks by different estimators or solvers. Array labels use zero-based flat indices. Separate assertions for masks, missing fields, structural zeros, exceptions and labels do not enter this count. The shared scalar comparator uses the actual absolute Stata value in the denominator and requires exact equality for a zero reference. A Stata missing value must be tested explicitly with `missing()`. It cannot certify a numerical zero. Duplicate, malformed or nonfinite marker fields fail the test.

For disjoint indicator cells, mathematically zero off-diagonal covariances can acquire tiny floating-point errors. The layout test requires both calculations to be within 16 double-precision epsilons of zero in correlation units. Omitted rows with zero variance must be exactly zero. In the linear margins test the tail for the continuous interaction effect at the means is calculated in Stata with an exact linear contrast of `e(b)` and `e(V)`. This avoids the sensitivity of probabilities near `1e-111` to a numerical differentiation step in `margins`. The other fields use its returned table.

The imputation slope tests compare the direct ado coefficient, standard error, z statistic, confidence limits and variance. In a second fit, Stata first uses `regress` with explicit unit and time indicators and the requested group slopes on untreated rows. Subtracting these fitted values from all outcomes subtracts a vector in the nuisance design. It preserves treatment effects and residual scores. The original `did_imputation` command then processes this adjusted outcome. The strict run checks its complete table, including p-values, against Python on the original outcome. The four unadjusted p-values are reported separately because a solver discrepancy in the eighth decimal place of a coefficient can affect a tail probability smaller than `1e-80`. To reproduce the sensitivity check, run `python -m pytest tests/stata_validation/test_did_slopes.py -s`.

| Sample | Slope | Unadjusted Stata p | Python p | Relative difference |
|---|---|---:|---:|---:|
| Synthetic | Unit | `1.63014901931e-88` | `1.63015141422e-88` | `1.47e-6` |
| Synthetic | Time | `4.07912423172e-175` | `4.07912614083e-175` | `4.68e-7` |
| EZUNEM | Unit | 0.3718913550 | 0.3718913029 | `1.40e-7` |
| EZUNEM | Time | 0.5024054208 | 0.5024053635 | `1.14e-7` |

The comparison batch fixes random and sorting seeds and uses a single processor in Stata/MP. The pooled DID target tests reset both seeds to 20261228 before each fit so that reordering specifications cannot change the starting state of the reference solver. Individual do-files set the required storage type and solver tolerances. The weighted imputation case uses double storage and `tol(1e-12)`. A small cross-period covariance previously differed by `1.59e-6` with default float storage and `1.30e-6` with double storage at default solver tolerance. The public PPML exposure example uses `1e-12` on both sides. The [DID matrix](../command-support-matrix/did-imputation.md) records additional holdout differences outside the strict run. Numerical stress checks against high-precision arithmetic are reported separately in [known issues](../release/known-issues.md).
