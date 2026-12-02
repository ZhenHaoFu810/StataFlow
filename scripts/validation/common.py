"""Shared helpers for validation runner scripts."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


FAMILY_TESTS = {
    "linear": [
        "tests/stata_validation/test_builtin_commands.py::test_regress_robust",
        "tests/stata_validation/test_builtin_commands.py::test_xtreg_fe_robust",
        "tests/stata_validation/test_builtin_commands.py::test_areg_cluster",
        "tests/stata_validation/test_additional_paths.py::test_analytic_weights_and_listwise_deletion",
        "tests/stata_validation/test_additional_paths.py::test_unbalanced_within_regression",
    ],
    "hdfe": [
        "tests/stata_validation/test_community_commands.py::test_reghdfe_cluster",
        "tests/stata_validation/test_additional_paths.py::test_ppmlhdfe_exposure",
    ],
    "iv": [
        "tests/stata_validation/test_builtin_commands.py::test_ivregress_2sls_robust",
        "tests/stata_validation/test_additional_paths.py::test_ivregress_cluster",
        "tests/stata_validation/test_additional_paths.py::test_ivreghdfe_nested_cluster",
    ],
    "glm": [
        "tests/stata_validation/test_builtin_commands.py::test_logit_robust",
        "tests/stata_validation/test_builtin_commands.py::test_poisson_robust",
        "tests/stata_validation/test_additional_paths.py::test_probit_robust_likelihood",
        "tests/stata_validation/test_additional_paths.py::test_poisson_cluster",
    ],
    "did": [
        "tests/stata_validation/test_community_commands.py::test_did_imputation_calendar_cohort",
        "tests/stata_validation/test_community_commands.py::test_csdid_calendar_cohort",
        "tests/stata_validation/test_additional_paths.py::test_eventstudyinteract_cluster",
        "tests/stata_validation/test_additional_paths.py::test_weighted_did_cross_period_covariance",
    ],
    "rd": [
        "tests/stata_validation/test_community_commands.py::test_rdrobust_fixed_bandwidth",
        "tests/stata_validation/test_additional_paths.py::test_rdrobust_repeated_running_values",
    ],
}


def run_family_suite(family: str) -> int:
    if family not in FAMILY_TESTS:
        raise ValueError(f"Unknown validation family: {family}")

    cmd = [sys.executable, "-m", "pytest", *FAMILY_TESTS[family], "-v"]
    result = subprocess.run(cmd, check=False)

    output_dir = Path("research/results/validation")
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / f"{family}-runner.json"
    summary_path.write_text(
        json.dumps(
            {
                "family": family,
                "command": cmd,
                "returncode": result.returncode,
                "tests": FAMILY_TESTS[family],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return result.returncode
