# Changelog

All notable public changes to StataFlow are documented here.

## 1.5.0 - 2026-12-28

### Upgrading from 1.4.0

Refit models with missing categorical predictors, factor interactions, clustered inference, treatment effects or selected RD bandwidths. Compare `result.sample.sample_mask` in original row order and match coefficients by name. In particular, the IV wrappers now put endogenous regressors before the controls. Consult the [estimation decisions](docs/adr/ADR-0009-estimation-and-results.md) and [known limitations](docs/release/known-issues.md) for behavior that can change a published result.

- Missing indicators, zero analytic weights, recursively removed singleton groups and excluded instruments now participate in common sample selection. A single `#` can estimate all group-specific slopes. A shared slope elsewhere changes the reference. Conflicting base levels raise an error.
- An identifiable slope survives a change of units or large group offsets. `xtreg_fe` distinguishes the composite error (`ue`, also called `residuals`) from the within error (`e`). A cluster must contain complete panels. `reghdfe` distinguishes pure slopes from group intercepts, supports weighted MAP, and uses the requested Driscoll–Kraay bandwidth. The categorical effects saved with a constant are centered.
- Group-specific trends are checked for identification. A four-period quadratic trend has the same fit in calendar years or years since the start of the panel. Invalid tuple fields in `absorb` raise an error. DID imputation refuses to extrapolate group slopes absent from the untreated sample.
- Read the IV joint test from `fit.model_stat` and the test name from `fit.model_test`. `first=True` adds first-stage diagnostics without changing the joint test. Corrected weak-identification tests, Stock–Yogo critical values, score, Sargan, Basmann and Hansen diagnostics use the appropriate reference models. A two-way cluster fallback reports the effective cluster and retains the request in `model.family_metadata`.
- Logit, Probit and Poisson now identify the applicable LR or Wald statistic, handle separation more explicitly and retain very small p-values. The Poisson and PPML likelihood calculations avoid subtracting large, nearly equal log terms. PPML uses weighted absorption and accounts for offsets, exposure and fixed effects in predictions and margins. Its wrapper treats `vce="ols"` as robust.
- CSDID compares the same units at both dates. `dripw` and `drimp` have distinct nuisance fits. The pretrend test is a Wald chi-square. Check the [exact-zero aggregation rule](docs/command-support-matrix/csdid.md#exact-zero-effects) before interpreting discrete outcomes.
- `eventstudyinteract` uses the control flag even on nonpositive time grids. Supplying `cluster` alone selects clustered t inference. `did_imputation` appends global controls with their cross-covariances, saves effects only where treatment effects are imputable and rejects unidentified links between fixed-effect components. Its z tests have no residual degrees of freedom. The default `minn=30` remains in effect.
- `did_imputation` now pools `wtr` and `hetby` across treated periods by default. To reproduce a weighted event profile, specify `allhorizons=True` and look up `tau0`, `tau1`, … in place of `size_h0`, `size_h1`, … for a weight named `size`. The new [target rules](docs/adr/ADR-0010-did-imputation-targets.md) cover multiple weights, sector splits and variance initialization on untreated rows.
- `rdrobust` applies observation weights throughout bandwidth selection and corrects automatic, asymmetric and high-order designs. First-stage estimates and uncertainties are available in `result.rd`. Unidentified jumps, insufficient effective support and conflicting controls raise errors.
- The `rdplot` helper screens missing rows before selecting the plotting interval. Sparse binning avoids allocating space for every empty bin. A bin with one observation has a missing standard error. See the [plotting rules](docs/command-support-matrix/rdrobust.md).
- Fitted results retain their own prediction state when an estimator is reused. Supported wrappers expose `result.margins()`, including delta-method uncertainty and a list of nonestimable contrasts. JSON exports use null for missing numerical inference.

### Installation and reproducibility

Python 3.10–3.14 are covered. The runtime dependencies are NumPy, pandas and SciPy. The MIT license is unchanged. Source distributions include the nine offline examples. Clone the matching tag to run the full validation suite with its public datasets.

A [strict comparison runner](docs/validation/reproducible-validation.md) checks the expected case inventory and fails on missing, skipped or failed tests. The release also includes a [reproducible fit benchmark](docs/validation/performance-1.5.0.md) and [machine-readable test results](research/results/validation/release-1.5.0.json).

## 1.4.0 - 2026-12-02

### Migrating from 1.3.1

- Both `did_imputation` and `DIDImputation.fit` now default to `minn=30`. Passing `None` also selects 30. With equal weights a treatment effect needs 30 imputable treated observations. With unequal weights the threshold uses effective sample size, which falls as weights concentrate. Set `minn=0` to disable screening or pass a positive integer for a different minimum. Either choice uses the corrected covariance estimator. [Effective-sample rule](docs/adr/ADR-0007-did-imputation-effective-sample.md)
- When only some effects pass, the result retains all requested terms in order. An omitted term has `is_omitted=True` and a zero coefficient and covariance row and column. If every treatment effect is screened out, the fit raises `ValueError`. With `allhorizons=True`, supply at most one treatment-weight variable.
- For `regress`, `xtreg_fe`, `areg`, `reghdfe`, `ivregress_2sls` and `ivreghdfe`, conflicting inline and keyword cluster declarations now raise `ValueError`. Supply the cluster name once or use the same name in both places. For `regress`, `xtreg_fe` and `areg`, specify confidence `level` as a percentage from 10 to 99.99 with at most two decimal places. [Command option rules](docs/adr/ADR-0008-command-option-validation.md)

### Estimation and inference

- Fixed PPML sample selection with repeated row labels, missing exposure or offset, and separated fixed effects. Fixed within-panel regression with string clusters and fixed effects named `_y`.
- Fixed BJS confidence intervals with unit-specific slopes so they use the requested significance level.
- Corrected BJS treatment-weighted cluster scores, standard errors and cross-period covariances. Pretrend and treatment contrasts now share a joint covariance matrix.

### Calling commands and reading results

- Public command signatures now identify their result types.
- Result dictionaries are independent snapshots. Text and HTML display the fitted confidence level, including after a JSON round trip.

### Validation

- The Stata runner now reports a missing or empty batch log as an unverified run. Directories containing `.do` can be used for execution and log collection.
- Expanded the public Stata 17 comparison suite from 10 to 20 scenarios covering all 14 estimation commands. The BJS standard-error check now uses the standard relative tolerance of 1e-6.
- Added an offline regression against Stata's JTRAIN coefficients, covariance and row-level estimation sample. The validation report records a separate EZUNEM unit-slope case where two near-zero interval endpoints remained sensitive to solver precision. [Validation results](VALIDATION.md)
- Factor-variable expansion now recognizes pandas categorical dtypes through the supported type interface.

## 1.3.1 - 2026-08-25

### Changed

- Expanded the tested Python compatibility range to Python 3.10-3.14.
- Updated the NumPy version range for current Python releases.

### Packaging

- Added clean wheel checks for supported Python versions.
- Added an unpinned PyPI installation check for post-release validation.

## 1.3.0 - 2026-07-28

### Added

- Command-aware full and compact Stata-style displays for all 14 public
  estimation commands.
- Escaped HTML output through `to_html()` and automatic Jupyter rich display.
- Typed `IVInfo`, `DIDInfo`, and `RDInfo` result sections, plus model, panel,
  test, convergence, and iteration metadata.

### Changed

- `display()` and `summary()` now default to complete adaptive output with 95%
  confidence intervals. Existing positional `width` and `show_ci` calls remain
  valid.
- Text and HTML renderers consume one renderer-neutral `DisplayDocument`.
- IV diagnostics and command-specific result metadata now survive JSON
  serialization.

### Fixed

- Fixed-effects and IV family identifiers now select their command-aware
  displays.
- `rdrobust` reports the fitted kernel instead of falling back to
  `triangular`.

## 1.2.0 - 2026-07

### Added

- A consistent display and result surface for `csdid`, while preserving the
  existing default return type.
- Nine deterministic demo scripts covering all 14 public Stata-compatible
  commands.
- Ten self-contained reproducible validation cases spanning every command
  family. They generate synthetic data at run time and compare field-level
  results with Stata 17.
- Public contribution, security, conduct, validation, support-matrix, and ADR
  documentation.
- The `py.typed` marker for consumers of package type information.

### Changed

- Public documentation now uses one 1.2.0 support vocabulary across English
  and Chinese guides.
- Unsupported parameters continue to fail explicitly instead of being
  silently ignored.
- DID cohort and time labels accept integer-valued nullable inputs while
  retaining strict time-unit validation.
- `eventstudyinteract` bins event times outside the requested window at its
  endpoints.
- `ResultSchema` display metadata no longer fabricates formula or ordinary
  R-squared fields for estimators where they do not apply.
- Unfitted estimators now use a consistent error message.

### Fixed

- `xtreg_fe(..., vce="robust")` finite-sample scaling.
- `areg(..., vce="cluster")` absorbed-degree-of-freedom adjustment.
- `ivreghdfe(..., vce="cluster")` clustered 2SLS covariance scaling.
- DID estimators now reject incompatible cohort/time units and empty
  estimation samples.
- `rdrobust` nearest-neighbor residual construction for repeated mass points.

### Validation

- Stata 17 comparison snapshot: `40/40` numerical cases passed, plus one DID
  functional check.
- Maximum relative deviations by family are recorded in
  `research/results/validation/evidence-summary.json`.
- Full local Stata validation checks: `856 passed, 12 skipped`.
- Public reproducible suite: `10/10` cases passed with Stata 17.
- Nine example scripts passed and exercise all 14 public commands.

## 1.1.1 - 2026-07

### Fixed

- Corrected robust and clustered covariance paths for `xtreg_fe`, `areg`, and
  `ivreghdfe`.
- Added strict DID cohort/time compatibility and empty-sample guards.
- Corrected `rdrobust` nearest-neighbor handling at mass points.

This patch preserved the 1.1 public API and was incorporated into 1.2.0.

## 1.1.0 - 2026-06

### Added

- Advanced HDFE support, including MAP absorption, individual slopes, and
  Driscoll-Kraay covariance estimates.
- Expanded IV estimators and diagnostics, GLM covariance choices, DID
  options, prediction types, and `estat` helpers.
- Broader factor-variable and analytic-weight support.

### Changed

- Public support boundaries and known numerical differences were documented
  per command.

No breaking API changes were introduced relative to 1.0.0.
