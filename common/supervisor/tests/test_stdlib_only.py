"""The supervisor ships with no third-party Python dependencies (#25).

It runs on the distro's python3 in both the Buildroot and Debian images, so
every import must come from the standard library. A new dependency must be
a deliberate change: pinned (distro package or a pinned venv), listed in
pyproject.toml and tracked by Renovate, and then this test is updated with it.
"""

import ast
import sys
import tomllib
from pathlib import Path

PACKAGE = Path(__file__).parents[1] / "emonos_supervisor"


def imported_modules():
    for path in sorted(PACKAGE.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    yield path, alias.name.split(".")[0]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                yield path, node.module.split(".")[0]


def test_only_standard_library_imports():
    stdlib = sys.stdlib_module_names
    foreign = {(p.name, m) for p, m in imported_modules()
               if m not in stdlib and m != "emonos_supervisor"}
    assert not foreign, f"third-party imports need pinning and Renovate tracking: {foreign}"


def test_declared_dependencies_are_empty():
    project = tomllib.loads((PACKAGE.parent / "pyproject.toml").read_text())["project"]
    assert project["dependencies"] == []
