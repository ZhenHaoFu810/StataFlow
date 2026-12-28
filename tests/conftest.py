"""
Pytest configuration and common fixtures for StataFlow tests.
"""

from pathlib import Path

import pytest

# Project root
PROJECT_ROOT = Path(__file__).parent.parent
TEST_DATA_DIR = PROJECT_ROOT / "tests" / "data"
STATA_CASES_DIR = PROJECT_ROOT / "stata" / "cases"
STATA_OUTPUT_DIR = PROJECT_ROOT / "stata" / "output"


@pytest.fixture
def project_root():
    """Return project root directory."""
    return PROJECT_ROOT


@pytest.fixture
def stata_output_dir():
    """Return Stata output directory, creating it if needed."""
    STATA_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return str(STATA_OUTPUT_DIR)
