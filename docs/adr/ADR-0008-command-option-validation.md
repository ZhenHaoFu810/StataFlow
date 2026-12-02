# ADR-0008 · Command options for clustering and confidence intervals

## Decision

The Stata-compatible commands `regress`, `xtreg_fe`, `areg`, `reghdfe`, `ivregress_2sls`, and `ivreghdfe` already accept an inline clustering declaration. For example, `vce="cluster firm"` requests the same inference as `vce="cluster", cluster="firm"`. If a caller supplies both forms with different variables, the wrapper raises `ValueError` and identifies both declarations. Earlier versions silently used the inline variable. Callers combining defaults and keyword overrides should select a single source for the cluster name. Matching declarations still work. The estimator-specific limits on the number of cluster dimensions continue to apply.

`regress`, `xtreg_fe`, and `areg` accept `level` as a numeric percentage from 10 through 99.99 with at most two decimal places. The default is 95. Stata 17 rejects values outside that range and excess precision with return code 198. For instance, use `level=95` for a 95% interval. StataFlow raises `ValueError` before fitting when a value is invalid.

## Evidence

The limits match the Stata 17 installed help for `level` and direct calls to all three estimation commands on the bundled auto dataset. Each accepted 10 and 99.99 and rejected 9.99, 50.123, 75.999, 99.991, 100, and a missing value. The Python option tests compare agreeing cluster declarations through each public wrapper and exercise both confidence-level bounds. [Option regression tests](../../tests/test_compat_stata_options.py)

For each of the three linear commands, the same options were also compared with Stata 17 at 10%, 95.55%, and 99.99% on a 120-row synthetic panel and the 200-row Grunfeld panel. All 18 fits agreed on sample size. The largest relative difference across the slope, clustered standard error, and two interval endpoints was below 1.2e-12.
