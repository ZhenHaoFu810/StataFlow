"""Tests for StataRunner - smoke tests for Stata execution."""

import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

import stataflow.stata_runner.runner as runner_module
from stataflow.stata_runner.runner import (
    DEFAULT_STATA_PATH,
    StataRunner,
    find_stata_executable,
)
from tests.stata_validation import test_utils as validation
from tests.stata_validation.test_utils import parse_stata_major_version, tolerance_close


def test_family_runners_cover_every_collected_stata_case_once():
    """Each public validation case must be reachable from exactly one family runner."""
    from scripts.validation.common import FAMILY_TESTS

    collection = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-o", "addopts=", "tests/stata_validation"],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=True,
    )
    cases = [line.strip() for line in collection.stdout.splitlines() if line.startswith("tests/stata_validation/")]
    assert cases
    assert Counter(node for family in FAMILY_TESTS.values() for node in family) == Counter(cases)


def test_find_stata_executable():
    """Test that we can find Stata executable."""
    try:
        path = find_stata_executable()
        assert os.path.isfile(path)
        assert path.endswith(".exe")
    except FileNotFoundError:
        pytest.skip("Stata executable not found on this machine")


def test_find_stata_with_custom_path():
    """Test finding Stata with custom path."""
    # If default path exists, use it
    if os.path.isfile(DEFAULT_STATA_PATH):
        path = find_stata_executable(custom_path=DEFAULT_STATA_PATH)
        assert path == DEFAULT_STATA_PATH


def test_find_stata_with_environment_variable(monkeypatch, tmp_path):
    """STATA_PATH must override machine-specific fallback locations."""
    executable = tmp_path / "StataMP-64.exe"
    executable.write_bytes(b"")
    monkeypatch.setenv("STATA_PATH", str(executable))

    assert find_stata_executable() == str(executable)


def test_common_stata_directories_target_stata_17(monkeypatch):
    """Automatic discovery must not silently select a different Stata release."""
    monkeypatch.setenv("ProgramFiles", "program-files")
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)

    directories = runner_module._common_stata_directories()

    assert directories
    assert all(path.endswith("Stata17") for path in directories)


def test_parse_stata_major_version():
    """The public validation probe must parse Stata's reported release."""
    log = '. display "STATAFLOW_STATA_VERSION " c(stata_version)\nSTATAFLOW_STATA_VERSION 17.0\n'

    assert parse_stata_major_version(log) == 17
    assert parse_stata_major_version("no version marker") is None


def test_validation_relative_deviation_uses_documented_denominator():
    """Strict comparisons use the actual Stata value, including very small tails."""
    passed, message = tolerance_close(1.5e-15, 0.5e-15, rtol=0.8, atol=0.0)

    assert passed is False
    assert "rel_diff=2.00e+00" in message


@pytest.mark.parametrize(
    "log,success",
    [
        ('. display "CASE_DONE"\nend of do-file', True),
        ("CASE_DONE\ncommand failed\nr(198);", False),
    ],
)
def test_validation_requires_executed_marker_and_clean_exit(monkeypatch, tmp_path, log, success):
    """A do-file echo or a later Stata error cannot certify a case."""
    result = SimpleNamespace(exit_code=0, succeeded=success, error_message="case failed", output_content=log)
    monkeypatch.setattr(validation, "PROJECT_STATA_OUTPUT", tmp_path)
    monkeypatch.setattr(validation.StataRunner, "run_do_file", lambda *a, **kw: result)
    with pytest.raises(RuntimeError):
        validation.run_stata_case("", "CASE_DONE")


def test_validation_requires_complete_nonempty_coefficient_surfaces():
    """Check for a missing term on either side before comparing its values."""
    st = {"b": {"x": 2.0}, "se": {"x": 0.1}}
    with pytest.raises(AssertionError):
        validation.assert_coef_alignment([], st)


def test_stata_runner_init():
    """Test StataRunner initialization."""
    runner = StataRunner()
    assert runner.stata_path is None

    runner2 = StataRunner(stata_path="/custom/path/stata.exe")
    assert runner2.stata_path == "/custom/path/stata.exe"


def test_stata_runner_resolved_path():
    """Test that resolved path finds Stata."""
    runner = StataRunner()
    try:
        path = runner.resolved_stata_path
        assert os.path.isfile(path)
    except FileNotFoundError:
        pytest.skip("Stata executable not found on this machine")


def test_stata_runner_generate_min_do():
    """Test generating minimal .do file."""
    runner = StataRunner()
    do_content = runner.generate_min_do()

    assert isinstance(do_content, str)
    assert "regress" in do_content
    assert "clear all" in do_content


def test_stata_runner_build_stata_args():
    """Test Stata argument list generation for non-interactive execution."""
    runner = StataRunner()
    try:
        _ = runner.resolved_stata_path
    except FileNotFoundError:
        pytest.skip("Stata executable not found on this machine")

    args = runner._build_stata_args("tmp/out/run_123.do")

    assert args[0] == runner.resolved_stata_path
    assert args[1:] == ["/e", "do", "run_123.do"]


def test_stata_runner_resolves_relative_output_dir(monkeypatch, tmp_path):
    """Relative output paths must not be interpreted twice after changing cwd."""
    monkeypatch.chdir(tmp_path)
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["cwd"] = kwargs["cwd"]
        do_file = Path(kwargs["cwd"]) / command[-1]
        do_file.with_suffix(".log").write_text("end of do-file\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr("stataflow.stata_runner.runner.subprocess.run", fake_run)
    runner = StataRunner()
    runner._resolved_path = DEFAULT_STATA_PATH
    result = runner.run_do_file("display 1", output_dir="project.docs")

    expected = str(tmp_path / "project.docs")
    assert result.succeeded
    assert result.output_content == "end of do-file\n"
    assert Path(result.log_file).parent == Path(expected)
    assert captured["cwd"] == expected
    assert isinstance(captured["command"], list)
    assert captured["command"][0] == DEFAULT_STATA_PATH
    assert captured["command"][1:3] == ["/e", "do"]
    assert captured["command"][-1].endswith(".do")


@pytest.mark.parametrize("log", [None, "   \n"])
def test_unavailable_batch_log_is_an_unverified_run(monkeypatch, tmp_path, log):
    """An empty or absent log cannot verify a do-file even when Stata exits zero."""

    def finish_process(command, **kwargs):
        if log is not None:
            (Path(kwargs["cwd"]) / command[-1]).with_suffix(".log").write_text(log, encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(runner_module.subprocess, "run", finish_process)
    runner = StataRunner()
    runner._resolved_path = "StataMP-64.exe"
    result = runner.run_do_file("display 1", output_dir=str(tmp_path))
    assert result.process_exit_code == 0
    assert not result.succeeded
    assert ".log" in result.error_message


def test_parse_stata_return_code_only_uses_terminal_status():
    """Historical or captured error text must not be treated as failure."""
    successful_log = """
. display "historical r(111); text only"
historical r(111); text only
. capture noisily regress y missing_var
. display 1
1
end of do-file
"""
    failed_log = """
. regress y missing_var
variable missing_var not found
r(111);
end of do-file
r(111);
"""

    assert runner_module._parse_stata_return_code(successful_log) is None
    assert runner_module._parse_stata_return_code(failed_log) == 111


def test_stata_runner_reports_terminal_stata_error():
    """A Stata runtime error must be visible independently of the OS code."""
    runner = StataRunner()
    try:
        _ = runner.resolved_stata_path
    except FileNotFoundError:
        pytest.skip("Stata executable not found on this machine")

    result = runner.run_do_file(
        "version 17\nset more off\nclear\nregress y missing_var\n",
        timeout=60,
    )

    assert result.exit_code == 0
    assert result.process_exit_code == 0
    assert result.stata_return_code == 111
    assert result.succeeded is False
    assert "r(111)" in (result.error_message or "")


def test_stata_runner_can_raise_on_terminal_stata_error():
    """Callers may request an exception for a terminal Stata return code."""
    runner = StataRunner()
    try:
        _ = runner.resolved_stata_path
    except FileNotFoundError:
        pytest.skip("Stata executable not found on this machine")

    with pytest.raises(RuntimeError, match=r"r\(9\)"):
        runner.run_do_file(
            "version 17\nset more off\nexit 9\n",
            timeout=60,
            raise_on_stata_error=True,
        )


def test_stata_runner_run_min_do():
    """Test running minimal .do file through Stata."""
    runner = StataRunner()

    try:
        # Verify Stata can be found
        _ = runner.resolved_stata_path
    except FileNotFoundError:
        pytest.skip("Stata executable not found on this machine")

    do_content = runner.generate_min_do()
    result = runner.run_do_file(do_content)

    # Stata should have executed (exit code 0 means success)
    # Note: On Windows, Stata might return 0 even with display output
    assert result.exit_code == 0, f"Stata failed with: {result.error_message}"
    assert result.log_file is not None


def test_stata_runner_run_custom_do():
    """Test running custom .do content."""
    runner = StataRunner()

    try:
        _ = runner.resolved_stata_path
    except FileNotFoundError:
        pytest.skip("Stata executable not found on this machine")

    # Simple .do file that creates and exports data
    do_content = """
clear all
set more off
set obs 5
gen x = _n
gen y = 2 * x + 1
display "Custom do file executed successfully"
"""

    result = runner.run_do_file(do_content)
    assert result.exit_code == 0, f"Stata failed with: {result.error_message}"
