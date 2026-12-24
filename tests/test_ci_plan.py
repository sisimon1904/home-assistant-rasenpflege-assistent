"""Verify push test selection without requiring Home Assistant.

File: tests/test_ci_plan.py

The workflow must include dependent tests, request full checks for unknown
production changes, and never silently ignore a missing mapped test.
"""

import unittest

from scripts.ci_plan import ROOT, select_checks


class TestCiPlan(unittest.TestCase):
    """Exercise selection independently of GitHub Actions."""

    def test_unknown_module_runs_full_suite(self) -> None:
        plan = select_checks([ROOT + "new_module.py"], "", set())
        self.assertTrue(plan["full"])
        self.assertTrue(plan["browser"])

    def test_release_and_explicit_full_run_all_checks(self) -> None:
        for paths, message in (
            ([ROOT + "manifest.json"], ""),
            (["README.md"], "release [ci full]"),
            (["scripts/ci_plan.py"], ""),
        ):
            with self.subTest(paths=paths):
                self.assertTrue(select_checks(paths, message, set())["full"])

    def test_growth_selects_consumers(self) -> None:
        available = {
            "tests/test_growth_model.py",
            "tests/test_calculations.py",
            "tests/test_mowing.py",
            "tests/test_mowing_season_contract.py",
            "tests/test_model_contract_regressions.py",
            "tests/test_coordinator.py",
        }
        plan = select_checks([ROOT + "growth.py"], "", available)
        self.assertFalse(plan["full"])
        self.assertEqual(set(plan["tests"]), available)

    def test_missing_mapping_falls_back_to_full(self) -> None:
        plan = select_checks([ROOT + "growth.py"], "", set())
        self.assertTrue(plan["full"])

    def test_browser_and_test_changes(self) -> None:
        plan = select_checks(
            ["tests/browser/test-panel.mjs", "tests/test_ci_plan.py"],
            "",
            {"tests/test_ci_plan.py"},
        )
        self.assertTrue(plan["browser"])
        self.assertEqual(plan["tests"], ["tests/test_ci_plan.py"])
        self.assertFalse(plan["full"])

    def test_documentation_does_not_run_regressions(self) -> None:
        plan = select_checks(["docs/source-code.md"], "", set())
        self.assertFalse(plan["full"])
        self.assertFalse(plan["browser"])
        self.assertEqual(plan["tests"], [])

    def test_extracted_diagnostics_include_contract_consumers(self) -> None:
        available = {
            "tests/test_irrigation.py",
            "tests/test_planning.py",
            "tests/test_coordinator.py",
            "tests/test_diagnostics_contracts.py",
        }
        plan = select_checks([ROOT + "irrigation_diagnostics.py"], "", available)
        self.assertFalse(plan["full"])
        self.assertEqual(set(plan["tests"]), available)
