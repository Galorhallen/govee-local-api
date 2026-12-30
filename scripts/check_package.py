#!/usr/bin/env python3
"""Smoke-test the installed package, as opposed to the source tree.

The test suite imports from src/, so it can't notice a file missing from the
wheel. CI builds the wheel and runs this against it in a clean environment:

    uv build
    uv run --isolated --no-project --with dist/*.whl python scripts/check_package.py
"""

from importlib.metadata import version
from importlib.resources import files
from pathlib import Path
import sys
import tomllib

import govee_local_api
from govee_local_api.light_capabilities import GOVEE_LIGHT_CAPABILITIES

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    package_dir = Path(govee_local_api.__file__).resolve().parent
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())
    expected_version = pyproject["project"]["version"]
    installed_version = version("govee-local-api")

    checks = {
        f"imported from an installed package ({package_dir})": (
            package_dir != REPO_ROOT / "src" / "govee_local_api"
        ),
        f"version {installed_version} matches pyproject.toml ({expected_version})": (
            installed_version == govee_local_api.__version__ == expected_version
        ),
        "py.typed is included": files("govee_local_api").joinpath("py.typed").is_file(),
        "every exported name exists": all(
            hasattr(govee_local_api, name) for name in govee_local_api.__all__
        ),
        "models have scenes": any(
            capabilities.available_scenes
            for capabilities in GOVEE_LIGHT_CAPABILITIES.values()
        ),
    }
    for description, passed in checks.items():
        print(f"{'ok  ' if passed else 'FAIL'} {description}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
