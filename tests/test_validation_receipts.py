"""Regression tests for the public comparison script and its release gate."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from scripts.validation import common

from tests.stata_validation import test_utils as validation


@pytest.mark.parametrize("token", [".", ".a", ".z", "-.", "nan", "Inf", "-Inf", "1e309", "???", ""])
def test_expected_result_must_be_finite(token):
    """A Stata missing value must never turn into a numeric zero."""
    with pytest.raises(ValueError):
        validation.stata_float(token)


@pytest.mark.parametrize("token,expected", [(".9318", 0.9318), ("-.9318", -0.9318), ("-.42e-2", -0.0042), ("0", 0)])
def test_valid_stata_decimal_tokens(token, expected):
    assert validation.stata_float(token) == pytest.approx(expected)


@pytest.mark.parametrize("body", ["E_F=.", "E_F=2\nE_F=1", "E_F=1 extra", "E_F=", "E_F=.z", "E_F=nan"])
def test_invalid_markers_identify_the_bad_field(monkeypatch, tmp_path, body):
    result = SimpleNamespace(succeeded=True, output_content=f"{body}\nCASE_DONE")
    monkeypatch.setattr(validation, "PROJECT_STATA_OUTPUT", tmp_path)
    monkeypatch.setattr(validation.StataRunner, "run_do_file", lambda *a, **kw: result)
    with pytest.raises(ValueError, match="E_F"):
        validation.run_stata_case("", "CASE_DONE")


def test_validation_fixes_solver_randomness_in_a_private_stata_process(monkeypatch, tmp_path):
    commands = []

    def run(self, script, **kwargs):
        commands.append(script)
        return SimpleNamespace(succeeded=True, output_content="CASE_DONE")

    monkeypatch.setattr(validation, "PROJECT_STATA_OUTPUT", tmp_path)
    monkeypatch.setattr(validation.StataRunner, "run_do_file", run)
    validation.run_stata_case("regress y x", "CASE_DONE")
    assert "if c(MP) set processors 1" in commands[0]
    assert "set seed " in commands[0] and "set sortseed " in commands[0]
    assert commands[0].endswith("regress y x")


def test_full_term_names_preserved_in_logs(monkeypatch, tmp_path):
    body = "B_eq:1.g#c.x= .2\nSE_eq:1.g#c.x= .05\nCASE_DONE"
    result = SimpleNamespace(succeeded=True, output_content=body)
    monkeypatch.setattr(validation, "PROJECT_STATA_OUTPUT", tmp_path)
    monkeypatch.setattr(validation.StataRunner, "run_do_file", lambda *a, **kw: result)
    parsed = validation.run_stata_case("", "CASE_DONE")
    assert parsed["b"] == {"eq:1.g#c.x": 0.2}
    assert parsed["se"] == {"eq:1.g#c.x": 0.05}


def test_strict_relative_comparison_does_not_floor_tiny_references():
    assert not validation.tolerance_close(1e-25, 1e-30, atol=0)[0]
    assert not validation.tolerance_close(1e-25, 0, atol=0)[0]
    assert validation.tolerance_close(0, 0, atol=0)[0]
    assert validation.tolerance_close(1.0000001e-30, 1e-30, atol=0)[0]


def test_matrix_check_reports_numbers_and_the_largest_relative_error(monkeypatch):
    stats = validation.ComparisonStats()
    monkeypatch.setattr(validation, "_comparison_stats", stats)
    validation.assert_stata_close([[1, 2], [0, 3]], [[1, 2], [0, 3]], name="V")
    ok, _ = validation.tolerance_close(1.0000003e-80, 1e-80, name="tail")
    assert ok
    assert stats.count == 5
    assert stats.max_relative_error == pytest.approx(3e-7, rel=1e-7, abs=0)
    assert stats.field == "tail"


@pytest.mark.parametrize(
    "actual,reference",
    [
        ([[1, 2]], [1, 2]),
        ([], []),
        ([float("nan")], [float("nan")]),
        ([float("inf")], [float("inf")]),
        ([1e-100], [0]),
        ([1e-100], [1e-110]),
        ([1_000_001.0], [1_000_000.0]),
    ],
)
def test_matrix_check_cannot_broadcast_or_certify_missing_or_boundary_values(actual, reference):
    with pytest.raises(AssertionError, match="contrast"):
        validation.assert_stata_close(actual, reference, name="contrast")


def test_numerical_summary_round_trips_through_junit(tmp_path):
    xml = tmp_path / "probe.xml"
    xml.write_text(
        "<testsuite><testcase classname='tests.x' name='test_x'><properties>"
        "<property name='compared_values' value='7'/>"
        "<property name='max_relative_error' value='5.1e-7'/>"
        "<property name='largest_error_field' value='theta[0]'/>"
        "</properties></testcase></testsuite>",
        encoding="utf-8",
    )
    [case] = common._read_results(xml)
    assert case["compared_values"] == 7
    assert case["max_relative_error"] == 5.1e-7
    assert case["largest_error_field"] == "theta[0]"


def test_both_missing_operands_cannot_certify_a_field():
    assert not validation.tolerance_close(None, None)[0]


def _recorded_metrics(count, error):
    return (
        f"<properties><property name='compared_values' value='{count}'/>"
        f"<property name='max_relative_error' value='{error}'/>"
        "<property name='largest_error_field' value='beta'/>"
        "</properties>"
    )


@pytest.mark.parametrize(
    "tail,code,strict,status,success",
    [
        (_recorded_metrics(2, "1e-7"), 0, True, "passed", True),
        ("", 0, True, "incomplete", False),
        (_recorded_metrics(0, "0"), 0, True, "incomplete", False),
        (_recorded_metrics(2, "1e-6"), 0, True, "incomplete", False),
        (_recorded_metrics(2, "nan"), 0, True, "incomplete", False),
        ("<skipped message='ado absent'/>", 0, False, "incomplete", True),
        ("<skipped message='ado absent'/>", 0, True, "incomplete", False),
        ("<failure message='VCE differs'/>", 1, False, "failed", False),
        ("<error message='missing executable'/>", 1, True, "failed", False),
        ("", 2, False, "failed", False),
        (None, 0, False, "incomplete", False),
        ("empty", 0, True, "incomplete", False),
        ("wrong", 0, True, "incomplete", False),
    ],
    ids=[
        "complete",
        "no-metrics",
        "zero-measurements",
        "at-threshold",
        "nonfinite-error",
        "skip-nonstrict",
        "skip-strict",
        "comparison-failed",
        "setup-error",
        "pytest-error",
        "missing-file",
        "empty-inventory",
        "wrong-test",
    ],
)
def test_validation_receipt(monkeypatch, tmp_path, tail, code, strict, status, success):
    """Only a complete inventory with zero skips can certify a release."""
    from pathlib import Path

    monkeypatch.setattr(common, "PROJECT_ROOT", tmp_path)
    monkeypatch.setitem(common.FAMILY_TESTS, "probe", ["tests/stata_validation/test_probe.py::test_a"])

    def run(cmd, **kwargs):
        assert kwargs["cwd"] == tmp_path
        assert Path(kwargs["env"]["PYTHONPATH"].split(common.os.pathsep)[0]) == tmp_path / "src"
        report = Path(next(item.split("=", 1)[1] for item in cmd if item.startswith("--junitxml=")))
        assert not report.exists()
        if tail is not None:
            name = "test_b" if tail == "wrong" else "test_a"
            xml = f"<testcase classname='tests.stata_validation.test_probe' name='{name}'>{tail}</testcase>"
            if tail == "empty":
                xml = ""
            report.write_text(f"<testsuites><testsuite>{xml}</testsuite></testsuites>", encoding="utf-8")
        return SimpleNamespace(returncode=code)

    monkeypatch.setattr(common.subprocess, "run", run)
    rc = common.run_family_suite("probe", strict=strict)
    assert (rc == 0) == success
    record = json.loads((tmp_path / "research/results/validation/probe-runner.json").read_text(encoding="utf-8"))
    assert record["status"] == status
    assert record["returncode"] == rc and record["pytest_returncode"] == code
    nominal_pass = tail in ("", "wrong") or (tail or "").startswith("<properties>")
    assert record["counts"]["passed"] == int(nominal_pass)
    if nominal_pass and tail != "wrong" and code == 0:
        assert bool(record["unverified"]) == (not success)
    if tail and "skipped" in tail:
        assert record["counts"]["skipped"] == 1
        assert "ado absent" in record["cases"][0]["reason"]
