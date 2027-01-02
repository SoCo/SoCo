"""Check that SoCo can still be imported on the oldest Python it supports."""

import ast
from pathlib import Path

import pytest

import soco

SOURCES = sorted(Path(soco.__file__).parent.rglob("*.py"))


@pytest.mark.parametrize("path", SOURCES, ids=lambda path: path.name)
def test_python_36_syntax(path):
    """CI doesn't run Python 3.6 or 3.7, which 0.34.x still supports."""
    ast.parse(path.read_text(encoding="utf-8"), feature_version=(3, 6))
