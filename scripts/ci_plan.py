"""Select conservative push checks for the lawn integration.

File: scripts/ci_plan.py

File ownership and consumers are listed here so changes exercise their
dependent tests. Unknown production paths and release changes request the
full suite. The GitHub event supplies the previous and current commits.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
from pathlib import Path, PurePosixPath

ROOT = "custom_components/rasenpflege_assistent/"

# Tests are shared across releases. Keep the explicit dependencies together
# with the module mapping so new modules default to the full safety net.
MODULE_TESTS = {
    "growth.py": (
        "test_growth_model.py",
        "test_calculations.py",
        "test_mowing_season_contract.py",
        "test_model_contract_regressions.py",
        "test_coordinator.py",
        "test_mowing.py",
    ),
    "weather.py": (
        "test_weather_water_regressions.py",
        "test_calculations.py",
        "test_model_contract_regressions.py",
        "test_planning.py",
        "test_coordinator.py",
    ),
    "soil_model.py": (
        "test_soil_contracts.py",
        "test_model_contract_regressions.py",
        "test_calculations.py",
        "test_release_3160_model.py",
        "test_coordinator.py",
        "test_irrigation.py",
    ),
    "watering.py": (
        "test_weather_water_regressions.py",
        "test_model_contract_regressions.py",
        "test_calculations.py",
        "test_irrigation.py",
        "test_coordinator.py",
    ),
    "mowing_rules.py": (
        "test_mowing_season_contract.py",
        "test_mowing.py",
        "test_calculations.py",
        "test_coordinator.py",
    ),
    "care_rules.py": (
        "test_care_safety_contracts.py",
        "test_model_contract_regressions.py",
        "test_calculations.py",
        "test_planning.py",
        "test_coordinator.py",
    ),
    "calculations.py": (
        "test_calculations.py",
        "test_growth_model.py",
        "test_weather_water_regressions.py",
        "test_mowing.py",
        "test_planning.py",
        "test_coordinator.py",
    ),
    "mowing_plan.py": ("test_mowing.py", "test_coordinator.py"),
    "mowing.py": ("test_mowing.py", "test_coordinator.py", "test_irrigation.py"),
    "planning.py": ("test_planning.py", "test_irrigation.py"),
    "irrigation_diagnostics.py": (
        "test_irrigation.py",
        "test_planning.py",
        "test_coordinator.py",
        "test_diagnostics_contracts.py",
    ),
    "coordinator_diagnostics.py": (
        "test_coordinator.py",
        "test_release_390_diagnostics.py",
        "test_dashboard.py",
        "test_diagnostics_contracts.py",
    ),
    "irrigation.py": ("test_irrigation.py", "test_planning.py", "test_coordinator.py"),
    "inputs.py": ("test_irrigation.py", "test_coordinator.py"),
    "storage.py": ("test_coordinator.py", "test_irrigation.py", "test_quality.py"),
    "sensor.py": ("test_coordinator.py", "test_translations.py", "test_dashboard.py"),
    "dashboard.py": ("test_dashboard.py", "test_web_dashboard.py"),
    "config_flow.py": ("test_config_flow.py", "test_translations.py"),
    "translations/de.json": ("test_translations.py",),
    "translations/en.json": ("test_translations.py",),
    "strings.json": ("test_translations.py",),
    "outlook.py": ("test_planning.py", "test_coordinator.py"),
    "review.py": ("test_planning.py", "test_coordinator.py"),
    "everyday.py": ("test_planning.py", "test_coordinator.py"),
    "guidance.py": ("test_planning.py", "test_coordinator.py"),
    "notifications.py": ("test_coordinator.py", "test_irrigation.py"),
}


def select_checks(paths: list[str], message: str, available: set[str]) -> dict:
    """Return a bounded test selection; fall back to full for unknown code."""
    full = "[ci full]" in message
    browser = full
    tests: set[str] = set()
    for path in paths:
        if path in {
            "mypy.ini",
            "pytest.ini",
            ".github/workflows/tests.yml",
            "scripts/ci_plan.py",
            "scripts/ci_pytest_progress.py",
        } or (
            path == ROOT + "manifest.json"
            or path == "scripts/check_release_versions.py"
        ):
            full = True
        elif path.startswith(("tests/browser/", ROOT + "frontend/")):
            browser = True
        elif path.startswith("tests/") and path.endswith(".py"):
            if PurePosixPath(path).name == "conftest.py":
                full = True
            else:
                tests.add(path)
        elif path.startswith(ROOT):
            name = path.removeprefix(ROOT)
            if name in MODULE_TESTS:
                tests.update("tests/" + test for test in MODULE_TESTS[name])
                if name in {
                    "dashboard.py",
                    "sensor.py",
                    "strings.json",
                    "translations/de.json",
                    "translations/en.json",
                }:
                    browser = True
            elif name.endswith((".py", ".json")):
                full = True
        elif path.startswith("custom_components/") or (
            path.startswith("scripts/") and path.endswith(".py")
        ):
            full = True
    if not tests.issubset(available):
        # A renamed or removed test must not silently disappear from CI.
        full = True
    return {
        "full": full,
        "browser": browser or full,
        "tests": [] if full else sorted(tests),
    }


def git(*args: str) -> str:
    """Run Git without shell interpolation."""
    return subprocess.check_output(["git", *args], text=True).strip()


def imported_tests(paths: list[str], available: set[str]) -> set[str]:
    """Include tests directly importing changed modules or their consumers.

    The explicit mapping also covers indirect HA service and fixture use.
    Parsing imports avoids depending on pytest collection or HA at plan time.
    """
    package = "custom_components.rasenpflege_assistent"
    modules: dict[str, set[str]] = {}
    for path in Path(ROOT).glob("*.py"):
        dependencies: set[str] = set()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.level == 1 and node.module:
                    dependencies.add(node.module.split(".")[0])
                elif node.level == 1 and not node.module:
                    dependencies.update(alias.name for alias in node.names)
                elif node.module and node.module.startswith(package + "."):
                    dependencies.add(
                        node.module.removeprefix(package + ".").split(".")[0]
                    )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(package + "."):
                        dependencies.add(
                            alias.name.removeprefix(package + ".").split(".")[0]
                        )
        modules[path.stem] = dependencies
    affected = {
        PurePosixPath(path).stem
        for path in paths
        if path.startswith(ROOT) and path.endswith(".py")
    }
    while True:
        consumers = {name for name, imports in modules.items() if imports & affected}
        if consumers <= affected:
            break
        affected |= consumers
    selected = set()
    for path in available:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith(package + "."):
                    module = node.module.removeprefix(package + ".").split(".")[0]
                    if module in affected:
                        selected.add(path)
                elif node.module == package:
                    if any(alias.name in affected for alias in node.names):
                        selected.add(path)
    return selected


def main() -> None:
    """Emit the plan and GitHub Actions outputs."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", required=True)
    parser.add_argument("--after", required=True)
    parser.add_argument("--message", default="")
    args = parser.parse_args()
    try:
        if not args.before.strip("0"):
            raise ValueError("No previous commit")
        paths = git(
            "diff", "--name-only", "--no-renames", args.before, args.after
        ).splitlines()
    except (ValueError, subprocess.CalledProcessError):
        paths = ["scripts/ci_plan.py"]
    available = {str(path) for path in Path("tests").glob("test_*.py")}
    plan = select_checks(paths, args.message, available)
    if not plan["full"]:
        try:
            plan["tests"] = sorted(
                set(plan["tests"]) | imported_tests(paths, available)
            )
        except (OSError, SyntaxError):
            # An incomplete source tree must never result in a reduced suite.
            plan = {"full": True, "browser": True, "tests": []}
    print("[CI] Plan: " + json.dumps(plan, sort_keys=True))
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"full={str(plan['full']).lower()}\n")
            stream.write(f"browser={str(plan['browser']).lower()}\n")
            stream.write(f"tests={' '.join(plan['tests'])}\n")


if __name__ == "__main__":
    main()
