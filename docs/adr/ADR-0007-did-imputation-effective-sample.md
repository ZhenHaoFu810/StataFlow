# ADR-0007 · Minimum effective sample in DID imputation

## Decision

The Stata-compatible command and the native estimator apply a default `minn` of 30. Passing `None` selects the same default. An explicit nonnegative integer sets the threshold, and zero disables this filter. Users who previously relied on small groups being returned by default can request `minn=0`. Inference from a few effective treated observations can be unreliable.

The target is the 22 November 2023 release of the Borusyak, Jaravel and Spiess `did_imputation` ado. Part 4 screens each treatment-effect term on the imputable sample using the reciprocal of the sum of squared, normalized absolute treatment weights. For equal weights the effective sample is the count of treated observations. An effective sample equal to the threshold qualifies.

The estimation sample is established before this filter. If some effects qualify, the result retains all requested terms in order. An omitted term has `is_omitted=True`, a zero coefficient and a zero covariance row and column. Its zero is a placeholder. If all treatment effects are suppressed by the threshold, Python raises `ValueError` under the existing nonempty-effect contract. The reference ado instead reports its `e(droplist)` alongside an all-zero table. The Python error identifies the threshold and the affected terms.

Version 1.3.1 defaulted to no screening and compared an explicit threshold to a raw row count. For a term supported by 23 unit weights and one weight of 50, the effective size is about 2.11 despite the presence of 24 rows. With `minn=20` that term must be suppressed. This decision applies to the treatment terms selected by the estimator. The existing choice of terms for `wtr` and `hetby` is a separate API contract.

With `allhorizons=True` the ado discovers event periods from treated observations with nonzero, nonmissing target weights. Only one target-weight variable is accepted with this option. Once a period has been selected, an effect suppressed by `minn` retains its column in saved weights. The column contains zero on screened-in rows and missing values on rows excluded by the initial data screen.
