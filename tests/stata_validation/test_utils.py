"""Utilities for reproducible Stata-Python validation cases.

This module is deliberately self-contained. The internal comparison archive
contains pre-generated Stata logs, vendor mirrors, and audit expectations, so
it is not part of the public repository. Everything here works from
synthetic data, public datasets and ``.do`` text produced at run time.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from stataflow.stata_runner import StataRunner

# Project paths. Stata artifacts (.dta inputs, .do/.log outputs) stay under
# the project stata/ tree per project convention; directories are created on
# demand so the cases also work in a fresh checkout.
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
PROJECT_STATA_OUTPUT = PROJECT_ROOT / "stata" / "output" / "stata_validation"
PROJECT_STATA_CASES = PROJECT_ROOT / "stata" / "cases" / "stata_validation"

# Project-standard field-level tolerance.
DEFAULT_RTOL = 1e-6
DEFAULT_ATOL = 0.0

_RESULT_LINE = re.compile(r"^(B|SE|E)_([^\s=]+)=(.*)$")
_NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
_STATA_VERSION_LINE = re.compile(r"^STATAFLOW_STATA_VERSION\s+(\d+)(?:\.\d+)?$")


def stata_float(raw: str) -> float:
    """Parse one finite number, rejecting ordinary and extended missing values.

    Stata displays numbers below 1 as ``.9318`` (and negative ones as
    ``-.9318``); both forms are accepted.
    """
    raw = raw.strip()
    if not _NUMBER.fullmatch(raw) or not math.isfinite(value := float(raw)):
        raise ValueError(f"Expected a finite Stata number, received {raw!r}")
    return value


@dataclass
class ComparisonStats:
    """Count scalar comparisons, including individual entries in arrays."""

    count: int = 0
    max_relative_error: float = 0.0
    field: str = ""


# The validation suite installs a fresh accumulator for each pytest case.
_comparison_stats: ComparisonStats | None = None


def assert_stata_close(actual, expected, *, name: str = "value") -> None:
    """Check a nonempty scalar, vector or matrix under the same strict rule."""
    a, b = np.asarray(actual, dtype=float), np.asarray(expected, dtype=float)
    assert a.shape == b.shape and a.size, f"{name}: empty or different shapes {a.shape}, {b.shape}"
    for i, (observed, reference) in enumerate(zip(a.flat, b.flat, strict=True)):
        field = f"{name}[{i}]" if a.ndim else name
        ok, message = tolerance_close(float(observed), float(reference), name=field)
        assert ok, message


def tolerance_close(a, b, rtol: float = DEFAULT_RTOL, atol: float = DEFAULT_ATOL, name: str = "value"):
    """Check whether two scalars agree within relative/absolute tolerance."""
    if a is None or b is None or not math.isfinite(a) or not math.isfinite(b):
        return False, f"{name}: Python={a}, Stata={b}"

    diff = abs(a - b)
    rel_diff = diff / abs(b) if b else (0.0 if diff == 0 else math.inf)

    passed = diff < atol or rel_diff < rtol
    stats = _comparison_stats
    if stats is not None and passed:
        stats.count += 1
        if stats.count == 1 or rel_diff > stats.max_relative_error:
            stats.max_relative_error = float(rel_diff)
            stats.field = name
    msg = (
        f"{name}: Python={a:.17g}, Stata={b:.17g}, "
        f"abs_diff={diff:.2e}, rel_diff={rel_diff:.2e}, "
        f"{'PASS' if passed else 'FAIL'}"
    )
    return passed, msg


def parse_stata_major_version(log: str) -> int | None:
    """Return the major Stata release reported by the validation probe."""
    for line in log.splitlines():
        match = _STATA_VERSION_LINE.fullmatch(line.strip())
        if match:
            return int(match.group(1))
    return None


def write_case_data(data: pd.DataFrame, name: str) -> Path:
    """Write a synthetic case dataset under stata/cases/stata_validation."""
    PROJECT_STATA_CASES.mkdir(parents=True, exist_ok=True)
    dta = PROJECT_STATA_CASES / f"{name}.dta"
    data.to_stata(dta, write_index=False, version=118)
    return dta


def stata_coef_dump(varnames: list[str]) -> str:
    """Do-file snippet that prints precise ``B_<name>=`` / ``SE_<name>=`` lines."""
    names = " ".join(varnames)
    return (
        f"foreach v in {names} {{\n"
        '    di as txt "B_" "`v\'" "=" %24.16e _b[`v\']\n'
        '    di as txt "SE_" "`v\'" "=" %24.16e _se[`v\']\n'
        "}\n"
    )


# Do-file snippet that dumps every column of e(b) / sqrt(diag(e(V))) with
# full precision. Used for matrix-results commands (did_imputation, csdid).
STATA_MATRIX_DUMP = """
matrix b = e(b)
matrix V = e(V)
local names : colfullnames b
local i = 1
foreach name of local names {
    di as txt "B_" "`name'" "=" %24.16e b[1, `i']
    di as txt "SE_" "`name'" "=" %24.16e sqrt(V[`i', `i'])
    local ++i
}
"""


def run_stata_case(do_content: str, marker: str) -> dict:
    """Run a do-file through local Stata and parse the emitted markers.

    The case is considered complete only when the unique completion marker
    appears in the log; anything else is a hard failure (never a silent
    pass). Returns ``{"b": {...}, "se": {...}, "e": {...}, "log": str}``.
    """
    PROJECT_STATA_OUTPUT.mkdir(parents=True, exist_ok=True)
    # Restrict only this batch process. Fix solver and tie-breaking seeds,
    # leaving any explicit per-case overrides in the do-file in control.
    header = "if c(MP) set processors 1\nset seed 20261228\nset sortseed 20261228\n"
    result = StataRunner().run_do_file(header + do_content, output_dir=str(PROJECT_STATA_OUTPUT))
    if not result.succeeded:
        raise RuntimeError(f"Stata failed: {result.error_message}")
    log = result.output_content or ""
    if not log:
        raise RuntimeError("Stata produced no output")
    lines = [line.strip() for line in log.splitlines()]
    if marker not in lines:
        raise RuntimeError(
            f"Stata case did not complete: marker {marker!r} not found in log. "
            f"Inspect the log under {PROJECT_STATA_OUTPUT}."
        )

    parsed: dict = {"b": {}, "se": {}, "e": {}, "log": log}
    for stripped in lines:
        match = _RESULT_LINE.fullmatch(stripped)
        if match is None:
            continue
        prefix, name, raw = match.groups()
        field = f"{prefix}_{name}"
        target = parsed[prefix.lower()]
        if name in target:
            raise ValueError(f"Duplicate Stata result {field}")
        try:
            target[name] = stata_float(raw)
        except ValueError as exc:
            raise ValueError(f"Invalid Stata result {field}: {exc}") from exc
    return parsed


def assert_coef_alignment(
    py_coefficients,
    st: dict,
    rtol: float = DEFAULT_RTOL,
    se_rtol: float | None = None,
) -> None:
    """Compare Python coefficient rows against parsed Stata values by name.

    Compares both point estimates and standard errors for every Python
    coefficient row; Stata-side values are looked up by coefficient name, so
    ordering differences between the two implementations do not matter.

    ``se_rtol`` overrides ``rtol`` for standard errors only; point estimates
    are always compared at ``rtol``.
    """
    names = [row.name for row in py_coefficients]
    assert names and len(names) == len(set(names)), f"empty or duplicate Python terms: {names}"
    assert set(names) == st["b"].keys() == st["se"].keys(), (
        f"coefficient terms differ: Python={names}, Stata b={list(st['b'])}, SE={list(st['se'])}"
    )
    failures = []
    for row in py_coefficients:
        ok, msg = tolerance_close(row.beta, st["b"][row.name], rtol=rtol, name=f"beta[{row.name}]")
        if not ok:
            failures.append(msg)
        ok, msg = tolerance_close(row.std_err, st["se"][row.name], rtol=se_rtol or rtol, name=f"se[{row.name}]")
        if not ok:
            failures.append(msg)
    assert not failures, "\n".join(failures)
