# Validation evidence

The [1.5.0 report](../../../VALIDATION.md) lists live Stata 17 comparisons separately from ordinary test results, measured coverage and additional sensitivity checks.

- [Release record](release-1.5.0.json) gives the command family, pytest ID, measured numerical comparisons, maximum relative error and field of each case. It includes source fingerprints, community ado versions and file digests, and the tested Python environments.
- [Benchmark data](benchmark-1.5.0.json) contains every timed run, traced peak allocations and named coefficients and standard errors on seeded inputs. See the [protocol and timing ranges](../../../docs/validation/performance-1.5.0.md).
- [Reproduction instructions](../../../docs/validation/reproducible-validation.md) explain the strict runner, reference precision and additional checks outside the scalar counts.

The [July 2026 summary](evidence-summary.md) and [matching JSON](evidence-summary.json) preserve the frozen StataFlow 1.2.0 results. The public comparison suite at the time contained ten cases. Version 1.4.0 contained 20. The inventories differ across releases and should be read separately.

Generated XML, local runner JSON and unfiltered Stata logs remain outside the public record. They may contain machine paths or license information.
