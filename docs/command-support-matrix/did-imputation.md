# Support Matrix: `did_imputation`

## Completeness Status

**Beta — Core Estimator** — the Borusyak-Jaravel-Spiess DID imputation estimator with TWFE-on-controls, imputation, cluster-robust standard errors, `minn`, `controls`, `unitcontrols`, and `timecontrols` is implemented and verified. Repeated cross-section is missing. `window` is available only on the Python-native estimator because the current target Stata `did_imputation` ado rejects `window()`.

## Command Target

Borusyak, Jaravel \& Spiess (2021) DID imputation estimator, aligned with Stata community command `did_imputation`.

## Python Entry

```python
from stataflow.compat.stata import did_imputation

result = did_imputation(
    data, y="y", id="unit_id", time="year",
    first_treat="first_treat",
    cluster="unit_id", allhorizons=True, autosample=False
)
```

## Supported Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `data` | `pd.DataFrame` | Input data |
| `y` | `str` | Dependent variable |
| `id` | `str` | Unit identifier |
| `time` | `str` | Time identifier |
| `first_treat` | `str` | First treatment period variable |
| `cluster` | `str` | Cluster variable for cluster-robust SEs (defaults to `id`) |
| `allhorizons` | `bool` | Estimate nonnegative treatment horizons. Use `pretrends` for pretreatment coefficients. |
| `autosample` | `bool` | Automatically drop non-imputable observations |
| `window` | `list[int]` | Python-native extension only; rejected by the Stata-compatible wrapper for the current target ado |
| `minn` | `int` | Minimum effective treated sample (inverse Herfindahl of absolute treatment weights). Default 30. Use 0 to disable suppression. |
| `controls` | `list[str]` | Global covariates in the untreated model. Their slopes and joint covariance are reported. |
| `unitcontrols` | `list[str]` | Unit-specific control slopes (interacted with unit FE) |
| `timecontrols` | `list[str]` | Time-specific control slopes (interacted with time FE) |
| `pretrends` | `int` | Number of pretreatment periods to test for parallel trends |
| `wtr` | `str` or `list[str]` | One weighted target per variable, pooled across treated rows by default. Supply at most one variable with `allhorizons=True`. |
| `hetby` | `str` | Split each target by its group among treated rows. Use string labels or nonnegative integer codes, with at most 30 groups. |
| `saveestimates` | `str` | Save `effect = Y - Y0` for imputable treated observations on the fitted model instance |
| `saveweights` | `bool` | Save imputation weights as a pandas DataFrame on the fitted model instance |
| `sum` | `bool` | Compute weighted sums instead of weighted averages (no normalization) |

## Supported Result Fields

By default, `wtr="size"` estimates one weighted mean across treated observations, labeled `tau`. Specify `allhorizons=True` for a separate effect in each relative period (`tau0`, `tau1`, …). The times and treatment dates must use the same unit, with integer differences. A missing treatment date identifies a never-treated unit. Zero and negative dates are valid cohort values.

Two pooled weights `wtr=["sales", "assets"]` yield `tau_sales` and `tau_assets`. Adding `hetby="sector"` splits each target by the observed sectors. In an event study with sectors 0 and 1 the rows start with `tau0_0`, `tau0_1`, `tau1_0`, `tau1_1`. The joint covariance follows that order.

In a pooled analysis, the original ado initializes its variance calculation from the entire weight column, including untreated rows. Values on untreated rows can change standard errors without changing the point estimate. To initialize only from treated observations, set the remaining weights to zero. Check `result.diagnostics.warnings`. The saved weights reproduce the score calculation. With nonzero initialization on untreated rows their product with the raw outcome need not equal the point estimate. [Derivation and source mapping](../adr/ADR-0010-did-imputation-targets.md)

The returned `ResultSchema` lists treatment effects first, then requested
pretrends, then the global slopes from `controls`. Each row includes a
standard error, z statistic, p-value and confidence limits. The covariance
matrix uses the same row order and includes every cross-covariance.
The treatment model uses never-treated and not-yet-treated observations.
Its coefficient tests use the standard normal reference distribution, so
`fit.df_resid` is unavailable. The joint pretrend F test uses a separate
auxiliary regression with cluster degrees of freedom.

### Migrating from 1.4.0

If you previously relied on an implicit split by period with `wtr` or `hetby`, pass `allhorizons=True`. Select `tau0`, `tau1`, … in place of `size_h0`, `size_h1`, … for a single weight. The change also applies to saved weight names.

When supplying `controls`, select effects and leads by name. The final row
can now be a control coefficient. For example, with one global control
`z`, two horizons and one pretrend, the unweighted rows are
`tau0`, `tau1`, `pre1`, `z`. The control estimate comes from the imputation
regression, which excludes pretrend indicators.

Use a core estimator instance to access saved values.

```python
from stataflow import DIDImputation

model = DIDImputation(data, "y", "unit_id", "year", "first_treat")
result = model.fit(
    allhorizons=True, controls=["z"], pretrends=1,
    saveestimates="effects", saveweights=True,
)
effect_rows = model.saveestimates_.dropna()
weight_columns = model.saveweights_.columns
```

The saved series retains the input index. Pretreatment, never-treated and
non-imputable rows are missing. Use the reported `pre1`, `pre2`, ... terms
for pretreatment inference. The saved weights have one column per treatment
effect, including terms suppressed by `minn`. A control identified only after
treatment cannot be used to impute untreated outcomes and raises an error.
The same applies if a treatment requires a comparison across disconnected
groups of units and periods in the untreated sample (Stata `r(481)`).
Contrasts identified within each group remain available.

In the usual panel with many units, the implementation removes unit intercepts
before solving for the remaining coefficients and imputation weights.
Models with `unitcontrols` still use an explicit design for the unit slopes.
If an eligible treated row introduces a control or slope direction absent
from the untreated design, estimation raises a `ValueError` (Stata `r(481)`).
Shifting the time origin cannot identify a trend observed only once before
treatment. A zero-weight treated row outside every target cannot add a rank
requirement. Returned weights are missing outside the estimation sample.
A refit clears either saved attribute if the new call does not request it.

## Python-Native Extensions

- `DIDImputation.fit(window=[min, max])` restricts relative-time horizons inside Python.
- `compat.stata.did_imputation(..., window=...)` raises `NotImplementedError` because the local target Stata 17 validation ado, Borusyak `did_imputation` Nov 2023, reports `option window() not allowed`.

## Planned Parameters

- `horizons` (explicit horizon subsetting)
- `hbalance` (balanced panel constraint)
- `project` (projection to covariate space)
- `saveresid` (save regression residuals)
- Repeated cross-section support

## Explicitly Unsupported Parameters

`window` in the Stata-compatible wrapper, `horizons`, `hbalance`, `project`, `saveresid`, and all other did_imputation-specific options are hard-rejected via `NotImplementedError` or `ValueError`.

## Alignment Evidence

The [live Stata 17 test](../../tests/stata_validation/test_did_imputation_alignment.py)
covers nine estimable designs and one identification failure using the
original November 2023 ado. It compares all
coefficient rows, standard errors, covariance entries, pretrend tests,
sample membership and the availability of saved effects. The test uses
double storage, `tol(1e-12)`, and `maxit(1000)`. Relative tolerance is
`1e-6` with zero absolute tolerance. The synthetic designs include a
singleton and grouped clusters. JTRAIN uses 1987 employment as treatment
weights and log employment relative to that baseline as the optional
control. Subtracting a plant-specific baseline preserves the fixed-effect
specification and improves convergence of the ado's weight iteration.
The EZUNEM fixture's historical `-1` marker is converted to missing before
estimation.

The [target tests](../../tests/stata_validation/test_did_targets.py) compare six specifications on both synthetic and JTRAIN data. They check pooled means, sums, multiple targets and grouped effects, including exact term order, sample flags, six table columns, joint covariance and the extrema of each saved weight column. A separate relative vector-norm check covers all estimation-sample weights, including entries that are zero up to solver rounding.

### Precision of a separate time-slope comparison

In a 48-unit, five-period synthetic panel with a global control,
time-specific slopes and one lead, the covariance of `tau0` and `pre1` is
approximately `-9.01021e-6`. Under double storage, the original ado's default
weight iteration yielded `-9.01033586e-6` in one run. With `tol(1e-12)`,
`maxit(1000)` and four Stata random seeds, the largest relative difference
from Python was `1.0132e-6`, just above the strict threshold. Tightening the
weight iteration alone did not reliably eliminate it.

The ado's `tol()` controls imputation weights. It does not set the tolerance
of the internal fixed-effect regressions. A separate diagnostic copy with
those regressions set to `tolerance(1e-13)` reduced the maximum covariance
difference to `7.69e-8`. This diagnostic is excluded from the release
comparison. The [independent full-design test](../../tests/test_did_imputation_covariance.py)
checks the same four coefficients and 16 covariance entries through an
explicit dummy regression and QR decomposition at relative tolerance
`1e-9`.

In a separate sparse-panel check with two disconnected groups and a
single estimable contrast, the original ado returned `-0.002390369879`.
Python returned `-0.002390372619`, a relative difference of about
`1.15e-6`. The direct two-period difference in mean changes agrees with
Python at relative tolerance `1e-10`. This additional comparison is
outside the strict live cases above.

In the strict case, both components have 15 treated units. The estimand is
the equally weighted average of the two within-component contrasts. Direct
subtraction and averaging of the input values with 60-digit decimal arithmetic
gives `-0.006193288520061187`. Python returned `-0.006193288520060077` and the
Stata ado returned `-0.006193282663718710`. The relative difference between
the programs is `9.46e-7`. The [independent arithmetic check](../../tests/test_did_imputation_covariance.py)
tests both the one- and two-component effects.

### Additional evidence

- Synthetic cases: Stata validation case `w4_did_imputation_basic` (basic), Stata validation case `w9_di_controls_basic` (controls), Stata validation case `w9_di_pretrends_basic` (pretrends), Stata validation case `w9_di_controls_pretrends_combo` (controls + pretrends)
- Real-data cases: Stata validation case `w4_did_imputation_real_ezunem`
- Weighted inference: concentrated weights on a 240-row synthetic panel and baseline employment weights on the 382-row JTRAIN estimation sample. Both checks compare two effects, their SE, the full covariance matrix and sample membership. The public suite also checks a six-horizon covariance matrix. See the [source mapping](../research/did_imputation.md) and [effective-sample decision](../adr/ADR-0007-did-imputation-effective-sample.md).
- Source basis: public `did_imputation` release and BJS methodology
- Validated by Stata 17 comparison for TWFE-imputation event-study coefficients with cluster-robust SEs, controls, and pretrends.
- `M07-DID-006` documents that `window()` is not accepted by the current target ado; S2 validation therefore covers `allhorizons` without `window()`.

## Core Implementation

`src/stataflow/estimators/did_imputation.py`
