# Support Matrix: `rdrobust`

## Command Target

Local polynomial Regression Discontinuity estimation with robust bias-corrected inference, aligned with the Stata community command `rdrobust` (Calonico, Cattaneo, and Titiunik 2014a; Calonico, Cattaneo, and Farrell 2018).

## Completeness Status

**Beta**. The estimator supports sharp and fuzzy RD with local-polynomial
point estimates, robust bias correction, covariates, observation weights,
and conventional or clustered inference. All ten automatic selectors are
available for sharp RD. For fuzzy RD, supply a main bandwidth `h` or select
`sharpbw=True`. The sharp rule applies automatically if treatment is constant
on either side. Kink designs remain unsupported.

## Python Entry

```python
from stataflow.compat.stata import rdrobust

# Explicit bandwidth
result = rdrobust(
    data, y="vote", x="margin",
    c=0.0, h=15.0, kernel="triangular", vce="nn"
)

# Automatic bandwidth selection
result = rdrobust(
    data, y="vote", x="margin",
    c=0.0, bwselect="mserd"
)

# Covariate-adjusted sharp RD
result = rdrobust(
    data, y="vote", x="margin",
    c=0.0, h=15.0, covs="z"
)

# The robust row uses the bias-corrected estimate and robust uncertainty.
conventional, corrected, robust = result.coefficients
print(robust.beta, robust.std_err, robust.ci_low, robust.ci_high)
print(result.rd.h_left, result.rd.h_right, result.rd.n_eff_left, result.rd.n_eff_right)
```

## Supported Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `data` | `pd.DataFrame` | Input data |
| `y` | `str` | Outcome variable |
| `x` | `str` | Running (forcing) variable |
| `c` | `float` | Cutoff (default `0.0`) |
| `h` | `float \| tuple[float, float] \| None` | Main bandwidth(s). If scalar, used on both sides. Overrides `bwselect` when provided. |
| `b` | `float \| tuple[float, float] \| None` | Explicit bias bandwidths require `h`. With manual `h`, omission of `b` sets `b=h`. |
| `p` | `int` | Polynomial order for point estimation (default `1`) |
| `q` | `int` | Polynomial order for bias correction (default `2`) |
| `kernel` | `str` | `"triangular"` (default), `"epanechnikov"`, `"uniform"` |
| `vce` | `str` | `"nn"` (nearest-neighbor, default), `"hc0"` (plug-in residuals), `"cluster"` (cluster-robust), `"nncluster"` (NN residuals + cluster aggregation) |
| `nnmatch` | `int` | Minimum neighbors for `vce="nn"` (default `3`) |
| `level` | `int` | Confidence level (default `95`) |
| `bwselect` | `str \| None` | Bandwidth selector. `"mserd"`, `"msesum"`, `"msetwo"`, `"msecomb1"`, `"msecomb2"`, `"cerrd"`, `"cersum"`, `"certwo"`, `"cercomb1"`, `"cercomb2"` supported. Ignored if `h` is provided. |
| `covs` | `list[str] \| str \| None` | Covariate column names for sharp or fuzzy RD. |
| `covs_drop` | `bool` | Use a pseudoinverse for redundant controls (default `True`). With `False`, collinear controls raise an error. |
| `scaleregul` | `float` | Regularization scaling for bandwidth selectors (default `1.0`). |
| `fuzzy` | `str \| None` | Fuzzy RD treatment variable name. |
| `sharpbw` | `bool` | Use sharp bandwidth selection for fuzzy RD (default `False`). |
| `weights` | `str \| None` | Observation weight column. Missing and nonpositive values are dropped. Positive weights multiply the kernel at every step. |
| `masspoints` | `str` | Mass points handling: `"adjust"` (default), `"check"`, `"off"`. |
| `bwcheck` | `int` | Minimum distinct running values in the initial pilot steps. Defaults to `0` and becomes 10 on detected mass points in adjust mode. |
| `cluster` | `str \| None` | Cluster variable name for `vce="cluster"` or `vce="nncluster"`. |

## Reading the result

The three coefficient rows follow the Stata display order.

| Row | Point estimate | Standard error |
|-----|----------------|----------------|
| Conventional | `tau_cl` | `se_tau_cl` |
| Bias-Corrected | `tau_bc` | `se_tau_cl` |
| Robust | `tau_bc` | `se_tau_rb` |

Each row includes a z statistic, a two-sided p-value and confidence limits.
`result.rd` identifies the cutoff, polynomial orders, kernel, selection
rule, both pairs of bandwidths and effective sample sizes. The sample mask
records rows retained before the bandwidth restriction. `result._rd_extras`
also contains side-specific limits, bias contributions and counts within
the bias bandwidths.

For fuzzy RD, `result.rd.first_stage` and `first_stage_bc` record the treatment
jump and its bias-corrected value. `first_stage_se` and
`first_stage_robust_se` report uncertainty. The outcome limits on each side
refer to the reduced form. The reported effect is the ratio of the outcome
jump to the treatment jump. The bias adjustment uses the gradient of that
ratio. A constant local treatment or a numerically zero jump raises
`ValueError`. A small nonzero first stage can still produce a very imprecise
estimate.

## Bandwidth and sample rules

- Both the pilot and bias fits use the supplied observation weights.
  Covariate adjustment pools the two sides using the kernel divided by each
  side's bandwidth.
- Local polynomial regressions use QR on a running variable scaled by the
  local radius. Each side needs at least `p + 1` distinct positive-weight
  running values in the main window and `q + 1` in the bias window.
- A covariate equal to the cutoff indicator makes the adjusted jump
  unidentified. This also holds when a combination of controls reproduces
  the indicator. Both cases raise `ValueError`. With `covs_drop=True`,
  duplicate controls and continuous polynomials that leave the jump
  unchanged may be redundant without invalidating the estimate.
- `mserd` targets a difference and `msesum` targets a sum. `msetwo` selects
  each side independently. `msecomb1` takes the smaller common bandwidth
  and `msecomb2` takes a side-specific median. The CER counterparts scale
  the main bandwidths and retain the bias bandwidths.
- `masspoints="adjust"` uses the number of unique running values in the
  pilot. With `"check"`, detected mass points generate a diagnostic and the
  pilot uses the observation count.
- When fewer than 20 observations remain after screening, the Stata command
  sets all bandwidths to the larger of the two within-side ranges. This
  overrides manual values and produces a warning. Singular local fits and
  insufficient observations for the requested orders raise errors.
- Clustered inference requires at least two positive-weight clusters
  on each side in **each** of the main and bias windows.
  `cluster` uses polynomial residuals. `nncluster` uses
  nearest-neighbor residuals and includes all ties at the boundary.

These identification checks can reject designs for which the community
command prints finite numbers. For example, a locally continuous treatment
with a zero jump can produce a large finite fuzzy ratio through rounding.
The [identification tests](../../tests/test_rd_identification.py) cover
these failure cases and distinguish small, nonzero jumps from numerical zero.

## Unsupported options and related helpers

Automatic fuzzy bandwidths based on estimating a treatment model remain
unsupported. With varying treatment on both sides, specify `h` or
`sharpbw=True`. Unsupported options include `deriv > 0`, `bwrestrict`,
`stdvars`, `all` and `detail`. The estimator raises `ValueError` or
`NotImplementedError` for these options.

### RD plot data

Import `rdplot` from `stataflow.compat.stata`. It returns data for plotting.
The cutoff estimate and its uncertainty come from `rdrobust`.

```python
import numpy as np
import pandas as pd
from stataflow.compat.stata import rdplot

rng = np.random.default_rng(818)
x = rng.uniform(-12, 10, 240)
y = 6 + 0.2 * x + (x >= 0) + rng.normal(size=len(x))
data = pd.DataFrame({"x": x, "y": y})
plot = rdplot(data, y="y", x="x", c=0, p=2, binselect="qsmv")
print(plot["info"])
print(plot["bins"][["mean_x", "mean_y", "se_y", "N"]].head())
for side, line in plot["fit"].groupby("side"):
    print(side, line[["x", "y"]].head())
```

The helper removes observations with missing outcomes, running values or
covariates before choosing the ranges. It requires at least 20 complete
rows, a finite cutoff strictly within the range of `x`, and at least
`p + 1` distinct running values with positive kernel weight on each side.
Values at the cutoff enter the right side.

| Output | Interpretation |
|---|---|
| `info` | `N_l` and `N_r` count screened observations. `J_star_l` and `J_star_r` give selected bin counts, including empty bins. `h_l` and `h_r` are curve bandwidths. |
| `bins` | Occupied bins ordered by running value. The zero-based `bin_id` restarts on each side and can skip empty bins. Use `mean_x < c` to select the left side. Bounds are `x_min` and `x_max`. A singleton has missing `se_y`. |
| `fit` | 500 fitted coordinates on each side. Draw the two `side` groups separately so a line does not bridge the cutoff. |

Both selectors mimic outcome variability. The default `esmv` uses equal
widths. `qsmv` uses empirical quantiles with Stata's midpoint rule at
integer ranks. When the share of repeated values reaches 20% on either
side, the automatic selector uses a polynomial estimate of conditional
variance. Supply
`nbins=12` or `nbins=(10, 15)` for positive integer counts. Omit `nbins`
to select automatically. A constant outcome on one side gives one bin
there. Only occupied bins require storage, even when the selected count
greatly exceeds the sample size. If automatic selection has zero estimated
noise or exceeds the limit of `2**53 - 1` bins per side, choose a smaller
manual count.

The curve uses a nonnegative integer order `p` (default 4) and a uniform,
triangular or Epanechnikov kernel. A positive scalar or pair of bandwidths
`h` limits the curves. Bin summaries still use the full screened sample.
With `covs`, the curves share covariate slopes evaluated at the sample
means. The bin means and standard errors summarize fitted values from
a separate regression with bin indicators. The wrapper warns about the
different adjustments. If a covariate duplicates the local polynomial,
the adjusted curve is unidentified and Python raises `ValueError`.

[Stata 17 tests](../../tests/stata_validation/test_rdplot.py) use `rdplot`
10.0.0 with double storage on synthetic and public Senate data. They compare
both selectors, occupied bin IDs, counts, bounds, means, available standard
errors and fitted curves reconstructed from the saved Stata coefficients.
They also cover repeated running values, all three kernels, manual counts,
unequal bandwidths and covariates. [Python tests](../../tests/test_rdplot.py) check scale
changes, sparse partitions and invalid inputs. At exact boundaries and on
very small scales, results can differ from the ado because Python works
in relative units without a fixed `1e-8` expansion of ranges or bandwidths.
Extremely fine partitions and rank-deficient fits are outside these live
comparisons. Custom mass-point options and Stata graphics options are
unsupported.

## Alignment Evidence

### Frozen strict alignments

The July 2026 release aggregate includes `3/3` strict RD comparisons. Its
maximum coefficient relative deviation is `9.23e-8`; its maximum standard-error
relative deviation is `2.96e-8`.

- `rdrobust prestige run, c(0) h(5000)` on the public Prestige fixture.
- `rdrobust vote margin, c(0) h(15)` on the public Senate fixture.
- `rdrobust vote margin, c(0) h(15) vce(hc0) kernel(uniform)`.

These compare `tau_cl`, `tau_bc`, `se_tau_cl`, and `se_tau_rb`. Aggregate
values are traceable to
[`evidence-summary.json`](../../research/results/validation/evidence-summary.json).

### Reproducible Stata 17 comparisons

The [automatic bandwidth tests](../../tests/stata_validation/test_rd_bandwidth.py)
run all ten selectors on synthetic data and the public Senate data. Each
selector is checked twice per sample, first with its default kernel and then
with observation weights, a covariate, an Epanechnikov kernel and clustered
inference. Additional cases cover higher-order bias fits, regularization,
NN clustering, quartic fits, redundant controls, unequal left and right bandwidths, fuzzy RD with sharp
bandwidths, ties, the pilot lower bound and the small-sample rule.

The [fixed bandwidth tests](../../tests/stata_validation/test_rd_inference.py)
use a synthetic fuzzy design and the Senate data with a covariate across
all four supported variance estimators. The comparisons check bandwidths,
sample counts, both estimates, both standard errors, confidence limits,
p-values, side-specific limits, bias components and fuzzy first stages where
applicable. The target is a relative error below `1e-6` with zero absolute
tolerance. These tests were run with Stata 17 and community `rdrobust`
10.0.0 dated 2025-06-30.

## Core Implementation

`src/stataflow/estimators/rdrobust.py` (`RDRobust`)
