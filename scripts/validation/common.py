"""Run the public comparisons and record per-case evidence for each family."""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from itertools import product
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _nodes(module: str, case: str, *params: tuple[str, ...]) -> list[str]:
    """List precise pytest IDs, including each expected parameter combination."""
    node = f"tests/stata_validation/test_{module}.py::test_{case}"
    return [f"{node}[{'-'.join(values)}]" for values in product(*params)] if params else [node]


_PANEL = ("synthetic", "grunfeld")
_IV = ("synthetic", "card")

FAMILY_TESTS = {
    "linear": [
        *_nodes("builtin_commands", "regress_robust"),
        *_nodes("builtin_commands", "xtreg_fe_robust"),
        *_nodes("builtin_commands", "areg_cluster"),
        *_nodes("additional_paths", "analytic_weights_and_listwise_deletion"),
        *_nodes("additional_paths", "unbalanced_within_regression"),
        *_nodes("panel_inference", "factor_sample", ("regress", "xtreg", "areg"), _PANEL),
        *_nodes("panel_inference", "panel_inference", ("within",), _PANEL),
        *_nodes("panel_rank", "panel_rank", _PANEL),
        *_nodes("panel_inference", "linear_margins", _PANEL),
        *_nodes("factor_layout", "factor_layout", _PANEL),
        *_nodes("factor_support", "unavailable_contrasts", _PANEL),
        *_nodes("ols_inference", "regress_inference", _PANEL),
        *_nodes("ols_inference", "regress_covariance_rank"),
        *_nodes("ols_inference", "regress_large_origin_and_perfect_fit"),
    ],
    "hdfe": [
        *_nodes("community_commands", "reghdfe_cluster"),
        *_nodes("additional_paths", "ppmlhdfe_exposure"),
        *_nodes("slope_absorption", "heterogeneous_slopes", _PANEL),
        *_nodes("factor_support", "singleton_reference_levels", _PANEL),
        *_nodes(
            "ppml_inference",
            "ppml_inference",
            ("robust", "ols_alias", "cluster", "two_way", "few_clusters", "three_fe", "screened", "ships", "county"),
        ),
        *_nodes("ppml_inference", "ppml_factor_margins"),
        *_nodes("panel_inference", "factor_sample", ("reghdfe",), _PANEL),
        *_nodes(
            "panel_inference",
            "panel_inference",
            ("weighted", "cluster", "weighted_cluster", "disconnected", "dkraay"),
            _PANEL,
        ),
    ],
    "iv": [
        *_nodes("builtin_commands", "ivregress_2sls_robust"),
        *_nodes("additional_paths", "ivregress_cluster"),
        *_nodes("additional_paths", "ivreghdfe_nested_cluster"),
        *_nodes("panel_inference", "factor_sample", ("ivregress", "ivreghdfe"), _PANEL),
        *_nodes("iv_inference", "ivregress_inference", _IV),
        *_nodes("iv_inference", "ivregress_multiple_endogenous"),
        *_nodes("iv_inference", "ivreghdfe_gmm_inference", _IV),
        *_nodes("iv_inference", "ivreghdfe_rank_and_cluster_corrections"),
        *_nodes("iv_inference", "ivreghdfe_card_three_clusters"),
        *_nodes("iv_inference", "stock_yogo_size_critical_values"),
        *_nodes("iv_inference", "ivreghdfe_two_fixed_effects"),
        *_nodes("iv_inference", "iv_scale_and_identification"),
        *_nodes("iv_inference", "ivreghdfe_indefinite_two_way_covariance"),
    ],
    "glm": [
        *_nodes("builtin_commands", "logit_robust"),
        *_nodes("builtin_commands", "poisson_robust"),
        *_nodes("additional_paths", "probit_robust_likelihood"),
        *_nodes("additional_paths", "poisson_cluster"),
        *_nodes("glm_inference", "glm_model_inference"),
        *_nodes("glm_inference", "poisson_large_counts"),
        *_nodes("glm_inference", "glm_core_normalized_weights"),
        *_nodes("glm_inference", "glm_transformed_inference"),
        *_nodes("glm_inference", "glm_factor_margins"),
    ],
    "did": [
        *_nodes("community_commands", "did_imputation_calendar_cohort"),
        *_nodes("did_imputation_alignment", "did_imputation_complete_output"),
        *_nodes("did_targets", "did_targets", ("synthetic", "jtrain")),
        *_nodes("did_slopes", "did_slopes", ("synthetic", "ezunem")),
        *_nodes("community_commands", "csdid_calendar_cohort"),
        *_nodes("additional_paths", "eventstudyinteract_cluster"),
        *_nodes("additional_paths", "weighted_did_cross_period_covariance"),
        *_nodes("csdid_alignment", "csdid_aligned", ("synthetic", "ezunem", "all_treated"), ("reg", "dripw", "drimp")),
        *_nodes("csdid_alignment", "csdid_control_rank"),
        *_nodes("csdid_alignment", "csdid_exact_zero_selection"),
        *_nodes(
            "event_inference", "event_inference", ("ols", "cluster", "weighted", "controls"), ("synthetic", "ezunem")
        ),
    ],
    "rd": [
        *_nodes("rd_bandwidth", "rd_auto_bandwidth", ("synthetic", "senate")),
        *_nodes("rdplot", "rdplot", ("synthetic", "senate")),
        *_nodes("community_commands", "rdrobust_fixed_bandwidth"),
        *_nodes("additional_paths", "rdrobust_repeated_running_values"),
        *_nodes("rd_inference", "rd_inference", ("nn", "hc0", "cluster", "nncluster"), ("synthetic", "senate")),
    ],
}


def _read_results(report: Path) -> list[dict]:
    cases = []
    for element in ET.parse(report).iter("testcase"):
        name = element.get("name", "")
        module = element.get("classname", "").replace(".", "/")
        case: dict = {"node": f"{module}.py::{name}", "status": "passed"}
        for prop in element.findall("properties/property"):
            key = prop.get("name")
            value = prop.get("value", "")
            if key == "compared_values":
                case[key] = int(value)
            elif key == "max_relative_error":
                if math.isfinite(error := float(value)):
                    case[key] = error
            elif key == "largest_error_field":
                case[key] = value
        for tag, status in (("error", "error"), ("failure", "failed"), ("skipped", "skipped")):
            detail = element.find(tag)
            if detail is not None:
                case.update(status=status, reason=detail.get("message", ""))
                break
        cases.append(case)
    return cases


def run_family_suite(family: str, *, strict: bool = False) -> int:
    """Run one family and require an exact inventory, optionally failing on any skip."""
    if family not in FAMILY_TESTS:
        raise ValueError(f"Unknown validation family: {family}")
    expected = FAMILY_TESTS[family]
    report = PROJECT_ROOT / "stata/output/stata_validation" / f"{family}-{uuid4().hex}.xml"
    report.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "pytest", *expected, "-v", "-rs", f"--junitxml={report}"]
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT_ROOT / "src"), env.get("PYTHONPATH")]))
    result = subprocess.run(cmd, cwd=PROJECT_ROOT, env=env, check=False)
    try:
        cases = _read_results(report)
    except (ET.ParseError, OSError, ValueError) as exc:
        print(f"Cannot read comparison report for {family}: {exc}", file=sys.stderr)
        cases = []

    actual = Counter(case["node"] for case in cases)
    inventory_ok = bool(expected) and actual == Counter(expected)
    # A test can return normally without comparing anything, for example
    # when an unexpectedly empty result is zipped with its reference.
    unverified = [
        case["node"]
        for case in cases
        if case["status"] == "passed"
        and not (
            case.get("compared_values", 0) > 0
            and 0 <= case.get("max_relative_error", float("inf")) < 1e-6
            and case.get("largest_error_field")
        )
    ]
    totals = Counter(case["status"] for case in cases)
    counts = {key: totals[key] for key in ("passed", "failed", "error", "skipped")}
    if result.returncode or counts["failed"] or counts["error"]:
        status = "failed"
    elif not inventory_ok or counts["skipped"] or unverified:
        status = "incomplete"
    else:
        status = "passed"
    rc = result.returncode or int(status == "failed" or not inventory_ok or (strict and status != "passed"))

    output_dir = PROJECT_ROOT / "research/results/validation"
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / f"{family}-runner.json"
    summary = {
        "family": family,
        "status": status,
        "strict": strict,
        "command": cmd,
        "pytest_returncode": result.returncode,
        "returncode": rc,
        "tests": expected,
        "counts": counts,
        "cases": cases,
        "unverified": unverified,
        "missing": list((Counter(expected) - actual).elements()),
        "unexpected": list((actual - Counter(expected)).elements()),
    }
    summary_path.write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"{family}: {status} ({counts['passed']}/{len(expected)} passed). Details in {summary_path}")
    return rc


def main(family: str | None = None) -> int:
    """Handle the shared family and all-family command lines."""
    parser = argparse.ArgumentParser(description="Run Stata 17 field comparisons")
    parser.add_argument(
        "--strict", action="store_true", help="Reject skipped cases and missing numerical comparison records"
    )
    args = parser.parse_args()
    families = [family] if family else list(FAMILY_TESTS)
    codes = [run_family_suite(name, strict=args.strict) for name in families]
    return int(any(codes))
