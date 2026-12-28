# Support matrix for `csdid`

**Beta — panel estimator.** StataFlow estimates the average treatment effect
on treated units (ATT) for each cohort and period, then aggregates those
effects using the Callaway–Sant’Anna approach. The reference implementation
is the Stata community command `csdid`.

## Fit a model

```python
from stataflow.compat.stata import csdid

model = csdid(
    data, y="y", id="county_id", time="year",
    first_treat="adoption_year", method="dripw", xvars=["income"],
    cluster="state_id", notyet=True,
)
event = model.result
overall = model.estat("simple")
print(overall.summary())
```

The wrapper returns a fitted `CSDID` object. Each call to `model.estat()`
returns a `ResultSchema`. By default, `model.result`, `model.summary()` and
`model.display()` use the event study.

## Inputs and estimation sample

| Parameter | Accepted input |
|---|---|
| `data` | A pandas DataFrame with one row per unit and period. |
| `y` | Name of the numeric outcome column. |
| `id` | Unit identifier column. |
| `time` | Period column with integer-valued labels, including values such as `2004.0`. |
| `first_treat` | A positive first-treatment period in the same units as `time`, or zero for never-treated units. The value must be constant within unit. |
| `method` | `"reg"` (default) for regression adjustment, `"dripw"` for logit propensity scores and regression, or `"drimp"` for inverse probability tilting and weighted regression. |
| `xvars` | List of numeric covariate names, optional for `"reg"` and required for both doubly robust methods. |
| `vce` | Omit or set to `"cluster"`. |
| `cluster` | Cluster column, constant within unit. Defaults to `id`. At least two clusters must contribute to the fit. |
| `notyet` | Boolean, default `False`. All three methods support this option. |

Rows with missing values in any selected column are excluded. Each comparison
uses only units observed at both its baseline and target periods. Covariates
come from the baseline. The sample mask preserves input order and marks the
union of rows used by estimable comparisons. Units treated at or before the
first observed period are excluded.

The smallest observed time gap defines the period grid. The panel may have
missing periods or missing unit-period rows. All observed periods must lie on
the grid. Pre-treatment comparisons use adjacent grid periods. After adoption,
the baseline stays at the last grid period before treatment. A comparison
without paired treated units or paired controls contributes no estimate.

The default control group consists of never-treated units. With `notyet=True`,
the controls also include cohorts treated strictly after both the focal
cohort and the target period. When no never-treated units exist, the model
automatically uses these later cohorts. Check `model.result.did.control_group`
to see which rule was used.

## Results and inference

Choose `aggtype` on `model.estat(aggtype)`. Passing it to `csdid()` raises
`ValueError`.

| Aggregation | Interpretation |
|---|---|
| `"event"` | Effects by time relative to adoption. `Pre_avg` and `Post_avg` give equal weight to the available horizons on each side. |
| `"simple"` | Overall post-treatment ATT, weighted by each selected comparison’s paired treated count. |
| `"group"` | Post-treatment ATT for each cohort, weighted by paired treated counts. |
| `"calendar"` | Post-treatment ATT for each calendar period, weighted by paired treated counts. |
| `"pretrend"` | Joint Wald chi-square test of the pre-treatment cohort-period effects. The `did` field contains `pretrend_stat`, `pretrend_df` and `pretrend_pvalue`. |

Effect tables include coefficients, clustered standard errors, z-statistics,
two-sided p-values, 95% confidence intervals and covariance matrices. The
influence functions account for estimation of the cohort weights and any
first-stage regressions. The event covariance follows `csdid_estat` 1.6,
which reports separate blocks for averages and horizons. The zero entries
between these blocks do not establish independence. Group and calendar
tables include individual terms and omit Stata's `GAverage` and `CAverage` rows.

For the joint pretrend test, read `fit.model_stat`, `fit.model_df_num` and
`fit.model_pvalue`. The F-test fields and denominator degrees of freedom
are unset for this chi-square test.

### Exact-zero effects

When some cohort-period estimates are exactly zero and others are nonzero,
`csdid_estat` 1.6 excludes the exact zeros from its aggregations and pretrend
test. StataFlow applies the same rule. The summary and
`result.diagnostics.warnings` list excluded pairs. A tiny nonzero estimate
still enters the calculation. If all estimates are zero, StataFlow retains
all estimable cells and flags this Python extension in the diagnostics.

This rule can change the quantity being estimated. With five equally sized
post-treatment cells containing 0, 7, 0, 0 and 0, `estat("simple")` reports
7. The weighted mean over all five cells is 1.4. To recover that point
estimate on a fitted model, the following example uses the internal
`_group_time_att` mapping of each cohort and period to its ATT and paired
treated count. The mapping is available in memory and may change in future
versions.

```python
cells = [cell for (g, t), cell in model._group_time_att.items() if t >= g]
if not cells:
    raise ValueError("No post-treatment comparisons are available.")
mean = sum(att * count for att, count in cells) / sum(count for _, count in cells)
```

The standard error reported by `estat("simple")` applies only to the
selected-cell estimate. Recomputing the point estimate alone does not
produce a standard error for the all-cell mean.

## Limits and errors

- A failed propensity fit, a constant covariate or a rank-deficient first
  stage raises `ValueError` with the affected cohort and period. Stata may
  omit a nearly dependent column in cases where Python asks you to remove or
  recode it. If a variable has a very large offset or tiny units, check the
  units and consider centering or rescaling it before fitting.
- With pre-treatment comparisons but a singular covariance matrix,
  `estat("pretrend")` raises `ValueError`. Other estimable aggregations
  remain available. With no pre-treatment comparisons the test has zero
  degrees of freedom and missing statistic and p-value. A post-treatment
  aggregation requires at least one estimable post-treatment comparison.
- Repeated cross sections, `method="ipw"`, wild bootstrap, custom windows,
  long differences and propensity trimming options are unsupported.
  Recognized unimplemented options raise `NotImplementedError`. Unknown
  options and unsupported methods raise `ValueError`.

The rank check uses pivoted QR after removing the intercept. Each remaining
column must contribute residual variation greater than both `1e-9` times its
original sum of squares and `1e-19`. Analytic weights are normalized to mean
one. These thresholds reproduce observed Stata 17 rank transitions for the
tested designs. Near this boundary Stata's first-stage optimizer can fail to
converge, so numerical agreement is unverified in those cases.

## Validation

[Stata 17 comparison tests](../../tests/stata_validation/test_csdid_alignment.py)
exercise all three methods on the public EZUNEM panel and two synthetic
panels. One synthetic panel has missing outcomes and covariates, later-treated
controls and custom clusters. The other has no never-treated cohort and a
gap in the calendar. A separate regression case mixes exact-zero and nonzero
effects with nonzero sampling variances. The tests compare sample membership, counts, cohort-period
effects and standard errors, all reported aggregate terms and their covariance
matrices, and the pretrend test. Relative errors must be below `1e-6` with
zero absolute tolerance. A separate rank test compares the control and pooled
designs before and after rescaling the covariates in opposite directions.

[Python regression tests](../../tests/test_csdid.py) cover row permutations,
paired screening, treatment separation, singular inference and input errors.
The implementation lives in [csdid.py](../../src/stataflow/estimators/csdid.py)
and [_csdid_scores.py](../../src/stataflow/estimators/_csdid_scores.py).
