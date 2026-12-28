# ADR-0010 · DID imputation targets and group labels

Accepted on 2026-12-28 for the existing BJS estimator and wrapper. This corrects the aggregation, ordering and naming of estimates and supersedes the 1.4.0 convention for implicit treatment-weight horizons.

## Source and decision

The public community reference is Kirill Borusyak's `did_imputation.ado` dated 22 November 2023, also documented in the [option research notes](../research/did_imputation-options.md). Lines 74–101 of that release define the relative period and require integer differences for the unit time step. Lines 138–207 create weight targets, then expand by horizon only if requested. Lines 209–262 split these targets by the levels among treated observations and normalize each mean independently. Lines 441 onward retain the untreated observations and the union of needed treated observations before effective-count suppression.

- With no horizon option, an explicit treatment weight targets a single weighted mean across treated observations. Multiple weight variables create one target per variable. A group variable splits each target. The former implicit split by event time changed the quantity estimated.
- Use `allhorizons=True` to split a single target by nonnegative relative period. Keep periods that have a nonzero, nonmissing treatment weight. Multiple explicit weight variables remain incompatible with this split. The native `window` extension also selects horizons.
- Use the reference names and order for coefficients, covariance rows and saved weights. For example, `tau`, `tau_w1` and `tau_w2`, or `tau0_1`, `tau0_2`, `tau1_1`, `tau1_2`. Group levels come from treated observations. The [effective sample rule](ADR-0007-did-imputation-effective-sample.md) applies separately to each target.
- Both the point estimate and the variance calculation use the same weights on treated rows. A weighted sum leaves the treatment weights unnormalized. Missing or zero treatment weights do not disqualify rows used to learn untreated outcomes. Generated treatment indicators, event times and outcome predictions must not overwrite user variables.

## Untreated values in a pooled weight column

The ado initializes its variance weights from all rows of each pooled weight variable. With an initial vector `w`, design `X` and untreated subset `C`, the adjustment solves `X_C' a = -X' w` for the minimum-norm correction. The final untreated entries equal `w_C + a`. This can retain a component of `w_C` orthogonal to the untreated design. It affects saved weights and cluster scores, while the treatment effect itself uses only treated rows. If the user intends to weight treated rows alone, set untreated entries to zero. Horizon indicators do that automatically. The returned diagnostics flag nonzero untreated initialization.

## Identification and fitted state

The nuisance regression and weight calculation use the same within-unit design, scale factors and inverse. The columns for group intercepts and slopes are identified by position, independently of the user's variable names. Only imputable rows needed by at least one treatment target are included in the check for new directions outside the untreated design. If these rows increase the rank, the target is unidentified. The reference returns `r(481)` on both the unit-slope and time-slope examples in the [slope tests](../../tests/stata_validation/test_did_slopes.py).

Rows outside the estimation sample have missing saved weights. A successful refit clears attributes for effects or weights that were not requested again. [Independent projection and support tests](../../tests/test_did_identification.py)

## Migration

Existing weighted analyses should be refit. To recover a weighted event profile specify `allhorizons=True` and match the old `weight_h0` label to `tau0`, continuing by period. For a pooled analysis use the default and read `tau`. Review the full covariance for linear combinations of groups or periods.

## Evidence

The [target comparisons](../../tests/stata_validation/test_did_targets.py) exercise synthetic and JTRAIN panels with the original Stata command. They compare names, sample flags, coefficients, standard errors and the full joint covariance. The [ordinary tests](../../tests/test_did_targets.py) also check direct weighted identities, changes to row and variable names, missing values and invalid periods. The [command matrix](../command-support-matrix/did-imputation.md) records interpretation and solver limits.
