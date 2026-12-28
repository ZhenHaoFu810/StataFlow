# Contributing to StataFlow

Thank you for your interest in contributing to StataFlow. This project has a
specific goal — reproducing Stata 17 estimation results in Python with
field-level validation — so contributions follow a stricter process than a
typical statistics library. Please read this guide before opening a pull
request.

## Scope

StataFlow is not a generic statistics library. Every public capability must
be validated through field-level Stata 17 comparison.
Contributions that add estimation features without validation evidence cannot
be merged.

## Research before implementation

No new public command or estimator option may be implemented without a
research archive. Before writing code:

1. Identify the rule source for every behavior you intend to reproduce —
   either the official Stata manual or public community source code (e.g.,
   published `reghdfe`/`csdid` source).
2. Document the source-to-Python mapping: formulas, degrees-of-freedom
   conventions, sample-screening rules, and defaults.
3. Open an issue describing the planned work and the research basis, so the
   design can be reviewed before implementation starts.

## Tests first

Write tests before (or alongside) implementation code:

- **Synthetic / controlled cases** — formula checks, degrees of freedom,
  sample screening, and edge cases with deterministic seeded fixtures
  (`np.random.default_rng(seed)`).
- **Real public datasets** — field-level comparison against Stata 17 on openly
  available data where the capability changes estimation behavior.

Field-level comparisons must use relative tolerance `< 1e-6` for coefficients,
standard errors, test statistics, R-squared, RMSE, F-statistics, and degrees
of freedom.

## Stata-required validation

Stata validation cases compare Python output against Stata 17 logs and require
a local Stata 17 installation. If you do not have Stata, you can still
contribute: write the unit/integration tests and the reproducible validation
case, then note in your PR that a maintainer with local Stata must execute the
comparison. A command is complete only when both the synthetic and real-data
evidence lines pass.

Use `assert_stata_close` from `tests/stata_validation/test_utils.py` for
numeric arrays and scalars. For a labeled scalar, you can also use
`tolerance_close` and assert its returned flag. Give each check a useful
field name. The strict runner requires at least one measured comparison
per passing case. Check labels, sample membership, omitted terms and
unavailable diagnostics separately. Register new cases once in
`scripts/validation/common.py` and run the [strict comparison suite](docs/validation/reproducible-validation.md).

Never weaken tolerances or replace field-level comparison with visual
inspection to make a test pass.

## Public and private evidence boundaries

- Public evidence (validation summaries, exported test fixtures, public
  datasets) must be reproducible from the public repository and must not
  reference private machine paths or proprietary data.
- Do not commit internal audit artifacts, raw Stata logs containing local
  paths, proprietary datasets, credentials, tokens, or Stata license
  information.
- Before opening a pull request, inspect the tracked files and public diff for
  private paths, generated logs, local environment details, and files unrelated
  to the proposed change.

## Code conventions

- Python 3.10+, Google-style docstrings, type hints on public functions.
- English for all code comments and docstrings.
- Missing values: drop any row with missing values in `y`, `x`, weights,
  cluster, fixed-effect, or IV variables before fitting (hard alignment rule
  with Stata).
- Stata-compatible wrappers capture unknown arguments via `**kwargs` and must
  raise `ValueError` (or `NotImplementedError` for known-but-unimplemented
  options). Never silently ignore unsupported parameters.

## Pull request checks

Every PR is gated by CI, which runs:

- `ruff check src tests scripts examples`, `ruff format --check src tests scripts examples` and `mypy src`. The type check includes every estimator.
- Import smoke test
- Unit and integration tests:
  `python -m pytest tests/ --ignore=tests/stata_validation`
- Reproducible Stata validation case collection check (no Stata execution)
- All nine example smoke scripts in `examples/` (no network, no Stata)
- Source distribution build, wheel build from that archive, strict Twine checks and a clean installation running an example

Before opening a PR, please run locally:

```bash
pip install -e ".[dev]"
python -m pytest tests/ -v --ignore=tests/stata_validation
python scripts/validation/run_validation_all.py --strict  # requires Stata 17 and community commands
python examples/demo_regress.py
python examples/demo_panel_fe.py
python examples/demo_reghdfe.py
python examples/demo_ivregress_2sls.py
python examples/demo_ivreghdfe.py
python examples/demo_glm.py
python examples/demo_ppmlhdfe.py
python examples/demo_did.py
python examples/demo_rdrobust.py
```

## Reporting issues

Use GitHub Issues for bugs and feature requests. Include a minimal reproducible
example, the StataFlow version, and — where relevant — the Stata output you
expected. For security vulnerabilities, do not open a public issue; see
[SECURITY.md](SECURITY.md).

## Code of conduct

Participation in this project is governed by the
[Code of Conduct](CODE_OF_CONDUCT.md).
