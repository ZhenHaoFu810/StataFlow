# Validation Evidence

This directory contains the reviewed, public record of StataFlow's Stata 17
validation.

- `evidence-summary.md` provides the human-readable command, dataset, and
  evidence overview.
- `evidence-summary.json` provides the same evidence in machine-readable form,
  including the frozen July 2026 StataFlow 1.2.0 release results.

The July 2026 release included ten reproducible public comparison cases.
StataFlow 1.4.0 includes 20 cases covering all 14 estimation commands. They
generate deterministic synthetic data and compare Stata 17 and Python results,
including coefficients, standard errors and scenario-specific fields. Running
them requires a licensed Stata 17 installation and the community commands used
by the chosen cases. [Reproduction steps](../../../docs/validation/reproducible-validation.md)

The larger development-time validation archive is intentionally not published.
Only reviewed aggregate results and reproducible public cases are included.
